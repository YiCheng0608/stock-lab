"""Scheduled daily job with an auditable run log.

Every ``worker.cli daily`` invocation writes one ``schedule_runs`` row and one
``schedule_run_steps`` row per step (catchup -> collect -> trading_calendar ->
analyze -> evaluate -> candidates -> indicators -> mainstream -> h2_list ->
theme_heat -> rank_snapshot -> period_backfill -> x4_list -> plan_tracking ->
strategy_levels ->
action_tiers -> candidate_notes -> theme_discovery -> candidate_pool ->
short_pool -> premarket_score -> ai_list_score -> ai_list_open_check ->
ai_short_score -> fund_holdings -> market_counts -> workbench_flow).  catchup first collects recent official sessions that
have no successful collect yet (the machine was off, or every
trigger of that day failed); its outcome never blocks the target date.
analyze, evaluate and candidates run only after a
successful collect; evaluate and candidates only after a successful analyze
(candidates read the trading date's signals, not the tracking that evaluate
updates); indicators depend on stored bars alone, so they run after every
successful collect, and so does plan_tracking, which tracks the user plans' own copy of
their levels on the stored bars.  A failure keeps its error text and the
dependent steps are recorded as skipped.  strategy_levels (the observation
price levels of the day's signals) runs after a successful analyze, and
candidate_notes (LLM explanations of the day's candidates) last after a
successful candidates step; whatever their status, they only stay on their
step rows and never change the run status, and neither does period_backfill
(#536; after h2_list and before x4_list, after every successful collect: the
newest quarters and months on the days around their statutory deadlines; the
X4 list reads them, #1016), whose outcome is also kept in
the run's ``summary_json.period_backfill`` and, when it did not succeed, in
``summary_json.noncore_warnings``.  So does trading_calendar, which
refreshes the official holiday schedule after a successful collect and before
analyze (the signals' earliest execution date reads it); when it fails,
analyze uses the calendar already stored.

A first "no session" answer for today's target is recorded as
``non_trading_unconfirmed``, which is not complete: the next trigger (23:00)
asks again and only a repeated answer becomes ``non_trading_day``.

Re-running the same target date is safe: when a run for that date already
finished as ``success`` or ``non_trading_day``, the new invocation records a
``skipped`` row (reason ``already_complete``) without touching market data,
unless ``force`` is set.  The one exception is the institutional (三大法人)
files, which the exchanges revise after publishing them (Issue #396): after a
``success``, the next invocation (the 23:00 trigger) requests the two files
once more and records an ``institutional_refetch`` step on its skipped row;
OHLCV, margin and events are not requested.  Data idempotency itself is owned
by the steps: collect reuses a successful run for the same request and never
rewrites a stored value.

Every row records what ran in ``summary_json["runtime"]`` (#336), the one
place a row names its version (#340): the image tag (``STOCK_IMAGE_TAG``,
e.g. ``stock-lab-backend:v1.1.0`` as tools/ops/deploy.sh builds it), the
commit (``STOCK_GIT_HEAD``, else ``git rev-parse HEAD`` outside an image) and,
when the scheduled job (worker.job) holds its daily lock, that lock's path.  A ``running`` row started under the lock the
current run holds now has lost its process, whatever host or PID it names: a
restarted container has a new hostname and may hand out the same PIDs again.
"""

from __future__ import annotations

import functools
import importlib
import os
import socket
import subprocess
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import desc, select
from sqlalchemy.exc import SQLAlchemyError

from app.clock import utcnow
from app.coverage import DAILY_JOB, collect_states
from app.db import ensure_schema, schema_is_current, schema_revisions
from app.migration_revisions import REVISIONS
from app.market_overview import count_market_bars
from app.models import ScheduleRun, ScheduleRunStep
from app.news_list import news_list_updated_once
from worker import (
    institutional_refetch,
    period_backfill,
    pipeline,
)
from worker.sources import OfficialMarketDataAdapter

