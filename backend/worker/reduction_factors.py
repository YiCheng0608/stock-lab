"""The capital reduction stops as price factors (Issue #1347).

A capital reduction gives the new shares another price basis: the reference
price on the resumption is not the close before the stop (5355 佳總 2026-11-09:
6.79 → 14.55).  Each ``trading_halts`` row whose official prices are readable
(``app.trading_halts.reduction_factor``) is written as one
``corporate_actions`` row, so every path that reads the corporate actions
(``worker.pipeline._corporate_action_factor``: the indicators, the features
and signals, the tracking, the lists, the LLM's prices) restores it as an
ex-rights day:

- ``action_type = capital_reduction``, ``action_date`` = ``resume_date``
  (bars before the resumption take the factor; a stop has no bar inside it);
- ``details_json.price_factor`` = the reference price ÷ the close before the
  stop (``_explicit_price_factor`` reads it first), with both official prices,
  the ``trading_halt_id``, the 減資原因 and ``eps_factor`` (what X4 multiplies
  the EPS of a quarter before the event by: 1000 ÷ the new shares a thousand
  old ones get when the official terms give it, else the price factor);
- ``reference_price`` the official reference, ``source``
  ``derived:trading_halts``, ``raw_payload_id``／``data_as_of`` the stop's.

Only the stops with ``reason = capital_reduction`` are read: a par value
change stop (``par_value_change``, #1349) in the same table is not one of
them.  Every run recomputes every stop: a row whose stop no longer gives a factor
(the stop removed, its prices unreadable) is removed, a changed one updated,
an unchanged one left alone, so a rerun writes nothing.  A stop without both
prices (6108、6141 on 2026-12-07: ``-``) is not written; one whose resumption
is on or before ``as_of`` is listed in ``resumed_without_reference`` (the
collect's coverage of the step).  A run that changed rows records an
``IngestionRun`` (``run_type=capital_reduction_factors``) whose ``affected``
(instrument -> earliest changed action date) ``corporate-actions rebuild
--run-id`` recomputes, like a sync run.

Only the production database is written: next to a research database
(``research-db.json`` with ``purpose=research_history``) the step refuses and
writes nothing; the research tools read ``trading_halts`` themselves (#1343,
#1344 決定 7476821712).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.models import (
    CapitalReductionTerm,
    CorporateAction,
    IngestionRun,
    Instrument,
    TradingHalt,
)
from app.trading_halts import reduction_prices
from worker.quarterly_xbrl import MARKER_NAME, MARKER_PURPOSE
from worker.sources import TRADING_HALT_DAYS_BEFORE

VERSION = "capital_reduction_factors_v1"
RUN_TYPE = "capital_reduction_factors"
ACTION_TYPE = "capital_reduction"
# Only the capital reduction stops: a par value change (#1349) shares the
# table and TWSE's price names but is not this action (#1347 決定 7477657507).
HALT_REASON = "capital_reduction"
SOURCE = "derived:trading_halts"
# The details a row is compared by (a change of any rewrites the row).  A
# change of another trading_halts field alone (``last_trade_date``, a later
# capture of the same prices) leaves the row, and its ``raw_payload_id`` and
# ``data_as_of`` stay those of the capture that last changed one of these.
_COMPARED = (
    "price_factor",
    "eps_factor",
    "eps_factor_basis",
    "close_before_halt",
    "reference_price",
    "trading_halt_id",
    "halt_start",
    "reason_detail",
    "trading_halt_source",
)


def research_database(db: Session) -> Path | None:
    """The database file when it is a research one (its marker says so), else None."""

    bind = db.get_bind()
    name = getattr(getattr(bind, "url", None), "database", None)
    path = Path(name) if name and name != ":memory:" else Path(config.DB_PATH)
    try:
        marker = json.loads((path.parent / MARKER_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(marker, dict) and marker.get("purpose") == MARKER_PURPOSE:
        return path
    return None


def _shares_factor(db: Session, halt: TradingHalt) -> float | None:
    """1000 ÷ the new shares a thousand old ones get, from the official terms:
    the stop's ``capital_reduction_terms`` row, else the TPEx 詳細資料 HTML."""

    term = db.scalar(
        select(CapitalReductionTerm).where(
            CapitalReductionTerm.trading_halt_id == halt.id
        )
    )
    shares = term.new_shares_per_thousand if term is not None else None
    if shares is None and halt.exchange == "TPEx":
        # Imported here: it pulls in the research backfill's sources.
        from worker.capital_reduction_terms import parse_tpex

        try:
            _listed, values, _fields = parse_tpex(halt)
        except Exception:  # noqa: BLE001 - another layout: no share ratio
            values = {}
        shares = values.get("new_shares_per_thousand")
    if shares is None or not shares > 0:
        return None
    return 1000.0 / shares


def planned_details(db: Session, halt: TradingHalt) -> dict[str, Any] | None:
    """The ``details_json`` of a stop's row; None when its prices are not readable."""

    before, reference = reduction_prices(halt.exchange, halt.details_json)
    if before is None or reference is None:
        return None
    factor = reference / before
    shares = _shares_factor(db, halt)
    return {
        "price_factor": factor,
        "eps_factor": shares if shares is not None else factor,
        "eps_factor_basis": "new_shares_per_thousand"
        if shares is not None
        else "price_factor",
        "close_before_halt": before,
        "reference_price": reference,
        "trading_halt_id": halt.id,
        "halt_start": halt.halt_start.isoformat(),
        "reason_detail": halt.reason_detail,
        "trading_halt_source": halt.source,
        "version": VERSION,
    }


