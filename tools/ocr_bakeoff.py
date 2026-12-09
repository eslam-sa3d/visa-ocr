#!/usr/bin/env python3
"""Compare OCR model choices on the same confirmed real documents, and say which one is best for this service.

Each candidate is a set of models and settings. Every candidate reads the same folder (images plus the labels.json that
tools/read_folder.py --make-labels writes from the person-checked sheet) in its own process, through the production
pipeline, and is scored the way tools/accuracy_real.py scores it. One table compares them:

    accuracy:  documents fully right, accepted without review, accepted AND WRONG (must stay 0), Arabic fields, and
               the fields with no check digit (names), each with its 95% interval
    cost:      median and p95 seconds per document (the first, which loads the models, left out), peak memory

    # on the connected development machine, once: download the candidate PaddleOCR models
    .venv/bin/python tools/ocr_bakeoff.py fetch --into ~/Development/ocr-candidates

    # then, on the machine that holds the confirmed images (they never leave it)
    .venv/bin/python tools/ocr_bakeoff.py run /secure/specimens --out /secure/bakeoff \\
        --candidates-dir ~/Development/ocr-candidates [--tessdata-best DIR] [--python-rapidocr3 PY] [--limit 100]

Built-in candidates (one is skipped, with the reason, when what it needs is not there):
    current             the models and settings in use today (PP-OCRv5 mobile detection, English and Arabic readers)
    paddle-server-det   PP-OCRv5_server_det finds the text instead of the mobile detector
    paddle-server-en    PP-OCRv5_server_rec reads the Latin text instead of en_PP-OCRv5_mobile_rec
    paddle-server-both  both of the above
    tessdata-best       Tesseract's tessdata_best ara + eng for the Arabic and English second reader (--tessdata-best DIR)
    rapidocr-3          the second reader from rapidocr 3.x: --python-rapidocr3 names the python of a second environment
                        that has it installed instead of rapidocr-onnxruntime 1.2.3
    form                the current models, with the applicant's form fields sent (what the portal will send)

More candidates (a fine-tuned Arabic reader, for example) go in a JSON file given with --config:

    [{"name": "arabic-ft-2027-01", "models": {"arabic_PP-OCRv5_mobile_rec": "/train/out/ar_rec_ft"},
      "env": {"PADDLE_ONE_LANGUAGE_SCORE": "0.9"}}]

"models" maps a model id of models/manifest.json to a model folder, or to a model name inside --candidates-dir.

Results (no personal data: counts, rates and file names only) go to --out: one <candidate>.json each, compare.md and
compare.csv. Best is chosen by: no document accepted and wrong; then most documents fully right; then most accepted
without review; then the faster. A model that wins here goes into production only through the normal route
(training/register_model.py, signed manifest, golden-set gate).
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SERVER = {"det": "PP-OCRv5_server_det", "en": "PP-OCRv5_server_rec"}
MOBILE = {"det": "PP-OCRv5_mobile_det", "en": "en_PP-OCRv5_mobile_rec", "ar": "arabic_PP-OCRv5_mobile_rec"}
NAME_FIELDS = ("surname", "givenNames", "nameArabic", "surnameArabic", "nationality", "sex")
# Settings that would make a candidate check signatures it cannot have: the bake-off manifests are not signed.
_DROP_ENV = ("MANIFEST_PUBLIC_KEY_FILE", "MANIFEST_HMAC_KEY", "MANIFEST_HMAC_KEY_FILE", "MANIFEST_SIGNING_KEY_FILE",
             "MANIFEST_STATE_FILE", "PRODUCTION")


def builtin(a) -> list[dict]:
    cands = a.candidates_dir
    out = [{"name": "current"},
           {"name": "paddle-server-det", "models": {MOBILE["det"]: SERVER["det"]}},
           {"name": "paddle-server-en", "models": {MOBILE["en"]: SERVER["en"]}},
           {"name": "paddle-server-both", "models": {MOBILE["det"]: SERVER["det"], MOBILE["en"]: SERVER["en"]}},
           {"name": "tessdata-best", "env": {"TESSDATA_PREFIX": str(a.tessdata_best)} if a.tessdata_best else None,
            "needs": None if a.tessdata_best else "--tessdata-best DIR (ara.traineddata and eng.traineddata from tessdata_best)"},
           {"name": "rapidocr-3", "python": str(a.python_rapidocr3) if a.python_rapidocr3 else None,
            "needs": None if a.python_rapidocr3 else "--python-rapidocr3 PY (an environment with rapidocr 3.x)"},
           {"name": "form", "with_form": True}]
    for c in out:
        if c.get("models") and not cands:
            c["needs"] = "--candidates-dir (run the fetch step first)"
    return out


# ---------------------------------------------------------------- one candidate's models folder

def models_for(candidate: dict, base: Path, candidates_dir: Path | None, work: Path) -> Path:
    """A models folder for this candidate: a copy of the base folder's files, with the named models swapped, and a manifest
    whose checksums are computed here (so the registry verifies every model as in production, without the release key).
    Copied, not linked: the registry refuses a model folder that resolves outside the models folder."""
    from app.model_registry import dir_sha256
    swaps = candidate.get("models") or {}
    if not swaps:
        return base
    folder = work / candidate["name"]
    folder.mkdir(parents=True)
    for item in base.iterdir():
        if item.name != "manifest.json":
            if item.is_dir():
                shutil.copytree(item, folder / item.name)
            else:
                shutil.copy2(item, folder / item.name)
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    ids = {m["id"] for m in manifest["models"]}
    for old, new in swaps.items():
        if old not in ids:
            raise SystemExit(f"{candidate['name']}: no model {old!r} in {base / 'manifest.json'}")
        src = Path(new).expanduser()
        if not src.is_dir():
            src = (candidates_dir or Path("/nonexistent")) / new
        if not src.is_dir():
            raise SystemExit(f"{candidate['name']}: model folder {new!r} not found (run the fetch step, or give a path)")
        name = src.name
        if not (folder / name).exists():
            shutil.copytree(src, folder / name)
        for m in manifest["models"]:
            if m["id"] == old:
                # a model name, or a folder named after an official model (the fetch step's), is that architecture;
                # any other folder (a fine-tuned model) keeps the architecture of the model it replaces
                official = re.fullmatch(r"(?:[a-z]+_)?PP-OCRv\d_(?:server|mobile)_(?:det|rec)", name)
                arch = new if not Path(new).expanduser().is_dir() else name if official else (m.get("arch") or old)
                m.update(id=name, path=name, arch=arch, sha256=None, source=f"bake-off candidate {candidate['name']}")
    for m in manifest["models"]:
        m["sha256"] = dir_sha256(folder / m["path"]) if (folder / m["path"]).is_dir() else m.get("sha256")
    manifest.pop("signature", None)
    manifest.pop("ed25519", None)
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


# ---------------------------------------------------------------- child: read and score

def _peak_mb() -> float:
    import resource
    scale = 1 if sys.platform == "darwin" else 1024             # bytes on macOS, KiB on Linux
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
    kids = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale
    return round(max(own, kids) / 1e6, 1)


def one(a) -> int:
    """Read and score in this process (started by `run` with the candidate's settings in its environment)."""
    sys.path.insert(0, str(ROOT / "tools"))
    import accuracy_real
    from app import pipeline
    seconds: list[float] = []
    real_run = pipeline.run

    def timed(*args, **kw):
        t = time.perf_counter()
        try:
            return real_run(*args, **kw)
        finally:
            seconds.append(time.perf_counter() - t)
    pipeline.run = timed
    labels = a.labels
    if a.limit:
        all_labels = json.loads(a.labels.read_text(encoding="utf-8"))
        labels = a.out.with_suffix(".labels.json")
        fd = os.open(labels, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(dict(sorted(all_labels.items())[:a.limit]), fh)
    try:
        report = accuracy_real.run(a.folder, a.engine, a.with_form, labels)
    finally:
        if a.limit:
            labels.unlink(missing_ok=True)
    timed_docs = seconds[1:] or seconds                          # the first read also loads the models
    report["cost"] = {"medianSeconds": round(statistics.median(timed_docs), 2) if timed_docs else None,
                      "p95Seconds": round(sorted(timed_docs)[max(0, round(0.95 * len(timed_docs)) - 1)], 2) if timed_docs else None,
                      "firstSeconds": round(seconds[0], 2) if seconds else None, "peakMemoryMb": _peak_mb()}
    a.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


# ---------------------------------------------------------------- parent: every candidate, then the table

def row(name: str, r: dict) -> dict:
    def pct(k, n):
        return round(100 * k / n, 1) if n else None
    names = [r["fields"][f] for f in NAME_FIELDS if f in r.get("fields", {})]
    n_tot, n_ok = sum(v["total"] for v in names), sum(v["correct"] for v in names)
    ar = r.get("arabicFields") or {}
    full = r.get("documentsFullyCorrect") or {}
    return {"candidate": name, "documents": r["documents"],
            "fullyRightPct": pct(full.get("correct", 0), full.get("of", 0)), "fullyRightCi95": full.get("ci95"),
            "acceptedPct": pct(r["acceptedWithoutReview"], r["documents"]),
            "acceptedWrong": len(r.get("wronglyAccepted") or []),
            "namesPct": pct(n_ok, n_tot), "arabicPct": pct(ar.get("correct", 0), ar.get("total", 0)),
            "unread": len(r.get("unread") or []),
            "medianSeconds": r["cost"]["medianSeconds"], "p95Seconds": r["cost"]["p95Seconds"],
            "peakMemoryMb": r["cost"]["peakMemoryMb"]}


def best(rows: list[dict]) -> dict | None:
    safe = [x for x in rows if x["acceptedWrong"] == 0 and x["candidate"] != "form"]   # form: the same models, not a choice
    if not safe:
        return None
    return max(safe, key=lambda x: (x["fullyRightPct"] or 0, x["acceptedPct"] or 0, -(x["medianSeconds"] or 1e9)))


def table(rows: list[dict], skipped: list[tuple[str, str]], failed: list[tuple[str, str]]) -> str:
    def f(v, suffix=""):
        return "-" if v is None else f"{v}{suffix}"
    out = ["# OCR model bake-off", "",
           "| Candidate | Docs | Fully right | Accepted w/o review | **Accepted & wrong** | Names | Arabic fields | Unread "
           "| Median s | p95 s | Peak MB |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for x in rows:
        ci = x["fullyRightCi95"]
        ci_txt = f" ({ci[0] * 100:.1f}-{ci[1] * 100:.1f})" if ci else ""
        out.append(f"| {x['candidate']} | {x['documents']} | {f(x['fullyRightPct'], '%')}{ci_txt} | {f(x['acceptedPct'], '%')} "
                   f"| **{x['acceptedWrong']}** | {f(x['namesPct'], '%')} | {f(x['arabicPct'], '%')} | {x['unread']} "
                   f"| {f(x['medianSeconds'])} | {f(x['p95Seconds'])} | {f(x['peakMemoryMb'])} |")
    win = best(rows)
    out += ["", "**Best:** " + (f"`{win['candidate']}`" if win else "none: every candidate accepted a wrong value") +
            " among the model choices (no document accepted and wrong; then most fully right; then most accepted without review;"
            " then the faster).",
            "", "Overlapping intervals mean the difference is not proven: confirm more documents before switching. "
            "`form` is the current models with the applicant's form sent; compare it with `current` for the gain the portal brings."]
    if skipped:
        out += ["", "Skipped:"] + [f"- `{n}`: needs {why}" for n, why in skipped]
    if failed:
        out += ["", "Failed:"] + [f"- `{n}`: {why}" for n, why in failed]
    return "\n".join(out) + "\n"


def run(a) -> int:
    folder, outdir = a.folder.resolve(), a.out.resolve()
    labels = (a.labels or folder / "labels.json").resolve()
    if not labels.is_file():
        raise SystemExit(f"{labels} not found: confirm the sheet and run tools/read_folder.py --make-labels first")
    if outdir == ROOT or ROOT in outdir.parents:
        raise SystemExit("--out must be outside the repository (the results name your documents)")
    outdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    cands = builtin(a) + (json.loads(a.config.read_text(encoding="utf-8")) if a.config else [])
    if a.only:
        wanted = set(a.only.split(","))
        cands = [c for c in cands if c["name"] in wanted]
    base = Path(os.environ.get("MODELS_DIR", ROOT / "models")).resolve()
    rows, skipped, failed = [], [], []
    with tempfile.TemporaryDirectory(prefix="ocr-bakeoff-") as work:
        for c in cands:
            if c.get("needs"):
                skipped.append((c["name"], c["needs"]))
                continue
            try:
                models = models_for(c, base, a.candidates_dir, Path(work))
            except SystemExit as exc:
                failed.append((c["name"], str(exc)))
                continue
            env = {k: v for k, v in os.environ.items() if k not in _DROP_ENV}
            env.update(MODELS_DIR=str(models), **(c.get("env") or {}))
            result = outdir / f"{c['name']}.json"
            cmd = [c.get("python") or sys.executable, str(Path(__file__).resolve()), "_one", str(folder), "--labels", str(labels),
                   "--out", str(result)] + (["--engine", a.engine] if a.engine else []) \
                + (["--with-form"] if c.get("with_form") else []) + (["--limit", str(a.limit)] if a.limit else [])
            print(f"== {c['name']}", flush=True)
            done = subprocess.run(cmd, env=env, cwd=ROOT)
            if done.returncode != 0 or not result.is_file():
                failed.append((c["name"], f"the reading process ended with code {done.returncode}"))
                continue
            rows.append(row(c["name"], json.loads(result.read_text(encoding="utf-8"))))
    text = table(rows, skipped, failed)
    (outdir / "compare.md").write_text(text, encoding="utf-8")
    if rows:
        with open(outdir / "compare.csv", "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=[k for k in rows[0] if k != "fullyRightCi95"], extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
    print(text)
    return 0 if rows else 1


def fetch(a) -> int:
    """Download the PaddleOCR candidate models into a folder (connected machine; the folder then travels with the rest)."""
    import paddleocr
    a.into.mkdir(parents=True, exist_ok=True)
    cache = Path.home() / ".paddlex" / "official_models"
    for name, cls in ((SERVER["det"], "TextDetection"), (SERVER["en"], "TextRecognition")):
        print(f"downloading {name} ...", flush=True)
        getattr(paddleocr, cls)(model_name=name)
        src = cache / name
        if not src.is_dir():
            raise SystemExit(f"expected {src} after the download; check PaddleOCR's model cache location")
        dst = a.into / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".cache", ".DS_Store"))
        print(f"  {dst}")
    print("Tesseract tessdata_best: download ara.traineddata and eng.traineddata from github.com/tesseract-ocr/tessdata_best "
          "into a folder of their own and pass it as --tessdata-best.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download candidate PaddleOCR models (connected machine)")
    f.add_argument("--into", type=Path, required=True)
    r = sub.add_parser("run", help="read the folder with every candidate and compare")
    r.add_argument("folder", type=Path)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--labels", type=Path, default=None, help="default: labels.json in the folder")
    r.add_argument("--candidates-dir", type=Path, default=None, help="where the fetch step put the candidate models")
    r.add_argument("--tessdata-best", type=Path, default=None)
    r.add_argument("--python-rapidocr3", type=Path, default=None)
    r.add_argument("--config", type=Path, default=None, help="JSON list of more candidates")
    r.add_argument("--only", default="", help="comma-separated candidate names")
    r.add_argument("--engine", default=None, help="engine name (default: OCR_ENGINE, as in production)")
    r.add_argument("--limit", type=int, default=0, help="read only the first N labelled documents (a quick trial)")
    o = sub.add_parser("_one")
    o.add_argument("folder", type=Path)
    o.add_argument("--labels", type=Path, required=True)
    o.add_argument("--out", type=Path, required=True)
    o.add_argument("--engine", default=None)
    o.add_argument("--with-form", action="store_true")
    o.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    return {"fetch": fetch, "run": run, "_one": one}[a.cmd](a)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
