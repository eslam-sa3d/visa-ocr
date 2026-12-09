"""Tests added with the engineering and ML review: offline behaviour, the promotion gate, label approval, the model switch and
service resilience. Each test names the finding it covers."""
import json
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "training"))
sys.path.insert(0, str(ROOT / "tools"))
import auto_train  # noqa: E402
import prepare_dataset  # noqa: E402
import register_model  # noqa: E402
from app import main  # noqa: E402
from app.engines.base import EngineOutput, EngineUnavailable  # noqa: E402
from app.engines.paddle_ocr import PaddleOcrEngine  # noqa: E402
from app.model_registry import ManifestError, ModelInfo, Registry, dir_sha256  # noqa: E402
from app.training_store import TrainingStore, approved_correction  # noqa: E402
from tests.test_auto_train import _args, _current_model, _runner, _store  # noqa: E402
from tests.test_model_and_training import MRZ, FakePaddleOCR, png_bytes, registry_with_models  # noqa: E402
from tests.approval import approve


# ---------------------------------------------------------------------------------------------------- offline (O-01, O-03)
@pytest.fixture
def no_network(monkeypatch):
    """Any attempt to open a connection or look a name up fails the test."""
    def refuse(*a, **k):
        raise AssertionError(f"network use attempted: {a[:2]}")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def test_a_document_is_read_with_the_network_blocked(no_network, monkeypatch):
    """O-03: loading the engines and reading a passport opens no socket."""
    import random
    import io
    import accuracy_matrix as A
    import make_scenarios as M
    from app import pipeline
    from app.engines import get_engine_by_name
    from app.review import Applicant
    try:
        engine = get_engine_by_name("ensemble")
        engine.rapid._load()
    except EngineUnavailable:
        pytest.skip("RapidOCR not installed")
    lines, truth = A.build("TD3", **A.rnd_case(random.Random(7), "TD3"))
    buf = io.BytesIO()
    M.draw_document({"lines": lines, "label": "x"}).convert("RGB").save(buf, "PNG")
    status, result = pipeline.run([buf.getvalue()], None, Applicant(), engine)
    assert status == "done" and result["document"]["documentNumber"] == truth["documentNumber"]


def test_training_tools_open_no_socket(no_network, tmp_path):
    """O-03: the retraining cycle (with the heavy steps replaced) and model registration stay offline."""
    _current_model(tmp_path)
    out = auto_train.cycle(_args(tmp_path, _store(tmp_path, 50)), runner=_runner(0.02, 0.05))
    assert out["outcome"] == "candidate_better_waiting_for_approval"


def test_test_page_and_training_scripts_reference_nothing_online():
    """O-03: no page asset or script fetches from the internet (documentation links in comments are not fetches)."""
    import re
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"""(src|href)\s*=\s*["'](https?:)?//""", html)
    for name in ("predict_lines.py", "finetune.sh"):
        assert "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK" in (ROOT / "training" / name).read_text(encoding="utf-8")
    assert TestClient(main.app).get("/docs").status_code == 404           # the CDN-backed API pages are off by default


def test_model_without_a_checksum_is_refused(tmp_path, monkeypatch):
    """O-01: 'unverified' no longer loads, and readiness says so; a development flag allows it."""
    fake = types.ModuleType("paddleocr")
    fake.PaddleOCR = FakePaddleOCR
    monkeypatch.setitem(sys.modules, "paddleocr", fake)
    reg = registry_with_models(tmp_path)
    models = reg.models()
    for m in models:
        m.sha256 = None
    reg.save(models)
    with pytest.raises(EngineUnavailable, match="unverified"):
        PaddleOcrEngine(registry=reg, langs=["en"]).extract([png_bytes()], None)
    monkeypatch.setenv("MODELS_DIR", str(reg.base))
    monkeypatch.setenv("OCR_ENGINE", "paddle-ocr")
    main._model_cache["at"] = 0.0
    r = TestClient(main.app).get("/readyz")
    assert r.status_code == 503 and "unverified" in r.json()["detail"]["message"]
    monkeypatch.setenv("ALLOW_UNVERIFIED_MODELS", "1")
    assert PaddleOcrEngine(registry=reg, langs=["en"]).extract([png_bytes()], None).mrz_lines == MRZ
    main._model_cache["at"] = 0.0


def test_checksum_file_catches_a_changed_or_extra_wheel(tmp_path):
    """O-02: SHA256SUMS for the wheelhouse (or any carried folder) detects a changed, missing or added file."""
    import make_checksums
    (tmp_path / "a.whl").write_bytes(b"one")
    (tmp_path / "b.whl").write_bytes(b"two")
    assert make_checksums.write(tmp_path) == 2 and make_checksums.check(tmp_path) == []
    (tmp_path / "a.whl").write_bytes(b"ONE")
    (tmp_path / "c.whl").write_bytes(b"new")
    (tmp_path / "b.whl").unlink()
    assert sorted(make_checksums.check(tmp_path)) == ["changed: a.whl", "missing: b.whl", "not listed: c.whl"]


def test_local_tesseract_model_needs_a_listed_checksum(tmp_path, monkeypatch):
    """O-04: an OCR-B model in MODELS_DIR/tessdata is used only when SHA256SUMS lists it and it matches."""
    import hashlib
    from app.engines.tesseract_mrz import TesseractMrzEngine
    data = tmp_path / "tessdata"
    data.mkdir()
    (data / "ocrb.traineddata").write_bytes(b"model")
    monkeypatch.setenv("MODELS_DIR", str(tmp_path))
    monkeypatch.delenv("TESSERACT_LANG", raising=False)
    assert TesseractMrzEngine().lang == "eng"                             # not listed: ignored
    (data / "SHA256SUMS").write_text(hashlib.sha256(b"model").hexdigest() + "  ocrb.traineddata\n", encoding="utf-8")
    assert TesseractMrzEngine().lang == "ocrb"
    (data / "ocrb.traineddata").write_bytes(b"tampered")
    assert TesseractMrzEngine().lang == "eng"


# ------------------------------------------------------------------------------------------- promotion gate (T-02..T-04)
OLD = {"cer": 0.05, "exactMatch": 0.80, "chars": 20000, "samples": 500,
       "byScript": {"arabic": {"samples": 300, "cer": 0.06}, "latin": {"samples": 200, "cer": 0.03}},
       "byGroup": {"iqama": {"samples": 250, "cer": 0.05}, "passport": {"samples": 250, "cer": 0.05}}}


def better(**changes):
    new = json.loads(json.dumps(OLD))
    new.update(cer=0.03, exactMatch=0.85)
    new["byScript"]["arabic"]["cer"], new["byScript"]["latin"]["cer"] = 0.04, 0.02
    new["byGroup"]["iqama"]["cer"], new["byGroup"]["passport"]["cer"] = 0.03, 0.03
    for path, value in changes.items():
        node = new
        *parents, leaf = path.split(".")
        for key in parents:
            node = node[key]
        node[leaf] = value
    return new


def test_gate_passes_a_model_that_is_better_everywhere():
    assert auto_train.gate(better(), OLD, 0.002) == []


@pytest.mark.parametrize("old", [None, {"cer": None}])
def test_gate_refuses_when_the_model_in_use_cannot_be_scored(old):
    """T-04: 'no score to compare with' used to count as better."""
    assert auto_train.gate(better(), old, 0.002) == ["the model in use could not be scored on the golden set"]


def test_gate_refuses_a_regression_on_one_script_or_document_type():
    assert any("arabic" in r for r in auto_train.gate(better(**{"byScript.arabic.cer": 0.07}), OLD, 0.002))
    assert any("passport" in r for r in auto_train.gate(better(**{"byGroup.passport.cer": 0.06}), OLD, 0.002))
    assert any("exactly right" in r for r in auto_train.gate(better(exactMatch=0.79), OLD, 0.002))


def test_gate_needs_a_gain_above_min_gain_and_above_the_noise():
    """T-03: on few characters a small gain is noise, however small --min-gain is."""
    assert auto_train.gate(better(cer=0.0481), OLD, 0.002) != []                      # under the noise (about 0.0031)
    assert auto_train.gate(better(cer=0.045), OLD, 0.002) == []
    assert auto_train.gate(better(cer=0.045), OLD, 0.01) != []                        # under --min-gain
    few = dict(OLD, chars=400)
    assert auto_train.gate(better(cer=0.035, chars=400), few, 0.002) != []            # 400 characters: noise is about 0.022


def test_small_buckets_are_reported_but_do_not_block():
    old = json.loads(json.dumps(OLD))
    old["byScript"]["mixed"] = {"samples": 3, "cer": 0.0}
    assert auto_train.gate(better(**{"byScript.mixed": {"samples": 3, "cer": 0.3}}), old, 0.002) == []


def test_cycle_judges_on_the_golden_set_and_fails_closed_without_one(tmp_path):
    """T-02, T-03: the gate reads the golden labels, never the file that picked the checkpoint."""
    reg = _current_model(tmp_path)
    seen = []
    args = _args(tmp_path, _store(tmp_path, 50), activate=True)
    out = auto_train.cycle(args, runner=_runner(0.02, 0.05, seen=seen))
    assert out["outcome"] == "activated" and out["gate"]["passed"] and out["undo"]
    assert seen and all(Path(s) == args.golden_dir / "labels.txt" for s in seen)
    assert reg.active("text_recognition", "ar").replaced == "cur"

    other = tmp_path / "second"
    other.mkdir()
    reg2 = _current_model(other)
    args2 = _args(other, _store(other, 50), activate=True, golden_dir=None)
    out2 = auto_train.cycle(args2, runner=_runner(0.0, 0.5))
    assert out2["outcome"] == "candidate_built_no_golden_set" and reg2.active("text_recognition", "ar").id == "cur"
    assert any(m.id == out2["candidate"]["id"] and not m.active for m in reg2.models())


def test_cycle_refuses_when_one_script_got_worse(tmp_path):
    reg = _current_model(tmp_path)
    worse_arabic = {"byScript": {"arabic": {"samples": 300, "cer": 0.09}}}
    was = {"byScript": {"arabic": {"samples": 300, "cer": 0.06}}}
    out = auto_train.cycle(_args(tmp_path, _store(tmp_path, 50), activate=True),
                           runner=_runner(0.02, 0.05, new_extra=worse_arabic, old_extra=was))
    assert out["outcome"] == "candidate_not_better_kept_current" and reg.active("text_recognition", "ar").id == "cur"
    assert any("arabic" in r for r in out["gate"]["reasons"])


def test_missing_predictions_count_as_errors():
    """T-04: a model that returns nothing for half the lines used to look perfect on the other half."""
    import evaluate
    labels = {f"passport__{i}.png": "ABCDEFGHIJ" for i in range(10)}
    half = {k: v for i, (k, v) in enumerate(labels.items()) if i < 5}
    m = evaluate.evaluate(labels, half)
    assert m["missingPredictions"] == 5 and m["cer"] == 0.5 and m["exactMatch"] == 0.5
    assert m["byGroup"]["passport"]["samples"] == 10 and m["byScript"]["latin"]["cer"] == 0.5


def test_split_never_puts_one_document_on_both_sides():
    import random
    samples = [{"doc": f"d{i % 17}", "path": f"p{i}", "text": "x"} for i in range(200)]
    for seed in range(50):
        train, val = prepare_dataset.split_by_document(samples, 0.2, random.Random(seed))
        assert val and not {s["doc"] for s in train} & {s["doc"] for s in val}


# ------------------------------------------------------------------------------------- label approval (T-01, T-10, T-13)
def _job(store: Path, name: str, record: dict | str, size=(600, 200)) -> Path:
    job = store / "jobs" / name
    (job / "images").mkdir(parents=True)
    Image.new("RGB", size, "white").save(job / "images" / "0.png")
    (job / "corrections").mkdir()
    if isinstance(record, dict) and record.get("status") == "approved" and "approvedCrops" not in record:
        from tests.approval import crops
        record = {**record, "approvedCrops": crops(job, record)}      # what the approver was shown
    text = record if isinstance(record, str) else json.dumps(record)
    (job / "corrections" / f"{time.time_ns()}.json").write_text(text, encoding="utf-8")
    return job


def _line(text, lang="en", box=(5, 5, 400, 60)):
    return {"image": 0, "box": list(box), "text": text, "lang": lang}


def _build(store: Path, tmp_path: Path, **kw):
    out = tmp_path / f"ds{time.time_ns()}"
    (out / "images").mkdir(parents=True)
    from collections import Counter
    skipped = Counter()
    return prepare_dataset.from_store(store, out, skipped=skipped, **kw), skipped


