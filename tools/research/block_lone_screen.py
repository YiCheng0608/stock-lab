"""The fourth cheap screen: two more kinds of names left out of H2's 20 (#2017).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  At most one definition is nominated, and at most for forward watching.

- **Base**: the frozen H2, 20 names, 60 sessions, bought at the open after T.
- **Conditions** (``CODES``), each alone, every name it holds for leaves:
  ``BLOCK`` on one of the 30 sessions before T (T itself left out) the block trades'
  average price, weighted by shares, was below that day's close and below the close
  before it, the latter on that day's basis; TPEx names have no such data.
  ``LONE`` no *other* name of its industry is among the same evening's first 20 of X4
  or F2, by the newest monthly member table of T or before; a name the table does not
  have, or has under a category made up later, has no answer.  Without one it stays.
- **Who comes in**: H2's next ranks that the same condition does not hold for.
- **Random twins**: as many names out the same day, drawn from those of H2's 20 with
  an answer, the definition's own names in.  ``BLOCK`` has ``first_screen``'s two
  draws.  ``LONE`` takes out whole industries, so it has two more, both of scores kept
  for the calendar year: ``size`` draws within each third of the industries by number
  of companies, as many as left from it; ``industry`` takes whole industries in the
  order of one score an industry, the last one in part when the count ends there.

The score is the lowest of a definition's draws, and of that and the same one
discounted for how long a name stays out (``exclude_screen``).  A draw only LONE has is
put in a batch with BLOCK's by the year, so the bar is always the best of two; the
highest of the four bars is the one to pass, for both definitions.

Swapping, thresholds, nomination, a trade's net return and the reconciliation with
#864, which comes before any definition is measured (exit 3), are ``exclude_screen``'s
and ``first_screen``'s, imported.  ``definitions_sha256`` follows every function and
constant the numbers come from by itself (``covered``).  ``--inventory`` stops at
names, dates and the closes before T: no return is computed.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import math
import random
import statistics
import sys
import textwrap
import time
import typing
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import hold_paired as hp  # noqa: E402
import mainstream_research as ms  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2017"
TOOL = "block_lone_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8279694714"
DECISION = _ISSUE + "2017#issuecomment-8280252895"  # empty: --inventory only
LABEL = fs.LABEL

TOP, HOLD, LAST, DEEP = fs.TOP, fs.HOLD, fs.LAST, es.DEEP
X2 = er.HYPOTHESES["X2"]  # H2
BLOCK_SESSIONS = 30
SUPPORT = ("X4", "F2")
THIRDS = 3
FEWEST, MOST = es.FEWEST, es.MOST
SEEDS = 1_000
SEED = int(DESIGN)  # every random score is of ``<SEED>:<code>:<draw>:<0 to 999>``
CODES = ("BLOCK", "LONE")
DRAWS = {"BLOCK": fs.KINDS, "LONE": (*fs.KINDS, "size", "industry")}
DRAW_NAMES = {**fs.KIND_NAMES, "size": "同產業規模組", "industry": "整個產業一起"}
NAMES = {
    "BLOCK": "30 個交易日內有低價鉅額賣出",
    "LONE": "同產業沒有別的 X4、F2 入選股",
}
# evidence/1314/batch4-sources and lone-leader-recount, on the 1,262 dates
APPROVED_DATES = 1262
APPROVED = {"BLOCK": 4181, "LONE": 5766}
NO_ANSWER = {"BLOCK": 4339, "LONE": 373}
BOTH = 854
# ``exclude_screen``'s rule, from the inventory's names alone; counted again every run
DISCOUNT = {"BLOCK": 1.3167, "LONE": 1.0258}

# Listed in the inventory only: how large a difference could be told.  #2014's
# published bar; the correlation of two names of one industry is not known.
KNOWN_BAR = 2.25
CORRELATIONS = (0.0, 0.1, 0.3, 0.45)

ScreenError = fs.ScreenError


# --- the conditions ----------------------------------------------------------------------


@dataclass
class Facts:
    """What was known, by name."""

    sessions: Sequence[date]
    exchange: Mapping[int, str]
    # (D, was the average below both closes; None: a close is missing), by D
    blocks: Mapping[int, Sequence[tuple[date, bool | None]]]
    snapshots: Sequence[date]
    # each snapshot's names -> (industry, None when the category was made up later)
    industries: Sequence[Mapping[int, str | None]]
    sizes: Sequence[Mapping[str, int]]  # each snapshot's industries -> 1 (small) to 3
    support: Mapping[date, frozenset[int]]  # T -> X4's and F2's 20

    def snapshot(self, at: int) -> int:
        """The newest member table of T or before."""

        found = bisect_right(self.snapshots, self.sessions[at]) - 1
        if found < 0:
            raise ScreenError(f"no member table by {self.sessions[at]}")
        return found


def sold_low(facts: Facts, name: int, at: int) -> tuple[bool | None, str]:
    if facts.exchange[name] != "TWSE":
        return None, "not listed on TWSE"
    first, day = facts.sessions[at - BLOCK_SESSIONS], facts.sessions[at]
    found = [hit for d, hit in facts.blocks.get(name, ()) if first <= d < day]
    if True in found:
        return True, ""
    return (None, "a close missing") if None in found else (False, "")


def alone(facts: Facts, name: int, at: int) -> tuple[bool | None, str]:
    """The second is the industry, or why there is none."""

    members = facts.industries[facts.snapshot(at)]
    mine = members.get(name)
    if mine is None:
        return None, "later category" if name in members else "not in the table"
    others = facts.support[facts.sessions[at]]
    return not any(n != name and members.get(n) == mine for n in others), mine


WARNINGS: dict[str, Callable[[Facts, int, int], tuple[bool | None, str]]] = {
    "BLOCK": sold_low,
    "LONE": alone,
}


def below_both(
    fills: Sequence[tuple[float, int]], close: float, before: float | None
) -> bool | None:
    """``fills``: (price, shares); ``before``: the close before on D's basis."""

    if not close > 0 or before is None or not before > 0:
        return None
    shares = sum(s for _, s in fills)
    average = sum(Fraction(p) * s for p, s in fills) / shares
    return average < Fraction(close) and average < Fraction(before)


