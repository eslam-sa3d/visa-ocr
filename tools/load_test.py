"""Concurrent load test against a running server: crashes, wrong answers, and the average and 95th percentile response
time of each call the compliance matrix asks about (5.3 OCR, 5.4 MRZ, 5.5 photo check, 5.6 face comparison).

  # one call
  python tools/load_test.py --url https://ocr.internal --call ocr --image page.png --expect-surname ERIKSSON -n 200 -c 16
  # a mix, the share of each call by weight
  python tools/load_test.py --url https://ocr.internal --mix ocr=6,passport=2,photo=3,face=1 \\
      --image page.png --photo me.jpg --expect-surname ERIKSSON -n 1000 -c 64 --json load.json
  # the go-live test: many different pages, judged against the agreed target (exit code 1 when it is missed)
  python tools/load_test.py --url https://ocr.internal --call ocr --images pages/ -n 500 -c 16 \\
      --target-median 2 --target-p95 6 --json load.json

Calls:
  ocr       POST /v1/documents/extract; the call answers with the result (or 504 timed_out)
  passport  POST /v1/passports/extract (MRZ only), followed the same way
  mrz       POST /v1/mrz/parse with the MRZ lines of --mrz-file (text only, no image)
  photo     POST /v1/photos/check with --photo
  face      POST /v1/faces/compare with --image (the passport page) and --photo
--images DIR sends the JPEG, PNG and WebP files of DIR in turn (one file per request), so the readers see the variety of
real uploads instead of one page again and again. --target-median / --target-p95 (seconds, per call) and --max-failed
(share of requests not answered "ok", default 0.01) make the run a pass or fail: the summary says which target was missed
and the exit code is 1.
Response time is from the upload to the final answer, waiting in the queue included.
Set VISA_OCR_API_KEY (or --key-file PATH) when the server has API keys. Use generated or specimen documents only:
--make-sample DIR writes a generated passport page for the cluster job (deploy/openshift/load-test.yaml). The tool uses
the standard library only, so it runs inside the service image.
"""
import sys
import keyarg  # noqa: E402 - tools/keyarg.py, beside this file
import argparse
import concurrent.futures as cf
import json
import random
import ssl
import statistics
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter, defaultdict
from pathlib import Path

CALLS = ("ocr", "passport", "mrz", "photo", "face")
_ctx: ssl.SSLContext | None = None      # set by --ca (the cluster's service CA) or the system's trust store


class Answer:
    """The status code and JSON body of one call (standard library only, so the tool runs inside the service image)."""

    def __init__(self, status: int, body: bytes) -> None:
        self.status_code = status
        self._body = body

    def json(self):
        return json.loads(self._body or b"{}")


def _send(method: str, url: str, headers: dict, body: bytes | None = None, timeout: float = 60) -> Answer:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ctx) as r:  # noqa: S310 - the URL is the operator's
            return Answer(r.status, r.read())
    except urllib.error.HTTPError as exc:
        return Answer(exc.code, exc.read())


def _multipart(fields: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for name, filename, data, ctype in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                     f"Content-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n")
    return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def post_files(url, fields, headers, timeout=60) -> Answer:
    body, ctype = _multipart(fields)
    return _send("POST", url, {**headers, "Content-Type": ctype}, body, timeout)


def _follow(a, h, r, t):
    # the upload answers with the result (200), or 504 timed_out when the reading did not finish in time
    if r.status_code == 504:
        return "timeout"
    if r.status_code != 200:
        return "http_%d" % r.status_code
    j = r.json()
    if j["status"] == "done":
        if not a.expect_surname:
            return "ok"
        return "ok" if j["result"]["document"].get("surname") == a.expect_surname else "WRONG"
    return "failed:" + j["error"]["code"]


_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}


def load_images(folder: Path) -> list[tuple[str, bytes, str]]:
    """(name, bytes, content type) of every JPEG, PNG and WebP file under folder, in a stable order."""
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in _IMAGE_TYPES)
    return [(p.name, p.read_bytes(), _IMAGE_TYPES[p.suffix.lower()]) for p in files]