def test_only_corrections_approved_by_a_second_person_become_training_data(tmp_path):
    store = tmp_path / "store"
    _job(store, "pending1", {"status": "pending", "reviewer": "amal", "lines": [_line("ONE")]})
    _job(store, "self1", {"status": "approved", "approvedBy": "Amal", "reviewer": "amal", "lines": [_line("TWO")]})
    _job(store, "claimed1", {"status": "approved", "approvedBy": None, "reviewer": "amal", "lines": [_line("THREE")]})
    _job(store, "good1", {"status": "approved", "approvedBy": "omar", "reviewer": "amal", "lines": [_line("FOUR")]})
    samples, skipped = _build(store, tmp_path)
    assert [s["text"] for s in samples] == ["FOUR"] and skipped["notApproved"] == 3


def test_api_cannot_approve_its_own_correction_and_approval_needs_another_person(tmp_path):
    """T-01: 'status' sent by a client is ignored; the store refuses the submitter as approver."""
    ts = TrainingStore(tmp_path / "store")
    ts.save_images("job1", [png_bytes()])
    ts.save_correction("job1", {"reviewer": "amal", "submittedBy": "key123", "lines": [_line("X")]})
    job = tmp_path / "store" / "jobs" / "job1"
    assert approved_correction(job) is None and len(ts.pending()) == 1
    for same in ("amal", "AMAL ", "key123"):
        with pytest.raises(PermissionError):
            approve(ts, "job1", same)
    approve(ts, "job1", "omar")
    assert approved_correction(job)["approvedBy"] == "omar" and ts.pending() == []


def test_a_second_correction_does_not_erase_the_first(tmp_path):
    ts = TrainingStore(tmp_path / "store")
    ts.save_images("job1", [png_bytes()])
    ts.save_correction("job1", {"reviewer": "a", "lines": [_line("FIRST")]})
    ts.save_correction("job1", {"reviewer": "b", "lines": [_line("SECOND")]})
    files = sorted((tmp_path / "store" / "jobs" / "job1" / "corrections").glob("*.json"))
    assert [json.loads(f.read_text(encoding="utf-8"))["lines"][0]["text"] for f in files] == ["FIRST", "SECOND"]


def test_mrz_label_that_fails_its_check_digits_is_never_used(tmp_path):
    store = tmp_path / "store"
    bad = [MRZ[0], MRZ[1][:9] + ("0" if MRZ[1][9] != "0" else "1") + MRZ[1][10:]]
    ok = {"status": "approved", "approvedBy": "omar", "reviewer": "amal"}
    _job(store, "bad1", {**ok, "lines": [_line(bad[0]), _line(bad[1], box=(5, 70, 400, 120))]})
    _job(store, "good1", {**ok, "lines": [_line(MRZ[0]), _line(MRZ[1], box=(5, 70, 400, 120))]})
    samples, skipped = _build(store, tmp_path)
    assert {s["doc"] for s in samples} == {"good1"} and skipped["mrzLabelFailsCheckDigits"] == 1


def test_malformed_corrections_are_skipped_not_fatal(tmp_path):
    """T-10: one bad file used to stop every later retraining run."""
    store = tmp_path / "store"
    ok = {"status": "approved", "approvedBy": "omar", "reviewer": "amal"}
    _job(store, "broken1", "{not json")
    _job(store, "odd1", {**ok, "lines": [{"image": "0", "box": [1, 2, 3, 4], "text": "x"}, {"text": "no box"}, "junk",
                                         {"image": 0, "box": [5, 5, 400], "text": "short box"}, _line("KEPT")]})
    _job(store, "nolines1", {**ok, "lines": None})
    samples, skipped = _build(store, tmp_path)
    assert [s["text"] for s in samples] == ["KEPT"]
    assert skipped["unreadable"] == 1 and skipped["malformedLines"] == 4


def test_language_filter_duplicates_and_golden_crops(tmp_path):
    store = tmp_path / "store"
    ok = {"status": "approved", "approvedBy": "omar", "reviewer": "amal"}
    job = _job(store, "j1", {**ok, "lines": [_line("محمد", "ar"), _line("MOHAMMED", "en"), _line("محمد", "ar")]})
    samples, skipped = _build(store, tmp_path, lang="ar")
    assert [s["text"] for s in samples] == ["محمد"] and skipped["otherLanguage"] == 1 and skipped["duplicate"] == 1
    golden = tmp_path / "golden"
    golden.mkdir()
    with Image.open(job / "images" / "0.png") as im:
        im.convert("RGB").crop((5, 5, 400, 60)).save(golden / "passport__1.png")
    samples, skipped = _build(store, tmp_path, lang="ar", exclude=prepare_dataset.golden_hashes(golden))
    assert samples == [] and skipped["inGoldenSet"] >= 1


def test_pending_corrections_do_not_trigger_training(tmp_path):
    d = tmp_path / "store" / "jobs" / "job1"
    d.mkdir(parents=True)
    (d / "correction.json").write_text(json.dumps({"lines": [{"text": "x"}] * 50}), encoding="utf-8")       # written before approvals existed
    out = auto_train.cycle(_args(tmp_path, tmp_path / "store"), runner=_runner(0.01, 0.05))
    assert out["outcome"] == "skipped_not_enough_new_lines" and out["correctedLines"] == 0


def test_correction_records_what_the_reader_got_wrong_and_calibration_reads_it(tmp_path, monkeypatch):
    """T-13: confidence and reviewer outcome are stored together; the report turns them into a reliability table."""
    import calibration_report
    store = tmp_path / "store"
    for n, (conf, changed) in enumerate([(0.99, []), (0.99, ["surname"]), (0.6, ["surname"]), (None, [])]):
        ts = TrainingStore(store)
        ts.save_images(f"job{n}", [png_bytes()])
        ts.save_correction(f"job{n}", {"reviewer": "a", "lines": [], "ocr": {"confidence": conf, "needsReview": conf is None,
                                                                              "fieldsChanged": changed, "fieldsChecked": ["surname"]}})
    assert calibration_report.report(store, 0.97)["acceptedWithoutReview"]["documents"] == 0   # pending: not evidence
    order = [r["ocr"]["confidence"] for _, r in TrainingStore(store).pending()][:2]
    for n in range(4):
        approve(TrainingStore(store), f"job{n}", "omar")
    out = calibration_report.report(store, 0.97)
    assert out["byConfidence"]["0.95-1.00"] == {"documents": 2, "wrong": 1, "errorRate": 0.5}
    assert out["byConfidence"]["0.50-0.80"]["wrong"] == 1 and out["byConfidence"]["no confidence"]["documents"] == 1
    assert out["acceptedWithoutReview"] == {"documents": 2, "wrong": 1, "errorRate": 0.5}
    assert order == [0.6, 0.99]                                                                     # least confident first


# ------------------------------------------------------------------------------------------ model switch (T-05..T-07, S-01)
def _fake_paddle(monkeypatch, cls=FakePaddleOCR):
    fake = types.ModuleType("paddleocr")
    fake.PaddleOCR = cls
    monkeypatch.setitem(sys.modules, "paddleocr", fake)


def _add_model(reg: Registry, model_id: str, activate=True, content=b"new", sha=True):
    (reg.base / model_id).mkdir()
    (reg.base / model_id / "w.bin").write_bytes(content)
    with reg.locked():
        models = reg.models()
        if activate:
            for m in models:
                if m.task == "text_recognition" and m.lang == "ar":
                    m.active = False
        reg.save(models + [ModelInfo(id=model_id, task="text_recognition", lang="ar", version="t2", path=model_id, active=activate,
                                     sha256=dir_sha256(reg.base / model_id) if sha else "0" * 64)])


def test_half_written_or_broken_manifest_keeps_the_models_in_use(tmp_path, monkeypatch):
    """T-05: a manifest that cannot be read is an error to log, not a reason to stop reading documents."""
    _fake_paddle(monkeypatch)
    reg = registry_with_models(tmp_path)
    engine = PaddleOcrEngine(registry=reg, langs=["en", "ar"])
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_ar"
    whole = reg.manifest_path.read_text(encoding="utf-8")
    reg.manifest_path.write_text(whole[:len(whole) // 2], encoding="utf-8")
    with pytest.raises(ManifestError):
        reg.models()
    out = engine.extract([png_bytes()], "passport")
    assert out.mrz_lines == MRZ and out.fields["models"]["ar"]["id"] == "rec_ar"
    assert not list(reg.base.glob("*.tmp"))


def test_a_bad_new_model_is_refused_and_the_old_one_stays(tmp_path, monkeypatch):
    """T-07: wrong checksum on the newly activated model: the previous readers keep serving."""
    _fake_paddle(monkeypatch)
    reg = registry_with_models(tmp_path)
    engine = PaddleOcrEngine(registry=reg, langs=["en", "ar"])
    engine.extract([png_bytes()], "passport")
    _add_model(reg, "rec_bad", sha=False)
    out = engine.extract([png_bytes()], "passport")
    assert out.fields["models"]["ar"]["id"] == "rec_ar"
    _add_model(reg, "rec_good")                      # the next change is picked up normally
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_good"


def test_a_model_that_loads_but_cannot_read_is_refused(tmp_path, monkeypatch):
    """T-07: the new readers are tried on a blank image before they take over."""
    class Picky(FakePaddleOCR):
        def predict(self, array):
            if "rec_broken" in str(self.kwargs.get("text_recognition_model_dir")) or getattr(self, "broken", False):
                raise RuntimeError("weights do not match the architecture")
            return super().predict(array)

        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.broken = "rec_broken" in str(kwargs.get("text_recognition_model_dir"))
    _fake_paddle(monkeypatch, Picky)
    reg = registry_with_models(tmp_path)
    engine = PaddleOcrEngine(registry=reg, langs=["en", "ar"])
    engine.extract([png_bytes()], "passport")
    _add_model(reg, "rec_broken")
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_ar"


def test_reads_during_repeated_switches_never_fail(tmp_path, monkeypatch):
    """T-05, T-07: eight readers while a model is activated again and again: no failed read, and every result names a
    model that existed."""
    _fake_paddle(monkeypatch)
    reg = registry_with_models(tmp_path)
    engine = PaddleOcrEngine(registry=reg, langs=["en", "ar"])
    engine.extract([png_bytes()], "passport")
    stop, errors, seen = threading.Event(), [], set()

    def read():
        while not stop.is_set():
            try:
                seen.add(engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"])
            except Exception as exc:  # noqa: BLE001
                errors.append(repr(exc))

    threads = [threading.Thread(target=read) for _ in range(8)]
    [t.start() for t in threads]
    ids = [f"rec_s{i}" for i in range(25)]
    for model_id in ids:
        _add_model(reg, model_id)
        time.sleep(0.005)
    time.sleep(0.05)
    stop.set()
    [t.join() for t in threads]
    assert errors == [] and seen <= {"rec_ar", *ids} and len(seen) > 1
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == ids[-1]


def test_two_writers_do_not_lose_an_entry(tmp_path):
    """T-05: the retraining timer and an operator registering at the same moment."""
    base = tmp_path / "models"
    for i in range(6):
        (base / f"m{i}").mkdir(parents=True)
        (base / f"m{i}" / "w").write_text(str(i), encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, str(ROOT / "training" / "register_model.py"), "--id", f"m{i}", "--task",
                               "text_recognition", "--lang", "ar", "--version", "v", "--path", f"m{i}", "--models-dir", str(base)])
             for i in range(6)]
    assert [pr.wait() for pr in procs] == [0] * 6
    assert sorted(m.id for m in Registry(base).models()) == [f"m{i}" for i in range(6)]


def test_rollback_and_activate_existing(tmp_path):
    """T-06: one command back to the model before; a registered candidate can be made live; the same id is not taken twice."""
    base = tmp_path / "models"
    reg = Registry(base)
    for name in ("v1", "v2", "v3"):
        (base / name).mkdir(parents=True)
        (base / name / "w").write_text(name, encoding="utf-8")
    mk = lambda name, cer: ModelInfo(id=name, task="text_recognition", lang="ar", version=name, path=name, metrics={"cer": cer})  # noqa: E731
    register_model.register(reg, mk("v1", 0.05), activate=True, force=False)
    register_model.register(reg, mk("v2", 0.03), activate=True, force=False)
    register_model.register(reg, mk("v3", 0.04), activate=False, force=False)
    assert reg.active("text_recognition", "ar").id == "v2" and reg.active("text_recognition", "ar").replaced == "v1"
    assert register_model.rollback(reg, "text_recognition", "ar") == ("v1", "v2")
    assert reg.active("text_recognition", "ar").id == "v1"
    assert register_model.activate_existing(reg, "v3") == ("v3", "v1")
    (base / "v2" / "w").write_text("tampered", encoding="utf-8")
    with pytest.raises(SystemExit, match="mismatch"):
        register_model.activate_existing(reg, "v2")
    with pytest.raises(SystemExit, match="already registered"):
        register_model.register(reg, mk("v1", 0.01), activate=False, force=False)
    with pytest.raises(SystemExit, match="in use"):
        register_model.register(reg, mk("v3", 0.01), activate=False, force=False, replace=True)


def test_signed_manifest_and_paths_outside_the_models_folder(tmp_path, monkeypatch):
    """S-01: with a key set, a manifest edited without the key is refused; a model path may not leave the folder."""
    reg = registry_with_models(tmp_path)
    monkeypatch.setenv("MANIFEST_HMAC_KEY", "k" * 40)
    with pytest.raises(ManifestError, match="signature"):
        reg.models()                                           # written before the key existed: not signed
    monkeypatch.delenv("MANIFEST_HMAC_KEY")
    models = reg.models()
    monkeypatch.setenv("MANIFEST_HMAC_KEY", "k" * 40)
    reg.save(models)
    assert len(reg.models()) == 3
    data = json.loads(reg.manifest_path.read_text(encoding="utf-8"))
    data["models"][0]["sha256"] = "0" * 64                     # someone with write access but no key
    reg.manifest_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ManifestError, match="signature"):
        reg.models()
    monkeypatch.delenv("MANIFEST_HMAC_KEY")
    outside = ModelInfo(id="x", task="text_recognition", lang="ar", version="v", path="../outside")
    with pytest.raises(ManifestError):
        reg.full_path(outside)
    assert reg.status(outside) == "mismatch"


