"""API-key authentication, roles, rate limiting and security headers.

Set API_KEYS (comma-separated secrets) or API_KEY_SHA256 (comma-separated SHA-256 hex digests) to require a key
in the X-API-Key header (or 'Authorization: Bearer <key>'). With neither set, authentication is OFF: development only.
Rate limiting is per key (or per client address) and per process; put a gateway in front for a global limit.

Roles (least privilege, NCA ECC 2-2-3-3). Keys given in API_KEYS / API_KEY_SHA256 have the role "full": every action, on
their own jobs. For separate duties list the keys in a JSON file and set API_KEYS_FILE to it:

    [{"name": "portal",    "sha256": "<hex digest of the key>", "role": "uploader", "expires": "2027-06-30"},
     {"name": "review-ui", "sha256": "<hex digest>",            "role": "reviewer"},
     {"name": "ops",       "sha256": "<hex digest>",            "role": "admin", "expires": "2027-01-31"}]

    uploader   upload documents (the answer holds the result), parse MRZ text
    reviewer   parse MRZ text only (2.0.0 removed corrections and job reads); kept so existing key files still load
    admin      list models and their status
    full       everything above on its own jobs (the single-key set-up)

A key past its "expires" date (inclusive, UTC) is refused. Make a digest with:  printf %s "$KEY" | sha256sum

Optional per key in the file:
    "tenant": "portal-a"            the tenant its uploads belong to (default "default")
    "max_pending": 50               uploads this key may have waiting or being read (overrides MAX_PENDING_PER_KEY)
The key's "name" is the identity recorded in the security log.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, NoReturn
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from . import audit, config

_CID = re.compile(r"[A-Za-z0-9._\-]{1,64}")
_TENANT = re.compile(r"\*|[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


PERMISSIONS = {
    "uploader": {"upload", "read", "parse"},
    "reviewer": {"read", "read_any", "correct", "parse"},
    "admin": {"read", "read_any", "models", "settings"},
    "full": {"upload", "read", "parse", "correct", "models", "settings"},
}
_file_cache: tuple[str, float, list[dict]] | None = None


def _file_keys() -> list[dict]:
    """Keys with a role and an optional expiry date from API_KEYS_FILE. A file that is set but unusable stops the service:
    falling back to "no keys" would turn authentication off."""
    global _file_cache
    path = os.environ.get("API_KEYS_FILE", "").strip()
    if not path:
        return []
    try:
        mtime = os.stat(path).st_mtime
        if _file_cache and _file_cache[0] == path and _file_cache[1] == mtime:
            return _file_cache[2]
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        keys = []
        for item in raw:
            digest, role = str(item["sha256"]).strip().lower(), str(item.get("role", "")).strip()
            if not re.fullmatch(r"[0-9a-f]{64}", digest) or role not in PERMISSIONS:
                raise ValueError("each entry needs a 64-character sha256 and a role of " + ", ".join(sorted(PERMISSIONS)))
            expires = date.fromisoformat(item["expires"]) if item.get("expires") else None
            tenant = str(item.get("tenant") or "default").strip()
            tenants = item.get("tenants")
            if tenants is None:
                tenants = [tenant]
            if not isinstance(tenants, list) or not all(isinstance(t, str) and _TENANT.fullmatch(t) for t in tenants):
                raise ValueError("tenants must be a list of tenant names (letters, digits, '.', '_', '-') or [\"*\"]")
            if not _TENANT.fullmatch(tenant) or tenant == "*":
                raise ValueError("a tenant name is letters, digits, '.', '_' or '-'")
            mp = item.get("max_pending")
            if mp is not None and (not isinstance(mp, int) or isinstance(mp, bool) or mp < 0):
                raise ValueError("max_pending must be a whole number")
            keys.append({"digest": digest, "role": role, "expires": expires, "name": str(item.get("name", ""))[:64],
                         "tenant": tenant, "tenants": tenants, "max_pending": mp})
        if not keys:
            raise ValueError("no keys listed")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"API_KEYS_FILE cannot be used: {type(exc).__name__}: {exc}") from exc
    _file_cache = (path, mtime, keys)
    return keys


def _keys() -> list[dict]:
    raw_keys, raw_hashes = os.environ.get("API_KEYS", ""), os.environ.get("API_KEY_SHA256", "")
    out = [hashlib.sha256(k.strip().encode()).hexdigest() for k in raw_keys.split(",") if k.strip()]
    out += [h.strip().lower() for h in raw_hashes.split(",") if h.strip()]
    if not out and (raw_keys or raw_hashes):
        # A key variable is set but holds no usable key (for example "," from two empty variables). Fail closed:
        # treating this as "no key configured" would silently turn authentication off.
        raise RuntimeError("API_KEYS / API_KEY_SHA256 is set but contains no usable key")
    return [{"digest": d, "role": "full", "expires": None, "name": "", "tenant": "default", "tenants": ["default"],
             "max_pending": None} for d in out] + _file_keys()


def _digests() -> list[str]:
    return [k["digest"] for k in _keys()]


def weak_plain_keys() -> int:
    """How many plain API_KEYS values are shorter than 24 characters (guessable keys)."""
    return sum(1 for k in os.environ.get("API_KEYS", "").split(",") if k.strip() and len(k.strip()) < 24)


def auth_enabled() -> bool:
    return bool(_digests())


def uploading_keys() -> int:
    """How many configured keys may upload (decides the default per-key share of the queue)."""
    try:
        return sum(1 for k in _keys() if "upload" in PERMISSIONS.get(k["role"], ()))
    except RuntimeError:
        return 0


def _set_identity(request: Request, entry: dict | None) -> None:
    e = entry or {}
    request.state.role = e.get("role", "full")
    request.state.key_name = e.get("name", "")
    request.state.tenant = e.get("tenant", "default")
    request.state.tenants = list(e.get("tenants") or ["default"])
    request.state.max_pending = e.get("max_pending")


def key_name(request: Request) -> str:
    return getattr(request.state, "key_name", "") or ""


def tenant(request: Request) -> str:
    return getattr(request.state, "tenant", "default") or "default"


def may_read_tenant(request: Request, job_tenant: str) -> bool:
    scope = getattr(request.state, "tenants", None) or ["default"]
    return "*" in scope or (job_tenant or "default") in scope


def key_max_pending(request: Request) -> int:
    """Uploads this caller may have pending: its own "max_pending", else MAX_PENDING_PER_KEY (0 = no limit of its own)."""
    own = getattr(request.state, "max_pending", None)
    return config.max_pending_per_key() if own is None else int(own)


def _expired(entry: dict) -> bool:
    return entry["expires"] is not None and datetime.now(timezone.utc).date() > entry["expires"]


def _refuse_expired(request: Request, given: str, entry: dict) -> NoReturn:
    """Raise 401 for a key past its expiry date. A revoked key is treated like a wrong one: it counts against the per-client
    bad-key throttle and its event is written once per client per minute, so it can neither keep the service busy nor
    flood the security log."""
    client = client_id(request, "anonymous")
    path = request.url.path
    try:
        limiter.check("badkey:" + client, limit=config.bad_key_limit_per_minute())
    except HTTPException:
        if audit.first_in_window("auth_throttled:" + client):
            audit.event("auth_throttled", client=client, path=path)
        raise
    if audit.first_in_window("auth_key_expired:" + given[:16] + ":" + client):
        audit.event("auth_key_expired", key=given[:16], key_name=entry["name"], client=client, path=path)
    raise HTTPException(401, {"code": "key_expired", "message": "This API key has expired"},
                        headers={"WWW-Authenticate": "ApiKey"})


def authenticate(request: Request) -> str:
    """FastAPI dependency: returns the caller's owner id (a short hash of the key) or raises 401."""
    keys = _keys()
    _set_identity(request, None)
    if not keys:
        return "anonymous"
    key = request.headers.get("X-API-Key", "")
    auth = request.headers.get("Authorization", "")
    if not key and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
    given = hashlib.sha256(key.encode()).hexdigest()
    match = None
    for k in keys:                                   # every entry is compared, so timing does not reveal which one matched
        if hmac.compare_digest(given, k["digest"]):
            match = match or k
    path = request.url.path
    if match is not None:
        if _expired(match):
            _refuse_expired(request, given, match)
        _set_identity(request, match)
        return given[:16]
    # Throttle wrong keys per client address so a key cannot be guessed at full speed
    client = client_id(request, "anonymous")
    try:
        limiter.check("badkey:" + client, limit=config.bad_key_limit_per_minute())
    except HTTPException:
        if audit.first_in_window("auth_throttled:" + client):   # once per client per minute, not once per request
            audit.event("auth_throttled", client=client, path=path)
        raise
    audit.event("auth_failed", client=client, path=path, key_sent=bool(key))
    raise HTTPException(401, {"code": "unauthorized", "message": "A valid API key is required"},
                        headers={"WWW-Authenticate": "ApiKey"})


