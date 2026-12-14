"""Trainable text-reading engine (PaddleOCR) for English and Arabic.

Models are loaded only from the local models directory (see app/model_registry.py), never
downloaded, so it works with no internet. Fine-tuned models replace the pretrained ones by
being registered and marked active; no code change is needed.

What it returns
  - every text line found, with language, script, confidence and box
  - the MRZ lines if one is among them (so the MRZ parser and validation still apply)
Mapping lines to document fields (name, place of birth, ...) is a later step that needs
document templates or a layout model.
"""
from __future__ import annotations

import contextvars
import io
import logging
import os
import threading
import time

# Offline by construction: never let PaddleX check or fetch models from the internet.
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")


def _writable_cache_home() -> None:
    """PaddleX keeps a small cache under ~/.paddlex and fails to start when it cannot create it. A service account often has no
    home folder (a container user made with --no-create-home), so in that case the cache goes to a private temporary folder.
    Must run before PaddleX is imported. Nothing is downloaded into it: models come from MODELS_DIR only."""
    if os.environ.get("PADDLE_PDX_CACHE_HOME"):
        return
    target = os.path.join(os.path.expanduser("~"), ".paddlex")
    try:
        os.makedirs(target, exist_ok=True)
        if os.access(target, os.W_OK):
            return
    except OSError:
        pass
    import tempfile  # noqa: WPS433
    os.environ["PADDLE_PDX_CACHE_HOME"] = tempfile.mkdtemp(prefix="visa-ocr-paddlex-")


_writable_cache_home()

# PaddlePaddle hands memory back to the system after each step instead of keeping it in its own pool (F-03). Measured on 12
# passports on the documents endpoint, one core: memory between uploads 0.4 to 1.1 GB instead of 1.1 to 1.9 GB, the highest
# peak 1.8 GB instead of 2.3 GB, the same reading times. Set before PaddlePaddle is imported; FLAGS_use_system_allocator=0
# restores the pool.
os.environ.setdefault("FLAGS_use_system_allocator", "1")

from .. import config, timing
from ..mrz import check_score, clean_line, find_mrz_lines, lines_confidence
from ..uploads import upscaled_size
from ..model_registry import ManifestError, Registry
from ..textutil import dedupe_overlapping, script_of, to_ascii_digits
from .base import EngineOutput, EngineUnavailable


log = logging.getLogger("visa-ocr")


def _result_dict(res) -> dict:
    """PaddleOCR 3.x results behave like dicts; some versions wrap them under .json['res']."""
    if isinstance(res, dict):
        return res.get("res", res)
    payload = getattr(res, "json", None)
    if isinstance(payload, dict):
        return payload.get("res", payload)
    return {}


def _mrz_score(found, texts, scores) -> float | None:
    """Lowest recognition score over the detected texts the returned MRZ lines came from; None when a line was padded or
    adjusted (see mrz.lines_confidence). A short, low-score line 1 must not ride on the score of a clean line 2."""
    return lines_confidence(found, [str(t) for t in texts], list(scores))


# The text-detection settings of the PaddleX OCR pipeline (configs/pipelines/OCR.yaml in PaddleX 3.7). A stand-alone detector has
# other defaults; with these the shared path finds the same boxes as the usual one.
PIPELINE_DETECTION = {"limit_side_len": 64, "limit_type": "min", "thresh": 0.3, "box_thresh": 0.6,
                      "unclip_ratio": 1.5}


def _mrz_line_boxes(mrz: list[str] | None, lines: list[dict]) -> list[dict] | None:
    """Where each MRZ line sits on the uploaded image (x1, y1, x2, y2), from the text lines read on the page. A reviewer's
    correction is saved with this box so the line can be cut out for training. None unless every line is matched to its own
    box on one image."""
    import difflib
    if not mrz:
        return None
    boxes, used = [], set()
    for wanted in mrz:
        ranked = sorted(((difflib.SequenceMatcher(None, wanted, clean_line(l["text"])).ratio(), i) for i, l in enumerate(lines)
                         if i not in used and len(l.get("box") or []) == 4), reverse=True)
        if not ranked or ranked[0][0] < 0.8:
            return None
        i = ranked[0][1]
        used.add(i)
        xs, ys = [p[0] for p in lines[i]["box"]], [p[1] for p in lines[i]["box"]]
        boxes.append({"image": lines[i]["image"], "box": [int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1]})
    return boxes if len({b["image"] for b in boxes}) == 1 else None


class _ProbsCapture:
    """Stands in for a recogniser's CTC decoder and keeps the per-slice probabilities it was given (app/ctc.py uses them).
    Everything else is the decoder's own."""

    def __init__(self, op) -> None:
        self.op = op
        self.last = None

    def __getattr__(self, name):
        return getattr(self.op, name)

    def __call__(self, pred, *args, **kwargs):
        try:
            import numpy as np  # noqa: WPS433
            self.last = np.asarray(pred[0] if isinstance(pred, (list, tuple)) else pred)
        except Exception:  # noqa: BLE001 - only a help; the reading goes on
            self.last = None
        return self.op(pred, *args, **kwargs)


def _flipped(probs, characters: list[str], text: str) -> bool:
    """True when the text a decoder gave is its probabilities' reading reversed."""
    from difflib import SequenceMatcher
    from .. import ctc
    try:
        raw = ctc.greedy(probs, characters)
    except Exception:  # noqa: BLE001
        return False
    plain = "".join(str(text).split())
    raw = "".join(raw.split())
    return SequenceMatcher(None, raw[::-1], plain).ratio() > SequenceMatcher(None, raw, plain).ratio()


def capture_probs(recogniser) -> _ProbsCapture | None:
    """Puts a _ProbsCapture in front of a PaddleOCR recogniser's CTC decoder. None when it is not where expected (another
    PaddleOCR version): the readings are then simply not steered by the known words."""
    seen: set[int] = set()

    def search(obj, depth):
        if depth > 4 or id(obj) in seen:
            return None
        seen.add(id(obj))
        attrs = getattr(obj, "__dict__", None)
        if not isinstance(attrs, dict):
            return None
        for name, value in list(attrs.items()):
            if isinstance(value, _ProbsCapture):
                return value
            if "CTCLabelDecode" in type(value).__name__ and hasattr(value, "character"):
                cap = _ProbsCapture(value)
                setattr(obj, name, cap)
                return cap
        for value in list(attrs.values()):
            if hasattr(value, "__dict__") and not isinstance(value, (str, bytes, int, float)):
                found = search(value, depth + 1)
                if found:
                    return found
        return None
    try:
        return search(recogniser, 0)
    except Exception:  # noqa: BLE001
        return None


