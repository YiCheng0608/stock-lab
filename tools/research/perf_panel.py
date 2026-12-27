"""The performance panel: matured dates, samples, win rate, net expectancy,
excess, tail loss, drawdown, group coverage and why the winners were missed
(#1609, #1602 第二批 G).

docs/spec/perf_panel.md is the definition (#1609 決定 7886326985): a report,
not a page; the screen waits for #1669.  Read only (``mode=ro`` +
``query_only``) on a ``tools/ops/copy_db.py`` copy, refused as
``same_pool_compare.refusals`` (the production database, a WAL file, Taipei
21:30–23:30, a database without the AI lists, too little free memory).

The three source kinds stay apart, never in one average
(docs/spec/backtest_data.md 三種來源):

- ``ai`` 真實推送 (``live_push``): the champion's scheduled reading done with
  its snapshot before 08:45 (``backtest_baseline.live_push_days``), ranks
  1..5; inside it, the list dates by push state (``notify_sends``, #1671's
  rule: 實際推送／未推送／無發送紀錄).  A rerun (``done_after_push``) is
  counted, never traded.
- ``quant`` 歷史模擬 (``historical_sim``): the stored pool's market signals,
  the first five (``same_pool_compare.quant_names``); with ``--baseline``,
  #1604's long run (research DB, explore and used segments) copied as it is.
- ``model_rerun`` 新模型重跑: not run (#1608 Q3, #1695): the column is empty.
- ``review`` 量化加 AI 複核 (``quant_review``, #1686): kept, never pushed;
  its own column, never counted as a push.

Every group is traded by ``portfolio_research.simulate`` (T+1 open, the K-th
close, K accounts, 68.5 bps round trip) through ``same_pool_compare.curves``
against the same pool on the days it decided and TAIEX; excess, t and the
drawdown are on the portfolio's daily returns, so overlapping positions are
never independent samples.  A buy of a name the group still holds from an
earlier list date (``same_pool_compare.duplicate_holds``) is traded but is
not a new sample: win rate, expectancy and tail count the first one only.
A list date whose K-th session is past the copy's last is 未成熟: counted,
never in a statistic.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import portfolio_research as pr  # noqa: E402
import same_pool_compare as sp  # noqa: E402
from app import ai_list_trace as trace  # noqa: E402

VERSION = 1
DESIGN = "1609"
TOOL = "perf_panel"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1609#issuecomment-7886326985"
)
LIVE_PUSH, HISTORICAL_SIM, MODEL_RERUN = bb.LIVE_PUSH, bb.HISTORICAL_SIM, bb.MODEL_RERUN

# The columns, in the report's order: what each is and where it comes from.
GROUPS = ("ai", "quant", "review")
COLUMNS = {
    "ai": {"source_kind": LIVE_PUSH, "name": "真實推送"},
    "quant": {"source_kind": HISTORICAL_SIM, "name": "歷史模擬"},
    MODEL_RERUN: {"source_kind": MODEL_RERUN, "name": "新模型重跑"},
    "review": {"source_kind": LIVE_PUSH, "name": "量化加 AI 複核（只存檔、未推送）"},
}
MODEL_RERUN_TEXT = "不跑：模型可能已知道之後的走勢（#1608 Q3、#1695 修正第 5 點）"
KINDS = sp.KINDS
KIND_NAMES = sp.KIND_NAMES
TOP = sp.TOP

# The push of a live_push list: #1671's states and words (app.ai_list_trace);
# a live_push list is never its 補跑, those are done_after_push and not traded.
PUSHED, NOT_PUSHED, NO_RECORD = trace.PUSHED, trace.NOT_PUSHED, trace.NO_RECORD
PUSH_TEXT = {state: trace.PUSH_TEXT[state] for state in (PUSHED, NOT_PUSHED, NO_RECORD)}
RERUN = "done_after_push"

# 族群覆蓋 (listed, never judged): the official industries, the best
# COVERAGE_TOP by the equal-weight return from D's open to the K-th close of
# their members with both prices (MIN_GROUP_MEMBERS at least).  The theme
# table is retroactive before 2026-10-17 (INDUSTRY_CLASSIFICATION), not used.
GROUP_TYPE = "official_industry"
COVERAGE_TOP = 3
MIN_GROUP_MEMBERS = 3

# 漏選原因 (listed, never judged): the MISS_TOP best stocks of the window the
# group did not buy, the first reason that holds.
MISS_TOP = 10
MISS_REASONS = {
    "no_decision": "那天這組沒有決策",
    "limit_up_at_buy": "在名單裡，買進那根一字鎖漲停",
    # 0 in practice: the top 10 are tradable at D's open, and a listed name
    # tradable and not locked up is always bought; not 0 means the data and
    # the engine disagree (決定 7887136927).
    "not_tradable": "在名單裡，買進那根卻不能買（正常為 0，非 0 要查）",
    "not_liquid": "不在池的流動母體",
    "not_in_pool": "流動，但池沒選",
    "cut_by_rank": "在池裡，沒進名單（層級不是 5、名次 5 以外或 AI 沒選）",
}

# ai_list_scores, listed beside the AI column only: the scoring's own costs.
SCORE_REFERENCE = {
    "short": ("ai_short_score_v1", "t5"),
    "hold": ("ai_list_score_v1", "t20"),
}
SCORE_COSTS = (
    "買賣價各 5 bps 滑價，再扣 30 bps 來回成本（共 40 bps）；D 開盤買、T+N 收盤賣"
)

DEFINITIONS = {
    "version": VERSION,
    "engine": "portfolio_research.simulate via same_pool_compare.curves, "
    "each group paired with the same pool on the days it decided",
    "top": TOP,
    "holds": {kind: list(spec.holds) for kind, spec in KINDS.items()},
    "main": {kind: spec.main for kind, spec in KINDS.items()},
    "matured": "the K-th session after T (D = T+1 is the 1st) is in the copy",
    "independent": "matured list dates // K",
    "duplicate": "same_pool_compare.duplicate_holds: traded, not a new sample",
    "coverage": [GROUP_TYPE, COVERAGE_TOP, MIN_GROUP_MEMBERS],
    "misses": [MISS_TOP, list(MISS_REASONS)],
    "score_reference": SCORE_REFERENCE,
}


# --- the samples ------------------------------------------------------------------------


def duplicate_flags(positions: Sequence[Any]) -> list[bool]:
    """For each position: is it a buy of a name another account still held
    at that open?  The same rule as ``same_pool_compare.duplicate_holds``
    (which counts them): ``sum(flags) == duplicate_holds(positions)``."""

    flags = []
    for p in positions:
        found = False
        for other in positions:
            if other is p or other.instrument_id != p.instrument_id:
                continue
            if other.bought >= p.bought:
                continue
            still = other.sold is None or other.sold > p.bought
            if other.sold == p.bought and other.how == "close":
                still = True  # sold at that session's close: held at its open
            if still:
                found = True
                break
        flags.append(found)
    return flags


def first_only(variant: bb.Variant, positions: Sequence[Any]) -> bb.Variant:
    """``variant`` with the trades of the duplicate holds left out: the
    daily returns (the portfolio, as it was traded) stay whole."""

    flags = duplicate_flags(positions)
    trades = [trade for trade, dup in zip(variant.trades, flags) if not dup]
    return replace(variant, trades=trades)


def paid_only(
    variant: bb.Variant, positions: Sequence[Any]
) -> tuple[bb.Variant, list[Any]]:
    """``variant`` and its positions without the buys that had no cash
    (``portfolio_research.no_cash``): the two are paired by place, so both."""

    pairs = [
        (trade, p)
        for trade, p in zip(variant.trades, positions, strict=True)
        if not pr.no_cash(p)
    ]
    return replace(variant, trades=[t for t, _ in pairs]), [p for _, p in pairs]


def maturity(
    days: Sequence[sp.ListDay],
    group: str,
    sessions: Sequence[date],
    end: int,
    hold: int,
) -> dict[str, Any]:
    """The list dates ``group`` decided, matured (the K-th session is in the
    copy) or not; a list date not matured is counted, never in a statistic."""

    position = {day: k for k, day in enumerate(sessions)}
    matured, pending = [], []
    for item in days:
        names = item.names.get(group)
        at = position.get(item.day)
        if names is None or at is None:
            continue
        (matured if at + hold <= end else pending).append((item, at))
    out: dict[str, Any] = {
        "decided": len(matured) + len(pending),
        "matured": len(matured),
        "matured_picks": sum(len(item.names[group]) for item, _ in matured),
        "independent": len(matured) // hold,
        "immature": len(pending),
        "immature_picks": sum(len(item.names[group]) for item, _ in pending),
        "first_matured_date": sessions[matured[0][1] + hold].isoformat()
        if matured
        else None,
        "last_matured_date": sessions[matured[-1][1] + hold].isoformat()
        if matured
        else None,
    }
    if pending:
        item, at = pending[0]
        out["first_immature_list_date"] = item.day.isoformat()
        out["sessions_to_mature"] = at + hold - end
    return out


# --- the push of the AI's lists ----------------------------------------------------------


def push_states(db: Path, live: Mapping[tuple[str, str], Mapping[str, Any]]):
    """{(kind, list date): push state} of every live_push list, by #1671's
    ``app.ai_list_trace.push_of`` on ``notify_sends``: 實際推送, 未推送 or
    無發送紀錄 (a live_push list is the scheduler's run by 08:45, never 補跑).
    The messages of a list are those ``trace`` gives it: its own session date
    and kind (a later day's showing it is a stale list, not its push)."""

    from sqlalchemy import func, select

    from app.ai_list_trace import push_of
    from app.models import AiListReading, NotifySend

    ids = {
        int(entry["reading"]["id"]): key
        for key, entry in live.items()
        if entry.get("reading") is not None
    }
    out: dict[tuple[str, str], str] = {}
    if not ids:
        return out
    con = lib.connect_read_only(db)
    try:
        has_sends = "notify_sends" in bb._tables(con)
    finally:
        con.close()
    if not has_sends:
        # a copy from before alembic 0080: no record of any send (無資料)
        return dict.fromkeys(ids.values(), NO_RECORD)
    session, engine = bb.orm_session(db)
    try:
        readings = session.scalars(
            select(AiListReading).where(AiListReading.id.in_(ids))
        ).all()
        sends: dict[int, list[Any]] = {}
        for row in session.scalars(
            select(NotifySend)
            .where(NotifySend.reading_id.in_(ids))
            .order_by(NotifySend.id)
        ):
            sends.setdefault(row.reading_id, []).append(row)
        since = session.scalar(select(func.min(NotifySend.session_date)))
        for reading in readings:
            own = [
                row
                for row in sends.get(reading.id, [])
                if row.session_date == reading.session_date
                and row.kind == reading.list_kind
            ]
            out[ids[reading.id]] = push_of(reading, own, since)["state"]
    finally:
        session.close()
        engine.dispose()
    return out


def push_counts(
    days: Sequence[sp.ListDay],
    kind: str,
    live: Mapping[tuple[str, str], Mapping[str, Any]],
    states: Mapping[tuple[str, str], str],
) -> dict[str, Any]:
    """The AI column's list dates by push state, and the reruns (not traded).

    Every state ``push_of`` gave is a key: one beyond ``PUSH_TEXT`` (a
    ``rerun`` there would mean the two 08:45 rules disagree) is kept, never
    dropped, so the states add up to the list dates the AI decided."""

    counts = Counter()
    reruns = 0
    for item in days:
        key = (kind, item.day.isoformat())
        if item.names.get("ai") is not None:
            counts[states.get(key, NO_RECORD)] += 1
            continue
        entry = live.get(key)
        if entry is not None and RERUN in entry["statuses"]:
            reruns += 1
    return {
        **{state: counts.get(state, 0) for state in PUSH_TEXT},
        **{state: n for state, n in counts.items() if state not in PUSH_TEXT},
        "rerun_not_traded": reruns,
    }


# --- ai_list_scores, beside the AI column -----------------------------------------------


def score_reference(
    con, days: Sequence[sp.ListDay], kind: str, matured: set[date]
) -> dict[str, Any]:
    """The open_hold returns the scoring stored for the AI's ranks 1..5 of the
    matured list dates: its own costs (``SCORE_COSTS``), listed only."""

    version, horizon = SCORE_REFERENCE[kind]
    values: list[float] = []
    scored = 0
    for item in days:
        reading = item.readings.get("ai")
        if reading is None or item.day not in matured:
            continue
        for outcome, rank in con.execute(
            "select s.outcome_json, p.rank from ai_list_scores s "
            "join ai_list_picks p on p.id = s.pick_id "
            "where s.reading_id = ? and s.scope = 'stock' and s.horizon = ? "
            "and s.score_version = ?",
            (reading, horizon, version),
        ):
            if rank is None or rank > TOP:
                continue
            scored += 1
            data = json.loads(outcome) if isinstance(outcome, str) else outcome
            hold = (data or {}).get("open_hold") or {}
            if hold.get("status") == "comparable" and hold.get("return") is not None:
                values.append(float(hold["return"]))
    return {
        "score_version": version,
        "horizon": horizon,
        "costs": SCORE_COSTS,
        "scored": scored,
        "comparable": len(values),
        "mean": statistics.fmean(values) if values else None,
        "win_rate": sum(1 for v in values if v > 0) / len(values) if values else None,
    }


# --- coverage and misses ------------------------------------------------------------------


def memberships(con) -> list[tuple[int, str, str, str | None]]:
    """(instrument, official industry, valid_from, valid_to) of every member."""

    return [
        (int(iid), str(group), str(start)[:10], None if end is None else str(end)[:10])
        for iid, group, start, end in con.execute(
            "select m.instrument_id, m.group_id, m.valid_from, m.valid_to "
            "from group_memberships m join theme_groups g on g.id = m.group_id "
            "where g.group_type = ? and m.role = 'member'",
            (GROUP_TYPE,),
        )
    ]


def groups_on(members, day: date) -> dict[int, set[str]]:
    text = day.isoformat()
    out: dict[int, set[str]] = {}
    for iid, group, start, end in members:
        if start <= text and (end is None or end >= text):
            out.setdefault(iid, set()).add(group)
    return out


def window_returns(quote, universe: Sequence[int], buy: int, sell: int):
    """{instrument: D's open to the K-th close} (adjusted, before costs) of
    the names with a tradable bar on both sessions."""

    out = {}
    for iid in universe:
        first, last = quote(iid, buy), quote(iid, sell)
        if first is None or last is None or not (first.tradable and last.tradable):
            continue
        if first.open > 0 and last.close > 0:
            out[iid] = last.close / first.open - 1.0
    return out


def top_groups(
    returns: Mapping[int, float], groups: Mapping[int, set[str]]
) -> list[str]:
    """The ``COVERAGE_TOP`` official industries with the best equal-weight
    window return of at least ``MIN_GROUP_MEMBERS`` members."""

    by_group: dict[str, list[float]] = {}
    for iid, value in returns.items():
        for group in groups.get(iid, ()):
            by_group.setdefault(group, []).append(value)
    ranked = sorted(
        (
            (-statistics.fmean(values), group)
            for group, values in by_group.items()
            if len(values) >= MIN_GROUP_MEMBERS
        )
    )
    return [group for _mean, group in ranked[:COVERAGE_TOP]]


def miss_reason(
    iid: int,
    names: Sequence[int] | None,
    pool: Sequence[int] | None,
    liquid: set[int],
    buy_quote,
) -> str:
    """Why a top stock of the window was not bought: the first that holds."""

    if names is None:
        return "no_decision"
    if iid in names:
        if buy_quote is not None and buy_quote.tradable and buy_quote.locked_up:
            return "limit_up_at_buy"
        return "not_tradable"
    if iid not in liquid:
        return "not_liquid"
    if pool is None or iid not in pool:
        return "not_in_pool"
    return "cut_by_rank"


def liquid_universe(panel, at: int, kind: str) -> set[int]:
    """The pool's liquid universe on T (``backtest_baseline.rebuild_day``'s:
    the candidate pool's floor, the short pool's on top of it)."""

    from app import candidate_pool as cp
    from app import short_pool as shp

    config = cp.DEFAULT_CONFIG
    sessions = list(panel.sessions[: at + 1])
    if len(sessions) < config.liquidity_days:
        return set()
    liquid = bb.liquid_of(
        panel, sessions, config.liquidity_days, config.min_average_lots
    )
    if kind == "short":
        floor = shp.DEFAULT_SHORT_CONFIG.min_average_lots
        return {iid for iid, lots in liquid.items() if lots >= floor}
    return set(liquid)


def coverage_and_misses(
    market,
    days: Sequence[sp.ListDay],
    group: str,
    hold: int,
    end: int,
    bought: Mapping[date, set[int]],
    members,
    kind: str,
    cache: dict[tuple, Any],
    miss_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """族群覆蓋率 and 漏選原因 of one group and K on the matured list dates.

    ``cache`` keeps what the groups share: the pool's liquid universe of a
    list date (``(day, kind)``) and the window returns of a list date and K
    (``("returns", day, hold)``), the whole market once, not once a group."""

    panel = market.panel
    position = {day: k for k, day in enumerate(panel.sessions)}
    shares: list[float] = []
    any_days = 0
    reasons: Counter = Counter()
    for item in days:
        at = position.get(item.day)
        if at is None or at + hold > end:
            continue
        names = item.names.get(group)
        returned = ("returns", item.day, hold)
        if returned not in cache:
            universe = panel.listed.get(panel.sessions[at + 1]) or list(panel.series)
            cache[returned] = window_returns(market.quote, universe, at + 1, at + hold)
        returns = cache[returned]
        if names is not None:
            member_of = groups_on(members, item.day)
            tops = top_groups(returns, member_of)
            if tops:
                picked = set()
                for iid in names:
                    picked |= member_of.get(iid, set())
                hit = sum(1 for g in tops if g in picked)
                shares.append(hit / len(tops))
                any_days += 1 if hit else 0
        key = (item.day, kind)
        if key not in cache:
            cache[key] = liquid_universe(panel, at, kind)
        held = bought.get(item.day, set())
        best = sorted(returns.items(), key=lambda pair: (-pair[1], pair[0]))
        for rank, (iid, value) in enumerate(best[:MISS_TOP], start=1):
            if iid in held:
                continue
            reason = miss_reason(
                iid, names, item.pool, cache[key], market.quote(iid, at + 1)
            )
            reasons[reason] += 1
            exchange, symbol, _name = panel.symbols.get(iid, ("", "", ""))
            miss_rows.append(
                {
                    "kind": kind,
                    "hold": hold,
                    "group": group,
                    "source_kind": COLUMNS[group]["source_kind"],
                    "list_date": item.day.isoformat(),
                    "window_rank": rank,
                    "exchange": exchange,
                    "symbol": symbol,
                    "window_return": round(value, 6),
                    "reason": reason,
                }
            )
    total = sum(reasons.values())
    return {
        "coverage": {
            "group_type": GROUP_TYPE,
            "top": COVERAGE_TOP,
            "list_dates": len(shares),
            "mean_share": statistics.fmean(shares) if shares else None,
            "any_share": any_days / len(shares) if shares else None,
        },
        "misses": {
            "top": MISS_TOP,
            "total": total,
            "reasons": {name: reasons.get(name, 0) for name in MISS_REASONS},
            "shares": {
                name: reasons.get(name, 0) / total if total else None
                for name in MISS_REASONS
            },
        },
    }


# --- one column ---------------------------------------------------------------------------


def column(
    market,
    quote,
    ended,
    days: Sequence[sp.ListDay],
    group: str,
    hold: int,
    end: int,
    regimes_at: Mapping[date, str],
    kind: str,
    members,
    cache,
    trade_rows: list[dict[str, Any]],
    miss_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """One group's column of one list kind and K.

    The curve starts on the group's first list date with a decision (#1686's
    review began later than the stored pools): the days before it are not
    its cash.  After it, a day without a decision holds cash, as it happened
    (#1608 照實際), and its misses are ``no_decision``."""

    first = next(
        (k for k, item in enumerate(days) if item.names.get(group) is not None),
        len(days),
    )
    days = list(days[first:])
    sessions = list(market.panel.sessions)
    out: dict[str, Any] = {
        "source_kind": COLUMNS[group]["source_kind"],
        "first_decided_list_date": days[0].day.isoformat() if days else None,
        "samples": maturity(days, group, sessions, end, hold),
    }
    curve = sp.curves(
        market, quote, ended, days, hold, end, regimes_at, (group,), (group,), kind
    )
    if curve is None or not curve.kept:
        out["matured"] = False
        return out
    # A buy without cash is not a buy (#1934): out before the duplicates are
    # flagged, so it is never a name's first buy.
    whole, positions = paid_only(curve.variants[group], curve.positions[group])
    flags = duplicate_flags(positions)
    variant = first_only(whole, positions)
    everyone, _ = paid_only(curve.variants["pool"], curve.positions["pool"])
    empty = [p for p in curve.positions[group] if pr.no_cash(p)]
    marks = {"taiex": curve.taiex, "pool": curve.variants["pool"].returns}
    rows = list(range(len(curve.dates)))
    block = bb.evaluate_block(variant, rows, marks)
    block["daily_mean"] = statistics.fmean(variant.returns) if variant.returns else None
    out.update(
        matured=True,
        first_session=curve.dates[0].isoformat(),
        last_session=curve.dates[-1].isoformat(),
        block=block,
        pool=bb.evaluate_block(everyone, rows, {"taiex": curve.taiex}),
        counts={
            "bought": len(positions),
            "duplicate_holds": sum(flags),
            "limit_up": curve.variants[group].counts.get("limit_up", 0),
            "not_tradable": curve.variants[group].counts.get("not_tradable", 0),
            "gone_before_buy": curve.variants[group].counts.get("gone_before_buy", 0),
            "delayed_sales": sum(1 for p in positions if p.how == "delayed"),
            **(
                {"no_cash": len(empty), "no_cash_days": len({p.bought for p in empty})}
                if empty
                else {}
            ),
        },
    )
    # The misses' reasons read every buy of the engine: a listed name without
    # cash taken out here would be told ``not_tradable``.
    bought: dict[date, set[int]] = {}
    for p in curve.positions[group]:
        bought.setdefault(sessions[p.bought - 1], set()).add(p.instrument_id)
    for p, dup in zip(positions, flags):
        list_date = sessions[p.bought - 1]
        exchange, symbol, _name = market.panel.symbols.get(
            p.instrument_id, ("", "", "")
        )
        trade_rows.append(
            {
                "kind": kind,
                "hold": hold,
                "group": group,
                "source_kind": COLUMNS[group]["source_kind"],
                "list_date": list_date.isoformat(),
                "exchange": exchange,
                "symbol": symbol,
                "buy_date": sessions[p.bought].isoformat(),
                "sell_date": "" if p.sold is None else sessions[p.sold].isoformat(),
                "state": p.how or "unsold",
                "return": pr.paid_return(p),
                "duplicate_hold": dup,
            }
        )
    out.update(
        coverage_and_misses(
            market, days, group, hold, end, bought, members, kind, cache,
            miss_rows,
        )
    )  # fmt: skip
    return out


# --- #1604's long run, copied --------------------------------------------------------------


def baseline_problem(path: Path) -> str | None:
    """Why ``--baseline`` cannot be read, checked before the long run."""

    if not path.is_file():
        return f"{path} is not a file"
    try:
        tables = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        return f"{path} is not #1604's tables.json: {error}"
    if not isinstance(tables, dict) or not isinstance(tables.get("segments"), dict):
        return f"{path} is not #1604's tables.json: no segments"
    return None


def baseline_columns(path: Path) -> dict[str, Any]:
    """#1604's ``tables.json`` (research DB): the top 5 of each pool and K in
    the explore and used segments, as written (its per-trade figures keep the
    duplicate holds: #1604's own definition, not recomputed here)."""

    raw = path.read_bytes()
    tables = json.loads(raw)
    out: dict[str, Any] = {
        "file": str(path),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "design": tables.get("design"),
        "copy": tables.get("copy"),
        "note": "#1604 的每筆含重複持有（它的口徑），本面板只抄、不重算",
        "segments": {},
    }
    for key, segment in (tables.get("segments") or {}).items():
        variants = segment.get("variants") or {}
        entry = {
            "name": segment.get("name"),
            "first_list_date": segment.get("first_list_date"),
            "last_list_date": segment.get("last_list_date"),
            "variants": {},
        }
        for kind, spec in KINDS.items():
            for hold in spec.holds:
                found = variants.get(f"{spec.pool}:K{hold}:top5")
                if found is None:
                    continue
                entry["variants"][f"{kind}:K{hold}"] = {
                    "list_dates": found.get("list_dates"),
                    "block": found.get("all"),
                }
        out["segments"][key] = entry
    return out


# --- the run ---------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    baseline: Path | None = None,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    con = lib.connect_read_only(db)
    try:
        first_pool = con.execute(
            "select min(trading_date) from candidate_pool_runs where phase = 'evening'"
        ).fetchone()[0]
    finally:
        con.close()
    if first_pool is None:
        raise SystemExit("no stored pool in the copy")
    start = min(date.fromisoformat(str(first_pool)[:10]), sp.RESERVE_FIRST)
    market = pr.load_market(
        db,
        start - timedelta(days=sp.LOAD_DAYS),
        out / "raw",
        capital_reduction=sp.CAPITAL_REDUCTION,
    )
    panel = market.panel
    sessions = list(panel.sessions)
    taiex_days = [day for day in sessions if day in panel.index_close]
    end = len(sessions) - 1
    con = lib.connect_read_only(db)
    try:
        statuses = dict(con.execute("select id, status from instruments"))
        live = bb.live_push_days(con)
        states = push_states(db, live)
        members = memberships(con)
        days_by_kind = {
            kind: sp.list_days(con, kind, taiex_days, sessions[-1])[0] for kind in KINDS
        }
        progress(f"list dates: { {k: len(v) for k, v in days_by_kind.items()} }")
        ended = bb.last_bars(panel, statuses)
        quote = bb.exit_quote(market, ended)
        regimes_at = bb.regimes_by_day(panel)
        cache: dict[tuple, Any] = {}
        trade_rows: list[dict[str, Any]] = []
        miss_rows: list[dict[str, Any]] = []
        kinds_out: dict[str, Any] = {}
        for kind, spec in KINDS.items():
            days = days_by_kind[kind]
            entry: dict[str, Any] = {
                "name": KIND_NAMES[kind],
                "main": spec.main,
                "list_dates": len(days),
                "first_list_date": days[0].day.isoformat() if days else None,
                "last_list_date": days[-1].day.isoformat() if days else None,
                "decisions": {group: sp.day_counts(days, group) for group in GROUPS},
                "push": push_counts(days, kind, live, states),
                "holds": {},
            }
            for hold in spec.holds:
                columns: dict[str, Any] = {}
                for group in GROUPS:
                    columns[group] = column(
                        market, quote, ended, days, group, hold, end, regimes_at,
                        kind, members, cache, trade_rows, miss_rows,
                    )  # fmt: skip
                columns[MODEL_RERUN] = {
                    "source_kind": MODEL_RERUN,
                    "status": "not_run",
                    "text": MODEL_RERUN_TEXT,
                }
                position = {day: k for k, day in enumerate(sessions)}
                matured = {
                    item.day
                    for item in days
                    if item.day in position and position[item.day] + hold <= end
                }
                if hold == spec.main:
                    columns["ai"]["score_reference"] = score_reference(
                        con, days, kind, matured
                    )
                entry["holds"][str(hold)] = columns
                progress(f"{kind} K={hold}: {time.monotonic() - started:.1f}s")
            kinds_out[kind] = entry
    finally:
        con.close()
    result = {
        "version": VERSION,
        "design": DESIGN,
        "tool": TOOL,
        "decision": DECISION,
        "command": command,
        "copy": pr.copy_facts(db),
        "costs": sp.round_trip_bps(),
        "definitions": DEFINITIONS,
        "columns": COLUMNS,
        "kinds": kinds_out,
        "baseline_1604": None if baseline is None else baseline_columns(baseline),
    }
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    peak = lib._load("backtest_research").peak_memory_gb()
    result["peak_memory_gb"] = None if peak is None else round(peak, 2)
    write_outputs(out, result, trade_rows, miss_rows)
    return result


# --- output ------------------------------------------------------------------------------------

TRADE_FIELDS = [
    "kind", "hold", "group", "source_kind", "list_date", "exchange", "symbol",
    "buy_date", "sell_date", "state", "return", "duplicate_hold",
]  # fmt: skip
MISS_FIELDS = [
    "kind", "hold", "group", "source_kind", "list_date", "window_rank",
    "exchange", "symbol", "window_return", "reason",
]  # fmt: skip


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _bps(value: float | None) -> str:
    return "—" if value is None else f"{value * 10_000:.1f}"


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _versus(block: Mapping[str, Any], name: str) -> str:
    found = block.get(f"vs_{name}") or {}
    if not found.get("days"):
        return "—"
    return f"{_pct(found.get('excess'))}（日均 {_bps(found.get('daily_mean'))} bps，t {_num(found.get('t'))}）"


def _column_rows(columns: Mapping[str, Any]) -> list[str]:
    """One row per metric, one column per source kind."""

    order = ("ai", "quant", MODEL_RERUN, "review")
    head = "| 指標 | " + " | ".join(COLUMNS[key]["name"] for key in order) + " |"
    lines = [head, "| --- |" + " --- |" * len(order)]

    def cell(key: str, get: Callable[[Mapping[str, Any]], str]) -> str:
        data = columns.get(key) or {}
        if key == MODEL_RERUN:
            return "不跑"
        if not data.get("matured"):
            samples = data.get("samples") or {}
            if get is _samples:
                return _samples(data)
            if samples.get("immature"):
                return "未成熟"
            return "—"
        return get(data)

    def row(label: str, get: Callable[[Mapping[str, Any]], str]) -> None:
        lines.append(f"| {label} | " + " | ".join(cell(k, get) for k in order) + " |")

    row("樣本", _samples)
    row("勝率", lambda d: _pct(d["block"].get("win_rate"), 1))
    row("淨期望（每筆）", lambda d: _pct(d["block"].get("expectancy")))
    row(
        "尾損 p05／最差 5% 平均／最差",
        lambda d: (
            f"{_pct(d['block'].get('tail_p05'))}／{_pct(d['block'].get('tail_mean'))}"
            f"／{_pct(d['block'].get('worst'))}"
        ),
    )
    row("對加權指數", lambda d: _versus(d["block"], "taiex"))
    row("對同池全部", lambda d: _versus(d["block"], "pool"))
    row(
        "組合報酬／最大回撤",
        lambda d: f"{_pct(d['block'].get('return'))}／{_pct(d['block'].get('max_drawdown'))}",
    )
    row("族群覆蓋（前 3 產業）", _coverage)
    row("漏選原因（前 10 名）", _misses)
    return lines


def _samples(data: Mapping[str, Any]) -> str:
    s = data.get("samples") or {}
    text = (
        f"名單日 {s.get('decided', 0)}，成熟 {s.get('matured', 0)}"
        f"（{s.get('matured_picks', 0)} 檔），獨立 {s.get('independent', 0)}"
    )
    if s.get("immature"):
        text += f"，未成熟 {s['immature']}（{s['immature_picks']} 檔，最早還差 {s['sessions_to_mature']} 個交易日）"
    counts = data.get("counts") or {}
    if counts.get("duplicate_holds"):
        text += f"，重複持有 {counts['duplicate_holds']} 筆不計"
    if counts.get("no_cash"):
        text += f"，子帳戶沒有現金 {counts['no_cash']} 筆不算買進"
    return text


def _coverage(data: Mapping[str, Any]) -> str:
    c = data.get("coverage") or {}
    if not c.get("list_dates"):
        return "—"
    return f"{_pct(c.get('mean_share'), 0)}（至少一個 {_pct(c.get('any_share'), 0)}，{c['list_dates']} 天）"


def _misses(data: Mapping[str, Any]) -> str:
    m = data.get("misses") or {}
    if not m.get("total"):
        return "—"
    parts = [
        f"{name} {count}"
        for name, count in sorted(
            m["reasons"].items(), key=lambda pair: (-pair[1], pair[0])
        )
        if count
    ]
    return f"{m['total']} 筆：" + "、".join(parts)


def markdown(result: Mapping[str, Any]) -> str:
    copy = result.get("copy") or {}
    costs = result.get("costs") or {}
    lines = [
        "# 績效面板（#1609）",
        "",
        f"- 副本：最新交易日 {copy.get('latest')}，alembic `{copy.get('alembic')}`",
        f"- 成本：來回 {costs.get('total_bps')} bps（手續費與稅 {costs.get('fee_and_tax_bps')}，滑價 {costs.get('slippage_bps')}）",
        "- 三種來源分欄、不混成一個平均；複核只存檔、未推送，不算真實推送。",
        "- 未成熟（第 K 根還沒到）的名單日只計數；重複持有照買、不當新樣本；族群覆蓋與漏選原因只列不判。",
        f"- 口徑：`docs/spec/perf_panel.md`；決定 {result.get('decision')}",
        "",
    ]
    for kind, entry in (result.get("kinds") or {}).items():
        push = entry.get("push") or {}
        lines += [
            f"## {entry['name']}",
            "",
            f"名單日 {entry.get('first_list_date')}～{entry.get('last_list_date')}，共 {entry.get('list_dates')} 天。"
            f"真實推送的名單日：{PUSH_TEXT[PUSHED]} {push.get(PUSHED, 0)}、"
            f"{PUSH_TEXT[NOT_PUSHED]} {push.get(NOT_PUSHED, 0)}、"
            f"{PUSH_TEXT[NO_RECORD]} {push.get(NO_RECORD, 0)}；"
            f"補跑（推送後才完成，不算）{push.get('rerun_not_traded', 0)}"
            + "".join(
                f"、{state} {n}"
                for state, n in push.items()
                if state not in PUSH_TEXT and state != "rerun_not_traded"
            )
            + "。",
            "",
            "沒有決策的名單日（依原因）："
            + "；".join(
                f"{COLUMNS[group]['name']} "
                + (
                    "、".join(
                        f"`{reason}` {n}"
                        for reason, n in (data.get("no_decision") or {}).items()
                    )
                    or "無"
                )
                for group, data in (entry.get("decisions") or {}).items()
            )
            + "。",
            "",
        ]
        holds = entry.get("holds") or {}
        order = [str(entry["main"])] + [k for k in holds if k != str(entry["main"])]
        for hold in order:
            columns = holds.get(hold)
            if columns is None:
                continue
            main = "（主看）" if hold == str(entry["main"]) else ""
            lines += [f"### K＝{hold}{main}", "", *_column_rows(columns), ""]
            ref = (columns.get("ai") or {}).get("score_reference")
            if ref:
                lines += [
                    f"對照（不同成本口徑）：`ai_list_scores` `{ref['score_version']}` "
                    f"{ref['horizon']} 的 open_hold，可比 {ref['comparable']}／{ref['scored']} 筆，"
                    f"平均 {_pct(ref.get('mean'))}、勝率 {_pct(ref.get('win_rate'), 1)}；{ref['costs']}。",
                    "",
                ]
    base = result.get("baseline_1604")
    if base:
        lines += [
            "## 歷史模擬的長期結果（#1604，研究 DB，只抄）",
            "",
            f"`{base['file']}` sha256 `{base['sha256']}`；{base['note']}。",
            "",
            "| 段 | 名單 | K | 名單日 | 勝率 | 淨期望 | 尾損 p05 | 對加權指數 | 對同池 | 最大回撤 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for segment in base["segments"].values():
            for key, found in segment["variants"].items():
                kind, hold = key.split(":")
                block = found.get("block") or {}
                lines.append(
                    f"| {segment.get('name')} | {KIND_NAMES[kind]} | {hold[1:]} | "
                    f"{found.get('list_dates')} | {_pct(block.get('win_rate'), 1)} | "
                    f"{_pct(block.get('expectancy'))} | {_pct(block.get('tail_p05'))} | "
                    f"{_versus(block, 'taiex')} | {_versus(block, 'pool')} | "
                    f"{_pct(block.get('max_drawdown'))} |"
                )
        lines.append("")
    lines += [
        "漏選原因代碼："
        + "；".join(f"`{k}` {v}" for k, v in MISS_REASONS.items())
        + "。",
        "",
        f"耗時 {result.get('elapsed_seconds')} 秒，峰值 {result.get('peak_memory_gb')} GB；命令 `{result.get('command')}`",
        "",
    ]
    return "\n".join(lines)


def write_outputs(out: Path, result, trade_rows, miss_rows) -> None:
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    for name, fields, rows in (
        ("trades.csv", TRADE_FIELDS, trade_rows),
        ("misses.csv", MISS_FIELDS, miss_rows),
    ):
        with (out / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="perf_panel.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a copy_db.py production copy")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--baseline",
        help="#1604's tables.json (research DB), copied into the 歷史模擬 column",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=bb.MIN_FREE_GB,
        help="refuse under this MemAvailable (GiB; default docs/ops/platform/macos.md)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = sp.refusals(db, args.min_free_gb)
    baseline = None if args.baseline is None else Path(args.baseline)
    if baseline is not None:
        problem = baseline_problem(baseline)
        if problem:
            problems.append(problem)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    result = run(
        db,
        Path(args.out),
        baseline,
        command="python tools/research/perf_panel.py " + " ".join(argv),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(
        json.dumps(
            {
                "out": str(Path(args.out).resolve()),
                "elapsed_seconds": result["elapsed_seconds"],
                "peak_memory_gb": result["peak_memory_gb"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
