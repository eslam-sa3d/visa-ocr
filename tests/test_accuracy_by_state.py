"""tools/accuracy_real.py: rates per issuing state with their 95% intervals, and how many documents a 99% claim needs."""
import importlib.util
from pathlib import Path


def _tool():
    spec = importlib.util.spec_from_file_location("accuracy_real", Path(__file__).resolve().parent.parent / "tools" / "accuracy_real.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_intervals_and_the_documents_a_99_percent_claim_needs():
    a = _tool()
    lo, hi = a.interval(68, 68)
    assert lo < 0.95 and hi == 1.0                         # 68 of 68 right does not show 99%
    assert a.interval(389, 389)[0] >= 0.99                 # about 400 with no error does
    assert a.interval(1495, 1500)[0] >= 0.99               # 1,500 with 5 errors does
    assert a.interval(1490, 1500)[0] < 0.99
    assert a.documents_for(0.99, 99, 100) is None          # at 99% now, more documents cannot show more than 99%
    r = a._rate(68, 68)
    assert r["rate"] == 1.0 and 300 < r["documentsFor99"] < 400
    assert a._rate(0, 0)["ci95"] is None


def test_report_is_split_by_state(tmp_path, monkeypatch):
    import json
    a = _tool()
    from app import pipeline
    (tmp_path / "a.jpg").write_bytes(b"x")
    (tmp_path / "b.jpg").write_bytes(b"x")
    (tmp_path / "labels.json").write_text(json.dumps({"a.jpg": {"documentNumber": "A1", "nationality": "TUN"},
                                                       "b.jpg": {"documentNumber": "B2", "nationality": "FRA"}}), encoding="utf-8")
    answers = {"a.jpg": ("done", {"document": {"documentNumber": "A1", "issuingState": "TUN", "nationality": "TUN"}, "needsReview": False}),
               "b.jpg": ("done", {"document": {"documentNumber": "XX", "issuingState": "FRA", "nationality": "FRA"}, "needsReview": True})}
    seen = iter(sorted(answers))
    monkeypatch.setattr(pipeline, "run", lambda images, hint, form, engine: answers[next(seen)])
    monkeypatch.setattr("app.engines.get_engine", lambda: None)
    report = a.run(tmp_path)
    assert report["byState"]["TUN"]["acceptedCorrect"]["correct"] == 1
    assert report["byState"]["FRA"]["documentsFullyCorrect"]["correct"] == 0
    assert report["acceptedCorrect"]["of"] == 1 and "ALL" in a.summary(report)
