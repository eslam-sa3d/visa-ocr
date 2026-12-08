#!/usr/bin/env python3
"""Shows, on this machine, whether the Arabic reader's letter probabilities reach app/ctc.py (ARABIC_LEXICON_DECODING),
and which engine runs PaddleOCR's models (PADDLE_ENGINE). Reads one made-up line of text; no document is used.

    .venv-paddle/bin/python tools/check_paddle_hooks.py
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from PIL import Image, ImageDraw, ImageFont
    from app import config
    from app.engines import get_engine_by_name
    img = Image.new("RGB", (900, 200), "white")
    try:
        font = ImageFont.load_default(size=72)
    except TypeError:                         # older Pillow
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((40, 50), "TEST 2026", fill="black", font=font)
    raw = io.BytesIO()
    img.save(raw, "PNG")
    reader = get_engine_by_name("paddle-ocr")
    pieces = reader.read_region(raw.getvalue(), [0, 0, 900, 200], 1.0, lang="ar")
    used = getattr(reader, "_shared_used", None) or {}
    print("engine:", sorted({v.get("engine", "paddle") for v in used.values()}) or "not loaded",
          f"(PADDLE_ENGINE={config.paddle_engine()})")
    print("read:", [t for t, _ in pieces])
    probs = getattr(reader, "last_probs", None) or []
    got = next((p for p in probs if p), None)
    if got:
        matrix, chars, flipped = got
        print(f"letter probabilities: available ({matrix.shape[0]} slices x {matrix.shape[1]} characters, "
              f"{len(chars)} characters known, reversed for Arabic: {flipped})")
        return 0
    print("letter probabilities: NOT available in this PaddleOCR version; known-word steering stays off "
          "(everything else works as before)")
    return 1


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
