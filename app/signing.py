"""Ed25519 signatures: models (manifest, Tesseract checksums) and training approvals.

The private key stays with whoever signs (the release build host for models, each approver for approvals). Servers hold
public keys only, so a server that is taken over cannot sign anything. Keys are files:

  private key  PEM (PKCS#8), as written by tools/make_signing_key.py, mode 0600
  public key   PEM, or the 32 raw bytes in base64 on one line

Make a pair:  python tools/make_signing_key.py /secure/folder/name
"""
from __future__ import annotations

import base64
from pathlib import Path


class SigningError(ValueError):
    """A key file cannot be used."""


def _ed():
    from cryptography.hazmat.primitives.asymmetric import ed25519  # noqa: WPS433
    return ed25519


def load_public(text: str):
    """A public key from PEM text or one line of base64 (32 raw bytes)."""
    from cryptography.hazmat.primitives import serialization  # noqa: WPS433
    text = text.strip()
    try:
        if text.startswith("-----BEGIN"):
            key = serialization.load_pem_public_key(text.encode())
        else:
            key = _ed().Ed25519PublicKey.from_public_bytes(base64.b64decode(text, validate=True))
    except Exception as exc:  # noqa: BLE001
        raise SigningError(f"not an Ed25519 public key: {type(exc).__name__}") from exc
    if not isinstance(key, _ed().Ed25519PublicKey):
        raise SigningError("not an Ed25519 public key")
    return key


def load_public_file(path: str | Path):
    try:
        return load_public(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise SigningError(f"public key file cannot be read: {type(exc).__name__}") from exc


def load_private_file(path: str | Path):
    from cryptography.hazmat.primitives import serialization  # noqa: WPS433
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    except (OSError, ValueError, TypeError) as exc:
        raise SigningError(f"private key file cannot be used: {type(exc).__name__}") from exc
    if not isinstance(key, _ed().Ed25519PrivateKey):
        raise SigningError("not an Ed25519 private key")
    return key


def public_b64(public_key) -> str:
    from cryptography.hazmat.primitives import serialization  # noqa: WPS433
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def sign(private_key, data: bytes) -> str:
    return base64.b64encode(private_key.sign(data)).decode()


def verify(public_key, data: bytes, signature: str) -> bool:
    try:
        public_key.verify(base64.b64decode(str(signature), validate=True), data)
        return True
    except Exception:  # noqa: BLE001 - bad base64, wrong length or wrong signature: all "no"
        return False


def new_pair():
    """(private key, PEM private bytes, PEM public bytes)."""
    from cryptography.hazmat.primitives import serialization  # noqa: WPS433
    key = _ed().Ed25519PrivateKey.generate()
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    return key, priv, pub
