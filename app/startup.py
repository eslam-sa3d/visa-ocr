"""Start-up checks shared by the API (app/main.py) and the stand-alone worker (python -m app.worker).

With PRODUCTION=1 a process refuses to start while any of these holds. Each message says what to set.
"""
from __future__ import annotations

import os
from urllib.parse import parse_qs, urlparse

from . import config, crypto


def _on(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def database_tls_problem(url: str) -> str | None:
    """The database connection must check the server's certificate and name (sslmode=verify-full)."""
    if not url:
        return None
    try:
        parsed = urlparse(url)
        mode = (parse_qs(parsed.query).get("sslmode") or [""])[-1]
    except ValueError:
        return "DATABASE_URL cannot be read"
    if mode != "verify-full":
        return ("the database connection does not verify the server (add sslmode=verify-full and sslrootcert=<CA file> to "
                "DATABASE_URL)")
    return None


def common_problems() -> list[str]:
    out = []
    if _on("ALLOW_UNVERIFIED_MODELS"):
        out.append("models without a checksum are allowed (ALLOW_UNVERIFIED_MODELS)")
    try:
        url = config.database_url()
    except RuntimeError as exc:
        out.append(str(exc))
        url = ""
    if (config.job_db_path() or url) and not (crypto.enabled() or config.storage_encrypted()):
        out.append("stored personal data is not encrypted (set DATA_KEY_FILE, or DATA_AT_REST_ENCRYPTED=1 on encrypted volumes)")
    if os.environ.get("DATA_ALLOW_PLAINTEXT_READ", "").strip() == "1":
        out.append("stored data that is not encrypted is accepted (DATA_ALLOW_PLAINTEXT_READ)")
    if crypto.enabled() and not crypto.gcm_selected():
        out.append("new data would be encrypted with Fernet (AES-128); set DATA_CIPHER=aes256gcm")
    problem = database_tls_problem(url)
    if problem:
        out.append(problem)
    if not url and not config.single_host():
        out.append("jobs are kept on this host only (SQLite or memory), so several replicas would not see each other's jobs: "
                   "set DATABASE_URL (PostgreSQL), or SINGLE_HOST=1 when exactly one instance runs")
    from . import model_registry  # noqa: WPS433
    if not model_registry.verification_configured():
        out.append("model files are not signed (set MANIFEST_PUBLIC_KEY_FILE; the release build puts the key in the image)")
    if config.face_compare_enabled():
        if not config.face_thresholds_set():
            out.append("face comparison is on with the default thresholds: set FACE_MATCH_ACCEPT and FACE_MATCH_REJECT from "
                       "tools/face_benchmark.py")
        from . import face_models  # noqa: WPS433
        for name in (face_models.DETECTOR, face_models.RECOGNIZER):
            if not face_models.available(name):
                out.append(f"face comparison is on but {name} is not installed or not the pinned file")
    if config.model_hot_swap() and not config.single_host():
        out.append("MODEL_HOT_SWAP=1 with several instances: a new model must come as a new image (rolling update)")
    return out
