"""How many documents this service reads at the same time, worked out from what the container was given.

A reader holds its own copy of the reading models and reads one document at a time. One reader per processor core, as long
as each has about 1.6 GB of memory, uses the whole container whatever its size: the same image runs on 1 core and 2 GB, or on
6 cores and 18 GB, without a setting. READER_PROCESSES forces a number.

With one reader the documents are read in the service's own process, as before. With more, each reader is a separate
process (the main reader cannot read two documents at once inside one process) and uploads are shared between them.
"""
from __future__ import annotations

import logging
import math
import multiprocessing
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from . import config

log = logging.getLogger("visa-ocr")
_NO_LIMIT = 1 << 60            # cgroup v1 reports "no limit" as a number near the top of the range


def _first_line(path: str) -> str:
    try:
        with open(path, encoding="ascii") as fh:
            return fh.readline().strip()
    except (OSError, ValueError):
        return ""


def container_cores() -> float:
    """Processor cores this container may use: its CPU limit when one is set, else the cores it can see. The host's core
    count is the wrong number inside a limited container."""
    try:
        seen = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        seen = os.cpu_count() or 1
    quota = None
    parts = _first_line("/sys/fs/cgroup/cpu.max").split()                    # cgroup v2: "<quota|max> <period>"
    if len(parts) == 2 and parts[0] != "max":
        try:
            quota = int(parts[0]) / int(parts[1])
        except (ValueError, ZeroDivisionError):
            quota = None
    if quota is None:                                                        # cgroup v1
        try:
            q = int(_first_line("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") or -1)
            p = int(_first_line("/sys/fs/cgroup/cpu/cpu.cfs_period_us") or 0)
            quota = q / p if q > 0 and p > 0 else None
        except ValueError:
            quota = None
    return max(0.1, min(seen, quota)) if quota else float(seen)


def container_memory_bytes() -> int:
    """Memory this container may use: its limit when one is set, else the machine's memory. 0 when neither can be read."""
    for path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        text = _first_line(path)
        if text.isdigit() and 0 < int(text) < _NO_LIMIT:
            return int(text)
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        pass
    return _windows_memory_bytes()


def _windows_memory_bytes() -> int:
    """The machine's memory on Windows (no /proc, no sysconf there): GlobalMemoryStatusEx. 0 elsewhere or on failure."""
    if os.name != "nt":
        return 0
    try:
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _Status()
        status.dwLength = ctypes.sizeof(_Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys)
    except Exception:  # noqa: BLE001 - sizing falls back to the core count
        pass
    return 0


def count() -> int:
    """Readers to run: READER_PROCESSES when set to a number, else one per core, each with READER_MEMORY_GB (1.6) of memory
    after 0.6 GB is left for the service itself. 1.6 GB is a reader's measured peak with every model loaded, reading Arab
    passports, 12-megapixel phone photos, cards and visas (8 Dec 2026): 2 cores and 4 GB run 2 readers, 4 cores and 8 GB 4."""
    forced = os.environ.get("READER_PROCESSES", "").strip().lower()
    if forced.isdigit() and int(forced) > 0:
        return int(forced)
    try:
        each = max(0.5, float(os.environ.get("READER_MEMORY_GB", "1.6")))
    except ValueError:
        each = 1.6
    by_cores = max(1, math.floor(container_cores() + 0.01))
    memory = container_memory_bytes()
    by_memory = max(1, math.floor((memory / (1 << 30) - 0.6) / each)) if memory else by_cores
    return max(1, min(by_cores, by_memory))


def describe() -> dict:
    """What was found and decided, for /readyz and the start-up log."""
    return {"readers": count(), "cores": round(container_cores(), 2),
            "memoryGb": round(container_memory_bytes() / (1 << 30), 1)}


# ---------------------------------------------------------------------------------------------------------------------
# reader processes

