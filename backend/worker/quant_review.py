"""The quant plus AI review (Issue #1686, docs/spec/ai_list.md 量化加 AI 複核).

Each AI list run (``worker.ai_list`` for the hold list, ``worker.ai_short`` for
the short list) reads one more time after the champion and the challenger
(#1619), as ``role=quant_review``: the champion's prompt, schema, level facts
and checks (``ai_hold_v1``／``ai_short_v1``, not changed), with the candidates
replaced by the first REVIEW_CANDIDATES of the pure quant order.  It is the
forward record (``live_push``) of #1608's third group; never shown, never
pushed, the champion's rows, exit and 08:45 message are not touched.

The candidates are #1608's frozen definition (``tools/research/
same_pool_compare.py``, ``stored_pools`` and ``quant_names``): the evening run
stored for the list date T in ``candidate_pool_runs`` of the list kind's
versions (the latest id when two were stored), its selected items of tier
MARKET_TIER (the market signals) by the pool's rank (no rank last, then the
instrument id), the first REVIEW_CANDIDATES.  ``backend/tests/
test_quant_review.py`` runs one fixture through both and keeps them equal.

- No evening run of T: ``failed reason=no_evening_pool``, no call (no decision
  that day, as the pure quant group's ``no_pool``).
- No tier-5 name: ``failed reason=no_candidates``, no call.
- A name the champion's input does not carry (another pool round or version):
  ``failed reason=candidate_not_in_input``, no call; the input is not made
  here, so facts are never computed apart from the champion's.
- A done reading that finished at or after D's 09:00 Taipei open (01:00 UTC) is
  stored ``done_after_open``: not that morning's decision, no pick rows.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AiListReading, CandidatePoolItem, CandidatePoolRun

from .premarket_input import Snapshot

ROLE = "quant_review"
# Off: no quant_review call nor row (the run is as before #1686).
ENABLED = True
# #1608's definitions (same_pool_compare.REVIEW_CANDIDATES, MARKET_TIER,
# KINDS[...].versions, OPEN_UTC, DONE_AFTER_OPEN; a test keeps them equal).
REVIEW_CANDIDATES = 10
MARKET_TIER = 5
POOL_VERSIONS = {"short": "short_pool_%", "hold": "candidate_pool_%"}
EVENING = "evening"
OPEN_UTC = time(1, 0)
DONE = "done"
DONE_AFTER_OPEN = "done_after_open"
NO_EVENING_POOL = "no_evening_pool"
NO_CANDIDATES = "no_candidates"
NOT_IN_INPUT = "candidate_not_in_input"
# A rank-less selected item sorts last, as quant_names' 10**9.
NO_RANK = 10**9


@dataclass(frozen=True)
class Selection:
    """The evening run of T and the names it hands to the review."""

    run_id: int
    version: str
    status: str
    instrument_ids: list[int]


def selection(db: Session, list_kind: str, list_date: date) -> Selection | None:
    """The review's candidates of LIST_KIND on T, or None without an evening run."""

    run = db.scalar(
        select(CandidatePoolRun)
        .where(
            CandidatePoolRun.version.like(POOL_VERSIONS[list_kind]),
            CandidatePoolRun.phase == EVENING,
            CandidatePoolRun.trading_date == list_date,
        )
        .order_by(CandidatePoolRun.id.desc())
        .limit(1)
    )
    if run is None:
        return None
    rows = db.execute(
        select(CandidatePoolItem.instrument_id, CandidatePoolItem.rank).where(
            CandidatePoolItem.run_id == run.id,
            CandidatePoolItem.selected.is_(True),
            CandidatePoolItem.tier == MARKET_TIER,
        )
    ).all()
    ordered = sorted(
        (rank if rank is not None else NO_RANK, int(instrument_id))
        for instrument_id, rank in rows
    )
    return Selection(
        run.id,
        run.version,
        run.status,
        [instrument_id for _rank, instrument_id in ordered][:REVIEW_CANDIDATES],
    )


