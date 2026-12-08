"""tools/ocr_bakeoff.py: candidate model folders are built and verified like production ones, and the table picks safely."""
import importlib.util
import json
from pathlib import Path

from app.model_registry import Registry, dir_sha256

ROOT = Path(__file__).resolve().parent.parent


def _tool():
    spec = importlib.util.spec_from_file_location("bakeoff", ROOT / "tools" / "ocr_bakeoff.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _base(tmp_path):
    base = tmp_path / "models"
    entries = []
    for mid, task, lang in (("PP-OCRv5_mobile_det", "text_detection", "any"), ("en_PP-OCRv5_mobile_rec", "text_recognition", "en"),
                            ("arabic_PP-OCRv5_mobile_rec", "text_recognition", "ar")):
        (base / mid).mkdir(parents=True)
        (base / mid / "inference.json").write_text(mid, encoding="utf-8")
        entries.append({"id": mid, "task": task, "lang": lang, "version": "pretrained", "path": mid, "arch": mid,
                        "sha256": dir_sha256(base / mid), "active": True})
    (base / "tessdata").mkdir()
    (base / "manifest.json").write_text(json.dumps({"models": entries}), encoding="utf-8")
    return base


def test_a_candidate_folder_swaps_only_the_named_models_and_verifies(tmp_path, monkeypatch):
    for k in ("MANIFEST_PUBLIC_KEY_FILE", "MANIFEST_HMAC_KEY", "MANIFEST_HMAC_KEY_FILE"):
        monkeypatch.delenv(k, raising=False)
    tool = _tool()
    base = _base(tmp_path)
    cands = tmp_path / "cands"
    (cands / "PP-OCRv5_server_det").mkdir(parents=True)
    (cands / "PP-OCRv5_server_det" / "inference.json").write_text("server", encoding="utf-8")
    finetuned = tmp_path / "ar_rec_ft"
    finetuned.mkdir()
    (finetuned / "inference.json").write_text("ft", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    folder = tool.models_for({"name": "c", "models": {"PP-OCRv5_mobile_det": "PP-OCRv5_server_det",
                                                      "arabic_PP-OCRv5_mobile_rec": str(finetuned)}}, base, cands, work)
    reg = Registry(folder)
    det = reg.active("text_detection", "any")
    ar = reg.active("text_recognition", "ar")
    assert det.id == "PP-OCRv5_server_det" and det.architecture() == "PP-OCRv5_server_det" and reg.status(det) == "verified"
    assert ar.id == "ar_rec_ft" and ar.architecture() == "arabic_PP-OCRv5_mobile_rec" and reg.status(ar) == "verified"
    assert reg.active("text_recognition", "en").id == "en_PP-OCRv5_mobile_rec"
    assert (folder / "tessdata").is_dir()
    assert tool.models_for({"name": "current"}, base, cands, work) == base


def test_best_never_picks_a_candidate_that_accepted_a_wrong_value_or_the_form_run():
    tool = _tool()
    rows = [{"candidate": "fast-but-wrong", "fullyRightPct": 99.0, "acceptedPct": 90.0, "acceptedWrong": 1, "medianSeconds": 1},
            {"candidate": "form", "fullyRightPct": 98.0, "acceptedPct": 80.0, "acceptedWrong": 0, "medianSeconds": 5},
            {"candidate": "current", "fullyRightPct": 90.0, "acceptedPct": 40.0, "acceptedWrong": 0, "medianSeconds": 6},
            {"candidate": "server", "fullyRightPct": 94.0, "acceptedPct": 45.0, "acceptedWrong": 0, "medianSeconds": 11}]
    assert tool.best(rows)["candidate"] == "server"
    assert tool.best(rows[:1]) is None
