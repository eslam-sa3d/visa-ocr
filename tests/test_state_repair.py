"""A misread issuing-state or nationality code is set to the other when it is no country code at all, and a repaired code
is never confirmed by the readers' agreement. Letters removed from the MRZ name stop forcing a review when the form or the
printed page has the name as cleaned. All values are fictional."""
from app.mrz import parse_mrz
from app.pipeline import analyse_mrz
from app.review import Applicant, apply_mrz_policy

L2 = "A1234567<6JOR9003152F3106143<<<<<<<<<<<<<<04"


def _l1(state, name="SAMPLE<<NORA"):
    return ("P<" + state + name).ljust(44, "<")


def test_a_misread_issuing_state_is_set_to_the_nationality():
    r = parse_mrz([_l1("JQR"), L2])
    assert r.issuing_state == "JOR" and any(c.startswith("issuingState:JQR->JOR") for c in r.corrected_fields)
    assert all(r.checks.values())
    out = analyse_mrz([_l1("JQR"), L2])
    assert "icao9303_nonconformant" not in {f["code"] for f in out["flags"]}


def test_codes_that_are_both_real_or_too_far_apart_are_left_alone():
    assert parse_mrz([_l1("DEU"), L2]).issuing_state == "DEU"           # issued by one state to another's national
    r = parse_mrz([_l1("QQQ"), L2])                                       # nothing like JOR: left for a person
    assert r.issuing_state == "QQQ" and not any(c.startswith("issuingState") for c in r.corrected_fields)


def test_a_repaired_state_needs_other_evidence():
    result = analyse_mrz([_l1("JQR"), L2])
    apply_mrz_policy(result, 0.99, [], Applicant(), mrz_lines=[_l1("JQR"), L2], agreed=["issuingState", "names", "sex"])
    assert result["fieldStatus"]["issuingState"] == "unverified"          # both readers read JQR: that is no evidence
    page = [{"text": "JOR", "box": [[0, 0], [60, 0], [60, 20], [0, 20]], "score": 0.99}]
    result = analyse_mrz([_l1("JQR"), L2])
    apply_mrz_policy(result, 0.99, page, Applicant(), mrz_lines=[_l1("JQR"), L2], agreed=["issuingState"])
    assert result["fieldStatus"]["issuingState"] in ("confirmed by printed page", "unverified")


def test_removed_name_letters_are_settled_by_the_form():
    lines = [("P<JORSAMPLE<<NORA<<<<<<<<<KSKKSKKS").ljust(44, "<"), L2]
    lines[0] = lines[0][:30] + "KSKKSKKSKKSKKS"
    result = analyse_mrz(lines)
    codes = {f["code"]: f["severity"] for f in result["flags"]}
    assert codes["mrz_name_letters_removed"] == "error"
    apply_mrz_policy(result, 0.99, [], Applicant(surname="SAMPLE", given_names="NORA"), mrz_lines=lines)
    sev = {f["code"]: f["severity"] for f in result["flags"]}
    assert sev["mrz_name_letters_removed"] == "warning"


def test_read_folder_shows_the_production_view():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("rf", Path(__file__).resolve().parent.parent / "tools" / "read_folder.py")
    rf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rf)
    rows = {"a": {"format": "TD3", "checksPass": True, "needsReview": False, "errors": []},
            "b": {"format": "TD3", "checksPass": True, "needsReview": True, "errors": ["unprotected_fields_unverified"],
                  "fieldStatus": {"names": "unverified", "sex": "both readers agree"}},
            "c": {"format": "TD3", "checksPass": True, "needsReview": True,
                  "errors": ["unprotected_fields_unverified", "document_expired"], "fieldStatus": {"names": "unverified"}},
            "d": {"format": "TD3", "checksPass": True, "needsReview": True, "errors": ["unprotected_fields_unverified"],
                  "fieldStatus": {"documentType": "unverified"}},
            "e": {"format": "TD3", "checksPass": True, "needsReview": True, "errors": ["icao9303_nonconformant"]}}
    line = "\n".join(rf.production_view(rows))
    assert "1 accepted as read here; 3 (60%) with the applicant's form" in line and "1 of them expired" in line
    assert "2 still for a person" in line and "icao9303_nonconformant 1" in line and "unverified: documentType 1" in line


def test_the_form_confirms_the_sex():
    result = analyse_mrz([_l1("JOR"), L2])
    apply_mrz_policy(result, 0.5, [], Applicant(sex="F"), mrz_lines=[_l1("JOR"), L2])
    assert result["fieldStatus"]["sex"] == "confirmed by form"
    result = analyse_mrz([_l1("JOR"), L2])
    apply_mrz_policy(result, 0.5, [], Applicant(sex="M"), mrz_lines=[_l1("JOR"), L2])
    assert "applicant_sex_mismatch" in {f["code"] for f in result["flags"]} and result["needsReview"]
    result = analyse_mrz([_l1("JOR"), L2])
    apply_mrz_policy(result, 0.5, [], Applicant(sex="Q"), mrz_lines=[_l1("JOR"), L2])
    assert result["fieldStatus"]["sex"] != "confirmed by form"


def test_production_view_applies_the_form_nationality_rule():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("rf", Path(__file__).resolve().parent.parent / "tools" / "read_folder.py")
    rf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rf)
    stuck = {"documentType": "unverified", "issuingState": "unverified"}
    rows = {"a": {"format": "TD3", "checksPass": True, "needsReview": True, "errors": [], "fieldStatus": stuck,
                  "stateIsNationality": True},
            "b": {"format": "TD3", "checksPass": True, "needsReview": True, "errors": [], "fieldStatus": stuck,
                  "stateIsNationality": False}}
    line = "\n".join(rf.production_view(rows))
    assert "1 (50%) with the applicant's form" in line and "unverified: documentType, issuingState 1" in line
