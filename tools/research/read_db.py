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

FILE ``-`` is stdin (``docker run -i``). Another tool can import ``open_db`` instead.

An immutable read takes no lock. When, by the end, a side file is there or the main file's
mtime or size changed, a writer opened the database meanwhile: exit 1, do not use the output.
"""

from __future__ import annotations

import argparse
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
        if immutable and (_side_files(db) or _stamp(db) != before):
            raise ReadError(
                f"{db} changed while it was read immutable (no side files at the start): "
                "a writer opened it meanwhile. Do not use the output; rerun"
            )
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
