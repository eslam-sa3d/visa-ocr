"""Uploads are synchronous: the call answers with the result. No job id is shown and there is nothing to call afterwards."""
import io

import pytest
from fastapi.testclient import TestClient

import app.main as m

client = TestClient(m.app)


def _page() -> bytes:
    Image = pytest.importorskip("PIL.Image")
    buf = io.BytesIO()
    Image.new("RGB", (800, 500), "white").save(buf, format="PNG")
    return buf.getvalue()


def _upload(route="/v1/documents/extract", headers=None):
    return client.post(route, headers=headers or {}, files=[("files", ("p.png", _page(), "image/png"))])


def test_upload_answers_with_the_result_and_no_job_id():
    r = _upload(headers={"X-Correlation-ID": "portal-1"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"correlationId", "status", "result", "error"}
    assert body["correlationId"] == "portal-1" and body["status"] == "failed"         # a blank page has no MRZ
    assert body["error"]["code"] in {"mrz_not_found", "engine_unavailable"}


def test_passport_and_card_routes_answer_directly():
    for route in ("/v1/passports/extract", "/v1/cards/extract"):
        r = _upload(route)
        assert r.status_code == 200 and r.json()["status"] in ("done", "failed") and "jobId" not in r.json()


class _NeverRuns:
    def submit(self, fn, *args, **kwargs):
        pass


def test_a_reading_that_does_not_finish_in_time_answers_504(monkeypatch):
    monkeypatch.setattr(m, "_ocr_pool", _NeverRuns())
    monkeypatch.setenv("EXTRACT_WAIT_SECONDS", "5")
    r = _upload()
    assert r.status_code == 504 and r.json()["detail"]["code"] == "timed_out" and "jobId" not in r.text


def test_job_and_correction_endpoints_are_gone():
    assert client.get("/v1/jobs/" + "a" * 32).status_code == 404
    assert client.post("/v1/jobs/" + "a" * 32 + "/corrections", json={}).status_code in (404, 405)
    paths = m.app.openapi()["paths"]
    assert not any(p.startswith("/v1/jobs") for p in paths)
    assert "consent_training" not in str(m.app.openapi())


def test_a_repeated_idempotency_key_answers_with_the_same_result():
    h = {"Idempotency-Key": "sync-upload-1"}
    first = _upload(headers=h).json()
    again = _upload(headers=h)
    assert again.status_code == 200 and again.json() == first
