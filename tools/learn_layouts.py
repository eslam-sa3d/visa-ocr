#!/usr/bin/env python3
"""Learn where each Arab state prints each field on its passport data page, as millimetres from the MRZ, and write
config/passport_layouts.json (app/page_frame.py reads it).

The passports of Arab states listed in a tools/read_folder.py results folder are read again on this machine. For each one,
the MRZ gives the page's scale and position, and the place of every value the labels found is measured from it. Only
values that check out are counted: an Arabic name with most of the MRZ name's words, a place, profession or military
status that is a known one as read, and other fields found on many passports of the state at the same height. A field is
kept for a state when at least --min passports agree on its place (within a few millimetres).

The file holds positions only (numbers in mm and counts): no name, number, date or place of any holder.

    .venv/bin/python tools/learn_layouts.py ~/Development/visa-ocr-testdata/Passports \\
        --results ~/Development/visa-ocr-arabic-check5 --out config/passport_layouts.json

A folder of a few passports of one state (no results folder needed), added to the file already there:

    .venv/bin/python tools/learn_layouts.py ~/Development/egypt-passports --images-only --min 3 --merge
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
os.environ["PASSPORT_LAYOUTS"] = "0"            # learn from the labels, not from an earlier layouts file
os.environ["ARABIC_SECOND_READER"] = "0"
os.environ["ARABIC_ENLARGED_READING"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

WHY: Counter = Counter()           # why passports gave no positions (counts only)
CHECKED = {"placeOfBirthArabic", "placeOfIssueArabic", "professionArabic", "militaryStatusArabic"}


def trusted(field: str, value: str, document: dict) -> bool:
    from app import arabic_fix
    if field == "nameArabic":
        c = arabic_fix.check_name(value, document.get("surname", ""), document.get("givenNames", ""))
        return c["of"] > 0 and c["matched"] / c["of"] >= 0.75
    if field in CHECKED:
        return arabic_fix.fix_value(field, value)[1] == "known"
    return True                                  # the place must still agree across passports (below)


def measure(path: Path, engine) -> tuple[str, dict]:
    """(issuing state, {field: (box in mm, trusted)}) for one passport."""
    from app import page_frame, passport_viz, pipeline
    from app.review import Applicant
    from app.uploads import shrink_for_ocr
    seen: dict = {}
    original = passport_viz.read

    def keep(text_lines, document, today=None, mrz_lines=None):
        out = original(text_lines, document, today, mrz_lines=mrz_lines)
        seen.update(lines=text_lines, document=document, mrz=mrz_lines, out=out)
        return out
    passport_viz.read = keep
    try:
        pipeline.run([shrink_for_ocr(path.read_bytes())], None, Applicant(), engine)
    finally:
        passport_viz.read = original
    doc, out = seen.get("document") or {}, seen.get("out") or {}
    frame = page_frame.find_frame(seen.get("lines"), seen.get("mrz"))
    if frame is None:
        WHY[page_frame.why_no_frame(seen.get("lines"), seen.get("mrz")) if seen else "page not read"] += 1
        return doc.get("issuingState", ""), {}
    if not (out.get("_sources") or {}):
        WHY["no Arabic or printed values found"] += 1
    fields = out.get("fields") or {}
    placed = {}
    for field, line in (out.get("_sources") or {}).items():
        if field in fields and line.get("box") is not None and int(line.get("image") or 0) == frame.image:
            placed[field] = (frame.box_mm(line["box"]), trusted(field, str(fields[field]), doc))
    return doc.get("issuingState", ""), placed


def region(boxes: list, min_count: int) -> dict | None:
    """The spot most of the boxes share: their middles within 2.5 mm up or down of the usual height."""
    cy = [(b[1] + b[3]) / 2 for b in boxes]
    mid = statistics.median(cy)
    close = [b for b, y in zip(boxes, cy) if abs(y - mid) <= 2.5]
    if len(close) < min_count or len(close) < 0.6 * len(boxes):
        return None
    x0s, x1s = sorted(b[0] for b in close), sorted(b[2] for b in close)
    y0, y1 = statistics.median(b[1] for b in close), statistics.median(b[3] for b in close)
    lo, hi = x0s[len(x0s) // 10], x1s[-1 - len(x1s) // 10]
    return {"region": [round(lo - 3, 1), round(y0 - 1.5, 1), round(hi + 3, 1), round(y1 + 1.5, 1)], "documents": len(close)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--results", type=Path, help="a tools/read_folder.py results folder (results.jsonl)")
    ap.add_argument("--out", type=Path, default=Path("config/passport_layouts.json"))
    ap.add_argument("--min", type=int, default=4, help="passports that must agree on a field's place")
    ap.add_argument("--max-per-state", type=int, default=60)
    ap.add_argument("--engine", default=None)
    ap.add_argument("--merge", action="store_true", help="keep the states already in --out that this run does not learn")
    ap.add_argument("--images-only", action="store_true",
                    help="no results folder: read every image in the folder (a few passports of one state, for example)")
    a = ap.parse_args()
    from app.countries import is_arab_state
    per_state: dict = defaultdict(list)
    if a.images_only or not a.results:
        for p in sorted(a.folder.rglob("*")):
            if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff", ".bmp", ".pdf"):
                per_state["?"].append(p.relative_to(a.folder).as_posix())
    else:
        rows = [json.loads(l) for l in (a.results / "results.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        for r in rows:
            if r.get("status") == "done" and r.get("format") == "TD3" and is_arab_state(r.get("issuingState") or ""):
                per_state[r["issuingState"]].append(r["file"])
    todo = [(s, f) for s, files in sorted(per_state.items()) for f in files[:a.max_per_state]]
    print(f"{len(todo)} passports to measure", flush=True)
    from app.engines import get_engine, get_engine_by_name
    engine = get_engine_by_name(a.engine) if a.engine else get_engine()
    boxes: dict = defaultdict(lambda: defaultdict(list))
    framed: dict = defaultdict(int)
    started = time.monotonic()
    for n, (_, name) in enumerate(todo, 1):
        path = a.folder / name
        if not path.exists():
            continue
        state, placed = measure(path, engine)
        if not is_arab_state(state or ""):
            continue
        if placed:
            framed[state] += 1
        for field, (box, ok) in placed.items():
            if ok:
                boxes[state][field].append(box)
        if n % 10 == 0:
            print(f"  {n}/{len(todo)} ({time.monotonic() - started:.0f} s)", flush=True)
    earlier = {}
    if a.merge and a.out.exists():
        earlier = {k: v for k, v in json.loads(a.out.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    layouts = {"_about": "Where each Arab state prints each field on its passport data page, in mm from the start of the "
                         "MRZ's first line (x along it, y down; negative y is above it). Learned by tools/learn_layouts.py "
                         "from read passports; positions only, no personal data."}
    report = []
    for state in sorted(boxes):
        fields = {}
        for field, found in sorted(boxes[state].items()):
            r = region(found, a.min)
            if r:
                fields[field] = r
            report.append(f"{state} {field}: {len(found)} measured, " + (f"kept ({r['documents']} agree)" if r else "not kept"))
        if fields:
            layouts[state] = {"documents": framed[state], "fields": fields}
    for state, entry in earlier.items():
        layouts.setdefault(state, entry)
    a.out.write_text(json.dumps(layouts, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n".join(report))
    print("\npassports measured from their MRZ per state: " + ", ".join(f"{s} {n}" for s, n in sorted(framed.items())))
    if WHY:
        print("passports that gave no positions: " + ", ".join(f"{k} {v}" for k, v in WHY.most_common()))
    print(f"layouts for {len(layouts) - 1} states written to {a.out}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
