"""Conformance with ICAO Doc 9303 (eighth edition), rule by rule, on the specimen MRZs printed in Doc 9303 (holder
ANNA MARIA ERIKSSON of Utopia) and on zones built here with their check digits worked out by the rule itself.
docs/ICAO9303_CONFORMANCE.md lists each rule with the test that proves it."""
from datetime import date

import pytest

from app import icao9303
from app.mrz import MrzError, check_digit, parse_mrz
from app.pipeline import analyse_mrz

TODAY = date(2010, 1, 1)                    # before the specimens expire
SPECIMENS = {                               # Doc 9303 Part 4 (TD3), Part 6 (TD2), Part 5 (TD1), Part 7 (MRV-A, MRV-B)
    "TD3": ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"],
    "TD2": ["I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<", "D231458907UTO7408122F1204159<<<<<<<6"],
    "TD1": ["I<UTOD231458907<<<<<<<<<<<<<<<", "7408122F1204159UTO<<<<<<<<<<<6", "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"],
    "MRVA": ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L8988901C4XXX4009078F96121096ZE184226B<<<<<<"],
    "MRVB": ["V<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<", "L8988901C4XXX4009078F9612109<<<<<<<<"],
}


def cd(s: str) -> str:
    return str(check_digit(s))


# ------------------------------------------------------------------ Part 3: check digits
def test_check_digit_rule_weights_7_3_1_letters_10_to_35_filler_0():
    assert check_digit("L898902C3") == 6 and check_digit("740812") == 2 and check_digit("120415") == 9   # Part 3 example
    assert check_digit("A") == 0 and check_digit("Z") == 5 and check_digit("<") == 0
    assert check_digit("<<<<<<") == 0 and check_digit("520727") == 3


# ------------------------------------------------------------------ Parts 4 to 7: the five formats
@pytest.mark.parametrize("fmt", list(SPECIMENS))
def test_specimen_parses_with_every_check_digit_and_conforms(fmt):
    r = parse_mrz(SPECIMENS[fmt], today=TODAY)
    assert r.format == fmt and r.valid, r.checks
    assert r.surname == "ERIKSSON" and r.given_names == "ANNA MARIA" and r.birth_date in ("1974-08-12", "1940-09-07")
    c = r.conformance()
    assert c["conforms"] and c["issues"] == [], c


def test_each_format_checks_the_fields_doc_9303_protects():
    assert set(parse_mrz(SPECIMENS["TD3"], today=TODAY).checks) == {"document_number", "birth_date", "expiry_date",
                                                                     "optional_data", "composite"}
    for fmt in ("TD2", "TD1"):
        assert set(parse_mrz(SPECIMENS[fmt], today=TODAY).checks) == {"document_number", "birth_date", "expiry_date", "composite"}
    for fmt in ("MRVA", "MRVB"):                       # visas have no composite check digit (Part 7)
        assert set(parse_mrz(SPECIMENS[fmt], today=TODAY).checks) == {"document_number", "birth_date", "expiry_date"}


@pytest.mark.parametrize("fmt,pos", [("TD3", 43), ("TD2", 35), ("TD1", 29)])
def test_composite_check_digit_covers_the_ranges_doc_9303_gives(fmt, pos):
    lines = list(SPECIMENS[fmt])
    i = 1
    bad = str((int(lines[i][pos]) + 1) % 10)
    lines[i] = lines[i][:pos] + bad + lines[i][pos + 1:]
    assert parse_mrz(lines, today=TODAY).checks["composite"] is False


def _td1_long(number: str) -> list[str]:
    """Part 5: a document number longer than 9 characters. The check-digit position holds '<', the number continues at the
    start of the optional data, followed by its check digit and a filler."""
    head, tail = number[:9], number[9:]
    l1 = ("I<UTO" + head + "<" + tail + cd(number) + "<").ljust(30, "<")
    l2_body = "7408122F1204159UTO" + "<" * 11
    l2 = l2_body + cd(l1[5:30] + l2_body[0:7] + l2_body[8:15] + l2_body[18:29])
    return [l1, l2, "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"]


def test_long_document_number_td1():
    r = parse_mrz(_td1_long("D23145890734"), today=TODAY)
    assert r.document_number == "D23145890734" and r.valid and r.conformance()["conforms"]


def test_long_document_number_td2():
    number = "D23145890734"
    l2 = number[:9] + "<" + "UTO7408122F1204159" + number[9:] + cd(number) + "<<<"
    l2 = l2 + cd(l2[0:10] + l2[13:20] + l2[21:35])
    r = parse_mrz(["I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<", l2], today=TODAY)
    assert r.document_number == "D23145890734" and r.valid, r.checks


# ------------------------------------------------------------------ Part 3: field rules
def _td3(state="UTO", nat="UTO", sex="F", dob="740812", names="ERIKSSON<<ANNA<MARIA", code="P<"):
    l1 = (code + state + names).ljust(44, "<")[:44]
    body = "L898902C3" + "6" + nat + dob + cd(dob) + sex + "120415" + "9" + "ZE184226B<<<<<"
    body = body + cd(body[28:42])
    return [l1, body + cd(body[0:10] + body[13:20] + body[21:43])]


