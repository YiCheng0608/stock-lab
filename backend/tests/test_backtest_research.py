"""tools/research/backtest_research.py (#318): guards and one run on the verify fixture."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from test_daily_gate import no_real_log  # noqa: E402, F401

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "research" / "backtest_research.py"

spec = importlib.util.spec_from_file_location("backtest_research", SCRIPT)
research = importlib.util.module_from_spec(spec)
spec.loader.exec_module(research)


MEMINFO = "MemTotal:        8132484 kB\nMemFree:          618808 kB\n"


@pytest.mark.skipif(sys.platform == "win32", reason="Linux /proc/meminfo")
def test_free_memory_is_mem_available_not_mem_free(tmp_path, monkeypatch):
    """#752: right after a large file the page cache leaves MemFree near zero;
    MemAvailable counts it as reclaimable."""

    monkeypatch.setattr(
        research.os, "sysconf", lambda name: 1024 if "PAGE" in name else 0
    )
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(MEMINFO + "MemAvailable:    6888980 kB\n", encoding="ascii")
    assert research.free_memory_gb(meminfo) == pytest.approx(6888980 / 2**20)


@pytest.mark.skipif(sys.platform == "win32", reason="Linux /proc/meminfo")
def test_free_memory_falls_back_without_mem_available(tmp_path, monkeypatch):
    pages = {"SC_AVPHYS_PAGES": 2**18, "SC_PAGE_SIZE": 4096}  # 1 GiB
    monkeypatch.setattr(research.os, "sysconf", lambda name: pages[name])
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(MEMINFO, encoding="ascii")  # an old kernel: no MemAvailable
    assert research.free_memory_gb(meminfo) == 1.0
    assert research.free_memory_gb(tmp_path / "missing") == 1.0


def test_the_production_database_is_refused(tmp_path):
    production = tmp_path / "Stock-Lab-Data" / "stock.db"
    data_dir = tmp_path / "data"

    assert "stock-lab-data" in research.production_problem(production, {})
    assert "STOCK_DATA_DIR" in research.production_problem(
        data_dir / "stock.db", {"STOCK_DATA_DIR": str(data_dir)}
    )
    assert (
        research.production_problem(
            tmp_path / "copy" / "stock.db", {"STOCK_DATA_DIR": str(data_dir)}
        )
        is None
    )


@pytest.mark.parametrize(
    ("utc", "refused"),
    [
        # #466: the daily runs at 21:30 and 23:00.
        ((10, 30), False),  # 18:30 Taipei
        # #1838: nothing starts from 21:15, and here no log says the daily is done.
        ((13, 14), False),  # 21:14 Taipei
        ((13, 15), True),
        ((13, 30), True),
        ((15, 29), True),
        ((15, 30), False),  # 23:30 Taipei
    ],
)
def test_the_daily_window_is_refused(utc, refused):
    now = datetime(2026, 10, 28, *utc, tzinfo=timezone.utc)
    assert (research.daily_window_problem(now) is not None) is refused


def test_a_hard_link_to_the_production_file_is_refused(tmp_path):
    # Stand-ins only: the real production file is never linked or opened.
    production = tmp_path / "prod" / "stock.db"
    production.parent.mkdir()
    production.write_bytes(b"production")
    link = tmp_path / "other" / "hard.db"
    link.parent.mkdir()
    os.link(production, link)
    copy = tmp_path / "other" / "copy.db"
    copy.write_bytes(production.read_bytes())

    assert "same file" in research.production_problem(link, {}, [production])
    assert research.production_problem(copy, {}, [production]) is None
    # A missing production file (or --db) falls back to the path checks.
    missing = [tmp_path / "gone" / "stock.db"]
    assert research.production_problem(link, {}, missing) is None
    assert research.production_problem(tmp_path / "none.db", {}, [production]) is None
    assert research.production_files({"STOCK_DATA_DIR": "D:/data"})[1] == Path(
        "D:/data/stock.db"
    )


def test_the_window_check_follows_its_clock_and_a_pause_prints_the_rerun():
    times = iter(
        datetime(2026, 10, 28, 13, minute, tzinfo=timezone.utc) for minute in (29, 30)
    )
    check = research.window_check(lambda: next(times))

    assert check() is None and "21:30" in check()
    assert research.paused({"error": "BacktestPaused: Taipei time 21:30 ..."})
    assert not research.paused({"error": "RuntimeError: boom"})
    assert research.rerun_command(["--db", "x.db", "--force", "--ablate", "all"])[
        2:
    ] == ["--db", "x.db", "--ablate", "all"]


def test_a_refused_run_writes_nothing(tmp_path):
    production = tmp_path / "stock-lab-data" / "stock.db"
    production.parent.mkdir()
    production.write_bytes(b"")
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--db", str(production)]
        + ["--start", "2026-10-01", "--end", "2026-10-02", "--min-free-gb", "0"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 2
    assert "stock-lab-data" in json.loads(result.stdout)["refused"][0]
    assert production.read_bytes() == b""


def test_a_run_on_the_fixture_database_reports_each_strategy(tmp_path):
    built = subprocess.run(
        [sys.executable, "-B", str(ROOT / "tools" / "verify" / "fixture_db.py")]
        + ["--dest", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert built.returncode == 0, built.stderr
    with closing(sqlite3.connect(tmp_path / "stock.db")) as connection:
        (end,) = connection.execute(
            "SELECT max(trading_date) FROM market_bars"
        ).fetchone()
    result = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--db", str(tmp_path / "stock.db")]
        + ["--start", end, "--end", end, "--min-free-gb", "0"]
        + ["--ablate", "breakout_v3:volume", "pullback_v4:trend"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    if research.daily_window_problem(datetime.now(timezone.utc), stops=True):
        assert result.returncode == 2 and "(daily job)" in result.stdout
        return
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["registry"] == [
        "breakout_v3",
        "pullback_v4",
        "breakout_v3_ablate_volume",
        "pullback_v4_ablate_trend",
    ]
    assert report["status"] == "success" and report["score_sessions"] == 1
    assert set(report["strategies"]) == set(report["registry"])
    assert len({item["signals"] for item in report["strategies"].values()}) == 1
    assert report["peak_working_set_gb"] > 0
    assert report["largest_wal_gb"] >= 0