# --------------------------------------------------------------------------------- automation safety (T-08, T-09, T-11, T-14)
def test_training_that_keeps_failing_on_the_same_data_is_not_repeated_forever(tmp_path):
    from datetime import datetime, timedelta, timezone
    _current_model(tmp_path)
    args = _args(tmp_path, _store(tmp_path, 50))
    t0 = datetime(2026, 11, 1, 2, 0, tzinfo=timezone.utc)
    outcomes = [auto_train.cycle(args, runner=_runner(0.02, 0.05, fail_training=True), now=t0 + timedelta(days=7 * i))["outcome"]
                for i in range(4)]
    assert outcomes == ["training_failed", "training_failed", "skipped_training_failed_before_on_this_data",
                        "skipped_training_failed_before_on_this_data"]


def test_a_lock_left_by_a_dead_run_is_cleared(tmp_path):
    lock = tmp_path / "auto_train.lock"
    lock.write_text("999999999", encoding="utf-8")                                 # no such process
    auto_train.take_lock(lock)
    assert lock.read_text(encoding="utf-8") == str(__import__("os").getpid())
    with pytest.raises(SystemExit, match="Another run"):
        auto_train.take_lock(lock)                               # this process is alive and holds it


def test_run_report_is_kept_and_old_candidates_and_checkpoints_are_pruned(tmp_path):
    from datetime import datetime, timedelta, timezone
    reg = _current_model(tmp_path)
    store = _store(tmp_path, 50)
    t0 = datetime(2026, 11, 1, 2, 0, tzinfo=timezone.utc)
    reports = []
    for i in range(4):
        (store / "jobs" / "job1" / "correction.json").write_text(json.dumps(
            {"status": "approved", "approvedBy": "b", "reviewer": "a", "lines": [{"text": "x"}] * (50 * (i + 1))}), encoding="utf-8")
        reports.append(auto_train.cycle(_args(tmp_path, store, keep_candidates=2), runner=_runner(0.06, 0.05),
                                        now=t0 + timedelta(days=7 * i)))
    work = tmp_path / "work"
    history = [json.loads(ln) for ln in (work / "history.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(history) == 4 and all(h["dataset"]["datasetSha256"] and h["training"]["seed"] == 1 for h in history)
    assert json.loads((work / reports[-1]["run"] / "report.json").read_text(encoding="utf-8"))["outcome"] == "candidate_not_better_kept_current"
    auto = sorted(m.id for m in reg.models() if "_rec_auto_" in m.id)
    assert auto == [r["candidate"]["id"] for r in reports[-2:]] and reports[-1]["prunedCandidates"]
    assert sorted(p.name for p in reg.base.iterdir() if p.is_dir()) == sorted(["cur", *auto])
    assert not list(work.rglob("out/train"))


@pytest.mark.skipif(sys.platform == "win32", reason="finetune.sh is a bash script for the Linux training host")
def test_finetune_refuses_to_train_from_scratch_or_from_unverified_weights(tmp_path):
    env = {"PATH": __import__("os").environ["PATH"], "PADDLEOCR_DIR": str(tmp_path), "BASE_CONFIG": "c.yml",
           "DATA_DIR": str(tmp_path), "OUT_DIR": str(tmp_path / "out")}
    sh = lambda **extra: subprocess.run(["bash", str(ROOT / "training" / "finetune.sh")], env={**env, **extra},  # noqa: E731
                                        capture_output=True, text=True, encoding="utf-8", errors="replace")
    r = sh()
    assert r.returncode == 1 and "PRETRAINED is not set" in r.stderr
    (tmp_path / "w.pdparams").write_bytes(b"weights")
    r = sh(PRETRAINED=str(tmp_path / "w"))
    assert r.returncode == 1 and "PRETRAINED_SHA256" in r.stderr
    r = sh(PRETRAINED=str(tmp_path / "w"), PRETRAINED_SHA256="0" * 64)
    assert r.returncode == 1 and "does not match" in r.stderr


# ------------------------------------------------------------------------------------- service resilience (L-01..L-06, P-01)
MRZ_OUT = EngineOutput(engine="rapid-ocr", mrz_lines=list(MRZ), mrz_confidence=0.98, fields={"textLines": []})


def _ensemble(monkeypatch, tesseract, rapid):
    from app.engines import ensemble
    eng = ensemble.EnsembleEngine()
    monkeypatch.setattr(eng.tesseract, "extract", tesseract)
    monkeypatch.setattr(eng.rapid, "extract", rapid)
    monkeypatch.setattr(eng.rapid, "page_text", lambda images, seconds: [])
    return eng


def _raise(exc):
    def f(images, hint):
        raise exc
    return f


def test_ensemble_survives_a_tesseract_failure(monkeypatch):
    """L-01: a Tesseract timeout or a missing binary used to fail the job although RapidOCR had read the MRZ."""
    for failure in (RuntimeError("Tesseract process timeout"), EngineUnavailable("Tesseract binary not found")):
        out = _ensemble(monkeypatch, _raise(failure), lambda i, h: MRZ_OUT).extract([png_bytes()], None)
        assert out.mrz_lines == MRZ and out.engine == "ensemble" and out.fields["readers"]["failed"] == ["tesseract"]
        assert "agreedFields" not in out.fields                 # one reader: nothing is "agreed"


def test_ensemble_survives_a_rapidocr_failure_and_reports_when_both_fail(monkeypatch):
    t_out = EngineOutput(engine="tesseract-mrz", mrz_lines=list(MRZ))
    out = _ensemble(monkeypatch, lambda i, h: t_out, _raise(ValueError("decoder"))).extract([png_bytes()], None)
    assert out.mrz_lines == MRZ
    with pytest.raises(EngineUnavailable):
        _ensemble(monkeypatch, _raise(EngineUnavailable("a")), _raise(EngineUnavailable("b"))).extract([png_bytes()], None)
    with pytest.raises(RuntimeError):
        _ensemble(monkeypatch, _raise(RuntimeError("x")), _raise(EngineUnavailable("b"))).extract([png_bytes()], None)


def test_stuck_job_is_failed_and_gives_its_place_back(tmp_path, monkeypatch):
    """L-02: a job that never finishes no longer holds one of the MAX_PENDING_JOBS places until restart."""
    from app.jobs import JobStore, SqliteJobStore
    monkeypatch.setenv("JOB_MAX_SECONDS", "30")
    for store in (JobStore(), SqliteJobStore(str(tmp_path / "j.db"))):
        job = store.create_if_room("c", "o", 1)
        store.update(job.id, status="processing")
        assert store.create_if_room("c", "o", 1) is None
        if isinstance(store, JobStore):
            store._jobs[job.id] = (time.time() - 31, store._jobs[job.id][1])
        else:
            with store._conn() as c:
                c.execute("UPDATE jobs SET created_ts = created_ts - 31")
        assert store.create_if_room("c", "o", 1) is not None
        got = store.get(job.id)
        assert got.status == "failed" and got.error["code"] == "timed_out"


def test_first_requests_build_the_readers_once(monkeypatch):
    """L-03, P-01: ten first requests at once build RAPIDOCR_SESSIONS readers, not ten, and time the machine once."""
    from app.engines import rapid_ocr
    built, timed = [], []

    class Slow:
        def __init__(self):
            time.sleep(0.05)
            built.append(1)

        def __call__(self, *a, **k):
            timed.append(1)
            return [], None
    fake = types.ModuleType("rapidocr_onnxruntime")
    fake.RapidOCR = Slow
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", fake)
    monkeypatch.setenv("RAPIDOCR_SESSIONS", "2")
    eng = rapid_ocr.RapidOcrEngine()
    threads = [threading.Thread(target=eng._load) for _ in range(10)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(built) == 2 and len(timed) == 1 and eng._sessions.qsize() == 2
    with eng._session() as a, eng._session() as b:            # two documents are read at the same time
        assert a is not b and eng._sessions.qsize() == 0
    assert eng._sessions.qsize() == 2


def test_jobs_in_flight_are_marked_when_the_service_stops(monkeypatch):
    """L-06: a caller polling a job that died with the process gets an answer."""
    job = main.store.create_if_room("c", "anonymous", 100)
    with main._inflight_lock:
        main._inflight.add(job.id)
    with TestClient(main.app):
        pass                                                   # start and stop the service
    with main._inflight_lock:
        main._inflight.discard(job.id)
    got = main.store.get(job.id)
    assert got.status == "failed" and got.error["code"] == "service_restarted"


def test_errors_are_logged_without_document_values(caplog):
    """S-04: the log names the error type and the place, never the message (it can repeat a date or a number)."""
    from app import pipeline
    from app.review import Applicant

    class Boom:
        name = "boom"

        def extract(self, images, hint):
            raise ValueError("Invalid isoformat string: '1985-13-45 SECRETNAME'")
    with caplog.at_level("ERROR", logger="visa-ocr"):
        status, payload = pipeline.run([png_bytes()], None, Applicant(), Boom())
    assert status == "failed" and payload == {"code": "internal_error", "message": "Processing failed"}
    text = caplog.text
    assert "ValueError" in text and "test_review_fixes.py" in text and "SECRETNAME" not in text and "1985" not in text


def test_model_status_is_not_rehashed_while_files_are_unchanged(tmp_path, monkeypatch):
    """S-05, P-03: asking for the model list again and again reads the model files once."""
    from app import model_registry
    reg = registry_with_models(tmp_path)
    calls = []
    real = model_registry.dir_sha256
    monkeypatch.setattr(model_registry, "dir_sha256", lambda p: calls.append(p) or real(p))
    m = reg.models()[0]
    model_registry._HASH_CACHE.clear()
    assert [reg.status(m, fresh=False) for _ in range(5)] == ["verified"] * 5 and len(calls) == 1
    time.sleep(0.01)
    (reg.full_path(m) / "w.bin").write_bytes(b"changed!")
    assert reg.status(m, fresh=False) == "mismatch" and len(calls) == 2
    assert reg.status(m) == "mismatch" and len(calls) == 3      # a load always hashes


def test_readiness_reminds_until_storage_encryption_is_confirmed(tmp_path, monkeypatch):
    """S-02: the service cannot see whether its volumes are encrypted, so it keeps saying so until the operator confirms."""
    monkeypatch.setenv("OCR_ENGINE", "ensemble")
    monkeypatch.setenv("JOB_DB_PATH", str(tmp_path / "jobs.db"))
    client = TestClient(main.app)
    assert any("not encrypted" in w for w in client.get("/readyz").json().get("warnings", []))
    monkeypatch.setenv("DATA_AT_REST_ENCRYPTED", "1")
    assert "warnings" not in client.get("/readyz").json()


@pytest.mark.skipif(sys.platform == "win32", reason="Linux and macOS quoting; Windows takes the short 8.3 form")
def test_tessdata_path_with_a_space_is_quoted(monkeypatch):
    """S-06"""
    import shlex
    from app.engines.tesseract_mrz import TesseractMrzEngine
    monkeypatch.setenv("TESSERACT_LANG", "eng")
    monkeypatch.setenv("TESSERACT_DATA_DIR", "/opt/my models/tessdata")
    seen = {}

    class FakeTess:
        def image_to_string(self, img, lang, config, timeout):
            seen["config"] = config
            return ""
    eng = TesseractMrzEngine()
    from PIL import ImageOps
    monkeypatch.setattr(eng, "_deps", lambda: (FakeTess(), Image, ImageOps))
    monkeypatch.setenv("OCR_SEARCH_SECONDS", "0.3")
    eng.extract([png_bytes()], None)
    parts = shlex.split(seen["config"])
    assert parts[parts.index("--tessdata-dir") + 1] == "/opt/my models/tessdata"


# ------------------------------------------------------------------------------------------------- accuracy (A-02, A-05)
def test_printed_page_settles_a_look_alike_in_the_optional_data():
    """A-02: readers differ only at 6/G in the personal number and the page shows it: the page decides, nothing is unconfirmed."""
    from app.engines.ensemble import _agree_except_optional, _printed_choice
    from app.mrz import parse_mrz

    class P:
        def __init__(self, v):
            self.optional_data = v
    page = [{"text": "Personal No. G901317"}, {"text": "MAROC"}]
    assert _printed_choice(P("G901317"), P("6901317"), page) == 0
    assert _printed_choice(P("6901317"), P("G901317"), page) == 1
    assert _printed_choice(P("6901317"), P("G901317"), [{"text": "nothing useful"}]) is None
    assert _printed_choice(P("6901317"), P("G901317"), page + [{"text": "6901317"}]) is None      # both shown: no decision
    assert _printed_choice(P("G9"), P("69"), [{"text": "G9"}]) is None                             # too short to trust
    assert parse_mrz and callable(_agree_except_optional)


def test_hijri_expiry_is_converted_with_a_margin():
    """A-05: a Hijri expiry is no longer always 'not checked': clearly expired and clearly valid are decided."""
    from datetime import date
    from app.textutil import hijri_to_gregorian
    from app.visual_zone import hijri_expiry_flag
    assert abs((hijri_to_gregorian(1446, 1, 1) - date(2024, 7, 7)).days) <= 2          # 1 Muharram 1446
    assert abs((hijri_to_gregorian(1447, 9, 1) - date(2026, 2, 18)).days) <= 2         # 1 Ramadan 1447
    assert hijri_to_gregorian(1447, 13, 1) is None
    today = date(2026, 11, 18)
    for when, code, severity in (("1430-01-01", "document_expired", "error"), ("1455-01-01", "expiry_hijri_converted", "warning"),
                                 ("1448-06-08", "expiry_hijri_not_checked", "error")):
        doc = {"expiryDate": when}
        flag = hijri_expiry_flag(doc, today, auto_accept=True)
        assert (flag.code, flag.severity) == (code, severity), when
        assert doc["expiryDateGregorianApprox"]


def test_real_specimens_regression():
    """A-01: reads a labelled folder of real documents kept OUTSIDE the repository (set REAL_SAMPLES_DIR). A field the service
    accepted without review and got wrong fails the test; so does accuracy under REAL_SAMPLES_MIN_CORRECT (default 0.9)."""
    import os
    folder = os.environ.get("REAL_SAMPLES_DIR")
    if not folder:
        pytest.skip("REAL_SAMPLES_DIR is not set")
    import accuracy_real
    report = accuracy_real.run(Path(folder))
    assert report["wronglyAccepted"] == [], report["wronglyAccepted"]
    assert report["documentsCorrect"] / max(report["documents"], 1) >= float(os.environ.get("REAL_SAMPLES_MIN_CORRECT", "0.9"))


# --------------------------------------------------------------------------------------------- encryption at rest (S-02)
@pytest.fixture
def data_key(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    key_file = tmp_path / "data.key"
    key_file.write_text(Fernet.generate_key().decode() + "\n", encoding="utf-8")
    monkeypatch.setenv("DATA_KEY_FILE", str(key_file))
    return key_file


def test_training_store_and_job_database_are_encrypted_with_a_key(tmp_path, data_key, monkeypatch):
    """S-02: with DATA_KEY_FILE set, no image, correction or result is readable in the files; everything still works."""
    from app import crypto
    from app.jobs import SqliteJobStore
    ts = TrainingStore(tmp_path / "store")
    image = png_bytes()
    ts.save_images("job1", [image])
    ts.save_correction("job1", {"reviewer": "amal", "lines": [_line("SECRETSURNAME")]})
    approve(ts, "job1", "omar")
    job = tmp_path / "store" / "jobs" / "job1"
    raw_files = [p.read_bytes() for p in job.rglob("*") if p.is_file()]
    assert all(b.startswith(crypto.PREFIX) for b in raw_files) and not any(b"SECRETSURNAME" in b or b"PNG" in b[:8] for b in raw_files)
    assert approved_correction(job)["lines"][0]["text"] == "SECRETSURNAME"
    samples, skipped = _build(tmp_path / "store", tmp_path)
    assert [s["text"] for s in samples] == ["SECRETSURNAME"] and not skipped["unreadableImage"]

    db = tmp_path / "jobs.db"
    store = SqliteJobStore(str(db))
    j = store.create("c", "o")
    store.update(j.id, status="done", result={"document": {"surname": "SECRETSURNAME"}})
    assert store.get(j.id).result["document"]["surname"] == "SECRETSURNAME"
    with store._conn() as c:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert b"SECRETSURNAME" not in db.read_bytes()

    r = monkeypatch.setenv("JOB_DB_PATH", str(db))
    monkeypatch.setenv("OCR_ENGINE", "ensemble")
    assert "warnings" not in TestClient(main.app).get("/readyz").json() and r is None      # the service encrypts: no reminder


def test_key_rotation_wrong_key_and_data_written_before_the_key(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    from app import crypto
    monkeypatch.delenv("DATA_KEY_FILE", raising=False)
    assert crypto.seal(b"plain") == b"plain" and crypto.unseal(b"plain") == b"plain"      # no key: nothing changes
    key_file = tmp_path / "k"
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    key_file.write_text(old + "\n", encoding="utf-8")
    monkeypatch.setenv("DATA_KEY_FILE", str(key_file))
    sealed = crypto.seal(b"passport image")
    assert sealed != b"passport image" and crypto.unseal(sealed) == b"passport image"
    with pytest.raises(crypto.DataKeyError):                                              # plain data is refused...
        crypto.unseal(b"written before the key")
    monkeypatch.setenv("DATA_ALLOW_PLAINTEXT_READ", "1")                                  # ...unless a migration says so
    assert crypto.unseal(b"written before the key") == b"written before the key"
    monkeypatch.delenv("DATA_ALLOW_PLAINTEXT_READ")
    assert crypto.unseal_json(crypto.seal_json({"a": "ب"})) == {"a": "ب"} and "enc" in crypto.seal_json({"a": 1})
    time.sleep(0.02)
    key_file.write_text(new + "\n" + old + "\n", encoding="utf-8")                                         # rotate: new on top, old kept
    import os
    os.utime(key_file, (time.time() + 5, time.time() + 5))
    assert crypto.unseal(sealed) == b"passport image" and crypto.unseal(crypto.seal(b"x")) == b"x"
    key_file.write_text(new + "\n", encoding="utf-8")                                                       # old key removed too early
    os.utime(key_file, (time.time() + 10, time.time() + 10))
    with pytest.raises(crypto.DataKeyError):
        crypto.unseal(sealed)
    with pytest.raises(crypto.DataKeyError):
        crypto.unseal(sealed[:-4] + b"AAAA")                                              # changed data is refused, not read
    key_file.write_text("not a key\n", encoding="utf-8")
    os.utime(key_file, (time.time() + 15, time.time() + 15))
    with pytest.raises(crypto.DataKeyError):
        crypto.enabled()


# ------------------------------------------------------------------------------------ shared text detection (P-02)
def _shared_paddle(monkeypatch, calls, det_fail=False, rec_short=False):
    """Stand-ins with the result shapes of PaddleOCR 3.7 (TextDetection: dt_polys; TextRecognition: rec_text, rec_score) and
    of the PaddleX helpers (SortQuadBoxes returns the boxes top to bottom, CropByPolys returns one image per box)."""
    import numpy as np

    class Det:
        def __init__(self, **kw):
            calls.append(("det_load", kw["model_name"]))

        def predict(self, array):
            calls.append(("detect", array.shape))
            if det_fail and array.shape[0] > 64:
                raise RuntimeError("detector broke")
            if array.shape[0] <= 64:
                return [{"dt_polys": []}]
            return [{"dt_polys": [np.array([[0, 20], [90, 20], [90, 29], [0, 29]]), np.array([[0, 0], [90, 0], [90, 9], [0, 9]]),
                                  np.array([[0, 40], [90, 40], [90, 49], [0, 49]])]}]

    class Rec:
        def __init__(self, **kw):
            self.name = kw["model_name"]
            calls.append(("rec_load", self.name))

        def predict(self, crops):
            calls.append(("recognise", self.name, len(crops)))
            texts = [MRZ[0], MRZ[1], "١٢٣" if "ar" in self.name else "123"]
            out = [{"rec_text": t, "rec_score": 0.99 if "en" in self.name else 0.9} for t in texts]
            return out[:-1] if rec_short else out

    fake = types.ModuleType("paddleocr")
    fake.TextDetection, fake.TextRecognition, fake.PaddleOCR = Det, Rec, FakePaddleOCR
    monkeypatch.setitem(sys.modules, "paddleocr", fake)
    comp = types.ModuleType("paddlex.inference.pipelines.components")
    comp.SortQuadBoxes = lambda: (lambda polys: sorted(polys, key=lambda q: q[0][1]))
    comp.CropByPolys = lambda det_box_type="quad": (lambda img, polys: [img[int(q[0][1]):int(q[2][1]) or 1, :] for q in polys])
    for name in ("paddlex", "paddlex.inference", "paddlex.inference.pipelines"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, "paddlex.inference.pipelines.components", comp)
    monkeypatch.setenv("PADDLE_SHARED_DETECTION", "1")


def test_shared_detection_finds_text_once_and_reads_it_per_language(tmp_path, monkeypatch):
    """P-02: with two languages the page is searched for text once, not twice, and the result is the same."""
    monkeypatch.setenv("PADDLE_ONE_LANGUAGE", "0")       # this test is about every language reading every box
    calls = []
    _shared_paddle(monkeypatch, calls)
    reg = registry_with_models(tmp_path)
    out = PaddleOcrEngine(registry=reg, langs=["en", "ar"]).extract([png_bytes()], "passport")
    assert out.mrz_lines == MRZ and out.mrz_confidence is not None
    assert out.fields["models"] == {"en": {"id": "rec_en", "version": "t", "detector": "det"},
                                    "ar": {"id": "rec_ar", "version": "t", "detector": "det"}}
    page_detects = [c for c in calls if c[0] == "detect" and c[1][0] > 64]
    assert len(page_detects) == 1 and [c[1] for c in calls if c[0] == "recognise" and c[2] == 3] == ["rec_en", "rec_ar"]
    assert len(out.fields["textLines"]) == 3                               # one reading kept per box
    assert {ln["text"] for ln in out.fields["textLines"]} >= set(MRZ)

    monkeypatch.setenv("PADDLE_SHARED_DETECTION", "0")                     # switched off: the usual pipeline, same answer
    usual = PaddleOcrEngine(registry=reg, langs=["en", "ar"]).extract([png_bytes()], "passport")
    assert usual.mrz_lines == out.mrz_lines and usual.fields["models"] == out.fields["models"]


@pytest.mark.parametrize("fault", ["det_fail", "rec_short"])
def test_shared_detection_falls_back_to_the_usual_path_on_any_failure(tmp_path, monkeypatch, fault, caplog):
    calls = []
    _shared_paddle(monkeypatch, calls, **{fault: True})
    engine = PaddleOcrEngine(registry=registry_with_models(tmp_path), langs=["en", "ar"])
    with caplog.at_level("ERROR", logger="visa-ocr"):
        out = engine.extract([png_bytes()], "passport")
    assert out.mrz_lines == MRZ and engine._shared_off and "shared text detection failed" in caplog.text
    n = len(calls)
    assert engine.extract([png_bytes()], "passport").mrz_lines == MRZ and len(calls) == n      # not tried again


def test_shared_detection_refuses_unverified_models_and_follows_a_model_switch(tmp_path, monkeypatch):
    calls = []
    _shared_paddle(monkeypatch, calls)
    reg = registry_with_models(tmp_path)
    engine = PaddleOcrEngine(registry=reg, langs=["en", "ar"])
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_ar"
    _add_model(reg, "rec_bad", sha=False)                                  # wrong checksum: the reader in use stays
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_ar" and not engine._shared_off
    _add_model(reg, "rec_new")
    assert engine.extract([png_bytes()], "passport").fields["models"]["ar"]["id"] == "rec_new"


def test_a_file_manager_looking_at_a_model_folder_does_not_break_its_checksum(tmp_path):
    reg = registry_with_models(tmp_path)
    m = reg.models()[0]
    (reg.full_path(m) / ".DS_Store").write_bytes(b"finder was here")
    assert reg.status(m) == "verified"
    (reg.full_path(m) / "extra.bin").write_bytes(b"a real change")
    assert reg.status(m) == "mismatch"


def _folder(root: Path, files: dict) -> Path:
    root.mkdir(parents=True)
    for name, data in files.items():
        (root / name).write_bytes(data)
    return root


def test_model_folder_digest_cannot_be_kept_by_moving_bytes_between_files(tmp_path):
    """F11: names and contents were fed to the hash with no separator, so a different layout of the same bytes had the
    same digest (a cut-off config with its tail moved into a new file)."""
    whole = _folder(tmp_path / "whole", {"inference.yml": b"head: 1\nzzcharacter_dict: [a, b]\n"})
    split = _folder(tmp_path / "split", {"inference.yml": b"head: 1\n", "zz": b"character_dict: [a, b]\n"})
    cut = _folder(tmp_path / "cut", {"a": b"x", "b": b"Q"})
    joined = _folder(tmp_path / "joined", {"a": b"xbQ"})
    shifted = _folder(tmp_path / "shifted", {"ab": b"c"})
    plain = _folder(tmp_path / "plain", {"a": b"bc"})
    assert len({dir_sha256(whole), dir_sha256(split)}) == 2
    assert len({dir_sha256(cut), dir_sha256(joined)}) == 2          # "a"+"x"+"b"+"Q" and "a"+"xbQ" were the same stream
    assert len({dir_sha256(shifted), dir_sha256(plain)}) == 2       # the name and content boundary moved
    assert dir_sha256(whole) == dir_sha256(whole)                    # and it is still stable


def test_desktop_file_names_are_left_out_of_the_digest_at_the_top_of_a_model_folder_only(tmp_path):
    """F11: .DS_Store, Thumbs.db and desktop.ini were skipped wherever they were, so a file of that name could be added or
    changed in a sub-folder without the checksum noticing."""
    base = dir_sha256(_folder(tmp_path / "m", {"inference.yml": b"x"}))
    for name in (".DS_Store", "Thumbs.db", "desktop.ini"):
        (tmp_path / "m" / name).write_bytes(b"finder was here")
        assert dir_sha256(tmp_path / "m") == base                    # top level: still ignored
    (tmp_path / "m" / "sub").mkdir()
    (tmp_path / "m" / "sub" / ".DS_Store").write_bytes(b"not a desktop file's business")
    assert dir_sha256(tmp_path / "m") != base                        # further down: counted


def test_auto_engine_reads_with_the_other_pair_when_paddleocr_breaks(monkeypatch, caplog):
    """Found by the first container run: PaddleOCR was installed with its models but could not start, and the job failed
    although Tesseract and RapidOCR were ready."""
    from app import engines

    class Broken:
        name = "paddle-ocr"

        def extract(self, images, hint):
            raise RuntimeError("PDX has already been initialized")

    class Pair:
        name = "ensemble"

        def extract(self, images, hint):
            return EngineOutput(engine="ensemble", mrz_lines=list(MRZ))
    monkeypatch.setitem(engines._INSTANCES, "paddle-ocr", Broken())
    monkeypatch.setitem(engines._INSTANCES, "ensemble", Pair())
    with caplog.at_level("ERROR", logger="visa-ocr"):
        out = engines.AutoEngine().extract([png_bytes()], None)
    assert out.mrz_lines == MRZ and out.engine == "ensemble" and "PaddleOCR failed (RuntimeError)" in caplog.text


def test_paddlex_cache_goes_to_a_temporary_folder_when_there_is_no_home(monkeypatch, tmp_path):
    from app.engines import paddle_ocr
    monkeypatch.delenv("PADDLE_PDX_CACHE_HOME", raising=False)
    blocked = tmp_path / "file-not-folder"
    blocked.write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOME", str(blocked / "home"))             # cannot be created
    monkeypatch.setenv("USERPROFILE", str(blocked / "home"))      # the home folder on Windows
    paddle_ocr._writable_cache_home()
    import os
    assert os.path.isdir(os.environ["PADDLE_PDX_CACHE_HOME"]) and os.access(os.environ["PADDLE_PDX_CACHE_HOME"], os.W_OK)
    monkeypatch.setenv("PADDLE_PDX_CACHE_HOME", "/chosen/by/operator")
    paddle_ocr._writable_cache_home()
    assert os.environ["PADDLE_PDX_CACHE_HOME"] == "/chosen/by/operator"


# --- card type is decided by what the card says, not by the length of a number ---
def _vz_lines(*texts):
    return [{"text": t, "score": 0.95, "box": [[10, 10 + 30 * i], [300, 10 + 30 * i], [300, 30 + 30 * i], [10, 30 + 30 * i]]}
            for i, t in enumerate(texts)]


def test_foreign_permit_number_is_not_taken_as_a_gulf_id():
    from app.visual_zone import parse_gcc_id
    doc = parse_gcc_id(_vz_lines("RESIDENCE PERMIT", "TITRE DE SEJOUR", "X", "810512345", "Name", "DOE JANE"))["document"]
    assert "idNumber" not in doc and doc["kind"] == "gcc_id"


def test_unlabelled_ten_digit_number_needs_a_saudi_card():
    from app.visual_zone import parse_gcc_id
    assert "idNumber" not in parse_gcc_id(_vz_lines("PASSPORT", "DOE JANE", "1000000008"))["document"]
    doc = parse_gcc_id(_vz_lines("KINGDOM OF SAUDI ARABIA", "DOE JANE", "1000000008"))["document"]
    assert doc["idNumber"] == "1000000008"


def test_number_must_belong_to_the_state_the_card_names():
    from app.visual_zone import parse_gcc_id
    doc = parse_gcc_id(_vz_lines("STATE OF KUWAIT", "CIVIL ID CARD", "Civil ID No", "810512345"))["document"]
    assert doc.get("kind") != "bahrain_cpr" and "idNumber" not in doc
    doc = parse_gcc_id(_vz_lines("KINGDOM OF BAHRAIN", "IDENTITY CARD", "810512345"))["document"]
    assert doc["kind"] == "bahrain_cpr" and doc["issuingCountry"] == "BHR"


def test_self_checking_numbers_need_no_country_name():
    from app.visual_zone import parse_gcc_id
    from app.gcc_ids import luhn_ok
    n = next(f"78419801234567{d}" for d in "0123456789" if luhn_ok(f"78419801234567{d}"))
    assert parse_gcc_id(_vz_lines("DOE JANE", n))["document"]["kind"] == "uae_emirates_id"


def test_read_folder_summary_and_labels(tmp_path):
    import csv
    import importlib.util
    spec = importlib.util.spec_from_file_location("read_folder", Path(__file__).resolve().parent.parent / "tools" / "read_folder.py")
    rf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rf)
    text = rf.summarise({"p/a.jpg": {"format": "TD3", "checksPass": True, "needsReview": False, "status": "done", "engine": "x"},
                         "p/b.jpg": {"format": None, "status": "failed"}})
    total = text.splitlines()[2].split()
    assert total[:6] == ["TOTAL", "2", "1", "1", "0", "1"] and total[-1] == "1"
    with open(tmp_path / "sheet.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=rf.SHEET_HEADER)
        w.writeheader()
        w.writerow({"file": "p/a.jpg", "type": "passport", "documentNumber": "X1", "confirmed": "yes"})
        w.writerow({"file": "p/c.jpg", "type": "passport", "documentNumber": "X2", "confirmed": ""})
    rf.make_labels(tmp_path)
    import json
    assert json.loads((tmp_path / "labels.json").read_text(encoding="utf-8")) == {"p/a.jpg": {"documentNumber": "X1", "type": "passport"}}


def test_text_shaped_like_an_mrz_is_not_taken_as_one():
    from app.mrz import plausible_reading
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    assert plausible_reading(good)
    assert plausible_reading([good[0], good[1][:9] + "0" + good[1][10:]])          # one wrong check digit is still an MRZ
    assert not plausible_reading(["SOMEPRINTEDWORDS<<ONTHEFRONTOFACARDXX", "MORE<PRINTED<TEXTWITHNODIGITSATALLXX<"])
    assert not plausible_reading(["E" + "A" * 35, "A" * 30 + "<<<<<<"])
    assert not plausible_reading(None) and not plausible_reading(["TOO SHORT"])


def test_pipeline_reports_not_found_for_false_mrz():
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.review import Applicant

    class Fake:
        name = "fake"
        def extract(self, images, hint):
            return EngineOutput(engine="ensemble", mrz_lines=["SOMEPRINTEDWORDS<<ONTHEFRONTOFACARDXX", "MORE<PRINTED<TEXTWITHNODIGITSATALLXX<"],
                                mrz_confidence=0.9, fields={"textLines": []}, confidence=0.9)
    status, res = pipeline.run([b"x"], None, Applicant(), Fake())
    assert status == "failed" and res["code"] == "mrz_not_found"


def test_auto_lets_the_second_pair_try_before_paddles_slow_search(monkeypatch):
    """PaddleOCR found no MRZ on the page: the second pair reads next, and PaddleOCR's last-chance search runs only if they
    find nothing either."""
    from app import engines
    from app.engines.base import EngineOutput
    calls = []
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]

    class Paddle:
        def extract(self, images, hint, deep=True):
            calls.append(("paddle", deep))
            return EngineOutput(engine="paddle-ocr", mrz_lines=None, mrz_confidence=None, fields={"textLines": [{"text": "x"}]}, confidence=0.9)
        def mrz_retries(self, images, straighten=True):
            calls.append(("retries", straighten))
            return good, 0.8

    class Pair:
        found = True
        def extract(self, images, hint):
            calls.append(("pair",))
            return EngineOutput(engine="ensemble", mrz_lines=good if self.found else None, mrz_confidence=0.99, fields={}, confidence=0.9)

    pair = Pair()
    monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle() if name == "paddle-ocr" else pair)
    out = engines.AutoEngine().extract([b"x"], None)
    assert out.engine == "ensemble" and calls == [("paddle", False), ("pair",)]
    calls.clear()
    pair.found = False
    out = engines.AutoEngine().extract([b"x"], None)
    assert out.engine == "paddle-ocr" and out.mrz_lines == good and calls[:3] == [("paddle", False), ("pair",), ("retries", False)]     # no trace of an MRZ: no straightening


def test_sideways_page_is_turned_before_it_is_read():
    """A photo taken with the passport turned a quarter: the text boxes are tall, and the way up is the one that reads well."""
    import numpy as np
    from app.engines.paddle_ocr import SharedReader

    class Rec:
        def __init__(self, good_when_flipped):
            self.good_when_flipped = good_when_flipped
        def predict(self, crops):
            # a crop is "the right way up" when its marker pixel sits top-left
            return [{"rec_text": "X", "rec_score": 0.95 if (c[0, 0, 0] == 255) != self.good_when_flipped else 0.2} for c in crops]

    def crops_for(n):
        out = []
        for _ in range(n):
            c = np.zeros((10, 100, 3), dtype=np.uint8)
            c[0, 0, 0] = 255
            out.append(c)
        return out
    tall = [np.array([[10 + 30 * i, 10], [30 + 30 * i, 10], [30 + 30 * i, 400], [10 + 30 * i, 400]]) for i in range(5)]
    wide = [np.array([[10, 10 + 30 * i], [400, 10 + 30 * i], [400, 30 + 30 * i], [10, 30 + 30 * i]]) for i in range(5)]
    page = np.zeros((500, 500, 3), dtype=np.uint8)
    assert SharedReader(None, {"en": Rec(False)}, None, None).quarter_turns(page, tall, crops_for(5)) == 1
    assert SharedReader(None, {"en": Rec(True)}, None, None).quarter_turns(page, tall, crops_for(5)) == 3
    assert SharedReader(None, {"en": Rec(False)}, None, None).quarter_turns(page, wide, crops_for(5)) == 0      # upright page
    assert SharedReader(None, {"en": Rec(False)}, None, None).quarter_turns(page, wide + tall[:1], crops_for(6)) == 0


def _repaired_passport():
    """A passport whose number starts with the letter I, read as the digit 1: the check digit only passes with the letter."""
    from app.mrz import check_digit
    number = "I634619<<"
    body = number + str(check_digit(number)) + "TUN9712168F2712066" + "<" * 14 + "0"
    line2 = body + str(check_digit(body[0:10] + body[13:20] + body[21:43]))
    assert len(line2) == 44
    return ["P<TUNGHARBI<<EYA<<<<<<<<<<<<<<<<<<<<<<<<<<<<", "1" + line2[1:]]


def test_repaired_document_number_is_confirmed_by_the_printed_page():
    from app import pipeline
    from app.review import Applicant, apply_mrz_policy
    lines = _repaired_passport()
    page = [{"text": "I634619", "score": 0.98}, {"text": "GHARBI", "score": 0.98}, {"text": "EYA", "score": 0.98}]
    alone = pipeline.analyse_mrz(lines)
    apply_mrz_policy(alone, 0.99, [], Applicant(), lines)
    assert alone["document"]["documentNumber"] == "I634619" and alone["document"]["checks"]["document_number"] is False
    assert any(f["code"] == "mrz_field_repaired" and f["severity"] == "error" for f in alone["flags"])
    seen = pipeline.analyse_mrz(lines)
    apply_mrz_policy(seen, 0.99, page, Applicant(), lines)
    assert seen["document"]["checks"]["document_number"] is True and seen["document"]["repairConfirmedBy"]
    assert not any(f["code"] == "mrz_checksum_failed" for f in seen["flags"])
    assert [f["severity"] for f in seen["flags"] if f["code"] == "mrz_field_repaired"] == ["warning"]
    typed = pipeline.analyse_mrz(lines)
    apply_mrz_policy(typed, 0.99, [], Applicant(document_number="I634619"), lines)
    assert typed["document"]["checks"]["document_number"] is True
    wrong = pipeline.analyse_mrz(lines)
    apply_mrz_policy(wrong, 0.99, [{"text": "1634619", "score": 0.98}], Applicant(), lines)
    assert wrong["document"]["checks"]["document_number"] is False          # the page shows the unrepaired reading: no confirmation


def test_stray_character_before_the_type_letter_is_dropped():
    from app.mrz import check_digit, find_mrz_lines, parse_mrz
    number, birth, expiry = "604387844", "710826", "230301"
    line2 = (number + str(check_digit(number)) + "USA" + birth + str(check_digit(birth)) + "M" + expiry
             + str(check_digit(expiry))).ljust(36, "<")
    line1 = "VDFRATITOV<<ANTON<ANDREYEVICH<<<<<<<"
    assert parse_mrz([line1, line2]).format == "MRVB"
    found = find_mrz_lines(["U" + line1[:-1], line2])
    assert found == [line1, line2]
    assert find_mrz_lines([line1, line2]) == [line1, line2]


def test_one_stray_arabic_letter_does_not_make_a_gulf_card():
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.review import Applicant
    lines = [{"text": t, "score": 0.95, "box": [[10, 10 + 30 * i], [300, 10 + 30 * i], [300, 30 + 30 * i], [10, 30 + 30 * i]]}
             for i, t in enumerate(["ENTRY CLEARANCE", "Name", "DOE JANE", "Nationality", "IND", "Date of birth", "24/06/02", "ي"])]

    class Fake:
        name = "fake"
        def extract(self, images, hint):
            return EngineOutput(engine="paddle-ocr", mrz_lines=None, fields={"textLines": lines}, confidence=0.9)
    status, res = pipeline.run([b"x"], None, Applicant(), Fake())
    assert status == "failed" and res["code"] == "mrz_not_found"


def test_gulf_state_named_in_arabic_only():
    from app.visual_zone import gulf_evidence
    assert gulf_evidence([{"text": "المملكة العربية السعودية"}])[0] == {"SAU"}
    assert gulf_evidence([{"text": "هوية مقيم"}])[0] == {"SAU"}
    assert gulf_evidence([{"text": "سلطنة عمان"}])[0] == {"OMN"}
    assert gulf_evidence([{"text": "رقم الهوية"}]) == (set(), True)
    assert gulf_evidence([{"text": "REPUBLIQUE FRANCAISE"}]) == (set(), False)


def test_holder_nationality_does_not_hide_a_self_checking_number():
    """A UAE card held by a Saudi national prints "Saudi Arabia" as the nationality; the Emirates ID still proves itself."""
    from app.gcc_ids import luhn_ok
    from app.visual_zone import parse_gcc_id
    n = next(f"78419801234567{d}" for d in "0123456789" if luhn_ok(f"78419801234567{d}"))
    doc = parse_gcc_id(_vz_lines("Resident Identity Card", "ID Number", n, "Nationality", "Saudi Arabia"))["document"]
    assert doc["kind"] == "uae_emirates_id" and doc["idNumber"].replace("-", "") == n


def test_read_limit_reaches_readers_running_in_the_pool():
    import contextvars
    from concurrent.futures import ThreadPoolExecutor
    from app import config
    with ThreadPoolExecutor(1) as pool:
        with config.limited_read(3):
            assert config.ocr_deadline() == 3
            assert pool.submit(contextvars.copy_context().run, config.ocr_deadline).result() == 3
        assert config.ocr_deadline() == 0 and pool.submit(config.ocr_deadline).result() == 0


def test_tighter_of_two_limits_applies(monkeypatch):
    from app import config
    monkeypatch.setenv("OCR_DEADLINE_SECONDS", "2")
    with config.limited_read(8):
        assert config.ocr_deadline() == 2
    with config.limited_read(1):
        assert config.ocr_deadline() == 1


def test_paddle_reports_where_the_mrz_lines_are():
    from app.engines.paddle_ocr import _mrz_line_boxes
    mrz = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    def line(text, y):
        return {"image": 0, "text": text, "box": [[40, y], [900, y], [900, y + 30], [40, y + 30]]}
    lines = [line("PASSPORT", 10), line(mrz[0].replace("<<<<", "<< <<", 1), 500), line(mrz[1], 540)]
    assert _mrz_line_boxes(mrz, lines) == [{"image": 0, "box": [40, 500, 901, 531]}, {"image": 0, "box": [40, 540, 901, 571]}]
    assert _mrz_line_boxes(mrz, lines[:2]) is None and _mrz_line_boxes(None, lines) is None


def test_second_pair_is_limited_only_on_a_known_card_front(monkeypatch):
    """An unknown page with no MRZ found gets the pair's full search. A recognised card front with nothing like an MRZ on it
    is not handed over at all; with a trace of an MRZ it gets the limited search."""
    from app import config, engines
    from app.engines.base import EngineOutput
    seen = []

    class Paddle:
        def __init__(self, lines):
            self.lines = lines
        def extract(self, images, hint, deep=True):
            return EngineOutput(engine="paddle-ocr", mrz_lines=None, fields={"textLines": self.lines}, confidence=0.9)
        def mrz_retries(self, images, straighten=True):
            return None, None

    class Pair:
        def extract(self, images, hint):
            seen.append(config.ocr_deadline())
            return EngineOutput(engine="ensemble", mrz_lines=None, fields={}, confidence=0.5)

    for lines in ([{"text": "PASSEPORT"}, {"text": "REPUBLIQUE"}], [{"text": "KINGDOM OF BAHRAIN"}, {"text": "IDENTITY CARD"}],
                  [{"text": "PERMANENT RESIDENT"}, {"text": "UNITED STATES OF AMERICA"}],
                  [{"text": "KINGDOM OF BAHRAIN"}, {"text": "IDBHR1234567<<<<<<<<<<<<<<<<<<"}]):
        paddle = Paddle(lines)
        monkeypatch.setattr(engines, "get_engine_by_name", lambda name, p=paddle: p if name == "paddle-ocr" else Pair())
        engines.AutoEngine().extract([b"x"], None)
    assert seen == [0, config.handover_seconds()] and config.handover_seconds() > 0


@pytest.mark.fastfirst
def test_clear_document_is_answered_by_the_pair_without_paddle(monkeypatch):
    """Both readers agree and every check digit passes: that answer is returned and PaddleOCR is never called. Any doubt
    (readers differ, a check digit fails, nothing found) goes to PaddleOCR as before."""
    from app import config, engines
    from app.engines.base import EngineOutput
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    bad = [good[0], good[1][:9] + "0" + good[1][10:]]
    calls = []

    class Paddle:
        def extract(self, images, hint, deep=True):
            calls.append("paddle")
            return EngineOutput(engine="paddle-ocr", mrz_lines=good, mrz_confidence=0.999, fields={"textLines": [{"text": "x"}]}, confidence=0.9)
        def mrz_retries(self, images, straighten=True):
            return None, None

    class Pair:
        def __init__(self, lines, agree):
            self.lines, self.agree = lines, agree
        def extract(self, images, hint):
            calls.append(("pair", config.ocr_deadline()))
            return EngineOutput(engine="ensemble", mrz_lines=self.lines, mrz_confidence=0.99,
                                fields={"readers": {"agree": self.agree}, "agreedFields": {
                                    True: ["documentNumber", "nationality", "sex", "issuingState", "documentType", "names"],
                                    "line 2": ["documentNumber", "nationality", "sex"]}.get(self.agree, [])}, confidence=0.9)

    def run(pair, hint=None):
        calls.clear()
        monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle() if name == "paddle-ocr" else pair)
        return engines.AutoEngine().extract([b"x"], hint)

    assert run(Pair(good, True)).engine == "ensemble" and calls == [("pair", config.fast_first_seconds())]
    assert run(Pair(good, False)).engine == "paddle-ocr" and "paddle" in calls          # readers differ
    assert run(Pair(bad, True)).engine == "paddle-ocr"                                  # a check digit fails
    assert run(Pair(good, "line 2")).engine == "paddle-ocr"                             # the name was read by one reader only
    assert run(Pair(None, False)).engine == "paddle-ocr"
    assert run(Pair(good, True), "gcc_id").engine == "paddle-ocr" and calls[0] == "paddle"     # a card: no MRZ expected


def test_emirates_id_dates_under_their_labels_and_sex():
    """On the Emirates ID the issue and expiry dates are printed under their labels; the expiry is the one under "Expiry"."""
    from app.gcc_ids import luhn_ok
    from app.visual_zone import parse_gcc_id
    n = next(f"78419801234567{d}" for d in "0123456789" if luhn_ok(f"78419801234567{d}"))
    def L(text, x0, y0, x1, y1):
        return {"text": text, "score": 0.98, "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}
    lines = [L("UNITED ARAB EMIRATES", 19, 298, 220, 320), L("Resident Identity Card", 66, 338, 178, 354), L("ID Number/", 199, 364, 325, 390),
             L(f"{n[:3]}-{n[3:7]}-{n[7:14]}-{n[14]}", 198, 384, 328, 404), L("Name: Jane Sample Doe", 176, 426, 388, 442),
             L("05/03/1990", 301, 447, 373, 465), L("Date of Birth:", 177, 450, 248, 464), L("Nationality: Egypt", 176, 491, 348, 509),
             L("Issuing Date /", 175, 508, 317, 528), L("12/06/2023", 216, 524, 281, 538), L("Signature/", 62, 538, 162, 563),
             L("Expiry Date/", 174, 535, 313, 558), L("Sex: F", 421, 544, 472, 565), L("11/06/2028", 215, 553, 281, 570)]
    d = parse_gcc_id(lines)["document"]
    assert d["kind"] == "uae_emirates_id" and d["birthDate"] == "1990-03-05" and d["expiryDate"] == "2028-06-11" and d["sex"] == "F"


def test_quick_look_is_strip_only_and_limited():
    from app import config
    assert not config.strip_only()
    with config.quick_look(3):
        assert config.strip_only() and config.ocr_deadline() == 3
    assert not config.strip_only() and config.ocr_deadline() == 0


def test_card_front_is_not_searched_for_an_mrz_again(monkeypatch):
    """A card front with no trace of an MRZ comes back marked as searched, so the pipeline's own MRZ search is skipped."""
    from app import engines
    from app.engines.base import EngineOutput

    class Paddle:
        def extract(self, images, hint, deep=True):
            return EngineOutput(engine="paddle-ocr", fields={"textLines": [{"text": "KINGDOM OF BAHRAIN"}, {"text": "IDENTITY CARD"}]})
        def mrz_retries(self, images, straighten=True):
            raise AssertionError("no slow search on a card front")

    def get(name):
        if name == "paddle-ocr":
            return Paddle()
        raise AssertionError("no other reader on a card front")
    monkeypatch.setattr(engines, "get_engine_by_name", get)
    assert engines.AutoEngine().extract([b"x"], None).mrz_searched


@pytest.mark.fastfirst
def test_quick_look_confirms_paddle_without_a_second_read(monkeypatch):
    """The pair's quick look was not enough on its own (the readers differed), but its lines match what PaddleOCR then read
    and every check digit passes: that is two independent readings agreeing, and the pair is not run a second time."""
    from app import config, engines
    from app.engines.base import EngineOutput
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    pair_calls = []

    class Paddle:
        def extract(self, images, hint, deep=True):
            return EngineOutput(engine="paddle-ocr", mrz_lines=good, mrz_confidence=0.5, fields={"textLines": [{"text": "x"}]})

    class Pair:
        def extract(self, images, hint):
            pair_calls.append(1)
            return EngineOutput(engine="ensemble", mrz_lines=good, fields={"readers": {"agree": False}})

    monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle() if name == "paddle-ocr" else Pair())
    out = engines.AutoEngine().extract([b"x"], None)
    assert out.engine == "paddle-ocr" and out.mrz_confidence >= config.agreement_confidence() and len(pair_calls) == 1


def test_result_says_where_the_time_went():
    from app import timing
    with timing.collect() as steps:
        with timing.step("a"):
            pass
        with timing.step("a"):
            pass
    assert list(steps) == ["a"] and steps["a"] >= 0
    with timing.step("outside"):       # no collection running: nothing recorded, nothing raised
        pass


def test_calendar_is_only_stated_for_a_hijri_date():
    """A card's result names the calendar of a date only when it is Hijri; a Gregorian date is the usual case and says nothing."""
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.gcc_ids import luhn_ok
    from app.review import Applicant
    n = next(f"78419801234567{d}" for d in "0123456789" if luhn_ok(f"78419801234567{d}"))

    def card(expiry):
        class Reader:
            name = "paddle-ocr"
            def extract(self, images, hint):
                lines = [{"text": t, "score": 0.98} for t in ("UNITED ARAB EMIRATES", "ID Number " + n, "Name: Jane Sample Doe",
                                                             "Date of Birth: 05/03/1990", "Expiry Date: " + expiry)]
                return EngineOutput(engine=self.name, fields={"textLines": lines}, mrz_searched=True)
        import io
        from PIL import Image
        b = io.BytesIO(); Image.new("RGB", (400, 300), "white").save(b, "PNG")
        status, res = pipeline.run([b.getvalue()], "gcc_id", Applicant(), Reader())
        assert status == "done"
        return res["document"]
    usual, hijri = card("11/06/2030"), card("11/06/1450")
    assert "expiryCalendar" not in usual and "birthCalendar" not in usual and usual["expiryDate"] == "2030-06-11"
    assert hijri["expiryCalendar"] == "hijri" and "birthCalendar" not in hijri


def test_a_self_checking_number_found_without_its_label_keeps_its_score():
    """A Kuwaiti civil number whose own check digit passes is not marked low-confidence just because its label was unreadable."""
    from app.gcc_ids import kuwait_check_digit
    from app.visual_zone import parse_gcc_id
    body = "29001011234"
    n = next(body[:10] + x + str(c) for x in "0123456789" for c in [kuwait_check_digit(body[:10] + x)] if c < 10)
    lines = [{"text": t, "score": 0.97} for t in ("STATE OF KUWAIT", "CIVIL ID CARD", n, "Name SAMPLE PERSON", "Expiry Date 01/01/2031")]
    r = parse_gcc_id(lines)
    assert r["document"]["idNumber"] == n and r["document"]["fieldConfidence"]["idNumber"] >= 0.9
    assert "low_confidence_fields" not in [f["code"] for f in r["flags"]]


def test_two_documents_in_one_photo_are_turned_back():
    """A second, different MRZ among the lines read from the page means two documents: nothing is read, and the applicant is
    asked for a photo of one. The same MRZ read twice, or one MRZ with ordinary print around it, is one document."""
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.mrz import second_mrz
    from app.review import Applicant
    one = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    two = ["P<D<<MUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<", "C01X00T478D<<6408125F2702283<<<<<<<<<<<<<<<4"]
    assert second_mrz(one + two, one) == two
    assert second_mrz(one + ["PASSPORT", "UTOPIA"], one) is None
    assert second_mrz(one + [one[0], one[1].replace("L898", "L89B")], one) is None      # the same zone read twice
    assert second_mrz(two, None) is None

    class Reader:
        name = "paddle-ocr"
        def __init__(self, texts):
            self.texts = texts
        def extract(self, images, hint):
            return EngineOutput(engine=self.name, mrz_lines=one, mrz_confidence=0.99, fields={"textLines": [{"text": t} for t in self.texts]})
    import io
    from PIL import Image
    b = io.BytesIO(); Image.new("RGB", (400, 300), "white").save(b, "PNG")
    status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader(one + two))
    assert status == "failed" and res["code"] == "multiple_documents" and res["retake"]["recommended"]
    status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader(one + ["PASSPORT"]))
    assert status == "done"