# One single-process pool per reader. A reader that dies (stopped for memory, say) takes only its own pool down, so only the
# document it was reading is affected; the other readers go on with theirs.
_pools: list[ProcessPoolExecutor] = []
_busy: list[int] = []
_pool_lock = threading.Lock()


def _child_start(threads: int) -> None:
    """Runs once in each reader process: one document at a time here, on this reader's share of the cores, models loaded
    before the first upload arrives."""
    os.environ["READER_PROCESSES"] = "1"
    os.environ["JOB_THREADS"] = "1"
    os.environ.setdefault("PADDLE_CPU_THREADS", str(threads))
    os.environ.setdefault("OMP_NUM_THREADS", str(threads))
    os.environ.setdefault("RAPIDOCR_THREADS", str(threads))          # one RapidOCR session per reader process (JOB_THREADS=1)
    logging.basicConfig(level=logging.INFO)
    parent = os.getppid()

    def leave_with_the_service() -> None:      # a reader never outlives the service that started it
        import time
        while os.getppid() == parent:
            time.sleep(2)
        os._exit(0)
    threading.Thread(target=leave_with_the_service, name="parent-watch", daemon=True).start()
    warm_here()


def warm_here() -> None:
    """Load the readers now by reading a blank page, so the first applicant does not wait for it."""
    try:
        import io
        from PIL import Image
        from . import config
        from .engines import get_engine, get_engine_by_name
        blank = io.BytesIO()
        Image.new("RGB", (640, 420), "white").save(blank, format="PNG")
        from .engines import EngineUnavailable
        engine = get_engine()
        paddle = None
        if engine.name == "auto" and not config.warm_up_pair():
            try:
                paddle = get_engine_by_name("paddle-ocr")
            except EngineUnavailable:   # no PaddleOCR here (the lite image): the pair is the reader, so it is loaded now
                paddle = None
        if paddle is not None:
            # Only PaddleOCR, which reads every MRZ the passport, visa and residence-card endpoints answer. The Tesseract +
            # RapidOCR pair (about 0.9 GB with its peak) loads on the first upload that needs it (F-03).
            if hasattr(paddle, "mrz_strip"):
                paddle.mrz_strip([blank.getvalue()])
            paddle.extract([blank.getvalue()], None)
            return
        engine.extract([blank.getvalue()], None)
    except Exception as exc:  # noqa: BLE001 - a failed warm-up is not a failed start: the first read will report the cause
        log.warning("readers not loaded at start-up: %s", type(exc).__name__)


def _child_ping(seconds: float) -> int:
    import time
    time.sleep(seconds)
    return os.getpid()


def _child_warm() -> int:
    """In a reader process at start-up: load its models by reading a blank page, so its first upload does not wait."""
    warm_here()
    return os.getpid()


_warming: list = []                         # what start() set loading: the readers are ready when it has all finished
_warming_since: list = []                   # monotonic time the warm-up started
_warm_warned: list = []


def warmed() -> bool:
    """True when every reader has loaded its models (or no warm-up was started). A warm-up that takes longer than
    WARM_UP_MAX_SECONDS (default 180) never keeps the service out of work: it then counts as done, with a warning, and the
    first uploads load what is missing."""
    import time
    if all(w.done() if hasattr(w, "done") else not w.is_alive() for w in list(_warming)):
        return True
    if _warming_since and time.monotonic() - _warming_since[0] > config.warm_up_max_seconds():
        if not _warm_warned:
            _warm_warned.append(1)
            log.warning("the readers' warm-up took longer than %.0f s: reporting ready; the first uploads may be slower",
                        config.warm_up_max_seconds())
        return True
    return False


def _child_read(job_id: str, images: list[bytes], hint: str | None, applicant: dict,
                due_at: float | None = None) -> tuple[str, dict]:
    from . import worker
    from .engines import get_engine
    from .review import Applicant
    known = Applicant.__dataclass_fields__
    return worker.run_here(job_id, images, hint, Applicant(**{k: v for k, v in applicant.items() if k in known}), get_engine,
                           due_at)


