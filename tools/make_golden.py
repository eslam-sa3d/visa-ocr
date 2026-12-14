#!/usr/bin/env python3
"""Build the frozen golden set: generated MRZ documents with their confirmed values, kept in the repository.

Every document is fictional (random names from a fixed list, random numbers). The images are made once and committed,
so the accuracy gate always reads the same pixels: a drop in its figures is a change in the reader, not in the test.

    python tools/make_golden.py [--out golden] [--per-cell 2] [--seed 2026]

Writes <out>/images/*.jpg and <out>/labels.json in the format of tools/accuracy_real.py. Each label also carries "hint",
the endpoint that document belongs to (passport, visa sticker, residence card), so the set is read as production reads it.
Run it again only to change the set on purpose; then rebuild the baseline (tools/golden_gate.py --update-baseline).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))

import accuracy_matrix as A  # noqa: E402
import make_scenarios as M  # noqa: E402
from app.mrz import MrzError, parse_mrz  # noqa: E402
from app.pipeline import _WESTERN as WESTERN, family_accepts  # noqa: E402

FORMATS = ("TD3", "MRVA", "MRVB", "TD1", "TD2")
VARIANTS = ("clean", "rot+4", "rot-3", "blur", "noise", "lowres", "lowcontrast", "glare", "shear")
FIELDS = ("documentNumber", "surname", "givenNames", "nationality", "birthDate", "expiryDate", "sex", "issuingState")
HINT = {"TD3": "passport_mrz", "MRVA": "visa_sticker", "MRVB": "visa_sticker", "TD1": "western_residence_card",
        "TD2": "western_residence_card"}
TYPE = {"TD3": "passport", "MRVA": "visa", "MRVB": "visa", "TD1": "residence_card", "TD2": "residence_card"}


def case(rng: random.Random, fmt: str) -> tuple[list[str], dict]:
    """A document whose MRZ text, read without any OCR error, gives exactly its label. Cases where the label could be read
    two ways (an unknown sex, a filler-only name) are drawn again, so a mismatch in the gate is always a reading error."""
    while True:
        # the visa and residence-card endpoints take UK, US and Schengen documents only; passports may be from any state
        kw = A.rnd_case(rng, fmt, issuing=None if fmt == "TD3" else rng.choice(sorted(WESTERN)))
        kw["sex"] = rng.choice("MF")
        if fmt in ("TD1", "TD2"):
            kw["doc"] = A.rnd_doc(rng, fmt)[:9]
        lines, truth = A.build(fmt, **kw)
        label = {f: truth[f] for f in FIELDS}
        try:
            got = parse_mrz(lines).to_dict()
        except MrzError:
            continue
        family = None if fmt == "TD3" else HINT[fmt]
        if all(str(got.get(f) or "") == str(label[f]) for f in FIELDS) and all(label.values()) \
                and (family is None or family_accepts(family, got)):
            return lines, label


def build(out: Path, per_cell: int, seed: int) -> dict:
    rng = random.Random(seed)
    (out / "images").mkdir(parents=True, exist_ok=True)
    labels = {}
    for fmt in FORMATS:
        for variant in VARIANTS:
            for k in range(per_cell):
                lines, label = case(rng, fmt)
                img = M.VARIANTS[variant](M.draw_document({"lines": lines, "label": f"{fmt} SPECIMEN"}))
                name = f"images/{fmt.lower()}_{variant}_{k + 1}.jpg"
                img.convert("RGB").save(out / name, "JPEG", quality=85)
                labels[name] = {**label, "hint": HINT[fmt], "type": TYPE[fmt]}
    (out / "labels.json").write_text(json.dumps(labels, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return labels


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "golden")
    ap.add_argument("--per-cell", type=int, default=2, help="documents per format and image condition")
    ap.add_argument("--seed", type=int, default=2026)
    a = ap.parse_args()
    labels = build(a.out, a.per_cell, a.seed)
    print(f"{len(labels)} documents written to {a.out}")


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