def test_transparent_png_is_laid_on_white_without_a_warning():
    """A palette PNG with transparency used to raise a Pillow warning in every reader and show its clear parts as black."""
    import io
    import warnings
    from PIL import Image
    from app.uploads import shrink_for_ocr
    img = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    img.paste((10, 10, 10, 255), (20, 20, 120, 60))
    pal = img.convert("P", palette=Image.ADAPTIVE, colors=8)
    b = io.BytesIO(); pal.save(b, "PNG", transparency=bytes([0] + [255] * 7))
    for raw in (b.getvalue(), (lambda o: (img.save(o, "PNG"), o.getvalue())[1])(io.BytesIO())):
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            out = Image.open(io.BytesIO(shrink_for_ocr(raw)))
            assert out.mode == "RGB" and "transparency" not in out.info
            out.convert("L")
    plain = io.BytesIO(); Image.new("RGB", (300, 200), "white").save(plain, "PNG")
    assert shrink_for_ocr(plain.getvalue()) == plain.getvalue()       # ordinary small images are still untouched


def test_emirates_id_name_in_both_scripts_and_clean_nationality():
    """The Latin name has its own label further down the card: it is taken, not the state's name printed in capitals at the top.
    A full stop read in place of the colon after "Nationality" is not part of the value."""
    from app.gcc_ids import luhn_ok
    from app.visual_zone import parse_gcc_id
    n = next(f"78419801234567{d}" for d in "0123456789" if luhn_ok(f"78419801234567{d}"))
    def L(text, x0, y0, x1, y1):
        return {"text": text, "score": 0.98, "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}
    lines = [L("UNITED ARAB EMIRATES", 35, 7, 348, 42), L("Resident Identity Card", 91, 68, 270, 94), L("ID Number/", 311, 119, 506, 155),
             L(f"{n[:3]}-{n[3:7]}-{n[7:14]}-{n[14]}", 307, 149, 514, 178), L("الإسم سارة احمد علي", 525, 182, 782, 211),
             L("Name: Sara Ahmed Ali", 264, 217, 633, 244), L("Nationality. Egypt", 260, 327, 420, 357)]
    d = parse_gcc_id(lines)["document"]
    assert d["nameEn"] == "Sara Ahmed Ali" and d["nameAr"] == "ساره احمد علي" or d["nameAr"].startswith("سار")
    assert d["nameEn"] == "Sara Ahmed Ali" and d["nationality"] == "Egypt" and d["nationalityCode"] == "EGY"
    only_header = parse_gcc_id([lines[0], lines[2], lines[3]])["document"]
    assert "nameEn" not in only_header


def test_arabic_passport_without_its_mrz_is_not_a_gulf_card():
    """An Arabic passport page has Arabic print and card-like labels. When its MRZ is not found the answer is another photo,
    not a card reading. A card that only mentions a passport number is still a card."""
    import io
    from PIL import Image
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.permits import says_it_is_a_passport
    from app.review import Applicant
    assert says_it_is_a_passport([{"text": "جواز سفر"}]) and says_it_is_a_passport([{"text": "PASSPORT"}])
    assert not says_it_is_a_passport([{"text": "Passport No. A1234567"}]) and not says_it_is_a_passport([{"text": "رقم الجواز"}])

    class Reader:
        name = "paddle-ocr"
        def __init__(self, title):
            self.title = title
        def extract(self, images, hint):
            texts = [self.title, "الجمهورية العربية", "Name: Sample Person", "Nationality: Egypt", "Date of Birth: 05/03/1990",
                     "Expiry Date: 11/06/2030", "المهنة مهندس برمجيات"]
            return EngineOutput(engine=self.name, fields={"textLines": [{"text": t, "score": 0.98} for t in texts]}, mrz_searched=True)
    b = io.BytesIO(); Image.new("RGB", (400, 300), "white").save(b, "PNG")
    status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader("جواز سفر"))
    assert status == "failed" and res["code"] == "mrz_not_found"
    status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader("بطاقة هوية"))
    assert status == "done" and res["document"]["format"] == "visual"


