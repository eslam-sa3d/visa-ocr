"""STRIP_FIRST and the 5-second answer: the MRZ strip read alone answers a document of a state that is not an Arab one;
an Arab state's page is read once, in Arabic only; the slower searches run only while time is left. Made-up documents."""
import time

from app import config
from app.engines import AutoEngine
from app.engines.base import EngineOutput

TD3 = ["P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<", "L898902C36UTO7408122F1204159ZE184226B<<<<<10"]
JOR = ["P<JORSAMPLE<<NORA<TEST<<<<<<<<<<<<<<<<<<<<<<", "A1234567<6JOR9003152F3106143<<<<<<<<<<<<<<04"]


class Paddle:
    name = "paddle-ocr"

    def __init__(self, strip):
        self.strip, self.pages, self.page_langs = strip, 0, None

    def mrz_strip(self, images):
        return self.strip, 0.93

    def page_text(self, images, langs):
        self.page_langs = langs
        return [{"text": "سامي تامر", "box": [[0, 0], [10, 0], [10, 5], [0, 5]], "score": 0.9, "image": 0}]

    def extract(self, images, hint, deep=True):
        self.pages += 1
        return EngineOutput(engine="paddle-ocr", mrz_lines=self.strip, mrz_confidence=0.9, fields={"textLines": []})


class Pair:
    name = "ensemble"

    def __init__(self):
        self.calls = 0

    def extract(self, images, hint):
        self.calls += 1
        return EngineOutput(engine="ensemble", mrz_lines=None)


def _setup(monkeypatch, paddle, pair):
    import app.engines as engines
    monkeypatch.setattr(engines, "get_engine_by_name", lambda n: {"paddle-ocr": paddle, "ensemble": pair}[n])
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "3")
    monkeypatch.delenv("STRIP_FIRST", raising=False)


def test_another_state_is_answered_from_the_strip_alone(monkeypatch):
    paddle, pair = Paddle(TD3), Pair()
    _setup(monkeypatch, paddle, pair)
    out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == TD3 and out.fields.get("stripFirst") and out.mrz_searched
    assert paddle.pages == 0 and pair.calls == 0 and "textLines" not in out.fields   # no page, no quick look


def test_an_arab_state_has_its_page_read_once_in_arabic(monkeypatch):
    paddle, pair = Paddle(JOR), Pair()
    _setup(monkeypatch, paddle, pair)
    out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == JOR and paddle.page_langs == ("ar",) and out.fields["textLines"]
    assert paddle.pages == 0 and pair.calls == 0


def test_a_strip_that_fails_a_check_digit_goes_the_usual_way(monkeypatch):
    bad = [TD3[0], TD3[1][:9] + "9" + TD3[1][10:]]
    paddle, pair = Paddle(bad), Pair()
    _setup(monkeypatch, paddle, pair)
    AutoEngine().extract([b""], None)
    assert paddle.pages == 1 or pair.calls >= 1


def test_switched_off(monkeypatch):
    paddle, pair = Paddle(TD3), Pair()
    _setup(monkeypatch, paddle, pair)
    monkeypatch.setenv("STRIP_FIRST", "0")
    out = AutoEngine().extract([b""], None)
    assert not (out.fields or {}).get("stripFirst")


def test_the_deadline_and_its_settings(monkeypatch):
    monkeypatch.delenv("RESPONSE_DEADLINE_SECONDS", raising=False)
    monkeypatch.delenv("EXTRACT_WAIT_SECONDS", raising=False)
    assert config.response_deadline_seconds() == 20.0 and config.extract_wait_seconds() == 20.0
    assert config.reading_budget_seconds() == 19.4
    assert config.time_left() == float("inf")
    with config.answer_by(2.0):
        assert 1.9 < config.time_left() <= 2.0
    assert config.arabic_page_langs() == ("ar",)
    monkeypatch.setenv("ARABIC_PAGE_LANGS", "en,ar")
    assert config.arabic_page_langs() == ("en", "ar")


def test_no_slow_search_when_time_is_up(monkeypatch):
    """No MRZ in the strip or on the page, and the answer is due: the second pair's long search is not started."""
    paddle, pair = Paddle(None), Pair()
    paddle.extract = lambda images, hint, deep=True: EngineOutput(engine="paddle-ocr", mrz_lines=None,
                                                                   fields={"textLines": [{"text": "x"}]})
    _setup(monkeypatch, paddle, pair)
    monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "0")
    with config.answer_by(1.0):
        started = time.monotonic()
        out = AutoEngine().extract([b""], None)
    assert pair.calls == 0 and out.mrz_searched and time.monotonic() - started < 1.0