def allow(request: Request, permission: str, owner: str = "") -> str:
    """Refuse (403) unless the caller's role includes `permission`. Returns the role."""
    role = getattr(request.state, "role", "full")
    if permission not in PERMISSIONS.get(role, ()):
        audit.event("forbidden", key=owner, role=role, permission=permission, path=request.url.path)
        raise HTTPException(403, {"code": "forbidden", "message": f"This API key's role ({role}) does not allow this action"})
    return role


def may_read_any(request: Request) -> bool:
    return "read_any" in PERMISSIONS.get(getattr(request.state, "role", "full"), ())


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, who: str, limit: int | None = None, window: float = 60.0) -> None:
        limit = config.rate_limit_per_minute() if limit is None else limit
        if limit <= 0:
            return
        now = time.monotonic()
        with self._lock:
            q = self._hits[who]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                retry = max(1, int(window - (now - q[0])))
                raise HTTPException(429, {"code": "rate_limited", "message": "Too many requests; slow down"},
                                    headers={"Retry-After": str(retry)})
            q.append(now)
            if len(self._hits) > 10_000:                      # forget idle callers so the table cannot grow without bound
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - window]:
                    del self._hits[k]


limiter = RateLimiter()


def client_id(request: Request, owner: str) -> str:
    if owner != "anonymous":
        return owner
    if config.trust_proxy() and _from_trusted_proxy(request):
        # The router appends its own line after any the caller sent, so only the LAST element of the LAST line is the
        # address your own proxy saw; everything before it is client-chosen.
        lines = request.headers.getlist("X-Forwarded-For")
        hop = lines[-1].split(",")[-1].strip() if lines else ""
        if hop:
            return hop
    return request.client.host if request.client else "unknown"


