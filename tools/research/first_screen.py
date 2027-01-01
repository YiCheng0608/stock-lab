"""The first cheap screen: the same 20 places, H2's list with some names swapped (#2004).

初篩，不是證據: the exploration segment only, signal dates whose 60 sessions end
by 2019-12-31.  Nothing is registered here and nothing later is read.  At most
one definition is nominated, and at most for forward watching: H2, X4 and F2
have all read the validation segment.

- **Base**: the frozen H2 (``explore_research``'s X2), 20 names, 60 sessions.
- **Seats** (``SEAT``, ``TAIL``): H2, X4 and F2 take one name in turn until there
  are 20; the list that starts moves on by one each signal date, a name already
  taken sends its list to the next one.  ``TAIL`` does the same from each list's
  ranks 11～20: the control for "the heads are better".
- **Exclusions** (``REV``, ``PB``, ``INST``): of H2's 20, the ``SWAP`` worst by one signal of
  another kind of data leave and H2's ranks 21～25 come in.  The signal is read
  at the bar *before* T: institutional flows and price-to-book of T are
  published after T's close.  A missing value never excludes.
- **Random twins**: the same number of names swapped the same day, the same
  replacements (exclusions) or the same number from each source (seats), drawn
  by a random score.  Two kinds of score: a new one each day, and one that a
  name keeps for the calendar year, as a slow signal does.

A definition is nominated on one thing only (``RULES`` 第 4 點): the mean net
return a trade is above H2's in both halves, and its score is above the 95th
percentile of the batch's best (``BAR``).  A score is a difference to H2 less the
mean of the definition's own twins, over their standard deviation, so that a
definition swapping 12 names does not set the bar for one swapping 5.  With two
kinds of twins the lower score must pass the higher bar.  How
the seats' sources lose together is described next to it and nominates nothing.

Before a new list is traded, H2's whole exploration segment must come out of the
engine again cell by cell as #864 stored it, by the ±10% limit #864 used on every
date (``limits_of_864``; all else here goes by the date); any difference stops the run
(exit 3).  The outputs carry no clock (``timings.json`` apart).

There is no option for a segment, a signal, a number of names or a seed.
``--inventory`` stops at names and dates: no bar after the signal date is asked
for and no return is computed.  Read only, refused as ``exit_research``.
"""

from __future__ import annotations

import argparse
import csv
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
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import feature_evidence as features  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round23_research as r23  # noqa: E402
import strategy_stack as ss  # noqa: E402

VERSION = 1
DESIGN = "2004"
TOOL = "first_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULES = _ISSUE + "1#issuecomment-8270763259"
DECISION = _ISSUE + "2004#issuecomment-8271350567"  # empty: --inventory only
BAR = _ISSUE + "1#issuecomment-8271346031"  # the scores and their threshold
LABEL = "初篩，只讀探索段：不是策略有效的證據，沒有登記"

TOP = 20
HOLD = 60
SWAP = 5
LISTS = ("H2", "X4", "F2")
TAIL_FROM = 11  # TAIL: the first rank a list may give
LAST = er.SEGMENTS[er.EXPLORATION][1]  # 2019-12-31
FIRST = date(2014, 8, 14)  # the first date all three have a list
# Institutional flows start on 2014-12-01 for both exchanges (TWSE alone before):
# 20 bars and the one-bar lag.  Before it INST swaps nobody.
SIGNAL_START = {"institutional_flow_20": ("session", date(2014, 12, 1), 21)}
SEEDS = 1_000
KINDS = ("day", "year")  # how long a random score stays
SEATS = {"SEAT": 1, "TAIL": TAIL_FROM}
# definition: (signal, +1 when the largest leaves, -1 when the smallest leaves)
EXCLUSIONS = {
    "REV": ("revenue_yoy", -1),
    "PB": ("pb", +1),
    "INST": ("institutional_flow_20", -1),
}
CODES = (*SEATS, *EXCLUSIONS)
CONTROLS = ("TAIL",)  # listed and counted in the batch, never nominated
NAMES = {
    "SEAT": "三榜輪流",
    "TAIL": "三榜輪流，只取第 11～20 名（對照）",
    "REV": "排除月營收年增率最低的 5 檔",
    "PB": "排除股價淨值比最高的 5 檔",
    "INST": "排除法人 20 日淨買超最少的 5 檔",
}


KIND_NAMES = {"day": "每天重抽", "year": "每年重抽"}
LAYERS = ((1, 3), (4, 7), (8, 20))  # ranks; SEAT gives each list six or seven seats
HIGH_LOSS = 0.8  # a source's high-loss date: its loss share at this quantile or more
SHIFTS = 10_000
MIN_SHIFT = 120  # signal dates between any two sources' starts, both ways round
MIN_PAIRS = 250  # dates with both sides, else a layer is 分不出來
WINDOW = 20  # sessions of a paired win-rate window


class ScreenError(Exception):
    """The run does not hold what the definitions promise."""


# --- the lists -----------------------------------------------------------------------


@dataclass(frozen=True)
class Swapped:
    """One definition's list of one signal date."""

    names: tuple[int, ...]
    source: dict[int, tuple[str, int]]  # name -> (list, rank in it)
    jumps: dict[str, int]  # list -> names passed over because already taken
    out: tuple[int, ...]  # of H2's 20, not here
    into: tuple[int, ...]  # here, not of H2's 20


def _swapped(base: Sequence[int], names, source, jumps) -> Swapped:
    return Swapped(
        tuple(names),
        source,
        dict(jumps),
        tuple(n for n in base if n not in source),
        tuple(n for n in names if n not in base),
    )


