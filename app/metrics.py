"""Prometheus metrics, in the plain text format, with no extra package.

Off unless METRICS_ENABLED=1. The API serves them at GET /metrics, the stand-alone worker on its health port
(WORKER_HEALTH_PORT). Set METRICS_TOKEN to require "Authorization: Bearer <token>" from the scraper. Keep /metrics off the
public Route: in OpenShift it is reached through the Service by the cluster's monitoring only (deploy/openshift).

Labels never carry document data: only a route name, an HTTP status class, a fixed outcome code, and a document kind from a
short fixed list. Counts are per process; Prometheus adds them up across pods.
"""
from __future__ import annotations

import hmac
import os
import threading
import time
from typing import Callable

_lock = threading.Lock()
_counters: dict[tuple[str, tuple], float] = {}
_gauges: dict[tuple[str, tuple], float] = {}
_hist: dict[tuple[str, tuple], list] = {}
_gauge_fns: dict[str, Callable[[], float]] = {}

BUCKETS = (0.25, 0.5, 1, 2, 3, 5, 8, 13, 20, 30, 60, 120)
KINDS = {"passport", "visa", "id_card", "residence_permit", "gcc_id", "permit", "other"}
_HELP = {
    "visa_ocr_http_requests_total": "HTTP requests answered, by route and status class",
    "visa_ocr_jobs_total": "Jobs finished, by outcome (done/failed), document kind and whether they need review",
    "visa_ocr_read_seconds": "Time to read one document in a reader, by document kind",
    "visa_ocr_queue_wait_seconds": "Time a job waited between upload and the start of its reading",
    "visa_ocr_queue_depth": "Jobs waiting or being read (this process's view of the store)",
    "visa_ocr_readers_busy": "Readers reading a document right now in this process",
    "visa_ocr_uploads_refused_total": "Uploads refused before a job was queued, by reason code",
    "visa_ocr_call_seconds": "Time to answer a call that is answered at once (photo check, face comparison), by call",
    "visa_ocr_face_decisions_total": "Face comparisons answered, by decision (match, no_match, review)",
    "visa_ocr_degraded_total": "Optional reading steps that failed and were skipped, by step and error type (accuracy may drop)",
}


def enabled() -> bool:
    return os.environ.get("METRICS_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")


def token() -> str:
    """METRICS_TOKEN, or the content of METRICS_TOKEN_FILE (a mounted secret)."""
    path = os.environ.get("METRICS_TOKEN_FILE", "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return "\0unreadable"                  # a set but unreadable file never means "no token"
    return os.environ.get("METRICS_TOKEN", "").strip()


def authorised(header: str | None) -> bool:
    token_value = token()
    if not token_value:
        return True
    given = (header or "")
    given = given[7:].strip() if given.lower().startswith("bearer ") else ""
    return hmac.compare_digest(given.encode(), token_value.encode())


def _key(labels: dict) -> tuple:
    return tuple(sorted((k, str(v)[:40]) for k, v in labels.items()))


def kind(result: dict | None) -> str:
    doc = (result or {}).get("document") or {}
    k = str(doc.get("kind") or doc.get("documentType") or "other").lower()
    return k if k in KINDS else "other"


def inc(name: str, value: float = 1.0, **labels) -> None:
    with _lock:
        k = (name, _key(labels))
        _counters[k] = _counters.get(k, 0.0) + value


def gauge_add(name: str, value: float, **labels) -> None:
    with _lock:
        k = (name, _key(labels))
        _gauges[k] = _gauges.get(k, 0.0) + value


def gauge_fn(name: str, fn) -> None:
    """A gauge read when /metrics is asked (queue depth from the store)."""
    _gauge_fns[name] = fn


def observe(name: str, seconds: float, **labels) -> None:
    with _lock:
        k = (name, _key(labels))
        h = _hist.setdefault(k, [[0] * len(BUCKETS), 0, 0.0])
        for i, b in enumerate(BUCKETS):
            if seconds <= b:
                h[0][i] += 1
        h[1] += 1
        h[2] += seconds


def degraded(step: str, exc: BaseException) -> None:
    """Count an optional step that failed and was skipped: a silent loss of accuracy shows on the dashboard."""
    inc("visa_ocr_degraded_total", step=step, error=type(exc).__name__)


class busy:
    """with metrics.busy(): ...  counts a reader at work."""

    def __enter__(self):
        gauge_add("visa_ocr_readers_busy", 1)
        self.t = time.monotonic()
        return self

    def __exit__(self, *exc):
        gauge_add("visa_ocr_readers_busy", -1)
        return False


def _fmt(labels: tuple, extra: tuple = ()) -> str:
    items = list(labels) + list(extra)
    if not items:
        return ""
    esc = [(k, v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")) for k, v in items]
    return "{" + ",".join(f'{k}="{v}"' for k, v in esc) + "}"


def render() -> str:
    lines: list[str] = []
    seen: set[str] = set()

    def head(name: str, typ: str) -> None:
        if name not in seen:
            seen.add(name)
            lines.append(f"# HELP {name} {_HELP.get(name, name)}")
            lines.append(f"# TYPE {name} {typ}")

    for name, fn in list(_gauge_fns.items()):
        try:
            value = float(fn())
        except Exception:  # noqa: BLE001 - a store blip must not break the scrape
            continue
        head(name, "gauge")
        lines.append(f"{name} {value}")
    with _lock:
        for (name, labels), v in sorted(_counters.items()):
            head(name, "counter")
            lines.append(f"{name}{_fmt(labels)} {v}")
        for (name, labels), v in sorted(_gauges.items()):
            head(name, "gauge")
            lines.append(f"{name}{_fmt(labels)} {v}")
        for (name, labels), (counts, n, total) in sorted(_hist.items()):
            head(name, "histogram")
            for b, c in zip(BUCKETS, counts):
                lines.append(f"{name}_bucket{_fmt(labels, (('le', str(b)),))} {c}")
            lines.append(f"{name}_bucket{_fmt(labels, (('le', '+Inf'),))} {n}")
            lines.append(f"{name}_sum{_fmt(labels)} {round(total, 4)}")
            lines.append(f"{name}_count{_fmt(labels)} {n}")
    return "\n".join(lines) + "\n"


def reset() -> None:
    """For tests."""
    with _lock:
        _counters.clear()
        _gauges.clear()
        _hist.clear()
