"""Backfill a research history month by month, newest first (Issue #692).

Runs inside a detached container on the research volume
(docs/ops/RESEARCH_DB.md), never in a session's background shell: each month
is one ``python -m worker.cli backfill --start-date <first> --end-date <last>
--scope market --skip-news-list`` (a month is at most 23 weekdays, about ten minutes at three
seconds per host), so a stop loses at most the month in progress, and a rerun
of the same range skips the months the progress file records as done (the
backfill itself reuses its manifests too).

``--weekend-sessions`` (Issue #790) runs one single-day backfill per official
weekend session (``worker.sources.OFFICIAL_WEEKEND_SESSIONS``) in the range
instead, newest first.  A finished month's backfill is not sent again (its
request key is success), so the weekend sessions a month run never asked for
need their own one-day request keys.  The pause, the progress file and the
final check are the month mode's; its progress lines are ``weekend`` events,
so neither mode takes the other's lines for finished pieces.

Before each month it checks the Taipei time: from ``PAUSE_FROM`` (21:00, a
month's length before the 21:15 no-request rule) to ``PAUSE_UNTIL`` (23:30) it
sleeps until 23:30, so no request is sent while the production daily runs.

It refuses a run without ``STOCK_SESSION_BASIS_START`` set, and a database
without the research marker ``research-db.json`` next to it (``_refusal``): a
backfill before 2024-09-30 belongs in a research database only.  Progress and
each month's exit code and summary go to ``<data>/logs/history-backfill.jsonl``.

After the last month (also when one failed) it runs ``PRAGMA integrity_check``
and ``foreign_key_check`` on the database once and writes an ``integrity``
line; a result other than ``ok`` or any foreign-key row exits 3.  The monthly
backfills skip that check at the code head (#722), so a database damaged
midway (a month killed while writing, say) fails here, once per batch.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time as time_module
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

TAIPEI = timezone(timedelta(hours=8))
PAUSE_FROM = time(21, 0)
PAUSE_UNTIL = time(23, 30)
PROGRESS_NAME = "history-backfill.jsonl"
# Written next to stock.db when the research volume is built; never in the
# production volume (docs/ops/RESEARCH_DB.md, #701 review).
MARKER_NAME = "research-db.json"
MARKER_PURPOSE = "research_history"
# The whole-database check after the batch failed (#722 review): exit 3, apart
# from 1 (a month failed) and 2 (refused).
INTEGRITY_FAILED_EXIT = 3


def months_newest_first(first: date, last: date) -> list[tuple[date, date]]:
    """Calendar-month pieces of ``first``..``last``, the latest month first."""

    if first > last:
        raise ValueError(f"{first} is after {last}")
    pieces = []
    cursor = first
    while cursor <= last:
        month_end = date(
            cursor.year, cursor.month, monthrange(cursor.year, cursor.month)[1]
        )
        pieces.append((cursor, min(month_end, last)))
        cursor = month_end + timedelta(days=1)
    return pieces[::-1]


def pause_seconds(now: datetime) -> float:
    """Seconds to wait before a month may start at ``now`` (0 outside the pause)."""

    local = now.astimezone(TAIPEI)
    if not PAUSE_FROM <= local.time() < PAUSE_UNTIL:
        return 0.0
    resume = datetime.combine(local.date(), PAUSE_UNTIL, TAIPEI)
    return (resume - local).total_seconds()


def weekend_sessions_newest_first(
    first: date, last: date, sessions: Iterable[date]
) -> list[tuple[date, date]]:
    """One-day pieces for the listed weekend sessions in ``first``..``last``."""

    if first > last:
        raise ValueError(f"{first} is after {last}")
    days = sorted((day for day in set(sessions) if first <= day <= last), reverse=True)
    return [(day, day) for day in days]


def done_months(progress: Path, event: str = "month") -> set[tuple[str, str]]:
    """Pieces (``month`` or ``weekend`` lines) a previous run finished with exit 0."""

    if not progress.is_file():
        return set()
    done = set()
    for line in progress.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("event") == event and entry.get("exit") == 0:
            done.add((entry["start"], entry["end"]))
    return done


def _refusal(environ: dict[str, str], db: Path) -> str | None:
    """Why this run may not start; None for a research database.

    Inside the container the research and the production volumes are both
    ``/data/stock.db``, so a path cannot tell them apart.  The research volume
    carries ``MARKER_NAME`` next to the database (written when it is built,
    docs/ops/RESEARCH_DB.md); the production volume never does.
    """

    if not (environ.get("STOCK_SESSION_BASIS_START") or "").strip():
        return (
            "STOCK_SESSION_BASIS_START is not set: this is not a research database run"
        )
    marker = db.parent / MARKER_NAME
    try:
        purpose = json.loads(marker.read_text(encoding="utf-8")).get("purpose")
    except (OSError, ValueError, AttributeError):
        purpose = None
    if purpose != MARKER_PURPOSE:
        return (
            f"{marker} is missing or not a research marker "
            f'(expected {{"purpose": "{MARKER_PURPOSE}"}}): not a research database'
        )
    if not db.is_file():
        return f"{db} does not exist"
    return None


def run(
    first: date,
    last: date,
    *,
    data_dir: Path,
    environ: dict[str, str],
    backfill: Callable[[date, date], tuple[int, str]],
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    sleep: Callable[[float], None] = time_module.sleep,
    integrity: Callable[[], dict] | None = None,
    weekend_sessions: Iterable[date] | None = None,
) -> dict[str, int]:
    """Backfill the months not done yet, then check the whole database once.

    ``integrity`` (``check_database`` in ``main``) runs after the last month,
    also when a month failed or the loop raised, and its result is one
    ``integrity`` line of the progress file; ``counts["integrity_ok"]`` is 1
    or 0.  Each month's backfill skips the migration integrity check at the
    code head (#722), so this is where a damaged database fails.
    """

    if weekend_sessions is None:
        event, pieces = "month", months_newest_first(first, last)
    else:
        event = "weekend"
        pieces = weekend_sessions_newest_first(first, last, weekend_sessions)
    progress = data_dir / "logs" / PROGRESS_NAME
    progress.parent.mkdir(parents=True, exist_ok=True)
    finished = done_months(progress, event)
    counts = {"done_before": 0, "ok": 0, "failed": 0}

    def log(entry: dict) -> None:
        entry = {"at": now().isoformat(timespec="seconds"), **entry}
        with progress.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    start_line = {
        "event": "start",
        "first": first.isoformat(),
        "last": last.isoformat(),
    }
    if event == "weekend":
        start_line["mode"] = "weekend_sessions"
    log(start_line)
    try:
        for start, end in pieces:
            key = (start.isoformat(), end.isoformat())
            if key in finished:
                counts["done_before"] += 1
                continue
            wait = pause_seconds(now())
            if wait:
                log({"event": "pause", "seconds": round(wait)})
                sleep(wait)
            code, tail = backfill(start, end)
            log(
                {
                    "event": event,
                    "start": key[0],
                    "end": key[1],
                    "exit": code,
                    "tail": tail,
                }
            )
            counts["ok" if code == 0 else "failed"] += 1
    finally:
        if integrity is not None:
            result = integrity()
            log({"event": "integrity", **result})
            counts["integrity_ok"] = int(bool(result.get("ok")))
    log({"event": "end", **counts})
    return counts


def check_database(db: Path) -> dict:
    """``PRAGMA integrity_check`` and ``foreign_key_check`` on ``db``, read-only.

    ``ok`` only when integrity_check answers the single row ``ok`` and the
    foreign-key check returns no row; the first rows of either are kept.  A
    database that cannot be opened is not ok.
    """

    started = time_module.monotonic()
    result: dict = {"ok": False}
    try:
        connection = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            integrity_rows = [
                str(row[0])
                for row in connection.execute("PRAGMA integrity_check").fetchmany(5)
            ]
            violations = [
                list(row)
                for row in connection.execute("PRAGMA foreign_key_check").fetchmany(5)
            ]
        finally:
            connection.close()
        result.update(
            integrity_check=integrity_rows,
            foreign_key_violations=violations,
            ok=integrity_rows == ["ok"] and not violations,
        )
    except sqlite3.Error as error:
        result["error"] = f"{type(error).__name__}: {error}"
    result["seconds"] = round(time_module.monotonic() - started, 1)
    return result


def _worker_backfill(start: date, end: date) -> tuple[int, str]:
    completed = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "worker.cli",
            "backfill",
            "--start-date",
            start.isoformat(),
            "--end-date",
            end.isoformat(),
            "--scope",
            "market",
            # Working the news page's lists out reads all the news stored, for every
            # month again; a research database serves no news page (#1978).
            "--skip-news-list",
        ],
        capture_output=True,
        text=True,
    )
    summary = completed.stdout.strip()
    try:
        result = json.loads(summary)
        tail = json.dumps(
            {
                key: result.get(key)
                for key in (
                    "status",
                    "completed_dates",
                    "partial_dates",
                    "failed_dates",
                    "skipped_non_trading_dates",
                )
                if key in result
            },
            ensure_ascii=False,
        )
    except ValueError:
        tail = (summary or completed.stderr)[-500:]
    return completed.returncode, tail


def _official_weekend_sessions() -> frozenset[date]:
    # The container's backend is on sys.path (the tool runs next to worker.cli).
    from worker.sources import OFFICIAL_WEEKEND_SESSIONS

    return OFFICIAL_WEEKEND_SESSIONS


def main(
    argv: list[str] | None = None,
    *,
    backfill: Callable[[date, date], tuple[int, str]] | None = None,
    integrity: Callable[[Path], dict] = check_database,
) -> int:
    parser = argparse.ArgumentParser(prog="history_backfill.py", description=__doc__)
    parser.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    parser.add_argument("--to", dest="last", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--weekend-sessions",
        action="store_true",
        help="one single-day backfill per official weekend session in the range (#790)",
    )
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    data_dir = Path(environ.get("STOCK_DATA_DIR", "/data"))
    db = Path(environ.get("STOCK_DB_PATH", str(data_dir / "stock.db")))
    problem = _refusal(environ, db)
    if problem:
        print(json.dumps({"refused": [problem]}, ensure_ascii=False))
        return 2
    counts = run(
        args.first,
        args.last,
        data_dir=data_dir,
        environ=environ,
        backfill=backfill or _worker_backfill,
        integrity=lambda: integrity(db),
        weekend_sessions=_official_weekend_sessions()
        if args.weekend_sessions
        else None,
    )
    print(json.dumps(counts))
    if not counts.get("integrity_ok"):
        return INTEGRITY_FAILED_EXIT
    return 0 if counts["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
