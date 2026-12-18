"""The quarterly statements job: cash flows and late filers (Issue #1643, B).

``worker.cli quarterly-statements season`` (serve's ``statements`` job, every day
09:10 Taipei, #1643 decision 7839459258) asks the new MOPS site's one-company pages
(``worker.quarterly_statements_pages``) for the quarter whose last filing deadline
has passed:

- **Which quarter**: Q1 from 6/1, Q2 from 9/1, Q3 from 12/1, Q4 (the annual report)
  from 4/1 of the next year, for ``WINDOW_DAYS`` days (``season_of``).  Outside a
  window the run is ``skipped`` (``outside_window``) and asks nothing.
- **Who**: the listed and OTC common stocks (``stock``／``ipo``, active).  A company
  with the quarter's row (the daily's OpenAPI summaries, A) gets ``t164sb05`` (cash
  flow) until its row has ``data_json.cash_flow``.  A company without one is a late
  filer, asked ``t164sb03`` and ``t164sb04`` (and ``t164sb05``) and written as a new
  row, but only once A has the quarter for ``LATE_FILER_SHARE`` of the companies:
  before A changes quarter every company lacks a row, so they are only counted
  (``deferred``).
- **Nothing twice in a run**; the next day's run asks what is still missing, so a run
  cut short (time limit, a container recreated, a host asleep) is continued the next
  morning.  A ``running`` run of this kind left by a killed process is closed
  (``abandoned``) when the next one starts: the job's lock tells it is dead.
- **When**: one request at a time, ``REQUEST_INTERVAL_SECONDS`` apart; none in
  ``QUIET_WINDOWS`` (the daily 20:30–23:30, the morning 08:00–09:00, and the news
  runs on even hours :58–:10): the run waits them out within its ``budget``.
  ``ABORT_AFTER_FAILURES`` failed requests in a row stop it.
- ``already_complete`` when every company has its cash flow.

``worker.cli quarterly-statements pages --quarter YYYYQn --pages balance,income`` is
the same code for one quarter's companies without a row (#1643 第 4 項: 2026Q2's
balance sheets and income statements, about 3,900 requests), with no window and no
90% rule.

Rows: a cash flow fills ``cfo_ytd``, ``capex_ytd``, ``depreciation_ytd`` and
``amortisation_ytd`` of the row and ``data_json.cash_flow`` (source, raw id, report
type), the rest of the row as it was; same values change nothing.  A late filer's row
is ``source=mops_t164sb03_04``, ``raw_payload_id`` the balance sheet's capture,
``data_json.income_raw_payload_id`` the income statement's, and its
``announcement_date`` the Taipei day it was first read (``first_seen_fetch_date``).
Each answer is one ``raw_payloads`` row (``source=mops``) of the run.  One
``ingestion_runs`` row a run (``RUN_TYPE``), committed after every company.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock_time
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun, Instrument, QuarterlyStatement
from worker import pipeline, sources
from worker import quarterly_statements_pages as pages
from worker.quarterly_fundamentals import Quarter
from worker.quarterly_statements import FIELDS
from worker.quarterly_statements_collect import COLUMNS as SUMMARY_COLUMNS

TAIPEI = timezone(timedelta(hours=8))
RUN_TYPE = "quarterly_statements_season"
PAGES_RUN_TYPE = "quarterly_statements_pages"
SOURCE = "mops_t164sb03_04"
CASH_FLOW_SOURCE = "mops_t164sb05"
RAW_SOURCE = "mops"
REQUEST_INTERVAL_SECONDS = 3.6
ABORT_AFTER_FAILURES = 3
LATE_FILER_SHARE = 0.9
WINDOW_DAYS = 30
# The scheduled run's own limit, inside the job's 160 minutes.
SEASON_BUDGET_MINUTES = 150.0
KINDS = ("stock", "ipo")
EXCHANGES = ("TWSE", "TPEx")
# quarter -> (month, day) its window opens, the day after the last deadline (金控
# 5/30, 8/31, 11/29; the annual report 3/31 of the next year).
WINDOW_OPENS = {1: (6, 1), 2: (9, 1), 3: (12, 1), 4: (4, 1)}
# Taipei clock windows with no request: the daily (21:15-23:30 and a margin), the
# morning jobs (08:15-08:50) and the even-hour news runs.
QUIET_WINDOWS = (
    (clock_time(20, 30), clock_time(23, 30)),
    (clock_time(8, 0), clock_time(9, 0)),
)
NEWS_QUIET_BEFORE = 2  # minutes before an even hour
NEWS_QUIET_AFTER = 10  # minutes after it
CASH_FLOW_COLUMNS = tuple(pages.CASH_FLOW)
LATE_COLUMNS = SUMMARY_COLUMNS
MAX_LISTED = 200


def season_of(today: date) -> tuple[Quarter, date] | None:
    """The quarter whose window holds TODAY, and the day the window opened."""

    for year in (today.year, today.year - 1):
        for number, (month, day) in WINDOW_OPENS.items():
            opens = date(year + (1 if number == 4 else 0), month, day)
            if opens <= today < opens + timedelta(days=WINDOW_DAYS):
                return Quarter(year, number), opens
    return None


def quiet_until(moment: datetime) -> datetime | None:
    """When the quiet window MOMENT (Taipei) is in ends, or None outside one."""

    local = moment.astimezone(TAIPEI)
    clock = local.time()
    for begin, end in QUIET_WINDOWS:
        if begin <= clock < end:
            return local.replace(
                hour=end.hour, minute=end.minute, second=0, microsecond=0
            )
    if local.hour % 2 == 0 and local.minute < NEWS_QUIET_AFTER:
        return local.replace(minute=NEWS_QUIET_AFTER, second=0, microsecond=0)
    if local.hour % 2 == 1 and local.minute >= 60 - NEWS_QUIET_BEFORE:
        return (local + timedelta(hours=1)).replace(
            minute=NEWS_QUIET_AFTER, second=0, microsecond=0
        )
    return None


def fetch_official(page: str, symbol: str, quarter: Quarter) -> Any:
    """One POST of PAGE for SYMBOL and QUARTER."""

    return sources.fetch_json(
        page_url(page),
        method="POST",
        json_body=pages.request_body(symbol, quarter),
    )


def page_url(page: str) -> str:
    return f"{sources.MOPS_STATEMENT_API}/{sources.MOPS_STATEMENT_PAGES[page]}"


def endpoint(page: str, symbol: str, quarter: Quarter) -> str:
    """The raw payload's endpoint: the URL and the body's keys."""

    return (
        f"{page_url(page)}?companyId={symbol}&year={quarter.year - 1911}"
        f"&season={quarter.quarter}"
    )


# --- who ----------------------------------------------------------------------------


def companies(db: Session) -> list[Instrument]:
    return list(
        db.scalars(
            select(Instrument)
            .where(
                Instrument.exchange.in_(EXCHANGES),
                Instrument.instrument_type.in_(KINDS),
                Instrument.status == "active",
            )
            .order_by(Instrument.symbol, Instrument.exchange)
        )
    )


def quarter_rows(db: Session, quarter: Quarter) -> dict[int, QuarterlyStatement]:
    return {
        row.instrument_id: row
        for row in db.scalars(
            select(QuarterlyStatement).where(
                QuarterlyStatement.period_end == quarter.period_end,
                QuarterlyStatement.fiscal_period == f"Q{quarter.quarter}",
            )
        )
    }


@dataclass
class Plan:
    cash_flow: list[Instrument] = field(default_factory=list)
    late: list[Instrument] = field(default_factory=list)
    deferred: int = 0
    complete: int = 0
    population: int = 0
    with_rows: int = 0


def plan_season(db: Session, quarter: Quarter) -> Plan:
    universe = companies(db)
    rows = quarter_rows(db, quarter)
    result = Plan(population=len(universe))
    missing = []
    for item in universe:
        row = rows.get(item.id)
        if row is None:
            missing.append(item)
        elif (row.data_json or {}).get("cash_flow"):
            result.complete += 1
        else:
            result.cash_flow.append(item)
    result.with_rows = result.population - len(missing)
    if universe and result.with_rows >= LATE_FILER_SHARE * len(universe):
        result.late = missing
    else:
        result.deferred = len(missing)
    return result


def plan_pages(db: Session, quarter: Quarter) -> list[Instrument]:
    rows = quarter_rows(db, quarter)
    return [item for item in companies(db) if item.id not in rows]


def failed_before(db: Session, run_type: str, quarter: Quarter) -> set[str]:
    """The symbols an earlier run of RUN_TYPE for QUARTER failed on (its ``errors``)."""

    symbols: set[str] = set()
    for metadata in db.scalars(
        select(IngestionRun.metadata_json).where(
            IngestionRun.run_type == run_type,
            IngestionRun.data_as_of == quarter.period_end.isoformat(),
        )
    ):
        for error in (metadata or {}).get("errors", []):
            if isinstance(error, dict) and error.get("symbol"):
                symbols.add(str(error["symbol"]))
    return symbols


def retried_last(
    items: list[Instrument], failed: set[str]
) -> tuple[list[Instrument], list[Instrument]]:
    """ITEMS split into the ones not failed before and the ones that were (#1643
    review 7841115041): a page read wrong every day would otherwise come first the
    next morning and stop the run (three failures in a row) before the rest."""

    return (
        [item for item in items if item.symbol not in failed],
        [item for item in items if item.symbol in failed],
    )


# --- the run --------------------------------------------------------------------------


class Stop(Exception):
    """No more requests in this run (out of time, or too many failures)."""


class Asker:
    """One request at a time: the spacing, the quiet windows, the budget, the failures."""

    def __init__(
        self,
        db: Session,
        run: IngestionRun,
        fetch: Callable[[str, str, Quarter], Any],
        *,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
        budget_seconds: float | None,
        max_requests: int | None,
    ) -> None:
        self.db, self.run, self.fetch = db, run, fetch
        self.now, self.sleep, self.monotonic = now, sleep, monotonic
        self.started = monotonic()
        self.budget = budget_seconds
        self.max_requests = max_requests
        self.last: float | None = None
        self.requests = 0
        self.failures_in_row = 0
        self.waited_quiet = 0.0
        self.outcomes: Counter[str] = Counter()

    def _wait(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self.budget is not None:
            left = self.budget - (self.monotonic() - self.started)
            if seconds >= left:
                raise Stop(f"out of time: {self.budget / 60:g} minutes used up")
        self.sleep(seconds)

    def ask(self, page: str, symbol: str, quarter: Quarter) -> pages.Page | None:
        """The read answer, or None when it failed (recorded)."""

        if self.max_requests is not None and self.requests >= self.max_requests:
            raise Stop(f"--max-requests {self.max_requests} sent")
        if self.last is not None:
            self._wait(REQUEST_INTERVAL_SECONDS - (self.monotonic() - self.last))
        while (until := quiet_until(self.now())) is not None:
            seconds = (until - self.now().astimezone(TAIPEI)).total_seconds()
            self._wait(seconds)
            self.waited_quiet += seconds
        self.requests += 1
        try:
            payload = self.fetch(page, symbol, quarter)
        except Exception as exc:
            return self._failed(f"{page} {symbol}: request failed: {exc}", symbol)
        finally:
            self.last = self.monotonic()
        try:
            captured = sources.capture_payload(
                RAW_SOURCE,
                endpoint(page, symbol, quarter),
                payload,
                quarter.period_end.isoformat(),
            )
            raw = pipeline._upsert_raw_payload(self.db, self.run, captured)
            self.db.commit()
        except Exception as exc:
            self.db.rollback()
            return self._failed(f"{page} {symbol}: {type(exc).__name__}: {exc}", symbol)
        try:
            read = pages.read_page(payload, page, quarter, symbol)
        except pages.PageError as exc:
            return self._failed(
                f"{page} {symbol}: {exc}", symbol, raw_payload_id=raw.id
            )
        self.failures_in_row = 0
        read.raw_payload_id = raw.id
        return read

    def _failed(self, error: str, symbol: str, **extra: Any) -> None:
        self.failures_in_row += 1
        errors = self.run.metadata_json.get("errors", [])
        self.run.metadata_json = {
            **self.run.metadata_json,
            "errors": [
                *errors,
                {"error": error, "symbol": symbol, **extra},
            ][-MAX_LISTED:],
        }
        self.db.commit()
        if self.failures_in_row >= ABORT_AFTER_FAILURES:
            raise Stop(f"{ABORT_AFTER_FAILURES} failed requests in a row: {error}")
        return None


def _cash_flow(
    db: Session, row: QuarterlyStatement, read: pages.Page, path: str
) -> str:
    values = {name: read.values.get(name) for name in CASH_FLOW_COLUMNS}
    details = {
        "source": CASH_FLOW_SOURCE,
        "endpoint": path,
        "raw_payload_id": read.raw_payload_id,
        "report_type": read.report_type,
    }
    stored = (row.data_json or {}).get("cash_flow")
    if stored and all(getattr(row, name) == value for name, value in values.items()):
        return "unchanged"
    for name, value in values.items():
        setattr(row, name, value)
    row.data_json = {**(row.data_json or {}), "cash_flow": details}
    db.flush()
    return "written"


def _late_row(
    db: Session,
    item: Instrument,
    quarter: Quarter,
    sheet: pages.Page,
    income: pages.Page,
    today: date,
) -> QuarterlyStatement:
    values = {**sheet.values, **income.values}
    row = QuarterlyStatement(
        instrument_id=item.id,
        period_end=quarter.period_end,
        fiscal_period=f"Q{quarter.quarter}",
        announcement_date=today,
        **{name: values.get(name) for name in LATE_COLUMNS},
        source=SOURCE,
        raw_payload_id=sheet.raw_payload_id,
        data_as_of=quarter.period_end,
        collected_at=utcnow(),
        data_json={
            "source": SOURCE,
            "report_type": sheet.report_type,
            "balance_endpoint": endpoint("balance", item.symbol, quarter),
            "income_endpoint": endpoint("income", item.symbol, quarter),
            "income_raw_payload_id": income.raw_payload_id,
            "announcement_basis": "first_seen_fetch_date",
            "fallbacks": [*sheet.fallbacks, *income.fallbacks],
            "not_read": [
                name
                for name in FIELDS
                if name not in SUMMARY_COLUMNS and name not in CASH_FLOW_COLUMNS
            ],
        },
    )
    db.add(row)
    db.flush()
    return row


def _late(
    asker: Asker,
    item: Instrument,
    quarter: Quarter,
    wanted: tuple[str, ...],
    today: date,
) -> str:
    """A company without the quarter's row: its pages, a new row; the outcome."""

    db = asker.db
    sheet = asker.ask("balance", item.symbol, quarter)
    if sheet is None:
        return "failed"
    if sheet.no_data:
        return "no_data"
    income = asker.ask("income", item.symbol, quarter)
    if income is None:
        return "failed"
    if income.no_data:
        return "no_data"
    row = _late_row(db, item, quarter, sheet, income, today)
    db.commit()
    if "cash_flow" in wanted:
        flow = asker.ask("cash_flow", item.symbol, quarter)
        if flow is not None and not flow.no_data:
            _cash_flow(db, row, flow, endpoint("cash_flow", item.symbol, quarter))
            db.commit()
    return "late_written"


