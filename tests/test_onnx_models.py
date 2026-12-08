"""ONNX copies of the PaddleOCR models (tools/make_onnx_models.py, PADDLE_ENGINE=onnxruntime): registered with their own
checksums beside the originals, chosen only for the ONNX engine, and retired when a new model is activated."""
import importlib.util
from pathlib import Path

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


def test_copies_are_registered_and_chosen_only_for_onnx(tmp_path, monkeypatch):
    reg = _models(tmp_path)
    tool = _tool()

    def fake_convert(src, out, opset):
        out.mkdir(parents=True, exist_ok=True)
        (out / "inference.onnx").write_bytes(b"onnx")
        (out / "inference.yml").write_text("x: 1", encoding="utf-8")
    monkeypatch.setattr(tool, "convert", fake_convert)
    monkeypatch.setattr("sys.argv", ["make_onnx_models.py", "--models-dir", str(tmp_path)])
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