def rotate(
    lists: Mapping[str, Sequence[int]], turn: int, first_rank: int = 1
) -> Swapped:
    """One name from each list in turn, ``LISTS[turn % 3]`` first, until there
    are ``TOP`` or nothing is left.  A name belongs to the list that took it; a
    list that has run out (or has none that day) is passed over."""

    at = {key: first_rank - 1 for key in LISTS}
    source: dict[int, tuple[str, int]] = {}
    names: list[int] = []
    jumps = dict.fromkeys(LISTS, 0)
    empty: set[str] = set()
    step = turn
    while len(names) < TOP and len(empty) < len(LISTS):
        key = LISTS[step % len(LISTS)]
        step += 1
        mine = lists.get(key, ())
        while at[key] < min(len(mine), TOP) and mine[at[key]] in source:
            at[key] += 1
            jumps[key] += 1
        if at[key] >= min(len(mine), TOP):
            empty.add(key)
            continue
        name = mine[at[key]]
        at[key] += 1
        source[name] = (key, at[key])
        names.append(name)
    return _swapped(lists["H2"][:TOP], names, source, jumps)


def exclude(
    ranked: Sequence[int],
    values: Mapping[int, float | None],
    sign: int,
    tie: Mapping[int, str],
) -> Swapped:
    """H2's 20 less the ``SWAP`` worst with a value, then the next ranks."""

    base = list(ranked[:TOP])
    known = [n for n in base if values.get(n) is not None]
    known.sort(key=lambda n: (-sign * values[n], tie[n]))
    return replace_names(ranked, known[:SWAP])


def replace_names(ranked: Sequence[int], leaving: Sequence[int]) -> Swapped:
    gone = set(leaving)
    kept = [n for n in ranked[:TOP] if n not in gone]
    names = kept + list(ranked[TOP : TOP + len(gone)])
    rank = {n: at for at, n in enumerate(ranked, 1)}
    return _swapped(ranked[:TOP], names, {n: ("H2", rank[n]) for n in names}, {})


# --- the random twins ------------------------------------------------------------------


def pools_of(
    code: str, mine: Swapped, lists: Mapping[str, Sequence[int]]
) -> list[tuple[list[int], int]]:
    """(the names one draw picks from, how many): what the twin of ``mine`` draws.

    Exclusions: who leaves H2's 20.  Seats: how many of H2's 20 stay, then how
    many come from X4 and from F2 outside them (in this order; a name already
    drawn cannot be drawn again)."""

    base = list(lists["H2"][:TOP])
    if code in EXCLUSIONS:
        return [(base, len(mine.out))]
    came = Counter(mine.source[n][0] for n in mine.into)
    return [(base, len(base) - len(mine.out))] + [
        ([n for n in lists[key][:TOP] if n not in base], came[key])
        for key in ("X4", "F2")
    ]


def twin(
    code: str,
    pools: Sequence[tuple[Sequence[int], int]],
    ranked: Sequence[int],
    score: Callable[[int], float],
) -> tuple[list[int], list[int]]:
    """(H2's names that leave, the names that come in) of one random draw."""

    def lowest(names: Sequence[int], count: int) -> list[int]:
        return sorted(names, key=score)[:count]

    if code in EXCLUSIONS:
        ((base, count),) = pools
        return lowest(base, count), list(ranked[TOP : TOP + count])
    (base, stay), *others = pools
    kept = set(lowest(base, stay))
    into: list[int] = []
    for names, count in others:
        into += lowest([n for n in names if n not in into], count)
    return [n for n in base if n not in kept], into


class Scores:
    """The random scores of one seed: ``day`` a new one each time a day asks,
    ``year`` one a name keeps for the calendar year."""

    def __init__(self, code: str, kind: str, seed: int):
        self.kind, self.key = kind, f"{DESIGN}:{code}:{kind}:{seed}"
        self.rng = random.Random(self.key)
        self.known: dict[int, float] = {}
        self.year: int | None = None

    def on(self, day: date) -> Callable[[int], float]:
        if self.kind == "day" or day.year != self.year:
            self.known = {}
            self.year = day.year
        known, draw = self.known, self.rng.random

        def score(name: int) -> float:
            if name not in known:
                known[name] = draw()
            return known[name]

        return score


# --- the signals and the days ------------------------------------------------------------


@dataclass
class Day:
    """What one signal date's evening knows."""

    at: int  # T's session; the buy is at + 1
    day: date
    lists: dict[str, list[int]]  # H2: 25 ranks; X4, F2: 20
    gaps: list[float]  # H2's own signal, by rank
    buy: date | None = None  # the next session
    signals: dict[str, dict[int, float | None]] = field(default_factory=dict)
    made: dict[str, Swapped] = field(default_factory=dict)


def window(sessions: Sequence[date]) -> tuple[int, int]:
    """(first, last) signal session: the last one's 60th session is the
    segment's last or before."""

    first = bisect_left(sessions, FIRST)
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1 - HOLD
    if last < first:
        raise ScreenError("no signal date in the window")
    return first, last


def stored_lists(
    source: Path, symbols: Mapping[int, tuple[str, str, str]]
) -> dict[str, dict[date, list[int]]]:
    """#864's, #867's and #944's lists (pinned by hash): four columns, no more."""

    ids = {(exchange, symbol): n for n, (exchange, symbol, _) in symbols.items()}
    out: dict[str, dict[date, list[int]]] = {}
    for key in LISTS:
        issue, folder, _, _ = ss.STORED[key]
        name = f"{issue}/{folder}/picks.csv"
        path = source / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != ss.FILES[name]:
            raise ScreenError(f"{path} is not the stored file")
        mine: dict[date, list[int]] = defaultdict(list)
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                day = mine[date.fromisoformat(row["signal_date"])]
                if int(row["rank"]) != len(day) + 1:
                    raise ScreenError(f"{name}: a rank is missing")
                day.append(ids[row["exchange"], row["symbol"]])
        out[key] = dict(mine)
    return out


SIGNALS: dict[str, Callable[[lib.Series, int], float | None]] = {
    "revenue_yoy": features.revenue_yoy,
    "institutional_flow_20": er.FEATURE_FUNCTIONS["institutional_flow_20"],
}


def signal(name: str, item: lib.Series, at: int) -> float | None:
    """The signal at the instrument's bar before T's (``at``)."""

    if at < 1:
        return None
    value = SIGNALS[name](item, at - 1)
    return None if value is None or value != value else float(value)