def _open_run(
    db: Session, run_type: str, period: Quarter, today: date, /, **extra: Any
) -> IngestionRun:
    # The job's lock is held: a run of this kind still ``running`` is a dead one.
    for stale in db.scalars(
        select(IngestionRun).where(
            IngestionRun.run_type == run_type, IngestionRun.status == "running"
        )
    ):
        stale.status = "abandoned"
        stale.error = "abandoned: its process ended before it finished"
        stale.finished_at = utcnow()
    run = IngestionRun(
        run_type=run_type,
        source=RAW_SOURCE,
        run_date=today,
        status="running",
        records=0,
        data_as_of=period.period_end.isoformat(),
        metadata_json={"quarter": period.label, **extra},
    )
    db.add(run)
    db.commit()
    return run


def _close(
    db: Session, run: IngestionRun, asker: Asker, outcomes: Counter[str], extra: dict
) -> dict[str, Any]:
    stopped = extra.get("stopped")
    written = outcomes["cash_flow_written"] + outcomes["late_written"]
    failed = outcomes["failed"]
    if stopped and stopped.startswith(f"{ABORT_AFTER_FAILURES} failed"):
        status = "partial" if written else "failed"
    elif stopped or failed:
        status = "partial"
    else:
        status = "success"
    summary = {
        "status": status,
        "requests": asker.requests,
        "seconds": round(asker.monotonic() - asker.started, 1),
        "quiet_wait_seconds": round(asker.waited_quiet, 1),
        "outcomes": dict(sorted(outcomes.items())),
        **extra,
    }
    run.status = status
    run.records = written
    run.error = stopped
    run.finished_at = utcnow()
    run.metadata_json = {**run.metadata_json, **summary}
    db.commit()
    return {"run_id": run.id, **run.metadata_json}