def one(a, call, data, i=0):
    h = {"X-API-Key": a.api_key} if a.api_key else {}
    if data.get("pages"):
        name, page, ctype = data["pages"][i % len(data["pages"])]
        data = {**data, "image": page, "image_name": name, "image_type": ctype}
    t = time.time()
    try:
        if call in ("ocr", "passport"):
            path = "/v1/documents/extract" if call == "ocr" else "/v1/passports/extract"
            r = post_files(a.url + path, [("files", data.get("image_name", "page.jpg"), data["image"],
                                           data.get("image_type", "image/jpeg"))], h, timeout=a.timeout)
            outcome = _follow(a, h, r, t)
        elif call == "mrz":
            r = _send("POST", a.url + "/v1/mrz/parse", {**h, "Content-Type": "application/json"},
                      json.dumps({"lines": data["mrz"]}).encode())
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
        elif call == "photo":
            r = post_files(a.url + "/v1/photos/check", [("file", "me.jpg", data["photo"], "image/jpeg")], h)
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
        else:
            r = post_files(a.url + "/v1/faces/compare", [("document", data.get("image_name", "page.jpg"), data["image"],
                                                          data.get("image_type", "image/jpeg")),
                                                         ("photo", "me.jpg", data["photo"], "image/jpeg")], h)
            outcome = "ok" if r.status_code == 200 else "http_%d" % r.status_code
    except (OSError, ValueError, KeyError) as exc:
        outcome = "error:" + type(exc).__name__
    return call, outcome, time.time() - t


def make_sample(folder: Path, seed: int = 6) -> dict:
    """A generated passport page (made-up holder, valid check digits) for a load test where no real document may go:
    page.jpg, page.mrz.txt and page.surname.txt. Run it on the build host (it needs the tools folder and Pillow)."""
    import io
    import sys
    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent)]
    import accuracy_matrix as A
    import make_scenarios as M
    lines, truth = A.build("TD3", **A.rnd_case(random.Random(seed), "TD3"))
    img = M.draw_document({"lines": lines, "label": "TD3 TEST"})
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=90)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "page.jpg").write_bytes(buf.getvalue())
    (folder / "page.mrz.txt").write_text("\n".join(lines) + "\n", encoding="ascii")
    (folder / "page.surname.txt").write_text(truth["surname"], encoding="ascii")
    return {"lines": lines, "surname": truth["surname"]}


