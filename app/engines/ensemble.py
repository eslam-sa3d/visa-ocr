"""Tesseract and RapidOCR read the same page; agreement between two independent readers is the confidence signal.

* both give identical MRZ lines            -> mrz_confidence = AGREEMENT_CONFIDENCE (default 0.99), if they also pass check digits
* they differ                              -> the reading with more passing check digits wins, no confidence (a person checks)
* only one reader finds an MRZ             -> that reading, no confidence
* RapidOCR not installed                   -> Tesseract alone, no confidence (same as before)
Agreement is only trusted when every check digit passes: two engines can share a mistake that the check digits cannot see."""
from __future__ import annotations

import contextvars
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .. import config as app_config

from ..mrz import MrzError, check_score, parse_mrz
from .base import EngineOutput, EngineUnavailable
from .rapid_ocr import RapidOcrEngine
from .tesseract_mrz import TesseractMrzEngine
from .tesseract_text import read_text_lines


log = logging.getLogger("visa-ocr")

agreement_confidence = app_config.agreement_confidence
_score = check_score

PAGE_TEXT_SECONDS = 6.0            # time for reading the printed page when there is no hard limit
MIN_PAGE_TEXT_SECONDS = 0.5        # with less than this left of a hard limit, the printed page is not read
MIN_PRINTED_VALUE = 5              # shortest optional-data value looked for on the printed page

_pool: ThreadPoolExecutor | None = None
_pool_lock = threading.Lock()


def _readers_pool() -> ThreadPoolExecutor:
    """One pool for the life of the process (two reader calls per job in flight), instead of a new one per request."""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadPoolExecutor(max_workers=2 * max(app_config.job_threads(), app_config.worker_threads(), 1),
                                           thread_name_prefix="reader")
    return _pool


def _printed_choice(pa, pb, page_text: list[dict] | None) -> int | None:
    """0 or 1 when the printed page shows the optional data exactly as ONE of the two readings has it (the personal number is
    printed on the page as well as in the MRZ); None when it shows neither, or both."""
    def norm(t: str) -> str:
        return re.sub(r"[^A-Z0-9]", "", str(t).upper())
    va, vb = norm(pa.optional_data), norm(pb.optional_data)
    if va == vb or min(len(va), len(vb)) < MIN_PRINTED_VALUE:
        return None
    tokens = {norm(ln.get("text", "")) for ln in page_text or []}
    tokens |= {norm(w) for ln in page_text or [] for w in str(ln.get("text", "")).split()}
    seen_a, seen_b = va in tokens, vb in tokens
    if seen_a == seen_b:
        return None
    return 0 if seen_a else 1


_ALL_FIELDS = ("documentNumber", "nationality", "sex", "issuingState", "documentType", "names")
_KEY_FIELDS = ("format", "type_code", "issuing_state", "surname", "given_names", "document_number", "nationality", "birth_date",
               "sex", "expiry_date")


def _agree_except_optional(a: list[str], b: list[str], page_text: list[dict] | None = None) -> tuple[list[str], bool] | None:
    """Two readings that both pass every check digit and give the same value for every field except the optional data.
    Returns (the lines to use, whether the printed page settled the difference), or None. Not for visas: their optional data
    has no check digit at all.

    Where the readings differ, the character that fits the rest of that optional field is taken (a digit in a field of digits,
    a letter in a field of letters); the field is still reported as unconfirmed."""
    try:
        pa, pb = parse_mrz(a), parse_mrz(b)
    except MrzError:
        return None
    if not (pa.valid and pb.valid) or pa.format in ("MRVA", "MRVB") or pa.corrected_fields or pb.corrected_fields:
        return None
    name_a, name_b = (a[2], b[2]) if len(a) == 3 else (a[0], b[0])
    # Every key field as parsed, names included: one '<' against '<<' moves the split between surname and given names, so
    # equal letters are not equal names.
    if any(getattr(pa, f) != getattr(pb, f) for f in _KEY_FIELDS):
        return None
    if name_a != name_b:              # same parsed names, only trailing filler counts differ: keep the better-formed line
        keep = name_a if name_a.count("<") >= name_b.count("<") else name_b
        a = [keep if ln == name_a else ln for ln in a]
        b = [keep if ln == name_b else ln for ln in b]
        pa, pb = parse_mrz(a), parse_mrz(b)
    if len(a) != len(b) or any(len(x) != len(y) for x, y in zip(a, b)):
        return None
    printed = _printed_choice(pa, pb, page_text)
    if printed is not None:
        return (a, b)[printed], True
    merged = []
    for la, lb in zip(a, b):
        out = list(la)
        for i, (x, y) in enumerate(zip(la, lb)):
            if x != y:
                near = [c for c in la[max(0, i - 6):i + 7] if c.isalnum() and c not in (x, y)]
                digits = sum(c.isdigit() for c in near)
                want_digit = digits * 2 >= len(near)
                out[i] = next((c for c in (x, y) if c.isdigit() == want_digit), x)
        merged.append("".join(out))
    try:
        pm = parse_mrz(merged)
    except MrzError:
        return a, False
    return (merged if pm.valid and all(getattr(pm, f) == getattr(pa, f) for f in _KEY_FIELDS) else a), False


