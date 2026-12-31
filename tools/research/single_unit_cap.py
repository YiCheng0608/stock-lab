"""The swing zone with at most one unit of a stock in hand: a name listed in the
last 19 list dates is skipped and the next rank moves up (#1997, #1314 item 168).

只列不判: both segments have been looked at many times, so nothing here is
out-of-sample evidence.  Nothing is registered, and there is no option for a
segment, a pool, a hold or a number of units.  Which number leads to which row
was written in the issue before any return was read (``place``).

- **As it is**: the candidate pool's first ``TOP``, held ``HOLD`` sessions,
  which must be #1697's cell.
- **Capped**: the first ``TOP`` in rank order that the capped list itself did
  not hold on the ``HOLD`` − 1 list dates before; only when the whole pool was
  held do the held ones follow, in rank order.  Each segment starts empty.
  "In hand" is read off the list, bought or not (``singlecap-20261231``).
- A name whose last bar is before the buy is replaced by the next of the same
  order, as the engine already does for the list as it is; the list of that
  date, and so what counts as in hand, stays the one written that evening.

The engine, the fills, the costs and the intervals are imported
(``forward_watch._simulated``, ``hold_grid``, ``zone_history``,
``rank_ablation.interval``).  Each segment is loaded alone, from its first list
date to its last session: no bar of another segment is read.

``--check`` stops after the reconciliation: the lists against
``singlecap-20261231``, the list as it is against #1697 and #1993.  It writes
counts of names and no return.  The whole run does the same first, both
segments, before a capped list is traded; any difference stops it.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import statistics
import sys
import time
from collections import Counter, deque
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import forward_watch as fw  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402
import zone_history as zh  # noqa: E402

VERSION = 1
DESIGN = "1997"
TOOL = "single_unit_cap"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
DECISION = _ISSUE + "1314#issuecomment-8256210542"
LABEL = mb.LABEL
CODE = "TZW"  # forward_watch's row of the swing zone
TOP, HOLD = fw.zone_sizing(CODE)["top"], fw.zone_sizing(CODE)["hold"]  # 5, 20
SEGMENTS = mb.SEGMENTS
_USED = next(s for s in bb.SEGMENTS if s.key == "used")
# The first list date and the last session: nothing outside is read.
SPANS = {
    "explore": (bb.FIRST_T, next(s.last for s in bb.SEGMENTS if s.key == "explore")),
    "used": (_USED.first, _USED.last),
}
ARMS = ("now", "cap")
BLOCKS = {"main": 20, "wide": mg.WIDE_BLOCK}  # both decide, as the issue says
LISTED_BLOCK = mg.block_length(HOLD)  # 40, #1905's own at K = 20: listed only
BOUND = mg.MEANINGFUL / HOLD  # 0.017 percentage points a day
CALMER = 0.05  # the daily deviation lower by this share, 5 % exactly included
POOL_GAP = fw.TZ_DRAWDOWN_LIMIT  # 5 points deeper than the pool, exactly: too deep
GRID_FILE = zh.GRID_FILE
RISK = "1314/singlecap-20261231"
RISK_FILES = ("single.py", "single-explore.txt", "single-used.txt")
WINDOWS_FILE = "out/run1/tables.json"  # of evidence/1993
PLACES = {
    1: "第 1 列：不做，限制會讓報酬變差",
    2: "第 2 列：統籌在 #1 提案，由使用者決定",
    3: "第 3 列：波段區不動",
}
POINTS = {
    "not_deeper": "限制後的最大回撤不比現行深",
    "near_pool": "限制後比同池深不到 5 個百分點",
    "calmer": "每日報酬的標準差低 5% 以上",
    "not_worse": "每日報酬差的平均 ≥ −0.017 個百分點",
}
NOTES = (
    "兩段都看過很多次，結果不能當成策略有效的證據，也不能拿來挑參數。",
    "差＝限制後 − 現行：正數是限制後比較好。",
    "區間含 0 是分不出來，不等於兩份名單一樣好。",
)


class CapError(Exception):
    """The run does not hold what the issue promises."""


# --- the two lists -----------------------------------------------------------------------


@dataclass
class ListDay:
    """One list date: the pool in rank order and the order each arm buys in;
    an arm's list is the first ``TOP`` of its order."""

    day: date
    pool: list[int]
    order: dict[str, list[int]]
    filled: int  # places the capped list had to give to a held name

    def names(self, arm: str) -> list[int]:
        return self.order[arm][:TOP]


