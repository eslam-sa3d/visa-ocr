"""Where things are on a passport data page, in millimetres, measured from its MRZ.

Every passport prints its MRZ the same way (ICAO Doc 9303: 44 characters at 10 characters to the inch, so the first line is
about 111.8 mm long). Once the MRZ is found in a photo, it gives the page's scale, slant and position, and any point of the
page can be named in millimetres from the start of the MRZ's first line: x to the right along the line, y downwards (the
personal details are above the MRZ, so their y is negative).

A state's data page is printed from one design, so each field sits in the same place on every passport of that state.
config/passport_layouts.json holds those places per state (learned from read documents by tools/learn_layouts.py; it
holds positions only, no personal data). With it, a value is taken from where the state prints it, not from whatever line
sits near a label, and that spot can be read again enlarged."""
from __future__ import annotations

import json
import math
import re
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from . import config

MRZ_LINE_MM = 44 * 25.4 / 10          # 44 characters, 2.54 mm each


def _corners(box) -> list[tuple[float, float]]:
    if box and isinstance(box[0], (list, tuple)):
        return [(float(p[0]), float(p[1])) for p in box]
    x0, y0, x1, y1 = (float(v) for v in box)
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


class Frame:
    """Page pixels <-> millimetres from the MRZ's first line."""

    def __init__(self, origin: tuple[float, float], ux: tuple[float, float], px_per_mm: float, image: int) -> None:
        self.ox, self.oy = origin
        self.ux, self.uy = ux                  # unit vector along the MRZ line
        self.vx, self.vy = -ux[1], ux[0]       # unit vector down the page
        self.scale = px_per_mm
        self.image = image

    def to_mm(self, x: float, y: float) -> tuple[float, float]:
        dx, dy = x - self.ox, y - self.oy
        return ((dx * self.ux + dy * self.uy) / self.scale, (dx * self.vx + dy * self.vy) / self.scale)

    def to_px(self, x: float, y: float) -> tuple[float, float]:
        return (self.ox + (x * self.ux + y * self.vx) * self.scale, self.oy + (x * self.uy + y * self.vy) * self.scale)

    def box_mm(self, box) -> tuple[float, float, float, float]:
        pts = [self.to_mm(x, y) for x, y in _corners(box)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def region_px(self, region) -> list[float]:
        """A region in millimetres as a pixel rectangle [x0, y0, x1, y1] that holds it."""
        x0, y0, x1, y1 = region
        pts = [self.to_px(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return [min(xs), min(ys), max(xs), max(ys)]


def _mrz_like(text: str) -> str:
    return re.sub(r"\s+", "", str(text).upper())


def _letters(text: str) -> str:
    """Letters and digits only: a page reader often reads the MRZ's < as « K or nothing, and the letters still match."""
    return re.sub(r"[^A-Z0-9]", "", str(text).upper())


def _row_pieces(text_lines: list[dict], seed: dict) -> list[dict]:
    """The lines on the same row as a seed line (their middles within half its height), left to right: a page reader may
    cut the MRZ line into two or three pieces."""
    pts = _corners(seed["box"])
    ys = [p[1] for p in pts]
    mid, half = (min(ys) + max(ys)) / 2, max(4.0, (max(ys) - min(ys)) / 2)
    row = []
    for line in text_lines:
        if not isinstance(line, dict) or line.get("box") is None or int(line.get("image") or 0) != int(seed.get("image") or 0):
            continue
        ly = [p[1] for p in _corners(line["box"])]
        if abs((min(ly) + max(ly)) / 2 - mid) <= half:
            row.append(line)
    return sorted(row, key=lambda l: min(p[0] for p in _corners(l["box"])))


def why_no_frame(text_lines: list[dict] | None, mrz_lines: list[str] | None) -> str:
    """Why find_frame found none (for tools/learn_layouts.py), or "" when it finds one."""
    return _frame(text_lines, mrz_lines)[1]


def find_frame(text_lines: list[dict] | None, mrz_lines: list[str] | None) -> Frame | None:
    """The frame of the page whose MRZ was read, from the box of the MRZ's first line as read on the page (joined when the
    reader cut it into pieces). None when that line is not among the lines read, or is too short or slanted to measure."""
    return _frame(text_lines, mrz_lines)[0]


def _frame(text_lines, mrz_lines) -> tuple[Frame | None, str]:
    if not mrz_lines or len(mrz_lines) < 2:
        return None, "no MRZ lines"
    if not text_lines:
        return None, "no page lines"
    first = _letters(mrz_lines[0])
    if len(first) < 10:
        return None, "MRZ line too short"
    # A line printed on the page can hold some of the same letters (the holder's name is in the MRZ's first line too): the
    # MRZ row is the one whose pieces, joined, cover most of the first line, in order.
    best_row, coverage = None, 0.0
    for line in text_lines:
        if not isinstance(line, dict) or line.get("box") is None or len(_letters(line.get("text", ""))) < 6:
            continue
        row = _row_pieces(text_lines, line)
        joined = "".join(_letters(l.get("text", "")) for l in row)
        m = SequenceMatcher(None, joined, first, autojunk=False)
        c = sum(b.size for b in m.get_matching_blocks()) / len(first)
        if c > coverage:
            best_row, coverage = row, c
    if best_row is None or coverage < 0.6:
        return None, "MRZ line not among page lines"
    row = best_row
    best = row[0]
    corners = [p for l in row for p in _corners(l["box"])]
    left = min(row, key=lambda l: min(p[0] for p in _corners(l["box"])))
    right = max(row, key=lambda l: max(p[0] for p in _corners(l["box"])))
    (x0, y0) = _corners(left["box"])[0]
    (x1, y1) = _corners(right["box"])[1]
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 200:
        return None, "MRZ line too small"
    ux = ((x1 - x0) / length, (y1 - y0) / length)
    if abs(ux[1]) > 0.35:
        return None, "page turned"
    # The text finder boxes every printed character of the row, the < included, however they were recognised: the row
    # spans the MRZ's 44 places.
    if not corners:
        return None, "MRZ line not among page lines"
    return Frame((x0, y0), ux, length / MRZ_LINE_MM, int(best.get("image") or 0)), ""


@lru_cache(maxsize=4)
def _load(path: str, stamp: float) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, dict)}


def layouts() -> dict:
    path = Path(config.passport_layouts_file() or Path(__file__).parent.parent / "config" / "passport_layouts.json")
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return {}
    return _load(str(path), stamp)


def layout_for(state: str) -> dict:
    """{field: [x0, y0, x1, y1] in mm} for a state's data page, {} when none is known."""
    if not config.passport_layouts():
        return {}
    entry = layouts().get(str(state or "").upper()) or {}
    return {f: r["region"] for f, r in (entry.get("fields") or {}).items() if isinstance(r, dict) and len(r.get("region", [])) == 4}


def inside(frame: Frame, line: dict, region) -> bool:
    """True when the middle of a line lies inside a region, on the frame's page."""
    if int(line.get("image") or 0) != frame.image or line.get("box") is None:
        return False
    x0, y0, x1, y1 = frame.box_mm(line["box"])
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]
