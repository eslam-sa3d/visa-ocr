"""The three gates of an upload: the file type (by content), clarity answered at once, then Arabic details for documents of
Arab states and the MRZ alone for every other document. All documents here are made up."""
import io
import time

import pytest
from PIL import Image, ImageFilter

from app import pipeline, uploads
from app.engines.base import EngineOutput
from app.review import Applicant


def _png(size=(1600, 1100), blur=0):
    img = Image.new("RGB", size, "white")
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    for y in range(100, 1000, 40):
        d.text((100, y), "ABCDEFGHIJ 0123456789 KLMNOPQRST" * 2, fill="black")
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    raw = io.BytesIO()
    img.save(raw, "PNG")
    return raw.getvalue()


def test_only_images_and_pdfs_pass_the_type_gate_with_messages_in_both_languages():
    with pytest.raises(uploads.UploadError) as e:
        uploads.validate_image(b"PK\x03\x04 a word file", "application/msword")
    d = e.value.detail
    assert e.value.status_code == 415 and d["code"] == "bad_type"
    assert d["messages"]["en"] and d["messages"]["ar"].startswith("نوع الملف غير مقبول")
    with pytest.raises(uploads.UploadError) as e:
        uploads.validate_image(b"not really a png", "image/png")
    assert e.value.detail["code"] == "type_mismatch" and "ar" in e.value.detail["messages"]


def test_webp_photos_are_accepted():
    raw = io.BytesIO()
    Image.open(io.BytesIO(_png())).save(raw, "WEBP")
    assert uploads.validate_image(raw.getvalue(), "image/webp") == (1600, 1100)


@pytest.mark.clarity
def test_an_unclear_photo_is_answered_within_two_seconds_without_reading(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    read = []

    class Reader:
        name = "stub"

        def extract(self, images, hint=None):
            read.append(1)
            return EngineOutput(engine="stub", mrz_lines=[L1, L2])
    monkeypatch.setattr(main, "get_engine", lambda: Reader())
    client = TestClient(main.app)
    started = time.monotonic()
    r = client.post("/v1/passports/extract", files=[("files", ("p.png", _png(blur=12), "image/png"))])
    took = time.monotonic() - started
    assert r.status_code == 422 and r.json()["detail"]["code"] == "image_unclear"
    assert r.json()["detail"]["retake"]["messages"]["ar"] and not read and took < 2.0


L1 = "P<FRASAMPLE<<NORA<<<<<<<<<<<<<<<<<<<<<<<<<<<"
L2 = "A1234567<6FRA9003152F3106143<<<<<<<<<<<<<<04"


def _page():
    return [{"text": "Date of issue 15 MAR 2021", "box": [[100, 300], [500, 300], [500, 330], [100, 330]], "score": 0.9},
            {"text": "Place of issue PARIS", "box": [[100, 360], [500, 360], [500, 390], [100, 390]], "score": 0.9}]


class _Engine:
    name = "stub"

    def __init__(self, l1=L1, l2=L2):
        self.lines = [l1, l2]

    def extract(self, images, hint=None):
        return EngineOutput(engine="stub", mrz_lines=self.lines, fields={"textLines": _page()})


@pytest.mark.mrz_only_scope
def test_a_document_of_another_state_is_answered_from_its_mrz_alone(monkeypatch):
    monkeypatch.setenv("PRINTED_FIELDS_SCOPE", "arab")
    status, res = pipeline.run([b""], None, Applicant(), _Engine())
    assert status == "done" and res["printed"] == {"status": "not_read", "fields": {}, "confidence": {}, "scope": "mrz_only"}
    assert res["document"]["documentNumber"] == "A1234567"


@pytest.mark.mrz_only_scope
def test_a_document_of_an_arab_state_gets_its_printed_details():
    l1, l2 = L1.replace("FRA", "JOR"), L2.replace("FRA", "JOR")
    status, res = pipeline.run([b""], None, Applicant(), _Engine(l1, l2))
    assert status == "done" and res["printed"].get("scope") != "mrz_only"


@pytest.mark.mrz_only_scope
def test_all_scope_reads_every_state(monkeypatch):
    monkeypatch.setenv("PRINTED_FIELDS_SCOPE", "all")
    status, res = pipeline.run([b""], None, Applicant(), _Engine())
    assert res["printed"].get("scope") != "mrz_only" and res["printed"]["fields"].get("placeOfIssue") == "PARIS"


def test_every_answer_has_the_issue_date_in_its_document(monkeypatch):
    monkeypatch.setenv("PRINTED_FIELDS_SCOPE", "arab")
    status, res = pipeline.run([b""], None, Applicant(), _Engine())
    assert status == "done" and res["document"]["issueDate"] == ""          # not read: present, empty
    res = {"document": {"expiryDate": "2030-01-01"}, "printed": {"fields": {"issueDate": "2020-01-02"}}}
    pipeline._issue_date_in_document(res)
    assert res["document"]["issueDate"] == "2020-01-02" and res["document"]["issueDateSource"] == "printed page"
    res = {"document": {"issueDate": "2019-05-05"}}
    pipeline._issue_date_in_document(res)
    assert res["document"]["issueDate"] == "2019-05-05" and "issueDateSource" not in res["document"]