def _squash(lines: list[str]) -> list[str]:
    """Lines with every run of fillers reduced to one. RapidOCR reads the letters and digits of an MRZ well but cannot count
    repeated fillers (its decoder merges them), so two readings are compared on what they say, not on how many '<' they show."""
    return [re.sub(r"<+", "<", ln).rstrip("<") for ln in lines]


def _repairs(lines: list[str]) -> int:
    try:
        p = parse_mrz(lines)
    except MrzError:
        return 99
    return len(p.corrected_fields) + len(p.repaired_fields)


def _name_line(lines: list[str]) -> str:
    return lines[2] if len(lines) == 3 else lines[0]


def _names_cleaned(p) -> bool:
    """Letters were removed from the name line as misread fillers: the name is a guess, not a reading."""
    return any(str(c).startswith("line") and "removed" in str(c) for c in p.corrected_fields)


def _agreed_fields(a: list[str], b: list[str]) -> list[str]:
    """Fields with the same value in two readings that BOTH pass every check digit. Two independent readers giving the same
    value is the evidence for a field no check digit covers, so it is taken field by field: a misread letter in the name does
    not make the nationality or the sex uncertain."""
    try:
        pa, pb = parse_mrz(a), parse_mrz(b)
    except MrzError:
        return []
    if not (pa.valid and pb.valid) or pa.format != pb.format:
        return []
    out = [name for name, attrs in (("documentNumber", ("document_number",)), ("nationality", ("nationality",)), ("sex", ("sex",)),
                                    ("issuingState", ("issuing_state",)), ("documentType", ("type_code",)),
                                    ("names", ("surname", "given_names")))
           if all(getattr(pa, x) == getattr(pb, x) for x in attrs)]
    # Names, issuing state and type are agreed only on equal parsed values, never on letters alone (see _squash): a reader that
    # cannot count fillers cannot confirm where the surname ends.
    if "names" in out and (_names_cleaned(pa) or _names_cleaned(pb)):
        out.remove("names")          # a name that needed letters removed is not evidence
    return out


def _differences(a: list[str] | None, b: list[str] | None) -> list[dict]:
    """Where two MRZ readings differ: line, position, and the character each reader saw (first 12 only)."""
    out: list[dict] = []
    if not a or not b:
        return out
    if len(a) != len(b):
        return [{"lines": [len(a), len(b)]}]
    for n, (la, lb) in enumerate(zip(a, b), 1):
        if len(la) != len(lb):
            out.append({"line": n, "length": [len(la), len(lb)]})
        for i, (x, y) in enumerate(zip(la, lb), 1):
            if x != y and len(out) < 12:
                out.append({"line": n, "position": i, "tesseract": x, "rapidocr": y})
    return out


