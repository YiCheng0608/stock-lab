"""collect's quarterly statements step: the OpenAPI summaries (Issue #1643, A).

After a snapshot collect (the day's own, not catchup or backfill) is committed, the
latest quarter's balance sheet (``t187ap07``) and comprehensive income (``t187ap06``)
summaries of both exchanges go into the production ``quarterly_statements`` (0042):
six report formats (``sources.STATEMENT_FORMATS``) × two tables × two exchanges, 24
requests a day (#1617 decision 7838517134).

A feed is one exchange and format (``twse-ci``, ``tpex-fh``…): its two tables, one
``ingestion_runs`` row a collect day (``RUN_TYPE``, request key
``quarterly_statements_collect:<feed>:<date>``) that keeps every attempt.  A company
is written when both tables list it for the same quarter (``unpaired`` otherwise):

- the columns of ``BALANCE``／``INCOME``, thousand NTD as filed (YTD for the income
  ones).  ``-`` and blank are NULL, never 0; any other text that is no number fails
  the feed.  The format's lines that do not exist (``quarterly_statements.
  NOT_APPLICABLE``: a bank's current assets…) stay NULL and are named in
  ``data_json.not_applicable``; every other column of the table is not read here
  (``data_json.not_read``).
- an individual report (``個別``／``個體``) has no parent line: when the parent's line
  and the non-controlling one are both blank, the parent's is the total (equity,
  net income; the research table's ``FALLBACKS``, #1617's check of 1,842
  companies).  A blank parent line beside a non-controlling one stays NULL.
- ``announcement_date`` is the first 出表日期 seen of the quarter, the earliest kept
  (``fundamental_snapshots``' rule): the summaries are republished every day.
- ``raw_payload_id`` is the balance sheet's capture, ``data_json.
  income_raw_payload_id`` the income statement's.  A company whose values did not
  change keeps its row as it was (captures, ``collected_at``, ``data_json``): a
  refetch of the same quarter changes 0 rows.  A changed row lists its values in the
  run's ``value_revision_rows``.  Keys other steps keep in ``data_json``
  (``cash_flow``…) stay.

A failed request, or an answer that does not read (``LayoutError``), writes nothing
of the feed and is the run's status (``partial`` when an earlier attempt of the day
wrote).  After a failed request a host is not asked again in the run.  Nothing here
fails the collect: its status and warnings are decided before this runs.  Requests
go one at a time, at least ``REQUEST_INTERVAL_SECONDS`` apart on a host.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun, Instrument, QuarterlyStatement
from worker import pipeline, sources
from worker.quarterly_fundamentals import Quarter
from worker.quarterly_statements import FIELDS, NOT_APPLICABLE
from worker.sources import OfficialDataError

RUN_TYPE = "quarterly_statements_collect"
REQUEST_KEY = "quarterly_statements_collect:{feed}:{day}"
REQUEST_INTERVAL_SECONDS = 3.5
MAX_ATTEMPTS_KEPT = 10
MAX_LISTED = 200
EXCHANGES = ("TWSE", "TPEx")
TABLES = ("balance", "income")
# The row's source: both summaries of one exchange.
SOURCES = {"TWSE": "twse_t187ap06_07", "TPEx": "tpex_t187ap06_07"}
RAW_SOURCES = {"TWSE": "twse", "TPEx": "tpex"}

# The identity columns: TWSE names them in Chinese, TPEx either way by feed.
CODE = ("公司代號", "SecuritiesCompanyCode")
YEAR = ("年度", "Year")
SEASON = ("季別", "Season")
RELEASED = ("出表日期", "Date")

# column: the summary's names of the line, by format (the first one present wins).
BALANCE: dict[str, tuple[str, ...]] = {
    "total_assets": ("資產總計", "資產總額"),
    "total_liabilities": ("負債總計", "負債總額"),
    "current_assets": ("流動資產",),
    "current_liabilities": ("流動負債",),
    "share_capital_total": ("股本",),
    "equity_parent": (
        "歸屬於母公司業主之權益合計",
        "歸屬於母公司業主權益合計",
        "歸屬於母公司業主之權益",
    ),
    "equity_total": ("權益總計", "權益總額"),
}
INCOME: dict[str, tuple[str, ...]] = {
    "net_income_ytd": ("本期淨利（淨損）", "本期稅後淨利（淨損）"),
    "net_income_parent_ytd": (
        "淨利（淨損）歸屬於母公司業主",
        "淨利（損）歸屬於母公司業主",
    ),
    "gross_profit_ytd": ("營業毛利（毛損）淨額", "營業毛利（毛損）"),
    "operating_income_ytd": ("營業利益（損失）", "營業利益"),
}
# The lines a table must have, whatever the format.
REQUIRED = {
    "balance": ("total_assets", "equity_total"),
    "income": ("net_income_ytd",),
}
# An individual report: its parent's line is the whole when this one is blank too.
NON_CONTROLLING = {
    "equity_parent": ("非控制權益",),
    "net_income_parent_ytd": (
        "淨利（淨損）歸屬於非控制權益",
        "淨利（損）歸屬於非控制權益",
    ),
}
FALLBACK_TO = {
    "equity_parent": "equity_total",
    "net_income_parent_ytd": "net_income_ytd",
}
COLUMNS = (*BALANCE, *INCOME)
NOT_READ = tuple(name for name in FIELDS if name not in COLUMNS)
BLANK = {"", "-", "--", "－"}


class LayoutError(OfficialDataError):
    """A summary that does not read as #1617 found it; nothing of the feed is written."""


