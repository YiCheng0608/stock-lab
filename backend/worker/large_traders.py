"""TAIFEX 大額交易人 positions of the research database (Issue #1336).

``taifex-daily large-traders`` reads the ``dlLargeTraderFutDown``/
``dlLargeTraderOptDown`` answers ``taifex-daily backfill`` stored (#1333: one
calendar quarter a unit, request key ``taifex_daily:large-trader-futures:
2004Q3``) into ``large_trader_positions``.  0 requests: a quarter with no
``success`` unit is listed (``missing``) and nothing of it is written; run
``taifex-daily backfill --feed large-trader-…`` first.

Only two rows of a product and day are kept (#1315 decision 7452077903 point
4): the all-months row ``999999`` (``expiry_kind`` ``all``) and the weekly row
(``week``): ``666666`` (every weekly contract) from 2022-11-09, one week
``YYYYMMWn`` before.  The near-month rows (``YYYYMM``) and the ``-`` row of a
day with no weekly contract stay in the raw, counted (the ``-`` rows' days
listed).  Two weekly rows of a day (two weeks trading) are both kept: the key
has ``expiry``.  Both trader types (0
every large trader, 1 the specific institutions among them) are kept.  The
numbers are as published: ``-`` is NULL, never 0.

The CSV is read as ``taifex_daily`` reads it: the exact header of the feed, the
note rows at the end accepted; a row of another length, a date outside the
asked quarter, an unknown 到期月份, 交易人類別 or 買賣權, a count that does not
read or a row twice fails the quarter and nothing of it is written.

A stock product (two letters, not ``TX``/``TE``/``TF``) gets the instrument of
its letters' ``taifex_contracts`` symbol on the row's date (``Matcher``, the
rows after the last bar plus 7 days left NULL as ``after_last_bar``); an index
product's ``instrument_id`` is NULL.  Each quarter is one commit and a rerun
writes nothing new (``unchanged``).  Only on the research database
(``research_refusal``), holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import delete, insert, inspect, select, update
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun, LargeTraderPosition, RawPayload, TaifexContract
from worker import t05st02_raw
from worker.fund_holdings import SLACK_DAYS, Matcher
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei
from worker.sources import OfficialDataError
from worker.taifex_daily import (
    _MONTH,
    _WEEK,
    CALL,
    INDEX_LARGE_TRADER_CODES,
    LARGE_TRADER_FIRST_DATE,
    LARGE_TRADER_FUTURES_FIELDS,
    LARGE_TRADER_OPTIONS_FIELDS,
    MAX_LISTED,
    PUT,
    ROW_SOURCE,
    LayoutError,
    Refused,
    Unit,
    _cells,
    _count,
    _day,
    _last_bar,
    _rows,
    _texts,
    parse_month,
    plan_units,
    read_answer,
)

FEEDS = ("large-trader-futures", "large-trader-options")
KINDS = {"large-trader-futures": "futures", "large-trader-options": "options"}
FIELDS = {
    "large-trader-futures": LARGE_TRADER_FUTURES_FIELDS,
    "large-trader-options": LARGE_TRADER_OPTIONS_FIELDS,
}
ALL_MONTHS, ALL_WEEKS = "999999", "666666"
SIDES = {CALL: "call", PUT: "put"}
TRADER_TYPES = {"0": 0, "1": 1}
NUMBERS = (
    ("前五大交易人買方", "top5_buy"),
    ("前五大交易人賣方", "top5_sell"),
    ("前十大交易人買方", "top10_buy"),
    ("前十大交易人賣方", "top10_sell"),
    ("全市場未沖銷部位數", "market_open_interest"),
)
# The values a row keeps besides its key; a rerun compares them.
VALUES = (
    "name",
    "instrument_id",
    "expiry_kind",
    *(column for _cell, column in NUMBERS),
    "data_as_of",
    "raw_payload_id",
    "collected_at",
)
DELETE_BATCH = 10_000
HINT = "run taifex-daily backfill --feed {feed} first (it asks TAIFEX; this does not)"

# (trade_date, product, call_put, expiry, trader_type)
Key = tuple[date, str, str, str, int]


def is_stock_product(code: str) -> bool:
    """A stock's (or ETF's) two letters, as the 大額交易人 files list them."""

    return len(code) == 2 and code.isalpha() and code not in INDEX_LARGE_TRADER_CODES


@dataclass
class Parsed:
    rows: dict[Key, dict[str, Any]] = field(default_factory=dict)
    members: list[dict[str, Any]] = field(default_factory=list)
    counts: Counter = field(default_factory=Counter)
    # ``YYYY-MM-DD product`` of the ``-`` rows (a day with no weekly contract).
    no_weekly: list[str] = field(default_factory=list)


def _expiry_kind(cell: str) -> str | None:
    """``all``, ``week``, None for a near-month row; LayoutError otherwise."""

    if cell == ALL_MONTHS:
        return "all"
    month = cell[4:6].isdigit() and 1 <= int(cell[4:6]) <= 12
    if cell == ALL_WEEKS or (_WEEK.fullmatch(cell) and month):
        return "week"
    if _MONTH.fullmatch(cell) and month:
        return None
    raise LayoutError(f"unknown 到期月份(週別) {cell!r}")


def parse(data: bytes, unit: Unit) -> Parsed:
    """The kept rows of one stored 大額交易人 answer (see the module doc)."""

    fields = FIELDS[unit.feed]
    options = unit.feed == "large-trader-options"
    parsed = Parsed()
    for name, text in _texts(data, unit):
        rows = 0
        notes: list[str] = []
        for header, row in _rows(text, frozenset(), (), exact=fields, notes=notes):
            cells = _cells(header, row, spread_short=False)
            rows += 1
            day = _day(cells["日期"], unit)
            code = cells["商品(契約)"].strip()
            title = cells["商品名稱(契約名稱)"].strip()
            if not code or not title:
                raise LayoutError(f"a row without its product: {row[:4]}")
            expiry = cells["到期月份(週別)"].strip()
            trader = cells["交易人類別"].strip()
            numbers = [cells[cell].strip() for cell, _column in NUMBERS]
            side = ""
            if options:
                published = cells["買賣權"].strip()
                side = SIDES.get(published, "")
                # A ``-`` row may have its 買賣權 ``-`` too (no side to name).
                if not side and not (expiry == "-" and published == "-"):
                    raise LayoutError(f"unknown 買賣權 {cells['買賣權']!r}")
            if expiry == "-":
                # A day with no weekly contract: the whole row is ``-``.
                if trader != "-" or any(value != "-" for value in numbers):
                    raise LayoutError(f"a 到期月份 - row with numbers: {row[:6]}")
                parsed.counts["no_weekly_rows"] += 1
                label = f"{day.isoformat()} {code}{' ' + side if side else ''}"
                if label not in parsed.no_weekly:
                    parsed.no_weekly.append(label)
                continue
            kind = _expiry_kind(expiry)
            if trader not in TRADER_TYPES:
                raise LayoutError(f"unknown 交易人類別 {trader!r}")
            values = {
                column: _count(cells[cell]) for cell, column in NUMBERS
            }  # reads every row, kept or not
            if kind is None:
                parsed.counts["near_month_rows"] += 1
                continue
            key = (day, code, side, expiry, TRADER_TYPES[trader])
            if key in parsed.rows:
                raise LayoutError(f"{day} {code} {side} {expiry} {trader} twice")
            parsed.rows[key] = {"name": title, "expiry_kind": kind, **values}
        parsed.members.append(
            {"name": name, "columns": len(fields), "rows": rows, "notes": len(notes)}
        )
        parsed.counts["rows"] += rows
    if not parsed.counts["rows"]:
        raise LayoutError("no rows")
    return parsed


# --- instruments ------------------------------------------------------------------


class Instruments:
    """A stock product's instrument on a day, through ``taifex_contracts``."""

    def __init__(self, db: Session, matcher: Matcher, last_bar: date | None) -> None:
        self.matcher = matcher
        self.last_bar = last_bar
        # Two letters -> the symbols of their stock contracts (one, or none).
        self.symbols: dict[str, set[str | None]] = {}
        for code, symbol in db.execute(
            select(TaifexContract.underlying_code, TaifexContract.symbol).where(
                TaifexContract.category == "stock"
            )
        ):
            self.symbols.setdefault(code, set()).add(symbol)
        self.cache: dict[tuple[str, date], tuple[int | None, str]] = {}

    def match(self, code: str, day: date) -> tuple[int | None, str]:
        """(instrument id, how); ``index``, ``no_contract`` (no code with the
        letters in ``taifex_contracts``), ``unmatched_contract`` (its symbol is
        NULL), ``after_last_bar`` or the matcher's ``matched``/``code_reuse``/
        ``ambiguous``/``unmatched``."""

        if not is_stock_product(code):
            return None, "index"
        symbols = self.symbols.get(code)
        if not symbols:
            return None, "no_contract"
        if len(symbols) != 1 or None in symbols:
            return None, "unmatched_contract"
        if self.last_bar is None or day > self.last_bar + timedelta(days=SLACK_DAYS):
            return None, "after_last_bar"
        symbol = next(iter(symbols))
        key = (symbol, day)
        if key not in self.cache:
            self.cache[key] = self.matcher.match(symbol, day)
        return self.cache[key]