class EnsembleEngine:
    @staticmethod
    def _text_fields(images, started: float | None = None) -> dict:
        """No MRZ on the page (Iqama, GCC IDs): return Arabic + English text lines for the ID-card reader. `started` is when
        this job's reading began: with a hard limit set, the text read only gets what the MRZ search left of it."""
        left = None
        if app_config.strip_only():
            return {}            # a quick look for an MRZ strip: the printed text is someone else's job
        if started is not None and app_config.ocr_deadline():
            left = max(0.0, app_config.ocr_deadline() - (time.monotonic() - started))
            if left < 0.3:
                return {}        # the MRZ search used the whole limit; a card without an MRZ needs its document type chosen
        try:
            lines = read_text_lines(images, budget_seconds=left)
        except EngineUnavailable:
            return {}
        return {"textLines": lines} if lines else {}

    name = "ensemble"

    def __init__(self) -> None:
        self.tesseract = TesseractMrzEngine()
        self.rapid = RapidOcrEngine()

    def _read_both(self, images, doc_type_hint):
        """Run Tesseract and RapidOCR side by side. Returns (tesseract output or None, rapidocr output or None, seconds each
        took). Raises only when neither reader produced an answer."""
        # The two readers run side by side: Tesseract is a separate process and RapidOCR releases the interpreter lock, so on two
        # or more cores the wait is the slower of the two, not the sum.
        took: dict[str, float] = {}

        def timed(name, engine):
            t0 = time.monotonic()
            try:
                return engine.extract(images, doc_type_hint)
            finally:
                took[name] = round(time.monotonic() - t0, 2)

        pool = _readers_pool()
        # each reader runs in a copy of this call's context, so a limit set with config.limited_read() reaches it
        ft = pool.submit(contextvars.copy_context().run, timed, "tesseract", self.tesseract)
        fr = pool.submit(contextvars.copy_context().run, timed, "rapidocr", self.rapid)
        # Either reader can be missing (not installed) or fail on one image (a Tesseract timeout, a decoder error). The other
        # one's reading still stands; it is then a single reading, so it carries no agreement and goes to review as usual.
        results, failures = {}, {}
        for name, fut in (("tesseract", ft), ("rapidocr", fr)):
            try:
                results[name] = fut.result()
            except EngineUnavailable as exc:
                failures[name] = exc
            except Exception as exc:  # noqa: BLE001
                log.warning("%s reader failed on this document: %s", name, type(exc).__name__)
                failures[name] = exc
        if not results:
            first = failures["tesseract"]
            if isinstance(first, EngineUnavailable) and isinstance(failures["rapidocr"], EngineUnavailable):
                raise first
            raise failures["rapidocr"] if isinstance(first, EngineUnavailable) else first
        return results.get("tesseract"), results.get("rapidocr"), took

    def _decide(self, t, r, took: dict, images, started: float):
        """Compare the two readings and choose, by the first of these that applies: same characters with different filler
        counts, identical, a proven line 2 from the second reader, a shared line 2, agreement on everything but the optional
        data, or else the reading with more check digits passing."""
        readers = {"tesseract": bool(t.mrz_lines), "rapidocr": bool(r.mrz_lines), "seconds": took,
                   "agree": bool(t.mrz_lines) and t.mrz_lines == r.mrz_lines, "differences": _differences(t.mrz_lines, r.mrz_lines)}
        lone = (r.fields or {}).get("mrzLine2") if not r.mrz_lines else None
        for rule in (self._filler_counts_differ, self._identical, self._assembled_line2, self._shared_line2,
                     self._optional_data_only):
            chosen = rule(t, r, readers, lone)
            if chosen is not None:
                return chosen
        return self._best_of(t, r, readers, images, started)

    def _filler_counts_differ(self, t, r, readers: dict, lone):
        if not (t.mrz_lines and r.mrz_lines and t.mrz_lines != r.mrz_lines and _squash(t.mrz_lines) == _squash(r.mrz_lines)):
            return None
        # Same letters and digits in the same order; only the filler counts differ. Keep the reading whose counts make a
        # valid MRZ, and treat the two as agreeing.
        # Of the readings with a valid MRZ, prefer one whose name line has a '<<' separator: the reader that merged it lost
        # where the surname ends.
        valid = [x for x in (t, r) if _score(x.mrz_lines)[1]]
        keep = next((x for x in valid if re.search(r"[A-Z]<<[A-Z]", _name_line(x.mrz_lines))), valid[0] if valid else None)
        if keep is None:
            return None
        other = r if keep is t else t
        try:
            pk, po = parse_mrz(keep.mrz_lines), parse_mrz(other.mrz_lines)
            same = all(getattr(pk, f) == getattr(po, f) for f in ("type_code", "issuing_state", "surname", "given_names"))
        except MrzError:
            pk, same = None, False
        if same and pk is not None and not _names_cleaned(pk):
            readers["agree"] = "same characters, filler counts differ"
            return EngineOutput(engine=self.name, mrz_lines=keep.mrz_lines, mrz_confidence=agreement_confidence(),
                                fields={**r.fields, "readers": readers, "agreedFields": list(_ALL_FIELDS)})
        # The letters agree but the filler counts give different names, type or state (one '<' for '<<' moves the split
        # between surname and given names), or the name needed clean-up: only one reading shows where the fillers are, so
        # only the fields that parse the same in both are confirmed, and the rest goes to the other evidence or a person.
        agreed = []
        if pk is not None:
            agreed = [name for name, attrs in (("documentNumber", ("document_number",)), ("nationality", ("nationality",)),
                                               ("sex", ("sex",)), ("issuingState", ("issuing_state",)),
                                               ("documentType", ("type_code",)), ("names", ("surname", "given_names")))
                      if all(getattr(pk, x) == getattr(po, x) for x in attrs)]
            if _names_cleaned(pk) and "names" in agreed:
                agreed.remove("names")
        readers["agree"] = "same characters, filler counts differ; " + (", ".join(agreed) or "no field") + " confirmed"
        return EngineOutput(engine=self.name, mrz_lines=keep.mrz_lines, mrz_confidence=None,
                            fields={**r.fields, "readers": readers, **({"agreedFields": agreed} if agreed else {})})

    def _identical(self, t, r, readers: dict, lone):
        if not (t.mrz_lines and r.mrz_lines and t.mrz_lines == r.mrz_lines):
            return None
        score, perfect = _score(t.mrz_lines)
        conf = agreement_confidence() if perfect else None
        return EngineOutput(engine=self.name, mrz_lines=t.mrz_lines, mrz_confidence=conf,
                            fields={**r.fields, "readers": readers, **({"agreedFields": list(_ALL_FIELDS)} if perfect else {})})

    def _assembled_line2(self, t, r, readers: dict, lone):
        if not (lone and t.mrz_lines and len(t.mrz_lines) == 2 and len(t.mrz_lines[0]) == 44 and t.mrz_lines[1] != lone):
            return None
        # The second reader got only line 2, with every check digit passing, and the first reader's line 2 is different.
        # Use the proven line 2 with the first reader's name line. Names stay unverified: only one reader saw them.
        if _score(t.mrz_lines)[1] or not _score([t.mrz_lines[0], lone])[1]:
            return None
        readers["assembled"] = "line 1 from tesseract, line 2 from rapidocr"
        return EngineOutput(engine=self.name, mrz_lines=[t.mrz_lines[0], lone], mrz_confidence=None,
                            fields={"readers": readers, "textLines": r.fields.get("textLines") or []})

    def _shared_line2(self, t, r, readers: dict, lone):
        readers["rapidocrLine2Only"] = bool(lone)
        if not (lone and t.mrz_lines and len(t.mrz_lines) == 2 and t.mrz_lines[1] == lone and _score(t.mrz_lines)[1]):
            return None
        # Both readers read the same line 2 and it passes every check: number, dates, sex and nationality are confirmed twice.
        readers["agree"] = "line 2"
        return EngineOutput(engine=self.name, mrz_lines=t.mrz_lines, mrz_confidence=None,
                            fields={"readers": readers, "agreedFields": ["documentNumber", "nationality", "sex"],
                                    "textLines": r.fields.get("textLines") or []})

    def _optional_data_only(self, t, r, readers: dict, lone):
        if not (t.mrz_lines and r.mrz_lines):
            return None
        settled_optional = _agree_except_optional(t.mrz_lines, r.mrz_lines, (r.fields or {}).get("textLines"))
        if settled_optional and settled_optional[1]:
            # The readers differ only inside the optional data, and the printed page shows that value exactly as one of
            # them read it: three sources, two agree. Nothing is left unconfirmed.
            readers["agree"] = "all fields; optional data settled by the printed page"
            return EngineOutput(engine=self.name, mrz_lines=settled_optional[0], mrz_confidence=agreement_confidence(),
                                fields={**r.fields, "readers": readers, "agreedFields": list(_ALL_FIELDS)})
        merged = settled_optional[0] if settled_optional else None
        if not merged:
            return None
        # Every field a decision rests on is identical in both readings; they differ only inside the optional data
        # (personal number), at characters its check digit cannot tell apart. The rest is confirmed; that field is not.
        readers["agree"] = "all fields except optional data"
        return EngineOutput(engine=self.name, mrz_lines=merged, mrz_confidence=agreement_confidence(),
                            fields={**r.fields, "readers": readers, "unconfirmedFields": ["optionalData"],
                                    "agreedFields": list(_ALL_FIELDS)})

    def _best_of(self, t, r, readers: dict, images, started: float):
        candidates = [x for x in (t, r) if x.mrz_lines]
        if not candidates:
            return EngineOutput(engine=self.name, mrz_lines=None, fields=self._text_fields(images, started))
        # Best check-digit score wins. On a tie the cleaner reading wins: one that needed no repair and no letters removed from
        # the name line, and then the one with more fillers (a filler run read as K, S, E ... is the usual damage).
        best = max(candidates, key=lambda x: (_score(x.mrz_lines)[0], -_repairs(x.mrz_lines), "".join(x.mrz_lines).count("<")))
        extra = {**(r.fields if r.mrz_lines else {"textLines": (r.fields or {}).get("textLines") or []}), "readers": readers}
        agreed = _agreed_fields(t.mrz_lines, r.mrz_lines) if t.mrz_lines and r.mrz_lines else []
        if agreed:
            readers["agree"] = "fields: " + ", ".join(agreed)
            extra["agreedFields"] = agreed
            if "documentNumber" not in agreed:
                extra["numberDisputed"] = True      # both readings pass the check digit with different numbers
        return EngineOutput(engine=self.name, mrz_lines=best.mrz_lines, mrz_confidence=None, fields=extra)

    def extract(self, images, doc_type_hint):
        started = time.monotonic()
        if doc_type_hint in ("iqama", "gcc_id"):                 # no MRZ on these cards: skip the slow MRZ search
            fields = self._text_fields(images)
            if fields:
                return EngineOutput(engine=self.name, mrz_lines=None, fields=fields)
        t, r, took = self._read_both(images, doc_type_hint)
        if r is None:                                   # RapidOCR not installed or failed: Tesseract alone, as before
            if not t.mrz_lines:
                t.fields = self._text_fields(images, started)
            return t
        if t is None:                                   # Tesseract failed: RapidOCR alone; one reader, so no agreement
            fields = dict(r.fields or {})
            if not r.mrz_lines:
                fields.update(self._text_fields(images, started))
            fields["readers"] = {"tesseract": False, "rapidocr": bool(r.mrz_lines), "seconds": took, "agree": False,
                                 "differences": [], "failed": ["tesseract"]}
            return EngineOutput(engine=self.name, mrz_lines=r.mrz_lines, mrz_confidence=r.mrz_confidence, fields=fields)
        # Why a result was or was not confirmed, for the reviewer and for support: which reader found the MRZ, how long each
        # took, and where the two readings differ.
        # The printed page is only needed when the two readers do not settle everything between them. It is read then, in
        # whatever time is left (always when there is no hard limit).
        settled = bool(t.mrz_lines) and t.mrz_lines == r.mrz_lines and _score(t.mrz_lines)[1]
        if (t.mrz_lines or r.mrz_lines) and not settled and not (r.fields or {}).get("textLines") and not app_config.strip_only():
            limit = app_config.ocr_deadline()
            left = (limit - (time.monotonic() - started)) if limit else PAGE_TEXT_SECONDS
            if left > MIN_PAGE_TEXT_SECONDS:
                try:
                    t0 = time.monotonic()
                    r.fields = {**(r.fields or {}), "textLines": self.rapid.page_text(images, left)}
                    took["pageText"] = round(time.monotonic() - t0, 2)
                except Exception as exc:  # noqa: BLE001 - the page text is extra evidence, never a reason to fail the read
                    log.warning("printed-page read failed: %s", type(exc).__name__)
        return self._decide(t, r, took, images, started)
