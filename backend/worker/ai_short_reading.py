"""The AI short list reading ``ai_short_v1`` (Issue #1231, docs/spec/ai_short.md).

The hold list's call, checks and rows (``worker.ai_list_reading``) under the
short profile ``ai_list_reading.PROFILES["ai_short_v1"]``: the same call layer
and retries, ``ai_list_v1``'s code tables and level checks unchanged (#1223 Q7
A), at most ``SHORT_MAX_PICKS`` picks (the schema), only the short pool's
stocks (``not_in_pool``), rows in ``ai_list_readings``/``ai_list_picks`` with
``list_kind=short``.  Added here:

- **Same theme** (#1223 decision 7386772231, Q4's condition): a theme with
  more than THEME_LIMIT of a done list's picks is recorded in
  ``checks_json.theme_over_limit`` (theme, name, count and symbols); never a
  failure.
- **Horizon** (#1223 Q7 A): ``checks_json.horizon_end``, D's
  ``ai_short_input.HORIZON_SESSIONS``-th trading day, as in the input's
  ``horizon``.  The time the list is scored at, not an exit instruction.
- **Raw files** under the source ``ai_short`` and an ``ai_short`` ingestion run.
- **Challengers**: CHALLENGER_VERSIONS are read after the champion in the same
  run, in order, stored as ``role=challenger``; an empty tuple reads none.
  ``ai_short_v2`` (#1619) reads the champion's input with valuation, securities
  lending and day trading (``ai_list_input.with_activity``), ``ai_short_v3``
  (#1741) that with the quarterly statements (``ai_list_input.with_statements``).
  LATE_CHALLENGER_VERSIONS, ``ai_short_v4`` (#1792), v3 with the ADRs
  (``ai_list_input.with_adr``), come after the quant plus AI review.
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy.orm import Session

from app.models import AiListReading

from . import ai_list_reading as alr
from . import sources
from .news_llm import Runner
from .premarket_input import Snapshot
from .premarket_reading import Outcome

PROMPT_VERSION = alr.SHORT_V1
PROFILE = alr.PROFILES[PROMPT_VERSION]
# In the order they run; empty runs no challenger.
CHALLENGER_VERSIONS: tuple[str, ...] = (alr.SHORT_V2, alr.SHORT_V3)
# After the quant plus AI review; empty runs none.
LATE_CHALLENGER_VERSIONS: tuple[str, ...] = (alr.SHORT_V4,)
RUN_TYPE = "ai_short"
RAW_SOURCE = "ai_short"
THEME_LIMIT = 2
THEME_TYPE = "theme"


class AiShortCapture(alr.AiListCapture):
    """The ai_list capture under the ai_short raw source."""

    def __call__(
        self, payload: dict[str, Any], run_at: datetime, attempt: dict[str, Any]
    ) -> None:
        raw = sources.capture_payload(
            RAW_SOURCE,
            alr.RAW_ENDPOINT,
            payload,
            run_at.isoformat(),
            collected_at=run_at,
        )
        self.pending.append((raw, attempt))


def theme_over_limit(
    output: dict[str, Any], payload: dict[str, Any]
) -> list[dict[str, Any]]:
    """The themes with more than THEME_LIMIT picks of OUTPUT, most first."""

    items = {item["symbol"]: item for item in payload["candidates"]}
    names: dict[str, str] = {}
    members: dict[str, list[str]] = defaultdict(list)
    for pick in sorted(output["picks"], key=lambda pick: pick["rank"]):
        for group in (items.get(pick["symbol"]) or {}).get("groups") or []:
            if group.get("type") != THEME_TYPE:
                continue
            names[group["group_id"]] = group["name"]
            if pick["symbol"] not in members[group["group_id"]]:
                members[group["group_id"]].append(pick["symbol"])
    over = [
        {
            "group_id": group_id,
            "name": names[group_id],
            "count": len(symbols),
            "symbols": symbols,
        }
        for group_id, symbols in members.items()
        if len(symbols) > THEME_LIMIT
    ]
    return sorted(over, key=lambda entry: (-entry["count"], entry["group_id"]))


def read(
    snapshot: Snapshot,
    command: list[str],
    runner: Runner,
    *,
    version: str = PROMPT_VERSION,
    role: str = alr.CHAMPION,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    capture: Callable[[dict[str, Any], datetime, dict[str, Any]], None] | None = None,
) -> Outcome:
    """``ai_list_reading.read`` under VERSION (``ai_short_v1``), then the
    same-theme record."""

    outcome = alr.read(
        snapshot,
        command,
        runner,
        version=version,
        role=role,
        deadline=deadline,
        clock=clock,
        capture=capture,
    )
    if outcome.status == alr.DONE and outcome.output is not None:
        outcome.checks["theme_over_limit"] = theme_over_limit(
            outcome.output, snapshot.payload
        )
    return outcome


def failed(
    reason: str,
    error: str,
    version: str = PROMPT_VERSION,
    role: str = alr.CHAMPION,
) -> Outcome:
    """A run that made no call (no CLI, no short pool)."""

    return Outcome(
        role=role,
        prompt_version=version,
        prompt_sha256=alr._sha256(alr.prompt_text(version)),
        status=alr.FAILED,
        reason=reason,
        error=error,
        output=None,
        checks={},
    )


def done_reading(
    db: Session,
    session_date: date,
    version: str = PROMPT_VERSION,
    role: str = alr.CHAMPION,
) -> AiListReading | None:
    return alr.done_reading(db, session_date, version, role)


def store(
    db: Session,
    snapshot: Snapshot,
    outcome: Outcome,
    *,
    trigger: str,
    ingestion_run_id: int | None,
) -> AiListReading:
    """``ai_list_reading.store`` with ``checks_json.horizon_end``."""

    outcome.checks = {
        **outcome.checks,
        "horizon_end": snapshot.payload["horizon"]["end"],
    }
    return alr.store(
        db, snapshot, outcome, trigger=trigger, ingestion_run_id=ingestion_run_id
    )
