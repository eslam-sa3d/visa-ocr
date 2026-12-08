"""Why did one image fail? Runs on the machine that holds the image, fully offline, and prints no personal value: only
sizes, clarity measures, which reader found how many MRZ lines of which length, which check digits pass, the shape of
the long lines each reader saw (every letter shown as A and every digit as 9), and the service's own answer (status,
error code, flag codes).

  .venv/bin/python tools/diagnose_image.py path/to/photo.jpg [passport|documents|cards]
  .venv/bin/python tools/diagnose_image.py        (on a Mac: a window opens to choose the image)
  .venv/bin/python tools/diagnose_image.py --arabic   (also: how the Arabic on the page was read, as shapes)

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


def _mask(text: str) -> str:
    """The shape of a line without its content: every letter becomes A, every digit 9; '<', spaces and signs stay."""
    return "".join("A" if c.isalpha() else "9" if c.isdigit() else c for c in text)


def _long_lines(out) -> list[str]:
    lines = (out.fields or {}).get("textLines") or []
    texts = [str(x.get("text", "")) if isinstance(x, dict) else str(x) for x in lines]
    return [t for t in texts if len(t.replace(" ", "")) >= 20 or "<" in t]


# Words printed on every data page of Arab passports (titles and labels, never a holder's detail), letter forms unified
_TEMPLATE = set("""جمهوريه مصر العربيه جواز جوازات سفر الاسم اللقب تاريخ الميلاد الولاده محل مكان الاصدار الانتهاء المهنه
الجنسيه الجنس النوع ذكر انثى المملكه الاردنيه الهاشميه السعوديه جهه سلطه العنوان اسم الام رقم الدوله الرمز وزاره الداخليه
الخارجيه مصري مصريه الجمهوريه التونسيه دوله الامارات المتحده الكويت قطر البحرين سلطنه عمان اليمن العراق سوريا لبنان فلسطين الاردن""".split())


def _plain_ar(word: str) -> str:
    from app.textutil import normalize_arabic
    return normalize_arabic(word).replace("ة", "ه").replace("ى", "ي")


def _arabic_shape(text: str) -> str:
    """An Arabic line with only the printed template words shown; any other Arabic word becomes one ع per letter, Latin
    letters A and digits 9. A template word that comes out backwards is shown as <REVERSED:word>."""
    out = []
    for w in text.split():
        p = _plain_ar(w)
        if any("\u0600" <= c <= "\u06ff" for c in w):
            if p in _TEMPLATE:
                out.append(w)
            elif p[::-1] in _TEMPLATE:
                out.append(f"<REVERSED:{w[::-1]}>")
            else:
                out.append("ع" * sum(1 for c in w if "\u0600" <= c <= "\u06ff"))
        else:
            out.append(_mask(w))
    return " ".join(out)


def arabic_report(work: bytes) -> None:
    """How each reader reads the Arabic on the page, and which printed fields the service took, as shapes only."""
    from app.textutil import has_arabic
    print("\n== Arabic text as each reader saw it (template words shown, personal words as ع per letter)")
    readers = []
    try:
        readers.append(("paddle-ocr", lambda: (get_engine_by_name("paddle-ocr").extract([work], "passport").fields or {})
                        .get("textLines") or []))
    except EngineUnavailable:
        pass
    try:
        from app.engines.tesseract_text import read_text_lines
        readers.append(("tesseract ara+eng", lambda: read_text_lines([work], budget_seconds=20)))
    except Exception:  # noqa: BLE001
        pass
    for name, read in readers:
        try:
            lines = [l for l in read() if isinstance(l, dict) and has_arabic(str(l.get("text", "")))]
        except Exception as exc:  # noqa: BLE001
            print(f"{name}: error {type(exc).__name__}")
            continue
        words = [_plain_ar(w) for l in lines for w in str(l.get("text", "")).split()]
        right = sum(w in _TEMPLATE for w in words)
        backwards = sum(w[::-1] in _TEMPLATE and w not in _TEMPLATE for w in words)
        print(f"{name}: {len(lines)} Arabic lines; template words read the right way: {right}, backwards: {backwards}")
        for l in lines[:40]:
            print(f"    score {float(l.get('score') or 0):.2f}: {_arabic_shape(str(l.get('text', '')))}")


def main(path: str, route: str = "passport", arabic: bool = False) -> int:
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
            for text in out.mrz_lines or []:
                print(f"    MRZ ({len(text)}): {_mask(text)}")
            for text in _long_lines(out):          # long or '<' lines it read, as shapes only (A letter, 9 digit)
                print(f"    read ({len(text)}): {_mask(text)}")
        except EngineUnavailable:
            print(f"{name}: not installed here")
        except Exception as exc:  # noqa: BLE001 - report and go on with the next reader
            print(f"{name}: error {type(exc).__name__}")

    if bands and not bands[0].quarter:
        try:
            paddle = get_engine_by_name("paddle-ocr")
            for enlarge in (2.0, 3.0, 4.0):
                got = paddle.read_region(work, list(bands[0].box), enlarge=enlarge)
                print(f"paddle-ocr on the MRZ band x{enlarge:.0f}: " + ("; ".join(
                    f"({len(t)}, score {sc:.2f}) {_mask(t)}" for t, sc in got) or "nothing read"))
        except EngineUnavailable:
            pass
        except Exception as exc:  # noqa: BLE001
            print(f"paddle-ocr on the MRZ band: error {type(exc).__name__}")

    if arabic:
        arabic_report(work)

    from fastapi.testclient import TestClient
    import app.main as m
    r = TestClient(m.app).post(ROUTES[route], files=[("files", (Path(path).name, raw, "application/octet-stream"))])
    j = r.json()
    err = j.get("error") or (j.get("detail") if isinstance(j.get("detail"), dict) else None) or {}
    res = j.get("result") or {}
    print(f"service ({ROUTES[route]}): HTTP {r.status_code}, status {j.get('status')}, error {err.get('code')}, "
          f"retake reasons {(err.get('retake') or {}).get('reasons')}, needsReview {res.get('needsReview')}, "
          f"flags {[f['code'] for f in res.get('flags', [])]}")
    printed = (res.get("printed") or {})
    if printed:
        print(f"printed fields (status {printed.get('status')}), as shapes:")
        for k, v in (printed.get("fields") or {}).items():
            print(f"    {k}: {_arabic_shape(str(v)) if any(chr(0x600) <= c <= chr(0x6ff) for c in str(v)) else _mask(str(v))}")
    return 0


def _choose_on_mac() -> str | None:
    """A Finder window to pick the image, so no path has to be typed."""
    import subprocess
    if sys.platform != "darwin":
        return None
    script = 'POSIX path of (choose file with prompt "Choose the document image to diagnose" of type {"public.image", "com.adobe.pdf"})'
    try:
        out = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)  # noqa: S603,S607
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() or None


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    args = [a for a in sys.argv[1:] if a != "--arabic"]
    want_arabic = "--arabic" in sys.argv[1:]
    chosen = args[0] if args else _choose_on_mac()
    if not chosen:
        sys.exit(__doc__)
    if not Path(chosen).is_file():
        sys.exit(f"No file at {chosen}. Drag the image into the Terminal window after the command, or run it with no path "
                 "to choose the image in a window.")
    raise SystemExit(main(chosen, args[1] if len(args) > 1 else "passport", want_arabic))
