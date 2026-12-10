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


def test_every_nationality_maps_to_an_iso_or_icao_code():
    """Every nationality lookup (Arabic names, adjectives, Arab states) resolves to a code in the ISO 3166-1 alpha-3 table
    plus the ICAO Doc 9303 special codes, so a nationality never comes back as a code the MRZ cannot carry."""
    from app.countries import (ARAB_STATES, ARABIC_COUNTRIES, ARABIC_DEMONYMS, ARABIC_NAMES, COUNTRIES, DEMONYMS)
    for table in (ARABIC_COUNTRIES, DEMONYMS, ARABIC_DEMONYMS):
        assert set(table.values()) <= set(COUNTRIES)
    assert set(ARABIC_NAMES) <= set(COUNTRIES) and ARAB_STATES <= set(COUNTRIES)
    # ICAO Doc 9303 Part 3 codes that are not ISO 3166-1 country codes
    for special in ("D", "GBD", "GBN", "GBO", "GBP", "GBS", "UNO", "UNA", "UNK", "EUE", "RKS", "XXA", "XXB", "XXC", "XXX"):
        assert special in COUNTRIES
    iso_like = [c for c in COUNTRIES if len(c) == 3 and c.isalpha()]
    assert len(iso_like) >= 249 + 14


@pytest.mark.parametrize("printed,iso", [("D", "DEU"), ("D<<", "DEU"), ("DEU", "DEU"), ("SAU", "SAU"), ("GBD", "GBR"),
                                         ("GBR", "GBR"), ("UNO", ""), ("XXA", ""), ("RKS", ""), ("EUE", ""), ("ZZZ", ""), ("", "")])
def test_iso_alpha3_of_a_printed_code(printed, iso):
    from app.countries import iso_alpha3
    assert iso_alpha3(printed) == iso


def test_every_country_code_that_is_not_icao_only_is_its_own_iso_code():
    from app.countries import ICAO_ONLY, iso_alpha3
    assert ICAO_ONLY <= set(COUNTRIES)
    for code in set(COUNTRIES) - ICAO_ONLY:
        assert iso_alpha3(code) == code


def test_the_result_carries_iso_codes_beside_the_printed_ones():
    from app.pipeline import _add_iso_codes
    result = {"document": {"issuingState": "D", "nationality": "D"}}
    _add_iso_codes(result)
    assert result["document"]["issuingStateIso"] == "DEU" and result["document"]["nationalityIso"] == "DEU"
    card = {"document": {"nationality": "هندي", "nationalityCode": "IND"}}
    _add_iso_codes(card)
    assert card["document"]["nationalityIso"] == "IND" and "issuingStateIso" not in card["document"]


def test_mrz_parse_returns_iso_codes():
    from app.pipeline import analyse_mrz
    doc = analyse_mrz(["P<D<<MUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<",
                       "C01X00T478D<<6408125F2702283<<<<<<<<<<<<<<<4"])["document"]
    assert (doc["nationality"], doc["nationalityIso"], doc["issuingStateIso"]) == ("D", "DEU", "DEU")
