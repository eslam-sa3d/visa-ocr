"""Offline document OCR API.

Endpoints
  GET  /healthz, /readyz
  POST /v1/mrz/parse           parse and validate MRZ lines you already have
  POST /v1/documents/extract   upload document images; answers with the result (synchronous)
  POST /v1/passports/extract, /v1/cards/extract   the same, for one kind of document
  GET  /v1/models              OCR models on this host and their status

Images are not kept or logged, except the short-lived crops that Tesseract writes to the temp directory while it runs.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import audit, config, crypto, face_match, face_models, metrics, pdf, photo, pipeline, readers, security, settings, startup, worker, quality
from .engines import get_engine
from .jobs import OwnerBusy, idem_digest, make_store
from .model_registry import ManifestError, Registry
from .mrz import MrzError
from .review import Applicant, compare_applicant
from .training_store import TrainingStore
from .uploads import UploadError, scan_for_malware, shrink_for_ocr, validate_image

log = logging.getLogger("visa-ocr")

# The checks that need no connection run before anything connects: with an unsafe database setting (sslmode other than
# verify-full) the service must not send the database password over that connection even once before refusing to start.
if config.production():
    _early = startup.common_problems()
    if _early:
        raise RuntimeError("PRODUCTION=1 but the set-up is not safe for production: " + "; ".join(_early))
store = make_store()
@contextlib.asynccontextmanager
async def lifespan(_app):
    stop = threading.Event()
    threads = []
    if getattr(store, "queue", False):
        for _ in range(config.worker_threads()):
            t = threading.Thread(target=worker.worker_loop, args=(store, stop, lambda: get_engine()), daemon=True)
            t.start()
            threads.append(t)
    def housekeeping() -> None:
        while not stop.wait(config.housekeeping_seconds()):
            try:
                store.sweep()
                days = config.training_retention_days()
                if training.enabled and days > 0:
                    training.purge_older_than(days)
            except Exception as exc:  # noqa: BLE001 - a failed sweep must not stop the next one
                log.warning("housekeeping sweep failed: %s at %s", type(exc).__name__, pipeline.where(exc))

    hk = threading.Thread(target=housekeeping, daemon=True)
    hk.start()
    metrics.gauge_fn("visa_ocr_queue_depth", store.pending_count)
    if getattr(store, "queue", False) and config.worker_threads() == 0:
        log.info("API only (WORKER_THREADS=0): no reader is started and no model is loaded in this process")
    else:
        readers.start()           # the readers load now, not on the first applicant's upload
    yield
    stop.set()
    readers.stop()
    # Jobs still waiting or running in this process cannot finish after it stops. Say so in the store (it may outlive the
    # process), so a caller polling for the result gets an answer instead of "queued" until the job expires.
    with _inflight_lock:
        left = list(_inflight)
    for jid in left:
        try:
            store.update(jid, status="failed", error={"code": "service_restarted",
                                                      "message": "The service was restarted. Upload the document again."})
        except Exception as exc:  # noqa: BLE001
            log.warning("could not mark job %s as stopped: %s", jid, type(exc).__name__)
    shutdown = getattr(_ocr_pool, "shutdown", None)
    if shutdown:
        shutdown(wait=False, cancel_futures=True)


# The interactive API pages are off unless API_DOCS=1: they are served without a key, describe every endpoint, and load their
# scripts from a public CDN, which an offline server cannot reach anyway.
_docs = config.api_docs()
def _version() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip() or "0"
    except OSError:
        return "0"


app = FastAPI(title="TrueZone API (visa-ocr)", version=_version(), lifespan=lifespan,
              docs_url="/docs" if _docs else None, redoc_url="/redoc" if _docs else None,
              openapi_url="/openapi.json" if _docs else None)
app.add_middleware(security.BodyLimit)


@app.exception_handler(RequestValidationError)
async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """A request that does not fit the API is answered with where and what is wrong, never with what was sent: the default
    answer repeats the submitted value, which can be an applicant's name or number."""
    detail = [{"loc": [str(x) for x in (e.get("loc") or ())][:6], "type": str(e.get("type", ""))[:60],
               "msg": str(e.get("msg", ""))[:200]} for e in exc.errors()[:20]]
    return JSONResponse(status_code=422, content={"detail": detail})
training = TrainingStore()  # disabled unless TRAINING_STORE_DIR is set
# In-process OCR jobs run on their own small pool, never on the framework's thread pool, so waiting or slow jobs cannot
# take the threads that answer /healthz and job lookups.
_ocr_pool = ThreadPoolExecutor(max_workers=config.job_threads(), thread_name_prefix="ocr")
_shrink_slots: asyncio.Semaphore | None = None      # created on first use, inside the running event loop
_pdf_slots: asyncio.Semaphore | None = None
_pdf_by_caller: dict[str, int] = {}                  # PDFs each caller has drawing now
_inflight: set[str] = set()                         # in-process jobs accepted and not yet finished
_inflight_lock = threading.Lock()

crypto.enabled()      # a key file that is set but unusable stops the service here, not at the first upload
if security.weak_plain_keys():
    log.warning("Some API_KEYS values are shorter than 24 characters. Use long random keys (openssl rand -hex 32).")
