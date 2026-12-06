"""Fields printed on a passport data page or a visa sticker that the MRZ does not carry (compliance matrix 1.1 and 1.2):

    passport   issue date, place of issue, issuing authority, place of birth, mother's name, address, profession, the
               holder's name in Arabic, the printed expiry date. A value printed in English and Arabic is split into the
               field (Latin script) and the same field with "Arabic" at the end (placeOfBirth, placeOfBirthArabic)
    visa       issue date, place of issue, valid from, visa type, number of entries, duration of stay

They are found by their printed labels (ICAO 9303 part 4 asks for labels in the issuing state's language and in English,
French or Spanish; Arab states print Arabic too), in the page text the readers already produced. Nothing printed here has a
check digit, so these values are never used to accept a document: they are returned under "printed" with
"reviewRequired": true and the flag printed_fields_unverified, and the MRZ's own decision stands. Plain checks catch the
worst misreads: an issue date after today, after the expiry or before the birth date, a validity that is not a whole
number of years, and a printed expiry that differs from the MRZ's.

PRINTED_FIELDS_REQUIRED lists the fields the programme requires (for example issueDate,placeOfIssue). A required field that
is not found sends the result to review (flag printed_field_missing). Empty by default: the programme has not decided yet.
"""
from __future__ import annotations

import re
from datetime import date

from . import config
from .permits import _Page, _plain, parse_date
from .textutil import has_arabic, normalize_arabic

# Labels, matched on lower-case text with accents removed and Arabic letter forms unified (permits._plain).
LABELS = {
    "issueDate": r"date of issue|issue date|date d.?emission|date de delivrance|date de deliv|fecha de expedicion"
                 r"|fecha de emision|data de emissao|data di rilascio|ausstellungsdatum|datum van afgifte|data wydania"
                 r"|datum vydani|verilis tarihi|تاريخ الاصدار|تاريخ اصدار|تاريخ الاصدا|date issued",
    "placeOfIssue": r"place of issue|lieu de delivrance|lugar de expedicion|local de emissao|luogo di rilascio"
                    r"|ausstellungsort|مكان الاصدار|محل الاصدار|issued in|delivre a|issuing post|issuing office",
    "authority": r"\bauthority\b|autorite|autoridad|behorde|issuing authority|جهه الاصدار|جهة الاصدار|سلطه الاصدار|مصدر الجواز",
    "expiryDate": r"date of expiry|expiry date|expiration date|date d.?expiration|fecha de caducidad|fecha de vencimiento"
                  r"|gultig bis|data di scadenza|تاريخ الانتهاء|تاريخ انتهاء|valid until|until|jusqu.?au",
    "validFrom": r"valid from|valable a partir|valido desde|\bfrom\b|\bdu\b",
    "visaType": r"type of visa|type de visa|visa type|tipo de visado|visumtyp|visa class|\bcategory\b|نوع التاشيره",
    "entries": r"number of entries|nombre d.?entrees|numero de entradas|anzahl der einreisen|\bentries\b|عدد مرات الدخول",
    "durationOfStay": r"duration of stay|duree du sejour|duracion de la estancia|dauer des aufenthalts|\bdays\b|مده الاقامه",
    "nameArabic": r"^الاسم\b|الاسم الكامل|اسم حامل",
    "placeOfBirth": r"place of birth|lieu de naissance|lugar de nacimiento|مكان الولاده|مكان الميلاد|محل الولاده|محل الميلاد",
    "motherName": r"mother.?s name|name of mother|nom de la mere|اسم الام",
    "address": r"\baddress\b|\badresse\b|العنوان|محل الاقامه",
    "profession": r"\bprofession\b|\boccupation\b|المهنه",
    "issuedOn": r"^(?:on|le)\s*(?:/\s*(?:on|le))?\s*:?$",   # Schengen: "ISSUED IN <place>" then "ON / LE <date>"
}
_ANY = re.compile("|".join(f"(?:{p})" for p in LABELS.values()) + r"|surname|given name|nationality|date of birth|sex\b"
                  r"|passport no|personal no|place of birth|signature")
# Arabic words that are titles, not names (state, ministry and document names)
_NOT_A_NAME = re.compile(r"المملكه|الجمهوريه|دوله|سلطنه|مملكه|وزاره|جواز|سفر|الامارات|العربيه|المتحده|الهاشميه|الداخليه"
                         r"|الخارجيه|تاشيره|اقامه|الاسم|اللقب|الجنسيه|تاريخ|مكان|الميلاد|الاصدار|الانتهاء|رقم|نوع|ذكر|انثى")
