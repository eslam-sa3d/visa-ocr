#!/usr/bin/env python3
"""Benchmark TrueZone against international document-reading services, field by field, on the same documents.

Two steps:

1. make: draw a set of documents for made-up people (passports, visas, ID cards; clean and degraded photos), with the
   true values kept beside them. Only these may be sent to a cloud service:

       .venv/bin/python tools/vendor_benchmark.py make --out ~/Development/benchmark-set --per-format 40

2. run: read every document with each service and score what each returned against the true values:

       .venv/bin/python tools/vendor_benchmark.py run ~/Development/benchmark-set \\
           --services truezone,azure,google,aws,regula,microblink --out ~/Development/benchmark-results

   The report (report.md, scores.csv) gives, per service: each field's accuracy, documents fully right, documents with
   no answer, time per document (median and slowest 10%), and the price per 1,000 when given with --price.
   For TrueZone also: the share sent to review, and how many documents were accepted without review and wrong.

Services and what each needs (environment variables; a service without its settings is skipped):
    truezone     this service, read in this process (no settings)
    azure        AZURE_DI_ENDPOINT, AZURE_DI_KEY: Azure AI Document Intelligence, prebuilt-idDocument (cloud)
    google       GOOGLE_DOCAI_PROCESSOR (projects/../locations/../processors/..), and GOOGLE_ACCESS_TOKEN or gcloud
    aws          AWS credentials as for the AWS CLI, AWS_REGION; Textract AnalyzeID (needs: pip install boto3)
    regula       REGULA_URL (self-hosted: http://localhost:8080; or Regula's cloud), REGULA_API_KEY if required
    microblink   MICROBLINK_URL (self-hosted microblink/api: http://localhost:8080/blinkid-single-side; or the cloud API),
                 MICROBLINK_TOKEN if required
    command:...  any program on this machine (an on-premises SDK, ABBYY FineReader Engine): it gets the image path as its
                 last argument and prints JSON with documentNumber, surname, givenNames, nationality, birthDate,
                 expiryDate, sex, issuingState (and mrz). Example: command:"/opt/abbyy/mrz-cli --json"

THE NO-CLOUD RULE. A service is "local" when it runs on this machine: truezone, command:..., and regula or microblink
at localhost. Real documents (a folder with labels.json from tools/read_folder.py --make-labels) can only be read by
local services; the tool refuses to send any file to a cloud service unless it was drawn by "make" (its SHA-256 is
in GENERATED.json). For a run on real documents, results.jsonl and the report hold right/wrong marks only, no values.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import ipaddress
import json
import os
import random
import re
import shlex
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

FIELDS = ["documentNumber", "surname", "givenNames", "nationality", "birthDate", "expiryDate", "sex", "issuingState"]
MARKER = "GENERATED.json"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


# --------------------------------------------------------------------------- the documents

def make(out: Path, per_format: int, formats: list[str], variants: list[str], seed: int) -> int:
    import accuracy_matrix as A
    import make_scenarios as M
    out.mkdir(parents=True, exist_ok=True)
    truth, hashes, n = {}, {}, 0
    for fi, fmt in enumerate(formats):
        for k in range(per_format):
            rng = random.Random(seed + fi * 100003 + k)
            kw = A.rnd_case(rng, fmt)
            if fmt in ("TD1", "TD2"):
                kw["doc"] = A.rnd_doc(rng, fmt)
            lines, t = A.build(fmt, **kw)
            variant = variants[k % len(variants)]
            img = M.VARIANTS[variant](M.draw_document({"lines": lines, "label": "SPECIMEN"}))
            raw = io.BytesIO()
            img.convert("RGB").save(raw, "JPEG", quality=90)
            name = f"{fmt}_{k:04d}_{variant}.jpg"
            (out / name).write_bytes(raw.getvalue())
            truth[name] = {**{f: t.get(f, "") for f in FIELDS}, "format": fmt, "variant": variant, "mrz": lines}
            hashes[name] = hashlib.sha256(raw.getvalue()).hexdigest()
            n += 1
    (out / "truth.json").write_text(json.dumps(truth, indent=1), encoding="utf-8")
    (out / MARKER).write_text(json.dumps({"generator": "tools/vendor_benchmark.py make", "seed": seed,
                                          "people": "made up", "sha256": hashes}, indent=1), encoding="utf-8")
    print(f"{n} documents of made-up people written to {out} (true values in truth.json)")
    return 0


def generated_hashes(folder: Path) -> dict:
    try:
        return json.loads((folder / MARKER).read_text(encoding="utf-8")).get("sha256", {})
    except (OSError, ValueError):
        return {}


# --------------------------------------------------------------------------- comparing values

def norm_name(v) -> str:
    return " ".join(re.sub(r"[^A-Z]+", " ", str(v or "").upper()).split())


def norm_date(v) -> str:
    if isinstance(v, dict):                         # {"day": 8, "month": 2, "year": 1992}
        try:
            return f"{int(v['year']):04d}-{int(v['month']):02d}-{int(v['day']):02d}"
        except (KeyError, TypeError, ValueError):
            v = v.get("originalString") or ""
    s = str(v or "").strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return "-".join(m.groups())
    m = re.match(r"(\d{2})[./-](\d{2})[./-](\d{4})$", s)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.match(r"(\d{4})(\d{2})(\d{2})$", s)
    if m:
        return "-".join(m.groups())
    return s


def norm_sex(v) -> str:
    s = str(v or "").strip().upper()
    return {"MALE": "M", "FEMALE": "F"}.get(s, s[:1] if s[:1] in "MFX" else "")


def norm(field: str, v) -> str:
    if field in ("surname", "givenNames"):
        return norm_name(v)
    if field in ("birthDate", "expiryDate"):
        return norm_date(v)
    if field == "sex":
        return norm_sex(v)
    if field in ("nationality", "issuingState"):
        return re.sub(r"[^A-Z]", "", str(v or "").upper())[:3]
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def score(got: dict, want: dict) -> dict:
    """{field: True/False} for the fields the truth has."""
    out = {}
    for f in FIELDS:
        w = norm(f, want.get(f))
        if f == "sex" and w == "":
            w = "X"                                  # "<" in the MRZ: unspecified
        if w == "":
            continue
        g = norm(f, got.get(f))
        if f == "sex" and g == "" and w == "X":
            g = "X"
        out[f] = g == w
    return out


# --------------------------------------------------------------------------- the services

def _http(method: str, url: str, body=None, headers=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        return resp.status, dict(resp.headers), (json.loads(raw) if raw else {})


def _find(obj, keys: tuple[str, ...]):
    """The first value under any of these keys, anywhere in a JSON answer (case-insensitive)."""
    want = {k.lower() for k in keys}
    stack = [obj]
    while stack:
        cur = stack.pop(0)
        if isinstance(cur, dict):
            for k, v in cur.items():
                if str(k).lower() in want and v not in (None, "", {}, []):
                    return v
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)
    return None


def is_local_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Service:
    name = ""
    local = False

    def ready(self) -> str:
        """"" when it can run, else what is missing."""
        return ""

    def read(self, path: Path) -> tuple[dict, dict]:
        """(fields, raw answer)."""
        raise NotImplementedError


class TrueZone(Service):
    name, local = "truezone", True

    def __init__(self) -> None:
        self.last = {}

    def read(self, path):
        from app import pipeline
        from app.engines import get_engine
        from app.review import Applicant
        from app.uploads import shrink_for_ocr
        status, res = pipeline.run([shrink_for_ocr(path.read_bytes())], None, Applicant(), get_engine())
        doc = res.get("document") or {} if status == "done" else {}
        self.last = {"needsReview": res.get("needsReview", True) if status == "done" else True,
                     "status": status, "code": res.get("code")}
        return {f: doc.get(f) for f in FIELDS} | {"mrz": (res.get("mrz") or {}).get("lines")}, {}


class Azure(Service):
    name = "azure"

    def ready(self):
        return "" if os.environ.get("AZURE_DI_ENDPOINT") and os.environ.get("AZURE_DI_KEY") else "AZURE_DI_ENDPOINT, AZURE_DI_KEY"

    def read(self, path):
        ep = os.environ["AZURE_DI_ENDPOINT"].rstrip("/")
        key = {"Ocp-Apim-Subscription-Key": os.environ["AZURE_DI_KEY"]}
        url = f"{ep}/documentintelligence/documentModels/prebuilt-idDocument:analyze?api-version=2024-11-30"
        _, headers, _ = _http("POST", url, {"base64Source": base64.b64encode(path.read_bytes()).decode()}, key)
        poll = headers.get("Operation-Location") or headers.get("operation-location")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            time.sleep(1.0)
            _, _, body = _http("GET", poll, None, key)
            if body.get("status") in ("succeeded", "failed"):
                break
        docs = (body.get("analyzeResult") or {}).get("documents") or []
        f = (docs[0].get("fields") if docs else {}) or {}

        def val(*names):
            for n in names:
                x = f.get(n)
                if x:
                    return (x.get("valueString") or x.get("valueDate") or x.get("valueCountryRegion")
                            or x.get("content"))
            return None
        mrz = f.get("MachineReadableZone") or {}
        return {"documentNumber": val("DocumentNumber"), "surname": val("LastName"), "givenNames": val("FirstName"),
                "nationality": val("Nationality"), "birthDate": val("DateOfBirth"), "expiryDate": val("DateOfExpiration"),
                "sex": val("Sex"), "issuingState": val("CountryRegion", "Country"),
                "mrz": mrz.get("content") or mrz.get("valueString")}, body


class Google(Service):
    name = "google"

    def ready(self):
        return "" if os.environ.get("GOOGLE_DOCAI_PROCESSOR") else "GOOGLE_DOCAI_PROCESSOR (and GOOGLE_ACCESS_TOKEN or gcloud)"

    def _token(self):
        tok = os.environ.get("GOOGLE_ACCESS_TOKEN")
        if tok:
            return tok
        return subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              check=True).stdout.strip()

    def read(self, path):
        name = os.environ["GOOGLE_DOCAI_PROCESSOR"]
        loc = re.search(r"/locations/([^/]+)/", name)
        host = f"https://{loc.group(1) if loc else 'us'}-documentai.googleapis.com"
        _, _, body = _http("POST", f"{host}/v1/{name}:process",
                           {"rawDocument": {"content": base64.b64encode(path.read_bytes()).decode(), "mimeType": "image/jpeg"}},
                           {"Authorization": "Bearer " + self._token()})
        ents = (body.get("document") or {}).get("entities") or []

        def val(*types):
            for e in ents:
                if str(e.get("type", "")).lower() in types:
                    return ((e.get("normalizedValue") or {}).get("text")) or e.get("mentionText")
            return None
        return {"documentNumber": val("document_id", "passport_number", "document_number"),
                "surname": val("family_name", "last_name", "surname"), "givenNames": val("given_names", "first_name"),
                "nationality": val("nationality"), "birthDate": val("date_of_birth"),
                "expiryDate": val("expiration_date", "date_of_expiry"), "sex": val("sex", "gender"),
                "issuingState": val("issuing_country", "country", "issuing_state"), "mrz": val("mrz_code", "mrz")}, body


class Aws(Service):
    name = "aws"

    def ready(self):
        import importlib.util
        if importlib.util.find_spec("boto3") is None:
            return "pip install boto3, and AWS credentials"
        return ""

    def read(self, path):
        import boto3
        client = boto3.client("textract", region_name=os.environ.get("AWS_REGION", "us-east-1"))
        body = client.analyze_id(DocumentPages=[{"Bytes": path.read_bytes()}])
        docs = body.get("IdentityDocuments") or []
        fields = {}
        for f in (docs[0].get("IdentityDocumentFields") if docs else []) or []:
            vd = f.get("ValueDetection") or {}
            fields[(f.get("Type") or {}).get("Text", "")] = (vd.get("NormalizedValue") or {}).get("Value") or vd.get("Text")
        given = " ".join(x for x in (fields.get("FIRST_NAME"), fields.get("MIDDLE_NAME")) if x)
        return {"documentNumber": fields.get("DOCUMENT_NUMBER"), "surname": fields.get("LAST_NAME"), "givenNames": given,
                "birthDate": fields.get("DATE_OF_BIRTH"), "expiryDate": fields.get("EXPIRATION_DATE"),
                "mrz": fields.get("MRZ_CODE")}, {k: v for k, v in body.items() if k != "ResponseMetadata"}


class Regula(Service):
    name = "regula"

    def __init__(self):
        self.local = is_local_url(os.environ.get("REGULA_URL", ""))

    def ready(self):
        return "" if os.environ.get("REGULA_URL") else "REGULA_URL"

    def read(self, path):
        url = os.environ["REGULA_URL"].rstrip("/") + "/api/process"
        headers = {"X-API-Key": os.environ["REGULA_API_KEY"]} if os.environ.get("REGULA_API_KEY") else {}
        _, _, body = _http("POST", url, {"processParam": {"scenario": "FullProcess"},
                                         "List": [{"ImageData": {"image": base64.b64encode(path.read_bytes()).decode()},
                                                   "light": 6, "page_idx": 0}]}, headers, timeout=120)
        fields: dict = {}
        stack = [body]
        while stack:                                   # every text field: {"fieldName": ..., "value": ...}
            cur = stack.pop()
            if isinstance(cur, dict):
                if "fieldName" in cur and cur.get("value") not in (None, ""):
                    fields.setdefault(str(cur["fieldName"]).lower(), cur["value"])
                stack.extend(cur.values())
            elif isinstance(cur, list):
                stack.extend(cur)

        def val(*names):
            return next((fields[n] for n in names if n in fields), None)
        return {"documentNumber": val("document number"), "surname": val("surname"), "givenNames": val("given names"),
                "nationality": val("nationality code"), "birthDate": val("date of birth"),
                "expiryDate": val("date of expiry"), "sex": val("sex"), "issuingState": val("issuing state code"),
                "mrz": val("mrz strings")}, body


class Microblink(Service):
    name = "microblink"

    def __init__(self):
        self.url = os.environ.get("MICROBLINK_URL", "https://api.microblink.com/v1/recognizers/blinkid")
        self.local = is_local_url(self.url)

    def ready(self):
        return "" if (self.local or os.environ.get("MICROBLINK_TOKEN")) else "MICROBLINK_TOKEN (or a self-hosted MICROBLINK_URL)"

    def read(self, path):
        headers = {"Authorization": "Bearer " + os.environ["MICROBLINK_TOKEN"]} if os.environ.get("MICROBLINK_TOKEN") else {}
        b64 = base64.b64encode(path.read_bytes()).decode()
        # the self-hosted API (microblink/api, /blinkid-multi-side or /blinkid-single-side) takes the image under
        # imageFront; the cloud API takes a data URL as imageSource. Check the mapping with --dump-raw on generated documents.
        body_in = ({"imageFront": {"imageBase64": b64}} if "single-side" in self.url or "multi-side" in self.url
                   else {"imageSource": "data:image/jpeg;base64," + b64})
        _, _, body = _http("POST", self.url, body_in, headers, timeout=120)
        mrz = _find(body, ("mrzData", "mrz")) or {}
        src = mrz if isinstance(mrz, dict) and mrz else body
        return {"documentNumber": _find(src, ("documentNumber",)), "surname": _find(src, ("primaryId", "lastName")),
                "givenNames": _find(src, ("secondaryId", "firstName")), "nationality": _find(src, ("nationality",)),
                "birthDate": _find(src, ("dateOfBirth",)), "expiryDate": _find(src, ("dateOfExpiry",)),
                "sex": _find(src, ("gender", "sex")), "issuingState": _find(src, ("issuer", "issuingState")),
                "mrz": _find(body, ("rawMrzString",))}, body


class Command(Service):
    local = True

    def __init__(self, spec: str):
        self.cmd = shlex.split(spec)
        self.name = "command:" + Path(self.cmd[0]).name if self.cmd else "command"

    def ready(self):
        return "" if self.cmd else "a program to run"

    def read(self, path):
        done = subprocess.run([*self.cmd, str(path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        body = json.loads(done.stdout or "{}")
        return {f: body.get(f) for f in [*FIELDS, "mrz"]}, body


def service(name: str) -> Service:
    if name.startswith("command:"):
        return Command(name.split(":", 1)[1])
    return {"truezone": TrueZone, "azure": Azure, "google": Google, "aws": Aws, "regula": Regula,
            "microblink": Microblink}[name]()


# --------------------------------------------------------------------------- the run

def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def run(folder: Path, names: list[str], out: Path, limit: int | None, prices: dict, dump_raw: bool, truth_file: Path | None):
    generated = generated_hashes(folder)
    truth_path = truth_file or (folder / "truth.json")
    if not truth_path.exists():
        raise SystemExit(f"no true values: {truth_path} (make a set with 'make', or pass --truth labels.json)")
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    real = not generated
    services = []
    for n in names:
        s = service(n)
        why = s.ready()
        if why:
            print(f"skipping {s.name}: needs {why}")
            continue
        if real and not s.local:
            print(f"skipping {s.name}: it is not on this machine, and these are not generated documents (no-cloud rule)")
            continue
        services.append(s)
    if not services:
        raise SystemExit("no service to run")
    items = sorted(truth)[:limit] if limit else sorted(truth)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, name in enumerate(items, 1):
        path = folder / name
        if not path.exists():
            continue
        data_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        for s in services:
            if not s.local and generated.get(name) != data_hash:
                print(f"  refused to send {name} to {s.name}: not a generated document (no-cloud rule)")
                continue
            started = time.monotonic()
            error, got, raw = "", {}, {}
            try:
                got, raw = s.read(path)
            except urllib.error.HTTPError as exc:
                error = f"HTTP {exc.code}"
            except Exception as exc:  # noqa: BLE001 - one service failing a document is a result too
                error = type(exc).__name__ + (f": {exc}"[:120] if not real else "")
            seconds = round(time.monotonic() - started, 2)
            marks = score(got, truth[name])
            row = {"document": name if not real else f"doc{i:04d}", "service": s.name, "seconds": seconds,
                   "error": error, "answered": any(got.get(f) for f in FIELDS), "marks": marks,
                   "fullyRight": bool(marks) and all(marks.values()),
                   "format": truth[name].get("format", ""), "variant": truth[name].get("variant", "")}
            if isinstance(s, TrueZone):
                row["needsReview"] = s.last.get("needsReview")
            if not real:
                row["got"] = {k: got.get(k) for k in FIELDS}
                if dump_raw:
                    (out / "raw").mkdir(exist_ok=True)
                    (out / "raw" / f"{s.name.replace(':', '_')}_{name}.json").write_text(
                        json.dumps(raw, default=str, indent=1)[:2_000_000], encoding="utf-8")
            rows.append(row)
        if i % 10 == 0:
            print(f"  {i}/{len(items)}", flush=True)
    with open(out / "results.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    report(rows, out, prices, real)
    return 0


def summary(rows: list[dict], prices: dict) -> list[dict]:
    out = []
    for name in sorted({r["service"] for r in rows}, key=lambda n: (n != "truezone", n)):
        rs = [r for r in rows if r["service"] == name]
        line = {"service": name, "documents": len(rs),
                "fullyRight": sum(r["fullyRight"] for r in rs), "noAnswer": sum(not r["answered"] for r in rs),
                "errors": sum(bool(r["error"]) for r in rs),
                "medianSeconds": statistics.median([r["seconds"] for r in rs]) if rs else None,
                "p90Seconds": _pct([r["seconds"] for r in rs], 0.9)}
        for f in FIELDS:
            marks = [r["marks"][f] for r in rs if f in r["marks"]]
            line[f] = round(100 * sum(marks) / len(marks), 1) if marks else None
        if any("needsReview" in r for r in rs):
            line["sentToReview"] = sum(bool(r.get("needsReview")) for r in rs)
            line["acceptedWrong"] = sum(1 for r in rs if r.get("needsReview") is False and not r["fullyRight"])
        line["pricePer1000"] = prices.get(name)
        out.append(line)
    return out


def report(rows: list[dict], out: Path, prices: dict, real: bool) -> None:
    lines = summary(rows, prices)
    cols = ["service", "documents", "fullyRight", "noAnswer", "errors", *FIELDS, "medianSeconds", "p90Seconds",
            "sentToReview", "acceptedWrong", "pricePer1000"]
    with open(out / "scores.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(lines)
    md = ["# Document reading benchmark", "",
          ("Real documents, local services only (right/wrong marks only)." if real else
           "Generated documents of made-up people (true values known). Field figures: % of documents with the field right."),
          "", "| service | docs | fully right | no answer | " + " | ".join(FIELDS) + " | median s | slowest 10% s | to review | accepted & wrong | per 1,000 |",
          "|" + "---|" * (len(FIELDS) + 9)]
    for l in lines:
        md.append(f"| {l['service']} | {l['documents']} | {l['fullyRight']} ({100 * l['fullyRight'] // max(1, l['documents'])}%) | "
                  f"{l['noAnswer']} | " + " | ".join("-" if l[f] is None else f"{l[f]}" for f in FIELDS)
                  + f" | {l['medianSeconds']} | {l['p90Seconds']} | {l.get('sentToReview', '-')} | {l.get('acceptedWrong', '-')}"
                  + f" | {l['pricePer1000'] if l['pricePer1000'] is not None else '-'} |")
    by_variant = {}
    for r in rows:
        by_variant.setdefault((r["service"], r.get("variant") or "-"), []).append(r["fullyRight"])
    if any(v != "-" for _, v in by_variant):
        md += ["", "Fully right by photo condition:", "", "| service | condition | docs | fully right |", "|---|---|---|---|"]
        for (s, v), marks in sorted(by_variant.items()):
            md.append(f"| {s} | {v} | {len(marks)} | {100 * sum(marks) // max(1, len(marks))}% |")
    (out / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make", help="draw documents of made-up people, with their true values")
    m.add_argument("--out", type=Path, required=True)
    m.add_argument("--per-format", type=int, default=40)
    m.add_argument("--formats", default="TD3,MRVA,MRVB,TD1,TD2")
    m.add_argument("--variants", default="clean,rot+4,blur,noise,glare,lowres,lowcontrast")
    m.add_argument("--seed", type=int, default=9000)
    r = sub.add_parser("run", help="read the documents with each service and score them")
    r.add_argument("folder", type=Path)
    r.add_argument("--services", default="truezone,azure,google,aws,regula,microblink")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--limit", type=int)
    r.add_argument("--truth", type=Path, help="true values of real documents: a labels.json (local services only)")
    r.add_argument("--price", action="append", default=[], metavar="SERVICE=USD",
                   help="price per 1,000 documents, for the report (e.g. aws=25)")
    r.add_argument("--dump-raw", action="store_true", help="keep each service's raw answer (generated documents only)")
    a = ap.parse_args()
    if a.cmd == "make":
        return make(a.out, a.per_format, a.formats.split(","), a.variants.split(","), a.seed)
    prices = {}
    for p in a.price:
        k, _, v = p.partition("=")
        prices[k.strip()] = float(v)
    return run(a.folder, [s.strip() for s in a.services.split(",") if s.strip()], a.out, a.limit, prices, a.dump_raw,
               a.truth)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
