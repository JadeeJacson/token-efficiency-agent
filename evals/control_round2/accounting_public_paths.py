"""Portable relative paths only: no traversal, device names or private roots."""

import re
import unicodedata
from pathlib import PurePosixPath

FORBIDDEN = {".git", ".codex", ".agents", ".aws", ".ssh"}
DEVICES = {
    "con",
    "prn",
    "aux",
    "nul",
    *(f"com{index}" for index in range(1, 10)),
    *(f"lpt{index}" for index in range(1, 10)),
}


def safe_rel(value):
    if (
        type(value) is not str
        or len(value) > 220
        or not value
        or value.startswith("/")
        or value.endswith("/")
    ):
        raise ValueError("invalid relative path")
    if unicodedata.normalize("NFC", value) != value or re.search(r'[\\:*?"<>|\x00-\x1f]', value):
        raise ValueError("nonportable path")
    pieces = value.split("/")
    if len(pieces) > 12:
        raise ValueError("path depth exceeds cap")
    for piece in pieces:
        if (
            not piece
            or piece in (".", "..")
            or piece.endswith((" ", "."))
            or piece.lower() in FORBIDDEN
            or piece.split(".")[0].lower() in DEVICES
        ):
            raise ValueError("unsafe component")
    return PurePosixPath(value).as_posix()


def paths(values):
    names = [safe_rel(value) for value in values]
    if len(names) > 256 or len(set(name.casefold() for name in names)) != len(names):
        raise ValueError("duplicate paths or count limit")
    return names
