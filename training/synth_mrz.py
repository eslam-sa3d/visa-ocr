#!/usr/bin/env python3
"""Generate synthetic MRZ line images for fine-tuning the English recognition model (checklist B3).

Lines are made by the same builder the accuracy tests use, so they carry correct check digits, many countries, long
document numbers and every format (TD1, TD2, TD3, MRV-A, MRV-B). Each image is ONE line; the label is its text.

    python training/synth_mrz.py --out data/synth_mrz --count 20000 \
        --fonts /path/OCRB.ttf /usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf

Use a real OCR-B font whenever you have one (the machine-readable zone of every passport is printed in OCR-B); without
it the model learns the shapes of a different font. Synthetic lines do not replace real ones: mix them with
`prepare_dataset.py --synth-dir` (capped at 3x the real lines) and always judge the model on REAL validation lines.
"""
from __future__ import annotations

import argparse
import os
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import accuracy_matrix as A  # noqa: E402

DEFAULT_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
                 "/usr/share/texmf/fonts/opentype/public/lm/lmmono10-regular.otf",
                 "/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Supplemental/Courier New.ttf",
                 os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "cour.ttf"),
                 os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", "consola.ttf")]


def render(text: str, fonts: list[str], rng: random.Random) -> Image.Image:
    font = ImageFont.truetype(rng.choice(fonts), rng.randint(30, 46))
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    pad = rng.randint(6, 16)
    bg = rng.randint(185, 255)
    img = Image.new("L", (w + 2 * pad, h + 2 * pad), bg)
    ImageDraw.Draw(img).text((pad - box[0], pad - box[1]), text, fill=rng.randint(0, 80), font=font)
    img = img.rotate(rng.uniform(-2.5, 2.5), expand=True, fillcolor=bg, resample=Image.BICUBIC)
    if rng.random() < 0.3:                                                 # horizontal shear, like an angled phone photo
        k = rng.uniform(-0.12, 0.12)
        img = img.transform(img.size, Image.AFFINE, (1, k, -k * img.height / 2, 0, 1, 0), resample=Image.BICUBIC, fillcolor=bg)
    if rng.random() < 0.6:
        img = img.filter(ImageFilter.GaussianBlur(rng.uniform(0.3, 1.4)))
    if rng.random() < 0.5:
        noise = Image.effect_noise(img.size, rng.uniform(4, 18))
        img = Image.blend(img, noise, rng.uniform(0.05, 0.2))
    if rng.random() < 0.4:                                                 # low contrast / glare
        img = Image.blend(img, Image.new("L", img.size, rng.randint(120, 200)), rng.uniform(0.15, 0.5))
    if rng.random() < 0.3:                                                 # low resolution
        f = rng.uniform(0.45, 0.8)
        img = img.resize((max(8, int(img.width * f)), max(8, int(img.height * f))), Image.BILINEAR)
    return img


# Name patterns real passports were misread on (December 2026): thin letters at the end of a name (HERZI read HERZZ),
# a surname that starts with the letters of the state code (FRA + RAHAL, the R dropped), a one-letter state followed by
# fillers (D<<MUSTERMANN), and names of several parts joined by single fillers (GUMAA<OMER<ISHAG, the < read as C or E).
HARD_CASES = [
    dict(issuing="FRA", nat="FRA", surname="HERZI", given="MEHDI"),
    dict(issuing="FRA", nat="FRA", surname="RAHAL", given="NADIA"),
    dict(issuing="FRA", nat="FRA", surname="FRANCOIS", given="LILI"),
    dict(issuing="D", nat="D", surname="MUSTERMANN", given="ERIKA"),
    dict(issuing="D", nat="D", surname="DIETRICH", given="ILSE"),
    dict(issuing="SDN", nat="SDN", surname="GUMAA OMER ISHAG", given="SAEED"),
    dict(issuing="SDN", nat="SDN", surname="MAGDI HASSAN MOHAMED", given="MUTZ"),
    dict(issuing="SDN", nat="SDN", surname="SAEED ALI IBRAHIM", given="ELSIR"),
    dict(issuing="EGY", nat="EGY", surname="ELSAYED ELIAS", given="ILIAS"),
    dict(issuing="UKR", nat="UKR", surname="BEINYKOV", given="OLEKSANDR"),
]


def hard_case(rng: random.Random) -> dict:
    """One of the misread name patterns above, with fresh dates and document number."""
    case = dict(rng.choice(HARD_CASES))
    return A.rnd_case(rng, "TD3", **case)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--count", type=int, default=5000)
    ap.add_argument("--fonts", nargs="*", default=[f for f in DEFAULT_FONTS if Path(f).exists()])
    ap.add_argument("--val-ratio", type=float, default=0.05)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--formats", default="TD3=2,TD2=1,TD1=1,MRVA=1,MRVB=1",
                    help="share of each format, by weight. TD1 cards (residence permits, Green Card) are the weakest family: "
                         "for a card-focused set use TD1=4,TD3=2,TD2=1,MRVA=1,MRVB=1")
    ap.add_argument("--hard-share", type=float, default=0.25,
                    help="share of passports made from the misread name patterns (HARD_CASES); 0 leaves them out")
    a = ap.parse_args()
    if not a.fonts:
        sys.exit("no usable font: pass --fonts (ideally an OCR-B font)")
    rng = random.Random(a.seed)
    (a.out / "images").mkdir(parents=True, exist_ok=True)
    train, val, n = [], [], 0
    weights = {}
    for part in a.formats.split(","):
        name, _, w = part.partition("=")
        if name.strip() not in ("TD1", "TD2", "TD3", "MRVA", "MRVB"):
            sys.exit(f"unknown format {name!r} in --formats")
        weights[name.strip()] = float(w or 1)
    while n < a.count:
        if rng.random() < a.hard_share:
            lines, _ = A.build("TD3", **hard_case(rng))
        else:
            fmt = rng.choices(list(weights), weights=list(weights.values()))[0]
            lines, _ = A.build(fmt, **A.rnd_case(rng, fmt))
        for line in lines:
            if n >= a.count:
                break
            name = f"images/mrz_{n:06d}.png"
            render(line, a.fonts, rng).save(a.out / name)
            (val if rng.random() < a.val_ratio else train).append(f"{name}\t{line}")
            n += 1
    (a.out / "train.txt").write_text("\n".join(train) + "\n", encoding="utf-8")
    (a.out / "val.txt").write_text("\n".join(val) + "\n", encoding="utf-8")
    print(f"{n} MRZ line images -> {a.out} (train {len(train)}, val {len(val)}); fonts: {[Path(f).name for f in a.fonts]}")


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
