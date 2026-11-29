"""Small HTTP server for the stand-alone worker (python -m app.worker): probes and metrics.

    GET /healthz   200 while the worker loop is turning (it checked the queue within WORKER_LIVENESS_SECONDS)
    GET /readyz    200 when the queue database answers as well; 503 otherwise
    GET /metrics   Prometheus metrics when METRICS_ENABLED=1 (app/metrics.py)

It listens on WORKER_HEALTH_PORT (default 8081; 0 = off), in plain HTTP, inside the pod only: the kubelet and the cluster's
monitoring reach it, no Route does (deploy/openshift). It answers nothing about jobs or documents.
"""
from __future__ import annotations

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import metrics

_last_turn = time.monotonic()


def turned() -> None:
    """Called by the worker loop on every pass."""
    global _last_turn
    _last_turn = time.monotonic()


def liveness_seconds() -> float:
    try:
        return max(10.0, float(os.environ.get("WORKER_LIVENESS_SECONDS", "120")))
    except ValueError:
        return 120.0


def alive() -> bool:
    return time.monotonic() - _last_turn < liveness_seconds()


def serve(store, port: int | None = None) -> ThreadingHTTPServer | None:
    if port is None:
        try:
            port = int(os.environ.get("WORKER_HEALTH_PORT", "8081"))
        except ValueError:
            port = 8081
    if port <= 0:
        return None

    class Handler(BaseHTTPRequestHandler):
        server_version = "visa-ocr-worker"
        sys_version = ""

        def log_message(self, *args) -> None:       # probes every few seconds: no access log
            return

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            path = self.path.split("?", 1)[0]
            if path == "/healthz":
                ok = alive()
                self._send(200 if ok else 503, json.dumps({"status": "ok" if ok else "stalled"}).encode())
            elif path == "/readyz":
                problems = [] if alive() else ["the worker loop has stalled"]
                try:
                    (getattr(store, "ping", None) or store.count)()
                except Exception:  # noqa: BLE001
                    problems.append("job store unavailable")
                body = {"status": "ready"} if not problems else {"status": "not_ready", "problems": problems}
                self._send(200 if not problems else 503, json.dumps(body).encode())
            elif path == "/metrics" and metrics.enabled():
                if not metrics.authorised(self.headers.get("Authorization")):
                    self._send(401, b'{"detail":"unauthorized"}')
                    return
                self._send(200, metrics.render().encode(), "text/plain; version=0.0.4")
            else:
                self._send(404, b'{"detail":"not found"}')

    httpd = ThreadingHTTPServer(("0.0.0.0", port), Handler)    # noqa: S104  # nosec B104
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="worker-health", daemon=True).start()
    return httpd
