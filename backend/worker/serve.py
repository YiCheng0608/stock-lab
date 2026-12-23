"""The scheduler container's command: ``python -m worker.cli serve`` (#336).

It takes over from Windows Task Scheduler (tools/Register-WorkerSchedule.ps1,
tools/ops/Register-Watchdog.ps1): APScheduler starts, on Taipei time, the
commands those tasks ran.

- daily: Monday to Friday 21:30 and 23:00 (#466), ``worker.cli job daily
  --trigger scheduler --min-free-memory-gb 2 --time-limit-minutes 80``. 21:30 is
  the run: the exchanges' margin files are out by then (an 18:30 run never got
  them and always ended partial). 23:00 is the insurance: after a 21:30
  ``success`` it records ``already_complete`` and only refetches the day's
  institutional files (#396); after a 21:30 that failed or did not run it is the
  day's retry. The 80 minutes end a stuck 21:30 run at 22:50 (serve's backstop at
  22:55), so that it does not hold the lock at 23:00 (#466 decision 6638008818; a manual ``job daily`` keeps
  the job's own 150).
- news: every 2 hours on the hour, ``worker.cli job news --min-free-memory-gb
  1`` (news, then news-llm).
- us: Tuesday to Saturday 07:30, 08:30 and 09:30 (#568, #681), ``worker.cli job
  us --trigger scheduler --min-free-memory-gb 2`` (daily's threshold), which runs
  ``worker.cli index-bars us-collect``: the four US indexes from FinMind up to
  D - 1. FinMind publishes D - 1 between 06:30 and 09:30 (#681 AC-1: every 06:30
  got D - 2, every 09:30 D - 1); 07:30 and 08:30 are before the 09:00 open, 09:30
  is the insurance. A run after one that stored D - 1 records
  ``already_complete`` and asks nothing.
  After the indexes it reads the Taiwan stocks' ADRs still without D - 1
  (worker.us_adr_bars, #1792); their outcome does not change its exit.
- adr: Monday to Friday 08:11 (#1792), ``worker.cli job adr --trigger scheduler
  --min-free-memory-gb 1``, which runs ``worker.cli index-bars adr-collect``: the ADRs
  still without the session before D, for the AI lists' 08:15 cutoff (on 2026-12-23
  two of the five were there at 07:31, all at 08:11). Its own job and not a us time: a
  us run also reads the indexes, which the running lists' input has. Its own lock; no
  request from 08:14 on, at most 3 minutes and serve's 5, so it is gone by 08:19. A
  trigger fired at 08:14 or later is skipped (``ADR_WINDOW``); not caught up at start.
- night: Monday to Friday 08:15 (#1040), ``worker.cli job night --trigger scheduler
  --min-free-memory-gb 1``, which runs ``worker.cli index-bars futures-night``: the TX
  near-month night session TAIFEX files under the day (one futDataDown request; none
  on a closed day or when the night is stored). Its own lock ``night.lock``: a us run
  still going and a preopen waiting for ``news.lock`` do not hold it back. Only
  between 08:15 and 08:21 (``NIGHT_WINDOW``): a trigger fired later (a host waking
  up) is skipped (``skipped job=night reason=too_late``), and at start the day's
  night is caught up only inside the window when it has no ``futures_night_collect``
  run that is success, already_complete or non_trading_day. Later, only the manual
  command reads it.
- preopen: Monday to Friday 08:20 (#755), ``worker.cli preopen --trigger scheduler``:
  the pre-open check of the today list's overnight news (worker.preopen). Not a
  worker.job job: its own lock and log; it waits for a news run still holding
  ``news.lock`` (only probing it), skips a closed day and a list already checked, and
  skips in maintenance mode (it writes the database). Caught up at start between 08:20
  and 13:30 when the day's ``logs/preopen-YYYYMMDD.log`` has no result that ends it.
- premarket-ai: Monday to Friday 08:21 (#1041), ``worker.cli premarket-ai --trigger
  scheduler``: the pre-market AI reading (worker.premarket_ai), one ``claude -p`` call
  on the input of nothing after 08:15. Not a worker.job job: its own lock and log, at
  most 12 minutes; it skips a closed day, a day already done and maintenance mode (it
  writes the database). Only between 08:21 and 08:45: caught up at start inside that
  window when the day's ``logs/premarket-ai-YYYYMMDD.log`` has no result that ends it;
  after 08:45 nothing is caught up (the 08:45 message is out).
- ai-list: Monday to Friday 08:21 (#1145), ``worker.cli ai-list --trigger scheduler``:
  the AI list (worker.ai_list), its own ``claude -p`` call on the same input plus
  the price facts. Started at the same minute as premarket-ai and not after it:
  each its own lock, log and limit (12 minutes), neither waits for the other (the
  thread pool runs both). Caught up as premarket-ai: between 08:21 and 08:45 when
  the day's ``logs/ai-list-YYYYMMDD.log`` has no result that ends it; not in
  maintenance mode (it writes the database).
- ai-short: Monday to Friday 08:21 (#1231), ``worker.cli ai-short --trigger
  scheduler``: the AI short list (worker.ai_short), its own ``claude -p`` call on
  the short pool's input. Started at the same minute as premarket-ai and ai-list,
  each its own lock, log and limit (12 minutes), none waits for another. Caught
  up as ai-list, on the day's ``logs/ai-short-YYYYMMDD.log``.
- notify: Monday to Friday 08:45 (#728), ``worker.cli notify --send --trigger
  scheduler``: the Telegram message of the day's list and the overnight US indexes
  (worker.notify). Not a worker.job job: it takes its own lock and log, skips a day
  the stored calendar marks closed and a day already sent, and runs in maintenance
  mode too (it only reads the database).
- intraday: Monday to Friday 08:59 (#801), ``worker.cli intraday --send --trigger
  scheduler``: the intraday alerts (worker.intraday), a round of Fugle quotes a minute from
  09:00 to 13:30, then it ends itself. Not a worker.job job: its own lock, log and jsonl of
  the day's events; it skips a closed day and runs in maintenance mode too (it writes no
  database). Caught up at start between 08:59 and 13:30 when the day's
  ``logs/intraday-YYYYMMDD.log`` has no result that ends the day; the run reads the day's
  jsonl first and sends nothing twice.
- statements: every day 09:10 (#1643 decision 7839459258), ``worker.cli job statements
  --trigger scheduler --min-free-memory-gb 1``, which runs ``worker.cli
  quarterly-statements season``: inside the 30 days after a quarter's last filing
  deadline, the cash flows and the late filers from the new MOPS site (about 1,950
  requests, two hours); outside them it asks nothing. Its own lock
  ``statements.lock`` (tools/ops/deploy.sh waits for it as for daily and news); the
  worker sends nothing in the daily's, the morning's and the news runs' windows and
  stops at 150 minutes, inside the job's 160, and the next morning goes on. Not
  caught up at start: the next 09:10 does it.
- perf-rollup: every day 05:10 (#1668), ``worker.cli perf-rollup --trigger scheduler``:
  the API's timing lines of every closed day into ``perf_rollups`` (worker.perf_rollup),
  then the files past 14 days go. Not a worker.job job: its own lock, no log of its own
  (one JSON line on serve's output), at most 10 minutes; skipped in maintenance mode (it
  writes the database). Not caught up at start: each run covers every day still on file.
- watchdog: at :15 and :45, ``tools/ops/watchdog.sh``.
- monitor: every minute, one poll of the coordinator's event monitor
  ``tools/ops/monitor.sh --once`` (#338), only with ``--monitor`` (or
  STOCK_MONITOR) on or record-only. Its queue is the host directory
  ``--monitor-dir`` (compose bind mounts it at /coordination), where patrol.sh
  on Windows reads it; the job logs it reads stay in the data directory. It
  reaches Orca, on the Windows host, through the host's wake listener
  (tools/ops/wake_listener.py): http_wake.sh wakes, http_orca.sh lists the
  task worktrees.

At start, a daily of the day that has not completed is run once (#342, decision 5): on a
weekday past the first daily time (21:30), when ``schedule_runs`` has no ``success`` or
``non_trading_day`` row for the day. A container recreated by a deploy or a cutover in the
evening would otherwise wait for the next trigger, as the triggers before its start are not
run. A holiday is no exception: the daily records ``non_trading_day`` there (a first
no-session answer is ``non_trading_unconfirmed``, which the 23:00 trigger confirms). After a
21:30 ``success`` nothing is run at start, so a restart past 23:00 skips that night's
institutional refetch. The us job is caught up the same way (#568): Tuesday to Saturday
past the first us time (07:30), when the day has no ``us_index_collect`` run that is ``success`` or
``already_complete``. So is notify (#728): Monday to Friday between 08:45 and 13:30, when
the day's ``logs/notify-YYYYMMDD.log`` has no ``sent`` or ``non_trading_day`` result
(``not_configured`` too is sent again: a token set later the same morning); in
maintenance mode too. The 13:30 end is the job's own rule as well: a scheduled notify
outside 08:45 to 13:30 (a missed 08:45 run as the host wakes) records ``too_late``.

Maintenance mode (#468, worker.job.MaintenanceHold and ``worker.cli maintenance
on|off``): while it is on, the daily and news jobs serve starts only log ``skipped
reason=maintenance`` and write nothing to the database; the watchdog and the event
monitor run as usual. Serve reads the marker every minute and prints
``maintenance_on`` and ``maintenance_off``; a marker whose holding command stopped
beating for 10 minutes (killed without its ``finally``) is removed then
(``maintenance_expired``, logged for the watchdog). As a start does, the end of
maintenance runs the day's daily once when it is missing (``missed_daily``): turned
off at 22:10 after a skipped 21:30, the day gets its daily at once, and the 23:00
trigger then only records already_complete. A serve that starts in maintenance runs
no daily at start; the end of maintenance does. Serve holds
``<data>/locks/serve.lock`` while it runs (``maintenance status`` shows it).

``STOCK_SKIP_NEWS_LLM`` (from the env file, #342 decision 6) is ``--skip-news-llm``'s
default: 1, true, yes or on skip news-llm after news; empty, 0, false, no or off do not; any
other value stops serve (exit 2).

Each run is a child process, and the job does what it did under Task
Scheduler: its lock (one job of a kind at a time), the checks before a run,
the time limit, the log and the exit code (worker.job, docs/ops/SCHEDULING.md).
So an overlapping trigger starts the job too, and the job records
``already_running``; this scheduler keeps no lock of its own. As the task's
own limit did, a run still going 5 minutes past its job's limit is killed
with its process group. No ``--git-pull``: the image fixes the code.

The children end with this process (PR_SET_PDEATHSIG, worker.job): a killed
or stopped container leaves no job behind, and the next daily that holds the
lock closes the killed run's row at once (worker.schedule_runs).

``--now`` injects the time: the scheduler's clock starts there and runs on in
real time. The jobs see it too: daily gets ``--date`` of that Taipei day and
the watchdog ``WATCHDOG_NOW``. Log names and stamps stay on the real clock.

Linux only, like worker.job (the backend image, #333).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import agent_provider as agent
from . import (
    ai_list,
    ai_short,
    intraday,
    job,
    notify,
    perf_rollup,
    preopen,
    premarket_ai,
)

ROOT = job.ROOT
TAIPEI = job.TAIPEI
JOBS = (
    "daily",
    "news",
    "us",
    "adr",
    "night",
    "preopen",
    "premarket-ai",
    "ai-list",
    "ai-short",
    "notify",
    "intraday",
    "statements",
    "perf-rollup",
    "watchdog",
    "monitor",
)
# adr (#1792 decision 7974102230): Taipei Monday to Friday 08:11, the last look before the
# AI lists' 08:15 cutoff; from worker.us_adr_bars.LAST_REQUEST on it would ask nothing.
ADR_DAYS = "mon-fri"
ADR_WINDOW = ((8, 11), (8, 14))
# night (#1040 decision 7188094807): Taipei Monday to Friday 08:15, before the 08:21
# the pre-market reading needs the night by; never run past 08:21 (only the manual
# command then). worker.futures_history skips a closed day itself.
NIGHT_DAYS = "mon-fri"
NIGHT_WINDOW = ((8, 15), (8, 21))
# worker.futures_history.NIGHT_RUN_TYPE and NIGHT_COMPLETE_STATUSES (not imported:
# it loads app and its paths).
NIGHT_RUN_TYPE = "futures_night_collect"
NIGHT_COMPLETE_STATUSES = ("success", "already_complete", "non_trading_day")
# intraday (#801 decision 6906133359): Taipei Monday to Friday 08:59, the run ends itself
# after the 13:30 round; the job itself skips the days the stored calendar marks closed.
INTRADAY_DAYS = "mon-fri"
# notify (#728 decision 6881879639): Taipei Monday to Friday before the open; the job
# itself skips the days the stored calendar marks closed.
NOTIFY_DAYS = "mon-fri"
# preopen (#755 decision 6888598143): Monday to Friday 08:20, after the 08:00 news run;
# the job itself skips the days the stored calendar marks closed.
PREOPEN_DAYS = "mon-fri"
# premarket-ai (#1041): Monday to Friday 08:21, after the 08:15 night and the 08:20
# preopen, before notify at 08:45; the job itself skips the days the stored calendar
# marks closed.
PREMARKET_AI_DAYS = "mon-fri"
# ai-list (#1145): Monday to Friday 08:21 with premarket-ai, each its own job.
AI_LIST_DAYS = "mon-fri"
# ai-short (#1231): Monday to Friday 08:21 with premarket-ai and ai-list.
AI_SHORT_DAYS = "mon-fri"
DAILY_TIMES = "21:30,23:00"
# statements (#1643 decision 7839459258): every day, after the 08:15-08:50 morning jobs
# and the 09:00 open's intraday start, away from the even-hour news.
STATEMENTS_TIME = "09:10"
# perf-rollup (#1668 decision 7877527075): every day, after the 04:00 news and away from the
# 07:30 us and the morning jobs; the day before is closed by then.
PERF_ROLLUP_TIME = (5, 10)
# us (#568 decision 6729065016, #681 decision 6869771833): Taipei Tuesday to
# Saturday, after the US close (04:00 Taipei in US summer time, 05:00 in winter).
# FinMind had D - 1 by 09:30 but never at 06:30 (#681 AC-1), so the first two are
# before the 09:00 open and 09:30 is the insurance; each asks only while D - 1 is
# missing. At :30, away from news on the even hours.
US_TIMES = "07:30,08:30,09:30"
# The latest US close in Taipei (16:00 New York in winter) and the Taiwan open:
# every us time is after the first, the first before the second (#681).
US_LATEST_CLOSE_TAIPEI = (5, 0)
TW_OPEN_TAIPEI = (9, 0)
US_DAYS = "tue-sat"
US_WEEKDAYS = (1, 2, 3, 4, 5)
# worker.us_index_bars.RUN_TYPE and the statuses after which no catch-up runs.
US_RUN_TYPE = "us_index_collect"
US_COMPLETE_STATUSES = ("success", "already_complete")
# A scheduled daily's limit: the job ends it before the next daily time (23:00 is 90
# minutes after 21:30). The longest daily of 10/19-11/04 took 19.7 minutes.
DAILY_TIME_LIMIT_MINUTES = 80.0
NEWS_INTERVAL_HOURS = 2
# The longest news interval is the day itself (#368): once a day, at 0:00.
NEWS_INTERVAL_MAX_HOURS = 24
WATCHDOG_MINUTES = "15,45"
# The values Register-WorkerSchedule.ps1 registered (docs/ops/platform/windows.md).
DAILY_MIN_FREE_MEMORY_GB = 2.0
NEWS_MIN_FREE_MEMORY_GB = 1.0
# Register-Watchdog.ps1's limit; daily and news have the job's own.
WATCHDOG_TIME_LIMIT_MINUTES = 10.0
# A poll past this is hung: monitor.sh takes a lock over after 10 minutes without a beat.
MONITOR_TIME_LIMIT_MINUTES = 10.0
MONITOR_MODES = ("off", "record-only", "on")
# The host directory compose bind mounts for the queue (docs/ops/MONITOR.md).
MONITOR_DIR = "/coordination"
# Past the job's own limit (Task Scheduler's was the job's plus 10 minutes). 5 since #466
# (review 6641540634): a scheduled daily's backstop, 21:30 + 80 + 5, is before 23:00.
BACKSTOP_MINUTES = 5.0
# An overlapping trigger still starts its job, which records already_running.
MAX_INSTANCES = 3
# Decision 6 of #342: the env file switches news-llm off without a compose file change.
SKIP_NEWS_LLM_ENV = "STOCK_SKIP_NEWS_LLM"
SKIP_NEWS_LLM_ON = ("1", "true", "yes", "on")
SKIP_NEWS_LLM_OFF = ("", "0", "false", "no", "off")
# worker.schedule_runs.COMPLETE_STATUSES (not imported: it loads app and its paths).
DAILY_COMPLETE_STATUSES = ("success", "non_trading_day")
# How often serve reads the maintenance marker (#468), on the real clock.
MAINTENANCE_POLL_SECONDS = 60


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir", help="資料目錄；預設 STOCK_DATA_DIR，再來是 ~/stock-lab-data"
    )
    parser.add_argument("--log-dir", help="日誌目錄；預設 <資料目錄>/logs")
    agent.add_cli_argument(parser)
    parser.add_argument(
        "--skip-news-llm",
        action="store_true",
        default=None,
        help=f"news 不跑 news-llm（沒給時看 {SKIP_NEWS_LLM_ENV}：1／true／yes／on 為不跑）",
    )
    parser.add_argument(
        "--daily-times",
        default=DAILY_TIMES,
        help=f"daily 的台北時間 HH:MM，逗號分隔（預設 {DAILY_TIMES}，週一至週五）",
    )
    parser.add_argument(
        "--us-times",
        default=US_TIMES,
        help=f"美股 us job 的台北時間 HH:MM，逗號分隔（預設 {US_TIMES}，週二至週六）",
    )
    parser.add_argument(
        "--statements-time",
        default=STATEMENTS_TIME,
        help=f"季報 statements job 的台北時間 HH:MM（預設 {STATEMENTS_TIME}，每天）",
    )
    parser.add_argument(
        "--news-interval-hours",
        type=int,
        default=NEWS_INTERVAL_HOURS,
        help=(
            f"news 間隔小時（1～{NEWS_INTERVAL_MAX_HOURS}），整點起跑，每台北日從 0 點起算；"
            f"{NEWS_INTERVAL_MAX_HOURS} 為每日 0 點一次（預設 {NEWS_INTERVAL_HOURS}）"
        ),
    )
    parser.add_argument(
        "--watchdog-minutes",
        default=WATCHDOG_MINUTES,
        help=f"看門狗在每小時的哪幾分（預設 {WATCHDOG_MINUTES}）",
    )
    parser.add_argument(
        "--watchdog-dry-run", action="store_true", help="看門狗只判定、不留言"
    )
    parser.add_argument(
        "--monitor",
        choices=MONITOR_MODES,
        default=os.environ.get("STOCK_MONITOR") or "off",
        help="事件 monitor 每分鐘一輪：off（預設，或 STOCK_MONITOR）、record-only、on",
    )
    parser.add_argument(
        "--monitor-dir",
        default=MONITOR_DIR,
        help=f"monitor 的佇列目錄（主機 bind mount；預設 {MONITOR_DIR}）",
    )
    parser.add_argument(
        "--monitor-waker",
        default=str(ROOT / "tools" / "ops" / "http_wake.sh"),
        help="喚醒統籌的命令（monitor.sh --waker；預設 http_wake.sh，經主機的 wake listener）",
    )
    parser.add_argument(
        "--monitor-orca",
        default=str(ROOT / "tools" / "ops" / "http_orca.sh"),
        help="monitor 讀 task worktree 用的 orca（預設 http_orca.sh，經主機的 wake listener；none 不讀）",
    )
    parser.add_argument(
        "--daily-min-free-memory-gb",
        type=float,
        default=DAILY_MIN_FREE_MEMORY_GB,
        help=f"交給 job daily（預設 {DAILY_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--news-min-free-memory-gb",
        type=float,
        default=NEWS_MIN_FREE_MEMORY_GB,
        help=f"交給 job news（預設 {NEWS_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--us-min-free-memory-gb",
        type=float,
        default=DAILY_MIN_FREE_MEMORY_GB,
        help=f"交給 job us（預設同 daily 的 {DAILY_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--us-time-limit-minutes", type=float, help="交給 job us（預設 20）"
    )
    parser.add_argument(
        "--adr-min-free-memory-gb",
        type=float,
        default=NEWS_MIN_FREE_MEMORY_GB,
        help=f"交給 job adr（預設同 news 的 {NEWS_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--adr-time-limit-minutes", type=float, help="交給 job adr（預設 3）"
    )
    parser.add_argument(
        "--night-min-free-memory-gb",
        type=float,
        default=NEWS_MIN_FREE_MEMORY_GB,
        help=f"交給 job night（預設同 news 的 {NEWS_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--night-time-limit-minutes", type=float, help="交給 job night（預設 5）"
    )
    parser.add_argument(
        "--statements-min-free-memory-gb",
        type=float,
        default=NEWS_MIN_FREE_MEMORY_GB,
        help=f"交給 job statements（預設同 news 的 {NEWS_MIN_FREE_MEMORY_GB:g}）",
    )
    parser.add_argument(
        "--statements-time-limit-minutes",
        type=float,
        help="交給 job statements（預設 160）",
    )
    parser.add_argument(
        "--daily-time-limit-minutes",
        type=float,
        default=DAILY_TIME_LIMIT_MINUTES,
        help=(
            f"交給 job daily（預設 {DAILY_TIME_LIMIT_MINUTES:g}：連同 serve 的保險時間，"
            "在下一個 daily 時間前結束）"
        ),
    )
    parser.add_argument(
        "--news-time-limit-minutes", type=float, help="交給 job news（預設 90）"
    )
    parser.add_argument(
        "--now",
        help="時間注入：排程的時鐘從這個時間起算（ISO 8601，沒有時區時為台北時間）",
    )


def _daily_times(value: str, option: str = "--daily-times") -> list[tuple[int, int]]:
    times = []
    for item in value.split(","):
        hour, _, minute = item.strip().partition(":")
        if not (hour.isdigit() and minute.isdigit()):
            raise ValueError(f"{option}: not HH:MM: {item!r}")
        if not (0 <= int(hour) <= 23 and 0 <= int(minute) <= 59):
            raise ValueError(f"{option}: not a time of day: {item!r}")
        times.append((int(hour), int(minute)))
    return times


def _us_times(value: str) -> list[tuple[int, int]]:
    return _daily_times(value, "--us-times")


def _statements_time(value: str) -> tuple[int, int]:
    times = _daily_times(value, "--statements-time")
    if len(times) != 1:
        raise ValueError(f"--statements-time: one HH:MM, not {value!r}")
    return times[0]


def _injected(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=TAIPEI)


def skip_news_llm(args: argparse.Namespace, environ=os.environ) -> bool:
    """--skip-news-llm, or STOCK_SKIP_NEWS_LLM when it is not given; ValueError on a bad value."""

    if args.skip_news_llm:
        return True
    value = environ.get(SKIP_NEWS_LLM_ENV, "").strip().lower()
    if value in SKIP_NEWS_LLM_ON:
        return True
    if value in SKIP_NEWS_LLM_OFF:
        return False
    raise ValueError(
        f"{SKIP_NEWS_LLM_ENV}={environ.get(SKIP_NEWS_LLM_ENV)!r}: use one of "
        f"{', '.join(SKIP_NEWS_LLM_ON)} (skip news-llm) or "
        f"{', '.join(v for v in SKIP_NEWS_LLM_OFF if v)} or empty (run it)"
    )


def argument_problem(args: argparse.Namespace) -> str | None:
    try:
        _daily_times(args.daily_times)
        _us_times(args.us_times)
        _statements_time(args.statements_time)
        _injected(args.now)
        skip_news_llm(args)
    except ValueError as exc:
        return str(exc)
    # argparse checks the choices of a given --monitor, not of the STOCK_MONITOR default.
    if args.monitor not in MONITOR_MODES:
        return f"--monitor (STOCK_MONITOR) must be one of {', '.join(MONITOR_MODES)}"
    if not 1 <= args.news_interval_hours <= NEWS_INTERVAL_MAX_HOURS:
        return f"--news-interval-hours must be between 1 and {NEWS_INTERVAL_MAX_HOURS}"
    for name in (
        "daily_time_limit_minutes",
        "news_time_limit_minutes",
        "us_time_limit_minutes",
        "adr_time_limit_minutes",
        "night_time_limit_minutes",
        "statements_time_limit_minutes",
    ):
        value = getattr(args, name)
        if value is not None and value <= 0:
            return f"--{name.replace('_', '-')} must be positive"
    for name in (
        "daily_min_free_memory_gb",
        "news_min_free_memory_gb",
        "us_min_free_memory_gb",
        "adr_min_free_memory_gb",
        "night_min_free_memory_gb",
        "statements_min_free_memory_gb",
    ):
        if not 0 <= getattr(args, name) <= 1024:
            return f"--{name.replace('_', '-')} must be between 0 and 1024"
    return None


def in_night_window(moment: datetime) -> bool:
    """Whether MOMENT (Taipei) is inside NIGHT_WINDOW, 08:15 to before 08:21."""

    return NIGHT_WINDOW[0] <= (moment.hour, moment.minute) < NIGHT_WINDOW[1]


def in_adr_window(moment: datetime) -> bool:
    """Whether MOMENT (Taipei) is inside ADR_WINDOW, 08:11 to before 08:14."""

    return ADR_WINDOW[0] <= (moment.hour, moment.minute) < ADR_WINDOW[1]


def _news_hour(interval: int) -> str:
    """The cron hour field of a news run every INTERVAL hours from 0:00.

    APScheduler rejects a step as long as the day (``*/24``), so a full day is 0:00.
    """

    return "0" if interval == NEWS_INTERVAL_MAX_HOURS else f"*/{interval}"


def triggers(args: argparse.Namespace) -> dict[str, object]:
    """The trigger of each job, on the scheduler's (injected) clock."""

    from apscheduler.triggers.combining import OrTrigger
    from apscheduler.triggers.cron import CronTrigger

    daily = [
        CronTrigger(day_of_week="mon-fri", hour=hour, minute=minute, timezone=TAIPEI)
        for hour, minute in _daily_times(args.daily_times)
    ]
    us = [
        CronTrigger(day_of_week=US_DAYS, hour=hour, minute=minute, timezone=TAIPEI)
        for hour, minute in _us_times(args.us_times)
    ]
    out = {
        "daily": daily[0] if len(daily) == 1 else OrTrigger(daily),
        "news": CronTrigger(
            hour=_news_hour(args.news_interval_hours), minute=0, timezone=TAIPEI
        ),
        "us": us[0] if len(us) == 1 else OrTrigger(us),
        "adr": CronTrigger(
            day_of_week=ADR_DAYS,
            hour=ADR_WINDOW[0][0],
            minute=ADR_WINDOW[0][1],
            timezone=TAIPEI,
        ),
        "night": CronTrigger(
            day_of_week=NIGHT_DAYS,
            hour=NIGHT_WINDOW[0][0],
            minute=NIGHT_WINDOW[0][1],
            timezone=TAIPEI,
        ),
        "preopen": CronTrigger(
            day_of_week=PREOPEN_DAYS,
            hour=preopen.RUN_TIME[0],
            minute=preopen.RUN_TIME[1],
            timezone=TAIPEI,
        ),
        "premarket-ai": CronTrigger(
            day_of_week=PREMARKET_AI_DAYS,
            hour=premarket_ai.RUN_TIME[0],
            minute=premarket_ai.RUN_TIME[1],
            timezone=TAIPEI,
        ),
        "ai-list": CronTrigger(
            day_of_week=AI_LIST_DAYS,
            hour=ai_list.RUN_TIME[0],
            minute=ai_list.RUN_TIME[1],
            timezone=TAIPEI,
        ),
        "ai-short": CronTrigger(
            day_of_week=AI_SHORT_DAYS,
            hour=ai_short.RUN_TIME[0],
            minute=ai_short.RUN_TIME[1],
            timezone=TAIPEI,
        ),
        "notify": CronTrigger(
            day_of_week=NOTIFY_DAYS,
            hour=notify.SEND_TIME[0],
            minute=notify.SEND_TIME[1],
            timezone=TAIPEI,
        ),
        "intraday": CronTrigger(
            day_of_week=INTRADAY_DAYS,
            hour=intraday.START_TIME[0],
            minute=intraday.START_TIME[1],
            timezone=TAIPEI,
        ),
        "statements": CronTrigger(
            hour=_statements_time(args.statements_time)[0],
            minute=_statements_time(args.statements_time)[1],
            timezone=TAIPEI,
        ),
        "perf-rollup": CronTrigger(
            hour=PERF_ROLLUP_TIME[0], minute=PERF_ROLLUP_TIME[1], timezone=TAIPEI
        ),
        "watchdog": CronTrigger(minute=args.watchdog_minutes, timezone=TAIPEI),
    }
    if args.monitor != "off":
        # monitor.sh --interval's 60 seconds, one poll per run.
        out["monitor"] = CronTrigger(minute="*", timezone=TAIPEI)
    return out


