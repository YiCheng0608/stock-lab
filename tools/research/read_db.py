"""Read the research DB: run a SQL file or a Python script on one read-only connection (#1865).

    docker run --rm -i --network none -v stock-lab-research:/data:ro "$IMG" \\
      python -B tools/research/read_db.py --sql - < query.sql

The connection is opened by ``open_read_only`` of tools/ops/copy_db.py (#486), imported, not
copied: ``mode=ro``; when that cannot open the file and nothing is next to it (the last writer
closed and took the -wal and -shm along), the main file is the whole database and is read
``immutable``. With a -wal, -shm or -journal there and ``mode=ro`` failing, nothing is read:
immutable would skip the rows still in the -wal without an error. That exits 1 with the reason
and the next step on stderr. ``sl_json`` is registered (compressed JSON columns, #1595) and
``query_only`` is on.

--sql FILE            each statement in turn: columns joined by ``|``, an empty line after each
--py FILE [ARG ...]   the script runs as ``__main__`` with the connection as the global ``con``
                      and ARG in ``sys.argv``; its exit code is this tool's

FILE ``-`` is stdin (``docker run -i``). Another tool calls ``connect`` instead, as
``connect_read_only`` of research_report.py and regime_report.py do (#1881).

An immutable read takes no lock. When, by the end, a side file is there or the main file's
mtime or size changed, a writer opened the database meanwhile: exit 1, do not use the output.
``connect`` asks that itself: at every close, at the next open of the same file, and at the
exit of the process for a connection nobody closed or whose close found a change.
"""

from __future__ import annotations

import argparse
import atexit
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "backend", ROOT / "tools" / "ops"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
from app.json_storage import json_reader  # noqa: E402
from copy_db import SIDE_FILES, open_read_only  # noqa: E402

DEFAULT_DB = "/data/stock.db"


class ReadError(Exception):
    pass


class ChangedWhileRead(SystemExit):
    """What was read immutable may mix two states. A SystemExit, so neither a tool's nor
    SQLAlchemy's ``except Exception`` turns it into a finished run: the message goes to
    stderr and the exit code is 1."""


def _side_files(db: Path) -> dict[str, int]:
    """The files next to the database and their sizes."""
    paths = {side: Path(f"{db}{side}") for side in SIDE_FILES}
    return {side: path.stat().st_size for side, path in paths.items() if path.exists()}


def _stamp(db: Path) -> tuple[int, int]:
    status = db.stat()
    return status.st_mtime_ns, status.st_size


def _next_step(sides: dict[str, int]) -> str:
    if "-journal" in sides:
        return (
            "A -journal is a transaction to roll back: a writer has to open the database "
            "first"
        )
    return (
        "Check with `docker ps` that no writer (research-*) is running, then rerun the "
        "same command with the volume mounted without :ro: the connection stays "
        "read-only and SQLite can make the -shm it needs. Do not delete the side files"
    )


def open_db(db: Path) -> tuple[sqlite3.Connection, bool]:
    """(connection, immutable) with ``sl_json`` and ``query_only``; ReadError when it cannot
    be read, with the reason and the next step."""
    if not db.is_file():
        raise ReadError(f"{db} is not a file (is the volume mounted there?)")
    try:
        connection, immutable = open_read_only(db)
    except sqlite3.Error as error:
        sides = _side_files(db)
        if not sides:
            raise ReadError(f"cannot open {db} read-only: {error}") from error
        found = ", ".join(f"{side} ({size} bytes)" for side, size in sides.items())
        raise ReadError(
            f"cannot open {db} read-only: {error}. Next to it: {found}, so the main file "
            f"alone may miss rows and it is not read immutable. {_next_step(sides)}"
        ) from error
    json_reader(connection)
    connection.execute("PRAGMA query_only=ON")
    return connection, immutable


def _changed(db: Path, before: tuple[int, int] | None) -> str | None:
    """Why what was read immutable since ``before`` is not to be used, or None."""
    if db.is_file() and not _side_files(db) and _stamp(db) == before:
        return None
    return (
        f"{db} changed while it was read immutable (no side files at the start): "
        "a writer opened it meanwhile. Do not use the output; rerun"
    )


# Of each file ``connect`` read immutable: its stamp before the first of those reads (all the
# reads of one run are of one state) and how many of the connections are still open.
_first_stamp: dict[Path, tuple[int, int]] = {}
_still_open: dict[Path, int] = {}