if not security.auth_enabled():       # raises when a key variable is set but holds no usable key: refuse to start
    log.warning("API_KEYS is not set: authentication is OFF. Do not expose this service to a network.")


def production_problems() -> list[str]:
    """Settings that must not reach production. With PRODUCTION=1 the service refuses to start while any of them holds."""
    out = startup.common_problems()
    if not security.auth_enabled():
        out.append("no API key is configured (API_KEYS, API_KEY_SHA256 or API_KEYS_FILE)")
    if security.weak_plain_keys():
        out.append("an API key is shorter than 24 characters")
    if config.ui_enabled():
        out.append("the test page is on (UI_ENABLED)")
    if config.api_docs():
        out.append("the interactive API pages are on (API_DOCS)")
    if training.enabled and not (crypto.enabled() or config.storage_encrypted()):
        out.append("the training store is not encrypted (set DATA_KEY_FILE, or DATA_AT_REST_ENCRYPTED=1 on encrypted volumes)")
    if os.environ.get("ALLOW_ANONYMOUS", "").strip() == "1":
        out.append("ALLOW_ANONYMOUS is set")
    if metrics.enabled() and not metrics.token():
        out.append("metrics are on without METRICS_TOKEN (or METRICS_TOKEN_FILE)")
    try:
        config.validate()
    except ValueError as exc:
        out.append(str(exc))
    return out


if config.production():
    _problems = production_problems()
    if _problems:
        raise RuntimeError("PRODUCTION=1 but the set-up is not safe for production: " + "; ".join(_problems))
audit.event("service_started", version=app.version, production=config.production(), auth=security.auth_enabled(),
            encrypted=bool(crypto.enabled() or config.storage_encrypted()), engine=config.ocr_engine())


@app.middleware("http")
async def correlation_id(request: Request, call_next):
    cid = security.safe_correlation_id(request.headers.get("X-Correlation-ID"), uuid.uuid4().hex)
    request.state.correlation_id = cid
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = cid
    security.add_security_headers(response, request.url.path)
    if metrics.enabled():
        route = getattr(request.scope.get("route"), "path", None) or "other"       # the route's pattern, never the job id
        metrics.inc("visa_ocr_http_requests_total", route=route, method=request.method, status=f"{response.status_code // 100}xx")
    return response


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics_page(request: Request) -> PlainTextResponse:
    """Prometheus metrics (METRICS_ENABLED=1). Needs METRICS_TOKEN as a bearer token when one is set (required in production).
    Not on the public Route (deploy/openshift serves /v1 only)."""
    if not metrics.enabled():
        raise HTTPException(404, {"code": "not_found", "message": "Not found"})
    if not metrics.authorised(request.headers.get("Authorization")):
        raise HTTPException(401, {"code": "unauthorized", "message": "A valid metrics token is required"})
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")


_model_cache: dict = {"at": 0.0, "problems": []}
_model_lock = threading.Lock()


def _model_problems() -> list[str]:
    """Model check re-hashes every model file, so it is cached for 30 s to keep /readyz cheap for anonymous callers."""
    with _model_lock:
        if time.monotonic() - _model_cache["at"] < 30 and _model_cache["at"]:
            return list(_model_cache["problems"])
        registry = Registry()
        out: list[str] = []
        try:
            for m in registry.models():
                if not m.active:
                    continue
                ok, st = registry.usable(m, fresh=False)     # re-hashed only when a file's size or time changed
                if not ok:
                    out.append(f"model {m.id} is {st}")
        except ManifestError as exc:
            out.append(f"model manifest refused: {exc}")
        _model_cache.update(at=time.monotonic(), problems=out)
        return list(out)


_lang_cache: dict = {"at": 0.0, "missing": []}


def _missing_text_langs() -> list[str]:
    """Tesseract language packs the service reads with (TESSERACT_TEXT_LANGS, default ara+eng) that are not installed.
    Without "ara" the Arabic text of the Saudi Iqama and the printed passport page is never read, and those documents fail as
    mrz_not_found, so a missing pack makes the service not ready instead of failing quietly. Cached for 60 s."""
    with _model_lock:
        if _lang_cache["at"] and time.monotonic() - _lang_cache["at"] < 60:
            return list(_lang_cache["missing"])
        from .engines import tesseract_text
        have = tesseract_text.available_langs()
        missing = [lang for lang in config.tesseract_text_langs().split("+") if lang and lang not in have]
        _lang_cache.update(at=time.monotonic(), missing=missing)
        return list(missing)


_not_ready_logged = {"text": ""}


def _log_not_ready(text: str) -> None:
    """The reasons for a 503 go to the service log, once per change (a probe asks every few seconds); "" = ready again."""
    if text != _not_ready_logged["text"]:
        _not_ready_logged["text"] = text
        if text:
            log.warning("not ready: %s", text)


def _readiness_detail_allowed(request: Request) -> bool:
    """True for a caller whose API key may list models (the permission /v1/models asks for). Everyone else, with no key, a wrong
    key or a key without that permission, gets the status alone: model ids, refusal text, reader count and warnings are for
    operators. A key sent is checked by security.authenticate, which audits and throttles a wrong one; the caller still gets the
    anonymous answer, never a 401 or 429. With no keys configured /v1/models is open as well, so the details are too."""
    try:
        if security.auth_enabled():
            if not (request.headers.get("X-API-Key") or request.headers.get("Authorization", "").lower().startswith("bearer ")):
                return False        # no key sent: nothing to check and nothing to audit (health checks ask without one)
            security.authenticate(request)
    except (HTTPException, RuntimeError):      # a wrong, expired or throttled key; or an unusable key file: the status code stays
        return False
    return "models" in security.PERMISSIONS.get(getattr(request.state, "role", "full"), ())


