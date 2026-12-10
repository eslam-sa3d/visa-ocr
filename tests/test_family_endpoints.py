"""One endpoint per family of documents: UK/US/Schengen visas, UK/US/Schengen residence cards, Gulf cards."""
from fastapi.testclient import TestClient

import app.main as main
from app import pipeline
from tests.test_photo_and_passport import PASSPORT, VISA, _page, _Reader


def test_each_family_takes_only_its_own_documents():
    accepts = pipeline.family_accepts
    assert accepts(pipeline.VISA_STICKER, {"kind": "visa", "issuingState": "USA"})
    assert accepts(pipeline.VISA_STICKER, {"kind": "visa", "issuingState": "D"})
    assert not accepts(pipeline.VISA_STICKER, {"kind": "visa", "issuingState": "SAU"})
    assert not accepts(pipeline.VISA_STICKER, {"kind": "passport", "issuingState": "GBR"})
    assert accepts(pipeline.WESTERN_CARD, {"kind": "uk_residence_permit"})
    assert accepts(pipeline.WESTERN_CARD, {"kind": "id_card", "issuingState": "FRA"})
    assert not accepts(pipeline.WESTERN_CARD, {"kind": "iqama"})
    assert not accepts(pipeline.WESTERN_CARD, {"kind": "visa", "issuingState": "GBR"})
    assert accepts(pipeline.GCC_CARD, {"kind": "iqama"})
    assert accepts(pipeline.GCC_CARD, {"kind": "id_card", "issuingState": "KWT"})
    assert not accepts(pipeline.GCC_CARD, {"kind": "eu_residence_permit"})
    assert not accepts(pipeline.GCC_CARD, {"kind": "passport", "issuingState": "SAU"})


def test_the_endpoints_turn_back_another_family(monkeypatch):
    client = TestClient(main.app)
    monkeypatch.setattr(main, "get_engine", lambda: _Reader(PASSPORT))
    for path, code in (("/v1/visas/extract", "not_a_visa"), ("/v1/residence-cards/extract", "not_a_western_card"),
                       ("/v1/gcc-cards/extract", "not_a_gcc_card")):
        job = client.post(path, files=[("files", ("p.png", _page(), "image/png"))]).json()
        assert job["status"] == "failed" and job["error"]["code"] == code and job["error"]["retake"]["recommended"]
    monkeypatch.setattr(main, "get_engine", lambda: _Reader(VISA))          # a visa of a made-up state (UTO)
    job = client.post("/v1/visas/extract", files=[("files", ("p.png", _page(), "image/png"))]).json()
    assert job["status"] == "failed" and job["error"]["code"] == "not_a_visa"


def test_a_visa_of_the_family_is_read(monkeypatch):
    usa = [VISA[0].replace("UTO", "USA", 1), VISA[1]]
    monkeypatch.setattr(main, "get_engine", lambda: _Reader(usa))
    job = TestClient(main.app).post("/v1/visas/extract", files=[("files", ("p.png", _page(), "image/png"))]).json()
    assert job["status"] == "done" and job["result"]["document"]["kind"] == "visa"
