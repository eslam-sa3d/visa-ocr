"""The 5-second answer counts from the upload's arrival: time waiting in the queue is part of it. An upload that waited until
no reading could end in time is not read (answered busy), so a reader is never spent on an answer that is already late."""
import time
import pytest

from app import config, pipeline, worker
from app.review import Applicant


def test_waiting_in_the_queue_shortens_the_reading_budget(monkeypatch):
    seen = {}

    def fake_run(images, hint, applicant, engine, due_at=None):
        seen["due_at"] = due_at
        with config.answer_by(max(0.5, due_at - time.time())):
            seen["left"] = config.time_left()
        return "done", {}

    monkeypatch.setattr(pipeline, "run", fake_run)
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "5")
    worker._run("j1", [b""], None, Applicant(), lambda: None, queued_at=time.time() - 2.0)
    assert 2.0 < seen["left"] < config.reading_budget_seconds() - 1.9


def test_an_upload_whose_answer_is_already_due_is_not_read(monkeypatch):
    called = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: called.append(1) or ("done", {}))
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "5")
    status, payload = worker._run("j2", [b""], None, Applicant(), lambda: None, queued_at=time.time() - 4.0)
    assert status == "failed" and payload["code"] == "busy" and not called


def test_a_long_deadline_reads_even_after_a_long_wait(monkeypatch):
    called = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: called.append(1) or ("done", {}))
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "85")
    worker._run("j3", [b""], None, Applicant(), lambda: None, queued_at=time.time() - 4.0)
    assert called


def test_pipeline_run_counts_down_from_due_at():
    class Engine:
        name = "x"

    left = {}

    def fake(images, hint, applicant, engine):
        left["s"] = config.time_left()
        return "failed", {}

    orig = pipeline._run
    pipeline._run = fake
    try:
        pipeline.run([b""], None, Applicant(), Engine(), due_at=time.time() + 1.0)
    finally:
        pipeline._run = orig
    assert 0.5 <= left["s"] <= 1.0


def test_not_ready_while_the_readers_load_their_models(monkeypatch):
    import threading

    from app import readers
    gate = threading.Event()
    t = threading.Thread(target=gate.wait, daemon=True)
    t.start()
    monkeypatch.setattr(readers, "_warming", [t])
    assert not readers.warmed()
    gate.set()
    t.join(2)
    assert readers.warmed()
    monkeypatch.setattr(readers, "_warming", [])
    assert readers.warmed()


def test_the_time_needed_follows_the_readings_on_this_server(monkeypatch):
    monkeypatch.setattr(worker, "_recent_reads", __import__("collections").deque(maxlen=20))
    assert worker.read_seconds_needed() == config.min_read_seconds()
    for s in (3.8, 4.0, 4.2):
        worker._note_read_seconds(s)
    assert worker.read_seconds_needed() == pytest.approx(min(4.2, 0.75 * config.reading_budget_seconds()))
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "20")
    assert worker.read_seconds_needed() == 4.2                          # the slow end of recent readings
    monkeypatch.delenv("RESPONSE_DEADLINE_SECONDS")
    called = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: called.append(1) or ("done", {}))
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "5")
    status, payload = worker._run("j4", [b""], None, Applicant(), lambda: None, queued_at=time.time() - 1.6)
    assert status == "failed" and payload["code"] == "busy" and not called     # waited, 2.8 s left, readings take 3.3 s here


def test_slow_readings_never_turn_every_later_upload_away(monkeypatch):
    # 8 Dec 2026, build Mac: after a spell of 20 s readings under load, the 90th percentile passed the 19.4 s budget and
    # every new upload, queued or not, was answered busy at once, with no reading left to bring the figure down.
    monkeypatch.setattr(worker, "_recent_reads", __import__("collections").deque(maxlen=20))
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "20")
    for _ in range(20):
        worker._note_read_seconds(21.0)
    assert worker.read_seconds_needed() <= 0.75 * config.reading_budget_seconds()
    called = []
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: called.append(1) or ("done", {}))
    status, _ = worker._run("j5", [b""], None, Applicant(), lambda: None, queued_at=time.time() - 0.2)
    assert status == "done" and called                                  # an upload that has not waited is always read
    worker._recent_reads.clear()
    worker._recent_reads.extend((time.monotonic() - worker.RECENT_READS_SECONDS - 1, 21.0) for _ in range(20))
    assert worker.read_seconds_needed() == config.min_read_seconds()    # an old busy spell is forgotten


def test_the_second_card_reader_is_skipped_when_the_answer_is_due_soon(monkeypatch):
    import app.engines.tesseract_text as tt
    called = []
    monkeypatch.setattr(tt, "read_text_lines", lambda *a, **k: called.append(1) or [])
    result = {"document": {"idNumber": "", "nameAr": "", "nameEn": "", "nationality": "", "birthDate": "", "expiryDate": ""},
              "flags": []}
    with config.answer_by(1.0):
        pipeline._fill_from_second_reader(result, [b""], "paddle-ocr")
    assert not called
    with config.answer_by(30):
        pipeline._fill_from_second_reader(result, [b""], "paddle-ocr")
    assert called


def test_a_stalled_warm_up_never_keeps_the_service_out_of_work(monkeypatch):
    import threading
    from app import readers
    gate = threading.Event()
    t = threading.Thread(target=gate.wait, daemon=True)
    t.start()
    monkeypatch.setattr(readers, "_warming", [t])
    monkeypatch.setattr(readers, "_warming_since", [time.monotonic() - 10])
    monkeypatch.setenv("WARM_UP_MAX_SECONDS", "60")
    assert not readers.warmed()
    monkeypatch.setenv("WARM_UP_MAX_SECONDS", "5")
    assert readers.warmed()
    gate.set()
