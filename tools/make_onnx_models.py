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
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.model_registry import ModelInfo, Registry, dir_sha256  # noqa: E402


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--models-dir", type=Path, default=None)
    ap.add_argument("--opset", type=int, default=7, help="ONNX opset; a higher one is chosen when 7 cannot express a model")
    a = ap.parse_args()
    reg = Registry(a.models_dir)
    targets = [m for m in reg.models() if m.active and not m.engine and m.task in ("text_detection", "text_recognition")]
    if not targets:
        print("no active PaddleOCR models in the manifest")
        return 1
    copies = []
    for m in targets:
        src = reg.full_path(m)
        out = src.with_name(src.name + "-onnx")
        print(f"converting {m.id} ...", flush=True)
        convert(src, out, a.opset)
        copies.append(ModelInfo(id=f"{m.id}-onnx", task=m.task, lang=m.lang, version=m.version, path=out.name,
                                arch=m.arch, sha256=dir_sha256(out), active=True, engine="onnxruntime",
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
