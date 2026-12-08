"""Make an Ed25519 key pair for signing models or training approvals.

    python tools/make_signing_key.py /secure/folder/release      ->  release.key (private, 0600) and release.pub

The private key never goes to a server. For models: keep it on the release build host, and give servers the .pub file
(MANIFEST_PUBLIC_KEY_FILE; the release build puts it in the image). For approvals: each approver makes their own pair and
keeps the .key; the .pub line goes into APPROVER_KEYS_FILE on the training host:

    [{"name": "Approver Name", "public_key": "<the base64 line this tool prints>"}]
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import signing  # noqa: E402


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    base = Path(sys.argv[1])
    base.parent.mkdir(parents=True, exist_ok=True)
    priv_path, pub_path = base.with_suffix(".key"), base.with_suffix(".pub")
    if priv_path.exists() or pub_path.exists():
        raise SystemExit(f"{priv_path} or {pub_path} already exists: not overwritten")
    key, priv, pub = signing.new_pair()
    fd = os.open(priv_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(priv)
    pub_path.write_bytes(pub)
    print(f"private key: {priv_path} (keep it off every server)")
    print(f"public key:  {pub_path}")
    print(f"public key, one line: {signing.public_b64(key.public_key())}")


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):    # UTF-8 out, also when piped on Windows (code page 1252 has no Arabic)
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    main()
