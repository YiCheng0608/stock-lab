"""The research DB's material information of delisted and transferred companies (#1277).

``worker.cli events reread`` rereads the stored MOPS ``t05st02`` lists (the
date-scoped list ``worker.mops_events`` asks, one per query date) and writes to
``events`` the announcements the collect and ``events backfill`` left out
(#1274 report 7431611315, decision 7431656546):

- ``pub`` rows: ``marketKind`` is the market of the day of the query, so a
  delisted company's old announcements are ``pub``, which
  ``mops_events.parse_event_list`` drops (``pub``).
- ``sii``／``otc`` rows of a transferred company before the transfer: the list
  marks them with today's market, so they went to the new board's instrument
  (whose bars start later); here they go to the old board's instrument
  (``other_board``).  The rows on the new board's instrument stay as they are.
- ``sii``／``otc`` rows the collect did not write: it wrote only the
  instruments listed that day, not the delisted ones (``same_board``).

Sends no request; the raw walk and the instrument matching are
``worker.t05st02_raw`` (shared with ``decisions backfill``, #1273).  A capture
whose file is not in this volume (2026-08-03 onwards) is read from
``--fallback-raw-dir``.

- **Instrument**: the code and the 發言日期 within an instrument's bars, any
  exchange, no slack (``SLACK_DAYS``): a date outside every instrument's bars
  is ``unmatched``.  The ``code_reuse`` ranges of
  ``tools/research/bar_exclusions.json`` are not written.  ``rotc`` (emerging,
  no instrument in the research DB; ``rotc_matched`` counts those whose code
  and date do give one) and unmatched rows are only counted.
- **Counts**: one an announcement (list key: code, 發言日期, 發言時間,
  serialNumber).  An evening announcement is in its day's list and the next
  day's; when the day before was read in the same execution, the next day's
  copy is only ``repeated``.  A resumed run counts the first day's evening
  rows again (the day before was ``done_before``).
- **Writes**: ``pipeline._write_event``, as the collect writes the dated list
  (one announcement is its 發言時間 and 主旨).  A row whose announcement the
  instrument already holds is left as it is (``present``), so a rerun writes
  nothing.  The events carry ``details.reread`` (``RULE_VERSION``) and the
  capture's ``raw_payload_id``.  ``news_items`` is not projected (the research
  tools do not read it) and the coverage of the dates does not change.
- **Manifest**: one ``ingestion_runs`` row a query date (``RUN_TYPE``, request
  key ``events_reread:<YYYY-MM-DD>``), one commit each, so a stopped run
  resumes.  A date already ``success`` is skipped unless ``reapply``.
- **Nothing guessed**: a date whose capture cannot be trusted fails as a whole
  (``worker.t05st02_raw.read_day``); nothing of it is written.

Only on the research database (``quarterly_xbrl.research_refusal``), holding
maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import Event, Instrument
from worker.mops_events import EVENT_SOURCE, MARKET_EXCHANGES, MOPS_EVENT_LIST_ENDPOINT
from worker.pipeline import _base_event_title, _stored_announcement_time, _write_event
from worker.quarterly_xbrl import research_refusal
from worker.sources import EventRecord, OfficialDataError, _disambiguate_event_titles
from worker.t05st02_raw import (
    MAX_LISTED,
    ListKey,
    ListRow,
    Matcher,
    Reuse,
    gaps,
    load_reuse,
    progress,
    read_day,
    stored_captures,
    unit_run,
)

RUN_TYPE = "events_reread_day"
REQUEST_KEY = "events_reread:{day}"
RULE_VERSION = "events_reread_v1"
EVENT_TYPE = "material_information"
# Rows of these markets go to an instrument; others (``rotc``) are counted.
MARKETS = ("sii", "otc", "pub")
REASONS = ("pub", "other_board", "same_board")
# How a list row ended, counted per date and in the result.
OUTCOMES = (
    "inserted",
    "refreshed",
    "present",
    "rotc",
    "rotc_matched",
    "other_market",
    "unmatched",
    "ambiguous",
    "code_reuse",
)


def _reason(row: ListRow, exchange: str) -> str:
    if row.market_kind == "pub":
        return "pub"
    if MARKET_EXCHANGES.get(row.market_kind) != exchange:
        return "other_board"
    return "same_board"


def _record(row: ListRow, query_date: date, exchange: str) -> EventRecord:
    """The event of one list row, as ``mops_events.parse_event_list`` gives it."""

    return EventRecord(
        symbol=row.symbol,
        event_date=row.announced_date,
        event_type=EVENT_TYPE,
        title=row.title,
        description=None,
        details={
            "發言日期": row.announced_text,
            "發言時間": row.announced_time,
            "公司代號": row.symbol,
            "公司名稱": row.company,
            "主旨": row.title,
            "marketKind": row.market_kind,
            "serialNumber": row.serial_number,
            "enterDate": row.enter_date,
            "query_date": query_date.isoformat(),
            "reread": RULE_VERSION,
        },
        endpoint=MOPS_EVENT_LIST_ENDPOINT,
        exchange=exchange,
        source=EVENT_SOURCE,
    )


def _identity(
    instrument_id: int, item: Event | EventRecord
) -> tuple[int, date, str, str]:
    """An announcement on an instrument: its date, 發言時間 and base 主旨."""

    if isinstance(item, Event):
        announced = _stored_announcement_time(item)
    else:
        announced = str(item.details.get("發言時間") or "")
    return (instrument_id, item.event_date, announced, _base_event_title(item.title))


class Universe:
    """The instruments the matcher can give, by id and by (exchange, symbol)."""

    def __init__(self, db: Session, matcher: Matcher) -> None:
        self.matcher = matcher
        self.exchange = {
            span.instrument_id: span.exchange
            for spans in matcher.spans.values()
            for span in spans
        }
        self.by_symbol = {
            symbol: [span.instrument_id for span in spans]
            for symbol, spans in matcher.spans.items()
        }
        self.by_id: dict[int, Instrument] = {}
        ids = sorted(self.exchange)
        for start in range(0, len(ids), 500):
            for item in db.scalars(
                select(Instrument).where(Instrument.id.in_(ids[start : start + 500]))
            ):
                self.by_id[item.id] = item
        self.by_key = {
            (item.exchange, item.symbol): item for item in self.by_id.values()
        }


def _write_day(
    db: Session,
    day: date,
    rows: dict[ListKey, tuple[ListRow, int]],
    universe: Universe,
    counted: set[ListKey] | frozenset[ListKey] = frozenset(),
) -> dict[str, Any]:
    """Write the date's rows; COUNTED holds the keys the day before's list had
    (an evening announcement is in both lists): those are only ``repeated``."""

    outcomes: Counter[str] = Counter()
    # (exchange, symbol, date, 發言時間, base 主旨) -> (instrument id, reason, raw id)
    wanted: list[EventRecord] = []
    about: dict[tuple[str, str, date, str, str], tuple[int, str, int]] = {}
    for key, (row, raw_id) in rows.items():
        if key in counted:
            outcomes["repeated"] += 1
            continue
        if row.market_kind not in MARKETS:
            if row.market_kind == "rotc":
                outcomes["rotc"] += 1
                # Listed once, emerging today: not written (#1277 review).
                if universe.matcher.match(row.symbol, row.announced_date)[0]:
                    outcomes["rotc_matched"] += 1
            else:
                outcomes["other_market"] += 1
            continue
        instrument_id, how = universe.matcher.match(row.symbol, row.announced_date)
        if instrument_id is None:
            outcomes[how] += 1
            continue
        exchange = universe.exchange[instrument_id]
        record = _record(row, day, exchange)
        wanted.append(record)
        about.setdefault(
            (
                exchange,
                row.symbol,
                row.announced_date,
                row.announced_time,
                _base_event_title(row.title),
            ),
            (instrument_id, _reason(row, exchange), raw_id),
        )
    # Same-subject announcements of a day, as the collect names them.
    records = _disambiguate_event_titles(wanted)
    outcomes["duplicate_rows"] = len(wanted) - len(records)

    # What the instruments of these codes hold on these dates.
    ids = sorted(
        {iid for record in records for iid in universe.by_symbol[record.symbol]}
    )
    dates = sorted({record.event_date for record in records})
    held: set[tuple[int, date, str, str]] = set()
    held_ids: set[int] = set()
    for start in range(0, len(ids), 500):
        for event in db.scalars(
            select(Event).where(
                Event.instrument_id.in_(ids[start : start + 500]),
                Event.event_date.in_(dates),
                Event.event_type == EVENT_TYPE,
            )
        ):
            held.add(_identity(event.instrument_id, event))
            held_ids.add(event.id)

    by_reason: Counter[str] = Counter()
    by_reason_status: Counter[str] = Counter()
    written: list[dict[str, Any]] = []
    twins = 0
    for record in records:
        announced = str(record.details.get("發言時間") or "")
        instrument_id, reason, raw_id = about[
            (
                record.exchange,
                record.symbol,
                record.event_date,
                announced,
                _base_event_title(record.title),
            )
        ]
        identity = _identity(instrument_id, record)
        if identity in held:
            outcomes["present"] += 1
            continue
        row = _write_event(db, record, universe.by_key, raw_id)
        if row is None:  # pragma: no cover - the instrument is in universe.by_key
            raise ValueError(f"{record.exchange} {record.symbol}: no instrument")
        held.add(identity)
        if row.id in held_ids:
            # A stored row of the subject without a 發言時間: _write_event kept
            # it (a snapshot row with its text) or refreshed it.
            outcomes["refreshed"] += 1
            continue
        held_ids.add(row.id)
        outcomes["inserted"] += 1
        status = universe.by_id[instrument_id].status
        by_reason[reason] += 1
        by_reason_status[f"{reason}/{status}"] += 1
        # The same announcement on the code's other instrument (a transfer).
        if any(
            (other, *identity[1:]) in held
            for other in universe.by_symbol[record.symbol]
            if other != instrument_id
        ):
            twins += 1
        written.append(
            {"instrument_id": instrument_id, "reason": reason, "year": identity[1].year}
        )
    return {
        "list_rows": len(rows),
        **{name: outcomes[name] for name in OUTCOMES},
        "repeated": outcomes["repeated"],
        "duplicate_rows": outcomes["duplicate_rows"],
        "by_reason": {name: by_reason[name] for name in REASONS},
        "by_reason_status": dict(sorted(by_reason_status.items())),
        "inserted_with_twin": twins,
        "_written": written,
    }


def reread(
    db: Session,
    start: date,
    end: date,
    *,
    reapply: bool = False,
    fallback_raw_dir: str | None = None,
    reuse: Iterable[Reuse] | None = None,
) -> dict[str, Any]:
    if end < start:
        raise ValueError("--end-date is before --start-date")
    fallback = Path(fallback_raw_dir) if fallback_raw_dir else None
    if fallback is not None and not fallback.is_dir():
        raise ValueError(f"{fallback} is not a directory")
    started = time.monotonic()
    matcher = Matcher(db, load_reuse() if reuse is None else reuse, slack_days=0)
    universe = Universe(db, matcher)
    by_day = stored_captures(db, start, end)
    totals: Counter[str] = Counter()
    by_reason: Counter[str] = Counter()
    by_reason_status: Counter[str] = Counter()
    by_year: dict[str, Counter[str]] = defaultdict(Counter)
    instruments_by_year: dict[str, dict[str, set[int]]] = defaultdict(
        lambda: defaultdict(set)
    )
    instruments: dict[str, set[int]] = defaultdict(set)
    read: Counter[str] = Counter()
    failed: list[dict[str, str]] = []
    missing_listed: list[dict[str, Any]] = []
    month = None
    # The list keys of the day before, when that day was read in this execution
    # (an evening announcement is in its day's list and the next day's).
    previous: tuple[date, frozenset[ListKey]] | None = None
    for day in sorted(by_day):
        if month is not None and day.strftime("%Y-%m") != month:
            progress(month, _brief(totals), started)
        month = day.strftime("%Y-%m")
        totals["days"] += 1
        run = unit_run(db, day, RUN_TYPE, REQUEST_KEY)
        if run.status == "success" and not reapply:
            totals["done_before"] += 1
            previous = None
            db.commit()
            continue
        captures = by_day[day]
        absent: list[int] = []
        try:
            rows = read_day(captures, day, fallback, read, absent)
        except OfficialDataError as exc:
            db.rollback()
            run = unit_run(db, day, RUN_TYPE, REQUEST_KEY)
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            run.metadata_json = {
                "raw_payload_ids": [raw.id for raw in captures],
                "error": str(exc),
            }
            db.commit()
            totals["failed"] += 1
            previous = None
            if len(failed) < MAX_LISTED:
                failed.append({"query_date": day.isoformat(), "error": str(exc)})
            continue
        counted = (
            previous[1]
            if previous is not None and previous[0] == day - timedelta(days=1)
            else frozenset()
        )
        result = _write_day(db, day, rows, universe, counted)
        previous = (day, frozenset(rows))
        written = result.pop("_written")
        run.status = "success"
        run.error = None
        run.records = result["inserted"]
        run.finished_at = utcnow()
        if absent:
            totals["missing_captures"] += len(absent)
            if len(missing_listed) < MAX_LISTED:
                missing_listed.append(
                    {"query_date": day.isoformat(), "raw_payload_ids": absent}
                )
        run.metadata_json = {
            "raw_payload_ids": [raw.id for raw in captures],
            "missing_raw_payload_ids": absent,
            "rule_version": RULE_VERSION,
            **result,
        }
        db.commit()
        totals["success"] += 1
        if not rows:
            totals["empty_days"] += 1
        for name in (
            "list_rows",
            *OUTCOMES,
            "repeated",
            "duplicate_rows",
            "inserted_with_twin",
        ):
            totals[name] += result[name]
        by_reason.update(result["by_reason"])
        by_reason_status.update(result["by_reason_status"])
        for item in written:
            year = str(item["year"])
            by_year[year][item["reason"]] += 1
            instruments_by_year[year][item["reason"]].add(item["instrument_id"])
            instruments[item["reason"]].add(item["instrument_id"])
    if month is not None:
        progress(month, _brief(totals), started)
    return {
        "status": "partial" if totals["failed"] else "success",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "requests": 0,
        "reapply": reapply,
        "rule_version": RULE_VERSION,
        "days": totals["days"],
        "done_before": totals["done_before"],
        "success": totals["success"],
        "failed": totals["failed"],
        "failed_days": failed,
        "empty_days": totals["empty_days"],
        "days_without_capture": (end - start).days + 1 - len(by_day),
        "longest_gaps": gaps(sorted(by_day), start, end),
        "list_rows": totals["list_rows"],
        **{name: totals[name] for name in OUTCOMES},
        "repeated": totals["repeated"],
        "duplicate_rows": totals["duplicate_rows"],
        "inserted_with_twin": totals["inserted_with_twin"],
        "by_reason": {name: by_reason[name] for name in REASONS},
        "instruments_by_reason": {name: len(instruments[name]) for name in REASONS},
        "by_reason_status": dict(sorted(by_reason_status.items())),
        # By the year of 發言日期: rows and instruments of each reason.
        "by_year": {
            year: {
                name: {
                    "rows": counts[name],
                    "instruments": len(instruments_by_year[year][name]),
                }
                for name in REASONS
            }
            for year, counts in sorted(by_year.items())
        },
        "captures_read": {"volume": read["volume"], "fallback": read["fallback"]},
        "missing_captures": totals["missing_captures"],
        "missing_capture_days": missing_listed,
        "fallback_raw_dir": None if fallback is None else str(fallback),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _brief(totals: Counter[str]) -> dict[str, int]:
    return {name: totals[name] for name in ("days", "inserted", "present", "failed")}


def run_events_reread(
    start: str,
    end: str,
    *,
    reapply: bool = False,
    fallback_raw_dir: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli events reread``: refused (exit 2) off the research DB."""

    from app.db import SessionLocal

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    with SessionLocal() as db:
        try:
            return reread(
                db, first, last, reapply=reapply, fallback_raw_dir=fallback_raw_dir
            )
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}
