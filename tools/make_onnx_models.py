#!/usr/bin/env python3
"""Convert the PaddleOCR models in use to ONNX and register them, so PADDLE_ENGINE=onnxruntime can run them.

For each active text detection and recognition model in models/manifest.json, PaddleX's converter (paddle2onnx) writes
an ONNX copy into a folder next to it (<folder>-onnx). Each copy is registered with its own checksum and engine
"onnxruntime", so it is verified before every load exactly like the original; the originals are not changed. Run it again
after a new model is activated (activation retires the old copies).

On the build machine, with the PaddleOCR environment (the converter is installed once, from the internet):

    .venv-paddle/bin/paddlex --install paddle2onnx
    .venv-paddle/bin/python tools/make_onnx_models.py

Then measure before switching: .venv/bin/python tools/speed_check.py <folder> --only current,onnx
Switch with PADDLE_ENGINE=onnxruntime; without it nothing changes.

The copies are registered (and signed, when a signing key is set) as verified, so only verified models are converted: the
manifest must be checked against a key (MANIFEST_PUBLIC_KEY_FILE or MANIFEST_HMAC_KEY[_FILE]) and every source must match
its recorded checksum. Each source is copied into a private temporary folder (links and special files refused), checked
there, and converted from that copy, so files changed in the shared models folder afterwards cannot reach the ONNX copy.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.model_registry import ModelInfo, Registry, dir_sha256, verification_configured  # noqa: E402


def converter() -> str:
    found = shutil.which("paddlex", path=str(Path(sys.executable).parent)) or shutil.which("paddlex")
    if not found:
        raise SystemExit("paddlex is not installed in this environment: run this with the PaddleOCR environment's python")
    return found


def convert(src: Path, out: Path, opset: int) -> None:
    out.mkdir(parents=True, exist_ok=True)
    cmd = [converter(), "--paddle2onnx", "--paddle_model_dir", str(src), "--onnx_model_dir", str(out),
           "--opset_version", str(opset)]
    done = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode != 0 or not (out / "inference.onnx").exists():
        tail = (done.stderr or done.stdout or "").strip().splitlines()[-5:]
        raise SystemExit(f"conversion of {src.name} failed:\n" + "\n".join(tail)
                         + "\nIs the converter installed? .venv-paddle/bin/paddlex --install paddle2onnx")
    for name in ("inference.yml", "config.json"):           # how to prepare images and read the output: kept with the model
        if (src / name).exists() and not (out / name).exists():
            shutil.copy2(src / name, out / name)


def copy_plain(src: Path, dst: Path) -> None:
    """Copy a model folder file by file into dst (a new private folder), refusing links and anything but plain files and
    folders, and never following a link."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    for root, dirs, files in os.walk(src, followlinks=False):
        rel = Path(root).relative_to(src)
        for name in dirs + files:
            st = os.lstat(Path(root) / name)
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise SystemExit(f"{src.name}: {rel / name} is a link or a special file: refused")
        for name in dirs:
            (dst / rel / name).mkdir(mode=0o700)
        for name in files:
            fd = os.open(Path(root) / name, os.O_RDONLY | nofollow | getattr(os, "O_BINARY", 0))
            with os.fdopen(fd, "rb") as fin, open(dst / rel / name, "xb") as fout:
                if not stat.S_ISREG(os.fstat(fin.fileno()).st_mode):
                    raise SystemExit(f"{src.name}: {rel / name} is not a plain file: refused")
                shutil.copyfileobj(fin, fout, 1 << 20)


def put_in_place(built: Path, final: Path, digest: str) -> None:
    """Move the checked ONNX copy into the models folder. Whatever was at <folder>-onnx before is moved aside, never
    written into, and the copy is checked again once it is there."""
    if os.path.lexists(final):
        aside = final.with_name(f"{final.name}.old-{time.time_ns()}")
        os.replace(final, aside)
        print(f"  moved the old {final.name} aside to {aside.name}")
    shutil.copytree(built, final, symlinks=True)
    if dir_sha256(final) != digest:
        raise SystemExit(f"{final.name} changed while it was put in place: nothing registered")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models-dir", type=Path, default=None)
    ap.add_argument("--opset", type=int, default=7, help="ONNX opset; a higher one is chosen when 7 cannot express a model")
    a = ap.parse_args()
    if not verification_configured():
        raise SystemExit("set MANIFEST_PUBLIC_KEY_FILE (or the HMAC key) so the manifest the sources are checked against is "
                         "itself verified")
    reg = Registry(a.models_dir)
    targets = [m for m in reg.models() if m.active and not m.engine and m.task in ("text_detection", "text_recognition")]
    if not targets:
        print("no active PaddleOCR models in the manifest")
        return 1
    for m in targets:
        if not m.sha256:
            raise SystemExit(f"{m.id} has no recorded checksum: register it before converting (nothing converted)")
    copies = []
    with tempfile.TemporaryDirectory(prefix="visa-ocr-onnx-") as work:     # private (0700), outside the models folder
        for m in targets:
            src = reg.full_path(m)
            checked, built = Path(work) / f"{m.id}-src", Path(work) / f"{m.id}-onnx"
            checked.mkdir(mode=0o700)
            copy_plain(src, checked)
            if dir_sha256(checked) != m.sha256:
                raise SystemExit(f"{m.id} does not match its recorded checksum: nothing converted")
            print(f"converting {m.id} ...", flush=True)
            convert(checked, built, a.opset)
            digest = dir_sha256(built)
            out = src.with_name(src.name + "-onnx")
            put_in_place(built, out, digest)
            copies.append(ModelInfo(id=f"{m.id}-onnx", task=m.task, lang=m.lang, version=m.version, path=out.name,
                                    arch=m.arch, sha256=digest, active=True, engine="onnxruntime",
                                    source=f"{m.id} converted to ONNX by paddle2onnx (tools/make_onnx_models.py)"))
    with reg.locked():
        models = reg.models()
        ids = {c.id for c in copies}
        for m in models:                    # the copies made before stand down; one ONNX copy per task and language is in use
            if m.engine == "onnxruntime" and any(m.task == c.task and m.lang == c.lang for c in copies):
                m.active = False
        reg.save([m for m in models if m.id not in ids] + copies)
    for c in copies:
        print(f"registered {c.id} ({c.task}, {c.lang})")
    print("Measure: .venv/bin/python tools/speed_check.py <folder> --only current,onnx ; switch with PADDLE_ENGINE=onnxruntime")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    raise SystemExit(main())