def close_before(
    item: lib.Series,
    raw: Sequence[float],
    at: int,
    stops: Sequence[tuple[date, float | None]],
) -> float | None:
    """The last close before bar ``at`` on that bar's basis: over a corporate action
    by the panel's own factors, over a capital reduction by its official prices."""

    k = at - 1
    while k >= 0 and not raw[k] > 0:
        k -= 1
    if k < 0:
        return None
    price = raw[k]
    if item.scale[k] != item.scale[at]:
        price *= item.scale[k] / item.scale[at]
    for halted, factor in stops:
        if item.dates[k] < halted <= item.dates[at]:
            if factor is None:
                return None
            price *= factor
    return price


def read_blocks(
    con, market: pr.Market, names: Iterable[int], first: date, last: date
) -> dict[int, list[tuple[date, bool | None]]]:
    """Every block day of ``names`` from ``first`` to ``last``, and its answer."""

    fills = defaultdict(list)
    for name, day, price, shares in con.execute(
        "select instrument_id, trade_date, price, shares from block_trades "
        "where trade_date between ? and ? and price is not null and shares > 0 "
        f"and instrument_id in ({','.join(map(str, sorted(names)))})",
        (first.isoformat(), last.isoformat()),
    ):
        fills[name, date.fromisoformat(day)].append((price, shares))
    stops = defaultdict(list)
    for row in pr.load_reductions(con, None, last):
        stops[row.instrument_id].append((row.halt_start, row.factor))
    found = defaultdict(list)
    for (name, day), mine in sorted(fills.items()):
        item, hit = market.panel.series[name], None
        at = item.position.get(day)
        if at is not None:
            raw = market.raw[name][2]
            hit = below_both(mine, raw[at], close_before(item, raw, at, stops[name]))
        found[name].append((day, hit))
    return dict(found)


def thirds(members: Mapping[int, str | None] | Counter) -> dict[str, int]:
    """Each industry's third by its number of companies (TWSE and TPEx together):
    the middle rank of its ties over how many industries there are; on the line
    it is the smaller third."""

    sizes = (
        members
        if isinstance(members, Counter)
        else Counter(g for g in members.values() if g is not None)
    )
    counts = sorted(sizes.values())
    out = {}
    for group, size in sizes.items():
        twice = bisect_left(counts, size) + bisect_right(counts, size)
        out[group] = 1 + sum(
            twice * THIRDS > 2 * len(counts) * k for k in range(1, THIRDS)
        )
    return out


def read_industries(
    path: Path, symbols: Mapping[int, tuple[str, str, str]]
) -> tuple[list[date], list[dict[int, str | None]], list[dict[str, int]]]:
    """#779's table to the segment's end: its days, the names' industries, the
    industries' thirds (of every company in the table, in the panel or not)."""

    ids = {(exchange, symbol): n for n, (exchange, symbol, _) in symbols.items()}
    days, industries, sizes = [], [], []
    for day, rows in ms.read_members(path, LAST).items():
        mine, count = {}, Counter()
        for row in rows:
            label = None if row.retroactive else row.label
            if label is not None:
                count[label] += 1
            name = ids.get((row.exchange, row.symbol))
            if name is not None:
                mine[name] = label
        days.append(day)
        industries.append(mine)
        sizes.append(thirds(count))
    return days, industries, sizes


# --- the lists ------------------------------------------------------------------------------


@dataclass
class Day(es.Day):
    """``exclude_screen``'s, with the industry and its third of every name that has
    one."""

    industry: dict[int, str] = field(default_factory=dict)
    size: dict[int, int] = field(default_factory=dict)


def warn(days: Sequence[Day], facts: Facts) -> None:
    for d in days:
        at = facts.snapshot(d.at)
        for n in d.ranked:
            label = facts.industries[at].get(n)
            if label is not None:
                d.industry[n], d.size[n] = label, facts.sizes[at][label]
        for code, ask in WARNINGS.items():
            mine = d.answers[code] = {n: ask(facts, n, d.at) for n in d.ranked}
            d.made[code] = es.exclude(d.ranked, lambda n, mine=mine: mine[n][0] is True)


def build(ctx: er.Context, db: Path, source: Path) -> list[Day]:
    """The signal dates whose 60 sessions end in the segment."""

    panel = ctx.market.panel
    stored = fs.stored_lists(source, panel.symbols)
    first, last = fs.window(panel.sessions)
    es.same_sessions(panel.sessions, sorted(stored["H2"]), first)
    days = []
    for at in range(first, last + 1):
        day = panel.sessions[at]
        if any(len(stored[key].get(day, ())) != TOP for key in fs.LISTS):
            raise ScreenError(f"a list of {day} is short")
        rows, _ = er._rank(ctx, X2, day, lib.universe(panel, day, er.MIN_LOTS))
        ranked = [row[0] for row in rows[:DEEP]]
        if ranked[:TOP] != stored["H2"][day]:
            raise ScreenError(f"H2's list of {day} is not #864's")
        days.append(Day(at, day, ranked))
    con = lib.connect_read_only(db)
    try:
        blocks = read_blocks(
            con,
            ctx.market,
            {n for d in days for n in d.ranked},
            panel.sessions[first - BLOCK_SESSIONS],
            panel.sessions[last],
        )
    finally:
        con.close()
    support = {
        d.day: frozenset(n for key in SUPPORT for n in stored[key][d.day]) for d in days
    }
    exchange = {n: row[0] for n, row in panel.symbols.items()}
    tables = read_industries(ms.members_path(db), panel.symbols)
    warn(days, Facts(panel.sessions, exchange, blocks, *tables, support))
    return days


