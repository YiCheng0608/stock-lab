"""Whether the evening's daily leaves room for other heavy work (#1838): the one judgement.

The scheduled daily runs at 21:30 and again at 23:00 (backend/worker/serve.py, #466).
From 21:15 Taipei nothing heavy starts, and what can stop between two items stops at 21:30.
The evening opens again before 23:30 when the log of the day's daily says so:

- **until 22:50** once the 21:30 round succeeded: ``trigger=scheduler``, started at 21:30
  or later, ``end exit=0`` and the result it printed is ``"status": "success"``. The exit
  alone is not enough: a round skipped (low memory, maintenance) and a closed day exit 0
  too. Partial (exit 2) does not open: 23:00 is then the real collect.
- **after 23:00** once that round has ended with ``exit=0`` as well (its result is
  normally ``skipped``). At 23:30 everything is open, whatever the log says.

A last round with a start line and no end line keeps it closed, and so does a round skipped
as ``already_running``: another daily then holds the lock, and its own end line may still be
to come behind the skipped round's (PR #1843 review). So does anything that cannot
be read or understood (no log, no docker, a timeout, a line of another shape, another day's
log): every error is "not open", never an exception for the caller.

Who asks what:

- ``start_problem(now, stops=…)``: may a run start. In the opening before 22:50 a run that
  cannot stop by itself (``stops`` False) also needs ``STOCK_RUN_MINUTES``, its estimate in
  minutes, and now plus the estimate must not pass 22:50. The variable only narrows: it opens
  nothing by itself, and outside the opening it is not read.
- ``stop_problem(now)``: must a run that can stop do so now (21:30, 22:50).
- ``hold(now)``: does the coordinator dispatch nothing now (event_queue.py, slots.py).

Where the log is read, the first that applies: ``/daily-logs`` when it is there (a container
with the production logs mounted read only, docs/ops/RESEARCH_DB.md); the day's file in
``$STOCK_DATA_DIR/logs`` (the scheduler container); ``docker exec`` in the production
scheduler container (the host), DOCKER_TIMEOUT seconds in all. Read only.

    python3.12 tools/ops/daily_gate.py check --minutes N [--stops]   before a `docker run`:
        exit 0 it may start, 1 it may not (the reason is printed), 64 bad arguments
    python3.12 tools/ops/daily_gate.py replay LOG...                 one line per evening of the
        daily logs given (.log or .log.gz): when it opens, closes and opens again
"""

from __future__ import annotations

import argparse
import gzip
import importlib.util
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable

TAIPEI = timezone(timedelta(hours=8))
# Minutes after midnight. The window itself is workflow.json's daily_window (#1433).
DEFAULT_WINDOW = ("21:30", "23:30")
START_MARGIN = 15  # nothing starts from this long before the window: 21:15
GUARD = 22 * 60 + 50  # closed again before the 23:00 round
RETRY = 23 * 60
MINUTES_ENV = "STOCK_RUN_MINUTES"
MOUNTED_LOGS = Path("/daily-logs")
CONTAINER_LOGS = "/data/logs"
DOCKER_TIMEOUT = 5.0
# A run that asks before every item reads the log at most this often.
REREAD_SECONDS = 60

# The lines kept of a log (one is 6 MB, nearly all of it the printed result): the wrapper's,
# and the result's own top-level status (json.dumps indent=2).
KEPT = r'^(===== |  "status": )'
_KEPT = re.compile(KEPT)
_START = re.compile(r"^===== (\S+) start job=daily trigger=(\S+) date=(\S+) ")
_END = re.compile(r"^===== (\S+) end exit=(-?\d+) ")
_SKIPPED = re.compile(r"^===== skipped reason=(\S+)")
_STATUS = re.compile(r'^  "status": "([^"]*)",?$')

Read = Callable[[datetime], str]


@dataclass
class Round:
    started: datetime
    trigger: str
    date: str
    ended: datetime | None = None
    exit: int | None = None
    statuses: list[str] = field(default_factory=list)
    skipped: str | None = None


@dataclass(frozen=True)
class Verdict:
    """``until``: open up to this moment; None and ``open``: open with no end tonight."""

    open: bool
    until: datetime | None = None
    reason: str = ""


