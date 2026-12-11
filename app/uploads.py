"""Checks on uploaded images before any decoding or OCR happens."""
from __future__ import annotations

import io

from fastapi import HTTPException

from . import config

_MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG\r\n\x1a\n"}
_FORMATS = ("JPEG", "PNG", "WEBP")


def _sniff(data: bytes) -> str | None:
    """The image type the bytes are, whatever the file is called: JPEG, PNG or WebP (RIFF....WEBP)."""
    found = next((t for t, magic in _MAGIC.items() if data.startswith(magic)), None)
    if found is None and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        found = "image/webp"
    return found


class UploadError(HTTPException):
    """A refused upload: its code, and the message in English and Arabic (messages.en, messages.ar) for the applicant."""

    def __init__(self, status: int, code: str, message: str) -> None:
        from .messages_ar import UPLOAD
        detail: dict[str, object] = {"code": code, "message": message}
        if code in UPLOAD:
            detail["messages"] = {"en": message, "ar": UPLOAD[code]}
        super().__init__(status_code=status, detail=detail)


def validate_image(data: bytes, claimed_type: str | None) -> tuple[int, int]:
    """Return (width, height) or raise UploadError with a specific code."""
    from PIL import Image  # imported late: keeps module import cheap

    if len(data) > config.max_bytes():
        raise UploadError(413, "too_large", f"Image exceeds {config.max_bytes() // (1024 * 1024)} MB")
    # The label sent by a browser or chat app is often wrong (a JPEG named .png, "image/jpg", no label at all), so the bytes
    # decide. Only real JPEG, PNG or WebP content gets through, and Pillow checks the format again below.
    sniffed = _sniff(data)
    if sniffed is None:
        if claimed_type in (*_MAGIC, "image/webp"):
            raise UploadError(415, "type_mismatch", "The file content is not the image type it claims to be")
        raise UploadError(415, "bad_type", "This file type is not accepted. Upload a photo (JPEG, PNG or WebP) or a PDF.")
    try:
        with Image.open(io.BytesIO(data)) as img:     # reads the header only, does not decode pixels
            width, height = img.size
            fmt = img.format
    except Image.DecompressionBombError:
        raise UploadError(413, "image_too_many_pixels", "The image is too large to process") from None
    except Exception:  # noqa: BLE001 - corrupt, truncated or not an image
        raise UploadError(422, "invalid_image", "The file could not be opened as an image") from None
    if fmt not in _FORMATS:
        raise UploadError(415, "type_mismatch", "The file content is not a JPEG, PNG or WebP image")
    if width * height > config.max_pixels():
        raise UploadError(413, "image_too_many_pixels",
                          f"The image has {width * height // 1_000_000} megapixels; the limit is {config.max_pixels() // 1_000_000}")
    if fmt != "JPEG" and width * height > config.max_lossless_pixels():
        # A JPEG is decoded at a reduced scale; a PNG or WebP can only be decoded whole, at 4 bytes a pixel, however few
        # bytes the file has. A page photo or scan needs far fewer pixels than the JPEG cap allows.
        raise UploadError(413, "image_too_many_pixels",
                          f"The image has {width * height // 1_000_000} megapixels; the limit for PNG and WebP is "
                          f"{config.max_lossless_pixels() // 1_000_000}")
    if max(width, height) > config.max_aspect() * min(width, height):
        raise UploadError(422, "image_bad_aspect", "The image is too long and narrow; upload a photo of the whole page")
    if min(width, height) < config.min_side():
        raise UploadError(422, "image_too_small", f"The image is too small ({width}x{height}); use a photo of at least "
                                                  f"{config.min_side()} pixels on each side")
    return width, height


