"""The performance trend of the API's natural traffic (#1668): daily rollups and the admin page's view.

The api appends each request's timing line to ``<data>/logs/perf/api-YYYYMMDD.jsonl`` (``app.perf_timing``). Once a day
the scheduler's perf-rollup job (``worker.perf_rollup``) reads the closed days' files and writes ``perf_rollups``: one row
per Taipei day, program version, route template and schedule overlap, with sample, error, cancel and cache counts and the
median and P95 of the successful lines (P95 null below ``perf_compare.MIN_SAMPLES``: 樣本不足). It deletes the files
older than ``LOG_KEEP_DAYS`` and the rows older than ``ROLLUP_KEEP_DAYS``. GET ``/api/system/perf`` only reads the table
and the pre-deploy check's result files (``regress-*.json``, tools/perf/bench.py regress). Rules and commands:
docs/ops/PERF_TIMING.md「效能趨勢」.

Schedule overlap is the actual run time, not the clock: a line inside a daily run (``schedule_runs``) is ``daily``,
inside a news or news-llm run (``ingestion_runs`` ``news`` / ``news_llm``) ``news``, else ``normal``; daily wins.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import perf_compare
from .models import IngestionRun, PerfRollup, ScheduleRun
from .perf_timing import API_LOG_PREFIX, LOG_KIND, TAIPEI, api_log_path

LOG_KEEP_DAYS = 14
ROLLUP_KEEP_DAYS = 400
NORMAL, DAILY, NEWS = "normal", "daily", "news"
OVERLAPS = (NORMAL, DAILY, NEWS)
NEWS_RUN_TYPES = ("news", "news_llm")
REGRESS_PREFIX = "regress-"
# Result files the page lists, newest first.
REGRESS_SHOWN = 10
UNKNOWN_VERSION = "unknown"
# How long a run without an end can still be running: its job's limit (worker.job.TIME_LIMIT_MINUTES daily / news,
# which ends news-llm too). The app layer does not import the worker; a test keeps the two equal.
OPEN_RUN_LIMIT = {DAILY: timedelta(minutes=150), NEWS: timedelta(minutes=90)}


@dataclass(frozen=True)
class Window:
    kind: str
    start: datetime  # UTC-naive, as the run tables store
    end: datetime


def taipei_day_bounds(day: date) -> tuple[datetime, datetime]:
    """The UTC-naive start and end of a Taipei day."""
    start = datetime(day.year, day.month, day.day, tzinfo=TAIPEI).astimezone(
        timezone.utc
    )
    return start.replace(tzinfo=None), (start + timedelta(days=1)).replace(tzinfo=None)


def read_log(path: Path):
    """The ``api_timing`` records of one file; a line that is not one (torn, foreign) is skipped."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return []
    records = []
    for line in text.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            record = json.loads(line[start:])
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("kind") == LOG_KIND:
            records.append(record)
    return records


def _utc_naive(value: str) -> datetime | None:
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def schedule_windows(session: Session, day: date, now: datetime) -> list[Window]:
    """The daily and news runs that overlap the Taipei DAY (UTC-naive NOW).

    A run without an end (still running, or killed and never closed) counts until NOW but no longer than its job's
    limit (``OPEN_RUN_LIMIT``), so a left-over ``running`` row does not mark every later day as daily or news.
    """
    start, end = taipei_day_bounds(day)
    windows = []
    for kind, model, extra in (
        (DAILY, ScheduleRun, ()),
        (NEWS, IngestionRun, (IngestionRun.run_type.in_(NEWS_RUN_TYPES),)),
    ):
        limit = OPEN_RUN_LIMIT[kind]
        rows = session.execute(
            select(model.started_at, model.finished_at).where(
                *extra,
                model.started_at < end,
                (model.finished_at.is_(None) & (model.started_at >= start - limit))
                | (model.finished_at >= start),
            )
        ).all()
        windows += [Window(kind, s, f or min(now, s + limit)) for s, f in rows]
    return windows


def overlap_of(moment: datetime, windows: list[Window]) -> str:
    kinds = {w.kind for w in windows if w.start <= moment <= w.end}
    if DAILY in kinds:
        return DAILY
    if NEWS in kinds:
        return NEWS
    return NORMAL


def _median(values):
    return round(statistics.median(values), 1) if values else None


