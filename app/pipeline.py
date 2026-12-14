"""Turns uploaded images into a result: run the OCR engine, find the document type, parse, validate, apply the
review policy. Returns ("done", result) or ("failed", error). No web framework code in here."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import logging
import contextlib
import re
import time
import traceback

from . import acceptance, arabic_fix, config, metrics, passport_viz, quality, timing
from .uploads import crop_blank_margins, enlarge_small, shrink_for_ocr
from .countries import is_arab_state, iso_alpha3
from .textutil import has_arabic
from .engines import EngineUnavailable, get_engine_by_name
from .engines.base import Engine, EngineOutput
from .mrz import MrzError, check_score, parse_mrz, plausible_reading, second_mrz
from .review import Applicant, apply_mrz_policy, compare_applicant
from .validation import Flag, validate
from .permits import FOUND_FIELDS, parse_permit, says_it_is_a_passport
from .visual_zone import gulf_evidence, hijri_expiry_flag, parse_gcc_id

log = logging.getLogger("visa-ocr")

def where(exc: BaseException) -> str:
    """'file.py:123 in function' of the innermost frame. Logged instead of a traceback with messages: an error text from a
    date or number parser can repeat a value read from the document, and logs must not hold personal data."""
    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return "unknown"
    f = frames[-1]
    return f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} in {f.name}"


_DECODE_ERRORS = ("UnidentifiedImageError", "DecompressionBombError", "DecompressionBombWarning")


def analyse_mrz(lines: list[str]) -> dict:
    """Parse and validate MRZ lines that are already text (no OCR involved)."""
    parsed = parse_mrz(lines)
    flags = validate(parsed)
    conformance = parsed.conformance()
    broken = [i for i in conformance["issues"] if i["severity"] == "error"]
    checks = parsed.to_dict().get("checks") or {}
    if checks and all(checks.values()):
        # Extra fillers inside the name are printed by some issuers; with every check digit passing the zone was read
        # right, and the names are confirmed by the applicant's form. A person is told, but the reading is not held.
        loose = [i for i in broken if i["rule"] == "name_fillers"]
        broken = [i for i in broken if i["rule"] != "name_fillers"]
        if loose:
            flags.append(Flag("icao9303_name_fillers", "warning",
                              "The name in the MRZ has more than two fillers inside it. Some issuers print it so; "
                              "check the name against the page."))
    if broken:
        # A zone that breaks Doc 9303 as read was misread (or the document does not conform): a person checks it.
        flags.append(Flag("icao9303_nonconformant", "error",
                          "The MRZ as read breaks ICAO Doc 9303: " + "; ".join(f"{i['message']} ({i['part']})" for i in broken)
                          + ". It was probably misread. Check the document."))
    # "mrz" carries the lines exactly as they were read (or pasted), so the caller can store or re-check them. When a look-alike
    # character was corrected, the corrected value is in "document" and the change is listed in document.correctedFields.
    result = {"document": parsed.to_dict(), "mrz": {"format": parsed.format, "lines": list(lines), "icao9303": conformance},
              "flags": [f.to_dict() for f in flags], "needsReview": any(f.severity == "error" for f in flags)}
    _add_iso_codes(result)          # POST /v1/mrz/parse answers from here without going through run()
    return result


def _fallback_mrz(images: list[bytes], hint: str | None) -> list[str] | None:
    """Second opinion: the MRZ-only engine is good at the bottom band of a passport or visa."""
    try:
        with timing.step("mrzFallback"):
            return get_engine_by_name("tesseract-mrz").extract(images, hint).mrz_lines
    except Exception as exc:  # noqa: BLE001 - optional fallback; never fail the job because of it
        metrics.degraded("mrz_fallback", exc)
        log.warning("MRZ fallback reader failed: %s at %s", type(exc).__name__, where(exc))
        return None


def _small_image_note(images: list[bytes]) -> str | None:
    """Advice for the reviewer when a page is too small for its print to be read reliably."""
    import io
    from PIL import Image
    for raw in images:
        try:
            w, h = Image.open(io.BytesIO(raw)).size
        except Exception:  # noqa: BLE001
            continue
        if max(w, h) < 1300:
            return (f"The image is small ({w} x {h} pixels), so the MRZ letters are only a few pixels high and are easily misread. "
                    "Scan at 200 dpi or more, or photograph only the data page so it fills the frame.")
    return None


def _with_retake(result: dict, clarity) -> dict:
    """Mark a reading the applicant should redo with a clearer photo: an MRZ with a failing check digit, or a card whose ID
    number could not be read or fails its own check. The reading is still returned for the reviewer; the portal shows
    result["retake"]["message"] to the applicant. A reading that passes its checks is never marked, however the photo looks."""
    doc = result.get("document") or {}
    checks = doc.get("checks") or {}
    card = doc.get("format") == "visual"
    unclear = any(v is False for v in checks.values()) or (card and not (doc.get("idNumber") or doc.get("documentNumber")))
    if unclear:
        reasons = list(clarity.doubts) + ["card_unclear" if card else "mrz_unclear"]
        result["retake"] = quality.retake(reasons)
        result["flags"].append({"code": "retake_recommended", "severity": "warning", "message": result["retake"]["message"]})
    return result


def _page_cut_off(doc: dict, boxes, images: list[bytes]) -> bool:
    """True when a passport's MRZ sits so near the top of the photo that most of the page above it is missing. On a whole
    passport page the print above the MRZ is about six times as tall as the two MRZ lines together; under
    PAGE_CUT_OFF_RATIO (3) times, half the page or more is outside the photo. Only passports, only when the place of each
    MRZ line on the photo is known, and never when the photo was turned to be read."""
    ratio = config.page_cut_off_ratio()
    if not ratio or doc.get("format") != "TD3" or not boxes or len(boxes) != 2:
        return False
    try:
        tops, bottoms = [b["box"][1] for b in boxes], [b["box"][3] for b in boxes]
        zone = max(bottoms) - min(tops)
        return zone > 0 and min(tops) < ratio * zone
    except (KeyError, IndexError, TypeError):
        return False


def _look_again(permit: dict, images: list[bytes]) -> None:
    """A card front with a field that was not found, or not read cleanly, on the whole page (one letter for the sex, a
    three-letter nationality): the spot where it is printed is read again on its own, enlarged. Only the main reader can do
    this; without it the field stays empty."""
    accept = {"sex": None, "nationality": lambda t: t if re.fullmatch(r"[A-Z]{3}", t) else None}
    for spot in permit.pop("lookAgain", None) or []:
        field = spot.get("field")
        if field not in accept or permit["document"].get(field) or not 0 <= spot.get("image", 0) < len(images):
            continue
        try:
            from .engines import get_engine_by_name
            from .permits import sex_letter
            take = accept[field] or sex_letter
            reader = get_engine_by_name("paddle-ocr")
            found = None
            for enlarge in (3.0, 5.0):
                found = next(((take(text.strip().upper()), score) for text, score in
                              reader.read_region(images[spot["image"]], spot["box"], enlarge) if take(text.strip().upper())), None)
                if found:
                    break
            if not found:
                continue
            value, score = found
            permit["document"][field] = value
            if field == "nationality":
                permit["document"]["nationalityCode"] = value
            permit["document"].setdefault("fieldConfidence", {})[field] = round(score, 3)
            if score < config.min_confidence_visual():
                for f in permit["flags"]:
                    if f["code"] == "low_confidence_fields":
                        f["message"] += ", " + field
                        break
                else:
                    permit["flags"].insert(0, {"code": "low_confidence_fields", "severity": "error",
                                               "message": "Low OCR confidence for: " + field})
        except Exception as exc:  # noqa: BLE001 - a second look is a bonus; the reading stands without it
            metrics.degraded("card_second_look", exc)
            log.warning("second look at a card field failed: %s at %s", type(exc).__name__, where(exc))


def _fields_out(output: EngineOutput) -> dict:
    fields = dict(output.fields or {})
    if not config.include_text_lines():
        fields.pop("textLines", None)          # raw OCR text is personal data; keep it out of stored results
    return fields


def _no_document_message(hint: str | None, had_text: bool) -> str:
    if hint in ("iqama", "gcc_id") and not had_text:
        return ("This ID has no MRZ. Reading it needs the paddle-ocr engine (OCR_ENGINE=paddle-ocr) "
                "with the English and Arabic models installed.")
    return ("No MRZ and no ID-card fields could be read. For a passport or visa, retake the photo flat and sharp with the "
            "two long lines of '<' at the bottom fully visible. For a card, include the whole front.")


_CARD_FIELDS = ("idNumber", "nameAr", "nameEn", "nationality", "birthDate", "expiryDate")


def _fill_from_second_reader(result: dict, images: list[bytes], engine_name: str) -> dict:
    """One reader often misses what another finds (PaddleOCR drops a small date box; Tesseract garbles a name). When the first
    reading of an ID card lacks a key field, read the text again with Tesseract and take only the missing fields from it.
    Filled fields are flagged, and a card read from printed text always goes to a person anyway."""
    doc = result["document"]
    missing = [k for k in _CARD_FIELDS if not doc.get(k)]
    if doc.get("nationality") and not doc.get("nationalityCode"):
        missing.append("nationality")
    # "ensemble" already took its text from this same Tesseract reader: a second pass would return the same lines at twice the cost
    if not missing or engine_name in ("tesseract-mrz", "ensemble"):
        return result
    left = config.time_left()
    if left < config.second_card_reader_min_seconds():
        # one reading of the card takes 2 to 3 s: it would end after the answer is due, so the missing fields go to a person
        with timing.step("secondCardReaderSkipped"):
            pass
        return result
    budget = config.second_card_reader_seconds() or None
    if left != float("inf"):
        budget = max(0.5, min(budget or left, left - 0.4))
    try:
        from .engines.tesseract_text import read_text_lines
        with timing.step("secondCardReader"):
            # One reading of the page always runs; the further readings (another scale, later images) only while time is left.
            second = parse_gcc_id(read_text_lines(images, budget_seconds=budget))
    except Exception as exc:  # noqa: BLE001 - the second reader is a bonus; its absence must not break the first reading
        metrics.degraded("card_second_reader", exc)
        log.warning("second card reader failed: %s at %s", type(exc).__name__, where(exc))
        return result
    sdoc, filled = second["document"], []
    for k in missing:
        if sdoc.get(k) and (k != "nationality" or sdoc.get("nationalityCode")):
            doc[k] = sdoc[k]
            filled.append(k)
            cal = k.replace("Date", "Calendar")
            if k.endswith("Date") and sdoc.get(cal):
                doc[cal] = sdoc[cal]
    if not filled:
        return result
    if "nationality" in filled:
        doc["nationalityCode"], doc["nationalityName"] = sdoc.get("nationalityCode", ""), sdoc.get("nationalityName", "")
        doc["nationalityNameAr"] = sdoc.get("nationalityNameAr", "")
        doc["nationalityAr"] = sdoc.get("nationalityAr", "")
    result["flags"] = [f for f in result["flags"] if not (f["code"].endswith("_not_found") and f["code"].split("_")[0] in filled)]
    # The first reading was validated before these values existed, so validate them now. With auto-accept on, a filled field
    # always reaches a person: it came from a second reader and nothing else confirms it.
    auto = config.visual_zone_auto_accept()
    codes = {f["code"] for f in result["flags"]}
    result["flags"].append({"code": "filled_from_second_reader", "severity": "error" if auto else "warning",
                            "message": "Fields the first reader missed were taken from a second reading: " + ", ".join(filled) + ". Check them."})
    try:
        if "expiryDate" in filled:
            if doc.get("expiryCalendar") != "gregorian":
                flag = hijri_expiry_flag(doc, date.today(), auto).to_dict()
                if flag["code"] not in codes:
                    result["flags"].append(flag)
            elif date.fromisoformat(doc["expiryDate"]) < date.today() and "document_expired" not in codes:
                result["flags"].append({"code": "document_expired", "severity": "error", "message": "The document has expired"})
        if "birthDate" in filled and doc.get("birthCalendar") == "gregorian" and date.fromisoformat(doc["birthDate"]) > date.today():
            result["flags"].append({"code": "birth_date_in_future", "severity": "error", "message": "Date of birth is in the future"})
    except ValueError:
        result["flags"].append({"code": "filled_date_invalid", "severity": "error", "message": "A filled date is not a valid date"})
    s_scores = second["document"].get("fieldConfidence", {})
    for k in filled:
        doc.setdefault("fieldConfidence", {})[k] = s_scores.get(k, 0.5)
    # The second reader scores on its own, lower scale, and the flag above already names every filled field as one to check.
    # A separate low-confidence flag is only raised where cards can be accepted without a person.
    low = sorted(k for k in filled if s_scores.get(k, 0.5) < config.min_confidence_visual())
    if low and auto:
        result["flags"].append({"code": "low_confidence_fields", "severity": "error",
                                "message": "Low OCR confidence for filled fields: " + ", ".join(low)})
    return result


def _add_iso_codes(result: dict) -> None:
    """issuingStateIso and nationalityIso: the ISO 3166-1 alpha-3 code beside the code as printed, which follows ICAO Doc 9303
    (a German passport prints D, the ISO code is DEU). Empty where no ISO country exists (UNO, XXA) or nothing was read."""
    doc = result.get("document")
    if not isinstance(doc, dict):
        return
    if "issuingState" in doc:
        doc["issuingStateIso"] = iso_alpha3(doc.get("issuingState", ""))
    if "nationality" in doc or "nationalityCode" in doc:
        doc["nationalityIso"] = iso_alpha3(doc.get("nationalityCode") or doc.get("nationality") or "")


def _issue_date_in_document(result: dict) -> None:
    """Every document's answer carries issueDate beside expiryDate. A passport or visa has none in its MRZ: it is the date
    printed on the page (printed.fields.issueDate, with its confidence there); a card has it among its own fields. "" when
    it was not read."""
    doc = result.get("document")
    if not isinstance(doc, dict):
        return
    if not doc.get("issueDate"):
        printed = ((result.get("printed") or {}).get("fields") or {}).get("issueDate")
        doc["issueDate"] = printed or ""
        if printed:
            doc["issueDateSource"] = "printed page"


def run(images: list[bytes], hint: str | None, applicant: Applicant, engine: Engine,
        due_at: float | None = None) -> tuple[str, dict]:
    """Read the document. The result says how long each step took ("timings", in seconds). due_at (wall clock) is when the
    reading must be over: the upload's arrival plus the reading budget, so time spent waiting in the queue counts."""
    endpoint_hint = hint
    family = hint if hint in _FAMILY_HINT else None
    if family:
        hint = _FAMILY_HINT[family]
    started = time.monotonic()
    budget = config.reading_budget_for(endpoint_hint) if due_at is None else max(0.5, due_at - time.time())
    mrz_side = config.mrz_only_endpoints() and (hint == PASSPORT_MRZ or family in _MRZ_SIDE_FAMILIES)
    with timing.collect() as steps, config.answer_by(budget), \
            (config.mrz_only_reading() if mrz_side else contextlib.nullcontext()):
        status, result = _run(images, hint, applicant, engine)
    if family and status == "done" and isinstance(result, dict) and not family_accepts(family, result.get("document") or {}):
        code = {VISA_STICKER: "not_a_visa", WESTERN_CARD: "not_a_western_card", GCC_CARD: "not_a_gcc_card"}[family]
        return _fail(code, quality.MESSAGES[code], [code])
    if status == "done" and isinstance(result, dict):
        _issue_date_in_document(result)
        _add_iso_codes(result)
    if status == "done" and isinstance(result, dict):
        result["timings"] = {**steps, "total": round(time.monotonic() - started, 2)}
        if config.review_everything():
            # Pilot: every result goes to a person, whatever the readers concluded. The flag says why, so the portal and the
            # pilot figures can tell "the service was sure" (no other error flag) from "the service had doubts".
            result["needsReview"] = True
            result.setdefault("flags", []).append({"code": "review_everything", "severity": "error",
                                                   "message": "Pilot: every result is checked by a person (REVIEW_EVERYTHING=1)"})
        acceptance.enforce(result)        # the explicit rule table has the last word on accepting without review
    return status, result