@dataclass(frozen=True)
class Feed:
    name: str
    exchange: str
    report_format: str

    def url(self, table: str) -> str:
        return sources.statement_endpoint(self.exchange, table, self.report_format)


# TWSE and TPEx alternate, so neither host waits on itself more than it must.
FEEDS: dict[str, Feed] = {
    feed.name: feed
    for feed in (
        Feed(f"{exchange.lower()}-{report_format}", exchange, report_format)
        for report_format in sources.STATEMENT_FORMATS
        for exchange in EXCHANGES
    )
}


def fetch_official(url: str) -> Any:
    """The answer of one summary."""

    return sources.fetch_json(url)


# --- reading ----------------------------------------------------------------------


def _cell(row: dict[str, Any], names: tuple[str, ...]) -> tuple[str | None, Any]:
    for name in names:
        if name in row:
            return name, row[name]
    return None, None


def amount(value: Any) -> float | None:
    """Thousand NTD; ``-`` and blank are None (no data), never 0."""

    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().replace(",", "")
    if text in BLANK:
        return None
    try:
        return float(text)
    except ValueError:
        raise LayoutError(f"unreadable amount {value!r}") from None


@dataclass
class Line:
    """One company of one table: its quarter, 出表日期 and the amounts."""

    symbol: str
    quarter: Quarter
    released: date
    values: dict[str, float | None]
    blank_minorities: frozenset[str]


def is_placeholder(row: Any) -> bool:
    """A format no company of the market files in answers one row, not ``[]``: every
    column but 出表日期 an empty string (TPEx basi/fh/ins/mim, 2026-12-19).  Only that
    exact shape; a row with any other value set is read (and fails) as a company."""

    if not isinstance(row, dict):
        return False
    rest = [value for name, value in row.items() if name not in RELEASED]
    return bool(rest) and all(value == "" for value in rest)


def placeholder_rows(payload: Any) -> int:
    return sum(map(is_placeholder, payload)) if isinstance(payload, list) else 0


def read_table(payload: Any, table: str) -> dict[tuple[str, Quarter], Line]:
    """The companies of one summary by code and quarter; LayoutError if it does not read.

    Placeholder rows (``is_placeholder``) are skipped."""

    if not isinstance(payload, list):
        raise LayoutError(f"{table}: the answer is not a list of rows")
    columns = BALANCE if table == "balance" else INCOME
    lines: dict[tuple[str, Quarter], Line] = {}
    for row in payload:
        if not isinstance(row, dict):
            raise LayoutError(f"{table}: a row is not an object")
        if is_placeholder(row):
            continue
        _, code = _cell(row, CODE)
        _, year = _cell(row, YEAR)
        _, season = _cell(row, SEASON)
        _, released_text = _cell(row, RELEASED)
        symbol = str(code or "").strip()
        try:
            quarter = Quarter(int(str(year).strip()) + 1911, int(str(season).strip()))
        except ValueError:
            quarter = None
        if quarter is None or not 1 <= quarter.quarter <= 4:
            raise LayoutError(
                f"{table}: {symbol or '?'} has year {year!r} season {season!r}"
            )
        released = sources.parse_roc_date(released_text)
        if not symbol or released is None:
            raise LayoutError(
                f"{table}: a row without a code or 出表日期 ({code!r}, {released_text!r})"
            )
        values: dict[str, float | None] = {}
        for column, names in columns.items():
            name, value = _cell(row, names)
            if name is None and column in REQUIRED[table]:
                raise LayoutError(f"{table}: {symbol} has none of {names}")
            values[column] = amount(value) if name is not None else None
        blank = frozenset(
            column
            for column, names in NON_CONTROLLING.items()
            if column in values
            and _cell(row, names)[0] is not None
            and amount(_cell(row, names)[1]) is None
        )
        key = (symbol, quarter)
        if key in lines:
            raise LayoutError(f"{table}: {symbol} {quarter.label} listed twice")
        lines[key] = Line(symbol, quarter, released, values, blank)
    return lines