def rollup_rows(records, windows: list[Window], day: date) -> list[dict]:
    """The rollup rows of one Taipei DAY's RECORDS (lines of other days are left out)."""
    start, end = taipei_day_bounds(day)
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for record in records:
        moment = _utc_naive(record.get("ts"))
        if moment is None or not (start <= moment < end):
            continue
        key = (
            str(record.get("ver") or UNKNOWN_VERSION)[:40],
            str(record.get("method") or "")[:10],
            str(record.get("route") or "")[:200],
            overlap_of(moment, windows),
        )
        groups[key].append(record)
    rows = []
    for (version, method, route, overlap), group in sorted(groups.items()):
        ok = [r for r in group if r.get("outcome") == "ok"]
        total = perf_compare.summary([r.get("total_ms") for r in ok])
        ttfb = perf_compare.summary([r.get("ttfb_ms") for r in ok])
        cache = [r.get("cache") for r in group if r.get("cache") is not None]
        rows.append(
            {
                "day": day,
                "version": version,
                "method": method,
                "route": route,
                "overlap": overlap,
                "samples": len(group),
                "ok": len(ok),
                "errors": sum(r.get("outcome") == "error" for r in group),
                "cancelled": sum(r.get("outcome") == "cancelled" for r in group),
                "cache_known": len(cache),
                "cache_hits": sum(bool(c) for c in cache),
                "total_median_ms": total["median"],
                # A P95 only from MIN_SAMPLES successful lines on (summary's rule): else 樣本不足.
                "total_p95_ms": total["p95"],
                "ttfb_median_ms": ttfb["median"],
                "ttfb_p95_ms": ttfb["p95"],
                "sql_count_median": _median(
                    [r["sql_count"] for r in ok if r.get("sql_count") is not None]
                ),
            }
        )
    return rows


def rollup_day(
    session: Session, log_dir: Path, day: date, now: datetime | None = None
) -> int:
    """Replace the Taipei DAY's rows with those of its file; returns the rows written. The caller commits."""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    records = read_log(api_log_path(log_dir, day))
    rows = rollup_rows(records, schedule_windows(session, day, now), day)
    session.execute(delete(PerfRollup).where(PerfRollup.day == day))
    for row in rows:
        session.add(PerfRollup(**row, computed_at=now))
    session.flush()
    return len(rows)


def log_days(log_dir: Path) -> list[date]:
    days = []
    for path in log_dir.glob(f"{API_LOG_PREFIX}*.jsonl"):
        stem = path.stem[len(API_LOG_PREFIX) :]
        try:
            days.append(datetime.strptime(stem, "%Y%m%d").date())
        except ValueError:
            continue
    return sorted(days)


def run_rollup(session: Session, log_dir: Path, today: date, now=None) -> dict:
    """The job's one run on Taipei TODAY: roll up every closed day that still has its file, then prune.

    Every closed day with a file is rolled up again (a day missed while the host slept is caught up; a rerun writes the
    same rows). Files older than LOG_KEEP_DAYS and rows older than ROLLUP_KEEP_DAYS are deleted. Returns a summary.
    """
    written = {}
    for day in log_days(log_dir):
        if day >= today:
            continue
        written[day.isoformat()] = rollup_day(session, log_dir, day, now)
    keep_from = today - timedelta(days=LOG_KEEP_DAYS)
    removed = []
    for day in log_days(log_dir):
        if day < keep_from:
            api_log_path(log_dir, day).unlink(missing_ok=True)
            removed.append(day.isoformat())
    pruned = session.execute(
        delete(PerfRollup).where(
            PerfRollup.day < today - timedelta(days=ROLLUP_KEEP_DAYS)
        )
    ).rowcount
    return {"rolled_up": written, "logs_removed": removed, "rows_pruned": pruned or 0}


# --- the admin page (GET /api/system/perf): reads only --------------------------------------------------------------


def _row_view(row: PerfRollup) -> dict:
    return {
        "day": row.day.isoformat(),
        "version": row.version,
        "method": row.method,
        "route": row.route,
        "overlap": row.overlap,
        "samples": row.samples,
        "ok": row.ok,
        "errors": row.errors,
        "cancelled": row.cancelled,
        "cache_known": row.cache_known,
        "cache_hits": row.cache_hits,
        "total_median_ms": row.total_median_ms,
        "total_p95_ms": row.total_p95_ms,
        "ttfb_median_ms": row.ttfb_median_ms,
        "sql_count_median": row.sql_count_median,
        "insufficient": row.total_p95_ms is None,
    }