@app.get("/readyz")
def readyz(request: Request) -> dict:
    """Ready when the job store works and every active OCR model is present and unchanged.
    Without an API key that may list models the answer is the status alone; the reasons are in the service log."""
    problems: list[str] = []
    try:
        getattr(store, "ping", store.count)()      # a cheap check: this route is open to anonymous callers
    except Exception:  # noqa: BLE001
        problems.append("job store unavailable")
    # Which model problems stop the service depends on the engine in use. The Tesseract + RapidOCR pair needs no model files.
    # "auto" falls back to that pair when PaddleOCR models are absent, so a missing model is a warning there; a model whose
    # files changed (checksum mismatch) is always a failure.
    engine = config.ocr_engine()
    warnings: list[str] = []
    if engine in ("auto", "paddle-ocr"):
        for p in _model_problems():
            (warnings if engine == "auto" and p.endswith("is missing") else problems).append(p)
    missing_langs = _missing_text_langs()
    if missing_langs:
        problems.append("Tesseract language data missing: " + ", ".join(missing_langs)
                        + " (install tesseract-ocr-" + missing_langs[0] + " or set TESSDATA_PREFIX)")
    if audit.write_failed:
        problems.append("the security event log (AUDIT_LOG_FILE) cannot be written")
    from . import readers as _readers
    if not _readers.warmed():
        # the reader processes are still loading their models: an upload now would wait for that and miss its 5 seconds
        problems.append("the readers are loading their models")
    # The face models: needed when face comparison is on; without them the photo check leaves out the landmark checks.
    faces = {k: ("ready" if v == "ready" else "missing" if "is not in" in v else "refused") for k, v in face_models.status().items()}
    if config.face_compare_enabled():
        problems += [f"face {k} model {v}" for k, v in faces.items() if v != "ready"]
    if problems:
        text = "; ".join(problems)
        _log_not_ready(text)
        raise HTTPException(503, {"code": "not_ready", "message": text if _readiness_detail_allowed(request) else "The service is not ready"})
    _log_not_ready("")
    # The service cannot see whether its volumes are encrypted. The operator confirms it; until then every readiness answer
    # carries the reminder (identity documents and results are written to these places in plain form).
    # With DATA_KEY_FILE the service encrypts what it stores itself (app/crypto.py) and no reminder is needed.
    if (training.enabled or config.job_db_path() or config.database_url()) and not (crypto.enabled() or config.storage_encrypted()):
        warnings.append("stored personal data is not encrypted: set DATA_KEY_FILE so the service encrypts it, or put the job "
                        "database and the training store on encrypted volumes and set DATA_AT_REST_ENCRYPTED=1")
    if not _readiness_detail_allowed(request):
        return {"status": "ready"}
    out = {"status": "ready", "authEnabled": security.auth_enabled(), "readers": readers.count(), "faceModels": faces}
    if warnings:
        out["warnings"] = warnings
    return out


_UI_FILE = Path(__file__).parent / "static" / "index.html"


@app.get("/ui", include_in_schema=False, response_class=HTMLResponse)
def ui() -> HTMLResponse:
    """Plain test page: upload an image and see the result. No external assets (works offline). Off in production."""
    if not config.ui_enabled():
        raise HTTPException(404, {"code": "not_found", "message": "Not found"})
    return HTMLResponse(_UI_FILE.read_text(encoding="utf-8"))


@app.get("/", include_in_schema=False)
def root() -> dict:
    return {
        "service": "visa-ocr",
        "version": app.version,
        "health": "/healthz",
        **({"ui": "/ui"} if config.ui_enabled() else {}),
        **({"docs": "/docs"} if _docs else {}),
        "endpoints": ["POST /v1/documents/extract", "POST /v1/passports/extract", "POST /v1/documents/check",
                      "POST /v1/cards/extract", "POST /v1/photos/check", "POST /v1/mrz/parse",
                      *(["POST /v1/faces/compare"] if config.face_compare_enabled() else []),
                      "GET /v1/models"],
    }


class MrzParseRequest(BaseModel):
    lines: list[str] = Field(min_length=2, max_length=3)
    expected_nationality: str | None = Field(None, description="Declared nationality, 3-letter ISO code (optional)")
    expected_surname: str | None = Field(None, max_length=100)
    expected_given_names: str | None = Field(None, max_length=100)
    expected_document_number: str | None = Field(None, max_length=30)
    expected_birth_date: str | None = Field(None, max_length=10, description="YYYY-MM-DD")
    expected_expiry_date: str | None = Field(None, max_length=10, description="YYYY-MM-DD")
    expected_sex: str | None = Field(None, max_length=1, description="M, F or X")


def _applicant(**kw) -> Applicant:
    clean = {k: (v.strip() if isinstance(v, str) and v.strip() else None) for k, v in kw.items()}
    return Applicant(**clean)


