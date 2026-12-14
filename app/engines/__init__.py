"""Engine registry. Add the winning POC engine here (for example a Regula adapter)."""
from __future__ import annotations

from typing import Callable
import logging
import re
import threading

from .. import timing
from .base import Engine, EngineOutput, EngineUnavailable
from .ensemble import EnsembleEngine
from .paddle_ocr import PaddleOcrEngine
from .rapid_ocr import RapidOcrEngine
from .tesseract_mrz import TesseractMrzEngine

_REGISTRY: dict[str, Callable[[], Engine]] = {
    TesseractMrzEngine.name: TesseractMrzEngine,
    PaddleOcrEngine.name: PaddleOcrEngine,  # trainable English + Arabic text reader
    RapidOcrEngine.name: RapidOcrEngine,    # second open-source reader with scores (models ship inside the pip wheel)
    EnsembleEngine.name: EnsembleEngine,    # Tesseract + RapidOCR; agreement gives a confidence
    "auto": lambda: AutoEngine(),
    # "regula": RegulaEngine,        # on-prem Docker Web API adapter (after POC)
}
log = logging.getLogger("visa-ocr")
_INSTANCES: dict[str, Engine] = {}
_INSTANCES_LOCK = threading.Lock()


_early: "object | None" = None


def _strip_first(paddle, images):
    """MRZ_ONLY_NON_ARAB: PaddleOCR reads the MRZ strip alone first. Kept (marked mrzOnly) only when every check digit
    passes and the document is not of an Arab state; the caller then still needs a second reader to agree."""
    from .. import config
    from ..mrz import check_score
    if not config.mrz_only_non_arab() or not hasattr(paddle, "mrz_strip"):
        return None
    try:
        with timing.step("paddle.mrzStrip"):
            lines, conf = paddle.mrz_strip(images)
    except Exception:  # noqa: BLE001 - the whole page is read instead
        return None
    if not lines or not check_score(lines)[1] or _arab_mrz(lines):
        return None
    return EngineOutput(engine=PaddleOcrEngine.name, mrz_lines=lines, mrz_confidence=conf, fields={"mrzOnly": True})


_CARD_WORDS = re.compile(r"identity|resident|residence|card|permit|civil|cpr|\bid\b|aufenthalt|titre de s[eé]jour|"
                         r"permesso|tarjeta|هويه|هوية|اقامه|إقامة|اقامة|بطاقه|بطاقة|مقيم|المدني|الشخصيه|الشخصية", re.I)


def _looks_like_a_card(output) -> bool:
    """A page read with no MRZ whose own text names a card (identity card, residence permit, هوية, إقامة, ...)."""
    lines = (output.fields or {}).get("textLines") or []
    return any(_CARD_WORDS.search(str(line.get("text", ""))) for line in lines)


def _at_most(images, side: int):
    """Each page made at most `side` pixels on its long side (a phone photo is 4032 px; a card's print is still large
    enough at 2000), with the factor to take its boxes back to the upload's size."""
    import io

    from PIL import Image, ImageOps
    out, scales = [], []
    for raw in images:
        try:
            page = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        except Exception:  # noqa: BLE001
            out.append(raw)
            scales.append(1.0)
            continue
        f = min(1.0, side / max(page.size)) if side > 0 else 1.0
        if f >= 1.0 and not getattr(page, "_exif_transposed", False):
            out.append(raw)
            scales.append(1.0)
            continue
        if f < 1.0:
            page = page.resize((max(1, int(page.width * f)), max(1, int(page.height * f))), Image.LANCZOS)
        buf = io.BytesIO()
        page.convert("RGB").save(buf, format="JPEG", quality=92)
        out.append(buf.getvalue())
        scales.append(f)
    return out, scales


def _boxes_back(output, scales) -> None:
    """Text boxes found on the smaller pages, put back to the upload's own size (later steps cut spots out of it)."""
    lines = (output.fields or {}).get("textLines") or []
    for line in lines:
        f = scales[int(line.get("image") or 0)] if 0 <= int(line.get("image") or 0) < len(scales) else 1.0
        if f < 1.0 and line.get("box"):
            line["box"] = [[int(round(x / f)), int(round(y / f))] for x, y in line["box"]]
    if any(f < 1.0 for f in scales) and getattr(output, "upright_images", None):
        output.upright_images = None              # the smaller copies are not the upload: later steps use the upload


