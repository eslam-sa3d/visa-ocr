"""Two small face models, run offline by OpenCV's own DNN module (no extra package, nothing fetched at run time):

    YuNet  face_detection_yunet_2023mar.onnx    MIT licence         finds faces and five points on each: the two eyes, the
                                                                    tip of the nose and the two corners of the mouth
    SFace  face_recognition_sface_2021dec.onnx  Apache 2.0 licence  turns an aligned face into 128 numbers; two faces of the
                                                                    same person give numbers that point the same way

Both come from the OpenCV model zoo (github.com/opencv/opencv_zoo) and are fetched on the build host by
tools/fetch_models.py --face. The files live in FACE_MODELS_DIR (default MODELS_DIR/face). Each file's SHA-256 is pinned
below: a file that differs is not loaded, whatever the manifest says. The licences of the weights' training data must be
cleared by the programme before the face comparison is switched on (docs/FACE_MATCH.md).

The OpenCV objects are not safe to use from two threads at once, so every call holds one lock. A call takes a few
milliseconds for detection and about 20 ms for a feature on one core.
"""
from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

DETECTOR = "face_detection_yunet_2023mar.onnx"
RECOGNIZER = "face_recognition_sface_2021dec.onnx"
PINNED = {
    DETECTOR: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    RECOGNIZER: "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
SOURCES = {
    DETECTOR: "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/" + DETECTOR,
    RECOGNIZER: "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/" + RECOGNIZER,
}

_lock = threading.Lock()
_loaded: dict[str, object] = {}
_refused: dict[str, str] = {}


class Unavailable(RuntimeError):
    """A face model file is missing or is not the pinned file."""


@dataclass
class Face:
    """One face found by YuNet, in the coordinates of the image it was found in."""
    box: tuple[float, float, float, float]                     # x, y, width, height
    points: dict[str, tuple[float, float]] = field(default_factory=dict)   # right_eye, left_eye, nose, mouth_right, mouth_left
    score: float = 0.0
    row: list[float] = field(default_factory=list)            # YuNet's 15 numbers, for SFace's alignment

    @property
    def area(self) -> float:
        return self.box[2] * self.box[3]


def folder() -> Path:
    explicit = os.environ.get("FACE_MODELS_DIR", "").strip()
    if explicit:
        return Path(explicit)
    base = os.environ.get("MODELS_DIR", "").strip()
    return Path(base or Path(__file__).resolve().parent.parent / "models") / "face"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _path(name: str) -> str:
    path = folder() / name
    if not path.is_file():
        raise Unavailable(f"{name} is not in {folder()} (fetch it on the build host: python tools/fetch_models.py --face)")
    found = sha256(path)
    if found != PINNED[name]:
        raise Unavailable(f"{name} in {folder()} is not the pinned file (SHA-256 {found[:12]}..., expected {PINNED[name][:12]}...)")
    return str(path)


def _model(name: str):
    """The loaded OpenCV object, or Unavailable. Called with the lock held."""
    if name in _loaded:
        return _loaded[name]
    if name in _refused:
        raise Unavailable(_refused[name])
    try:
        import cv2
        path = _path(name)
        if name == DETECTOR:
            model = cv2.FaceDetectorYN.create(path, "", (320, 320), 0.6, 0.3, 50)
        else:
            model = cv2.FaceRecognizerSF.create(path, "")
    except Unavailable as exc:
        _refused[name] = str(exc)
        raise
    except Exception as exc:  # noqa: BLE001 - an OpenCV build without the DNN module, a broken file
        _refused[name] = f"{name} could not be loaded: {type(exc).__name__}"
        raise Unavailable(_refused[name]) from None
    _loaded[name] = model
    return model


def available(name: str = DETECTOR) -> bool:
    try:
        with _lock:
            _model(name)
        return True
    except Unavailable:
        return False


def status() -> dict:
    """For /readyz: which face models are loaded, and why not."""
    out = {}
    for name, key in ((DETECTOR, "detector"), (RECOGNIZER, "recognizer")):
        try:
            with _lock:
                _model(name)
            out[key] = "ready"
        except Unavailable as exc:
            out[key] = str(exc)
    return out


def reset() -> None:
    """Forget loaded and refused models (tests, and after a new image is rolled out in place)."""
    with _lock:
        _loaded.clear()
        _refused.clear()


def detect(bgr, min_score: float = 0.6, max_side: int = 640) -> list[Face]:
    """Faces in a BGR image, largest first. The image is scaled so its long side is at most max_side: YuNet finds faces
    from about 10 to 300 pixels, so a document page (small portrait) is passed with a larger max_side than a selfie."""
    import cv2
    h, w = bgr.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    img = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else bgr
    ih, iw = img.shape[:2]
    with _lock:
        det = _model(DETECTOR)
        det.setInputSize((iw, ih))
        det.setScoreThreshold(float(min_score))
        _, found = det.detect(img)
    faces = []
    for r in ([] if found is None else found):
        v = [float(x) / scale for x in r[:14]] + [float(r[14])]
        faces.append(Face(box=(v[0], v[1], v[2], v[3]),
                          points={"right_eye": (v[4], v[5]), "left_eye": (v[6], v[7]), "nose": (v[8], v[9]),
                                  "mouth_right": (v[10], v[11]), "mouth_left": (v[12], v[13])},
                          score=v[14], row=v))
    return sorted(faces, key=lambda f: f.area, reverse=True)


def feature(bgr, face: Face):
    """SFace's 128 numbers for one face found by detect() in this same image."""
    import numpy as np
    with _lock:
        rec = _model(RECOGNIZER)
        aligned = rec.alignCrop(bgr, np.array([face.row], dtype=np.float32))
        return rec.feature(aligned).copy()


def cosine(a, b) -> float:
    """Cosine similarity of two features, from -1 to 1 (OpenCV's FR_COSINE)."""
    import numpy as np
    a, b = np.asarray(a, dtype=np.float64).ravel(), np.asarray(b, dtype=np.float64).ravel()
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    return 0.0 if na == 0 or nb == 0 else float(np.dot(a, b) / (na * nb))