@app.post("/v1/mrz/parse")
def mrz_parse(body: MrzParseRequest, request: Request, owner: str = Depends(security.authenticate)) -> dict:
    security.limiter.check(security.client_id(request, owner))
    security.allow(request, "parse", owner)
    if any(len(line) > 200 for line in body.lines):
        raise HTTPException(422, {"code": "mrz_unsupported", "message": "An MRZ line is far too long"})
    try:
        result = pipeline.analyse_mrz(body.lines)
    except MrzError as exc:
        raise HTTPException(status_code=422, detail={"code": "mrz_unsupported", "message": str(exc)})
    applicant = _applicant(nationality=body.expected_nationality, surname=body.expected_surname,
                           given_names=body.expected_given_names, document_number=body.expected_document_number,
                           birth_date=body.expected_birth_date, expiry_date=body.expected_expiry_date,
                           sex=body.expected_sex)
    a_flags, _ = compare_applicant(result["document"], applicant)
    result["flags"] += [f.to_dict() for f in a_flags]
    result["needsReview"] = any(f["severity"] == "error" for f in result["flags"])
    return result


def _decode_slots() -> asyncio.Semaphore:
    """At most two full-size decodes in memory at a time, on every route that decodes an upload (extract and both checks).
    Waiting requests queue here on the event loop and hold no pool thread."""
    global _shrink_slots
    if _shrink_slots is None:
        _shrink_slots = asyncio.Semaphore(2)
    return _shrink_slots


def _busy() -> HTTPException:
    metrics.inc("visa_ocr_uploads_refused_total", code="busy")
    return HTTPException(503, {"code": "busy", "message": "The service is busy; try again shortly"}, headers={"Retry-After": "10"})


@contextlib.asynccontextmanager
async def _decode_slot():
    """One of the decode slots, waited for at most DECODE_WAIT_SECONDS: a request never queues without end behind others."""
    slots = _decode_slots()
    try:
        await asyncio.wait_for(slots.acquire(), config.decode_wait_seconds())
    except asyncio.TimeoutError:
        raise _busy() from None
    try:
        yield
    finally:
        slots.release()


@contextlib.asynccontextmanager
async def _pdf_slot(caller: str):
    """A place to draw one PDF: a pool of its own (PDF_RENDER_SLOTS), separate from the image-decode slots, at most
    PDF_RENDER_PER_CALLER at once for one caller, waited for at most DECODE_WAIT_SECONDS."""
    global _pdf_slots
    if _pdf_slots is None:
        _pdf_slots = asyncio.Semaphore(config.pdf_render_slots())
    if _pdf_by_caller.get(caller, 0) >= config.pdf_render_per_caller():
        metrics.inc("visa_ocr_uploads_refused_total", code="pdf_busy")
        raise HTTPException(429, {"code": "pdf_busy", "message": "A PDF from you is still being opened; try again shortly"},
                            headers={"Retry-After": "5"})
    _pdf_by_caller[caller] = _pdf_by_caller.get(caller, 0) + 1
    try:
        slots = _pdf_slots
        try:
            await asyncio.wait_for(slots.acquire(), config.decode_wait_seconds())
        except asyncio.TimeoutError:
            raise _busy() from None
        try:
            yield
        finally:
            slots.release()
    finally:
        left = _pdf_by_caller.get(caller, 1) - 1
        if left > 0:
            _pdf_by_caller[caller] = left
        else:
            _pdf_by_caller.pop(caller, None)


def _caller(request: Request, owner: str) -> str:
    """Who is asking, for the per-caller PDF limit: the key, and the client address behind it (one portal key serves many)."""
    return f"{owner}|{security.client_id(request, 'anonymous')}"


async def _upload_images(data: bytes, claimed_type: str | None, first_page_only: bool = False,
                         caller: str = "") -> list[bytes]:
    """The image(s) in one uploaded file. Every upload, image or PDF, is checked by the malware scanner as it came, before
    anything opens it (only when a scanner is configured). A JPEG, PNG or WebP is itself. A PDF is drawn page by page in a
    separate, limited process (app/pdf.py); the PDF itself goes no further. Every page image then passes validate_image like
    any upload. Raises UploadError."""
    if not pdf.is_pdf(data):
        await run_in_threadpool(scan_for_malware, data)         # the image as uploaded, before Pillow opens it
        validate_image(data, claimed_type)
        return [data]
    if len(data) > config.max_bytes():
        raise UploadError(413, "too_large", f"File exceeds {config.max_bytes() // (1024 * 1024)} MB")
    await run_in_threadpool(scan_for_malware, data)             # the PDF as uploaded, before anything opens it
    try:
        async with _pdf_slot(caller):
            pages = await run_in_threadpool(pdf.render, data, first_page_only)
    except pdf.PdfError as exc:
        raise UploadError(422 if exc.code in ("pdf_too_many_pages", "pdf_empty") else 415, exc.code, exc.message) from None
    for page in pages:
        validate_image(page, "image/jpeg")
    return pages


