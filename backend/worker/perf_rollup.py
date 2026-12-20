"""``worker.cli perf-rollup`` (#1668): the daily rollup of the API's timing lines into ``perf_rollups``.

serve runs it every day at 05:10 Taipei (``serve.PERF_ROLLUP_TIME``). One run rolls up every closed Taipei day that still
has its ``<data>/logs/perf/api-YYYYMMDD.jsonl`` (a day missed while the host slept is caught up; a rerun writes the same
rows), then deletes the files older than 14 days and the rows older than 400 (``app.perf_trend.run_rollup``). It reads only
those files and the run tables (``schedule_runs``, ``ingestion_runs``) and writes only ``perf_rollups``.

Its own lock (``locks/perf-rollup.lock``: a second run records ``already_running``), no log file of its own: one JSON line on
stdout, which serve's container log keeps. Maintenance mode skips it (it writes the database; read at the start and again right before the commit); the
next day's run covers the day. Exit 0 also for ``skipped``; 1 when the rollup failed (nothing is committed then).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone

from . import job

LOCK = "perf-rollup"
TIME_LIMIT_MINUTES = 10.0


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        help="台北日（YYYY-MM-DD；預設今天）：彙總它之前的每一天",
    )
    parser.add_argument(
        "--trigger", default="manual", help="觸發來源（serve 傳 scheduler）"
    )


def _say(**fields) -> None:
    print(json.dumps(fields, ensure_ascii=False, sort_keys=True), flush=True)


def run(args: argparse.Namespace) -> int:
    from app import perf_timing, perf_trend
    from app.config import DATA_DIR
    from app.db import SessionLocal

    # The api's data directory (STOCK_DATA_DIR; serve passes its own): its database, its perf logs, its locks.
    data_dir = DATA_DIR
    today = args.today or datetime.now(perf_timing.TAIPEI).date()
    if job.maintenance_state(data_dir):
        _say(job=LOCK, status="skipped", reason="maintenance", today=today.isoformat())
        return 0
    lock = job.FileLock(job.lock_path(data_dir, LOCK))
    if not lock.acquire():
        _say(
            job=LOCK,
            status="skipped",
            reason="already_running",
            today=today.isoformat(),
        )
        return 0
    try:
        log_dir = data_dir.joinpath(*perf_timing.PERF_LOG_SUBDIR)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        session = SessionLocal()
        try:
            result = perf_trend.run_rollup(session, log_dir, today, now)
            if job.maintenance_state(data_dir):
                # Turned on while the rollup ran (a deploy, an init-db): the database may be mid-change, write nothing.
                session.rollback()
                _say(
                    job=LOCK,
                    status="skipped",
                    reason="maintenance",
                    today=today.isoformat(),
                )
                return 0
            session.commit()
        except Exception as exc:  # noqa: BLE001 - one line for the container log, exit 1
            session.rollback()
            _say(
                job=LOCK,
                status="failed",
                today=today.isoformat(),
                error=f"{type(exc).__name__}: {exc}",
                trigger=args.trigger,
            )
            print(
                f"warning: perf_rollup {today} failed: {type(exc).__name__}",
                file=sys.stderr,
            )
            return 1
        finally:
            session.close()
        _say(
            job=LOCK,
            status="success",
            today=today.isoformat(),
            trigger=args.trigger,
            **result,
        )
        return 0
    finally:
        lock.release()