def test_one_document_read_twice_differently_is_still_one_document():
    """Nine real single passports were turned back as "two documents": the same MRZ read twice, with the name line read badly
    in one of the readings. The number-and-dates line decides. A passport and a visa of the same person are still two."""
    from app.mrz import same_zone, second_mrz
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    bad_name = ["PCUTOFRIKSS0NKKANNACMARLAKKKKSSSEEEKKKKKKKKK<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    assert same_zone(bad_name, good) and second_mrz(good + bad_name, good) is None
    visa = ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L8988901C4XXX4009078F96121096ZE184226B<<<<<<"]
    assert not same_zone(visa, good) and second_mrz(good + visa, good) == visa
    other = ["P<D<<MUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<", "C01X00T478D<<6408125F2702283<<<<<<<<<<<<<<<4"]
    assert not same_zone(other, good)


def test_passport_with_most_of_the_page_outside_the_photo_is_flagged(monkeypatch):
    """The MRZ is whole and reads, but it sits near the top of the photo: the page above it was cut off. The reading stands,
    a person reviews it and the applicant is asked for the whole page. A whole page, a visa and a card are left alone."""
    import io
    from PIL import Image
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.review import Applicant
    lines = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]

    def read(top):
        class Reader:
            name = "paddle-ocr"
            def extract(self, images, hint):
                boxes = [{"image": 0, "box": [40, top, 960, top + 28]}, {"image": 0, "box": [40, top + 36, 960, top + 64]}]
                return EngineOutput(engine=self.name, mrz_lines=lines, mrz_confidence=0.99, fields={"mrzLineBoxes": boxes})
        b = io.BytesIO(); Image.new("RGB", (1000, 700), "white").save(b, "PNG")
        status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader())
        assert status == "done" and all(res["document"]["checks"].values())
        return res
    cut = read(top=120)                      # 120 px of page above an MRZ 64 px tall: under twice its height
    flag = next(f for f in cut["flags"] if f["code"] == "page_cut_off")
    assert flag["severity"] == "warning" and cut["retake"]["reasons"] == ["page_cut_off"]   # asked again, not held
    monkeypatch.setenv("PAGE_CUT_OFF_BLOCKS", "true")
    cut = read(top=120)
    assert next(f for f in cut["flags"] if f["code"] == "page_cut_off")["severity"] == "error" and cut["needsReview"]
    monkeypatch.delenv("PAGE_CUT_OFF_BLOCKS")
    whole = read(top=560)                    # nearly nine times
    assert "page_cut_off" not in [f["code"] for f in whole["flags"]] and "retake" not in whole
    assert not pipeline._page_cut_off({"format": "MRVA"}, [{"box": [0, 10, 9, 20]}, {"box": [0, 22, 9, 32]}], [])
    assert not pipeline._page_cut_off({"format": "TD3"}, None, [])