def test_the_strip_rows_are_cut_out_and_read_whole(monkeypatch):
    from PIL import Image, ImageDraw
    from app.engines.mrz_band import Band
    from app.engines.paddle_ocr import PaddleOcrEngine
    img = Image.new("L", (900, 120), 255)
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, 880, 45], fill=0)          # two rows of ink
    d.rectangle([20, 70, 880, 95], fill=0)
    seen = []

    class Rec:
        def predict(self, crops):
            seen.append([c.shape for c in crops])
            return [{"rec_text": TD3[i], "rec_score": 0.95} for i in range(len(crops))]

    class Shared:
        recognisers = {"en": Rec()}
    eng = PaddleOcrEngine.__new__(PaddleOcrEngine)
    import threading
    eng._infer = threading.Lock()
    monkeypatch.setattr(eng, "_shared_reader", lambda: (Shared(), {}), raising=False)
    out = eng._read_band_rows(Band(image=img, quarter=0, score=1.0, box=(0, 0, 900, 120)))
    assert len(out) == 2 and out[0][0] == TD3                       # as it lies, then turned half round
    assert len(seen[0]) == 2 and all(h == 48 for h, w, _ in seen[0])


def test_the_mrz_rows_are_found_by_the_text_finder_on_a_small_copy(monkeypatch):
    import io as _io
    import threading
    from PIL import Image
    from app.engines.paddle_ocr import PaddleOcrEngine
    page = Image.new("RGB", (2000, 1400), "white")
    raw = _io.BytesIO()
    page.save(raw, "JPEG")
    sizes = []

    class Det:
        def predict(self, array):
            sizes.append(array.shape[:2])
            s = array.shape[1] / 2000
            def poly(x0, y0, x1, y1):
                return [[x0 * s, y0 * s], [x1 * s, y0 * s], [x1 * s, y1 * s], [x0 * s, y1 * s]]
            # a name line, then each MRZ row cut in two pieces by the text finder
            return [{"dt_polys": [poly(300, 400, 900, 440), poly(100, 1150, 1000, 1190), poly(1010, 1152, 1900, 1192),
                                  poly(100, 1230, 1000, 1270), poly(1010, 1231, 1900, 1271)]}]

    class Rec:
        def predict(self, crops):
            return [{"rec_text": TD3[i - (len(crops) - 2)] if i >= len(crops) - 2 else "SAMPLE", "rec_score": 0.97}
                    for i in range(len(crops))]

    class Shared:
        detector, recognisers = Det(), {"en": Rec()}
    eng = PaddleOcrEngine.__new__(PaddleOcrEngine)
    eng._infer = threading.Lock()
    monkeypatch.setattr(eng, "_shared_reader", lambda: (Shared(), {}), raising=False)
    lines, conf = eng._mrz_rows_by_detector([raw.getvalue()])
    assert lines == TD3 and conf and max(sizes[0]) <= 1024          # found on the small copy, read at full size


def _poly(x0, y0, length, height, deg):
    """A text box of the given size whose top edge starts at (x0, y0) and runs at deg degrees (y down)."""
    import math

    import numpy as np
    a = math.radians(deg)
    along, across = np.array([math.cos(a), math.sin(a)]), np.array([-math.sin(a), math.cos(a)])
    tl = np.array([x0, y0], dtype=float)
    return np.array([tl, tl + along * length, tl + along * length + across * height, tl + across * height], dtype=np.float32)


def test_text_rows_join_the_pieces_of_a_slanted_line():
    from app.engines.paddle_ocr import _text_rows
    # one 44-character line cut in two by the text finder, on a page photographed 4 degrees off: the halves' centres
    # sit about 30 px apart vertically, more than the old straight-page join allowed
    first = _poly(100, 600, 340, 34, 4.0)
    second = _poly(100 + 420 * 0.9976, 600 + 420 * 0.0698, 330, 34, 4.0)
    below = _poly(100 - 50 * 0.0698, 600 + 50 * 0.9976, 820, 34, 4.0)
    tilt, rows, sideways = _text_rows([first, second, below])
    assert abs(tilt - 4.0) < 0.2 and not sideways
    assert len(rows) == 2
    assert max(r["u1"] - r["u0"] for r in rows) > 740


def test_text_rows_see_a_page_lying_on_its_side():
    from app.engines.paddle_ocr import _text_rows
    tall = [_poly(100 + 60 * i, 100, 30, 300, 0.0) for i in range(4)]
    _, rows, sideways = _text_rows(tall)
    assert sideways and rows == []


