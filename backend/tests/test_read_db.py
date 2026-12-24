"""tools/research/read_db.py, the one way to read the research DB (#1865).

``old_way`` is what docs/ops/RESEARCH_DB.md taught: ``mode=ro`` on a ``:ro`` mount. It fails
once the last writer closed and took the -shm along; read_db.py reads that state too, and
refuses, with the next step, the one it cannot read whole."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from app.json_storage import pack

ROOT = Path(__file__).resolve().parents[2]
READ_DB = ROOT / "tools" / "research" / "read_db.py"
COUNT = "SELECT count(*) FROM market_bars;\n"
LONG_JSON = '{"market": "' + "TWSE " * 100 + '"}'


def run(db: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(READ_DB), "--db", str(db), *args],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def old_way(db: Path) -> int:
    uri = db.as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        return con.execute(COUNT).fetchone()[0]


def immutable_way(db: Path) -> int:
    uri = db.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        return con.execute(COUNT).fetchone()[0]


def state(db: Path) -> dict[str, tuple[int, str]]:
    return {
        p.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        for p in db.parent.iterdir()
    }


@pytest.fixture
def research(tmp_path: Path, read_only_dir):
    """A read-only directory with a WAL database of two rows, the second still only in the
    -wal, and the given side files; with none, both rows are in the main file."""

    def make(*sides: str) -> Path:
        live = tmp_path / "live" / "stock.db"
        live.parent.mkdir()
        db = tmp_path / "volume" / "stock.db"
        db.parent.mkdir()
        with closing(sqlite3.connect(live)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("CREATE TABLE market_bars (trading_date TEXT, j TEXT)")
            row = "INSERT INTO market_bars VALUES (?, ?)"
            writer.execute(row, ("2026-10-20", pack(LONG_JSON)))
            writer.commit()
            writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            writer.execute(row, ("2026-10-21", None))
            writer.commit()
            if not sides:
                writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            for side in ("", *sides):
                shutil.copyfile(f"{live}{side}", f"{db}{side}")
        read_only_dir(db.parent)
        return db

    return make


def test_a_db_with_its_shm_is_read_with_the_rows_of_the_wal(research) -> None:
    db = research("-wal", "-shm")
    before = state(db)
    assert old_way(db) == 2
    result = run(db, "--sql", "-", stdin=COUNT)
    assert (result.returncode, result.stdout) == (0, "2\n\n"), result.stderr
    assert state(db) == before


def test_a_db_with_no_side_file_is_read_where_the_old_way_fails(research) -> None:
    db = research()
    before = state(db)
    # "unable to open database file" on a :ro mount; the message of a directory without
    # write permission is another one.
    with pytest.raises(sqlite3.OperationalError):
        old_way(db)
    result = run(db, "--sql", "-", stdin=COUNT)
    assert (result.returncode, result.stdout) == (0, "2\n\n"), result.stderr
    assert state(db) == before


def test_a_wal_it_cannot_open_is_refused_and_never_read_immutable(research) -> None:
    db = research("-wal")
    before = state(db)
    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        old_way(db)
    # Why: immutable answers, one row short, and says nothing.
    assert immutable_way(db) == 1
    script = "print('ran', con.execute('SELECT count(*) FROM market_bars').fetchone())"
    for args, stdin in ((("--sql", "-"), COUNT), (("--py", "-"), script)):
        result = run(db, *args, stdin=stdin)
        assert result.returncode == 1
        assert result.stdout == ""
        assert "unable to open database file" in result.stderr
        assert f"-wal ({Path(f'{db}-wal').stat().st_size} bytes)" in result.stderr
        assert "without :ro" in result.stderr
        assert "Traceback" not in result.stderr
    assert state(db) == before


def test_the_next_step_for_a_wal_reads_every_row(research) -> None:
    """What the refusal says to do: the same command on a writable mount."""
    db = research("-wal")
    db.parent.chmod(0o755)
    for path in db.parent.iterdir():
        path.chmod(0o644)
    result = run(db, "--sql", "-", stdin=COUNT)
    assert (result.returncode, result.stdout) == (0, "2\n\n"), result.stderr


def test_sql_file_statements_comments_nulls_and_compressed_json(
    research, tmp_path: Path
) -> None:
    db = research()
    sql = tmp_path / "q.sql"
    sql.write_text(
        "-- 兩句\nSELECT trading_date, j IS NULL, NULL FROM market_bars;\n"
        "SELECT substr(json_extract(sl_json(j), '$.market'), 1, 4)\n"
        "  FROM market_bars WHERE j IS NOT NULL;\n"
        "SELECT 'no semicolon'\n-- 結尾\n",
        encoding="utf-8",
    )
    result = run(db, "--sql", str(sql))
    assert result.returncode == 0, result.stderr
    assert result.stdout == "2026-10-20|0|\n2026-10-21|1|\n\nTWSE\n\nno semicolon\n\n"


def test_script_gets_the_connection_its_arguments_and_its_exit_code(
    research, tmp_path: Path
) -> None:
    db = research()
    script = tmp_path / "check.py"
    script.write_text(
        "import sys\n"
        "def rows():\n"
        "    return con.execute('SELECT count(*) FROM market_bars').fetchone()[0]\n"
        "print(__name__, rows(), sys.argv[1:])\n"
        "sys.exit(3)\n",
        encoding="utf-8",
    )
    result = run(db, "--py", str(script), "--start", "2026-01-01")
    assert result.returncode == 3, result.stderr
    assert result.stdout == "__main__ 2 ['--start', '2026-01-01']\n"
    failed = run(db, "--py", "-", stdin="sys_exit_is_not_defined\n")
    assert failed.returncode == 1
    assert "NameError" in failed.stderr


def test_writes_and_bad_sql_fail_on_one_line(research) -> None:
    db = research("-wal", "-shm")
    before = state(db)
    for sql in ("DELETE FROM market_bars;", "SELECT nope FROM market_bars;"):
        result = run(db, "--sql", "-", stdin=sql)
        assert result.returncode == 1
        assert result.stderr.startswith("read_db: ")
        assert result.stderr.count("\n") == 1
    assert state(db) == before


@pytest.mark.parametrize("trace", ["side-file", "mtime"])
def test_an_immutable_read_a_writer_met_is_not_to_be_used(research, trace) -> None:
    """immutable takes no lock, so a writer opening the database meanwhile shows only in
    what it leaves: a side file, or the main file's mtime after its checkpoint."""
    db = research()
    writer = {
        "side-file": "pathlib.Path(sys.argv[1] + '-wal').touch()",
        "mtime": "os.utime(sys.argv[1], ns=(1, 1))",
    }[trace]
    script = (
        "import os, pathlib, sys\n"
        "os.chmod(os.path.dirname(sys.argv[1]), 0o755)\n"
        f"{writer}\nprint('done')\nsys.exit(0)\n"
    )
    result = run(db, "--py", "-", str(db), stdin=script)
    assert result.returncode == 1
    assert "Do not use the output" in result.stderr


def test_a_missing_db_or_script_is_named(tmp_path: Path) -> None:
    missing = tmp_path / "stock.db"
    result = run(missing, "--sql", "-", stdin=COUNT)
    assert result.returncode == 1
    assert f"{missing} is not a file" in result.stderr
    assert not missing.exists()
    result = run(missing, "--py", str(tmp_path / "no.py"))
    assert result.returncode == 1
    assert "no.py" in result.stderr
    assert run(missing, "--py").returncode == 2
