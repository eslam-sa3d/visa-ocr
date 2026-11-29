"""The acceptance rule table (app/acceptance.py), finding A1 of the OpenShift verification: example tests per rule, and
property-based tests over generated results."""
import copy

import pytest

from app import acceptance

hyp = pytest.importorskip("hypothesis")
from hypothesis import given, settings, strategies as st  # noqa: E402

GOOD = {
    "document": {"format": "TD3", "kind": "passport", "typeCode": "P", "surname": "ERIKSSON", "givenNames": "ANNA MARIA",
                 "documentNumber": "L898902C3", "birthDate": "1974-08-12", "expiryDate": "2032-04-15", "valid": True,
                 "checks": {"document_number": True, "birth_date": True, "expiry_date": True, "composite": True}},
    "flags": [{"code": "image_low_resolution", "severity": "warning", "message": "x"}],
    "needsReview": False,
    "fieldStatus": {"names": "both readers agree", "nationality": "ocr confident", "sex": "confirmed by printed page",
                    "issuingState": "ocr confident", "documentType": "fixed by the document format"},
    "confidence": {"mrz": 0.99},
}


def test_a_clean_reading_passes_every_rule():
    assert acceptance.failed_rules(copy.deepcopy(GOOD)) == []
    r = acceptance.enforce(copy.deepcopy(GOOD))
    assert r["needsReview"] is False and all(f["code"] != "acceptance_rule_failed" for f in r["flags"])


@pytest.mark.parametrize("change,rule", [
    (lambda r: r["flags"].append({"code": "x", "severity": "error"}), "no_error_flag"),
    (lambda r: r["document"].update(valid=False), "mrz_valid"),
    (lambda r: r["document"]["checks"].update(composite=False), "check_digits_pass"),
    (lambda r: r["document"].update(checks={}), "check_digits_pass"),
    (lambda r: r["document"].update(documentNumber=""), "core_fields_present"),
    (lambda r: r["fieldStatus"].update(names="unverified"), "unprotected_fields_confirmed"),
    (lambda r: r["fieldStatus"].pop("sex"), "unprotected_fields_confirmed"),
    (lambda r: r.update(fieldStatus="garbage"), "unprotected_fields_confirmed"),
])
def test_each_rule_sends_the_result_to_review(change, rule):
    r = copy.deepcopy(GOOD)
    change(r)
    assert rule in acceptance.failed_rules(r)
    out = acceptance.enforce(r)
    assert out["needsReview"] is True and out["flags"][-1]["code"] == "acceptance_rule_failed" and rule in out["flags"][-1]["message"]


def test_a_card_without_mrz_needs_the_switch_and_its_own_number(monkeypatch):
    card = {"document": {"kind": "gcc_id", "idNumber": "784-1990-1234567-1"}, "flags": [], "needsReview": False}
    monkeypatch.delenv("VISUAL_ZONE_AUTO_ACCEPT", raising=False)
    assert acceptance.failed_rules(card) == ["card_auto_accept_allowed"]
    monkeypatch.setenv("VISUAL_ZONE_AUTO_ACCEPT", "1")
    assert acceptance.failed_rules(card) == []
    card["document"]["idNumber"] = ""
    assert acceptance.failed_rules(card) == ["card_auto_accept_allowed"]


# ---------------------------------------------------------------------------------------------------------- properties

status = st.sampled_from(sorted(acceptance.CONFIRMED) + ["unverified", "", None])
flag = st.fixed_dictionaries({"code": st.text(max_size=8), "severity": st.sampled_from(["error", "warning", "info"])})
result = st.fixed_dictionaries({
    "document": st.fixed_dictionaries({
        "format": st.sampled_from(["TD1", "TD2", "TD3", "MRVA", "MRVB", None, "XX"]),
        "valid": st.sampled_from([True, False, None, "yes"]),
        "checks": st.dictionaries(st.sampled_from(["document_number", "birth_date", "expiry_date", "composite"]),
                                  st.sampled_from([True, False, None, 1]), max_size=4),
        "documentNumber": st.sampled_from(["", "L898902C3", None]),
        "birthDate": st.sampled_from(["", "1974-08-12"]),
        "expiryDate": st.sampled_from(["", "2032-04-15"]),
        "surname": st.sampled_from(["", "ERIKSSON"]),
        "idNumber": st.sampled_from(["", "784"]),
    }),
    "flags": st.lists(flag, max_size=4),
    "needsReview": st.booleans(),
    "fieldStatus": st.fixed_dictionaries({k: status for k in acceptance.UNPROTECTED}),
})


@settings(max_examples=400, deadline=None)
@given(result)
def test_enforce_never_accepts_what_the_pipeline_sent_to_review(r):
    before = r["needsReview"]
    out = acceptance.enforce(copy.deepcopy(r))
    if before:
        assert out["needsReview"] is True and out == r            # a result already in review is left exactly as it is


@settings(max_examples=400, deadline=None)
@given(result)
def test_whatever_stays_accepted_meets_every_rule(r):
    out = acceptance.enforce(copy.deepcopy(r))
    if out["needsReview"] is False:
        assert not any(f["severity"] == "error" for f in out["flags"])
        if out["document"]["format"] in acceptance.MRZ_FORMATS:
            assert out["document"]["valid"] is True and out["document"]["checks"]
            assert all(v is True for v in out["document"]["checks"].values())
            assert all(out["fieldStatus"][k] in acceptance.CONFIRMED for k in acceptance.UNPROTECTED)


@settings(max_examples=200, deadline=None)
@given(st.one_of(st.none(), st.integers(), st.text(), st.lists(st.integers()),
                 st.dictionaries(st.text(max_size=5), st.one_of(st.none(), st.integers(), st.text(max_size=5)))))
def test_results_of_any_shape_never_break_enforce(r):
    out = acceptance.enforce(r)
    if isinstance(r, dict) and not r.get("needsReview"):
        assert out["needsReview"] is True                          # an unexpected shape is never accepted