async def _upload_fingerprint(files: list[UploadFile], form: tuple) -> str:
    """A digest of what was sent: every file's bytes and the form fields that change the answer. An Idempotency-Key is bound
    to it, so a key sent again with another applicant's document (a portal bug, a counter that restarts) is a new upload
    and is read, never answered with the earlier applicant's result."""
    h = hashlib.sha256(repr(form).encode("utf-8"))
    for f in files:
        data = await f.read(config.max_bytes() + 1)
        await f.seek(0)
        h.update(len(data).to_bytes(8, "big"))
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()


def _idempotency_key(request: Request, owner: str, fingerprint: str = "") -> str | None:
    """The Idempotency-Key header, checked and turned into the digest the store keeps: bound to the key's owner and to
    the upload's fingerprint, so only a true retry (same key, same files, same form) gets the earlier answer."""
    raw = request.headers.get("Idempotency-Key")
    if raw is None:
        return None
    raw = raw.strip()
    if not re.fullmatch(r"[A-Za-z0-9._:\-]{1,128}", raw):
        raise HTTPException(422, {"code": "bad_idempotency_key",
                                  "message": "Idempotency-Key must be 1 to 128 letters, digits or . _ : -"})
    return idem_digest(owner, f"{raw}|{fingerprint}")


def _process(job_id: str, images: list[bytes], hint: str | None, applicant: Applicant) -> None:
    try:
        worker.process_job(store, job_id, images, hint, applicant, lambda: get_engine())   # looked up per call (tests patch it)
    finally:
        with _inflight_lock:
            _inflight.discard(job_id)


@app.post("/v1/documents/check")
async def check_image(request: Request, file: UploadFile = File(...), owner: str = Depends(security.authenticate)) -> dict:
    """Is this photo clear enough to send? Answers at once from the pixels alone (nothing is read, stored or queued), so the
    portal can ask for another photo while the applicant still has the document in hand. A photo that passes here can still
    come back from the reading with a retake request: glare over a few characters only shows when they are read."""
    security.limiter.check(security.client_id(request, owner))
    security.allow(request, "upload", owner)
    data = await file.read(config.max_bytes() + 1)
    data = (await _upload_images(data, file.content_type, first_page_only=True,
                                  caller=_caller(request, owner)))[0]
    async with _decode_slot():
        q = await run_in_threadpool(quality.measure, data)
    reasons = q.issues or q.doubts
    body = {"clear": q.clear, "acceptable": not q.issues, "quality": q.to_dict()}
    if reasons:
        body["retake"] = {**quality.retake(reasons), "recommended": bool(q.issues)}
    return body


_UPLOAD_ANSWERS: dict[int | str, dict[str, Any]] = {
    504: {"description": "timed_out: the reading did not finish within EXTRACT_WAIT_SECONDS; send the document again"},
}


@app.post("/v1/documents/extract", responses=_UPLOAD_ANSWERS)
async def extract(
    request: Request,
    files: list[UploadFile] = File(...),
    doc_type_hint: str | None = Form(None, max_length=32),
    expected_nationality: str | None = Form(None, max_length=3),
    expected_surname: str | None = Form(None, max_length=100),
    expected_given_names: str | None = Form(None, max_length=100),
    expected_document_number: str | None = Form(None, max_length=30),
    expected_birth_date: str | None = Form(None, max_length=10),
    expected_expiry_date: str | None = Form(None, max_length=10),
    expected_name_arabic: str | None = Form(None, max_length=150, description="the applicant's full name in Arabic, as "
                                            "typed on the form: compared with the Arabic name printed on the page"),
    expected_sex: str | None = Form(None, max_length=1, description="M, F or X as on the form: confirms the MRZ's sex, "
                                    "which no check digit covers"),
    owner: str = Depends(security.authenticate),
) -> dict:
    arrived = time.monotonic()                 # the answer is due RESPONSE_DEADLINE_SECONDS from here
    security.limiter.check(security.client_id(request, owner))
    security.allow(request, "upload", owner)
    if not 1 <= len(files) <= config.max_files():
        raise HTTPException(422, {"code": "bad_file_count", "message": f"Send 1 to {config.max_files()} images"})
    idem = None
    if request.headers.get("Idempotency-Key") is not None:
        form = (doc_type_hint, expected_nationality, expected_surname, expected_given_names, expected_document_number,
                expected_birth_date, expected_expiry_date, expected_name_arabic, expected_sex)
        idem = _idempotency_key(request, owner, await _upload_fingerprint(files, form))
    # Count and reserve in one step: a separate "is there room" check lets concurrent uploads overrun the cap.
    try:
        job = store.create_if_room(request.state.correlation_id, owner, config.max_pending_jobs(),
                                   security.key_max_pending(request), security.tenant(request), idem)
    except OwnerBusy:
        metrics.inc("visa_ocr_uploads_refused_total", code="key_busy")
        if audit.first_in_window("key_busy:" + owner):
            audit.event("upload_refused", key=owner, reason="key_busy")
        raise HTTPException(429, {"code": "key_busy", "message": "This API key already has as many documents waiting as it may; "
                                                                 "try again shortly"}, headers={"Retry-After": "10"}) from None
    if job is None:
        metrics.inc("visa_ocr_uploads_refused_total", code="busy")
        raise HTTPException(503, {"code": "busy", "message": "The service is busy; try again shortly"},
                            headers={"Retry-After": "10"})
    if job.reused:
        # The same Idempotency-Key was sent before: a retry. The document is not read a second time.
        audit.event("job_reused", job=job.id, key=owner)
        return await _answer(job.id, owner, arrived, doc_type_hint)
    try:
        images: list[bytes] = []
        for f in files:
            data = await f.read(config.max_bytes() + 1)
            pages = await _upload_images(data, f.content_type, caller=_caller(request, owner))    # scanned there; a PDF becomes one image per page
            if len(images) + len(pages) > config.max_files():
                raise HTTPException(422, {"code": "bad_file_count",
                                          "message": f"Send at most {config.max_files()} images in total (each PDF page counts as one)"})
            for page in pages:
                async with _decode_slot():        # decode and resize off the event loop
                    images.append(await run_in_threadpool(shrink_for_ocr, page))   # queue, readers and training store get this image
        if config.refuse_unclear_at_upload():
            # Measured from the pixels in a fraction of a second: an unusable photo is answered now, not when its turn comes.
            clarity = await run_in_threadpool(quality.clearest, images)
            if clarity.issues:
                audit.event("upload_refused", key=owner, reason="image_unclear", issues=",".join(clarity.issues))
                raise HTTPException(422, {"code": "image_unclear", "message": quality.retake_message(clarity.issues),
                                          "retake": quality.retake(clarity.issues), "quality": clarity.to_dict()})
        applicant = _applicant(nationality=expected_nationality, surname=expected_surname, given_names=expected_given_names,
                               document_number=expected_document_number, birth_date=expected_birth_date,
                               expiry_date=expected_expiry_date, name_arabic=expected_name_arabic,
                               sex=expected_sex)
        if getattr(store, "queue", False):
            store.submit(job.id, images, doc_type_hint, worker.applicant_dict(applicant))
        else:
            with _inflight_lock:
                # The store's count frees a slot when the sweep fails a job that waited too long, but its work is still in
                # this process. Admission also counts what the process still holds, so the cap keeps limiting real work.
                if len(_inflight) >= config.max_pending_jobs():
                    raise HTTPException(503, {"code": "busy", "message": "The service is busy; try again shortly"},
                                        headers={"Retry-After": "10"})
                _inflight.add(job.id)
            _ocr_pool.submit(_process, job.id, images, doc_type_hint, applicant)
    except BaseException:
        with _inflight_lock:
            _inflight.discard(job.id)
        store.discard(job.id)                      # give the slot back; nothing was queued
        raise
    audit.event("job_created", job=job.id, key=owner, images=len(images))
    return await _answer(job.id, owner, arrived, doc_type_hint)


