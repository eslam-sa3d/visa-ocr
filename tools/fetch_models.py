#!/usr/bin/env python3
"""ONE-TIME step on a machine WITH internet: download the pretrained PaddleOCR models, copy them into
models/ and record their SHA-256 in models/manifest.json. After this the service runs fully offline;
copy the whole models/ folder to the air-gapped server.

    python tools/fetch_models.py            # PaddleOCR models and the face models
    python tools/fetch_models.py --face     # only the face models (YuNet and SFace, into models/face)

The face models are checked against the SHA-256 pinned in app/face_models.py; a download that differs is deleted.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app.model_registry import dir_sha256  # noqa: E402

NAMES = {"PP-OCRv5_mobile_det": "TextDetection",
         "en_PP-OCRv5_mobile_rec": "TextRecognition",
         "arabic_PP-OCRv5_mobile_rec": "TextRecognition"}


def fetch_face_models() -> None:
    import hashlib
    import urllib.request
    from app import face_models
    folder = ROOT / "models" / "face"
    folder.mkdir(parents=True, exist_ok=True)
    for name, url in face_models.SOURCES.items():
        dst = folder / name
        if dst.is_file() and face_models.sha256(dst) == face_models.PINNED[name]:
            print(f"{name}: already present")
            continue
        print(f"downloading {name} ...")
        tmp = dst.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as out:  # noqa: S310 - fixed https URL
            shutil.copyfileobj(r, out)
        got = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if got != face_models.PINNED[name]:
            tmp.unlink()
            sys.exit(f"{name}: SHA-256 {got} is not the pinned {face_models.PINNED[name]}; nothing kept")
        tmp.replace(dst)
        print(f"  {dst} (SHA-256 checked)")


def main() -> None:
    fetch_face_models()
    if "--face" in sys.argv[1:]:
        return
    import paddleocr
    manifest_path = ROOT / "models" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    cache = Path.home() / ".paddlex" / "official_models"
    for name, cls in NAMES.items():
        print(f"downloading {name} ...")
        getattr(paddleocr, cls)(model_name=name)  # downloads into the PaddleX cache
        src = cache / name
        if not src.is_dir():
            sys.exit(f"expected {src} after download; check PaddleOCR's model cache location")
        dst = ROOT / "models" / name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".cache", ".DS_Store"))   # the model files only, not the download cache
        for m in manifest["models"]:
            if m["id"] == name:
                m["sha256"] = dir_sha256(dst)
        print(f"  copied to {dst}")
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("done. Start the service with: OCR_ENGINE=paddle-ocr uvicorn app.main:app --port 8080")


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
