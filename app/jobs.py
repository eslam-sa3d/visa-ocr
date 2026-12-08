"""Job stores. Results contain personal data, so every job expires (JOB_TTL_MINUTES) and is deleted.

JobStore keeps jobs in memory (lost on restart). SqliteJobStore (set JOB_DB_PATH) survives restarts and can be
shared by several worker processes on one host. For several hosts set DATABASE_URL: see pgstore.py (PostgreSQL + work queue).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import config, crypto

PENDING = ("queued", "processing")
TIMED_OUT = {"code": "timed_out", "message": "Processing took too long and was stopped. Upload the document again."}


@dataclass
class Job:
    id: str
    correlation_id: str
    owner: str = ""
    status: str = "queued"  # queued | processing | done | failed
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    result: dict | None = None
    error: dict | None = None
    consent_training: bool = False  # applicant agreed their images may be kept for model training
    tenant: str = "default"         # the uploading key's tenant; reviewer keys are limited to their tenants
    idem_key: str | None = None     # digest of the caller's Idempotency-Key, if it sent one
    reused: bool = False            # create_if_room returned an earlier job for the same Idempotency-Key (not stored)

    def to_dict(self) -> dict:
        return {
            "jobId": self.id,
            "correlationId": self.correlation_id,
            "status": self.status,
            "createdAt": self.created_at,
            "result": self.result,
            "error": self.error,
        }


class OwnerBusy(Exception):
    """This API key already has as many uploads pending as it may (MAX_PENDING_PER_KEY)."""


def idem_digest(owner: str, key: str | None) -> str | None:
    """What is stored for an Idempotency-Key: a digest bound to the key's owner, never the value the caller sent."""
    if not key:
        return None
    return hashlib.sha256(f"{owner}|{key}".encode("utf-8")).hexdigest()[:32]


def _idem_window(ttl: int) -> int:
    return min(ttl, config.idempotency_seconds())


class JobStore:
    def __init__(self, ttl_seconds: int | None = None) -> None:
        self._jobs: dict[str, tuple[float, Job]] = {}
        self._lock = threading.Lock()
        self._ttl = ttl_seconds
        self._settings: dict[str, tuple[str, float, str]] = {}

    def get_setting(self, name: str) -> tuple[str, float, str] | None:
        """(value, when it was set, who set it), or None: a setting changed at run time (app/settings.py)."""
        with self._lock:
            return self._settings.get(name)

    def set_setting(self, name: str, value: str, by: str) -> None:
        with self._lock:
            self._settings[name] = (value, time.time(), by)

    @property
    def ttl(self) -> int:
        return config.job_ttl_seconds() if self._ttl is None else self._ttl

    def _purge_locked(self) -> None:
        now = time.time()
        cutoff = now - self.ttl
        for jid in [k for k, (t, _) in self._jobs.items() if t < cutoff]:
            del self._jobs[jid]
        # A job still queued or running long after it was accepted is stuck (a reader that never returned). Mark it failed
        # so it stops holding one of the MAX_PENDING_JOBS places and the caller gets an answer.
        stuck = now - config.job_max_seconds()
        for t, job in self._jobs.values():
            if job.status in PENDING and t < stuck:
                job.status, job.error = "failed", dict(TIMED_OUT)

    def sweep(self) -> None:
        with self._lock:
            self._purge_locked()

    def create(self, correlation_id: str, owner: str = "") -> Job:
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner)
        with self._lock:
            self._purge_locked()
            self._jobs[job.id] = (time.time(), job)
        return job

    def create_if_room(self, correlation_id: str, owner: str, limit: int, owner_limit: int = 0, tenant: str = "default",
                       idem: str | None = None) -> Job | None:
        """Count pending jobs and insert under one lock, so concurrent uploads cannot overrun the cap. None: the queue is
        full. OwnerBusy: this owner's share is full. With `idem` (see idem_digest), an earlier job of the same owner with the
        same key is returned instead (job.reused)."""
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner, tenant=tenant, idem_key=idem)
        with self._lock:
            self._purge_locked()
            if idem:
                since = time.time() - _idem_window(self.ttl)
                for t, j in self._jobs.values():
                    if j.owner == owner and j.idem_key == idem and t >= since:
                        j.reused = True
                        return j
            pending = [j for _, j in self._jobs.values() if j.status in PENDING]
            if len(pending) >= limit:
                return None
            if owner_limit and sum(1 for j in pending if j.owner == owner) >= owner_limit:
                raise OwnerBusy()
            self._jobs[job.id] = (time.time(), job)
        return job

    def discard(self, job_id: str) -> None:
        with self._lock:
            self._jobs.pop(job_id, None)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            self._purge_locked()
            entry = self._jobs.get(job_id)
            return entry[1] if entry else None

    def update(self, job_id: str, **changes) -> None:
        with self._lock:
            entry = self._jobs.get(job_id)
            if entry is None:        # expired while processing: nothing to update
                return
            for key, value in changes.items():
                setattr(entry[1], key, value)

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for _, j in self._jobs.values() if j.status in PENDING)

    def count(self) -> int:
        with self._lock:
            return len(self._jobs)


