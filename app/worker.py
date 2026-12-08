"""Runs OCR jobs. Used in-process by the API (threads) and on its own: `python -m app.worker`."""
from __future__ import annotations

import collections
import logging
import threading
import time
from dataclasses import asdict
from typing import Callable

from . import config, health_server, metrics, pipeline, readers
from .engines import EngineUnavailable, get_engine
from .review import Applicant

log = logging.getLogger("visa-ocr")


def _run(job_id: str, images: list[bytes], hint: str | None, applicant: Applicant, engine_getter: Callable,
         queued_at: float | None = None) -> tuple[str, dict]:
    """Read one document and count it in the metrics (no document data in them)."""
    due_at = None
    if queued_at:
        waited = max(0.0, time.time() - queued_at)
        metrics.observe("visa_ocr_queue_wait_seconds", waited)
        due_at = queued_at + config.reading_budget_seconds()
        if (config.response_deadline_seconds() <= 30 and waited >= config.min_read_seconds()
                and due_at - time.time() < read_seconds_needed()):
            # it waited so long that its answer is due before a reading could end: the caller is told the service is busy
            # (or has had its 504 already), and the reader goes to an upload that can still be answered in time
            metrics.inc("visa_ocr_jobs_total", outcome="failed", kind="none", needs_review="no", code="busy")
            return "failed", {"code": "busy", "message": "The service is busy; try again shortly"}
    started = time.monotonic()
    with metrics.busy():
        status, payload = _read(job_id, images, hint, applicant, engine_getter, due_at)
    if status == "done":
        _note_read_seconds(time.monotonic() - started)
    doc_kind = metrics.kind(payload if status == "done" else None)
    metrics.observe("visa_ocr_read_seconds", time.monotonic() - started, kind=doc_kind)
    review = "yes" if status == "done" and (payload or {}).get("needsReview") else "no"
    metrics.inc("visa_ocr_jobs_total", outcome=status if status in ("done", "failed") else "other", kind=doc_kind,
                needs_review=review, code="" if status == "done" else str((payload or {}).get("code", ""))[:40])
    return status, payload


_recent_reads: "collections.deque[tuple[float, float]]" = collections.deque(maxlen=20)   # (when, seconds)
_recent_lock = threading.Lock()
RECENT_READS_SECONDS = 600       # readings older than this are forgotten: a busy spell does not set the rule for long


def _note_read_seconds(seconds: float) -> None:
    with _recent_lock:
        _recent_reads.append((time.monotonic(), seconds))


def read_seconds_needed() -> float:
    """How long a reading may take on this server: the 90th percentile of its last 20 readings of the past 10 minutes (a
    slow reading of a hard photo takes two to three times the median), at least MIN_READ_SECONDS and at most three quarters
    of the reading budget. An upload that waited in the queue and is left with less time than this before its answer is
    due is answered busy rather than read late. The cap, the 10-minute window and reading every upload that has not
    waited (_run) keep a spell of slow readings from turning every later upload away: refused uploads add no readings, so
    without them the rule could never ease."""
    now = time.monotonic()
    with _recent_lock:
        recent = sorted(s for when, s in _recent_reads if now - when <= RECENT_READS_SECONDS)
    typical = recent[min(len(recent) - 1, int(len(recent) * 0.9))] if len(recent) >= 3 else 0.0
    return max(config.min_read_seconds(), min(typical, 0.75 * config.reading_budget_seconds()))


def _queued_at(job) -> float | None:
    from datetime import datetime  # noqa: WPS433
    try:
        return datetime.fromisoformat(job.created_at).timestamp()
    except (TypeError, ValueError, AttributeError):
        return None


def _read(job_id: str, images: list[bytes], hint: str | None, applicant: Applicant, engine_getter: Callable,
          due_at: float | None = None) -> tuple[str, dict]:
    """Read one document: in a reader process when the service runs several, else here."""
    if readers.active():
        try:
            return readers.read(job_id, images, hint, asdict(applicant), config.job_max_seconds(), due_at)
        except Exception as exc:  # noqa: BLE001 - type only: an error text can repeat a value from the document
            log.error("job %s failed in its reader process: %s", job_id, type(exc).__name__)
            return "failed", {"code": "internal_error", "message": "Processing failed"}
    return run_here(job_id, images, hint, applicant, engine_getter, due_at)


def run_here(job_id: str, images: list[bytes], hint: str | None, applicant: Applicant, engine_getter: Callable,
             due_at: float | None = None) -> tuple[str, dict]:
    try:
        return pipeline.run(images, hint, applicant, engine_getter(), due_at=due_at)
    except EngineUnavailable as exc:
        return "failed", {"code": "engine_unavailable", "message": str(exc)}
    except Exception as exc:  # noqa: BLE001 - type and place only: an error text can repeat a value from the document
        log.error("job %s failed: %s at %s", job_id, type(exc).__name__, pipeline.where(exc))
        return "failed", {"code": "internal_error", "message": "Processing failed"}


