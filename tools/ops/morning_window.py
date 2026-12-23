"""The morning window deploy.sh refuses on a trading day (#1618).

On a Taipei trading day the scheduler runs the morning list and its message between 08:10
and 08:50: adr at 08:11 (#1792), night at 08:15, preopen at 08:20, premarket-ai, ai-list and ai-short at 08:21,
notify at 08:45 (backend/worker/serve.py; docs/ops/SCHEDULING.md). Each takes a lock of its
own (adr, night, preopen, premarket_ai, ai_list, ai_short, notify), none of them the daily, news
or watchdog lock deploy.sh holds, so its lock check does not see them; a deploy that
recreates the scheduler then kills the run (12/16: notify's first round at
08:45, #1603). tools/ops/deploy.sh refuses inside the window instead, both ends included:
08:10:00 to 08:50:00 is refused, 08:09:59 and 08:50:01 are not. The window is fixed here,
not read from the scheduler (deploy.sh runs on the host, without the backend's packages,
and the scheduler that runs may be another version); backend/tests/test_deploy_window.py
fails when a morning trigger moves out of it.

Two commands, both printing one line:

  window [NOW]            on the host, standard library only. NOW is an ISO time with an
                          offset (deploy.sh passes DEPLOY_NOW, the tests' clock), else the
                          real clock. ``inside <date> <date>T08:50:01`` on a Monday to Friday
                          inside the window (the Taipei date, then when a deploy may run
                          again), else ``outside``. Exit 64 for a NOW that is not one.
  calendar <date> [DB]    piped on stdin to ``python -`` in the running scheduler (or api)
                          container, the volume's DB opened read-only: ``trading`` or
                          ``closed`` by worker.notify.is_trading_day, the rule notify,
                          preopen, premarket-ai and ai-list use to skip a closed day (a date
                          the stored calendar does not mark closed is a session). Exit 2 when
                          the DB or its calendar cannot be read.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, time, timedelta, timezone

# Taipei has kept UTC+8 without summer time since 1980; a fixed offset needs no tz database
# (Python on Windows may have none).
TAIPEI = timezone(timedelta(hours=8))
# Both ends included: a minute before the first morning trigger (adr 08:11) to five minutes past notify's
# 08:45, which took under a minute a round (12/16: the second round 08:45:34).
START = time(8, 10, 0)
END = time(8, 50, 0)


def taipei(now: str | None) -> datetime:
    """NOW (ISO, with an offset) or the real clock, in Taipei, to the second."""

    if now is None:
        moment = datetime.now(TAIPEI)
    else:
        # Python before 3.11 reads no Z.
        moment = datetime.fromisoformat(
            now[:-1] + "+00:00" if now.endswith("Z") else now
        )
        if moment.tzinfo is None:
            raise ValueError(f"no offset: {now}")
    return moment.astimezone(TAIPEI).replace(microsecond=0)


def window(moment: datetime) -> str:
    """``inside <date> <reopen>`` or ``outside`` for MOMENT (Taipei)."""

    if moment.weekday() >= 5 or not START <= moment.time() <= END:
        return "outside"
    reopen = datetime.combine(moment.date(), END) + timedelta(seconds=1)
    return f"inside {moment.date().isoformat()} {reopen.isoformat()}"


def calendar(day: date, db_path: str) -> str:
    """``trading`` or ``closed`` for DAY by the stored calendar of the DB at DB_PATH."""

    import sqlite3
    from pathlib import Path

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from worker.notify import is_trading_day

    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(db_path)
    uri = path.resolve().as_uri() + "?mode=ro"
    engine = create_engine(
        "sqlite://", creator=lambda: sqlite3.connect(uri, uri=True, timeout=10)
    )
    try:
        with Session(engine) as db:
            return "trading" if is_trading_day(db, day) else "closed"
    finally:
        engine.dispose()


def main(argv: list[str]) -> int:
    if argv[:1] == ["window"] and len(argv) <= 2:
        try:
            moment = taipei(argv[1] if len(argv) == 2 else None)
        except ValueError as error:
            print(f"不是含時區的 ISO 時間：{error}", file=sys.stderr)
            return 64
        print(window(moment))
        return 0
    if argv[:1] == ["calendar"] and len(argv) in (2, 3):
        try:
            day = date.fromisoformat(argv[1])
        except ValueError:
            print(f"不是日期：{argv[1]}", file=sys.stderr)
            return 64
        try:
            print(calendar(day, argv[2] if len(argv) == 3 else "/data/stock.db"))
        except Exception as error:  # noqa: BLE001 - any failure is "cannot be read"
            print(f"讀不到休市表：{type(error).__name__}: {error}", file=sys.stderr)
            return 2
        return 0
    print(
        "usage: morning_window.py window [NOW] | calendar <date> [DB]", file=sys.stderr
    )
    return 64


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