def summary(results):
    """Per call: count, outcomes, average, median, 95th percentile and slowest, in seconds."""
    by = defaultdict(list)
    for call, outcome, secs in results:
        by[call].append((outcome, secs))
    out = {}
    for call, rows in by.items():
        lat = sorted(s for _, s in rows)
        p95 = lat[max(0, -(-len(lat) * 95 // 100) - 1)]
        out[call] = {"count": len(rows), "outcomes": dict(Counter(o for o, _ in rows)),
                     "average": round(statistics.fmean(lat), 3), "median": round(statistics.median(lat), 3),
                     "p95": round(p95, 3), "max": round(lat[-1], 3)}
    return out


def judge(report: dict, target_median: float | None, target_p95: float | None, max_failed: float) -> list[str]:
    """The targets each call missed, in words; empty when the run passes."""
    missed = []
    for call, s in report["calls"].items():
        failed = 1 - s["outcomes"].get("ok", 0) / s["count"]
        if "WRONG" in s["outcomes"]:
            missed.append(f"{call}: {s['outcomes']['WRONG']} wrong answer(s)")
        if failed > max_failed:
            missed.append(f"{call}: {failed:.1%} not answered ok (limit {max_failed:.1%})")
        if target_median is not None and s["median"] > target_median:
            missed.append(f"{call}: median {s['median']:.2f}s over {target_median:g}s")
        if target_p95 is not None and s["p95"] > target_p95:
            missed.append(f"{call}: p95 {s['p95']:.2f}s over {target_p95:g}s")
    return missed


def parse_mix(text):
    mix = {}
    for part in (text or "").split(","):
        if part.strip():
            name, _, weight = part.partition("=")
            if name.strip() not in CALLS:
                raise SystemExit(f"unknown call {name!r}; choose from {', '.join(CALLS)}")
            mix[name.strip()] = float(weight or 1)
    return mix


def main(argv=None):
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--call", choices=CALLS, default="ocr")
    p.add_argument("--mix", help="several calls by weight, for example ocr=6,photo=3,face=1")
    p.add_argument("--image", help="a document page (ocr, passport, face)")
    p.add_argument("--images", type=Path, metavar="DIR", help="send the pages in DIR in turn instead of one --image")
    p.add_argument("--target-median", type=float, metavar="SECONDS", help="fail when a call's median is slower")
    p.add_argument("--target-p95", type=float, metavar="SECONDS", help="fail when a call's 95th percentile is slower")
    p.add_argument("--max-failed", type=float, default=0.01, help="fail when more than this share is not ok (0.01)")
    p.add_argument("--photo", help="a personal photo (photo, face)")
    p.add_argument("--mrz-file", help="a text file with the MRZ lines (mrz)")
    p.add_argument("--expect-surname", default="", help="the surname every OCR answer must give; @FILE reads it from a file")
    p.add_argument("-n", type=int, default=40)
    p.add_argument("-c", type=int, default=8)
    p.add_argument("--timeout", type=int, default=180)
    p.add_argument("--json", help="also write the summary to this file")
    p.add_argument("--ca", help="CA bundle to trust (in the cluster: the service CA, mounted from a ConfigMap)")
    p.add_argument("--make-sample", type=Path, metavar="DIR",
                   help="only write a generated passport page and its MRZ into DIR, for the cluster job, and stop")
    keyarg.add(p, dest="api_key")
    a = p.parse_args(argv)
    if a.make_sample:
        made = make_sample(a.make_sample)
        print(f"wrote {a.make_sample}/page.jpg, page.mrz.txt, page.surname.txt (surname {made['surname']})")
        return made
    global _ctx
    _ctx = ssl.create_default_context(cafile=a.ca) if a.ca else None
    if a.expect_surname.startswith("@"):
        a.expect_surname = Path(a.expect_surname[1:]).read_text(encoding="ascii").strip()
    mix = parse_mix(a.mix) or {a.call: 1.0}
    data = {"image": open(a.image, "rb").read() if a.image else b"",
            "photo": open(a.photo, "rb").read() if a.photo else b"",
            "mrz": [ln.strip() for ln in open(a.mrz_file, encoding="utf-8") if ln.strip()] if a.mrz_file else []}
    if a.images:
        data["pages"] = load_images(a.images)
        if not data["pages"]:
            raise SystemExit(f"no JPEG, PNG or WebP file in {a.images}")
        data["image"] = data["pages"][0][1]
        if a.expect_surname:
            raise SystemExit("--expect-surname checks one page; it cannot be used with --images")
    need = {"ocr": "image", "passport": "image", "face": "image", "photo": "photo", "mrz": "mrz"}
    for call in mix:
        if not data[need[call]] or (call == "face" and not data["photo"]):
            raise SystemExit(f"--{need[call].replace('mrz', 'mrz-file')} is needed for the {call} call")
    rng = random.Random(7)
    plan = rng.choices(list(mix), weights=list(mix.values()), k=a.n)
    started = time.time()
    with cf.ThreadPoolExecutor(a.c) as ex:
        results = list(ex.map(lambda job: one(a, job[1], data, job[0]), enumerate(plan)))
    took = time.time() - started
    report = {"clients": a.c, "requests": a.n, "seconds": round(took, 1),
              "perMinute": round(a.n * 60 / took, 1) if took else None, "calls": summary(results)}
    if a.images:
        report["distinctPages"] = len(data["pages"])
    report["missed"] = judge(report, a.target_median, a.target_p95, a.max_failed)
    report["passed"] = not report["missed"]
    for call, s in report["calls"].items():
        print(f"{call:9s} n={s['count']:<5d} avg {s['average']:.2f}s  p50 {s['median']:.2f}s  p95 {s['p95']:.2f}s  "
              f"max {s['max']:.2f}s  {s['outcomes']}")
    print(f"{a.n} requests in {report['seconds']} s with {a.c} clients ({report['perMinute']} a minute)")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    print("PASS" if report["passed"] else "FAIL: " + "; ".join(report["missed"]))
    return report


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    _report = main()
    sys.exit(0 if not isinstance(_report, dict) or _report.get("passed", True) else 1)
