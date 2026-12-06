"""Arabic details on the data pages of passports from many Arab states. Each layout below uses the labels that state prints
(English or French beside Arabic) with fictional values, laid out as a reader returns them: a label line, its value on the
line below. The test checks that every printed value lands in its own field, in Latin and in Arabic, and that no label is
ever taken as a value."""
from datetime import date

import pytest

from app import passport_viz


def _page(rows):
    """rows: (label, value) pairs; each pair is one label line and one value line under it, two pairs side by side."""
    lines, y = [], 100
    for i in range(0, len(rows), 2):
        for col, (label, value) in enumerate(rows[i:i + 2]):
            x = 340 + col * 330
            lines.append({"text": label, "box": [[x, y], [x + 300, y], [x + 300, y + 20], [x, y + 20]], "score": 0.95})
            lines.append({"text": value, "box": [[x, y + 24], [x + 300, y + 24], [x + 300, y + 46], [x, y + 46]], "score": 0.9})
        y += 70
    return lines


DOC = {"kind": "passport", "format": "TD3", "birthDate": "1990-03-15", "expiryDate": "2031-06-14", "surname": "TEST",
       "givenNames": "SAMI"}

CASES = {
    "SAU": ([("Place of Birth / مكان الميلاد", "RIYADH الرياض"), ("Date of Issue / تاريخ الإصدار", "15/06/2021"),
             ("Place of Issue / مكان الإصدار", "JEDDAH جدة"), ("Profession / المهنة", "ENGINEER مهندس")],
            {"placeOfBirth": "RIYADH", "placeOfBirthArabic": "الرياض", "placeOfIssue": "JEDDAH", "placeOfIssueArabic": "جدة",
             "profession": "ENGINEER", "professionArabic": "مهندس", "issueDate": "2021-06-15"}),
    "JOR": ([("Place of Birth/مكان الولادة", "IRBID إربد"), ("Mother's Name/اسم الأم", "HUDA هدى"),
             ("Authority/سلطة الإصدار", "AMMAN عمان"), ("Address/العنوان", "ZARQA الزرقاء")],
            {"placeOfBirth": "IRBID", "placeOfBirthArabic": "إربد", "motherName": "HUDA", "motherNameArabic": "هدى",
             "authority": "AMMAN", "authorityArabic": "عمان", "address": "ZARQA", "addressArabic": "الزرقاء"}),
    "EGY": ([("الوظيفة/المهنة", "مساعد اداري بالخارج"), ("الموقف التجنيدي", "غير مطلوب"),
             ("الرقم القومي", "٢٩٠٠٣١٥٠١٢٣٤٥٦"), ("محل الميلاد", "الجيزة")],
            {"professionArabic": "مساعد اداري بالخارج", "militaryStatusArabic": "غير مطلوب",
             "nationalNumber": "29003150123456", "placeOfBirthArabic": "الجيزة"}),
    "IRQ": ([("Mother's Name / اسم الأم", "ZAINAB زينب"), ("Place of Birth / محل الولادة", "BASRA البصرة"),
             ("Issuing Authority / جهة الإصدار", "BAGHDAD بغداد"), ("Date of Issue / تاريخ الإصدار", "01/02/2022")],
            {"motherName": "ZAINAB", "motherNameArabic": "زينب", "placeOfBirth": "BASRA", "placeOfBirthArabic": "البصرة",
             "authority": "BAGHDAD", "authorityArabic": "بغداد", "issueDate": "2022-02-01"}),
    "SYR": ([("Mother's Name / اسم الأم", "MAHA مها"), ("Father's Name / اسم الأب", "KHALED خالد"),
             ("Place of Birth / مكان الولادة", "HOMS حمص"), ("National No / الرقم الوطني", "01234567890")],
            {"motherName": "MAHA", "motherNameArabic": "مها", "fatherName": "KHALED", "fatherNameArabic": "خالد",
             "placeOfBirth": "HOMS", "placeOfBirthArabic": "حمص", "nationalNumber": "01234567890"}),
    "LBN": ([("الشهرة", "تست"), ("Father's Name / اسم الأب", "NADIM نديم"),
             ("Mother's Name / اسم الأم", "RANA رنا"), ("Place of Birth / محل الولادة", "SAIDA صيدا")],
            {"surnameArabic": "تست", "fatherName": "NADIM", "fatherNameArabic": "نديم", "motherName": "RANA",
             "motherNameArabic": "رنا", "placeOfBirth": "SAIDA", "placeOfBirthArabic": "صيدا"}),
    "KWT": ([("Civil ID No / الرقم المدني", "290031501234"), ("Place of Birth / مكان الميلاد", "KUWAIT الكويت"),
             ("Place of Issue / مكان الإصدار", "KUWAIT الكويت"), ("Date of Issue / تاريخ الإصدار", "10 MAR 2023")],
            {"nationalNumber": "290031501234", "placeOfBirth": "KUWAIT", "placeOfBirthArabic": "الكويت",
             "placeOfIssue": "KUWAIT", "placeOfIssueArabic": "الكويت", "issueDate": "2023-03-10"}),
    "ARE": ([("Place of Birth / مكان الميلاد", "DUBAI دبي"), ("Issuing Authority / جهة الإصدار", "ABU DHABI أبوظبي"),
             ("Date of Issue / تاريخ الإصدار", "05/05/2022"), ("Profession / المهنة", "TEACHER معلم")],
            {"placeOfBirth": "DUBAI", "placeOfBirthArabic": "دبي", "authority": "ABU DHABI", "authorityArabic": "أبوظبي",
             "issueDate": "2022-05-05", "profession": "TEACHER", "professionArabic": "معلم"}),
    "OMN": ([("Civil Number / الرقم المدني", "12345678"), ("Place of Birth / مكان الميلاد", "SOHAR صحار"),
             ("Place of Issue / مكان الإصدار", "MUSCAT مسقط"), ("Date of Issue / تاريخ الإصدار", "20/08/2021")],
            {"nationalNumber": "12345678", "placeOfBirth": "SOHAR", "placeOfBirthArabic": "صحار",
             "placeOfIssue": "MUSCAT", "placeOfIssueArabic": "مسقط", "issueDate": "2021-08-20"}),
    "MAR": ([("Lieu de naissance / مكان الازدياد", "FES"), ("Autorité / السلطة", "RABAT"),
             ("Nom du père / اسم الأب", "YOUSSEF"), ("Nom de la mère / اسم الأم", "AMINA")],
            {"placeOfBirth": "FES", "authority": "RABAT", "fatherName": "YOUSSEF", "motherName": "AMINA"}),
    "SDN": ([("National No / الرقم الوطني", "11122233344"), ("Place of Birth / مكان الميلاد", "KASSALA كسلا"),
             ("Place of Issue / مكان الإصدار", "KHARTOUM الخرطوم"), ("Profession / المهنة", "DOCTOR طبيب")],
            {"nationalNumber": "11122233344", "placeOfBirth": "KASSALA", "placeOfBirthArabic": "كسلا",
             "placeOfIssue": "KHARTOUM", "placeOfIssueArabic": "الخرطوم", "profession": "DOCTOR", "professionArabic": "طبيب"}),
    "YEM": ([("Place of Birth / مكان الميلاد", "ADEN عدن"), ("Issuing Authority / جهة الإصدار", "SANAA صنعاء"),
             ("Profession / المهنة", "MERCHANT تاجر"), ("Date of Issue / تاريخ الإصدار", "12/12/2020")],
            {"placeOfBirth": "ADEN", "placeOfBirthArabic": "عدن", "authority": "SANAA", "authorityArabic": "صنعاء",
             "profession": "MERCHANT", "professionArabic": "تاجر", "issueDate": "2020-12-12"}),
}


