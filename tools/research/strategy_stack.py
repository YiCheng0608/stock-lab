"""Do several strategies together win more often than one?  (#1985, #1314 item 160)

只列不判: a description of two segments, never a test.  Nothing is registered,
no ledger is read or written, and there is no option for a segment, strategy,
weight or definition.  The definitions were fixed before any return was read
(``PROPOSAL``, ``DECISION``).

The five frozen strategies of C1 (``forward_watch.COMBOS``: H2, X4, F2, P2, A1):

- **A, side by side**: equal weights as C1 (``forward_watch.combine``).  The
  20-session win rate, the share of all windows of 20 sessions whose compounded
  net return beats the population's, less the mean of the five strategies' own.
- **B, resonance**: of the names one strategy buys on one day, those another
  strategy already held at the close of the list date T, or listed that
  evening, less those only it knew, net return a trade.

The exploration segment is the stored output of the registered runs
(``pr-assets``, pinned by ``FILES``).  The used segment runs each source tool's
own ``run_one`` on ``USED`` once, by the frozen definitions: the tools, their
versions and hashes are untouched, and their gate (``run_validation``) and
ledger are not on the way.  The validation segment is not read.

``--inventory`` stops at names and dates: the costs, proceeds and equity are
dropped where they are read or made, and none is written or printed.

Before a result, the run must give #1316's published C1 and #864's stored used
segment of H2 again; any difference stops it (exit 3).  The outputs carry no
clock (``timings.json`` apart), so a rerun is byte-identical.  Read only,
refused as ``exit_research``.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import inspect
import json
import math
import random
import statistics
import sys
import time
from bisect import bisect_left
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import forward_watch as fw  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402

VERSION = 1
DESIGN = "1985"
TOOL = "strategy_stack"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
APPROVED = _ISSUE + "1314#issuecomment-8231425291"
PROPOSAL = _ISSUE + "1985#issuecomment-8233010305"
DECISION = _ISSUE + "1985#issuecomment-8233064571"
LABEL = "只列不判：兩段都是歷史，不登記、不計入累計，不能當成策略有效的證據"

KEYS = fw.COMBOS["C1"]["components"]
COMBO = "C1"
MAIN = ("H2", "X4", "F2")  # the same 60-session holding: B's one number
SEGMENTS = ("explore", "used")
# The report's windows: a segment and the last session.  2026Q2's statements in
# the research DB lack ``report_format``, so P2 holds nothing and A1 a list by
# the hash from 2026-08-17 on: the conclusions read ``used``, to the day before,
# and ``used_full`` is only listed (DECISION 第 1、2 點).
GAP_FROM = date(2026, 8, 17)
WINDOWS = {
    "explore": ("explore", date(2019, 12, 31)),
    "used": ("used", date(2026, 8, 14)),
    "used_full": ("used", date(2026, 11, 13)),
}
SEGMENT_NAMES = {
    "explore": "探索段",
    "used": "已用段（主看）",
    "used_full": "已用段全段（只列）",
}
# With no edge in any of the five, how often the used window's gap is still
# ``MARGIN`` or more: normal, independent days, 424 sessions, 4,000 draws, by
# the spreads and correlations #1316 published for its two segments
FLUKE = {"探索段": 0.216, "驗證段": 0.201}
WINDOW = 20  # sessions of a win-rate window
HOLD = 60
MARGIN = 0.05  # A: the win rate above the five's mean
MEANINGFUL = mg.MEANINGFUL  # B: 0.34 percentage points a trade
MANY = 4  # of the five losing in the same window
SHIFTS = 10_000
SEED = 1985
TOLERANCE = 1e-12
STOP = 3

# issue, folder in pr-assets/<issue>, column of equity.csv, folder of explore.json
STORED = {
    "H2": ("864", "exploration/X2", "X2", "exploration"),
    "X4": ("867", "explore-x/X4", "X4", "explore-x"),
    "F2": ("944", "exploration/F2", "F2", "exploration"),
    "P2": ("986", "exploration/P2", "P2", "exploration"),
    "A1": ("1011", "exploration/A1", "A1", "exploration"),
}
USED_H2 = ("864", "validation/X2/used", "X2", "validation")
PUBLISHED = "1316/history.json"  # evidence/1316/history/out/history.json
FILES = {
    "1011/exploration/A1/equity.csv": "f906ef69d9cd0ae8c8c65a227d4b5042f3e54812c86ffdcffa89d7db3eda07a4",
    "1011/exploration/A1/picks.csv": "a895e93f284ab50aba8c839252922c3b5c2d7a3e01d6c961e32fff03b9c700ce",
    "1011/exploration/A1/trades.csv": "6cceb9904f6062a76afe87fc6e9959799291c4d9edebf8bbe20ba0866501efaf",
    "1011/exploration/explore.json": "4e292417e1a9786d21651cee07bb6a1f4f7289de56af9e693984319331a36c36",
    "1316/history.json": "ae7c9cabbc790d5cf23ec243e9274ed3892a3a4443d720ee0507c208d337785a",
    "864/exploration/X2/equity.csv": "246403b94105571428f0594c4b99a7a92915a714f358caa3eca768f3919fa560",
    "864/exploration/X2/picks.csv": "8a2ecb9c5f8cf3a685591cc8c6f6a6d825c77f1b7b436fcc68cbdd3b37390fa3",
    "864/exploration/X2/trades.csv": "2d6a0bc7fea6c233ae199265fd022616ba93e3b4935a35da1b5076cd92838654",
    "864/exploration/explore.json": "191f3284422a5cdce7ee51919a0809a2797ab4981a13f3950a863d11461b110e",
    "864/validation/X2/used/equity.csv": "d70cedb28b05546e263a4c7dccfb0a83a6597007abe4cdd49dfef00d1eb9a209",
    "864/validation/X2/used/picks.csv": "bb4aa6e3a3282e433b747b3dd19bb67c3f124585b42e7b39841497cd9414ba8b",
    "864/validation/X2/used/trades.csv": "24dbe06988e5000d7c45b3ccec09debdb41c0c177fe1cb0df10b19807630983c",
    "864/validation/explore.json": "5669c06be1b5c86090509a71e793a51cfae7bbdc996f1c193766ad09fb54cd71",
    "867/explore-x/X4/equity.csv": "1a0ffb793998894ba5802b589c6e7b3bad4e8fb91bc244968453e22b7b0d1ef9",
    "867/explore-x/X4/picks.csv": "ac1d1fc34e7e3cf45c1fc10b0bf1fab84774b127c90c44a1f4d8d5bdeaf7e8ce",
    "867/explore-x/X4/trades.csv": "0c88168c44be8d151e0f602eed1ea6a53adec82588350ad7d1e6b5760699237e",
    "867/explore-x/explore.json": "7b157b269d800ffa93caaa45703feefb04633bff239c9fe3803dab2dd0bdc1f8",
    "944/exploration/F2/equity.csv": "5459ae4c1e8e261be0befd6c07ad5b4d3bd73afc2b74e7f25ade905ec21b27b7",
    "944/exploration/F2/picks.csv": "0a020be9cffeeba0457e3442cd7582bd988b0d5a2c97a48d592b6515575c6ce5",
    "944/exploration/F2/trades.csv": "a001e2e8f3a4f344237a49ab00014734e867517b052d2de3a53387eaa1acf480",
    "944/exploration/explore.json": "4c0c01b31feceee551cc01537df3fde70875149e74ec149218c65ca3b9b21903",
    "986/exploration/P2/equity.csv": "055beac1eb45baee92a1f3d32bff90b36f5588b38cb7b3d5a6e5ec7b8bee9243",
    "986/exploration/P2/picks.csv": "15685dab086fc4d6c0f295950ce52e4821d3c06c3b79b1e7f443c522f91f8aae",
    "986/exploration/P2/trades.csv": "c6db5ebe034ebd17c9a970418f41b7c159d7a0f26bdb73c577a0cb9c8d802b2d",
    "986/exploration/explore.json": "a6a97da06db34eba3e967451747812f8590db2c66304d57e8f77fd1b801e11fb",
}  # fmt: skip

DEFINITIONS = {
    "segments": {
        "explore": "the stored runs, from the last strategy's first buy to 2019-12-31",
        "used": "2024-09-30..2026-11-13 by each source's run_one, the same start rule",
    },
    "stack": "forward_watch.combine at 1/5 each; the benchmark is the same mean",
    "windows": {k: [s, d.isoformat()] for k, (s, d) in WINDOWS.items()},
    "win": (
        "each start whose 20 sessions lie in the window; compounded net return "
        "> compounded population return; a tie is not a win"
    ),
    "single": "each strategy against its own population; the five's plain mean",
    "resonance": (
        "at the close of T, the session before the buy: another strategy has "
        "bought <= T and not sold <= T, or its list of T has the name; the same "
        "code on either exchange is one name; the strategy's own holding never counts"
    ),
    "worth": (
        "proceeds / cost - 1; due in the segment and never sold: the last "
        "tradable close to the segment's end less the costs of a sale; not due "
        "by then: left out; a buy without cash is not a buy"
    ),
    "difference": (
        "strategy x buy day cells with both kinds, weight n1 n2 / (n1 + n2)"
    ),
    "interval": "momentum_gap.interval on the daily series, blocks of 120 and 60",
}


class StackError(Exception):
    """The run does not hold what the definitions promise."""


# --- one strategy's run --------------------------------------------------------------


@dataclass(frozen=True)
class Trade:
    exchange: str
    symbol: str
    bought: date
    due: date | None  # None: after the segment's last session
    sold: date | None
    cost: float
    proceeds: float | None

    def open_at(self, day: date) -> bool:
        """Still in the account after ``day``'s close."""

        return self.bought <= day and (self.sold is None or self.sold > day)

    @property
    def overdue(self) -> bool:
        return self.sold is None and self.due is not None


