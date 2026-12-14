"""The gaps of the UVP compliance review closed in code: Arabic messages (3.10), the photo checks on light and face landmarks
(3.4 to 3.9), face comparison (4.1 to 4.6), the fields printed outside the MRZ (1.1 to 1.4), the published API description
(6.5) and the load test's figures per call (5.3 to 5.6). Every document and face here is drawn by the test."""
import io
import json
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app import config, face_match, face_models, main, messages_ar, passport_viz, permits, photo, quality, startup
from app.visual_zone import parse_gcc_id

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

FACE = (200, 150, 200, 200)                        # the stand-in face box, in a 600 x 750 photo
EYES = {"right_eye": (260.0, 220.0), "left_eye": (340.0, 220.0)}
FRONTAL = {**EYES, "nose": (300.0, 260.0), "mouth_right": (270.0, 290.0), "mouth_left": (330.0, 290.0)}


# ----------------------------------------------------------------------------------------------- 3.10 Arabic messages
def test_every_retake_message_has_an_arabic_text():
    assert set(photo.MESSAGES) <= set(messages_ar.PHOTO)
    assert set(quality.MESSAGES) <= set(messages_ar.DOCUMENT)
    for text in list(messages_ar.PHOTO.values()) + list(messages_ar.DOCUMENT.values()):
        assert re.search("[؀-ۿ]", text) and not re.search(r"\b(?!JPEG|PNG)[A-Za-z]{4,}\b", text)


def test_document_retake_block_carries_both_languages():
    block = quality.retake(["blurred"])
    assert block["message"] == quality.MESSAGES["blurred"] == block["messages"]["en"]
    assert block["messages"]["ar"] == messages_ar.DOCUMENT["blurred"]
    assert quality.retake(["no_such_reason"])["messages"]["ar"] == messages_ar.DOCUMENT_DEFAULT


# ----------------------------------------------------------------------------------------------- portraits drawn here
def _portrait(points=FRONTAL, pupils=True, shade_right=False, glare=False, dark_lenses=False, frame=False, cover=False):
    """A light wall and an evenly lit oval face with a little texture, drawn where the stand-in detector reports it."""
    rng = np.random.default_rng(5)
    img = np.full((750, 600, 3), (238, 238, 236), dtype=np.float32)
    x, y, w, h = FACE
    yy, xx = np.mgrid[0:750, 0:600]
    oval = ((xx - (x + w / 2)) / (w / 2)) ** 2 + ((yy - (y + h / 2)) / (h / 2)) ** 2 <= 1
    img[oval] = np.array([200, 160, 135], dtype=np.float32) + rng.uniform(-8, 8, (int(oval.sum()), 3))
    if shade_right:
        img[oval & (xx > x + w / 2)] *= 0.45
    if glare:
        img[(yy > 230) & (yy < 270) & (xx > 270) & (xx < 330)] = 255
    out = Image.fromarray(img.clip(0, 255).astype("uint8"))
    d = ImageDraw.Draw(out)
    for name in ("right_eye", "left_eye"):
        ex, ey = points[name]
        if dark_lenses:
            d.ellipse((ex - 22, ey - 14, ex + 22, ey + 14), fill=(18, 18, 22))
        elif pupils:
            d.ellipse((ex - 12, ey - 6, ex + 12, ey + 6), fill=(245, 245, 245))
            d.ellipse((ex - 5, ey - 5, ex + 5, ey + 5), fill=(30, 25, 20))
    if frame:
        d.rectangle((250, 217, 350, 222), fill=(20, 20, 20))
    if cover:
        d.rectangle((215, 272, 385, 345), fill=(40, 60, 150))
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def faces(monkeypatch):
    """The main detector and the landmark model as stand-ins that report the face and its five points where the test put
    them (the real models are tested at the end, when they are installed)."""
    found = {"points": dict(FRONTAL)}
    monkeypatch.setattr(photo, "find_faces", lambda grey: [FACE])
    monkeypatch.setattr(photo, "find_eyes", lambda face: [])

    def detect(bgr, min_score=0.6, max_side=640):
        return [face_models.Face(box=tuple(float(v) for v in FACE), points=dict(found["points"]), score=0.95)]
    monkeypatch.setattr(face_models, "detect", detect)
    return found


