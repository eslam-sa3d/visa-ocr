#!/usr/bin/env python3
"""What the second reader changes (OpenShift verification A6): from a real-photo run's results.jsonl (tools/read_folder.py).

    python tools/reader_contribution.py ~/Development/visa-ocr-testdata-results13/results.jsonl

For every MRZ reading it counts how each field without a check digit was confirmed. A field confirmed only by "both readers
agree" is a decision the second reader made: without it that field would have been unverified and the document sent to
review. A reading in review because the readers disagreed is the other kind. If both counts are small on real photos, the
second reader costs more time than it is worth for that document type. Only counts are printed, never a value.
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict


def main(path: str) -> int:
    by_source: dict[str, Counter] = defaultdict(Counter)
    accepted_by_agreement = review_by_disagreement = mrz = 0
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            status = row.get("fieldStatus") or {}
            if not status:
                continue
            mrz += 1
            for name, how in status.items():
                by_source[name][how] += 1
            if row.get("needsReview") is False and "both readers agree" in status.values():
                accepted_by_agreement += 1
            if any(code in ("document_number_readers_differ", "unprotected_fields_unverified") for code in row.get("errors") or []):
                review_by_disagreement += 1
    if not mrz:
        print("no MRZ readings with fieldStatus in this file (run tools/read_folder.py from this version)")
        return 1
    print(f"MRZ readings: {mrz}")
    for name in sorted(by_source):
        print(f"  {name:14} " + ", ".join(f"{how} {n}" for how, n in by_source[name].most_common()))
    print(f"accepted only because both readers agreed on a field: {accepted_by_agreement}")
    print(f"sent to review because a field stayed unverified or the readers differed: {review_by_disagreement}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main(sys.argv[1]) if len(sys.argv) == 2 else __doc__)
