"""Data-page layouts measured from the MRZ (app/page_frame.py) and the enlarged Arabic reading of a state's spots.
All values are fictional."""
import json

import numpy as np
from datetime import date

from app import page_frame, passport_viz, pipeline

L1 = "P<EGYNOUR<<SAMI<TAMER<KAMAL<<<<<<<<<<<<<<<<<"
L2 = "A1234567<6EGY9202087M3207133<<<<<<<<<<<<<<04"
DOC = {"kind": "passport", "format": "TD3", "issuingState": "EGY", "nationality": "EGY", "surname": "NOUR",
       "givenNames": "SAMI TAMER KAMAL", "birthDate": "1992-02-08", "expiryDate": "2032-07-13"}


def _line(text, x, y, w=220, h=22):
    return {"text": text, "box": [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], "score": 0.9, "image": 0}


def test_the_frame_measures_the_page_in_millimetres_from_the_mrz():
    # MRZ line 1 drawn 1118 px long: 10 px per mm
    f = page_frame.find_frame([_line(L1, 100, 900, 1118, 40), _line(L2, 100, 950, 1118, 40)], [L1, L2])
    assert f is not None and abs(f.scale - 10.0) < 0.01
    assert f.to_mm(100, 900) == (0.0, 0.0)
    x, y = f.to_mm(600, 400)
    assert abs(x - 50) < 0.05 and abs(y + 50) < 0.05           # 50 mm right, 50 mm above the MRZ
    assert [round(v) for v in f.region_px([50, -50, 60, -45])] == [600, 400, 700, 450]


def test_no_frame_without_the_mrz_line_or_on_a_turned_page():
    assert page_frame.find_frame([_line("SOMETHING ELSE", 0, 0, 900)], [L1, L2]) is None
    turned = {"text": L1, "box": [[100, 100], [600, 1000], [560, 1020], [60, 120]], "image": 0}
    assert page_frame.find_frame([turned], [L1, L2]) is None


def _layout(tmp_path, monkeypatch, fields):
    path = tmp_path / "layouts.json"
    path.write_text(json.dumps({"_about": "test", "EGY": {"documents": 20, "fields": fields}}), encoding="utf-8")
    monkeypatch.setenv("PASSPORT_LAYOUTS_FILE", str(path))


def test_a_value_is_taken_from_where_the_state_prints_it(tmp_path, monkeypatch):
    # 10 px per mm; the state prints the profession 30 to 36 mm above the MRZ, 40 to 100 mm along it
    _layout(tmp_path, monkeypatch, {"professionArabic": {"region": [40, -36, 100, -30]}})
    lines = [_line(L1, 100, 900, 1118, 40), _line(L2, 100, 950, 1118, 40),
             _line("الوظيفة/المهنة:", 900, 560, 200),
             _line("ش التجربة الهرم", 600, 600, 300),                 # the address, right under the label
             _line("مهندس", 700, 580, 200)]                            # middle 31 mm above the MRZ: in the spot
    out = passport_viz.read(lines, DOC, today=date(2026, 12, 7), mrz_lines=[L1, L2])
    assert out["fields"]["professionArabic"] == "مهندس" and out["layout"] == "EGY"
    assert "professionArabic" in out["_regions"]


def test_a_missing_value_is_read_from_its_spot_enlarged(tmp_path, monkeypatch):
    _layout(tmp_path, monkeypatch, {"placeOfBirthArabic": {"region": [40, -36, 100, -30]}})

    class Reader:
        asked = []

        def read_region(self, image, box, enlarge=3.0, lang="en"):
            self.asked.append((lang, enlarge))
            return [("الحيزة", 0.8)]
    monkeypatch.setattr(pipeline, "get_engine_by_name", lambda name: Reader())
    monkeypatch.setenv("ARABIC_SECOND_READER", "0")
    printed = {"fields": {}, "flags": [], "status": "none_found"}
    pipeline._read_arabic_again([b"page"], printed, {}, {"placeOfBirthArabic": (0, [500, 540, 1100, 600])}, DOC)
    assert Reader.asked == [("ar", 2.5)]
    assert printed["fields"]["placeOfBirthArabic"] == "الجيزة"                   # read enlarged, then put right
    assert printed["corrected"]["placeOfBirthArabic"] == "enlarged+dictionary" and printed["status"] == "read"


def test_layouts_off_or_unknown_state_change_nothing(tmp_path, monkeypatch):
    _layout(tmp_path, monkeypatch, {"professionArabic": {"region": [40, -36, 100, -30]}})
    assert page_frame.layout_for("JOR") == {}
    monkeypatch.setenv("PASSPORT_LAYOUTS", "0")
    assert page_frame.layout_for("EGY") == {}


def _tool(name):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent.parent / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_place_is_learned_only_when_passports_agree(monkeypatch):
    for k in ("PASSPORT_LAYOUTS", "ARABIC_SECOND_READER", "ARABIC_ENLARGED_READING"):
        monkeypatch.setenv(k, "1")                    # the tool turns these off for itself
    learn = _tool("learn_layouts")
    same = [(40 + i, -36 + i * 0.2, 90 + i, -31 + i * 0.2) for i in range(6)]
    r = learn.region(same, 4)
    assert r["documents"] == 6 and r["region"][1] < -35 and r["region"][3] > -31
    scattered = [(40, -60, 90, -55), (40, -20, 90, -15), (40, -40, 90, -35), (40, -5, 90, 0)]
    assert learn.region(scattered, 4) is None
    assert learn.trusted("nameArabic", "سامي تامر كمال نور", DOC)
    assert not learn.trusted("nameArabic", "جمهورية مصر العربية", DOC)
    assert learn.trusted("placeOfBirthArabic", "الجيزة", DOC) and not learn.trusted("placeOfBirthArabic", "العبلاد", DOC)


def test_an_mrz_line_cut_into_pieces_with_misread_fillers_is_still_found():
    # the page reader cut line 1 in two and read the fillers as « and K
    a = _line("P«EGYNOUR«KSAMI«TAMER", 100, 900, 450, 40)
    b = _line("KAMAL«K««KK«««KK««", 560, 902, 658, 40)
    f = page_frame.find_frame([_line("ARAB REPUBLIC OF EGYPT", 100, 300, 600), a, b], [L1, L2])
    assert f is not None and abs(f.scale - 10.0) < 0.05          # 100 to 1218 px is the whole 44-place line
    assert page_frame.why_no_frame([_line("NOTHING", 0, 0, 900)], [L1, L2]) == "MRZ line not among page lines"


def test_the_printed_name_is_not_taken_for_the_mrz_line():
    # the holder's name printed on the page holds letters of the MRZ's first line; the MRZ row covers far more of it
    lines = [_line("NOUR SAMI TAMER KAMAL", 300, 500, 150, 20), _line(L1, 100, 900, 1118, 40), _line(L2, 100, 950, 1118, 40)]
    f = page_frame.find_frame(lines, [L1, L2])
    assert f is not None and abs(f.scale - 10.0) < 0.05 and f.to_mm(100, 900) == (0.0, 0.0)
    assert page_frame.find_frame([_line("NOUR SAMI TAMER KAMAL", 300, 500, 150, 20)], [L1, L2]) is None


def test_the_reading_direction_is_seen_from_the_probabilities():
    from app.engines.paddle_ocr import _flipped
    chars = ["<blank>", "ا", "ب", "ت"]
    m = np.zeros((3, 4))
    m[0, 1] = m[1, 2] = m[2, 3] = 1.0                     # left to right: ا ب ت
    assert _flipped(m, chars, "تبا") and not _flipped(m, chars, "ابت")