def run_season(
    db: Session,
    today: date,
    *,
    fetch: Callable[[str, str, Quarter], Any] = fetch_official,
    now: Callable[[], datetime] = lambda: datetime.now(TAIPEI),
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    budget_minutes: float | None = SEASON_BUDGET_MINUTES,
    max_requests: int | None = None,
) -> dict[str, Any]:
    """The day's run of the quarter in its window; the summary."""

    season = season_of(today)
    if season is None:
        return {
            "status": "skipped",
            "reason": "outside_window",
            "date": today.isoformat(),
        }
    quarter, opens = season
    plan = plan_season(db, quarter)
    counts = {
        "date": today.isoformat(),
        "quarter": quarter.label,
        "window_opened": opens.isoformat(),
        "population": plan.population,
        "with_rows": plan.with_rows,
        "complete": plan.complete,
        "cash_flow_planned": len(plan.cash_flow),
        "late_planned": len(plan.late),
        "deferred": plan.deferred,
    }
    if not plan.cash_flow and not plan.late:
        if not plan.deferred:
            return {"status": "already_complete", **counts}
        # Only companies waiting for A to change quarter: a run of no request, so
        # the deferred count is in the database too (decision 7839459258).
        run = _open_run(db, RUN_TYPE, quarter, today, **counts)
        run.status = "deferred"
        run.finished_at = utcnow()
        run.metadata_json = {**run.metadata_json, "status": "deferred", "requests": 0}
        db.commit()
        return {"run_id": run.id, **run.metadata_json}
    failed = failed_before(db, RUN_TYPE, quarter)
    cash_flow, cash_flow_retry = retried_last(plan.cash_flow, failed)
    late, late_retry = retried_last(plan.late, failed)
    counts["retried_last"] = len(cash_flow_retry) + len(late_retry)
    order = [
        *(("cash_flow", item) for item in cash_flow),
        *(("late", item) for item in late),
        *(("cash_flow", item) for item in cash_flow_retry),
        *(("late", item) for item in late_retry),
    ]
    run = _open_run(db, RUN_TYPE, quarter, today, **counts)
    asker = Asker(
        db,
        run,
        fetch,
        now=now,
        sleep=sleep,
        monotonic=monotonic,
        budget_seconds=budget_minutes * 60 if budget_minutes else None,
        max_requests=max_requests,
    )
    outcomes: Counter[str] = Counter()
    listed: dict[str, list[str]] = {"no_data": [], "failed": [], "late_written": []}
    rows = quarter_rows(db, quarter)
    stopped = None
    try:
        for kind, item in order:
            if kind == "late":
                outcome = _late(asker, item, quarter, ("cash_flow",), today)
                outcomes[outcome] += 1
                if outcome in listed:
                    listed[outcome].append(f"{item.exchange} {item.symbol}")
                continue
            read = asker.ask("cash_flow", item.symbol, quarter)
            if read is None:
                outcome = "failed"
            elif read.no_data:
                outcome = "cash_flow_no_data"
            else:
                path = endpoint("cash_flow", item.symbol, quarter)
                outcome = f"cash_flow_{_cash_flow(db, rows[item.id], read, path)}"
                db.commit()
            outcomes[outcome] += 1
            if outcome in ("failed", "cash_flow_no_data"):
                listed["no_data" if outcome != "failed" else "failed"].append(
                    f"{item.exchange} {item.symbol}"
                )
    except Stop as exc:
        stopped = str(exc)
    return _close(
        db,
        run,
        asker,
        outcomes,
        {
            "stopped": stopped,
            **{key: value[:MAX_LISTED] for key, value in listed.items()},
        },
    )