def test_a_box_english_read_well_is_not_read_again_in_arabic(monkeypatch):
    """Every box is read in English; only the boxes English scored low go to the Arabic recogniser."""
    from app.engines.paddle_ocr import SharedReader

    class Rec:
        def __init__(self, answers):
            self.answers, self.seen = answers, []
        def predict(self, crops):
            self.seen.append(list(crops))
            return [{"rec_text": self.answers[c][0], "rec_score": self.answers[c][1]} for c in crops]
    en = Rec({"mrz": ("P<UTOERIKSSON<<ANNA", 0.99), "name": ("ANNA MARIA", 0.97), "arabic": ("lJI r+wl", 0.41), "blank": ("", 0.0)})
    ar = Rec({"arabic": ("الاسم", 0.95), "blank": ("", 0.0)})
    reader = SharedReader(None, {"en": en, "ar": ar}, None, None)
    crops = ["mrz", "name", "arabic", "blank"]
    boxes = [[[0, i * 10], [9, i * 10], [9, i * 10 + 8], [0, i * 10 + 8]] for i in range(4)]
    out = reader._recognise(boxes, crops, 0)
    assert ar.seen == [["arabic", "blank"]] and en.seen == [crops]
    assert sorted((l["lang"], l["text"]) for l in out) == [("ar", "الاسم"), ("en", "ANNA MARIA"), ("en", "P<UTOERIKSSON<<ANNA"), ("en", "lJI r+wl")]
    monkeypatch.setenv("PADDLE_ONE_LANGUAGE", "0")
    ar.seen.clear()
    monkeypatch.setenv("PADDLE_PARALLEL_LANGUAGES", "0")
    ar.answers.update({"mrz": ("x", 0.1), "name": ("y", 0.1)})
    reader._recognise(boxes, crops, 0)
    assert ar.seen == [crops]


