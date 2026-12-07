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
    monkeypatch.setenv("STRIP_FIRST", "0")          # these tests are about the readers' path behind the strip
    out = AutoEngine().extract([b""], None)
    assert out.engine == "ensemble" and out.fields["textLines"] == [{"text": "عمان"}]


def test_the_arabic_recogniser_is_not_run_for_a_document_of_another_state(monkeypatch):
    import numpy as np
    from app.engines import paddle_ocr

    class Rec:
        def __init__(self, texts):
            self.texts, self.calls = texts, 0

        def predict(self, crops):
            self.calls += 1
            return [{"rec_text": t, "rec_score": s} for t, s in self.texts[:len(crops)]]
    crops = [np.zeros((20, 400, 3))] * 3
    utopia = TD3                                     # UTO: not an Arab state
    en = Rec([(utopia[0], 0.99), (utopia[1], 0.99), ("شيء", 0.3)])
    ar = Rec([("x", 0.9)] * 3)
    reader = paddle_ocr.SharedReader.__new__(paddle_ocr.SharedReader)
    reader.recognisers = {"en": en, "ar": ar}
    out = reader._read_once(crops, lambda lang, rec: list(rec.predict(crops)))
    assert ar.calls == 0 and list(out) == ["en"]
    monkeypatch.setenv("ARABIC_ONLY_WHEN_NEEDED", "0")
    reader._read_once(crops, lambda lang, rec: list(rec.predict(crops)))
    assert ar.calls == 1
    # a Jordanian MRZ: Arabic is read
    jor = ["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<6JOR9003152F3106143<<<<<<<<<<<<<<04"]
    monkeypatch.delenv("ARABIC_ONLY_WHEN_NEEDED")
    en.texts = [(jor[0], 0.99), (jor[1], 0.99), ("شيء", 0.3)]
    reader._read_once(crops, lambda lang, rec: list(rec.predict(crops)))
    assert ar.calls == 2


class StripPaddle(SlowPaddle):
    def __init__(self, strip):
        super().__init__()
        self.strip, self.pages = strip, 0

    def mrz_strip(self, images):
        return self.strip, 0.7

    def extract(self, images, hint, deep=True):
        self.pages += 1
        return super().extract(images, hint, deep)


class PartPair:
    """The quick look's pair read the lines, but its two readers did not agree in full."""
    name = "ensemble"

    def __init__(self, lines):
        self.lines = lines

    def extract(self, images, hint):
        return EngineOutput(engine="ensemble", mrz_lines=self.lines, fields={"agreedFields": ["documentNumber"]})


def _setup(monkeypatch, paddle, pair):
    import app.engines as engines
    monkeypatch.setattr(engines, "get_engine_by_name", lambda n: {"paddle-ocr": paddle, "ensemble": pair}[n])
    monkeypatch.setenv("QUICK_LOOK_PARALLEL", "1")
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "3")
    monkeypatch.setenv("STRIP_FIRST", "0")          # the readers' path behind the strip


def test_a_document_of_another_state_is_answered_from_the_mrz_when_two_readers_agree(monkeypatch):
    paddle = StripPaddle(TD3)
    _setup(monkeypatch, paddle, PartPair(TD3))
    out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == TD3 and out.fields["mrzOnly"] is True and paddle.pages == 0     # the page was not read
    assert "names" in out.fields["agreedFields"]


def test_the_page_is_read_when_the_readers_differ_or_the_state_is_arab_or_it_is_switched_off(monkeypatch):
    other = TD3[:1] + ["L898902C36UTO7408122F1204159ZE184226B<<<<<11"]       # the pair read a different line 2
    paddle = StripPaddle(TD3)
    _setup(monkeypatch, paddle, PartPair(other))
    out = AutoEngine().extract([b""], None)
    assert paddle.pages == 1 and not out.fields.get("mrzOnly")
    jor = ["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<6JOR9003152F3106143<<<<<<<<<<<<<<04"]
    paddle = StripPaddle(jor)
    _setup(monkeypatch, paddle, PartPair(jor))
    AutoEngine().extract([b""], None)
    assert paddle.pages == 1                                            # an Arab state: its page is read
    paddle = StripPaddle(TD3)
    _setup(monkeypatch, paddle, PartPair(TD3))
    monkeypatch.setenv("MRZ_ONLY_NON_ARAB", "0")
    AutoEngine().extract([b""], None)
    assert paddle.pages == 1