@dataclass
class Run:
    dates: list[date]
    equity: list[float]
    population: list[float]
    taiex: list[float | None]
    trades: list[Trade]
    picks: dict[date, frozenset[str]]


def _day(text: str) -> date | None:
    return date.fromisoformat(text) if text else None


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def read_run(folder: Path, column: str, money: bool) -> Run:
    """A stored run; without ``money`` no cost, proceeds or equity is kept."""

    rows = read_rows(folder / "equity.csv")
    listed: dict[date, set[str]] = defaultdict(set)
    for row in read_rows(folder / "picks.csv"):
        listed[date.fromisoformat(row["signal_date"])].add(row["symbol"])
    trades = [
        Trade(
            row["exchange"],
            row["symbol"],
            date.fromisoformat(row["bought"]),
            _day(row["due"]),
            _day(row["sold"]),
            float(row["cost"]) if money else 1.0,
            float(row["proceeds"]) if money and row["proceeds"] else None,
        )
        for row in read_rows(folder / "trades.csv")
    ]
    return Run(
        [date.fromisoformat(row["date"]) for row in rows],
        [float(row[column]) for row in rows] if money else [],
        [float(row["population"]) for row in rows] if money else [],
        [float(row["taiex_close"]) if row["taiex_close"] else None for row in rows]
        if money
        else [],
        [trade for trade in trades if not pr.no_cash(trade)],
        {day: frozenset(names) for day, names in listed.items()},
    )


def write_run(folder: Path, column: str, result: Mapping[str, Any], panel, money: bool):
    """A used-segment run in the stored files' columns and digits (picks.csv
    its first four); without ``money`` the numbers are left empty."""

    sessions = panel.sessions
    mine, population = result["_equity"]
    mg.write_rows(
        folder / "equity.csv",
        ["date", column, pr.POPULATION, "taiex_close"],
        [
            [day.isoformat(), f"{a:.8f}", f"{b:.8f}", panel.index_close.get(day)]
            if money
            else [day.isoformat(), "", "", ""]
            for day, a, b in zip(result["_dates"], mine, population, strict=True)
        ],
    )
    head = ["signal_date", "rank", "exchange", "symbol"]
    mg.write_rows(
        folder / "picks.csv", head, [[r[k] for k in head] for r in result["_rows"]]
    )

    def at(s: int | None) -> str:
        return "" if s is None or s >= len(sessions) else sessions[s].isoformat()

    rows = []
    for p in result["_positions"]:
        exchange, symbol, _ = panel.symbols.get(p.instrument_id, ("", "", ""))
        numbers = ["", ""]
        if money:
            got = p.proceeds
            numbers = [f"{p.cost:.10f}", "" if got is None else f"{got:.10f}"]
        rows.append(
            [p.account, exchange, symbol, at(p.bought), at(p.due), at(p.sold), p.how]
            + numbers
        )
    mg.write_rows(
        folder / "trades.csv",
        ["account", "exchange", "symbol", "bought", "due", "sold", "how", "cost",
         "proceeds"],
        rows,
    )  # fmt: skip