def _eu_card(labels: dict, sex="M/M", nationality="UKR", number="PS0130332", names=("SAMPLE", "Anna-Maria"), sex_row=True):
    """The text of an EU uniform-format residence card as the reader returns it: every field in its usual place."""
    def L(text, x0, y0, x1, y1):
        return {"text": text, "score": 0.98, "image": 0, "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}
    lines = [L(number, 424, 8, 579, 36), L("EST", 17, 12, 103, 47), L(labels.get("title", "ELAMISLUBA"), 242, 12, 370, 33),
             L(number, 10, 49, 126, 70), L(labels.get("name", "PEREKONNANIMI Eesnimi"), 219, 80, 446, 95),
             L(names[0], 220, 93, 281, 113), L(names[1], 220, 113, 345, 130),
             L(labels.get("nationality", "KODAKONDSUS"), 290, 135, 434, 149), L(labels.get("sex", "SUGU"), 221, 136, 276, 147),
             L(nationality, 292, 147, 322, 162), L("08 01 1980", 450, 147, 544, 161),
             L(labels.get("expiry", "KEHTIV KUNI"), 449, 162, 581, 175), L("LOA LIIK", 220, 164, 349, 177),
             L("21 09 2031", 449, 173, 545, 190), L("PIKAAJALINE ELANIK", 218, 174, 409, 190), L("RESIDENCE PERMIT", 220, 347, 345, 360)]
    if sex_row:
        lines.append(L(sex, 220, 147, 252, 162))
    return lines


@pytest.mark.parametrize("labels", [
    {},                                                                        # Estonian labels only
    {"name": "PRIJMENI Jmena", "sex": "POHLAVI", "nationality": "STATNI PRISLUSNOST", "expiry": "PLATNOST DO"},      # Czech
    {"name": "EFTERNAMN FOrRamR/ SURNAMES ForsOames", "sex": "KON", "nationality": "NATIOMALITY", "expiry": "CARD EXPIRY"},
    {"name": "x", "sex": "y", "nationality": "z", "expiry": "w"},              # every label unreadable
])
def test_eu_residence_card_is_read_from_its_layout_whatever_the_labels_say(labels):
    """Ten test cards failed on missing sex, nationality, names or dates because their small labels were in a language the
    reader had no word for, or were misread. The uniform format puts every field in the same place: that is what is read."""
    from datetime import date
    from app.permits import parse_permit
    d = parse_permit(_eu_card(labels), today=date(2026, 11, 24))["document"]
    assert (d["surname"], d["givenNames"], d["sex"], d["nationality"]) == ("SAMPLE", "ANNA-MARIA", "M", "UKR")
    assert (d["birthDate"], d["expiryDate"], d["documentNumber"]) == ("1980-01-08", "2031-09-21", "PS0130332")


def test_eu_residence_card_details():
    from datetime import date
    from app.permits import parse_permit, sex_letter
    assert [sex_letter(t) for t in ("K/F", "M/M", "F/M", "F", "K", "W", "X", "SEX", "UTO")] == ["F", "M", "M", "F", "F", "F", "X", None, None]
    today = date(2026, 11, 24)
    one_line = parse_permit(_eu_card({}, names=("x", "CITIZEN Politis")), today=today)["document"]        # surname and forename on one line
    assert (one_line["surname"], one_line["givenNames"]) == ("CITIZEN", "POLITIS")
    digits = parse_permit(_eu_card({}, number="987657543"), today=today)["document"]                     # a number of digits, printed twice
    assert digits["documentNumber"] == "987657543"
    missing = parse_permit(_eu_card({}, sex_row=False, nationality="GGBR"), today=today)                # the sex letter and a clean code were not read
    assert "sex" not in missing["document"] and not missing["document"].get("nationality")
    assert sorted(s["field"] for s in missing["lookAgain"]) == ["nationality", "sex"] and "_lookAgain" not in missing["document"]


def test_missed_card_fields_are_read_again_at_their_spot(monkeypatch):
    """The sex letter and a misread nationality code are read again where the layout says they are, enlarged."""
    import io
    from datetime import date
    from PIL import Image
    from app import engines, pipeline
    from app.permits import parse_permit
    asked = []

    class Paddle:
        def read_region(self, image, box, enlarge=3.0):
            asked.append((round(box[0]), enlarge))
            return [("F", 0.61)] if box[0] < 250 and enlarge == 5.0 else [("GBR", 0.97)] if box[0] > 250 else []
    monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle())
    permit = parse_permit(_eu_card({}, sex_row=False, nationality="GGBR"), today=date(2026, 11, 24))
    b = io.BytesIO(); Image.new("RGB", (600, 380), "white").save(b, "PNG")
    pipeline._look_again(permit, [b.getvalue()])
    d = permit["document"]
    assert d["sex"] == "F" and d["nationality"] == "GBR" and d["nationalityCode"] == "GBR" and "lookAgain" not in permit
    assert any(f["code"] == "low_confidence_fields" and "sex" in f["message"] for f in permit["flags"])