def active() -> bool:
    """True when documents are read in separate reader processes (more than one reader)."""
    return count() > 1


def _threads_each() -> int:
    return max(1, math.floor(container_cores() / count() + 0.01))


def _new_pool() -> ProcessPoolExecutor:
    os.environ.setdefault("MALLOC_ARENA_MAX", "2")        # read by each reader process as it starts
    return ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"),
                               initializer=_child_start, initargs=(_threads_each(),))


def _ensure_pools_locked() -> None:
    if not _pools:
        n = count()
        _pools.extend(_new_pool() for _ in range(n))
        _busy[:] = [0] * n
        log.info("reading with %d reader processes, %d thread(s) each: %s", n, _threads_each(), describe())


def _get_pool() -> ProcessPoolExecutor:
    """The first reader's pool (kept for callers that need any one reader)."""
    with _pool_lock:
        _ensure_pools_locked()
        return _pools[0]


def _take() -> int:
    """The least busy reader; its count goes up until _give_back."""
    with _pool_lock:
        _ensure_pools_locked()
        i = min(range(len(_pools)), key=lambda k: _busy[k])
        _busy[i] += 1
        return i


def _give_back(i: int) -> None:
    with _pool_lock:
        if i < len(_busy):
            _busy[i] = max(0, _busy[i] - 1)


def _end(pool: ProcessPoolExecutor) -> None:
    """Stop a pool and its reader process now (a reader in the middle of a document is not waited for)."""
    processes = list((getattr(pool, "_processes", None) or {}).values())
    pool.shutdown(wait=False, cancel_futures=True)
    for process in processes:
        try:
            process.terminate()
        except Exception:  # noqa: BLE001 - already gone
            pass


def _replace(i: int, broken: ProcessPoolExecutor) -> None:
    with _pool_lock:
        if i < len(_pools) and _pools[i] is broken:
            _pools[i] = _new_pool()
    _end(broken)


def read(job_id: str, images: list[bytes], hint: str | None, applicant: dict, timeout: float,
         due_at: float | None = None) -> tuple[str, dict]:
    """Read one document in a reader process. A reader that died while reading it is replaced by a fresh one and the document
    is read once more there; the other readers and their documents are not affected. A document that makes the fresh reader
    die too is given up with reader_stopped, so it cannot take readers down again and again."""
    i = _take()
    try:
        for attempt in (1, 2):
            with _pool_lock:
                pool = _pools[i]
            try:
                return pool.submit(_child_read, job_id, images, hint, applicant, due_at).result(timeout=timeout)
            except BrokenProcessPool:
                log.error("reader %d stopped while reading job %s (attempt %d); starting a fresh reader", i, job_id, attempt)
                _replace(i, pool)
        return "failed", {"code": "reader_stopped",
                          "message": "The document could not be read. Send a smaller or clearer photo of the page."}
    finally:
        _give_back(i)


def start() -> None:
    """Bring the readers up at start-up. More than one reader: start every reader process (each loads its models as it
    starts). One reader: load the models in this process, in the background."""
    if os.environ.get("WARM_UP", "1").strip() == "0":
        return
    if active():
        with _pool_lock:
            _ensure_pools_locked()
            pools = list(_pools)
        # each reader process starts now and reads a blank page, so its models are loaded before the first upload
        _warming[:] = [pool.submit(_child_warm) for pool in pools]
        _warming_since[:] = [__import__("time").monotonic()]
    else:
        t = threading.Thread(target=warm_here, name="warm-up", daemon=True)
        _warming[:] = [t]
        _warming_since[:] = [__import__("time").monotonic()]
        t.start()


def stop() -> None:
    with _pool_lock:
        pools = list(_pools)
        _pools.clear()
        _busy.clear()
    for pool in pools:
        _end(pool)
