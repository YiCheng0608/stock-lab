"""Bounded action read values; classification does not establish provenance."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import math
import re
from typing import Any, Iterable

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session


def read_market_date(value: Any) -> date | None:
    if type(value) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.isoformat() == value else None


def read_market_source(value: Any) -> str | None:
    if type(value) is not str or not value or len(value) > 120:
        return None
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError:
        return None
    if re.fullmatch(r"[\s\ufeff]+", value) or any(
        ord(char) < 32 or ord(char) == 127 for char in value
    ):
        return None
    return value


def read_positive_price(value: Any) -> float | None:
    # SQLite affinity is already applied. Do not rescue stored TEXT/BLOB by
    # coercion; these are read classifications, not a new price admission gate.
    if type(value) not in {int, float}:
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) and number > 0 else None


@dataclass(frozen=True)
class DecisionMarketRead:
    id: int
    instrument_id: int
    trading_date: date | None
    close: float | None
    adj_close: float | None
    source: str | None
    is_suspended: bool | None
    raw_payload_id: int | None

    @property
    def invalid_fields(self) -> list[str]:
        return [
            field
            for field in ("trading_date", "close", "source", "is_suspended")
            if getattr(self, field) is None
        ]

    @property
    def core_valid(self) -> bool:
        return not self.invalid_fields


def _project(row: Any) -> DecisionMarketRead:
    suspension = row["is_suspended"]
    raw_id = row["raw_payload_id"]
    return DecisionMarketRead(
        id=row["id"],
        instrument_id=row["instrument_id"],
        trading_date=read_market_date(row["trading_date"]),
        close=read_positive_price(row["close"]),
        adj_close=read_positive_price(row["adj_close"]),
        source=read_market_source(row["source"]),
        is_suspended=bool(suspension)
        if type(suspension) is int and suspension in {0, 1}
        else None,
        raw_payload_id=raw_id if type(raw_id) is int and raw_id > 0 else None,
    )


# The rows load_decision_market_reads keeps, chosen in SQL instead of iterating
# every bar of the instruments in Python (a 25-row action page read about 12,600
# rows to keep 3,000, #462). ``WELL_FORMED`` is read_market_date's test in SQL:
# text, NNNN-NN-NN, a real date and year 0001 or later (Python has no year 0).
# A real date is one SQLite's date() returns unchanged with a modifier: plain
# date('2026-02-30') returns it as given, date(x, '+0 days') rolls it over to
# 03-02, and month 13 or day 32 gives NULL. Only well-formed rows after the
# cutoff are dropped, the rows the loop below skips; the first LIMIT rows per
# instrument in the loop's order are kept, plus every malformed row, since the
# first of them is ``unlocated`` even outside that window. The loop then sees
# the rows it kept before, in the same order.
#
# #1724: both sets of ids are found on the (instrument_id, trading_date) index
# alone (``uq_market_bar_day``, whose rowid is the id), per asked instrument for
# the first LIMIT rows, and only the kept rows are read from the table. Before,
# a window ranked every bar of the instruments (30 x ~560 rows of the table for
# a directory page). ``instruments`` only lists the asked ids: a bar always
# names an instrument (foreign key), so an id without one has no bars either.
WELL_FORMED = (
    "(typeof(m.trading_date) = 'text'"
    " AND m.trading_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'"
    " AND m.trading_date >= '0001-01-01'"
    " AND date(m.trading_date, '+0 days') IS m.trading_date)"
)
BOUNDED_BARS = text(
    # Every statement of the read paths starts with SELECT
    # (test_twse_action_classification checks it).
    "SELECT id, instrument_id, trading_date, close, adj_close, source, is_suspended,"
    " raw_payload_id FROM market_bars WHERE id IN ("
    " SELECT k.id FROM instruments AS i JOIN market_bars AS k ON k.id IN ("
    " SELECT m.id FROM market_bars AS m WHERE m.instrument_id = i.id"
    " AND (:as_of IS NULL OR NOT " + WELL_FORMED + " OR m.trading_date <= :as_of)"
    " ORDER BY m.trading_date DESC, m.id DESC LIMIT :limit"
    " ) WHERE i.id IN :ids"
    " UNION"
    " SELECT m.id FROM market_bars AS m WHERE m.instrument_id IN :ids"
    " AND NOT " + WELL_FORMED +
    " ) ORDER BY instrument_id, trading_date DESC, id DESC"
).bindparams(bindparam("ids", expanding=True))


def load_decision_market_reads(
    db: Session,
    instrument_ids: Iterable[int],
    as_of: date | None,
    *,
    limit: int = 120,
) -> tuple[dict[int, list[DecisionMarketRead]], dict[int, DecisionMarketRead]]:
    ids = set(instrument_ids)
    if not ids:
        return {}, {}
    candidates: dict[int, list[Any]] = {item_id: [] for item_id in ids}
    unlocated: dict[int, DecisionMarketRead] = {}
    params = {
        "ids": sorted(ids),
        "as_of": as_of.isoformat() if as_of is not None else None,
        "limit": limit,
    }
    for row in db.execute(BOUNDED_BARS, params).mappings():
        trading_date = read_market_date(row["trading_date"])
        if trading_date is None:
            # A malformed date has no known position relative to the cutoff.
            # Retain its identity and block latest-price fallback even when its
            # raw text sorts outside the cutoff or the bounded history window.
            unlocated.setdefault(row["instrument_id"], _project(row))
        elif as_of is not None and trading_date > as_of:
            continue
        rows = candidates[row["instrument_id"]]
        if len(rows) < limit:
            rows.append(row)
    # Cap precedes value validation: removing bad rows must not refill history
    # from earlier rows or change the persisted ordering of a valid input set.
    return {
        item_id: [_project(row) for row in rows] for item_id, rows in candidates.items()
    }, unlocated


def market_read_status(row: DecisionMarketRead | None) -> dict[str, Any]:
    return {
        "status": "missing"
        if row is None
        else "known"
        if row.core_valid
        else "invalid",
        "invalid_fields": row.invalid_fields if row is not None else [],
    }