# --- the database -----------------------------------------------------------------


def write_unit(
    db: Session,
    unit: Unit,
    raw: RawPayload,
    parsed: Parsed,
    instruments: Instruments,
    how: Counter,
    products: dict[str, dict[str, Any]],
) -> dict[str, int]:
    """Make the kind's rows of the unit's dates the parsed ones; the counts."""

    model = LargeTraderPosition
    kind = KINDS[unit.feed]
    columns = [getattr(model, name) for name in VALUES]
    kept: dict[Key, tuple[int, tuple[Any, ...]]] = {}
    for row in db.execute(
        select(
            model.id,
            model.trade_date,
            model.product,
            model.call_put,
            model.expiry,
            model.trader_type,
            *columns,
        ).where(
            model.kind == kind,
            model.source == ROW_SOURCE,
            model.trade_date >= unit.start,
            model.trade_date <= unit.natural_end,
        )
    ):
        day = t05st02_raw.as_day(row[1])
        kept[(day, row[2], row[3], row[4], row[5])] = (row[0], tuple(row[6:]))
    counts: Counter[str] = Counter()
    inserts, updates = [], []
    for key, parsed_values in parsed.rows.items():
        day, code = key[0], key[1]
        instrument_id, matched = instruments.match(code, day)
        how[f"{kind}:{matched}"] += 1
        # A stock product that does not match (the rows after the last bar
        # match once the bars reach them: counted, not listed).
        if (
            is_stock_product(code)
            and instrument_id is None
            and matched != "after_last_bar"
        ):
            seen = products.setdefault(
                f"{kind}:{code}",
                {
                    "kind": kind,
                    "product": code,
                    "first": day,
                    "last": day,
                    "rows": 0,
                    "how": Counter(),
                    "names": set(),
                },
            )
            seen["first"], seen["last"] = (
                min(seen["first"], day),
                max(seen["last"], day),
            )
            seen["rows"] += 1
            seen["how"][matched] += 1
            seen["names"].add(parsed_values["name"])
        values = {
            **parsed_values,
            "instrument_id": instrument_id,
            "data_as_of": day,
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
        stored = kept.pop(key, None)
        if stored is None:
            inserts.append(
                {
                    "trade_date": day,
                    "kind": kind,
                    "product": code,
                    "call_put": key[2],
                    "expiry": key[3],
                    "trader_type": key[4],
                    "source": ROW_SOURCE,
                    **values,
                }
            )
        elif stored[1] != tuple(values[name] for name in VALUES):
            updates.append({"id": stored[0], **values})
        else:
            counts["unchanged"] += 1
    if inserts:
        db.execute(insert(model), inserts)
    if updates:
        db.execute(update(model), updates)
    removed = [row_id for row_id, _values in kept.values()]
    # In batches: one IN list stays under SQLite's 32,766 parameters.
    for at in range(0, len(removed), DELETE_BATCH):
        batch = removed[at : at + DELETE_BATCH]
        db.execute(delete(model).where(model.id.in_(batch)))
    return {
        "rows": len(parsed.rows),
        "inserted": len(inserts),
        "updated": len(updates),
        "removed": len(removed),
        "unchanged": counts["unchanged"],
    }


def stored_unit(db: Session, unit: Unit) -> tuple[Unit, RawPayload] | None:
    """The asked span and raw of the unit's ``success`` #1333 manifest, or None."""

    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == unit.key))
    if run is None or run.status != "success":
        return None
    meta = run.metadata_json or {}
    try:
        start = date.fromisoformat(meta["start"])
        end = date.fromisoformat(meta["end"])
        raw_id = (meta.get("raw_payload_ids") or [None])[0]
    except (KeyError, TypeError, ValueError) as exc:
        raise OfficialDataError(f"the manifest of {unit.key} has no span") from exc
    raw = db.get(RawPayload, raw_id) if raw_id is not None else None
    if raw is None:
        raise OfficialDataError(f"the manifest of {unit.key} has no raw payload")
    return Unit(unit.feed, unit.label, start, end, unit.natural_end), raw


