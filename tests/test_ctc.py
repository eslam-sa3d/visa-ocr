"""app/ctc.py: the likelihood of a word under a recogniser's own per-slice probabilities."""
import math

import numpy as np

from app import ctc

CHARS = ["<blank>", "ا", "ل", "ج", "ح", "ي", "ز", "ة"]
IDX = {c: i for i, c in enumerate(CHARS) if i}


def _probs(slices):
    """slices: list of {char: prob}; the rest goes to the blank."""
    m = np.full((len(slices), len(CHARS)), 1e-6)
    for t, d in enumerate(slices):
        for ch, p in d.items():
            m[t, CHARS.index(ch)] = p
        m[t, 0] = max(1e-6, 1 - sum(d.values()))
    return m / m.sum(axis=1, keepdims=True)


def test_likelihood_matches_a_hand_count():
    # two slices, both certain "ا": only "ا" (one or two slices) is possible
    p = _probs([{"ا": 1.0}, {"ا": 1.0}])
    assert abs(ctc.log_likelihood(p, "ا", IDX)) < 1e-4
    assert ctc.log_likelihood(p, "ل", IDX) < -10
    assert ctc.log_likelihood(p, "اال", IDX) == -math.inf or ctc.log_likelihood(p, "اال", IDX) < -10


def test_a_known_word_wins_when_the_reader_hesitated():
    # الحيزة read, but the reader gave ج 40% where it chose ح 55%
    slices = [{"ا": .9}, {"ل": .9}, {"ح": .55, "ج": .4}, {"ي": .9}, {"ز": .9}, {"ة": .9}]
    p = _probs(slices)
    assert ctc.greedy(p, CHARS) == "الحيزة"
    got = ctc.best_known(p, CHARS, ["الجيزة", "الحيز"])
    assert got and got[0] == "الجيزة"


def test_no_known_word_when_the_reader_was_sure():
    slices = [{"ا": .95}, {"ل": .95}, {"ح": .97, "ج": .01}, {"ي": .95}, {"ز": .95}, {"ة": .95}]
    assert ctc.best_known(_probs(slices), CHARS, ["الجيزة"]) is None


def test_the_enlarged_reading_is_steered_by_known_places(monkeypatch):
    from app import pipeline
    # the reader's own probabilities, in reading order (no reversal), hesitating between ح and ج
    slices = [{"ا": .9}, {"ل": .9}, {"ح": .55, "ج": .4}, {"ي": .9}, {"ز": .9}, {"ة": .9}]
    probs = [(_probs(slices), CHARS, False)]
    assert pipeline._steer_by_known_words("placeOfBirthArabic", [("الحيزة", 0.6)], probs) == "الجيزة"
    # reversed the way PaddleOCR's Arabic decoder does: the same answer
    rev = [(_probs(slices[::-1]), CHARS, True)]
    assert pipeline._steer_by_known_words("placeOfBirthArabic", [("الحيزة", 0.6)], rev) == "الجيزة"
    assert pipeline._steer_by_known_words("nameArabic", [("الحيزة", 0.6)], probs) is None        # names: not from a list
    assert pipeline._steer_by_known_words("placeOfBirthArabic", [("a", 1), ("b", 1)], probs) is None


def test_capture_finds_the_decoder_and_keeps_its_probabilities():
    from app.engines.paddle_ocr import capture_probs

    class CTCLabelDecode:
        character = CHARS

        def __call__(self, pred, return_word_box=False):
            return "text"

    class Predictor:
        def __init__(self):
            self.post_op = CTCLabelDecode()

    class Wrapper:
        def __init__(self):
            self.paddlex_predictor = Predictor()
    w = Wrapper()
    cap = capture_probs(w)
    assert cap is not None and capture_probs(w) is cap                      # installed once
    assert w.paddlex_predictor.post_op([np.ones((1, 4, len(CHARS)))]) == "text"
    assert cap.last.shape == (1, 4, len(CHARS)) and cap.character == CHARS
    assert capture_probs(object()) is None