PASSPORT_MRZ = "passport_mrz"       # the passport-only endpoint's job: read the MRZ of a passport and nothing else
CARD_TEXT = "card_text"             # the card-only endpoint's job: read the printed front of a card that has no MRZ
# The endpoints for one family of documents: the reading is the general one, and a document of another family is turned back.
VISA_STICKER = "visa_sticker"                 # UK, US and Schengen visa stickers
WESTERN_CARD = "western_residence_card"       # UK, US and Schengen-area residence cards
GCC_CARD = "gcc_residence_card"               # Gulf ID and residence cards
SCHENGEN = frozenset("AUT BEL BGR CHE CZE D DNK ESP EST FIN FRA GRC HRV HUN ISL ITA LIE LTU LUX LVA MLT NLD NOR POL PRT ROU "
                     "SVK SVN SWE".split())
GCC = frozenset("ARE BHR KWT OMN QAT SAU".split())
_WESTERN = SCHENGEN | {"GBR", "USA"}
_WESTERN_CARD_KINDS = {"us_permanent_resident_card", "uk_residence_permit", "eu_residence_permit"}
_GCC_CARD_KINDS = {"iqama", "gcc_id", "uae_emirates_id", "kuwait_civil_id", "qatar_id", "bahrain_cpr", "oman_resident_card"}
_FAMILY_HINT = {VISA_STICKER: None, WESTERN_CARD: None, GCC_CARD: "gcc_id"}
# Endpoints that take the MRZ side only (config.mrz_only_endpoints); the passport endpoint (PASSPORT_MRZ) too. The Gulf
# card endpoint is not one: the Saudi Iqama has no MRZ.
_MRZ_SIDE_FAMILIES = {VISA_STICKER, WESTERN_CARD}