_ENTRIES = {"mult": "multiple", "multi": "multiple", "multiple": "multiple", "m": "multiple", "1": "1", "2": "2",
            "single": "1", "one": "1", "double": "2", "متعدده": "multiple", "سفره واحده": "1", "واحده": "1"}


class _VizPage(_Page):
    def __init__(self, lines: list[dict]) -> None:
        super().__init__(lines)
        self.labels = [l for l in self.lines if _ANY.search(l["_p"])]

    def label(self, field: str) -> list[dict]:
        return [l for l in self.lines if re.search(LABELS[field], l["_p"])]

    def value(self, field: str, accept):
        """The label's own line first (text after the label: "Date of issue 12 JAN 2020"), then text below or beside it."""
        for label in self.label(field):
            m = re.search(LABELS[field], label["_p"])
            rest = label["_p"][m.end():] if m else ""
            rest = re.sub(r"^[\s:/.\-|]+", "", rest)
            if rest:
                got = accept(rest)
                if got:
                    return got, label
            for text, line in self.near(label):
                got = accept(text)
                if got:
                    return got, line
        return None


def _text_value(text: str) -> str | None:
    t = re.sub(r"\s+", " ", str(text)).strip(" :/-|")
    if len(t) < 2 or len(t) > 60 or _ANY.search(_plain(t)) or re.fullmatch(r"[\d\W]+", t):
        return None
    return t.upper() if not has_arabic(t) else t


_ARABIC_WORD = re.compile(r"[\u0621-\u065f\u0670-\u06d3]+")


def _latin_part(text: str) -> str | None:
    """The Latin-script part of a value printed in two scripts ("JERUSALEM القدس" -> "JERUSALEM")."""
    t = re.sub(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]+", " ", str(text))
    t = re.sub(r"\s+", " ", t).strip(" :/-|.,")
    if not re.search(r"[A-Za-z]{2}", t):
        return None
    return _text_value(t)


def _arabic_part(text: str) -> str | None:
    """The Arabic part of a value printed in two scripts ("JERUSALEM القدس" -> "القدس"); never a label."""
    t = " ".join(_ARABIC_WORD.findall(str(text))).strip()           # as printed; normalised only to compare
    plain = normalize_arabic(t).replace("ة", "ه")
    if not t or len(t) > 60 or _ANY.search(_plain(t)) or _NOT_A_VALUE.search(plain):
        return None
    return t


# Arabic words that are labels or titles on a data page, never a value of their own
_NOT_A_VALUE = re.compile(r"^(?:جواز(?: سفر)?|سفر|الاسم|اللقب|الجنسيه|الجنس|ذكر|انثى|النوع|الرمز|رمز الدوله|رقم الجواز|تاريخ\b.*"
                          r"|مكان\b.*|المملكه\b.*|الجمهوريه\b.*|دوله\b.*)$")


def _entries(text: str) -> str | None:
    t = _plain(text).strip(" :.")
    if t in _ENTRIES:
        return _ENTRIES[t]
    m = re.search(r"\b(mult\w*|single|double|[12])\b", t)
    return _ENTRIES.get(m[1][:4] if m[1].startswith("mult") else m[1]) if m else None


def _days(text: str) -> str | None:
    m = re.fullmatch(r"\s*(\d{1,3})\s*(?:days?|jours?|dias?|tage)?\s*", _plain(text))
    return m[1] if m else None


def _arabic_name(page: _VizPage) -> tuple[str, dict] | None:
    """The holder's name in Arabic: the value of an Arabic name label, else the line of two or more Arabic words that is
    not a title and is nearest the top of the personal details."""
    labelled = page.value("nameArabic", lambda t: t.strip() if has_arabic(t) and _is_arabic_name(t) else None)
    if labelled:
        return labelled
    candidates = [l for l in page.lines if _is_arabic_name(str(l["text"])) and l not in page.labels]
    if not candidates:
        return None
    best = min(candidates, key=lambda l: l["_b"][1])
    return str(best["text"]).strip(), best


def _is_arabic_name(text: str) -> bool:
    t = normalize_arabic(str(text)).replace("ة", "ه").strip(" :")
    words = t.split()
    return (2 <= len(words) <= 7 and all(re.fullmatch(r"[\u0621-\u064a]+", w) for w in words)
            and not _NOT_A_NAME.search(t))


def _years_apart(a: str, b: str) -> float:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days / 365.25


