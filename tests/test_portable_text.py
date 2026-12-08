"""Text is always read and written as UTF-8. Without an explicit encoding Python uses the system's code page, which on
Windows is cp1252: Arabic text, and any file with Arabic in it, then fails to read (seen on the Windows CI runner,
8 Dec 2026). This test fails on any system when a file in app/, tools/ or tests/ opens text without naming its encoding."""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _text_io_without_encoding(path: Path) -> list[str]:
    found = []
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(n, ast.Call):
            continue
        f = n.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        kws = {k.arg for k in n.keywords}
        if "encoding" in kws:
            continue
        if name == "open" and isinstance(f, ast.Name):
            mode = n.args[1].value if len(n.args) > 1 and isinstance(n.args[1], ast.Constant) else next(
                (k.value.value for k in n.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)), "r")
            if "b" not in str(mode):
                found.append(f"{path.relative_to(ROOT)}:{n.lineno} open()")
        elif name == "read_text" and not n.args:
            found.append(f"{path.relative_to(ROOT)}:{n.lineno} read_text()")
        elif name == "write_text" and len(n.args) == 1:
            found.append(f"{path.relative_to(ROOT)}:{n.lineno} write_text()")
        elif name in ("run", "check_output", "Popen") and ("text" in kws or "universal_newlines" in kws):
            found.append(f"{path.relative_to(ROOT)}:{n.lineno} {name}(text=True)")
    return found


def test_every_text_file_names_its_encoding():
    found = [hit for folder in ("app", "tools", "tests") for p in sorted((ROOT / folder).rglob("*.py"))
             for hit in _text_io_without_encoding(p)]
    assert not found, "text read or written without encoding=\"utf-8\" (breaks on Windows):\n" + "\n".join(found)


def test_every_script_writes_utf8_output():
    """A script's printed output (Arabic names, labels) goes out as UTF-8 even when piped to a file on Windows, where the
    default would be code page 1252 and printing Arabic would stop the script (seen on the Windows CI runner)."""
    missing = [str(p.relative_to(ROOT)) for folder in ("tools", "training") for p in sorted((ROOT / folder).glob("*.py"))
               if 'if __name__ == "__main__":' in p.read_text(encoding="utf-8")
               and "_stream.reconfigure(encoding=\"utf-8\"" not in p.read_text(encoding="utf-8")]
    assert not missing, "scripts without UTF-8 output: " + ", ".join(missing)
