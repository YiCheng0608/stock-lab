"""The evening's 今日不適用 check of the AI list (Issue #1148).

The ``ai_list_open_check`` step of ``worker.cli daily`` (after
``ai_list_score``, non-blocking) and ``worker.cli ai-list-open-check``.  For a
session X it takes each of the two lists the page shows that day, short and hold
(#1234; ``app.ai_list.shown_reading``: X's own done list of the kind, else the
latest done one before it; a short list not after its ``horizon_end``) and judges
each pick whose levels passed and are still valid on X by X's official bar, with
``app.ai_list_score.open_check``, the one function the scoring calls
(#1147 決定 7238340331 第 2 點):

* X's open at or below the stop, at or above target one, or (a breakout) above
  the entry's upper bound: 今日不適用;
* a pullback opening above its zone is not: the price may come back.

The open is X's raw open against ``level × factor`` (the list date's basis to
X's), as the scoring has it, so a corporate action between the list date and X
is on the right basis; ``corporate_action`` records that there was one.

Each check is one ``ai_list_open_checks`` row, append only: a stored row is
never rewritten.  A pick whose stock has no bar on X yet is left for a later
run (counted ``waiting``); a bar that cannot be judged (suspended, no factor)
is stored as ``no_data``.  The 09:00 check of ``worker.intraday`` (Fugle's
open, Telegram only) is another one and writes nothing.
"""

from __future__ import annotations

import sys
import time
from datetime import date, datetime
from typing import Any

from sqlalchemy import select

from app import ai_list as view
from app import ai_list_score as score
from app.clock import utcnow
from app.models import AiListOpenCheck, AiListPick, AiListReading, MarketBar
from worker import pipeline
from worker.ai_list_score import _d_open

CHECK_VERSION = "ai_list_open_check_v1"


# Why a list is not checked on a day (``counts["skipped"]``): a short list after its
# horizon_end (as worker.intraday), or one that could not be read.
PAST_HORIZON = "past_horizon"


def due_picks(
    db, day: date, kind: str = view.HOLD
) -> tuple[AiListReading | None, list[AiListPick]]:
    """KIND's list the page shows on DAY and its picks that are checked on DAY:
    levels passed, ``valid_until`` not before DAY, from a session not after DAY. A
    short list past its ``horizon_end`` is not checked: (None, []), and
    ``past_horizon`` tells it."""

    reading = view.shown_reading(db, day, kind)
    if reading is None or reading.session_date > day:
        return reading, []
    if past_horizon(reading, kind, day):
        return None, []
    picks = db.scalars(
        select(AiListPick)
        .where(AiListPick.reading_id == reading.id)
        .order_by(AiListPick.rank)
    ).all()
    return reading, [
        pick
        for pick in picks
        if score.levels_passed(pick.display_levels_json)
        and (pick.valid_until is None or pick.valid_until >= day)
    ]


def past_horizon(reading: AiListReading, kind: str, day: date) -> bool:
    """A short list after its last session (``horizon_end``; checked on that day)."""

    end = view._horizon_end(reading) if kind == view.SHORT else None
    return end is not None and end < day


def check_pick(
    db, reading: AiListReading, pick: AiListPick, day: date
) -> dict[str, Any] | None:
    """PICK's check on DAY, or None while its stock has no bar on DAY."""

    bars, tracked = pipeline._tracking_inputs(
        db, pick.instrument_id, reading.list_date, evaluation_cutoff=day
    )
    bar = next((row for row in bars if row.trading_date == day), None)
    if bar is None:
        return None
    on_day = [item for item in tracked if item.trading_date == day]
    check = score.open_check(pick.display_levels_json, *_d_open(on_day, day))
    return {
        **check,
        "bar_source": bar.source,
        "corporate_action": view.corporate_action_after(
            db, pick.instrument_id, reading.list_date, day
        ),
    }


