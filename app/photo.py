"""Is this a usable personal photo for a visa application? Checked from the picture alone, in a fraction of a second.

What is checked: the size and shape of the picture, that there is one face, that the face is large enough, centred and
whole, that the face is sharp, neither dark nor washed out, evenly lit and free of glare, and that the background is plain
white. With the face-landmark model (app/face_models.py, YuNet: five points per face) the head's turn, tilt and nod, open
eyes, a neutral mouth, glasses, a covered lower face, a cap or hat over the forehead, and the sharpness of the face itself
(eyes to mouth, so a sharp background or hair cannot hide a blurred face) are measured too.

The default is the passport standard (PHOTO_STANDARD=passport): a portrait photo on a plain white background, the face sharp,
straight and facing the camera, neutral, eyes open, no cap or hat; each of these refuses the photo. A religious head covering
is allowed when the whole face shows. PHOTO_STANDARD=lenient keeps pose, expression and covering as doubts (a retake is
suggested, the photo is not refused). PHOTO_REFUSE lists the codes that refuse a photo when set. Every limit is a
PHOTO_<NAME> setting (config.photo_thresholds).

Nothing is stored, nothing is compared: this says whether the photo meets the rules, not whose face it shows.
The faces are found with OpenCV (no model fetched at run time, nothing leaves the machine).
"""
from __future__ import annotations

import math
import os
import threading

from . import config

MESSAGES = {
    "unreadable": "The photo could not be opened. Take the photo again and upload it as a JPEG or PNG.",
    "too_small": "The photo is too small. Take it again closer to the camera or at a higher quality.",
    "wrong_shape": "The photo has the wrong shape. Use a portrait or square photo, not a wide one, showing head and shoulders.",
    "no_face": "No face could be found in the photo. Take a photo of your face from the front, in good light, looking at "
               "the camera.",
    "several_faces": "More than one face is in the photo. Take the photo again with only you in it.",
    "face_cut_off": "Part of your face is outside the photo. Take the photo again with your whole head and the top of "
                    "your shoulders inside the frame.",
    "face_too_small": "Your face is too small in the photo. Move closer so that your head and shoulders fill the frame.",
    "face_too_close": "Your face is too close to the camera. Move back so that your whole head and the top of your "
                      "shoulders are in the frame.",
    "not_centred": "Your face is not in the middle of the photo. Take the photo again with your face in the centre.",
    "blurred": "The photo is blurred. Hold the camera steady, wait for it to focus on your face, and take the photo again.",
    "too_dark": "Your face is too dark in the photo. Face a window or a light, and take the photo again.",
    "too_bright": "Your face is washed out by light. Move away from direct light or turn off the flash, and take the photo again.",
    "uneven_light": "A shadow falls on part of your face. Face the light so that your whole face is lit evenly, and take the "
                    "photo again.",
    "glare": "Light is shining or reflecting on your face. Move away from direct light or turn off the flash, and take the "
             "photo again.",
    "background_not_light": "The background is not white. Stand in front of a plain white wall and take the photo again.",
    "background_not_plain": "The background is not plain. Stand in front of a plain white wall, with nothing behind you, "
                            "and take the photo again.",
    "head_turned": "Your head is turned to one side. Look straight at the camera with your face to the front.",
    "head_up_down": "Your head is raised or lowered. Hold your head level and look straight at the camera.",
    "eyes_closed": "Your eyes look closed. Open your eyes, look straight at the camera, and take the photo again.",
    "not_neutral": "Keep a neutral expression: mouth closed and no smile. Take the photo again.",
    "head_covered": "A cap, hat or hair covers your forehead. Take off the cap or hat and keep your forehead uncovered; a "
                    "religious head covering or national dress (ghutra, shemagh, kumma, hijab) is allowed when your whole "
                    "face shows.",
    "dark_glasses": "Dark glasses hide your eyes. Take off your glasses and take the photo again.",
    "glasses": "You seem to be wearing glasses. Take off your glasses and take the photo again.",
    "face_covered": "Part of your face is covered. Your whole face must show, from the top of the forehead to the chin; a "
                    "religious head covering is allowed when the whole face shows.",
    "eyes_not_clear": "Your eyes could not be seen clearly. Look straight at the camera with your eyes open, and remove "
                      "dark glasses or anything covering your eyes.",
    "head_tilted": "Your head is tilted. Hold your head straight and level, facing the camera.",
    "not_colour": "The photo is black and white. Use a colour photo.",
    "check_unavailable": "The photo could not be checked on this server.",
}
_ORDER = list(MESSAGES)                     # most serious first
_detectors: dict = {}
_lock = threading.Lock()                    # an OpenCV detector is not safe to use from two threads at once


