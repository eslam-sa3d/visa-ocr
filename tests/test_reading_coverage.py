"""Reading coverage from the December 2026 test-data run: card fronts read with their spaces lost, card fronts behind lines
that only look like an MRZ, and the applicant's form corroborating the issuing state and document type of a passport."""
from app.engines.base import EngineOutput
from app.permits import kind_of, parse_date, parse_permit
from app.review import Applicant
from tests.test_accuracy_fixes import _policy, td3

# A Spanish residence card front as a small recognition model read it: every word run together.
SPANISH_FRONT = [
    ("PERMISODERESIDENCIAE29054061", 40), ("ESP", 40), ("APELLIDOSNOMBRES/SURNAMESFORENAMES", 90), ("CALLEJASACOSTA", 110),
    ("HERNANSEBASTIAN", 130), ("SEXO/SEXNACIONALIDAD/NATIONALITYFECHANAC./BIRTHDATE", 160), ("COL", 180),
    ("08031997", 180), ("TIPODEPERMISO/TYPEOFPERMIT", 210), ("VALIDEZTARJETA/CARDEXPIRY", 210), ("24062026", 230),
    ("RESIDENCEPERMIT/TITREDESEJOUR", 300),
]


def lines(rows):
    return [{"text": t, "score": 0.95, "box": [[20, y], [400, y], [400, y + 16], [20, y + 16]]} for t, y in rows]


def test_a_card_title_read_without_spaces_is_still_recognised():
    assert kind_of(lines(SPANISH_FRONT)) == "eu_residence_permit"
    assert kind_of(lines([("RESIDENCE PERMIT", 10)])) == "eu_residence_permit"


def test_a_short_title_word_still_has_to_stand_alone():
    # "uk" inside a run-together word must not make an EU card a UK one
    assert kind_of(lines([("RESIDENCEPERMIT", 10), ("DUKEOFSTREET", 30)])) == "eu_residence_permit"


def test_dates_printed_without_separators_are_read():
    assert parse_date("08031997", born=True) == "1997-03-08"
    assert parse_date("1412 2024") == "2024-12-14"
    assert parse_date("12345678") is None                  # not a plausible year


def test_the_run_together_spanish_front_gives_a_card_reading():
    permit = parse_permit(lines(SPANISH_FRONT))
    assert permit and permit["document"]["kind"] == "eu_residence_permit"
    doc = permit["document"]
    assert (doc["surname"], doc["givenNames"], doc["nationality"]) == ("CALLEJASACOSTA", "HERNANSEBASTIAN", "COL")
    assert (doc["birthDate"], doc["expiryDate"]) == ("1997-03-08", "2026-06-24")


def test_lines_that_only_look_like_an_mrz_do_not_hide_the_card_front(monkeypatch):
    from app import pipeline

    class Engine:
        name = "fake"

        def extract(self, images, hint):
            return EngineOutput(engine="fake", mrz_lines=["<9RASVLTOAC2ESMIE3Y38WCNSEHO<SA58<<<",
                                                          "<<<<<F<<DFRM1ISCMNERESINCTAE29054061"],
                                fields={"textLines": lines(SPANISH_FRONT)})
    monkeypatch.setattr(pipeline, "_fallback_mrz", lambda *a, **k: None)
    from tests.test_model_and_training import png_bytes
    status, result = pipeline.run([png_bytes((900, 600))], None, Applicant(), Engine())
    assert status == "done" and result["document"]["kind"] == "eu_residence_permit", result


def test_a_real_mrz_still_wins_over_the_card_text(monkeypatch):
    from app import pipeline
    from tests.test_model_and_training import MRZ, png_bytes

    class Engine:
        name = "fake"

        def extract(self, images, hint):
            return EngineOutput(engine="fake", mrz_lines=MRZ, fields={"textLines": lines(SPANISH_FRONT)})
    status, result = pipeline.run([png_bytes((900, 600))], None, Applicant(), Engine())
    assert result.get("document", {}).get("format") == "TD3" or status == "failed"


def test_the_form_nationality_confirms_a_passports_own_issuing_state():
    res = _policy(td3(), None, Applicant(nationality="UTO", surname="ERIKSSON", given_names="ANNA MARIA"))
    assert res["fieldStatus"]["issuingState"] == "matches the nationality the form confirms"
    assert res["fieldStatus"]["documentType"] == "fixed by the document format"


def test_a_passport_issued_by_another_state_is_not_confirmed_this_way():
    lines_ = td3(nat="D<<")                                  # issued by UTO to a German national
    res = _policy(lines_, None, Applicant(nationality="DEU"))
    assert res["fieldStatus"]["issuingState"] == "unverified"


def test_without_the_form_nothing_changes():
    res = _policy(td3(), None)
    assert res["fieldStatus"]["issuingState"] == "unverified" and res["fieldStatus"]["documentType"] == "unverified"


def test_a_residence_card_front_asks_for_the_back_in_both_languages(monkeypatch):
    from app import pipeline
    from tests.test_model_and_training import png_bytes

    class Engine:
        name = "fake"

        def extract(self, images, hint):
            return EngineOutput(engine="fake", mrz_lines=None, fields={"textLines": lines(SPANISH_FRONT)})
    monkeypatch.setattr(pipeline, "_fallback_mrz", lambda *a, **k: None)
    status, result = pipeline.run([png_bytes((900, 600))], None, Applicant(), Engine())
    flag = next(f for f in result["flags"] if f["code"] == "card_back_has_mrz")
    assert flag["severity"] == "warning" and flag["messages"]["ar"] and "back" in flag["messages"]["en"]
