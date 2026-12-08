"""PostgreSQL job store with a work queue, for several API/worker processes or hosts.

The API inserts a job (images included, as bytea) and returns at once; workers claim jobs with
SELECT ... FOR UPDATE SKIP LOCKED, so each job is processed once even with many workers. Images are erased
as soon as the job finishes; every row is deleted after JOB_TTL_MINUTES. A running worker renews its claim
(heartbeat); a worker that dies stops renewing, and after JOB_STALE_SECONDS the job is re-queued (up to JOB_MAX_ATTEMPTS,
then it fails). Every write by a run carries its attempt number, so a run that lost its claim cannot overwrite the job.

Enable with DATABASE_URL=postgresql://user:pass@host/db (or DATABASE_URL_FILE). Rows hold personal data while a job is
running: use TLS that checks the server, sslmode=verify-full (the production start-up check requires it), and disk
encryption.
"""
from __future__ import annotations

import contextlib
import threading
import time
import uuid
from datetime import datetime, timezone

from . import config, crypto
from .jobs import Job, OwnerBusy, _idem_window

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, correlation_id TEXT, owner TEXT, status TEXT NOT NULL, created_at TEXT, created_ts DOUBLE PRECISION,
  result JSONB, error JSONB, consent_training BOOLEAN DEFAULT FALSE,
  hint TEXT, applicant JSONB, images BYTEA[], attempts INT DEFAULT 0, locked_ts DOUBLE PRECISION);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs (status, created_ts);
