"""The Arabic checks (app/arabic_fix.py): known values put right, the name compared with the MRZ, the second reader's
reading kept only when the lists or the MRZ support it. All names and values here are fictional."""
from datetime import date

from app import arabic_fix, passport_viz, pipeline


def test_a_misread_place_is_put_right_and_a_real_one_is_kept():
    assert arabic_fix.fix_value("placeOfBirthArabic", "الحيزة") == ("الجيزة", "dictionary")     # ج read as ح
    assert arabic_fix.fix_value("placeOfBirthArabic", "الفاهرة") == ("القاهرة", "dictionary")   # ق read as ف
    assert arabic_fix.fix_value("placeOfBirthArabic", "الجيزه") == ("الجيزه", "known")         # as printed: left alone
    assert arabic_fix.fix_value("placeOfBirthArabic", "قرية بعيدة جدا") == ("قرية بعيدة جدا", "")  # unknown: left alone


def test_professions_and_military_status():
    assert arabic_fix.fix_value("professionArabic", "مهندص") == ("مهندس", "dictionary")
    assert arabic_fix.fix_value("militaryStatusArabic", "عير مطلوب") == ("غير مطلوب", "dictionary")
    assert arabic_fix.fix_value("professionArabic", "مساعد تجربة بالخارج")[0] == "مساعد تجربة بالخارج"


def test_two_equally_near_values_are_left_to_the_person():
    # "مدرسه" is one dot-slip from both مدرسة and the plain form of another value: no guess
    value, how = arabic_fix.fix_value("professionArabic", "مدرسه")
    assert how in ("known", "") and value == "مدرسه"


def test_sounds_of_arabic_and_latin_spellings_agree():
    for ar, latin in [("محمد", "MOHAMED"), ("عبدالرحمن", "ABDELRAHMAN"), ("السيد", "ELSAYED"), ("جمال", "GAMAL"),
                      ("شريف", "SHERIF"), ("خالد", "KHALED"), ("فاطمة", "FATMA")]:
        assert arabic_fix.arabic_sound(ar) == arabic_fix.latin_sound(latin), (ar, latin)


def test_the_name_is_put_right_from_the_mrz_only_where_the_usual_spelling_is_close():
    c = arabic_fix.check_name("محمب احمد السبد", "ELSAYED", "MOHAMED AHMED")
    assert c == {"name": "محمد احمد السيد", "matched": 3, "of": 3, "corrected": True}
    # a correct name with a Latin spelling shared by two Arabic names (TAMER: تامر, ثامر) is never changed
    c = arabic_fix.check_name("سامي تامر كمال نور", "NOUR", "SAMI TAMER KAMAL")
    assert c["name"] == "سامي تامر كمال نور" and not c["corrected"] and c["matched"] == 4
    # two Arabic words for one MRZ word
    assert arabic_fix.check_name("عبد الله خالد", "KHALED", "ABDALLAH")["matched"] == 2
    # a stamp shares nothing with the MRZ name
    assert arabic_fix.check_name("جمهوالقم مص لقب", "NOUR", "SAMI TAMER KAMAL")["matched"] == 0


EGY_DOC = {"kind": "passport", "format": "TD3", "issuingState": "EGY", "nationality": "EGY", "surname": "NOUR",
           "givenNames": "SAMI TAMER KAMAL", "birthDate": "1992-02-08", "expiryDate": "2032-07-13"}


