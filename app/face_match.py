"""Does the personal photo show the person on the passport's data page? (compliance matrix 4.1 to 4.3)

1. The portrait is found on the data page: the largest face the landmark model (YuNet) sees there. The small second
   portrait some passports print ("ghost image") is smaller and is not taken.
2. The personal photo must show exactly one face.
3. Each face is aligned on its five points and turned into 128 numbers by SFace (app/face_models.py). The similarity of
   the two is their cosine, from -1 to 1: two photos of the same person usually score well above 0.4, two different people
   near 0.
4. The decision comes from two thresholds: at or above FACE_MATCH_ACCEPT it is "match", below FACE_MATCH_REJECT it is
   "no_match", and between them it is "review" (a person compares the faces). Defaults are the model publisher's figure
   (0.363) and a lower bound for review; they are NOT calibrated for this programme. tools/face_benchmark.py measures the
   false match rate (FMR) and false non-match rate (FNMR) on a labelled set of pairs and gives the thresholds for a chosen
   FMR. Production refuses to start with face comparison on and no thresholds set.

Nothing is stored: the images and the 128 numbers live only for the call. Face images and face features are sensitive
personal data (PDPL): the comparison is on (FACE_COMPARE=0 turns it off); consent, retention and the
model licences are settled (docs/FACE_MATCH.md).
"""
from __future__ import annotations

import time

from . import config, face_models

MODEL = "SFace 2021dec (OpenCV zoo), faces found by YuNet 2023mar"


def _bgr(raw: bytes, side: int):
    import numpy as np
    from .quality import open_reduced
    img, _ = open_reduced(raw, "RGB", side)
    return np.asarray(img.convert("RGB"), dtype=np.uint8)[..., ::-1].copy()


def _decision(similarity: float, accept: float, reject: float) -> str:
    if similarity >= accept:
        return "match"
    if similarity < reject:
        return "no_match"
    return "review"


def similarity(document: bytes, photo: bytes) -> dict:
    """The raw comparison: {"similarity": float | None, "reasons": [...], "faces": {...}, "seconds": float}. Used by the API
    and by the benchmark. Raises face_models.Unavailable when the models are not installed."""
    started = time.monotonic()
    reasons: list[str] = []
    try:
        page = _bgr(document, config.face_document_side())
        selfie = _bgr(photo, 900)
    except Exception:  # noqa: BLE001 - an image that does not open: the caller's file, said plainly
        return {"similarity": None, "reasons": ["image_unreadable"], "faces": {}, "seconds": round(time.monotonic() - started, 3)}
    on_page = face_models.detect(page, min_score=config.face_min_score(), max_side=config.face_document_side())
    in_photo = face_models.detect(selfie, min_score=config.face_min_score(), max_side=640)
    faces = {"document": len(on_page), "photo": len(in_photo)}
    if not on_page:
        reasons.append("no_face_on_document")
    if not in_photo:
        reasons.append("no_face_in_photo")
    elif len(in_photo) > 1 and in_photo[1].area > 0.35 * in_photo[0].area:
        reasons.append("several_faces_in_photo")
    if reasons:
        return {"similarity": None, "reasons": reasons, "faces": faces, "seconds": round(time.monotonic() - started, 3)}
    a = face_models.feature(page, on_page[0])
    b = face_models.feature(selfie, in_photo[0])
    return {"similarity": round(face_models.cosine(a, b), 4), "reasons": [], "faces": faces,
            "portraitScore": round(on_page[0].score, 3), "photoScore": round(in_photo[0].score, 3),
            "seconds": round(time.monotonic() - started, 3)}


MESSAGES = {
    "match": "The person in the photo matches the portrait on the passport.",
    "no_match": "The person in the photo does not match the portrait on the passport.",
    "review": "The comparison is not conclusive: a person must compare the photo with the passport.",
    "image_unreadable": "One of the images could not be opened.",
    "no_face_on_document": "No portrait was found on the passport page. Upload the data page with the portrait fully visible.",
    "no_face_in_photo": "No face was found in the personal photo.",
    "several_faces_in_photo": "The personal photo shows more than one face.",
}


def compare(document: bytes, photo: bytes) -> dict:
    """The answer of POST /v1/faces/compare."""
    accept, reject = config.face_match_accept(), config.face_match_reject()
    raw = similarity(document, photo)
    value = raw["similarity"]
    decision = "review" if value is None else _decision(value, accept, reject)
    # In production, until the thresholds are measured for this programme (tools/face_benchmark.py), the score is given but
    # no decision is taken from it: a person decides.
    held = value is not None and config.production() and not config.face_thresholds_set()
    if held:
        decision = "review"
    out = {"decision": decision, "similarity": value, "reasons": raw["reasons"], "faces": raw["faces"],
           "thresholds": {"match": accept, "noMatch": reject, "calibrated": config.face_thresholds_set()},
           "model": MODEL, "message": MESSAGES[raw["reasons"][0] if raw["reasons"] else decision],
           "seconds": raw["seconds"]}
    if held:
        out["decisionHeld"] = True
    if not config.face_thresholds_set():
        out["note"] = ("In production every comparison goes to a person until the thresholds are set. " if held else "") + ("The thresholds are the model publisher's defaults, not measured for this programme. Run "
                       "tools/face_benchmark.py on a labelled set of pairs and set FACE_MATCH_ACCEPT and FACE_MATCH_REJECT.")
    return out