# --- the used segment ------------------------------------------------------------------


def loaders(
    db: Path, raw: Path
) -> list[tuple[tuple[str, ...], Callable[[], Any], Any]]:
    """(strategies, the source tool's own load for its used segment, the tool)."""

    first, end = er.SEGMENTS[er.USED]
    for tool in (r10, r15, r17):
        if tool.SEGMENTS[tool.ex.USED] != (first, end):
            raise StackError(f"{tool.TOOL}'s used segment is another one")
    warm = first - timedelta(days=er.WARMUP_CALENDAR_DAYS)
    return [
        (("H2", "X4"), lambda: er.load_context(db, warm, end, raw), er),
        (("F2",), lambda: r10.load(db, r10.LOAD_FROM, end, raw), r10),
        (("P2",), lambda: fw.round15_context(db, end, raw), r15),
        (("A1",), lambda: r17.load(db, r17.LOAD_FROM, end, raw), r17),
    ]


@contextmanager
def one_panel():
    """``explore_research.load_context`` asked again for the same bars gives the
    same market back with fresh caches: F2's, P2's and A1's own loads all read
    the copy from 1990, about nine minutes and 2 GB each."""

    load, kept = er.load_context, {}

    def ask(*args):
        if args not in kept:
            kept.clear()  # one panel at a time
            gc.collect()
            kept[args] = load(*args)
        return replace(kept[args], cache={}, quotes={}, quotes_session=-1)

    er.load_context = ask
    try:
        yield
    finally:
        er.load_context = load


def run_used(
    db: Path,
    out: Path,
    money: bool,
    lap: Callable[[str], None],
    first_check: Callable[[Path], None],
):
    """Each strategy's used segment, written under ``out/used``; the last
    context comes back for the quotes.  ``first_check`` sees H2's folder before
    another strategy runs."""

    ctx = None
    with one_panel():
        for keys, load, tool in loaders(db, out / "raw"):
            ctx = None  # not two of them at a time: 4 GB is not enough
            gc.collect()
            ctx = load()
            lap(f"load-{'-'.join(keys)}")
            for key in keys:
                code = fw.WATCHES[key]["code"]
                write_run(
                    out / "used" / key,
                    code,
                    tool.run_one(ctx, db, code, er.USED),
                    ctx.market.panel,
                    money,
                )
                if key == "H2":
                    first_check(out / "used" / key)
                lap(f"run-{key}")
    return ctx


def same_h2(stored: Path, mine: Path, money: bool) -> list[str]:
    """Where the rerun of H2 is not #864's file, cell by cell as text."""

    columns = {
        "equity.csv": ["date", "X2", pr.POPULATION, "taiex_close"],
        "picks.csv": ["signal_date", "rank", "exchange", "symbol"],
        "trades.csv": ["account", "exchange", "symbol", "bought", "due", "sold", "how",
                       "cost", "proceeds"],
    }  # fmt: skip
    if not money:
        columns["equity.csv"] = ["date"]
        columns["trades.csv"] = columns["trades.csv"][:-2]
    problems = []
    for name, keep in columns.items():
        a, b = read_rows(stored / name), read_rows(mine / name)
        if len(a) != len(b):
            problems.append(f"{name}: {len(a)} rows stored, {len(b)} now")
            continue
        wrong = [i for i, (x, y) in enumerate(zip(a, b)) if any(x[k] != y[k] for k in keep)]  # fmt: skip
        if wrong:
            problems.append(f"{name}: {len(wrong)} rows differ, the first {wrong[0]}")
    return problems


def last_worth(ctx: Any, trade: Trade, end: date) -> float:
    """An overdue trade's net return at the last tradable close to ``end``,
    less a sale's costs: what the engine's own equity still carries for it."""

    panel = ctx.market.panel
    bought = bisect_left(panel.sessions, trade.bought)
    last = bisect_left(panel.sessions, end + timedelta(days=1)) - 1
    for instrument_id, (exchange, symbol, _) in panel.symbols.items():
        if (exchange, symbol) != (trade.exchange, trade.symbol):
            continue
        q = ctx.quote(instrument_id, bought)
        if q is None or not q.tradable:
            continue
        units, close = pr.buy_units(1.0, q.open), q.open
        for s in range(last, bought - 1, -1):
            seen = ctx.quote(instrument_id, s)
            if seen is not None and seen.tradable:
                close = seen.close
                break
        return pr.sale_proceeds(units, close) - 1.0
    raise StackError(f"no price for {trade.exchange} {trade.symbol} {trade.bought}")


# --- A: side by side ---------------------------------------------------------------------


def common_start(runs: Mapping[str, Run]) -> date:
    return max(min(trade.bought for trade in run.trades) for run in runs.values())


def series_of(run: Run) -> dict[str, Any]:
    """``forward_watch.component_series`` from a stored run, as #1316's script."""

    zero = dict.fromkeys(run.dates, 0.0)
    return {
        "dates": run.dates,
        "returns": dict(zip(run.dates, pr.daily_returns(run.equity), strict=True)),
        "population": dict(
            zip(run.dates, pr.daily_returns(run.population), strict=True)
        ),
        "invested": (zero, zero),
        "turnover": (zero, zero),
        "first_buy": min(trade.bought for trade in run.trades),
    }


