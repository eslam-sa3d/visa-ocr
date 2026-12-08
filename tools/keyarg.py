"""API keys for the test tools: from the environment, or from a private file, never as a value on the command line.

A value on the command line is visible to other accounts (ps) and stays in the shell history. So the tools take
VISA_OCR_API_KEY (and VISA_OCR_API_KEY2) from the environment, typed with `read -rs`, or --key-file PATH naming a file only
you can read. Run-3 lead 34.
"""
from __future__ import annotations

import argparse
import os
import stat


class _FromEnv(str):
    """A key taken from the environment. argparse passes a string default through `type`, so this marks the default as the key
    itself, not the name of a file: read_file hands it back unread, and it can never reach an error message as a "path"."""


def read_file(path: str) -> str:
    if isinstance(path, _FromEnv):
        return str(path)
    try:
        st = os.stat(path)
        if os.name != "nt" and st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):     # Windows: no mode bits; access is the ACL's
            raise argparse.ArgumentTypeError(f"{path} can be read by other accounts: chmod 600 it first")
        with open(path, encoding="utf-8") as fh:
            key = fh.read().strip()
    except OSError as exc:
        raise argparse.ArgumentTypeError(f"cannot read {path}: {type(exc).__name__}") from exc
    if not key:
        raise argparse.ArgumentTypeError(f"{path} is empty")
    return key


def add(ap: argparse.ArgumentParser, option: str = "--key-file", dest: str = "key", env: str = "VISA_OCR_API_KEY") -> None:
    ap.allow_abbrev = False          # "--key <value>" must not be taken as a short form of --key-file
    value = os.environ.get(env)
    ap.add_argument(option, dest=dest, type=read_file, default=_FromEnv(value) if value else None, metavar="PATH",
                    help=f"file holding the API key, readable only by you (default: ${env}). The key itself is never "
                         "taken on the command line, where other accounts and the shell history can see it")