def _passes_once_repaired(lines) -> bool:
    """True when the check digits fail only because of one look-alike misread that the MRZ's own check digits single out and
    set right (a number's O for 0, the optional data's 0 for O): the repaired zone passes every check digit. Reading the
    whole page again seldom reads that character differently, so the upload is answered from this reading; the repair is
    flagged and a person confirms the field."""
    from ..mrz import MrzError, check_score, parse_mrz
    try:
        parsed = parse_mrz(lines)
    except MrzError:
        return False
    if not parsed.repaired_fields:
        return False
    if not check_score(parsed.lines)[1]:
        return False
    with timing.step("strip.repairedByCheckDigit"):
        pass
    return True


def _wait_early(early):
    """PaddleOCR's early reading, waited for no longer than the time left before the answer is due (F-12). Not ready by
    then: an empty reading, marked as searched, so the upload is answered now (a retake) instead of late. The early read
    goes on in its thread and its result is dropped."""
    from concurrent.futures import TimeoutError as _Timeout
    from .. import config
    left = config.time_left()
    if left == float("inf"):
        return early.result()
    try:
        return early.result(timeout=max(0.0, left - 0.3))
    except _Timeout:
        with timing.step("deadline.earlyReadDropped"):
            pass
        return EngineOutput(engine=PaddleOcrEngine.name, mrz_searched=True)


def _strip_answer(images, doc_type_hint):
    """STRIP_FIRST: PaddleOCR reads the MRZ strip alone (about 0.1 s). When every check digit passes and the zone conforms
    to ICAO 9303, that is the MRZ: a document of a state that is not an Arab one is answered from it alone, and an Arab
    state's page is read once for its Arabic details (ARABIC_PAGE_LANGS). Fields no check digit covers (names, sex,
    nationality) are confirmed later by the applicant's form or the printed page, or go to a person. None otherwise."""
    from .. import config
    from ..mrz import check_score, parse_mrz
    from .. import icao9303
    if not config.strip_first():
        return None
    try:
        paddle = get_engine_by_name(PaddleOcrEngine.name)
    except EngineUnavailable:
        return None
    if not hasattr(paddle, "mrz_strip"):
        return None
    from . import paddle_ocr as _po
    _po._ROWS_SAW_MRZ.set(False)                      # per upload: never what an earlier upload's rows saw
    try:
        with timing.step("paddle.mrzStrip"):
            lines, conf = paddle.mrz_strip(images)
    except Exception:  # noqa: BLE001 - the readers run as usual
        return None
    def missed(why):
        with timing.step("stripMiss." + why):           # counted in the timings: why the strip did not answer
            pass
        return None

    def answer_now(why, held):
        """The strip did not settle it. With time for the whole page still left, None: the page is read. Without it, the
        upload is answered now (RESPONSE_DEADLINE_SECONDS) with what the strip has: a reading with a failing check digit
        goes to a person, and no MRZ at all is answered as not found, with the retake advice."""
        missed(why)
        from .paddle_ocr import rows_saw_mrz
        no_mrz_at_all = not held and not rows_saw_mrz()
        if config.time_left() >= config.page_read_seconds() and not (no_mrz_at_all and doc_type_hint != "passport"
                                                                     and not config.mrz_only()):
            return None
        if not held and doc_type_hint != "passport" and not config.mrz_only():
            # no MRZ, and the page may be a card front (the documents endpoint takes cards too): its printed text is read
            # once by PaddleOCR, without the slower MRZ searches, and the pipeline reads the card from it
            try:
                small, scales = _at_most(images, config.page_max_side())
                with timing.step("paddle"):
                    page = paddle.extract(small, doc_type_hint, deep=False)
            except Exception:  # noqa: BLE001 - the readers run as usual
                return None
            _boxes_back(page, scales)
            page.mrz_searched = True
            if not page.mrz_lines and config.time_left() >= config.page_read_seconds() and not _looks_like_a_card(page):
                # no MRZ in the quick reading, and nothing on the page says card: it may be a passport or visa whose MRZ the
                # quick readings missed, so the whole-page MRZ searches run while there is time
                with timing.step("stripMiss.notACardFullSearch"):
                    pass
                return None
            with timing.step("stripMiss.pageReadInTime"):
                pass
            return page
        out = EngineOutput(engine=PaddleOcrEngine.name, mrz_lines=held or None, mrz_confidence=conf if held else None,
                           fields={"stripHeldForReview": True} if held else {})
        out.mrz_searched = True
        with timing.step("stripMiss.answeredInTime"):
            pass
        return out
    if not lines:
        return answer_now("noLines", None)
    if not check_score(lines)[1] and not _passes_once_repaired(lines):
        return answer_now("checkDigit", lines)
    try:
        parsed = parse_mrz(lines)
        # as the pipeline judges it: on the zone with look-alikes in letter-only fields set right (a nationality "UT0" is
        # "UTO"; the pipeline flags the correction and has the form or the page confirm the field, as on the full read)
        broken = sorted({i.rule for i in icao9303.check(parsed.format, parsed.lines) if i.severity == "error"})
        if broken != sorted({i.rule for i in icao9303.check(parsed.format, lines) if i.severity == "error"}):
            missed("lookAlikesSetRight")
    except Exception:  # noqa: BLE001
        return answer_now("parse", None)
    out = EngineOutput(engine=PaddleOcrEngine.name, mrz_lines=lines, mrz_confidence=conf, fields={"stripFirst": True})
    out.mrz_searched = True
    if broken:
        for rule in broken:
            missed("icao." + rule)                     # which rule, counted: no value from the document
        missed("icao")
        # every check digit passes but the zone breaks Doc 9303 as read: the whole page is read when there is time for it;
        # when there is not, this reading is the answer, and the pipeline flags it for a person (icao9303_nonconformant)
        if config.time_left() < config.page_read_seconds():
            out.fields["stripHeldForReview"] = True
            with timing.step("stripMiss.answeredForReview"):
                pass
            return out
        return None
    if _arab_mrz(lines) and config.arabic_printed_fields() and hasattr(paddle, "page_text") and not config.mrz_only():
        if config.time_left() < config.arabic_page_seconds():
            # the page read would end after the answer is due: the MRZ answers, and the Arabic details go to a person
            with timing.step("stripMiss.arabicPageSkipped"):
                pass
            return out
        try:
            with timing.step("paddle.arabicPage"):
                text = paddle.page_text(images, config.arabic_page_langs())
            if text:
                out.fields["textLines"] = text
        except Exception as exc:  # noqa: BLE001 - the MRZ answer stands; the Arabic details are then not read
            log.info("the Arab state's page could not be read (%s)", type(exc).__name__)
    return out


