#!/usr/bin/env python3
"""Accuracy on REAL documents: per-field accuracy, documents fully correct, how many were accepted without review, and the
number that matters most: fields accepted without review that were WRONG.

Keep the folder outside the repository (it is personal data). It holds the images and a labels.json:

    {"passport_eg_01.jpg": {"documentNumber": "A1234567", "surname": "HASSAN", "givenNames": "AHMED ALI",
                            "nationality": "EGY", "birthDate": "1990-05-05", "expiryDate": "2030-01-01", "sex": "M",
                            "type": "passport"},
     "iqama_01.jpg": {"idNumber": "2123456789", "hint": "iqama", "type": "iqama"}}

Only the fields you list are scored. "hint" is sent as doc_type_hint; "type" groups the report.

    python tools/accuracy_real.py /secure/specimens [--engine ensemble] [--json report.json]

The report is also split by issuing state ("byState"), each rate with its 95% interval (Wilson). A figure is only as good
as its interval: to show 99% (the interval's low end at 99% or more) a group needs about 400 documents with no error at all,
or about 1,500 with up to 5 errors; "documentsFor99" says how many more a group needs at its present error rate.
--summary prints the same as a table.

The exit code is 1 when any field was accepted without review and wrong. tests/test_review_fixes.py runs the same check when
REAL_SAMPLES_DIR is set, so it can be a release gate.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

META = ("hint", "type")
# Printed outside the MRZ (result["printed"]): scored like the others, but never "accepted": they always go to a person.
PRINTED = ("issueDate", "placeOfIssue", "nameArabic", "visaType", "authority", "validFrom", "entries", "durationOfStay",
           "surnameArabic", "placeOfBirth", "placeOfBirthArabic", "placeOfIssueArabic", "authorityArabic", "motherName",
           "motherNameArabic", "fatherName", "fatherNameArabic", "address", "addressArabic", "profession", "professionArabic",
           "militaryStatusArabic", "nationalNumber")


def same(got, want) -> bool:
    """Equal as a person would read them: case and spaces ignored; for Arabic also diacritics, tatweel and the letter
    forms that are written either way (ة/ه, ى/ي, أ/إ/آ/ا)."""
    from app.textutil import normalize_arabic

    def norm(v) -> str:
        t = " ".join(str(v or "").split()).upper()
        t = normalize_arabic(t).replace("ة", "ه").replace("ى", "ي")
        return t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    return norm(got) == norm(want)


def edit_distance(a: str, b: str) -> int:
    """Characters to insert, delete or change to turn a into b (Levenshtein)."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def char_errors(got, want) -> tuple[int, int]:
    """(character errors, characters expected) after the same normalising as same(): the parts of a character error rate."""
    def norm(v) -> str:
        return " ".join(str(v or "").split()).upper()
    g, w = norm(got), norm(want)
    return edit_distance(g, w), len(w)


def interval(k: int, n: int, z: float = 1.96) -> list[float] | None:
    """The 95% interval of a rate k/n (Wilson score interval: sound for small groups and rates near 100%)."""
    if n <= 0:
        return None
    p = k / n
    d = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / d
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0.0, mid - half), 4), round(min(1.0, mid + half), 4)]


def documents_for(target: float, k: int, n: int, cap: int = 100000) -> int | None:
    """Documents needed in all, at the present error rate, for the interval's low end to reach the target. None when the
    present rate is itself below the target (more documents will not show it)."""
    rate = k / n if n else 1.0
    if rate <= target:
        return None
    m = max(n, 1)
    while m <= cap:
        lo = interval(round(rate * m), m)[0]
        if lo >= target:
            return m
        m = int(m * 1.25) + 1
    return None


def _rate(k: int, n: int) -> dict:
    out = {"of": n, "correct": k, "rate": round(k / n, 4) if n else None, "ci95": interval(k, n)}
    need = documents_for(0.99, k, n)
    out["documentsFor99"] = None if need is None else max(0, need - n)
    return out