def test_straight_rows_cut_a_level_row_at_reading_height():
    import numpy as np

    from app.engines.paddle_ocr import _straight_rows
    page = np.full((400, 900, 3), 255, dtype=np.uint8)
    page[200:230, 100:800] = 0
    crops = _straight_rows(page, [{"v": 215.0, "h": 30.0, "u0": 100.0, "u1": 800.0}], 0.0)
    assert crops[0].shape[0] == 48
    assert crops[0].shape[1] > 700 * 48 / 45 * 1.5          # stretched sideways
    assert crops[0][24].mean() < 128                        # the row's ink is in the middle of the cut


def test_mrz_candidates_take_the_top_rows_too():
    from app.engines.paddle_ocr import _mrz_candidates
    rows = [{"v": 100.0 * i, "h": 30.0, "u0": 0.0, "u1": 800.0} for i in range(10)]
    picked = _mrz_candidates(rows)
    assert [r["v"] for r in picked] == [0.0, 100.0, 200.0, 600.0, 700.0, 800.0, 900.0]     # an upside-down MRZ is at the top
    assert _mrz_candidates([{"v": 0.0, "h": 30.0, "u0": 0.0, "u1": 200.0}]) == []           # short print is not an MRZ


def _page_geo(turn=0, flip=False, tilt=0.0):
    return {"key": None, "turn": turn, "flip": flip, "tilt": tilt,
            "rows": [{"v": 600.0, "h": 30.0, "u0": 100.0, "u1": 900.0}, {"v": 645.0, "h": 30.0, "u0": 100.0, "u1": 900.0}]}


def test_data_page_points_go_back_to_the_photo():
    import numpy as np

    from app.engines.paddle_ocr import _data_page
    photo = np.full((800, 1000, 3), 255, dtype=np.uint8)
    for geo in (_page_geo(), _page_geo(flip=True), _page_geo(tilt=3.0)):
        crop, back = _data_page(photo, geo)
        assert crop is not None and crop.shape[1] > 800 * 1.2
        # a point on the page maps into the photo, and the page's corners map to distinct places
        corners = {back(0, 0), back(crop.shape[1] - 1, 0), back(0, crop.shape[0] - 1)}
        assert len(corners) == 3
    crop, back = _data_page(photo, _page_geo())
    x, y = back(crop.shape[1] / 2, crop.shape[0] - 1)
    assert 450 < x < 550 and 650 < y < 760                 # the foot of the page is just below the MRZ


def test_data_page_sideways_photo_maps_through_the_turn():
    import numpy as np

    from app.engines.paddle_ocr import _data_page
    photo = np.full((1000, 800, 3), 255, dtype=np.uint8)      # 800 wide; turned a quarter it is 1000 wide
    crop, back = _data_page(photo, _page_geo(turn=90))
    x, y = back(crop.shape[1] / 2, crop.shape[0] - 1)
    assert 0 <= x < 800 and 0 <= y < 1000


LOOK_ALIKE = [TD3[0], TD3[1][:10] + "UT0" + TD3[1][13:]]        # nationality letter O read as zero; no check digit covers it
ICAO_BROKEN = ["A" + TD3[0][1:], TD3[1]]                       # a 2 x 44 zone whose code is no passport's: breaks Doc 9303


def test_a_look_alike_in_a_letter_field_is_answered_like_the_full_read(monkeypatch):
    paddle, pair = Paddle(LOOK_ALIKE), Pair()
    _setup(monkeypatch, paddle, pair)
    out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == LOOK_ALIKE and out.fields.get("stripFirst") and not out.fields.get("stripHeldForReview")
    assert paddle.pages == 0 and pair.calls == 0


def test_an_icao_miss_is_answered_for_review_when_the_page_read_would_be_late(monkeypatch):
    from app.mrz import check_score
    assert check_score(ICAO_BROKEN)[1]
    paddle, pair = Paddle(ICAO_BROKEN), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(4.4):
        out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == ICAO_BROKEN and out.fields.get("stripHeldForReview")
    assert paddle.pages == 0 and pair.calls == 0


def test_an_icao_miss_reads_the_page_when_there_is_time(monkeypatch):
    paddle, pair = Paddle(ICAO_BROKEN), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(30):
        out = AutoEngine().extract([b""], None)
    assert not (out.fields or {}).get("stripHeldForReview")
    assert paddle.pages == 1 or pair.calls >= 1


def test_an_icao_miss_answered_from_the_strip_goes_to_a_person():
    from app.pipeline import analyse_mrz
    out = analyse_mrz(ICAO_BROKEN)
    assert out["needsReview"] and any(f["code"] == "icao9303_nonconformant" for f in out["flags"])