class SharedReader:
    """One text detector and one recogniser per language: the text boxes are found once and each recogniser reads the same
    crops. The usual pipeline (one PaddleOCR object per language) finds the boxes again for every language, which is most
    of the reading time on a page with little text. The steps are the ones the PaddleX OCR pipeline takes: detect, sort
    the boxes top to bottom, cut each one out level, recognise."""

    def __init__(self, detector, recognisers: dict, crop, sort) -> None:
        self.detector, self.recognisers, self.crop, self.sort = detector, recognisers, crop, sort

    def _detect(self, array) -> tuple[list, list]:
        polys = []
        with timing.step("paddle.findText"):
            for res in self.detector.predict(array):
                polys += list(_result_dict(res).get("dt_polys", []))
        polys = list(self.sort(polys)) if polys else []
        kept, crops = [], []
        for poly, sub in zip(polys, self.crop(array, polys) if polys else []):
            if getattr(sub, "size", 0) > 0 and sub.shape[0] > 0 and sub.shape[1] > 0:
                kept.append(poly)
                crops.append(sub)
        return kept, crops

    @staticmethod
    def _score(result) -> float:
        score = _result_dict(result).get("rec_score")
        score = score[0] if isinstance(score, (list, tuple)) and score else score
        return float(score or 0)

    def quarter_turns(self, array, kept: list, crops: list) -> int:
        """0 when the page is upright; otherwise how many quarter turns (anticlockwise, as numpy.rot90 counts) set it upright.
        A photo taken with the document turned has its text running up or down the page. Which of the two is settled by
        reading the longest few lines both ways up: the right way scores far higher."""
        tall = wide = 0.0
        shaped = []
        for poly, sub in zip(kept, crops):
            xs, ys = [float(p[0]) for p in poly], [float(p[1]) for p in poly]
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if max(w, h) >= 3 * max(1.0, min(w, h)):          # only boxes shaped like a line of text say anything
                if h > w:
                    tall += h
                    shaped.append((h, sub))
                else:
                    wide += w
        if not shaped or tall <= 1.5 * wide:
            return 0
        rec = self.recognisers.get("en") or next(iter(self.recognisers.values()))
        sample = [sub for _, sub in sorted(shaped, key=lambda x: -x[0])[:4]]
        as_cut = sum(self._score(r) for r in rec.predict(sample))
        flipped = sum(self._score(r) for r in rec.predict([sub[::-1, ::-1].copy() for sub in sample]))
        # the cutter lays a tall box flat by turning it a quarter anticlockwise: if that reads well, the page needs the same
        return 1 if as_cut >= flipped else 3

    def read_upright(self, array, index: int, np) -> tuple[list[dict], object]:
        """Read a page, turning it upright first when it was photographed sideways. Returns the lines and the page as read."""
        kept, crops = self._detect(array)
        turns = self.quarter_turns(array, kept, crops) if crops else 0
        if turns:
            array = np.ascontiguousarray(np.rot90(array, turns))
            kept, crops = self._detect(array)
        return self._recognise(kept, crops, index), array

    def read(self, array, index: int) -> list[dict]:
        kept, crops = self._detect(array)
        return self._recognise(kept, crops, index)

    def _read_all(self, crops: list) -> dict:
        """Every recogniser's reading of the same boxes. Each language has its own recogniser, so they read side by side:
        the page takes as long as the slowest language, not the sum of them. PADDLE_PARALLEL_LANGUAGES=0 reads in turn."""
        def read(lang, rec):
            with timing.step("paddle.read:" + lang):
                return list(rec.predict(crops))
        if config.mrz_only() and "en" in self.recognisers:
            return {"en": read("en", self.recognisers["en"])}          # the MRZ side only: Latin print
        if config.current_page_langs() or (len(self.recognisers) > 1 and "en" in self.recognisers
                                           and config.paddle_one_language()):
            return self._read_once(crops, read)
        if len(self.recognisers) < 2 or not config.paddle_parallel_languages():
            return {lang: read(lang, rec) for lang, rec in self.recognisers.items()}
        import contextvars
        from concurrent.futures import ThreadPoolExecutor
        with timing.step("paddle.readAllLanguages"), ThreadPoolExecutor(max_workers=len(self.recognisers)) as pool:
            jobs = {lang: pool.submit(contextvars.copy_context().run, read, lang, rec) for lang, rec in self.recognisers.items()}
            return {lang: job.result() for lang, job in jobs.items()}

    def _read_once(self, crops: list, read) -> dict:
        """Each box read in one language where that is enough. Every box is read in English first. A box of Latin print
        (an MRZ, a name, a number, a date) comes back with a high score and is not read again; only the boxes English
        could not read well, which is what Arabic print looks like to it, go to the other recognisers. A passport page is
        then read about once instead of twice, and a card about one and a half times."""
        only = config.current_page_langs()
        if only and "en" not in only and all(lang in self.recognisers for lang in only):
            # The MRZ is already known (read from its strip): the page is read for its printed details only, in these
            # languages. The MRZ lines themselves (far longer than wide) are left out.
            keep = [i for i, c in enumerate(crops) if getattr(c, "shape", None) is None or c.shape[1] < 18 * max(1, c.shape[0])]
            out = {}
            for lang in only:
                results: list = [None] * len(crops)
                with timing.step("paddle.read:" + lang):
                    for i, res in zip(keep, self.recognisers[lang].predict([crops[i] for i in keep]) if keep else []):
                        results[i] = res
                out[lang] = results
            return out
        first = read("en", self.recognisers["en"])
        out = {"en": first}
        if config.mrz_only():
            # the MRZ side only: the MRZ is Latin print, so the other languages' recognisers are not needed
            return out
        if config.arabic_only_when_needed() and _mrz_of_another_state(first):
            # The MRZ is read and its state is not an Arab one: nothing on the page needs the Arabic recogniser.
            return out
        floor = config.paddle_one_language_score()
        again = [i for i, res in enumerate(first) if _score_of(res) < floor or _lost_a_script(res, crops[i])]
        for lang, rec in self.recognisers.items():
            if lang == "en":
                continue
            results: list = [None] * len(crops)                      # None = not read in this language
            if again:
                with timing.step("paddle.read:" + lang):
                    for i, res in zip(again, rec.predict([crops[i] for i in again])):
                        results[i] = res
            out[lang] = results
        return out

    def _recognise(self, kept: list, crops: list, index: int) -> list[dict]:
        lines: list[dict] = []
        if not crops:
            return lines
        for lang, results in self._read_all(crops).items():
            if len(results) != len(crops):
                raise RuntimeError("the recogniser did not answer for every text box")
            for poly, res in zip(kept, results):
                if res is None:
                    continue
                d = _result_dict(res)
                text = d.get("rec_text", "")
                text = str(text[0] if isinstance(text, (list, tuple)) and text else text)
                if not text.strip():
                    continue
                score = d.get("rec_score")
                score = score[0] if isinstance(score, (list, tuple)) and score else score
                lines.append({"image": index, "lang": lang, "text": text, "normalizedText": to_ascii_digits(text),
                              "script": script_of(text), "score": round(float(score), 4) if score is not None else None,
                              "box": [[int(x), int(y)] for x, y in (poly.tolist() if hasattr(poly, "tolist") else poly)]})
        return lines


def _mrz_of_another_state(results) -> bool:
    """English found a complete MRZ, with every check digit passing, of a state that is not an Arab one."""
    from ..countries import is_arab_state
    texts = []
    for res in results:
        d = _result_dict(res)
        text = d.get("rec_text", "")
        texts.append(str(text[0] if isinstance(text, (list, tuple)) and text else text))
    mrz = find_mrz_lines(texts)
    if not mrz or not check_score(mrz)[1]:
        return False
    states = {str(mrz[0])[2:5]}
    if len(mrz) > 1:
        states.add(str(mrz[1])[10:13])                       # nationality on a passport line 2
    return not any(is_arab_state(st) for st in states)


def _lost_a_script(res, crop) -> bool:
    """A box English read well but only in part: a value printed in two scripts ("TUNIS/تونس") comes back as "TUNIS/",
    with the Arabic after the slash missing, or as Latin text far narrower than its box. Such a box is read in Arabic too."""
    d = _result_dict(res)
    text = d.get("rec_text", "")
    text = str(text[0] if isinstance(text, (list, tuple)) and text else text).strip()
    if not text:
        return False
    if text[-1] in "/|\\":
        return True
    try:
        h, w = crop.shape[0], crop.shape[1]
    except (AttributeError, IndexError):
        return False
    # Latin print is about 0.55 of its height wide per character; three times that leaves room for a second script
    return len(text) >= 3 and h > 0 and w / (h * len(text)) > 1.6