def _note(affected: dict[int, date], instrument_id: int, day: date) -> None:
    if instrument_id not in affected or day < affected[instrument_id]:
        affected[instrument_id] = day


def sync_reduction_factors(
    db: Session, *, as_of: date | None = None, apply: bool = True
) -> dict[str, Any]:
    """Recompute every stop's row in the caller's transaction (module docstring).

    ``as_of`` (the collect's data date; today by default) decides which stops
    without a reference have resumed.  ``apply=False`` plans only.
    """

    day = as_of or date.today()
    refused = research_database(db)
    if refused is not None:
        return {
            "status": "refused",
            "version": VERSION,
            "reason": f"{refused} is a research database ({MARKER_NAME}): "
            "only the production database takes the capital reduction factors",
        }
    db.flush()
    symbols = {
        row.id: (row.exchange, row.symbol)
        for row in db.execute(
            select(Instrument.id, Instrument.exchange, Instrument.symbol)
        )
    }
    stored = {
        (row.instrument_id, row.action_date): row
        for row in db.scalars(
            select(CorporateAction).where(CorporateAction.action_type == ACTION_TYPE)
        )
    }
    planned: dict[tuple[int, date], tuple[TradingHalt, dict[str, Any]]] = {}
    without: list[dict[str, Any]] = []
    for halt in db.scalars(
        select(TradingHalt)
        .where(TradingHalt.reason == HALT_REASON)
        .order_by(TradingHalt.resume_date, TradingHalt.id)
    ):
        details = planned_details(db, halt)
        if details is None:
            exchange, symbol = symbols.get(halt.instrument_id, (halt.exchange, None))
            without.append(
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "trading_halt_id": halt.id,
                    "resume_date": halt.resume_date.isoformat(),
                    "resumed": halt.resume_date <= day,
                }
            )
            continue
        planned[(halt.instrument_id, halt.resume_date)] = (halt, details)
    inserted = updated = unchanged = removed = 0
    affected: dict[int, date] = {}
    for key, (halt, details) in planned.items():
        row = stored.get(key)
        if row is None:
            inserted += 1
            _note(affected, halt.instrument_id, halt.resume_date)
            if apply:
                db.add(
                    CorporateAction(
                        instrument_id=halt.instrument_id,
                        action_date=halt.resume_date,
                        action_type=ACTION_TYPE,
                        reference_price=details["reference_price"],
                        details_json=details,
                        source=SOURCE,
                        raw_payload_id=halt.raw_payload_id,
                        data_as_of=halt.data_as_of,
                    )
                )
            continue
        old = row.details_json or {}
        if (
            all(old.get(name) == details[name] for name in _COMPARED)
            and row.reference_price == details["reference_price"]
            and row.source == SOURCE
        ):
            unchanged += 1
            continue
        updated += 1
        _note(affected, halt.instrument_id, halt.resume_date)
        if apply:
            row.reference_price = details["reference_price"]
            row.details_json = details
            row.cash_dividend = row.stock_dividend_ratio = row.split_ratio = None
            row.source = SOURCE
            row.raw_payload_id = halt.raw_payload_id
            row.data_as_of = halt.data_as_of
            row.collected_at = utcnow()
    for key, row in stored.items():
        if key in planned:
            continue
        removed += 1
        _note(affected, row.instrument_id, row.action_date)
        if apply:
            db.delete(row)
    resumed = [item for item in without if item["resumed"]]
    result: dict[str, Any] = {
        "status": "success" if apply else "dry_run",
        "version": VERSION,
        "as_of": day.isoformat(),
        "stops": len(planned) + len(without),
        "rows": len(planned),
        "inserted": inserted,
        "updated": updated,
        "unchanged": unchanged,
        "removed": removed,
        "without_reference": without,
        "resumed_without_reference": resumed,
        "affected": {
            str(key): value.isoformat() for key, value in sorted(affected.items())
        },
    }
    if apply and affected:
        db.flush()
        now = utcnow()
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=now.date(),
            status="success",
            records=inserted + updated + removed,
            started_at=now,
            finished_at=now,
            data_as_of=day.isoformat(),
            metadata_json={
                "version": VERSION,
                "inserted": inserted,
                "updated": updated,
                "removed": removed,
                "affected": result["affected"],
            },
        )
        db.add(run)
        db.flush()
        result["run_id"] = run.id
    return result


def resumed_warnings(result: dict[str, Any], as_of: date) -> list[str]:
    """The collect's non-core warnings: stops resumed without a factor whose
    resumption is still in the collect's window (``TRADING_HALT_DAYS_BEFORE``
    days back), the ones a later collect can still fill in."""

    first = as_of - timedelta(days=TRADING_HALT_DAYS_BEFORE)
    return [
        f"capital reduction factors missing: {item['exchange']} {item['symbol']} resumed "
        f"{item['resume_date']} without both official prices (trading_halts "
        f"{item['trading_halt_id']}); no factor"
        for item in result.get("resumed_without_reference", [])
        if date.fromisoformat(item["resume_date"]) >= first
    ]


def run_reduction_factors(
    *, as_of: date | None = None, apply: bool = False
) -> dict[str, Any]:
    """``worker.cli corporate-actions reductions``: plan, and with ``apply`` write
    and commit."""

    from app.db import SessionLocal

    with SessionLocal() as db:
        result = sync_reduction_factors(db, as_of=as_of, apply=apply)
        if apply and result["status"] == "success":
            db.commit()
        else:
            db.rollback()
        return result