def test_unknown_day_or_month_of_birth_is_allowed_and_reported():
    c = icao9303.summary("TD3", _td3(dob="7408<<"))
    assert c["conforms"] and [i["rule"] for i in c["issues"]] == ["birth_date_partly_unknown"]
    assert icao9303.summary("TD3", _td3(dob="74<<<<"))["conforms"]
    assert not icao9303.summary("TD3", _td3(dob="74<<12"))["conforms"]      # a day without a month is not allowed


@pytest.mark.parametrize("sex,ok", [("M", True), ("F", True), ("X", True), ("<", True), ("Q", False)])
def test_sex_values(sex, ok):
    assert icao9303.summary("TD3", _td3(sex=sex))["conforms"] is ok


@pytest.mark.parametrize("code,ok", [("UTO", True), ("D<<", True), ("XPO", True), ("XOM", True), ("XXA", True),
                                     ("UNO", True), ("GBD", True), ("EUE", True), ("ZZZ", False), ("SA<", False)])
def test_state_codes_are_iso_3166_or_icao_codes(code, ok):
    assert icao9303.summary("TD3", _td3(state=code))["conforms"] is ok
    assert icao9303.summary("TD3", _td3(nat=code))["conforms"] is ok


def test_names_primary_identifier_separator_and_truncation():
    full = "ERIKSSONLONGSURNAMEX<<ANNAMARIAELISABETHXY"     # 39 characters: fills the field
    c = icao9303.summary("TD3", _td3(names=full[:39]))
    assert c["conforms"] and [i["rule"] for i in c["issues"]] == ["name_truncated"]
    assert not icao9303.summary("TD3", _td3(names="<ERIKSSON<<ANNA"))["conforms"]
    assert not icao9303.summary("TD3", _td3(names="ERIKSSON<<<ANNA<MARIA"))["conforms"]


def test_document_code_letter_per_format():
    assert not icao9303.summary("TD3", _td3(code="V<"))["conforms"]
    td1 = list(SPECIMENS["TD1"])
    td1[0] = "P" + td1[0][1:]
    assert not icao9303.summary("TD1", td1)["conforms"]
    assert icao9303.summary("TD1", ["C1" + SPECIMENS["TD1"][0][2:]] + SPECIMENS["TD1"][1:])["conforms"]   # Green Card C1


def test_character_set_line_count_and_length():
    assert icao9303.check("TD3", ["P<UTO" + "a" * 39, SPECIMENS["TD3"][1]])[0].rule == "character_set"
    assert icao9303.check("TD3", SPECIMENS["TD3"][:1])[0].rule == "line_count"
    assert icao9303.check("TD3", [SPECIMENS["TD3"][0][:43], SPECIMENS["TD3"][1]])[0].rule == "line_length"
    with pytest.raises(MrzError):
        parse_mrz(["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<#", SPECIMENS["TD3"][1]])


# ------------------------------------------------------------------ in the service
def test_a_non_conformant_zone_goes_to_review_and_says_why():
    res = analyse_mrz(_td3(state="ZZZ"))
    assert res["mrz"]["icao9303"]["conforms"] is False and res["needsReview"] is True
    flag = next(f for f in res["flags"] if f["code"] == "icao9303_nonconformant")
    assert flag["severity"] == "error" and "ZZZ" in flag["message"] and "Part 3" in flag["message"]
    ok = analyse_mrz(SPECIMENS["TD3"])
    assert ok["mrz"]["icao9303"]["conforms"] and not any(f["code"] == "icao9303_nonconformant" for f in ok["flags"])


def test_extra_name_fillers_warn_when_every_check_digit_passes():
    """Some issuers print more than two fillers inside the name. With every check digit passing, that is a warning, not
    a reason to hold the reading; a wrong state code still is."""
    lines = ["P<UTOERIKSSON<<ANNA<<<MARIA<<<<<<<<<<<<<<<<<", SPECIMENS["TD3"][1]]
    assert any(i.rule == "name_fillers" for i in icao9303.check("TD3", lines))
    res = analyse_mrz(lines)
    assert all(res["document"]["checks"].values())
    codes = {f["code"]: f["severity"] for f in res["flags"]}
    assert codes.get("icao9303_name_fillers") == "warning" and "icao9303_nonconformant" not in codes


def test_a_dropped_state_letter_gives_the_name_its_first_letter_back():
    """The reader drops one character of the issuing state and the name slides into its place. Putting the character
    back is chosen over overwriting a letter of the name; a plain one-letter misreading is still just corrected."""
    from app.mrz import parse_mrz
    cases = [("P<FARAHAL<<NADIA<<<<<<<<<<<<<<<<<<<<<<<<<<<<", "17EK216528FRA6311238F2711195<<<<<<<<<<<<<<06", "RAHAL"),
             ("P<D<MUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<<", "CZ6311T472D<<8308126F3405019<<<<<<<<<<<<<<<0", "MUSTERMANN"),
             ("P<FRBHERZI<<MEHDI<<<<<<<<<<<<<<<<<<<<<<<<<<<", "22EK000635FRA9108275M3208025<<<<<<<<<<<<<<04", "HERZI")]
    for l1, l2, surname in cases:
        d = parse_mrz([l1, l2]).to_dict()
        assert d["surname"] == surname and d["issuingState"] == d["nationality"]