def _agrees_with_quick_look(strip, seen):
    """The strip read by PaddleOCR is the answer only when the quick look's readers read exactly the same lines: two
    independent readers agreeing on the whole MRZ, every check digit passing. The printed page is then not read (no
    printed fields for a document of a state that is not an Arab one). Anything less: None, and the page is read."""
    from .. import config
    from .ensemble import _ALL_FIELDS
    if seen is None or not seen.mrz_lines or seen.mrz_lines != strip.mrz_lines:
        return None
    strip.mrz_confidence = max(strip.mrz_confidence or 0.0, config.agreement_confidence())
    strip.fields = {"mrzOnly": True, "agreedFields": list(_ALL_FIELDS), "readers": ["paddle-ocr", seen.engine]}
    strip.mrz_searched = True
    return strip


def _arab_mrz(lines) -> bool:
    """The MRZ's issuing state (or, on a card, its first line's state) is an Arab state."""
    from ..countries import is_arab_state
    if not lines:
        return False
    return is_arab_state(str(lines[0])[2:5]) or (len(lines) > 1 and is_arab_state(str(lines[1])[10:13]))


def _early_pool():
    """Threads for PaddleOCR's reading started beside the quick look: its own pool, so it never takes a thread the quick
    look's two readers are waiting for."""
    global _early
    with _INSTANCES_LOCK:
        if _early is None:
            from concurrent.futures import ThreadPoolExecutor
            from .. import config
            _early = ThreadPoolExecutor(max_workers=max(config.job_threads(), config.worker_threads(), 1),
                                        thread_name_prefix="paddle-early")
        return _early