def combine(
    balance: dict[tuple[str, Quarter], Line],
    income: dict[tuple[str, Quarter], Line],
    report_format: str,
) -> tuple[dict[tuple[str, Quarter], dict[str, Any]], list[str]]:
    """The rows to write by code and quarter, and the companies one table lacks."""

    rows: dict[tuple[str, Quarter], dict[str, Any]] = {}
    unpaired = sorted(
        f"{symbol} {quarter.label} {'balance' if (symbol, quarter) in balance else 'income'} only"
        for symbol, quarter in set(balance) ^ set(income)
    )
    for key in sorted(set(balance) & set(income), key=lambda k: (k[0], k[1].label)):
        sheet, statement = balance[key], income[key]
        values = {**sheet.values, **statement.values}
        fallbacks = []
        for column, whole in FALLBACK_TO.items():
            blanks = sheet.blank_minorities | statement.blank_minorities
            if (
                values[column] is None
                and column in blanks
                and values[whole] is not None
            ):
                values[column] = values[whole]
                fallbacks.append(column)
        not_applicable = sorted(
            column
            for column in COLUMNS
            if report_format in NOT_APPLICABLE.get(column, frozenset())
        )
        for column in not_applicable:
            values[column] = None
        rows[key] = {
            "values": values,
            "released": min(sheet.released, statement.released),
            "fallbacks": fallbacks,
            "not_applicable": not_applicable,
        }
    return rows, unpaired


# --- writing ----------------------------------------------------------------------


def _values(row: QuarterlyStatement) -> dict[str, Any]:
    return {column: getattr(row, column) for column in COLUMNS}


def write_rows(
    db: Session,
    feed: Feed,
    rows: dict[tuple[str, Quarter], dict[str, Any]],
    balance_raw_id: int,
    income_raw_id: int,
) -> dict[str, Any]:
    """Insert or update the rows of one feed; the counts and the changes."""

    instruments = {
        item.symbol: item
        for item in db.scalars(
            select(Instrument).where(Instrument.exchange == feed.exchange)
        )
    }
    source = SOURCES[feed.exchange]
    counts: Counter[str] = Counter()
    quarters: Counter[str] = Counter()
    released: Counter[str] = Counter()
    unmatched: list[str] = []
    revisions: list[dict[str, Any]] = []
    for (symbol, quarter), item in rows.items():
        quarters[quarter.label] += 1
        released[item["released"].isoformat()] += 1
        instrument = instruments.get(symbol)
        if instrument is None:
            unmatched.append(symbol)
            continue
        row = db.scalar(
            select(QuarterlyStatement).where(
                QuarterlyStatement.instrument_id == instrument.id,
                QuarterlyStatement.period_end == quarter.period_end,
                QuarterlyStatement.fiscal_period == f"Q{quarter.quarter}",
            )
        )
        details = {
            "source": source,
            "report_format": feed.report_format,
            "balance_endpoint": feed.url("balance"),
            "income_endpoint": feed.url("income"),
            "income_raw_payload_id": income_raw_id,
            "announcement_basis": "first_seen_release_date",
            "fallbacks": item["fallbacks"],
            "not_applicable": item["not_applicable"],
            "not_read": list(NOT_READ),
        }
        values = item["values"]
        if row is None:
            db.add(
                QuarterlyStatement(
                    instrument_id=instrument.id,
                    period_end=quarter.period_end,
                    fiscal_period=f"Q{quarter.quarter}",
                    announcement_date=item["released"],
                    **values,
                    source=source,
                    raw_payload_id=balance_raw_id,
                    data_as_of=quarter.period_end,
                    collected_at=utcnow(),
                    data_json=details,
                )
            )
            counts["inserted"] += 1
            continue
        announced = min(row.announcement_date, item["released"])
        before = _values(row)
        if before == values and announced == row.announcement_date:
            counts["unchanged"] += 1
            continue
        changed = {
            column: [before[column], values[column]]
            for column in COLUMNS
            if before[column] != values[column]
        }
        if announced != row.announcement_date:
            changed["announcement_date"] = [
                row.announcement_date.isoformat(),
                announced.isoformat(),
            ]
        revisions.append({"symbol": symbol, "quarter": quarter.label, **changed})
        kept = {
            key: value
            for key, value in (row.data_json or {}).items()
            if key not in details
        }
        for column, value in values.items():
            setattr(row, column, value)
        row.announcement_date = announced
        row.source = source
        row.raw_payload_id = balance_raw_id
        row.data_as_of = quarter.period_end
        row.collected_at = utcnow()
        row.data_json = {**kept, **details}
        counts["updated"] += 1
    db.flush()
    return {
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "unchanged": counts["unchanged"],
        "written": counts["inserted"] + counts["updated"],
        "unmatched": len(unmatched),
        "unmatched_symbols": unmatched[:MAX_LISTED],
        "quarters": dict(sorted(quarters.items())),
        "release_dates": dict(sorted(released.items())),
        "revisions": revisions,
    }