class Unavailable(RuntimeError):
    """The face detector is not installed on this host."""


def _detector(name: str):
    if name not in _detectors:
        import cv2
        folders = [os.environ.get("HAARCASCADES_DIR", ""), getattr(getattr(cv2, "data", None), "haarcascades", ""),
                   os.path.join(os.environ.get("MODELS_DIR", ""), "haarcascades") if os.environ.get("MODELS_DIR") else ""]
        for folder in folders:
            path = os.path.join(folder, name) if folder else ""
            if path and os.path.exists(path):
                found = cv2.CascadeClassifier(path)
                if not found.empty():
                    _detectors[name] = found
                    break
        else:
            raise Unavailable(name + " was not found (it ships with opencv 4; set HAARCASCADES_DIR to its folder)")
    return _detectors[name]


def find_faces(grey) -> list[tuple[int, int, int, int]]:
    """Faces seen from the front, as (x, y, width, height), largest first. Small look-alikes in the background are dropped."""
    side = min(grey.shape[:2])
    least = max(24, int(side * 0.12))
    with _lock:
        found = _detector("haarcascade_frontalface_default.xml").detectMultiScale(grey, scaleFactor=1.1, minNeighbors=6,
                                                                                  minSize=(least, least))
    faces = sorted((tuple(int(v) for v in f) for f in found), key=lambda f: f[2] * f[3], reverse=True)
    return [f for f in faces if f[2] * f[3] >= 0.35 * faces[0][2] * faces[0][3]] if faces else []


def find_eyes(face_grey) -> list[tuple[int, int, int, int]]:
    least = max(8, int(face_grey.shape[1] * 0.12))
    with _lock:
        found = _detector("haarcascade_eye.xml").detectMultiScale(face_grey, scaleFactor=1.1, minNeighbors=6, minSize=(least, least))
    return [tuple(int(v) for v in e) for e in found]


