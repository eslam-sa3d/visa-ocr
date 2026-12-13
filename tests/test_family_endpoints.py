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


class _Spy(_Reader):
    """Records whether the reading ran in MRZ-only mode."""
    seen: list = []

    def extract(self, images, hint):
        from app import config
        _Spy.seen.append(config.mrz_only())
        return super().extract(images, hint)


def _post(client, path):
    return client.post(path, files=[("files", ("p.png", _page(), "image/png"))]).json()


def test_passport_visa_and_residence_card_endpoints_read_the_mrz_side_only(monkeypatch):
    """MRZ_ONLY_ENDPOINTS (default on): the readers run in MRZ-only mode and the printed page is not read."""
    client = TestClient(main.app)
    usa = [VISA[0].replace("UTO", "USA", 1), VISA[1]]
    for path, lines in (("/v1/passports/extract", PASSPORT), ("/v1/visas/extract", usa)):
        _Spy.seen = []
        monkeypatch.setattr(main, "get_engine", lambda lines=lines: _Spy(lines, texts=["DATE OF ISSUE 01 JAN 2020"]))
        job = _post(client, path)
        assert job["status"] == "done" and _Spy.seen == [True], (path, job)
        assert job["result"]["printed"]["scope"] == "mrz_only", job["result"]["printed"]


def test_a_card_front_on_the_residence_card_endpoint_is_asked_for_the_mrz_side(monkeypatch):
    """No MRZ on the residence-card endpoint: the front is not read; the applicant is asked for the MRZ side."""
    monkeypatch.setattr(main, "get_engine", lambda: _Reader(None, texts=["RESIDENCE PERMIT", "SURNAME DOE"]))
    job = _post(TestClient(main.app), "/v1/residence-cards/extract")
    assert job["status"] == "failed" and job["error"]["code"] in ("mrz_not_found", "image_unclear"), job
    assert job["error"]["retake"]["recommended"]


def test_the_documents_and_gulf_card_endpoints_still_read_the_page(monkeypatch):
    """/v1/documents/extract takes every document, and a Saudi Iqama has no MRZ: neither runs in MRZ-only mode."""
    client = TestClient(main.app)
    for path in ("/v1/documents/extract", "/v1/gcc-cards/extract"):
        _Spy.seen = []
        monkeypatch.setattr(main, "get_engine", lambda: _Spy(PASSPORT))
        _post(client, path)
        assert _Spy.seen and not any(_Spy.seen), path


def test_mrz_only_endpoints_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("MRZ_ONLY_ENDPOINTS", "0")
    _Spy.seen = []
    monkeypatch.setattr(main, "get_engine", lambda: _Spy(PASSPORT))
    job = _post(TestClient(main.app), "/v1/passports/extract")
    assert job["status"] == "done" and _Spy.seen == [False]
    assert job["result"].get("printed", {}).get("scope") != "mrz_only"
