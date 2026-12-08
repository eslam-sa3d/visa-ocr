"""Every code an MRZ can carry has an Arabic name, and a nationality word where one exists."""
import re

import pytest

from app.countries import COUNTRIES, ARABIC_NAMES, ARAB_STATES, arabic_country_name, arabic_nationality
from app.countries_ar import NAMES_AR
from app.mrz import parse_mrz

ARABIC = re.compile(r"^[؀-ۿ\s()\-]+(ICAO[؀-ۿ\s()]*)?$")


def test_every_mrz_code_has_an_arabic_name():
    assert sorted(set(COUNTRIES) - set(NAMES_AR)) == []
    assert sorted(set(NAMES_AR) - set(COUNTRIES)) == []


@pytest.mark.parametrize("code", sorted(NAMES_AR))
def test_each_name_is_arabic_text(code):
    name, word = NAMES_AR[code]
    assert name and ARABIC.match(name), code
    assert word == "" or ARABIC.match(word), code


def test_the_earlier_spellings_are_unchanged():
    for code, name in ARABIC_NAMES.items():
        assert arabic_country_name(code) == name, code


def test_every_arab_state_has_a_nationality_word():
    for code in ARAB_STATES:
        assert NAMES_AR[code][1], code


@pytest.mark.parametrize("code,name,word", [
    ("JOR", "الأردن", "أردني"), ("EGY", "مصر", "مصري"), ("ITA", "إيطاليا", "إيطالي"), ("D<<", "ألمانيا", "ألماني"),
    ("GBN", "المملكة المتحدة (مواطن بريطاني - ما وراء البحار)", "بريطاني"), ("XXA", "عديم الجنسية", "عديم الجنسية"),
    ("UNO", "الأمم المتحدة", "الأمم المتحدة"), ("ZZZ", "", ""), ("", "", ""),
])
def test_names_and_nationality_words(code, name, word):
    assert arabic_country_name(code) == name and arabic_nationality(code) == word


def test_the_mrz_reading_carries_the_nationality_word():
    lines = ["P<ITAROSSI<<MARIO<<<<<<<<<<<<<<<<<<<<<<<<<<<", "YA00000005ITA8001014M3001017<<<<<<<<<<<<<<04"]
    d = parse_mrz(lines).to_dict()
    assert d["nationalityNameAr"] == "إيطاليا" and d["nationalityAr"] == "إيطالي"
