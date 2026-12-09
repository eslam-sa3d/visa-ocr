"""Settings an admin can change at run time through the API, with no restart (GET and PUT /v1/settings/...).

A value is kept in the job store, so with PostgreSQL every pod sees the same value and it survives restarts; with the
in-memory store it lasts until the service stops. Each pod reads it again at most every SETTINGS_CACHE_SECONDS (5), so a
change reaches every pod within that time. With no value set, the environment variable decides, as before.
"""
from __future__ import annotations

import os
import threading
import time

_store = None
_cache: dict[tuple[int, str], tuple[float, tuple[str, float, str] | None]] = {}   # by (store, name)
_lock = threading.Lock()

FACE_COMPARE = "face_compare"


def bind(store) -> None:
    """Pin the store that holds the values (tests); by default the API's own job store is used."""
    global _store
    with _lock:
        _store = store
        _cache.clear()


def _the_store():
    """The bound store, else the API's own (app.main.store, looked up without importing the app: a reader process that
    never loaded it simply has no run-time settings)."""
    if _store is not None:
        return _store
    import sys
    main = sys.modules.get("app.main")
    return getattr(main, "store", None)


def _cache_seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("SETTINGS_CACHE_SECONDS", "5")))
    except ValueError:
        return 5.0


def stored(name: str) -> tuple[str, float, str] | None:
    """(value, when it was set, who set it) for a setting changed through the API, or None."""
    store = _the_store()
    if store is None or not hasattr(store, "get_setting"):
        return None
    now = time.monotonic()
    with _lock:
        hit = _cache.get((id(store), name))
        if hit and now - hit[0] < _cache_seconds():
            return hit[1]
    try:
        value = store.get_setting(name)
    except Exception:                       # the store is unreachable: keep the last value known, else the environment's
        with _lock:
            hit = _cache.get((id(store), name))
            return hit[1] if hit else None
    with _lock:
        _cache[(id(store), name)] = (now, value)
    return value


def set_value(name: str, value: str, by: str) -> None:
    store = _the_store()
    if store is None or not hasattr(store, "set_setting"):
        raise RuntimeError("no store to keep settings in")
    store.set_setting(name, value, by)
    with _lock:
        _cache.pop((id(store), name), None)


def flag(name: str, env_default: bool) -> tuple[bool, str]:
    """(on or off, where that came from: "api" or "environment")."""
    s = stored(name)
    if s is not None and s[0] in ("on", "off"):
        return s[0] == "on", "api"
    return env_default, "environment"
