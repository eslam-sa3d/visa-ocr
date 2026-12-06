"""An upload answers with its own result when the reading finishes within the wait (200), and with the running job when it
does not (202), so a caller needs no second call in the usual case."""
import io

import pytest
from fastapi.testclient import TestClient

import app.main as m

pytestmark = pytest.mark.syncwait
client = TestClient(m.app)


def _page() -> bytes:
    Image = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    Image.new("RGB", (800, 500), "white").save(buf, format="PNG")
    return buf.getvalue()


def _upload(route="/v1/documents/extract", params=None, headers=None):
    return client.post(route, params=params or {}, headers=headers or {},
                       files=[("files", ("p.png", _page(), "image/png"))])


def test_upload_answers_with_the_result_when_the_reading_finishes():
    r = _upload()
    assert r.status_code == 200
    job = r.json()
    assert job["status"] in ("done", "failed") and set(job) >= {"jobId", "correlationId", "createdAt", "result", "error"}
    assert job["error"]["code"] in {"mrz_not_found", "engine_unavailable"}     # a blank page has no MRZ
    assert client.get(f"/v1/jobs/{job['jobId']}").json()["status"] == job["status"]   # the job is still there to read


def test_passport_and_card_routes_wait_too():
    for route in ("/v1/passports/extract", "/v1/cards/extract"):
        r = _upload(route)
        assert r.status_code == 200 and r.json()["status"] in ("done", "failed")


class _NeverRuns:
    def submit(self, fn, *args, **kwargs):
        pass


def test_a_reading_that_takes_longer_than_the_wait_answers_202_processing(monkeypatch):
    monkeypatch.setattr(m, "_ocr_pool", _NeverRuns())
    r = _upload(params={"wait": 0.5})
    assert r.status_code == 202
    job = r.json()
    assert job["status"] in ("queued", "processing") and job["result"] is None and job["jobId"]


def test_wait_zero_or_the_setting_answers_at_once(monkeypatch):
    monkeypatch.setattr(m, "_ocr_pool", _NeverRuns())
    assert _upload(params={"wait": 0}).status_code == 202
    monkeypatch.setenv("EXTRACT_WAIT_SECONDS", "0")
    assert _upload().status_code == 202


def test_wait_out_of_range_is_refused():
    assert _upload(params={"wait": 61}).status_code == 422


def test_a_repeated_idempotency_key_answers_with_the_same_finished_job():
    h = {"Idempotency-Key": "sync-upload-1"}
    first = _upload(headers=h)
    again = _upload(headers=h)
    assert again.status_code == 200 and again.json()["jobId"] == first.json()["jobId"] and again.json()["reused"] is True


def test_reading_a_job_waits_for_its_result_by_default(monkeypatch):
    monkeypatch.setattr(m, "_ocr_pool", _NeverRuns())
    job_id = _upload(params={"wait": 0}).json()["jobId"]
    monkeypatch.setenv("JOB_READ_WAIT_SECONDS", "0.5")
    import time
    t = time.monotonic()
    r = client.get(f"/v1/jobs/{job_id}")                       # no ?wait=: the default wait applies
    assert r.status_code == 200 and r.json()["status"] == "queued" and time.monotonic() - t >= 0.4
    t = time.monotonic()
    client.get(f"/v1/jobs/{job_id}?wait=0")                    # ?wait=0 answers at once
    assert time.monotonic() - t < 0.4
