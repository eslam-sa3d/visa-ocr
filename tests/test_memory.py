"""F-03: memory. Only PaddleOCR is loaded at start-up, ONNX Runtime keeps no arena, PaddlePaddle returns its memory."""
import os


class _Engine:
    def __init__(self, name, calls):
        self.name, self.calls = name, calls

    def extract(self, images, hint, deep=True):
        self.calls.append(self.name)

    def mrz_strip(self, images):
        self.calls.append(self.name + ".strip")


def _warm(monkeypatch, pair):
    import app.engines as engines
    from app import readers
    calls = []
    monkeypatch.setattr(engines, "get_engine", lambda: _Engine("auto", calls))
    monkeypatch.setattr(engines, "get_engine_by_name", lambda n: _Engine(n, calls))
    if pair is None:
        monkeypatch.delenv("WARM_UP_PAIR", raising=False)
    else:
        monkeypatch.setenv("WARM_UP_PAIR", pair)
    readers.warm_here()
    return calls


def test_start_up_loads_paddle_only_by_default(monkeypatch):
    assert _warm(monkeypatch, None) == ["paddle-ocr.strip", "paddle-ocr"]


def test_the_pair_is_loaded_at_start_up_when_asked(monkeypatch):
    assert _warm(monkeypatch, "1") == ["auto"]                 # the whole reader, pair included, as before


def test_onnx_sessions_keep_no_memory_arena(monkeypatch):
    import pytest
    rutils = pytest.importorskip("rapidocr_onnxruntime.utils")
    from app.engines import rapid_ocr
    monkeypatch.setattr(rutils, "SessionOptions", rutils.SessionOptions)
    rapid_ocr._cap_onnx_threads(1)
    opts = rutils.SessionOptions()
    assert opts.enable_cpu_mem_arena is False and opts.enable_mem_pattern is False and opts.intra_op_num_threads == 1


def test_paddle_uses_the_system_allocator_unless_told_otherwise():
    import app.engines.paddle_ocr  # noqa: F401 - sets the default on import
    assert os.environ.get("FLAGS_use_system_allocator") in ("1", "0")


def test_without_paddle_the_pair_is_loaded_at_start_up(monkeypatch):
    """The lite image has no PaddleOCR: start-up then loads the pair, so the first upload does not wait for it."""
    import app.engines as engines
    from app import readers
    from app.engines.base import EngineUnavailable
    calls = []

    def by_name(n):
        if n == "paddle-ocr":
            raise EngineUnavailable("no PaddleOCR")
        return _Engine(n, calls)
    monkeypatch.setattr(engines, "get_engine", lambda: _Engine("auto", calls))
    monkeypatch.setattr(engines, "get_engine_by_name", by_name)
    monkeypatch.delenv("WARM_UP_PAIR", raising=False)
    readers.warm_here()
    assert calls == ["auto"]