def _score_of(res) -> float:
    d = _result_dict(res)
    text, score = d.get("rec_text", ""), d.get("rec_score")
    text = str(text[0] if isinstance(text, (list, tuple)) and text else text)
    score = score[0] if isinstance(score, (list, tuple)) and score else score
    return float(score) if text.strip() and score is not None else 0.0


class PaddleOcrEngine:
    name = "paddle-ocr"

    def __init__(self, registry: Registry | None = None, langs: list[str] | None = None) -> None:
        self.registry = registry or Registry()
        self.langs = langs or config.ocr_langs()
        self._readers: dict[str, object] = {}
        self._stamp: tuple = self._manifest_stamp()
        self._used_models: dict[str, dict] = {}
        self._shared: SharedReader | None = None               # PADDLE_SHARED_DETECTION=1: one detector for all languages
        self._shared_used: dict[str, dict] = {}
        self._shared_stamp: tuple = ()
        self._shared_off = False                               # set when the shared path failed; the usual path is used
        self._init_lock = threading.Lock()                     # one model load at a time
        # Paddle predictors are not re-entrant and each language has one predictor, so reads go one at a time whatever
        # OCR_CONCURRENCY says. More throughput on this engine means more worker processes, not more threads.
        self._infer = threading.Lock()

    # -- loading -----------------------------------------------------------------------
    def _paddle_class(self):
        try:
            from paddleocr import PaddleOCR  # noqa: WPS433
        except ImportError as exc:
            raise EngineUnavailable("paddleocr is not installed on this host") from exc
        return PaddleOCR

    def _checked(self, task: str, lang: str, engine: str = ""):
        try:
            m = self.registry.active(task, lang, engine)
            if m is None:
                raise EngineUnavailable(f"No active {task} model registered for language '{lang}'"
                                        + (f" with engine {engine}" if engine else ""))
            ok, status = self.registry.usable(m)            # every file is hashed again before a model is loaded
        except ManifestError as exc:
            raise EngineUnavailable(f"Model manifest refused: {exc}") from exc
        if not ok:
            hint = " (no checksum recorded; run training/register_model.py or tools/fetch_models.py)" if status == "unverified" else ""
            raise EngineUnavailable(f"Model {m.id} is {status}{hint}")
        return m

    def _manifest_stamp(self) -> tuple:
        try:
            st = self.registry.manifest_path.stat()
            return (st.st_mtime_ns, st.st_size)
        except OSError:
            return ()

    def _reader(self, lang: str):
        # A model switch (register_model.py --activate, or automatic retraining) rewrites the manifest. Notice that and load
        # the newly active models on the next read, so the workers do not need a restart.
        stamp = self._manifest_stamp()
        if stamp != self._stamp and config.model_hot_swap():      # production: a new model is a new image, never a swap
            with self._init_lock:
                if stamp != self._stamp:
                    self._switch(stamp)
        readers = self._readers                              # one consistent set, even if a switch happens right now
        if lang in readers:
            return readers[lang]
        with self._init_lock:
            if lang not in self._readers:
                reader = self._build_reader(lang, self._used_models)
                self._readers = {**self._readers, lang: reader}
        return self._readers[lang]

    def _switch(self, stamp: tuple) -> None:
        """The manifest changed. Load and try the newly active models first; only when every one of them works do they
        replace the models in use. If anything fails (half-copied folder, wrong checksum, unreadable manifest) the models in
        use stay, and the failure is logged. Readers that were never loaded are simply loaded from the new manifest."""
        if not self._readers:
            self._stamp = stamp
            return
        used: dict[str, dict] = {}
        try:
            fresh = {lang: self._build_reader(lang, used) for lang in self._readers}
            for reader in fresh.values():
                self._smoke(reader)
        except Exception as exc:  # noqa: BLE001 - whatever went wrong, keep serving with the models already loaded
            log.error("model switch refused; keeping the models in use: %s: %s", type(exc).__name__, exc)
            from .. import audit  # noqa: WPS433
            audit.event("model_switch_refused", reason=type(exc).__name__,
                        models_in_use=[f"{k}={v.get('id')}" for k, v in sorted((self._used_models or {}).items())])
            self._stamp = stamp                               # do not retry on every request; the next manifest change will
            return
        before = [f"{k}={v.get('id')}" for k, v in sorted((self._used_models or {}).items())]
        self._readers, self._used_models, self._stamp = fresh, used, stamp
        log.info("model switch done: %s", ", ".join(f"{k}={v['id']}" for k, v in sorted(used.items())))
        from .. import audit  # noqa: WPS433
        audit.event("model_switched", models_before=before,
                    models_now=[f"{k}={v.get('id')}" for k, v in sorted(used.items())])

    @staticmethod
    def _smoke(reader) -> None:
        """One read of a blank image: proves the weights load and run before they take over."""
        import numpy as np  # noqa: WPS433
        list(reader.predict(np.full((64, 256, 3), 255, dtype="uint8")))

    def _build_shared(self) -> tuple[SharedReader, dict]:
        try:
            from paddleocr import TextDetection, TextRecognition  # noqa: WPS433
            from paddlex.inference.pipelines.components import CropByPolys, SortQuadBoxes  # noqa: WPS433
        except ImportError as exc:
            raise EngineUnavailable("paddleocr is not installed on this host") from exc
        engine = "onnxruntime" if config.paddle_engine() == "onnxruntime" else ""
        if engine:
            try:            # every model must be there converted; otherwise all run on PaddlePaddle, as before
                self._checked("text_detection", "any", engine)
                for lang in self.langs:
                    self._checked("text_recognition", lang, engine)
            except EngineUnavailable as exc:
                log.warning("PADDLE_ENGINE=onnxruntime but %s; using PaddlePaddle (run tools/make_onnx_models.py)", exc)
                engine = ""
        det = self._checked("text_detection", "any", engine)
        used: dict[str, dict] = {}
        recs = {}
        if engine:
            run = {"engine": engine, "engine_config": {"device_type": "cpu"}}
        else:
            # oneDNN off unless PADDLE_MKLDNN=1, as in the usual path: it failed on some x86 CPU builds with these very models
            threads = {"cpu_threads": config.paddle_cpu_threads()} if config.paddle_cpu_threads() else {}  # a reader's share
            run = dict(enable_mkldnn=config.paddle_mkldnn(), **threads)
        detector = TextDetection(model_name=det.architecture(), model_dir=str(self.registry.full_path(det)),
                                 **PIPELINE_DETECTION, **run)
        for lang in self.langs:
            rec = self._checked("text_recognition", lang, engine)
            recs[lang] = TextRecognition(model_name=rec.architecture(), model_dir=str(self.registry.full_path(rec)), **run)
            used[lang] = {"id": rec.id, "version": rec.version, "detector": det.id, **({"engine": engine} if engine else {})}
        return SharedReader(detector, recs, CropByPolys(det_box_type="quad"), SortQuadBoxes()), used

    def _shared_reader(self) -> tuple[SharedReader, dict] | None:
        """The shared reader for the manifest as it is now, or None when it is off or could not be built. A manifest change
        builds and tries the new one first and keeps the one in use if that fails, like the usual path."""
        if not config.paddle_shared_detection() or self._shared_off:
            return None
        stamp = self._manifest_stamp()
        if self._shared is None or (stamp != self._shared_stamp and config.model_hot_swap()):
            with self._init_lock:
                if self._shared is None or (stamp != self._shared_stamp and config.model_hot_swap()):
                    try:
                        import numpy as np  # noqa: WPS433
                        fresh, used = self._build_shared()
                        fresh.read(np.full((64, 256, 3), 255, dtype="uint8"), 0)       # proves the weights load and run
                    except Exception as exc:  # noqa: BLE001
                        if self._shared is None:
                            log.error("shared text detection could not start (%s: %s); using one pipeline per language",
                                      type(exc).__name__, exc)
                            self._shared_off = True
                            return None
                        log.error("model switch refused; keeping the models in use: %s: %s", type(exc).__name__, exc)
                        self._shared_stamp = stamp
                    else:
                        self._shared, self._shared_used, self._shared_stamp = fresh, used, stamp
        return self._shared, dict(self._shared_used)

    def _build_reader(self, lang: str, used: dict):
        det = self._checked("text_detection", "any")
        rec = self._checked("text_recognition", lang)
        PaddleOCR = self._paddle_class()
        reader = PaddleOCR(
            text_detection_model_name=det.architecture(),
            text_detection_model_dir=str(self.registry.full_path(det)),
            text_recognition_model_name=rec.architecture(),
            text_recognition_model_dir=str(self.registry.full_path(rec)),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=config.paddle_mkldnn(),  # off by default: oneDNN broke some x86 CPU builds; PADDLE_MKLDNN=1 to trial it
        )
        used[lang] = {"id": rec.id, "version": rec.version, "detector": det.id}
        return reader

    def _mrz_from_bottom_band(self, images, reader, np, Image, ImageOps):
        """Second chance: the MRZ is always the bottom band, so crop it, enlarge it and read only that."""
        for raw in images:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
            w, h = img.size
            for frac in (0.30, 0.45):
                band = img.crop((0, int(h * (1 - frac)), w, h))
                size = upscaled_size(band.width, band.height, 1800)
                if size:
                    band = band.resize(size, Image.LANCZOS)
                texts, scores = [], []
                for res in reader.predict(np.array(band)):
                    d = _result_dict(res)
                    texts += [str(t) for t in d.get("rec_texts", [])]
                    scores += [float(x) for x in d.get("rec_scores", [])]
                found = find_mrz_lines(texts)
                if found:
                    return found, _mrz_score(found, texts, scores)
        return None, None

    def _mrz_around_anchor(self, images, lines: list[dict], reader, np, Image, ImageOps):
        """In a phone photo the passport is small in the frame: one MRZ line is often read whole while the other comes out
        broken or with wrong digits. A line that is clearly MRZ shows where the zone is, so cut that strip out (a few line
        heights above and below), enlarge it and read it again: at that size both lines are read properly."""
        import re
        best, best_conf, best_score = None, None, -2
        for index, raw in enumerate(images):
            anchors = []
            for l in lines:
                text = clean_line(l["text"])
                if (l["image"] == index and len(l.get("box") or []) == 4 and len(text) >= 20
                        and re.fullmatch(r"[A-Z0-9<]+", text) and ("<<" in text or len(text) in (30, 36, 44))):
                    anchors.append(l["box"])
            if not anchors:
                continue
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
            for box in anchors[:2]:
                xs, ys = [p[0] for p in box], [p[1] for p in box]
                height = max(8, max(ys) - min(ys))
                if height * 4 > max(xs) - min(xs):
                    continue        # a line running up the page (turned photo): the straightened-page search handles those
                margin = (max(xs) - min(xs)) * 0.12
                strip = img.crop((max(0, int(min(xs) - margin)), max(0, int(min(ys) - 3.2 * height)),
                                  min(img.width, int(max(xs) + margin)), min(img.height, int(max(ys) + 3.2 * height))))
                size = upscaled_size(strip.width, strip.height, 1800)
                if size:
                    strip = strip.resize(size, Image.LANCZOS)
                texts, scores = [], []
                for res in reader.predict(np.array(strip)):
                    d = _result_dict(res)
                    texts += [str(t) for t in d.get("rec_texts", [])]
                    scores += [float(x) for x in d.get("rec_scores", [])]
                found = find_mrz_lines(texts)
                score, perfect = check_score(found)
                if found and score > best_score:
                    best, best_conf, best_score = found, _mrz_score(found, texts, scores), score
                if perfect:
                    return best, best_conf
        return best, best_conf

    def _mrz_from_variants(self, images, reader, np, Image, ImageOps):
        """Last chance for angled photos: straighten the page, then read the whole page and its bottom band."""
        from .. import preprocess
        for raw in images:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
            for arr in preprocess.variants(np.array(img)):
                fixed = Image.fromarray(arr)
                for frac in (1.0, 0.4):
                    h = fixed.height
                    part = fixed.crop((0, int(h * (1 - frac)), fixed.width, h))
                    size = upscaled_size(part.width, part.height, 1800)
                    if size:
                        part = part.resize(size, Image.LANCZOS)
                    texts, scores = [], []
                    for res in reader.predict(np.array(part)):
                        d = _result_dict(res)
                        texts += [str(t) for t in d.get("rec_texts", [])]
                        scores += [float(x) for x in d.get("rec_scores", [])]
                    found = find_mrz_lines(texts)
                    if found:
                        return found, _mrz_score(found, texts, scores)
        return None, None

    # -- extraction --------------------------------------------------------------------
    def extract(self, images: list[bytes], doc_type_hint: str | None, deep: bool = True) -> EngineOutput:
        """deep=False leaves out the slow last-chance searches (bottom band, straightened page); mrz_retries runs them later.
        "auto" uses this to let the second pair of readers try first: they are quicker at finding an MRZ this reader missed."""
        try:
            import numpy as np  # noqa: WPS433
            from PIL import Image, ImageOps  # noqa: WPS433
        except ImportError as exc:
            raise EngineUnavailable(f"Missing Python dependency: {exc.name}") from exc

        with self._infer:
            return self._extract(images, np, Image, ImageOps, deep)

    def page_text(self, images: list[bytes], langs) -> list[dict]:
        """The text lines of the pages, read in these languages only, with no MRZ search: for a document whose MRZ is
        already read from its strip. [] when the shared reader is not available."""
        import numpy as np  # noqa: WPS433
        from PIL import Image, ImageOps  # noqa: WPS433
        shared = self._shared_reader()
        if shared is None:
            return []
        lines: list[dict] = []
        geo = _STRIP_PAGE.get()
        with self._infer, config.page_langs(langs):
            for index, raw in enumerate(images):
                array = self._array(raw, np, Image, ImageOps)
                if geo and geo["key"] == _raw_key(raw) and config.arabic_page_crop():
                    crop, back = _data_page(array, geo)
                    if crop is not None:
                        # the data page alone, straight: the photo around it is not searched for text
                        page_lines = shared[0].read(crop, index)
                        for line in page_lines:
                            line["box"] = [list(back(x, y)) for x, y in line["box"]]
                        lines += page_lines
                        continue
                page_lines, _ = shared[0].read_upright(array, index, np)
                lines += page_lines
        return lines

    def mrz_strip(self, images: list[bytes]) -> tuple[list[str] | None, float | None]:
        """Only the MRZ: about a second and a half instead of reading the whole page; used when the MRZ is all the answer
        needs. First the lowest long rows of text found on a small copy of the page, straightened and read whole (works on
        photos at a slant, upside down or on their side). Then, if that missed, the strip found by its shape: enlarged and
        read like a page, and its rows cut out and read whole. The best reading is kept. (None, None) when nothing is read."""
        from PIL import Image  # noqa: WPS433
        from ..mrz import check_score
        from .mrz_band import find_bands
        _STRIP_PAGE.set(None)
        _ROWS_SAW_MRZ.set(False)
        with timing.step("paddle.mrzRowsFound"):
            best = self._mrz_rows_by_detector(images)
        best_score = check_score(best[0]) if best[0] else (-2, False)
        if best_score[1]:
            return best
        if config.time_left() < config.page_read_seconds():
            # the strip found by its shape costs 2 to 3 s and seldom finds what the rows missed: with the answer due soon,
            # that time goes to reading the page instead (a card front has no MRZ at all)
            with timing.step("stripRows.shapeSearchSkipped"):
                pass
            return best
        for raw in images:                                   # the strip found by its shape: the rows method missed it
            try:
                bands = find_bands(Image.open(io.BytesIO(raw)).convert("L"), limit=2)
            except Exception:  # noqa: BLE001 - no strip found: the whole page is read instead
                continue
            for band in bands:
                if band.quarter:
                    continue
                got = self.read_region(raw, list(band.box), enlarge=2.0)
                texts, scores = [t for t, _ in got], [sc for _, sc in got]
                found = find_mrz_lines(texts)
                if found and check_score(found) > best_score:
                    best, best_score = (found, _mrz_score(found, texts, scores)), check_score(found)
                if best_score[1]:
                    return best
                with timing.step("paddle.mrzRows"):
                    rows = self._read_band_rows(band)
                for texts, scores in rows:
                    found = find_mrz_lines(texts)
                    if found and check_score(found) > best_score:
                        best, best_score = (found, _mrz_score(found, texts, scores)), check_score(found)
                    if best_score[1]:
                        return best
        return best

    def _mrz_rows_by_detector(self, images: list[bytes], side: int = 1024) -> tuple[list[str] | None, float | None]:
        """The MRZ rows found by the text finder on a small copy of the page (about four times faster than the full-size
        read), then cut out of the full-size photo, straightened and read whole: the lowest long rows of text are the MRZ.
        A photo taken at a slant is measured from its own text boxes and straightened, so the pieces of one printed line
        join up. Each row is stretched sideways before reading: a long run of '<' read at its printed width loses
        fillers (two alike characters in a row merge). Upside down and sideways photos are tried too. Where a page
        gives no answer, a count-only marker says why (no text, no long rows, rows read but no MRZ)."""
        import numpy as np  # noqa: WPS433
        from PIL import Image, ImageOps  # noqa: WPS433
        from ..mrz import check_score
        shared = self._shared_reader()
        rec = shared[0].recognisers.get("en") if shared is not None else None
        if rec is None:
            _marker("stripRows.noReader")
            return None, None
        best, best_score = (None, None), (-2, False)
        spent = {"detect": 0.0, "read": 0.0}             # what each stage cost on this upload: the next one costs about as much
        for raw in images:
            page = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
            for turn in (0, 90):
                if turn:
                    if not _fits(spent["detect"] + spent["read"]):
                        return best
                    page = page.rotate(90, expand=True)
                scale = min(1.0, side / max(page.size))
                small = page.resize((max(64, int(page.width * scale)), max(64, int(page.height * scale)))) if scale < 1 else page
                started = time.monotonic()
                with self._infer, timing.step("stripRows.detect"):
                    polys = []
                    for res in shared[0].detector.predict(np.array(small)):
                        polys += [np.asarray(p, dtype=np.float32) / scale for p in _result_dict(res).get("dt_polys", [])]
                spent["detect"] = time.monotonic() - started
                tilt, rows, sideways = _text_rows(polys)
                if not rows:
                    if sideways and not turn:
                        continue                                    # mostly upright boxes missing: the page lies on its side
                    _marker("stripRows.noText")
                    break
                long_rows = _mrz_candidates(rows)
                if not long_rows:
                    if sideways and not turn:
                        continue
                    _marker("stripRows.noLongRows")
                    break
                arr = np.asarray(page)
                crops = _straight_rows(arr, long_rows, tilt)
                found, texts, any_like = None, [], False
                for flip in (False, True):
                    batch = [c[::-1, ::-1] for c in reversed(crops)] if flip else crops
                    order = list(reversed(long_rows)) if flip else long_rows
                    if flip and not _fits(spent["read"]):
                        return best
                    started = time.monotonic()
                    with self._infer, timing.step("stripRows.read"):
                        results = list(rec.predict(batch))
                    spent["read"] = time.monotonic() - started
                    texts, scores = [], []
                    for res in results:
                        d = _result_dict(res)
                        text = d.get("rec_text", "")
                        texts.append(str(text[0] if isinstance(text, (list, tuple)) and text else text).replace(" ", ""))
                        sc = d.get("rec_score")
                        scores.append(float((sc[0] if isinstance(sc, (list, tuple)) and sc else sc) or 0.0))
                    any_like = any_like or any(_mrz_like(t) for t in texts)
                    if any_like:
                        _ROWS_SAW_MRZ.set(True)
                    got = find_mrz_lines(texts)
                    if got and check_score(got) > best_score:
                        best, best_score = (got, _mrz_score(got, texts, scores)), check_score(got)
                        found = got
                    if best_score[1]:
                        _remember_page(raw, turn, flip, tilt, [r for r, t in zip(order, texts) if _mrz_like(t)])
                        return best
                if not any_like:
                    _marker("stripRows.notMrz")         # nothing read looks like an MRZ line: no second reader for it
                    break
                # the second reader: Tesseract's OCR-B model on the same straight rows at printed width
                if not _fits(_TESSERACT_ROWS_SECONDS):
                    return best
                got, flip = _tesseract_rows(_straight_rows(arr, long_rows, tilt, height=40, stretch=1.0))
                if got and check_score(got) > best_score:
                    best, best_score = (got, 0.5), check_score(got)
                    found = got
                if best_score[1]:
                    _marker("stripRows.secondReader")
                    order = list(reversed(long_rows)) if flip else long_rows
                    _remember_page(raw, turn, flip, tilt, order[-len(got):])        # the MRZ is the foot of the page
                    return best
                if found is None:
                    mrz_like = any(_mrz_like(t) for t in texts)
                    _marker("stripRows.mrzUnread" if mrz_like else "stripRows.notMrz")
                break
        return best

    def _read_band_rows(self, band) -> list[tuple[list[str], list[float]]]:
        """The strip's text rows, each cut out and read whole by the English recogniser: [(texts, scores)] as the strip
        lies and turned half round (a strip found upside down)."""
        import numpy as np  # noqa: WPS433
        from PIL import Image  # noqa: WPS433
        shared = self._shared_reader()
        rec = shared[0].recognisers.get("en") if shared is not None else None
        if rec is None or band.image is None:
            return []
        grey = np.asarray(band.image.convert("L"), dtype=np.float32)
        if grey.shape[0] < 10 or grey.shape[1] < 100:
            return []
        ink = grey < (grey.mean() - 0.5 * grey.std())
        profile = ink.sum(axis=1)
        on = profile > 0.04 * grey.shape[1]
        runs, start = [], None
        for y, v in enumerate(list(on) + [False]):
            if v and start is None:
                start = y
            elif not v and start is not None:
                runs.append((start, y))
                start = None
        if not runs:
            return []
        tallest = max(b - a for a, b in runs)
        runs = [r for r in runs if r[1] - r[0] >= 0.4 * tallest][:3]
        out = []
        for flip in (False, True):
            crops = []
            for a, b in runs:
                pad = max(2, (b - a) // 3)
                row = Image.fromarray(grey[max(0, a - pad):min(grey.shape[0], b + pad)].astype("uint8")).convert("RGB")
                if flip:
                    row = row.rotate(180)
                scale = 48 / max(1, row.height)
                row = row.resize((max(8, int(row.width * scale)), 48), Image.LANCZOS)
                crops.append(np.array(row))
            if flip:
                crops.reverse()                                  # turned half round, the last row is the first
            with self._infer:
                results = list(rec.predict(crops))
            texts, scores = [], []
            for res in results:
                d = _result_dict(res)
                text = d.get("rec_text", "")
                texts.append(str(text[0] if isinstance(text, (list, tuple)) and text else text).replace(" ", ""))
                sc = d.get("rec_score")
                scores.append(float((sc[0] if isinstance(sc, (list, tuple)) and sc else sc) or 0.0))
            out.append((texts, scores))
        return out

    def read_region(self, image: bytes, box: list[float], enlarge: float = 3.0, lang: str = "en") -> list[tuple[str, float]]:
        """Read one small part of a page again, enlarged. A single printed letter (the sex on a card) is often too small for
        the text finder on the whole page; on its own, enlarged, it is found. Returns (text, score) for what was read there.
        lang "ar": with the Arabic recogniser, the pieces of one line in reading order (right to left)."""
        import numpy as np  # noqa: WPS433
        from PIL import Image, ImageOps  # noqa: WPS433
        shared = self._shared_reader()
        if shared is None:
            return []
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(image))).convert("RGB")
        x0, y0, x1, y1 = (int(round(v)) for v in box)
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return []
        part = img.crop((x0, y0, x1, y1))
        part = part.resize((max(1, int(part.width * enlarge)), max(1, int(part.height * enlarge))), Image.LANCZOS)
        page = Image.new("RGB", (part.width + 80, part.height + 80), "white")       # room round it, as on a page
        page.paste(part, (40, 40))
        rec = shared[0].recognisers.get(lang)
        if rec is None:
            return []
        cap = capture_probs(rec) if lang == "ar" and config.arabic_lexicon_decoding() else None
        self.last_probs = []
        with self._infer, timing.step("paddle.lookAgain"):
            kept, crops = shared[0]._detect(np.array(page))
            if not crops:
                return []
            if cap is not None:
                cap.last = None
            results = list(rec.predict(crops))
            batch = getattr(cap, "last", None) if cap is not None else None
        out = []
        for i, (poly, res) in enumerate(zip(kept, results)):
            d = _result_dict(res)
            text, score = d.get("rec_text", ""), d.get("rec_score")
            text = str(text[0] if isinstance(text, (list, tuple)) and text else text).strip()
            score = score[0] if isinstance(score, (list, tuple)) and score else score
            if text:
                out.append((text, float(score or 0.0), -min(float(p[0]) for p in poly) if lang == "ar" else 0.0,
                            batch[i] if batch is not None and getattr(batch, "ndim", 0) == 3 and i < len(batch) else None))
        if lang == "ar":
            out.sort(key=lambda t: t[2])            # right to left
        # the recogniser's per-slice probabilities of each piece, in the same order, with its characters (app/ctc.py)
        chars = list(getattr(cap, "character", []) or []) if cap is not None else []
        # The probabilities run left to right across the line. Whether the decoder then reversed the text (Arabic is
        # written right to left) is seen by comparing its text with the probabilities' own reading.
        self.last_probs = [(p, chars, _flipped(p, chars, t)) if p is not None and chars else None for t, _, _, p in out]
        return [(t, sc) for t, sc, _, _ in out]

    def mrz_retries(self, images: list[bytes], straighten: bool = True) -> tuple[list[str] | None, float | None]:
        """The last-chance MRZ searches on their own, for a page already read with deep=False. straighten=False leaves out
        the slowest one (the page straightened and read again several ways), for a page that shows no trace of an MRZ."""
        import numpy as np  # noqa: WPS433
        from PIL import Image, ImageOps  # noqa: WPS433
        if "en" not in self.langs:
            return None, None
        with self._infer:
            reader = self._reader("en")
            mrz, conf = self._mrz_from_bottom_band(images, reader, np, Image, ImageOps)
            if not mrz and straighten:
                mrz, conf = self._mrz_from_variants(images, reader, np, Image, ImageOps)
            return mrz, conf

    def _extract(self, images, np, Image, ImageOps, deep: bool = True) -> EngineOutput:
        given = images
        lines: list[dict] | None = None
        readers: dict = {}
        shared = self._shared_reader()
        if shared is not None:
            # the pages are decoded first: a broken image file fails its own upload (invalid_image), and is never taken for
            # a fault of the shared reader, which would switch every later upload to the slower path
            arrays = [self._array(raw, np, Image, ImageOps) for raw in images]
            try:
                lines = []
                images = list(images)
                for index, array in enumerate(arrays):
                    page_lines, read_as = shared[0].read_upright(array, index, np)
                    lines += page_lines
                    if read_as is not array:                  # photographed sideways: later steps work on the upright page
                        buffer = io.BytesIO()
                        Image.fromarray(read_as).save(buffer, format="PNG", compress_level=1)
                        images[index] = buffer.getvalue()
                used_models = shared[1]                       # the per-language pipelines load only if the MRZ search needs one
            except Exception as exc:  # noqa: BLE001 - the faster path must never cost a reading
                log.error("shared text detection failed (%s); using one pipeline per language from now on", type(exc).__name__)
                self._shared_off, lines, shared = True, None, None
        if lines is None:
            readers = {lang: self._reader(lang) for lang in self.langs}
            used_models = dict(self._used_models)             # the models that read THIS document
            lines = []
            for index, raw in enumerate(images):
                lines += self._read_per_language(self._array(raw, np, Image, ImageOps), index, readers)

        if shared is None:      # the shared reader turns sideways pages itself, cheaply; here each way is read and compared
            images, lines = self._turn_upright(list(images), lines, lambda array, index: self._read_per_language(
                array, index, readers), np, Image, ImageOps)
        out = self._finish(images, lines, readers, used_models, np, Image, ImageOps, deep)
        if any(a is not b for a, b in zip(images, given)):
            out.upright_images = list(images)
            (out.fields or {}).pop("mrzLineBoxes", None)      # positions on the turned page do not fit the stored upload
        return out

    @staticmethod
    def _array(raw: bytes, np, Image, ImageOps):
        return np.array(ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB"))

    @staticmethod
    def _sideways(lines: list[dict]) -> bool:
        """True when most of the text on a page runs up or down it: the photo was taken with the document turned a quarter."""
        tall = wide = 0.0
        for l in lines:
            box = l.get("box") or []
            if len(box) != 4:
                continue
            w = max(p[0] for p in box) - min(p[0] for p in box)
            h = max(p[1] for p in box) - min(p[1] for p in box)
            if max(w, h) >= 3 * max(1, min(w, h)):            # only boxes shaped like a line of text say anything
                if h > w:
                    tall += h
                else:
                    wide += w
        return tall > 1.5 * wide and tall > 0

    @staticmethod
    def _page_quality(lines: list[dict]) -> tuple:
        """How well a page was read: an MRZ with every check digit passing first, then check digits, then confident text."""
        mrz = find_mrz_lines([l["text"] for l in lines])
        passing, perfect = check_score(mrz)
        good = sum(len(l["text"]) for l in lines if (l["score"] or 0) >= 0.9)
        return (perfect, passing, good)

    def _turn_upright(self, images: list[bytes], lines: list[dict], read, np, Image, ImageOps) -> tuple[list[bytes], list[dict]]:
        """Phone photos are often taken with the passport turned a quarter and carry no orientation tag. Text read sideways
        comes out one line right and the next wrong. When a page's text runs up the page, read it turned each way and keep
        the better reading; everything after this (MRZ searches, printed-text fields) then works on the upright page."""
        for index, raw in enumerate(images):
            mine = [l for l in lines if l["image"] == index]
            if not self._sideways(mine):
                continue
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
            best, best_quality, best_img = mine, self._page_quality(mine), None
            for angle in (90, 270):
                turned = img.rotate(angle, expand=True)
                try:
                    candidate = read(np.array(turned), index)
                except Exception as exc:  # noqa: BLE001 - a failed extra look must not lose the first reading
                    log.error("reading the turned page failed (%s)", type(exc).__name__)
                    continue
                quality = self._page_quality(candidate)
                if quality > best_quality:
                    best, best_quality, best_img = candidate, quality, turned
                if quality[0]:
                    break
            if best_img is not None:
                buffer = io.BytesIO()
                best_img.save(buffer, format="PNG")
                images[index] = buffer.getvalue()
                lines = [l for l in lines if l["image"] != index] + best
        return images, lines

    def _read_per_language(self, array, index: int, readers: dict) -> list[dict]:
        """The usual path: one PaddleOCR pipeline per language, each finding and reading the text of the page."""
        lines: list[dict] = []
        for lang, reader in readers.items():
            for res in reader.predict(array):
                data = _result_dict(res)
                texts = data.get("rec_texts", [])
                scores = data.get("rec_scores", [])
                boxes = data.get("rec_polys", data.get("dt_polys", []))
                for i, text in enumerate(texts):
                    if not str(text).strip():
                        continue
                    box = boxes[i] if i < len(boxes) else []
                    lines.append({
                        "image": index,
                        "lang": lang,
                        "text": str(text),
                        "normalizedText": to_ascii_digits(str(text)),
                        "script": script_of(str(text)),
                        "score": round(float(scores[i]), 4) if i < len(scores) else None,
                        "box": [[int(x), int(y)] for x, y in (box.tolist() if hasattr(box, "tolist") else box)],
                    })
        return lines

    def _finish(self, images, lines: list[dict], readers: dict, used_models: dict, np, Image, ImageOps,
                deep: bool = True) -> EngineOutput:
        """Find the MRZ among the lines (with a second and third look at the page when it is not there), drop duplicate
        readings of one box, and build the result."""
        mrz = find_mrz_lines([l["text"] for l in lines if l["lang"] == "en"]) or \
            find_mrz_lines([l["text"] for l in lines])
        mrz_conf = None
        if mrz:
            mrz_conf = _mrz_score(mrz, [l["text"] for l in lines], [l["score"] or 0 for l in lines])
        on_page = bool(mrz)
        cut = False
        if not check_score(mrz)[1]:
            try:        # an MRZ that runs out of the photo: nothing more can be read, so no second or third look
                from ..mrz import cut_off
                cut = cut_off(lines, [(im.shape[1], im.shape[0]) if hasattr(im, "shape") else
                                      ImageOps.exif_transpose(Image.open(io.BytesIO(im))).size for im in images])
            except Exception:  # noqa: BLE001
                cut = False
        if "en" in self.langs and not check_score(mrz)[1] and not cut:
            # nothing found, or a reading with a failing check digit: read the strip around the MRZ again, enlarged
            with timing.step("paddle.loadSecondReader"):
                en_reader = readers.get("en") or self._reader("en")
            with timing.step("paddle.mrzStripAgain"):
                again, again_conf = self._mrz_around_anchor(images, lines, en_reader, np, Image, ImageOps)
            if again and check_score(again)[1]:        # only a reading whose every check digit passes replaces what was read
                mrz, mrz_conf = again, again_conf
        if deep and "en" in self.langs and not on_page and not check_score(mrz)[1] and not cut:
            en_reader = readers.get("en") or self._reader("en")
            band, band_conf = self._mrz_from_bottom_band(images, en_reader, np, Image, ImageOps)
            if band and check_score(band)[0] > check_score(mrz)[0]:
                mrz, mrz_conf = band, band_conf
            if not mrz:
                mrz, mrz_conf = self._mrz_from_variants(images, en_reader, np, Image, ImageOps)
        # every language reader reads every box; keep the best reading per box (per image)
        lines = [l for i in range(len(images)) for l in dedupe_overlapping([x for x in lines if x["image"] == i])]
        scores = [l["score"] for l in lines if l["score"] is not None]
        fields = {"textLines": lines, "models": used_models}
        boxes = _mrz_line_boxes(mrz, lines)
        if boxes:
            fields["mrzLineBoxes"] = boxes
        return EngineOutput(
            engine=self.name,
            mrz_lines=mrz,
            mrz_confidence=mrz_conf,
            fields=fields,
            confidence=round(sum(scores) / len(scores), 4) if scores else None,
        )


_ROWS_SAW_MRZ: contextvars.ContextVar = contextvars.ContextVar("rows_saw_mrz", default=False)


def rows_saw_mrz() -> bool:
    """Whether this request's MRZ row reader saw any MRZ-like text (30 or more characters with "<"): when it saw none, the
    page has no MRZ to search for (a card front), and the slow whole-page MRZ searches are not worth their time."""
    return _ROWS_SAW_MRZ.get()


_TESSERACT_ROWS_SECONDS = 0.5        # Tesseract on the MRZ rows: 0.2 to 0.7 s measured on one core
_ANSWER_RESERVE_SECONDS = 0.3        # left for turning the reading into the answer


def _fits(cost: float) -> bool:
    """Whether a further step of the strip read, expected to take `cost` seconds, ends before the answer is due. When it
    does not, the strip read stops with what it has and a count-only marker says so (F-12: the deadline is a hard limit)."""
    if config.time_left() >= cost + _ANSWER_RESERVE_SECONDS:
        return True
    _marker("stripRows.deadline")
    return False


def _marker(name: str) -> None:
    """A count-only note in the request's timings (no text from the document): why a step gave no answer."""
    with timing.step(name):
        pass


def _text_rows(polys) -> tuple[float, list[dict], bool]:
    """Printed rows from the text finder's boxes: (the page's slant in degrees, rows, most boxes stand on end).

    The slant is the length-weighted mean angle of the long boxes. Each box centre is then measured along the text (u)
    and across it (v) as if the page were straight, and boxes on the same line (v within 0.6 of a box height) are joined:
    the text finder often cuts a 44-character MRZ line in two."""
    import math  # noqa: WPS433
    import numpy as np  # noqa: WPS433
    pieces, tall = [], 0
    for p in polys:
        if len(p) < 4:
            continue
        tl, tr, bl = p[0], p[1], p[3]
        length, height = float(np.hypot(*(tr - tl))), float(np.hypot(*(bl - tl)))
        if length < height:
            tall += 1
            continue
        pieces.append({"c": p[:4].mean(axis=0), "ln": length, "h": max(1.0, height),
                       "ang": math.degrees(math.atan2(float(tr[1] - tl[1]), float(tr[0] - tl[0])))})
    sideways = tall > len(pieces)
    if not pieces:
        return 0.0, [], sideways
    flat = [x for x in pieces if x["ln"] >= 3 * x["h"]]
    tilt = float(np.average([x["ang"] for x in flat], weights=[x["ln"] for x in flat])) if flat else 0.0
    a = math.radians(tilt)
    ca, sa = math.cos(a), math.sin(a)
    rows: list[dict] = []
    for x in sorted(pieces, key=lambda x: -x["c"][0] * sa + x["c"][1] * ca):
        u, v = float(x["c"][0] * ca + x["c"][1] * sa), float(-x["c"][0] * sa + x["c"][1] * ca)
        for r in rows:
            if abs(r["v"] - v) <= 0.6 * max(r["h"], x["h"]):
                r["u0"], r["u1"] = min(r["u0"], u - x["ln"] / 2), max(r["u1"], u + x["ln"] / 2)
                r["h"], r["v"] = max(r["h"], x["h"]), (r["v"] + v) / 2
                break
        else:
            rows.append({"v": v, "h": x["h"], "u0": u - x["ln"] / 2, "u1": u + x["ln"] / 2})
    return tilt, rows, sideways


def _straight_rows(page, rows: list[dict], tilt: float, height: int = 48, stretch: float = 1.6) -> list:
    """Each row cut out of the full-size page turned straight, scaled to the recogniser's height and stretched sideways."""
    import math  # noqa: WPS433
    import cv2  # noqa: WPS433
    a = math.radians(tilt)
    ca, sa = math.cos(a), math.sin(a)
    crops = []
    for r in rows:
        length, tall = r["u1"] - r["u0"] + 0.5 * r["h"], 1.5 * r["h"]
        um = (r["u0"] + r["u1"]) / 2
        cx, cy = um * ca - r["v"] * sa, um * sa + r["v"] * ca
        m = cv2.getRotationMatrix2D((cx, cy), tilt, 1.0)
        m[0, 2] += length / 2 - cx
        m[1, 2] += tall / 2 - cy
        crop = cv2.warpAffine(page, m, (max(8, int(length)), max(8, int(tall))), flags=cv2.INTER_CUBIC,
                              borderMode=cv2.BORDER_REPLICATE)
        ratio = height / crop.shape[0]
        crops.append(cv2.resize(crop, (max(8, int(crop.shape[1] * ratio * stretch)), height), interpolation=cv2.INTER_AREA))
    return crops


_STRIP_PAGE: contextvars.ContextVar = contextvars.ContextVar("strip_page", default=None)


def _raw_key(raw: bytes) -> tuple:
    return len(raw), hash(raw[:4096]), hash(raw[-4096:])


def _mrz_like(text: str) -> bool:
    return len(text) >= 30 and "<" in text


def _remember_page(raw: bytes, turn: int, flip: bool, tilt: float, rows: list[dict]) -> None:
    """Where the MRZ was found on this photo, so the page's printed details can be read from the data page alone."""
    if rows:
        _STRIP_PAGE.set({"key": _raw_key(raw), "turn": turn, "flip": flip, "tilt": tilt, "rows": rows})


def _mrz_candidates(rows: list[dict]) -> list[dict]:
    """The rows that may be MRZ lines: long and thin (at least 12 times longer than high, at least half the widest row),
    the lowest four and the highest three, top to bottom. A photo taken upside down has its MRZ at the top."""
    if not rows:
        return []
    widest = max(r["u1"] - r["u0"] for r in rows)
    long_rows = sorted((r for r in rows if r["u1"] - r["u0"] >= 0.5 * widest and r["u1"] - r["u0"] >= 12 * r["h"]),
                       key=lambda r: r["v"])
    if len(long_rows) > 7:
        long_rows = long_rows[:3] + long_rows[-4:]
    return long_rows


def _tesseract_rows(crops: list) -> tuple[list[str] | None, bool]:
    """The rows stacked and read by the Tesseract MRZ reader (OCR-B), as they lie and turned half round: (lines, turned)."""
    import numpy as np  # noqa: WPS433
    from PIL import Image  # noqa: WPS433
    from ..mrz import check_score
    try:
        from . import get_engine_by_name
        from .tesseract_mrz import TesseractMrzEngine
        tess = get_engine_by_name(TesseractMrzEngine.name)
        pytesseract, _, ImageOps = tess._deps()
        _, read_strip = tess._reader(pytesseract, ImageOps)
    except Exception:  # noqa: BLE001 - no second reader here
        return None, False
    if not crops:
        return None, False
    best: tuple[list[str] | None, bool] = (None, False)
    for flip in (False, True):
        batch = [c[::-1, ::-1] for c in reversed(crops)] if flip else crops
        width = max(c.shape[1] for c in batch)
        stack = np.vstack([np.pad(c, ((6, 6), (0, width - c.shape[1]), (0, 0)), constant_values=255) for c in batch])
        try:
            with timing.step("paddle.stripTesseract"):
                got = read_strip(Image.fromarray(stack).convert("L"))
        except Exception:  # noqa: BLE001
            got = None
        if got and (best[0] is None or check_score(got) > check_score(best[0])):
            best = (got, flip)
        if best[0] and check_score(best[0])[1]:
            break
    return best


def _data_page(array, geo: dict, most: float = 1400.0):
    """The passport's data page cut out of the photo straight, from where its MRZ was found: an ICAO 9303 passport page is
    125 x 88 mm with the 111.76 mm MRZ along its foot, so the page is the MRZ's length across (with a margin) and about
    0.85 of it above. Returns (the page, a function taking a point on the page back to the photo), or (None, None)."""
    import math  # noqa: WPS433
    import cv2  # noqa: WPS433
    import numpy as np  # noqa: WPS433
    rows = geo["rows"]
    u0, u1 = min(r["u0"] for r in rows), max(r["u1"] for r in rows)
    top, foot = min(r["v"] - r["h"] / 2 for r in rows), max(r["v"] + r["h"] / 2 for r in rows)
    length = u1 - u0
    if length < 100:
        return None, None
    h0, w0 = array.shape[:2]
    turned = np.ascontiguousarray(np.rot90(array, 1)) if geo["turn"] else array
    umin, umax = u0 - 0.12 * length, u1 + 0.12 * length
    if geo["flip"]:                         # upside down: the page lies below its MRZ in the photo
        vmin, vmax = top - 0.1 * length, foot + 0.85 * length
    else:
        vmin, vmax = top - 0.85 * length, foot + 0.1 * length
    s = min(1.0, most / length)
    wc, hc = max(8, int((umax - umin) * s)), max(8, int((vmax - vmin) * s))
    a = math.radians(geo["tilt"])
    ca, sa = math.cos(a), math.sin(a)
    m = np.float32([[ca / s, -sa / s, umin * ca - vmin * sa], [sa / s, ca / s, umin * sa + vmin * ca]])
    crop = cv2.warpAffine(turned, m, (wc, hc), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    if geo["flip"]:
        crop = np.ascontiguousarray(crop[::-1, ::-1])

    def back(x: float, y: float) -> tuple[int, int]:
        if geo["flip"]:
            x, y = wc - 1 - x, hc - 1 - y
        x1 = m[0, 0] * x + m[0, 1] * y + m[0, 2]
        y1 = m[1, 0] * x + m[1, 1] * y + m[1, 2]
        if geo["turn"]:
            x1, y1 = w0 - 1 - y1, x1
        return int(round(float(x1))), int(round(float(y1)))

    return crop, back