def scan_for_malware(data: bytes) -> None:
    """Check one upload with the configured malware scanner before anything decodes it. Clean goes on; infected is refused
    (422); a scanner that cannot answer refuses the upload (503): an upload that could not be scanned is not let through.

    UPLOAD_SCAN_SOCKET (preferred): the clamd socket, a path (/run/clamd/clamd.sock) or host:port. The bytes are streamed to
    the daemon (INSTREAM); no file is written and no other account can read the upload.
    UPLOAD_SCAN_COMMAND: a scanner program, for example "clamdscan --no-summary"; exit code 0 clean, 1 infected. The upload
    is written to a private folder (UPLOAD_SCAN_DIR, default the temp folder) as a file readable by the service's group only
    (0640), and its path is added to the command; no shell is involved. Put the scanner's account in that group.
    Neither set: no scan."""
    from . import audit
    sock = config.upload_scan_socket()
    if sock:
        verdict = _clamd_instream(sock, data)
    elif config.upload_scan_command():
        verdict = _scan_command(data)
    else:
        return
    if verdict == "infected":
        audit.event("upload_malware_found", bytes=len(data))
        raise UploadError(422, "malware_detected", "The file was rejected by the malware scanner")
    if verdict != "clean":
        audit.event("upload_scan_unavailable", error=verdict[:60])
        raise UploadError(503, "scan_unavailable", "The file could not be checked for malware; try again shortly")


def _clamd_instream(address: str, data: bytes) -> str:
    """clean, infected, or a short reason the scan did not complete."""
    import socket
    import struct
    try:
        if address.startswith("/"):
            if not hasattr(socket, "AF_UNIX"):     # Windows: give clamd as host:port; the upload is refused, never let by
                return "socket:no_unix_sockets"
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            target: "str | tuple[str, int]" = address
        else:
            host, _, port = address.rpartition(":")
            conn = socket.socket(socket.AF_INET6 if ":" in host.strip("[]") else socket.AF_INET, socket.SOCK_STREAM)
            target = (host.strip("[]"), int(port))
        with conn:
            conn.settimeout(config.upload_scan_seconds())
            conn.connect(target)
            conn.sendall(b"zINSTREAM\0")
            for i in range(0, len(data), 64 * 1024):
                chunk = data[i:i + 64 * 1024]
                conn.sendall(struct.pack(">I", len(chunk)) + chunk)
            conn.sendall(struct.pack(">I", 0))
            reply = b""
            while not reply.endswith(b"\0") and len(reply) < 4096:
                part = conn.recv(4096)
                if not part:
                    break
                reply += part
    except (OSError, ValueError) as exc:
        return f"socket:{type(exc).__name__}"
    text = reply.rstrip(b"\0").decode("utf-8", "replace")
    if text.endswith(" OK"):
        return "clean"
    if text.endswith(" FOUND"):
        return "infected"
    return "scanner_error"


def _scan_command(data: bytes) -> str:
    import os
    import shlex
    import subprocess
    import tempfile
    folder = config.upload_scan_dir() or None
    fd, path = tempfile.mkstemp(prefix="visa-ocr-scan-", dir=folder)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(path, 0o640)                      # the scanner reads it through the group; no other account can
        try:
            code = subprocess.run([*shlex.split(config.upload_scan_command(), posix=os.name != "nt"), path], capture_output=True,
                                  timeout=config.upload_scan_seconds()).returncode
        except (OSError, subprocess.SubprocessError) as exc:
            return f"command:{type(exc).__name__}"
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return {0: "clean", 1: "infected"}.get(code, f"exit:{code}")


def upscaled_size(width: int, height: int, target_width: int) -> tuple[int, int] | None:
    """Size for enlarging an image to target_width, or None when the result would exceed the pixel cap."""
    if width >= target_width or width <= 0:
        return None
    new_h = max(1, int(height * target_width / width))
    return (target_width, new_h) if target_width * new_h <= config.max_pixels() else None