# --- the random twins ------------------------------------------------------------------------


class Scores(fs.Scores):
    """``first_screen``'s, of this batch's own seed; every draw but ``day`` keeps a
    score for the calendar year."""

    def __init__(self, code: str, kind: str, seed: int):
        super().__init__(code, kind, seed)
        self.key = f"{SEED}:{code}:{kind}:{seed}"
        self.rng = random.Random(self.key)


def leaving(code: str, kind: str, one: Day, scores: fs.Scores) -> list[int]:
    """Who leaves in one draw of one day."""

    pool, gone, score = one.known(code), one.made[code].out, scores.on(one.day)
    if kind == "size":
        wanted = Counter(one.size[n] for n in gone)
        return [
            n
            for third, count in sorted(wanted.items())
            for n in es.drawn([n for n in pool if one.size[n] == third], count, score)
        ]
    if kind == "industry":
        return es.drawn(pool, len(gone), lambda n: (score(one.industry[n]), score(n)))
    return es.drawn(pool, len(gone), score)


def twin_deltas(
    code: str, kind: str, days: Sequence[Day], nets: Sequence[fs.Nets], base: float
) -> list[float]:
    """Per seed, the mean net a trade of H2's 20 less the names drawn plus the
    definition's own names in, less H2's."""

    fixed, places = [], 0
    for d, known in zip(days, nets, strict=True):
        mine = [fs.value(known[n]) for n in (*d.ranked[:TOP], *d.made[code].into)]
        held = [v for v in mine if v is not None]
        fixed.append(math.fsum(held))
        places += len(held)
    total, out = math.fsum(fixed), []
    for seed in range(SEEDS):
        scores = Scores(code, kind, seed)
        gone = [
            v
            for d, known in zip(days, nets, strict=True)
            for n in leaving(code, kind, d, scores)
            if (v := fs.value(known[n])) is not None
        ]
        out.append((total - math.fsum(gone)) / (places - len(gone)) - base)
    return out


def scored(
    deltas: Mapping[str, Mapping[str, Sequence[float]]], actual: Mapping[str, float]
) -> dict[str, dict[str, Any]]:
    """Each draw's batch of both definitions; a draw BLOCK does not have takes
    BLOCK's by the year, so that no bar is of one definition alone."""

    return {
        kind: fs.standardised(
            {code: deltas[code].get(kind, deltas[code]["year"]) for code in CODES},
            actual,
        )
        for kind in DRAW_NAMES
    }


def chances(code: str, kind: str, days: Sequence[Day]) -> list[dict[int, float]]:
    """Each name's chance to leave in one draw; of ``industry`` the share of the
    same seeds."""

    if kind == "industry":
        counts: list[Counter] = [Counter() for _ in days]
        for seed in range(SEEDS):
            scores = Scores(code, kind, seed)
            for count, d in zip(counts, days, strict=True):
                count.update(leaving(code, kind, d, scores))
        return [{n: c / SEEDS for n, c in count.items()} for count in counts]
    out = []
    for d in days:
        pool, third = d.known(code), d.size if kind == "size" else {}
        gone = Counter(third.get(n) for n in d.made[code].out)
        of = Counter(third.get(n) for n in pool)
        out.append({n: gone[third.get(n)] / of[third.get(n)] for n in pool})
    return out


# --- money ------------------------------------------------------------------------------------


def expected(
    code: str,
    days: Sequence[Day],
    nets: Sequence[fs.Nets],
    chance: Sequence[Mapping[int, float]],
) -> list[tuple[float, float]]:
    """Each date's (sum, trades) of the average twin."""

    out = []
    for d, known, each in zip(days, nets, chance, strict=True):
        names = (*d.ranked[:TOP], *d.made[code].into)
        ((total, trades),) = es.added([[fs.value(known[n]) for n in names]])
        lost = [(p, v) for n, p in each.items() if (v := fs.value(known[n])) is not None]  # fmt: skip
        out.append(
            (
                total - math.fsum(p * v for p, v in lost),
                trades - math.fsum(p for p, _ in lost),
            )
        )
    return out


def arm(
    days: Sequence[Day],
    nets: Sequence[fs.Nets],
    names: Callable[[Day], Iterable[int]],
    how: Callable[[fs.Net | None], float | None] = fs.value,
) -> list[list[float | None]]:
    return [[how(k[n]) for n in names(d)] for d, k in zip(days, nets, strict=True)]


def parts_of(
    code: str,
    days: Sequence[Day],
    nets: Sequence[fs.Nets],
    chance: Sequence[Mapping[int, float]],
) -> dict[str, Any]:
    """The difference to H2 in two: who left (the definition less its average
    twin) and who came in (the average twin less H2)."""

    mine = es.added(arm(days, nets, lambda d: d.made[code].names))
    base = es.added(arm(days, nets, lambda d: d.ranked[:TOP]))
    mean = expected(code, days, nets, chance)
    return {
        half: {
            "who_left": es.between(es.rated(mine[p]), es.rated(mean[p])),
            "who_came": es.between(es.rated(mean[p]), es.rated(base[p])),
        }
        for half, p in fs.halves(days).items()
    }