def _job(job_id: str):
    try:
        return store.get(job_id)
    except crypto.DataKeyError as exc:
        # A stored value that does not open for this row: someone changed the database. Recorded for the security team.
        audit.event("stored_data_refused", job=job_id[:32], reason=str(exc)[:120])
        log.error("job %s: stored data refused: %s", job_id[:32], exc)
        return None


async def _answer(job_id: str, owner: str, arrived: float | None = None, hint: str | None = None) -> dict:
    """The upload's answer: it waits for its own reading and answers with the result. Nothing to call afterwards; the
    reading's internal id is never shown. A reading not finished EXTRACT_WAIT_SECONDS after the upload arrived (default
    RESPONSE_DEADLINE_SECONDS, 5) answers 504."""
    deadline = (arrived or time.monotonic()) + config.extract_wait_for(hint)
    job = await run_in_threadpool(_job, job_id)
    pause = 0.05
    while job is not None and job.status in ("queued", "processing") and time.monotonic() < deadline:
        # Back off from 50 ms to 400 ms: a read takes seconds, and every look is a database query on the shared queue.
        await asyncio.sleep(min(pause, max(0.0, deadline - time.monotonic())))
        pause = min(pause * 2, 0.4)
        job = await run_in_threadpool(_job, job_id)
    if job is None or job.status in ("queued", "processing"):
        audit.event("upload_timed_out", job=job_id, key=owner)
        metrics.inc("visa_ocr_uploads_refused_total", code="timed_out")
        raise HTTPException(504, {"code": "timed_out", "message": "The reading took too long. Send the document again."})
    if job.status == "failed" and (job.error or {}).get("code") == "busy":
        # it waited in the queue until no reading could end in time: not read, as when the queue is full
        metrics.inc("visa_ocr_uploads_refused_total", code="busy")
        raise HTTPException(503, {"code": "busy", "message": "The service is busy; try again shortly"},
                            headers={"Retry-After": "2"})
    return {"correlationId": job.correlation_id, "status": job.status, "result": job.result, "error": job.error}


