#!/usr/bin/env python3
"""The personal-photo check's verdict on every photo in a folder, one line each: accepted or refused, the reasons, and the
measures behind them. Use it to see why a photo is refused before calibrating (tools/calibrate_photos.py).

    python tools/check_photos.py ~/Development/visa-ocr-photos/good

Photos are numbered in name order; no file name, image or value read from a photo is printed. Run it where the photos are.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp")
SHOWN = (("size", None), ("faceDetail", "detail"), ("backgroundBrightness", "background"), ("foreheadSkin", "forehead"),
         ("turnRatio", "turn"), ("headOffset", "offset"), ("tiltDegrees", "tilt"), ("teethShowing", "teeth"),
         ("mouthWidth", "mouth"), ("eyeOpenness", "eyes"))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder")
    a = ap.parse_args()
    from app import photo
    files = sorted(p for p in Path(a.folder).expanduser().iterdir() if p.suffix.lower() in IMAGE_TYPES)
    if not files:
        print(f"no photos in {a.folder}")
        return 1
    accepted = 0
    for i, f in enumerate(files, 1):
        v = photo.check(f.read_bytes())
        m = v["measures"]
        accepted += v["acceptable"]
        parts = []
        for key, label in SHOWN:
            if key == "size":
                parts.append(f"{m.get('width')}x{m.get('height')}")
            elif m.get(key) is not None:
                parts.append(f"{label} {m[key]}")
        reasons = ", ".join(v["issues"]) or "-"
        advice = ", ".join(v["doubts"])
        print(f"photo {i:>3}: {'accepted' if v['acceptable'] else 'REFUSED '}  {reasons}"
              + (f"  (advice: {advice})" if advice else "") + "  | " + "  ".join(parts))
    print(f"\n{accepted} of {len(files)} accepted. Passport standard: white background 200 or more, detail 30 or more, "
          f"forehead skin 0.6 or more, turn within 0.10, teeth under 0.1, width/height at most 0.85.")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
