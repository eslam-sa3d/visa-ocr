"""Which settings give the fastest answer per request on this machine, without reading worse.

Reads the same sample of documents once per setting, each setting in a fresh process, and prints for each: seconds per
document (mean, median, 90th percentile), and the reading results that must not get worse: MRZ read with every check digit
passing, accepted without review, and Arabic fields found. Counts only: no value from any document is printed.

  .venv/bin/python tools/speed_check.py ~/Development/visa-ocr-testdata/Passports [--sample 30] [--only current,cores]

The first document of each run is read once before timing (models loading). Pick the fastest setting whose results are
the same as "current", and set it in the deployment (deploy/production/visa-ocr.env).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp", ".pdf")
CORES = os.cpu_count() or 4

# name: (environment, what it tries)
SETTINGS = {
    "current": ({}, "the settings as shipped (the MRZ strip first, 5-second answer)"),
    "before-strip-first": ({"STRIP_FIRST": "0", "RESPONSE_DEADLINE_SECONDS": "110"},
                           "run 7's reading: the quick look first, no deadline"),
    "arabic-page-en-ar": ({"ARABIC_PAGE_LANGS": "en,ar"}, "an Arab state's page read in English and Arabic"),
    "2-cores": ({"PADDLE_CPU_THREADS": "2", "OMP_NUM_THREADS": "2", "QUICK_LOOK_PARALLEL": "0"},
                "PaddleOCR on 2 threads and no parallel quick look, as on a 2-CPU server (Docker --cpus 2 is the true test)"),
    "previous": ({"OCR_HANDOVER_SECONDS": "12", "PRINTED_FIELDS_SECONDS": "8",
                  "QUICK_LOOK_PARALLEL": "0", "MRZ_ONLY_NON_ARAB": "0"}, "the settings of run 3 (before the speed defaults)"),
    "work-1600": ({"WORK_MAX_SIDE": "1600"}, "current, but photos at 1600 px (tried: reads worse)"),
    "second-opinion-12s": ({"OCR_HANDOVER_SECONDS": "12"}, "current, but the second opinion up to 12 s"),
    "in-turn": ({"QUICK_LOOK_PARALLEL": "0"}, "PaddleOCR after the quick look, as before 2.0.0"),
    "fast": ({"PADDLE_CPU_THREADS": str(CORES), "WORK_MAX_SIDE": "1600", "PRINTED_FIELDS_SECONDS": "4",
              "OCR_HANDOVER_SECONDS": "6"}, "all cores, 1600 px, 4 s page re-read, 6 s second opinion"),
    "cores": ({"PADDLE_CPU_THREADS": str(CORES)}, f"PaddleOCR uses all {CORES} cores"),
    "onnx": ({"PADDLE_ENGINE": "onnxruntime"}, "PaddleOCR's models run by ONNX Runtime (tools/make_onnx_models.py first)"),
    "no-quick-look": ({"OCR_FAST_FIRST_SECONDS": "0"}, "PaddleOCR reads first, no quick look by the pair"),
    "quick-look-2s": ({"OCR_FAST_FIRST_SECONDS": "2"}, "a shorter quick look (2 s instead of 3 s)"),
    "both-languages": ({"PADDLE_ONE_LANGUAGE": "0"}, "every box read in English and Arabic (slower; for comparison)"),
}


def child(files: list[str]) -> None:
    """One run: read each file, print one JSON line per file (no values)."""
    import time
    os.environ.setdefault("READER_PROCESSES", "1")
    os.environ.setdefault("WARM_UP", "0")
    sys.path.insert(0, str(ROOT))
    from app import pipeline
    from app.engines import get_engine
    from app.review import Applicant
    from app.uploads import shrink_for_ocr
    engine = get_engine()
    for i, name in enumerate(files):
        data = shrink_for_ocr(Path(name).read_bytes())
        if i == 0:
            pipeline.run([data], None, Applicant(), engine)          # models load: not timed
        t = time.monotonic()
        try:
            status, res = pipeline.run([data], None, Applicant(), engine)
        except Exception as exc:  # noqa: BLE001
            status, res = "crash", {"code": type(exc).__name__}
        sec = time.monotonic() - t
        doc = res.get("document") or {}
        checks = doc.get("checks") or {}
        printed = ((res.get("printed") or {}).get("fields") or {}) if status == "done" else {}
        steps = res.get("timings") or {}
        from app.countries import is_arab_state
        arab = is_arab_state(str(doc.get("issuingState") or ""))
        path = ("strip" if "paddle.mrzStrip" in steps and "quickLook" not in steps and "paddle" not in steps
                else "fallback")
        print(json.dumps({"seconds": round(sec, 2), "status": status,
                          "checksPass": bool(checks) and all(checks.values()),
                          "accepted": status == "done" and res.get("needsReview") is False,
                          "arabic": sum(1 for k in printed if k.endswith("Arabic")),
                          # which way it was read and the time of each step: names and seconds only
                          "path": path + ("/arab" if arab else ""), "code": res.get("code") if status != "done" else None,
                          "steps": {k: v for k, v in steps.items() if isinstance(v, (int, float))}}), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--sample", type=int, default=30, help="documents to read per setting (default 30)")
    ap.add_argument("--only", help="comma-separated settings: " + ", ".join(SETTINGS))
    ap.add_argument("--steps", action="store_true", help="also show, per setting, the way each document was read and its slowest steps")
    ap.add_argument("--child", nargs="*", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.child is not None:
        child(a.child)
        return 0
    files = sorted(str(p) for p in a.folder.rglob("*") if p.suffix.lower() in IMAGE_TYPES)
    if not files:
        sys.exit(f"no images in {a.folder}")
    step = max(1, len(files) // a.sample)
    sample = files[::step][:a.sample]
    names = [n.strip() for n in a.only.split(",")] if a.only else list(SETTINGS)
    print(f"{len(sample)} documents, {CORES} cores. Each setting is read in a fresh process.\n")
    head = (f"{'setting':<18} {'mean s':>7} {'median':>7} {'p90':>7} {'max':>6} {'<=5 s':>6}  {'MRZ ok':>6} {'accepted':>8} "
            f"{'arabic':>6}  what it tries")
    print(head)
    print("-" * len(head))
    for name in names:
        env_add, what = SETTINGS[name]
        env = {**os.environ, **env_add}
        cmd = [sys.executable, str(Path(__file__).resolve()), str(a.folder), "--child", *sample]
        out = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=ROOT)       # noqa: S603
        rows = [json.loads(x) for x in out.stdout.splitlines() if x.startswith("{\"seconds\"")]
        if not rows:
            print(f"{name:<18} failed: {out.stderr.strip().splitlines()[-1] if out.stderr.strip() else 'no output'}")
            continue
        secs = sorted(r["seconds"] for r in rows)
        p90 = secs[min(len(secs) - 1, int(0.9 * len(secs)))]
        print(f"{name:<18} {statistics.mean(secs):>7.2f} {statistics.median(secs):>7.2f} {p90:>7.2f} {secs[-1]:>6.1f} "
              f"{sum(1 for x in secs if x <= 5.0):>6}  "
              f"{sum(r['checksPass'] for r in rows):>6} {sum(r['accepted'] for r in rows):>8} "
              f"{sum(r['arabic'] for r in rows):>6}  {what}", flush=True)
        if a.steps:
            by_path: dict = {}
            for r in rows:
                by_path.setdefault(r.get("path", "?"), []).append(r)
            for path, rs in sorted(by_path.items()):
                ps = sorted(r["seconds"] for r in rs)
                ok = sum(r["checksPass"] for r in rs)
                step_med = {}
                for r in rs:
                    for k, v in (r.get("steps") or {}).items():
                        step_med.setdefault(k, []).append(v)
                top = sorted(((statistics.median(v), k, len(v)) for k, v in step_med.items() if k != "total"), reverse=True)[:7]
                codes = {}
                for r in rs:
                    if r.get("code"):
                        codes[r["code"]] = codes.get(r["code"], 0) + 1
                print(f"   {path:<14} {len(rs):>3} docs, median {statistics.median(ps):.1f} s, max {ps[-1]:.1f} s, "
                      f"<=5 s {sum(1 for x in ps if x <= 5)}, MRZ ok {ok}" + (f", not read: {codes}" if codes else ""))
                print("      " + ", ".join(f"{k} {m:.2f}s ({n})" for m, k, n in top))
                misses = {k.split(".", 1)[1]: len(v) for k, v in step_med.items() if k.startswith("stripMiss.")}
                if misses:
                    print("      why the MRZ strip did not answer: " + ", ".join(f"{k} {n}" for k, n in sorted(misses.items())))
                rows_why = {k.split(".", 1)[1]: len(v) for k, v in step_med.items() if k.startswith("stripRows.")}
                if rows_why:
                    print("      where the row reader stopped: " + ", ".join(f"{k} {n}" for k, n in sorted(rows_why.items())))
                for r in rs:
                    if r["seconds"] > 5.0:          # each one over: its own steps, names and seconds only
                        own = sorted(((v, k) for k, v in (r.get("steps") or {}).items() if k != "total" and v >= 0.05),
                                     reverse=True)[:9]
                        print(f"      over 5 s ({r['seconds']:.1f} s): " + ", ".join(f"{k} {v:.2f}s" for v, k in own))
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