def _check(db: Path) -> None:
    problem = _changed(db, _first_stamp[db])
    if problem:
        raise ChangedWhileRead(f"read_db: {problem}")


class _ImmutableConnection(sqlite3.Connection):
    """Raises ChangedWhileRead when it is closed and the file is not the one it opened. It
    then still counts as open: where that raise is lost (a thread, a connection the garbage
    collector closes), ``_check_unclosed`` ends the process with 1."""

    db: Path | None = None

    def close(self) -> None:
        super().close()
        db, self.db = self.db, None
        if db is not None:  # the first close only
            _check(db)
            _still_open[db] -= 1


def connect(db: Path) -> sqlite3.Connection:
    """The connection of ``open_db`` for a tool that closes it itself; read immutable, a
    database changed meanwhile ends the run (ChangedWhileRead) instead of giving output."""
    db = db.resolve()
    before = _stamp(db) if db.is_file() else None
    connection, immutable = open_db(db)
    if immutable:
        connection.close()
        connection = sqlite3.connect(
            f"{db.as_uri()}?mode=ro&immutable=1", uri=True, factory=_ImmutableConnection
        )
        json_reader(connection)
        connection.execute("PRAGMA query_only=ON")
        connection.db = db
        _first_stamp.setdefault(db, before)
        _still_open[db] = _still_open.get(db, 0) + 1
    if db in _first_stamp:
        try:
            _check(db)
        except ChangedWhileRead:
            connection.close()
            raise
    return connection


@atexit.register
def _check_unclosed() -> None:
    """A connection nobody closed was never asked. Nothing raised here changes the exit code
    any more, so end the process."""
    for db, count in _still_open.items():
        problem = _changed(db, _first_stamp[db]) if count else None
        if problem:
            print(f"read_db: {problem}", file=sys.stderr)
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(1)


def _statements(text: str):
    """The statements of TEXT; the last one may lack its semicolon."""
    sql = ""
    for line in text.splitlines(keepends=True):
        sql += line
        if sqlite3.complete_statement(sql):
            yield sql
            sql = ""
    if sql.strip():
        yield sql


def run_sql(con: sqlite3.Connection, text: str) -> None:
    for sql in _statements(text):
        cursor = con.execute(sql)
        for row in cursor:
            print("|".join("" if value is None else str(value) for value in row))
        if cursor.description:  # not after a trailing comment
            print()


def run_script(
    con: sqlite3.Connection, name: str, source: str, args: list[str]
) -> None:
    sys.argv = [name, *args]
    if name != "-":
        sys.path.insert(0, str(Path(name).resolve().parent))
    code = compile(source, "<stdin>" if name == "-" else name, "exec")
    exec(code, {"__name__": "__main__", "__file__": name, "con": con})


def _source(name: str) -> str:
    if name == "-":
        return sys.stdin.read()
    try:
        return Path(name).read_text(encoding="utf-8")
    except OSError as error:
        raise ReadError(f"cannot read {name}: {error}") from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="read_db.py",
        description="Run a SQL file or a Python script on a read-only connection to the "
        "research DB; works on a :ro mount with or without a -shm next to the DB.",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help=f"default {DEFAULT_DB}")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--sql", metavar="FILE", help="SQL statements; - is stdin")
    what.add_argument(
        "--py",
        nargs=argparse.REMAINDER,
        metavar="FILE [ARG ...]",
        help="Python script with the connection as `con`; - is stdin; comes last",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.sql is None and not args.py:
        parser.error("--py needs a FILE")
    db = Path(args.db)
    code: object = 0
    try:
        source = _source(args.sql if args.sql is not None else args.py[0])
        before = _stamp(db) if db.is_file() else None
        connection, immutable = open_db(db)
        with closing(connection):
            if args.sql is not None:
                run_sql(connection, source)
            else:
                try:
                    run_script(connection, args.py[0], source, args.py[1:])
                except SystemExit as stop:
                    code = stop.code
        if immutable and (problem := _changed(db, before)):
            raise ReadError(problem)
    except ReadError as error:
        print(f"read_db: {error}", file=sys.stderr)
        return 1
    except sqlite3.Error as error:
        if args.sql is None:
            raise  # the script's own error, with its traceback
        print(f"read_db: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    if code is None or isinstance(code, int):
        return code or 0
    print(code, file=sys.stderr)  # sys.exit("message")
    return 1


if __name__ == "__main__":
    sys.exit(main())