def capped(pools: Sequence[Sequence[int]]) -> list[tuple[list[int], int]]:
    """Per list date the capped order of the pool and the places filled with a
    name in hand: listed by this rule on one of the ``HOLD`` − 1 dates before."""

    recent: deque[list[int]] = deque(maxlen=HOLD - 1)
    out = []
    for pool in pools:
        held = set().union(*recent)
        free = [name for name in pool if name not in held]
        order = free + [name for name in pool if name in held]
        out.append((order, max(0, min(TOP, len(pool)) - len(free))))
        recent.append(order[:TOP])
    return out


def days_of(rows: Sequence[Sequence[Any]], segment: str) -> list[ListDay]:
    """#1842's stored rows (day, short ids, candidate ids) of one segment."""

    first, last = SPANS[segment]
    parsed = [date.fromisoformat(row[0]) for row in rows]
    if parsed != sorted(set(parsed)):
        raise CapError(f"{segment}: the list dates are not in order")
    if parsed[0] != first or parsed[-1] > last:
        raise CapError(f"{segment}: {parsed[0]}～{parsed[-1]} is not the segment")
    pools = [list(row[2]) for row in rows]
    for day, pool in zip(parsed, pools):
        if not pool or len(set(pool)) != len(pool):
            raise CapError(f"{day}: an empty pool or a name twice in it")
    return [
        ListDay(day, pool, {"now": pool, "cap": order}, filled)
        for day, pool, (order, filled) in zip(parsed, pools, capped(pools))
    ]


def list_facts(days: Sequence[ListDay]) -> dict[str, Any]:
    """Names only: what the cap changes on the lists."""

    ranks = [d.pool.index(name) + 1 for d in days for name in d.names("cap")]
    swapped = sum(name not in d.names("cap") for d in days for name in d.names("now"))
    return {
        "list_dates": len(days),
        "first_list_date": days[0].day.isoformat(),
        "last_list_date": days[-1].day.isoformat(),
        "swapped": swapped,
        "places": TOP * len(days),
        "median_rank": statistics.median(ranks),
        "deepest_rank": max(ranks),
        "filled_dates": sum(d.filled > 0 for d in days),
    }


def against_risk(facts: Mapping[str, Any], text: str) -> str:
    """The line of ``single.py``'s own output the lists must give back."""

    line = (
        f"換掉的名額 {100 * facts['swapped'] / facts['places']:.1f}%；買進名次 中位 "
        f"{facts['median_rank']}、最大 {facts['deepest_rank']}；"
        f"整池都買過的日子 {facts['filled_dates']}"
    )
    head = f"名單日 {facts['list_dates']}（{facts['first_list_date']}～"
    if not any(part.endswith(line) for part in text.splitlines()) or head not in text:
        raise CapError(f"the capped lists are not single.py's: {line}")
    return line


def replaced(
    days: Sequence[ListDay],
    position: Mapping[date, int],
    ended: Mapping[int, tuple[int, float]],
) -> dict[str, dict[str, int]]:
    """Per arm: the names gone before their buy, the ones the engine takes in
    their place, and of those the ones the capped list names again within the
    ``HOLD`` − 1 list dates after."""

    out = {}
    for arm in ARMS:
        gone = moved = again = 0
        for at, d in enumerate(days):
            names, missed = hg.due_names(d.order[arm], position[d.day] + 1, ended, TOP)
            gone += missed
            mine = [name for name in names if name not in d.names(arm)]
            moved += len(mine)
            later = [n for x in days[at + 1 : at + HOLD] for n in x.names(arm)]
            again += sum(name in later for name in mine)
        out[arm] = {"gone_before_buy": gone, "moved_up": moved, "listed_again": again}
    return out


# --- the trades ----------------------------------------------------------------------------