def review_input(
    base: Snapshot, chosen: Selection | None
) -> tuple[Snapshot, tuple[str, str] | None]:
    """(BASE, the champion's input, with only CHOSEN's names as its candidates,
    in their order; the (reason, error) of no call, or None)."""

    metas = {meta.instrument_id: meta for meta in base.stocks}
    ids = [] if chosen is None else list(chosen.instrument_ids)
    no_call = None
    if chosen is None:
        no_call = (
            NO_EVENING_POOL,
            f"no evening pool run on {base.list_date.isoformat()}",
        )
    elif not ids:
        no_call = (
            NO_CANDIDATES,
            f"no tier {MARKET_TIER} name in pool run {chosen.run_id}",
        )
    elif missing := [iid for iid in ids if iid not in metas]:
        no_call = (
            NOT_IN_INPUT,
            f"instrument ids {missing} of pool run {chosen.run_id}"
            " are not in the champion's input",
        )
    if no_call is not None:
        ids = []
    payload = copy.deepcopy(base.payload)
    items = {item["symbol"]: item for item in payload["candidates"]}
    payload["candidates"] = [items[metas[iid].symbol] for iid in ids]
    return (
        Snapshot(
            session_date=base.session_date,
            list_date=base.list_date,
            cutoff_at=base.cutoff_at,
            pool_phase=base.pool_phase,
            payload=payload,
            stocks=[metas[iid] for iid in ids],
            news_ids=set(base.news_ids),
        ),
        no_call,
    )


def record(chosen: Selection | None, base: Snapshot) -> dict[str, Any]:
    """``checks_json.quant_review``: where the candidates came from."""

    if chosen is None:
        return {"pool_run_id": None, "market_tier": MARKET_TIER, "candidates": []}
    symbols = {meta.instrument_id: meta.symbol for meta in base.stocks}
    return {
        "pool_run_id": chosen.run_id,
        "pool_version": chosen.version,
        "pool_status": chosen.status,
        "market_tier": MARKET_TIER,
        "candidates": [
            {"instrument_id": iid, "symbol": symbols.get(iid)}
            for iid in chosen.instrument_ids
        ],
    }


def open_at(session_date: date) -> datetime:
    """D's 09:00 Taipei open, UTC-naive (``finished_at``'s clock)."""

    return datetime.combine(session_date, OPEN_UTC)


def settle(outcome, session_date: date) -> None:
    """A done OUTCOME finished at or after D's open is ``done_after_open``."""

    if (
        outcome.status == DONE
        and outcome.finished_at is not None
        and outcome.finished_at >= open_at(session_date)
    ):
        outcome.status = DONE_AFTER_OPEN


def done_reading(
    db: Session, session_date: date, prompt_version: str
) -> AiListReading | None:
    """The day's review that ended with an answer (before the open or after):
    once a day, as the champion's."""

    return db.scalar(
        select(AiListReading)
        .where(
            AiListReading.session_date == session_date,
            AiListReading.prompt_version == prompt_version,
            AiListReading.role == ROLE,
            AiListReading.status.in_((DONE, DONE_AFTER_OPEN)),
        )
        .order_by(AiListReading.sequence)
        .limit(1)
    )


def input_line(snapshot: Snapshot, chosen: Selection | None, base: Snapshot) -> str:
    """The ``--- quant_review input`` line."""

    symbols = ",".join(meta.symbol for meta in snapshot.stocks) or "none"
    pool = (
        "pool_run_id=none"
        if chosen is None
        else f"pool_run_id={chosen.run_id} pool_version={chosen.version}"
    )
    return (
        f"--- {ROLE} input session_date={snapshot.session_date.isoformat()}"
        f" list_date={snapshot.list_date.isoformat()} {pool}"
        f" stocks={len(snapshot.stocks)} symbols={symbols}"
        f" base_input_hash={base.hash} input_hash={snapshot.hash}"
    )
