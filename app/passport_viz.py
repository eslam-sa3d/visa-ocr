"""Fields printed on a passport data page or a visa sticker that the MRZ does not carry (compliance matrix 1.1 and 1.2):

    passport   issue date, place of issue, issuing authority, place of birth, mother's and father's names, address,
               profession, the family name in Arabic, the
               holder's name in Arabic, military status (Arabic), national number, the printed expiry date. A value printed in English and Arabic is split into the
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

from . import arabic_fix, config, page_frame
from .permits import _Page, _plain, parse_date
from .textutil import has_arabic, normalize_arabic, to_ascii_digits

# Labels, matched on lower-case text with accents removed and Arabic letter forms unified (permits._plain).
LABELS = {
    "issueDate": r"date of issue|issue date|date d.?emission|date de delivrance|date de deliv|fecha de expedicion"
                 r"|fecha de emision|data de emissao|data di rilascio|ausstellungsdatum|datum van afgifte|data wydania"
                 r"|datum vydani|verilis tarihi|تاريخ الاصدار|تاريخ اصدار|تاريخ الاصدا|date issued",
    "placeOfIssue": r"place of issue|lieu de delivrance|lugar de expedicion|local de emissao|luogo di rilascio"
                    r"|ausstellungsort|مكان الاصدار|محل الاصدار|issued in|delivre a|issuing post",
    "authority": r"\bauthority\b|autorite|autoridad|behorde|issuing authority|issuing office|issued by|delivre par|جهه الاصدار|جهة الاصدار|سلطه الاصدار|جهه اصدار"
                 r"|اصدار الجواز|مصدر الجواز|مكتب الاصدار",
    "expiryDate": r"date of expiry|expiry date|expiration date|date d.?expiration|fecha de caducidad|fecha de vencimiento"
                  r"|gultig bis|data di scadenza|تاريخ الانتهاء|تاريخ انتهاء|valid until|until|jusqu.?au",
    "validFrom": r"valid from|valable a partir|valido desde|\bfrom\b|\bdu\b",
    "visaType": r"type of visa|type de visa|visa type|tipo de visado|visumtyp|visa class|\bcategory\b|نوع التاشيره",
    "entries": r"number of entries|nombre d.?entrees|numero de entradas|anzahl der einreisen|\bentries\b|عدد مرات الدخول",
    "durationOfStay": r"duration of stay|duree du sejour|duracion de la estancia|dauer des aufenthalts|\bdays\b|مده الاقامه",
    "nameArabic": r"^الاسم\b|الاسم الكامل|اسم حامل",
    "placeOfBirth": r"place of birth|lieu de naissance|lugar de nacimiento|مكان الولاده|مكان الميلاد|محل الولاده|محل الميلاد"
                    r"|مكان وتاريخ الولاده|مكان وتاريخ الميلاد|مكان الازدياد|محل الازدياد",
    "motherName": r"mother.?s name|name of mother|nom de la mere|اسم الام|اسم الوالده",
    "fatherName": r"father.?s name|name of father|nom du pere|اسم الاب|اسم الوالد\b",
    "surnameArabic": r"^(?:اللقب|الشهره|اسم العائله|الكنيه)\b",
    "address": r"\baddress\b|\badresse\b|\bdomicile\b|العنوان|محل الاقامه|محل السكن|مكان الاقامه",
    "profession": r"\bprofession\b|\boccupation\b|المهنه|الوظيفه",
    "militaryStatus": r"الموقف التجنيدي|الموقف التجنيدى|الموقف من التجنيد|military status",
    "nationalNumber": r"الرقم القومي|الرقم القومى|الرقم الوطني|الرقم المدني|الرقم الشخصي|رقم الهويه|رقم البطاقه الوطنيه"
                      r"|national (?:id|no|number)|personal (?:no|number)|civil (?:id|no|number)|numero national|n.? national",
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

    def value(self, field: str, accept, single_lines: bool = False):
        """The label's own line first (text after the label: "Date of issue 12 JAN 2020"), then text below or beside it.
        single_lines: never a row joined from several pieces (Arabic reads right to left, the join goes left to right)."""
        for label in self.label(field):
            m = re.search(LABELS[field], label["_p"])
            rest = label["_p"][m.end():] if m else ""
            rest = re.sub(r"^[\s:/.\-|]+", "", rest)
            if rest:
                # the same text as printed (the matching text has its letter forms unified)
                orig = str(label["text"])
                for i in range(len(orig)):
                    if re.sub(r"^[\s:/.\-|]+", "", _plain(orig[i:])) == rest:
                        rest = re.sub(r"^[\s:/.\-|]+", "", orig[i:])
                        break
                got = accept(rest)
                if got:
                    return got, label
            for text, line in self.near(label):
                if single_lines and line is not label and text != str(line["text"]):
                    continue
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


# Label and title words of Arab data pages (letter forms unified). A value whose word is one of these, or a misread of one
# ("العيلاد" for "الميلاد"), is a label read as a value and is dropped.
_LABEL_WORDS = set("""جواز الجواز سفر الاسم اسم اللقب تاريخ الميلاد الولاده محل مكان الاصدار اصدار الانتهاء المهنه الوظيفه
الجنسيه الجنس النوع جهه سلطه العنوان الام رقم الرقم القومي الوطني الدوله الرمز الموقف التجنيدي التجنيد جمهوريه المملكه
الاردنيه الهاشميه العربيه البلد الاب الوالد الوالده المدني الشخصي الهويه السكن الاقامه الشهره العائله الكنيه مكتب
البطاقه الوطنيه الازدياد""".split())


def _ar_plain(word: str) -> str:
    return normalize_arabic(word).replace("ة", "ه").replace("ى", "ي").replace("إ", "ا").replace("أ", "ا")


_FIELD_LABEL_WORDS = ("الميلاد", "الولاده", "العنوان", "الاصدار", "الانتهاء", "الوظيفه", "التجنيد", "الاقامه",
                      "الجنسيه", "الصلاحيه", "الشخصيه")


def _is_label_word(word: str) -> bool:
    from difflib import SequenceMatcher
    w = _ar_plain(word)
    if w in _LABEL_WORDS:
        return True
    # a misread label ("العبلاد" for "الميلاد", "لعدوان" for "العنوان") is compared only with the words that start a
    # field: the state's name ("العربيه", "الهاشميه") and other words that are also names or places are left out, so
    # "الغربيه", "الهاشمي" or "القاهره" stay values
    return len(w) >= 6 and any(abs(len(l) - len(w)) <= 1 and (
        SequenceMatcher(None, w, l).ratio() >= 0.85 or (w[-3:] == l[-3:] and SequenceMatcher(None, w, l).ratio() >= 0.7))
        for l in _FIELD_LABEL_WORDS)


_DATE_ANYWHERE = re.compile(r"\b\d{1,2}\s*[/.\-]?\s*[A-Za-z\u0400-\u04ff]{3,9}\.?(?:/[A-Za-z]{3,9})?\s*[/.\-]?\s*\d{2,4}\b"
                            r"|\b\d{1,2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{2,4}\b")


def _latin_part(text: str) -> str | None:
    """The Latin-script part of a value printed in two scripts ("JERUSALEM القدس" -> "JERUSALEM"). Dates and numbers that
    a reader joined from the next column ("08/02/1992 GIZA") are left out."""
    # a date ("22 TPA/MAY 23", "08/02/1992") is taken out whole: its month is never a place or an authority
    t = _DATE_ANYWHERE.sub(" ", str(text))
    t = re.sub(r"[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]+", " ", t)
    t = " ".join(w for w in t.split() if not re.search(r"\d", w))
    if re.fullmatch(r"[^/]+/[^/]+", t.strip()):
        # printed in two languages, the state's own then English ("ХЕРСОНСЬКА ОБЛ./UKR", "УКРАЇНА/UKRAINE"): English only
        t = t.split("/")[1]
    t = re.sub(r"\s+", " ", t).strip(" :/-|.,")
    if not re.search(r"[A-Za-z]{2}", t):
        return None
    return _text_value(t)


def _arabic_part(text: str) -> str | None:
    """The Arabic part of a value printed in two scripts ("JERUSALEM القدس" -> "القدس"); never a label."""
    t = " ".join(_ARABIC_WORD.findall(str(text))).strip()           # as printed; normalised only to compare
    plain = normalize_arabic(t).replace("ة", "ه")
    if not t or len(t) > 60 or _ANY.search(_plain(t)) or _NOT_A_VALUE.search(plain) or any(_is_label_word(w) for w in t.split()):
        return None
    return t


def _digits(text: str) -> str | None:
    """A number such as the Egyptian national number (14 digits), Arabic-Indic digits included."""
    m = re.fullmatch(r"\s*:?\s*(\d{6,20})\s*", to_ascii_digits(str(text)).replace(" ", ""))
    return m[1] if m else None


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


def _arabic_name(page: _VizPage, document: dict | None = None) -> tuple[str, dict] | None:
    """The holder's name in Arabic. A line that holds at least half of the MRZ name's words (compared by their sounds,
    app/arabic_fix.py) is taken first. Otherwise, when the page prints the Latin name, the Arabic name is the
    name-like Arabic line nearest to it, above it first: that is where every Arab data page prints it, and it keeps away
    from the state's name on a stamp or a cover. Otherwise the value of an Arabic name label, else the name-like line
    nearest the top of the personal details."""
    candidates = [l for l in page.lines if _is_arabic_name(str(l["text"])) and l not in page.labels]
    words = set(re.findall(r"[A-Z]+", f"{(document or {}).get('surname', '')} {(document or {}).get('givenNames', '')}".upper()))
    latin = [l for l in page.lines if len(words) >= 2
             and len(words & set(re.findall(r"[A-Z]+", str(l["text"]).upper()))) >= min(2, len(words))]
    # The MRZ name is the best evidence: a line that holds most of its words (by their sounds) is the Arabic name, wherever
    # it is printed. Position decides only between lines the MRZ cannot tell apart.
    d = document or {}
    mrz_backed = False
    if candidates and (d.get("surname") or d.get("givenNames")):
        def mrz_share(l):
            c = arabic_fix.check_name(str(l["text"]), d.get("surname", ""), d.get("givenNames", ""))
            return c["matched"] / max(1, c["of"])
        shares = {id(l): mrz_share(l) for l in candidates}
        top = max(shares.values())
        mrz_backed = top >= 0.5
        if mrz_backed:
            candidates = [l for l in candidates if shares[id(l)] >= top - 1e-9]
            if len(candidates) == 1 or not latin:
                best = min(candidates, key=lambda l: l["_b"][1])
                return str(best["text"]).strip(), best
    if latin and candidates:
        anchor = latin[0]["_b"]
        h = max(anchor[3] - anchor[1], page.h)

        def distance(l):
            y = l["_b"][1]
            return (anchor[1] - y) if y <= anchor[1] else 1.5 * (y - anchor[1])     # above the Latin name first
        near = [l for l in candidates if distance(l) <= 4 * h]
        if near:
            best = min(near, key=distance)
            return str(best["text"]).strip(), best
        if mrz_backed:
            best = min(candidates, key=distance)
            return str(best["text"]).strip(), best
        return None     # the name was not read near the Latin name: a line further away is a stamp or a heading
    labelled = page.value("nameArabic", lambda t: t.strip() if has_arabic(t) and _is_arabic_name(t) else None, single_lines=True)
    if labelled:
        return labelled
    if not candidates:
        return None
    best = min(candidates, key=lambda l: l["_b"][1])
    return str(best["text"]).strip(), best


def _is_arabic_name(text: str) -> bool:
    if len(re.findall(r"[\u064b-\u0652]", str(text))) >= 2:
        return False    # printed names carry no vowel marks; marks come from reading a stamp or a seal
    t = normalize_arabic(str(text)).replace("ة", "ه").strip(" :")
    words = t.split()
    return (2 <= len(words) <= 7 and all(re.fullmatch(r"[\u0621-\u064a]+", w) for w in words)
            and not _NOT_A_NAME.search(t) and not any(_is_label_word(w) for w in words))


def _years_apart(a: str, b: str) -> float:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days / 365.25


def _accept_for(field: str):
    if field == "nameArabic":
        return lambda t: str(t).strip() if has_arabic(t) and _is_arabic_name(t) else None
    if field == "nationalNumber":
        return _digits
    return _arabic_part if field.endswith("Arabic") else _latin_part


def _from_layout(page: "_VizPage", frame, region, accept):
    """The value printed in a state's spot for a field: the lines whose middle lies in it, top first, right to left."""
    if frame is None or not region:
        return None
    inside = [l for l in page.lines if l not in page.labels and page_frame.inside(frame, l, region)]
    for line in sorted(inside, key=lambda l: (round(l["_b"][1] / max(page.h, 1.0)), -l["_b"][0])):
        got = accept(str(line["text"]))
        if got:
            return got, line
    return None