def by_industry(days: Sequence[Day], nets: Sequence[fs.Nets]) -> dict[str, Any]:
    """LONE's places left and stayed, an industry a row, and what leaving adds to
    H2's mean: (H2's mean − the place's net) over all of H2's trades."""

    base = fs.group(arm(days, nets, lambda d: d.ranked[:TOP]))
    out = {}
    for label in sorted({g for d in days for g in d.industry.values()}):

        def places(d: Day, left: bool, label: str = label) -> list[int]:
            gone = d.made["LONE"].out
            return [
                n
                for n in d.ranked[:TOP]
                if d.industry.get(n) == label and (n in gone) == left
            ]

        gone = fs.group(arm(days, nets, lambda d: places(d, True)))
        kept = fs.group(arm(days, nets, lambda d: places(d, False)))
        if not gone["places"] and not kept["places"]:
            continue
        adds = gone["trades"] and gone["trades"] * (base["net"] - gone["net"])
        out[label] = {"out": gone, "stayed": kept, "adds": adds / base["trades"]}
    return out


def listed_only(
    days: Sequence[Day], nets: Sequence[fs.Nets], exchange: Mapping[int, str]
) -> dict[str, Any]:
    """BLOCK's list against H2's, the TWSE names of both alone."""

    def of(names: Callable[[Day], Sequence[int]]) -> list[list[float | None]]:
        return arm(days, nets, lambda d: [n for n in names(d) if exchange[n] == "TWSE"])

    mine, base = of(lambda d: d.made["BLOCK"].names), of(lambda d: d.ranked[:TOP])
    return {
        half: {
            "BLOCK": fs.group(mine[p]),
            "H2": fs.group(base[p]),
            "gap": fs.gap(mine[p], base[p]),
        }
        for half, p in fs.halves(days).items()
    }


def reading(score: float, bar: float, each: Mapping[str, float]) -> str:
    """Fixed before any return (ruling 8279694714, 第 3 點)."""

    if score > bar:
        return "分數過線"
    if all(v > bar for v in each.values()):
        count = {2: "兩", 4: "四"}[len(each)]
        return f"{count}種抽法都過，打過集中程度的折扣後沒過，不提名"
    if all(each[k] > bar for k in fs.KINDS):  # so one of LONE's own did not pass
        return "只贏一檔一檔抽的兩種：差別來自產業，不提名"
    return "分數沒過線，不提名"