def run_pages(
    db: Session,
    quarter: Quarter,
    wanted: tuple[str, ...],
    today: date,
    *,
    fetch: Callable[[str, str, Quarter], Any] = fetch_official,
    now: Callable[[], datetime] = lambda: datetime.now(TAIPEI),
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    max_requests: int | None = None,
    plan_only: bool = False,
) -> dict[str, Any]:
    """QUARTER's companies without a row: their pages (balance and income at least)."""

    targets = plan_pages(db, quarter)
    per_company = len(wanted)
    counts = {
        "quarter": quarter.label,
        "pages": list(wanted),
        "companies": len(targets),
        "planned_requests": len(targets) * per_company,
        "planned_hours": round(
            len(targets) * per_company * REQUEST_INTERVAL_SECONDS / 3600, 1
        ),
    }
    if plan_only or not targets:
        return {"status": "plan" if plan_only else "already_complete", **counts}
    fresh, retry = retried_last(targets, failed_before(db, PAGES_RUN_TYPE, quarter))
    targets = [*fresh, *retry]
    counts["retried_last"] = len(retry)
    run = _open_run(db, PAGES_RUN_TYPE, quarter, today, **counts)
    asker = Asker(
        db,
        run,
        fetch,
        now=now,
        sleep=sleep,
        monotonic=monotonic,
        budget_seconds=None,
        max_requests=max_requests,
    )
    outcomes: Counter[str] = Counter()
    listed: dict[str, list[str]] = {"no_data": [], "failed": []}
    stopped = None
    try:
        for item in targets:
            outcome = _late(asker, item, quarter, wanted, today)
            outcomes[outcome] += 1
            if outcome in listed:
                listed[outcome].append(f"{item.exchange} {item.symbol}")
    except Stop as exc:
        stopped = str(exc)
    return _close(
        db,
        run,
        asker,
        outcomes,
        {
            "stopped": stopped,
            **{key: value[:MAX_LISTED] for key, value in listed.items()},
        },
    )


def row_counts(db: Session, quarter: Quarter) -> dict[str, int]:
    """The quarter's rows by exchange and source (the read-back)."""

    return {
        f"{exchange} {source}": count
        for exchange, source, count in db.execute(
            select(Instrument.exchange, QuarterlyStatement.source, func.count())
            .join(Instrument, Instrument.id == QuarterlyStatement.instrument_id)
            .where(QuarterlyStatement.period_end == quarter.period_end)
            .group_by(Instrument.exchange, QuarterlyStatement.source)
        )
    }
