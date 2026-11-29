"""Sign the models of a release (run by deploy/release/Containerfile.sign during the image build).

    MANIFEST_SIGNING_KEY_FILE=<private key> python -m app.sign_models <models folder> <public key file to write>
    python -m app.sign_models --new-key        prints a new private key (PEM) on stdout, for the release build host

Re-saves models/manifest.json with a higher serial and an Ed25519 signature, signs models/tessdata/SHA256SUMS when it is
there, and writes the public key the servers check against. Every active model must have a recorded checksum that matches
its files: an unverified model is not signed.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    from . import signing
    if argv == ["--new-key"]:
        _, priv, _ = signing.new_pair()
        sys.stdout.write(priv.decode())
        return 0
    if len(argv) != 2:
        sys.stderr.write(__doc__)
        return 2
    models_dir, pub_path = Path(argv[0]), Path(argv[1])
    key_file = os.environ.get("MANIFEST_SIGNING_KEY_FILE", "").strip()
    if not key_file:
        sys.stderr.write("MANIFEST_SIGNING_KEY_FILE is not set\n")
        return 2
    private = signing.load_private_file(key_file)
    os.environ.pop("MANIFEST_PUBLIC_KEY_FILE", None)        # the manifest is read as it is, then signed
    from .model_registry import Registry, sign_file_ed25519
    reg = Registry(models_dir)
    models = reg.models()
    for m in models:
        if m.active:
            ok, status = reg.usable(m)
            if not ok and status != "missing":
                sys.stderr.write(f"model {m.id} is {status}: not signed\n")
                return 1
    reg.save(models)
    sums = models_dir / "tessdata" / "SHA256SUMS"
    if sums.is_file():
        sign_file_ed25519(sums)
    pub_path.parent.mkdir(parents=True, exist_ok=True)
    pub_path.write_text(signing.public_b64(private.public_key()) + "\n", encoding="utf-8")
    print(f"signed {len(models)} model(s); public key {pub_path}: {signing.public_b64(private.public_key())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