def test_a_small_page_is_enlarged_before_it_is_read():
    import io
    from PIL import Image
    from app.uploads import enlarge_small
    small, big = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (1080, 810), "white").save(small, "JPEG")
    Image.new("RGB", (2000, 1500), "white").save(big, "JPEG")
    assert Image.open(io.BytesIO(enlarge_small(small.getvalue()))).size == (1800, 1350)
    assert enlarge_small(big.getvalue()) == big.getvalue() and enlarge_small(b"x") == b"x"


def test_small_and_enlarged_readings_are_put_together():
    from app.pipeline import _merge_small_and_enlarged as merge
    l2 = "22EK000635FRA9108275M3208025<<<<<<<<<<<<<<04"
    bad2 = "22EK000636FRA9108275M3208025<<<<<<<<<<<<<<04"
    small = ["P<FRAHERZZ<<MEHD<<<<<<<<<<<<<<<<<<<<<<<<<<<<", l2]
    big = ["P<FRAHERZI<<MEHDI<<<<<<<<<<<<<<<<<<<<<<<<<<<", l2]
    assert merge(small, big) == (big, True)                         # a tie: the enlarged page
    lines, base_big = merge(small, [big[0], bad2])                  # the enlarged page misread a digit
    assert lines == [big[0], l2] and base_big is False              # its names, the small page's checked line


def test_printed_values_keep_the_english_and_drop_dates():
    from app.passport_viz import _latin_part
    assert _latin_part("22 TPA/MAY 23") is None
    assert _latin_part("ХЕРСОНСЬКА ОБЛ./UKR") == "UKR"
    assert _latin_part("08/02/1992 GIZA") == "GIZA"


def test_small_page_is_not_read_again_when_time_is_short(monkeypatch):
    from app import config, pipeline
    calls = []

    class Eng:
        def extract(self, images, hint):
            calls.append(1)
            raise AssertionError("should not read again")
    monkeypatch.setattr(config, "time_left", lambda: 3.0)
    job = pipeline._Job(images=[b"x"], hint=None, applicant=None)
    out = object()
    assert pipeline._read_enlarged_too(job, Eng(), out) is out and not calls


def _small_page_job(monkeypatch, strip_lines, time_left=20.0, number_on_form=""):
    from app import config, pipeline, engines
    from app.review import Applicant
    monkeypatch.setattr(config, "time_left", lambda: time_left)
    monkeypatch.setattr(pipeline, "enlarge_small", lambda b: b + b"-big")

    class Paddle:
        def mrz_strip(self, images):
            return strip_lines, 0.9
    monkeypatch.setattr(engines, "get_engine_by_name", lambda name: Paddle())
    return pipeline._Job(images=[b"x"], hint=None, applicant=Applicant(document_number=number_on_form))


class _Out:
    def __init__(self, lines, confidence=0.5):
        self.mrz_lines, self.mrz_confidence = lines, confidence


_SURE = ["P<FRAHERZI<<MEHDI<<<<<<<<<<<<<<<<<<<<<<<<<<<", "22EK000635FRA9108275M3208025<<<<<<<<<<<<<<04"]
_UNSURE = ["P<D<<MUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<", "C01X00T478D<<6408125F2702283<<<<<<<<<<<<<<<4"]


class _Engine:
    def __init__(self, lines):
        self.calls, self.lines = [], lines

    def extract(self, images, hint):
        self.calls.append(images)
        return _Out(self.lines, 0.99)


def test_enlarged_page_is_not_read_whole_when_the_number_is_sure(monkeypatch):
    from app import pipeline
    job = _small_page_job(monkeypatch, _SURE)
    eng = _Engine(_SURE)
    out = pipeline._read_enlarged_too(job, eng, _Out(list(_SURE), 0.99))   # read with confidence
    assert not eng.calls and out.mrz_lines == _SURE


def test_enlarged_page_is_read_whole_when_the_number_is_unsure(monkeypatch):
    from app import pipeline
    job = _small_page_job(monkeypatch, _UNSURE)
    eng = _Engine(_UNSURE)
    out = pipeline._read_enlarged_too(job, eng, _Out(list(_UNSURE)))
    assert eng.calls == [[b"x-big"]] and out.mrz_confidence == 0.99 and job.images == [b"x-big"]


def test_unsure_number_is_not_read_whole_without_time_or_when_the_form_gives_it(monkeypatch):
    from app import pipeline
    for kw in ({"time_left": 10.0}, {"number_on_form": "C01X00T47"}):
        job = _small_page_job(monkeypatch, _UNSURE, **kw)
        eng = _Engine(_UNSURE)
        pipeline._read_enlarged_too(job, eng, _Out(list(_UNSURE)))
        assert not eng.calls, kw
