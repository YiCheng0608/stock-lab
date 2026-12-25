"""The two connect_read_only of tools/research read the research DB by read_db.py's rule (#1881).

On the ``:ro`` research volume their own ``mode=ro`` failed once the last writer took the -shm
along (#1875).  A run whose database was changed while it was read immutable does not finish."""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "tools" / "research"
MODULES = ("research_report", "regime_report")
COUNT = "SELECT count(*) FROM market_bars"
HEAD = f"""
import os, pathlib, sys
sys.path.insert(0, {str(RESEARCH)!r})
import MODULE as report
db = pathlib.Path(sys.argv[1])
def rows(con):
    return con.execute({COUNT!r}).fetchone()[0]
def writer():
    os.chmod(db.parent, 0o755)
    pathlib.Path(f"{{db}}-wal").touch()
"""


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
            writer.execute("CREATE TABLE market_bars (trading_date TEXT)")
            for day in ("2026-10-20", "2026-10-21"):
                writer.execute("INSERT INTO market_bars VALUES (?)", (day,))
                writer.commit()
                if day == "2026-10-20" or not sides:
                    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            for side in ("", *sides):
                shutil.copyfile(f"{live}{side}", f"{db}{side}")
        read_only_dir(db.parent)
        return db

    return make


def run(module: str, db: Path, script: str) -> subprocess.CompletedProcess[str]:
    code = HEAD.replace("MODULE", module) + script
    return subprocess.run(
        [sys.executable, "-B", "-c", code, str(db)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


READ = "con = report.connect_read_only(db)\nprint(rows(con))\ncon.close()\n"


@pytest.mark.parametrize("module", MODULES)
@pytest.mark.parametrize("sides", [("-wal", "-shm"), ()], ids=["shm", "no-side-file"])
def test_every_row_is_read_with_and_without_a_shm(research, module, sides) -> None:
    result = run(module, research(*sides), READ)
    assert (result.returncode, result.stdout) == (0, "2\n"), result.stderr


@pytest.mark.parametrize("module", MODULES)
def test_a_wal_it_cannot_open_is_refused_and_not_read_immutable(
    research, module
) -> None:
    db = research("-wal")
    # immutable would answer, one row short
    uri = db.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as con:
        assert con.execute(COUNT).fetchone()[0] == 1
    result = run(module, db, READ)
    assert (result.returncode, result.stdout) == (1, "")
    assert "unable to open database file" in result.stderr
    assert f"-wal ({Path(f'{db}-wal').stat().st_size} bytes)" in result.stderr


@pytest.mark.parametrize("module", MODULES)
def test_the_connection_cannot_write(research, module) -> None:
    script = "report.connect_read_only(db).execute('DELETE FROM market_bars')\n"
    result = run(module, research(), script)
    assert result.returncode == 1
    assert "readonly database" in result.stderr


ENGINE = (
    "from sqlalchemy import create_engine, text\n"
    "engine = create_engine('sqlite://', creator=lambda: report.connect_read_only(db))\n"
    "with engine.connect() as con:\n"
    f"    print(con.execute(text({COUNT!r})).scalar())\n"
    "    writer()\n"
)
CHANGED = {
    # as every tool closes it; the tool's own `except Exception` does not hide it
    "closed": "con = report.connect_read_only(db)\n"
    "try:\n    rows(con)\n    writer()\n    con.close()\n"
    "except Exception:\n    pass\n"
    "print('finished')\n",
    # between two connections of one run
    "opened-again": "con = report.connect_read_only(db)\nrows(con)\ncon.close()\n"
    "writer()\nreport.connect_read_only(db)\nprint('finished')\n",
    "engine": ENGINE + "engine.dispose()\nprint('finished')\n",
    "never-closed": "con = report.connect_read_only(db)\nrows(con)\nwriter()\n",
}


@pytest.mark.parametrize("module", MODULES)
@pytest.mark.parametrize("how", CHANGED)
def test_a_database_changed_while_read_ends_the_run(research, module, how) -> None:
    result = run(module, research(), CHANGED[how])
    assert result.returncode == 1, result.stdout + result.stderr
    assert "finished" not in result.stdout
    assert "Do not use the output" in result.stderr


@pytest.mark.parametrize("module", MODULES)
def test_a_change_found_in_a_thread_still_ends_the_process(research, module) -> None:
    """A thread drops the SystemExit of the close; the check at exit gives the 1."""
    script = (
        "import threading\n"
        "def work():\n"
        "    con = report.connect_read_only(db)\n    rows(con)\n    writer()\n"
        "    con.close()\n"
        "thread = threading.Thread(target=work)\nthread.start()\nthread.join()\n"
    )
    result = run(module, research(), script)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Do not use the output" in result.stderr


@pytest.mark.parametrize("module", MODULES)
def test_a_writer_after_the_last_close_is_not_the_runs(research, module) -> None:
    result = run(module, research(), READ + "writer()\n")
    assert (result.returncode, result.stdout) == (0, "2\n"), result.stderr


def test_a_changed_main_file_counts_as_a_side_file_does(research) -> None:
    script = (
        "con = report.connect_read_only(db)\nrows(con)\n"
        "os.chmod(db, 0o644)\nos.utime(db, ns=(1, 1))\ncon.close()\n"
    )
    result = run("research_report", research(), script)
    assert result.returncode == 1
    assert "Do not use the output" in result.stderr