def process_job(store, job_id: str, images: list[bytes], hint: str | None, applicant: Applicant,
                engine_getter: Callable = get_engine, token: int | None = None, queued_at: float | None = None) -> None:
    """Run one job and store the outcome. With a claim token (PostgreSQL queue) the claim is renewed while the job runs and
    the outcome is written only if this run still holds the claim."""
    if token is None:
        current = store.get(job_id)
        if current is None or current.status != "queued":
            # expired, or already failed as timed out while it waited: reading it now would spend a reader on a job the
            # caller has been told is over, and could turn "failed" into "done" afterwards
            return
        store.update(job_id, status="processing")
        status, payload = _run(job_id, images, hint, applicant, engine_getter, _queued_at(current))
        current = store.get(job_id)
        if current is not None and current.status == "processing":       # not failed by the sweep meanwhile
            store.update(job_id, status=status, **({"result": payload} if status == "done" else {"error": payload}))
        return
    done = threading.Event()

    def beat() -> None:
        while not done.wait(max(1.0, config.job_stale_seconds() / 3)):
            try:
                if not store.heartbeat(job_id, token):
                    return                              # claim lost: stop renewing; finish() will drop the result
            except Exception:  # noqa: BLE001 - a database blip; try again on the next beat
                log.warning("heartbeat failed for job %s", job_id)

    threading.Thread(target=beat, daemon=True).start()
    try:
        status, payload = _run(job_id, images, hint, applicant, engine_getter, queued_at)
    finally:
        done.set()
    kept = store.finish(job_id, token, status, **({"result": payload} if status == "done" else {"error": payload}))
    if not kept:
        log.warning("job %s: this run lost its claim; its result was dropped", job_id)


def work_once(store, engine_getter: Callable = get_engine) -> bool:
    """Claim and run one queued job. Returns False when the queue is empty."""
    claimed = store.claim()
    if claimed is None:
        return False
    job_id, images, hint, applicant = claimed
    known = Applicant.__dataclass_fields__
    process_job(store, job_id, images, hint, Applicant(**{k: v for k, v in applicant.items() if k in known}), engine_getter,
                token=getattr(claimed, "token", None), queued_at=getattr(claimed, "created_ts", None) or None)
    return True


def worker_loop(store, stop: threading.Event, engine_getter: Callable = get_engine, idle: float | None = None) -> None:
    idle = config.worker_poll_seconds() if idle is None else idle
    last_sweep = 0.0
    while not stop.is_set():
        health_server.turned()
        try:
            if time.time() - last_sweep > 30:
                store.requeue_stale()
                getattr(store, "sweep", lambda: None)()                           # expired rows are deleted here too, not only by the API nodes
                last_sweep = time.time()
            if not work_once(store, engine_getter):
                stop.wait(idle)
        except Exception as exc:  # noqa: BLE001  - a database blip must not kill the worker
            log.error("worker loop error: %s at %s", type(exc).__name__, pipeline.where(exc))
            stop.wait(2)


def applicant_dict(a: Applicant) -> dict:
    return asdict(a)


def main() -> None:  # pragma: no cover - started as its own process; tests call the parts
    """Stand-alone worker: the same start-up checks as the API, probes and metrics on WORKER_HEALTH_PORT, readers warmed up
    before the first job. SIGTERM: no new job is taken, the one in hand is finished, then the process ends."""
    import signal
    from . import audit, startup
    from .jobs import make_store
    logging.basicConfig(level=logging.INFO)
    if config.production():
        problems = startup.common_problems()
        if problems:
            raise SystemExit("PRODUCTION=1 but the set-up is not safe for production: " + "; ".join(problems))
    st = make_store()
    if not getattr(st, "queue", False):
        raise SystemExit("Set DATABASE_URL: a stand-alone worker needs the PostgreSQL queue")
    metrics.gauge_fn("visa_ocr_queue_depth", st.pending_count)
    ev = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: ev.set())
    signal.signal(signal.SIGINT, lambda *_: ev.set())
    health_server.serve(st)
    readers.start()
    audit.event("worker_started", production=config.production(), readers=readers.count())
    # One loop per reader process: each loop reads one document at a time, so a single loop would leave every other
    # loaded reader idle while the queue waits.
    loops = [threading.Thread(target=worker_loop, args=(st, ev), name=f"worker-loop-{i}", daemon=True)
             for i in range(max(1, readers.count()))]
    try:
        for t in loops:
            t.start()
        while any(t.is_alive() for t in loops):
            for t in loops:
                t.join(timeout=1.0)
    finally:
        ev.set()
        for t in loops:
            t.join()
        readers.stop()
        audit.event("worker_stopped")


if __name__ == "__main__":  # pragma: no cover
    main()