def read(text_lines: list[dict] | None, document: dict, today: date | None = None) -> dict:
    """The printed fields of one MRZ document, with their checks. Always returns a block (status "not_read" when there is
    no page text to read them from)."""
    today = today or date.today()
    kind = document.get("kind")
    required = config.printed_fields_required()
    out: dict = {"fields": {}, "confidence": {}, "reviewRequired": True, "flags": []}
    if not text_lines:
        out["status"] = "not_read"           # the quick path read the MRZ only; flagged only when a field is required
        _required(out, required)
        return out
    page = _VizPage([l for l in text_lines if isinstance(l, dict)][:config.max_text_lines()])
    fields, conf = out["fields"], out["confidence"]

    def put(name: str, found) -> None:
        if found:
            fields[name] = found[0]
            conf[name] = round(float(found[1].get("score") or 0.0), 3)

    us_visa = kind == "visa" and document.get("issuingState") == "USA"
    put("issueDate", page.value("issueDate", lambda t: parse_date(t, us_visa and "/" in t)))
    put("placeOfIssue", page.value("placeOfIssue", _text_value))
    put("printedExpiryDate", page.value("expiryDate", lambda t: parse_date(t, us_visa and "/" in t)))
    if kind == "visa":
        put("validFrom", page.value("validFrom", lambda t: parse_date(t, us_visa and "/" in t)))
        put("visaType", page.value("visaType", lambda t: (re.fullmatch(r"\s*([A-Za-z]{1,3}\d{0,2}(?:[-/][A-Za-z0-9]{1,3})?|[A-Za-z]+)\s*", t)
                                                          or [None, None])[1]))
        put("entries", page.value("entries", _entries))
        put("durationOfStay", page.value("durationOfStay", _days))
        if "issueDate" not in fields:
            # Schengen stickers print "ISSUED IN <place> ON <date>": the date has its own short label, or sits beside the place.
            put("issueDate", page.value("issuedOn", lambda t: parse_date(t)) or page.value("placeOfIssue", lambda t: parse_date(t)))
    else:
        fields.pop("placeOfIssue", None)                        # read again below, split by script
        conf.pop("placeOfIssue", None)
        for field in ("placeOfIssue", "authority", "placeOfBirth", "motherName", "address", "profession"):
            put(field, page.value(field, _latin_part))
            put(field + "Arabic", page.value(field, _arabic_part))
        put("nameArabic", _arabic_name(page))
    _check(out, document, today)
    _required(out, required)
    found = [k for k in fields if k != "printedExpiryDate"]
    out["status"] = "read" if found else "none_found"
    if found:
        out["flags"].append({"code": "printed_fields_unverified", "severity": "warning",
                             "message": "Fields outside the MRZ (" + ", ".join(sorted(found)) + ") come from the printed page and "
                                        "have no check digit: a person confirms them."})
    return out


def _check(out: dict, document: dict, today: date) -> None:
    f, flags = out["fields"], out["flags"]
    issue, expiry, birth = f.get("issueDate"), document.get("expiryDate"), document.get("birthDate")
    if issue:
        problem = None
        if issue > today.isoformat():
            problem = "after today"
        elif expiry and issue >= expiry:
            problem = "not before the expiry date"
        elif birth and issue < birth:
            problem = "before the date of birth"
        if problem:
            flags.append({"code": "issue_date_implausible", "severity": "warning",
                          "message": f"The printed issue date is {problem}: it was probably misread."})
            f.pop("issueDate")
            out["confidence"].pop("issueDate", None)
        elif expiry and document.get("kind") == "passport":
            years = _years_apart(issue, expiry)
            if abs(years - round(years)) > 0.12 or not 1 <= round(years) <= 10:
                flags.append({"code": "issue_date_unusual", "severity": "warning",
                              "message": f"The passport is valid for {years:.1f} years from the printed issue date; most are "
                                         "valid for a whole number of years. Check the issue date."})
    printed = f.get("printedExpiryDate")
    if printed and expiry and printed != expiry:
        flags.append({"code": "printed_expiry_differs", "severity": "warning",
                      "message": "The expiry date printed on the page differs from the MRZ's: the MRZ's is kept. Check the page."})


def _required(out: dict, required: list[str]) -> None:
    missing = [name for name in required if name not in out["fields"]]
    if missing:
        out["flags"].append({"code": "printed_field_missing", "severity": "error",
                             "message": "Required printed fields not found: " + ", ".join(missing)})
