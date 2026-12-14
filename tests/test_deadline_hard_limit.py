"""F-12: the deadline is a hard limit. The strip read and the early page read stop when the answer is due, instead of
running to their end and answering late."""
import time
from concurrent.futures import ThreadPoolExecutor

from app import config
from app.engines import AutoEngine, _wait_early
from app.engines import paddle_ocr
from app.engines.base import EngineOutput


def test_a_strip_step_starts_only_when_it_ends_before_the_answer_is_due():
    with config.answer_by(2.0):
        assert paddle_ocr._fits(1.0)
    with config.answer_by(1.0):
        assert not paddle_ocr._fits(1.0)                # 1 s of work and the answer reserve do not fit in 1 s
    assert paddle_ocr._fits(1000.0)                     # no deadline at all: always


def test_the_early_page_read_is_not_waited_for_past_the_deadline():
    pool = ThreadPoolExecutor(1)
    slow = pool.submit(time.sleep, 3)
    t = time.monotonic()
    with config.answer_by(1.0):
        out = _wait_early(slow)
    assert time.monotonic() - t < 1.2                   # answered in time, not after the 3 s read
    assert out.mrz_lines is None and out.mrz_searched     # nothing read, and no later search starts for it
    pool.shutdown(wait=False)


def test_a_ready_early_read_is_used_as_it_is():
    pool = ThreadPoolExecutor(1)
    ready = pool.submit(lambda: EngineOutput(engine="paddle-ocr", mrz_lines=["X"]))
    with config.answer_by(5.0):
        assert _wait_early(ready).mrz_lines == ["X"]
    pool.shutdown()


def test_the_whole_page_is_not_read_after_the_strip_when_no_time_is_left(monkeypatch):
    """The strip's reading passed every check digit but the quick look did not confirm it; with less time left than a page
    read takes, that reading is the answer instead of a page read that would end after the deadline."""
    import app.engines as engines
    td3 = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
    pages = []

    class Paddle:
        name = "paddle-ocr"

        def extract(self, images, hint, deep=True):
            pages.append(1)
            return EngineOutput(engine="paddle-ocr", mrz_lines=td3)

    class Pair:
        name = "ensemble"

        def extract(self, images, hint):
            return EngineOutput(engine="ensemble", mrz_lines=None, fields={})

    strip = EngineOutput(engine="paddle-ocr", mrz_lines=td3, fields={"mrzOnly": True})
    monkeypatch.setattr(engines, "get_engine_by_name", lambda n: Paddle() if n == "paddle-ocr" else Pair())
    monkeypatch.setattr(engines, "_strip_answer", lambda images, hint: None)
    monkeypatch.setattr(engines, "_strip_first", lambda paddle, images: strip)
    monkeypatch.setattr(engines, "_agrees_with_quick_look", lambda out, seen: None)
    monkeypatch.setenv("QUICK_LOOK_PARALLEL", "1")
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "1")
    monkeypatch.setenv("PAGE_READ_SECONDS", "6")
    with config.answer_by(3.0):
        out = AutoEngine().extract([b""], "passport")
    assert out.mrz_lines == td3 and not pages