def measured(
    ctx: er.Context, days: Sequence[Day], progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[fs.Nets]]:
    """(the fields of ``screen results``, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    nets: list[fs.Nets] = []
    for d in days:
        asked = dict.fromkeys(d.ranked[:TOP])
        for code in CODES:
            asked.update(dict.fromkeys(d.made[code].into))
            asked.update(dict.fromkeys(es.groups_of(code)["next_ranks"](d)))
        nets.append({n: fs.net_of(ctx.market.quote, n, d.at + 1, last) for n in asked})
    progress("trades")
    halves = fs.halves(days)
    lists: dict[str, Callable[[Day], Sequence[int]]] = {"H2": lambda d: d.ranked[:TOP]}
    for code in CODES:
        lists[code] = lambda d, code=code: d.made[code].names
    lines = {}
    for key, names in lists.items():
        lines[key] = {"all": es.curve(ctx, days, nets, names, last)}
        for half in ("first", "second"):
            part = halves[half]
            end = days[part][-1].at + HOLD  # its own account, to its last due session
            lines[key][half] = es.curve(ctx, days[part], nets[part], names, end, False)
    progress("curves")

    def won(net: fs.Net | None) -> float | None:
        return None if net is None else float(net.value > 0)

    base = arm(days, nets, lists["H2"])
    base_won = arm(days, nets, lists["H2"], won)
    results, blocks = {}, {}
    for code in CODES:
        mine = arm(days, nets, lists[code])
        mine_won = arm(days, nets, lists[code], won)
        gaps = {h: fs.gap(mine[p], base[p]) for h, p in halves.items()}
        whole = fs.group(mine)
        returns = lines[code]["all"]["returns"], lines["H2"]["all"]["returns"]
        results[code] = {
            "first_delta": gaps["first"]["mean"],
            "second_delta": gaps["second"]["mean"],
            "mean_delta": gaps["all"]["mean"],
            "win_rate": whole["win_rate"],
            "drawdown": lines[code]["all"]["max_drawdown"],
            "turnover": lines[code]["all"]["turnover"],
            "coverage": whole["trades"] / (TOP * len(days)),
            "beat_20d": ss.share(ss.wins(*returns)),
        }
        blocks[code] = {
            "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
            "gaps": gaps,
            "win_gaps": {h: fs.gap(mine_won[p], base_won[p]) for h, p in halves.items()},
            # a name's chance is the same in both of first_screen's draws
            "parts": {
                kind: parts_of(code, days, nets, chances(code, kind, days))
                for kind in DRAWS[code]
                if kind != "day"
            },
            "who": es.who(code, days, nets),
            "other_rules": {
                name: fs.pooled(arm(days, nets, lists[code], how))
                - fs.pooled(arm(days, nets, lists["H2"], how))
                for name, how in es.CHANGE.items()
            },
        }  # fmt: skip
    exchange = {n: row[0] for n, row in ctx.market.panel.symbols.items()}
    blocks["LONE"]["industries"] = by_industry(days, nets)
    blocks["BLOCK"]["listed_only"] = listed_only(days, nets, exchange)
    progress("definitions")
    deltas: dict[str, dict[str, list[float]]] = {code: {} for code in CODES}
    for code in CODES:
        for kind in DRAWS[code]:
            deltas[code][kind] = twin_deltas(code, kind, days, nets, fs.pooled(base))
            progress(f"twins-{kind}-{code}")
    twins = scored(deltas, {code: results[code]["mean_delta"] for code in CODES})
    bar = max(one["threshold"] for one in twins.values())
    for code in CODES:
        each = {kind: twins[kind]["each"][code]["score"] for kind in DRAWS[code]}
        raw = min(each.values())
        results[code]["score"] = es.lower(raw, DISCOUNT[code])
        blocks[code]["scores"] = {
            "each": each,
            "raw": raw,
            "discount": DISCOUNT[code],
            "discounted": raw / DISCOUNT[code],
            "reads": reading(results[code]["score"], bar, each),
        }
    order = {code: results[code] for code in sorted(CODES, reverse=True)}
    return (
        {"best_random_p95": bar, "results": results},
        {
            "H2": {"groups": {h: fs.group(base[p]) for h, p in halves.items()}},
            "definitions": blocks,
            "curves": {
                key: {
                    h: {k: v for k, v in one.items() if k != "returns"}
                    for h, one in mine.items()
                }
                for key, mine in lines.items()
            },
            "twins": twins,
            "nominated": fs.nominate(order, bar),  # a tie goes to the last code
        },
        nets,
    )


# --- what is frozen ------------------------------------------------------------------------------

WALKED = (es, fs, mg)  # followed all the way, as this file; other tools one step


def _ours(module: ModuleType) -> bool:
    path = getattr(module, "__file__", None)
    return bool(path) and Path(path).resolve().parent == Path(__file__).resolve().parent


def covered(roots: Iterable[str] = ("build", "measured", "discount_of", "stopped_by")):
    """{module.name: its source or value} of everything ``roots`` come from: each
    name of a research tool a function's source mentions, and so on through this
    file and ``WALKED``."""

    here, found = sys.modules[__name__], {}

    def follow(source: str, home: ModuleType) -> None:
        for node in ast.walk(ast.parse(textwrap.dedent(source))):
            if isinstance(node, ast.Name) and hasattr(home, node.id):
                add(home, node.id)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                module = getattr(home, node.value.id, None)
                if isinstance(module, ModuleType) and _ours(module):
                    add(module, node.attr)

    def text(value: Any, home: ModuleType) -> Any:
        if isinstance(value, Mapping):
            return [[text(k, home), text(v, home)] for k, v in value.items()]
        if isinstance(value, (set, frozenset)):
            return sorted(repr(v) for v in value)
        if isinstance(value, (list, tuple)):
            return [text(v, home) for v in value]
        if inspect.isroutine(value):
            source = inspect.getsource(value)
            maker = sys.modules[value.__module__]
            if value.__name__ != "<lambda>" and (maker is here or maker in WALKED):
                follow(source, maker)
            return source
        return repr(value)

    def add(module: ModuleType, name: str) -> None:
        thing = getattr(module, name)
        if isinstance(thing, ModuleType) or typing.get_origin(thing) is not None:
            return
        maker = module
        if inspect.isroutine(thing) or inspect.isclass(thing):
            maker = sys.modules.get(thing.__module__)
            if maker is None or not _ours(maker):
                return  # the standard library's
        elif getattr(type(thing), "__module__", "") in ("typing", "__future__"):
            return
        # run as a script this file is ``__main__``: the same key either way
        key = f"{TOOL if module is here else module.__name__}.{name}"
        if key in found:
            return
        found[key] = ""
        if inspect.isroutine(thing) or inspect.isclass(thing):
            found[key] = inspect.getsource(thing)
            if maker is here or maker in WALKED:
                follow(found[key], maker)
        else:
            found[key] = json.dumps(text(thing, module), ensure_ascii=False)

    for root in roots:
        add(here, root)
    for name in ("SLIPPAGE", "FEE", "TAX"):
        add(pr, name)
    return found


def definitions_sha256() -> str:
    body = {"version": VERSION, "covered": covered()}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen() -> dict[str, Any]:
    """The batch for ``topic_index.py screen freeze``."""

    signals = {
        "BLOCK": f"T−{BLOCK_SESSIONS}～T−1 的交易日內有任一天，鉅額成交的股數加權均價同時低於當天收盤與前一天收盤"
        "（遇除權息、減資換成當天的基準）；上櫃沒有資料，沒有值",
        "LONE": "同一天的 X4 或 F2 前 20 名裡，沒有另一檔同產業的股票（自己在裡面不算）；產業用 T 當天以前最新的"
        "官方逐月成員表，不在表裡或分類是後來才有的沒有值",
    }  # fmt: skip
    rest = (
        "；成立就拿掉，不限檔數，沒有值的留下；從 H2 第 21 名起依序遞補到 20 檔，"
        "遞補的也不能符合同一個條件"
    )
    draws = "；".join(
        f"{code}：" + "、".join(DRAW_NAMES[kind] for kind in DRAWS[code])
        for code in CODES
    )
    return {
        "batch": f"{DESIGN}-1",
        "decision": DECISION,
        "base": "H2（explore_research X2：high_gap_240 大者先，N＝20、K＝60）",
        "size": TOP,
        "days": HOLD,
        "seed": SEED,
        "control": (
            "H2 原名單；同一天從 H2 的 20 檔裡有值的股票隨機拿掉同樣檔數、補進和定義當天相同的股票，"
            f"{SEEDS} 個種子，種子字串 {SEED}:<代號>:<抽法>:<0～{SEEDS - 1}>；抽法 {draws}"
            "（同產業規模組：產業依當月上市櫃家數等數分三組，每組拿掉和定義當天相同的檔數，每檔每年一個亂數；"
            "整個產業一起：每年給每個產業一個亂數，照順序整個產業拿掉，最後一個可以只拿一部分）；"
            "差減自己隨機名單的平均、除以標準差成分數，取各抽法最低的；"
            "每種抽法的門檻是每個種子兩個定義最高分的第 95 百分位，只有 LONE 有的兩種和 BLOCK 的每年重抽配成一批，"
            "四個門檻取最高的，兩個定義都用它；分數再除以集中程度的折扣（"
            + "、".join(f"{code} {DISCOUNT[code]}" for code in CODES)
            + "；同一檔一年內被拿掉的名單日數，實際除以每年重抽，開平方，小於 1 當 1），"
            "取原本的與打過折的較低的一個；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": code,
                "role": "排除",
                "signal": f"{signals[code]}{rest}；{TOOL} 第 {VERSION} 版 {definitions_sha256()[:8]}",
                "direction": "每筆扣成本後平均比 H2 高",
            }
            for code in CODES
        ],
    }  # fmt: skip


# --- the inventory: names and dates only ------------------------------------------------------


def discount_of(block: Mapping[str, Any]) -> float:
    return es.discount_of(block)


class Spread:
    """How much the places a name, and an industry, loses in a year differ from one
    seed to the next: what a random list's noise comes from."""

    def __init__(self) -> None:
        self.sums = [Counter(), Counter()]
        self.squares = [Counter(), Counter()]
        self.seeds = 0

    def add(self, names: Counter, industries: Counter) -> None:
        self.seeds += 1
        for at, one in enumerate((names, industries)):
            self.sums[at].update(one)
            self.squares[at].update({k: v * v for k, v in one.items()})

    def variance(self, correlation: float) -> float:
        each = [
            math.fsum(
                self.squares[at][k] / self.seeds - (total / self.seeds) ** 2
                for k, total in self.sums[at].items()
            )
            for at in (0, 1)
        ]
        return (1 - correlation) * each[0] + correlation * each[1]


