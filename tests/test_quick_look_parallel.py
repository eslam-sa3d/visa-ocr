"""PaddleOCR reads beside the quick look: the answer is the same as reading in turn, only sooner."""
import time

import pytest

from app import config
from app.engines import AutoEngine
from app.engines.base import EngineOutput

TD3 = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]


class SlowPaddle:
    name = "paddle-ocr"

    def __init__(self):
        self.started = None

    def extract(self, images, hint, deep=True):
        self.started = time.monotonic()
        time.sleep(0.6)
        return EngineOutput(engine="paddle-ocr", mrz_lines=TD3, mrz_confidence=0.99, fields={"textLines": [{"text": "x"}]})


class SlowPair:
    name = "ensemble"

    def extract(self, images, hint):
        time.sleep(0.6)
        return EngineOutput(engine="ensemble", mrz_lines=None, fields={})


@pytest.mark.parametrize("parallel", ["1", "0"])
def test_same_answer_and_sooner_when_parallel(monkeypatch, parallel):
    import app.engines as engines
    paddle, pair = SlowPaddle(), SlowPair()
    monkeypatch.setattr(engines, "get_engine_by_name", lambda n: paddle if n == "paddle-ocr" else pair)
    monkeypatch.setenv("QUICK_LOOK_PARALLEL", parallel)
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "3")
    t = time.monotonic()
    out = AutoEngine().extract([b""], None)
    took = time.monotonic() - t
    assert out.mrz_lines == TD3
    if parallel == "1":
        assert took < 1.0 and paddle.started - t < 0.3        # PaddleOCR started at once, beside the quick look
    else:
        assert took >= 1.2


def test_default_follows_the_cores(monkeypatch):
    from app import readers
    monkeypatch.delenv("QUICK_LOOK_PARALLEL", raising=False)
    monkeypatch.setattr(readers, "count", lambda: 1)
    monkeypatch.setattr(readers, "container_cores", lambda: 8)
    assert config.quick_look_parallel() is True
    monkeypatch.setattr(readers, "container_cores", lambda: 2)
    assert config.quick_look_parallel() is False


def test_an_arab_passport_answered_by_the_quick_look_takes_the_page_text_paddle_is_reading(monkeypatch):
    import app.engines as engines
    jor = ["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<6JOR9003152F3106143<<<<<<<<<<<<<<04"]

    class Pair:
        name = "ensemble"

        def extract(self, images, hint):
            from app.engines.ensemble import _ALL_FIELDS
            return EngineOutput(engine="ensemble", mrz_lines=jor, fields={"agreedFields": list(_ALL_FIELDS)})

    class Paddle(SlowPaddle):
        def extract(self, images, hint, deep=True):
            time.sleep(0.3)
            return EngineOutput(engine="paddle-ocr", mrz_lines=jor, fields={"textLines": [{"text": "عمان"}]})

    class Tess:
        def second_zone(self, images, lines):
            return False
    paddle = Paddle()
    monkeypatch.setattr(engines, "get_engine_by_name",
                        lambda n: {"paddle-ocr": paddle, "ensemble": Pair(), "tesseract-mrz": Tess()}[n])
    monkeypatch.setenv("QUICK_LOOK_PARALLEL", "1")
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "3")
    out = AutoEngine().extract([b""], None)
    assert out.engine == "ensemble" and out.fields["textLines"] == [{"text": "عمان"}]
