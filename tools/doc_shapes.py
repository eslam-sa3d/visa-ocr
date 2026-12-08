"""Why a document was not read, was slow, or came back with empty fields: on this machine, offline, with no personal value
printed. For each document: the result (or the code it was turned back with), the empty key fields, the steps that took
over half a second, why the MRZ strip did not answer, and every text line the readers saw as a shape (labels such as
"Date of issue", "Surname" or "تاريخ الميلاد" kept; every other Latin letter A, Arabic letter ع, digit 9; signs and the
MRZ filler < kept, so an MRZ line shows its length and layout).

  .venv/bin/python tools/doc_shapes.py ~/Development/visa-ocr-testdata/us-visa [more folders] --out ~/Development/doc_shapes.txt

By default only documents with a problem are printed (not read, an empty key field, or over 15 s); --all prints every one.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
os.environ["INCLUDE_TEXT_LINES"] = "1"          # kept in this process only, to print their shapes
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import card_gaps  # noqa: E402
from app import config, pipeline  # noqa: E402
from app.engines import get_engine  # noqa: E402
from app.review import Applicant  # noqa: E402
from go_live_check import _empty_fields, _images  # noqa: E402

card_gaps._LABEL = card_gaps.re.compile(card_gaps._LABEL.pattern + "|" + "|".join([
    r"visa", r"passport", r"surname", r"given", r"entries", r"remarks", r"authority", r"place", r"until", r"from",
    r"type", r"duration", r"days", r"number", r"control", r"delivrance", r"délivrance", r"emission", r"ausstellung",
    r"gultig", r"gültig", r"nom", r"prenom", r"prénom", r"nationalit", r"geburt", r"annotations", r"multiple", r"single",
    r"united kingdom", r"united states", r"america", r"department", r"embassy", r"consulate", r"biometric",
    r"residence", r"leave", r"permit", r"card", r"uscis", r"country", r"category", r"resident since",
]), card_gaps.re.I)


def _lines_without_deadline(engine, images) -> list[dict]:
    """The readers' own lines for a document that was turned back: read again with no deadline, nothing kept."""
    with config.answer_by(float("inf")):
        try:
            out = engine.extract(images, None)
        except Exception:  # noqa: BLE001
            return []
    lines = list((out.fields or {}).get("textLines") or [])
    for i, mrz_line in enumerate(out.mrz_lines or []):
        lines.append({"text": mrz_line, "lang": "mrz", "box": [[0, 10 ** 6 + i]]})
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("folders", nargs="+")
    ap.add_argument("--out", default=str(Path.home() / "Development" / "doc_shapes.txt"))
    ap.add_argument("--all", action="store_true", help="print every document, not only those with a problem")
    ap.add_argument("--slow", type=float, default=15.0, help="seconds above which a document counts as slow")
    ap.add_argument("--limit", type=int, default=0, help="read at most this many documents per folder")
    a = ap.parse_args()
    out: list[str] = []

    def say(line: str = "") -> None:
        print(line, flush=True)
        out.append(line)

    engine = get_engine()
    summary = Counter()
    first = True
    for folder in a.folders:
        root = Path(folder).expanduser()
        files = sorted(p for p in root.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".pdf"))
        if a.limit:
            files = files[: a.limit]
        say(f"\n=== {root.name}: {len(files)} documents")
        for n, path in enumerate(files, 1):
            try:
                images = _images(path)
            except Exception as exc:  # noqa: BLE001
                say(f"\n#{n} not an image ({type(exc).__name__})")
                continue
            if first:
                pipeline.run(images, None, Applicant(), engine)          # models load: not timed
                first = False
            started = time.monotonic()
            status, res = pipeline.run(images, None, Applicant(), engine)
            secs = time.monotonic() - started
            res = res if isinstance(res, dict) else {}
            doc = res.get("document") or {}
            gaps = _empty_fields(doc) if status == "done" else []
            steps = res.get("timings") or {}
            problem = status != "done" or bool(gaps) or secs > a.slow
            summary["documents"] += 1
            summary["problems"] += problem
            if not (problem or a.all):
                continue
            what = (str(doc.get("kind") or doc.get("format")) if status == "done" else f"NOT READ {res.get('code') or status}")
            say(f"\n#{n} {what}  {secs:.1f} s" + ("  SLOW" if secs > a.slow else ""))
            if gaps:
                say("   empty: " + ", ".join(gaps))
            flags = [f.get("code", "") for f in res.get("flags", [])]
            if flags:
                say("   flags: " + ", ".join(flags))
            slow_steps = sorted(((v, k) for k, v in steps.items() if isinstance(v, (int, float)) and k != "total" and v >= 0.5),
                                reverse=True)[:10]
            if slow_steps:
                say("   steps: " + ", ".join(f"{k} {v:.1f}" for v, k in slow_steps))
            marks = sorted(k for k in steps if k.startswith(("stripMiss.", "stripRows.")))
            if marks:
                say("   strip: " + ", ".join(m.split(".", 1)[1] for m in marks))
            printed = (res.get("printed") or {})
            if printed:
                say(f"   printed page: {printed.get('status')}; fields read: " + (", ".join(sorted(printed.get("fields") or {})) or "none"))
            lines = (res.get("fields") or {}).get("textLines") if status == "done" else None
            if not lines:
                lines = _lines_without_deadline(engine, images)
            seen = set()
            for line in sorted(lines, key=lambda l: (min(p[1] for p in l["box"]) if l.get("box") else 0)):
                s = card_gaps.shape(str(line.get("text", "")))
                key = (s, line.get("lang"))
                if not s.strip() or key in seen:
                    continue
                seen.add(key)
                say(f"   [{str(line.get('lang', '?'))[:3]:>3}] {s}")
    say(f"\n{summary['documents']} documents, {summary['problems']} with a problem")
    Path(a.out).expanduser().write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"written to {a.out}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