def window_of(runs: Mapping[str, Run], until: date) -> list[date]:
    """The sessions from the last strategy's first buy to ``until``."""

    start = common_start(runs)
    return [day for day in runs["H2"].dates if start <= day <= until]


def stack(
    runs: Mapping[str, Run], until: date = date.max
) -> tuple[list[date], dict[str, Any]]:
    """The common window to ``until`` and C1 on it."""

    dates = window_of(runs, until)
    parts = {key: series_of(run) for key, run in runs.items()}
    for key, part in parts.items():
        if any(day not in part["returns"] for day in dates):
            raise StackError(f"{key} lacks a session of the common window")
    return dates, fw.combine(dates, parts, {key: 1.0 / len(parts) for key in parts})


def compounded(returns: Sequence[float], width: int = WINDOW) -> list[float]:
    """From each start whose ``width`` sessions are all there."""

    return [
        math.prod(1.0 + r for r in returns[at : at + width]) - 1.0
        for at in range(len(returns) - width + 1)
    ]


def wins(mine: Sequence[float], other: Sequence[float]) -> list[int]:
    return [
        int(a > b) for a, b in zip(compounded(mine), compounded(other), strict=True)
    ]


def share(values: Sequence[int]) -> float:
    return sum(values) / len(values)


def together(losses: Sequence[Sequence[int]]) -> dict[str, Any]:
    """How many of the five lose to the population in the same window, and
    the same count when each strategy's own series is turned round by a random
    number of windows: its win rate and runs stay, the timing between
    strategies goes."""

    size, count = len(losses[0]), len(losses)
    found = [sum(column) for column in zip(*losses, strict=True)]
    rng = random.Random(SEED)
    drawn = []
    for _ in range(SHIFTS):
        turned = [losses[0]]
        for one in losses[1:]:
            k = rng.randrange(size)
            turned.append([*one[k:], *one[:k]])
        drawn.append(sum(sum(c) >= MANY for c in zip(*turned, strict=True)) / size)
    drawn.sort()
    actual = sum(n >= MANY for n in found) / size
    cut = int(SHIFTS * mg.ALPHA / 2)
    return {
        "windows_by_losers": [found.count(n) for n in range(count + 1)],
        "mean_losers": statistics.fmean(found),
        "many": actual,
        "shifted_mean": statistics.fmean(drawn),
        "shifted_low": drawn[cut],
        "shifted_high": drawn[-cut - 1],
        "shifted_at_least": sum(v >= actual - TOLERANCE for v in drawn) / SHIFTS,
    }


def names_held(runs: Mapping[str, Run], dates: Sequence[date]) -> dict[str, float]:
    """The mean number of different names at the close; C1's is the union."""

    position = {day: at for at, day in enumerate(dates)}
    every: list[set[str]] = [set() for _ in dates]
    out = {}
    for key, run in runs.items():
        mine: list[set[str]] = [set() for _ in dates]
        for trade in run.trades:
            if trade.sold is not None and trade.sold <= dates[0]:
                continue
            at = position.get(max(trade.bought, dates[0]))
            if at is None:
                continue
            stop = len(dates) if trade.sold is None else position.get(trade.sold, len(dates))  # fmt: skip
            for s in range(at, stop):
                mine[s].add(trade.symbol)
        out[key] = statistics.fmean(map(len, mine))
        for union, names in zip(every, mine):
            union |= names
    out[COMBO] = statistics.fmean(map(len, every))
    return out


def side_by_side(
    dates: Sequence[date], combined: Mapping[str, Any], runs: Mapping[str, Run]
) -> dict[str, Any]:
    pairs = {COMBO: (combined["returns"], combined["benchmark"]), **combined["parts"]}
    won = {key: wins(*pair) for key, pair in pairs.items()}
    closes = dict(zip(runs["H2"].dates, runs["H2"].taiex))
    before = [None, *runs["H2"].dates]
    index = []
    for day in dates:
        last = closes.get(before[runs["H2"].dates.index(day)])
        now = closes[day]
        index.append(now / last - 1.0 if now and last else None)
    held = names_held(runs, dates)
    curves = {}
    for key, (mine, other) in pairs.items():
        curves[key] = {
            "win_rate": share(won[key]),
            "profit_rate": share([int(v > 0) for v in compounded(mine)]),
            "excess": pr.excess_metrics([a - b for a, b in zip(mine, other)]),
            "excess_taiex": pr.excess_metrics(
                [a - b for a, b in zip(mine, index) if b is not None]
            ),
            "max_drawdown": pr.max_drawdown(mine),
            "underwater_days": fw.underwater_days(mine),
            "names": held[key],
        }
    gaps = [
        won[COMBO][at] - statistics.fmean(won[key][at] for key in KEYS)
        for at in range(len(won[COMBO]))
    ]
    return {
        "first": dates[0],
        "last": dates[-1],
        "sessions": len(dates),
        "windows": len(gaps),
        "curves": curves,
        "mean_excess": statistics.fmean(curves[key]["excess"]["mean"] for key in KEYS),
        "mean_win_rate": statistics.fmean(curves[key]["win_rate"] for key in KEYS),
        "best": max(KEYS, key=lambda key: curves[key]["win_rate"]),
        "median_drawdown": statistics.median(
            curves[key]["max_drawdown"] for key in KEYS
        ),
        "gap": mg.intervals(gaps, HOLD, MARGIN),
        "together": together([[1 - w for w in won[key]] for key in KEYS]),
        "pairs": fw.combo_listed(combined, list(KEYS))["pairs"],
    }


def conclude_a(explore: Mapping[str, Any], used: Mapping[str, Any]) -> str:
    """The approved table: both segments, or nothing is proposed."""

    good = all(
        f["gap"]["main"]["mean"] >= MARGIN - TOLERANCE
        and f["curves"][COMBO]["max_drawdown"] >= f["median_drawdown"] - TOLERANCE
        for f in (explore, used)
    )
    return "propose" if good else "keep"


# --- B: resonance --------------------------------------------------------------------------


