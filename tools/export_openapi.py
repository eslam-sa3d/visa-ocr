#!/usr/bin/env python3
"""Write the API description (OpenAPI 3.1) to docs/openapi.json, so other teams can build against the API and mock it
without a running service. The production service does not serve /openapi.json (API_DOCS is off), so this file is the
published contract. The release build copies it into the release folder.

    python tools/export_openapi.py            # write docs/openapi.json
    python tools/export_openapi.py --check    # exit 1 when docs/openapi.json is not the current API (CI)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TARGET = ROOT / "docs" / "openapi.json"


def spec_text() -> str:
    from app.main import app
    spec = app.openapi()
    return json.dumps(spec, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    ap.add_argument("--check", action="store_true", help="compare with docs/openapi.json instead of writing it")
    ap.add_argument("--out", default=str(TARGET), help="where to write (default docs/openapi.json)")
    args = ap.parse_args(argv)
    text = spec_text()
    out = Path(args.out)
    if args.check:
        current = out.read_text(encoding="utf-8") if out.exists() else ""
        if current != text:
            print(f"{out} is not the current API description: run python tools/export_openapi.py and commit it")
            return 1
        print(f"{out} matches the API")
        return 0
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