@dataclass
class Traded:
    """One arm over one span of list dates."""

    dates: list[date]
    returns: dict[str, list[float | None]]  # list, pool, taiex: daily
    positions: list[Any]
    listed: dict[int, list[int]]  # buy session: the names the engine reaches
    block: dict[str, Any]


def due_days(
    days: Sequence[ListDay], position: Mapping[date, int], end: int
) -> list[ListDay]:
    return [d for d in days if position[d.day] + HOLD <= end]


def trade(
    market,
    days: Sequence[ListDay],
    arm: str,
    ended: Mapping[int, tuple[int, float]],
    quote: Callable,
    end: int,
) -> Traded:
    """The arm's list and the whole pool, from cash until the last buy is due,
    in ``forward_watch``'s simulation of the swing zone."""

    panel = market.panel
    position = zh.positions_of(panel)
    first, last = position[days[0].day] + 1, position[days[-1].day] + HOLD
    if last > end:
        raise CapError(f"{days[-1].day} is not due by session {end}")

    def tradable(names: Callable[[ListDay], list[int]]):
        lists = {position[d.day] + 1: names(d) for d in days}
        return bb.tradable_picks(lists, ended, Counter())

    planned = SimpleNamespace(
        picks=tradable(lambda d: d.order[arm]),
        population=tradable(lambda d: d.pool),
        rows=[],
        coverage={},
    )
    run = fw._simulated(
        {"panel": panel}, CODE, fw.zone_sizing(CODE), planned, quote, first, last
    )
    mine, pool = run["returns"]
    counts, everyone = run["counts"][CODE], run["counts"][fw.POPULATION]
    trades = zh.trades_of(run["positions"])

    def gone(names: Callable[[ListDay], list[int]], top: int | None) -> int:
        return sum(
            hg.due_names(names(d), position[d.day] + 1, ended, top)[1] for d in days
        )

    fills = hg.fills(
        counts,
        gone(lambda d: d.order[arm], TOP),
        run["positions"],
        trades["duplicates"],
    )
    fills["no_cash"] = counts.get("no_cash", 0)
    fills["unsold"] = counts.get("unsold", 0)
    pool_gone = gone(lambda d: d.pool, None)
    drawdown, pool_drawdown = pr.max_drawdown(mine), pr.max_drawdown(pool)
    block = {
        "arm": arm,
        **zh.span_block(days),
        "first_session": panel.sessions[first].isoformat(),
        "last_session": panel.sessions[last].isoformat(),
        "days": len(mine),
        "independent": len(days) // HOLD,
        "fills": fills,
        "trades": trades,
        "return": ec.compounded(mine),
        "daily_mean": statistics.fmean(mine),
        "daily_stdev": statistics.stdev(mine),
        "max_drawdown": drawdown,
        "invested": statistics.fmean(run["invested"][0]),
        "less_pool": bb.excess_block(mine, pool),
        "less_taiex": bb.excess_block(mine, run["taiex"]),
        "pool": {
            "return": ec.compounded(pool),
            "daily_mean": statistics.fmean(pool),
            "daily_stdev": statistics.stdev(pool),
            "max_drawdown": pool_drawdown,
            "less_taiex": bb.excess_block(pool, run["taiex"]),
            "bought": everyone["bought"],
            "limit_up": everyone.get("limit_up", 0),
            "not_tradable": everyone.get("not_tradable", 0),
            "gone_before_buy": pool_gone,
        },
    }
    return Traded(
        run["dates"],
        {"list": mine, "pool": pool, "taiex": run["taiex"]},
        run["positions"],
        {s: names[:TOP] for s, names in planned.picks.items()},
        block,
    )


def same(pairs: Mapping[str, tuple[Any, Any]], whose: str) -> list[str]:
    """Refuses any pair that differs; a float to 1e-9 of itself, as
    ``zone_history.against_1697``: the bars are adjusted from the segment's own
    last session, not from the copy's."""

    for key, (mine, theirs) in pairs.items():
        close = (
            isinstance(mine, float)
            and isinstance(theirs, float)
            and math.isclose(mine, theirs, rel_tol=1e-9)
        )
        if mine != theirs and not close:
            raise CapError(f"{whose} {key} is {theirs}, not {mine}")
    return sorted(pairs)