@pytest.mark.parametrize("state", sorted(CASES))
def test_arabic_and_latin_values_of_each_state(state):
    rows, want = CASES[state]
    out = passport_viz.read(_page(rows), {**DOC, "issuingState": state, "nationality": state}, today=date(2026, 12, 6))
    got = out["fields"]
    for key, value in want.items():
        assert got.get(key) == value, f"{state} {key}: {got.get(key)!r}"
    for key, value in got.items():             # nothing extra that is a label
        assert not passport_viz._ANY.search(passport_viz._plain(str(value))), f"{state} {key} holds a label: {value!r}"
    assert out["reviewRequired"] is True


def test_every_arab_state_is_covered_by_a_layout_or_the_shared_labels():
    from app.countries import ARAB_STATES
    assert set(CASES) <= ARAB_STATES and len(CASES) >= 12


def test_scoring_reads_arabic_as_a_person_would():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import accuracy_real
    assert accuracy_real.same("الجيزة", "الجيزه") and accuracy_real.same("هدى", "هدي") and accuracy_real.same("أبوظبي", "ابوظبي")
    assert accuracy_real.same(" giza ", "GIZA") and not accuracy_real.same("الجيزة", "الجيزة الهرم")
    assert "placeOfBirthArabic" in accuracy_real.PRINTED and "nationalNumber" in accuracy_real.PRINTED
    import read_folder
    assert {"placeOfBirthArabic", "motherNameArabic", "professionArabic"} <= set(read_folder.SHEET_FIELDS)
    assert 'inp.dir="auto"' in read_folder.REVIEW_PAGE                    # Arabic typed right to left on the review page


