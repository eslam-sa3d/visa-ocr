"""Optional data that only the composite check digit covers: a look-alike misread there is set right when one change, and
only one, makes the composite pass; it stays a repair for a person to confirm."""
from app.mrz import check_digit, check_score, parse_mrz


def _td2(opt: str) -> list[str]:
    body = "A1234567<" + str(check_digit("A1234567<")) + "EGY" + "850702" + str(check_digit("850702")) + "M" + "321128" + \
        str(check_digit("321128")) + opt.ljust(7, "<")
    return ["I<EGYSPECIMEN<<AHMED<TEST<<<<<<<<<<<", body + str(check_digit(body[:10] + body[13:20] + body[21:35]))]


def test_td2_optional_data_look_alike_is_set_right_and_flagged():
    good = _td2("OPT1234")
    misread = [good[0], good[1][:28] + "0" + good[1][29:]]            # O read as 0
    assert check_score(misread) == (3, False)
    r = parse_mrz(misread)
    assert r.optional_data == "OPT1234"
    assert r.repaired_fields == ["optionalData:0PT1234->OPT1234"]
    assert r.checks["composite"] is False                              # still a repair: a person confirms it
    assert check_score(r.lines) == (4, True)


def test_no_repair_when_a_field_check_digit_failed():
    good = _td2("OPT1234")
    l2 = good[1][:28] + "0" + good[1][29:]
    l2 = l2[:19] + str((int(l2[19]) + 1) % 10) + l2[20:]               # birth date check digit wrong as well
    r = parse_mrz([good[0], l2])
    assert not any(f.startswith("optionalData") for f in r.repaired_fields)


def test_no_repair_when_the_change_is_not_singled_out():
    # truth 'O<<0': the O at 28 is misread as 0. The 0 at 31 has the same weight (7) in the composite, so turning either
    # into O makes the composite pass: two candidates, and the service never chooses between them
    good = _td2("O<<0")
    misread = [good[0], good[1][:28] + "0" + good[1][29:]]
    r = parse_mrz(misread)
    assert r.optional_data == "0<<0"
    assert not any(f.startswith("optionalData") for f in r.repaired_fields)
    assert r.checks["composite"] is False


def test_passing_zone_is_left_as_read():
    good = _td2("OPT1234")
    r = parse_mrz(good)
    assert r.repaired_fields == [] and all(r.checks.values())


def test_td1_optional_data_2_look_alike_is_set_right():
    l1 = "I<UTOD231458907" + "<" * 15
    opt2 = "OPT<<<<<<<<"
    l2 = "7408122" + "F" + "1204159" + "UTO" + opt2
    l2 = l2 + str(check_digit(l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29]))
    l3 = "ERIKSSON<<ANNA<MARIA<<<<<<<<<<"
    misread = [l1, l2[:18] + "0" + l2[19:], l3]
    r = parse_mrz(misread)
    assert r.optional_data_2 == "OPT"
    assert "optionalData:0PT->OPT" in r.repaired_fields
    assert check_score(r.lines)[1]