def shifted(trigger, offset: timedelta):
    """TRIGGER on a clock OFFSET ahead of the real one (--now)."""

    if not offset:
        return trigger
    from apscheduler.triggers.base import BaseTrigger

    class Shifted(BaseTrigger):
        def get_next_fire_time(self, previous_fire_time, now):
            previous = previous_fire_time + offset if previous_fire_time else None
            upcoming = trigger.get_next_fire_time(previous, now + offset)
            return None if upcoming is None else upcoming - offset

        def __str__(self) -> str:
            return f"{trigger} shifted by {offset}"

    return Shifted()


class Serve:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.data_dir = job.resolve_data_dir(args.data_dir)
        self.log_dir = Path(os.path.abspath(args.log_dir or self.data_dir / "logs"))
        injected = _injected(args.now)
        self.offset = injected - datetime.now(TAIPEI) if injected else timedelta(0)
        self.tree = job._ProcessTree()
        self._running: dict[int, subprocess.Popen] = {}
        self._lock = threading.Lock()
        self._stopping = False
        self._maintenance = job.maintenance_state(self.data_dir)
        self._serve_lock = job.FileLock(job.lock_path(self.data_dir, job.SERVE_LOCK))
        self._serve_lock_held = False
        self._scheduler = None

    def now(self) -> datetime:
        """The scheduler's clock: the real time, moved by --now."""

        return datetime.now(TAIPEI) + self.offset

    def say(self, event: str, **fields) -> None:
        values = " ".join(f"{key}={value}" for key, value in fields.items())
        print(f"{self.now().isoformat()} serve {event} {values}".rstrip(), flush=True)

    def command(self, name: str, at: datetime) -> tuple[list[str], dict[str, str]]:
        """The command of NAME and its environment, as Task Scheduler ran it."""

        args = self.args
        environment = {
            **os.environ,
            **job.data_environment(self.data_dir),
            "PYTHONPATH": str(ROOT / "backend"),
        }
        environment.pop(job.JOB_LOCK_ENV, None)
        if name == "monitor":
            argv = [
                shutil.which("bash") or "/bin/bash",
                str(ROOT / "tools" / "ops" / "monitor.sh"),
                "--once",
                "--data-dir",
                str(self.data_dir),
                "--queue-dir",
                args.monitor_dir,
                "--python",
                sys.executable,
                "--orca",
                args.monitor_orca,
                "--waker",
                args.monitor_waker,
            ]
            if args.monitor == "record-only":
                argv.append("--record-only")
            if self.offset:
                environment["MONITOR_NOW"] = str(int(at.timestamp()))
            return argv, environment
        if name == "watchdog":
            argv = [
                shutil.which("bash") or "/bin/bash",
                str(ROOT / "tools" / "ops" / "watchdog.sh"),
                "--data-dir",
                str(self.data_dir),
                "--python",
                sys.executable,
            ]
            if args.monitor != "off":
                argv += ["--monitor-dir", args.monitor_dir]
            if args.watchdog_dry_run:
                argv.append("--dry-run")
            if self.offset:
                environment["WATCHDOG_NOW"] = str(int(at.timestamp()))
            return argv, environment
        if name == "preopen":
            argv = [
                *job.worker_command(["preopen"]),
                "--trigger",
                "scheduler",
                "--log-dir",
                str(self.log_dir),
            ]
            if self.offset:
                # The injected time, not only its day: the job checks 08:20 to 13:30.
                argv += ["--now", at.isoformat()]
            return argv, environment
        if name in ("premarket-ai", "ai-list", "ai-short"):
            argv = [
                *job.worker_command([name]),
                "--trigger",
                "scheduler",
                "--log-dir",
                str(self.log_dir),
                "--min-free-memory-gb",
                f"{NEWS_MIN_FREE_MEMORY_GB:g}",
            ]
            if args.llm_cli:
                argv += [agent.cli_option(), args.llm_cli]
            if self.offset:
                # The injected time, not only its day: the job reads 08:21 to 08:45.
                argv += ["--now", at.isoformat()]
            return argv, environment
        if name == "notify":
            # TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID come with os.environ (env_file).
            argv = [
                *job.worker_command(["notify", "--send"]),
                "--trigger",
                "scheduler",
                "--log-dir",
                str(self.log_dir),
            ]
            if self.offset:
                # The injected time, not only its day: the job checks 08:45 to 13:30.
                argv += ["--now", at.isoformat()]
            return argv, environment
        if name == "perf-rollup":
            argv = [*job.worker_command(["perf-rollup"]), "--trigger", "scheduler"]
            if self.offset:
                argv += ["--today", at.date().isoformat()]
            return argv, environment
        if name == "intraday":
            # FUGLE_API_KEY and the Telegram variables come with os.environ (env_file).
            argv = [
                *job.worker_command(["intraday", "--send"]),
                "--trigger",
                "scheduler",
                "--log-dir",
                str(self.log_dir),
            ]
            if self.offset:
                # The injected time: the run's rounds go by it (09:00 to 13:30).
                argv += ["--now", at.isoformat()]
            return argv, environment
        argv = [
            *job.worker_command(["job", name]),
            "--trigger",
            "scheduler",
            "--data-dir",
            str(self.data_dir),
            "--log-dir",
            str(self.log_dir),
            "--min-free-memory-gb",
            f"{getattr(args, f'{name}_min_free_memory_gb'):g}",
        ]
        if args.llm_cli:
            argv += [agent.cli_option(), args.llm_cli]
        if name == "news" and skip_news_llm(args):
            argv.append("--skip-news-llm")
        limit = getattr(args, f"{name}_time_limit_minutes")
        if limit is not None:
            argv += ["--time-limit-minutes", f"{limit:g}"]
        if self.offset and name in ("daily", "us", "adr", "night", "statements"):
            argv += ["--date", at.date().isoformat()]
        return argv, environment

    def missed_us(self) -> str | None:
        """Why serve runs the day's us job as it starts, or None (#568 AC-3).

        Tuesday to Saturday past the first us time, when the day has no
        ``us_index_collect`` run that is ``success`` or ``already_complete``: a
        missed 07:30 (container down, maintenance) is caught up once, and the
        worker itself asks nothing when D - 1 is already stored.
        """

        now = self.now()
        if now.weekday() not in US_WEEKDAYS:
            return None
        if (now.hour, now.minute) < min(_us_times(self.args.us_times)):
            return None
        db = Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"])
        if not db.is_file():
            return None
        try:
            uri = db.resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=30) as conn:
                statuses = {
                    row[0]
                    for row in conn.execute(
                        "SELECT status FROM ingestion_runs WHERE run_type = ? "
                        "AND run_date = ?",
                        (US_RUN_TYPE, now.date().isoformat()),
                    )
                }
            conn.close()
        except sqlite3.Error as exc:
            return f"unreadable:{type(exc).__name__}"
        if statuses & set(US_COMPLETE_STATUSES):
            return None
        return "not_complete"

    def missed_night(self) -> str | None:
        """Why serve reads the day's TX night as it starts, or None (#1040).

        Monday to Friday inside NIGHT_WINDOW, when the day has no
        ``futures_night_collect`` run that is success, already_complete or
        non_trading_day. Past 08:21 nothing is caught up.
        """

        now = self.now()
        if now.weekday() >= 5 or not in_night_window(now):
            return None
        db = Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"])
        if not db.is_file():
            return None
        try:
            uri = db.resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=30) as conn:
                statuses = {
                    row[0]
                    for row in conn.execute(
                        "SELECT status FROM ingestion_runs WHERE run_type = ? "
                        "AND run_date = ?",
                        (NIGHT_RUN_TYPE, now.date().isoformat()),
                    )
                }
            conn.close()
        except sqlite3.Error as exc:
            return f"unreadable:{type(exc).__name__}"
        if statuses & set(NIGHT_COMPLETE_STATUSES):
            return None
        return "not_complete"

    def missed_notify(self) -> str | None:
        """Why serve sends the day's message as it starts, or None (#728).

        Monday to Friday between notify.SEND_TIME and notify.CATCH_UP_END, when the
        day's log has no outcome that ends the day (sent, non_trading_day); a failed
        or not_configured run is tried again too. The job itself skips a closed day, a
        day already sent and a time outside the window.
        """

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not notify.in_send_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            # An empty volume: the message could only fail on it, as its trigger will.
            return None
        if notify.day_done(self.log_dir, now.date()):
            return None
        return "not_sent"

    def missed_intraday(self) -> str | None:
        """Why serve starts the day's intraday alerts as it starts, or None (#801).

        Monday to Friday between intraday.START_TIME and intraday.LAST_POLL, when the
        day's log has no result that ends the day (finished, stopped, non_trading_day,
        no_targets): a container recreated during the session goes on with the rest of
        it, and the run reads the day's jsonl so that it sends nothing twice.
        """

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not intraday.in_run_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            return None
        if intraday.day_done(self.log_dir, now.date()):
            return None
        return "not_running"

    def missed_preopen(self) -> str | None:
        """Why serve runs the day's pre-open check as it starts, or None (#755).

        Monday to Friday between preopen.RUN_TIME and preopen.CATCH_UP_END, when the
        day's log has no result that ends the day (checked, already_checked,
        non_trading_day, no_list). The job itself skips a closed day, a list already
        checked and a time outside the window.
        """

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not preopen.in_run_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            return None
        if preopen.day_done(self.log_dir, now.date()):
            return None
        return "not_checked"

    def missed_premarket_ai(self) -> str | None:
        """Why serve runs the day's pre-market AI reading as it starts, or None (#1041).

        Monday to Friday between premarket_ai.RUN_TIME and premarket_ai.WINDOW_END, when
        the day's log has no result that ends the day (done, already_done,
        non_trading_day). After 08:45 nothing is caught up.
        """

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not premarket_ai.in_run_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            return None
        if premarket_ai.day_done(self.log_dir, now.date()):
            return None
        return "not_done"

    def missed_ai_list(self) -> str | None:
        """Why serve runs the day's AI list as it starts, or None (#1145): as
        ``missed_premarket_ai``, on the day's ai-list log."""

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not ai_list.in_run_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            return None
        if ai_list.day_done(self.log_dir, now.date()):
            return None
        return "not_done"

    def missed_ai_short(self) -> str | None:
        """Why serve runs the day's AI short list as it starts, or None (#1231): as
        ``missed_ai_list``, on the day's ai-short log."""

        now = self.now()
        if now.weekday() >= 5:
            return None
        if not ai_short.in_run_window(now):
            return None
        if not Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"]).is_file():
            return None
        if ai_short.day_done(self.log_dir, now.date()):
            return None
        return "not_done"

    def missed_daily(self) -> str | None:
        """Why serve runs the day's daily as it starts, or None (see the module docstring)."""

        now = self.now()
        if now.weekday() >= 5:
            return None
        if (now.hour, now.minute) < min(_daily_times(self.args.daily_times)):
            return None
        db = Path(job.data_environment(self.data_dir)["STOCK_DB_PATH"])
        if not db.is_file():
            # An empty volume: the daily could only fail on it, as its trigger will.
            return None
        try:
            uri = db.resolve().as_uri() + "?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=30) as conn:
                statuses = {
                    row[0]
                    for row in conn.execute(
                        "SELECT status FROM schedule_runs WHERE job = 'daily' "
                        "AND target_date = ?",
                        (now.date().isoformat(),),
                    )
                }
            conn.close()
        except sqlite3.Error as exc:
            # Unknown is not complete: the daily decides, as a trigger's would.
            return f"unreadable:{type(exc).__name__}"
        if statuses & set(DAILY_COMPLETE_STATUSES):
            return None
        return "not_complete"

    def hold_serve_lock(self) -> None:
        """Take serve.lock for as long as serve runs (the backfill guard reads it)."""

        if self._serve_lock_held:
            return
        self._serve_lock_held = self._serve_lock.acquire()
        if not self._serve_lock_held:
            # Taken for a moment by a guard's probe, or another serve on this volume.
            self.say("serve_lock_busy", lock=self._serve_lock.path)

    def _catch_up_daily(self, scheduler, missed: str) -> None:
        self._catch_up(scheduler, "daily", missed)

    def _catch_up(self, scheduler, name: str, missed: str) -> None:
        self.say("catchup", job=name, reason=missed)
        # Once, as soon as the scheduler runs it: a date trigger at the real now.
        scheduler.add_job(
            self.fire,
            "date",
            run_date=datetime.now(TAIPEI),
            args=[name],
            id=f"{name}-catchup",
            name=f"{name}-catchup",
            replace_existing=True,
        )

    def catch_up_missed(self, scheduler) -> None:
        """At start and at the end of maintenance: the day's missing daily, us, night,
        preopen, premarket-ai, ai-list, ai-short, notify and intraday."""

        for name, missed in (
            ("daily", self.missed_daily()),
            ("us", self.missed_us()),
            ("night", self.missed_night()),
            ("preopen", self.missed_preopen()),
            ("premarket-ai", self.missed_premarket_ai()),
            ("ai-list", self.missed_ai_list()),
            ("ai-short", self.missed_ai_short()),
            ("notify", self.missed_notify()),
            ("intraday", self.missed_intraday()),
        ):
            if not missed:
                continue
            # notify and intraday write no database: they run in maintenance mode too.
            if self._maintenance and name not in ("notify", "intraday"):
                # The job would only skip: the end of maintenance catches it up.
                self.say("catchup_deferred", job=name, reason=missed, maintenance="on")
            else:
                self._catch_up(scheduler, name, missed)

    def watch_maintenance(self) -> None:
        """Every MAINTENANCE_POLL_SECONDS: the marker's changes, and serve.lock again."""

        self.hold_serve_lock()
        expired = job.expire_stale_maintenance(self.data_dir)
        if expired:
            # Its holder died without its finally (SIGKILL, OOM): daily and news resume.
            self.say(
                "maintenance_expired",
                owner=json.dumps(expired["owner"], ensure_ascii=False),
                pid=expired["pid"],
                heartbeat=expired["heartbeat"],
                minutes_without_beat=expired["heartbeat_age_minutes"],
            )
        state = job.maintenance_state(self.data_dir)
        was, self._maintenance = self._maintenance, state
        if state and not was:
            self.say(
                "maintenance_on",
                since=job._taipei(state["since_epoch"]),
                reason=json.dumps(state["reason"], ensure_ascii=False),
            )
        elif was and not state:
            self.say("maintenance_off")
            if self._scheduler is not None:
                self.catch_up_missed(self._scheduler)

    def backstop(self, name: str) -> float:
        """Seconds after which serve kills a run of NAME that is still going."""

        if name == "watchdog":
            return WATCHDOG_TIME_LIMIT_MINUTES * 60
        if name == "monitor":
            return MONITOR_TIME_LIMIT_MINUTES * 60
        if name == "notify":
            return (notify.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "preopen":
            return (preopen.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "premarket-ai":
            return (premarket_ai.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "ai-list":
            return (ai_list.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "ai-short":
            return (ai_short.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "intraday":
            return (intraday.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        if name == "perf-rollup":
            return (perf_rollup.TIME_LIMIT_MINUTES + BACKSTOP_MINUTES) * 60
        limit = getattr(self.args, f"{name}_time_limit_minutes")
        minutes = limit or job.TIME_LIMIT_MINUTES[name]
        return (minutes + BACKSTOP_MINUTES) * 60

    def fire(self, name: str) -> int | None:
        """Run NAME once and wait for it; returns its exit code (None if killed)."""

        at = self.now()
        if (name == "night" and not in_night_window(at)) or (
            name == "adr" and not in_adr_window(at)
        ):
            # A trigger fired late (misfire grace: the host woke up past the window).
            self.say("skipped", job=name, reason="too_late", at=at.strftime("%H:%M"))
            return None
        argv, environment = self.command(name, at)
        with self._lock:
            if self._stopping:
                return None
            process = self.tree.start(
                argv,
                stdin=subprocess.DEVNULL,
                cwd=ROOT / "backend",
                env=environment,
            )
            self._running[process.pid] = process
        started = time.monotonic()
        self.say("start", job=name, pid=process.pid)
        code: int | None
        try:
            code = process.wait(timeout=self.backstop(name))
        except subprocess.TimeoutExpired:
            self.tree.kill(process)
            code = None
            self.say(
                "killed",
                job=name,
                pid=process.pid,
                reason=f"still_running_after_{self.backstop(name) / 60:g}_minutes",
            )
        finally:
            with self._lock:
                self._running.pop(process.pid, None)
        self.say(
            "end",
            job=name,
            pid=process.pid,
            exit="killed" if code is None else code,
            seconds=round(time.monotonic() - started),
        )
        return code

    def stop(self) -> None:
        """End every running job with its process group (docker stop)."""

        with self._lock:
            self._stopping = True
            running = list(self._running.values())
        for process in running:
            self.say("stop_kill", pid=process.pid)
            self.tree.kill(process)

    def scheduler(self):
        from apscheduler.executors.pool import ThreadPoolExecutor
        from apscheduler.schedulers.blocking import BlockingScheduler

        scheduler = BlockingScheduler(
            timezone=TAIPEI,
            executors={"default": ThreadPoolExecutor(max_workers=10)},
            job_defaults={
                "coalesce": True,
                "max_instances": MAX_INSTANCES,
                # As Task Scheduler's StartWhenAvailable: a time missed while the
                # machine slept runs once when it wakes.
                "misfire_grace_time": None,
            },
        )
        for name, trigger in triggers(self.args).items():
            scheduler.add_job(
                self.fire,
                shifted(trigger, self.offset),
                args=[name],
                id=name,
                name=name,
            )
        # On the real clock: the marker is read now, whatever --now says.
        scheduler.add_job(
            self.watch_maintenance,
            "interval",
            seconds=MAINTENANCE_POLL_SECONDS,
            id="maintenance-watch",
            name="maintenance-watch",
            max_instances=1,
        )
        self.catch_up_missed(scheduler)
        self._scheduler = scheduler
        return scheduler

    def next_times(self) -> dict[str, datetime | None]:
        """The next time of each job on the scheduler's clock."""

        now = self.now()
        return {
            name: trigger.get_next_fire_time(None, now)
            for name, trigger in triggers(self.args).items()
        }


def run(args: argparse.Namespace) -> int:
    """``worker.cli serve``: schedule the jobs until stopped."""

    problem = job.platform_problem("worker.serve")
    if problem:
        print(problem, file=sys.stderr)
        return job.PLATFORM_EXIT
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(name)s %(levelname)s %(message)s"
    )
    serve = Serve(args)
    serve.log_dir.mkdir(parents=True, exist_ok=True)
    serve.hold_serve_lock()
    scheduler = serve.scheduler()

    from apscheduler.events import EVENT_SCHEDULER_START
    from apscheduler.schedulers import SchedulerNotRunningError

    def stop_now(name: str) -> None:
        serve.say("stopping", signal=name)
        serve.stop()
        try:
            scheduler.shutdown(wait=False)
        except SchedulerNotRunningError:
            # Not running yet (a docker stop right after `ready`): start() sets the state
            # before it dispatches EVENT_SCHEDULER_START, so the listener below sees
            # serve._stopping and shuts it down.
            pass

    def stopped_before_start(_event) -> None:
        if serve._stopping:
            scheduler.shutdown(wait=False)

    scheduler.add_listener(stopped_before_start, EVENT_SCHEDULER_START)
    with StopSignals(stop_now):
        serve.say(
            "ready",
            data=serve.data_dir,
            offset_seconds=round(serve.offset.total_seconds()),
            **{
                f"next_{name}": moment.isoformat() if moment else "none"
                for name, moment in serve.next_times().items()
            },
            maintenance="on" if serve._maintenance else "off",
        )
        if not serve._stopping:
            scheduler.start()
    serve.say("stopped")
    return 0


STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)


class StopSignals:
    """SIGTERM and SIGINT call STOP (with the signal's name) from a thread of its own.

    Not from a Python signal handler (#503): CPython runs one only when the main thread
    next checks for signals. A signal that lands after the main thread's last check, as
    it goes into the scheduler's wait, or on another thread, waits there until the next
    job is due, up to MAINTENANCE_POLL_SECONDS (CI's 60-second stop timeout). The C
    handler writes the signal number to the wakeup fd as the signal arrives, and the
    thread reads it. Nor does the stop run inside a handler (#468 CI run 41949855780): a
    signal landing inside scheduler.start() would deadlock on the scheduler's own locks.
    """

    def __init__(self, stop) -> None:
        self._stop = stop
        self._previous: dict[int, object] = {}
        self._previous_fd = -1
        self._read = self._write = -1
        self._thread: threading.Thread | None = None

    def __enter__(self) -> "StopSignals":
        self._read, self._write = os.pipe()
        os.set_blocking(self._write, False)
        self._previous_fd = signal.set_wakeup_fd(self._write, warn_on_full_buffer=False)
        self._thread = threading.Thread(
            target=self._watch, name="stop-signals", daemon=True
        )
        self._thread.start()
        # Last, so that no stop signal is taken before the wakeup fd is there. The
        # Python handler is what keeps the C handler, which writes the fd; it has
        # nothing to do itself.
        for signum in STOP_SIGNALS:
            self._previous[signum] = signal.signal(signum, _no_python_handler)
        return self

    def _watch(self) -> None:
        while True:
            data = os.read(self._read, 64)
            if not data:
                return
            for signum in data:
                if signum == 0:
                    return  # __exit__
                if signum in STOP_SIGNALS:
                    self._stop(signal.Signals(signum).name)
                    return  # once, as a second SIGTERM did nothing more before

    def __exit__(self, *_exc) -> None:
        for signum, handler in self._previous.items():
            if handler is not None:  # None: not installed from Python
                signal.signal(signum, handler)
        signal.set_wakeup_fd(self._previous_fd)
        try:
            os.write(self._write, b"\0")
        except OSError:
            pass  # full: the thread has stopped reading (it ran the stop)
        if self._thread is not None:
            self._thread.join(timeout=10)
        os.close(self._write)
        os.close(self._read)


def _no_python_handler(_signum, _frame) -> None:
    """See StopSignals."""