def together(days: Sequence[Day], gone: Sequence[Sequence[int]]) -> dict[str, Any]:
    """How much the places taken out hang together."""

    places = sum(map(len, gone))
    pairs, names, industries = 0, Counter(), Counter()
    for d, out in zip(days, gone, strict=True):
        # without an industry a name is its own
        mine = Counter(d.industry.get(n, n) for n in out)
        pairs += sum(c * (c - 1) for c in mine.values())
        names.update((d.day.year, n) for n in out)
        industries.update({(d.day.year, g): c for g, c in mine.items()})
    return {
        "same_industry_a_place": pairs / places,
        "dates_out_a_name_a_year": places / len(names),
        "industry_years": places**2 / sum(c * c for c in industries.values()),
        "counts": (names, industries),
    }


def visible(
    days: Sequence[Day], code: str, spreads: Mapping[str, Spread], discount: float
) -> dict[str, Any]:
    """How large a difference could be told, from the names alone: #2004's published
    deviation scaled to the draw by the year (``exclude_screen.visible``), then to the
    other draws by ``Spread``, for several correlations within an industry.  Not for
    ``day``: a name's returns on neighbouring dates are alike, which this leaves out."""

    mine = statistics.fmean(
        es.spread(len(d.made[code].out), len(d.known(code))) for d in days
    )
    share = statistics.fmean(len(d.made[code].out) for d in days) / TOP
    year = es.KNOWN_STDEV * math.sqrt(mine / es.spread(es.KNOWN_OUT, TOP))
    out = {}
    for kind, spread in spreads.items():
        if kind == "day":
            continue
        out[kind] = {}
        for c in CORRELATIONS:
            stdev = year * math.sqrt(spread.variance(c) / spreads["year"].variance(0))
            needed = KNOWN_BAR * stdev * discount
            out[kind][str(c)] = {
                "stdev": stdev,
                "to_pass": needed,
                "to_pass_a_name_out": needed / share,
                "four_in_five_a_name_out": (needed + 0.8416 * stdev) / share,
            }
    return out


