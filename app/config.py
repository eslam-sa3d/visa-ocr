"""Runtime settings, read from environment variables at call time (so tests and operators can change them)."""
from __future__ import annotations

import contextlib
import contextvars
import os


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _flag(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def max_files() -> int: return _int("MAX_FILES", 4)
def max_bytes() -> int: return _int("MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
def max_pixels() -> int: return _int("MAX_IMAGE_PIXELS", 40_000_000)      # decoded size cap per image
def max_lossless_pixels() -> int:                              # PNG and WebP: no reduced-scale decode, so held full size
    return min(max_pixels(), _int("MAX_LOSSLESS_PIXELS", 16_000_000))
def min_side() -> int: return _int("MIN_IMAGE_SIDE", 64)
def max_aspect() -> int: return max(1, _int("MAX_IMAGE_ASPECT", 20))        # longest side / shortest side
def bad_key_limit_per_minute() -> int: return _int("BAD_KEY_LIMIT_PER_MIN", 10)     # wrong-key attempts per client address
def housekeeping_seconds() -> int: return max(30, _int("HOUSEKEEPING_SECONDS", 300))   # expired-data sweep interval
def training_retention_days() -> int: return _int("TRAINING_RETENTION_DAYS", 30)       # 0 keeps training data until you purge it
def ocr_timeout() -> int: return max(1, _int("OCR_TIMEOUT_SECONDS", 60))     # per Tesseract call
def max_body_bytes() -> int: return max_files() * max_bytes() + 1024 * 1024 # whole multipart request
def max_json_body_bytes() -> int: return max(1024, _int("MAX_JSON_BODY_BYTES", 16 * 1024))  # every /v1 route but the uploads
def body_read_seconds() -> float: return max(1.0, _float("BODY_READ_SECONDS", 60.0))   # the whole body must arrive within this
def job_ttl_seconds() -> int: return _int("JOB_TTL_MINUTES", 60) * 60       # personal data is deleted after this
def job_db_path() -> str: return os.environ.get("JOB_DB_PATH", "")          # empty: keep jobs in memory
def max_pending_jobs() -> int:                                    # uploads allowed to wait: 32 for each reader unless set
    from . import readers
    return _int("MAX_PENDING_JOBS", 32 * readers.count())
def rate_limit_per_minute() -> int: return _int("RATE_LIMIT_PER_MIN", 60)   # 0 disables
def max_pending_per_key() -> int:
    """Uploads one API key may have waiting or being read, so one caller cannot take the whole queue. MAX_PENDING_PER_KEY
    sets it (0 = no limit of its own); a key's "max_pending" in API_KEYS_FILE overrides it for that key. Unset: half the
    queue when more than one key may upload, no limit of its own when only one may."""
    raw = os.environ.get("MAX_PENDING_PER_KEY", "").strip()
    if raw:
        return max(0, _int("MAX_PENDING_PER_KEY", 0))
    from . import security
    return max(1, max_pending_jobs() // 2) if security.uploading_keys() > 1 else 0
def trust_proxy() -> bool: return _flag("TRUST_PROXY")


def _proxy_networks(raw: str) -> tuple[list, list[str]]:
    import ipaddress  # noqa: WPS433
    nets, bad = [], []
    for item in (s.strip() for s in raw.split(",")):
        if not item:
            continue
        try:
            nets.append(ipaddress.ip_network(item, strict=True))
        except ValueError:
            bad.append(item)
    return nets, bad


def trusted_proxies() -> tuple | None:
    """TRUSTED_PROXIES: the addresses (IPs or CIDRs, comma-separated) of the proxies whose X-Forwarded-For is believed when
    TRUST_PROXY=1. None when unset (every peer is believed, as before); () when set but holding no usable entry (no peer is)."""
    raw = os.environ.get("TRUSTED_PROXIES", "")
    if not raw.strip():
        return None
    return tuple(_proxy_networks(raw)[0])
def ocr_concurrency() -> int: return 1    # kept for callers; PaddleOCR reads one document at a time (predictors are not thread-safe)
def include_text_lines() -> bool: return _flag("INCLUDE_TEXT_LINES")        # raw OCR text is personal data: off by default

# review policy
def min_confidence_unprotected() -> float: return _float("MIN_CONFIDENCE_UNPROTECTED", 0.97)  # names, nationality, sex
def min_confidence_visual() -> float: return _float("MIN_CONFIDENCE_VISUAL", 0.85)
def visual_zone_auto_accept() -> bool: return _flag("VISUAL_ZONE_AUTO_ACCEPT")                # default: always human review
def database_url() -> str:
    """postgresql://... enables the PostgreSQL queue. DATABASE_URL_FILE names a file holding it (a mounted secret), so the
    password is not in the process environment."""
    path = os.environ.get("DATABASE_URL_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError as exc:
            raise RuntimeError(f"DATABASE_URL_FILE cannot be read: {type(exc).__name__}") from exc
    return os.environ.get("DATABASE_URL", "")
def worker_threads() -> int:                                                # in-process workers when using PostgreSQL (0 = API only)
    from . import readers
    return max(0, _int("WORKER_THREADS", readers.count()))
def job_stale_seconds() -> int: return max(30, _int("JOB_STALE_SECONDS", 300))   # a claim not renewed for this long is retried
def job_max_attempts() -> int: return max(1, _int("JOB_MAX_ATTEMPTS", 3))
def db_statement_timeout_ms() -> int: return max(1000, _int("DB_STATEMENT_TIMEOUT_MS", 15000))
def worker_poll_seconds() -> float: return min(5.0, max(0.05, _float("WORKER_POLL_SECONDS", 0.2)))   # idle wait between queue checks
def optional_data_review() -> bool: return _flag("OPTIONAL_DATA_REVIEW")   # force review when only optional data is unconfirmed
def job_threads() -> int:                                                   # in-process OCR jobs at a time (no PostgreSQL queue)
    from . import readers                                                   # one job per reader unless set
    return max(1, _int("JOB_THREADS", readers.count()))
# Time for the second reading of a card with a missing field. Its first pass always runs; 0 = no limit (every pass).
def second_card_reader_seconds() -> float: return max(0.0, _float("OCR_SECOND_CARD_SECONDS", 3.0))
def text_read_seconds() -> float: return max(1.0, _float("OCR_TEXT_SECONDS", 20.0))   # ID-card text reader budget with no deadline
def max_text_lines() -> int: return max(20, _int("MAX_TEXT_LINES", 250))    # OCR lines parsed per card job
def job_max_seconds() -> int: return max(30, _int("JOB_MAX_SECONDS", 600))  # a job still running after this is marked failed
def idempotency_seconds() -> int: return max(0, _int("IDEMPOTENCY_SECONDS", 24 * 3600))   # an Idempotency-Key is remembered this long (at most the job's life)
def response_deadline_seconds() -> float:
    """The most an upload may take, from the moment it arrives to its answer (RESPONSE_DEADLINE_SECONDS, default 20).
    The reading plans its steps inside it: the quick MRZ strip first, the slower searches only while time is left, and
    whatever was read by then is the answer (what was not read goes to a person)."""
    return min(110.0, max(2.0, _float("RESPONSE_DEADLINE_SECONDS", 20.0)))


def extract_wait_seconds() -> float:
    """How long an upload waits for its own reading, counted from its arrival: RESPONSE_DEADLINE_SECONDS unless
    EXTRACT_WAIT_SECONDS says otherwise. A reading still not finished is answered 504 timed_out."""
    return min(110.0, max(2.0, _float("EXTRACT_WAIT_SECONDS", response_deadline_seconds())))


def enlarged_read_seconds() -> float:
    """A small page is read a second time enlarged only when at least this many seconds are left before the answer is due
    (ENLARGED_READ_SECONDS, default 8: the enlarged reading and the steps after it). With less, the first reading stands, so
    a busy server answers in time instead of timing out."""
    return max(0.0, _float("ENLARGED_READ_SECONDS", 8.0))


def full_enlarged_read_seconds() -> float:
    """A small page whose document number is still unsure after the enlarged MRZ strip is read is read again whole, enlarged,
    only when at least this many seconds are left (FULL_ENLARGED_READ_SECONDS, default 14: that reading can take 10 s on a
    worn photo, plus the steps after it)."""
    return max(0.0, _float("FULL_ENLARGED_READ_SECONDS", 14.0))


def page_read_seconds() -> float:
    """How long reading the whole page takes when the MRZ strip did not settle it (PAGE_READ_SECONDS, default 6: the quick
    look and PaddleOCR's page read on a 4 to 15 core server). A strip reading whose check digits all pass but which breaks
    ICAO 9303 is answered at once, for a person to check, when less time than this is left before the deadline."""
    return max(0.0, _float("PAGE_READ_SECONDS", 6.0))


def arabic_page_seconds() -> float:
    """How long reading an Arab state's data page takes once the MRZ is read from its strip (ARABIC_PAGE_SECONDS, default
    2.5; 2.2 s on the build Mac). With less time than this left before the deadline, the page is not read."""
    return max(0.0, _float("ARABIC_PAGE_SECONDS", 2.5))


def min_read_seconds() -> float:
    """The least time a reading needs (MIN_READ_SECONDS, default 1.5). An upload that waited in the queue until less than
    this is left of its reading budget is not read: it is answered as busy, and the reader takes the next upload."""
    return max(0.0, _float("MIN_READ_SECONDS", 1.5))


def page_max_side() -> int:
    """PAGE_MAX_SIDE (default 1600): a page with no MRZ in its strip (a card front on the documents endpoint) has its text
    found on a copy at most this many pixels on its long side; a 12-megapixel phone photo took 3.5 s at full size."""
    return int(max(0.0, _float("PAGE_MAX_SIDE", 1600)))


def second_card_reader_min_seconds() -> float:
    """SECOND_CARD_READER_MIN_SECONDS (default 3): Tesseract reads a card again for fields PaddleOCR missed only when this
    much time is left before the answer is due (one reading of a phone photo took 2.9 to 3.2 s on the build Mac)."""
    return max(0.0, _float("SECOND_CARD_READER_MIN_SECONDS", 3.0))


def warm_up_max_seconds() -> float:
    """WARM_UP_MAX_SECONDS (default 180): the longest the service reports "not ready" while its readers load their models."""
    return max(0.0, _float("WARM_UP_MAX_SECONDS", 180.0))


_MRZ_ONLY_HINTS = ("passport_mrz", "visa_sticker", "western_residence_card")    # pipeline.PASSPORT_MRZ, VISA_STICKER, WESTERN_CARD


def mrz_only_deadline_seconds() -> float:
    """The deadline of the MRZ-only endpoints (passports, visas, residence cards) when MRZ_ONLY_ENDPOINTS is on
    (MRZ_ONLY_DEADLINE_SECONDS, default 5, never more than RESPONSE_DEADLINE_SECONDS). Measured on 225 real passports on one
    core: every answer within 5 s, 13% more asked to retake than with 20 s."""
    return min(response_deadline_seconds(), max(2.0, _float("MRZ_ONLY_DEADLINE_SECONDS", 5.0)))


def deadline_for(hint: str | None) -> float:
    """The answer deadline of an upload with this endpoint hint."""
    if hint in _MRZ_ONLY_HINTS and mrz_only_endpoints():
        return mrz_only_deadline_seconds()
    return response_deadline_seconds()


def reading_budget_for(hint: str | None) -> float:
    """The reading's own share of deadline_for(hint): what is left after taking in the upload and answering (0.6 s)."""
    return max(1.0, deadline_for(hint) - 0.6)


def extract_wait_for(hint: str | None) -> float:
    """How long an upload with this hint waits for its reading before answering 504 timed_out."""
    if hint in _MRZ_ONLY_HINTS and mrz_only_endpoints():
        return min(extract_wait_seconds(), mrz_only_deadline_seconds())
    return extract_wait_seconds()


def reading_budget_seconds() -> float:
    """The reading's own share of the deadline: what is left after taking in the upload and answering (0.6 s)."""
    return max(1.0, response_deadline_seconds() - 0.6)


# The MRZ strip, read alone and enlarged by PaddleOCR (about 0.1 s), answers first: every check digit passing and the
# zone conforming to ICAO 9303 is the answer for a document of a state that is not an Arab one; an Arab state's page is
# then read for its Arabic details. STRIP_FIRST=0: the readers run as before (the quick look first).
def strip_first() -> bool: return _flag("STRIP_FIRST", True)


def arabic_page_crop() -> bool:
    """ARABIC_PAGE_CROP (default on): once the MRZ is read from its strip, an Arab state's page is read from the passport's
    data page only (placed from the MRZ, straightened, at most 1400 px across the MRZ), not from the whole photo."""
    return _flag("ARABIC_PAGE_CROP", True)


def arabic_page_langs() -> tuple[str, ...]:
    """Languages the page of an Arab state's passport is read in once its MRZ is known (ARABIC_PAGE_LANGS, default "ar":
    the Arabic recogniser reads Latin print too; "en,ar" reads every box in English first, as before)."""
    v = tuple(x.strip() for x in os.environ.get("ARABIC_PAGE_LANGS", "ar").split(",") if x.strip())
    return v or ("ar",)


_answer_by: contextvars.ContextVar[float | None] = contextvars.ContextVar("answer_by", default=None)


@contextlib.contextmanager
def answer_by(seconds: float | None):
    """The work inside this block must be done within `seconds` (None: no limit); time_left() says how much remains."""
    import time as _time
    token = _answer_by.set(None if seconds is None else _time.monotonic() + max(0.0, seconds))
    try:
        yield
    finally:
        _answer_by.reset(token)


def time_left() -> float:
    """Seconds left before the answer is due (infinite outside answer_by)."""
    import time as _time
    at = _answer_by.get()
    return float("inf") if at is None else at - _time.monotonic()


_page_langs: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("page_langs", default=None)


@contextlib.contextmanager
def page_langs(langs):
    """PaddleOCR reads the page in these languages only, inside this block."""
    token = _page_langs.set(tuple(langs) if langs else None)
    try:
        yield
    finally:
        _page_langs.reset(token)


def current_page_langs() -> tuple | None:
    return _page_langs.get()
def single_host() -> bool: return _flag("SINGLE_HOST")      # operator confirms one host: SQLite or memory jobs allowed in production
def model_hot_swap() -> bool:
    """Running readers switch to a newly activated model when the manifest changes. Off in production by default: there a new
    model is a new image and a rolling update. MODEL_HOT_SWAP=1 turns it on (the single-host training set-up)."""
    return _flag("MODEL_HOT_SWAP", not production())
def paddle_engine() -> str:
    """How PaddleOCR's models are run: "paddle" (PaddlePaddle, the default) or "onnxruntime" (the same models converted to
    ONNX by tools/make_onnx_models.py; used only when those are registered, else PaddlePaddle). PADDLE_ENGINE."""
    v = os.environ.get("PADDLE_ENGINE", "paddle").strip().lower()
    return v if v in ("paddle", "onnxruntime") else "paddle"
def paddle_mkldnn() -> bool: return _flag("PADDLE_MKLDNN")   # oneDNN kernels for PaddleOCR: a trial switch, see docs/PERFORMANCE_TRIALS.md
def rapidocr_threads() -> int:
    """Threads each RapidOCR (ONNX Runtime) session may use. Unset: this reader's share of the container's cores, split
    between its sessions, at least 1. ONNX Runtime would otherwise size its pool from every core it can see on the node."""
    if os.environ.get("RAPIDOCR_THREADS", "").strip():
        return max(1, _int("RAPIDOCR_THREADS", 1))
    from . import readers
    share = readers.container_cores() / max(1, readers.count())        # a reader process is given RAPIDOCR_THREADS itself
    return max(1, int(share / max(1, rapidocr_sessions()) + 0.01))
def rapidocr_sessions() -> int:                                             # RapidOCR readers that can work at the same time
    return max(1, _int("RAPIDOCR_SESSIONS", min(2, job_threads())))
def search_seconds() -> float: return max(0.3, _float("OCR_SEARCH_SECONDS", 8.0))             # Tesseract MRZ search, per image
def second_reader_seconds() -> float: return max(0.3, _float("OCR_SECOND_READER_SECONDS", 1.5))   # RapidOCR, once a reading is in hand
def agreement_confidence() -> float: return _float("AGREEMENT_CONFIDENCE", 0.99)             # two readers agree, all checks pass
def api_docs() -> bool: return _flag("API_DOCS")
def training_store_dir() -> str: return os.environ.get("TRAINING_STORE_DIR", "")
def storage_encrypted() -> bool: return _flag("DATA_AT_REST_ENCRYPTED")     # operator confirms the data volumes are encrypted
def production() -> bool:
    """PRODUCTION=1 refuses to start in any unsafe set-up (see main.py). A value that is neither on nor off (a comment left
    after the value by an env file, a typing slip) stops the service: an unclear production flag must not mean "off"."""
    raw = os.environ.get("PRODUCTION", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("", "0", "false", "no", "off"):
        return False
    raise RuntimeError(f"PRODUCTION has the value {raw[:40]!r}, which is neither 1 nor 0. Put comments on their own line in "
                       "the env file; docker run --env-file keeps them as part of the value.")
def ui_enabled() -> bool: return _flag("UI_ENABLED", not production())      # the built-in test page; off in production
def upload_scan_command() -> str: return os.environ.get("UPLOAD_SCAN_COMMAND", "").strip()   # e.g. "clamdscan --no-summary"
def upload_scan_seconds() -> float: return max(1.0, _float("UPLOAD_SCAN_SECONDS", 20.0))
def upload_scan_socket() -> str: return os.environ.get("UPLOAD_SCAN_SOCKET", "").strip()     # clamd: /path/clamd.sock or host:port
def upload_scan_dir() -> str: return os.environ.get("UPLOAD_SCAN_DIR", "").strip()           # private folder for UPLOAD_SCAN_COMMAND
def paddle_parallel_languages() -> bool: return _flag("PADDLE_PARALLEL_LANGUAGES", True)   # languages read side by side
def paddle_cpu_threads() -> int:
    """Threads the main reader may use. Each reader process is given its share of the cores. A single reader in a small
    container gets the container's cores (the library would otherwise go by the host's). 0 = the library's own choice."""
    if "PADDLE_CPU_THREADS" in os.environ:
        return max(0, _int("PADDLE_CPU_THREADS", 0))
    from . import readers
    cores = int(readers.container_cores() + 0.01)
    return max(1, cores) if readers.count() == 1 and cores <= 4 else 0
# Read each text box in one language where that is enough: English first, the other languages only for the boxes English
# scored under PADDLE_ONE_LANGUAGE_SCORE. 0 = read every box in every language, as before.
def paddle_one_language() -> bool: return _flag("PADDLE_ONE_LANGUAGE", True)
# Read Arabic only where it can be printed: once English has read a complete MRZ of a state that is not an Arab one, the
# Arabic recogniser is not run on that page (ARABIC_ONLY_WHEN_NEEDED=0: always run it).
def arabic_only_when_needed() -> bool: return _flag("ARABIC_ONLY_WHEN_NEEDED", True)
def paddle_one_language_score() -> float: return min(1.0, max(0.0, _float("PADDLE_ONE_LANGUAGE_SCORE", 0.95)))
# A passport photo with less page above the MRZ than this many times the height of the MRZ itself is taken as cut off
# (a whole page has about six times). 0 = no check.
def page_cut_off_ratio() -> float: return max(0.0, _float("PAGE_CUT_OFF_RATIO", 3.0))
def page_cut_off_blocks() -> bool: return _flag("PAGE_CUT_OFF_BLOCKS", False)   # true: a cut-off page goes to a person
def photo_standard() -> str:
    """How strict the personal-photo check is (PHOTO_STANDARD). "passport" (the default since 8 Dec 2026): a passport photo:
    portrait shape, plain white background, sharp face, head straight and facing the camera, neutral expression, eyes open
    and visible, no cap or hat (a religious head covering is allowed when the whole face shows); each of these refuses the
    photo. "lenient": the earlier check, where pose, expression and covering only suggest a retake."""
    v = os.environ.get("PHOTO_STANDARD", "passport").strip().lower()
    return v if v in ("passport", "lenient") else "passport"


# The passport standard: what each limit is when PHOTO_STANDARD=passport (a PHOTO_<NAME> setting still overrides it).
_PASSPORT_LIMITS = {"background_light": 200.0,   # portrait or square: a square photo is accepted (13 Dec 2026)   # white: mean brightness beside and above the head
                    # head facing the camera. Set on 13 Dec 2026 from 11 turned-head and 5 good photos: good photos read
                    # up to 0.032 (turn) and 0.074 (offset); slightly turned heads 0.05 to 0.06 and 0.09 to 0.11.
                    "turn": 0.045, "head_offset": 0.09}
# A smile only suggests a retake (13 Dec 2026): good studio photos with a slight smile were refused.
PASSPORT_REFUSE = {"head_turned", "head_up_down", "head_tilted", "eyes_closed", "dark_glasses",
                   "face_covered", "head_covered", "eyes_not_clear"}


def photo_thresholds() -> dict:
    """Limits of the personal-photo check; each can be set as PHOTO_<NAME> (for example PHOTO_MIN_SIDE=600)."""
    d = {"min_side": 300,            # pixels on the shorter side
         "shape_min": 0.6, "shape_max": 1.05,     # width / height: a portrait, up to square
         "face_min": 0.2, "face_max": 0.72,       # height of the face (forehead to chin) as a share of the photo's height
         "centre": 0.2,              # how far the middle of the face may be from the middle of the photo (share of width)
         "sharpness": 25.0,          # fine detail in the face; lower is blurred
         "dark": 70.0, "bright": 225.0,           # mean brightness of the face, 0 to 255
         "background_light": 150.0,  # mean brightness of the background
         "background_spread": 50.0,  # how uneven the background may be (long dark hair beside the face read 43)
         "tilt": 12.0,               # degrees the line through the eyes may slope
         # Not yet calibrated on real applicant photos: these report doubts unless their code is in PHOTO_REFUSE.
         "light_balance": 0.6,       # darker half of the face over the lighter half; lower is a shadow on one side
         "glare": 0.02,              # share of burnt-out (pure white) pixels on the face
         "turn": 0.18,               # nose tip off the middle of the eyes, sideways, as a share of the eye distance
         "nose_low": 0.42, "nose_high": 0.8,      # eyes-to-nose over eyes-to-mouth height; outside: head raised or lowered
         "eye_open": 0.3,            # contrast inside the eyes; lower on both eyes: eyes closed
         "dark_lens": 0.35,          # eyes' brightness over the cheeks'; lower: dark glasses (dark brown eyes, no glasses, read 0.44)
         "frame_edges": 2.6,         # edges across the bridge of the nose over the forehead's; higher: a glasses frame
         "smile": 1.02,              # mouth width over the eye distance; higher: a smile
         "mouth_open": 0.45,         # share of dark pixels between the lips; higher: an open mouth (a dark beard round closed lips read 0.33)
         "teeth": 0.1,               # share of the mouth showing teeth (31% on a smile, 0% closed); higher: a smile
         "cover_colour": 22.0,       # colour difference between the cheeks and around the mouth; higher: covered
         # Measured on the landmarks (8 Dec 2026): a blurred face read 1, sharp faces 100 to 170; a cap left 39% of the
         # forehead as skin, bare heads and religious coverings 98 to 100%; the background beside and above the head read
         # 234 to 248 on white, 178 on grey, 85 to 90 on beige or dark walls.
         "detail_sharpness": 30.0,   # fine detail between the eyes and the mouth, at a fixed scale; lower is blurred
         "forehead_skin": 0.6,       # share of the forehead (above the eyebrows) that is skin; lower: a cap, hat or hair
         "head_offset": 0.12}        # nose off the middle of the face box, as a share of its width; higher: head turned
    if photo_standard() == "passport":
        d.update(_PASSPORT_LIMITS)
    return {k: _float("PHOTO_" + k.upper(), v) for k, v in d.items()}


# Fields printed outside the MRZ (app/passport_viz.py): which ones the programme requires, and how long the Tesseract text
# reader may take to read the page when the main reader did not return the page text (the passport quick path).
def printed_fields_required() -> list[str]:
    return [f.strip() for f in os.environ.get("PRINTED_FIELDS_REQUIRED", "").split(",") if f.strip()]
def printed_fields_seconds() -> float: return max(0.0, _float("PRINTED_FIELDS_SECONDS", 4.0))
def printed_fields_enabled() -> bool: return _flag("PRINTED_FIELDS", True)
def printed_fields_scope() -> str:
    """Which documents get the fields printed outside the MRZ. "all" (the default since 7 Dec 2026): every document (issue
    date, place of issue and the other printed fields of any state, as requirement 1.1 lists them). "arab": only documents
    of Arab states (their Arabic details with the MRZ); every other document is answered from its MRZ alone, faster.
    PRINTED_FIELDS_SCOPE.
    A field made mandatory with PRINTED_FIELDS_REQUIRED is always looked for."""
    v = os.environ.get("PRINTED_FIELDS_SCOPE", "all").strip().lower()
    return v if v in ("arab", "all") else "all"
# Passports and cards of Arab states: read the page in Arabic too when the readers gave no Arabic text (ARABIC_PRINTED_FIELDS=0: off)
def arabic_printed_fields() -> bool: return _flag("ARABIC_PRINTED_FIELDS", True)
# Arab-state documents: an Arabic value that the known-value lists or the MRZ do not support is read again with Tesseract's
# Arabic model, and the reading they support better is kept (app/arabic_fix.py). ARABIC_SECOND_READER=0: off.
# Data-page layouts per state, in mm from the MRZ (app/page_frame.py; learned by tools/learn_layouts.py). PASSPORT_LAYOUTS=0: off
def passport_layouts() -> bool: return _flag("PASSPORT_LAYOUTS", True)
def passport_layouts_file() -> str: return os.environ.get("PASSPORT_LAYOUTS_FILE", "").strip()
def arabic_enlarged_reading() -> bool: return _flag("ARABIC_ENLARGED_READING", True)
# In that enlarged reading, a known place, profession or military status that the Arabic reader's own letter
# probabilities make nearly as likely as what it read is taken (app/ctc.py). ARABIC_LEXICON_DECODING=0: off
def arabic_lexicon_decoding() -> bool: return _flag("ARABIC_LEXICON_DECODING", True)
def arabic_second_reader() -> bool: return _flag("ARABIC_SECOND_READER", True)
def arabic_second_reader_seconds() -> float: return max(0.0, _float("ARABIC_SECOND_READER_SECONDS", 2.0))


# Face comparison (POST /v1/faces/compare, app/face_match.py). Off until the programme has settled consent, retention and the
# model licences (docs/FACE_MATCH.md).
# Face comparison (POST /v1/faces/compare) is on; FACE_COMPARE=0 turns it off
def face_compare_enabled() -> bool:
    """FACE_COMPARE sets the default; an admin can turn it on or off at run time (PUT /v1/settings/face-compare)."""
    from . import settings
    return settings.flag(settings.FACE_COMPARE, _flag("FACE_COMPARE", True))[0]


def face_compare_env_default() -> bool: return _flag("FACE_COMPARE", True)
def face_match_accept() -> float: return _float("FACE_MATCH_ACCEPT", 0.363)   # SFace publisher's cosine threshold
def face_match_reject() -> float: return min(face_match_accept(), _float("FACE_MATCH_REJECT", 0.25))
def face_thresholds_set() -> bool:
    """True when both thresholds were set for this programme (from tools/face_benchmark.py), not left at the defaults."""
    return bool(os.environ.get("FACE_MATCH_ACCEPT", "").strip() and os.environ.get("FACE_MATCH_REJECT", "").strip())
def face_min_score() -> float: return min(1.0, max(0.1, _float("FACE_MIN_SCORE", 0.7)))       # YuNet confidence for a face
def face_document_side() -> int: return max(640, _int("FACE_DOCUMENT_SIDE", 1600))   # passport page long side, in pixels


def photo_refuse() -> set[str]:
    """Codes of the personal-photo check that refuse a photo instead of only suggesting a retake (PHOTO_REFUSE, comma
    separated). Unset: the passport standard's codes (PASSPORT_REFUSE), or none with PHOTO_STANDARD=lenient. Set it to
    "none" to refuse on none of them."""
    raw = os.environ.get("PHOTO_REFUSE")
    if raw is None:
        return set(PASSPORT_REFUSE) if photo_standard() == "passport" else set()
    return {c.strip() for c in raw.split(",") if c.strip() and c.strip() != "none"}


def paddle_shared_detection() -> bool: return _flag("PADDLE_SHARED_DETECTION", True)   # find text once, read it per language; 0 = one pipeline per language
def ocr_engine() -> str: return os.environ.get("OCR_ENGINE", "auto")
def ocr_langs() -> list[str]: return [x.strip() for x in os.environ.get("OCR_LANGS", "en,ar").split(",") if x.strip()]
def tesseract_text_langs() -> str: return os.environ.get("TESSERACT_TEXT_LANGS", "ara+eng")
def id_labels_file() -> str: return os.environ.get("ID_LABELS_FILE", "")
def tesseract_lang() -> str: return os.environ.get("TESSERACT_LANG", "").strip()
def tesseract_data_dir() -> str: return os.environ.get("TESSERACT_DATA_DIR", "").strip()


_read_limit: contextvars.ContextVar[float] = contextvars.ContextVar("read_limit", default=0.0)


def ocr_deadline() -> float:
    """Hard limit in seconds for one read (0 = off). When set, each reader stops starting new attempts in time to answer by the
    deadline and returns the best reading it has; a reading that is not perfect then goes to review as usual.
    Inside limited_read() the tighter of the two limits applies."""
    try:
        base = max(0.0, float(os.environ.get("OCR_DEADLINE_SECONDS", "0")))
    except ValueError:
        base = 0.0
    inner = _read_limit.get()
    return min(base, inner) if base and inner else base or inner


@contextlib.contextmanager
def limited_read(seconds: float):
    """Give the readers called inside this block a hard limit (0 = none), for this thread of work only."""
    token = _read_limit.set(max(0.0, seconds))
    try:
        yield
    finally:
        _read_limit.reset(token)


_strip_only: contextvars.ContextVar[bool] = contextvars.ContextVar("strip_only", default=False)
_mrz_only: contextvars.ContextVar[bool] = contextvars.ContextVar("mrz_only", default=False)


def mrz_only_endpoints() -> bool:
    """The passport, visa and residence-card endpoints read the MRZ side only (MRZ_ONLY_ENDPOINTS, default on): no printed
    page fields, no Arabic page reading, and no card front. A page with no MRZ is answered mrz_not_found with the retake
    advice. 0: these endpoints read the printed page too, as before 13 Dec 2026."""
    return _flag("MRZ_ONLY_ENDPOINTS", True)


@contextlib.contextmanager
def mrz_only_reading():
    """Inside this block only the MRZ is read (see mrz_only_endpoints)."""
    token = _mrz_only.set(True)
    try:
        yield
    finally:
        _mrz_only.reset(token)


def mrz_only() -> bool:
    return _mrz_only.get()


@contextlib.contextmanager
def quick_look(seconds: float):
    """A limited read that only looks where an MRZ strip shows by its shape, and reads no printed text. A clear passport is
    answered from that strip; a page with no such strip (a card front) is given up in a fraction of a second."""
    token = _strip_only.set(True)
    try:
        with limited_read(seconds):
            yield
    finally:
        _strip_only.reset(token)


def strip_only() -> bool:
    return _strip_only.get()


def mrz_only_non_arab() -> bool:
    """Documents of states that are not Arab ones are answered from the MRZ alone when two readers agree on it in full
    (PaddleOCR reading the MRZ strip, and the quick look's readers): the printed page is not read, so no printed fields are
    returned for them. Arab states always have their page read (their Arabic details). MRZ_ONLY_NON_ARAB=0: always read."""
    return _flag("MRZ_ONLY_NON_ARAB", True)


def warm_up_pair() -> bool:
    """WARM_UP_PAIR=1: load the Tesseract + RapidOCR pair at start-up as well as PaddleOCR. Off by default (F-03): the MRZ
    endpoints are answered by PaddleOCR (the pair answered none of 225 real passports with the 5 s deadline), and the pair
    costs about 0.9 GB. It then loads on the first upload that needs it (the documents endpoint, a slow fallback), which
    waits about a second longer once."""
    return _flag("WARM_UP_PAIR", False)


def quick_look_parallel() -> bool:
    """PaddleOCR reads at the same time as the quick look (QUICK_LOOK_PARALLEL=1) instead of after it. It saves the quick
    look's time on every photo it cannot answer, at the cost of a PaddleOCR reading that is thrown away when it can. Default:
    on with 4 or more cores, off below (the two would only slow each other down). Measured on 30 passports (15 cores): median
    6.99 s beside, 7.54 s in turn, same readings."""
    if "QUICK_LOOK_PARALLEL" in os.environ:
        return _flag("QUICK_LOOK_PARALLEL", False)
    from . import readers
    return readers.container_cores() >= 4


def fast_first_seconds() -> float:
    """In "auto", the Tesseract + RapidOCR pair gets this long to read the MRZ BEFORE PaddleOCR is tried (0 = off: PaddleOCR
    always reads first). The pair's answer is taken only when both readers give the same lines and every check digit
    passes, which is the strongest evidence there is; anything less goes on to PaddleOCR as before. A clear passport is
    answered in a couple of seconds this way instead of waiting for a whole-page read in two languages."""
    return max(0.0, _float("OCR_FAST_FIRST_SECONDS", 3.0))


def handover_seconds() -> float:
    """Limit for the Tesseract + RapidOCR pair when "auto" calls it after PaddleOCR has already read the page (0 = none).
    PaddleOCR has the page text and has turned a sideways photo upright by then, so the pair only has to look for an MRZ:
    without a limit it also searches the page turned each way and reads all the printed text again."""
    return max(0.0, _float("OCR_HANDOVER_SECONDS", 6.0))


def work_max_side() -> int:
    """Longest side, in pixels, that images are reduced to before reading (0 = never reduce). Lower is faster and uses less
    memory; too low loses small print. 2000 keeps a passport page readable. 1600 was tried: on the 28 passports where it
    mattered, 18 MRZs read instead of 22 and 6 accepted instead of 11, so it stays 2000."""
    return max(0, _int("WORK_MAX_SIDE", 2000))


# Image clarity (app/quality.py). "reject" values stop an image before it is read; "doubt" values give the reason when a
# reading then fails. Defaults were set from 432 real photos: no image that was read correctly falls under a reject value.
_QUALITY_DEFAULTS = {"min_side_reject": 400, "min_side_doubt": 900, "sharpness_reject": 15.0, "sharpness_doubt": 60.0,
                     "dark_reject": 40.0, "dark_doubt": 70.0, "bright_reject": 245.0,
                     "contrast_reject": 12.0, "contrast_doubt": 25.0}


def quality_check() -> bool: return os.environ.get("IMAGE_QUALITY_CHECK", "1") != "0"
# An unusable photo is refused on the upload call itself (HTTP 422), before it takes a place in the queue: the applicant
# hears at once, whatever the load. 0 = the old behaviour, a job that fails with the same code and message.
def refuse_unclear_at_upload() -> bool: return quality_check() and os.environ.get("UPLOAD_CLARITY_CHECK", "1") != "0"


def quality_thresholds() -> dict:
    """QUALITY_<NAME>=value overrides one threshold, e.g. QUALITY_SHARPNESS_REJECT=20."""
    return {k: _float("QUALITY_" + k.upper(), v) for k, v in _QUALITY_DEFAULTS.items()}


def max_corrections_per_job() -> int:
    return max(1, _int("MAX_CORRECTIONS_PER_JOB", 10))


def training_min_free_bytes() -> int:
    """New training writes (corrections, consented images) stop while the store's volume has less free space than this."""
    return max(0, _int("TRAINING_MIN_FREE_BYTES", 2 * 1024 ** 3))


def max_pdf_pages() -> int:
    """Pages a PDF may have; each page counts as one image toward MAX_FILES. One page per side of the document."""
    return max(1, _int("MAX_PDF_PAGES", 2))


def pdf_dpi() -> int:
    """Resolution a PDF page is drawn at: 300 dots per inch keeps an MRZ as sharp as a good scan."""
    return min(600, max(72, _int("PDF_DPI", 300)))


def pdf_max_side() -> int:
    return max(500, _int("PDF_MAX_SIDE", 4000))


def pdf_render_seconds() -> int:
    """CPU seconds one PDF may take to draw, in its own process."""
    return min(120, max(2, _int("PDF_RENDER_SECONDS", 15)))


def pdf_render_slots() -> int:
    """PDFs drawn at once in this process: their own pool, so slow PDFs never hold the image-decode slots."""
    return max(1, _int("PDF_RENDER_SLOTS", 2))


def pdf_render_per_caller() -> int:
    """PDFs one caller (API key and client address) may have drawing at once."""
    return max(1, _int("PDF_RENDER_PER_CALLER", 1))


def decode_wait_seconds() -> float:
    """How long an upload waits for a decode or PDF slot before it is answered 503 busy."""
    return max(1.0, _float("DECODE_WAIT_SECONDS", 30.0))


def pdf_render_memory_mb() -> int:
    """Memory the PDF drawing process may use."""
    return min(4096, max(256, _int("PDF_RENDER_MEMORY_MB", 768)))


def review_everything() -> bool:
    """REVIEW_EVERYTHING=1: every finished result has needsReview true, with the flag review_everything (supervised pilot)."""
    return _flag("REVIEW_EVERYTHING")



_TRUE = ("1", "true", "yes", "on")
_FALSE = ("", "0", "false", "no", "off")


def validate() -> None:
    """Every setting that is set must be readable as what it is: a number where a number is read, on/off where a switch is.
    At call time an unreadable value falls back to its default, which is safe for a test but hides a typing slip in
    production (MAX_PENDING_JOBS=19 2 would quietly mean 32 per reader). The production start-up check calls this, so such a
    value stops the service with its name. The names are taken from this module's own source, so a new setting is covered
    as soon as it is added. Raises ValueError naming every bad value."""
    import inspect
    import re
    import sys
    src = inspect.getsource(sys.modules[__name__])
    bad = []
    for kind, name in sorted(set(re.findall(r'_(int|float|flag)\("([A-Z0-9_]+)"', src))):
        raw = os.environ.get(name)
        if raw is None:
            continue
        value = raw.strip()
        try:
            if kind == "int":
                int(value)
            elif kind == "float":
                float(value)
            elif value.lower() not in _TRUE + _FALSE:
                raise ValueError
        except ValueError:
            bad.append(f"{name}={raw[:20]!r} is not {'a whole number' if kind == 'int' else 'a number' if kind == 'float' else '1 or 0'}")
    for item in _proxy_networks(os.environ.get("TRUSTED_PROXIES", ""))[1]:
        bad.append(f"TRUSTED_PROXIES entry {item[:40]!r} is not an IP address or network")
    if bad:
        raise ValueError("settings that cannot be read: " + "; ".join(bad) + " (put comments on their own line in the env file)")