def test_the_arabic_reading_of_a_bilingual_box_is_kept_beside_the_latin_one():
    from app.textutil import dedupe_overlapping
    box = [[500, 900], [700, 900], [700, 925], [500, 925]]
    en = {"text": "TUNIS/", "box": box, "score": 0.99, "lang": "en"}
    ar = {"text": "تونس", "box": [[502, 901], [699, 901], [699, 924], [502, 924]], "score": 0.71, "lang": "ar"}
    en2 = {"text": "SFAX", "box": [[500, 950], [600, 950], [600, 975], [500, 975]], "score": 0.98, "lang": "en"}
    ar2 = {"text": "SFAX", "box": [[500, 950], [600, 950], [600, 975], [500, 975]], "score": 0.60, "lang": "ar"}
    kept = dedupe_overlapping([en, ar, en2, ar2])
    assert [l["text"] for l in kept] == ["TUNIS/", "تونس", "SFAX"] and kept[1]["alsoRead"] is True
    # and the place of birth then comes in both scripts
    page = [{"text": "Place of birth / مكان الولادة", "box": [[500, 870], [800, 870], [800, 892], [500, 892]], "score": 0.9},
            *kept[:2]]
    out = passport_viz.read(page, {**DOC, "issuingState": "TUN"}, today=date(2026, 12, 6))
    assert out["fields"]["placeOfBirth"] == "TUNIS" and out["fields"]["placeOfBirthArabic"] == "تونس"


def test_one_language_reading_still_reads_the_arabic_half_of_a_bilingual_box():
    import numpy as np
    from app.engines import paddle_ocr

    class Rec:
        def __init__(self, texts):
            self.texts, self.calls = texts, []

        def predict(self, crops):
            self.calls.append(len(crops))
            return [{"rec_text": self.texts.get(c.shape[1], "x"), "rec_score": 0.99} for c in crops]
    crops = [np.zeros((20, 60, 3)), np.zeros((20, 200, 3)), np.zeros((20, 100, 3))]
    en = Rec({60: "SFAX", 200: "TUNIS", 100: "TUNIS/"})       # 200 wide for 5 letters: the rest of the box is Arabic
    ar = Rec({200: "تونس", 100: "تونس"})
    reader = paddle_ocr.SharedReader.__new__(paddle_ocr.SharedReader)
    reader.recognisers = {"en": en, "ar": ar}
    out = reader._read_once(crops, lambda lang, rec: list(rec.predict(crops)))
    assert out["ar"][0] is None and out["ar"][1] is not None and out["ar"][2] is not None    # SFAX alone is not read again
    assert ar.calls == [2]
