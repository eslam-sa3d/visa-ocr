#!/usr/bin/env python3
"""Measure the face comparison: false match rate (FMR) and false non-match rate (FNMR) at each threshold, on a labelled set
of pairs, and the thresholds to set for a chosen FMR (compliance matrix 4.4 to 4.6).

    python tools/face_benchmark.py --pairs pairs.csv --out face-benchmark.json --report docs/FACE_MATCH_BENCHMARK.md

pairs.csv has three columns and a header: document,photo,same
    document  a passport data page image (path, relative to the CSV's folder)
    photo     a personal photo
    same      1 when both show the same person (a mated pair), 0 when not (a non-mated pair)

Method (ISO/IEC 19795-1 terms):
- Each pair is compared once, offline, with the service's own code (app/face_match.py); no server is needed.
- A pair where no face is found on either image is a failure to acquire (FTA). It is counted apart and left out of FMR and
  FNMR, which is how the standard separates the two; a high FTA is a finding in itself.
- FMR(t) = non-mated pairs scoring >= t / non-mated pairs; FNMR(t) = mated pairs scoring < t / mated pairs.
- Each rate has a 95% confidence interval (Wilson). With n non-mated pairs and no false match, the upper bound is about
  3/n: to claim an FMR of 0.1% the set needs several thousand non-mated pairs.
- The match threshold is the lowest t whose FMR is at most --target-fmr; the no-match threshold the highest t whose FNMR is
  at most --target-fnmr. Scores between them go to a person.

The output holds counts, rates and thresholds only: no names, numbers or images from the documents. Run it on the machine
that holds the labelled set (the development Mac or the secured training host), never copy the set elsewhere.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (c - r) / d), min(1.0, (c + r) / d))


def rates(mated: list[float], non_mated: list[float], t: float) -> dict:
    fm = sum(1 for s in non_mated if s >= t)
    fnm = sum(1 for s in mated if s < t)
    return {"threshold": round(t, 3),
            "fmr": fm / len(non_mated) if non_mated else None, "fmrCI95": wilson(fm, len(non_mated)),
            "fnmr": fnm / len(mated) if mated else None, "fnmrCI95": wilson(fnm, len(mated)),
            "falseMatches": fm, "falseNonMatches": fnm}


def analyse(mated: list[float], non_mated: list[float], fta: dict, target_fmr: float, target_fnmr: float) -> dict:
    grid = [round(-0.2 + i * 0.01, 2) for i in range(101)]          # -0.20 to 0.80
    table = [rates(mated, non_mated, t) for t in grid]
    accept = next((r["threshold"] for r in table if r["fmr"] is not None and r["fmr"] <= target_fmr), None)
    reject = None
    for r in table:
        if r["fnmr"] is not None and r["fnmr"] <= target_fnmr:
            reject = r["threshold"]
    if accept is not None and reject is not None and reject > accept:
        reject = accept
    eer = min(table, key=lambda r: abs((r["fmr"] or 0) - (r["fnmr"] or 0))) if mated and non_mated else None
    return {"pairs": {"mated": len(mated), "nonMated": len(non_mated)}, "failureToAcquire": fta,
            "targets": {"fmr": target_fmr, "fnmr": target_fnmr},
            "suggested": {"FACE_MATCH_ACCEPT": accept, "FACE_MATCH_REJECT": reject},
            "atSuggested": {"accept": rates(mated, non_mated, accept) if accept is not None else None,
                            "reject": rates(mated, non_mated, reject) if reject is not None else None},
            "equalErrorRate": {"threshold": eer["threshold"], "rate": eer["fmr"]} if eer else None,
            "table": table}


def report_markdown(result: dict, model: str) -> str:
    p, s = result["pairs"], result["suggested"]
    lines = ["# Face comparison benchmark", "",
             f"Model: {model}. Pairs: {p['mated']} mated, {p['nonMated']} non-mated. "
             f"Failures to acquire (no face found): {result['failureToAcquire']}.", "",
             "Method: ISO/IEC 19795-1 rates per threshold, 95% Wilson intervals; failures to acquire are counted apart "
             "(tools/face_benchmark.py).", "",
             f"Suggested thresholds for FMR at most {result['targets']['fmr']} and FNMR at most {result['targets']['fnmr']}: "
             f"FACE_MATCH_ACCEPT={s['FACE_MATCH_ACCEPT']}, FACE_MATCH_REJECT={s['FACE_MATCH_REJECT']}.", "",
             "| Threshold | FMR | FMR 95% CI | FNMR | FNMR 95% CI |", "| --- | --- | --- | --- | --- |"]
    for r in result["table"]:
        if round(r["threshold"] * 100) % 5 == 0:
            f = "n/a" if r["fmr"] is None else f"{r['fmr']:.4f}"
            n = "n/a" if r["fnmr"] is None else f"{r['fnmr']:.4f}"
            lines.append(f"| {r['threshold']:.2f} | {f} | {r['fmrCI95'][0]:.4f}-{r['fmrCI95'][1]:.4f} | {n} | "
                         f"{r['fnmrCI95'][0]:.4f}-{r['fnmrCI95'][1]:.4f} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="FMR and FNMR of the face comparison on labelled pairs", allow_abbrev=False)
    ap.add_argument("--pairs", required=True, help="CSV with document,photo,same")
    ap.add_argument("--target-fmr", type=float, default=0.001)
    ap.add_argument("--target-fnmr", type=float, default=0.05)
    ap.add_argument("--out", help="write the full result as JSON")
    ap.add_argument("--report", help="write a short Markdown report")
    a = ap.parse_args(argv)
    from app import face_match
    base = Path(a.pairs).resolve().parent
    mated: list[float] = []
    non_mated: list[float] = []
    fta: dict[str, int] = {}
    times: list[float] = []
    with open(a.pairs, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            doc, photo = (base / row["document"]).read_bytes(), (base / row["photo"]).read_bytes()
            got = face_match.similarity(doc, photo)
            times.append(got["seconds"])
            if got["similarity"] is None:
                for reason in got["reasons"]:
                    fta[reason] = fta.get(reason, 0) + 1
                continue
            (mated if str(row["same"]).strip() in ("1", "true", "yes") else non_mated).append(got["similarity"])
    result = analyse(mated, non_mated, fta, a.target_fmr, a.target_fnmr)
    if times:
        ordered = sorted(times)
        result["seconds"] = {"average": round(sum(times) / len(times), 3), "p95": ordered[max(0, -(-len(ordered) * 95 // 100) - 1)]}
    result["model"] = face_match.MODEL
    print(json.dumps({k: v for k, v in result.items() if k != "table"}, indent=2))
    if a.out:
        Path(a.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    if a.report:
        Path(a.report).write_text(report_markdown(result, face_match.MODEL), encoding="utf-8")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