def test_a_failing_check_digit_is_answered_for_a_person_when_the_page_read_would_be_late(monkeypatch):
    bad = [TD3[0], TD3[1][:9] + "9" + TD3[1][10:]]
    paddle, pair = Paddle(bad), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(4.4):
        out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == bad and out.fields.get("stripHeldForReview") and out.mrz_searched
    assert paddle.pages == 0 and pair.calls == 0


def test_a_passport_with_no_mrz_in_the_strip_is_answered_as_not_found_when_the_page_read_would_be_late(monkeypatch):
    paddle, pair = Paddle(None), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(4.4):
        out = AutoEngine().extract([b""], "passport")
    assert not out.mrz_lines and out.mrz_searched
    assert paddle.pages == 0 and pair.calls == 0


def test_a_card_front_on_the_documents_endpoint_has_its_page_read_once(monkeypatch):
    paddle, pair = Paddle(None), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(4.4):
        out = AutoEngine().extract([b""], None)
    assert paddle.pages == 1 and pair.calls == 0 and out.mrz_searched and "textLines" in out.fields


def test_with_a_longer_deadline_the_page_is_read_after_a_miss(monkeypatch):
    paddle, pair = Paddle(None), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(30):
        AutoEngine().extract([b""], None)
    assert paddle.pages == 1 or pair.calls >= 1


def test_the_enlarged_arabic_reading_stops_before_the_answer_is_due(monkeypatch):
    import app.pipeline as pipeline

    class Slow:
        last_probs = None
        calls = 0

        def read_region(self, image, box, enlarge, lang="en"):
            Slow.calls += 1
            time.sleep(0.4)
            return [("سامي", 0.5)]

    monkeypatch.setattr(pipeline, "get_engine_by_name", lambda name: Slow())
    monkeypatch.setenv("ARABIC_SECOND_READER", "0")
    regions = {f"f{i}Arabic": (0, [0, 0, 10, 10]) for i in range(6)}
    with config.answer_by(1.6):
        started = time.monotonic()
        pipeline._read_arabic_again([b""], {"fields": {}}, {}, regions, {})
        spent = time.monotonic() - started
    assert spent < 1.6 and Slow.calls < 6


def test_an_arab_page_is_not_read_when_it_would_end_after_the_deadline(monkeypatch):
    paddle, pair = Paddle(JOR), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(1.0):
        out = AutoEngine().extract([b""], None)
    assert out.mrz_lines == JOR and paddle.page_langs is None and "textLines" not in out.fields


def test_a_broken_image_does_not_switch_off_the_shared_reader():
    import pytest

    from app.engines.paddle_ocr import PaddleOcrEngine
    eng = PaddleOcrEngine.__new__(PaddleOcrEngine)
    eng._shared_off = False

    class Shared:
        def read_upright(self, *a):
            raise AssertionError("not reached: the page could not be decoded")

    eng._shared_reader = lambda: (Shared(), {})
    import numpy as np
    from PIL import Image, ImageOps
    with pytest.raises(Exception):
        eng._extract([b"\xff\xd8\xff\xe0 broken"], np, Image, ImageOps)
    assert eng._shared_off is False


class _PagePaddle(Paddle):
    """mrz_strip finds nothing; the quick page reading returns the given lines and no MRZ."""

    def __init__(self, page_texts):
        super().__init__(None)
        self.page_texts = page_texts

    def extract(self, images, hint, deep=True):
        self.pages += 1
        return EngineOutput(engine="paddle-ocr", mrz_lines=None,
                            fields={"textLines": [{"text": t, "box": [[0, 0], [9, 0], [9, 9], [0, 9]], "image": 0}
                                                  for t in self.page_texts]})


def test_a_card_front_keeps_its_quick_reading_even_with_time_left(monkeypatch):
    paddle, pair = _PagePaddle(["RESIDENT IDENTITY CARD", "بطاقة هوية مقيم"]), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(19.4):
        out = AutoEngine().extract([b""], None)
    assert paddle.pages == 1 and pair.calls == 0 and out.mrz_searched


def test_a_page_with_no_mrz_and_no_card_words_gets_the_full_search_when_there_is_time(monkeypatch):
    paddle, pair = _PagePaddle(["SURNAME", "GIVEN NAMES", "DATE OF BIRTH"]), Pair()
    _setup(monkeypatch, paddle, pair)
    with config.answer_by(19.4):
        AutoEngine().extract([b""], None)
    assert pair.calls >= 1 or paddle.pages >= 2            # the whole-page MRZ searches ran after the quick reading