def against_1697(block: Mapping[str, Any], cell: Mapping[str, Any]) -> list[str]:
    """The list as it is over the whole segment is #1697's cell, unrounded: the
    dates, fills, trades (first buys), curve and excess, and the pool's."""

    top, pool, mine = cell["top5"], cell["pool"], block["pool"]
    first = block["trades"]["first_only"]
    pairs = {
        **{
            key: (block[key], top[key])
            for key in ("first_list_date", "last_list_date", "list_dates",
                        "first_session", "last_session")
        },
        "independent": (block["independent"], top["samples"]["independent"]),
        **{key: (block["fills"][key], value) for key, value in top["fills"].items()},
        **{
            key: (first[key], top["all"][key])
            for key in ("trades", "win_rate", "expectancy", "tail_p05", "tail_mean",
                        "worst")
        },
        **{
            key: (block[key], top["all"][key])
            for key in ("days", "return", "daily_mean", "max_drawdown")
        },
        **{
            f"{name}.{key}": (block[name][key], top["all"][theirs][key])
            for name, theirs in (("less_pool", "vs_pool"), ("less_taiex", "vs_taiex"))
            for key in ("days", "excess", "daily_mean", "t")
        },
        **{
            f"pool.{key}": (mine[key], pool["all"][key])
            for key in ("return", "daily_mean", "max_drawdown")
        },
        "pool.t": (mine["less_taiex"]["t"], pool["all"]["vs_taiex"]["t"]),
        **{
            f"pool.{key}": (mine[key], pool["fills"][key])
            for key in ("bought", "limit_up", "not_tradable", "gone_before_buy")
        },
    }  # fmt: skip
    return same(pairs, "#1697's")


def against_1993(
    blocks: Sequence[Mapping[str, Any]], stored: Sequence[Mapping[str, Any]]
) -> list[str]:
    """The list as it is in the windows of the used segment is #1993's."""

    if len(blocks) != len(stored):
        raise CapError(f"{len(blocks)} windows, #1993 has {len(stored)}")
    pairs = {}
    for n, (mine, theirs) in enumerate(zip(blocks, stored), start=1):
        for key in ("first_list_date", "last_list_date", "list_dates", "return",
                    "max_drawdown"):  # fmt: skip
            pairs[f"window {n} {key}"] = (mine[key], theirs[key])
        for key in ("trades", "win_rate", "expectancy"):
            pairs[f"window {n} {key}"] = (
                mine["trades"]["all"][key], theirs["trades"]["all"][key],
            )  # fmt: skip
        pairs[f"window {n} pool"] = (
            mine["pool"]["max_drawdown"], theirs["pool_max_drawdown"],
        )  # fmt: skip
    same(pairs, "#1993's")
    return [f"{len(blocks)} windows"]


def swaps(now: Traded, cap: Traded, quote: Callable) -> dict[str, Any]:
    """The names the cap takes out and the ones that move up, each side read
    from its own list's trades: counts and means only."""

    out = {}
    for side, mine, other in (("out", now, cap), ("in", cap, now)):
        paid = {(p.bought, p.instrument_id): pr.paid_return(p) for p in mine.positions}
        listed = [
            (s, name)
            for s, names in mine.listed.items()
            for name in names
            if name not in other.listed[s]
        ]
        nets = [paid[key] for key in listed if paid.get(key) is not None]
        why: Counter = Counter()
        for s, name in listed:
            if (s, name) not in paid:
                q = quote(name, s)
                blocked = q is None or not q.tradable
                why["not_tradable" if blocked
                    else "limit_up" if q.locked_up else "no_cash"] += 1  # fmt: skip
        out[side] = {
            "listed": len(listed),
            "bought": sum(key in paid for key in listed),
            "trades": bb.trade_block(nets),
            **{key: why[key] for key in ("limit_up", "not_tradable", "no_cash")},
        }
    return out


# --- the table fixed beforehand ----------------------------------------------------------------


