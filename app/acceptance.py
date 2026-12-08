"""The last word on accepting a result without review: a short, explicit rule table.

The reading pipeline decides needsReview through many steps (review.apply_mrz_policy, the ensemble's agreement, the card
parsers). This module does not repeat that work. It looks only at the finished result and checks a few plain rules that
every result accepted without a person must meet. When one fails, the result goes to review with the flag
acceptance_rule_failed naming the rule. It can only send a result to review; it never accepts one the pipeline sent there.

The rules are data, not code paths, so they can be read, reviewed and tested one by one (tests/test_acceptance.py, with
property-based tests). Each rule is (code, applies-to, check, what it means).
"""
from __future__ import annotations

from typing import Callable

from . import config

MRZ_FORMATS = {"TD1", "TD2", "TD3", "MRVA", "MRVB"}
# Every field that no check digit protects must have one of these, never "unverified"
CONFIRMED = {"confirmed by form", "both readers agree", "confirmed by printed page", "fixed by the document format",
             "ocr confident", "matches the nationality the form confirms"}
UNPROTECTED = ("names", "nationality", "sex", "issuingState", "documentType")


def _doc(r: dict) -> dict:
    d = r.get("document")
    return d if isinstance(d, dict) else {}


def _is_mrz(r: dict) -> bool:
    return _doc(r).get("format") in MRZ_FORMATS


def _no_error_flag(r: dict) -> bool:
    return not any(isinstance(f, dict) and f.get("severity") == "error" for f in r.get("flags") or [])


def _checks_pass(r: dict) -> bool:
    checks = _doc(r).get("checks")
    return isinstance(checks, dict) and bool(checks) and all(v is True for v in checks.values())


def _valid(r: dict) -> bool:
    return _doc(r).get("valid") is True


def _unprotected_confirmed(r: dict) -> bool:
    found = r.get("fieldStatus")
    status: dict = found if isinstance(found, dict) else {}
    return all(status.get(name) in CONFIRMED for name in UNPROTECTED)


def _core_fields(r: dict) -> bool:
    d = _doc(r)
    return all(str(d.get(k) or "").strip() for k in ("documentNumber", "birthDate", "expiryDate", "surname"))


def _card_auto_accept_allowed(r: dict) -> bool:
    return config.visual_zone_auto_accept() and bool(str(_doc(r).get("idNumber") or "").strip())


# (code, applies to, check, meaning)
RULES: list[tuple[str, Callable[[dict], bool], Callable[[dict], bool], str]] = [
    ("no_error_flag", lambda r: True, _no_error_flag, "no flag with severity error"),
    ("mrz_valid", _is_mrz, _valid, "the MRZ parses as a valid document"),
    ("check_digits_pass", _is_mrz, _checks_pass, "every check digit of the MRZ passes"),
    ("core_fields_present", _is_mrz, _core_fields, "number, birth date, expiry date and surname were read"),
    ("unprotected_fields_confirmed", _is_mrz, _unprotected_confirmed,
     "names, nationality, sex, issuing state and type each have a confirmation"),
    ("card_auto_accept_allowed", lambda r: not _is_mrz(r), _card_auto_accept_allowed,
     "a card without an MRZ is accepted only with VISUAL_ZONE_AUTO_ACCEPT=1 and its own ID number"),
]


def failed_rules(result: dict) -> list[str]:
    """Codes of the rules this result breaks (empty: it may be accepted without review)."""
    out = []
    for code, applies, check, _ in RULES:
        try:
            if applies(result) and not check(result):
                out.append(code)
        except Exception:  # noqa: BLE001 - a result of an unexpected shape fails the rule, never passes it
            out.append(code)
    return out


def enforce(result: dict) -> dict:
    """Send a result marked as needing no review to review when it breaks a rule. Returns the result."""
    if not isinstance(result, dict) or result.get("needsReview"):
        return result
    broken = failed_rules(result)
    if broken:
        result["needsReview"] = True
        if not isinstance(result.get("flags"), list):
            result["flags"] = []                    # a result of an unexpected shape still gets its flag
        result["flags"].append({
            "code": "acceptance_rule_failed", "severity": "error",
            "message": "A result accepted by the readers broke an acceptance rule: " + ", ".join(broken)
                       + ". A person must check it."})
    return result