class AutoEngine:
    """Default: PaddleOCR (English + Arabic) when it and its verified models are available, otherwise the Tesseract +
    RapidOCR ensemble (Tesseract alone when RapidOCR is not installed)."""
    name = "auto"

    def extract(self, images, doc_type_hint):
        # "card_text" is the card-only endpoint: the printed front of a card, read once by PaddleOCR. No reader searches
        # for an MRZ and no second reader is asked, so a card is answered as soon as its text is read.
        text_only = doc_type_hint == "card_text"
        if text_only:
            doc_type_hint = "gcc_id"
        wants_mrz = doc_type_hint not in ("iqama", "gcc_id")
        from .. import config as _config
        if wants_mrz and not text_only:
            fast = _strip_answer(images, doc_type_hint)
            if fast is not None:
                return fast
        early = None
        if wants_mrz and _config.quick_look_parallel() and _config.fast_first_seconds() > 0:
            # PaddleOCR starts reading at the same time as the quick look instead of after it: when the quick look has no
            # answer (most photos), PaddleOCR is already seconds into the page. When it has one, PaddleOCR's reading is
            # simply not used.
            try:
                paddle_early = get_engine_by_name(PaddleOcrEngine.name)
                import contextvars

                def first_read():
                    strip = _strip_first(paddle_early, images)
                    if strip is not None:
                        return strip
                    with timing.step("paddle"):
                        if hasattr(paddle_early, "mrz_retries"):
                            return paddle_early.extract(images, doc_type_hint, deep=False)
                        return paddle_early.extract(images, doc_type_hint)
                early = _early_pool().submit(contextvars.copy_context().run, first_read)
            except EngineUnavailable:
                early = None
        with timing.step("quickLook"):
            seen: list = []
            quick = self._fast_first(images, doc_type_hint, seen) if wants_mrz else None
        if quick is not None:
            if early is not None and _config.arabic_printed_fields() and _arab_mrz(quick.mrz_lines):
                # A passport of an Arab state: its Arabic details are on the page, and PaddleOCR is already reading it. Its
                # text is waited for here, so the page is not read a third time afterwards just for them.
                try:
                    with timing.step("paddleWait"):
                        page = _wait_early(early)
                    lines = (page.fields or {}).get("textLines") or []
                    if lines:
                        quick.fields = {**(quick.fields or {}), "textLines": lines}
                except Exception as exc:  # noqa: BLE001 - the quick answer stands; the page is read again later if needed
                    log.info("PaddleOCR's page text was not available (%s)", type(exc).__name__)
            return quick
        try:
            paddle = get_engine_by_name(PaddleOcrEngine.name)
            # When an MRZ is expected, PaddleOCR's slow last-chance searches wait until the second pair has had its turn.
            staged = wants_mrz and hasattr(paddle, "mrz_retries")
            shallow = staged or (text_only and hasattr(paddle, "mrz_retries"))
            if early is not None:
                with timing.step("paddleWait"):
                    out = _wait_early(early)
                if (out.fields or {}).get("mrzOnly"):
                    agreed = _agrees_with_quick_look(out, seen[0] if seen else None)
                    if agreed is not None:
                        return agreed
                    if _config.time_left() < _config.page_read_seconds():
                        # no time to read the page before the answer is due: the strip's reading (every check digit
                        # passes) is the answer, and the fields no check digit covers wait for the form or a person
                        with timing.step("deadline.pageReadSkipped"):
                            pass
                        return out
                    with timing.step("paddle"):        # the strip alone did not settle it: the whole page after all
                        out = paddle.extract(images, doc_type_hint, deep=False) if shallow else paddle.extract(images, doc_type_hint)
            else:
                with timing.step("paddle"):
                    out = paddle.extract(images, doc_type_hint, deep=False) if shallow else paddle.extract(images, doc_type_hint)
            if text_only:
                out.mrz_searched = True
                return out
        except EngineUnavailable:
            return get_engine_by_name(EnsembleEngine.name).extract(images, doc_type_hint)
        except Exception as exc:  # noqa: BLE001
            # PaddleOCR is installed and its models are in place, yet it failed (it could not start in this environment, or
            # broke on this image). "auto" promises a reading whenever any reader can give one, so the other pair reads it,
            # and the failure is logged so that it does not go unnoticed.
            log.error("PaddleOCR failed (%s); this document is read by Tesseract + RapidOCR", type(exc).__name__)
            return get_engine_by_name(EnsembleEngine.name).extract(images, doc_type_hint)
        # PaddleOCR reads whole pages. When it finds no MRZ on a document that should have one (a passport small inside a
        # full-page scan, a tilted or glary photo), the ensemble's strip search and rotation search often still succeeds.
        images = getattr(out, "upright_images", None) or images      # a photo taken sideways: the other readers get it upright
        has_text = bool(out.fields.get("textLines"))
        from ..mrz import check_score
        if wants_mrz and has_text and not check_score(out.mrz_lines)[1] and _cut_off(out, images):
            # The photo cuts the MRZ off: no reader can read what is outside the frame, and the slow searches would spend
            # most of a minute proving it. The applicant is asked for a photo with both lines complete.
            out.mrz_searched = True
            out.fields = {**out.fields, "mrzCutOff": True}
            return out
        if wants_mrz and not out.mrz_lines or (not out.mrz_lines and not has_text):
            limited = False
            if has_text and _card_front(out) and not _mrz_trace(out):
                # A card front (a Gulf card, a residence-card front) with nothing on it that looks like an MRZ: the other
                # readers and the slow searches only look for an MRZ, and here they cost half a minute to find none.
                out.mrz_searched = True
                return out
            if _config.time_left() < 1.5:
                # No time left for the slower searches before the answer is due: what was read is the answer.
                out.mrz_searched = True
                return out
            try:
                # The pair gets a time limit only when the page is already known to be a card front with no MRZ (a Gulf
                # card or a residence-card front): a full search there finds nothing and costs twenty seconds. On any other
                # page the pair searches in full: with a limit it reads less thoroughly, and that lost passports it could read.
                from .. import config
                limited = _card_front(out)
                left = config.time_left()
                budget = config.handover_seconds() if limited else 0
                if left != float("inf"):
                    budget = max(0.5, min(budget or left, left - 0.5))
                with timing.step("secondPair"), config.limited_read(budget):
                    second = get_engine_by_name(EnsembleEngine.name).extract(images, doc_type_hint)
            except EngineUnavailable:
                second = None
            if second is not None and second.mrz_lines:
                from ..mrz import second_mrz
                page = [str(l.get("text", "")) for l in out.fields.get("textLines") or []]
                if second_mrz(page, second.mrz_lines):       # PaddleOCR saw another MRZ on the page besides this one
                    second.fields = {**(second.fields or {}), "secondMrz": True}
                return second
            out.mrz_searched = second is not None and not limited      # the pair searched in full: no one need look again
            if staged and _config.time_left() > 3.0:
                try:
                    # the slowest search (straightening the page) only when something on the page looks like an MRZ
                    trace = _mrz_trace(out) or (second is not None and _mrz_trace(second))
                    with timing.step("paddleMrzRetries"):
                        out.mrz_lines, out.mrz_confidence = paddle.mrz_retries(images, straighten=bool(trace))
                except Exception as exc:  # noqa: BLE001 - a failed last look must not lose the text already read
                    log.error("PaddleOCR's last MRZ search failed (%s)", type(exc).__name__)
            if second is not None and not out.mrz_lines and not has_text:
                return second
            if second is None:
                return out
        if out.mrz_lines and _config.time_left() > 1.0:
            with timing.step("secondOpinion"):
                out = self._second_opinion(out, images, doc_type_hint, seen[0] if seen else None)
        return out

    @staticmethod
    def _fast_first(images, doc_type_hint, seen: list | None = None):
        """The quick answer for a clear document: the pair's reading, when both readers agree and every check digit passes.
        None in every other case (off, pair not installed, no MRZ, any doubt), and PaddleOCR then reads as usual."""
        from .. import config
        from ..mrz import check_score
        limit = config.fast_first_seconds()
        if limit <= 0:
            return None
        if config.time_left() != float("inf"):
            limit = max(0.5, min(limit, config.time_left() - 1.0))     # leave time for the answer
        try:
            get_engine_by_name(PaddleOcrEngine.name)          # no PaddleOCR: the pair is the whole reader anyway, unlimited
            with config.quick_look(limit):
                first = get_engine_by_name(EnsembleEngine.name).extract(images, doc_type_hint)
        except Exception:  # noqa: BLE001 - the quick look is optional; any trouble means the normal path
            return None
        if seen is not None:
            seen.append(first)            # kept even when it is not the answer: it may confirm PaddleOCR's reading later
        # Full agreement only: the readers agreeing on line 2 alone leaves the name read once, and that needs the page.
        from .ensemble import _ALL_FIELDS
        agree = set(_ALL_FIELDS) <= set((first.fields or {}).get("agreedFields") or [])
        if first.mrz_lines and agree and check_score(first.mrz_lines)[1]:
            try:
                # a second document in the photo is for the whole-page read to see and report
                if get_engine_by_name(TesseractMrzEngine.name).second_zone(images, first.mrz_lines):
                    return None
            except Exception:  # noqa: BLE001 - the extra look is optional
                pass
            return first
        return None

    @staticmethod
    def _second_opinion(out, images, doc_type_hint, seen=None):
        """The second opinion, then one last resort: when the reading still fails a check digit and the quick look at the
        start had read this same MRZ with every check digit passing (PaddleOCR misread one character of the number), the
        reading the check digits prove is the one to use. Its name line is still for a person to confirm."""
        from ..mrz import check_score as score, same_zone
        best = AutoEngine._ask_the_pair(out, images, doc_type_hint, seen)
        if best.mrz_lines and not score(best.mrz_lines)[1] and seen is not None and seen.mrz_lines \
                and score(seen.mrz_lines)[1] and same_zone(seen.mrz_lines, best.mrz_lines):
            return seen
        return best

    @staticmethod
    def _ask_the_pair(out, images, doc_type_hint, seen=None):
        """PaddleOCR often reads an MRZ correctly but scores it low (0.6 on a phone photo), which sends the whole document to
        review. When its confidence is below the review threshold, the Tesseract + RapidOCR pair reads it too: if they return the
        same lines and every check digit passes, two independent readers agree, and that agreement is the confidence. If the
        pair reads it better (more check digits pass), their reading is used."""
        from .. import config
        from ..mrz import check_score as score
        threshold = config.min_confidence_unprotected()
        if out.mrz_confidence is not None and out.mrz_confidence >= threshold:
            return out
        # The quick look at the start already read the strip with the other readers. The same lines from them, with every
        # check digit passing, is the agreement this step exists to find: no need to read the page again for it.
        if seen is not None and seen.mrz_lines and seen.mrz_lines == out.mrz_lines and score(out.mrz_lines)[1]:
            out.mrz_confidence = max(out.mrz_confidence or 0.0, config.agreement_confidence())
            return out

        try:
            with config.limited_read(config.handover_seconds()):
                second = get_engine_by_name(EnsembleEngine.name).extract(images, doc_type_hint)
        except EngineUnavailable:
            return out
        if not second.mrz_lines:
            return out
        from ..mrz import plausible_reading, same_zone
        if not same_zone(second.mrz_lines, out.mrz_lines) and plausible_reading(second.mrz_lines) and plausible_reading(out.mrz_lines):
            out.fields = {**(out.fields or {}), "secondMrz": True}      # the two readers each read a different document
            return out
        s_out, perfect_out = score(out.mrz_lines)
        s_sec, perfect_sec = score(second.mrz_lines)
        if second.mrz_lines == out.mrz_lines and perfect_out:
            out.mrz_confidence = max(out.mrz_confidence or 0.0, config.agreement_confidence())      # two independent readers agree
            return out
        if s_sec > s_out:
            return second
        return out