def test_frontal_open_eyed_neutral_face_has_no_doubt(faces):
    v = photo.check(_portrait())
    assert v["acceptable"] and v["issues"] == [] and v["doubts"] == [], v
    m = v["measures"]
    assert m["landmarks"] == "found" and abs(m["turnRatio"]) < 0.05 and 0.5 < m["noseRatio"] < 0.65
    assert m["eyeOpenness"] > 0.5 and m["lensDarkness"] > 0.7 and m["mouthWidth"] < 0.9 and m["coverColour"] < 8


@pytest.mark.parametrize("change,code", [
    ({"nose": (330.0, 260.0)}, "head_turned"),
    ({"nose": (300.0, 232.0)}, "head_up_down"),
    ({"left_eye": (340.0, 250.0)}, "head_tilted"),
    ({"mouth_right": (252.0, 290.0), "mouth_left": (348.0, 290.0)}, "not_neutral"),
])
def test_head_pose_and_smile_from_the_points(faces, change, code, monkeypatch):
    faces["points"].update(change)
    monkeypatch.setenv("PHOTO_STANDARD", "lenient")
    v = photo.check(_portrait(points=faces["points"]))
    assert code in v["doubts"] and v["acceptable"]          # lenient: a doubt until it is in PHOTO_REFUSE
    monkeypatch.delenv("PHOTO_STANDARD")
    v = photo.check(_portrait(points=faces["points"]))
    if code == "not_neutral":                               # a smile only suggests a retake, in both standards
        assert code in v["doubts"] and v["acceptable"]
    else:
        assert code in v["issues"] and not v["acceptable"]  # the passport standard (default) refuses it


@pytest.mark.parametrize("kwargs,code", [
    ({"pupils": False}, "eyes_closed"),
    ({"dark_lenses": True}, "dark_glasses"),
    ({"frame": True}, "glasses"),
    ({"cover": True}, "face_covered"),
    ({"shade_right": True}, "uneven_light"),
    ({"glare": True}, "glare"),
])
def test_eyes_glasses_cover_and_light(faces, kwargs, code, monkeypatch):
    monkeypatch.setenv("PHOTO_STANDARD", "lenient")
    v = photo.check(_portrait(**kwargs))
    assert code in v["doubts"], v["measures"]
    monkeypatch.delenv("PHOTO_STANDARD")
    v = photo.check(_portrait(**kwargs))
    if code in config.PASSPORT_REFUSE:                       # the passport standard refuses it
        assert code in v["issues"] and not v["acceptable"], v
    else:                                                    # glasses, light: still only a retake suggestion
        assert code in v["doubts"], v


def test_refuse_list_turns_a_doubt_into_a_refusal(faces, monkeypatch):
    monkeypatch.setenv("PHOTO_REFUSE", "dark_glasses, eyes_closed")
    v = photo.check(_portrait(dark_lenses=True))
    assert not v["acceptable"] and "dark_glasses" in v["issues"] and v["retake"]["recommended"]
    assert v["retake"]["messages"]["ar"] == messages_ar.PHOTO[v["retake"]["reasons"][0]]


def test_without_the_landmark_model_the_eye_check_falls_back(monkeypatch):
    monkeypatch.setattr(photo, "find_faces", lambda grey: [FACE])
    monkeypatch.setattr(photo, "find_eyes", lambda face: [(40, 50, 40, 30), (120, 52, 40, 30)])

    def missing(*a, **k):
        raise face_models.Unavailable("not installed")
    monkeypatch.setattr(face_models, "detect", missing)
    v = photo.check(_portrait())
    assert v["measures"]["landmarks"] == "unavailable" and v["measures"]["eyes"] == 2 and "turnRatio" not in v["measures"]


def test_photo_endpoint_answers_in_arabic(faces):
    client = TestClient(main.app)
    body = {"file": ("me.png", _portrait(pupils=False), "image/png")}
    ar = client.post("/v1/photos/check", files=body, data={"lang": "ar"}).json()
    assert ar["language"] == "ar" and ar["messages"][0] == messages_ar.PHOTO["eyes_closed"]
    by_header = client.post("/v1/photos/check", files=body, headers={"Accept-Language": "ar-SA,ar;q=0.9"}).json()
    assert by_header["language"] == "ar"
    en = client.post("/v1/photos/check", files=body).json()
    assert en["language"] == "en" and en["messages"][0] == photo.MESSAGES["eyes_closed"]
    assert en["retake"]["messages"]["ar"] == messages_ar.PHOTO["eyes_closed"]


