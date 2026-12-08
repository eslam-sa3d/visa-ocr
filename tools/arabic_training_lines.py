#!/usr/bin/env python3
"""Turn the Arabic values a person confirmed (tools/read_folder.py --make-labels) into training lines for the Arabic model.

Each confirmed document is read again on this machine; the line each Arabic value was read from is cut out of the page and
written with the CONFIRMED text (not the text the reader gave), in PPOCRLabel's recognition export format:

    <out>/crop_img/<document>_crop_<n>.png
    <out>/rec_gt.txt            crop_img/<document>_crop_<n>.png<TAB><confirmed text>

training/prepare_dataset.py takes the folder with --ppocrlabel-dir, and keeps all crops of one document in the same split.
A line is used only when it holds the value alone (no label, no Latin, no digits), so the crop and its text match exactly.

    .venv/bin/python tools/arabic_training_lines.py /secure/testdata --results /secure/testdata-results \
        --out /secure/arabic-lines

The crops are pieces of identity documents: the output folder is created for your account only (0700). Keep it on this
machine, beside the images, and delete it when the training run is done. Nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ARABIC_FIELDS = ["nameArabic", "surnameArabic", "placeOfBirthArabic", "placeOfIssueArabic", "authorityArabic",
                 "motherNameArabic", "fatherNameArabic", "addressArabic", "professionArabic", "militaryStatusArabic"]


def value_only(text: str) -> bool:
    """True when a line holds an Arabic value and nothing else."""
    from app.passport_viz import _is_label_word
    from app.textutil import has_arabic
    words = [w for w in re.split(r"[\s:/|.\-]+", str(text)) if w]
    return bool(words) and all(has_arabic(w) and not re.search(r"[A-Za-z0-9\u0660-\u0669]", w) and not _is_label_word(w)
                               for w in words)


def sources_of(path: Path, engine) -> tuple[bytes, dict]:
    """(the page as the readers saw it, {field: the line its value was read from})."""
    from app import passport_viz, pipeline
    from app.review import Applicant
    from app.uploads import shrink_for_ocr
    seen: dict = {}
    original = passport_viz.read

    def keep(text_lines, document, today=None, mrz_lines=None):
        out = original(text_lines, document, today, mrz_lines=mrz_lines)
        seen.update(out.get("_sources") or {})
        return out
    page = shrink_for_ocr(path.read_bytes())
    passport_viz.read = keep
    try:
        pipeline.run([page], None, Applicant(), engine)
    finally:
        passport_viz.read = original
    return page, seen


def crop(page: bytes, box):
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(page))).convert("RGB")      # boxes are in the upright page
    pts = box if box and isinstance(box[0], (list, tuple)) else [[box[0], box[1]], [box[2], box[3]]]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    pad = max(2, int((max(ys) - min(ys)) * 0.15))
    c = img.crop((max(0, min(xs) - pad), max(0, min(ys) - pad), min(img.width, max(xs) + pad), min(img.height, max(ys) + pad)))
    return c if c.width >= 8 and c.height >= 8 else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", type=Path, help="the images read by tools/read_folder.py")
    ap.add_argument("--results", type=Path, required=True, help="its output folder, with labels.json")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--engine", default=None)
    a = ap.parse_args()
    labels_file = a.results / "labels.json"
    if not labels_file.exists():
        print(f"{labels_file} not found: confirm documents in review.html, then run tools/read_folder.py --make-labels")
        return 1
    labels = json.loads(labels_file.read_text(encoding="utf-8"))
    todo = {f: v for f, v in labels.items() if any(v.get(k) for k in ARABIC_FIELDS)}
    print(f"{len(todo)} confirmed documents with Arabic values")
    if not todo:
        return 1
    os.umask(0o077)
    (a.out / "crop_img").mkdir(parents=True, exist_ok=True, mode=0o700)
    a.out.chmod(0o700)
    from app.engines import get_engine, get_engine_by_name
    engine = get_engine_by_name(a.engine) if a.engine else get_engine()
    written, skipped = [], {"noLine": 0, "notValueOnly": 0, "noImage": 0, "tooSmall": 0}
    for n, (name, confirmed) in enumerate(sorted(todo.items()), 1):
        path = a.folder / name
        if not path.exists():
            skipped["noImage"] += 1
            continue
        page, sources = sources_of(path, engine)
        doc_id = hashlib.sha256(name.encode()).hexdigest()[:16]        # no file name (it may hold a name) in the output
        for i, field in enumerate(k for k in ARABIC_FIELDS if confirmed.get(k)):
            line = sources.get(field)
            if not line or line.get("box") is None:
                skipped["noLine"] += 1
                continue
            if not value_only(line.get("text", "")):
                skipped["notValueOnly"] += 1
                continue
            piece = crop(page, line["box"])
            if piece is None:
                skipped["tooSmall"] += 1
                continue
            rel = f"crop_img/{doc_id}_crop_{i}.png"
            piece.save(a.out / rel)
            written.append(f"{rel}\t{' '.join(str(confirmed[field]).split())}")
        if n % 10 == 0:
            print(f"  {n}/{len(todo)}", flush=True)
    (a.out / "rec_gt.txt").write_text("\n".join(written) + ("\n" if written else ""), encoding="utf-8")
    print(f"{len(written)} Arabic lines written to {a.out}; skipped: " + ", ".join(f"{k} {v}" for k, v in skipped.items()))
    return 0 if written else 1


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