@app.post("/v1/passports/extract", responses=_UPLOAD_ANSWERS)
async def extract_passport(
    request: Request,
    files: list[UploadFile] = File(...),
    expected_nationality: str | None = Form(None, max_length=3),
    expected_surname: str | None = Form(None, max_length=100),
    expected_given_names: str | None = Form(None, max_length=100),
    expected_document_number: str | None = Form(None, max_length=30),
    expected_birth_date: str | None = Form(None, max_length=10),
    expected_expiry_date: str | None = Form(None, max_length=10),
    expected_name_arabic: str | None = Form(None, max_length=150, description="the applicant's full name in Arabic, as "
                                            "typed on the form: compared with the Arabic name printed on the page"),
    expected_sex: str | None = Form(None, max_length=1, description="M, F or X as on the form: confirms the MRZ's sex, "
                                    "which no check digit covers"),
    owner: str = Depends(security.authenticate),
) -> dict:
    """Passports only, MRZ only. The upload is taken in and read like any other (same checks, same job, same result
    shape), but nothing except the machine-readable zone of a passport is accepted: a card, a visa, a residence permit or
    a page with no MRZ comes back failed, with a message for the applicant. POST /v1/documents/extract stays the endpoint
    for every kind of document."""
    return await extract(request, files, pipeline.PASSPORT_MRZ, expected_nationality, expected_surname,
                         expected_given_names, expected_document_number, expected_birth_date, expected_expiry_date,
                         expected_name_arabic, expected_sex, owner)


@app.post("/v1/cards/extract", responses=_UPLOAD_ANSWERS)
async def extract_card(
    request: Request,
    files: list[UploadFile] = File(...),
    expected_nationality: str | None = Form(None, max_length=3),
    expected_surname: str | None = Form(None, max_length=100),
    expected_given_names: str | None = Form(None, max_length=100),
    expected_document_number: str | None = Form(None, max_length=30),
    expected_birth_date: str | None = Form(None, max_length=10),
    expected_expiry_date: str | None = Form(None, max_length=10),
    expected_name_arabic: str | None = Form(None, max_length=150, description="the applicant's full name in Arabic, as "
                                            "typed on the form: compared with the Arabic name printed on the page"),
    expected_sex: str | None = Form(None, max_length=1, description="M, F or X as on the form: confirms the MRZ's sex, "
                                    "which no check digit covers"),
    owner: str = Depends(security.authenticate),
) -> dict:
    """Cards with no MRZ only: the printed front of a Gulf ID or of a European, UK or US residence card. The upload is
    taken in and read like any other (same checks, same job, same result shape), and no MRZ is searched for, which makes it
    the quickest way to read a card. A passport, a visa or the MRZ side of a card comes back failed, with a message for the
    applicant. Nothing printed carries a check digit, so every card read here is for a person to confirm.
    POST /v1/documents/extract stays the endpoint for every kind of document."""
    return await extract(request, files, pipeline.CARD_TEXT, expected_nationality, expected_surname,
                         expected_given_names, expected_document_number, expected_birth_date, expected_expiry_date,
                         expected_name_arabic, expected_sex, owner)


def _family_endpoint(path: str, family: str, summary: str):
    """One endpoint per family of documents: the same form fields, upload checks, job and result as
    POST /v1/documents/extract, but a document of another family comes back failed with a message for the applicant."""
    async def endpoint(
        request: Request,
        files: list[UploadFile] = File(...),
        expected_nationality: str | None = Form(None, max_length=3),
        expected_surname: str | None = Form(None, max_length=100),
        expected_given_names: str | None = Form(None, max_length=100),
        expected_document_number: str | None = Form(None, max_length=30),
        expected_birth_date: str | None = Form(None, max_length=10),
        expected_expiry_date: str | None = Form(None, max_length=10),
        expected_name_arabic: str | None = Form(None, max_length=150),
        expected_sex: str | None = Form(None, max_length=1),
        owner: str = Depends(security.authenticate),
    ) -> dict:
        return await extract(request, files, family, expected_nationality, expected_surname, expected_given_names,
                             expected_document_number, expected_birth_date, expected_expiry_date, expected_name_arabic,
                             expected_sex, owner)
    endpoint.__name__ = "extract_" + family
    endpoint.__doc__ = summary
    app.post(path, responses=_UPLOAD_ANSWERS)(endpoint)


_family_endpoint("/v1/visas/extract", pipeline.VISA_STICKER,
                 "UK, US and Schengen visa stickers only, read from their MRZ. Anything else (a passport page, a card, a visa "
                 "of another country) comes back failed with code not_a_visa and a message for the applicant.")
_family_endpoint("/v1/residence-cards/extract", pipeline.WESTERN_CARD,
                 "UK, US and Schengen-area residence cards only: the printed front, or the back with its MRZ. Anything else "
                 "comes back failed with code not_a_western_card. Printed values have no check digit: a person confirms them.")
_family_endpoint("/v1/gcc-cards/extract", pipeline.GCC_CARD,
                 "Gulf ID and residence cards only (Saudi Iqama, UAE, Kuwait, Qatar, Bahrain and Oman cards). Anything else "
                 "comes back failed with code not_a_gcc_card. Card values go to a person to confirm.")


def _language(request: Request, lang: str | None) -> str:
    """"ar" when the caller asks for Arabic (the lang field, or Accept-Language starting with ar), else "en"."""
    asked = (lang or "").strip().lower()
    if not asked:
        asked = (request.headers.get("accept-language") or "").split(",")[0].strip().lower()
    return "ar" if asked.startswith("ar") else "en"