def check(raw: bytes, lang: str = "en") -> dict:
    """The verdict on one photo: acceptable or not, why, and what to tell the applicant (lang "en" or "ar")."""
    try:
        import cv2
        import numpy as np
        from .quality import open_reduced
        img, (width, height) = open_reduced(raw, "RGB", 900)      # decoded at the working size, not full size
    except Exception:  # noqa: BLE001 - whatever stops the picture from opening, the applicant's answer is the same
        return _verdict(["unreadable"], [], {}, lang)
    t = config.photo_thresholds()
    measures: dict = {"width": width, "height": height}
    issues: list[str] = []
    doubts: list[str] = []
    if min(width, height) < t["min_side"]:
        issues.append("too_small")
    if not t["shape_min"] <= width / height <= t["shape_max"]:
        issues.append("wrong_shape")
    rgb = np.asarray(img, dtype=np.uint8)
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = grey.shape
    spread = rgb.astype(np.int16)
    if float(np.abs(spread[..., 0] - spread[..., 1]).mean() + np.abs(spread[..., 1] - spread[..., 2]).mean()) < 2.0:
        doubts.append("not_colour")

    faces = find_faces(grey)
    if not faces:
        faces = _landmark_faces(rgb)        # a face turned a little, or under a cap, that the frontal finder misses
    measures["faces"] = len(faces)
    if not faces:
        overall = float(grey.mean())
        measures["brightness"] = round(overall, 1)
        # a face lost in the dark or burnt out by light is not found either: say what to change, not just "no face"
        burnt = float((grey >= 250).mean())                   # a light wall is bright; a burnt-out photo is pure white
        issues.append("too_dark" if overall < t["dark"] * 0.8 else "too_bright" if burnt > 0.35 else "no_face")
        return _verdict(issues, doubts, measures, lang)
    if len(faces) > 1:
        issues.append("several_faces")
    x, y, fw, fh = faces[0]
    measures.update(faceHeight=round(fh / h, 2), faceCentre=round((x + fw / 2) / w, 2))
    edge = 0.01 * min(w, h)
    if x <= edge or y <= edge or x + fw >= w - edge or y + fh >= h - edge:
        issues.append("face_cut_off")
    if fh / h < t["face_min"]:
        issues.append("face_too_small")
    elif fh / h > t["face_max"]:
        issues.append("face_too_close")
    if not 0.5 - t["centre"] <= (x + fw / 2) / w <= 0.5 + t["centre"]:
        issues.append("not_centred")

    face = cv2.resize(grey[y:y + fh, x:x + fw], (200, 200), interpolation=cv2.INTER_AREA)
    sharp, light = float(cv2.Laplacian(face, cv2.CV_64F).var()), float(face.mean())
    measures.update(faceSharpness=round(sharp, 1), faceBrightness=round(light, 1))
    if sharp < t["sharpness"]:
        issues.append("blurred")
    if light < t["dark"]:
        issues.append("too_dark")
    elif light > t["bright"]:
        issues.append("too_bright")
    _light_checks(face, t, measures, doubts)

    marks = _landmarks(rgb, faces[0], measures)
    _background(rgb, faces[0], marks, t, measures, issues)
    if marks is not None:
        _landmark_checks(rgb, grey, marks, t, measures, doubts)
        _passport_checks(rgb, grey, marks, t, measures, issues, doubts)
        return _verdict(issues, doubts, measures, lang)
    eyes = [e for e in find_eyes(grey[y:y + int(fh * 0.62), x:x + fw])]
    measures["eyes"] = len(eyes)
    if len(eyes) < 2:
        doubts.append("eyes_not_clear")
    else:
        a, b = sorted(sorted(eyes, key=lambda e: e[2] * e[3], reverse=True)[:2])
        angle = math.degrees(math.atan2((b[1] + b[3] / 2) - (a[1] + a[3] / 2), (b[0] + b[2] / 2) - (a[0] + a[2] / 2)))
        measures["tiltDegrees"] = round(angle, 1)
        if abs(angle) > t["tilt"]:
            doubts.append("head_tilted")
    return _verdict(issues, doubts, measures, lang)


def _landmark_faces(rgb) -> list[tuple[int, int, int, int]]:
    """Faces found by the landmark model, as (x, y, width, height), largest first; [] when it is not installed."""
    from . import face_models
    try:
        found = face_models.detect(rgb[..., ::-1].copy(), min_score=0.6, max_side=640)
    except face_models.Unavailable:
        return []
    boxes = sorted((tuple(int(round(v)) for v in f.box) for f in found), key=lambda b: b[2] * b[3], reverse=True)
    return [b for b in boxes if b[2] * b[3] >= 0.35 * boxes[0][2] * boxes[0][3]] if boxes else []


def _background(rgb, face: tuple, marks, t: dict, measures: dict, issues: list[str]) -> None:
    """The background must be plain white. It is read along the top of the photo and beside the head above the eyes, away
    from the hair and shoulders, so it is measured even when the face fills most of the frame (a close selfie)."""
    import numpy as np
    h, w = rgb.shape[:2]
    x, y, fw, fh = face
    if marks is not None:
        (rx, ry), (lx, ly) = marks.points["right_eye"], marks.points["left_eye"]
        d = max(1.0, math.hypot(lx - rx, ly - ry))
        cx, eye_line, half_head = (rx + lx) / 2, (ry + ly) / 2, 1.6 * d
    else:
        cx, eye_line, half_head = x + fw / 2, y + fh * 0.45, fw * 0.95
    left, right, upper = int(cx - half_head), int(cx + half_head), max(1, int(eye_line))
    parts = []
    top = int(min(h * 0.06, max(0.0, y - fh * 0.45)))
    if top >= 2:
        parts.append(rgb[:top, :])
    if left > 4:
        parts.append(rgb[:upper, :left])
    if right < w - 4:
        parts.append(rgb[:upper, right:])
    if not parts:
        return
    pixels = np.concatenate([p.reshape(-1, 3) for p in parts]).astype(np.float32)
    tone = pixels.mean(axis=1)
    measures.update(backgroundBrightness=round(float(tone.mean()), 1), backgroundSpread=round(float(tone.std()), 1))
    if tone.mean() < t["background_light"]:
        issues.append("background_not_light")
    if tone.std() > t["background_spread"]:
        issues.append("background_not_plain")


