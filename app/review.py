"""When must a person look at the result? Rules for fields that no check digit protects.

MRZ check digits cover the document number, birth date, expiry date (and a composite). Names, nationality, sex and
issuing state are NOT covered, so a misread there is invisible to the parser. They are accepted without review only when
(a) the applicant's own form data matches, (b) the name printed on the page matches the MRZ name, or (c) the OCR was
confident about every MRZ line (MIN_CONFIDENCE_UNPROTECTED). Otherwise the result is marked for review.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from . import config
from .validation import Flag, visual_name_status


@dataclass
class Applicant:
    """Data the applicant typed on the form. Optional; every field given is checked against the document."""
    nationality: str | None = None
    surname: str | None = None
    given_names: str | None = None
    document_number: str | None = None
    birth_date: str | None = None     # YYYY-MM-DD
    expiry_date: str | None = None    # YYYY-MM-DD
    name_arabic: str | None = None    # the full name in Arabic, as typed on the form (checked against the printed page)
    sex: str | None = None            # M, F or X, as on the form

    def any(self) -> bool:
        return any(v for v in self.__dict__.values())


def _tokens(*parts: str | None) -> list[str]:
    return [t for t in re.sub(r"[^A-Z ]", " ", " ".join(p or "" for p in parts).upper()).split() if t]


def names_match(applicant_tokens: list[str], doc_tokens: list[str], name_field_full: bool = False) -> bool:
    """Same words in any order. A document word that is only the start of an applicant word matches only when the MRZ name
    field is full, because only then was the name cut to fit. With fillers left at the end, a short word is a different name."""
    if not applicant_tokens or not doc_tokens:        # nothing comparable (e.g. non-Latin names) is not a match
        return False
    remaining = list(applicant_tokens)
    for t in doc_tokens:
        if t in remaining:
            remaining.remove(t)
            continue
        cut = next((r for r in remaining if name_field_full and r.startswith(t) and len(t) >= 3), None)
        if cut is None:
            return False
        remaining.remove(cut)
    return not remaining


def _valid_date(s: str | None) -> bool:
    try:
        return s is not None and date.fromisoformat(s) is not None
    except ValueError:
        return False


def _clip(s: str, n: int = 40) -> str:
    """Caller text for a message: printable characters only, and short. Messages are stored with the result."""
    s = "".join(c if c.isprintable() else "?" for c in str(s))
    return s if len(s) <= n else s[:n] + "..."


def compare_applicant(doc: dict, applicant: Applicant, name_field_full: bool = False) -> tuple[list[Flag], dict[str, bool]]:
    """Compare form data with the document. Returns (flags, which unprotected groups the form confirms)."""
    flags: list[Flag] = []
    verified = {"names": False, "nationality": False, "sex": False}
    if not applicant.any():
        return flags, verified

    doc_number = doc.get("documentNumber") or doc.get("idNumber") or ""
    if applicant.document_number:
        if re.sub(r"[^A-Z0-9]", "", applicant.document_number.upper()) != re.sub(r"[^A-Z0-9]", "", doc_number.upper()):
            flags.append(Flag("applicant_document_number_mismatch", "error",
                              f"Form says document number '{_clip(applicant.document_number)}', document says '{_clip(doc_number)}'"))
    for label, given, found in (("birth date", applicant.birth_date, doc.get("birthDate")),
                                ("expiry date", applicant.expiry_date, doc.get("expiryDate"))):
        if given:
            if not _valid_date(given):
                flags.append(Flag("applicant_data_invalid", "warning", f"Form {label} must be YYYY-MM-DD; check skipped"))
            elif given != found:
                flags.append(Flag(f"applicant_{label.split()[0]}_date_mismatch", "error",
                                  f"Form says {label} {given}, document says {found}"))
    if applicant.nationality:
        code = applicant.nationality.strip().upper()
        found = (doc.get("nationalityCode") or doc.get("nationality") or "").upper()
        if not re.fullmatch(r"[A-Z]{3}", code):
            flags.append(Flag("expected_nationality_invalid", "warning",
                              "Declared nationality must be a 3-letter ISO code such as SAU or EGY; check skipped"))
        elif code == found:
            verified["nationality"] = True
        elif not found.startswith("XX"):
            flags.append(Flag("nationality_mismatch", "error", f"Declared nationality {code} does not match the document ({found})"))
    if applicant.sex:
        given = applicant.sex.strip().upper()[:1]
        found = (doc.get("sex") or "").strip().upper()[:1]
        if given not in ("M", "F", "X"):
            flags.append(Flag("applicant_data_invalid", "warning", "Form sex must be M, F or X; check skipped"))
        elif found in ("M", "F", "X"):
            if given == found:
                verified["sex"] = True
            else:
                flags.append(Flag("applicant_sex_mismatch", "error", f"Form says sex {given}, document says {found}"))
    if applicant.surname or applicant.given_names:
        a_tokens = _tokens(applicant.surname, applicant.given_names)
        d_tokens = _tokens(doc.get("surname"), doc.get("givenNames")) or _tokens(doc.get("nameEn"))
        if applicant.surname and not applicant.given_names:
            d_tokens = _tokens(doc.get("surname")) if doc.get("surname") else d_tokens
        if names_match(a_tokens, d_tokens, name_field_full):
            # A surname on its own says nothing about the given names: the form confirms the names only when it covers them,
            # or the document has none.
            verified["names"] = bool(applicant.given_names) or not _tokens(doc.get("givenNames"))
        else:
            flags.append(Flag("applicant_name_mismatch", "error",
                              f"Form name '{_clip(' '.join(a_tokens), 120)}' does not match the document name "
                              f"'{_clip(' '.join(d_tokens), 120)}'"))
    return flags, verified


def _looks_like_mrz(text: str, mrz_lines: list[str]) -> bool:
    """A line of the machine-readable zone itself, also when the reader dropped or changed its fillers: it is not a second copy."""
    compact = re.sub(r"\s+", "", text)
    if "<" in compact or re.fullmatch(r"[A-Z0-9]{28,}", compact):
        return True
    plain = [m.replace("<", "") for m in mrz_lines]
    return len(compact) >= 10 and any(compact in m or compact.replace("<", "") in m for m in plain)


def _in_mrz_band(ln: dict, mrz_boxes: list[dict] | None) -> bool:
    """The text line sits where an MRZ line was found (same image, its middle inside that line's height): a piece of the MRZ
    the reader split off, however it was read, and never a second copy printed elsewhere on the page."""
    box = ln.get("box") or []
    if not mrz_boxes or not box:
        return False
    try:
        ys = [float(p[1]) for p in box] if isinstance(box[0], (list, tuple)) else [float(box[1]), float(box[3])]
    except (TypeError, ValueError, IndexError):
        return False
    middle = (min(ys) + max(ys)) / 2
    for m in mrz_boxes:
        b = m.get("box") or []
        if len(b) == 4 and m.get("image", 0) == ln.get("image", 0):
            pad = (b[3] - b[1]) * 0.25
            if b[1] - pad <= middle <= b[3] + pad:
                return True
    return False


def _page_values(text_lines: list[dict], mrz_lines: list[str] | None = None, mrz_boxes: list[dict] | None = None) -> dict:
    """Stand-alone values printed on the page: upper-case tokens, and the sex letters found on their own or after a slash.
    Text that is the MRZ itself is left out: by its shape, by being part of the MRZ as read, or by where it sits."""
    tokens: set[str] = set()
    sexes: set[str] = set()
    for ln in text_lines:
        text = str(ln.get("text", "")).upper()
        if _looks_like_mrz(text, mrz_lines or []) or _in_mrz_band(ln, mrz_boxes):
            continue
        tokens.update(t for t in re.split(r"[^A-Z0-9]+", text) if t)
        m = re.fullmatch(r"(?:.*[/\s])?([MF])", text.strip())
        if m:
            sexes.add(m[1])
    return {"tokens": tokens, "sex": sexes}


def number_on_page(number: str | None, tokens: set[str]) -> bool:
    n = re.sub(r"[^A-Z0-9]", "", (number or "").upper())
    return len(n) >= 6 and n in tokens


def _confirm_repaired_number(result: dict, doc: dict, on_page: bool, applicant: Applicant) -> None:
    """A document number repaired by its check digit (a letter read as its look-alike digit, I as 1, O as 0) is only a
    suggestion on its own. When the same number is also printed on the page, or was typed on the application form, a second
    independent source says the same: the repair is then confirmed and the check digit counts as passing."""
    repairs = doc.get("repairedFields") or []
    checks = doc.get("checks") or {}
    if not any(r.startswith("documentNumber:") for r in repairs) or checks.get("document_number") is not False:
        return
    number = re.sub(r"[^A-Z0-9]", "", (doc.get("documentNumber") or "").upper())
    form = re.sub(r"[^A-Z0-9]", "", (applicant.document_number or "").upper())
    source = "the number printed on the page" if on_page else "the application form" if form and form == number else None
    if not source:
        return
    checks["document_number"] = True
    if "valid" in doc:
        doc["valid"] = all(checks.values())
    doc["repairConfirmedBy"] = source
    result["flags"] = [f for f in result["flags"]
                       if not (f["code"] == "mrz_checksum_failed" and f["message"].endswith("document_number"))]
    if all(r.startswith("documentNumber:") for r in repairs):
        for f in result["flags"]:
            if f["code"] == "mrz_field_repaired":
                f["severity"] = "warning"
                f["message"] = ("A look-alike character in the document number was corrected using its check digit ("
                                + ", ".join(repairs) + "), and the corrected number matches " + source + ".")


def _name_field_full(doc: dict, mrz_lines: list[str] | None) -> bool:
    # A name is cut only when it does not fit: the MRZ name line (line 1; line 3 on a three-line card) then has no filler at its end.
    # The line as read is not enough: the parser turns stray letters in the filler run back into fillers, and the name is then
    # short, so any clean-up of the name line means the field was not full.
    name_line = (mrz_lines[2] if len(mrz_lines) == 3 else mrz_lines[0]) if mrz_lines else ""
    name_cleaned = any(str(c).startswith("line") and "removed" in str(c) for c in doc.get("correctedFields") or [])
    return bool(name_line) and not name_line.endswith("<") and not name_cleaned


def _printed_copies(doc: dict, v_status: str, text_lines: list[dict], mrz_lines, mrz_boxes) -> set[str]:
    """Fields the printed part of the page holds with the same value: a second copy in another typeface."""
    page = _page_values(text_lines, mrz_lines, mrz_boxes)
    on_page: set[str] = set()
    if v_status == "match":
        on_page.add("names")
    if doc.get("issuingState") and doc["issuingState"] in page["tokens"]:
        on_page.add("issuingState")
    if doc.get("nationality") and doc["nationality"] in page["tokens"]:
        on_page.add("nationality")
    sex = (doc.get("sex") or "").upper()
    if sex in ("M", "F") and page["sex"] == {sex}:
        on_page.add("sex")
    if number_on_page(doc.get("documentNumber"), page["tokens"]):
        on_page.add("documentNumber")
    return on_page


def _fixed_by_format(doc: dict, corroborated: bool) -> set[str]:
    # Passports and ID cards carry a whole-line check digit that visas do not have: when it passes, the line is not a visa line.
    # Taken only together with other evidence, so a single unconfirmed reading is never accepted on this alone.
    # The format fixes the type only for a letter the format allows: a misread letter (F on a passport line) is not confirmed.
    from .mrz import _TYPE_LETTERS
    checks = doc.get("checks") or {}
    type_letter = (doc.get("typeCode") or "")[:1]
    if (doc.get("format") in ("TD1", "TD2", "TD3") and checks and all(checks.values()) and corroborated
            and type_letter and type_letter in _TYPE_LETTERS.get(doc.get("format"), "")):
        return {"documentType"}
    return set()


def _state_follows_nationality(doc: dict, verified: dict) -> bool:
    """A passport (TD3, every check digit passing) whose issuing state is the nationality the form confirmed. The two codes
    are read from different lines of the MRZ; a misread that turns the issuing state into exactly the confirmed
    nationality is far less likely than a person mistyping it. Stateless, refugee and organisation codes are left out."""
    state, nat, checks = doc.get("issuingState") or "", doc.get("nationality") or "", doc.get("checks") or {}
    return bool(verified.get("nationality") and doc.get("format") == "TD3" and checks and all(checks.values())
                and state and state == nat and not state.startswith("X") and state not in ("UNO", "UNA", "UNK"))


def _field_status(doc: dict, verified: dict, readers: set[str], on_page: set[str], by_format: set[str],
                  confident: bool, repaired: set[str] = frozenset()) -> tuple[dict, list[str]]:
    """How each field without a check digit is confirmed, strongest evidence first, and the ones nothing confirms. A field
    the parser changed (repaired) is not confirmed by the readers' agreement or confidence: they read something else."""
    status: dict[str, str] = {}

    def decide(name: str, by_form: bool) -> bool:
        if by_form:
            status[name] = "confirmed by form"
        elif name in repaired:
            status[name] = "confirmed by printed page" if name in on_page else "unverified"
        elif name in readers:
            status[name] = "both readers agree"
        elif name in on_page:
            status[name] = "confirmed by printed page"
        elif name in by_format:
            status[name] = "fixed by the document format"
        elif confident:
            status[name] = "ocr confident"
        else:
            status[name] = "unverified"
        return status[name] != "unverified"

    checked = [("names", decide("names", verified["names"])), ("nationality", decide("nationality", verified["nationality"])),
               ("sex", decide("sex", verified.get("sex", False))),
               ("issuing state", decide("issuingState", _state_follows_nationality(doc, verified))),
               ("document type", decide("documentType", False))]
    if status.get("issuingState") == "confirmed by form":
        status["issuingState"] = "matches the nationality the form confirms"
    if doc.get("format") in ("MRVA", "MRVB") and doc.get("optionalData"):
        checked.append(("visa optional data", decide("visaOptionalData", False)))       # visa optional data has no check digit
    return status, [n for n, ok in checked if not ok]


def apply_mrz_policy(result: dict, mrz_confidence: float | None, text_lines: list[dict] | None,
                     applicant: Applicant, mrz_lines: list[str] | None = None, agreed: list[str] | None = None,
                     mrz_boxes: list[dict] | None = None) -> None:
    """Add review flags to a parsed MRZ result (mutates it)."""
    doc = result["document"]
    flags: list[Flag] = []
    name_field_full = _name_field_full(doc, mrz_lines)
    a_flags, verified = compare_applicant(doc, applicant, name_field_full)
    flags += a_flags

    v_status, printed = visual_name_status(doc.get("surname", ""), doc.get("givenNames", ""), text_lines or [],
                                           name_field_full=name_field_full)
    if verified["names"] or v_status == "match":
        # Letters taken out of the MRZ name as misread fillers: the name as cleaned is the one on the form or on the page.
        for f in result.get("flags") or []:
            if f.get("code") == "mrz_name_letters_removed" and f.get("severity") == "error":
                f["severity"] = "warning"
                f["message"] = ("Stray letters were removed from the MRZ name as misread fillers; the name as cleaned matches "
                                + ("the application form." if verified["names"] else "the name printed on the page."))
    if v_status == "mismatch":
        # When two independent readers read the same MRZ name, a near miss on the printed page is more likely a misread of the
        # page (small or decorative print) than of the MRZ: it is reported, and does not force a review.
        flags.append(Flag("name_differs_from_visual_zone", "warning" if "names" in set(agreed or []) else "error",
                          f"MRZ name '{doc.get('surname', '')} {doc.get('givenNames', '')}' differs from the name printed on "
                          f"the page ('{printed}'). One of them was probably misread. Check the document."))

    thr = config.min_confidence_unprotected()
    confident = mrz_confidence is not None and mrz_confidence >= thr
    # Evidence for a field no check digit covers, strongest first.
    readers = set(agreed or [])     # two independent readers gave the same value, in readings that both pass every check digit
    on_page = _printed_copies(doc, v_status, text_lines or [], mrz_lines, mrz_boxes)
    _confirm_repaired_number(result, doc, "documentNumber" in on_page, applicant)
    # The applicant's form is evidence from outside the image: a name or nationality it confirms corroborates the reading
    # as well as a second reader or the printed page does.
    by_format = _fixed_by_format(doc, bool(readers or on_page or verified["names"] or verified["nationality"]))
    repaired = {c.split(":", 1)[0] for c in doc.get("correctedFields") or []
                if str(c).startswith(("issuingState:", "nationality:"))}
    status, unverified = _field_status(doc, verified, readers, on_page, by_format, confident, repaired)
    result["fieldStatus"] = status
    result["confidence"] = {"mrz": mrz_confidence}
    agreed_or_printed = readers | on_page      # used below for the document number

    # Characters the check digit cannot tell apart (1/L, 6/G, ...): a document number containing them can be wrong silently.
    number = re.sub(r"[^A-Z0-9]", "", (doc.get("documentNumber") or "").upper())
    form_number = re.sub(r"[^A-Z0-9]", "", (applicant.document_number or "").upper())
    if re.search(r"[1L6G]", number) and not confident and "documentNumber" not in agreed_or_printed and form_number != number:
        flags.append(Flag("document_number_ambiguous_characters", "error",
                          "The document number contains characters the check digit cannot tell apart (1/L, 6/G). "
                          "Confirm it against the document or enter it on the form."))

    if unverified:
        how = ("OCR confidence is not available for this reading" if mrz_confidence is None
               else f"OCR confidence {mrz_confidence:.2f} is below {thr:.2f}")
        flags.append(Flag("unprotected_fields_unverified", "error",
                          f"No check digit protects: {', '.join(unverified)}. {how}, and nothing else confirms them. "
                          "A person must check these fields against the document."))
    result["flags"] += [f.to_dict() for f in flags]
    result["needsReview"] = any(f["severity"] == "error" for f in result["flags"])