class SqliteJobStore:
    def __init__(self, path: str, ttl_seconds: int | None = None) -> None:
        self._path = path
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        old_umask = os.umask(0o077)                    # the database holds personal data: owner-only files
        try:
            c0 = self._conn()
            c0.close()
        finally:
            os.umask(old_umask)
        self._lock_down()
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, correlation_id TEXT, owner TEXT, status TEXT, created_at TEXT, created_ts REAL,
                result TEXT, error TEXT, consent_training INTEGER)""")
            have = {row[1] for row in c.execute("PRAGMA table_info(jobs)")}
            for col in ("tenant", "idem_key"):          # added after the first release: a file made before gets them here
                if col not in have:
                    c.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT")  # noqa: S608 - fixed names
            c.execute("CREATE INDEX IF NOT EXISTS jobs_idem ON jobs (owner, idem_key)")
            c.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT, set_ts REAL, set_by TEXT)")

    def get_setting(self, name: str) -> tuple[str, float, str] | None:
        """(value, when it was set, who set it), or None: a setting changed at run time (app/settings.py)."""
        with self._conn() as c:
            row = c.execute("SELECT value, set_ts, set_by FROM settings WHERE name = ?", (name,)).fetchone()
        return (row[0], row[1], row[2]) if row else None

    def set_setting(self, name: str, value: str, by: str) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO settings (name, value, set_ts, set_by) VALUES (?, ?, ?, ?) ON CONFLICT(name) DO UPDATE "
                      "SET value = excluded.value, set_ts = excluded.set_ts, set_by = excluded.set_by",
                      (name, value, time.time(), by))

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._path, timeout=10, check_same_thread=False, isolation_level=None)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA secure_delete=ON")            # overwrite deleted rows instead of leaving them in free pages
        return c

    def _lock_down(self) -> None:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.chmod(self._path + suffix, 0o600)
            except OSError:
                pass

    def sweep(self) -> None:
        with self._lock, self._conn() as c:
            self._purge(c)
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._lock_down()

    @property
    def ttl(self) -> int:
        return config.job_ttl_seconds() if self._ttl is None else self._ttl

    def _purge(self, c: sqlite3.Connection) -> None:
        now = time.time()
        c.execute("DELETE FROM jobs WHERE created_ts < ?", (now - self.ttl,))
        # stuck jobs: see JobStore._purge_locked. The error is sealed for its own row, like every other stored value.
        stuck = c.execute("SELECT id, owner, tenant FROM jobs WHERE status IN ('queued','processing') AND created_ts < ?",
                          (now - config.job_max_seconds(),)).fetchall()
        for job_id, owner, tenant in stuck:
            c.execute("UPDATE jobs SET status='failed', error=? WHERE id = ? AND status IN ('queued','processing')",
                      (crypto.seal_text(json.dumps(TIMED_OUT), crypto.job_context(job_id, "error", crypto.row_identity(owner, tenant))), job_id))

    _INSERT = ("INSERT INTO jobs (id, correlation_id, owner, status, created_at, created_ts, result, error, consent_training, "
               "tenant, idem_key) VALUES (?,?,?,?,?,?,?,?,?,?,?)")

    def create(self, correlation_id: str, owner: str = "") -> Job:
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner)
        with self._lock, self._conn() as c:
            self._purge(c)
            c.execute(self._INSERT, (job.id, correlation_id, owner, job.status, job.created_at, time.time(), None, None, 0,
                                     job.tenant, None))
        return job

    def create_if_room(self, correlation_id: str, owner: str, limit: int, owner_limit: int = 0, tenant: str = "default",
                       idem: str | None = None) -> Job | None:
        """Count and insert in one write transaction (other processes sharing the file wait on BEGIN IMMEDIATE). See
        JobStore.create_if_room for what comes back."""
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner, tenant=tenant, idem_key=idem)
        earlier = None
        with self._lock:
            c = self._conn()
            try:
                c.execute("BEGIN IMMEDIATE")
                self._purge(c)
                if idem:
                    row = c.execute("SELECT id FROM jobs WHERE owner = ? AND idem_key = ? AND created_ts >= ? "
                                    "ORDER BY created_ts LIMIT 1", (owner, idem, time.time() - _idem_window(self.ttl))).fetchone()
                    if row:
                        c.execute("ROLLBACK")
                        earlier = row[0]
                if earlier is None:
                    n = c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','processing')").fetchone()[0]
                    if n >= limit:
                        c.execute("ROLLBACK")
                        return None
                    if owner_limit:
                        mine = c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','processing') AND owner = ?",
                                         (owner,)).fetchone()[0]
                        if mine >= owner_limit:
                            c.execute("ROLLBACK")
                            raise OwnerBusy()
                    c.execute(self._INSERT, (job.id, correlation_id, owner, job.status, job.created_at, time.time(), None, None,
                                             0, tenant, idem))
                    c.execute("COMMIT")
            finally:
                c.close()
        if earlier is not None:
            found = self.get(earlier)
            if found is not None:
                found.reused = True
                return found
        return job

    def discard(self, job_id: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def get(self, job_id: str) -> Job | None:
        with self._lock, self._conn() as c:
            self._purge(c)
            row = c.execute("SELECT id, correlation_id, owner, status, created_at, result, error, consent_training, tenant "
                            "FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        return Job(id=row[0], correlation_id=row[1], owner=row[2], status=row[3], created_at=row[4],
                   result=json.loads(crypto.unseal_text(row[5], crypto.job_context(row[0], "result", crypto.row_identity(row[2], row[8])))) if row[5] else None,
                   error=json.loads(crypto.unseal_text(row[6], crypto.job_context(row[0], "error", crypto.row_identity(row[2], row[8])))) if row[6] else None,
                   consent_training=bool(row[7]), tenant=row[8] or "default")

    def update(self, job_id: str, **changes) -> None:
        cols, vals = [], []
        owner = ""
        if any(k in ("result", "error") for k in changes):
            with self._lock, self._conn() as c:
                row = c.execute("SELECT owner, tenant FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return
            owner = crypto.row_identity(row[0], row[1])
        for key, value in changes.items():
            if key in ("result", "error"):
                # results hold the applicant's data: encrypted in the file when DATA_KEY_FILE is set, and sealed for this
                # job, column and owner, so a value moved to another row or a changed owner column does not open
                value = (crypto.seal_text(json.dumps(value, ensure_ascii=False), crypto.job_context(job_id, key, owner))
                         if value is not None else None)
            elif key == "consent_training":
                value = int(bool(value))
            elif key not in ("status",):
                continue
            cols.append(f"{key} = ?")
            vals.append(value)
        if cols:
            with self._lock, self._conn() as c:
                c.execute(f"UPDATE jobs SET {', '.join(cols)} WHERE id = ?", (*vals, job_id))  # noqa: S608  # nosec B608

    def pending_count(self) -> int:
        with self._lock, self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','processing')").fetchone()[0]

    def count(self) -> int:
        with self._lock, self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def make_store():
    if config.database_url():
        from .pgstore import PgJobStore
        return PgJobStore()
    path = config.job_db_path()
    return SqliteJobStore(path) if path else JobStore()
