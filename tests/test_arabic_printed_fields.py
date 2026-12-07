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


EGY_DOC = {"kind": "passport", "format": "TD3", "issuingState": "EGY", "nationality": "EGY", "surname": "NOUR",
           "givenNames": "SAMI TAMER KAMAL", "birthDate": "1992-02-08", "expiryDate": "2032-07-13"}


def _egypt_like_page():
    # An Egyptian data page as a reader returns it, with the mistakes seen on a real one: the state's name on a stamp read
    # badly, a label misread ("العيلاد"), a label of the issuing office split, date and place joined on one line, and the
    # military status line under the profession. All values are fictional.
    return [_line("Type / النوع Country Code / رمز البلد Passport No / رقم الجواز", 340, 670, 560),
            _line("الإسم", 850, 700, 50), _line("سامي تامر كمال نور", 600, 700, 230),
            _line("Full Name", 340, 740, 90), _line("SAMI TAMER KAMAL NOUR", 340, 765, 400),
            _line("Date Of Birth Place Of Birth", 340, 820, 280), _line("مكان العيلاد", 640, 820, 110),
            _line("تاريخ الميلاد", 790, 820, 100),
            _line("08/02/1992 GIZA", 340, 845, 200), _line("الجيزة", 640, 845, 80), _line("١٩٩٢/٠٢/٠٨", 790, 845, 110),
            _line("مكان الميلاد", 640, 820, 110),
            _line("Date of Issue Date of Expiry", 340, 900, 280), _line("14/07/2025 13/07/2032", 340, 922, 280),
            _line("Issuing Office", 340, 945, 120), _line("جهة إصدار الجواز", 760, 945, 140), _line("72", 340, 970, 30),
            _line("الرقم القومي: ٢٩٢٠٢٠٨٢١٠١٦٩٢", 600, 995, 300),
            _line("الوظيفة/المهنة: مساعد تجربة بالخارج", 520, 1015, 380),
            _line("Profession:ASSISTANT TEST ABROAD", 340, 1040, 420),
            _line("الموقف التجنيدى: غير مطلوب", 600, 1060, 300),
            _line("العنوان: ٤ ش التجربة - الهرم", 560, 1080, 340),
            _line("جمهوالقم مص لقبً", 60, 980, 200)]


def test_egyptian_layout_picks_the_right_arabic_values():
    out = passport_viz.read(_egypt_like_page(), EGY_DOC, today=date(2026, 12, 6))
    f = out["fields"]
    assert f["nameArabic"] == "سامي تامر كمال نور"                       # beside the Latin name, not the stamp
    assert f["placeOfBirth"] == "GIZA"                                    # the date joined to it is left out
    assert f["professionArabic"] == "مساعد تجربة بالخارج" and f["profession"] == "ASSISTANT TEST ABROAD"
    assert f["militaryStatusArabic"] == "غير مطلوب"                       # its own field, not the profession
    assert f["nationalNumber"] == "29202082101692"
    assert f["addressArabic"] == "ش التجربة الهرم"
    assert "placeOfIssueArabic" not in f and f.get("authorityArabic") is None   # the office label is never a value
    assert f["placeOfBirthArabic"] == "الجيزة"
    assert f["issueDate"] == "2025-07-14" and f["printedExpiryDate"] == "2032-07-13"   # two dates on one row, in label order


def _egypt_page_read_badly():
    # The same layout when the reader missed the Arabic name line and the profession value, and misread two labels
    # ("العبلاد" for "الميلاد", "لعدوان" for "العنوان"). Only the stamp with its vowel marks is left as a name-like line.
    return [_line("Full Name", 340, 740, 90), _line("SAMI TAMER KAMAL NOUR", 340, 765, 400),
            _line("Date Of Birth Place Of Birth", 340, 820, 280), _line("مكان", 640, 820, 50),
            _line("العبلاد", 640, 845, 80), _line("08/02/1992 GIZA", 340, 870, 200),
            _line("الوظيفة/المهنة:", 700, 1015, 200),
            _line("لعدوان ش التجربة عثمان محرم هرم", 520, 1040, 380),
            _line("حَمهَوالمَم مصِ لعَبُ", 60, 200, 200)]


def test_a_badly_read_page_leaves_arabic_fields_empty_rather_than_wrong():
    f = passport_viz.read(_egypt_page_read_badly(), EGY_DOC, today=date(2026, 12, 6))["fields"]
    assert "nameArabic" not in f                         # the stamp is never the name
    assert f.get("placeOfBirthArabic") != "العبلاد"     # a misread label is not a place
    assert "التجربة" not in (f.get("professionArabic") or "")   # the address line is not the profession


def test_misread_labels_are_told_apart_from_real_places_and_names():
    for word in ("العبلاد", "لعدوان", "الاصدر"):
        assert passport_viz._is_label_word(word), word
    for word in ("القاهرة", "الغربية", "الشرقية", "المدينة", "الشارقة", "الهاشمي", "الجيزة", "المحامية", "العتيبي"):
        assert not passport_viz._is_label_word(word), word
    assert not passport_viz._is_arabic_name("حَمهَوالمَم مصِ لعَبُ") and passport_viz._is_arabic_name("سامي تامر نور")