def difference(now: Sequence[float], cap: Sequence[float]) -> dict[str, Any]:
    """The capped list less the list as it is, each day after costs: #1905's
    interval over blocks of 20 and of 60 sessions, one comparison."""

    gaps = [a - b for a, b in zip(cap, now, strict=True)]
    return {
        **{key: ra.interval(gaps, size, BOUND, 1) for key, size in BLOCKS.items()},
        "listed": ra.interval(gaps, LISTED_BLOCK, BOUND, 1),
    }


def points(
    now: Mapping[str, Any], cap: Mapping[str, Any], gap: Mapping[str, Any]
) -> dict[str, Any]:
    """One segment's numbers of the issue's table and whether each holds."""

    deeper = round(cap["max_drawdown"] - now["max_drawdown"], 12)
    to_pool = round(cap["max_drawdown"] - cap["pool"]["max_drawdown"], 12)
    lower = round(1 - cap["daily_stdev"] / now["daily_stdev"], 12)
    mean = round(gap["main"]["mean"], 12)
    for key in BLOCKS:
        if "high" not in gap[key]:
            raise CapError(f"too few days for blocks of {BLOCKS[key]} sessions")
    return {
        "values": {
            "not_deeper": deeper, "near_pool": to_pool, "calmer": lower,
            "not_worse": mean,
        },
        "holds": {
            "not_deeper": deeper >= 0,
            "near_pool": to_pool > POOL_GAP,
            "calmer": lower >= CALMER,
            "not_worse": mean >= -round(BOUND, 12),
        },
        "behind": all(gap[key]["high"] < 0 for key in BLOCKS),
    }  # fmt: skip


def place(found: Mapping[str, Mapping[str, Any]]) -> int:
    """The first row of the issue's table that holds, from the top."""

    if any(f["behind"] for f in found.values()):
        return 1
    if all(all(f["holds"].values()) for f in found.values()):
        return 2
    return 3