def family_accepts(family: str, document: dict) -> bool:
    """Whether a document read on a one-family endpoint belongs to that family."""
    kind, state = document.get("kind") or document.get("documentType"), document.get("issuingState") or document.get("country")
    if family == VISA_STICKER:
        return kind == "visa" and state in _WESTERN
    if family == WESTERN_CARD:
        return kind in _WESTERN_CARD_KINDS or (kind == "id_card" and state in _WESTERN)
    if family == GCC_CARD:
        return kind in _GCC_CARD_KINDS or (kind == "id_card" and state in GCC)
    return True


@dataclass
class _Job:
    """One reading as it goes through the steps of _read: what was asked, what the readers returned, what was decided."""
    images: list[bytes]
    hint: str | None
    applicant: Applicant
    passport_only: bool = False
    card_only: bool = False
    clarity: quality.Quality | None = None
    output: EngineOutput | None = None
    mrz_confidence: float | None = None
    text_lines: list | None = None
    card_hint: bool = False
    small_note: str | None = None


Outcome = tuple[str, dict]


def _run(images: list[bytes], hint: str | None, applicant: Applicant, engine: Engine) -> Outcome:
    try:
        return _read(images, hint, applicant, engine)
    except EngineUnavailable as exc:
        return "failed", {"code": "engine_unavailable", "message": str(exc)}
    except MrzError as exc:
        return "failed", {"code": "mrz_unsupported", "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - never leak image data or internals
        broken = isinstance(exc, (OSError, SyntaxError, ValueError)) and any(
            w in str(exc).lower() for w in ("truncated", "broken data stream", "cannot identify image", "image file", "decoder"))
        if type(exc).__name__ in _DECODE_ERRORS or broken:     # a cut-off or damaged upload is the caller's file, not a fault here
            log.warning("unreadable image: %s", type(exc).__name__)
            return "failed", {"code": "invalid_image", "message": "The image could not be decoded. Upload the photo again."}
        log.error("processing failed: %s at %s", type(exc).__name__, where(exc))
        return "failed", {"code": "internal_error", "message": "Processing failed"}


def _read(images: list[bytes], hint: str | None, applicant: Applicant, engine: Engine) -> Outcome:
    """The steps of one reading, in order. Each step either answers (a failure with a retake message, or a finished result)
    or leaves the job for the next one."""
    job = _Job(images=images, hint=hint, applicant=applicant)
    _set_endpoint_mode(job)
    job.images = [shrink_for_ocr(crop_blank_margins(b)) for b in job.images]     # a scanned A4 page: the document only
    # A photo that is plainly unusable (black, blank, badly blurred, tiny) is turned back at once with what to do about
    # it. Reading it would only take longer to reach the same answer.
    with timing.step("clarityCheck"):
        job.clarity = quality.clearest(job.images) if config.quality_check() else quality.Quality()
    if job.clarity.issues:
        return _fail("image_unclear", quality.retake_message(job.clarity.issues), job.clarity.issues,
                     quality=job.clarity.to_dict())
    # A small page is enlarged before it is read: its MRZ letters are only a few pixels high. The reviewer is still told it
    # was small (the note is taken from the page as uploaded).
    job.small_note = _small_image_note(job.images)
    _read_page(job, engine)
    for step in (_turn_back_what_is_no_reading, _read_card_front, _turn_back_or_look_for_mrz):
        answer = step(job)
        if answer is not None:
            return answer
    return _read_mrz(job)


def _fail(code: str, message: str, reasons: list[str], **extra) -> Outcome:
    return "failed", {"code": code, "message": message, "retake": quality.retake(reasons), **extra}


def _set_endpoint_mode(job: _Job) -> None:
    # Passport-only jobs: no card front, no residence-card front, no visa. The MRZ of a passport is read and checked;
    # anything else is turned back.
    job.passport_only = job.hint == PASSPORT_MRZ
    if job.passport_only:
        job.hint = "passport"
    # Card-only jobs: the printed front of a Gulf ID or a residence card. No MRZ is searched for, and a page that shows
    # one (a passport, a visa, the back of a card) is turned back.
    job.card_only = job.hint == CARD_TEXT
    if job.card_only:
        job.hint = "gcc_id"


def _merge_small_and_enlarged(small: list[str], big: list[str]) -> tuple[list[str], bool]:
    """MRZ lines read from a small page and from the same page enlarged: (the lines to keep, whether the enlarged reading
    is the base). The enlarged one reads thin letters of the name that the small one drops or mistakes for fillers (HERZI
    read as HERZZ, GUMAA<OMER read as GUMAACOMER), but it sometimes misreads a digit the small one had right. The check
    digits choose the reading; on a tie the enlarged one is kept. Its name line is kept in any case, with the document
    code and state of the other one when only those agree with the chosen reading's own format."""
    from .mrz import check_score
    s_small, s_big = check_score(small), check_score(big)
    base_big = s_big >= s_small
    lines = list(big if base_big else small)
    if not base_big and len(big) == len(small) and len(big[0]) == len(small[0]):
        lines[0] = small[0][:5] + big[0][5:]          # the name from the enlarged page; code and state as checked
        if check_score(lines) < s_small:
            lines[0] = small[0]
    return lines, base_big


def _number_unsure(job: _Job, lines: list[str] | None, confidence: float | None) -> bool:
    """True when the review would send this reading's document number to a person for characters the check digit cannot
    tell apart (1/L, 6/G: review.py, document_number_ambiguous_characters) and nothing yet settles it: the MRZ confidence is
    below MIN_CONFIDENCE_UNPROTECTED and the applicant's form gives another number (or none)."""
    if not lines:
        return False
    try:
        from .mrz import parse_mrz
        number = re.sub(r"[^A-Z0-9]", "", (parse_mrz(list(lines)).document_number or "").upper())
    except Exception:  # noqa: BLE001 - an unparsable reading is not this check's business
        return False
    form = re.sub(r"[^A-Z0-9]", "", (getattr(job.applicant, "document_number", "") or "").upper())
    confident = confidence is not None and confidence >= config.min_confidence_unprotected()
    return bool(re.search(r"[1L6G]", number)) and not confident and form != number


def _read_enlarged_too(job: _Job, engine: Engine, output: EngineOutput) -> EngineOutput:
    """A small page's MRZ is read a second time enlarged, and the two readings are put together (_merge_small_and_enlarged).
    Normally only the MRZ strip of the enlarged page is read (PaddleOCR's strip reader, about a second): reading the whole
    enlarged page took up to 15 s on a worn photo and pushed answers past the deadline. The whole enlarged page is read only
    when the document number is still unsure after that (_number_unsure: its printed copy and a second reader can settle it)
    and at least FULL_ENLARGED_READ_SECONDS are left. Without PaddleOCR, or with less than ENLARGED_READ_SECONDS left, the
    first reading stands."""
    if config.time_left() < config.enlarged_read_seconds():
        with timing.step("enlargedSkipped"):
            return output
    big_images = [enlarge_small(b) for b in job.images]
    if big_images == job.images:
        return output
    with timing.step("readersEnlarged"):
        try:
            from .engines import PaddleOcrEngine, get_engine_by_name
            paddle = get_engine_by_name(PaddleOcrEngine.name)
            big_lines, _ = paddle.mrz_strip(big_images)
        except Exception:  # noqa: BLE001 - the first reading stands
            big_lines = None
    if big_lines:
        if output.mrz_lines:
            output.mrz_lines, _ = _merge_small_and_enlarged(output.mrz_lines, big_lines)
        else:
            output.mrz_lines = big_lines
    if not _number_unsure(job, output.mrz_lines, output.mrz_confidence):
        return output
    if config.time_left() < config.full_enlarged_read_seconds():
        with timing.step("enlargedPageSkipped"):
            return output
    with timing.step("readersEnlargedPage"):
        try:
            big = engine.extract(big_images, CARD_TEXT if job.card_only else job.hint)
        except Exception:  # noqa: BLE001 - the reading so far stands
            return output
    if not big.mrz_lines:
        return output
    if not output.mrz_lines:
        job.images = big_images
        return big
    lines, base_big = _merge_small_and_enlarged(output.mrz_lines, big.mrz_lines)
    chosen = big if base_big else output
    if base_big:
        job.images = big_images
    chosen.mrz_lines = lines
    return chosen


def _read_page(job: _Job, engine: Engine) -> None:
    """The readers, then the MRZ-only search when it can still find something, then a plausibility check of the lines."""
    with timing.step("readers"):
        output = engine.extract(job.images, CARD_TEXT if job.card_only else job.hint)
    if job.small_note and output.mrz_lines is not None:
        output = _read_enlarged_too(job, engine, output)
    job.output = output
    job.mrz_confidence = output.mrz_confidence
    job.text_lines = (output.fields or {}).get("textLines") if isinstance(output.fields, dict) else None
    # The MRZ-only search is slow (several seconds when nothing is there). Skip it when the caller said the card has no MRZ and
    # the card text was read, and when the engine already ran that same search itself.
    job.card_hint = job.hint in ("iqama", "gcc_id") and bool(job.text_lines)
    already_searched = (output.engine == "ensemble" and not (job.hint in ("iqama", "gcc_id"))) or getattr(output, "mrz_searched", False)
    if not output.mrz_lines and output.engine != "tesseract-mrz" and not job.card_hint and not already_searched:
        output.mrz_lines = _fallback_mrz(job.images, job.hint)
        job.mrz_confidence = None                      # the fallback reports no scores
    if output.mrz_lines and not plausible_reading(output.mrz_lines):
        log.info("lines shaped like an MRZ were not one (no document type letter or dates); treated as no MRZ")
        output.mrz_lines, job.mrz_confidence = None, None


def _turn_back_what_is_no_reading(job: _Job) -> Outcome | None:
    """Answers that need no parsing: an MRZ on the card-only endpoint, an MRZ cut off by the photo's edge, two documents in
    one photo, and no MRZ on the passport-only endpoint."""
    output, text_lines, clarity = job.output, job.text_lines, job.clarity
    assert output is not None and clarity is not None
    if job.card_only and output.mrz_lines:
        return _fail("not_a_card", quality.MESSAGES["not_a_card"], ["not_a_card"])
    if isinstance(output.fields, dict) and output.fields.get("mrzCutOff") and not (output.mrz_lines and check_score(output.mrz_lines)[1]):
        # The MRZ runs out of the photo. Whatever was pieced together from the part that shows is not a reading.
        return _fail("mrz_not_found", quality.MESSAGES["mrz_cut_off"], ["mrz_cut_off"])
    seen_two = isinstance(output.fields, dict) and output.fields.get("secondMrz")
    if output.mrz_lines and (seen_two or text_lines and second_mrz([str(l.get("text", "")) for l in text_lines], output.mrz_lines)):
        # Two documents in one photo: which one the applicant means cannot be known, and the wrong one could be read.
        return _fail("multiple_documents", quality.MESSAGES["multiple_documents"], ["multiple_documents"])
    if (job.passport_only or config.mrz_only()) and not output.mrz_lines:
        return _no_mrz(job)
    return None


def _no_mrz(job: _Job) -> Outcome:
    assert job.clarity is not None
    reasons = job.clarity.doubts + ["not_found"]
    return _fail("image_unclear" if job.clarity.doubts else "mrz_not_found",
                 quality.retake_message(reasons) if job.clarity.doubts else _no_document_message(job.hint, bool(job.text_lines)),
                 reasons)


def _read_card_front(job: _Job) -> Outcome | None:
    """A page with printed text and no MRZ: a European, UK, US or Omani residence card, or a Gulf ID card. Lines that only
    look like an MRZ (not one check digit passes: printed text, a hologram or a barcode read as one) do not stop the card
    front from being read; when no card is found there, the page goes on to the MRZ steps as before."""
    if job.output is None or not job.text_lines:
        return None
    if job.output.mrz_lines and check_score(job.output.mrz_lines)[0] > 0:
        return None
    junk = job.output.mrz_lines
    job.output.mrz_lines = None
    answer = _read_permit(job) or _read_gulf_card(job)
    if answer is None:
        job.output.mrz_lines = junk
    return answer


def _read_permit(job: _Job) -> Outcome | None:
    # The front of a European, UK or US residence card, or an Omani card: no MRZ and no check digit on that side.
    # Read from its printed labels and always sent to a person. Gulf cards that name another state, or carry Arabic
    # print without naming Oman, are left to the Gulf reader below.
    output, text_lines = job.output, job.text_lines or []
    assert output is not None
    named_states, _ = gulf_evidence(text_lines)
    permit = None if (named_states - {"OMN"}) else parse_permit(text_lines[:config.max_text_lines()])
    if permit:
        _look_again(permit, output.upright_images or job.images)
    if not permit or sum(1 for k in FOUND_FIELDS if permit["document"].get(k)) < 3:
        return None
    a_flags, _ = compare_applicant(permit["document"], job.applicant)
    permit["flags"] += [f.to_dict() for f in a_flags]
    permit["engine"], permit["fields"] = output.engine, _fields_out(output)
    # These cards carry an MRZ on the back, which check digits protect: the applicant is asked for it as well.
    back = quality.retake(["card_back"])
    permit["flags"].append({"code": "card_back_has_mrz", "severity": "warning", "message": back["message"],
                            "messages": back["messages"]})
    return "done", _with_retake(permit, job.clarity)


def _read_gulf_card(job: _Job) -> Outcome | None:
    output, text_lines = job.output, job.text_lines or []
    assert output is not None
    result = parse_gcc_id(text_lines[:config.max_text_lines()])      # bounded: parsing cost grows with the line count
    says_passport = says_it_is_a_passport(text_lines)
    if "idNumber" in result["document"] or not says_passport:      # no second reading for a page that is no card
        result = _fill_from_second_reader(result, job.images, output.engine)
    doc = result["document"]
    found = [k for k in ("idNumber", "nameAr", "nameEn", "nationality", "occupation", "birthDate", "expiryDate", "employer")
             if doc.get(k)]
    # Without an ID number, labelled fields alone make a card only when the text shows it is a Gulf card (a state's name,
    # a Gulf ID label or Arabic print). The front of a European or American permit has the same English labels.
    named, labelled_gulf = gulf_evidence(text_lines)
    # one stray Arabic letter read out of background noise is not Arabic print: ask for a few words' worth
    arabic = sum("\u0600" <= ch <= "\u06ff" for l in text_lines for ch in str(l.get("text", "")))
    gulf = bool(named or labelled_gulf or arabic >= 8)
    # A page that says it is a passport is not a card, whatever labels were read from it: its MRZ was not found, and
    # the applicant is asked for a better photo. (An Arabic passport has Arabic print and the same labels as a card.)
    if not ("idNumber" in doc or (len(found) >= 3 and gulf and not says_passport)):
        return None
    a_flags, _ = compare_applicant(doc, job.applicant)
    result["flags"] += [f.to_dict() for f in a_flags]
    _check_arabic_name(result, doc, "nameAr", job.applicant)
    result["needsReview"] = any(f["severity"] == "error" for f in result["flags"])
    result["engine"], result["fields"] = output.engine, _fields_out(output)
    for key in ("birthCalendar", "expiryCalendar"):
        if doc.get(key) == "gregorian":
            del doc[key]          # the calendar is only stated when it is not the usual one (a Hijri date)
    return "done", _with_retake(result, job.clarity)


def _turn_back_or_look_for_mrz(job: _Job) -> Outcome | None:
    """No card was read. On the card-only endpoint that is the answer; told "card" elsewhere, the MRZ is looked for after
    all; with still no MRZ the applicant is asked for another photo."""
    output, text_lines, clarity = job.output, job.text_lines, job.clarity
    assert output is not None and clarity is not None
    if job.card_only:
        # Nothing on the page read as a card. A page that names itself a passport is told so; otherwise another photo.
        reasons = ["not_a_card"] if text_lines and says_it_is_a_passport(text_lines) else clarity.doubts + ["card_not_found"]
        code = "not_a_card" if reasons == ["not_a_card"] else "image_unclear" if clarity.doubts else "card_not_found"
        return _fail(code, quality.retake_message(reasons), reasons)
    if not output.mrz_lines and job.card_hint:
        output.mrz_lines = _fallback_mrz(job.images, job.hint)      # told "card", but no card fields were read: look for an MRZ after all
        job.mrz_confidence = None
    if output.mrz_lines and not plausible_reading(output.mrz_lines):
        output.mrz_lines = None
    if not output.mrz_lines:
        return _no_mrz(job)
    return None


def _read_mrz(job: _Job) -> Outcome:
    output = job.output
    assert output is not None and output.mrz_lines
    result = analyse_mrz(output.mrz_lines)
    if job.passport_only and (result["document"].get("format") != "TD3" or result["document"].get("kind") != "passport"):
        return _fail("not_a_passport", quality.MESSAGES["not_a_passport"], ["not_a_passport"])
    apply_mrz_policy(result, job.mrz_confidence, job.text_lines, job.applicant, mrz_lines=output.mrz_lines,
                     agreed=(output.fields or {}).get("agreedFields"),
                     mrz_boxes=(output.fields or {}).get("mrzLineBoxes"))
    result["engine"], result["fields"] = output.engine, _fields_out(output)
    if (output.fields or {}).get("readers"):
        result["readers"] = output.fields["readers"]
    result["fields"].pop("readers", None)
    result["fields"].pop("mrzOnly", None)
    result["fields"].pop("stripFirst", None)
    result["fields"].pop("stripHeldForReview", None)    # its icao9303_nonconformant flag already sends it to a person
    _mark_reader_differences(result)
    _read_printed_fields(job, result)
    if result.get("needsReview"):
        small = job.small_note
        if small:
            result["flags"].append({"code": "image_low_resolution", "severity": "warning", "message": small})
    boxes = result["fields"].get("mrzLineBoxes")
    if _page_cut_off(result.get("document") or {}, boxes, job.images):
        # The MRZ is whole, so the reading stands, but most of the page above it is outside the photo: the printed
        # details and the portrait cannot be checked against it. The applicant is asked for a better photo, but the MRZ
        # reading is not held for that alone (PAGE_CUT_OFF_BLOCKS=true restores the old rule).
        result["retake"] = quality.retake(["page_cut_off"])
        blocks = config.page_cut_off_blocks()
        result["flags"].append({"code": "page_cut_off", "severity": "error" if blocks else "warning",
                                "message": quality.MESSAGES["page_cut_off"]})
        if blocks:
            result["needsReview"] = True
    wanted = config.include_text_lines() or bool(config.training_store_dir())   # raw text is personal data
    if wanted and boxes and len(boxes) == len(output.mrz_lines):  # the text as read, for the reviewer to correct
        result["fields"]["mrzLineBoxes"] = [{**b, "text": t} for b, t in zip(boxes, output.mrz_lines)]
    else:
        result["fields"].pop("mrzLineBoxes", None)
    return "done", _with_retake(result, job.clarity)


def _read_printed_fields(job: _Job, result: dict) -> None:
    """Issue date, place of issue, Arabic name, visa type and the other fields printed outside the MRZ (app/passport_viz.py).
    They never accept a document; a required one that is missing sends it to review."""
    if not config.printed_fields_enabled():
        return
    if config.mrz_only():
        # the MRZ side only (MRZ_ONLY_ENDPOINTS): the printed page is not read
        result["printed"] = {"status": "not_read", "fields": {}, "confidence": {}, "scope": "mrz_only"}
        return
    lines = job.text_lines
    doc = result.get("document") or {}
    # A passport of an Arab state prints the holder's details in Arabic too. When the readers gave no Arabic text (the quick
    # path read the MRZ only, or read English only), the page is read once more in Arabic and English for them.
    of_arab_state = is_arab_state(doc.get("issuingState", "")) or is_arab_state(doc.get("nationality", ""))
    if not of_arab_state and config.printed_fields_scope() == "arab" and not config.printed_fields_required():
        # Not a document of an Arab state: answered from its MRZ alone (PRINTED_FIELDS_SCOPE=all reads the page for all)
        result["printed"] = {"status": "not_read", "fields": {}, "confidence": {}, "scope": "mrz_only"}
        return
    arab = config.arabic_printed_fields() and of_arab_state
    no_arabic = not any(has_arabic(str(l.get("text", ""))) for l in lines or [] if isinstance(l, dict))
    budget = min(config.printed_fields_seconds(), config.time_left() - 0.4)
    wanted = config.printed_fields_required() or config.printed_fields_scope() == "all"
    if ((not lines and wanted) or (arab and no_arabic)) and budget >= 0.5:
        try:
            from .engines.tesseract_text import read_text_lines
            with timing.step("printedFields"):
                again = read_text_lines(job.images, budget_seconds=budget)
            lines = (lines or []) + (again or [])
        except Exception as exc:  # noqa: BLE001 - the MRZ reading stands; the missing fields are flagged below
            metrics.degraded("printed_fields", exc)
            log.info("printed fields: the page could not be read again: %s", type(exc).__name__)
    printed = passport_viz.read(lines or None, doc, mrz_lines=(result.get("mrz") or {}).get("lines"))
    sources = printed.pop("_sources", None) or {}
    regions = printed.pop("_regions", None) or {}
    if arab and (sources or regions):
        _read_arabic_again(job.images, printed, sources, regions, doc)
    _check_arabic_name(printed, printed.get("fields") or {}, "nameArabic", job.applicant, doc)
    result["printed"] = {k: v for k, v in printed.items() if k != "flags"}
    result.setdefault("flags", []).extend(printed["flags"])
    if any(f.get("severity") == "error" for f in printed["flags"]):
        result["needsReview"] = True


def _check_arabic_name(block: dict, fields: dict, key: str, applicant: Applicant, doc: dict | None = None) -> None:
    """The Arabic name typed on the form against the one read from the page. The same words: the reading is confirmed by
    the form. One or two misread letters per word: the form's spelling is kept (the page says the same name). Different:
    flagged; an error when the reading also matches the MRZ name, since then the page is not in doubt."""
    typed = (getattr(applicant, "name_arabic", None) or "").strip()
    read = str(fields.get(key) or "").strip()
    if not typed or not read:
        return
    verdict = arabic_fix.compare_names(read, typed)
    if verdict == "different":
        mrz_backed = False
        if doc and (doc.get("surname") or doc.get("givenNames")):
            c = arabic_fix.check_name(read, doc.get("surname", ""), doc.get("givenNames", ""))
            mrz_backed = c["of"] > 0 and c["matched"] / c["of"] >= 0.75
        block.setdefault("flags", []).append({
            "code": "applicant_arabic_name_mismatch", "severity": "error" if mrz_backed else "warning",
            "message": "The Arabic name on the form differs from the one printed on the page"
                       + (", which matches the MRZ name." if mrz_backed else "; the page may have been misread. Check it.")})
        return
    if verdict == "close":
        fields[key] = typed
        block.setdefault("corrected", {})[key] = "applicantForm"
    block.setdefault("confirmedBy", {})[key] = "applicantForm"


def _arabic_value(field: str, text: str) -> str:
    """The value in a line read again: its Arabic words without the label words."""
    words = [w for w in re.split(r"[\s:/|]+", text) if w and has_arabic(w) and not passport_viz._is_label_word(w)]
    return " ".join(words)


def _fits(field: str, text: str) -> bool:
    if not text:
        return False
    if field == "nameArabic":
        return passport_viz._is_arabic_name(text)
    return bool(passport_viz._arabic_part(text))


def _spot(line: dict) -> list[float]:
    """A line's box with room round it, as a rectangle: an enlarged reading needs the whole of the letters."""
    pts = line["box"] if isinstance(line["box"][0], (list, tuple)) else [line["box"][:2], line["box"][2:]]
    xs, ys = [float(p[0]) for p in pts], [float(p[1]) for p in pts]
    h = max(ys) - min(ys)
    return [min(xs) - h, min(ys) - 0.35 * h, max(xs) + h, max(ys) + 0.35 * h]


def _steer_by_known_words(field: str, pieces: list, probs: list | None) -> str | None:
    """For a field whose values come from a list (place, profession, military status): the known value that the Arabic
    reader's own letter probabilities make nearly as likely as what it read (app/ctc.py). Only for a value read as one
    piece: the probabilities of one line say nothing about a value split over two."""
    kind = arabic_fix._FIELD_KIND.get(field)
    if kind not in ("place", "profession", "military") or len(pieces) != 1 or not probs or not probs[0]:
        return None
    if arabic_fix.fix_value(field, pieces[0][0])[1] == "known":
        return None                                 # read as a known value already
    from . import ctc
    matrix, characters, flipped = probs[0]
    known = list(arabic_fix._vocab(kind)[0].values())
    found = ctc.best_known(matrix, characters, [k[::-1] for k in known] if flipped else known)
    if not found:
        return None
    return found[0][::-1] if flipped else found[0]


def _take(printed: dict, field: str, other: str, score: float, way: str, doc: dict) -> bool:
    """Keeps another reading of an Arabic value when the lists or the MRZ support it better, or when the value was missing
    and the reading fits the field. True when it was kept."""
    fields = printed.setdefault("fields", {})
    current = fields.get(field, "")
    if not _fits(field, other):
        return False
    if current:
        chosen, i = arabic_fix.best_reading(field, [current, other], doc)
        if i != 1 or chosen == current:
            return False
    fixed = {field: other}
    how, flags = arabic_fix.apply(fixed, doc)
    fields[field] = fixed[field]
    printed.setdefault("confidence", {})[field] = round(score, 3)
    printed.setdefault("corrected", {})[field] = way + ("+" + how[field] if field in how else "")
    if field == "nameArabic":                   # the name check is about the name now kept
        printed["flags"] = [x for x in printed.get("flags", []) if x.get("code") != "arabic_name_differs_from_mrz"] + flags
    if printed.get("status") == "none_found":
        printed["status"] = "read"
    return True


def _read_arabic_again(images: list[bytes], printed: dict, sources: dict, regions: dict, doc: dict) -> None:
    """Arabic values that the known-value lists and the MRZ do not support, or that the state's layout says are printed but
    were not read, are read again: first their spot alone, enlarged, with the main reader's Arabic model; then, for what is
    still unsupported, with Tesseract's Arabic model. The reading the lists or the MRZ support best is kept
    (app/arabic_fix.py); the main reader's value stays when no other reading is better."""
    fields = printed.get("fields") or {}
    spots: dict = {}
    for f, line in sources.items():
        if line.get("box") is not None and 0 <= int(line.get("image") or 0) < len(images):
            spots[f] = (int(line.get("image") or 0), _spot(line))
    for f, (index, box) in regions.items():
        if f.endswith("Arabic") and f not in spots and 0 <= index < len(images):
            spots[f] = (index, box)
    todo = {f: spot for f, spot in spots.items() if arabic_fix.supports(f, fields.get(f, ""), doc) < 2.0}
    if not todo:
        return
    if config.arabic_enlarged_reading():
        try:
            reader = get_engine_by_name("paddle-ocr")
            with timing.step("arabicEnlarged"):
                each = 1.5                          # one spot's reading on a large photo, until the first is timed
                for f, (index, box) in list(todo.items()):
                    if config.time_left() < max(0.6, 1.2 * each):
                        break                       # it would end after the answer is due: what was read stands
                    started = time.monotonic()
                    pieces = reader.read_region(images[index], box, 2.5, lang="ar")
                    took = time.monotonic() - started
                    each = took if each == 1.5 and took > 0 else max(each, took)
                    other = _arabic_value(f, " ".join(t for t, _ in pieces))
                    score = sum(sc for _, sc in pieces) / len(pieces) if pieces else 0.0
                    steered = _steer_by_known_words(f, pieces, getattr(reader, "last_probs", None))
                    if not (steered and _take(printed, f, steered, score, "enlarged+lexicon", doc)):
                        _take(printed, f, other, score, "enlarged", doc)
                    if arabic_fix.supports(f, printed.get("fields", {}).get(f, ""), doc) >= 2.0:
                        todo.pop(f)
        except Exception as exc:  # noqa: BLE001 - the main reader's values stand
            metrics.degraded("arabic_enlarged", exc)
            log.info("arabic enlarged reading skipped: %s", type(exc).__name__)
    second_budget = min(config.arabic_second_reader_seconds(), config.time_left() - 0.3)
    if todo and config.arabic_second_reader() and second_budget >= 0.5:
        try:
            from .engines.tesseract_text import read_arabic_lines
            by_image: dict = {}
            for f, (index, box) in todo.items():
                by_image.setdefault(index, []).append((f, box))
            with timing.step("arabicSecondReader"):
                for index, items in by_image.items():
                    texts = read_arabic_lines(images[index], [b for _, b in items], second_budget)
                    for (f, _), text in zip(items, texts):
                        _take(printed, f, _arabic_value(f, text), 0.0, "secondReader", doc)
        except Exception as exc:  # noqa: BLE001 - the main reader's values stand
            metrics.degraded("arabic_second_reader", exc)
            log.info("arabic second reading skipped: %s", type(exc).__name__)


def _mark_reader_differences(result: dict) -> None:
    """What the two readers did not agree on, as flags; the engine's working fields are removed from the result."""
    if "optionalData" in (result["fields"].pop("unconfirmedFields", None) or []):
        # The two readers agree on everything else. This field is shown, marked unverified, and does not force a review
        # unless OPTIONAL_DATA_REVIEW=1: the portal does not use a passport's personal number for a decision.
        strict = config.optional_data_review()
        result.setdefault("fieldStatus", {})["optionalData"] = "unverified"
        result["flags"].append({"code": "optional_data_unconfirmed", "severity": "error" if strict else "warning",
                                "message": "The two readers differ inside the optional data (personal number) at characters its "
                                           "check digit cannot tell apart, such as 6/G. All other fields agree. Do not rely on "
                                           "the optional data without checking it."})
        if strict:
            result["needsReview"] = True
    result["fields"].pop("mrzLine2", None)
    result["fields"].pop("agreedFields", None)
    if result["fields"].pop("numberDisputed", None):
        result["flags"].append({"code": "document_number_readers_differ", "severity": "error",
                                "message": "The two readers read different document numbers and both pass the check digit. "
                                           "Confirm the number against the document."})
        result["needsReview"] = True
