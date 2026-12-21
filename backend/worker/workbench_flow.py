"""Store the 選股工作台族群資金流 of a day or a range of days (Issue #1717).

The daily's ``workbench_flow`` step (the last one) calls ``run_workbench_flow``: it
computes ``app.group_flow.workbench_flow`` of the target's T (the last TAIEX session on
or before it) and writes the whole answer to ``workbench_flows``, replacing the row of
the same T and version in one transaction, so a rerun of the same day writes the same
payload.  ``GET /api/workbench/flow`` then reads it (``source=stored``) instead of
computing.  A failure is a warning: one ``warning:`` line on stderr, which
``worker.job`` writes into the daily's log, and a ``failed`` result the daily keeps on
the step row only (``schedule_runs.NON_BLOCKING_STEPS``); the endpoint computes that
day.  A failed day commits nothing.

``worker.cli workbench-flow`` (``run_workbench_flow_range``) writes every TAIEX session
of a range, one transaction per day; a failed day does not stop the others.  Rerun it
from the earliest affected day after recomputing an input (``theme-heat --since``, a
corporate action, a theme's members): a stored day is that evening's snapshot.
"""

from __future__ import annotations

import os
import sys
import time
from datetime import date
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.group_flow import BOARDS, WORKBENCH_VERSION, workbench_flow
from app.models import WorkbenchFlow
from app.theme_heat import index_sessions
from worker import pipeline


def store_day(db: Session, day: date) -> dict[str, Any] | None:
    """Compute T's answer (T: the last TAIEX session on or before DAY) and replace
    T's row of the current version; None without any TAIEX session (nothing written)."""

    started = time.perf_counter()
    payload = workbench_flow(db, day)
    if payload["data_date"] is None:
        return None
    t = date.fromisoformat(payload["data_date"])
    payload["requested_date"] = t.isoformat()
    db.execute(
        delete(WorkbenchFlow).where(
            WorkbenchFlow.trading_date == t,
            WorkbenchFlow.version == WORKBENCH_VERSION,
        )
    )
    db.add(
        WorkbenchFlow(
            trading_date=t,
            version=WORKBENCH_VERSION,
            payload_json=payload,
            computed_at=utcnow(),
            code_head=(os.environ.get("STOCK_GIT_HEAD") or "").strip()[:64] or None,
        )
    )
    db.commit()
    return {
        "date": t.isoformat(),
        "groups": {
            board: len(payload["boards"].get(board, {}).get("groups", []))
            for board in BOARDS
        },
        "seconds": round(time.perf_counter() - started, 3),
    }


def run_workbench_flow(target: date) -> dict[str, Any]:
    """Store ``target``'s flow; never raises."""

    try:
        # pipeline.SessionLocal, like the other daily steps (and their test patches).
        with pipeline.SessionLocal() as db:
            stored = store_day(db, target)
        if stored is None:
            return {
                "status": "no_data",
                "target": target.isoformat(),
                "version": WORKBENCH_VERSION,
                "records": 0,
                "reason": "no_taiex_session",
            }
        return {
            "status": "success",
            "target": target.isoformat(),
            "version": WORKBENCH_VERSION,
            "records": 1,
            **stored,
        }
    except Exception as exc:  # noqa: BLE001 - a warning, the daily goes on
        error = f"{type(exc).__name__}: {exc}"
        print(
            f"warning: {WORKBENCH_VERSION} {target.isoformat()} failed: {error}",
            file=sys.stderr,
            flush=True,
        )
        return {
            "status": "failed",
            "target": target.isoformat(),
            "version": WORKBENCH_VERSION,
            "error": error,
        }


def run_workbench_flow_range(since: date, until: date | None = None) -> dict[str, Any]:
    """Store every TAIEX session from ``since`` to ``until`` (the latest without it)."""

    started = time.perf_counter()
    days: list[dict[str, Any]] = []
    failed: list[dict[str, str]] = []
    with pipeline.SessionLocal() as db:
        sessions = [
            day for day, _close in index_sessions(db, until or date.max) if day >= since
        ]
        for day in sessions:
            try:
                stored = store_day(db, day)
            except Exception as exc:  # noqa: BLE001 - the other days go on
                db.rollback()
                error = f"{type(exc).__name__}: {exc}"
                print(
                    f"warning: {WORKBENCH_VERSION} {day.isoformat()} failed: {error}",
                    file=sys.stderr,
                    flush=True,
                )
                failed.append({"date": day.isoformat(), "error": error})
                continue
            if stored is not None:
                days.append(stored)
    return {
        "status": "failed" if failed else "success" if days else "no_data",
        "version": WORKBENCH_VERSION,
        "since": since.isoformat(),
        "until": until.isoformat() if until else None,
        "days": len(days),
        "records": len(days),
        "stored": days,
        "failed": failed,
        "seconds": round(time.perf_counter() - started, 3),
    }