def read(text_lines: list[dict] | None, document: dict, today: date | None = None,
         mrz_lines: list[str] | None = None) -> dict:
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

    found_in: dict = {}

    def put(name: str, found) -> None:
        if found:
            fields[name] = found[0]
            found_in[name] = found[1]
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
        # Where the state prints each field (config/passport_layouts.json), measured from the MRZ, comes first; the labels
        # are the way when the state's layout is not known or the spot holds nothing that fits.
        layout = page_frame.layout_for(document.get("issuingState", ""))
        frame = page_frame.find_frame(text_lines, mrz_lines) if layout else None
        if frame is not None:
            out["_regions"] = {f: (frame.image, frame.region_px(r)) for f, r in layout.items()}
            out["layout"] = document.get("issuingState")

        def placed(field):
            return _from_layout(page, frame, layout.get(field), _accept_for(field))
        for field in ("placeOfIssue", "authority", "placeOfBirth", "motherName", "fatherName", "address", "profession"):
            put(field, placed(field) or page.value(field, _latin_part))
            put(field + "Arabic", placed(field + "Arabic") or page.value(field, _arabic_part, single_lines=True))
        put("militaryStatusArabic", placed("militaryStatusArabic") or page.value("militaryStatus", _arabic_part, single_lines=True))
        put("surnameArabic", placed("surnameArabic") or page.value("surnameArabic", _arabic_part, single_lines=True))
        put("nationalNumber", placed("nationalNumber") or page.value("nationalNumber", _digits))
        put("nameArabic", placed("nameArabic") or _arabic_name(page, document))
    if kind != "visa":
        _dates_on_one_row(page, fields, conf)
        sources = {k: found_in[k] for k in fields if k.endswith("Arabic") and k in found_in}
        if sources:
            out["_sources"] = sources               # the lines the Arabic values came from, for a second reading (pipeline)
        corrected, name_flags = arabic_fix.apply(fields, document)
        if corrected:
            out["corrected"] = corrected
        out["flags"].extend(name_flags)
    _check(out, document, today)
    _required(out, required)
    found = [k for k in fields if k != "printedExpiryDate"]
    out["status"] = "read" if found else "none_found"
    if found:
        out["flags"].append({"code": "printed_fields_unverified", "severity": "warning",
                             "message": "Fields outside the MRZ (" + ", ".join(sorted(found)) + ") come from the printed page and "
                                        "have no check digit: a person confirms them."})
    return out


_DATE = re.compile(r"\d{1,2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\.?\s+\d{2,4}")


def _dates_on_one_row(page: _VizPage, fields: dict, conf: dict) -> None:
    """Many pages print "Date of issue   Date of expiry" as one row of labels over one row of two dates; a reader returns
    each row as one line. The dates then go to the labels in the order the labels are printed."""
    for label in page.lines:
        mi, me = re.search(LABELS["issueDate"], label["_p"]), re.search(LABELS["expiryDate"], label["_p"])
        if not (mi and me):
            continue
        for text, line in page.near(label):
            found = [parse_date(d) for d in _DATE.findall(to_ascii_digits(text))]
            found = [d for d in found if d]
            if len(found) == 2:
                issue, expiry = found if mi.start() < me.start() else found[::-1]
                fields["issueDate"], fields["printedExpiryDate"] = issue, expiry
                score = round(float(line.get("score") or 0.0), 3)
                conf["issueDate"] = conf["printedExpiryDate"] = score
                return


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
