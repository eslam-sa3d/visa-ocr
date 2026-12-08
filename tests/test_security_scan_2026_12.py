"""Fixes for the findings of the December 2026 security scan that were fixed by hand (F1, F2, F7, F10)."""
import asyncio
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image

from app import config, main, security
from app.uploads import UploadError, shrink_for_ocr, validate_image
from tests.test_nca_controls import h, roles as roles_fixture

roles = roles_fixture

ROOT = Path(__file__).resolve().parent.parent


# F7 (CWE-770): JSON routes get a small body ceiling, uploads keep theirs
def test_mrz_parse_refuses_a_large_body_before_reading_it(roles):
    client, _ = roles
    big = json.dumps({"lines": ["P<" + "A" * 42] * 2, "pad": "x" * (config.max_json_body_bytes() + 10)})
    r = client.post("/v1/mrz/parse", content=big, headers={**h("portal"), "Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["detail"]["code"] == "body_too_large"


@pytest.mark.parametrize("path", ["/v1/mrz/parse", "/v1/mrz/parse/", "/v1/mrz/parse\n", "/v1/models", "/v1x"])
def test_only_the_upload_routes_get_the_upload_ceiling(path):
    assert security.body_limit_for(path) == config.max_json_body_bytes()


@pytest.mark.parametrize("path", sorted(security.UPLOAD_ROUTES))
def test_an_upload_route_keeps_its_ceiling_with_or_without_a_trailing_slash(path):
    assert security.body_limit_for(path) == security.body_limit_for(path + "/") == config.max_body_bytes()


def test_upload_route_list_is_every_route_that_takes_a_file():
    from fastapi.routing import APIRoute
    from fastapi.params import File
    takes_file = set()
    for route in main.app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/v1"):
            if any(isinstance(p.field_info, File) for p in route.dependant.body_params):
                takes_file.add(route.path)
    assert takes_file == set(security.UPLOAD_ROUTES)


def test_face_compare_refuses_a_key_without_upload_before_the_body(roles):
    client, _ = roles
    r = client.post("/v1/faces/compare", content=b"x" * 100,
                    headers={**h("reviewer"), "Content-Type": "multipart/form-data; boundary=x"})
    assert r.status_code == 403


# F2 (CWE-770): PDFs have their own pool, one at a time per caller, and nothing waits for a slot without end
def test_a_caller_draws_one_pdf_at_a_time_and_others_still_get_theirs(monkeypatch):
    monkeypatch.setattr(main, "_pdf_slots", None)
    monkeypatch.setattr(main, "_pdf_by_caller", {})

    async def run():
        async with main._pdf_slot("key|1.1.1.1"):
            with pytest.raises(HTTPException) as busy:
                async with main._pdf_slot("key|1.1.1.1"):
                    pass
            assert busy.value.status_code == 429
            async with main._pdf_slot("key|2.2.2.2"):          # another applicant behind the same key
                pass
        assert main._pdf_by_caller == {}
    asyncio.run(run())


def test_pdf_renders_do_not_hold_the_image_decode_slots(monkeypatch):
    monkeypatch.setattr(main, "_shrink_slots", None)
    monkeypatch.setattr(main, "_pdf_slots", None)
    monkeypatch.setattr(main, "_pdf_by_caller", {})

    async def run():
        async with main._pdf_slot("a"), main._pdf_slot("b"):
            async with main._decode_slot(), main._decode_slot():
                pass
    asyncio.run(run())


def test_waiting_for_a_decode_slot_ends_in_busy(monkeypatch):
    monkeypatch.setattr(main, "_shrink_slots", None)
    monkeypatch.setenv("DECODE_WAIT_SECONDS", "1")

    async def run():
        async with main._decode_slot(), main._decode_slot():
            with pytest.raises(HTTPException) as busy:
                async with main._decode_slot():
                    pass
            assert busy.value.status_code == 503 and busy.value.detail["code"] == "busy"
        assert main._decode_slots()._value == 2
    asyncio.run(run())


# F1 (CWE-770): a PNG or WebP is held full size, so it gets a lower pixel cap, and no redundant full-size copies are made
def _png(w, h, mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, (w, h), "white").save(out, "PNG")
    return out.getvalue()


def test_a_lossless_image_over_its_pixel_cap_is_refused_from_the_header(monkeypatch):
    monkeypatch.setenv("MAX_LOSSLESS_PIXELS", "1000000")
    with pytest.raises(UploadError) as exc:
        validate_image(_png(1100, 1000), "image/png")
    assert exc.value.status_code == 413 and exc.value.detail["code"] == "image_too_many_pixels"
    validate_image(_png(1000, 1000), "image/png")
    big_jpeg = io.BytesIO()
    Image.new("RGB", (1100, 1000), "white").save(big_jpeg, "JPEG")
    validate_image(big_jpeg.getvalue(), "image/jpeg")                # a JPEG is decoded at a reduced scale


def test_the_lossless_cap_never_exceeds_the_general_one(monkeypatch):
    monkeypatch.setenv("MAX_IMAGE_PIXELS", "5000000")
    monkeypatch.setenv("MAX_LOSSLESS_PIXELS", "9000000")
    assert config.max_lossless_pixels() == 5_000_000


def test_shrink_still_turns_the_page_upright_and_lays_transparency_on_white(monkeypatch):
    monkeypatch.setenv("WORK_MAX_SIDE", "100")
    img = Image.new("RGBA", (300, 150), (0, 0, 0, 0))
    exif = img.getexif()
    exif[0x0112] = 6                                              # rotated a quarter turn
    out = io.BytesIO()
    img.save(out, "PNG", exif=exif)
    with Image.open(io.BytesIO(shrink_for_ocr(out.getvalue()))) as done:
        assert done.size == (50, 100) and done.mode == "RGB" and done.getpixel((10, 10)) == (255, 255, 255)


# F10 (CWE-328/345): the approver signs a full digest of everything used later, and the pixels they saw
def _signed_store(tmp_path, monkeypatch):
    from app import signing
    from tests.test_security_audit_3 import _store_with_correction
    key, priv, pub = signing.new_pair()
    (tmp_path / "approvers.json").write_text(json.dumps([{"name": "omar", "public_key": pub.decode()}]), encoding="utf-8")
    (tmp_path / "omar.pem").write_bytes(priv)
    monkeypatch.setenv("APPROVER_KEYS_FILE", str(tmp_path / "approvers.json"))
    line = {"image": 0, "box": [5, 5, 200, 60], "text": "REVIEWED", "lang": "en"}
    ts = _store_with_correction(tmp_path, [line])
    return ts, tmp_path / "store" / "jobs" / "job1"


def _tool(tmp_path, *args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "approve_corrections.py"), "--store-dir",
                           str(tmp_path / "store"), *args], capture_output=True, text=True, encoding="utf-8", cwd=ROOT)


