"""How the data pages of Arab passports are laid out, without their personal data, so the Arabic reading can be fixed.

For passports of Arab states already read by tools/read_folder.py, writes arabic-layouts.txt into its results folder: for
each document, every line a reader found with its position on the page. Label and title words (Arabic, English, French)
are shown as printed; every other word is masked: each Arabic letter becomes ع, each Latin letter A, each digit 9. It also
lists which printed fields were found. The file holds no name, number, date or place of the holder.

  .venv/bin/python tools/arabic_layouts.py ~/Development/visa-ocr-testdata/Passports ~/Development/visa-ocr-arabic-check [--max 12]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from diagnose_image import _TEMPLATE, _plain_ar  # noqa: E402

from app.countries import is_arab_state  # noqa: E402

# Latin label and title words of data pages: shown as printed. Every other Latin word is masked.
_LATIN_LABELS = set("""passport passeport passaporte type code country state no number nom name names surname given prenoms
prenom date of birth naissance lieu place issue issued delivrance delivre expiry expiration authority autorite sex sexe
nationality nationalite profession occupation mother father mere pere address adresse domicile personal national civil
id office holder signature titulaire republic republique kingdom royaume du de la le des et and the by par du
tunisienne tunisian tunisie tunisia arab arabe""".split())


def _shape_word(w: str) -> str:
    if any("؀" <= c <= "ۿ" for c in w):
        p = _plain_ar(w.strip(":/.-|()"))
        if p in _TEMPLATE or p.strip("و") in _TEMPLATE:
            return w
        if p[::-1] in _TEMPLATE:
            return f"<REVERSED:{w[::-1]}>"
        return "ع" * sum(1 for c in w if "؀" <= c <= "ۿ")
    bare = re.sub(r"[^A-Za-z]", "", w).lower()
    if bare and bare in _LATIN_LABELS and not re.search(r"\d", w):
        return w
    return "".join("A" if c.isalpha() else "9" if c.isdigit() else c for c in w)


def shape(text: str) -> str:
    return " ".join(_shape_word(w) for w in str(text).split())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("results", type=Path, help="the --out folder of tools/read_folder.py")
    ap.add_argument("--max", type=int, default=12, help="documents per issuing state (default 12)")
    a = ap.parse_args()
    os.umask(0o077)
    rows = [json.loads(x) for x in (a.results / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    by_state: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        st = r.get("issuingState") or ""
        if is_arab_state(st) and len(by_state[st]) < a.max and r.get("file"):
            by_state[st].append(r["file"])
    if not by_state:
        print("No passport of an Arab state in results.jsonl (read the folder again with the current tools/read_folder.py).")
        return 1

    from app import pipeline
    from app.engines import get_engine
    from app.review import Applicant
    from app.uploads import shrink_for_ocr
    engine = get_engine()
    out = [__doc__.split("\n\n")[0], ""]
    n = 0
    for st in sorted(by_state):
        for i, name in enumerate(by_state[st], 1):
            n += 1
            print(f"  {n}: {st} {i}/{len(by_state[st])}", file=sys.stderr, flush=True)
            data = shrink_for_ocr((a.folder / name).read_bytes())
            got = engine.extract([data], "passport")
            lines = [l for l in ((got.fields or {}).get("textLines") or []) if isinstance(l, dict)]
            status, res = pipeline.run([data], None, Applicant(), engine)
            printed = (res.get("printed") or {}) if status == "done" else {}
            out.append(f"=== {st} document {i} (status {status}; printed fields found: "
                       f"{sorted((printed.get('fields') or {}))})")
            for l in sorted(lines, key=lambda l: (round(_y(l) / 12), _x(l))):
                out.append(f"  y{_y(l):>5.0f} x{_x(l):>5.0f} w{_w(l):>5.0f} s{float(l.get('score') or 0):.2f}  {shape(l.get('text', ''))}")
            out.append("")
    path = a.results / "arabic-layouts.txt"
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"{n} documents. Written to {path} (no personal data: label words only, everything else masked).")
    return 0


def _pts(l):
    return l.get("box") or [[0, 0], [0, 0], [0, 0], [0, 0]]


def _x(l):
    return min(p[0] for p in _pts(l))


def _y(l):
    return min(p[1] for p in _pts(l))


def _w(l):
    return max(p[0] for p in _pts(l)) - _x(l)


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
