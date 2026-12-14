#!/usr/bin/env python3
"""Accuracy gate on the frozen golden set (golden/): fails when the reader gets worse than the recorded baseline.

    python tools/golden_gate.py                     # read golden/, compare with golden/baseline.json, exit 1 on a drop
    python tools/golden_gate.py --update-baseline   # read golden/ and record the result as the new baseline
    python tools/golden_gate.py --json out.json     # also keep the full report

What it measures on every document, as production reads it (each document is sent to its own endpoint's hint):
  - per-field accuracy and character error rate (CER), and the CER over all fields;
  - documents fully correct (exact match on every field) and documents not read;
  - false accepts: a field accepted without review that is wrong. Any false accept fails the gate, whatever the baseline.

A drop is judged against the baseline with a small allowance, because the reader works against a deadline and a slower
machine can lose a read near the limit (the allowances are below and in the baseline file). Change the baseline only on
purpose, with the reason in the commit message: --update-baseline after a change that is meant to move the figures.
The golden set is generated (tools/make_golden.py): it guards against regressions. It is not an accuracy claim on real
documents; tools/accuracy_real.py does that on a set a person has confirmed.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))

GOLDEN = ROOT / "golden"
ALLOW = {"documents": 2, "fieldAccuracy": 0.03, "cer": 0.005}


def compare(now: dict, base: dict, allow: dict | None = None) -> list[str]:
    """The reasons the run is worse than the baseline; empty when it passes."""
    allow = {**ALLOW, **(base.get("allow") or {}), **(allow or {})}
    out = []
    if now["wronglyAccepted"]:
        fields = sorted({w["field"] for w in now["wronglyAccepted"]})
        out.append(f"{len(now['wronglyAccepted'])} wrong field(s) accepted without review ({', '.join(fields)})")
    if now["documentsCorrect"] < base["documentsCorrect"] - allow["documents"]:
        out.append(f"documents fully correct {now['documentsCorrect']} < baseline {base['documentsCorrect']} - {allow['documents']}")
    if len(now["unread"]) > base["unread"] + allow["documents"]:
        out.append(f"documents not read {len(now['unread'])} > baseline {base['unread']} + {allow['documents']}")
    if now["cer"] > base["cer"] + allow["cer"]:
        out.append(f"character error rate {now['cer']:.2%} > baseline {base['cer']:.2%} + {allow['cer']:.1%}")
    for name, was in base["fieldAccuracy"].items():
        got = now["fields"].get(name, {}).get("accuracy", 0.0)
        if got < was - allow["fieldAccuracy"]:
            out.append(f"{name} accuracy {got:.1%} < baseline {was:.1%} - {allow['fieldAccuracy']:.0%}")
    return out


def baseline_of(report: dict) -> dict:
    return {"recorded": date.today().isoformat(), "machine": f"{platform.system()} {platform.machine()}",
            "documents": report["documents"], "documentsCorrect": report["documentsCorrect"],
            "unread": len(report["unread"]), "cer": report["cer"],
            "fieldAccuracy": {k: v["accuracy"] for k, v in report["fields"].items()}, "allow": ALLOW}


def summary(report: dict) -> str:
    n = report["documents"]
    rows = [f"documents {n}: fully correct {report['documentsCorrect']} ({report['documentsCorrect'] / n:.1%}), "
            f"not read {len(report['unread'])}, false accepts {len(report['wronglyAccepted'])}, CER {report['cer']:.2%}, "
            f"median {report['seconds']['median']} s, slowest {report['seconds']['max']} s"]
    rows += [f"  {k:16} accuracy {v['accuracy']:.1%}  CER {v['cer']:.2%}" for k, v in report["fields"].items()]
    rows += [f"  {k:16} {v['correct']}/{v['documents']} fully correct, {v['acceptedWithoutReview']} accepted without review"
             for k, v in sorted(report["byType"].items())]
    return "\n".join(rows)


def main() -> None:
    import accuracy_real
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--golden", type=Path, default=GOLDEN)
    ap.add_argument("--engine", help="engine name; default: the service's own (OCR_ENGINE)")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    report = accuracy_real.run(a.golden, a.engine)
    print(summary(report))
    if a.json:
        a.json.write_text(json.dumps(report, indent=1), encoding="utf-8")
    path = a.golden / "baseline.json"
    if a.update_baseline:
        path.write_text(json.dumps(baseline_of(report), indent=1) + "\n", encoding="utf-8")
        print(f"baseline written to {path}")
        return
    problems = compare(report, json.loads(path.read_text(encoding="utf-8")))
    for p in problems:
        print(f"FAIL: {p}")
    print("golden gate: " + ("FAILED" if problems else "passed"))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