DAILY_STEPS = (
    "catchup",
    "collect",
    "trading_calendar",
    "analyze",
    "evaluate",
    "candidates",
    "indicators",
    "mainstream",
    "h2_list",
    "theme_heat",
    "rank_snapshot",
    "period_backfill",
    "x4_list",
    "plan_tracking",
    "strategy_levels",
    "action_tiers",
    "candidate_notes",
    "theme_discovery",
    "candidate_pool",
    "short_pool",
    "premarket_score",
    "ai_list_score",
    "ai_list_open_check",
    "ai_short_score",
    "fund_holdings",
    "market_counts",
    "workbench_flow",
)
# Steps after collect and the earlier steps each needs to have succeeded.
STEP_REQUIRES = {
    "trading_calendar": (),
    "analyze": (),
    "evaluate": ("analyze",),
    "candidates": ("analyze",),
    "indicators": (),
    "mainstream": (),
    "h2_list": (),
    "theme_heat": (),
    "rank_snapshot": (),
    "x4_list": (),
    "plan_tracking": (),
    "strategy_levels": ("analyze",),
    "action_tiers": ("analyze",),
    "candidate_notes": ("candidates",),
    "theme_discovery": (),
    "candidate_pool": (),
    "short_pool": (),
    "premarket_score": (),
    "ai_list_score": (),
    "ai_list_open_check": (),
    "ai_short_score": (),
    "period_backfill": (),
    "fund_holdings": (),
    "market_counts": (),
    "workbench_flow": (),
}
# Steps whose failure is kept on the step row only: the run stays success, so
# the run's success definition does not depend on them.  The LLM notes
# (timeout, claude missing, quota) and the observation price levels, which
# nothing else in the run reads.  A later daily does not retry them (it
# targets its own date); worker.cli candidate-notes / strategy-levels --date
# fill them.  The holiday schedule refresh (#294): analyze then reads the
# calendar already stored and records in its own details whether the day's
# signals got an earliest execution date (the watchdog checks that).  The
# window backfill of the newest quarters and months (#536): a failure is a
# non-core warning in the run's summary, as a failed fundamentals snapshot is.
# The price-volume clusters and their theme candidates (#1018): research input
# nothing else in the run reads; worker.cli theme-discovery --date redoes them.
# The candidate pool (#1020): the pre-open AI's input, which nothing in the run
# reads; worker.cli candidate-pool --date writes a missing evening.
# The short pool (#1229): the short list's input, the same; worker.cli
# short-pool --date writes a missing evening.
# The pre-market AI scores (#1043): nothing in the run reads them; the next
# daily writes every horizon still due, and worker.cli premarket-score does too.
# The AI list scores (#1147): the same, with worker.cli ai-list-score.
# The AI list open checks (#1148): the page's 今日不適用 marks, which nothing
# in the run reads; worker.cli ai-list-open-check --date writes a missing day.
# The AI short list scores (#1233): as the AI list scores, with
# worker.cli ai-short-score.
# The SITCA fund holdings (#1312): research input nothing in the run reads; a
# period the step misses is asked again by the next daily (or worker.cli
# fund-holdings collect) while the site lists it.
# The home header's bar count (#1665): only the count the page reads; without
# it the page adds the bars since an older count, or counts them all.
# The workbench's stored flow (#1717): without it GET /api/workbench/flow computes the
# day (the same answer, slower); worker.cli workbench-flow --date writes a missing day.
# The evening's rankings (#1848): nothing in the run reads them; worker.cli
# rank-snapshot --date writes a missing evening until the next session's open.
NON_BLOCKING_STEPS = frozenset(
    {
        "trading_calendar",
        "candidate_notes",
        "theme_discovery",
        "candidate_pool",
        "short_pool",
        "premarket_score",
        "ai_list_score",
        "ai_list_open_check",
        "ai_short_score",
        "strategy_levels",
        "action_tiers",
        "mainstream",
        "h2_list",
        "theme_heat",
        "rank_snapshot",
        "x4_list",
        "period_backfill",
        "fund_holdings",
        "market_counts",
        "workbench_flow",
    }
)
# A run still marked running after this long has lost its process (killed,
# rebooted); the next invocation records it as abandoned instead of waiting.
# Equal to the job's own execution limit (a manual run).  A scheduled run ends
# at serve's 80 minutes, before the 23:00 trigger (#466), which holds the same
# lock and so closes the row at once.  On the same host a dead PID is detected
# immediately, without waiting for this limit.
STALE_RUNNING_AFTER = timedelta(hours=2, minutes=30)
COMPLETE_STATUSES = frozenset({"success", "non_trading_day"})
# Both markets reported no session, but only once for today's target; the
# next trigger confirms it.  Not complete, so that trigger runs again.
NON_TRADING_UNCONFIRMED = "non_trading_unconfirmed"
# Catch-up looks at this many recent official sessions before the target
# (weekdays a collect already reported as closed do not count), looking back
# at most CATCHUP_MAX_WEEKDAYS weekdays.
CATCHUP_SESSIONS = 5
CATCHUP_MAX_WEEKDAYS = 15
# Reasons the scheduled job (worker.job) may pass to record a run it declined to start.
PREFLIGHT_SKIP_REASONS = frozenset({"low_memory", "git_busy"})
# The job lock is held by another daily job: the same reason as a running row
# found by _start_run, pointing at that row when it is already written.
LOCK_SKIP_REASON = "already_running"
# The indicator batch (V1-G2).  A checkout without the module records the
# step as not_configured instead of failing the run.
INDICATOR_MODULE = "worker.indicator_batch"
INDICATOR_FUNCTION = "run_indicator_batch"
CANDIDATE_MODULE = "worker.candidates"
CANDIDATE_FUNCTION = "run_candidates"
CANDIDATE_NOTE_MODULE = "worker.candidate_notes"
CANDIDATE_NOTE_FUNCTION = "run_candidate_notes_batch"
PLAN_TRACKING_MODULE = "worker.plan_tracking"
PLAN_TRACKING_FUNCTION = "run_plan_tracking"
STRATEGY_LEVELS_MODULE = "worker.strategy_levels"
STRATEGY_LEVELS_FUNCTION = "run_strategy_levels"
ACTION_TIERS_MODULE = "worker.action_tiers"
ACTION_TIERS_FUNCTION = "run_action_tiers"
MAINSTREAM_MODULE = "worker.mainstream"
MAINSTREAM_FUNCTION = "run_mainstream"
THEME_DISCOVERY_MODULE = "worker.theme_discovery"
THEME_DISCOVERY_FUNCTION = "run_theme_discovery"
H2_LIST_MODULE = "worker.h2_list"
H2_LIST_FUNCTION = "run_h2_list"
CANDIDATE_POOL_MODULE = "worker.candidate_pool"
CANDIDATE_POOL_FUNCTION = "run_candidate_pool"
SHORT_POOL_FUNCTION = "run_short_pool"
PREMARKET_SCORE_MODULE = "worker.premarket_score"
PREMARKET_SCORE_FUNCTION = "run_premarket_score"
AI_LIST_SCORE_MODULE = "worker.ai_list_score"
AI_LIST_SCORE_FUNCTION = "run_ai_list_score"
AI_LIST_OPEN_CHECK_MODULE = "worker.ai_list_open_check"
AI_LIST_OPEN_CHECK_FUNCTION = "run_ai_list_open_check"
AI_SHORT_SCORE_MODULE = "worker.ai_short_score"
AI_SHORT_SCORE_FUNCTION = "run_ai_short_score"
FUND_HOLDINGS_MODULE = "worker.fund_holdings"
FUND_HOLDINGS_FUNCTION = "run_fund_holdings_step"
THEME_HEAT_MODULE = "worker.theme_heat"
THEME_HEAT_FUNCTION = "run_theme_heat"
RANK_SNAPSHOT_MODULE = "worker.rank_snapshot"
RANK_SNAPSHOT_FUNCTION = "run_rank_snapshot"
WORKBENCH_FLOW_MODULE = "worker.workbench_flow"
WORKBENCH_FLOW_FUNCTION = "run_workbench_flow"
X4_LIST_MODULE = "worker.x4_list"
X4_LIST_FUNCTION = "run_x4_list"
TRADING_CALENDAR_MODULE = "worker.trading_calendar"
TRADING_CALENDAR_FUNCTION = "run_trading_calendar"
# Set by worker.job for the worker it starts while holding the job's lock (#336).
JOB_LOCK_ENV = "STOCK_JOB_LOCK"
IMAGE_TAG_ENV = "STOCK_IMAGE_TAG"
GIT_HEAD_ENV = "STOCK_GIT_HEAD"
ROOT = Path(__file__).resolve().parents[2]
# The step an already_complete run records when it refetches the target's
# institutional files (Issue #396).
INSTITUTIONAL_REFETCH_STEP = "institutional_refetch"