def _clock(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _minutes(local: datetime) -> int:
    return local.hour * 60 + local.minute


def _at(local: datetime, minutes: int) -> datetime:
    return local.replace(
        hour=minutes // 60, minute=minutes % 60, second=0, microsecond=0
    )


def window() -> tuple[int, int]:
    """workflow.json's daily_window in minutes; DEFAULT_WINDOW when it cannot be read."""

    try:
        config = sys.modules.get("workflow_config")
        if config is None:
            path = Path(__file__).resolve().with_name("workflow_config.py")
            spec = importlib.util.spec_from_file_location("workflow_config", path)
            config = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(config)
            sys.modules["workflow_config"] = config
        pair = config.get("daily_window")
        start, end = (int(text[:2]) * 60 + int(text[3:]) for text in pair)
    except (Exception, SystemExit):
        start, end = (int(t[:2]) * 60 + int(t[3:]) for t in DEFAULT_WINDOW)
    return start, end


def start_window() -> tuple[int, int]:
    """When nothing starts: from START_MARGIN before the window."""

    start, end = window()
    return start - START_MARGIN, end


# --- the judgement ----------------------------------------------------------------------


def rounds(lines: Iterable[str], now: datetime) -> list[Round]:
    """The day's rounds as the log had them at NOW (later lines are not there yet)."""

    found: list[Round] = []
    for line in lines:
        if match := _START.match(line):
            started = datetime.fromisoformat(match[1])
            if started > now:
                break
            found.append(Round(started, match[2], match[3]))
        elif match := _END.match(line):
            ended = datetime.fromisoformat(match[1])
            if ended > now:
                break
            if not found or found[-1].ended is not None:
                raise ValueError("an end line without its start line")
            found[-1].ended, found[-1].exit = ended, int(match[2])
        elif (match := _SKIPPED.match(line)) and found:
            found[-1].skipped = match[1]
        elif (match := _STATUS.match(line)) and found:
            found[-1].statuses.append(match[1])
        elif line.startswith("===== ") and re.search(r" (start|end) ", line):
            raise ValueError("a start or end line of another shape")
    day = now.astimezone(TAIPEI).date()
    return [r for r in found if r.started.astimezone(TAIPEI).date() == day]


def judge(text: str, now: datetime) -> Verdict:
    """The evening at NOW (aware, inside the window) by its log's TEXT."""

    local = now.astimezone(TAIPEI)
    start, _end = window()
    today = rounds(text.splitlines(), now)
    if not today:
        return Verdict(False, reason="no daily of today in the log")
    if any(r.skipped == "already_running" for r in today):
        return Verdict(False, reason="a daily was running when another started")
    if today[-1].ended is None:
        return Verdict(False, reason="a daily is running (no end line)")
    scheduled = [
        r
        for r in today
        if r.trigger == "scheduler" and r.date in ("default", local.date().isoformat())
    ]

    def began(r: Round) -> int:
        return _minutes(r.started.astimezone(TAIPEI))

    if not any(
        start <= began(r) < RETRY and r.exit == 0 and r.statuses == ["success"]
        for r in scheduled
    ):
        return Verdict(False, reason=f"no {_clock(start)} daily ended with success")
    if _minutes(local) < GUARD:
        return Verdict(True, until=_at(local, GUARD))
    retries = [r for r in scheduled if began(r) >= RETRY]
    if not retries:
        return Verdict(False, reason=f"the {_clock(RETRY)} daily has not run yet")
    if retries[-1].exit != 0:
        return Verdict(False, reason=f"the {_clock(RETRY)} daily did not exit 0")
    return Verdict(True)


# --- reading the log --------------------------------------------------------------------


def _open_log(path: Path):
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open(encoding="utf-8", errors="replace")


def kept_lines(path: Path) -> str:
    with _open_log(path) as handle:
        return "".join(line for line in handle if _KEPT.match(line))


def _docker_log(name: str) -> str:
    deadline = time.monotonic() + DOCKER_TIMEOUT
    docker = os.environ.get("STOCK_EVENTS_DOCKER") or "docker"

    def call(*args: str) -> str:
        done = subprocess.run(
            [docker, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=max(deadline - time.monotonic(), 0.01),
            check=True,
        )
        return done.stdout.decode("utf-8", errors="replace")

    project = os.environ.get("STOCK_COMPOSE_PROJECT")
    if not project:
        project = sys.modules["workflow_config"].get("compose_project")
    if not project:
        raise RuntimeError("no compose project")
    labels = {"project": project, "service": "scheduler", "oneoff": "False"}
    filters = [
        part
        for key, value in labels.items()
        for part in ("--filter", f"label=com.docker.compose.{key}={value}")
    ]
    container = call("ps", *filters, "--format", "{{.ID}}").split()[0]
    return call("exec", container, "grep", "-E", KEPT, f"{CONTAINER_LOGS}/{name}")


def read_log(now: datetime) -> str:
    """The kept lines of today's daily log; raises when they cannot be had."""

    name = f"daily-{now.astimezone(TAIPEI):%Y%m%d}.log"
    if MOUNTED_LOGS.is_dir():
        return kept_lines(MOUNTED_LOGS / name)
    data = os.environ.get("STOCK_DATA_DIR")
    if data and (Path(data) / "logs" / name).is_file():
        return kept_lines(Path(data) / "logs" / name)
    window()  # loads workflow_config for the compose project
    return _docker_log(name)


# The last reading: (when, the day, the text or the exception).
_last: list = []


def verdict(now: datetime, read: Read | None = None) -> Verdict:
    """judge() of the log read now, or within REREAD_SECONDS; closed on any error."""

    try:
        if read is not None:
            return judge(read(now), now)
        day = now.astimezone(TAIPEI).date()
        if (
            not _last
            or _last[1] != day
            or not 0 <= (now - _last[0]).total_seconds() < REREAD_SECONDS
        ):
            try:
                answer = read_log(now)
            except (Exception, SystemExit) as error:
                answer = error
            _last[:] = [now, day, answer]
        if isinstance(_last[2], BaseException):
            raise _last[2]
        return judge(_last[2], now)
    except (Exception, SystemExit) as error:  # SystemExit: workflow_config.require
        return Verdict(False, reason=f"daily log not read: {type(error).__name__}")


# --- the questions ----------------------------------------------------------------------


def _closed(local: datetime, bounds: tuple[int, int], reason: str) -> str:
    return (
        f"Taipei time {local:%H:%M} is inside {_clock(bounds[0])}-{_clock(bounds[1])} "
        f"(daily job): {reason}"
    )


def _estimate(value: str | float | None) -> float | None:
    try:
        minutes = float(value)
    except (TypeError, ValueError):
        return None
    return minutes if math.isfinite(minutes) and minutes > 0 else None


def start_problem(
    now: datetime,
    *,
    stops: bool = False,
    minutes: str | float | None = None,
    read: Read | None = None,
) -> str | None:
    """Why a run may not start at NOW, or None. MINUTES defaults to $STOCK_RUN_MINUTES."""

    local = now.astimezone(TAIPEI)
    bounds = start_window()
    if not bounds[0] <= _minutes(local) < bounds[1]:
        return None
    if _minutes(local) < window()[0]:
        return _closed(local, bounds, "the daily is about to start")
    found = verdict(now, read)
    if not found.open:
        return _closed(local, bounds, found.reason)
    if stops or found.until is None:
        return None
    given = os.environ.get(MINUTES_ENV) if minutes is None else minutes
    estimate = _estimate(given)
    if estimate is None:
        return _closed(
            local, bounds, f"open until {found.until:%H:%M}, but {MINUTES_ENV} is "
            "not set to the run's estimated minutes",
        )  # fmt: skip
    if (found.until - local).total_seconds() < estimate * 60:
        return _closed(
            local, bounds, f"open until {found.until:%H:%M}, and {estimate:g} "
            "minutes pass it",
        )  # fmt: skip
    return None


def stop_problem(now: datetime, *, read: Read | None = None) -> str | None:
    """Why a run that can stop between two items must stop at NOW, or None."""

    local = now.astimezone(TAIPEI)
    bounds = window()
    if not bounds[0] <= _minutes(local) < bounds[1]:
        return None
    found = verdict(now, read)
    return None if found.open else _closed(local, bounds, found.reason)


def hold(now: datetime, *, read: Read | None = None) -> tuple[bool, datetime | None]:
    """(nothing is dispatched at NOW, when open: up to when). Outside the window
    (False, None) and nothing is read."""

    local = now.astimezone(TAIPEI)
    start, end = window()
    if not start <= _minutes(local) < end:
        return False, None
    found = verdict(now, read)
    return not found.open, (found.until or _at(local, end)) if found.open else None


# --- command line -----------------------------------------------------------------------


def replay(path: Path) -> dict:
    """The evening of one daily log, minute by minute from 21:15 to 23:30."""

    text = kept_lines(path)
    day = datetime.strptime(path.name[6:14], "%Y%m%d").replace(tzinfo=TAIPEI)
    start, end = window()
    opened = [
        m
        for m in range(start, end)
        if stop_problem(_at(day, m), read=lambda now: text) is None
    ]
    first = [m for m in opened if m < GUARD]
    second = [m for m in opened if m >= GUARD]
    evening = [
        f"{r.started.astimezone(TAIPEI):%H:%M}/{r.trigger}/exit={r.exit}/"
        + (",".join(r.statuses) or "-")
        for r in rounds(text.splitlines(), _at(day, 24 * 60 - 1))
    ]
    return {
        "day": f"{day:%Y-%m-%d}",
        "opens": _clock(first[0]) if first else "-",
        "closes": _clock(GUARD) if first else "-",
        "again": _clock(second[0]) if second else _clock(end),
        "gained": len(opened),
        "rounds": " ".join(evening),
    }


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    parser = argparse.ArgumentParser(prog="daily_gate.py")
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="may a run start now")
    check.add_argument("--minutes", help="the run's estimated minutes")
    check.add_argument("--stops", action="store_true", help="it stops by itself")
    commands.add_parser("replay", help="evenings by their logs").add_argument(
        "logs", nargs="+", type=Path
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as stopped:
        return 64 if stopped.code else 0
    if args.command == "replay":
        for path in args.logs:
            row = replay(path)
            print(
                f"{row['day']} opens={row['opens']} closes={row['closes']} "
                f"again={row['again']} gained={row['gained']}min | {row['rounds']}"
            )
        return 0
    problem = start_problem(
        now or datetime.now(timezone.utc), stops=args.stops, minutes=args.minutes
    )
    print(problem or "ok")
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