@app.post("/v1/photos/check")
async def check_photo(request: Request, file: UploadFile = File(...),
                      lang: str = Form("", max_length=16, description="ar or en: the language of the messages "
                                                                       "(default: Accept-Language, else English)"),
                      owner: str = Depends(security.authenticate)) -> dict:
    """Is this personal photo usable for the application? Answers at once from the picture alone: one face, large enough,
    centred and whole, sharp, evenly lit, on a light plain background; with the face-landmark model also the head's pose,
    open eyes, a neutral mouth, glasses and a covered face. Nothing is stored or queued, and the face is not compared with
    anything (that is POST /v1/faces/compare). Each reason has a code and a message in Arabic and English."""
    started = time.monotonic()
    security.limiter.check(security.client_id(request, owner))
    security.allow(request, "upload", owner)
    data = await file.read(config.max_bytes() + 1)
    data = (await _upload_images(data, file.content_type, first_page_only=True,
                                  caller=_caller(request, owner)))[0]
    try:
        async with _decode_slot():
            verdict = await run_in_threadpool(photo.check, data, _language(request, lang))
    except photo.Unavailable as exc:
        raise HTTPException(503, {"code": "photo_check_unavailable", "message": str(exc)}) from None
    audit.event("photo_checked", key=owner, acceptable=verdict["acceptable"], issues=",".join(verdict["issues"]))
    metrics.observe("visa_ocr_call_seconds", time.monotonic() - started, call="photo_check")
    return verdict


@app.post("/v1/faces/compare")
async def compare_faces(request: Request, document: UploadFile = File(..., description="the passport data page (image or PDF)"),
                        selfie: UploadFile = File(..., alias="photo", description="the applicant's personal photo"),
                        owner: str = Depends(security.authenticate)) -> dict:
    """Does the personal photo show the person on the passport's data page? Answers at once with a similarity (cosine,
    -1 to 1), a decision (match, no_match or review, from the thresholds FACE_MATCH_ACCEPT and FACE_MATCH_REJECT) and the
    reason when no comparison was possible. Nothing is stored. On unless FACE_COMPARE=0; in production, until the thresholds
    are set, every decision is "review" (decisionHeld)."""
    started = time.monotonic()
    security.limiter.check(security.client_id(request, owner))
    security.allow(request, "upload", owner)
    if not config.face_compare_enabled():
        raise HTTPException(404, {"code": "face_compare_disabled",
                                  "message": "Face comparison is not switched on for this service (FACE_COMPARE)"})
    page = (await _upload_images(await document.read(config.max_bytes() + 1), document.content_type, first_page_only=True,
                                 caller=_caller(request, owner)))[0]
    face = (await _upload_images(await selfie.read(config.max_bytes() + 1), selfie.content_type, first_page_only=True,
                                 caller=_caller(request, owner)))[0]
    try:
        async with _decode_slot():
            answer = await run_in_threadpool(face_match.compare, page, face)
    except face_models.Unavailable as exc:
        raise HTTPException(503, {"code": "face_compare_unavailable", "message": str(exc)}) from None
    audit.event("face_compared", key=owner, decision=answer["decision"], reasons=",".join(answer["reasons"]))
    metrics.inc("visa_ocr_face_decisions_total", decision=answer["decision"])
    metrics.observe("visa_ocr_call_seconds", time.monotonic() - started, call="face_compare")
    return answer


class FaceCompareSetting(BaseModel):
    enabled: bool


def _face_compare_state() -> dict:
    on, source = settings.flag(settings.FACE_COMPARE, config.face_compare_env_default())
    out = {"enabled": on, "source": source, "environmentDefault": config.face_compare_env_default()}
    s = settings.stored(settings.FACE_COMPARE)
    if s is not None:
        out["changedAt"] = datetime.fromtimestamp(s[1], timezone.utc).isoformat(timespec="seconds")
        out["changedBy"] = s[2]
    return out


@app.get("/v1/settings/face-compare")
def get_face_compare(request: Request, owner: str = Depends(security.authenticate)) -> dict:
    """Whether face comparison (POST /v1/faces/compare) is on, and whether an admin set it here or FACE_COMPARE decides."""
    security.allow(request, "settings", owner)
    return _face_compare_state()


@app.put("/v1/settings/face-compare")
def set_face_compare(body: FaceCompareSetting, request: Request, owner: str = Depends(security.authenticate)) -> dict:
    """Turn face comparison on or off for the whole service, with no restart. Admin keys only. The value is kept in the job
    store: with PostgreSQL every pod follows it within SETTINGS_CACHE_SECONDS (5) and it survives restarts. Every change
    is written to the audit log with the key that made it. While it is on, /readyz requires the face models."""
    security.allow(request, "settings", owner)
    settings.set_value(settings.FACE_COMPARE, "on" if body.enabled else "off", owner)
    audit.event("setting_changed", key=owner, setting="face_compare", value="on" if body.enabled else "off")
    return _face_compare_state()


@app.get("/v1/models")
def list_models(request: Request, owner: str = Depends(security.authenticate)) -> dict:
    security.allow(request, "models", owner)
    registry = Registry()
    try:
        # fresh=False: a model folder is hashed again only when one of its files changed size or time, so asking often is cheap
        return {"models": [
            {"id": m.id, "task": m.task, "lang": m.lang, "version": m.version, "active": m.active,
             "status": registry.status(m, fresh=False), "metrics": m.metrics, "replaced": m.replaced}
            for m in registry.models()
        ]}
    except ManifestError as exc:
        raise HTTPException(503, {"code": "manifest_refused", "message": str(exc)}) from None