def _today() -> date:
    # Local date, like pipeline.latest_weekday's default target.
    return date.today()


def _json_value(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _compact(result: dict[str, Any]) -> dict[str, Any]:
    """Keep a step result small and JSON-safe enough to store with every run."""

    details = _json_value(dict(result))
    observations = details.pop("industry_membership_observations", None)
    if isinstance(observations, dict):
        details["industry_membership_observations"] = {
            key: value
            for key, value in observations.items()
            if not isinstance(value, (list, dict))
        }
    coverage = details.pop("event_coverage", None)
    if isinstance(coverage, dict):
        details["event_coverage_status"] = coverage.get("status")
    return details


def _step_records(step: str, result: dict[str, Any]) -> int | None:
    if step == "collect":
        return int(result.get("records", 0) or 0)
    if step == "analyze":
        return int(result.get("signals_upserted", 0) or 0)
    if step == "evaluate":
        return int(result.get("evaluations_written", 0) or 0) + int(
            result.get("settlements_written", 0) or 0
        )
    for key in ("records", "written", "rows_written"):
        if isinstance(result.get(key), int):
            return int(result[key])
    return None


def _indicator_step(target: date) -> dict[str, Any]:
    try:
        module = importlib.import_module(INDICATOR_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != INDICATOR_MODULE:
            raise
        return {
            "status": "not_configured",
            "reason": f"{INDICATOR_MODULE} is not installed",
        }
    runner = getattr(module, INDICATOR_FUNCTION, None)
    if runner is None:
        return {
            "status": "not_configured",
            "reason": f"{INDICATOR_MODULE}.{INDICATOR_FUNCTION} is missing",
        }
    return runner(target)


def _candidate_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(CANDIDATE_MODULE)
    return getattr(module, CANDIDATE_FUNCTION)(target)


def _candidate_note_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(CANDIDATE_NOTE_MODULE)
    return getattr(module, CANDIDATE_NOTE_FUNCTION)(target)


def _plan_tracking_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(PLAN_TRACKING_MODULE)
    return getattr(module, PLAN_TRACKING_FUNCTION)(target)


def _strategy_levels_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(STRATEGY_LEVELS_MODULE)
    return getattr(module, STRATEGY_LEVELS_FUNCTION)(target)


def _action_tiers_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(ACTION_TIERS_MODULE)
    return getattr(module, ACTION_TIERS_FUNCTION)(target)


def _mainstream_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(MAINSTREAM_MODULE)
    return getattr(module, MAINSTREAM_FUNCTION)(target)


def _h2_list_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(H2_LIST_MODULE)
    return getattr(module, H2_LIST_FUNCTION)(target)


def _theme_discovery_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(THEME_DISCOVERY_MODULE)
    return getattr(module, THEME_DISCOVERY_FUNCTION)(target)


def _candidate_pool_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(CANDIDATE_POOL_MODULE)
    return getattr(module, CANDIDATE_POOL_FUNCTION)(target)


def _short_pool_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(CANDIDATE_POOL_MODULE)
    return getattr(module, SHORT_POOL_FUNCTION)(target)


def _premarket_score_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(PREMARKET_SCORE_MODULE)
    return getattr(module, PREMARKET_SCORE_FUNCTION)(target)


def _ai_list_score_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(AI_LIST_SCORE_MODULE)
    return getattr(module, AI_LIST_SCORE_FUNCTION)(target)


def _ai_list_open_check_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(AI_LIST_OPEN_CHECK_MODULE)
    return getattr(module, AI_LIST_OPEN_CHECK_FUNCTION)(target)


def _ai_short_score_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(AI_SHORT_SCORE_MODULE)
    return getattr(module, AI_SHORT_SCORE_FUNCTION)(target)


def _theme_heat_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(THEME_HEAT_MODULE)
    return getattr(module, THEME_HEAT_FUNCTION)(target)


def _rank_snapshot_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(RANK_SNAPSHOT_MODULE)
    return getattr(module, RANK_SNAPSHOT_FUNCTION)(target)


def _x4_list_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(X4_LIST_MODULE)
    return getattr(module, X4_LIST_FUNCTION)(target)


def _fund_holdings_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(FUND_HOLDINGS_MODULE)
    return getattr(module, FUND_HOLDINGS_FUNCTION)(target)


def _workbench_flow_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(WORKBENCH_FLOW_MODULE)
    return getattr(module, WORKBENCH_FLOW_FUNCTION)(target)


def _market_counts_step(_target: date) -> dict[str, Any]:
    # count(market_bars) and max(id) go to this step's details_json, where
    # app.market_overview.market_bars_count reads them (#1665).
    with pipeline.SessionLocal() as db:
        counts = count_market_bars(db)
    return {"status": "success", "records": counts["count"], **counts}


def _trading_calendar_step(target: date) -> dict[str, Any]:
    module = importlib.import_module(TRADING_CALENDAR_MODULE)
    return getattr(module, TRADING_CALENDAR_FUNCTION)(target)


def _period_backfill_step(target: date) -> dict[str, Any]:
    return period_backfill.run_period_backfill(target)


def _institutional_refetch_step(target: date) -> dict[str, Any]:
    return institutional_refetch.refetch_institutional(target)


def _catchup_adapter() -> OfficialMarketDataAdapter:
    # The backfill's historical adapter: date-scoped feeds only, no snapshot
    # of today's classification, MOPS or ex-rights lists.
    return OfficialMarketDataAdapter(snapshot_feeds=False)


def _collect_state(db: Any, day: date) -> str:
    """complete, non_trading (confirmed official no-data) or missing.

    The rule is ``app.coverage.collect_states``, shared with the backfill
    target and /api/coverage (Issue #479).
    """

    return collect_states(db, day, day)[day]


def catchup_dates(
    target: date, sessions: int = CATCHUP_SESSIONS
) -> tuple[list[date], list[date]]:
    """Return (checked, missing) recent sessions before ``target``, oldest first."""

    checked: list[date] = []
    missing: list[date] = []
    day = target
    with pipeline.SessionLocal() as db:
        for _ in range(CATCHUP_MAX_WEEKDAYS):
            if len(checked) >= sessions:
                break
            day = pipeline.latest_weekday(day - timedelta(days=1))
            state = _collect_state(db, day)
            if state == "non_trading":
                continue
            checked.append(day)
            if state == "missing":
                missing.append(day)
    return sorted(checked), sorted(missing)


# Once for all the missing days (#1978).
@news_list_updated_once(lambda: pipeline.SessionLocal())
def _catchup_step(target: date, sessions: int) -> dict[str, Any]:
    """Collect the missing recent sessions through the backfill's one-day path."""

    checked, missing = catchup_dates(target, sessions)
    dates: dict[str, dict[str, Any]] = {}
    adapter = _catchup_adapter() if missing else None
    for day in missing:
        try:
            result = pipeline.collect(day, adapter=adapter, init_schema=False)
        except Exception as exc:  # one date must not stop the others or the target
            result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        dates[day.isoformat()] = {
            key: result[key]
            for key in ("status", "run_id", "records", "error")
            if result.get(key) is not None
        }
    incomplete = [
        day
        for day, item in dates.items()
        if item.get("status") not in {"success", "skipped"}
    ]
    if not incomplete:
        status = "success"
    elif len(incomplete) == len(dates):
        status = "failed"
    else:
        status = "partial"
    return {
        "status": status,
        "checked_dates": [day.isoformat() for day in checked],
        "missing_dates": [day.isoformat() for day in missing],
        "dates": dates,
        "incomplete_dates": incomplete,
        "records": sum(int(item.get("records", 0) or 0) for item in dates.values()),
        "error": (
            "catch-up incomplete: "
            + ", ".join(f"{day} {dates[day].get('status')}" for day in incomplete)
        )
        if incomplete
        else None,
    }


def _no_session_confirmed(run_id: int, target: date) -> bool:
    """Whether a "no session" answer for ``target`` is final.

    A past date's answer is final at once; for today's target an earlier run
    must already have received the same answer.
    """

    if target < _today():
        return True
    with pipeline.SessionLocal() as db:
        return (
            db.scalar(
                select(ScheduleRun.id)
                .where(
                    ScheduleRun.job == DAILY_JOB,
                    ScheduleRun.target_date == target,
                    ScheduleRun.id != run_id,
                    ScheduleRun.status.in_(
                        (NON_TRADING_UNCONFIRMED, "non_trading_day")
                    ),
                )
                .limit(1)
            )
            is not None
        )


def _ensure_schema() -> str:
    """Migrate only when the DB is not already at the code head (#150).

    The rule is ``app.db.ensure_schema``, shared with each backfill (#722).
    """

    return ensure_schema(
        session_factory=pipeline.SessionLocal, migrate=pipeline.init_db
    )


def _schema_revisions() -> list[str] | None:
    return schema_revisions(pipeline.SessionLocal)


def _record_step(
    run_id: int,
    step: str,
    sequence: int,
    *,
    status: str,
    started_at: datetime | None = None,
    records: int | None = None,
    error: str | None = None,
    ingestion_run_id: int | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    with pipeline.SessionLocal() as db:
        row = db.scalar(
            select(ScheduleRunStep).where(
                ScheduleRunStep.schedule_run_id == run_id,
                ScheduleRunStep.step == step,
            )
        )
        if row is None:
            row = ScheduleRunStep(schedule_run_id=run_id, step=step, sequence=sequence)
            db.add(row)
        row.status = status
        row.started_at = started_at
        row.finished_at = utcnow() if status != "running" else None
        row.records = records
        row.error = error
        row.ingestion_run_id = ingestion_run_id
        row.details_json = details or {}
        db.commit()


def _run_step(
    run_id: int,
    step: str,
    sequence: int,
    action: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    started = utcnow()
    _record_step(run_id, step, sequence, status="running", started_at=started)
    try:
        result = action()
    except Exception as exc:  # the run log must survive any step failure
        result = {
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=8),
        }
    status = str(result.get("status") or "failed")
    error = result.get("error") or (
        result.get("reason") if status in {"failed", "partial", "skipped"} else None
    )
    _record_step(
        run_id,
        step,
        sequence,
        status=status,
        started_at=started,
        records=_step_records(step, result),
        error=str(error) if error else None,
        ingestion_run_id=result.get("run_id")
        if step in {"collect", INSTITUTIONAL_REFETCH_STEP}
        else None,
        details=_compact(result),
    )
    return result


def _finish(
    run_id: int,
    status: str,
    *,
    records: int,
    error: str | None,
    summary: dict[str, Any],
) -> None:
    with pipeline.SessionLocal() as db:
        run = db.get(ScheduleRun, run_id)
        run.status = status
        run.records = records
        run.error = error
        run.finished_at = utcnow()
        # Keeps the runtime written when the run started.
        run.summary_json = {**(run.summary_json or {}), **summary}
        db.commit()


def _pid_alive(pid: int) -> bool:
    """Whether a process with this id exists on this host."""

    if pid <= 0:
        return False
    if os.name != "posix":
        # Only the backend image runs schedules (#333). Without POSIX there is no probe:
        # on Windows os.kill(pid, 0) sends CTRL_C_EVENT. The row is judged by its age.
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@functools.lru_cache(maxsize=1)
def _git_head() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    head = completed.stdout.strip()
    return head if completed.returncode == 0 and head else None


def runtime() -> dict[str, str | None]:
    """What this run is: the image tag and HEAD, and the job lock it holds."""

    result: dict[str, str | None] = {
        "image": os.environ.get(IMAGE_TAG_ENV) or None,
        "head": os.environ.get(GIT_HEAD_ENV) or _git_head(),
    }
    if os.environ.get(JOB_LOCK_ENV):
        result["job_lock"] = os.environ[JOB_LOCK_ENV]
    return result


def _abandoned_reason(
    row: ScheduleRun, now: datetime, host: str, job_lock: str | None = None
) -> str | None:
    held = ((row.summary_json or {}).get("runtime") or {}).get("job_lock")
    if job_lock and held == job_lock:
        # The lock is ours, so the job that held it for this row has ended, and
        # its worker with it (worker.job); the host and PID may be a restarted
        # container's.
        return f"abandoned: process {row.pid} on {row.host} no longer holds {job_lock}"
    if row.host == host and row.pid is not None and not _pid_alive(row.pid):
        return f"abandoned: process {row.pid} on {host} is no longer running"
    if row.started_at and now - row.started_at > STALE_RUNNING_AFTER:
        return "abandoned: no finish was recorded within " + str(STALE_RUNNING_AFTER)
    return None


def _start_run(
    target: date, trigger: str, force: bool
) -> tuple[int, dict[str, Any] | None]:
    """Create the run row; return a finished result when nothing should run."""

    now = utcnow()
    host = socket.gethostname()
    current = runtime()
    with pipeline.SessionLocal() as db:
        previous = db.scalars(
            select(ScheduleRun)
            .where(ScheduleRun.job == DAILY_JOB, ScheduleRun.target_date == target)
            .order_by(desc(ScheduleRun.id))
        ).all()
        active = None
        for row in previous:
            if row.status != "running":
                continue
            abandoned = _abandoned_reason(row, now, host, current.get("job_lock"))
            if abandoned:
                row.status = "failed"
                row.error = abandoned
                row.finished_at = now
            elif active is None:
                active = row
        complete = next(
            (row for row in previous if row.status in COMPLETE_STATUSES), None
        )
        run = ScheduleRun(
            job=DAILY_JOB,
            target_date=target,
            trigger=trigger,
            status="running",
            started_at=now,
            host=host,
            pid=os.getpid(),
            summary_json={"runtime": current},
        )
        db.add(run)
        db.flush()
        skip_reason = None
        related = None
        if active is not None:
            skip_reason, related = "already_running", active.id
        elif complete is not None and not force:
            skip_reason, related = "already_complete", complete.id
        if skip_reason:
            run.status = "skipped"
            run.finished_at = utcnow()
            run.summary_json = {
                "runtime": current,
                "reason": skip_reason,
                "related_run_id": related,
            }
        db.commit()
        if skip_reason:
            return run.id, {
                "status": "skipped",
                "reason": skip_reason,
                "related_run_id": related,
                "schedule_run_id": run.id,
                "date": target.isoformat(),
                # Only a complete trading day has institutional files to refetch.
                "refetch_institutional": skip_reason == "already_complete"
                and complete is not None
                and complete.status == "success",
            }
        return run.id, None


def _refetch_institutional(run_id: int, target: date) -> dict[str, Any]:
    """Run the refetch step on a skipped run and keep its outcome in the summary.

    The run stays ``skipped`` (``already_complete``) whatever the outcome, so
    the day's completeness is still read from the earlier ``success`` row; the
    summary shows whether the refetch requested the files and how many rows it
    revised.
    """

    result = _run_step(
        run_id,
        INSTITUTIONAL_REFETCH_STEP,
        1,
        lambda: _institutional_refetch_step(target),
    )
    kept = {
        key: result.get(key)
        for key in (
            "status",
            "run_id",
            "idempotent_reuse",
            "requests",
            "revised_rows",
            "unchanged_rows",
            "value_fills",
            "error",
        )
        if result.get(key) is not None
    }
    with pipeline.SessionLocal() as db:
        run = db.get(ScheduleRun, run_id)
        run.records = int(result.get("records", 0) or 0)
        run.summary_json = {
            **(run.summary_json or {}),
            INSTITUTIONAL_REFETCH_STEP: kept,
        }
        db.commit()
    return kept


def record_preflight_skip(
    end_date: date | None,
    *,
    reason: str,
    trigger: str = "scheduler",
) -> dict[str, Any]:
    """Log a run the scheduled job declined to start; no step runs.

    For ``already_running`` the job lock is held by a daily that may be
    migrating this database at that moment. The migration reads for minutes
    inside one transaction before it writes, and any row another connection
    commits in between makes that write fail ("database is locked", found on
    a DB copy in #313 AC-7). So the schema is left alone, no row is written
    unless the database is already at the code head, and a row that cannot be
    written is reported in the result instead of raised; the job's log keeps
    the skip either way.
    """

    if reason not in PREFLIGHT_SKIP_REASONS | {LOCK_SKIP_REASON}:
        raise ValueError(f"unknown preflight skip reason: {reason}")
    target = pipeline.latest_weekday(end_date)
    if reason != LOCK_SKIP_REASON:
        _ensure_schema()
        return _insert_skip(target, reason, trigger)
    unwritten = {
        "status": "skipped",
        "reason": reason,
        "schedule_run_id": None,
        "date": target.isoformat(),
    }
    try:
        revisions = _schema_revisions()
        if not schema_is_current(revisions):
            return {
                **unwritten,
                "error": f"skip row not written: database at {revisions}, code head"
                f" {REVISIONS[-1]}; the daily holding the lock migrates it",
            }
        return _insert_skip(target, reason, trigger)
    except SQLAlchemyError as exc:
        return {
            **unwritten,
            "error": f"skip row not written: {type(exc).__name__}: {exc}"[:500],
        }


def _insert_skip(target: date, reason: str, trigger: str) -> dict[str, Any]:
    now = utcnow()
    with pipeline.SessionLocal() as db:
        summary: dict[str, Any] = {"reason": reason}
        if reason == LOCK_SKIP_REASON:
            summary["related_run_id"] = db.scalar(
                select(ScheduleRun.id)
                .where(
                    ScheduleRun.job == DAILY_JOB,
                    ScheduleRun.target_date == target,
                    ScheduleRun.status == "running",
                )
                .order_by(desc(ScheduleRun.id))
                .limit(1)
            )
        run = ScheduleRun(
            job=DAILY_JOB,
            target_date=target,
            trigger=trigger,
            status="skipped",
            started_at=now,
            finished_at=now,
            summary_json={"runtime": runtime(), **summary},
        )
        db.add(run)
        db.commit()
        return {
            "status": "skipped",
            **summary,
            "schedule_run_id": run.id,
            "date": target.isoformat(),
        }


def close_abandoned_backtests_at_daily_start(
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Close the canonical backtest runs no process holds any more (#581).

    A canonical backtest runs only through ``worker.cli backtest`` holding
    maintenance mode, and a daily skips while it is on; so with no maintenance
    marker no canonical backtest is alive, and one still ``running`` was killed
    (run 2286, OOM, stayed ``running`` until the next backtest, which never came).
    The marker is read under its lock (``worker.job._MarkerLock``) and the rows
    closed before it is let go, so no backtest can take the hold in between.
    A marker (a backfill or backtest holding it, or on by hand) leaves them alone,
    and research runs (``:research:`` keys) are never closed
    (``pipeline.close_abandoned_backtests``).  A failure here never fails the
    daily: it is reported in the result and the next daily tries again.
    """

    from app.config import DATA_DIR
    from worker import job

    folder = job.resolve_data_dir(str(data_dir or DATA_DIR))
    try:
        with job._MarkerLock(folder):
            marker = job.maintenance_state(folder)
            if marker:
                return {
                    "status": "skipped",
                    "reason": "maintenance",
                    "maintenance": marker.get("command") or marker.get("reason"),
                }
            with pipeline.SessionLocal() as db:
                runs = pipeline.close_abandoned_backtests(
                    db, pipeline.ABANDONED_AT_DAILY_START
                )
    except Exception as exc:  # noqa: BLE001 - reported, the daily goes on
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    return {"status": "checked", "runs": runs}


def run_daily_job(
    end_date: date | None = None,
    *,
    months_back: int = 0,
    trigger: str = "manual",
    force: bool = False,
    catchup_sessions: int = CATCHUP_SESSIONS,
) -> dict[str, Any]:
    _ensure_schema()
    target = pipeline.latest_weekday(end_date)
    run_id, finished = _start_run(target, trigger, force)
    if finished is not None:
        if finished.pop("refetch_institutional", False):
            finished[INSTITUTIONAL_REFETCH_STEP] = _refetch_institutional(
                run_id, target
            )
        return finished

    output: dict[str, Any] = {
        "schedule_run_id": run_id,
        "date": target.isoformat(),
        "trigger": trigger,
        # Before any step: a backtest a dead process left running (#581).
        "abandoned_backtests": close_abandoned_backtests_at_daily_start(),
    }
    summary_steps: dict[str, str] = {}
    if catchup_sessions > 0:
        # Its outcome never blocks the target date; an incomplete catch-up is
        # kept in the step and the run summary, where the watchdog reads it.
        caught = _run_step(
            run_id, "catchup", 0, lambda: _catchup_step(target, catchup_sessions)
        )
        output["catchup"] = caught
        summary_steps["catchup"] = str(caught.get("status"))
    collected = _run_step(
        run_id,
        "collect",
        1,
        lambda: pipeline.collect(target, months_back=months_back, init_schema=False),
    )
    output["collect"] = collected
    collect_status = str(collected.get("status"))
    summary_steps["collect"] = collect_status
    later: list[tuple[str, int, Callable[[], dict[str, Any]]]] = [
        ("trading_calendar", 2, lambda: _trading_calendar_step(target)),
        (
            "analyze",
            3,
            lambda: pipeline.analyze(
                init_schema=False, collect_run_id=collected.get("run_id")
            ),
        ),
        ("evaluate", 4, lambda: pipeline.evaluate(init_schema=False)),
        ("candidates", 5, lambda: _candidate_step(target)),
        ("indicators", 6, lambda: _indicator_step(target)),
        # The second list (#768): after the today list, on the bars alone.
        ("mainstream", 7, lambda: _mainstream_step(target)),
        # The H2 list (#881): on the bars and corporate actions alone.
        ("h2_list", 8, lambda: _h2_list_step(target)),
        # The theme heat (#1017): on the bars, chips and news alone.
        ("theme_heat", 9, lambda: _theme_heat_step(target)),
        # The evening's rankings (#1848): both boards are written by now, and the
        # LLM steps below can run into the time limit.
        ("rank_snapshot", 10, lambda: _rank_snapshot_step(target)),
        # Before x4_list (#1016): a month or quarter it writes during its
        # window can be available on T (announcement_date = the fetch date
        # while the deadline is ahead), and the research tool reading the
        # same T later sees it; x4_list must see it too.  It waits on nothing.
        ("period_backfill", 11, lambda: _period_backfill_step(target)),
        # The X4 list (#1016): bars, monthly revenues and quarterly EPS alone.
        ("x4_list", 12, lambda: _x4_list_step(target)),
        # Before the LLM notes, which can take long; the sequence only orders
        # the step rows (rows are found by step name).
        ("plan_tracking", 13, lambda: _plan_tracking_step(target)),
        ("strategy_levels", 14, lambda: _strategy_levels_step(target)),
        # After strategy_levels, whose rows the tiers read (#476).
        ("action_tiers", 15, lambda: _action_tiers_step(target)),
        ("candidate_notes", 16, lambda: _candidate_note_step(target)),
        # The clusters and theme candidates (#1018): on the bars alone; last,
        # so its LLM calls never delay the notes.
        ("theme_discovery", 17, lambda: _theme_discovery_step(target)),
        # The candidate pool (#1020): after theme_discovery, as it reads the
        # day's clusters, heat, lists and today list; the morning run is preopen's.
        ("candidate_pool", 18, lambda: _candidate_pool_step(target)),
        # The short pool (#1229): after the candidate pool, on the day's heat,
        # bars and chips; the morning run is preopen's.
        ("short_pool", 19, lambda: _short_pool_step(target)),
        # The pre-market AI scores (#1043): after the pool, on the day's bars alone.
        ("premarket_score", 20, lambda: _premarket_score_step(target)),
        # The AI list scores (#1147): after premarket_score, on the day's bars alone.
        ("ai_list_score", 21, lambda: _ai_list_score_step(target)),
        # The AI list open checks (#1148): on the day's bars alone.
        ("ai_list_open_check", 22, lambda: _ai_list_open_check_step(target)),
        # The AI short list scores (#1233): on the day's bars alone, last.
        ("ai_short_score", 23, lambda: _ai_short_score_step(target)),
        # The SITCA fund holdings (#1312): one look at the site's dropdowns, the
        # requests only when a new period is listed; last, as nothing reads it.
        ("fund_holdings", 24, lambda: _fund_holdings_step(target)),
        # The bar count of the home header (#1665): last, after every bar
        # this run writes; a bar added later is counted by the page.
        ("market_counts", 25, lambda: _market_counts_step(target)),
        # The workbench's 族群資金流 (#1717): after hot_group (analyze) and theme_heat,
        # whose ranks it reads, and every bar; last, as nothing in the run reads it.
        ("workbench_flow", 26, lambda: _workbench_flow_step(target)),
    ]
    if collect_status != "success":
        if collect_status == "skipped" and _no_session_confirmed(run_id, target):
            # The official sources explicitly reported no session for the
            # target weekday (holiday/typhoon closure).
            status, reason = "non_trading_day", "official_no_session"
        elif collect_status == "skipped":
            status, reason = NON_TRADING_UNCONFIRMED, "official_no_session_unconfirmed"
        else:
            status, reason = (
                ("partial" if collect_status == "partial" else "failed"),
                "official_collection_incomplete",
            )
        for step, sequence, _action in later:
            _record_step(run_id, step, sequence, status="skipped", error=reason)
            output[step] = {"status": "skipped", "reason": reason}
        no_session = status in {"non_trading_day", NON_TRADING_UNCONFIRMED}
        error = None if no_session else str(collected.get("error") or reason)
        if status == "partial":
            warnings = (
                collected.get("core_warnings", collected.get("warnings", [])) or []
            )
            error = "collect partial: " + "; ".join(str(item) for item in warnings[:5])
        _finish(
            run_id,
            status,
            records=int(collected.get("records", 0) or 0),
            error=error,
            summary=_summary(summary_steps, collected, reason=reason),
        )
        output["status"] = status
        return output

    statuses = summary_steps
    errors: list[str] = []
    failed: list[str] = []
    for step, sequence, action in later:
        # evaluate and candidates need a successful analyze; indicators only
        # need the bars collect just stored, so an analyze failure does not
        # block them; plan_tracking needs neither.  An
        # analyze failure also skips strategy_levels, and a candidates failure
        # candidate_notes; their own results never fail the run.
        blocked_by = next((name for name in failed if name in STEP_REQUIRES[step]), "")
        if blocked_by:
            reason = f"{blocked_by}_not_successful"
            _record_step(run_id, step, sequence, status="skipped", error=reason)
            output[step] = {"status": "skipped", "reason": reason}
            statuses[step] = "skipped"
            failed.append(step)
            continue
        result = _run_step(run_id, step, sequence, action)
        output[step] = result
        statuses[step] = str(result.get("status"))
        acceptable = {"success", "no_data"} | (
            {"not_configured"} if step == "indicators" else set()
        )
        if statuses[step] not in acceptable and step not in NON_BLOCKING_STEPS:
            failed.append(step)
            errors.append(
                f"{step}: {result.get('error') or result.get('reason') or statuses[step]}"
            )
    status = "failed" if errors else "success"
    error = "; ".join(errors) or None
    _finish(
        run_id,
        status,
        records=int(collected.get("records", 0) or 0),
        error=error,
        summary=_summary(statuses, collected, backfill=output.get("period_backfill")),
    )
    output["status"] = status
    return output


def _summary(
    steps: dict[str, str],
    collected: dict[str, Any],
    *,
    reason: str | None = None,
    backfill: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary: dict[str, Any] = {"steps": steps}
    if reason:
        summary["reason"] = reason
    # Non-core source warnings do not change the status; keep them visible.
    warnings = list(collected.get("noncore_warnings") or [])[:20]
    if isinstance(backfill, dict):
        # The window backfill's outcome (#536), shown by schedule-runs; when it
        # did not succeed it is one more non-core warning.
        summary[period_backfill.STEP] = period_backfill.summary(backfill)
        warning = period_backfill.noncore_warning(backfill)
        if warning:
            warnings.append(warning)
    if warnings:
        summary["noncore_warnings"] = warnings
    return summary


def schedule_run_dict(run: ScheduleRun, steps: list[ScheduleRunStep]) -> dict[str, Any]:
    return {
        "id": run.id,
        "job": run.job,
        "target_date": run.target_date.isoformat(),
        "trigger": run.trigger,
        "status": run.status,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "records": run.records,
        "error": run.error,
        "summary": run.summary_json or {},
        "steps": [
            {
                "step": step.step,
                "status": step.status,
                "started_at": step.started_at.isoformat() if step.started_at else None,
                "finished_at": step.finished_at.isoformat()
                if step.finished_at
                else None,
                "records": step.records,
                "error": step.error,
                "ingestion_run_id": step.ingestion_run_id,
            }
            for step in sorted(steps, key=lambda item: item.sequence)
        ],
    }


def list_schedule_runs(
    limit: int = 20, target_date: date | None = None
) -> list[dict[str, Any]]:
    with pipeline.SessionLocal() as db:
        query = select(ScheduleRun).order_by(desc(ScheduleRun.id)).limit(limit)
        if target_date is not None:
            query = query.where(ScheduleRun.target_date == target_date)
        runs = db.scalars(query).all()
        result = []
        for run in runs:
            steps = db.scalars(
                select(ScheduleRunStep).where(ScheduleRunStep.schedule_run_id == run.id)
            ).all()
            result.append(schedule_run_dict(run, list(steps)))
        return result
