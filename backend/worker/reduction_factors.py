"""The capital reduction and par value change stops as price factors
(Issues #1347, #1357).

A capital reduction gives the new shares another price basis: the reference
price on the resumption is not the close before the stop (5355 佳總 2026-11-09:
6.79 → 14.55).  A par value change does the same by its exchange ratio (8070
長華 2020-08-17: 190.00 → 19.00).  Each ``trading_halts`` row whose official
prices are readable (``official_prices``) is written as one
``corporate_actions`` row, so every path that reads the corporate actions
(``worker.pipeline._corporate_action_factor``: the indicators, the features
and signals, the tracking, the lists, the LLM's prices) restores it as an
ex-rights day:

- ``action_type`` by the stop's ``reason`` (``ACTION_TYPES``):
  ``capital_reduction`` for a capital reduction, ``par_value_change`` for a
  par value change (#1349); ``action_date`` = ``resume_date`` (bars before
  the resumption take the factor; a stop has no bar inside it);
- ``details_json.price_factor`` = the reference price ÷ the close before the
  stop (``_explicit_price_factor`` reads it first), with both official prices,
  the ``trading_halt_id``, the ``reason_detail`` and ``eps_factor`` (what X4
  multiplies the EPS of a quarter before the event by):
  - a capital reduction: 1000 ÷ the new shares a thousand old ones get when
    the official terms give it, else the price factor;
  - a par value change: 1 ÷ the exchange ratio when the stop's row gives it
    (TPEx ``change_ratio``, 3093: 1 ÷ 4), else the price factor (TWSE TWTB8U
    names no ratio; its reference is the close ÷ the ratio, 8070: 0.1);
- ``reference_price`` the official reference, ``source``
  ``derived:trading_halts``, ``raw_payload_id``／``data_as_of`` the stop's.

A stock with both a capital reduction stop and a par value change stop
resuming on the same day is written once: both tables publish the same
reference price, so each stop's factor is already the combined one, and two
rows would apply it twice (×f²).  The capital reduction row is kept (the
behaviour since #1347) and the par value change one is not written, whether
or not the reduction's prices are readable yet; the pair is listed in
``overlapping_stops`` with both factors and is a non-core warning
(``resumed_warnings``, while the resumption is in the collect's window),
which names a gap of more than ``OVERLAP_TOLERANCE``
between the two factors.

The price names depend on the table (``PRICE_FIELDS``): TPEx's par value
table calls its reference 恢復買賣開始參考價, not revivt's
減資恢復買賣開始日參考價格.  Every run recomputes every stop: a row whose
stop no longer gives a factor (the stop removed, its prices unreadable) is
removed, a changed one updated, an unchanged one left alone, so a rerun
writes nothing.  A stop without both prices (6108、6141 on 2026-12-07:
``-``) is not written; one whose resumption is on or before ``as_of`` is
listed in ``resumed_without_reference`` (the collect's coverage of the
step).  A run that changed rows records an ``IngestionRun``
(``run_type=capital_reduction_factors``, both kinds) whose ``affected``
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
from app.trading_halts import REDUCTION_PRICE_FIELDS, official_price
from worker.quarterly_xbrl import MARKER_NAME, MARKER_PURPOSE
from worker.sources import TRADING_HALT_DAYS_BEFORE

VERSION = "capital_reduction_factors_v1"
# The par value change rows' ``details_json.version`` (#1357); the capital
# reduction rows keep theirs.
PAR_VALUE_VERSION = "par_value_change_factors_v1"
RUN_TYPE = "capital_reduction_factors"
ACTION_TYPE = "capital_reduction"
PAR_VALUE_ACTION_TYPE = "par_value_change"
# ``trading_halts.reason`` -> the ``action_type`` its rows are written as: a
# par value change is its own action, never a capital reduction (#1347 決定
# 7477657507, #1357).
ACTION_TYPES = {
    "capital_reduction": ACTION_TYPE,
    "par_value_change": PAR_VALUE_ACTION_TYPE,
}
VERSIONS = {ACTION_TYPE: VERSION, PAR_VALUE_ACTION_TYPE: PAR_VALUE_VERSION}
# Two factors of one resumption further apart than this are named in the
# overlap warning (the references are published in 0.01 units).
OVERLAP_TOLERANCE = 0.001
# (reason, exchange) -> (the close before the stop, the reference price on the
# resumption) in ``details_json``: TWSE TWTAUU and TWTB8U share the names,
# TPEx pvChgRslt names its reference 恢復買賣開始參考價 (#1349).
PRICE_FIELDS: dict[tuple[str, str], tuple[str, str]] = {
    **{
        ("capital_reduction", exchange): names
        for exchange, names in REDUCTION_PRICE_FIELDS.items()
    },
    ("par_value_change", "TWSE"): ("停止買賣前收盤價格", "恢復買賣參考價"),
    ("par_value_change", "TPEx"): ("最後交易日之收盤價格", "恢復買賣開始參考價"),
}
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


def official_prices(
    reason: str, exchange: str, details: dict[str, Any] | None
) -> tuple[float | None, float | None]:
    """(the official close before the stop, the official reference price on the
    resumption) of a stop's published row by its table (``PRICE_FIELDS``);
    either None when not readable."""

    names = PRICE_FIELDS.get((reason, exchange))
    if names is None or not isinstance(details, dict):
        return None, None
    return official_price(details.get(names[0])), official_price(details.get(names[1]))


def _ratio_factor(halt: TradingHalt) -> float | None:
    """1 ÷ a par value change's exchange ratio, when its row gives one (TPEx
    ``change_ratio`` from the 詳細資料 HTML; TWSE TWTB8U has none)."""

    details = halt.details_json if isinstance(halt.details_json, dict) else {}
    ratio = details.get("change_ratio")
    if isinstance(ratio, bool) or not isinstance(ratio, int | float):
        return None
    if not ratio > 0 or ratio == float("inf"):
        return None
    return 1.0 / ratio


def planned_details(db: Session, halt: TradingHalt) -> dict[str, Any] | None:
    """The ``details_json`` of a stop's row; None when its prices are not readable."""

    before, reference = official_prices(halt.reason, halt.exchange, halt.details_json)
    if before is None or reference is None:
        return None
    factor = reference / before
    action_type = ACTION_TYPES[halt.reason]
    if action_type == PAR_VALUE_ACTION_TYPE:
        shares, basis = _ratio_factor(halt), "change_ratio"
    else:
        shares, basis = _shares_factor(db, halt), "new_shares_per_thousand"
    return {
        "price_factor": factor,
        "eps_factor": shares if shares is not None else factor,
        "eps_factor_basis": basis if shares is not None else "price_factor",
        "close_before_halt": before,
        "reference_price": reference,
        "trading_halt_id": halt.id,
        "halt_start": halt.halt_start.isoformat(),
        "reason_detail": halt.reason_detail,
        "trading_halt_source": halt.source,
        "version": VERSIONS[action_type],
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
            "only the production database takes the capital reduction and par "
            "value change factors",
        }
    db.flush()
    symbols = {
        row.id: (row.exchange, row.symbol)
        for row in db.execute(
            select(Instrument.id, Instrument.exchange, Instrument.symbol)
        )
    }
    stored = {
        (row.instrument_id, row.action_date, row.action_type): row
        for row in db.scalars(
            select(CorporateAction).where(
                CorporateAction.action_type.in_(sorted(set(ACTION_TYPES.values())))
            )
        )
    }
    planned: dict[tuple[int, date, str], tuple[TradingHalt, dict[str, Any]]] = {}
    without: list[dict[str, Any]] = []
    halts = db.scalars(
        select(TradingHalt)
        .where(TradingHalt.reason.in_(sorted(ACTION_TYPES)))
        .order_by(TradingHalt.resume_date, TradingHalt.id)
    ).all()
    # The (instrument, resumption) pairs with a capital reduction stop: a par
    # value change stop of the same pair is not written (module docstring).
    reductions: dict[tuple[int, date], TradingHalt] = {}
    for halt in halts:
        if ACTION_TYPES[halt.reason] == ACTION_TYPE:
            reductions.setdefault((halt.instrument_id, halt.resume_date), halt)
    overlapping: list[dict[str, Any]] = []
    for halt in halts:
        details = planned_details(db, halt)
        reduction = reductions.get((halt.instrument_id, halt.resume_date))
        if ACTION_TYPES[halt.reason] == PAR_VALUE_ACTION_TYPE and reduction:
            exchange, symbol = symbols.get(halt.instrument_id, (halt.exchange, None))
            kept = planned_details(db, reduction)
            overlapping.append(
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "resume_date": halt.resume_date.isoformat(),
                    "capital_reduction_halt_id": reduction.id,
                    "par_value_change_halt_id": halt.id,
                    "capital_reduction_factor": kept["price_factor"] if kept else None,
                    "par_value_change_factor": details["price_factor"]
                    if details
                    else None,
                }
            )
            continue
        if details is None:
            exchange, symbol = symbols.get(halt.instrument_id, (halt.exchange, None))
            without.append(
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "trading_halt_id": halt.id,
                    "reason": halt.reason,
                    "resume_date": halt.resume_date.isoformat(),
                    "resumed": halt.resume_date <= day,
                }
            )
            continue
        planned[(halt.instrument_id, halt.resume_date, ACTION_TYPES[halt.reason])] = (
            halt,
            details,
        )
    inserted = updated = unchanged = removed = 0
    affected: dict[int, date] = {}
    counts = {action_type: 0 for action_type in VERSIONS}
    for key, (halt, details) in planned.items():
        counts[key[2]] += 1
        row = stored.get(key)
        if row is None:
            inserted += 1
            _note(affected, halt.instrument_id, halt.resume_date)
            if apply:
                db.add(
                    CorporateAction(
                        instrument_id=halt.instrument_id,
                        action_date=halt.resume_date,
                        action_type=key[2],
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
        "stops": len(planned) + len(without) + len(overlapping),
        "rows": len(planned),
        "rows_by_action_type": counts,
        "inserted": inserted,
        "updated": updated,
        "unchanged": unchanged,
        "removed": removed,
        "without_reference": without,
        "resumed_without_reference": resumed,
        "overlapping_stops": overlapping,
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


def _overlap_warning(item: dict[str, Any]) -> str:
    kept, left = item["capital_reduction_factor"], item["par_value_change_factor"]
    text = (
        f"capital reduction factors overlap: {item['exchange']} {item['symbol']} "
        f"resumes {item['resume_date']} from a capital reduction and a par value "
        f"change (trading_halts {item['capital_reduction_halt_id']}, "
        f"{item['par_value_change_halt_id']}); only the capital reduction is written"
    )
    if kept is not None and left is not None and abs(kept - left) > OVERLAP_TOLERANCE:
        text += f"; the factors differ: {kept:.6f} and {left:.6f}"
    return text


def resumed_warnings(result: dict[str, Any], as_of: date) -> list[str]:
    """The collect's non-core warnings, for resumptions still in the collect's
    window (``TRADING_HALT_DAYS_BEFORE`` days back): a par value change stop
    left out for a capital reduction of the same resumption
    (``overlapping_stops``), and a stop resumed without a factor (one a later
    collect can still fill in)."""

    first = as_of - timedelta(days=TRADING_HALT_DAYS_BEFORE)
    overlaps = [
        _overlap_warning(item)
        for item in result.get("overlapping_stops", [])
        if date.fromisoformat(item["resume_date"]) >= first
    ]
    return overlaps + [
        f"capital reduction factors missing: {item['exchange']} {item['symbol']} resumed "
        f"{item['resume_date']} without both official prices (trading_halts "
        f"{item['trading_halt_id']}"
        f"{', par value change' if item.get('reason') == 'par_value_change' else ''}"
        "); no factor"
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
