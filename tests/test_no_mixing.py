"""Many applicants uploading at once each get the reading of their own document, never another's.

Each test document carries its own number in the image width; the engine below reads that width and answers with a valid
MRZ for that number, after a pause so the readings overlap. Every answer must name the document that was sent on that
same connection."""
import io
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image

from app import main
from app.mrz import check_digit
from tests.test_openshift_review import h, svc as svc_fixture  # noqa: F401

svc = svc_fixture
BASE_WIDTH = 400


def doc_number(i: int) -> str:
    return f"AB{i:07d}"


def mrz_for(i: int) -> list[str]:
    num, birth, expiry = doc_number(i), "900101", "351231"
    l2 = f"{num}{check_digit(num)}UTO{birth}{check_digit(birth)}F{expiry}{check_digit(expiry)}" + "<" * 14 + "0"
    composite = l2[0:10] + l2[13:20] + l2[21:43]
    return [f"P<UTOAPPLICANT<<NUMBER<{chr(65 + i % 26)}".ljust(44, "<"), l2 + str(check_digit(composite))]


def image_for(i: int) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (BASE_WIDTH + 4 * i, 300), "white").save(out, "PNG")
    return out.getvalue()


class WidthEngine:
    """Reads the applicant's number from the image width and answers with that applicant's MRZ."""
    name = "width"

    def extract(self, images, hint):
        from app.engines.base import EngineOutput
        with Image.open(io.BytesIO(images[0])) as im:
            i = (im.width - BASE_WIDTH) // 4
        time.sleep(0.02)                                     # keep several readings in flight at once
        return EngineOutput(engine=self.name, mrz_lines=mrz_for(i))


@pytest.fixture
def busy(svc, monkeypatch):
    monkeypatch.setattr(main, "get_engine", lambda: WidthEngine())
    from app import pipeline
    monkeypatch.setattr(pipeline, "_small_image_note", lambda images: None)   # the engine tells pages apart by width
    for slots in ("_shrink_slots", "_pdf_slots"):           # made afresh on this test's event loop
        monkeypatch.setattr(main, slots, None)
    monkeypatch.setattr(main, "_pdf_by_caller", {})
    monkeypatch.setenv("MAX_PENDING_JOBS", "500")
    monkeypatch.setenv("MAX_PENDING_PER_KEY", "0")
    monkeypatch.setenv("RATE_LIMIT_PER_MIN", "0")
    monkeypatch.setenv("RESPONSE_DEADLINE_SECONDS", "60")
    with svc[0] as client:                                   # one event loop serves every concurrent upload, as in production
        yield client


def send(client, i, key="portal-a", idem=None, surname=None):
    headers = h(key, **({"Idempotency-Key": idem} if idem else {}))
    data = {"expected_surname": surname} if surname else None
    return client.post("/v1/documents/extract", files=[("files", (f"{i}.png", image_for(i), "image/png"))],
                       data=data, headers=headers)


def number_in(r) -> str:
    assert r.status_code == 200, r.text
    body = r.json()
    return body["result"]["document"]["documentNumber"]


def test_the_engine_reads_each_test_document_as_its_own():
    assert WidthEngine().extract([image_for(37)], None).mrz_lines == mrz_for(37)


def test_sixty_applicants_at_once_each_get_their_own_document(busy):
    keys = ["portal-a", "portal-b"]
    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = list(pool.map(lambda i: (i, send(busy, i, keys[i % 2])), range(60)))
    for i, r in answers:
        assert number_in(r) == doc_number(i)


def test_a_reused_idempotency_key_with_another_document_reads_the_new_document(busy):
    assert number_in(send(busy, 1, idem="form-42")) == doc_number(1)
    assert number_in(send(busy, 2, idem="form-42")) == doc_number(2)       # another applicant, same key: read, not reused


def test_a_reused_idempotency_key_with_other_form_values_is_a_new_reading(busy):
    first = send(busy, 3, idem="form-43", surname="APPLICANT").json()
    other = send(busy, 3, idem="form-43", surname="SOMEONE").json()
    assert other["correlationId"] != first["correlationId"]


def test_a_true_retry_still_gets_the_first_answer(busy):
    first = send(busy, 5, idem="form-44").json()
    again = send(busy, 5, idem="form-44").json()
    assert again == first


def test_reused_keys_under_load_never_cross(busy):
    """Many applicants at once, all sent with the same key, as a broken portal would: each still gets its own reading."""
    with ThreadPoolExecutor(max_workers=16) as pool:
        answers = list(pool.map(lambda i: (i, send(busy, i, idem="same-key-for-everyone")), range(40)))
    for i, r in answers:
        assert number_in(r) == doc_number(i)