def test_an_mrz_that_runs_out_of_the_photo_is_called_cut_off():
    from app.mrz import cut_off

    def L(text, x0, y0, x1, y1):
        return {"text": text, "image": 0, "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}
    full = [L("VNUSAERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<<", 40, 700, 1200, 740), L("L8988901C4XXX4009078F96121096ZE184226B<<<<<<", 40, 760, 1200, 800)]
    assert not cut_off(full, [(1280, 980)])
    short = [L(full[0]["text"][:42], 44, 719, 1267, 801), L(full[1]["text"][:42], 42, 783, 1268, 881)]       # two characters outside
    assert cut_off(short, [(1280, 977)])
    assert cut_off([L(full[0]["text"], 70, 730, 1220, 767)], [(1280, 768)])                                 # line 2 below the frame
    assert not cut_off([L(full[0]["text"], 70, 400, 1220, 440)], [(1280, 768)])                             # one line, mid-page: not a cut
    assert not cut_off([L("PASSPORT", 0, 0, 1280, 40)], [(1280, 768)])


def test_cut_off_mrz_is_turned_back_with_its_own_message():
    import io
    from PIL import Image
    from app import pipeline, quality
    from app.engines.base import EngineOutput
    from app.review import Applicant

    class Reader:
        name = "paddle-ocr"
        def extract(self, images, hint):
            junk = ["VNUSASAMPLE<<PERSON<<<<<<<<<<<<<<<<<<<<<<<<<", "VNUSASAMPLE<<PERSON<<<<<<<<<<<<<<<<<<<<<<<<<"]
            return EngineOutput(engine=self.name, mrz_lines=junk, fields={"mrzCutOff": True, "textLines": [{"text": "VISA"}]}, mrz_searched=True)
    b = io.BytesIO(); Image.new("RGB", (400, 300), "white").save(b, "PNG")
    status, res = pipeline.run([b.getvalue()], None, Applicant(), Reader())
    assert status == "failed" and res["code"] == "mrz_not_found" and res["retake"]["reasons"] == ["mrz_cut_off"]
    assert res["message"] == quality.MESSAGES["mrz_cut_off"]


def test_letter_o_at_the_front_of_a_number_is_restored_by_its_check_digit():
    """A visa's MRZ gives the passport number O760280 (check digit 9); the O was read as 0. Three single changes satisfy the
    check digit; the one that puts a letter at the front is taken and reported as a repair. The page prints the number with
    the same look-alike, which says nothing about that character: the check stays failed until the form confirms it."""
    from app.mrz import _repair_by_check_digit
    from app.pipeline import analyse_mrz
    from app.review import Applicant, apply_mrz_policy
    assert _repair_by_check_digit("0760280<<", "9") == "O760280<<"
    lines = ["VNUSASAMPLE<<PERSON<ONE<<<<<<<<<<<<<<<<<<<<<", "0760280<<9JOR6905093M2307079B3AMM08LRT062964"]
    res = analyse_mrz(lines)
    apply_mrz_policy(res, 0.99, [{"text": "Passport Number"}, {"text": "0760280"}], Applicant(), mrz_lines=lines)
    assert res["document"]["documentNumber"] == "O760280" and res["document"]["checks"]["document_number"] is False
    assert any(f["code"] == "mrz_field_repaired" for f in res["flags"]) and res["needsReview"]
    typed = analyse_mrz(lines)
    apply_mrz_policy(typed, 0.99, [], Applicant(document_number="O760280"), mrz_lines=lines)
    assert typed["document"]["checks"]["document_number"] is True


def test_a_name_line_read_twice_is_not_a_second_document():
    from app.mrz import plausible_reading
    name = "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<"
    assert not plausible_reading([name, name])
    assert plausible_reading([name, "L898902C36UTO7408122F1204159ZE184226B<<<<<10"])


@pytest.mark.fastfirst
def test_quick_look_reading_is_used_when_paddle_fails_a_check_digit(monkeypatch):
    """The quick look read every check digit correctly but its two readers differed on the name, so PaddleOCR read the page;
    PaddleOCR then misread one character of the number. The reading the check digits prove is the one returned."""
    from app import engines
    from app.engines.base import EngineOutput
    good = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    bad = [good[0], "L898902C86UTO7408122F1204159ZE184226B<<<<<10"]
    pair_calls = []

    class Paddle:
        def extract(self, images, hint, deep=True):
            return EngineOutput(engine="paddle-ocr", mrz_lines=bad, mrz_confidence=0.99, fields={"textLines": [{"text": "x"}]})

    class Pair:
        def extract(self, images, hint):
            pair_calls.append(1)
            return EngineOutput(engine="ensemble", mrz_lines=good, fields={"readers": {"agree": False}})

    monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle() if name == "paddle-ocr" else Pair())
    out = engines.AutoEngine().extract([b"x"], None)
    assert out.engine == "ensemble" and out.mrz_lines == good and len(pair_calls) == 1


def test_corrections_with_the_same_clock_reading_are_both_kept(tmp_path, monkeypatch):
    """Windows' clock moves only every 15 ms or so: two quick corrections read the same nanoseconds, and the second used to
    overwrite the first (seen on the Windows CI runner, 8 Dec 2026)."""
    from app import training_store
    monkeypatch.setattr(training_store.time, "time_ns", lambda: 1_796_000_000_000_000_000)
    ts = TrainingStore(tmp_path / "store")
    ts.save_images("job1", [png_bytes()])
    for text in ("FIRST", "SECOND", "THIRD"):
        ts.save_correction("job1", {"reviewer": "a", "lines": [_line(text)]})
    files = sorted((tmp_path / "store" / "jobs" / "job1" / "corrections").glob("*.json"))
    assert [json.loads(f.read_text(encoding="utf-8"))["lines"][0]["text"] for f in files] == ["FIRST", "SECOND", "THIRD"]