def price_to_book(
    db: Path, panel: lib.Panel, asked: Mapping[date, Sequence[tuple[int, date]]]
) -> dict[tuple[int, date], float | None]:
    """{(name, T): price-to-book of the bar before T}; ``asked``: that bar's
    date -> [(name, T)].  One year of rows at a time (``round23_research``)."""

    out = {}
    for year in sorted({day.year for day in asked}):
        days = sorted(day for day in asked if day.year == year)
        rows = r23.load_valuations(db, panel, days)
        for day in days:
            for name, signal_day in asked[day]:
                value = rows.get(name, {}).get(day)
                good = value is not None and value > r23.PB_MIN
                out[name, signal_day] = value if good else None
    return out


def build_days(ctx: er.Context, db: Path, source: Path) -> list[Day]:
    panel = ctx.market.panel
    stored = stored_lists(source, panel.symbols)
    first, last = window(panel.sessions)
    opens = {
        name: er.start_index(panel.sessions, rule)
        for name, rule in SIGNAL_START.items()
    }
    spec = er.HYPOTHESES["X2"]
    days = []
    asked: dict[date, list[tuple[int, date]]] = defaultdict(list)
    for at in range(first, last + 1):
        day = panel.sessions[at]
        rows, _ = er._rank(ctx, spec, day, lib.universe(panel, day, er.MIN_LOTS))
        rows = rows[: TOP + SWAP]
        ranked = [row[0] for row in rows]
        lists = {"H2": ranked}
        for key in LISTS:
            theirs = stored[key].get(day, [])
            if key != "H2":
                lists[key] = theirs
            elif theirs != ranked[:TOP]:
                raise ScreenError(f"H2's list of {day} is not #864's")
        gaps = [row[1]["high_gap_240"] for row in rows]
        one = Day(at, day, lists, gaps, panel.sessions[at + 1])
        for name in SIGNALS:
            one.signals[name] = {}
        for n in ranked[:TOP]:
            item = panel.series[n]
            here = item.position[day]
            for name in SIGNALS:
                early = at < opens.get(name, 0)
                one.signals[name][n] = None if early else signal(name, item, here)
            if here:
                asked[item.dates[here - 1]].append((n, day))
        days.append(one)
    books = price_to_book(db, panel, asked)
    for turn, one in enumerate(days):
        base = one.lists["H2"][:TOP]
        one.signals["pb"] = {n: books.get((n, one.day)) for n in base}
        tie = {n: pr.tie_break(one.day, n) for n in base}
        for code, rank in SEATS.items():
            one.made[code] = rotate(one.lists, turn, rank)
        for code, (name, sign) in EXCLUSIONS.items():
            one.made[code] = exclude(one.lists["H2"], one.signals[name], sign, tie)
    return days


# --- the inventory: names and dates only ----------------------------------------------------


def stays(leaving: Sequence[Sequence[int]]) -> float | None:
    """The mean number of signal dates in a row a swapped-out name stays out."""

    runs = total = 0
    before: set[int] = set()
    for names in leaving:
        runs += len(set(names) - before)
        total += len(names)
        before = set(names)
    return total / runs if runs else None