CREATE INDEX IF NOT EXISTS jobs_created ON jobs (created_ts);
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS tenant TEXT;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS idem_key TEXT;
CREATE INDEX IF NOT EXISTS jobs_idem ON jobs (owner, idem_key);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT, set_ts DOUBLE PRECISION, set_by TEXT);
"""


class PgJobStore:
    queue = True

    def __init__(self, url: str | None = None, ttl_seconds: int | None = None) -> None:
        import psycopg
        self._psycopg = psycopg
        self._url = url or config.database_url()
        self._ttl = ttl_seconds
        self._local = threading.local()
        with self._conn() as c:
            c.execute(SCHEMA)

    def get_setting(self, name: str) -> tuple[str, float, str] | None:
        """(value, when it was set, who set it), or None: a setting changed at run time, shared by every pod."""
        with self._conn() as c:
            row = c.execute("SELECT value, set_ts, set_by FROM settings WHERE name = %s", (name,)).fetchone()
        return (row[0], row[1], row[2]) if row else None

    def set_setting(self, name: str, value: str, by: str) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO settings (name, value, set_ts, set_by) VALUES (%s, %s, %s, %s) ON CONFLICT (name) DO UPDATE "
                      "SET value = EXCLUDED.value, set_ts = EXCLUDED.set_ts, set_by = EXCLUDED.set_by",
                      (name, value, time.time(), by))

    @contextlib.contextmanager
    def _conn(self):
        """One connection per thread, kept open and reused. Opening a connection for every call made status polling the most
        expensive thing the service did (measured: 80 clients polling a small server cut reading throughput to a fifth).
        The number of connections is bounded by the number of threads; each statement has a time limit."""
        c = getattr(self._local, "c", None)
        if c is None or c.closed or c.broken:
            c = self._psycopg.connect(self._url, autocommit=True, connect_timeout=5,
                                      options=f"-c statement_timeout={config.db_statement_timeout_ms()} -c lock_timeout=5000")
            self._local.c = c
        try:
            yield c
        except self._psycopg.OperationalError:
            with contextlib.suppress(Exception):
                c.close()
            self._local.c = None            # the next call reconnects
            raise

    @property
    def ttl(self) -> int:
        return config.job_ttl_seconds() if self._ttl is None else self._ttl

    def _purge(self, c) -> None:
        c.execute("DELETE FROM jobs WHERE created_ts < %s", (time.time() - self.ttl,))

    def sweep(self) -> None:
        with self._conn() as c:
            self._purge(c)

    # ---- API side
    def create(self, correlation_id: str, owner: str = "") -> Job:
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner)
        with self._conn() as c:
            c.execute("INSERT INTO jobs (id, correlation_id, owner, status, created_at, created_ts) VALUES (%s,%s,%s,%s,%s,%s)",
                      (job.id, correlation_id, owner, "preparing", job.created_at, time.time()))
        return job

    def create_if_room(self, correlation_id: str, owner: str, limit: int, owner_limit: int = 0, tenant: str = "default",
                       idem: str | None = None) -> Job | None:
        """Count pending jobs and insert in one transaction under an advisory lock, so API nodes cannot overrun the cap. See
        jobs.JobStore.create_if_room for what comes back."""
        job = Job(id=uuid.uuid4().hex, correlation_id=correlation_id, owner=owner, tenant=tenant, idem_key=idem)
        earlier = None
        with self._conn() as c:
            with c.transaction():
                c.execute("SELECT pg_advisory_xact_lock(7406001)")
                if idem:
                    row = c.execute("SELECT id FROM jobs WHERE owner=%s AND idem_key=%s AND created_ts >= %s "
                                    "ORDER BY created_ts LIMIT 1", (owner, idem, time.time() - _idem_window(self.ttl))).fetchone()
                    earlier = row[0] if row else None
                if earlier is None:
                    n = c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('preparing','queued','processing') "
                                  "AND created_ts >= %s", (time.time() - self.ttl,)).fetchone()[0]
                    if n >= limit:
                        return None
                    if owner_limit:
                        mine = c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('preparing','queued','processing') "
                                         "AND created_ts >= %s AND owner=%s", (time.time() - self.ttl, owner)).fetchone()[0]
                        if mine >= owner_limit:
                            raise OwnerBusy()
                    c.execute("INSERT INTO jobs (id, correlation_id, owner, status, created_at, created_ts, tenant, idem_key) "
                              "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                              (job.id, correlation_id, owner, "preparing", job.created_at, time.time(), tenant, idem))
        if earlier is not None:
            found = self.get(earlier)
            if found is not None:
                found.reused = True
                return found
        return job

    def discard(self, job_id: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM jobs WHERE id=%s AND status='preparing'", (job_id,))

    def submit(self, job_id: str, images: list[bytes], hint: str | None, applicant: dict) -> None:
        from psycopg.types.json import Jsonb
        with self._conn() as c:
            # images, form data, results and errors are encrypted in the database when DATA_KEY_FILE is set, each sealed for
            # its own job, column and owner
            owner = self._owner(c, job_id)
            c.execute("UPDATE jobs SET images=%s, hint=%s, applicant=%s, status='queued' WHERE id=%s",
                      ([crypto.seal(b, crypto.job_context(job_id, "images", owner)) for b in images], hint,
                       Jsonb(crypto.seal_json(applicant, crypto.job_context(job_id, "applicant", owner))), job_id))

    @staticmethod
    def _owner(c, job_id: str) -> str:
        row = c.execute("SELECT owner, tenant FROM jobs WHERE id=%s", (job_id,)).fetchone()
        return crypto.row_identity(row[0], row[1]) if row else ""

    def get(self, job_id: str) -> Job | None:
        # An expired job is never returned; the rows themselves are deleted by sweep() (housekeeping thread and workers), not on
        # every read: a DELETE per status poll was most of the database load.
        with self._conn() as c:
            row = c.execute("SELECT id, correlation_id, owner, status, created_at, result, error, consent_training, tenant "
                            "FROM jobs WHERE id=%s AND created_ts >= %s", (job_id, time.time() - self.ttl)).fetchone()
        if not row:
            return None
        status = "queued" if row[3] == "preparing" else row[3]
        return Job(id=row[0], correlation_id=row[1], owner=row[2], status=status, created_at=row[4],
                   result=crypto.unseal_json(row[5], crypto.job_context(row[0], "result", crypto.row_identity(row[2], row[8]))),
                   error=crypto.unseal_json(row[6], crypto.job_context(row[0], "error", crypto.row_identity(row[2], row[8]))),
                   consent_training=bool(row[7]), tenant=row[8] or "default")

    def update(self, job_id: str, **changes) -> None:
        from psycopg.types.json import Jsonb
        sets, vals = [], []
        owner = ""
        if any(k in ("result", "error") for k in changes):
            with self._conn() as c:
                owner = self._owner(c, job_id)
        for key, value in changes.items():
            if key == "status":
                sets.append("status=%s"); vals.append(value)
            elif key in ("result", "error"):
                sets.append(f"{key}=%s")  # noqa: S608 - fixed names
                vals.append(Jsonb(crypto.seal_json(value, crypto.job_context(job_id, key, owner))) if value is not None else None)
            elif key == "consent_training":
                sets.append("consent_training=%s"); vals.append(bool(value))
        if changes.get("status") in ("done", "failed"):
            sets.append("images=NULL, hint=NULL, applicant=NULL")   # nothing the caller sent outlives the job
        if sets:
            with self._conn() as c:
                c.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=%s", (*vals, job_id))  # noqa: S608  # nosec B608

    def pending_count(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('preparing','queued','processing')").fetchone()[0]

    def ping(self) -> None:
        with self._conn() as c:
            c.execute("SELECT 1")

    def count(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]

    # ---- worker side
    def requeue_stale(self) -> int:
        """Retry jobs whose worker died; fail them after too many attempts."""
        from psycopg.types.json import Jsonb
        now = time.time()
        cutoff = now - config.job_stale_seconds()
        with self._conn() as c, c.transaction():        # both steps see one state
            dead = c.execute("SELECT id, owner, tenant FROM jobs WHERE status='processing' AND locked_ts < %s AND attempts >= %s",
                             (cutoff, config.job_max_attempts())).fetchall()
            for job_id, owner, tenant in dead:      # the fixed error is sealed for its row like every other stored error
                c.execute("UPDATE jobs SET status='failed', images=NULL, hint=NULL, applicant=NULL, error=%s "
                          "WHERE id=%s AND status='processing'",
                          (Jsonb(crypto.seal_json({"code": "internal_error", "message": "Processing failed"},
                                                  crypto.job_context(job_id, "error", crypto.row_identity(owner, tenant)))), job_id))
            # a row left 'preparing' by an API process that stopped between create and submit would hold a slot until the TTL
            c.execute("DELETE FROM jobs WHERE status='preparing' AND created_ts < %s", (cutoff,))
            return c.execute("UPDATE jobs SET status='queued' WHERE status='processing' AND locked_ts < %s", (cutoff,)).rowcount

    def heartbeat(self, job_id: str, token: int) -> bool:
        """Renew a claim while the job runs. False when this run no longer holds the claim."""
        with self._conn() as c:
            return c.execute("UPDATE jobs SET locked_ts=%s WHERE id=%s AND status='processing' AND attempts=%s",
                             (time.time(), job_id, token)).rowcount == 1

    def finish(self, job_id: str, token: int, status: str, result: dict | None = None, error: dict | None = None) -> bool:
        """Write the outcome only if this run still holds the claim (same attempt number, still processing). A run that was
        re-queued or failed by the stale sweep gets False and its result is dropped."""
        from psycopg.types.json import Jsonb
        with self._conn() as c:
            owner = self._owner(c, job_id)
            return c.execute("UPDATE jobs SET status=%s, result=%s, error=%s, images=NULL, hint=NULL, applicant=NULL "
                             "WHERE id=%s AND status='processing' AND attempts=%s",
                             (status, Jsonb(crypto.seal_json(result, crypto.job_context(job_id, "result", owner)))
                              if result is not None else None,
                              Jsonb(crypto.seal_json(error, crypto.job_context(job_id, "error", owner)))
                              if error is not None else None, job_id, token)).rowcount == 1

    def claim(self) -> "Claim | None":
        """Take the oldest queued job, or None. Safe with any number of concurrent workers. The returned tuple also carries
        .token (the attempt number), which heartbeat() and finish() need."""
        with self._conn() as c:
            row = c.execute(
                "UPDATE jobs SET status='processing', attempts=attempts+1, locked_ts=%s "
                "WHERE id = (SELECT id FROM jobs WHERE status='queued' AND images IS NOT NULL "
                "ORDER BY created_ts FOR UPDATE SKIP LOCKED LIMIT 1) "
                "RETURNING id, images, hint, applicant, attempts, owner, created_ts, tenant", (time.time(),)).fetchone()
        if not row:
            return None
        owner = crypto.row_identity(row[5], row[7])
        claim = Claim((row[0], [crypto.unseal(b, crypto.job_context(row[0], "images", owner)) for b in row[1]], row[2],
                       crypto.unseal_json(row[3], crypto.job_context(row[0], "applicant", owner)) or {}))
        claim.token = row[4]
        claim.created_ts = row[6] or 0.0
        return claim


class Claim(tuple):
    """(job_id, images, hint, applicant) plus .token, the attempt number that fences this run's writes."""
    token: int = 0
    created_ts: float = 0.0


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()