def inventory(days: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    result: dict[str, Any] = {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        "definitions": {},
    }
    for code in CODES:
        made = [d.made[code] for d in days]
        deepest = sorted(max(rank for _, rank in m.source.values()) for m in made)
        mine = together(days, [m.out for m in made])
        mine.pop("counts")
        counted = es.counted(days, code)
        block: dict[str, Any] = {
            **counted,
            "no_answer": sum(counted["missing"].values()),
            "a_day_halves": {
                half: statistics.fmean(len(m.out) for m in made[p])
                for half, p in fs.halves(days).items()
            },
            "dates_under_20": sum(len(m.names) < TOP for m in made),
            "deepest_rank": deepest[-1],
            "deepest_rank_p95": fs.percentile_95(deepest),
            "dates_past_rank_25": sum(r > 25 for r in deepest),
            "passed_over_a_day": statistics.fmean(m.jumps["H2"] for m in made),
            "into_without_an_answer": sum(
                d.answers[code][n][0] is None for d in days for n in d.made[code].into
            ),
            "fewest_ranks_kept": min(len(d.ranked) for d in days),
            "kept": FEWEST <= counted["a_day"] <= MOST,
            **mine,
        }
        spreads = {}
        for kind in DRAWS[code]:
            spread, each = Spread(), []
            for seed in range(SEEDS):
                scores = Scores(code, kind, seed)
                one = together(days, [leaving(code, kind, d, scores) for d in days])
                spread.add(*one.pop("counts"))
                each.append(one)
            spreads[kind] = spread
            block[f"random_{kind}"] = {
                key: statistics.fmean(one[key] for one in each) for key in each[0]
            }
        block["discount"] = discount_of(block)
        block["visible"] = visible(days, code, spreads, block["discount"])
        result["definitions"][code] = block
    result["both"] = sum(
        len({*d.made["BLOCK"].out} & {*d.made["LONE"].out}) for d in days
    )
    split = total = 0
    for d in days:
        left = defaultdict(set)
        for n in d.known("LONE"):
            left[d.industry[n]].add(n in d.made["LONE"].out)
        total += len(left)
        split += sum(len(v) > 1 for v in left.values())
    result["industry_days"] = {"all": total, "split": split}
    result["lone_by_industry"] = {
        label: {"out": out, "places": places}
        for label, (out, places) in sorted(
            {
                label: (
                    sum(d.industry[n] == label for d in days for n in d.made["LONE"].out),
                    sum(d.industry.get(n) == label for d in days for n in d.ranked[:TOP]),
                )
                for label in {g for d in days for g in d.industry.values()}
            }.items(),
            key=lambda row: (-row[1][0], row[0]),
        )
    }  # fmt: skip
    return result


def stopped_by(found: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on."""

    asked = [("dates", found["signal_dates"], APPROVED_DATES), ("both", found["both"], BOTH)]  # fmt: skip
    for code in CODES:
        mine = found["definitions"][code]
        asked += [
            (f"{code} places", mine["out"], APPROVED[code]),
            (f"{code} places without an answer", mine["no_answer"], NO_ANSWER[code]),
            (f"{code} discount", mine["discount"], DISCOUNT[code]),
            (f"{code} dates under 20", mine["dates_under_20"], 0),
            (f"{code} {FEWEST} to {MOST} a day", mine["kept"], True),
        ]
    return [f"{what}: {got}, not {want}" for what, got, want in asked if got != want]


# --- the command line ------------------------------------------------------------------------------


def write_names(out: Path, name: str, panel: lib.Panel, days, nets=None) -> None:
    """Every name of H2's 20 or bought by a definition (``nets``: and the next ranks
    it is compared with), its answers, and with ``nets`` its net return."""

    rows = []
    for at, d in enumerate(days):
        mine = {*d.ranked[:TOP], *(n for code in CODES for n in d.made[code].into)}
        known = None if nets is None else nets[at]
        for rank, n in enumerate(d.ranked, 1):
            if n not in (mine if known is None else known):
                continue
            row = [d.day, rank, *panel.symbols[n][:2], d.industry.get(n, ""), d.size.get(n, "")]  # fmt: skip
            for code in CODES:
                hit = d.answers[code][n][0]
                row += ["" if hit is None else int(hit), int(n in d.made[code].source)]
            if known is not None:
                net = known[n]
                row += ["", ""] if net is None else [f"{net.value:.10f}", int(net.overdue)]  # fmt: skip
            rows.append(row)
    heads = [f"{code}_{k}" for code in CODES for k in ("holds", "held")]
    mg.write_rows(
        out / name,
        ["signal_date", "rank", "exchange", "symbol", "industry", "size_third", *heads,
         *([] if nets is None else ["net", "overdue"])],
        rows,
    )  # fmt: skip


def run(
    db: Path, source: Path, out: Path, freeze: Path | None,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:  # fmt: skip
    started, timings = time.monotonic(), {}

    def lap(name: str) -> None:
        timings[name] = round(time.monotonic() - started - sum(timings.values()), 1)
        progress(f"{name}: {timings[name]} s")

    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "design": DESIGN,
        "label": LABEL,
        "definitions_sha256": definitions_sha256(),
        "tool_commit": er.tool_commit(),
    }
    ec.write_json(out / "definitions.json", frozen())
    ec.write_json(out / "covered.json", covered())
    ctx = er.load_context(db, er.LOAD_FROM, LAST, out / "raw")
    lap("load")
    days = build(ctx, db, source)
    write_names(out, "seats.csv", ctx.market.panel, days)
    lap("lists")
    report["inventory"] = inventory(days)
    ec.write_json(out / "inventory.json", report)
    lap("inventory")
    problems = stopped_by(report["inventory"])
    if problems:
        raise ScreenError("; ".join(problems))
    if freeze is not None:
        report["h2_again"] = fs.same_as_864(ctx, db, source, out)
        lap("h2-again")
        fields, blocks, nets = measured(ctx, days, lap)
        report.update(fields, **blocks)
        ec.write_json(
            out / "screen.json",  # for topic_index.py screen results
            {
                "batch": frozen()["batch"],
                "sha256": json.loads(freeze.read_text(encoding="utf-8"))["sha256"],
                "segment": "探索段",
                **fields,
            },
        )
        ec.write_json(out / "report.json", report)
        write_names(out, "names.csv", ctx.market.panel, days, nets)
        (out / "summary.md").write_text(
            "\n".join(summary_lines(report)) + "\n", encoding="utf-8"
        )
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    results, blocks, twins = report["results"], report["definitions"], report["twins"]
    main, draws, halves, parts, groups, gaps, rules = [], [], [], [], [], [], []
    for code in CODES:
        r, b = results[code], blocks[code]
        s = b["scores"]
        main.append(
            [code, NAMES[code], f"{report['inventory']['definitions'][code]['a_day']:.2f}",
             *ranges(b["gaps"]["all"]), pct(r["win_rate"], 1), pct(r["drawdown"]),
             f"{r['turnover']:.2f}", pct(r["coverage"], 1), pct(r["beat_20d"], 1),
             f"{s['raw']:.2f}／{s['discounted']:.2f}（÷ {s['discount']:.2f}）",
             f"{r['score']:.2f}", s["reads"]]
        )  # fmt: skip
        for kind in DRAWS[code]:
            t = twins[kind]["each"][code]
            draws.append([code, DRAW_NAMES[kind], points(t["mean"]), points(t["stdev"]),
                          f"{t['score']:.2f}", pct(t["at_least"], 1),
                          f"{twins[kind]['threshold']:.2f}"])  # fmt: skip
        rules.append([code, *(points(v) for v in b["other_rules"].values())])
        for half, name in es.HALF.items():
            g, line = b["groups"][half], report["curves"][code][half]
            halves.append([code, name, g["trades"], pct(g["net"]), *ranges(b["gaps"][half]),
                           pct(g["win_rate"], 1), *ranges(b["win_gaps"][half]),
                           pct(line["max_drawdown"]), f"{line['turnover']:.2f}"])  # fmt: skip
            for kind, each in b["parts"].items():
                title = "一檔一檔抽" if kind == "year" else DRAW_NAMES[kind]
                parts.append([code, title, name, *ranges(each[half]["who_left"]),
                              *ranges(each[half]["who_came"])])  # fmt: skip
            mine = b["who"][half]
            groups += [[code, name, es.GROUPS[k], v["trades"], pct(v["net"]), pct(v["win_rate"], 1)]
                       for k, v in mine["groups"].items() if v["trades"]]  # fmt: skip
            gaps += [[code, name, es.GAPS[k], v["dates"], *ranges(v["gap"])]
                     for k, v in mine["gaps"].items()]  # fmt: skip
    listed = [
        [es.HALF[h], one["BLOCK"]["trades"], pct(one["BLOCK"]["net"]), one["H2"]["trades"],
         pct(one["H2"]["net"]), *ranges(one["gap"])]
        for h, one in blocks["BLOCK"]["listed_only"].items()
    ]  # fmt: skip

    def cells(one: Mapping[str, Any]) -> list[Any]:
        if not one["trades"]:
            return [0, "—", "—"]
        return [one["trades"], pct(one["net"]), pct(one["win_rate"], 1)]

    industries = [
        [label, *cells(one["out"]), *cells(one["stayed"]), points(one["adds"])]
        for label, one in sorted(
            blocks["LONE"]["industries"].items(),
            key=lambda row: (-row[1]["out"]["trades"], row[0]),
        )
    ]
    base, lines = report["H2"]["groups"], report["curves"]["H2"]
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    return [
        f"# 第四批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同",
        *(f"- H2 {name}：每筆 {pct(base[h]['net'])}，勝率 {pct(base[h]['win_rate'], 1)}，最大回撤 "
          f"{pct(lines[h]['max_drawdown'])}，年換手 {lines[h]['turnover']:.2f}" for h, name in es.HALF.items()),
        f"- 提名門檻 {report['best_random_p95']:.2f}：四種抽法各自的門檻取最高的，兩個定義都用它；"
        "分數取自己各抽法最低的，再和打過折的取較低的",
        f"- 提名：{report['nominated'] or '沒有，整批停'}",
        "- 「20 日視窗贏 H2」是每個 20 個交易日的窗裡報酬高於 H2 的比例，不是贏過大盤或母體，也不是每筆的勝率",
        "- 讀報酬前寫死：提名用的分數沒過就不提名，和 H2 的差再大也一樣；LONE 拿掉的是整個產業，只贏一檔一檔抽的兩種時"
        "寫「差別來自產業」，不寫「有同業支持比較好」",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和 H2 比，每筆扣成本後", "",
        *hp.table(["代號", "定義", "每天拿掉", *heads, "勝率", "最大回撤", "年換手", "買到的席次", "20 日視窗贏 H2",
                   "最低的分數：原本／打過折", "提名用的分數", "照事先寫死的規則"], main),
        "", "## 每種隨機抽法", "",
        *hp.table(["代號", "抽法", "隨機名單平均（百分點）", "標準差", "分數", "隨機 ≥ 實際", "這種抽法的門檻"], draws),
        "", "## 前半與後半", "",
        *hp.table(["代號", "段", "筆數", "每筆", *heads, "勝率", "勝率" + heads[0], *heads[1:], "最大回撤", "年換手"], halves),
        "", "## 差在拿掉誰，還是遞補的本來就比較好", "",
        "拿掉誰＝定義 − 平均的隨機名單；遞補＝平均的隨機名單 − H2。兩個加起來就是上表的差。", "",
        *hp.table(["代號", "隨機名單", "段", *("拿掉誰：" + h for h in heads), *("遞補：" + h for h in heads)], parts),
        "", "## 拿掉的、遞補的、留下的", "",
        *hp.table(["代號", "段", "哪些", "筆數", "每筆", "勝率"], groups),
        "", *hp.table(["代號", "段", "比較", "兩邊都有的天數", *heads], gaps),
        "", "## BLOCK 只看上市", "",
        *hp.table(["段", "BLOCK 筆數", "每筆", "H2 筆數", "每筆", *heads], listed),
        "", "## LONE 按產業（全期，只列出）", "",
        "最後一欄＝（H2 平均 − 拿掉的每筆）× 拿掉的筆數 ÷ H2 全部筆數。", "",
        *hp.table(["產業", "拿掉筆數", "每筆", "勝率", "留下筆數", "每筆", "勝率", "拿掉它的影響（百分點）"], industries),
        "", "## 換一種算法，和 H2 的差（百分點）", "",
        *hp.table(["代號", "主要算法", "賣不掉的不算", "賣不掉的全部賠光", "買不到的算 0"], rules),
    ]  # fmt: skip


def freeze_problems(path: Path) -> list[str]:
    """The published freeze must be of exactly these definitions."""

    if not DECISION:
        return ["the definitions are not approved yet: --inventory only"]
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{path}: {error}"]
    mine = frozen()
    same = kept.get("definition") == mine
    if not same or kept.get("sha256") != topic_index.definition_hash(mine):
        return [f"{path} is not the freeze of these definitions"]
    return []


def main(argv: list[str] | None = None) -> int:
    parser = es._parser()  # the same five options
    parser.prog, parser.description = f"{TOOL}.py", __doc__
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    db, out = Path(args.db), Path(args.out)
    freeze = None if args.inventory else Path(args.freeze)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    problems += ms.members_problems(ms.members_path(db))
    if freeze is not None:
        problems += freeze_problems(freeze)
    if out.is_dir() and any(out.iterdir()):
        problems.append(f"{out} is not empty")
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        run(db, Path(args.source), out, freeze,
            lambda text: print(text, file=sys.stderr, flush=True))  # fmt: skip
    except ScreenError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return ss.STOP
    print(json.dumps({"out": str(out.resolve()), "inventory": args.inventory}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
