"""Convert stored raw captures ``<sha256>.json`` to ``<sha256>.json.gz`` in place (#1439).

The collectors write new captures compressed (``worker.sources.write_raw_file``); this
converts the ones written before.  ``raw_payloads`` is not touched: ``payload_path``
still names ``<sha256>.json`` and its ``sha256`` is the uncompressed bytes' hash, which
``app.raw_paths.read_raw_bytes`` reads from either file.

Each ``<sha256>.json`` under RAW_DIR (a ``.zip``, a ``.meta.json`` and any file not named
by a sha256 are left alone), one at a time:

1. read it and check ``sha256(content) == <sha256>``; one that does not (empty,
   damaged) is not touched and is listed under ``mismatched``;
2. when ``<sha256>.json.gz`` is already there and decompresses to that content (a run
   stopped after the rename), only the plain file is removed;
3. else the compressed bytes (``app.raw_paths.compress``: gzip level 6, mtime 0) go to a
   temporary file in the same directory, synced; it is read back, decompressed and
   checked again; ``os.replace`` makes it ``<sha256>.json.gz`` and only then is the
   plain file removed.  A failed step leaves the plain file and is listed under
   ``errors``.

Nothing records progress: the files are the state, so a stopped run is simply run
again.  ``--dry-run`` reads and compresses in memory but writes and removes nothing.
``--limit`` caps the files converted in one run; ``--source`` keeps to some sources'
directories.  The run refuses to start, and stops before the next file, between 21:30
and 23:30 Taipei time (the daily job) and within 10 minutes of an even hour (news).
One writer at a time: run it in the maintenance mode, or with nothing else writing to
the volume (docs/ops/RESEARCH_DB.md, docs/ops/CLI.md).

Prints one JSON object.  Exit 0 when nothing is mismatched and nothing failed, 1
otherwise, 2 when refused.

    python tools/ops/raw_compress.py --raw-dir /data/raw [--dry-run] [--limit N]
        [--source twse ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

BACKEND = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.raw_paths import compress, compressed_file, decompress  # noqa: E402

TAIPEI = timezone(timedelta(hours=8))
DAILY_WINDOW = ((21, 30), (23, 30))
NEWS_MARGIN_MINUTES = 10
CAPTURE_NAME = re.compile(r"^[0-9a-f]{64}\.json$")
TMP_SUFFIX = ".tmp-raw-compress"
MAX_LISTED = 200


def window_problem(now: datetime) -> str | None:
    """Why a conversion may not run at NOW (an aware datetime), or None."""

    local = now.astimezone(TAIPEI)
    minutes = local.hour * 60 + local.minute
    (start_h, start_m), (end_h, end_m) = DAILY_WINDOW
    if start_h * 60 + start_m <= minutes < end_h * 60 + end_m:
        return f"Taipei time {local:%H:%M} is inside 21:30-23:30 (daily job)"
    offset = minutes % 120
    if offset < NEWS_MARGIN_MINUTES or offset >= 120 - NEWS_MARGIN_MINUTES:
        return (
            f"Taipei time {local:%H:%M} is within {NEWS_MARGIN_MINUTES} minutes "
            "of an even hour (news job)"
        )
    return None


def captures(raw_dir: Path, sources: list[str] | None) -> Iterator[Path]:
    """Every plain ``<sha256>.json`` under RAW_DIR (or its SOURCES), in path order."""

    roots = [raw_dir / name for name in sources] if sources else [raw_dir]
    for root in roots:
        for directory, subdirs, names in os.walk(root):
            subdirs.sort()
            for name in sorted(names):
                if CAPTURE_NAME.match(name):
                    yield Path(directory, name)


def _sync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _whole(packed: Path, digest: str) -> bool:
    """Whether PACKED decompresses to the content whose sha256 is DIGEST."""

    try:
        with open(packed, "rb") as handle:
            content = decompress(handle.read(), packed)
    except OSError:
        return False
    return hashlib.sha256(content).hexdigest() == digest


def _write_checked(path: Path, packed: bytes, digest: str, mode: int) -> None:
    """Write PACKED as PATH's ``.gz`` through a synced, read-back temporary file."""

    target = compressed_file(path)
    temporary = path.parent / f".{target.name}{TMP_SUFFIX}"
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
        with os.fdopen(descriptor, "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(packed)
            handle.flush()
            os.fsync(handle.fileno())
        if not _whole(temporary, digest):
            raise OSError(f"{temporary} does not read back as {digest}")
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    _sync_directory(path.parent)


def convert(
    raw_dir: Path,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    sources: list[str] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    mismatched: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    stopped = None

    def listed(target: list, item: dict) -> None:
        if len(target) < MAX_LISTED:
            target.append(item)

    for path in captures(raw_dir, sources):
        if limit is not None and counts["converted"] >= limit:
            stopped = f"limit {limit} reached"
            break
        problem = window_problem(now())
        if problem:
            stopped = problem
            break
        counts["scanned"] += 1
        digest = path.name[: -len(".json")]
        relative = path.relative_to(raw_dir).as_posix()
        try:
            content = path.read_bytes()
            mode = path.stat().st_mode & 0o777
        except OSError as exc:
            counts["errors"] += 1
            listed(errors, {"file": relative, "error": str(exc)})
            continue
        if hashlib.sha256(content).hexdigest() != digest:
            counts["mismatched"] += 1
            listed(
                mismatched,
                {
                    "file": relative,
                    "bytes": len(content),
                    "state": "empty" if not content else "sha_mismatch",
                    "gz_present": compressed_file(path).exists(),
                },
            )
            continue
        packed_path = compressed_file(path)
        if packed_path.exists() and _whole(packed_path, digest):
            # A run stopped between the rename and the removal.
            counts["resumed"] += 1
            counts["bytes_before"] += len(content)
            counts["bytes_after"] += packed_path.stat().st_size
            if not dry_run:
                path.unlink()
                _sync_directory(path.parent)
            continue
        packed = compress(content)
        counts["bytes_before"] += len(content)
        counts["bytes_after"] += len(packed)
        if dry_run:
            counts["converted"] += 1
            continue
        try:
            _write_checked(path, packed, digest, mode)
            path.unlink()
            _sync_directory(path.parent)
        except OSError as exc:
            counts["errors"] += 1
            listed(errors, {"file": relative, "error": str(exc)})
            continue
        counts["converted"] += 1
    return {
        "raw_dir": str(raw_dir),
        "dry_run": dry_run,
        "limit": limit,
        "sources": sources,
        "scanned": counts["scanned"],
        "converted": counts["converted"],
        "resumed": counts["resumed"],
        "mismatched": counts["mismatched"],
        "errors": counts["errors"],
        "bytes_before": counts["bytes_before"],
        "bytes_after": counts["bytes_after"],
        "bytes_saved": counts["bytes_before"] - counts["bytes_after"],
        "stopped": stopped,
        "mismatched_files": mismatched,
        "error_files": errors,
        "listed_at_most": MAX_LISTED,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--raw-dir", required=True, help="the raw directory, e.g. /data/raw"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="read and compress; write nothing"
    )
    parser.add_argument(
        "--limit", type=int, help="convert at most this many files in this run"
    )
    parser.add_argument(
        "--source",
        action="append",
        help="only this source's directory under the raw directory (repeatable)",
    )
    return parser


def main(
    argv: list[str] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    refused = []
    problem = window_problem(now())
    if problem:
        refused.append(problem)
    raw_dir = Path(args.raw_dir)
    if not raw_dir.is_dir():
        refused.append(f"{raw_dir} is not a directory")
    for name in args.source or []:
        if "/" in name or name in ("", ".", "..") or not (raw_dir / name).is_dir():
            refused.append(f"source {name!r} is not a directory under {raw_dir}")
    if args.limit is not None and args.limit < 1:
        refused.append("--limit must be at least 1")
    if refused:
        print(json.dumps({"refused": refused}, ensure_ascii=False))
        return 2
    result = convert(
        raw_dir, dry_run=args.dry_run, limit=args.limit, sources=args.source, now=now
    )
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result["mismatched"] or result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
