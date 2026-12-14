"""The release is built with the PaddleOCR models that were measured: their SHA-256 is in git and the build checks it."""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import fetch_models  # noqa: E402


def test_every_paddle_model_has_its_sha256_in_the_manifest():
    manifest = json.loads((ROOT / "models" / "manifest.json").read_text(encoding="utf-8"))
    recorded = {m["id"]: m.get("sha256") for m in manifest["models"] if m["id"] in fetch_models.NAMES}
    assert set(recorded) == set(fetch_models.NAMES) and all(recorded.values())


def test_the_build_fetches_and_checks_the_paddle_models():
    script = (ROOT / "tools" / "build_release.sh").read_text(encoding="utf-8")
    assert "fetch_models.py --check" in script
    assert "fetch_models.py --face" not in script          # the face models alone made an image without PaddleOCR


def test_check_finds_a_missing_or_changed_model(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "PP-OCRv5_mobile_det").mkdir()
    (tmp_path / "models" / "PP-OCRv5_mobile_det" / "inference.json").write_text("{}", encoding="utf-8")
    from app.model_registry import dir_sha256
    good = dir_sha256(tmp_path / "models" / "PP-OCRv5_mobile_det")
    models = [{"id": "PP-OCRv5_mobile_det", "path": "PP-OCRv5_mobile_det", "sha256": good, "active": True},
              {"id": "en_PP-OCRv5_mobile_rec", "path": "en_PP-OCRv5_mobile_rec", "sha256": "x", "active": True}]
    (tmp_path / "models" / "manifest.json").write_text(json.dumps({"models": models}), encoding="utf-8")
    problems = fetch_models.check(tmp_path)
    assert problems == ["en_PP-OCRv5_mobile_rec: folder models/en_PP-OCRv5_mobile_rec is missing (run python tools/fetch_models.py)"]
    (tmp_path / "models" / "PP-OCRv5_mobile_det" / "inference.json").write_text('{"changed": 1}', encoding="utf-8")
    assert any("differs" in p for p in fetch_models.check(tmp_path))
    shutil.rmtree(tmp_path / "models")