def enlarge_small(data: bytes, below: int = 1300, to: int = 1800) -> bytes:
    """A page whose longest side is under `below` pixels, enlarged so its longest side is `to`. On a small page the MRZ
    letters are a few pixels high, and the readers drop thin letters (the I of HERZI read as Z or lost): enlarged first,
    they read them. Anything else, or anything that cannot be decoded, is returned unchanged."""
    try:
        from PIL import Image  # noqa: WPS433
        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            if max(w, h) >= below or min(w, h) <= 0:
                return data
            ratio = to / max(w, h)
            size = (round(w * ratio), round(h * ratio))
            if size[0] * size[1] > config.max_pixels():
                return data
            out = io.BytesIO()
            img.convert("RGB").resize(size, Image.Resampling.LANCZOS).save(out, "PNG", compress_level=1)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return data


def crop_blank_margins(data: bytes) -> bytes:
    """A page that is mostly blank paper around the document (a passport scanned on an A4 page, or a PDF with the passport in
    one corner), cut down to the document with a small border. Shrunk to the working size whole, the passport on such a page
    keeps too few pixels for its MRZ to be read. A photo filled by the document, or anything that cannot be decoded, is
    returned unchanged, byte for byte."""
    try:
        import numpy as np
        from PIL import Image, ImageOps  # noqa: WPS433
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            w, h = img.size
            small = img.convert("L")
            small.thumbnail((800, 800))
            grey = np.asarray(small)
            ink = grey < 200
            rows, cols = np.flatnonzero(ink.mean(axis=1) > 0.01), np.flatnonzero(ink.mean(axis=0) > 0.01)
            if rows.size < 20 or cols.size < 20:
                return data
            sy, sx = h / grey.shape[0], w / grey.shape[1]
            top, bottom = rows[0] * sy, (rows[-1] + 1) * sy
            left, right = cols[0] * sx, (cols[-1] + 1) * sx
            if (bottom - top) * (right - left) > 0.6 * w * h:
                return data
            pad = 0.03 * max(bottom - top, right - left)
            box = (max(0, round(left - pad)), max(0, round(top - pad)), min(w, round(right + pad)), min(h, round(bottom + pad)))
            out = io.BytesIO()
            img.convert("RGB").crop(box).save(out, "PNG", compress_level=1)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return data


def shrink_for_ocr(data: bytes) -> bytes:
    """Bring a large photo down to the working size (WORK_MAX_SIDE, longest side in pixels). A 12-megapixel phone photo takes
    several times longer to read and several times the memory, for no gain: the readers work at about 1600 to 2400 pixels.
    The page is turned upright first (EXIF), so everything downstream sees one consistent image. Small images are returned
    unchanged, byte for byte, except an image with transparency, which is laid on white. A decoding problem also returns the original, so the normal error handling deals with it."""
    limit = config.work_max_side()
    try:
        from PIL import Image, ImageOps  # noqa: WPS433
        with Image.open(io.BytesIO(data)) as src:
            img: Image.Image = src
            # A PNG with transparency (a screenshot, an image saved from a document) has no colour where it is transparent:
            # readers that drop the transparency see those parts black. It is laid on white paper once, here.
            see_through = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
            small = limit <= 0 or max(img.size) <= limit
            if small and not see_through:
                return data
            if src.format == "JPEG" and not small:
                src.draft("RGB", (limit, limit))            # decode at a reduced scale: several times faster
            img.load()
            ImageOps.exif_transpose(img, in_place=True)       # no second full-size copy
            want = "RGBA" if see_through else "RGB"
            if img.mode != want:
                img = img.convert(want)
            ratio = 1 if small else limit / max(img.size)
            if ratio < 1:                                 # reduce first: the white paper below is then working-size
                img = img.resize((max(1, round(img.width * ratio)), max(1, round(img.height * ratio))), Image.Resampling.LANCZOS)
            if see_through:
                img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img)
            if img.mode != "RGB":
                img = img.convert("RGB")
            out = io.BytesIO()
            if small:
                img.save(out, "PNG", compress_level=1)      # not shrunk: keep every pixel as it was
            else:
                img.save(out, "JPEG", quality=92)
            return out.getvalue()
    except Exception:  # noqa: BLE001
        return data