class Known:
    """What each strategy holds and lists, asked at a close."""

    def __init__(self, runs: Mapping[str, Run]):
        self.lists = {key: run.picks for key, run in runs.items()}
        self.held: dict[str, dict[str, list[Trade]]] = {}
        for key, run in runs.items():
            by_name = self.held[key] = defaultdict(list)
            for trade in run.trades:
                by_name[trade.symbol].append(trade)

    def others(self, key: str, symbol: str, day: date) -> tuple[list[Trade], list[str]]:
        """(the other strategies' open trades in the name after ``day``'s
        close, the other strategies listing it that evening)."""

        held = [
            trade
            for other, names in self.held.items()
            if other != key
            for trade in names.get(symbol, ())
            if trade.open_at(day)
        ]
        listed = [
            other
            for other, lists in self.lists.items()
            if other != key and symbol in lists.get(day, ())
        ]
        return held, listed


@dataclass(frozen=True)
class Buy:
    key: str
    trade: Trade
    held: bool
    listed: bool
    moved: bool  # only the code on the other exchange is held

    @property
    def shared(self) -> bool:
        return self.held or self.listed


def buys_of(runs: Mapping[str, Run], dates: Sequence[date]) -> list[Buy]:
    """Every buy of the common window with what was known at T's close."""

    known, inside = Known(runs), set(dates)
    out = []
    for key, run in runs.items():
        calendar = runs["H2"].dates
        before = dict(zip(calendar[1:], calendar))
        for trade in run.trades:
            if trade.bought not in inside:
                continue
            held, listed = known.others(key, trade.symbol, before[trade.bought])
            moved = bool(held) and all(t.exchange != trade.exchange for t in held)
            out.append(Buy(key, trade, bool(held), bool(listed), moved))
    return out


def inventory(runs: Mapping[str, Run], dates: Sequence[date]) -> dict[str, Any]:
    """Counts only: no return is asked for."""

    out: dict[str, Any] = {
        "first": dates[0], "last": dates[-1], "sessions": len(dates), "strategies": {},
    }  # fmt: skip
    by_key = defaultdict(list)
    for buy in buys_of(runs, dates):
        by_key[buy.key].append(buy)
    early = set(dates[:HOLD])
    for key in KEYS:
        mine = by_key[key]
        cells: dict[date, Counter] = defaultdict(Counter)
        for buy in mine:
            if buy.trade.due is not None:
                cells[buy.trade.bought][buy.shared] += 1
        both = [c for c in cells.values() if c[True] and c[False]]
        first = [b for b in mine if b.trade.bought in early]
        later = [b for b in mine if b.trade.bought not in early]
        out["strategies"][key] = {
            "buys": len(mine),
            "buy_days": len({b.trade.bought for b in mine}),
            "names": len({b.trade.symbol for b in mine}),
            "shared": sum(b.shared for b in mine),
            "held": sum(b.held for b in mine),
            "listed": sum(b.listed for b in mine),
            "listed_only": sum(b.listed and not b.held for b in mine),
            "other_exchange_only": sum(b.moved for b in mine),
            "shared_first_60": share([b.shared for b in first]) if first else None,
            "shared_later": share([b.shared for b in later]) if later else None,
            "not_due": sum(b.trade.due is None for b in mine),
            "overdue": sum(b.trade.overdue for b in mine),
            "overdue_shared": sum(b.trade.overdue and b.shared for b in mine),
            "due_buy_days": len(cells),
            "cells": len(both),
            "weight": sum(c[True] * c[False] / (c[True] + c[False]) for c in both),
        }
    out["names_held"] = names_held(runs, dates)
    return out


Row = tuple[str, date, bool, float]  # strategy, buy day, shared, net return


def difference(rows: Iterable[Row], days: Sequence[date]) -> tuple[float | None, list]:
    """Shared less alone inside each strategy's buy day, weighted by
    n1 n2 / (n1 + n2), and the daily series whose mean it is (a day without a
    cell sits at the mean: it says nothing)."""

    cells: dict[tuple[str, date], dict[bool, list[float]]] = defaultdict(
        lambda: {True: [], False: []}
    )
    for key, day, shared, net in rows:
        cells[key, day][shared].append(net)
    top: dict[date, float] = defaultdict(float)
    weight: dict[date, float] = defaultdict(float)
    for (_, day), kinds in cells.items():
        n1, n2 = len(kinds[True]), len(kinds[False])
        if n1 and n2:
            w = n1 * n2 / (n1 + n2)
            gap = statistics.fmean(kinds[True]) - statistics.fmean(kinds[False])
            top[day] += w * gap
            weight[day] += w
    total = math.fsum(weight.values())
    if not total:
        return None, []
    mean = math.fsum(top.values()) / total
    each = total / len(days)
    return mean, [mean + (top[d] - mean * weight[d]) / each for d in days]


def group(rows: Sequence[Row], shared: bool) -> dict[str, Any]:
    nets = [net for _, _, kind, net in rows if kind is shared]
    return {
        "trades": len(nets),
        "net": statistics.fmean(nets) if nets else None,
        "win_rate": sum(net > 0 for net in nets) / len(nets) if nets else None,
    }


def resonance(
    buys: Sequence[Buy], dates: Sequence[date], worth: Mapping[Trade, float]
) -> dict[str, Any]:
    """The main number over ``MAIN`` and each strategy's own."""

    due = [b for b in buys if b.trade.due is not None]
    rows: list[Row] = []
    for buy in due:
        net = worth[buy.trade] if buy.trade.overdue else pr.paid_return(buy.trade)
        rows.append((buy.key, buy.trade.bought, buy.shared, net))
    last = max(b.trade.bought for b in due if b.key in MAIN)
    days = [day for day in dates if day <= last]
    out: dict[str, Any] = {"days": len(days), "last_buy_day": last}
    for name, keys in {"main": MAIN, **{key: (key,) for key in KEYS}}.items():
        mine = [row for row in rows if row[0] in keys]
        mean, series = difference(mine, days)
        block = {
            "difference": mean,
            "shared": group(mine, True),
            "alone": group(mine, False),
        }
        if name == "main" or name in MAIN:
            block["interval"] = mg.intervals(series, HOLD, MEANINGFUL)
        out[name] = block
    for name, change in {
        "overdue_left_out": None, "overdue_lost": -1.0,
    }.items():  # fmt: skip
        changed = [
            (b.key, b.trade.bought, b.shared, change if b.trade.overdue else row[3])
            for b, row in zip(due, rows, strict=True)
            if b.key in MAIN and not (b.trade.overdue and change is None)
        ]
        out[name] = difference(changed, days)[0]
    return out


