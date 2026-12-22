"""Copy a stock.db for verification without writing to the source (Issue #227).

The source is opened with ``mode=ro`` and ``query_only``; the SQLite backup
API copies one consistent snapshot, WAL frames included, so the source needs
no checkpoint (a read-only connection cannot run one anyway). The copy is
written to ``<dest>/stock.db.partial``, switched to a rollback journal so it is
a single self-contained file, and only then renamed to ``<dest>/stock.db``.

On a read-only mount (``-v <volume>:/data:ro``) a WAL database without its -shm
file (no connection open: the scheduler stopped, the api idle) cannot be opened
``mode=ro`` (#486). When there is no -wal or hot -journal either, the main file
alone is the whole database and it is opened ``immutable=1``; the same rule as
tools/ops/db_revision.py (#456). A -wal without -shm, or a hot -journal, is not
read (immutable would skip the WAL, or read pages a rollback has yet to undo).
An immutable copy is removed and refused when, by the end, a -wal, -shm or
-journal is there or the main file's mtime or size changed: something opened
the source meanwhile and the copy may mix two states.

Before the rename the copy must pass ``PRAGMA quick_check``. Whatever fails
(the check, the backup, the source vanishing midway, the rename), the
``.partial`` is removed and the run exits 1 with one line on stderr.

Before anything is written, the destination's file system must have room for the source
with its -wal and MARGIN more (#1760). Without it, disk_guard.sh beside this file cleans
first where it can (on the host; mounted alone into a container, as docs/ops/LOCAL.md does,
there is none: `disk_guard.sh need --copy-of` runs on the host before that container, and
before Docker makes the volume). Still without it, or with room that cannot be read, the
run exits 1 and leaves nothing.

The destination must not be the source's directory or inside it, so the
production data directory is never written. An existing ``<dest>/stock.db`` is
replaced only with ``--force``, so a mistyped destination (another worktree's
copy, say) is refused before anything there is touched. Prints one JSON object:
the copy path, the source path, the source's latest ``market_bars.trading_date``,
the copied Alembic revision, how the source was opened (``ro`` or
``immutable``) and the quick_check result (always ``ok`` on success).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

COPY_NAME = "stock.db"
# Left next to an older copy by an API process; stale ones must not meet a new copy.
SIDE_FILES = ("-wal", "-shm", "-journal")


# Left free beside the copy, as disk_guard.py COPY_MARGIN (this file runs alone).
MARGIN = 2 * 10**9
GUARD = Path(__file__).resolve().with_name("disk_guard.sh")


class CopyError(Exception):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="copy_db.py",
        description=(
            "Copy a SQLite stock.db read-only with the backup API into "
            f"<dest>/{COPY_NAME}; print the copy path and the source's latest "
            "trading_date as JSON."
        ),
    )
    parser.add_argument("--src", required=True, help="source stock.db (read only)")
    parser.add_argument(
        "--dest",
        required=True,
        help=f"directory for the copy ({COPY_NAME}); created when missing",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=f"replace an existing <dest>/{COPY_NAME} and its -wal/-shm files",
    )
    return parser


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _scalar(conn: sqlite3.Connection, table: str, sql: str) -> object:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return conn.execute(sql).fetchone()[0] if exists else None


# Kept identical in tools/ops/db_revision.py and tools/ops/copy_db.py (#486; a test compares
# the two). Neither can import the other: copy_db.py is mounted alone into whichever image is
# running, db_revision.py is piped on stdin.
def open_read_only(path: Path) -> tuple[sqlite3.Connection, bool]:
    """(connection, immutable): ``mode=ro``; ``immutable=1`` only when that cannot open the
    file and nothing is next to it (no -wal, -shm or hot -journal), so it is the whole DB."""
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
        try:
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError:
            connection.close()
            raise
        return connection, False
    except sqlite3.OperationalError:
        sides = ("-wal", "-shm", "-journal")
        if any(Path(f"{path}{side}").exists() for side in sides):
            raise
    return sqlite3.connect(uri + "&immutable=1", uri=True), True


def _stamp(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_mtime_ns, status.st_size


def _side_files(path: Path) -> list[str]:
    return [s for s in SIDE_FILES if Path(f"{path}{s}").exists()]


def _open_source(src: Path) -> tuple[sqlite3.Connection, bool]:
    try:
        return open_read_only(src)
    except sqlite3.OperationalError as error:
        sides = _side_files(src)
        if not sides:
            raise
        raise CopyError(
            f"cannot open {src} read-only ({error}); {', '.join(sides)} is next to "
            "it, so it is not read immutable either. Let a writer open the database "
            "first (the api: any request), which recovers it, then rerun"
        ) from error


def _remove_partial(partial: Path) -> None:
    for path in [partial] + [Path(f"{partial}{s}") for s in SIDE_FILES]:
        path.unlink(missing_ok=True)


def _snapshot(src: Path, partial: Path) -> tuple[object, object, bool]:
    """Back src up into partial and check the copy: (latest trading_date, Alembic
    revision, whether the source was read immutable). Raises when it must not be used."""
    stamp = _stamp(src)
    connection, immutable = _open_source(src)
    with closing(connection) as source:
        source.execute("PRAGMA query_only=ON")
        with closing(sqlite3.connect(partial)) as copy:
            # pages=-1: one step, one read transaction, one snapshot.
            source.backup(copy, pages=-1)
            copy.execute("PRAGMA journal_mode=DELETE")
            # Before anything reads the tables: a damaged page is reported, not raised.
            problems = [row[0] for row in copy.execute("PRAGMA quick_check")]
            if problems != ["ok"]:
                raise CopyError(
                    f"PRAGMA quick_check of the copy of {src} is not ok, so the copy "
                    f"was removed: {'; '.join(problems)[:500]}"
                )
            trading_date = _scalar(
                copy, "market_bars", "SELECT max(trading_date) FROM market_bars"
            )
            alembic = _scalar(
                copy, "alembic_version", "SELECT version_num FROM alembic_version"
            )
    # immutable=1 takes no lock, so a writer that opened the source meanwhile went unseen:
    # its side files are still there, or it closed and the checkpoint changed the main file.
    if immutable and (_side_files(src) or _stamp(src) != stamp):
        raise CopyError(
            f"{src} changed during the copy, which read it immutable (no -wal/-shm at "
            "the start): something opened it meanwhile, so the copy may mix two states "
            "and was removed. Rerun"
        )
    return trading_date, alembic, immutable


def _free(dest: Path) -> int:
    """The bytes free where DEST is, or would be made."""
    there = next(p for p in (dest, *dest.parents) if p.exists())
    try:
        return shutil.disk_usage(there).free
    except OSError as error:
        raise CopyError(
            f"cannot read the free space of {there} ({error}); nothing was copied"
        ) from error


def _clean() -> str:
    """Run the host's cleanup; what takes most space, as far as it says."""
    try:
        done = subprocess.run(
            ["bash", str(GUARD), "run"], capture_output=True, timeout=1800
        )
        rows = json.loads(done.stdout)["largest"]
        return ", ".join(f"{x['name']} {x['bytes'] / 1e9:.1f} GB" for x in rows)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return ""


