"""Conformance of a read MRZ with ICAO Doc 9303 (eighth edition, Parts 3 to 7): the structural rules a machine readable
zone must follow, checked on the lines as read and parsed (app/mrz.py does the reading and the check digits).

    Part 3  character set (A-Z, 0-9, <), check digits (weights 7-3-1, A=10 ... Z=35, < = 0), dates (YYMMDD), sex (M, F,
            X, <), names (primary and secondary identifiers, "<<" between them, truncation), state codes
    Part 4  TD3 passports (2 x 44)       Part 5  TD1 cards (3 x 30)       Part 6  TD2 cards (2 x 36)
    Part 7  MRV-A visas (2 x 44) and MRV-B visas (2 x 36)

Each rule that fails gives an issue with the Part it comes from. "error" issues mean the zone cannot be a correct ICAO MRZ
as read (a misread, or a document that does not conform), so the result goes to review; "info" issues are allowed by the
standard but worth knowing (a truncated name, an unknown day of birth).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .countries import COUNTRIES

FORMATS = {  # format: (lines, length, document-code first letters allowed)
    "TD3": (2, 44, "P"),
    "TD2": (2, 36, "ACI"),
    "TD1": (3, 30, "ACI"),
    "MRVA": (2, 44, "V"),
    "MRVB": (2, 36, "V"),
}
SEX = {"M", "F", "X", "<"}
CHARSET = re.compile(r"^[A-Z0-9<]*$")


@dataclass
class Issue:
    rule: str
    part: str
    severity: str
    message: str

    def to_dict(self) -> dict:
        return {"rule": self.rule, "part": self.part, "severity": self.severity, "message": self.message}


def _date_ok(yymmdd: str, unknown_allowed: bool) -> tuple[bool, bool]:
    """(valid, partly unknown). Doc 9303 Part 3: an unknown day or month of birth is written as '<<'."""
    if re.fullmatch(r"\d{6}", yymmdd):
        mm, dd = int(yymmdd[2:4]), int(yymmdd[4:6])
        return 1 <= mm <= 12 and 1 <= dd <= 31, False
    if unknown_allowed and re.fullmatch(r"\d{2}(\d{2}|<<)(\d{2}|<<)", yymmdd) and not (yymmdd[2:4] == "<<" and yymmdd[4:6] != "<<"):
        month = yymmdd[2:4]
        return month == "<<" or 1 <= int(month) <= 12, True
    return False, False


def _fields(fmt: str, lines: list[str]) -> dict:
    """The raw positions of the fields every format has (Doc 9303 Parts 4 to 7)."""
    if fmt == "TD1":
        l1, l2, l3 = lines
        return {"code": l1[0:2], "state": l1[2:5], "nationality": l2[15:18], "birth": l2[0:6], "sex": l2[7],
                "expiry": l2[8:14], "names": l3}
    l1, l2 = lines
    return {"code": l1[0:2], "state": l1[2:5], "nationality": l2[10:13], "birth": l2[13:19], "sex": l2[20],
            "expiry": l2[21:27], "names": l1[5:]}


def check(fmt: str, lines: list[str]) -> list[Issue]:
    """Every Doc 9303 rule the zone breaks, as read."""
    out: list[Issue] = []
    if fmt not in FORMATS:
        return [Issue("format", "Part 3", "error", f"{fmt} is not an ICAO 9303 format")]
    count, length, letters = FORMATS[fmt]
    if len(lines) != count:
        return [Issue("line_count", "Parts 4-7", "error", f"{fmt} has {count} lines, {len(lines)} were read")]
    for i, line in enumerate(lines, 1):
        if len(line) != length:
            out.append(Issue("line_length", "Parts 4-7", "error", f"line {i} has {len(line)} characters, {fmt} needs {length}"))
        if not CHARSET.match(line):
            bad = sorted(set(re.sub(r"[A-Z0-9<]", "", line)))
            out.append(Issue("character_set", "Part 3", "error", f"line {i} has characters outside A-Z, 0-9 and <: {''.join(bad)}"))
    if out:
        return out
    f = _fields(fmt, lines)
    if f["code"][0] not in letters:
        out.append(Issue("document_code", "Parts 4-7", "error",
                         f"a {fmt} document code starts with {' or '.join(letters)}, not {f['code'][0]}"))
    for key, label in (("state", "issuing state"), ("nationality", "nationality")):
        code = f[key].rstrip("<")
        if code not in COUNTRIES:
            out.append(Issue(f"{key}_code", "Part 3", "error", f"{label} '{f[key]}' is not an ICAO or ISO 3166 code"))
    if f["sex"] not in SEX:
        out.append(Issue("sex", "Part 3", "error", f"sex must be M, F, X or <, not '{f['sex']}'"))
    ok, unknown = _date_ok(f["birth"], unknown_allowed=True)
    if not ok:
        out.append(Issue("birth_date", "Part 3", "error", f"date of birth '{f['birth']}' is not a valid YYMMDD date"))
    elif unknown:
        out.append(Issue("birth_date_partly_unknown", "Part 3", "info",
                         "the day or month of birth is unknown on the document ('<<'), as Doc 9303 allows"))
    if not _date_ok(f["expiry"], unknown_allowed=False)[0]:
        out.append(Issue("expiry_date", "Part 3", "error", f"date of expiry '{f['expiry']}' is not a valid YYMMDD date"))
    out += _name_issues(f["names"])
    return out


def _name_issues(field: str) -> list[Issue]:
    out: list[Issue] = []
    if not field or field.startswith("<"):
        out.append(Issue("name_primary", "Part 3", "error", "the name field must start with the primary identifier"))
    body = field.rstrip("<")
    if "<<<" in body:
        out.append(Issue("name_fillers", "Part 3", "error",
                         "more than two fillers inside the name: the name field is misread or not ICAO conformant"))
    if field and not field.endswith("<"):
        out.append(Issue("name_truncated", "Part 3", "info",
                         "the name fills the whole field, so it may be truncated (Doc 9303 Part 3 truncation)"))
    return out


def summary(fmt: str, lines: list[str]) -> dict:
    """The block a result carries: whether the zone conforms, and why not."""
    issues = check(fmt, lines)
    return {"edition": "Doc 9303, eighth edition (2021)", "conforms": not any(i.severity == "error" for i in issues),
            "issues": [i.to_dict() for i in issues]}