def conclude_b(explore: Mapping[str, Any], used: Mapping[str, Any]) -> str:
    """The approved table, first match from the top."""

    both = explore["interval"].values()
    if (
        explore["difference"] >= MEANINGFUL
        and used["difference"] >= MEANINGFUL
        and all("low" in one and one["low"] > 0 for one in both)
    ):
        return "register"
    if used["difference"] < MEANINGFUL and all(
        "high" in one and one["high"] < MEANINGFUL for one in both
    ):
        return "no_ranking"
    return "unclear"


# --- what must come out again first ----------------------------------------------------------


def verify_files(source: Path) -> dict[str, str]:
    for name, expected in FILES.items():
        path = source / name
        if not path.is_file():
            raise StackError(f"{path} is missing")
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise StackError(f"{path} is not the stored file")
    return dict(FILES)


def verify_definitions(source: Path) -> None:
    """The source tools and the stored runs are the frozen ones."""

    problems = []
    for key in KEYS:
        entry = fw.WATCHES[key]
        problems += fw.source_problems(key)
        places = [STORED[key], *([USED_H2] if key == "H2" else [])]
        for issue, _, _, stage in places:
            head = ec.read_json(source / issue / stage / "explore.json")
            for field, wanted in (
                ("version", entry["source_version"]),
                ("definitions_sha256", entry["definitions_sha256"]),
            ):
                if head[field] != wanted:
                    problems.append(f"{key}: {issue}/{stage} has another {field}")
    if problems:
        raise StackError("; ".join(problems))


def differing(mine: Any, theirs: Any, at: str = "") -> list[str]:
    if isinstance(theirs, dict):
        return [p for k in theirs for p in differing(mine.get(k), theirs[k], f"{at}/{k}")]  # fmt: skip
    if isinstance(theirs, list):
        if len(mine) != len(theirs):
            return [at]
        return [p for i, (a, b) in enumerate(zip(mine, theirs)) for p in differing(a, b, f"{at}/{i}")]  # fmt: skip
    if isinstance(theirs, float) and isinstance(mine, float):
        return [] if abs(mine - theirs) <= TOLERANCE else [at]
    return [] if mine == theirs else [at]


def same_as_1316(dates: Sequence[date], combined, published: Sequence[Mapping]) -> None:
    """C1, the five and the pairs of #1316's exploration window."""

    wanted = next(p for p in published if p["segment"] == SEGMENT_NAMES["explore"])
    listed = fw.combo_listed(combined, list(KEYS))
    mine, other = combined["returns"], combined["benchmark"]
    got = {
        "window": [dates[0].isoformat(), dates[-1].isoformat()],
        "days": len(dates),
        "combo": {
            "excess": pr.excess_metrics([a - b for a, b in zip(mine, other)]),
            "curve": pr.curve_metrics(mine, [0.0], [0.0]),
            "underwater_days": fw.underwater_days(mine),
            "benchmark_curve": pr.curve_metrics(other, [0.0], [0.0]),
            "benchmark_underwater_days": fw.underwater_days(other),
        },
        "components": listed["parts"],
        "pairs": listed["pairs"],
    }
    problems = differing(got, {key: wanted[key] for key in got})
    if problems:
        raise StackError(f"not #1316's exploration segment: {problems[:5]}")


# --- the run -----------------------------------------------------------------------------------