def _check_room(src: Path, dest: Path) -> None:
    wal = Path(f"{src}-wal")
    need = src.stat().st_size + (wal.stat().st_size if wal.exists() else 0) + MARGIN
    free, largest = _free(dest), ""
    if free < need and GUARD.is_file():
        largest = _clean()
        free = _free(dest)
    if free < need:
        raise CopyError(
            f"not enough space for {dest}: {free / 1e9:.1f} GB free, "
            f"{need / 1e9:.1f} GB needed, {(need - free) / 1e9:.1f} GB short; nothing "
            "was copied. "
            + (
                f"Largest in Docker: {largest}"
                if largest
                else "On the host, tools/ops/disk_guard.sh need --copy-of cleans and "
                "lists what takes most"
            )
        )


def copy_db(src: Path, dest: Path, force: bool = False) -> dict[str, object]:
    src = src.resolve()
    dest = dest.resolve()
    if not src.is_file():
        raise CopyError(f"source is not a file: {src}")
    if _inside(dest, src.parent):
        raise CopyError(
            f"destination {dest} is inside the source directory {src.parent}; "
            "choose a directory outside it"
        )
    target = dest / COPY_NAME
    if target.exists() and not force:
        raise CopyError(f"{target} already exists; pass --force to replace it")
    _check_room(src, dest)
    dest.mkdir(parents=True, exist_ok=True)
    partial = dest / (COPY_NAME + ".partial")
    _remove_partial(partial)

    started = time.monotonic()
    # Whatever fails from here on, no .partial is left behind (PR #505 review).
    try:
        trading_date, alembic, immutable = _snapshot(src, partial)
        for suffix in SIDE_FILES:
            Path(str(target) + suffix).unlink(missing_ok=True)
        os.replace(partial, target)
    except BaseException as error:
        _remove_partial(partial)
        if isinstance(error, FileNotFoundError):
            raise CopyError(
                f"{src} disappeared or was replaced during the copy ({error}); "
                "the copy was removed. Rerun"
            ) from error
        if isinstance(error, PermissionError):
            raise CopyError(
                f"{target} is in use (stop the API that opened it first): {error}"
            ) from error
        raise
    return {
        "copy": target.as_posix(),
        "source": src.as_posix(),
        "source_latest_trading_date": trading_date,
        "alembic_version": alembic,
        "source_open": "immutable" if immutable else "ro",
        "quick_check": "ok",
        "bytes": target.stat().st_size,
        "seconds": round(time.monotonic() - started, 1),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = copy_db(Path(args.src), Path(args.dest), force=args.force)
    except (CopyError, sqlite3.Error) as error:
        print(f"copy_db: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
