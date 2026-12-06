"""Passports of Arab states print the holder's details in Arabic as well: the Arabic values are returned beside the Latin
ones, and the issuing state and nationality are named in Arabic from the MRZ code. All values here are fictional."""
from datetime import date

from app import countries, passport_viz
from app.mrz import parse_mrz


def _line(text, x, y, w=220, h=22, score=0.9):
    return {"text": text, "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], "score": score}


JOR_DOC = {"kind": "passport", "format": "TD3", "issuingState": "JOR", "birthDate": "1990-03-15", "expiryDate": "2031-06-14"}


def _jordan_like_page():
    # Layout of a Jordanian data page: labels in English and Arabic, values in English on the left, Arabic on the right.
    return [_line("THE HASHEMITE KINGDOM OF JORDAN", 150, 10, 300), _line("المملكة الأردنية الهاشمية", 470, 10, 200),
            _line("Name/الاسم", 200, 80, 120), _line("SAMPLE NORA TEST", 200, 104, 260),
            _line("نورة سامي تست", 470, 104, 180),
            _line("Date of Birth/تاريخ الولادة", 200, 140, 200), _line("15 MAR 1990", 200, 164, 140),
            _line("Place of Birth/مكان الولادة", 470, 140, 200), _line("AMMAN عمان", 470, 164, 160),
            _line("Mother's Name/اسم الأم", 470, 200, 200), _line("HUDA هدى", 470, 224, 140),
            _line("Date of Issue/تاريخ الإصدار", 200, 260, 200), _line("15 JUN 2021", 200, 284, 140),
            _line("Authority/سلطة الإصدار", 470, 260, 200), _line("AMMAN عمان", 470, 284, 160),
            _line("Date of Expiry/تاريخ الانتهاء", 200, 320, 200), _line("14 JUN 2031", 200, 344, 140),
            _line("Address/العنوان", 470, 320, 200), _line("ZARQA الزرقاء", 470, 344, 160)]


def test_bilingual_values_are_split_into_latin_and_arabic_fields():
    out = passport_viz.read(_jordan_like_page(), JOR_DOC, today=date(2026, 12, 6))
    f = out["fields"]
    assert f["placeOfBirth"] == "AMMAN" and f["placeOfBirthArabic"] == "عمان"
    assert f["motherName"] == "HUDA" and f["motherNameArabic"] == "هدى"
    assert f["authority"] == "AMMAN" and f["authorityArabic"] == "عمان"
    assert f["address"] == "ZARQA" and f["addressArabic"] == "الزرقاء"
    assert f["nameArabic"] == "نورة سامي تست" and f["issueDate"] == "2021-06-15"
    assert out["reviewRequired"] is True and out["status"] == "read"
    assert {x["code"] for x in out["flags"]} == {"printed_fields_unverified"}       # never decides acceptance


def test_a_label_is_never_taken_as_a_value():
    page = [_line("Place of Birth/مكان الولادة", 470, 140, 200), _line("Mother's Name/اسم الأم", 470, 170, 200)]
    out = passport_viz.read(page, JOR_DOC, today=date(2026, 12, 6))
    assert "placeOfBirthArabic" not in out["fields"] and "placeOfBirth" not in out["fields"]


def test_country_names_in_arabic_from_the_mrz():
    r = parse_mrz(["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<9JOR9003150F3106143<<<<<<<<<<<<<<06"])
    d = r.to_dict()
    assert d["issuingStateNameAr"] == "الأردن" and d["nationalityNameAr"] == "الأردن"
    assert countries.is_arab_state("JOR") and countries.is_arab_state("SAU") and not countries.is_arab_state("UTO")
    assert countries.arabic_country_name("UTO") == "" and len(countries.ARAB_STATES) == 22


def test_an_arab_state_passport_is_read_again_in_arabic(monkeypatch):
    """The readers gave English text only: the page is read once more (Arabic and English) and the Arabic values appear."""
    from app import pipeline
    from app.engines import tesseract_text
    from app.engines.base import EngineOutput
    from app.review import Applicant
    mrz = ["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<9JOR9003150F3106143<<<<<<<<<<<<<<06"]
    english_only = [l for l in _jordan_like_page() if not any("؀" <= c <= "ۿ" for c in l["text"])]
    calls = []

    def read_text_lines(images, langs=None, budget_seconds=None):
        calls.append(budget_seconds)
        return _jordan_like_page()
    monkeypatch.setattr(tesseract_text, "read_text_lines", read_text_lines)

    class Engine:
        name = "stub"

        def extract(self, images, hint=None):
            return EngineOutput(engine="stub", mrz_lines=mrz, fields={"textLines": english_only})
    status, res = pipeline.run([b""], None, Applicant(), Engine())
    assert status == "done" and len(calls) == 1
    assert res["printed"]["fields"]["placeOfBirthArabic"] == "عمان" and res["document"]["nationalityNameAr"] == "الأردن"

    calls.clear()
    monkeypatch.setenv("ARABIC_PRINTED_FIELDS", "0")
    pipeline.run([b""], None, Applicant(), Engine())
    assert calls == []                                        # switched off: no second reading


def test_other_passports_are_not_read_again(monkeypatch):
    from app import pipeline
    from app.engines import tesseract_text
    from app.engines.base import EngineOutput
    from app.review import Applicant
    calls = []
    monkeypatch.setattr(tesseract_text, "read_text_lines", lambda *a, **k: calls.append(1) or [])
    mrz = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]

    class Engine:
        name = "stub"

        def extract(self, images, hint=None):
            return EngineOutput(engine="stub", mrz_lines=mrz, fields={"textLines": [_line("Surname", 10, 10)]})
    pipeline.run([b""], None, Applicant(), Engine())
    assert calls == []


def test_printed_name_in_another_order_is_not_a_mismatch():
    from app.validation import visual_name_status
    line = lambda t: [{"text": t}]                                      # noqa: E731
    assert visual_name_status("SAMPLE", "NORA TEST", line("NORA TEST SAMPLE"))[0] == "match"
    assert visual_name_status("SAMPLE", "NORA TEST", line("NORA TEST SAMPL"))[0] != "match"      # letters lost: never a match
    assert visual_name_status("SAMPLE", "NORA TEST", line("SAMPLE NORA TSET"))[0] == "mismatch"  # a real misread stays
    assert visual_name_status("SAMPLE", "NORA TEST", line("NORA TEST SAMPLEX"))[0] != "match"
