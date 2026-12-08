"""The go-live check on real documents: every folder of test documents read the way the API reads them, on this machine and
offline, summed up per folder. Prints and writes counts, field names and seconds only: no name, number or date from any
document.

  .venv/bin/python tools/go_live_check.py ~/Development/visa-ocr-testdata [--out ~/Development/go_live_check.txt] [--per-folder 40]

Per folder: how many documents were read, turned back (and why), sent to a person; which kinds were found; how often each
key field came back empty (issue date included); MRZs with every check digit passing; seconds (median, 90th percentile,
slowest) and how many within 5 and within the answer deadline.
"""
from __future__ import annotations

import argparse
import os
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

os.environ.setdefault("READER_PROCESSES", "1")
os.environ.setdefault("WARM_UP", "0")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, pipeline  # noqa: E402
from app.engines import get_engine  # noqa: E402
from app.review import Applicant  # noqa: E402
from app.uploads import shrink_for_ocr  # noqa: E402

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".pdf")
MRZ_FIELDS = ("documentNumber", "surname", "givenNames", "nationality", "birthDate", "expiryDate", "sex", "issueDate")
CARD_FIELDS = ("idNumber", "name", "nationalityCode", "birthDate", "expiryDate", "issueDate")


def _empty_fields(doc: dict) -> list[str]:
    if doc.get("format") in ("TD1", "TD2", "TD3", "MRVA", "MRVB"):
        return [k for k in MRZ_FIELDS if not doc.get(k)]
    out = []
    for k in CARD_FIELDS:
        if k == "name":
            if not (doc.get("nameEn") or doc.get("nameAr") or doc.get("surname") or doc.get("givenNames")):
                out.append("name")
        elif k == "idNumber":
            if not (doc.get("idNumber") or doc.get("documentNumber") or doc.get("number")):
                out.append("idNumber")
        elif not doc.get(k):
            out.append(k)
    return out


def _images(path: Path) -> list[bytes]:
    data = path.read_bytes()
    if path.suffix.lower() == ".pdf":
        from app import pdf
        return [shrink_for_ocr(p) for p in pdf.render(data)][: config.max_files()]
    return [shrink_for_ocr(data)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("root")
    ap.add_argument("--out", default=str(Path.home() / "Development" / "go_live_check.txt"))
    ap.add_argument("--per-folder", type=int, default=40, help="documents read per folder (0: all)")
    a = ap.parse_args()
    root = Path(a.root).expanduser()
    folders = sorted({p.parent for p in root.rglob("*") if p.suffix.lower() in IMAGE_TYPES})
    out: list[str] = []

    def say(line: str = "") -> None:
        print(line, flush=True)
        out.append(line)

    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace",
                                cwd=Path(__file__).parent).stdout.strip()
    except Exception:  # noqa: BLE001
        commit = ""
    version = (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip()
    say(f"TrueZone go-live check, version {version} {commit}, {time.strftime('%Y-%m-%d %H:%M')}, {os.cpu_count()} cores")
    say(f"settings: deadline {config.response_deadline_seconds():.0f} s, printed fields {config.printed_fields_scope()}, "
        f"strip first {config.strip_first()}, face compare {config.face_compare_enabled()}")
    engine = get_engine()
    warm = next((p for f in folders for p in sorted(f.iterdir()) if p.suffix.lower() in IMAGE_TYPES), None)
    if warm:
        pipeline.run(_images(warm), None, Applicant(), engine)          # models load: not timed
    grand = Counter()
    for folder in folders:
        files = sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_TYPES)
        if a.per_folder:
            files = files[: a.per_folder]
        secs, kinds, codes, gaps, review, checks, mrz = [], Counter(), Counter(), Counter(), 0, 0, 0
        for path in files:
            try:
                images = _images(path)
            except Exception as exc:  # noqa: BLE001
                codes["upload:" + type(exc).__name__] += 1
                continue
            t = time.monotonic()
            try:
                status, res = pipeline.run(images, None, Applicant(), engine)
            except Exception as exc:  # noqa: BLE001
                codes["crash:" + type(exc).__name__] += 1
                continue
            secs.append(time.monotonic() - t)
            res = res if isinstance(res, dict) else {}
            if status != "done":
                codes[str(res.get("code") or status)] += 1
                continue
            doc = res.get("document") or {}
            kinds[str(doc.get("kind") or doc.get("format") or "?")] += 1
            review += bool(res.get("needsReview"))
            for g in _empty_fields(doc):
                gaps[g] += 1
            if doc.get("format") in ("TD1", "TD2", "TD3", "MRVA", "MRVB"):
                mrz += 1
                checks += bool(doc.get("checks")) and all((doc.get("checks") or {}).values())
        n = len(files)
        read = sum(kinds.values())
        say(f"\n{folder.relative_to(root) if folder != root else '.'}: {n} documents, {read} read, "
            f"{sum(codes.values())} not read" + (f" {dict(codes)}" if codes else ""))
        if kinds:
            say("   kinds: " + ", ".join(f"{k} {c}" for k, c in kinds.most_common()))
            say(f"   sent to a person: {review} of {read}" + (f"; MRZ with every check digit passing: {checks} of {mrz}" if mrz else ""))
            say("   empty fields: " + (", ".join(f"{g} {c}" for g, c in gaps.most_common()) or "none"))
        if secs:
            s = sorted(secs)
            p90 = s[min(len(s) - 1, int(len(s) * 0.9))]
            say(f"   seconds: median {statistics.median(s):.1f}, 90% {p90:.1f}, slowest {s[-1]:.1f}; "
                f"within 5 s {sum(x <= 5 for x in s)}, within {config.response_deadline_seconds():.0f} s "
                f"{sum(x <= config.response_deadline_seconds() - 0.6 for x in s)} of {len(s)}")
        grand.update({"documents": n, "read": read, "notRead": sum(codes.values()), "review": review,
                      "within5": sum(x <= 5 for x in secs), "withinDeadline": sum(x <= config.response_deadline_seconds() - 0.6 for x in secs),
                      "mrz": mrz, "checks": checks, "crash": sum(v for k, v in codes.items() if k.startswith("crash"))})
    say(f"\nall folders: {grand['documents']} documents, {grand['read']} read, {grand['notRead']} not read, "
        f"{grand['review']} sent to a person, crashes {grand['crash']}; MRZ every check digit {grand['checks']} of {grand['mrz']}; "
        f"within 5 s {grand['within5']}, within the deadline {grand['withinDeadline']}")
    Path(a.out).expanduser().write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"\nwritten to {a.out}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
