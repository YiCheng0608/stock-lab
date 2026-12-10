"""Where the file of a stored raw capture is (``raw_payloads.payload_path``, #342).

A capture's path is written where the collector ran. Until the Docker cutover that was the
Windows data directory (``C:\\Users\\YiCheng\\stock-lab-data\\raw\\...``); the scheduler
container writes ``/data/raw/...``. The cutover copies ``raw/`` into the volume and leaves the
database as it was (decision 1 of #342, comment 6588843632), so a rollback to Windows still
finds every old path. Each reader of ``payload_path`` goes through ``payload_file``: a path
that exists is used as it is; a path that does not, under the old Windows ``raw`` directory,
is the same relative path under ``STOCK_RAW_DIR``; anything else is returned unchanged, so the
reader fails as it did before.

``STOCK_STORED_RAW_DIR``, when set, is the ``raw`` directory to map to instead of
``app.config.RAW_DIR``: tools/ops/data_check.py points ``STOCK_RAW_DIR`` at a scratch directory
so nothing it fetches lands in the watchdog's data directory, yet the captures it reads are the
real ones.

A capture's file is stored compressed (#1439): ``payload_path`` still names ``<sha256>.json``
and ``raw_payloads.sha256`` is still the hash of the uncompressed bytes, while the file on
disk is ``<sha256>.json.gz`` (gzip). Files written before, and files not converted yet, are
the plain ``<sha256>.json``. ``read_raw_bytes`` reads either: the plain file when it is there,
else the ``.gz`` one, decompressed. A ``.zip`` and a ``.meta.json`` are never compressed.
"""

from __future__ import annotations

import errno
import gzip
import os
import zlib
from pathlib import Path, PurePosixPath

from app import config

# The data directory's raw/ before the cutover (docs/ops/SCHEDULING.md, user decision 2026-10-17).
LEGACY_RAW_DIRS = (r"C:\Users\YiCheng\stock-lab-data\raw",)
STORED_RAW_DIR_ENV = "STOCK_STORED_RAW_DIR"


def _key(text: str) -> str:
    # Windows paths: either separator, any case.
    return text.replace("\\", "/").rstrip("/").casefold()


def raw_dir() -> Path:
    """The raw directory an old Windows path is mapped to."""

    stored = os.environ.get(STORED_RAW_DIR_ENV)
    return Path(stored) if stored else Path(config.RAW_DIR)


def legacy_relative(payload_path: str) -> PurePosixPath | None:
    """PAYLOAD_PATH relative to the old Windows raw directory, or None when not under it."""

    text = payload_path.replace("\\", "/")
    for prefix in LEGACY_RAW_DIRS:
        key = _key(prefix) + "/"
        if text.casefold().startswith(key):
            parts = [part for part in text[len(key) :].split("/") if part]
            if not parts or any(part in (".", "..") for part in parts):
                return None
            return PurePosixPath(*parts)
    return None


def payload_file(payload_path: str | os.PathLike[str] | None) -> Path:
    """The file to read for PAYLOAD_PATH in this environment (see the module docstring).

    An empty or missing value is ``Path("")``, which every reader already failed on.
    """

    text = os.fspath(payload_path) if payload_path else ""
    path = Path(text)
    if not text or path.exists():
        return path
    relative = legacy_relative(text)
    if relative is None:
        return path
    return raw_dir().joinpath(*relative.parts)


# --- compressed captures (#1439) -------------------------------------------------

GZIP_SUFFIX = ".gz"
# Level 6 and mtime 0: the same content always gives the same bytes.
GZIP_LEVEL = 6


class RawFileError(OSError):
    """A stored ``.gz`` file that does not decompress; the message names the file."""


def compressed_file(path: str | os.PathLike[str]) -> Path:
    """Where PATH (``<sha256>.json``) is kept compressed: ``<sha256>.json.gz``."""

    path = Path(path)
    return path.with_name(path.name + GZIP_SUFFIX)


def is_compressible(path: str | os.PathLike[str]) -> bool:
    """A capture stored compressed: ``<sha256>.json``, not a ``.meta.json``."""

    name = Path(path).name
    return name.endswith(".json") and not name.endswith(".meta.json")


def compress(data: bytes) -> bytes:
    return gzip.compress(data, GZIP_LEVEL, mtime=0)


def decompress(data: bytes, path: str | os.PathLike[str]) -> bytes:
    """DATA, the bytes of the ``.gz`` file PATH, decompressed; RawFileError names PATH."""

    if not data:
        raise RawFileError(errno.EIO, "an empty gzip file", os.fspath(path))
    try:
        return gzip.decompress(data)
    except (OSError, EOFError, zlib.error) as exc:
        raise RawFileError(
            errno.EIO, f"not a whole gzip file ({exc})", os.fspath(path)
        ) from exc


def stored_file(path: str | os.PathLike[str]) -> Path | None:
    """The file on disk for PATH: PATH itself, else its ``.gz``; None when neither is."""

    path = Path(path)
    if path.is_file():
        return path
    if is_compressible(path):
        packed = compressed_file(path)
        if packed.is_file():
            return packed
    return None


def raw_file_exists(path: str | os.PathLike[str]) -> bool:
    """Whether PATH, or its ``.gz``, is a file (an already mapped path; see payload_file)."""

    return stored_file(path) is not None


def read_raw_file(path: str | os.PathLike[str]) -> bytes:
    """The uncompressed bytes of the capture at PATH, an already mapped path.

    PATH itself when it is a file, else ``PATH.gz`` decompressed.  The ``.gz`` is also
    read when PATH is removed between the check and the open (tools/ops/raw_compress.py
    converting it meanwhile), and when PATH is 0 bytes with a ``.gz`` beside it (a write
    stopped between the ``.gz`` and the removal of the old file).  Neither there is
    FileNotFoundError for PATH; a ``.gz`` that does not decompress is RawFileError (an
    OSError) naming the ``.gz`` file.
    """

    path = Path(path)
    compressible = is_compressible(path)
    packed = compressed_file(path) if compressible else None
    if path.is_file():
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except FileNotFoundError:
            if packed is None:
                raise
        else:
            if data or packed is None or not packed.is_file():
                return data
    if packed is not None:
        try:
            with open(packed, "rb") as handle:
                return decompress(handle.read(), packed)
        except FileNotFoundError:
            pass
    raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))


def read_raw_bytes(payload_path: str | os.PathLike[str] | None) -> bytes:
    """The uncompressed bytes of the capture ``raw_payloads.payload_path`` names.

    ``payload_file`` maps the path to this environment; ``read_raw_file`` reads the
    plain file or its ``.gz``.  Every reader of a stored capture goes through this
    (backend/tests/test_raw_paths.py).
    """

    return read_raw_file(payload_file(payload_path))
