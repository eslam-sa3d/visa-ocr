"""F-06: the frozen golden set, its scoring (CER, per-field accuracy, false accepts) and the gate's rule."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import accuracy_real  # noqa: E402
import golden_gate  # noqa: E402
import make_golden  # noqa: E402
from app.mrz import parse_mrz  # noqa: E402

GOLDEN = ROOT / "golden"


def test_edit_distance_and_character_errors():
    assert accuracy_real.edit_distance("", "") == 0
    assert accuracy_real.edit_distance("A1234567", "A1234567") == 0
    assert accuracy_real.edit_distance("A1Z34567", "A1234567") == 1          # one character changed
    assert accuracy_real.edit_distance("A123456", "A1234567") == 1           # one dropped
    assert accuracy_real.char_errors(" smith ", "SMITH") == (0, 5)           # case and outer spaces do not count
    assert accuracy_real.char_errors(None, "SMITH") == (5, 5)                # nothing read: every character is an error


def test_the_frozen_set_is_in_the_repository_and_every_label_has_its_image():
    labels = json.loads((GOLDEN / "labels.json").read_text(encoding="utf-8"))
    assert len(labels) == 90
    for name, label in labels.items():
        assert (GOLDEN / name).is_file(), name
        assert set(make_golden.FIELDS) <= set(label) and label["hint"] and label["type"]
    assert {v["hint"] for v in labels.values()} == {"passport_mrz", "visa_sticker", "western_residence_card"}
    baseline = json.loads((GOLDEN / "baseline.json").read_text(encoding="utf-8"))
    assert baseline["documents"] == len(labels)


def test_a_generated_case_reads_back_to_its_label_without_ocr():
    import random
    for fmt in make_golden.FORMATS:
        lines, label = make_golden.case(random.Random(7), fmt)
        got = parse_mrz(lines).to_dict()
        assert all(str(got[f]) == str(label[f]) for f in make_golden.FIELDS), fmt


def _report(correct=88, unread=0, cer=0.01, number=0.98, wrong=()):
    return {"documents": 90, "documentsCorrect": correct, "unread": ["x"] * unread, "cer": cer,
            "wronglyAccepted": [{"file": "f", "field": f} for f in wrong],
            "fields": {"documentNumber": {"accuracy": number}, "surname": {"accuracy": 0.99}}}


BASE = golden_gate.baseline_of({**_report(), "fields": {"documentNumber": {"accuracy": 0.98}, "surname": {"accuracy": 0.99}}})


def test_the_gate_passes_the_baseline_itself_and_small_noise():
    assert golden_gate.compare(_report(), BASE) == []
    assert golden_gate.compare(_report(correct=86, unread=2, cer=0.014, number=0.955), BASE) == []


def test_the_gate_fails_a_drop_in_documents_fields_or_cer():
    assert any("fully correct" in p for p in golden_gate.compare(_report(correct=85), BASE))
    assert any("not read" in p for p in golden_gate.compare(_report(unread=3), BASE))
    assert any("character error rate" in p for p in golden_gate.compare(_report(cer=0.016), BASE))
    assert any("documentNumber" in p for p in golden_gate.compare(_report(number=0.94), BASE))


def test_any_false_accept_fails_whatever_the_baseline():
    problems = golden_gate.compare(_report(wrong=("documentNumber",)), BASE)
    assert problems == ["1 wrong field(s) accepted without review (documentNumber)"]


def test_every_visa_and_card_in_the_set_belongs_to_its_endpoint():
    """The visa and residence-card endpoints refuse documents from other states; the set must not test that by accident."""
    import random
    from app.pipeline import family_accepts
    rng = random.Random(11)
    for fmt in ("MRVA", "MRVB", "TD1", "TD2"):
        for _ in range(20):
            lines, _label = make_golden.case(rng, fmt)
            assert family_accepts(make_golden.HINT[fmt], parse_mrz(lines).to_dict()), fmt