def _from_trusted_proxy(request: Request) -> bool:
    """With TRUSTED_PROXIES set, X-Forwarded-For counts only when the connecting peer is one of them."""
    nets = config.trusted_proxies()
    if nets is None:
        return True
    import ipaddress  # noqa: WPS433
    try:
        peer = ipaddress.ip_address(request.client.host) if request.client else None
    except ValueError:
        return False
    if peer is None:
        return False
    if getattr(peer, "ipv4_mapped", None):
        peer = peer.ipv4_mapped
    return any(peer.version == n.version and peer in n for n in nets)


def safe_correlation_id(value: str | None, fallback: str) -> str:
    return value if value and _CID.fullmatch(value) else fallback


UI_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
          "img-src 'self' blob: data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


HSTS = "max-age=31536000; includeSubDomains"


def add_security_headers(response, path: str) -> None:
    # The service only speaks HTTPS (docker-entrypoint.sh); browsers ignore the header on a plain connection anyway
    response.headers.setdefault("Strict-Transport-Security", HSTS)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")
    if path.startswith("/v1"):
        response.headers.setdefault("Cache-Control", "no-store")      # results are personal data
    if path == "/ui":
        response.headers.setdefault("Content-Security-Policy", UI_CSP)


_ROUTE_PERMISSION = (
    (re.compile(r"/v1/(documents|passports|cards)/extract"), "upload"),
    (re.compile(r"/v1/(documents|photos)/check"), "upload"),
    (re.compile(r"/v1/faces/compare"), "upload"),
    (re.compile(r"/v1/mrz/parse"), "parse"),
)

# The routes that take a multipart upload and so may carry the whole-upload body (MAX_FILES x MAX_UPLOAD_BYTES). Every other
# /v1 path, the JSON /v1/mrz/parse among them, gets MAX_JSON_BODY_BYTES (16 KiB). Matched exactly (a trailing slash aside,
# which only earns Starlette's redirect), so an odd spelling of a JSON route can never borrow the upload ceiling.
UPLOAD_ROUTES = frozenset({
    "/v1/documents/check", "/v1/documents/extract", "/v1/passports/extract", "/v1/cards/extract",
    "/v1/visas/extract", "/v1/residence-cards/extract", "/v1/gcc-cards/extract",
    "/v1/photos/check", "/v1/faces/compare",
})


def body_limit_for(path: str) -> int:
    """The largest body a /v1 path may carry."""
    if path.rstrip("/") in UPLOAD_ROUTES:
        return config.max_body_bytes()
    return config.max_json_body_bytes()


def permission_for(path: str) -> str | None:
    """The permission a POST route needs, so it can be checked before the body is read. None: checked by the route."""
    for pattern, perm in _ROUTE_PERMISSION:
        if pattern.fullmatch(path):
            return perm
    return None