# --- one feed ---------------------------------------------------------------------


def _run(db: Session, feed: Feed, day: date) -> IngestionRun:
    key = REQUEST_KEY.format(feed=feed.name, day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=feed.name,
            run_date=day,
            status="running",
            records=0,
            request_key=key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


class _Spacer:
    """At least REQUEST_INTERVAL_SECONDS between two requests to one host."""

    def __init__(self, sleep, monotonic) -> None:
        self.sleep, self.monotonic = sleep, monotonic
        self.last: dict[str, float] = {}

    def wait(self, host: str) -> None:
        if host in self.last:
            wait = REQUEST_INTERVAL_SECONDS - (self.monotonic() - self.last[host])
            if wait > 0:
                self.sleep(wait)

    def done(self, host: str) -> None:
        self.last[host] = self.monotonic()


def _ask_feed(
    db: Session,
    feed: Feed,
    day: date,
    run: IngestionRun,
    fetch: Callable[[str], Any],
    spacer: _Spacer,
    failed_hosts: set[str],
) -> tuple[dict[str, Any], int]:
    """Ask both tables of one feed and write it; the attempt and the requests sent."""

    attempt: dict[str, Any] = {
        "at": utcnow().isoformat(timespec="seconds"),
        "urls": [feed.url(table) for table in TABLES],
    }
    raws: dict[str, int] = {}
    payloads: dict[str, Any] = {}
    sent = 0
    for table in TABLES:
        url = feed.url(table)
        host = urlsplit(url).hostname or ""
        if host in failed_hosts:
            return {
                **attempt,
                "status": "failed",
                "error": f"not sent: a request to {host} failed earlier in this run",
            }, sent
        spacer.wait(host)
        sent += 1
        try:
            payloads[table] = fetch(url)
        except Exception as exc:  # the source's failure, never the collect's
            failed_hosts.add(host)
            return {
                **attempt,
                "status": "failed",
                "error": f"request failed: {table}: {exc}",
            }, sent
        finally:
            spacer.done(host)
        try:
            captured = sources.capture_payload(
                RAW_SOURCES[feed.exchange], url, payloads[table], day.isoformat()
            )
            raws[table] = pipeline._upsert_raw_payload(db, run, captured).id
            db.commit()
        except Exception as exc:
            db.rollback()
            return {
                **attempt,
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            }, sent
    attempt["raw_payload_ids"] = raws
    try:
        with db.begin_nested():
            rows, unpaired = combine(
                read_table(payloads["balance"], "balance"),
                read_table(payloads["income"], "income"),
                feed.report_format,
            )
            written = write_rows(db, feed, rows, raws["balance"], raws["income"])
        db.commit()
    except Exception as exc:
        db.rollback()
        return {
            **attempt,
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
        }, sent
    return {
        **attempt,
        "status": "success",
        "written": written,
        "unpaired": unpaired,
        "placeholder_rows": sum(placeholder_rows(payloads[table]) for table in TABLES),
    }, sent


def _record(db: Session, run: IngestionRun, attempt: dict[str, Any]) -> dict[str, Any]:
    """Store the attempt on its run; the summary line of it."""

    metadata = dict(run.metadata_json or {})
    line = {
        key: attempt[key]
        for key in ("at", "urls", "status", "raw_payload_ids", "error")
        if key in attempt
    }
    had_rows = bool(metadata.get("written_rows"))
    if attempt["status"] == "success":
        written = attempt["written"]
        counts = {
            key: written[key]
            for key in ("written", "inserted", "updated", "unchanged", "unmatched")
        }
        line.update(counts)
        line["revised"] = len(written["revisions"])
        line["placeholder_rows"] = attempt["placeholder_rows"]
        metadata.update(counts)
        metadata["placeholder_rows"] = attempt["placeholder_rows"]
        metadata["quarters"] = written["quarters"]
        metadata["release_dates"] = written["release_dates"]
        metadata["unmatched_symbols"] = written["unmatched_symbols"]
        metadata["unpaired"] = attempt["unpaired"][:MAX_LISTED]
        metadata["written_rows"] = int(metadata.get("written_rows", 0)) + int(
            written["written"]
        )
        metadata["value_revisions"] = int(metadata.get("value_revisions", 0)) + len(
            written["revisions"]
        )
        metadata["value_revision_rows"] = (
            [*metadata.get("value_revision_rows", []), *written["revisions"]]
        )[:MAX_LISTED]
        if written["written"] or "raw_payload_ids" not in metadata:
            metadata["raw_payload_ids"] = attempt["raw_payload_ids"]
        run.status = "success"
        run.error = None
        run.records = written["written"] + written["unchanged"]
    else:
        error = attempt.get("error") or "failed"
        # Rows an earlier attempt of the day wrote stay as they were.
        run.status = "partial" if had_rows else "failed"
        run.error = error
    metadata["attempts"] = [*metadata.get("attempts", []), line][-MAX_ATTEMPTS_KEPT:]
    run.metadata_json = metadata
    run.finished_at = utcnow()
    db.commit()
    return {"run_status": run.status, "run_id": run.id, **line}


# --- the step ---------------------------------------------------------------------


def collect_quarterly_statements(
    db: Session,
    score_date: date,
    *,
    fetch: Callable[[str], Any] = fetch_official,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    feeds: dict[str, Feed] = FEEDS,
) -> dict[str, Any]:
    """Ask and write every feed not yet a success on ``score_date``; a summary."""

    started = monotonic()
    spacer = _Spacer(sleep, monotonic)
    failed_hosts: set[str] = set()
    lines: dict[str, dict[str, Any]] = {}
    requests = 0
    for feed in feeds.values():
        run = _run(db, feed, score_date)
        db.commit()  # the run outlives an attempt rolled back
        if run.status == "success":
            # The 23:00 rerun of a day already asked: nothing sent again.
            continue
        attempt, sent = _ask_feed(
            db, feed, score_date, run, fetch, spacer, failed_hosts
        )
        requests += sent
        lines[feed.name] = _record(db, run, attempt)
    if not lines:
        status = "not_requested"
    elif all(line["status"] == "success" for line in lines.values()):
        status = "success"
    elif any(line["status"] == "success" for line in lines.values()):
        status = "partial"
    else:
        status = "failed"
    return {
        "status": status,
        "date": score_date.isoformat(),
        "requests": requests,
        "duration_seconds": round(monotonic() - started, 1),
        "written": sum(int(line.get("written", 0)) for line in lines.values()),
        "feeds": lines,
    }


def collect_step(
    db: Session,
    run: IngestionRun,
    fetch: Callable[[str], Any] | None,
    score_date: date,
    *,
    enabled: bool,
) -> dict[str, Any]:
    """collect's call: the summary, also kept in the collect run's metadata.

    Non-core and after the collect is committed: a failure is recorded there and
    never changes the collect's status.  No fetch (an adapter on fixture feeds) or a
    collect that is not of a session asks nothing.
    """

    if not enabled or fetch is None:
        return {}
    try:
        result = collect_quarterly_statements(db, score_date, fetch=fetch)
    except Exception as exc:
        db.rollback()
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    try:
        stored = db.get(IngestionRun, run.id)
        if stored is not None:
            stored.metadata_json = {
                **(stored.metadata_json or {}),
                "quarterly_statements": result,
            }
            db.commit()
    except Exception as exc:
        db.rollback()
        result = {**result, "metadata_error": f"{type(exc).__name__}: {exc}"}
    return result