def definitions_sha256() -> str:
    sources = [
        inspect.getsource(f)
        for f in (
            Trade, window_of, stack, series_of, compounded, wins, together, names_held,
            side_by_side, conclude_a, Known, Buy, buys_of, difference, resonance,
            conclude_b, last_worth, loaders, one_panel, run_used,
        )
    ]  # fmt: skip
    body = {
        "version": VERSION, "definitions": DEFINITIONS, "keys": KEYS, "main": MAIN,
        "numbers": [WINDOW, HOLD, MARGIN, MEANINGFUL, MANY, SHIFTS, SEED, TOLERANCE],
        "combo_sha256": fw.combo_sha256("C1"), "files": FILES, "sources": sources,
    }  # fmt: skip
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run(
    db: Path,
    source: Path,
    out: Path,
    money: bool,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    facts = {"files_sha256": verify_files(source)}
    verify_definitions(source)
    copy = pr.copy_facts(db)
    facts.update(
        definitions_sha256=definitions_sha256(),
        tool_commit=er.tool_commit(),
        latest=copy["latest"],
        alembic=copy["alembic"],
    )
    out.mkdir(parents=True, exist_ok=True)
    runs = {"explore": {}, "used": {}}
    for key, (issue, folder, column, _) in STORED.items():
        runs["explore"][key] = read_run(source / issue / folder, column, money)
    if money:
        same_as_1316(*stack(runs["explore"]), ec.read_json(source / PUBLISHED))
    lap("explore")

    def first_check(folder: Path) -> None:
        issue, stored, _, _ = USED_H2
        problems = same_h2(source / issue / stored, folder, money)
        if problems:
            raise StackError(f"H2's used segment is not #864's: {problems}")

    ctx = run_used(db, out, money, lap, first_check)
    for key in KEYS:
        code = fw.WATCHES[key]["code"]
        runs["used"][key] = read_run(out / "used" / key, code, money)
    counted = {
        w: inventory(runs[s], window_of(runs[s], until))
        for w, (s, until) in WINDOWS.items()
    }
    ec.write_json(out / "inventory.json", {"source": facts, "segments": counted})
    (out / "inventory.md").write_text(
        "\n".join(inventory_lines(counted)) + "\n", encoding="utf-8"
    )
    result: dict[str, Any] = {"source": facts, "inventory": counted}
    if money:
        found_a, found_b = {}, {}
        for window, (segment, until) in WINDOWS.items():
            mine = runs[segment]
            dates, combined = stack(mine, until)
            found_a[window] = side_by_side(dates, combined, mine)
            buys = buys_of(mine, dates)
            end = mine["H2"].dates[-1]  # a sale is read to the segment's end
            worth = {
                b.trade: last_worth(ctx, b.trade, end) for b in buys if b.trade.overdue
            }
            found_b[window] = resonance(buys, dates, worth)
            write_series(out, window, dates, combined, buys, worth)
            lap(f"count-{window}")
        result.update(
            side_by_side=found_a,
            resonance=found_b,
            conclusions={
                f"{letter}{tail}": conclude(found["explore"], found[used])
                for tail, used in (("", "used"), ("_full", "used_full"))
                for letter, conclude, found in (
                    ("A", conclude_a, found_a),
                    ("B", conclude_b, {w: b["main"] for w, b in found_b.items()}),
                )
            },
        )
        ec.write_json(out / "result.json", result)
        write_report(out, result)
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


def write_series(out: Path, segment: str, dates, combined, buys, worth) -> None:
    parts = combined["parts"]
    mg.write_rows(
        out / "daily" / f"{segment}.csv",
        ["date", COMBO, "benchmark"]
        + [f"{key}{tail}" for key in KEYS for tail in ("", "_population")],
        [
            [day.isoformat(), combined["returns"][at], combined["benchmark"][at]]
            + [side[at] for key in KEYS for side in parts[key]]
            for at, day in enumerate(dates)
        ],
    )
    mg.write_rows(
        out / "buys" / f"{segment}.csv",
        ["strategy", "exchange", "symbol", "bought", "due", "sold", "held", "listed",
         "net", "valued"],
        [
            [b.key, b.trade.exchange, b.trade.symbol, b.trade.bought, b.trade.due or "",
             b.trade.sold or "", int(b.held), int(b.listed),
             worth[b.trade] if b.trade.overdue else pr.paid_return(b.trade),
             "last_close" if b.trade.overdue else ("sold" if b.trade.sold else "not_due")]
            for b in buys
        ],
    )  # fmt: skip


# --- the report ----------------------------------------------------------------------------------

RESULTS_A = {
    "propose": "兩段都達到：勝率比五個的平均高 5 個百分點以上，回撤不比中位數深",
    "keep": "其他情形：不提案，C1 照舊只當前瞻紀錄",
}
RESULTS_B = {
    "register": "兩段每筆都多 0.34 個百分點以上，而且探索段的區間不含 0",
    "no_ranking": "可以排除 0.34 個百分點以上的好處",
    "unclear": "分不出來",
}
_pct, _points = ec._pct, ec._points


def inventory_lines(counted: Mapping[str, Mapping[str, Any]]) -> list[str]:
    rows = []
    for segment, block in counted.items():
        for key, c in block["strategies"].items():
            rows.append(
                [SEGMENT_NAMES[segment], key, f"{c['buys']:,}", c["buy_days"], c["names"],
                 f"{c['shared']:,}（{_pct(c['shared'] / c['buys'], 1)}）",
                 f"{c['held']:,}／{c['listed']:,}／{c['listed_only']:,}",
                 f"{_pct(c['shared_first_60'], 1)}／{_pct(c['shared_later'], 1)}",
                 c["other_exchange_only"], c["not_due"],
                 f"{c['overdue']}（{c['overdue_shared']}）",
                 f"{c['cells']}／{c['due_buy_days']}", f"{c['weight']:,.0f}",
                 f"{block['names_held'][key]:.1f}"]
            )  # fmt: skip
    heads = [
        f"- {SEGMENT_NAMES[s]}：{b['first']}～{b['last']}，{b['sessions']} 個交易日；"
        f"五個並列平均持有 {b['names_held'][COMBO]:.1f} 檔不同的股票"
        for s, b in counted.items()
    ]
    return [
        *heads,
        "",
        *hp.table(
            ["段", "策略", "買進筆數", "不同日", "不同檔", "共振筆數（占比）",
             "別人持有／別人選到／只選到", "共振占比：前 60 日／之後", "只在另一個交易所對到",
             "段末還沒到期", "到期賣不掉（其中共振）", "兩種都有的買進日／到期的買進日",
             "配對權重", "平均持股檔數"],
            rows,
        ),
    ]  # fmt: skip


def _range(one: Mapping[str, Any]) -> str:
    if "low" not in one:
        return "區塊不足"
    return f"{_points(one['low'])}～{_points(one['high'])}"


def _needed(both: Mapping[str, Mapping[str, Any]]) -> str:
    return "／".join(f"{one.get('days_needed', '—')}" for one in both.values())


def write_report(out: Path, result: Mapping[str, Any]) -> None:
    source, ends = result["source"], result["conclusions"]
    lines = [
        f"# 多個策略疊加（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 核准：[四項]({APPROVED})、[定義]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        "- 對帳：探索段和 #1316 公布的相同；已用段的 H2 和 #864 存證相同",
        "- 選擇偏差：五個策略是在探索段與驗證段表現好才留下來的，探索段的數字偏高；"
        "已用段沒有參與挑選，但只有約兩年",
        "",
        "## 結論（條件事先寫死）",
        "",
        f"- A 並列：{RESULTS_A[ends['A']]}（全段：{RESULTS_A[ends['A_full']]}）",
        f"- B 共振：{RESULTS_B[ends['B']]}（全段：{RESULTS_B[ends['B_full']]}）",
        "- A 碰巧過關的機會：探索段事先就知道會過；五個都沒有優勢時，已用段（424 日）的差仍有 "
        + "、".join(f"{_pct(v, 1)}（{k}的波動與相關）" for k, v in FLUKE.items())
        + " 的機會 ≥ 5 個百分點，沒有算回撤那一條（模擬，常態、逐日獨立的假設）",
        f"- {GAP_FROM} 起 P2 沒有名單、A1 的名單等於用雜湊抽：研究 DB 的 2026Q2 季報缺 "
        "`report_format`。結論只看主看的窗口，全段只列",
        "",
    ]
    rows, gaps, losers, pairs, both = [], [], [], [], []
    for segment, a in result["side_by_side"].items():
        head = SEGMENT_NAMES[segment]
        for key in (COMBO, *KEYS):
            c = a["curves"][key]
            rows.append(
                [head, "五個並列" if key == COMBO else key, _pct(c["win_rate"], 1),
                 _pct(c["profit_rate"], 1), f"{c['excess']['t']:.2f}",
                 _pct(c["excess"]["annual"]), _pct(c["excess_taiex"]["annual"]),
                 f"{c['excess_taiex']['t']:.2f}", _pct(c["max_drawdown"]),
                 c["underwater_days"], f"{c['names']:.1f}"]
            )  # fmt: skip
        x = a["curves"][COMBO]
        both.append(
            [head, _pct(x["win_rate"], 1), _pct(a["mean_win_rate"], 1),
             _pct(x["excess"]["mean"], 4), _pct(a["mean_excess"], 4)]
        )  # fmt: skip
        g = a["gap"]
        gaps.append(
            [head, a["windows"], _pct(a["curves"][COMBO]["win_rate"], 1),
             _pct(a["mean_win_rate"], 1), a["best"], _points(g["main"]["mean"]),
             _range(g["main"]), _range(g["wide"]),
             "／".join(_pct(x.get("detectable"), 1) for x in g.values()), _needed(g),
             _pct(a["curves"][COMBO]["max_drawdown"]), _pct(a["median_drawdown"])]
        )  # fmt: skip
        t = a["together"]
        losers.append(
            [head, "／".join(map(str, t["windows_by_losers"])), f"{t['mean_losers']:.2f}",
             _pct(t["many"], 1), _pct(t["shifted_mean"], 1),
             f"{_pct(t['shifted_low'], 1)}～{_pct(t['shifted_high'], 1)}",
             _pct(t["shifted_at_least"], 1)]
        )  # fmt: skip
        pairs += [
            [head, f"{p['a']}–{p['b']}", f"{p['correlation']:.2f}"] for p in a["pairs"]
        ]
    lines += [
        "## A：勝率和平均多賺分開看", "",
        *hp.table(
            ["段", "20 日勝率：並列", "20 日勝率：五個的平均", "對母體每日多賺：並列",
             "對母體每日多賺：五個的平均"], both),
        "", "每天等權合成，並列的每日多賺在算術上就等於五個的平均；勝率不同，是因為波動不同。", "",
        "## A：20 日勝率，五個並列 − 五個的平均（百分點）", "",
        *hp.table(
            ["段", "窗數", "並列的勝率", "五個的平均", "最好的一個", "差",
             "95% 區間（120 日區塊）", "95% 區間（60 日區塊）", "最小可偵測差距",
             "要多少交易日（120／60 日區塊）", "並列的最大回撤", "五個的中位數"], gaps),
        "", "## A：並列與單一策略", "",
        *hp.table(
            ["段", "對象", "20 日勝率", "20 日賺錢的比例", "對母體 t", "對母體年化",
             "對加權指數年化", "對加權指數 t", "最大回撤", "最長水下日數", "平均持股檔數"],
            rows),
        "", f"## A：同一個 20 日窗有幾個策略輸給母體（隨機錯開 {SHIFTS:,} 次）", "",
        *hp.table(
            ["段", "輸 0／1／2／3／4／5 個的窗數", "平均輸幾個", f"輸 {MANY} 個以上",
             "錯開後的平均", "錯開後的 95% 範圍", "錯開後 ≥ 實際的比例"], losers),
        "", "## A：日超額兩兩相關", "", *hp.table(["段", "兩個策略", "相關"], pairs), "",
    ]  # fmt: skip
    rows, sides = [], []
    for segment, b in result["resonance"].items():
        head = SEGMENT_NAMES[segment]
        for key in ("main", *KEYS):
            x = b[key]
            name = "H2、X4、F2（主看）" if key == "main" else key
            cells = ["—"] * 4
            if "interval" in x:
                i = x["interval"]
                cells = [
                    _range(i["main"]), _range(i["wide"]),
                    "／".join(_pct(v.get("detectable")) for v in i.values()), _needed(i),
                ]  # fmt: skip
            s, o = x["shared"], x["alone"]
            rows.append(
                [head, name, _points(x["difference"]), *cells, s["trades"], o["trades"],
                 _pct(s["net"]), _pct(o["net"]), _pct(s["win_rate"], 1),
                 _pct(o["win_rate"], 1)]
            )  # fmt: skip
        sides.append(
            [head, b["days"], b["last_buy_day"], _points(b["main"]["difference"]),
             _points(b["overdue_left_out"]), _points(b["overdue_lost"])]
        )  # fmt: skip
    lines += [
        "## B：共振 − 只有自己，每筆扣成本後（百分點）", "",
        *hp.table(
            ["段", "策略", "差", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）",
             "最小可偵測差距", "要多少交易日（120／60 日區塊）", "共振筆數", "只有自己筆數",
             "共振每筆", "只有自己每筆", "共振勝率", "只有自己勝率"], rows),
        "", "## B：到期賣不掉的換一種算法（只列）", "",
        *hp.table(["段", "買進日數", "最後一個買進日", "最後收盤價（主看）", "不算",
                   "當成全部賠光"], sides),
        "", "## 不看報酬的盤點", "", *inventory_lines(result["inventory"]), "",
    ]  # fmt: skip
    (out / "summary.md").write_text("\n".join(lines), encoding="utf-8")


# --- the command line --------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--source", required=True, help="the stored files of FILES")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument(
        "--inventory", action="store_true", help="names and dates only: no return"
    )
    parser.add_argument("--min-free-gb", type=float, default=ec.bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db, out = Path(args.db), Path(args.out)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if not args.inventory and not DECISION:
        problems.append("the definitions are not approved yet: --inventory only")
    if out.is_dir() and any(out.iterdir()):
        problems.append(f"{out} is not empty")
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        run(
            db, Path(args.source), out, not args.inventory,
            lambda text: print(text, file=sys.stderr, flush=True),
        )  # fmt: skip
    except StackError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return STOP
    print(json.dumps({"out": str(out.resolve()), "inventory": args.inventory}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
