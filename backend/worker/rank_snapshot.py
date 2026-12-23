"""Keep the evening's group and theme rankings (Issue #1848).

The daily's ``rank_snapshot`` step (right after ``theme_heat``, before the steps that
can run into the time limit) and ``worker.cli rank-snapshot --date`` call
``run_rank_snapshot``: each board of the day goes to ``group_rank_snapshots``
(``app.rank_snapshot``) while the next session has not opened, and is left alone after.
The two boards are apart: one without a ranking, or failing, does not stop the other.
A failure is a warning: one ``warning:`` line on stderr and a ``failed`` result the
daily keeps on the step row only (``schedule_runs.NON_BLOCKING_STEPS``).

``worker.cli rank-snapshot --backfill`` lists the earlier days and their evidence, and
writes them with ``--apply``, all in one transaction.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import date
from typing import Any

from app import rank_snapshot as snapshots
from app.clock import utcnow
from worker import pipeline

KEPT = (*snapshots.WRITTEN, snapshots.UNCHANGED)


def _warn(what: str, exc: Exception) -> str:
    error = f"{type(exc).__name__}: {exc}"
    print(f"warning: rank_snapshot {what} failed: {error}", file=sys.stderr, flush=True)
    return error


def run_rank_snapshot(target: date) -> dict[str, Any]:
    """Store both boards of ``target``; never raises.

    ``status`` is ``failed`` when a board failed, ``success`` when one is stored,
    else ``no_data`` with each board's reason."""

    boards: dict[str, dict[str, Any]] = {}
    out: dict[str, Any] = {"target": target.isoformat(), "boards": boards}
    errors: list[str] = []
    for board in snapshots.BOARDS:
        try:
            # pipeline.SessionLocal, like the other daily steps (and their patches).
            with pipeline.SessionLocal() as db:
                result = snapshots.store(db, target, board, utcnow())
                db.commit()
        except Exception as exc:  # noqa: BLE001 - a warning, the daily goes on
            error = _warn(f"{target.isoformat()} {board}", exc)
            result = {"status": "failed", "error": error}
            errors.append(f"{board}: {error}")
        boards[board] = result
    try:
        with pipeline.SessionLocal() as db:
            out["missing"] = snapshots.missing_days(db, target)
    except Exception as exc:  # noqa: BLE001 - the same
        errors.append(f"missing: {_warn(target.isoformat(), exc)}")
    statuses = {board: result["status"] for board, result in boards.items()}
    out["records"] = sum(s in snapshots.WRITTEN for s in statuses.values())
    skipped = [f"{board}:{s}" for board, s in statuses.items() if s not in KEPT]
    if errors:
        out |= {"status": "failed", "error": "; ".join(errors)}
    elif any(s in KEPT for s in statuses.values()):
        out["status"] = "success"
    else:
        out["status"] = "no_data"
    if skipped:
        out["reason"] = ", ".join(skipped)
    return out


def run_rank_snapshot_backfill(*, apply: bool = False) -> dict[str, Any]:
    """List every earlier day with its evidence or the reason it has none; ``apply``
    writes the provable ones.  Raises on a failure, and then nothing is written."""

    with pipeline.SessionLocal() as db:
        now = utcnow()
        plan = snapshots.backfill_plan(db, now)
        written = 0
        if apply:
            written = snapshots.apply_backfill(db, plan, now)
            db.commit()
    summary: dict[str, dict[str, int]] = {}
    for board in snapshots.BOARDS:
        counts = Counter(
            f"{item.status}:{item.basis}" if item.status == "fill" else item.status
            for item in plan
            if item.board == board
        )
        summary[board] = dict(sorted(counts.items()))
    return {
        "status": "success" if plan else "no_data",
        "applied": apply,
        "records": written,
        "summary": summary,
        "days": [item.listing() for item in plan],
    }
