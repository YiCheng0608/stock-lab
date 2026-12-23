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
   temporary file of a name no other run uses (``mkstemp`` in the same directory),
   synced; it is read back, decompressed and checked; ``os.replace`` makes it
   ``<sha256>.json.gz``, which is read back and checked again, and only then is the
   plain file removed.  A failed step leaves the plain file and is listed under
   ``errors``.  Temporary files a stopped run left are removed.

Nothing records progress: the files are the state, so a stopped run is simply run
again.  ``--dry-run`` reads and compresses in memory but writes and removes nothing.
``--limit`` caps the files converted in one run; ``--source`` keeps to some sources'
directories.  The run refuses to start (from 21:15 Taipei), and stops before the next file
(from 21:30), inside the daily window unless the evening's daily has opened it
(``daily_gate.py``, #1838), and within 10 minutes of an even hour (news).  One
conversion per raw directory: a run other than a dry run
holds ``flock`` on ``<RAW_DIR>/.raw-compress.lock`` and refuses (exit 2) when another
run holds it.  Nothing else should write the volume meanwhile: run it in the maintenance
mode, or with no other writer (docs/ops/RESEARCH_DB.md, docs/ops/CLI.md).  A directory
the walk cannot read is listed under ``errors``.

Prints one JSON object.  Exit 0 when nothing is mismatched and nothing failed, 1
otherwise, 2 when refused.

    python tools/ops/raw_compress.py --raw-dir /data/raw [--dry-run] [--limit N]
        [--source twse ...]
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
for _path in (BACKEND, HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import workflow_config  # noqa: E402
from app.raw_paths import compress, compressed_file, decompress  # noqa: E402

try:
    import daily_gate
except Exception:  # then the whole window is closed (window_problem)
    daily_gate = None

TAIPEI = timezone(timedelta(hours=8))
NEWS_MARGIN_MINUTES = 10
CAPTURE_NAME = re.compile(r"^[0-9a-f]{64}\.json$")
# Temporary files: ".<sha256>.json.gz.tmp-raw-compress" (before the review of PR #1444,
# one fixed name) and ".<sha256>.json.gz.tmp-raw-compress-<random>" (mkstemp).
TMP_SUFFIX = ".tmp-raw-compress"
TMP_NAME = re.compile(r"^\.[0-9a-f]{64}\.json\.gz\.tmp-raw-compress(-.+)?$")
LOCK_NAME = ".raw-compress.lock"
MAX_LISTED = 200


def daily_window() -> tuple[int, int]:
    """The daily job's window in minutes after Taipei midnight (workflow.json)."""

    start, end = workflow_config.get("daily_window")
    minutes = [int(text[:2]) * 60 + int(text[3:]) for text in (start, end)]
    return minutes[0], minutes[1]


def daily_problem(now: datetime, starting: bool) -> str | None:
    """Why the daily keeps a conversion from starting, or going on, at NOW, or None."""

    if daily_gate is not None:
        if starting:
            return daily_gate.start_problem(now, stops=True)
        return daily_gate.stop_problem(now)
    local = now.astimezone(TAIPEI)
    start, end = daily_window()
    if start - (15 if starting else 0) <= local.hour * 60 + local.minute < end:
        return f"Taipei time {local:%H:%M} is inside the daily window (daily job)"
    return None


def window_problem(now: datetime, starting: bool = False) -> str | None:
    """Why a conversion may not start (STARTING) or go on at NOW (aware), or None."""

    if problem := daily_problem(now, starting):
        return problem
    local = now.astimezone(TAIPEI)
    minutes = local.hour * 60 + local.minute
    offset = minutes % 120
    if offset < NEWS_MARGIN_MINUTES or offset >= 120 - NEWS_MARGIN_MINUTES:
        return (
            f"Taipei time {local:%H:%M} is within {NEWS_MARGIN_MINUTES} minutes "
            "of an even hour (news job)"
        )
    return None


def captures(
    raw_dir: Path, sources: list[str] | None, unreadable: Callable[[OSError], None]
) -> Iterator[Path]:
    """Every plain ``<sha256>.json`` under RAW_DIR (or its SOURCES), in path order.

    A directory the walk cannot list goes to UNREADABLE instead of being skipped.
    """

    roots = [raw_dir / name for name in sources] if sources else [raw_dir]
    for root in roots:
        for directory, subdirs, names in os.walk(root, onerror=unreadable):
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


def _remove_stale_temporaries(directory: Path, target: Path) -> None:
    """Temporary files of TARGET a stopped run left (this run holds the lock)."""

    prefix = f".{target.name}{TMP_SUFFIX}"
    for leftover in directory.iterdir():
        if leftover.name.startswith(prefix) and TMP_NAME.match(leftover.name):
            leftover.unlink(missing_ok=True)


def _write_checked(path: Path, packed: bytes, digest: str, mode: int) -> None:
    """Make PATH's ``.gz`` hold PACKED: a synced temporary file of its own name, read
    back, renamed into place and read back again.  Raises when a check fails."""

    target = compressed_file(path)
    _remove_stale_temporaries(path.parent, target)
    descriptor, name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{target.name}{TMP_SUFFIX}-"
    )
    temporary = Path(name)
    try:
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
    if not _whole(target, digest):
        raise OSError(f"{target} does not read back as {digest} after the rename")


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

    def unreadable(exc: OSError) -> None:
        counts["errors"] += 1
        listed(errors, {"file": str(exc.filename), "error": str(exc)})

    for path in captures(raw_dir, sources, unreadable):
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
                path.unlink(missing_ok=True)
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
            path.unlink(missing_ok=True)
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


def _lock(raw_dir: Path) -> int | None:
    """A descriptor holding the conversion lock of RAW_DIR; None when another run has it."""

    descriptor = os.open(raw_dir / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def main(
    argv: list[str] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    refused = []
    problem = window_problem(now(), starting=True)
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
    lock = None
    if not refused and not args.dry_run:
        lock = _lock(raw_dir)
        if lock is None:
            refused.append(
                f"another conversion holds {raw_dir / LOCK_NAME}; "
                "one conversion per raw directory"
            )
    if refused:
        print(json.dumps({"refused": refused}, ensure_ascii=False))
        return 2
    try:
        result = convert(
            raw_dir,
            dry_run=args.dry_run,
            limit=args.limit,
            sources=args.source,
            now=now,
        )
    finally:
        if lock is not None:
            os.close(lock)
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 1 if result["mismatched"] or result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