def inventory(days: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    full = [d for d in days if len(d.gaps) >= TOP]
    out: dict[str, Any] = {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "first_buy": days[0].buy,
        "last_buy": days[-1].buy,
        "second_half_from": days[len(days) // 2].day,
        "lists_short": {
            key: sum(len(d.lists[key]) < (TOP + SWAP if key == "H2" else TOP) for d in days)
            for key in LISTS
        },
        # H2's signal is 0 for every close at its 240-session high: the hash
        # orders those, so "rank 1 to 7" says nothing there
        "h2_tied": {
            "share_of_20_at_high": statistics.fmean(
                sum(g == 0 for g in d.gaps[:TOP]) / TOP for d in full
            ),
            "dates_all_20_at_high": sum(d.gaps[TOP - 1] == 0 for d in full),
            "dates_rank_7_ties_8": sum(d.gaps[6] == d.gaps[7] for d in full),
            "dates_rank_20_ties_21": sum(
                len(d.gaps) > TOP and d.gaps[TOP - 1] == d.gaps[TOP] for d in full
            ),
        },
        "definitions": {},
    }  # fmt: skip
    for code in CODES:
        made = [d.made[code] for d in days]
        swaps = [len(m.out) for m in made]
        block: dict[str, Any] = {
            "swapped_mean": statistics.fmean(swaps),
            "swapped_min": min(swaps),
            "swapped_max": max(swaps),
            "swapped": sum(swaps),
            "dates_under_20": sum(len(m.names) < TOP for m in made),
            "different_names_out": len({n for m in made for n in m.out}),
            "days_out_in_a_row": stays([m.out for m in made]),
        }
        for kind in KINDS:
            lengths = []
            for seed in range(20):
                scores = Scores(code, kind, seed)
                lengths.append(stays([draw(code, d, scores)[0] for d in days]))
            block[f"days_out_in_a_row_random_{kind}"] = statistics.fmean(lengths)
        if code in SEATS:
            seats = {k: [0, 0, 0] for k in LISTS}  # seats, jumps, deepest rank
            for m in made:
                for key, rank in m.source.values():
                    seats[key][0] += 1
                    seats[key][2] = max(seats[key][2], rank)
                for key, count in m.jumps.items():
                    seats[key][1] += count
            block["seats"] = {
                k: {"a_day": a / len(days), "jumps_a_day": b / len(days), "deepest": c}
                for k, (a, b, c) in seats.items()
            }
        else:
            name = EXCLUSIONS[code][0]
            block["dates_under_5"] = sum(s < SWAP for s in swaps)
            block["missing_share"] = statistics.fmean(
                sum(v is None for v in d.signals[name].values()) / TOP for d in days
            )
        out["definitions"][code] = block
    out["same_names_out"] = {
        f"{a}-{b}": sum(
            len(set(d.made[a].out) & set(d.made[b].out)) for d in days
        ) / max(1, sum(len(d.made[a].out) for d in days))
        for i, a in enumerate(EXCLUSIONS) for b in list(EXCLUSIONS)[i + 1 :]
    }  # fmt: skip
    return out


def draw(code: str, one: Day, scores: Scores) -> tuple[list[int], list[int]]:
    pools = pools_of(code, one.made[code], one.lists)
    return twin(code, pools, one.lists["H2"], scores.on(one.day))


# --- a trade ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Net:
    """One name bought at one session's open: net of both sides' costs."""

    value: float
    overdue: bool = False  # never sold: its last close less a sale's costs


def net_of(
    quote: Callable[[int, int], pr.Quote | None], name: int, buy: int, last: int
) -> Net | None:
    """What ``portfolio_research.simulate`` makes of one buy; None: not bought
    (no bar, suspended or locked at limit up: the share stays cash)."""

    q = quote(name, buy)
    if q is None or not q.tradable or q.locked_up:
        return None
    units, due = pr.buy_units(1.0, q.open), buy + HOLD - 1
    if due > last:
        raise ScreenError(f"{name} bought at session {buy} is not due by {last}")
    for s in range(due, last + 1):
        q = quote(name, s)
        if q is not None and q.tradable and not q.locked_down:
            return Net(pr.sale_proceeds(units, q.close if s == due else q.open) - 1.0)
    for s in range(last, buy - 1, -1):
        q = quote(name, s)
        if q is not None and q.tradable:
            return Net(pr.sale_proceeds(units, q.close) - 1.0, True)
    raise AssertionError("the buy itself was tradable")


Nets = Mapping[int, "Net | None"]  # of one signal date, by name


def value(net: Net | None) -> float | None:
    return None if net is None else net.value


def pooled(groups: Sequence[Sequence[float | None]]) -> float | None:
    """The mean over every bought trade of every date."""

    held = [v for names in groups for v in names if v is not None]
    return math.fsum(held) / len(held) if held else None


def centred(groups: Sequence[Sequence[float | None]]) -> list[float]:
    """A daily series whose mean is ``pooled``: each date weighs by its trades."""

    mean = pooled(groups)
    if mean is None:
        return [0.0] * len(groups)
    held = [[v for v in names if v is not None] for names in groups]
    each = sum(map(len, held)) / len(groups)
    return [mean + (math.fsum(names) - mean * len(names)) / each for names in held]


def gap(mine, other) -> dict[str, Any] | None:
    """``mine`` less ``other``, each a list of one date's trades per date."""

    a, b = pooled(mine), pooled(other)
    if a is None or b is None:
        return None
    series = [x - y for x, y in zip(centred(mine), centred(other), strict=True)]
    return {"mean": a - b, "interval": mg.intervals(series, HOLD, mg.MEANINGFUL)}


def group(groups: Sequence[Sequence[float | None]]) -> dict[str, Any]:
    held = [v for names in groups for v in names if v is not None]
    return {
        "places": sum(map(len, groups)),
        "trades": len(held),
        "net": pooled(groups),
        "win_rate": sum(v > 0 for v in held) / len(held) if held else None,
    }


# --- the batch's best random twin ----------------------------------------------------------------


def percentile_95(values: Sequence[float]) -> float:
    """The smallest value with at least 95 % of them at or below it."""

    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def best_of(batch: Mapping[str, Sequence[float]]) -> list[float]:
    """Per seed, the largest difference in the whole batch."""

    return [max(column) for column in zip(*batch.values(), strict=True)]


def standardised(
    batch: Mapping[str, Sequence[float]], actual: Mapping[str, float]
) -> dict[str, Any]:
    """One kind of twins: each definition's score, and the 95th percentile of
    the best score of the batch a seed, each twin scored by the same mean and
    deviation as its definition."""

    centre = {code: statistics.fmean(values) for code, values in batch.items()}
    spread = {code: statistics.stdev(values) for code, values in batch.items()}
    if not all(spread.values()):
        raise ScreenError("a definition's random twins are all the same")
    scored = {
        code: [(v - centre[code]) / spread[code] for v in values]
        for code, values in batch.items()
    }
    return {
        "threshold": percentile_95(best_of(scored)),
        "best_points_p95": percentile_95(best_of(batch)),  # listed only
        "each": {
            code: {
                "mean": centre[code],
                "stdev": spread[code],
                "p95": percentile_95(values),
                "score": (actual[code] - centre[code]) / spread[code],
                "at_least": sum(v >= actual[code] for v in values) / len(values),
            }
            for code, values in batch.items()
        },
    }


def twin_deltas(
    code: str, kind: str, days: Sequence[Day], nets: Sequence[Nets], base: float
) -> list[float]:
    """Per seed, the twin's mean net a trade less H2's."""

    plans = []
    for one, known in zip(days, nets, strict=True):
        held = [value(known[n]) for n in one.lists["H2"][:TOP]]
        pools = pools_of(code, one.made[code], one.lists)
        got = {
            n: (0.0, 0) if net is None else (net.value, 1) for n, net in known.items()
        }
        total = math.fsum(v for v in held if v is not None)
        count = sum(v is not None for v in held)
        plans.append((one.day, pools, one.lists["H2"], got, total, count))
    out = []
    for seed in range(SEEDS):
        scores = Scores(code, kind, seed)
        totals, bought = [], 0
        for day, pools, ranked, got, total, count in plans:
            gone, into = twin(code, pools, ranked, scores.on(day))
            for n in gone:
                total -= got[n][0]
                count -= got[n][1]
            for n in into:
                total += got[n][0]
                count += got[n][1]
            totals.append(total)
            bought += count
        out.append(math.fsum(totals) / bought - base)
    return out


def nominate(
    results: Mapping[str, Mapping[str, Any]], best_random_p95: float
) -> str | None:
    """At most one: better than H2 in both halves and than the batch's luck."""

    passed = [
        code
        for code, one in results.items()
        if code not in CONTROLS
        and one["first_delta"] > 0
        and one["second_delta"] > 0
        and one["score"] > best_random_p95
    ]
    return max(passed, key=lambda code: results[code]["mean_delta"], default=None)


# --- ① are the names that come in better? -----------------------------------------------------------


def halves(days: Sequence[Any]) -> dict[str, slice]:
    middle = len(days) // 2
    return {
        "all": slice(0, len(days)),
        "first": slice(0, middle),
        "second": slice(middle, len(days)),
    }


def swapped_block(code: str, days: Sequence[Day], nets: Sequence[Nets]):
    """Who left and who came in, and for the seats each source by its ranks."""

    made = [d.made[code] for d in days]

    def of(names: Callable[[Swapped], Sequence[int]]) -> list[list[float | None]]:
        return [
            [value(known[n]) for n in names(m)]
            for m, known in zip(made, nets, strict=True)
        ]

    out: dict[str, Any] = {}
    gone, into = of(lambda m: m.out), of(lambda m: m.into)
    for half, part in halves(days).items():
        out[half] = {
            "out": group(gone[part]),
            "in": group(into[part]),
            "in_less_out": gap(into[part], gone[part]),
        }
        if code in SEATS:
            out[half]["sources"] = {
                f"{key} {low}-{high}": group(
                    of(
                        lambda m, key=key, low=low, high=high: [
                            n
                            for n in m.names
                            if m.source[n][0] == key and low <= m.source[n][1] <= high
                        ]
                    )[part]
                )
                for key in LISTS
                for low, high in LAYERS
            }
    return out


def rank_block(days: Sequence[Day], nets: Sequence[Nets]) -> dict[str, Any]:
    """The three whole lists by rank: X4 and F2 less H2 at the same ranks of the
    same dates, and each list's ranks 1～7 less its 8～20."""

    def of(key: str, low: int, high: int):
        return [
            [value(known[n]) for n in d.lists[key][low - 1 : high]]
            for d, known in zip(days, nets, strict=True)
        ]

    def compare(mine, other):
        both = sum(
            any(v is not None for v in a) and any(v is not None for v in b)
            for a, b in zip(mine, other, strict=True)
        )
        return {"dates": both, "gap": gap(mine, other) if both >= MIN_PAIRS else None}

    out: dict[str, Any] = {}
    for half, part in halves(days).items():
        block: dict[str, Any] = {"lists": {}, "same_rank": {}, "head_less_rest": {}}
        for key in LISTS:
            for low, high in LAYERS:
                mine = of(key, low, high)[part]
                block["lists"][f"{key} {low}-{high}"] = group(mine)
                if key != "H2":
                    block["same_rank"][f"{key}-H2 {low}-{high}"] = compare(
                        mine, of("H2", low, high)[part]
                    )
            block["head_less_rest"][key] = compare(
                of(key, 1, 7)[part], of(key, 8, 20)[part]
            )
        out[half] = block
    return out


# --- ② do the sources lose together? ------------------------------------------------------------------


def loss_shares(days: Sequence[Day], nets: Sequence[Nets]) -> dict[str, list[float]]:
    """Each source's seats of SEAT a date: the share that lost (0 without one)."""

    out: dict[str, list[float]] = {key: [] for key in LISTS}
    for d, known in zip(days, nets, strict=True):
        made = d.made["SEAT"]
        for key in LISTS:
            held = [
                v
                for n in made.names
                if made.source[n][0] == key and (v := value(known[n])) is not None
            ]
            out[key].append(sum(v < 0 for v in held) / len(held) if held else 0.0)
    return out


def high_loss(shares: Sequence[float]) -> list[bool]:
    bar = sorted(shares)[math.ceil(HIGH_LOSS * len(shares)) - 1]
    return [v >= bar and v > 0 for v in shares]


def lagged(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """The correlation of ``a`` with ``b`` turned round by each lag."""

    size = len(a)
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    x, y = [v - ma for v in a], [v - mb for v in b]
    scale = math.sqrt(math.fsum(v * v for v in x) * math.fsum(v * v for v in y))
    if not scale:
        return [0.0] * size
    twice = y + y
    return [
        math.fsum(map(lambda p, q: p * q, x, twice[k : k + size])) / scale
        for k in range(size)
    ]


def far(k: int, size: int) -> bool:
    return MIN_SHIFT <= k % size <= size - MIN_SHIFT


def together(shares: Mapping[str, Sequence[float]]) -> dict[str, Any] | None:
    """Dates on which all three have a high loss, and the mean correlation of
    the loss shares, against the same series turned round apart from each other.

    The turns also take the market's own falls apart, so this says only whether
    the sources lose together more or less than three independent series would:
    not a tradable control and not a cause."""

    size = len(shares["H2"])
    if size < 3 * MIN_SHIFT:
        return None
    flags = {k: high_loss(v) for k, v in shares.items()}
    bits = {k: sum(1 << i for i, v in enumerate(f) if v) for k, f in flags.items()}
    mask = (1 << size) - 1

    def turned(key: str, k: int) -> int:  # position i holds the date i + k
        return ((bits[key] >> k) | (bits[key] << (size - k))) & mask

    pairs = {
        "H2-X4": lagged(shares["H2"], shares["X4"]),
        "H2-F2": lagged(shares["H2"], shares["F2"]),
        "X4-F2": lagged(shares["X4"], shares["F2"]),
    }

    def found(x: int, f: int) -> tuple[float, float]:
        joint = (bits["H2"] & turned("X4", x) & turned("F2", f)).bit_count() / size
        corr = (
            pairs["H2-X4"][x] + pairs["H2-F2"][f] + pairs["X4-F2"][(f - x) % size]
        ) / 3
        return joint, corr

    rng = random.Random(f"{DESIGN}:together")
    drawn: list[tuple[float, float]] = []
    while len(drawn) < SHIFTS:
        x, f = rng.randrange(size), rng.randrange(size)
        if far(x, size) and far(f, size) and far(f - x, size):
            drawn.append(found(x, f))
    cut = int(SHIFTS * mg.ALPHA / 2)
    out: dict[str, Any] = {
        "dates": size,
        "loss_share": {k: statistics.fmean(v) for k, v in shares.items()},
        "high_loss_dates": {k: sum(f) for k, f in flags.items()},
        "correlations": {k: v[0] for k, v in pairs.items()},
    }
    for at, name in enumerate(("joint_high_loss", "mean_correlation")):
        values = sorted(one[at] for one in drawn)
        low, high, actual = values[cut], values[-cut - 1], found(0, 0)[at]
        out[name] = {
            "actual": actual,
            "shifted_mean": statistics.fmean(values),
            "shifted_low": low,
            "shifted_high": high,
            "reads": "more" if actual > high else "less" if actual < low else "unclear",
        }
    return out


# --- the command line ------------------------------------------------------------------------


def definitions_sha256() -> str:
    """Every fixed number and every function that makes a list or a number."""

    sources = [
        inspect.getsource(f)
        for f in (
            rotate, exclude, replace_names, _swapped, pools_of, twin, Scores, signal,
            price_to_book, build_days, window, net_of, pooled, centred, gap, group,
            percentile_95, best_of, standardised, twin_deltas, nominate, halves, swapped_block,
            rank_block, loss_shares, high_loss, lagged, far, together, curves,
        )
    ]  # fmt: skip
    body = {
        "version": VERSION, "names": NAMES, "seats": SEATS, "exclusions": EXCLUSIONS,
        "controls": CONTROLS, "layers": LAYERS, "signal_start": SIGNAL_START,
        "numbers": [TOP, HOLD, SWAP, TAIL_FROM, FIRST, LAST, SEEDS, KINDS, HIGH_LOSS,
                    SHIFTS, MIN_SHIFT, MIN_PAIRS, WINDOW, mg.MEANINGFUL],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "x2": er.HYPOTHESES["X2"],
        "files": {k: v for k, v in ss.FILES.items() if k.endswith("picks.csv")},
        "sources": sources,
    }  # fmt: skip
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen() -> dict[str, Any]:
    """The batch in #2003's fields."""

    tail = "；訊號算到 T−1，缺值不排除，由 H2 第 21～25 名遞補"
    signals = {
        "SEAT": "H2、X4、F2 輪流各取一檔，先取的榜每個名單日往後移一個，重複的往下一名",
        "TAIL": "同 SEAT，但每榜只取第 11～20 名（對照，不提名）",
        "REV": "feature_evidence.revenue_yoy 最小的 5 檔離開" + tail,
        "PB": "valuation_daily 股價淨值比最大的 5 檔離開（round23_research 的讀法）"
        + tail,
        "INST": "institutional_flow_20 最小的 5 檔離開" + tail,
    }
    return {
        "batch": f"{DESIGN}-1",
        "decision": DECISION,
        "base": "H2（explore_research X2：high_gap_240 大者先，N＝20、K＝60）",
        "size": TOP,
        "days": HOLD,
        "seed": int(DESIGN),
        "control": (
            f"H2 原名單；同一天換同樣檔數的隨機名單 {SEEDS} 個種子，"
            "每天重抽與每年重抽兩種；差減自己隨機名單的平均、除以標準差成分數，"
            "門檻是每個種子整批最高分的第 95 百分位；兩種抽法取較低的分數比較高的門檻"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": code,
                "role": "補席" if code in SEATS else "排除",
                "signal": f"{signals[code]}；{TOOL} 第 {VERSION} 版 "
                f"{definitions_sha256()[:8]}",
                "direction": "每筆扣成本後平均比 H2 高"
                if code not in CONTROLS
                else "對照：名次靠後的應該比 SEAT 差",
            }
            for code in CODES
        ],
    }


def curves(
    ctx: er.Context, days: Sequence[Day], nets: Sequence[Nets], last: int
) -> dict[str, dict[str, Any]]:
    """H2 and each definition through the engine, from the first buy to the
    segment's last session; every trade must be ``net_of``'s."""

    first = days[0].at + 1
    by_buy = {d.at + 1: known for d, known in zip(days, nets, strict=True)}
    lists = {"H2": {d.at + 1: d.lists["H2"][:TOP] for d in days}}
    for code in CODES:
        lists[code] = {d.at + 1: list(d.made[code].names) for d in days}
    out: dict[str, dict[str, Any]] = {}
    for key, picks in lists.items():
        run = pr.with_cash(
            pr.simulate(picks, ctx.quote, first, last, HOLD, TOP), ctx.quote, last
        )
        for p in run.positions:
            mine, theirs = by_buy[p.bought][p.instrument_id], pr.paid_return(p)
            if mine is None or mine.overdue != (theirs is None):
                raise ScreenError(f"{key}: {p.instrument_id} is not the engine's trade")
            if theirs is not None and not math.isclose(
                mine.value, theirs, rel_tol=1e-9, abs_tol=1e-9
            ):
                raise ScreenError(f"{key}: {p.instrument_id} has another net return")
        returns = pr.daily_returns(run.equity)
        out[key] = {
            "returns": returns,
            "counts": dict(run.counts),
            **pr.curve_metrics(returns, run.invested, er._turnover(run)),
        }
    return out


@contextmanager
def limits_of_864(ctx: er.Context):
    """±10% on every date, as the tools had it when #864 ran: #922 put ±7% before
    2015-06-01 the day after.  For the reconciliation alone; the rule by date and
    an empty quote cache are back afterwards, after an error too."""

    rules = lib._load("exit_research")
    by_date = rules.daily_limit

    def forget() -> None:
        ctx.quotes.clear()
        ctx.quotes_session = -1

    forget()
    rules.daily_limit = lambda _trading_date: rules.LIMIT
    try:
        yield
    finally:
        rules.daily_limit = by_date
        forget()


def same_as_864(ctx: er.Context, db: Path, source: Path, out: Path) -> dict[str, Any]:
    """H2's whole exploration segment again, cell by cell, by #864's limits."""

    issue, folder, column, _ = ss.STORED["H2"]
    for name in ("equity", "picks", "trades"):
        key = f"{issue}/{folder}/{name}.csv"
        if hashlib.sha256((source / key).read_bytes()).hexdigest() != ss.FILES[key]:
            raise ScreenError(f"{key} is not the stored file")
    with limits_of_864(ctx):
        result = er.run_one(ctx, db, "X2", er.EXPLORATION)
    ss.write_run(out / "h2", column, result, ctx.market.panel, True)
    problems = ss.same_h2(source / issue / folder, out / "h2", True)
    if problems:
        raise ScreenError(f"H2 is not #864's: {problems}")
    return {"days": result["window"]["days"], "t": result["excess"]["population"]["t"]}


def measured(
    ctx: er.Context, days: Sequence[Day], progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[Nets]]:
    """(the fields of #2003's results, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    quote = ctx.market.quote
    nets: list[Nets] = []
    for d in days:
        names = dict.fromkeys(n for mine in d.lists.values() for n in mine)
        nets.append({n: net_of(quote, n, d.at + 1, last) for n in names})
    progress("trades")
    lines = curves(ctx, days, nets, last)
    progress("curves")
    change = {
        "main": value,
        "overdue_left_out": lambda n: None if n is None or n.overdue else n.value,
        "overdue_lost": lambda n: None if n is None else -1.0 if n.overdue else n.value,
        "not_bought_is_zero": lambda n: 0.0 if n is None else n.value,
    }

    def arm(code: str, how: Callable[[Net | None], float | None] = value):
        return [
            [how(known[n]) for n in (d.lists["H2"][:TOP] if code == "H2" else d.made[code].names)]
            for d, known in zip(days, nets, strict=True)
        ]  # fmt: skip

    base = arm("H2")
    base_mean = pooled(base)
    results, blocks = {}, {}
    for code in CODES:
        mine = arm(code)
        parts = {h: gap(mine[p], base[p]) for h, p in halves(days).items()}
        won = ss.wins(lines[code]["returns"], lines["H2"]["returns"])
        whole = group(mine)
        results[code] = {
            "first_delta": parts["first"]["mean"],
            "second_delta": parts["second"]["mean"],
            "mean_delta": parts["all"]["mean"],
            "win_rate": whole["win_rate"],
            "drawdown": lines[code]["max_drawdown"],
            "turnover": lines[code]["turnover"],
            "coverage": whole["trades"] / (TOP * len(days)),
            "beat_20d": ss.share(won),
        }
        blocks[code] = {
            "groups": {h: group(mine[p]) for h, p in halves(days).items()},
            "gaps": parts,
            "other_rules": {
                name: pooled(arm(code, how)) - pooled(arm("H2", how))
                for name, how in change.items()
            },
            "swapped": swapped_block(code, days, nets),
        }
    twins: dict[str, Any] = {}
    for kind in KINDS:
        batch = {}
        for code in CODES:
            batch[code] = twin_deltas(code, kind, days, nets, base_mean)
            progress(f"twins-{kind}-{code}")
        actual = {code: results[code]["mean_delta"] for code in CODES}
        twins[kind] = standardised(batch, actual)
    bar = max(one["threshold"] for one in twins.values())
    for code in CODES:
        results[code]["score"] = min(
            one["each"][code]["score"] for one in twins.values()
        )
    shares = loss_shares(days, nets)
    return (
        {"best_random_p95": bar, "results": results},
        {
            "H2": {
                "groups": {h: group(base[p]) for h, p in halves(days).items()},
                "curve": {k: v for k, v in lines["H2"].items() if k != "returns"},
            },
            "definitions": blocks,
            "curves": {
                c: {k: v for k, v in lines[c].items() if k != "returns"} for c in CODES
            },
            "twins": twins,
            "ranks": rank_block(days, nets),
            "together": {
                h: together({k: v[p] for k, v in shares.items()})
                for h, p in halves(days).items()
                if h != "all"
            },
            "overdue": sum(
                n is not None and n.overdue for k in nets for n in k.values()
            ),
            "nominated": nominate(results, bar),
        },
        nets,
    )


def run(
    db: Path,
    source: Path,
    out: Path,
    money: bool,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started, timings = time.monotonic(), {}

    def lap(name: str) -> None:
        timings[name] = round(time.monotonic() - started - sum(timings.values()), 1)
        progress(f"{name}: {timings[name]} s")

    out.mkdir(parents=True, exist_ok=True)
    head = {
        "design": DESIGN,
        "label": LABEL,
        "definitions_sha256": definitions_sha256(),
        "tool_commit": er.tool_commit(),
    }
    ec.write_json(out / "definitions.json", frozen())
    ctx = er.load_context(db, er.LOAD_FROM, LAST, out / "raw")
    lap("load")
    days = build_days(ctx, db, source)
    counted = inventory(days)
    ec.write_json(out / "inventory.json", {**head, "inventory": counted})
    lap("inventory")
    report: dict[str, Any] = {**head, "inventory": counted}
    if money:
        report["h2_again"] = same_as_864(ctx, db, source, out)
        lap("h2-again")
        fields, blocks, nets = measured(ctx, days, lap)
        report.update(fields, **blocks)
        text = (out / "definitions.json").read_bytes()
        ec.write_json(
            out / "results.json",
            {
                "batch": frozen()["batch"],
                "sha256": hashlib.sha256(text).hexdigest(),
                "segment": "探索段",
                **fields,
            },
        )
        ec.write_json(out / "report.json", report)
        write_trades(out, ctx.market.panel, days, nets)
        (out / "summary.md").write_text(
            "\n".join(summary_lines(report)) + "\n", encoding="utf-8"
        )
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


def write_trades(out: Path, panel: lib.Panel, days, nets) -> None:
    """Every place of every list: its definition, source and net return."""

    rows = []
    for d, known in zip(days, nets, strict=True):
        base = {n: ("H2", at) for at, n in enumerate(d.lists["H2"][:TOP], 1)}
        for code in ("H2", *CODES):
            source = base if code == "H2" else d.made[code].source
            for n in base if code == "H2" else d.made[code].names:
                net = known[n]
                rows.append(
                    [d.day, code, *panel.symbols[n][:2], *source[n],
                     "" if net is None else f"{net.value:.10f}",
                     "" if net is None else int(net.overdue)]
                )  # fmt: skip
    mg.write_rows(
        out / "trades.csv",
        ["signal_date", "definition", "exchange", "symbol", "source", "rank", "net",
         "overdue"],
        rows,
    )  # fmt: skip


_pct, _points = ec._pct, ec._points


def _ranges(one: Mapping[str, Any] | None) -> list[str]:
    if one is None:
        return ["分不出來（樣本不足）", "—", "—"]
    both = one["interval"]
    return [_points(one["mean"])] + [
        f"{_points(both[k]['low'])}～{_points(both[k]['high'])}"
        if "low" in both[k]
        else "區塊不足"
        for k in ("main", "wide")
    ]


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    results, blocks = report["results"], report["definitions"]
    nominated = report["nominated"]
    half_names = {"all": "全期", "first": "前半", "second": "後半"}
    main, swaps, seats = [], [], []
    for code in CODES:
        r, b = results[code], blocks[code]
        main.append(
            [code, NAMES[code], *_ranges(b["gaps"]["all"]), _points(r["first_delta"]),
             _points(r["second_delta"]), _pct(r["win_rate"], 1), _pct(r["drawdown"]),
             f"{r['turnover']:.2f}", _pct(r["coverage"], 1), _pct(r["beat_20d"], 1),
             "／".join(f"{t['each'][code]['score']:.2f}" for t in report["twins"].values())]
            + [f"{_points(t['each'][code]['p95'])}／{_pct(t['each'][code]['at_least'], 1)}"
               for t in report["twins"].values()]
        )  # fmt: skip
        for half, one in b["swapped"].items():
            swaps.append(
                [code, half_names[half], one["out"]["trades"], _pct(one["out"]["net"]),
                 _pct(one["out"]["win_rate"], 1), one["in"]["trades"],
                 _pct(one["in"]["net"]), _pct(one["in"]["win_rate"], 1),
                 *_ranges(one["in_less_out"])]
            )  # fmt: skip
            for name, g in one.get("sources", {}).items():
                if g["places"]:
                    seats.append([code, half_names[half], name, g["trades"],
                                  _pct(g["net"]), _pct(g["win_rate"], 1)])  # fmt: skip
    ranks, heads, lists = [], [], []
    for half, one in report["ranks"].items():
        ranks += [[half_names[half], k, v["dates"], *_ranges(v["gap"])]
                  for k, v in one["same_rank"].items()]  # fmt: skip
        heads += [[half_names[half], k, v["dates"], *_ranges(v["gap"])]
                  for k, v in one["head_less_rest"].items()]  # fmt: skip
        lists += [[half_names[half], k, v["trades"], _pct(v["net"]), _pct(v["win_rate"], 1)]
                  for k, v in one["lists"].items()]  # fmt: skip
    words = {"more": "更常", "less": "更少", "unclear": "分不出來"}
    both = []
    for half, one in report["together"].items():
        if one is None:
            continue
        for key, name in (("joint_high_loss", "三個來源同一天都高虧損的比例"),
                          ("mean_correlation", "虧損占比兩兩相關的平均")):  # fmt: skip
            x = one[key]
            both.append(
                [half_names[half], name, f"{x['actual']:.3f}", f"{x['shifted_mean']:.3f}",
                 f"{x['shifted_low']:.3f}～{x['shifted_high']:.3f}", words[x["reads"]]]
            )  # fmt: skip
    base = report["H2"]
    range_heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    return [
        f"# 第一批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；規則：[初篩的規則]({RULES})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` "
        f"`{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同",
        f"- H2：每筆 {_pct(base['groups']['all']['net'])}（前半 "
        f"{_pct(base['groups']['first']['net'])}、後半 {_pct(base['groups']['second']['net'])}），"
        f"勝率 {_pct(base['groups']['all']['win_rate'], 1)}，最大回撤 "
        f"{_pct(base['curve']['max_drawdown'])}，年換手 {base['curve']['turnover']:.2f}",
        f"- 提名門檻（[標準化的分數]({BAR})）：{report['best_random_p95']:.2f}（"
        + "、".join(f"{KIND_NAMES[k]} {v['threshold']:.2f}" for k, v in report["twins"].items())
        + "）；分數取兩種抽法較低的，門檻取較高的",
        "- 百分點的線只列出、不參與提名：整批最好的隨機名單 95% 線 "
        + "、".join(f"{KIND_NAMES[k]} {_points(v['best_points_p95'])}"
                   for k, v in report["twins"].items()),
        f"- 提名：{nominated or '沒有，整批停'}",
        "- 以前的反例：BZ5 把趨勢、估值、法人、營收四個面向合起來排序，探索段 t 2.93、驗證段 −0.33（反轉）。"
        "這一批就算有提名，也可能一樣只在探索段有效",
        "- 「20 日視窗贏 H2」是每個 20 個交易日的窗裡報酬高於 H2 的比例，不是贏過大盤或母體，也不是每筆的勝率", "",
        "## 和 H2 比，每筆扣成本後", "",
        *hp.table(["代號", "定義", *range_heads, "前半", "後半", "勝率", "最大回撤", "年換手",
                   "買到的席次", "20 日視窗贏 H2 的比例", "分數（每天重抽／每年重抽）", "隨機（每天重抽）95% 線／≥ 實際的比例",
                   "隨機（每年重抽）95% 線／≥ 實際的比例"], main),
        "", "## ① 換出與換入", "",
        *hp.table(["代號", "段", "換出筆數", "換出每筆", "換出勝率", "換入筆數", "換入每筆",
                   "換入勝率", *range_heads], swaps),
        "", "## ① 各來源實際取到的名次", "",
        *hp.table(["代號", "段", "來源與名次", "筆數", "每筆", "勝率"], seats),
        "", "## ① 三榜原名單：同一天同名次", "",
        *hp.table(["段", "比較", "天數", *range_heads], ranks),
        "", "## ① 三榜原名單：第 1～7 名 − 第 8～20 名", "",
        *hp.table(["段", "榜", "天數", *range_heads], heads),
        "", *hp.table(["段", "榜與名次", "筆數", "每筆", "勝率"], lists),
        "", "## ② 三個來源會不會同時賠（只描述，不提名）", "",
        *hp.table(["段", "量", "實際", "錯開後平均", "錯開後 95% 範圍", "和各自獨立時比"], both),
        "", "錯開會一起打散整個市場的漲跌，所以這張表不能當成可以交易的對照，也不是原因。",
    ]  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--source", required=True, help="#1985's stored source files")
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
    except ScreenError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return ss.STOP
    print(json.dumps({"out": str(out.resolve()), "inventory": args.inventory}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
