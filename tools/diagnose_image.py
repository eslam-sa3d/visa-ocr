"""Why did one image fail? Runs on the machine that holds the image, fully offline, and prints no personal value: only
sizes, clarity measures, which reader found how many MRZ lines of which length, which check digits pass, and the
service's own answer (status, error code, flag codes).

  .venv/bin/python tools/diagnose_image.py path/to/photo.jpg [passport|documents|cards]

Paste the output when reporting a problem: it holds no name, number or date from the document.
"""
from __future__ import annotations

import io
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")     # read in this process
os.environ.setdefault("WARM_UP", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from app import quality  # noqa: E402
from app.engines import get_engine_by_name  # noqa: E402
from app.engines.base import EngineUnavailable  # noqa: E402
from app.engines.mrz_band import find_bands  # noqa: E402
from app.mrz import MrzError, parse_mrz  # noqa: E402
from app.uploads import shrink_for_ocr  # noqa: E402

ROUTES = {"passport": "/v1/passports/extract", "documents": "/v1/documents/extract", "cards": "/v1/cards/extract"}


def _shape(lines: list[str] | None) -> str:
    if not lines:
        return "no MRZ lines"
    return f"{len(lines)} lines of length {[len(x) for x in lines]}"


def _checks(lines: list[str] | None) -> str:
    if not lines:
        return "-"
    try:
        r = parse_mrz(lines)
    except MrzError as exc:
        return f"not parsed ({type(exc).__name__})"
    passed = [k for k, v in r.checks.items() if v]
    failed = [k for k, v in r.checks.items() if not v]
    return f"format {r.format}; check digits pass: {passed or 'none'}; fail: {failed or 'none'}" + (
        f"; repaired: {r.corrected_fields}" if r.corrected_fields else "")


def main(path: str, route: str = "passport") -> int:
    raw = Path(path).read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        print(f"file: {im.format}, {im.size[0]}x{im.size[1]} px, {len(raw) // 1024} KB")
    work = shrink_for_ocr(raw)
    q = quality.measure(work)
    print("clarity:", q.to_dict())

    gray = Image.open(io.BytesIO(work)).convert("L")
    bands = find_bands(gray)
    if bands:
        b = bands[0]
        rows = b.rows or []
        heights = sorted({r[3] - r[1] for r in rows})[:4] if rows else []
        print(f"MRZ band: found, score {b.score:.2f}, strip {b.image.width}x{b.image.height} px, "
              f"{'turned a quarter' if b.quarter else 'upright'}, character height about {heights or '?'} px")
    else:
        print("MRZ band: not found by the locator")

    for name in ("paddle-ocr", "rapid-ocr", "tesseract-mrz"):
        try:
            eng = get_engine_by_name(name)
            t = time.monotonic()
            out = eng.extract([work], "passport")
            print(f"{name}: {_shape(out.mrz_lines)}; {_checks(out.mrz_lines)}; "
                  f"confidence {out.mrz_confidence}; {time.monotonic() - t:.1f} s")
        except EngineUnavailable:
            print(f"{name}: not installed here")
        except Exception as exc:  # noqa: BLE001 - report and go on with the next reader
            print(f"{name}: error {type(exc).__name__}")

    from fastapi.testclient import TestClient
    import app.main as m
    r = TestClient(m.app).post(ROUTES[route], files=[("files", (Path(path).name, raw, "application/octet-stream"))])
    j = r.json()
    err = j.get("error") or (j.get("detail") if isinstance(j.get("detail"), dict) else None) or {}
    res = j.get("result") or {}
    print(f"service ({ROUTES[route]}): HTTP {r.status_code}, status {j.get('status')}, error {err.get('code')}, "
          f"retake reasons {(err.get('retake') or {}).get('reasons')}, needsReview {res.get('needsReview')}, "
          f"flags {[f['code'] for f in res.get('flags', [])]}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    raise SystemExit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "passport"))
