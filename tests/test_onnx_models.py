"""ONNX copies of the PaddleOCR models (tools/make_onnx_models.py, PADDLE_ENGINE=onnxruntime): registered with their own
checksums beside the originals, chosen only for the ONNX engine, and retired when a new model is activated."""
import importlib.util
import os
import sys
from pathlib import Path

import pytest

from app import config
from app.model_registry import ModelInfo, Registry, dir_sha256


def _tool():
    spec = importlib.util.spec_from_file_location("mom", Path(__file__).resolve().parent.parent / "tools" / "make_onnx_models.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _models(tmp_path):
    reg = Registry(tmp_path)
    items = []
    for mid, task, lang in (("det", "text_detection", "any"), ("en_rec", "text_recognition", "en")):
        (tmp_path / mid).mkdir()
        (tmp_path / mid / "inference.json").write_text("{}", encoding="utf-8")
        (tmp_path / mid / "inference.yml").write_text("x: 1", encoding="utf-8")
        items.append(ModelInfo(id=mid, task=task, lang=lang, version="pretrained", path=mid, arch=mid,
                               sha256=dir_sha256(tmp_path / mid), active=True))
    reg.save(items)
    return reg


def _signed(tmp_path, monkeypatch):
    from app.model_registry import _HIGHEST
    monkeypatch.setenv("MANIFEST_HMAC_KEY", "k" * 32)
    monkeypatch.setenv("MANIFEST_STATE_FILE", str(tmp_path.parent / f"{tmp_path.name}-state.json"))
    _HIGHEST.clear()


def _fake_convert(src, out, opset):
    out.mkdir(parents=True, exist_ok=True)
    (out / "inference.onnx").write_bytes(b"onnx:" + (src / "inference.json").read_bytes())
    (out / "inference.yml").write_text("x: 1", encoding="utf-8")


def _ready(tmp_path, monkeypatch):
    _signed(tmp_path, monkeypatch)
    reg = _models(tmp_path)
    tool = _tool()
    monkeypatch.setattr(tool, "convert", _fake_convert)
    monkeypatch.setattr("sys.argv", ["make_onnx_models.py", "--models-dir", str(tmp_path)])
    return reg, tool


def test_copies_are_registered_and_chosen_only_for_onnx(tmp_path, monkeypatch):
    reg, tool = _ready(tmp_path, monkeypatch)
    assert tool.main() == 0
    assert reg.active("text_detection", "any").id == "det"                       # the original stays the default
    onnx = reg.active("text_detection", "any", "onnxruntime")
    assert onnx.id == "det-onnx" and reg.status(onnx) == "verified"
    assert reg.active("text_recognition", "en", "paddle").id == "en_rec"
    assert tool.main() == 0                                                       # again: replaced, not duplicated
    assert sum(1 for m in reg.models() if m.id == "det-onnx") == 1


def test_engine_setting(monkeypatch):
    monkeypatch.delenv("PADDLE_ENGINE", raising=False)
    assert config.paddle_engine() == "paddle"
    monkeypatch.setenv("PADDLE_ENGINE", "onnxruntime")
    assert config.paddle_engine() == "onnxruntime"
    monkeypatch.setenv("PADDLE_ENGINE", "something")
    assert config.paddle_engine() == "paddle"


def test_a_source_that_does_not_match_its_checksum_is_not_converted(tmp_path, monkeypatch):
    """CWE-354: a model folder changed by someone without the key must not come out as a signed, verified ONNX copy."""
    reg, tool = _ready(tmp_path, monkeypatch)
    (tmp_path / "det" / "inference.json").write_text('{"tampered": 1}', encoding="utf-8")
    with pytest.raises(SystemExit, match="does not match"):
        tool.main()
    assert not (tmp_path / "det-onnx").exists() and not any(m.id.endswith("-onnx") for m in reg.models())


def test_an_unverified_source_or_an_unchecked_manifest_is_not_converted(tmp_path, monkeypatch):
    reg, tool = _ready(tmp_path, monkeypatch)
    models = reg.models()
    models[0].sha256 = None
    reg.save(models)
    monkeypatch.setenv("ALLOW_UNVERIFIED_MODELS", "1")
    with pytest.raises(SystemExit, match="no recorded checksum"):
        tool.main()
    monkeypatch.delenv("MANIFEST_HMAC_KEY")
    with pytest.raises(SystemExit, match="MANIFEST_PUBLIC_KEY_FILE"):
        tool.main()


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links need privileges on Windows")
def test_a_link_in_a_source_folder_is_refused(tmp_path, monkeypatch):
    reg, tool = _ready(tmp_path, monkeypatch)
    os.symlink(tmp_path / "det" / "inference.yml", tmp_path / "en_rec" / "extra.yml")
    with pytest.raises(SystemExit, match="link"):
        tool.main()


def test_a_planted_onnx_folder_is_moved_aside_not_written_into(tmp_path, monkeypatch):
    reg, tool = _ready(tmp_path, monkeypatch)
    (tmp_path / "det-onnx").mkdir()
    (tmp_path / "det-onnx" / "planted.onnx").write_bytes(b"evil")
    assert tool.main() == 0
    onnx = reg.active("text_detection", "any", "onnxruntime")
    assert reg.status(onnx) == "verified" and not (tmp_path / "det-onnx" / "planted.onnx").exists()
    assert any(p.name.startswith("det-onnx.old-") for p in tmp_path.iterdir())
