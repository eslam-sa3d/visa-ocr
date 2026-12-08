#!/usr/bin/env python3
"""Set the limits of the personal-photo checks from real photos, and decide which checks may refuse a photo
(compliance review 3.4 to 3.9).

The folder holds one sub-folder of good photos and one sub-folder per fault, named by the check's code:

    photos/good/            photos that meet the rules (as many as possible: 200 or more)
    photos/eyes_closed/     photos with that fault (30 or more each)
    photos/glasses/  photos/dark_glasses/  photos/head_turned/  photos/head_up_down/  photos/head_tilted/
    photos/not_neutral/  photos/face_covered/  photos/head_covered/  photos/uneven_light/  photos/glare/
    photos/blurred/  photos/background_not_light/

    python tools/calibrate_photos.py photos [--margin 0.05] [--min-catch 0.8] [--json calibration.json]

For each check, the limit is set just past the worst good photo, so that NO good photo is flagged, and the report says how
many photos of that fault the limit then catches. A check that catches at least --min-catch of its fault photos, with at
least --min-good good photos and --min-bad fault photos behind it, is proposed for PHOTO_REFUSE. The output is the settings
to paste into the service's settings file.

Run it where the photos are (the development Mac), with the face models installed (python tools/fetch_models.py --face).
It prints counts and limits only: no file names, no images, no values from a photo. The photos need the applicants' consent.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp")

# code: [(measure in the answer, setting, "high" when a higher value is the fault, "abs" to take the size), ...]
CHECKS = {
    "uneven_light": [("lightBalance", "PHOTO_LIGHT_BALANCE", "low")],
    "glare": [("glareShare", "PHOTO_GLARE", "high")],
    "head_turned": [("turnRatio", "PHOTO_TURN", "abs"), ("headOffset", "PHOTO_HEAD_OFFSET", "abs")],
    "head_up_down": [("noseRatio", "PHOTO_NOSE_LOW", "low"), ("noseRatio", "PHOTO_NOSE_HIGH", "high")],
    "head_tilted": [("tiltDegrees", "PHOTO_TILT", "abs")],
    "eyes_closed": [("eyeOpenness", "PHOTO_EYE_OPEN", "low")],
    "dark_glasses": [("lensDarkness", "PHOTO_DARK_LENS", "low")],
    "glasses": [("bridgeEdges", "PHOTO_FRAME_EDGES", "high")],
    "not_neutral": [("mouthWidth", "PHOTO_SMILE", "high"), ("mouthDark", "PHOTO_MOUTH_OPEN", "high"),
                    ("teethShowing", "PHOTO_TEETH", "high")],
    "face_covered": [("coverColour", "PHOTO_COVER_COLOUR", "high")],
    "head_covered": [("foreheadSkin", "PHOTO_FOREHEAD_SKIN", "low")],
    "blurred": [("faceDetail", "PHOTO_DETAIL_SHARPNESS", "low")],
    "background_not_light": [("backgroundBrightness", "PHOTO_BACKGROUND_LIGHT", "low")],
}


def _value(measures: dict, name: str, how: str):
    v = measures.get(name)
    if not isinstance(v, (int, float)):
        return None
    return abs(v) if how == "abs" else float(v)


def _flags(v: float, limit: float, how: str) -> bool:
    return v < limit if how == "low" else v > limit


def calibrate(measured: dict[str, list[dict]], margin: float = 0.05, min_catch: float = 0.8, min_good: int = 30,
              min_bad: int = 10) -> dict:
    """measured: folder name -> the "measures" of each photo in it. Returns the limits, catch rates and the refuse list."""
    good = measured.get("good", [])
    out: dict = {"photos": {k: len(v) for k, v in measured.items()}, "checks": {}, "settings": {}, "refuse": []}
    for code, rules in CHECKS.items():
        bad = measured.get(code, [])
        entry: dict = {"faultPhotos": len(bad), "limits": {}}
        caught_by_any = [False] * len(bad)
        for name, setting, how in rules:
            gv = [v for v in (_value(m, name, how) for m in good) if v is not None]
            if not gv:
                entry["limits"][setting] = None
                continue
            if how == "low":
                limit = min(gv) * (1 - margin)
            else:
                limit = max(gv) * (1 + margin) if max(gv) > 0 else margin
            limit = round(limit, 3)
            bv = [(_value(m, name, how)) for m in bad]
            for i, v in enumerate(bv):
                if v is not None and _flags(v, limit, how):
                    caught_by_any[i] = True
            entry["limits"][setting] = limit
            out["settings"][setting] = limit
        entry["caught"] = sum(caught_by_any)
        entry["catchRate"] = round(entry["caught"] / len(bad), 3) if bad else None
        entry["goodWithMeasure"] = sum(1 for m in good if any(_value(m, n, h) is not None for n, _, h in rules))
        ready = (len(good) >= min_good and len(bad) >= min_bad and entry["catchRate"] is not None
                 and entry["catchRate"] >= min_catch)
        entry["refuse"] = ready
        if ready:
            out["refuse"].append(code)
        out["checks"][code] = entry
    return out


def measure_folder(folder: Path) -> dict[str, list[dict]]:
    from app import face_models, photo
    if not face_models.available():
        sys.exit("the face-landmark model is not installed: python tools/fetch_models.py --face")
    measured: dict[str, list[dict]] = {}
    for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
        if sub.name != "good" and sub.name not in CHECKS:
            print(f"skipping folder {sub.name}: not 'good' and not a check code", file=sys.stderr)
            continue
        rows = []
        for f in sorted(sub.rglob("*")):
            if f.suffix.lower() in IMAGE_TYPES:
                v = photo.check(f.read_bytes())
                rows.append({**v.get("measures", {}), "_refusedFor": v.get("issues", [])})
        measured[sub.name] = rows
    return measured


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Set the photo-check limits from real photos", allow_abbrev=False)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--margin", type=float, default=0.05, help="room left beyond the worst good photo (default 5%%)")
    ap.add_argument("--min-catch", type=float, default=0.8, help="share of fault photos a check must catch to refuse")
    ap.add_argument("--min-good", type=int, default=30)
    ap.add_argument("--min-bad", type=int, default=10)
    ap.add_argument("--json", help="also write the result to this file")
    ap.add_argument("--accept-refused-good", action="store_true",
                    help="calibrate even when photos in good/ fail the current standard (they would loosen it)")
    a = ap.parse_args(argv)
    measured = measure_folder(a.folder)
    refused = [m["_refusedFor"] for m in measured.get("good", []) if m.get("_refusedFor")]
    if refused and not a.accept_refused_good:
        counts: dict[str, int] = {}
        for codes in refused:
            for c in codes:
                counts[c] = counts.get(c, 0) + 1
        print(f"{len(refused)} of {len(measured['good'])} photos in good/ fail the current passport standard: "
              + ", ".join(f"{c} {n}" for c, n in sorted(counts.items(), key=lambda kv: -kv[1])))
        print("Limits set from them would let those faults through, so nothing was calibrated. Check each photo with "
              "tools/check_photos.py; move a faulty one to the folder named by its fault (for example head_covered/), or "
              "run again with --accept-refused-good if the programme accepts it as good.")
        return 2
    result = calibrate(measured, a.margin, a.min_catch, a.min_good, a.min_bad)
    print("photos per folder: " + ", ".join(f"{k} {v}" for k, v in result["photos"].items()))
    if not result["photos"].get("good"):
        print(f"\nNo photos in {a.folder}/good. Put consented photos that meet the rules there (200 or more) and photos with "
              "each fault in the folder named by its code (30 or more each), then run this again. Nothing was calibrated.")
        return 1
    for code, e in result["checks"].items():
        rate = "no fault photos" if e["catchRate"] is None else f"catches {e['caught']} of {e['faultPhotos']} ({e['catchRate']:.0%})"
        print(f"{code:14s} {rate:32s} {'REFUSE' if e['refuse'] else 'doubt only'}")
    print("\n# settings for the service (no good photo in this set is flagged at these limits)")
    for k, v in result["settings"].items():
        print(f"{k}={v}")
    print(f"PHOTO_REFUSE={','.join(result['refuse'])}")
    if a.json:
        Path(a.json).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main())
