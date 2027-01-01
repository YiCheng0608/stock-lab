"""The first cheap screen: the same 20 places, H2's list with some names swapped (#2004).

初篩，不是證據: the exploration segment only, signal dates whose 60 sessions end
by 2019-12-31.  Nothing is registered here and nothing later is read.  At most
one definition is nominated, and at most for forward watching: H2, X4 and F2
have all read the validation segment.

- **Base**: the frozen H2 (``explore_research``'s X2), 20 names, 60 sessions.
- **Seats** (``S1``, ``S2``): H2, X4 and F2 take one name in turn until there
  are 20; the list that starts moves on by one each signal date, a name already
  taken sends its list to the next one.  ``S2`` does the same from each list's
  ranks 11～20: the control for "the heads are better".
- **Exclusions** (``E1``～``E4``): of H2's 20, the ``SWAP`` worst by one signal of
  another kind of data leave and H2's ranks 21～25 come in.  The signal is read
  at the bar *before* T: institutional flows, margin balances and price-to-book
  of T are published after T's close.  A missing value never excludes.
- **Random twins**: the same number of names swapped the same day, the same
  replacements (exclusions) or the same number from each source (seats), drawn
  by a random score.  Two kinds of score: a new one each day, and one that a
  name keeps for the calendar year, as a slow signal does.

There is no option for a segment, a signal, a number of names or a seed.
``--inventory`` stops at names and dates: no bar after the signal date is asked
for and no return is computed.  Read only, refused as ``exit_research``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import statistics
import sys
import time
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import feature_evidence as features  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round23_research as r23  # noqa: E402
import round7_research as r7  # noqa: E402
import strategy_stack as ss  # noqa: E402

VERSION = 1
DESIGN = "2004"
TOOL = "first_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULES = _ISSUE + "1#issuecomment-8270763259"
DECISION = ""  # the approval of the definitions; empty: --inventory only
LABEL = "初篩，只讀探索段：不是策略有效的證據，沒有登記"

TOP = 20
HOLD = 60
SWAP = 5
LISTS = ("H2", "X4", "F2")
TAIL_FROM = 11  # S2: the first rank a list may give
LAST = er.SEGMENTS[er.EXPLORATION][1]  # 2019-12-31
FIRST = date(2014, 8, 14)  # the first date all three have a list
# Institutional flows start on 2014-12-01 for both exchanges (TWSE alone before):
# 20 bars and the one-bar lag.  Before it E3 swaps nobody.
SIGNAL_START = {"institutional_flow_20": ("session", date(2014, 12, 1), 21)}
SEEDS = 1_000
KINDS = ("day", "year")  # how long a random score stays
SEATS = {"S1": 1, "S2": TAIL_FROM}
# definition: (signal, +1 when the largest leaves, -1 when the smallest leaves)
EXCLUSIONS = {
    "E1": ("revenue_yoy", -1),
    "E2": ("pb", +1),
    "E3": ("institutional_flow_20", -1),
    "E4": ("margin_flow_20", +1),
}
CODES = (*SEATS, *EXCLUSIONS)
CONTROLS = ("S2",)  # listed and counted in the batch, never nominated
NAMES = {
    "S1": "三榜輪流",
    "S2": "三榜輪流，只取第 11～20 名（對照）",
    "E1": "排除月營收年增率最低的 5 檔",
    "E2": "排除股價淨值比最高的 5 檔",
    "E3": "排除法人 20 日淨買超最少的 5 檔",
    "E4": "排除融資 20 日增加最多的 5 檔",
}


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
    "margin_flow_20": lambda item, at: r7.margin_flow_20(None, item, at),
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


# --- the command line ------------------------------------------------------------------------


def run(db: Path, source: Path, out: Path) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    ctx = er.load_context(db, er.LOAD_FROM, LAST, out / "raw")
    loaded = time.monotonic() - started
    days = build_days(ctx, db, source)
    counted = inventory(days)
    ec.write_json(
        out / "inventory.json",
        {"design": DESIGN, "tool_commit": er.tool_commit(), "inventory": counted},
    )
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            "load": round(loaded, 1),
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return counted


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
    if not args.inventory:
        problems.append("the definitions are not approved yet: --inventory only")
    if out.is_dir() and any(out.iterdir()):
        problems.append(f"{out} is not empty")
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        run(db, Path(args.source), out)
    except ScreenError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return ss.STOP
    print(json.dumps({"out": str(out.resolve()), "inventory": args.inventory}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