def version_comparison(rows: list[PerfRollup]) -> dict:
    """Each route's latest version against the version before it, on the ``normal`` overlap only.

    A version's side is its latest day with a P95 (MIN_SAMPLES ok lines). The current version is the one seen last (a
    rollback's older version too); on a deploy day both are seen, and the one seen first later is the newer.
    """
    normal = [r for r in rows if r.overlap == NORMAL]
    first_day: dict[str, date] = {}
    last_day: dict[str, date] = {}
    for row in normal:
        first_day[row.version] = min(row.day, first_day.get(row.version, row.day))
        last_day[row.version] = max(row.day, last_day.get(row.version, row.day))
    order = sorted(first_day, key=lambda v: (last_day[v], first_day[v], v))
    if len(order) < 2:
        return {"current": order[-1] if order else None, "previous": None, "routes": []}
    current, previous = order[-1], order[-2]

    def side(version, method, route):
        days = sorted(
            (
                r
                for r in normal
                if r.version == version and r.method == method and r.route == route
            ),
            key=lambda r: r.day,
            reverse=True,
        )
        best = next(
            (r for r in days if r.total_p95_ms is not None), days[0] if days else None
        )
        if best is None:
            return None
        return {
            "day": best.day.isoformat(),
            "ok": best.ok,
            "p95": best.total_p95_ms,
            "median": best.total_median_ms,
            "errors": best.errors,
            "samples": best.samples,
        }

    routes = []
    keys = sorted({(r.method, r.route) for r in normal if r.version == current})
    for method, route in keys:
        before, after = side(previous, method, route), side(current, method, route)
        result = perf_compare.judge(before, after)
        routes.append(
            {
                "method": method,
                "route": route,
                "previous": before,
                "current": after,
                "verdict": result["verdict"],
                "reasons": result["reasons"],
            }
        )
    return {"current": current, "previous": previous, "routes": routes}


def _field(body: dict, section: str, key: str, kind):
    """``body[section][key]`` when it is a KIND (bool is not a number), else None."""
    value = body.get(section)
    value = value.get(key) if isinstance(value, dict) else None
    return value if isinstance(value, kind) and not isinstance(value, bool) else None


def regress_results(log_dir: Path, shown: int = REGRESS_SHOWN) -> list[dict]:
    """The pre-deploy check's result files (``regress-<version>.json``), newest first; unreadable ones are skipped."""
    results = []
    try:
        paths = sorted(
            log_dir.glob(f"{REGRESS_PREFIX}*.json"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        paths = []
    # Only the newest files are read: the directory keeps every check's result.
    for path in paths[: shown * 2]:
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(body, dict):
            continue
        results.append(
            {
                "baseline": body.get("baseline"),
                "candidate": body.get("candidate"),
                "finished_at": body.get("finished_at"),
                "verdict": body.get("verdict"),
                "data_date": body.get("data_date"),
                # #1699: how the two versions were measured and how long the check waited for other containers;
                # files before it (no ``format``) have neither, so both are null.
                "order_mode": _field(body, "order", "mode", str),
                "order_reason": _field(body, "order", "reason", str),
                "load_waited_s": _field(body, "load", "waited_s", (int, float)),
                "pages": body.get("pages") or [],
                "requests": [
                    r
                    for r in body.get("requests") or []
                    if isinstance(r, dict)
                    and r.get("verdict") == perf_compare.REGRESSED
                ],
            }
        )
    results.sort(key=lambda r: str(r.get("finished_at") or ""), reverse=True)
    return results[:shown]


def trend_view(session: Session, log_dir: Path, today: date, days: int = 14) -> dict:
    since = today - timedelta(days=days)
    rows = (
        session.execute(
            select(PerfRollup)
            .where(PerfRollup.day >= since)
            .order_by(
                PerfRollup.day.desc(),
                PerfRollup.overlap,
                PerfRollup.route,
                PerfRollup.method,
                PerfRollup.version,
            )
        )
        .scalars()
        .all()
    )
    # The comparison looks back over every kept day: the version before may be older than the shown days.
    normal = (
        session.execute(select(PerfRollup).where(PerfRollup.overlap == NORMAL))
        .scalars()
        .all()
    )
    return {
        "days": days,
        "min_samples": perf_compare.MIN_SAMPLES,
        "rule": {
            "ratio": perf_compare.RATIO,
            "min_delta_ms": perf_compare.MIN_DELTA_MS,
            "min_extra_errors": perf_compare.MIN_EXTRA_ERRORS,
            "statistics": list(perf_compare.STATISTICS),
        },
        "rows": [_row_view(r) for r in rows],
        "versions": version_comparison(normal),
        "regress": regress_results(log_dir),
    }