def _line(text, x, y, w=220, h=22, score=0.9):
    return {"text": text, "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], "score": score, "image": 0}


def test_page_fields_are_put_right_and_named_in_corrected():
    lines = [_line("Full Name", 340, 740, 90), _line("SAMI TAMER KAMAL NOUR", 340, 765, 400),
             _line("سامي تامر كمال نوز", 600, 700, 230),
             _line("مكان الميلاد", 640, 820, 110), _line("الحيزة", 640, 845, 80),
             _line("الوظيفة/المهنة: مهندص", 520, 1015, 380)]
    out = passport_viz.read(lines, EGY_DOC, today=date(2026, 12, 7))
    f = out["fields"]
    assert f["placeOfBirthArabic"] == "الجيزة" and f["professionArabic"] == "مهندس"
    assert out["corrected"]["placeOfBirthArabic"] == "dictionary" and out["corrected"]["professionArabic"] == "dictionary"
    assert f["nameArabic"].startswith("سامي تامر كمال")
    assert "_sources" in out and set(out["_sources"]) >= {"placeOfBirthArabic", "nameArabic"}


def test_the_name_line_that_matches_the_mrz_is_taken_wherever_it_is():
    lines = [_line("SAMI TAMER KAMAL NOUR", 340, 765, 400), _line("جمهورية مصر العربية", 600, 60, 230),
             _line("سامي تامر كمال نور", 600, 1200, 230)]          # far below the Latin name, but it is the name
    f = passport_viz.read(lines, EGY_DOC, today=date(2026, 12, 7))["fields"]
    assert f["nameArabic"] == "سامي تامر كمال نور"


def test_a_name_unlike_the_mrz_is_flagged():
    lines = [_line("SAMI TAMER KAMAL NOUR", 340, 765, 400), _line("هالة منير سعد", 600, 740, 230)]
    out = passport_viz.read(lines, EGY_DOC, today=date(2026, 12, 7))
    if "nameArabic" in out["fields"]:
        assert "arabic_name_differs_from_mrz" in {x["code"] for x in out["flags"]}


class _NoEnlarged:
    def read_region(self, *a, **k):
        return []


def test_the_second_reader_is_kept_only_when_it_is_better_supported(monkeypatch):
    import app.engines.tesseract_text as tt
    monkeypatch.setattr(pipeline, "get_engine_by_name", lambda name: _NoEnlarged())
    printed = {"fields": {"placeOfBirthArabic": "قرية ملخبطة", "professionArabic": "مهندس"}, "flags": []}
    sources = {"placeOfBirthArabic": _line("x", 640, 845), "professionArabic": _line("y", 520, 1015)}
    asked = []

    def fake(image, boxes, budget):
        asked.append(len(boxes))
        return ["مكان الميلاد: الجيزة"]
    monkeypatch.setattr(tt, "read_arabic_lines", fake)
    pipeline._read_arabic_again([b"page"], printed, sources, {}, EGY_DOC)
    assert asked == [1]                                                   # the known profession is not read again
    assert printed["fields"]["placeOfBirthArabic"] == "الجيزة"            # the label words are dropped
    assert printed["corrected"]["placeOfBirthArabic"].startswith("secondReader")

    printed = {"fields": {"placeOfBirthArabic": "قرية ملخبطة"}, "flags": []}
    monkeypatch.setattr(tt, "read_arabic_lines", lambda image, boxes, budget: ["كلام اخر"])
    pipeline._read_arabic_again([b"page"], printed, {"placeOfBirthArabic": _line("x", 640, 845)}, {}, EGY_DOC)
    assert printed["fields"]["placeOfBirthArabic"] == "قرية ملخبطة" and "corrected" not in printed


def test_the_second_reader_failing_leaves_the_values(monkeypatch):
    import app.engines.tesseract_text as tt
    monkeypatch.setattr(pipeline, "get_engine_by_name", lambda name: _NoEnlarged())

    def broken(*a, **k):
        raise RuntimeError("no tesseract")
    monkeypatch.setattr(tt, "read_arabic_lines", broken)
    printed = {"fields": {"placeOfBirthArabic": "قرية ملخبطة"}, "flags": []}
    pipeline._read_arabic_again([b"page"], printed, {"placeOfBirthArabic": _line("x", 640, 845)}, {}, EGY_DOC)
    assert printed["fields"]["placeOfBirthArabic"] == "قرية ملخبطة"


def test_training_lines_use_only_lines_that_hold_the_value_alone():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("atl", Path(__file__).resolve().parent.parent / "tools" / "arabic_training_lines.py")
    atl = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(atl)
    assert atl.value_only("الجيزة") and atl.value_only("سامي تامر كمال نور")
    assert not atl.value_only("مكان الميلاد: الجيزة")          # the label is in the crop: its text would not match
    assert not atl.value_only("08/02/1992 GIZA الجيزة") and not atl.value_only("")


def test_confirmed_line_folders_count_as_new_lines(tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "training"))
    import auto_train
    (tmp_path / "rec_gt.txt").write_text("crop_img/a_crop_0.png\tالجيزة\ncrop_img/a_crop_1.png\tمهندس\n", encoding="utf-8")
    assert auto_train.count_confirmed_lines(tmp_path) == 2
    assert auto_train.count_confirmed_lines(tmp_path / "none") == 0


def test_the_arabic_name_on_the_form_against_the_page():
    assert arabic_fix.compare_names("سامي تامر كمال نور", "نور سامي تامر كمال") == "same"         # any order
    assert arabic_fix.compare_names("عبد الله خالد", "عبدالله خالد") == "same"
    assert arabic_fix.compare_names("سامي ثامر كمال نوز", "سامي تامر كمال نور") == "close"        # dots misread
    assert arabic_fix.compare_names("هالة منير سعد", "سامي تامر كمال") == "different"
    assert arabic_fix.compare_names("سامي تامر", "سامي تامر كمال نور") == "different"


def _applicant(name):
    from app.review import Applicant
    return Applicant(name_arabic=name)


def test_the_form_confirms_corrects_or_flags_the_printed_name():
    block = {"fields": {"nameArabic": "سامي تامر كمال نور"}, "flags": []}
    pipeline._check_arabic_name(block, block["fields"], "nameArabic", _applicant("سامي تامر كمال نور"), EGY_DOC)
    assert block["confirmedBy"] == {"nameArabic": "applicantForm"} and not block["flags"]

    block = {"fields": {"nameArabic": "سامي تامر كمال نوز"}, "flags": []}
    pipeline._check_arabic_name(block, block["fields"], "nameArabic", _applicant("سامي تامر كمال نور"), EGY_DOC)
    assert block["fields"]["nameArabic"] == "سامي تامر كمال نور" and block["corrected"]["nameArabic"] == "applicantForm"

    # the page's name matches the MRZ and the form does not: the form is in doubt, an error
    block = {"fields": {"nameArabic": "سامي تامر كمال نور"}, "flags": []}
    pipeline._check_arabic_name(block, block["fields"], "nameArabic", _applicant("هالة منير سعد"), EGY_DOC)
    assert [(f["code"], f["severity"]) for f in block["flags"]] == [("applicant_arabic_name_mismatch", "error")]
    assert block["fields"]["nameArabic"] == "سامي تامر كمال نور"

    # no name typed, or none read: nothing is said
    block = {"fields": {}, "flags": []}
    pipeline._check_arabic_name(block, block["fields"], "nameArabic", _applicant("سامي"), EGY_DOC)
    assert block == {"fields": {}, "flags": []}


def test_the_upload_takes_the_arabic_name(monkeypatch):
    from app import main
    import inspect
    for fn in (main.extract, main.extract_passport, main.extract_card):
        assert "expected_name_arabic" in inspect.signature(fn).parameters