def check_day(
    db, day: date, *, now: datetime | None = None
) -> tuple[list[AiListOpenCheck], dict[str, Any]]:
    """The rows DAY still needs (not yet stored) of both lists and the counts of the
    run: summed; ``readings``, each list's reading checked by kind (None when none
    is); ``skipped``, a list not checked and why (``past_horizon``, or
    ``unreadable:<error type>``).

    Each list on its own (#1234 review 7397880695 必修 1): a list that cannot be read
    (any exception) is skipped with a ``warning:`` line on stderr, and the other's
    rows are still returned."""

    stamp = now or utcnow()
    rows: list[AiListOpenCheck] = []
    counts: dict[str, Any] = {
        "picks": 0,
        "stored": 0,
        "waiting": 0,
        "not_applicable": 0,
    }
    readings: dict[str, int | None] = {}
    skipped: dict[str, str] = {}
    for kind in view.KINDS:
        readings[kind] = None
        part = dict.fromkeys(("picks", "stored", "waiting", "not_applicable"), 0)
        try:
            shown = view.shown_reading(db, day, kind)
            if shown is not None and past_horizon(shown, kind, day):
                skipped[kind] = PAST_HORIZON
                continue
            reading, picks = due_picks(db, day, kind)
            found = _check_list(db, day, reading, picks, part, stamp)
        except Exception as error:  # noqa: BLE001 - one list, not the other
            db.rollback()
            skipped[kind] = f"unreadable:{type(error).__name__}"
            print(
                f"warning: {CHECK_VERSION} {day.isoformat()} list={kind} skipped:"
                f" {type(error).__name__}: {error}",
                file=sys.stderr,
                flush=True,
            )
            continue
        readings[kind] = reading.id if reading is not None else None
        rows.extend(found)
        for name, value in part.items():
            counts[name] += value
    counts["readings"] = readings
    counts["skipped"] = skipped
    return rows, counts


def _check_list(
    db,
    day: date,
    reading: AiListReading | None,
    picks: list[AiListPick],
    counts: dict[str, Any],
    stamp: datetime,
) -> list[AiListOpenCheck]:
    """The rows of READING's PICKS DAY still needs; COUNTS is added to."""

    stored = (
        set(
            db.scalars(
                select(AiListOpenCheck.pick_id).where(
                    AiListOpenCheck.check_date == day,
                    AiListOpenCheck.check_version == CHECK_VERSION,
                )
            )
        )
        if picks
        else set()
    )
    rows: list[AiListOpenCheck] = []
    counts["picks"] += len(picks)
    for pick in picks:
        if pick.id in stored:
            counts["stored"] += 1
            continue
        check = check_pick(db, reading, pick, day)
        if check is None:
            counts["waiting"] += 1
            continue
        if check["applicable"] is False:
            counts["not_applicable"] += 1
        rows.append(
            AiListOpenCheck(
                reading_id=reading.id,
                pick_id=pick.id,
                check_date=day,
                list_date=reading.list_date,
                symbol=pick.symbol,
                check_version=CHECK_VERSION,
                status=check["status"],
                applicable=check["applicable"],
                reason=check["reason"],
                conditions_json=list(check["conditions"]),
                open=check["open"],
                bar_source=check["bar_source"],
                corporate_action=check["corporate_action"],
                computed_at=stamp,
            )
        )
    return rows


def _failed(day: date | None, exc: Exception) -> dict[str, Any]:
    error = f"{type(exc).__name__}: {exc}"
    print(
        f"warning: {CHECK_VERSION} {day.isoformat() if day else '-'} failed: {error}",
        file=sys.stderr,
        flush=True,
    )
    return {
        "status": "failed",
        "date": day.isoformat() if day else None,
        "check_version": CHECK_VERSION,
        "error": error,
        "records": 0,
    }


def run_ai_list_open_check(
    target: date | None = None, *, dry_run: bool = False
) -> dict[str, Any]:
    """Check the list of ``target`` (default: the latest stored session).

    Never raises: a failure is a ``warning:`` line on stderr and a ``failed``
    result, which the daily keeps on the step row only.
    """

    try:
        return _run(target, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001 - a warning, the daily goes on
        return _failed(target, exc)


def _run(target: date | None, *, dry_run: bool) -> dict[str, Any]:
    started = time.monotonic()
    with pipeline.SessionLocal() as db:
        day = target or db.scalar(
            select(MarketBar.trading_date)
            .order_by(MarketBar.trading_date.desc())
            .limit(1)
        )
        if day is None:
            return {"status": "no_data", "reason": "no_market_bars", "records": 0}
        rows, counts = check_day(db, day)
        result: dict[str, Any] = {
            "status": "success",
            "date": day.isoformat(),
            "check_version": CHECK_VERSION,
            "dry_run": dry_run,
            **counts,
            "records": 0 if dry_run else len(rows),
        }
        if dry_run:
            result["checks"] = [
                {
                    "symbol": row.symbol,
                    "status": row.status,
                    "applicable": row.applicable,
                    "reason": row.reason,
                    "conditions": row.conditions_json,
                    "corporate_action": row.corporate_action,
                }
                for row in rows
            ]
            db.rollback()
        else:
            db.add_all(rows)
            db.commit()
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result