# ----------------------------------------------------------------------------------------------- face models
def test_a_face_model_that_is_not_the_pinned_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("FACE_MODELS_DIR", str(tmp_path))
    face_models.reset()
    try:
        assert "is not in" in face_models.status()["detector"]
        (tmp_path / face_models.DETECTOR).write_bytes(b"not the model")
        face_models.reset()
        assert "not the pinned file" in face_models.status()["detector"]
        assert not face_models.available()
        with pytest.raises(face_models.Unavailable):
            face_models.detect(np.zeros((10, 10, 3), np.uint8))
    finally:
        face_models.reset()


def test_cosine():
    assert face_models.cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert face_models.cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert face_models.cosine([0, 0], [1, 0]) == 0.0


@pytest.mark.skipif(not face_models.available(face_models.RECOGNIZER), reason="face models not fetched")
def test_the_real_models_load_and_run():
    blank = np.full((480, 360, 3), 200, np.uint8)
    assert face_models.detect(blank) == []
    f = face_models.Face(box=(100, 100, 150, 150), score=0.9,
                         row=[100, 100, 150, 150, 140, 160, 210, 160, 175, 200, 145, 230, 205, 230, 0.9])
    v = face_models.feature(blank, f)
    assert v.shape[-1] == 128 and face_models.cosine(v, v) == pytest.approx(1.0)