def refuse_before_body(scope) -> tuple[int, Any, dict] | None:
    """For a request that carries a body: (status, detail, headers) when its API key is missing, unknown or expired, so the
    body is never read or parsed for a caller without a usable key. Refusals are throttled and recorded exactly as
    authenticate() does. A known key that has not expired returns None and the request goes on."""
    from starlette.requests import Request as _Request  # noqa: WPS433
    keys = _keys()
    if not keys:
        return None
    request = _Request(scope)
    key = request.headers.get("X-API-Key", "")
    auth = request.headers.get("Authorization", "")
    if not key and auth.lower().startswith("bearer "):
        key = auth[7:].strip()
    given = hashlib.sha256(key.encode()).hexdigest()
    known = None
    for k in keys:                                   # every entry is compared, as in authenticate()
        if hmac.compare_digest(given, k["digest"]):
            known = known or k
    if known is not None:
        if _expired(known):                          # refused, throttled and recorded like a wrong key, before the body
            try:
                _refuse_expired(request, given, known)
            except HTTPException as exc:
                return exc.status_code, exc.detail, dict(exc.headers or {})
        # The role is checked before the body is read too: a key that may not use this route gets 403 at once, and nothing
        # it sent is parsed (a validation error could otherwise answer before the role check).
        needed = permission_for(request.url.path)
        if needed and needed not in PERMISSIONS.get(known["role"], ()):
            try:
                limiter.check(given[:16])            # the route's own per-key limit, which would have run before allow()
            except HTTPException as exc:
                return exc.status_code, exc.detail, dict(exc.headers or {})
            if audit.first_in_window("forbidden:" + given[:16] + ":" + needed):   # once per key per minute, not per request
                audit.event("forbidden", key=given[:16], role=known["role"], permission=needed, path=request.url.path)
            return 403, {"code": "forbidden", "message": f"This API key's role ({known['role']}) does not allow this action"}, {}
        return None
    client = client_id(request, "anonymous")
    path = request.url.path
    try:
        limiter.check("badkey:" + client, limit=config.bad_key_limit_per_minute())
    except HTTPException as exc:
        if audit.first_in_window("auth_throttled:" + client):
            audit.event("auth_throttled", client=client, path=path)
        return exc.status_code, exc.detail, dict(exc.headers or {})
    audit.event("auth_failed", client=client, path=path, key_sent=bool(key))
    return 401, {"code": "unauthorized", "message": "A valid API key is required"}, {"WWW-Authenticate": "ApiKey"}


class BodyLimit:
    """Pure ASGI guard: reject an oversized request body before the framework buffers it (and before auth runs), and refuse
    a request with a body and no valid API key before any of the body is read."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope.get("path", "").startswith("/v1"):
            return await self.app(scope, receive, send)
        limit = body_limit_for(scope.get("path", ""))
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            return await self._reject(send)
        if scope.get("method") in ("POST", "PUT", "PATCH"):
            refused = refuse_before_body(scope)
            if refused is not None:
                import json as _json  # noqa: WPS433
                status, detail, headers = refused
                body = _json.dumps({"detail": detail}).encode()
                await send({"type": "http.response.start", "status": status,
                            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                        (b"connection", b"close")]
                            + [(k.lower().encode(), str(v).encode()) for k, v in headers.items()]})
                await send({"type": "http.response.body", "body": body})
                return
        seen = 0
        started = False
        exceeded = False
        too_slow = False
        rejected = False
        import asyncio as _asyncio  # noqa: WPS433
        import time as _time  # noqa: WPS433
        deadline = _time.monotonic() + config.body_read_seconds()

        async def counting_receive():
            nonlocal seen, exceeded, too_slow
            # A client that sends its body slowly holds a connection and the memory read so far: the whole body must arrive
            # within BODY_READ_SECONDS (60), or the request is answered 408.
            try:
                msg = await _asyncio.wait_for(receive(), timeout=max(0.01, deadline - _time.monotonic()))
            except _asyncio.TimeoutError:
                too_slow = True
                raise _TooSlow() from None
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    exceeded = True
                    raise _TooLarge()
            return msg

        async def tracking_send(msg):
            nonlocal started, rejected
            if too_slow and not started:
                # The form parser caught the time-out and is about to answer "400 could not parse": say what happened.
                if not rejected:
                    rejected = True
                    await self._too_slow(send)
                return
            if exceeded and not started:
                # The form parser caught the error and is about to answer "400 could not parse": say what really happened.
                if not rejected:
                    rejected = True
                    await self._reject(send)
                return
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, counting_receive, tracking_send)
        except _TooLarge:
            if not started and not rejected:
                await self._reject(send)
        except _TooSlow:
            if not started and not rejected:
                await self._too_slow(send)

    @staticmethod
    async def _too_slow(send) -> None:
        body = b'{"detail":{"code":"body_too_slow","message":"The request body did not arrive in time"}}'
        await send({"type": "http.response.start", "status": 408,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    async def _reject(send) -> None:
        body = b'{"detail":{"code":"body_too_large","message":"The request body is too large"}}'
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                (b"connection", b"close")]})
        await send({"type": "http.response.body", "body": body})


class _TooLarge(Exception):
    pass


class _TooSlow(Exception):
    pass