def _cut_off(out, images) -> bool:
    try:
        import io
        from PIL import Image, ImageOps
        from ..mrz import cut_off
        sizes = [ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).size for raw in images]
        return cut_off(out.fields.get("textLines") or [], sizes)
    except Exception:  # noqa: BLE001 - not being able to tell is not a reason to stop reading
        return False


def _card_front(out) -> bool:
    """True when the text PaddleOCR read shows a card side that carries no MRZ: it names a Gulf state or carries a Gulf ID
    label, or it has the title of a residence card."""
    lines = (out.fields or {}).get("textLines") or []
    if not lines:
        return False
    from ..permits import kind_of
    from ..visual_zone import gulf_evidence
    named, labelled = gulf_evidence(lines)
    return bool(named or labelled or kind_of(lines))


def _mrz_trace(out) -> bool:
    """True when some line of the text read from the page looks like part of an MRZ (filler characters in a run of capitals
    and digits). A page with no such line is very unlikely to carry an MRZ the slow searches could still find."""
    import re
    for line in (out.fields or {}).get("textLines") or []:
        text = re.sub(r"\s+", "", str(line.get("text", ""))).upper()
        if len(text) >= 12 and text.count("<") >= 2 and re.fullmatch(r"[A-Z0-9<«‹]+", text):
            return True
    return False


def get_engine() -> Engine:
    """The engine chosen by OCR_ENGINE (default: auto = PaddleOCR if available, else Tesseract)."""
    from .. import config
    return get_engine_by_name(config.ocr_engine())


def get_engine_by_name(name: str) -> Engine:
    """One engine instance per name, so models are loaded once, not on every request."""
    if name not in _REGISTRY:
        raise EngineUnavailable(f"Unknown OCR_ENGINE: {name}")
    if name not in _INSTANCES:
        with _INSTANCES_LOCK:                      # two first requests must not build two sets of models
            if name not in _INSTANCES:
                _INSTANCES[name] = _REGISTRY[name]()
    return _INSTANCES[name]


__all__ = ["Engine", "EngineOutput", "EngineUnavailable", "get_engine", "get_engine_by_name"]