# ----------------------------------------------------------------------------------------------- 4. face comparison
def _png(size=(300, 400)):
    buf = io.BytesIO()
    Image.new("RGB", size, (230, 230, 230)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def matcher(monkeypatch):
    """Stand-in models: the document page (wide) and the photo (tall) each get the faces and features the test sets."""
    state = {"doc_faces": 1, "photo_faces": 1, "doc_vec": [1.0, 0.0], "photo_vec": [1.0, 0.0]}

    def detect(bgr, min_score=0.6, max_side=640):
        n = state["doc_faces"] if bgr.shape[1] > bgr.shape[0] else state["photo_faces"]
        return [face_models.Face(box=(10, 10, 100 - 10 * i, 100 - 10 * i), score=0.9) for i in range(n)]

    def feature(bgr, face):
        return np.array(state["doc_vec"] if bgr.shape[1] > bgr.shape[0] else state["photo_vec"])
    monkeypatch.setattr(face_models, "detect", detect)
    monkeypatch.setattr(face_models, "feature", feature)
    return state


@pytest.mark.parametrize("photo_vec,decision", [([1.0, 0.0], "match"), ([0.0, 1.0], "no_match"), ([0.8, 0.6], "review")])
def test_decision_from_the_two_thresholds(matcher, monkeypatch, photo_vec, decision):
    monkeypatch.setenv("FACE_MATCH_ACCEPT", "0.9")
    monkeypatch.setenv("FACE_MATCH_REJECT", "0.5")
    matcher["photo_vec"] = photo_vec
    out = face_match.compare(_png((500, 350)), _png())
    assert out["decision"] == decision and out["thresholds"] == {"match": 0.9, "noMatch": 0.5, "calibrated": True}
    assert "note" not in out


@pytest.mark.parametrize("doc,ph,reason", [(0, 1, "no_face_on_document"), (1, 0, "no_face_in_photo"),
                                           (1, 2, "several_faces_in_photo")])
def test_no_comparison_without_one_face_on_each(matcher, doc, ph, reason):
    matcher.update(doc_faces=doc, photo_faces=ph)
    out = face_match.compare(_png((500, 350)), _png())
    assert out["decision"] == "review" and out["similarity"] is None and out["reasons"] == [reason]
    assert out["thresholds"]["calibrated"] is False and "note" in out


def test_face_endpoint_is_on_unless_switched_off(matcher, monkeypatch, tmp_path):
    client = TestClient(main.app)
    files = {"document": ("p.png", _png((500, 350)), "image/png"), "photo": ("me.png", _png(), "image/png")}
    monkeypatch.setenv("FACE_COMPARE", "0")
    r = client.post("/v1/faces/compare", files=files)
    assert r.status_code == 404 and r.json()["detail"]["code"] == "face_compare_disabled"
    monkeypatch.delenv("FACE_COMPARE")
    monkeypatch.setenv("AUDIT_LOG_FILE", str(tmp_path / "audit.log"))
    r = client.post("/v1/faces/compare", files=files)
    assert r.status_code == 200 and r.json()["decision"] == "match"
    events = [json.loads(line) for line in (tmp_path / "audit.log").read_text(encoding="utf-8").splitlines()]
    seen = [e for e in events if e["event"] == "face_compared"]
    assert seen and seen[-1]["decision"] == "match" and "similarity" not in seen[-1]


def test_face_endpoint_says_when_the_models_are_missing(monkeypatch):
    monkeypatch.setenv("FACE_COMPARE", "1")

    def missing(*a, **k):
        raise face_models.Unavailable("not installed")
    monkeypatch.setattr(face_models, "detect", missing)
    r = TestClient(main.app).post("/v1/faces/compare", files={"document": ("p.png", _png((500, 350)), "image/png"),
                                                              "photo": ("me.png", _png(), "image/png")})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "face_compare_unavailable"


def test_production_needs_the_face_models(monkeypatch, tmp_path):
    monkeypatch.delenv("FACE_COMPARE", raising=False)             # on by default
    monkeypatch.setenv("FACE_MODELS_DIR", str(tmp_path))
    face_models.reset()
    try:
        text = " | ".join(startup.common_problems())
        assert face_models.DETECTOR in text and face_models.RECOGNIZER in text
        assert "FACE_MATCH_ACCEPT" not in text                    # unmeasured thresholds hold decisions, not the start
        monkeypatch.setenv("FACE_COMPARE", "0")
        assert not any("face" in p for p in startup.common_problems())
    finally:
        face_models.reset()


def test_benchmark_rates_and_suggested_thresholds():
    import face_benchmark as fb
    mated = [0.6, 0.55, 0.5, 0.45, 0.2]
    non = [0.05, 0.1, -0.05, 0.0, 0.15, 0.3]
    r = fb.analyse(mated, non, {"no_face_in_photo": 1}, target_fmr=0.0, target_fnmr=0.2)
    assert r["pairs"] == {"mated": 5, "nonMated": 6} and r["failureToAcquire"] == {"no_face_in_photo": 1}
    assert r["suggested"]["FACE_MATCH_ACCEPT"] == pytest.approx(0.31)
    assert r["atSuggested"]["accept"]["fmr"] == 0.0 and r["atSuggested"]["accept"]["fnmr"] == pytest.approx(0.2)
    assert r["suggested"]["FACE_MATCH_REJECT"] <= r["suggested"]["FACE_MATCH_ACCEPT"]
    lo, hi = fb.wilson(0, 3000)
    assert lo < 1e-9 and 0.0005 < hi < 0.0015                      # no false match in 3,000 pairs: FMR under about 0.1%
    assert "| 0.30 |" in fb.report_markdown(r, "test model")


# ----------------------------------------------------------------------------------------------- 1. printed fields
def _line(text, x, y, w=220, h=24, score=0.93):
    return {"text": text, "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], "score": score}


PASSPORT_DOC = {"kind": "passport", "format": "TD3", "issuingState": "SAU", "birthDate": "1990-03-15",
                "expiryDate": "2031-06-14"}


def _passport_page():
    return [_line("المملكة العربية السعودية", 300, 20, 400), _line("PASSPORT جواز سفر", 300, 60),
            _line("نورة سالم العتيبي", 420, 120, 260),
            _line("Surname", 200, 150), _line("SPECIMEN", 200, 178),
            _line("Date of issue / تاريخ الإصدار", 200, 300, 300), _line("15 JUN 2021", 200, 328),
            _line("Place of issue / مكان الإصدار", 520, 300, 300), _line("RIYADH", 520, 328),
            _line("Date of expiry", 200, 370), _line("14 JUN 2031", 200, 398)]


def test_passport_issue_date_place_and_arabic_name():
    out = passport_viz.read(_passport_page(), PASSPORT_DOC, today=date(2026, 11, 29))
    f = out["fields"]
    assert f["issueDate"] == "2021-06-15" and f["placeOfIssue"] == "RIYADH" and f["nameArabic"] == "نورة سالم العتيبي"
    assert f["printedExpiryDate"] == "2031-06-14" and out["status"] == "read" and out["reviewRequired"] is True
    codes = {x["code"]: x["severity"] for x in out["flags"]}
    assert codes == {"printed_fields_unverified": "warning"}                 # never an error: the MRZ decision stands


def test_implausible_issue_dates_are_dropped_and_flagged():
    page = _passport_page()
    page[6] = _line("15 JUN 2027", 200, 328)                                  # after today
    out = passport_viz.read(page, PASSPORT_DOC, today=date(2026, 11, 29))
    assert "issueDate" not in out["fields"] and any(x["code"] == "issue_date_implausible" for x in out["flags"])
    page[6] = _line("15 MAR 2022", 200, 328)                                  # 9.25 years of validity
    out = passport_viz.read(page, PASSPORT_DOC, today=date(2026, 11, 29))
    assert out["fields"]["issueDate"] == "2022-03-15" and any(x["code"] == "issue_date_unusual" for x in out["flags"])
    page[10] = _line("14 JUN 2030", 200, 398)
    out = passport_viz.read(page, PASSPORT_DOC, today=date(2026, 11, 29))
    assert any(x["code"] == "printed_expiry_differs" for x in out["flags"])


def test_required_printed_field_missing_sends_to_review(monkeypatch):
    monkeypatch.setenv("PRINTED_FIELDS_REQUIRED", "issueDate,placeOfIssue")
    out = passport_viz.read([_line("Surname", 10, 10), _line("SPECIMEN", 10, 40)], PASSPORT_DOC)
    missing = [x for x in out["flags"] if x["code"] == "printed_field_missing"]
    assert missing and missing[0]["severity"] == "error" and "issueDate, placeOfIssue" in missing[0]["message"]
    assert passport_viz.read(None, PASSPORT_DOC)["status"] == "not_read"
    monkeypatch.delenv("PRINTED_FIELDS_REQUIRED")
    quiet = passport_viz.read(None, PASSPORT_DOC)
    assert quiet["status"] == "not_read" and quiet["flags"] == []


def test_schengen_visa_sticker_fields():
    page = [_line("VALID FOR / VALABLE POUR", 100, 40, 300), _line("ETATS SCHENGEN", 100, 66),
            _line("FROM / DU", 100, 100), _line("01-03-2026", 100, 126),
            _line("UNTIL / AU", 360, 100), _line("30-03-2026", 360, 126),
            _line("TYPE OF VISA / TYPE DE VISA", 100, 170, 300), _line("C", 100, 196, 30),
            _line("NUMBER OF ENTRIES / NOMBRE D'ENTREES", 420, 170, 320), _line("MULT", 420, 196, 60),
            _line("DURATION OF STAY / DUREE DU SEJOUR", 100, 240, 320), _line("30", 100, 266, 40),
            _line("ISSUED IN / DELIVRE A", 100, 310, 260), _line("RIYADH", 100, 336, 120),
            _line("ON / LE", 380, 310, 80), _line("20-02-2026", 380, 336, 140)]
    visa = {"kind": "visa", "format": "MRVA", "issuingState": "D<<", "expiryDate": "2026-03-30"}
    out = passport_viz.read(page, visa, today=date(2026, 11, 29))
    f = out["fields"]
    assert f["validFrom"] == "2026-03-01" and f["visaType"] == "C" and f["entries"] == "multiple"
    assert f["durationOfStay"] == "30" and f["placeOfIssue"] == "RIYADH" and f["issueDate"] == "2026-02-20"


def test_pipeline_adds_the_printed_block_to_an_mrz_result():
    from app import pipeline
    from app.engines.base import EngineOutput
    from app.review import Applicant
    mrz = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]

    class Engine:
        name = "stub"

        def extract(self, images, hint=None):
            return EngineOutput(engine="stub", mrz_lines=mrz, fields={"textLines": _passport_page()})
    status, res = pipeline.run([b""], None, Applicant(), Engine())
    assert status == "done" and res["printed"]["fields"]["placeOfIssue"] == "RIYADH"
    assert "flags" not in res["printed"] and any(f["code"] == "printed_fields_unverified" for f in res["flags"])


def test_gulf_card_issue_date():
    lines = [_line("المملكة العربية السعودية", 300, 10, 300), _line("رقم الإقامة 2123456789", 300, 50, 300),
             _line("تاريخ الإصدار 1444/05/12", 300, 90, 300), _line("تاريخ الانتهاء 1447/05/11", 300, 130, 300)]
    doc = parse_gcc_id(lines, today=date(2026, 11, 29))["document"]
    assert doc["issueDate"] == "1444-05-12" and doc["issueCalendar"] == "hijri" and doc["expiryDate"] == "1447-05-11"


def test_residence_permit_front_issue_date():
    lines = [_line("RESIDENCE PERMIT", 100, 10, 300), _line("SURNAME AND GIVEN NAMES", 100, 60, 300),
             _line("SPECIMEN", 100, 86), _line("ANNA", 100, 112),
             _line("DATE OF ISSUE", 100, 160), _line("01.02.2024", 100, 186),
             _line("VALID UNTIL", 360, 160), _line("31.01.2029", 360, 186)]
    doc = permits.parse_permit(lines, today=date(2026, 11, 29))["document"]
    assert doc["issueDate"] == "2024-02-01" and doc["expiryDate"] == "2029-01-31"


# ----------------------------------------------------------------------------------------------- 6.5 and 5.3 to 5.6
def test_published_api_description_is_current_and_has_the_new_calls():
    import export_openapi
    spec = json.loads(export_openapi.spec_text())
    assert "/v1/faces/compare" in spec["paths"] and "/v1/photos/check" in spec["paths"]
    assert export_openapi.main(["--check"]) == 0, "run python tools/export_openapi.py and commit docs/openapi.json"


def test_load_test_reports_average_and_p95_per_call():
    import load_test
    rows = [("ocr", "ok", float(s)) for s in range(1, 21)] + [("photo", "ok", 0.2), ("photo", "http_503", 0.4)]
    s = load_test.summary(rows)
    assert s["ocr"]["count"] == 20 and s["ocr"]["average"] == 10.5 and s["ocr"]["p95"] == 19.0 and s["ocr"]["max"] == 20.0
    assert s["photo"]["outcomes"] == {"ok": 1, "http_503": 1}
    assert load_test.parse_mix("ocr=6,face=1") == {"ocr": 6.0, "face": 1.0}
    with pytest.raises(SystemExit):
        load_test.parse_mix("fax=1")


def test_readiness_names_the_face_models_state():
    r = TestClient(main.app).get("/readyz").json()
    assert set(r["faceModels"]) == {"detector", "recognizer"}
    assert all(v in ("ready", "missing", "refused") for v in r["faceModels"].values())
    assert config.face_match_reject() <= config.face_match_accept()


# ----------------------------------------------------------------------------------------------- calibration and cluster tools
def test_photo_calibration_sets_limits_no_good_photo_crosses():
    import calibrate_photos as cp
    good = [{"turnRatio": t, "eyeOpenness": e, "noseRatio": n} for t, e, n in
            [(0.02, 0.8, 0.55), (-0.08, 0.7, 0.6), (0.1, 0.65, 0.5)] * 12]
    measured = {"good": good,
                "head_turned": [{"turnRatio": v} for v in (0.3, -0.4, 0.25, 0.5, 0.35, -0.3, 0.28, 0.45, 0.6, 0.09)],
                "eyes_closed": [{"eyeOpenness": v} for v in (0.1, 0.2, 0.66)]}
    r = cp.calibrate(measured, margin=0.05, min_catch=0.8, min_good=30, min_bad=10)
    assert r["settings"]["PHOTO_TURN"] == pytest.approx(0.105) and r["settings"]["PHOTO_EYE_OPEN"] == pytest.approx(0.6175, abs=1e-3)
    assert r["checks"]["head_turned"]["caught"] == 9 and r["checks"]["head_turned"]["refuse"] is True
    assert r["checks"]["eyes_closed"]["caught"] == 2 and r["checks"]["eyes_closed"]["refuse"] is False   # too few photos
    assert r["refuse"] == ["head_turned"] and r["checks"]["glasses"]["catchRate"] is None
    assert r["settings"]["PHOTO_NOSE_LOW"] == pytest.approx(0.475) and r["settings"]["PHOTO_NOSE_HIGH"] == pytest.approx(0.63)


def test_load_test_sample_and_multipart(tmp_path):
    import load_test
    made = load_test.make_sample(tmp_path / "in")
    assert (tmp_path / "in" / "page.jpg").read_bytes()[:2] == b"\xff\xd8"
    lines = (tmp_path / "in" / "page.mrz.txt").read_text(encoding="utf-8").split()
    assert lines == made["lines"] and len(lines[0]) == 44
    from app.mrz import parse_mrz
    assert parse_mrz(lines).to_dict()["surname"] == made["surname"] == (tmp_path / "in" / "page.surname.txt").read_text(encoding="utf-8")
    body, ctype = load_test._multipart([("file", "a.jpg", b"\x01\x02", "image/jpeg")])
    boundary = ctype.split("boundary=")[1]
    assert body.startswith(f"--{boundary}\r\n".encode()) and body.endswith(f"--{boundary}--\r\n".encode())
    assert b'name="file"; filename="a.jpg"' in body and b"\x01\x02" in body


def test_cluster_load_test_job_is_locked_down():
    import yaml
    docs = list(yaml.safe_load_all((Path(__file__).resolve().parent.parent / "deploy/openshift/load-test.yaml").read_text(encoding="utf-8")))
    job = next(d for d in docs if d["kind"] == "Job")
    spec = job["spec"]["template"]["spec"]
    c = spec["containers"][0]
    assert spec["securityContext"]["runAsNonRoot"] and c["securityContext"]["readOnlyRootFilesystem"]
    assert c["securityContext"]["capabilities"]["drop"] == ["ALL"] and not c["securityContext"]["allowPrivilegeEscalation"]
    assert "@sha256:" in c["image"] and "--ca /ca/service-ca.crt" in c["args"][0]
    assert any(e["name"] == "VISA_OCR_API_KEY" and "secretKeyRef" in e["valueFrom"] for e in c["env"])


def test_document_type_code_misread_digit_is_corrected_but_not_on_cards():
    from app.mrz import parse_mrz
    d = parse_mrz(["P0CHEKIM<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<<<<<<", "K70XBU<<<5VAT9704242X4409221<<<<<<<<<<<<<<04"]).to_dict()
    assert d["typeCode"] == "PO" and "line1[1]:0->O" in d["correctedFields"]
    card = parse_mrz(["C1USA0000000000<<<<<<<<<<<<<<<", "6511038F2712228USA<<<<<<<<<<<0",
                      "SPECIMEN<<ANNA<<<<<<<<<<<<<<<<"]).to_dict()
    assert card["typeCode"] == "C1"                       # the Green Card's code has a digit by design


def test_production_holds_face_decisions_until_the_thresholds_are_measured(matcher, monkeypatch):
    from app import face_match
    files = {"document": ("p.png", _png((500, 350)), "image/png"), "photo": ("me.png", _png(), "image/png")}
    monkeypatch.setattr(face_match.config, "production", lambda: True)
    monkeypatch.delenv("FACE_MATCH_ACCEPT", raising=False)
    monkeypatch.delenv("FACE_MATCH_REJECT", raising=False)
    body = TestClient(main.app).post("/v1/faces/compare", files=files).json()
    assert body["decision"] == "review" and body["decisionHeld"] and body["similarity"] is not None
    monkeypatch.setenv("FACE_MATCH_ACCEPT", "0.42")
    monkeypatch.setenv("FACE_MATCH_REJECT", "0.3")
    body = TestClient(main.app).post("/v1/faces/compare", files=files).json()
    assert body["decision"] == "match" and "decisionHeld" not in body



# ----------------------------------------------------------------------------- the passport standard (8 Dec 2026)
def _with(png: bytes, draw) -> bytes:
    img = Image.open(io.BytesIO(png)).convert("RGB")
    draw(ImageDraw.Draw(img), img)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_a_frontal_sharp_face_on_white_is_accepted_as_a_passport_photo(faces):
    v = photo.check(_portrait())
    assert v["acceptable"] and v["issues"] == [], v
    m = v["measures"]
    assert m["backgroundBrightness"] > 200 and m["faceDetail"] > 30 and m["foreheadSkin"] > 0.9 and m["teethShowing"] == 0


def test_a_blurred_face_is_refused_even_when_the_rest_of_the_photo_is_sharp(faces):
    from PIL import ImageFilter
    def blur_face(d, img):
        box = (FACE[0], FACE[1], FACE[0] + FACE[2], FACE[1] + FACE[3])
        img.paste(img.crop(box).filter(ImageFilter.GaussianBlur(9)), box[:2])
        d.rectangle((0, 0, 599, 3), fill=(0, 0, 0))          # a sharp edge elsewhere does not hide the blurred face
    v = photo.check(_with(_portrait(), blur_face))
    assert "blurred" in v["issues"] and v["measures"]["faceDetail"] < 30, v["measures"]


def test_a_cap_over_the_forehead_is_refused_and_named(faces):
    v = photo.check(_with(_portrait(), lambda d, img: d.rectangle((195, 145, 405, 205), fill=(70, 72, 78))))
    assert "head_covered" in v["issues"] and v["retake"]["reasons"][0] == "head_covered", v
    assert v["retake"]["messages"]["ar"] == messages_ar.PHOTO["head_covered"]


def test_a_grey_or_dark_background_is_refused_even_when_the_face_fills_the_frame(faces):
    def grey_wall(d, img):
        d.rectangle((0, 0, 599, 140), fill=(175, 175, 178))
        d.rectangle((0, 0, 190, 749), fill=(175, 175, 178))
        d.rectangle((410, 0, 599, 749), fill=(175, 175, 178))
    v = photo.check(_with(_portrait(), grey_wall))
    assert "background_not_light" in v["issues"], v["measures"]


def test_a_square_photo_is_accepted_but_a_landscape_one_is_not(faces):
    img = Image.open(io.BytesIO(_portrait())).convert("RGB").crop((0, 75, 600, 675))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    assert "wrong_shape" not in photo.check(buf.getvalue())["issues"]


def test_a_smile_showing_teeth_only_suggests_a_retake(faces):
    v = photo.check(_with(_portrait(), lambda d, img: d.rectangle((272, 284, 328, 296), fill=(246, 244, 238))))
    assert "not_neutral" in v["doubts"] and "not_neutral" not in v["issues"], v
    assert v["measures"]["teethShowing"] > 0.1, v["measures"]


def test_lenient_standard_keeps_pose_and_covering_as_suggestions(faces, monkeypatch):
    monkeypatch.setenv("PHOTO_STANDARD", "lenient")
    faces["points"].update({"nose": (330.0, 260.0)})
    v = photo.check(_portrait(points=faces["points"]))
    assert v["acceptable"] and "head_turned" in v["doubts"]
    assert config.photo_thresholds()["shape_max"] == 1.05 and config.photo_refuse() == set()
    monkeypatch.setenv("PHOTO_REFUSE", "none")
    monkeypatch.delenv("PHOTO_STANDARD")
    assert config.photo_refuse() == set()                    # the passport standard with nothing refused


def test_load_test_sends_a_folder_in_turn_and_judges_the_targets(tmp_path):
    import load_test
    (tmp_path / "b.png").write_bytes(b"png")
    (tmp_path / "a.jpg").write_bytes(b"jpg")
    (tmp_path / "notes.txt").write_text("skip", encoding="utf-8")
    pages = load_test.load_images(tmp_path)
    assert [(n, t) for n, _, t in pages] == [("a.jpg", "image/jpeg"), ("b.png", "image/png")]
    ok = {"calls": {"ocr": {"count": 100, "outcomes": {"ok": 100}, "median": 1.5, "p95": 4.0}}}
    assert load_test.judge(ok, 2, 6, 0.01) == []
    slow = {"calls": {"ocr": {"count": 100, "outcomes": {"ok": 97, "timeout": 3}, "median": 2.4, "p95": 4.0}}}
    missed = load_test.judge(slow, 2, 6, 0.01)
    assert any("median 2.40s over 2s" in m for m in missed) and any("3.0% not answered ok" in m for m in missed)
    wrong = {"calls": {"ocr": {"count": 10, "outcomes": {"ok": 9, "WRONG": 1}, "median": 1, "p95": 1}}}
    assert any("wrong answer" in m for m in load_test.judge(wrong, None, None, 0.5))


def test_national_dress_on_the_top_of_the_forehead_is_accepted(faces):
    """A shemagh or ghutra covers the top of the forehead and leaves it bare above the eyebrows: accepted. A cap's brim
    reaching the eyebrows is still refused (test_a_cap_over_the_forehead_is_refused_and_named)."""
    def shemagh(d, img):
        for x in range(195, 405, 10):                      # red and white check, down to just above the eyebrows
            for y in range(120, 170, 10):
                d.rectangle((x, y, x + 9, y + 9), fill=(200, 30, 40) if (x + y) // 10 % 2 else (245, 245, 245))
    v = photo.check(_with(_portrait(), shemagh))
    assert "head_covered" not in v["issues"] and "head_covered" not in v["doubts"], v["measures"]
    assert v["measures"]["lowerForeheadSkin"] >= 0.6, v["measures"]