def test_the_digest_is_full_and_covers_every_field_used_later():
    from app.training_store import record_digest
    rec = {"jobId": "j", "reviewer": "a", "submittedBy": "k", "submittedByName": "n", "document": {}, "lines": [],
           "ocr": {"confidence": 0.5}, "createdAt": "t"}
    d = record_digest(rec)
    assert len(d) == 64
    for k in ("jobId", "submittedByName", "ocr", "lines"):
        assert record_digest({**rec, k: "changed"}) != d
    assert record_digest({**rec, "status": "approved", "approvedBy": "omar", "approvedDigest": d}) == d


def test_a_file_name_or_short_digest_no_longer_selects_a_correction(tmp_path):
    from app.training_store import load_corrections, record_digest
    from tests.test_security_audit_3 import _store_with_correction
    ts = _store_with_correction(tmp_path, [{"image": 0, "box": [5, 5, 200, 60], "text": "X", "lang": "en"}])
    path, rec = load_corrections(tmp_path / "store" / "jobs" / "job1")[0]
    for name in (path.name, path.stem, record_digest(rec)[:16]):
        with pytest.raises(ValueError):
            ts.decide("job1", "omar", correction=name)


def test_signed_approval_is_void_after_an_edit_or_a_move(tmp_path, monkeypatch):
    from app.training_store import approved_correction, load_corrections, record_digest
    ts, job = _signed_store(tmp_path, monkeypatch)
    shown = _tool(tmp_path, "--show", "job1")
    crops = next(ln.split()[1] for ln in shown.stdout.splitlines() if ln.strip().startswith("crops "))
    digest = record_digest(load_corrections(job)[0][1])
    done = _tool(tmp_path, "--approve", "job1", "--correction", digest, "--crops", crops, "--approver", "omar",
                 "--sign-key", str(tmp_path / "omar.pem"))
    assert done.returncode == 0, done.stderr
    assert approved_correction(job) is not None
    path = load_corrections(job)[0][0]
    rec = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**rec, "ocr": {"confidence": 0.99, "fieldsChanged": []}}), encoding="utf-8")
    assert approved_correction(job) is None                                      # statistics edited after approval
    path.write_text(json.dumps(rec), encoding="utf-8")
    other = job.parent / "job2"
    (other / "corrections").mkdir(parents=True)
    (other / "corrections" / path.name).write_text(json.dumps(rec), encoding="utf-8")
    assert approved_correction(other) is None                                    # a copy in another job's folder


def test_show_prints_the_reading_statistics_and_approve_needs_the_crops_seen(tmp_path, monkeypatch):
    from app.training_store import load_corrections, record_digest
    ts, job = _signed_store(tmp_path, monkeypatch)
    path = load_corrections(job)[0][0]
    rec = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**rec, "ocr": {"confidence": 0.42}}), encoding="utf-8")
    shown = _tool(tmp_path, "--show", "job1").stdout
    assert "ocr confidence: 0.42" in shown
    digest = record_digest(load_corrections(job)[0][1])
    refused = _tool(tmp_path, "--approve", "job1", "--correction", digest, "--crops", "0" * 16, "--approver", "omar",
                    "--sign-key", str(tmp_path / "omar.pem"))
    assert refused.returncode != 0 and "--crops" in (refused.stderr + refused.stdout)