def run(folder: Path, engine_name: str | None = None, with_form: bool = False, labels_file: Path | None = None) -> dict:
    from app import pipeline
    from app.engines import get_engine, get_engine_by_name
    from app.review import Applicant
    labels = json.loads((labels_file or folder / "labels.json").read_text(encoding="utf-8"))
    engine = get_engine_by_name(engine_name) if engine_name else get_engine()
    import time
    fields = defaultdict(lambda: {"total": 0, "correct": 0, "charErrors": 0, "chars": 0})
    seconds: list[float] = []
    types = defaultdict(lambda: {"documents": 0, "correct": 0, "acceptedWithoutReview": 0})
    wrongly_accepted, unread, docs_correct, accepted = [], [], 0, 0
    states = defaultdict(lambda: {"documents": 0, "correct": 0, "accepted": 0, "acceptedCorrect": 0,
                                  "mrzFields": 0, "mrzFieldsCorrect": 0})
    accepted_correct = 0
    for done_count, (name, truth) in enumerate(sorted(labels.items()), 1):
        if done_count % 20 == 0:
            print(f"  {done_count}/{len(labels)}", file=sys.stderr, flush=True)
        # --with-form: what the portal does in production, sending what the applicant typed. Fields no check digit covers
        # (name, nationality) are then confirmed by the form instead of waiting for a person.
        form = Applicant(surname=truth.get("surname"), given_names=truth.get("givenNames"), nationality=truth.get("nationality"),
                         document_number=truth.get("documentNumber"), name_arabic=truth.get("nameArabic"),
                         sex=truth.get("sex")) if with_form else Applicant()
        started = time.monotonic()
        status, result = pipeline.run([(folder / name).read_bytes()], truth.get("hint"), form, engine)
        seconds.append(time.monotonic() - started)
        kind = truth.get("type", "document")
        types[kind]["documents"] += 1
        doc = result.get("document", {}) if status == "done" else {}
        printed = (result.get("printed") or {}).get("fields", {}) if status == "done" else {}
        if status != "done":
            unread.append(name)
        review = bool(result.get("needsReview", True)) if status == "done" else True
        all_ok = status == "done"
        state = states[str(doc.get("issuingState") or truth.get("nationality") or "unknown")]
        state["documents"] += 1
        accepted_ok = True
        for key, want in truth.items():
            if key in META:
                continue
            got = doc.get(key) or (printed.get(key) if key in PRINTED else "")
            ok = same(got, want)
            fields[key]["total"] += 1
            fields[key]["correct"] += ok
            errs, chars = char_errors(got, want)
            fields[key]["charErrors"] += errs
            fields[key]["chars"] += chars
            all_ok = all_ok and ok
            if key not in PRINTED:
                state["mrzFields"] += 1
                state["mrzFieldsCorrect"] += ok
                accepted_ok = accepted_ok and ok
            if not ok and status == "done" and not review and key not in PRINTED:
                wrongly_accepted.append({"file": name, "field": key})       # values are not reported: personal data
        docs_correct += all_ok
        types[kind]["correct"] += all_ok
        state["correct"] += all_ok
        if status == "done" and not review:
            accepted += 1
            types[kind]["acceptedWithoutReview"] += 1
            state["accepted"] += 1
            state["acceptedCorrect"] += accepted_ok
            accepted_correct += accepted_ok
    arabic = [v for k, v in fields.items() if k.endswith("Arabic")]
    return {"documents": len(labels), "documentsCorrect": docs_correct, "acceptedWithoutReview": accepted,
            "arabicFields": {"total": sum(v["total"] for v in arabic), "correct": sum(v["correct"] for v in arabic)},
            "unread": unread, "wronglyAccepted": wrongly_accepted,
            "fields": {k: {**v, "accuracy": round(v["correct"] / v["total"], 4),
                           "cer": round(v["charErrors"] / v["chars"], 4) if v["chars"] else 0.0}
                       for k, v in sorted(fields.items())},
            "cer": round(sum(v["charErrors"] for v in fields.values()) / max(1, sum(v["chars"] for v in fields.values())), 4),
            "seconds": {"median": round(sorted(seconds)[len(seconds) // 2], 2) if seconds else None,
                        "p95": round(sorted(seconds)[max(0, int(0.95 * len(seconds)) - 1)], 2) if seconds else None,
                        "max": round(max(seconds), 2) if seconds else None},
            "byType": dict(types),
            # the two numbers to hold at 99%: documents accepted without review that are right, and documents fully right
            "acceptedCorrect": _rate(accepted_correct, accepted), "documentsFullyCorrect": _rate(docs_correct, len(labels)),
            "byState": {s: {"documents": v["documents"], "acceptedWithoutReview": v["accepted"],
                            "acceptedCorrect": _rate(v["acceptedCorrect"], v["accepted"]),
                            "documentsFullyCorrect": _rate(v["correct"], v["documents"]),
                            "mrzFields": _rate(v["mrzFieldsCorrect"], v["mrzFields"])}
                        for s, v in sorted(states.items(), key=lambda kv: -kv[1]["documents"])}}


def summary(report: dict) -> str:
    def cell(r: dict) -> str:
        if not r or not r["of"]:
            return "-"
        lo, hi = r["ci95"]
        return f"{r['rate'] * 100:5.1f}% ({lo * 100:.1f}-{hi * 100:.1f})"
    rows = [f"{'state':8}{'docs':>6}{'accepted':>10}  {'accepted & right':24}{'fully right':24}{'MRZ fields':24}"]
    total = {"documents": report["documents"], "acceptedWithoutReview": report["acceptedWithoutReview"],
             "acceptedCorrect": report["acceptedCorrect"], "documentsFullyCorrect": report["documentsFullyCorrect"],
             "mrzFields": {}}
    for name, v in [("ALL", total), *report["byState"].items()]:
        rows.append(f"{name:8}{v['documents']:>6}{v['acceptedWithoutReview']:>10}  {cell(v['acceptedCorrect']):24}"
                    f"{cell(v['documentsFullyCorrect']):24}{cell(v['mrzFields']):24}")
    need = report["acceptedCorrect"].get("documentsFor99")
    rows.append("")
    rows.append("Rates with their 95% interval. To show 99% accepted & right overall: "
                + ("not reachable at the present error rate" if need is None else f"about {need} more confirmed documents"))
    return "\n".join(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--engine")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--labels", type=Path, help="answer file, when it is not labels.json inside the folder")
    ap.add_argument("--with-form", action="store_true",
                    help="send the correct name, nationality and number as the application form, as the portal does")
    ap.add_argument("--summary", action="store_true", help="print a table per issuing state instead of the JSON")
    a = ap.parse_args()
    report = run(a.folder, a.engine, a.with_form, a.labels)
    print(summary(report) if a.summary else json.dumps(report, indent=2))
    if a.json:
        a.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    sys.exit(1 if report["wronglyAccepted"] else 0)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