def _passport_checks(rgb, grey, f, t: dict, measures: dict, issues: list[str], doubts: list[str]) -> None:
    """Sharpness of the face itself, a cap or hat over the forehead, and a head turned within the face box."""
    import cv2
    import numpy as np
    p = f.points
    (rx, ry), (lx, ly), (nx, _) = p["right_eye"], p["left_eye"], p["nose"]
    my = (p["mouth_right"][1] + p["mouth_left"][1]) / 2
    d = max(1.0, math.hypot(lx - rx, ly - ry))
    ex, ey = (rx + lx) / 2, (ry + ly) / 2
    inner = _patch(grey, ex, (ey - 0.25 * d + my + 0.2 * d) / 2, 0.75 * d, (my + 0.2 * d - (ey - 0.25 * d)) / 2)
    if inner is not None:
        scale = 100.0 / d                                      # the same fine detail whatever the photo's size
        inner = cv2.resize(inner, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        detail = float(cv2.Laplacian(inner, cv2.CV_64F).var())
        measures["faceDetail"] = round(detail, 1)
        if detail < t["detail_sharpness"]:
            issues.append("blurred")
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    cheeks = [c for c in (_patch(ycc, rx, ry + 0.5 * d, 0.15 * d, 0.1 * d), _patch(ycc, lx, ly + 0.5 * d, 0.15 * d, 0.1 * d))
              if c is not None]
    forehead = _patch(ycc, ex, ey - 0.65 * d, 0.35 * d, 0.12 * d)
    if cheeks and forehead is not None and ey - 0.77 * d >= 0:
        skin = np.concatenate([c.reshape(-1, 3) for c in cheeks]).astype(np.float32).mean(axis=0)
        fpx = forehead.reshape(-1, 3).astype(np.float32)
        share = float((np.hypot(fpx[:, 1] - skin[1], fpx[:, 2] - skin[2]) < 12).mean())
        # A shemagh, ghutra or hijab can sit on the top of the forehead and leave it bare from just above the eyebrows; a
        # cap's brim comes down over that too. The forehead counts as uncovered when either band is skin.
        low = _patch(ycc, ex, ey - 0.45 * d, 0.35 * d, 0.12 * d)
        if low is not None:
            lpx = low.reshape(-1, 3).astype(np.float32)
            low_share = float((np.hypot(lpx[:, 1] - skin[1], lpx[:, 2] - skin[2]) < 12).mean())
            measures["lowerForeheadSkin"] = round(low_share, 2)
            share = max(share, low_share)
        measures["foreheadSkin"] = round(share, 2)
        # A face too small to measure (a full-body photo) is refused as face_too_small; its forehead is not judged, so
        # the applicant is not told to take off a cap or national dress they are not wearing.
        if share < t["forehead_skin"] and "face_too_small" not in issues:
            doubts.append("head_covered")
            if "dark_glasses" in doubts:           # the brim's shadow darkens the eyes: the cap is the reason to give
                doubts.remove("dark_glasses")
    bx, _, bw, _ = f.box
    offset = (nx - (bx + bw / 2)) / max(1.0, bw)
    measures["headOffset"] = round(offset, 2)
    if abs(offset) > t["head_offset"]:
        doubts.append("head_turned")


def _light_checks(face, t: dict, measures: dict, doubts: list[str]) -> None:
    """Even light (a shadow on one side of the face) and glare (burnt-out spots), on the 200 x 200 face crop."""
    import numpy as np
    inner = face[30:170, 20:180].astype(np.float32)          # away from hair and the edge of the face box
    half = inner.shape[1] // 2
    a, b = float(inner[:, :half].mean()), float(inner[:, half:].mean())
    balance = min(a, b) / max(a, b, 1.0)
    shine = float((inner >= 250).mean())
    measures.update(lightBalance=round(balance, 2), glareShare=round(shine, 3))
    if balance < t["light_balance"]:
        doubts.append("uneven_light")
    if shine > t["glare"]:
        doubts.append("glare")


def _landmarks(rgb, haar_face: tuple, measures: dict):
    """The five points of the face the main detector found, from the landmark model; None when the model is not installed
    or does not see that face (the checks that need points are then left out, and the eye check falls back)."""
    from . import face_models
    try:
        found = face_models.detect(rgb[..., ::-1].copy(), min_score=0.6, max_side=640)
    except face_models.Unavailable:
        measures["landmarks"] = "unavailable"
        return None
    x, y, fw, fh = haar_face
    best = None
    for f in found:
        fx, fy, fW, fH = f.box
        ox = max(0.0, min(x + fw, fx + fW) - max(x, fx))
        oy = max(0.0, min(y + fh, fy + fH) - max(y, fy))
        overlap = ox * oy / max(1.0, min(fw * fh, fW * fH))
        if overlap > 0.3 and (best is None or f.area > best.area):
            best = f
    measures["landmarks"] = "found" if best is not None else "not_found"
    return best


def _patch(img, cx: float, cy: float, half_w: float, half_h: float):
    h, w = img.shape[:2]
    x0, x1 = max(0, int(cx - half_w)), min(w, int(cx + half_w))
    y0, y1 = max(0, int(cy - half_h)), min(h, int(cy + half_h))
    return img[y0:y1, x0:x1] if x1 - x0 >= 2 and y1 - y0 >= 2 else None


def _landmark_checks(rgb, grey, f, t: dict, measures: dict, doubts: list[str]) -> None:
    """Head pose, eyes, mouth, glasses and a covered lower face, from YuNet's five points.

    Measures (all relative to the distance between the eyes, d, so they do not depend on the photo's size):
      turnRatio   how far the nose tip is from the middle of the eyes, sideways, over d       0 = facing the camera
      noseRatio   eyes-to-nose height over eyes-to-mouth height                              lower = chin up, higher = down
      tiltDegrees slope of the line through the eyes
      eyeOpenness contrast in each eye (a dark pupil against the white of the eye)          low = closed
      lensDarkness eyes' brightness over the cheeks' brightness                                low = dark lenses
      bridgeEdges  edges across the bridge of the nose over the forehead's                     high = a glasses frame
      mouthWidth   distance between the mouth corners over d                                   high = a smile
      mouthDark    share of dark pixels between the lips                                       high = an open mouth
      coverColour  colour difference between the cheeks and the area around the mouth          high = something covers it
    """
    import cv2
    import numpy as np
    p = f.points
    (rx, ry), (lx, ly), (nx, ny) = p["right_eye"], p["left_eye"], p["nose"]
    (mrx, mry), (mlx, mly) = p["mouth_right"], p["mouth_left"]
    d = max(1.0, math.hypot(lx - rx, ly - ry))
    ex, ey = (rx + lx) / 2, (ry + ly) / 2
    mx, my = (mrx + mlx) / 2, (mry + mly) / 2
    turn = (nx - ex) / d
    nose_ratio = (ny - ey) / max(1.0, my - ey)
    tilt = math.degrees(math.atan2(ly - ry, lx - rx))
    measures.update(turnRatio=round(turn, 2), noseRatio=round(nose_ratio, 2), tiltDegrees=round(tilt, 1), eyes=2)
    if abs(turn) > t["turn"]:
        doubts.append("head_turned")
    if not t["nose_low"] <= nose_ratio <= t["nose_high"]:
        doubts.append("head_up_down")
    if abs(tilt) > t["tilt"]:
        doubts.append("head_tilted")

    openness = []
    eye_light = []
    for (cx, cy) in ((rx, ry), (lx, ly)):
        eye = _patch(grey, cx, cy, 0.18 * d, 0.1 * d)
        if eye is None:
            continue
        median = float(np.median(eye))
        openness.append((median - float(np.percentile(eye, 5))) / max(median, 1.0))
        eye_light.append(float(eye.mean()))
    cheeks = [c for c in (_patch(grey, rx, ry + 0.5 * d, 0.15 * d, 0.1 * d), _patch(grey, lx, ly + 0.5 * d, 0.15 * d, 0.1 * d))
              if c is not None]
    if openness:
        measures["eyeOpenness"] = round(max(openness), 2)          # the more open eye: both must look closed
        if max(openness) < t["eye_open"]:
            doubts.append("eyes_closed")
    if eye_light and cheeks:
        darkness = (sum(eye_light) / len(eye_light)) / max(1.0, float(np.mean([c.mean() for c in cheeks])))
        measures["lensDarkness"] = round(darkness, 2)
        if darkness < t["dark_lens"]:
            doubts.append("dark_glasses")
    bridge = _patch(grey, ex, ey, 0.14 * d, 0.12 * d)
    forehead = _patch(grey, ex, ey - 0.55 * d, 0.25 * d, 0.12 * d)
    if bridge is not None and forehead is not None and "dark_glasses" not in doubts:
        def edges(a):
            return float(np.abs(cv2.Sobel(a.astype(np.float32), cv2.CV_32F, 0, 1, ksize=3)).mean())
        ratio = edges(bridge) / max(1.0, edges(forehead))
        measures["bridgeEdges"] = round(ratio, 2)
        if ratio > t["frame_edges"]:
            doubts.append("glasses")

    width = math.hypot(mlx - mrx, mly - mry) / d
    lips = _patch(grey, mx, my, 0.3 * d, 0.1 * d)
    lips_rgb = _patch(rgb, mx, my, 0.3 * d, 0.1 * d)
    dark_share = teeth = 0.0
    if lips is not None and cheeks:
        cheek_light = float(np.mean([c.mean() for c in cheeks]))
        dark_share = float((lips < 0.45 * cheek_light).mean())
        if lips_rgb is not None:                   # teeth: brighter than the cheeks and nearly colourless (lips are pink)
            px = lips_rgb.reshape(-1, 3).astype(np.float32)
            teeth = float(((px.mean(axis=1) > 1.1 * cheek_light) & (px.max(axis=1) - px.min(axis=1) < 45)).mean())
    measures.update(mouthWidth=round(width, 2), mouthDark=round(dark_share, 2), teethShowing=round(teeth, 2))
    if width > t["smile"] or dark_share > t["mouth_open"] or teeth > t["teeth"]:
        doubts.append("not_neutral")

    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb)
    skin = [c for c in (_patch(ycc, rx, ry + 0.5 * d, 0.15 * d, 0.1 * d), _patch(ycc, lx, ly + 0.5 * d, 0.15 * d, 0.1 * d))
            if c is not None]
    lower = _patch(ycc, mx, (ny + my) / 2 + 0.15 * d, 0.45 * d, 0.3 * d)
    if skin and lower is not None:
        s = np.concatenate([c.reshape(-1, 3) for c in skin]).astype(np.float32).mean(axis=0)
        m = lower.reshape(-1, 3).astype(np.float32).mean(axis=0)
        colour = float(math.hypot(s[1] - m[1], s[2] - m[2]))
        measures["coverColour"] = round(colour, 1)
        if colour > t["cover_colour"]:
            doubts.append("face_covered")


def _verdict(issues: list[str], doubts: list[str], measures: dict, lang: str = "en") -> dict:
    refuse = config.photo_refuse()
    issues = issues + [c for c in doubts if c in refuse]                # measured and accepted by the programme
    doubts = [c for c in doubts if c not in refuse]
    issues = sorted(dict.fromkeys(issues), key=_ORDER.index)
    doubts = sorted(dict.fromkeys(doubts), key=_ORDER.index)
    texts = messages(lang)
    out = {"acceptable": not issues, "issues": issues, "doubts": doubts, "measures": measures,
           "language": "ar" if lang == "ar" else "en", "messages": [texts[c] for c in issues + doubts]}
    if issues or doubts:
        reasons = issues or doubts
        out["retake"] = {"recommended": bool(issues), "reasons": reasons, "message": texts[reasons[0]],
                         "messages": {"en": MESSAGES[reasons[0]], "ar": messages("ar")[reasons[0]]}}
    return out


def messages(lang: str) -> dict:
    """The retake texts by code, in Arabic or English (English for any other language)."""
    if lang == "ar":
        from .messages_ar import PHOTO
        return PHOTO
    return MESSAGES
