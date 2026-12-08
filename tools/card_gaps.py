"""Why are fields missing from card fronts? Reads every image in a folder the way the documents endpoint does, on this
machine and offline, and prints no personal value. For each card: the kind found, the card fields left empty, the flag
codes, the seconds taken, and every text line the reader saw as a shape. A shape keeps the printed labels ("Date of
Birth", "Nationality", "تاريخ الميلاد" and the others the parsers look for) and shows every other Latin letter as A, every
Arabic letter as ع, every digit as 9 (Arabic-Indic digits as ٩); signs and spaces stay. A date then shows as 99/99/9999
next to its label, and a value read in the wrong place, in the other calendar or not at all becomes visible.

  .venv/bin/python tools/card_gaps.py ~/Development/visa-ocr-testdata/Cards [--only-gaps] [--limit 20]

Paste the output when reporting a problem: it holds no name, number or date from any card.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
os.environ["INCLUDE_TEXT_LINES"] = "1"          # kept in this process only, to print their shapes; never written anywhere
os.environ.setdefault("UPLOAD_CLARITY_CHECK", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import permits, pipeline, visual_zone  # noqa: E402
from app.engines import get_engine  # noqa: E402
from app.review import Applicant  # noqa: E402
from app.uploads import shrink_for_ocr  # noqa: E402

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp")
CARD_FIELDS = ("idNumber", "nameEn", "nameAr", "surname", "givenNames", "nationality", "nationalityCode", "birthDate",
               "expiryDate", "issueDate", "sex", "documentNumber")
_SKIP = {"fieldConfidence", "checks", "format", "kind", "valid", "issuingCountry"}

_PATTERNS = [p for pats in visual_zone.LABELS.values() for p in pats] + list(permits._LABELS.values()) + [
    r"date", r"birth", r"expiry", r"issue", r"name", r"sex", r"male", r"female", r"card", r"kingdom", r"state", r"united",
    r"arab", r"emirates", r"bahrain", r"kuwait", r"oman", r"qatar", r"saudi", r"ministry", r"interior", r"identity",
    r"resident", r"residence", r"permit", r"valid", r"until", r"تاريخ", r"الميلاد", r"الانتهاء", r"الاصدار", r"الجنسيه",
    r"الاسم", r"الجنس", r"ذكر", r"انثى", r"المملكه", r"السعوديه", r"البحرين", r"الكويت", r"عمان", r"قطر", r"الامارات",
    r"وزاره", r"الداخليه", r"بطاقه", r"هويه", r"اقامه", r"مقيم", r"المدني", r"الشخصي", r"صلاحيه", r"تنتهي",
]
_LABEL = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.I)


def shape(text: str) -> str:
    """The line with its labels kept and every other letter or digit replaced by its class."""
    plain = permits._plain(text)
    keep = [False] * len(plain)
    for m in _LABEL.finditer(plain):
        for i in range(m.start(), m.end()):
            keep[i] = True
    out = []
    for c, k in zip(plain, keep):
        if k or not c.isalnum():
            out.append(c)
        elif "0" <= c <= "9":
            out.append("9")
        elif c.isdigit():
            out.append("٩")
        elif "؀" <= c <= "ۿ":
            out.append("ع")
        else:
            out.append("A")
    return "".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folder")
    ap.add_argument("--only-gaps", action="store_true", help="print only cards with an empty field or no reading")
    ap.add_argument("--limit", type=int, default=0, help="read at most this many images")
    a = ap.parse_args()
    files = sorted(p for p in Path(a.folder).expanduser().rglob("*") if p.suffix.lower() in IMAGE_TYPES)
    if a.limit:
        files = files[: a.limit]
    if not files:
        print("no images in", a.folder)
        return 1
    engine = get_engine()
    totals: dict = {}
    for n, path in enumerate(files, 1):
        image = shrink_for_ocr(path.read_bytes())
        started = time.monotonic()
        status, res = pipeline.run([image], None, Applicant(), engine)
        secs = time.monotonic() - started
        res = res if isinstance(res, dict) else {}
        doc = res.get("document") or {}
        kind = doc.get("kind") or (res.get("code") or status)
        empty = [k for k in CARD_FIELDS if k in doc and not doc.get(k)]
        missing = [f["code"].replace("_not_found", "") for f in res.get("flags", []) if f.get("code", "").endswith("_not_found")]
        gaps = sorted(set(empty) | set(missing))
        t = totals.setdefault(kind, {"cards": 0, "gaps": {}})
        t["cards"] += 1
        for g in gaps:
            t["gaps"][g] = t["gaps"].get(g, 0) + 1
        if a.only_gaps and not gaps and status == "done":
            continue
        print(f"\n#{n} {kind}  {status}  {secs:.1f} s")
        print("   empty:", ", ".join(gaps) or "none")
        print("   flags:", ", ".join(f.get("code", "") for f in res.get("flags", [])) or "none")
        lines = (res.get("fields") or {}).get("textLines") or []
        seen = set()
        for line in sorted(lines, key=lambda l: (min(p[1] for p in l["box"]) if l.get("box") else 0)):
            s = shape(str(line.get("text", "")))
            key = (s, line.get("lang"))
            if not s.strip() or key in seen:
                continue
            seen.add(key)
            print(f"   [{line.get('lang', '?'):>2}] {s}")
    print("\nsummary (cards, then how often each field was empty):")
    for kind, t in sorted(totals.items(), key=lambda kv: -kv[1]["cards"]):
        gaps = ", ".join(f"{g} {c}" for g, c in sorted(t["gaps"].items(), key=lambda kv: -kv[1]))
        print(f"   {kind:<24} {t['cards']:>3}   {gaps or 'no gaps'}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