# --- the run ----------------------------------------------------------------------


def _empty_counts() -> dict[str, Any]:
    return {
        "units": 0,
        "read": 0,
        "missing": [],
        "failed": 0,
        "failed_units": [],
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "near_month_rows": 0,
        "no_weekly_rows": 0,
        "no_weekly_days": [],
    }


def backfill(
    db: Session,
    first_month: date | None = None,
    last_month: date | None = None,
    *,
    feeds: list[str] | None = None,
    reuse: Iterable[t05st02_raw.Reuse] | None = None,
    now: Callable[[], datetime] = utcnow,
) -> dict[str, Any]:
    names = list(dict.fromkeys(feeds or FEEDS))
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise Refused(f"unknown feeds {unknown}; known: {list(FEEDS)}")
    for model in (LargeTraderPosition, TaifexContract):
        if not inspect(db.get_bind()).has_table(model.__tablename__):
            raise Refused(f"{model.__tablename__} is missing: run init-db first")
    yesterday = _taipei(now()).date() - timedelta(days=1)
    first = first_month or LARGE_TRADER_FIRST_DATE.replace(day=1)
    last = last_month or yesterday.replace(day=1)
    if last < first:
        raise Refused("--to is before --from")
    started = time.monotonic()
    matcher = Matcher(db, t05st02_raw.load_reuse() if reuse is None else reuse)
    instruments = Instruments(db, matcher, _last_bar(db))
    result = {name: _empty_counts() for name in names}
    how: Counter[str] = Counter()
    products: dict[str, dict[str, Any]] = {}
    plan = [
        unit
        for name in FEEDS
        if name in names
        for unit in plan_units(db, name, first, last, yesterday)
    ]
    for done, unit in enumerate(plan, start=1):
        if done % 10 == 0:
            print(
                f'{{"done": {done}, "of": {len(plan)}, '
                f'"seconds": {round(time.monotonic() - started, 1)}}}',
                file=sys.stderr,
                flush=True,
            )
        counts = result[unit.feed]
        counts["units"] += 1
        try:
            stored = stored_unit(db, unit)
            if stored is None:
                counts["missing"].append(unit.label)
                continue
            asked, raw = stored
            parsed = parse(read_answer(raw), asked)
            written = write_unit(db, asked, raw, parsed, instruments, how, products)
        except OfficialDataError as exc:
            db.rollback()
            counts["failed"] += 1
            if len(counts["failed_units"]) < MAX_LISTED:
                counts["failed_units"].append({"unit": unit.label, "error": str(exc)})
            continue
        db.commit()
        counts["read"] += 1
        for key in ("rows", "inserted", "updated", "removed", "unchanged"):
            counts[key] += written[key]
        for key in ("near_month_rows", "no_weekly_rows"):
            counts[key] += parsed.counts[key]
        counts["no_weekly_days"].extend(parsed.no_weekly)
    missing = any(counts["missing"] for counts in result.values())
    failed = any(counts["failed"] for counts in result.values())
    for name, counts in result.items():
        counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
        # Every ``-`` row's day and product is counted; the list keeps the first
        # MAX_LISTED and says when it was cut.
        counts["no_weekly_day_count"] = len(counts["no_weekly_days"])
        counts["no_weekly_days_truncated"] = counts["no_weekly_day_count"] > MAX_LISTED
        counts["no_weekly_days"] = counts["no_weekly_days"][:MAX_LISTED]
        if counts["missing"]:
            counts["hint"] = HINT.format(feed=name)
    unmatched = [
        {
            **item,
            "first": item["first"].isoformat(),
            "last": item["last"].isoformat(),
            "how": dict(sorted(item["how"].items())),
            "names": sorted(item["names"]),
        }
        for _key, item in sorted(products.items())
    ]
    return {
        "status": "partial" if missing or failed else "success",
        "from": first.strftime("%Y-%m"),
        "to": last.strftime("%Y-%m"),
        "requests": 0,
        "changed": sum(counts["changed"] for counts in result.values()),
        "feeds": result,
        "instruments": dict(sorted(how.items())),
        "unmatched_products": unmatched,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_backfill(
    first: str | None = None,
    last: str | None = None,
    *,
    feeds: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli taifex-daily large-traders``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first_month = parse_month(first) if first else None
        last_month = parse_month(last) if last else None
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return backfill(db, first_month, last_month, feeds=feeds)
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}


__all__: Iterable[str] = ("backfill", "parse", "run_backfill")
