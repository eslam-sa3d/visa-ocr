"""Gulf card fronts: dates printed together on one line (a Saudi residence card), a single date with no label (a Bahrain
identity card's front), and nationalities printed as adjectives. Made-up values."""
from app.countries import demonym_code
from app.visual_zone import parse_gcc_id


def _line(text, y):
    return {"text": text, "box": [[0, y], [300, y], [300, y + 20], [0, y + 20]], "score": 0.95, "lang": "ar"}


def _doc(lines):
    r = parse_gcc_id([_line(t, 40 * i) for i, t in enumerate(lines)])
    return r["document"], [f["code"] for f in r["flags"]]


def test_two_labelled_dates_read_as_one_run():
    doc, flags = _doc(["KINGDOM OF SAUDI ARABIA", "الانتهاء١٤٤٧٠٣١٢الميلاد١٩٩٠٠١٠١"])
    assert doc["expiryDate"] == "1447-03-12" and doc["expiryCalendar"] == "hijri"
    assert doc["birthDate"] == "1990-01-01" and doc["birthCalendar"] == "gregorian"
    assert "card_date_by_position" not in flags


def test_dates_with_garbled_labels_are_placed_by_when_they_are_and_checked_by_a_person():
    doc, flags = _doc(["KINGDOM OF SAUDI ARABIA", "عععع ١٤٤٧٠٥٠٢عععع١٩٨٥٠٧١٥٣"])
    assert doc["expiryDate"] == "1447-05-02" and doc["birthDate"] == "1985-07-15"
    assert "card_date_by_position" in flags


def test_a_single_date_on_a_card_front_is_its_expiry():
    doc, flags = _doc(["KINGDOM OF BAHRAIN", "IDENTITY CARD", "2029/04/12 EXP", "850412345", "BAHRAINI"])
    assert doc["expiryDate"] == "2029-04-12" and "birthDate" not in doc or not doc.get("birthDate")
    assert doc["nationalityCode"] == "BHR" and "card_date_by_position" in flags


def test_a_lone_id_number_is_not_taken_for_a_date():
    doc, _ = _doc(["KINGDOM OF SAUDI ARABIA", "٢٣٤٥٦٧٨٩٠١", "123456789"])
    assert not doc.get("birthDate") and not doc.get("expiryDate")


def test_nationalities_printed_as_adjectives():
    assert demonym_code("BAHRAINI") == "BHR" and demonym_code("Nationality: INDIAN") == "IND"
    assert demonym_code("هندي") == "IND" and demonym_code("هندية") == "IND" and demonym_code("الجنسية: باكستاني") == "PAK"
    assert demonym_code("INDIANA") == "" and demonym_code("SAUDI ARABIA") == "SAU"
    doc, _ = _doc(["KINGDOM OF SAUDI ARABIA", "الجنسية هندي"])
    assert doc["nationalityCode"] == "IND"


def test_a_state_name_on_its_own_is_not_a_nationality():
    doc, _ = _doc(["SAUDI ARABIA", "رقم الإقامة ٢٣٤٥٦٧٨٩٠١"])
    assert not doc.get("nationalityCode")


def test_a_date_read_with_letters_for_digits_is_set_right():
    from app.visual_zone import _digits_set_right
    assert _digits_set_right("2O28/O4/I2 EXP") == "2028/04/12 EXP"
    assert _digits_set_right("Z029/04/12") == "2029/04/12"
    assert _digits_set_right("NAME/AB/CD") == "NAME/AB/CD"           # too few digits: left alone
    doc, flags = _doc(["KINGDOM OF BAHRAIN", "IDENTITY CARD", "2O29/O4/12 EXP", "850412345", "BAHRAINI"])
    assert doc["expiryDate"] == "2029-04-12" and "card_date_by_position" in flags