# --- the definitions -------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        ListDay, capped, days_of, list_facts, against_risk, replaced, due_days, trade,
        same, against_1697, against_1993, swaps, difference, points, place,
    ]  # fmt: skip
    imported = [
        fw.zone_sizing, fw._simulated, fw.net_expectancy,
        zh.positions_of, zh.windows_of, zh.span_block, zh.trades_of,
        hg.first_flags, hg.fills, hg.due_names, hg.pp.duplicate_flags,
        ra.interval, mg.interval, mg.block_length, mg.block_error, mg.circular_sums,
        ec.compounded, bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.trade_block,
        bb.excess_block, pr.load_market, pr.simulate, pr.with_cash, pr.no_cash,
        pr.paid_return, pr.buy_units, pr.sale_proceeds, pr.daily_returns,
        pr.max_drawdown,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "decision": DECISION,
        "spans": {k: [a.isoformat(), b.isoformat()] for k, (a, b) in SPANS.items()},
        "top": TOP,
        "hold": HOLD,
        "window": zh.WINDOW,
        "blocks": BLOCKS,
        "listed_block": LISTED_BLOCK,
        "bound": BOUND,
        "calmer": CALMER,
        "pool_gap": POOL_GAP,
        "alpha": mg.ALPHA,
        "power": mg.POWER,
        "places": PLACES,
        "points": POINTS,
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "code": {
            f"{'own' if f in own else f.__module__}.{f.__qualname__}": hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in (*own, *imported)
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the run ----------------------------------------------------------------------------------------


@dataclass
class Part:
    """One segment, loaded alone, the list as it is traded and reconciled."""

    market: Any
    ended: dict[int, tuple[int, float]]
    quote: Callable
    end: int
    due: list[ListDay]
    windows: list[list[ListDay]]  # the used segment's, #1993's
    whole: Traded
    cut: list[Traded]


def segment_part(
    db: Path, out: Path, segment: str, days: Sequence[ListDay],
    evidence: Path, checks: dict[str, Any],
) -> Part:  # fmt: skip
    """Loads the segment and refuses a list as it is that is not published."""

    first, last = SPANS[segment]
    market = pr.load_market(
        db, first, out / fw.RAW_DIR_NAME, end=last, capital_reduction=True
    )
    panel = market.panel
    if (panel.sessions[0], panel.sessions[-1]) != (first, last):
        raise CapError(
            f"{segment}: read {panel.sessions[0]}～{panel.sessions[-1]}, "
            f"not {first}～{last}"
        )
    end = len(panel.sessions) - 1
    ended = bb.last_bars(panel, fw.r60.statuses_of(db))
    quote = mg.remembered(bb.exit_quote(market, ended))
    due = due_days(days, zh.positions_of(panel), end)
    whole = trade(market, due, "now", ended, quote, end)
    grid = ec.read_json(evidence / "1697" / GRID_FILE)["segments"][segment]
    cell = grid["pools"]["candidate_pool"][str(HOLD)]
    checks["against_1697"] = against_1697(whole.block, cell)
    checks["replaced"] = replaced(due, zh.positions_of(panel), ended)
    windows, cut = [], []
    if segment == "used":
        windows = zh.windows_of(due)
        cut = [trade(market, w, "now", ended, quote, end) for w in windows]
        stored = ec.read_json(evidence / "1993" / WINDOWS_FILE)["zones"][CODE]
        checks["against_1993"] = against_1993([t.block for t in cut], stored["windows"])
    return Part(market, ended, quote, end, due, windows, whole, cut)


def run(
    db: Path,
    out: Path,
    evidence: Path,
    check: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``evidence`` is the folder of ``1842/``, ``1697/``, ``1993/`` and
    ``1314/``."""

    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    source = {
        "evidence_1842_sha256": mb.verify_lists(evidence / "1842"),
        "evidence_1697_sha256": mg.verify_1875(evidence / "1697", [GRID_FILE]),
        "evidence_1993_sha256": mg.verify_1875(evidence / "1993", [WINDOWS_FILE]),
        "evidence_1314_sha256": mg.verify_1875(evidence / RISK, RISK_FILES),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
    }
    checks: dict[str, dict[str, Any]] = {}
    days = {}
    for segment in SEGMENTS:
        stored = evidence / "1842" / mb.LISTS / f"{segment}.json"
        days[segment] = days_of(ec.read_json(stored)["days"], segment)
        facts = list_facts(days[segment])
        text = (evidence / RISK / f"single-{segment}.txt").read_text(encoding="utf-8")
        line = against_risk(facts, text)
        checks[segment] = {"lists": facts, "against_1314": line}
        progress(f"{segment}: {line}")
    copy = pr.copy_facts(db)
    source.update(latest=copy["latest"], alembic=copy["alembic"])
    parts = {}
    for segment in SEGMENTS:
        parts[segment] = segment_part(
            db, out, segment, days[segment], evidence, checks[segment]
        )
        progress(f"{segment}: the list as it is, as published")
        lap(f"check-{segment}")
    ec.write_json(out / "check.json", {"source": source, "segments": checks})
    result: dict[str, Any] = {"source": source, "checks": checks}
    if not check:
        result = returns(out, parts, result)
        lap("trades")
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return result


def returns(
    out: Path, parts: Mapping[str, Part], result: dict[str, Any]
) -> dict[str, Any]:
    """The capped list, only once every check has passed."""

    segments, daily, trades = {}, [], []
    for segment, part in parts.items():
        panel = part.market.panel

        def limited(days: Sequence[ListDay]) -> Traded:
            return trade(part.market, days, "cap", part.ended, part.quote, part.end)

        cap = limited(part.due)
        if cap.returns["pool"] != part.whole.returns["pool"]:
            raise CapError(f"{segment}: the two arms do not share the pool")
        gap = difference(part.whole.returns["list"], cap.returns["list"])
        others = [limited(w) for w in part.windows]
        segments[segment] = {
            "now": part.whole.block,
            "cap": cap.block,
            "difference": gap,
            "points": points(part.whole.block, cap.block, gap),
            "swaps": swaps(part.whole, cap, part.quote),
            "windows": [
                {"now": a.block, "cap": b.block}
                for a, b in zip(part.cut, others, strict=True)
            ],
        }
        daily += [
            [segment, day.isoformat(), a, b, pool, taiex]
            for day, a, b, pool, taiex in zip(
                cap.dates, part.whole.returns["list"], *cap.returns.values(),
                strict=True,
            )
        ]  # fmt: skip
        for arm, traded in (("now", part.whole), ("cap", cap)):
            flags = hg.first_flags(traded.positions)
            trades += [
                [segment, arm, panel.sessions[p.bought - 1].isoformat(),
                 panel.symbols[p.instrument_id][1],
                 panel.sessions[p.bought].isoformat(),
                 "" if p.sold is None else panel.sessions[p.sold].isoformat(),
                 p.how, pr.paid_return(p), int(dup)]
                for p, dup in zip(traded.positions, flags, strict=True)
            ]  # fmt: skip
    result = {
        **result,
        "place": place({key: s["points"] for key, s in segments.items()}),
        "segments": segments,
    }
    mg.write_rows(
        out / "daily.csv", ["segment", "date", "now", "cap", "pool", "taiex"], daily
    )
    mg.write_rows(
        out / "trades.csv",
        ["segment", "arm", "list_date", "symbol", "bought", "sold", "how", "net",
         "duplicate"],
        trades,
    )  # fmt: skip
    ec.write_json(out / "tables.json", result)
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    return result


# --- the report --------------------------------------------------------------------------------------

ARM_NAMES = {"now": "現行", "cap": "限制後"}
SIDE_NAMES = {"out": "換掉的", "in": "遞補進來的"}


def point_table(segments: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = []
    for key, name in POINTS.items():
        row = [name]
        for s in segments.values():
            value, holds = (s["points"][k][key] for k in ("values", "holds"))
            text = {
                "calmer": ec._pct(value), "not_worse": f"{100 * value:+.4f}",
            }.get(key) or ec._points(value)  # fmt: skip
            row.append(f"{text}（{'成立' if holds else '不成立'}）")
        rows.append(row)
    return hp.table(["要成立的點", *(hp.SEGMENTS[key] for key in segments)], rows)


def gap_table(segments: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = []
    for segment, s in segments.items():
        for key, name in (("main", ""), ("wide", ""), ("listed", "（只列出）")):
            one = s["difference"][key]
            rows.append(
                [hp.SEGMENTS[segment], f"{one['block']} 日{name}", one["days"],
                 ra._daily(one["mean"]), ra._range(one),
                 ra._plain(one.get("detectable")), ra._plain(BOUND),
                 one.get("days_needed", "—")]
            )  # fmt: skip
    return hp.table(
        ["段", "區塊", "天數", "限制後 − 現行，每日平均", "95% 區間",
         "最小可偵測差距", "界線", "要多少交易日"],
        rows,
    )  # fmt: skip


def _versus(block: Mapping[str, Any]) -> str:
    return zh._versus(block)


def _arm_row(head: list[Any], b: Mapping[str, Any]) -> list[Any]:
    t, first = b["trades"]["all"], b["trades"]["first_only"]
    return [
        *head, ARM_NAMES[b["arm"]], ec._pct(b["return"]), ec._pct(b["max_drawdown"]),
        ec._pct(b["pool"]["max_drawdown"]), ec._pct(b["daily_stdev"], 3),
        _versus(b["less_pool"]), _versus(b["less_taiex"]), t["trades"],
        ec._pct(t.get("expectancy")), ec._pct(t.get("win_rate"), 1),
        ec._pct(t.get("tail_p05")), first["trades"], ec._pct(first.get("expectancy")),
        ec._pct(first.get("win_rate"), 1),
    ]  # fmt: skip


ARM_HEAD = [
    "名單", "整段報酬", "最大回撤", "同池最大回撤", "每日報酬標準差", "對同池（點）",
    "對加權指數（點）", "賣出筆數", "每筆淨期望", "勝率", "尾損 p05", "筆數（第一筆）",
    "每筆淨期望（第一筆）", "勝率（第一筆）",
]  # fmt: skip


def arm_table(segments: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = [
        _arm_row([hp.SEGMENTS[key]], s[arm])
        for key, s in segments.items()
        for arm in ARMS
    ]
    return hp.table(["段", *ARM_HEAD], rows)


def fill_table(segments: Mapping[str, Mapping[str, Any]]) -> list[str]:
    keys = ("due", "bought", "limit_up", "not_tradable", "gone_before_buy", "no_cash",
            "delayed_sales", "unsold", "duplicate_holds")  # fmt: skip
    rows = [
        [hp.SEGMENTS[key], ARM_NAMES[arm], *(s[arm]["fills"][k] for k in keys),
         s[arm]["fills"]["due"] - s[arm]["fills"]["bought"]]
        for key, s in segments.items() for arm in ARMS
    ]  # fmt: skip
    return hp.table(
        ["段", "名單", "應買", "買進", "鎖漲停", "停牌或沒有日線", "已下市", "沒有現金",
         "順延賣出", "期末沒賣掉", "還抱著又買進", "沒成交、名單上仍算手上有"],
        rows,
    )  # fmt: skip


def swap_table(segments: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = [
        [hp.SEGMENTS[key], SIDE_NAMES[side], b["listed"], b["bought"],
         b["trades"]["trades"], ec._pct(b["trades"].get("expectancy")),
         ec._pct(b["trades"].get("win_rate"), 1),
         f"{b['limit_up']}／{b['not_tradable']}／{b['no_cash']}"]
        for key, s in segments.items() for side, b in s["swaps"].items()
    ]  # fmt: skip
    return hp.table(
        ["段", "哪一邊", "名額", "買進", "賣出筆數", "每筆平均", "勝率",
         "沒買到：鎖漲停／停牌或沒有日線／沒有現金"],
        rows,
    )  # fmt: skip


def window_table(windows: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        _arm_row(
            [n, f"{w[arm]['first_list_date']}～{w[arm]['last_list_date']}"], w[arm]
        )
        for n, w in enumerate(windows, start=1)
        for arm in ARMS
    ]
    return hp.table(["窗", "名單日", *ARM_HEAD], rows)


def markdown(result: Mapping[str, Any]) -> str:
    source, segments = result["source"], result["segments"]
    behind = [hp.SEGMENTS[k] for k, s in segments.items() if s["points"]["behind"]]
    lines = [
        f"# 波段區同一檔手上最多 1 份（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 依據：[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`；"
        "每段只讀自己的日線",
        "- 對帳：現行和 #1697 的候選池 K＝20 相同，已用段的窗和 #1993 相同；限制後的"
        "名單和先算風險時的規則一致",
        *(
            f"  - {hp.SEGMENTS[key]}：{c['against_1314']}"
            for key, c in result["checks"].items()
        ),
        *(f"- {note}" for note in NOTES),
        "",
        "## 落在哪一列（讀報酬前寫死）",
        "",
        f"**{PLACES[result['place']]}。**",
        "",
        "每日報酬差兩種區塊的 95% 區間都整段小於 0 的段："
        f"{'、'.join(behind) if behind else '沒有'}。",
        "",
    ]
    sections = {
        "四點（單位：前兩點與第四點是百分點）": point_table(segments),
        "每日報酬差（百分點）": gap_table(segments),
        "兩份名單": arm_table(segments),
        "買進與沒買到": fill_table(segments),
        "換掉與遞補進來的（只列出）": swap_table(segments),
        f"已用段的 {zh.WINDOW} 日窗（只列出，1 是最近的）": window_table(
            segments["used"]["windows"]
        ),
    }
    lines += point_lines(sections)
    return "\n".join(lines) + "\n"


def point_lines(sections: Mapping[str, Sequence[str]]) -> list[str]:
    out: list[str] = []
    for title, body in sections.items():
        out += [f"## {title}", "", *body, ""]
    return out[:-1]


# --- the command line -----------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument(
        "--evidence",
        required=True,
        help="the folder of 1842/, 1697/, 1993/ and 1314/ (read only)",
    )
    parser.add_argument(
        "--check", action="store_true", help="reconcile and stop: no return written"
    )
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db, out, evidence = Path(args.db), Path(args.out), Path(args.evidence)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        if out.resolve().is_relative_to(evidence.resolve()):
            raise CapError("--out is inside the evidence directory (read only)")
        if out.exists() and any(out.iterdir()):
            raise CapError("--out is not empty; use a new one")
        out.mkdir(parents=True, exist_ok=True)
        with mb.reading(db):
            run(
                db, out, evidence, args.check,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )  # fmt: skip
    except (CapError, zh.ZoneError, mb.MomentumError, mg.GapError) as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
