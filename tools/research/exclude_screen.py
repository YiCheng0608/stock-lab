"""The third cheap screen: leave the names with a warning out of H2's 20 (#2014).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  At most one definition is nominated, and at most for forward watching.

- **Base**: the frozen H2, 20 names, 60 sessions, bought at the open after T.
- **Warnings** (``CODES``), each alone, every name it holds for leaves, however many:
  ``DIR`` the directors' share of the company in the newest monthly report is below
  the report before; ``NOTE`` an 注意 notice in the 30 sessions before T; ``FINO`` a
  change of the finance or accounting officer announced in the 240 sessions before
  T, amendments left out; ``ACCR`` operating income less operating cash flow of the
  newest four quarters is above 0 (a financial company has no such number).
  Only what was published *before* T is read.  Without an answer a name stays.
- **Who comes in**: H2's next ranks, from 21 on, that the same warning does not hold
  for (no answer: it may come in), as many as left.
- **Random twins**: the same day, as many names out, drawn from those of H2's 20
  that have an answer, and the definition's own names in: the two lists differ only
  in who left.  Two kinds of draw (``first_screen.KINDS``).  ``ACCR``'s twins drawn
  from all 20 are listed beside it: they also take out financial companies, which
  the warning never can.

The score is the lower of ``first_screen``'s and the same one discounted for how long
a warning keeps one name out (``DISCOUNT``).  Threshold, nomination, a trade's net return and the reconciliation with
#864, which comes before any definition is measured (exit 3), are
``first_screen``'s, imported.  ``--inventory`` stops at names and dates: no bar
after T is asked for and no return is computed.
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
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round23_research as r23  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2014"
TOOL = "exclude_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8276992363"
DECISION = _ISSUE + "2014#issuecomment-8278138872"  # empty: --inventory only
LABEL = fs.LABEL

TOP, HOLD, LAST = fs.TOP, fs.HOLD, fs.LAST
DEEP = 80  # H2's ranks kept; a day that would need more stops the run
NOTE_SESSIONS = 30
OFFICER_SESSIONS = 240
STALE_DAYS = 200  # a newest quarter that ended longer ago than this is no answer
OLD_MONTHS = 2  # a month's report is out from the 18th of the next: two at most
OFFICERS = ("財務主管", "會計主管")
FEWEST, MOST = 2, 10  # names out a day, on average: outside it a definition is dropped
MIN_DEFINITIONS = 2
SEEDS = 1_000
CODES = ("DIR", "NOTE", "FINO", "ACCR")
ALSO_ALL = ("ACCR",)  # twins drawn from all 20 as well, listed only
NAMES = {
    "DIR": "董監持股比例下降",
    "NOTE": "30 個交易日內公布過注意",
    "FINO": "240 個交易日內財務或會計主管異動",
    "ACCR": "近 4 季應計項目為正",
}
# evidence/1314/exclude-sources/count.out: H2's 20 on the 1,321 dates of three lists
RECOUNT_DATES = 1321
RECOUNT = {"DIR": 3882, "NOTE": 3229, "FINO": 4997, "ACCR": 5484}
# the places the approval is for, on the 1,262 dates of this screen
APPROVED = {"DIR": 3769, "NOTE": 3087, "FINO": 4808, "ACCR": 5257}
# #2004's published deviation of a random exclusion of 5 of 20, drawn by the year
# (REV; stock-lab-data/evidence/2004/out/run1/report.json), to size this batch's
KNOWN_STDEV, KNOWN_OUT = 0.001311622691039667, 5
KNOWN_BAR = 2.27

# A warning that keeps the same name out for months rests on fewer names than its
# twins drawn by the year, so its score is divided by the root of (dates out a name
# and year, the warning's ÷ the twins'), never by less than 1.  From the names alone
# (the inventory's ``SEEDS`` draws), fixed before any return; counted again in every run.
DISCOUNT = {"DIR": 1.0, "NOTE": 1.0, "FINO": 1.2605, "ACCR": 1.0748}

ScreenError = fs.ScreenError


# --- the warnings ------------------------------------------------------------------------


@dataclass(frozen=True)
class Quarter:
    known: str
    operating: float | None
    cash: float | None
    industry: str | None


@dataclass
class Facts:
    """What was published, by name; dates as ISO text, each list in date order."""

    sessions: list[str]
    notices: Mapping[int, list[str]]
    officers: Mapping[int, list[str]]
    quarters: Mapping[int, Mapping[str, Quarter]]  # by the quarter's last day
    # (published, month, directors' %, shares they added, shares they sold)
    months: Mapping[int, list[tuple[str, str, float | None, int | None, int | None]]]


def since(dates: Sequence[str], first: str, day: str) -> bool:
    """Is one of ``dates`` on ``first`` or later and before ``day``?"""

    at = bisect_left(dates, first)
    return at < len(dates) and dates[at] < day


def month_of(text: str) -> int:
    return int(text[:4]) * 12 + int(text[5:7])


def directors(facts: Facts, name: int, at: int) -> tuple[bool | None, str]:
    """The newest two reports published before T, of two months in a row and the
    newest at most ``OLD_MONTHS`` before T's; ``sold`` or ``diluted`` says whether
    the directors sold more than they bought in the newest month."""

    rows = facts.months.get(name, [])
    n = bisect_left(rows, (facts.sessions[at],))
    if n < 2:
        return None, "no report"
    now, before = rows[n - 1], rows[n - 2]
    if month_of(facts.sessions[at]) - month_of(now[1]) > OLD_MONTHS:
        return None, "old report"
    if month_of(now[1]) - month_of(before[1]) != 1:
        return None, "a month missing"
    if now[2] is None or before[2] is None:
        return None, "no share"
    if now[3] is None or now[4] is None:
        why = "unknown"
    else:
        why = "sold" if now[4] > now[3] else "diluted"
    return now[2] < before[2], why


def noticed(facts: Facts, name: int, at: int) -> tuple[bool, str]:
    first = facts.sessions[at - NOTE_SESSIONS]
    return since(facts.notices.get(name, []), first, facts.sessions[at]), ""


def officer(facts: Facts, name: int, at: int) -> tuple[bool, str]:
    first = facts.sessions[at - OFFICER_SESSIONS]
    return since(facts.officers.get(name, []), first, facts.sessions[at]), ""


def accruals(facts: Facts, name: int, at: int) -> tuple[bool | None, str]:
    """Year-to-date amounts: the newest quarter, plus last year's whole, less
    last year's same quarter."""

    day = facts.sessions[at]
    known = {e: q for e, q in facts.quarters.get(name, {}).items() if q.known < day}
    if not known:
        return None, "no quarter"
    end = max(known)
    if (date.fromisoformat(day) - date.fromisoformat(end)).days > STALE_DAYS:
        return None, "old quarter"
    if known[end].industry in r23.FINANCIAL_CODES:
        return None, "financial"
    used = [(1, known[end])]
    if not end.endswith("-12-31"):
        before = int(end[:4]) - 1
        used.append((1, known.get(f"{before}-12-31")))
        used.append((-1, known.get(f"{before}{end[4:]}")))
    if any(q is None or q.operating is None or q.cash is None for _, q in used):
        return None, "a quarter missing"
    return sum(sign * (q.operating - q.cash) for sign, q in used) > 0, ""


WARNINGS: dict[str, Callable[[Facts, int, int], tuple[bool | None, str]]] = {
    "DIR": directors,
    "NOTE": noticed,
    "FINO": officer,
    "ACCR": accruals,
}


def read_facts(con, sessions: Sequence[date], names: Iterable[int]) -> Facts:
    """Five columns or so of four tables, nothing published after the segment."""

    held = f"instrument_id in ({','.join(map(str, sorted(names)))})"
    end = LAST.isoformat()
    notices, officers = defaultdict(list), defaultdict(list)
    quarters: dict[int, dict[str, Quarter]] = defaultdict(dict)
    months = defaultdict(list)
    for name, day in con.execute(
        "select instrument_id, attention_date from trading_attentions "
        f"where attention_date <= ? and {held} order by attention_date",
        (end,),
    ):
        notices[name].append(day)
    for name, day in con.execute(
        "select instrument_id, announced_date from management_changes "
        f"where role in ({','.join('?' * len(OFFICERS))}) and amendment = 0 "
        f"and announced_date <= ? and {held} order by announced_date",
        (*OFFICERS, end),
    ):
        officers[name].append(day)
    for name, known, quarter, operating, cash, text in con.execute(
        "select instrument_id, announcement_date, period_end, operating_income_ytd, "
        "cfo_ytd, sl_json(data_json) from quarterly_statements "
        "where source = 'mops_tifrs_zip' and announcement_date <= ? "
        f"and {held}",
        (end,),
    ):
        code = json.loads(text or "{}").get("industry_code")
        quarters[name][quarter] = Quarter(known, operating, cash, code)
    for name, *row in con.execute(
        "select instrument_id, data_as_of, period_month, director_held_pct, "
        "director_increase, director_decrease from insider_holdings_monthly "
        f"where data_as_of <= ? and {held} order by data_as_of, period_month",
        (end,),
    ):
        months[name].append(tuple(row))
    return Facts([d.isoformat() for d in sessions], notices, officers, quarters, months)


# --- the lists ------------------------------------------------------------------------------


@dataclass
class Day:
    """What one signal date's evening knows."""

    at: int  # T's session; the buy is at + 1
    day: date
    ranked: list[int]  # H2's first ``DEEP``
    answers: dict[str, dict[int, tuple[bool | None, str]]] = field(default_factory=dict)
    made: dict[str, fs.Swapped] = field(default_factory=dict)

    def known(self, code: str) -> list[int]:
        """Those of H2's 20 the warning has an answer for."""

        mine = self.answers[code]
        return [n for n in self.ranked[:TOP] if mine[n][0] is not None]


def exclude(ranked: Sequence[int], warned: Callable[[int], bool]) -> fs.Swapped:
    """H2's 20 less every name warned of, then the next ranks that are not."""

    kept = [n for n in ranked[:TOP] if not warned(n)]
    into: list[int] = []
    passed = 0
    for n in ranked[TOP:]:
        if len(kept) + len(into) == TOP:
            break
        if warned(n):
            passed += 1
        else:
            into.append(n)
    names = kept + into
    if len(names) < TOP and len(ranked) >= DEEP:
        raise ScreenError(f"{DEEP} ranks do not fill the 20 places")
    rank = {n: at for at, n in enumerate(ranked, 1)}
    source = {n: ("H2", rank[n]) for n in names}
    return fs._swapped(ranked[:TOP], names, source, {"H2": passed})


def warn(days: Sequence[Day], facts: Facts) -> None:
    for d in days:
        for code, ask in WARNINGS.items():
            mine = d.answers[code] = {n: ask(facts, n, d.at) for n in d.ranked}
            d.made[code] = exclude(d.ranked, lambda n, mine=mine: mine[n][0] is True)


def same_sessions(sessions: Sequence[date], listed: Sequence[date], first: int) -> None:
    """H2 has a list every session: the market's sessions, from the longest look
    back of the first signal date (``first``) to the last list, are its dates."""

    start, end = sessions[first - OFFICER_SESSIONS], min(listed[-1], LAST)
    mine = [d for d in sessions if start <= d <= end]
    if mine != [d for d in listed if start <= d <= end]:
        raise ScreenError("the list dates are not the market's sessions")


def build(ctx: er.Context, db: Path, source: Path) -> tuple[list[Day], list[Day]]:
    """(the signal dates whose 60 sessions end in the segment, every date the
    recount had with H2's stored 20 alone)."""

    panel = ctx.market.panel
    stored = fs.stored_lists(source, panel.symbols)
    first, last = fs.window(panel.sessions)
    position = {d: at for at, d in enumerate(panel.sessions)}
    every = [
        Day(position[d], d, stored["H2"][d])
        for d in sorted(stored["H2"])
        if d <= LAST and all(len(stored[k].get(d, ())) == TOP for k in fs.LISTS)
    ]
    same_sessions(panel.sessions, sorted(stored["H2"]), first)
    spec = er.HYPOTHESES["X2"]
    days = []
    for at in range(first, last + 1):
        day = panel.sessions[at]
        rows, _ = er._rank(ctx, spec, day, lib.universe(panel, day, er.MIN_LOTS))
        ranked = [row[0] for row in rows[:DEEP]]
        if ranked[:TOP] != stored["H2"].get(day):
            raise ScreenError(f"H2's list of {day} is not #864's")
        days.append(Day(at, day, ranked))
    con = lib.connect_read_only(db)
    try:
        names = {n for d in (*days, *every) for n in d.ranked}
        facts = read_facts(con, panel.sessions, names)
    finally:
        con.close()
    warn(days, facts)
    for d in every:
        for code, ask in WARNINGS.items():
            d.answers[code] = {n: ask(facts, n, d.at) for n in d.ranked}
    return days, every


# --- the random twins ------------------------------------------------------------------------


def pool_of(code: str, one: Day, everyone: bool = False) -> list[int]:
    """Whom a twin draws from: those with an answer, or all 20."""

    return one.ranked[:TOP] if everyone else one.known(code)


def drawn(pool: Sequence[int], count: int, score: Callable[[int], float]) -> list[int]:
    """Who leaves in one random draw."""

    return sorted(pool, key=score)[:count]


def twin_deltas(
    code: str,
    kind: str,
    days: Sequence[Day],
    nets: Sequence[fs.Nets],
    base: float,
    everyone: bool = False,
) -> list[float]:
    """Per seed, the mean net a trade of H2's 20 less the names drawn plus the
    definition's own names in, less H2's."""

    plans, fixed, places = [], [], 0
    for one, known in zip(days, nets, strict=True):
        made = one.made[code]
        mine = [fs.value(known[n]) for n in (*one.ranked[:TOP], *made.into)]
        held = [v for v in mine if v is not None]
        fixed.append(math.fsum(held))
        places += len(held)
        pool = pool_of(code, one, everyone)
        plans.append((one.day, pool, len(made.out), known))
    out = []
    for seed in range(SEEDS):
        scores = fs.Scores(code, kind, seed)
        gone = [
            v
            for day, pool, count, known in plans
            for n in drawn(pool, count, scores.on(day))
            if (v := fs.value(known[n])) is not None
        ]
        total = math.fsum(fixed) - math.fsum(gone)
        out.append(total / (places - len(gone)) - base)
    return out


# --- the inventory: names and dates only ------------------------------------------------------


def counted(days: Sequence[Day], code: str) -> dict[str, Any]:
    answers = [d.answers[code][n] for d in days for n in d.ranked[:TOP]]
    a_day = [
        sum(d.answers[code][n][0] is True for n in d.ranked[:TOP]) for d in days
    ]  # fmt: skip
    return {
        "out": sum(a_day),
        "share": sum(a_day) / len(answers),
        "a_day": statistics.fmean(a_day),
        "most_a_day": max(a_day),
        "dates_without": sum(not n for n in a_day) / len(days),
        "missing": dict(Counter(why for hit, why in answers if hit is None)),
        "missing_share": sum(hit is None for hit, _ in answers) / len(answers),
    }


def spread(count: int, pool: int) -> float:
    """The variance of the sum of ``count`` drawn of ``pool``, a name's being 1."""

    return count * (pool - count) / (pool - 1) if pool > 1 else 0.0


def visible(days: Sequence[Day], code: str) -> dict[str, float]:
    """How large a difference the batch could tell, from the names alone: #2004's
    published deviation, scaled by how many of how many are drawn."""

    mine = statistics.fmean(
        spread(len(d.made[code].out), len(d.known(code))) for d in days
    )
    share = statistics.fmean(len(d.made[code].out) for d in days) / TOP
    stdev = KNOWN_STDEV * math.sqrt(mine / spread(KNOWN_OUT, TOP))
    return {
        "stdev": stdev,
        "to_pass": KNOWN_BAR * stdev,
        "to_pass_a_name_out": KNOWN_BAR * stdev / share,
        "four_in_five_a_name_out": (KNOWN_BAR + 0.8416) * stdev / share,
    }


def discount_of(block: Mapping[str, Any]) -> float:
    """``DISCOUNT`` from a definition's counts."""

    theirs = block["random_year"]["dates_out_a_name_a_year"]
    return round(max(1.0, math.sqrt(block["dates_out_a_name_a_year"] / theirs)), 4)


def inventory(days: Sequence[Day], every: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    result: dict[str, Any] = {
        "recount_dates": len(every),
        "recount": {code: counted(every, code) for code in CODES},
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        "definitions": {},
        "also": {},
    }
    for code in CODES:
        made = [d.made[code] for d in days]
        deepest = sorted(max(rank for _, rank in m.source.values()) for m in made)
        block: dict[str, Any] = {
            **counted(days, code),
            "dates_under_20": sum(len(m.names) < TOP for m in made),
            "deepest_rank": deepest[-1],
            "deepest_rank_p95": fs.percentile_95(deepest),
            "dates_past_rank_25": sum(r > 25 for r in deepest),
            "passed_over_a_day": statistics.fmean(m.jumps["H2"] for m in made),
            "into_without_an_answer": sum(
                d.answers[code][n][0] is None for d in days for n in d.made[code].into
            ),
            "different_names_out": len({n for m in made for n in m.out}),
            "days_out_in_a_row": fs.stays([m.out for m in made]),
            "visible": visible(days, code),
        }
        block["kept"] = FEWEST <= block["a_day"] <= MOST
        names = {(d.day.year, n) for d in days for n in d.made[code].out}
        block["dates_out_a_name_a_year"] = block["out"] / max(1, len(names))
        for kind in fs.KINDS:
            rows, each = [], []
            # the discount is from as many seeds as the twins; the day's is listed
            for seed in range(SEEDS if kind == "year" else 20):
                scores = fs.Scores(code, kind, seed)
                gone = [
                    drawn(pool_of(code, d), len(d.made[code].out), scores.on(d.day))
                    for d in days
                ]
                rows.append(fs.stays(gone))
                theirs = {(d.day.year, n) for d, g in zip(days, gone) for n in g}
                each.append(block["out"] / max(1, len(theirs)))
            block[f"random_{kind}"] = {
                "days_out_in_a_row": statistics.fmean(rows),
                "dates_out_a_name_a_year": statistics.fmean(each),
            }
        block["discount"] = discount_of(block)
        result["definitions"][code] = block
    why = Counter(d.answers["DIR"][n][1] for d in days for n in d.made["DIR"].out)
    result["directors_out"] = dict(why)
    result["directors_next_ranks"] = dict(
        Counter(
            why
            for d in days
            for n in d.ranked[TOP:]
            if (why := d.answers["DIR"][n][1]) not in ("sold", "diluted")
        )
    )
    for a in CODES:
        result["also"][a] = {
            b: sum(len({*d.made[a].out} & {*d.made[b].out}) for d in days)
            / max(1, result["definitions"][a]["out"])
            for b in CODES
            if b != a
        }
    return result


def stopped_by(found: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on."""

    problems = []
    if found["recount_dates"] != RECOUNT_DATES:
        problems.append(f"{found['recount_dates']} dates, not {RECOUNT_DATES}")
    problems += [
        f"{c}: {found['recount'][c]['out']} places, the recount has {RECOUNT[c]}"
        for c in CODES
        if found["recount"][c]["out"] != RECOUNT[c]
    ]
    problems += [
        f"{c}: {found['definitions'][c]['out']} places, approved for {APPROVED[c]}"
        for c in CODES
        if found["definitions"][c]["out"] != APPROVED[c]
    ]
    dropped = [c for c in CODES if not found["definitions"][c]["kept"]]
    if dropped:
        problems.append(f"{dropped} must be dropped first")
    problems += [
        f"{c}: discount {found['definitions'][c]['discount']}, frozen {DISCOUNT[c]}"
        for c in CODES
        if found["definitions"][c]["discount"] != DISCOUNT[c]
    ]
    short = [c for c in CODES if found["definitions"][c]["dates_under_20"]]
    if short:
        problems.append(f"{short} leave a place empty")
    return problems


# --- money ------------------------------------------------------------------------------------


Arm = Sequence[Sequence[float | None]]


def rated(sums: Sequence[tuple[float, float]]) -> list[float]:
    """``first_screen.centred`` from each date's (sum, trades), which need not be
    whole: a daily series whose mean is the mean a trade."""

    total, trades = (math.fsum(column) for column in zip(*sums, strict=True))
    mean, each = total / trades, trades / len(sums)
    return [mean + (s - mean * c) / each for s, c in sums]


def added(groups: Arm) -> list[tuple[float, float]]:
    held = [[v for v in names if v is not None] for names in groups]
    return [(math.fsum(names), float(len(names))) for names in held]


def expected(
    code: str, days: Sequence[Day], nets: Sequence[fs.Nets], everyone: bool = False
) -> list[tuple[float, float]]:
    """Each date's (sum, trades) of the average twin: every name of the pool
    leaves with the same chance."""

    out = []
    for d, known in zip(days, nets, strict=True):
        made, pool = d.made[code], pool_of(code, d, everyone)
        ((total, trades),) = added(
            [[fs.value(known[n]) for n in (*d.ranked[:TOP], *made.into)]]
        )
        ((lost, count),) = added([[fs.value(known[n]) for n in pool]])
        chance = len(made.out) / len(pool) if pool else 0.0
        out.append((total - chance * lost, trades - chance * count))
    return out


def between(mine: Sequence[float], other: Sequence[float]) -> dict[str, Any]:
    series = [a - b for a, b in zip(mine, other, strict=True)]
    return {
        "mean": statistics.fmean(series),
        "interval": mg.intervals(series, HOLD, mg.MEANINGFUL),
    }


def parts_of(
    code: str, days: Sequence[Day], nets: Sequence[fs.Nets], everyone: bool = False
) -> dict[str, Any]:
    """The difference to H2 in two: who left (the definition less its average
    twin) and who came in (the average twin less H2)."""

    def arm(names: Callable[[Day], Sequence[int]]) -> Arm:
        return [
            [fs.value(k[n]) for n in names(d)] for d, k in zip(days, nets, strict=True)
        ]

    mine, base = arm(lambda d: d.made[code].names), arm(lambda d: d.ranked[:TOP])
    mean = expected(code, days, nets, everyone)
    return {
        half: {
            "who_left": between(rated(added(mine[p])), rated(mean[p])),
            "who_came": between(rated(mean[p]), rated(added(base[p]))),
        }
        for half, p in fs.halves(days).items()
    }


def groups_of(code: str) -> dict[str, Callable[[Day], list[int]]]:
    """The places behind a definition, by what they are."""

    def out(d: Day) -> Sequence[int]:
        return d.made[code].out

    def why(d: Day, n: int) -> str:
        return d.answers[code][n][1]

    found: dict[str, Callable[[Day], list[int]]] = {
        "out": lambda d: list(out(d)),
        "in": lambda d: list(d.made[code].into),
        "stayed": lambda d: [n for n in d.known(code) if n not in out(d)],
        "no_answer": lambda d: [
            n for n in d.ranked[:TOP] if d.answers[code][n][0] is None
        ],
        # the next ranks as they are, warned of or not
        "next_ranks": lambda d: d.ranked[TOP : TOP + len(out(d))],
    }
    if code == "DIR":
        found["out_sold"] = lambda d: [n for n in out(d) if why(d, n) == "sold"]
        found["out_diluted"] = lambda d: [n for n in out(d) if why(d, n) != "sold"]
    if code == "ACCR":
        found["in_financial"] = lambda d: [
            n for n in d.made[code].into if why(d, n) == "financial"
        ]
        found["in_other"] = lambda d: [
            n for n in d.made[code].into if why(d, n) != "financial"
        ]
    return found


COMPARED = {  # the first less the second, on the same dates
    "out_less_stayed": ("out", "stayed"),
    "in_less_next_ranks": ("in", "next_ranks"),
    "sold_less_stayed": ("out_sold", "stayed"),
    "diluted_less_stayed": ("out_diluted", "stayed"),
    "sold_less_diluted": ("out_sold", "out_diluted"),
}


def who(code: str, days: Sequence[Day], nets: Sequence[fs.Nets]) -> dict[str, Any]:
    """Each group's own mean and win rate, and the gaps between them where both
    have a trade on ``first_screen.MIN_PAIRS`` dates or more."""

    arms = {
        key: [
            [fs.value(k[n]) for n in names(d)] for d, k in zip(days, nets, strict=True)
        ]
        for key, names in groups_of(code).items()
    }
    found: dict[str, Any] = {}
    for half, p in fs.halves(days).items():
        gaps = {}
        for key, (a, b) in COMPARED.items():
            if a not in arms or b not in arms:
                continue
            pairs = [
                (x, y)
                for x, y in zip(arms[a][p], arms[b][p], strict=True)
                if any(v is not None for v in x) and any(v is not None for v in y)
            ]
            enough = len(pairs) >= fs.MIN_PAIRS
            gaps[key] = {
                "dates": len(pairs),
                "gap": fs.gap(*zip(*pairs, strict=True)) if enough else None,
            }
        found[half] = {
            "groups": {key: fs.group(mine[p]) for key, mine in arms.items()},
            "gaps": gaps,
        }
    return found


def curve(
    ctx: er.Context, days: Sequence[Day], nets: Sequence[fs.Nets],
    names: Callable[[Day], Sequence[int]], last: int, whole: bool = True,
) -> dict[str, Any]:  # fmt: skip
    """One list through the engine; every trade must be ``first_screen.net_of``'s.
    A half's account (not ``whole``) ends before the segment: what it has not
    sold by then is not compared."""

    first = days[0].at + 1
    picks = {d.at + 1: list(names(d)) for d in days}
    known = {d.at + 1: k for d, k in zip(days, nets, strict=True)}
    done = pr.with_cash(
        pr.simulate(picks, ctx.quote, first, last, HOLD, TOP), ctx.quote, last
    )
    for p in done.positions:
        mine, theirs = known[p.bought][p.instrument_id], pr.paid_return(p)
        if mine is None or (whole and mine.overdue != (theirs is None)):
            raise ScreenError(f"{p.instrument_id} is not the engine's trade")
        if theirs is not None and not math.isclose(
            mine.value, theirs, rel_tol=1e-9, abs_tol=1e-9
        ):
            raise ScreenError(f"{p.instrument_id} has another net return")
    returns = pr.daily_returns(done.equity)
    return {
        "returns": returns,
        "counts": dict(done.counts),
        **pr.curve_metrics(returns, done.invested, er._turnover(done)),
    }


CHANGE: dict[str, Callable[[fs.Net | None], float | None]] = {
    "main": fs.value,
    "overdue_left_out": lambda n: None if n is None or n.overdue else n.value,
    "overdue_lost": lambda n: None if n is None else -1.0 if n.overdue else n.value,
    "not_bought_is_zero": lambda n: 0.0 if n is None else n.value,
}


def lower(raw: float, discount: float) -> float:
    """The score as it is or discounted, the lower: a negative one stays."""

    return min(raw, raw / discount)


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
            asked.update(dict.fromkeys(groups_of(code)["next_ranks"](d)))
        nets.append({n: fs.net_of(ctx.market.quote, n, d.at + 1, last) for n in asked})
    progress("trades")
    halves = fs.halves(days)
    lists: dict[str, Callable[[Day], Sequence[int]]] = {"H2": lambda d: d.ranked[:TOP]}
    for code in CODES:
        lists[code] = lambda d, code=code: d.made[code].names
    lines = {}
    for key, names in lists.items():
        lines[key] = {"all": curve(ctx, days, nets, names, last)}
        for half in ("first", "second"):
            part = halves[half]
            # its own account, to the last due session of its last list
            end = days[part][-1].at + HOLD
            lines[key][half] = curve(ctx, days[part], nets[part], names, end, False)
    progress("curves")

    def arm(key: str, how: Callable[[fs.Net | None], float | None] = fs.value) -> Arm:
        return [
            [how(k[n]) for n in lists[key](d)] for d, k in zip(days, nets, strict=True)
        ]

    def won(net: fs.Net | None) -> float | None:
        return None if net is None else float(net.value > 0)

    base = arm("H2")
    base_mean = fs.pooled(base)
    results, blocks = {}, {}
    for code in CODES:
        mine = arm(code)
        gaps = {h: fs.gap(mine[p], base[p]) for h, p in halves.items()}
        rates = arm(code, won), arm("H2", won)
        whole = fs.group(mine)
        results[code] = {
            "first_delta": gaps["first"]["mean"],
            "second_delta": gaps["second"]["mean"],
            "mean_delta": gaps["all"]["mean"],
            "win_rate": whole["win_rate"],
            "drawdown": lines[code]["all"]["max_drawdown"],
            "turnover": lines[code]["all"]["turnover"],
            "coverage": whole["trades"] / (TOP * len(days)),
            "beat_20d": ss.share(
                ss.wins(lines[code]["all"]["returns"], lines["H2"]["all"]["returns"])
            ),
        }
        blocks[code] = {
            "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
            "gaps": gaps,
            "win_gaps": {h: fs.gap(*(r[p] for r in rates)) for h, p in halves.items()},
            "parts": parts_of(code, days, nets),
            "who": who(code, days, nets),
            "other_rules": {
                name: fs.pooled(arm(code, how)) - fs.pooled(arm("H2", how))
                for name, how in CHANGE.items()
            },
        }
    progress("definitions")
    actual = {code: results[code]["mean_delta"] for code in CODES}
    twins, beside = {}, {}
    for kind in fs.KINDS:
        batch = {}
        for code in CODES:
            batch[code] = twin_deltas(code, kind, days, nets, base_mean)
            progress(f"twins-{kind}-{code}")
        twins[kind] = fs.standardised(batch, actual)
        beside[kind] = {}
        for code in ALSO_ALL:
            values = twin_deltas(code, kind, days, nets, base_mean, True)
            mean, stdev = statistics.fmean(values), statistics.stdev(values)
            beside[kind][code] = {
                "mean": mean,
                "stdev": stdev,
                "score": (actual[code] - mean) / stdev,
            }
            progress(f"twins-{kind}-{code}-all-20")
    for code in ALSO_ALL:
        blocks[code]["parts_all_20"] = parts_of(code, days, nets, True)
    bar = max(one["threshold"] for one in twins.values())
    for code in CODES:
        raw = min(t["each"][code]["score"] for t in twins.values())
        results[code]["score"] = lower(raw, DISCOUNT[code])
        blocks[code]["scores"] = {
            "raw": raw,
            "discount": DISCOUNT[code],
            "discounted": raw / DISCOUNT[code],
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
            "twins_all_20": beside,
            "nominated": fs.nominate(order, bar),  # a tie goes to the last code
        },
        nets,
    )


# --- what is frozen ------------------------------------------------------------------------------


def definitions_sha256() -> str:
    """Every fixed number and every function that makes a list or a number."""

    mine = (
        Quarter, Facts, since, month_of, directors, noticed, officer, accruals, read_facts, Day,
        exclude, warn, same_sessions, build, discount_of, lower, pool_of, drawn, twin_deltas, counted, rated, added,
        expected, between, parts_of, groups_of, who, curve, measured,
    )  # fmt: skip
    theirs = (
        fs._swapped, fs.stored_lists, fs.window, fs.Scores, fs.net_of, fs.pooled,
        fs.centred, fs.gap, fs.group, fs.percentile_95, fs.best_of, fs.standardised,
        fs.nominate, fs.halves,
    )  # fmt: skip
    body = {
        "version": VERSION, "names": NAMES, "codes": CODES, "also_all": ALSO_ALL,
        "discount": DISCOUNT,
        "compared": COMPARED, "officers": OFFICERS, "financial": r23.FINANCIAL_CODES,
        "numbers": [TOP, HOLD, LAST, fs.FIRST, DEEP, NOTE_SESSIONS, OFFICER_SESSIONS,
                    STALE_DAYS, OLD_MONTHS, FEWEST, MOST, MIN_DEFINITIONS, SEEDS, fs.KINDS,
                    fs.MIN_PAIRS, fs.WINDOW, mg.MEANINGFUL],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "x2": er.HYPOTHESES["X2"],
        "files": {k: v for k, v in ss.FILES.items() if k.endswith("picks.csv")},
        "sources": [inspect.getsource(f) for f in (*mine, *theirs)],
    }  # fmt: skip
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen() -> dict[str, Any]:
    """The batch for ``topic_index.py screen freeze``."""

    signals = {
        "DIR": "T 以前公布的最新一份董監持股月報，持股比例低於前一個月；兩份不是連續兩個月，"
        f"或最新一份比 T 早超過 {OLD_MONTHS} 個月的沒有值",
        "NOTE": f"T−{NOTE_SESSIONS}～T−1 的交易日內公布過注意交易資訊，不分款次",
        "FINO": f"T 前 {OFFICER_SESSIONS} 個交易日內（不含 T）公告過財務主管或會計主管異動，補充更正不算",
        "ACCR": "T 以前公布的最新一季，近 4 季營業利益減近 4 季營業現金流大於 0；金融業、缺季、"
        f"季底離 T 超過 {STALE_DAYS} 天的沒有值",
    }  # fmt: skip
    rest = (
        "；成立就拿掉，不限檔數，沒有值的留下；從 H2 第 21 名起依序遞補到 20 檔，"
        "遞補的也不能符合同一個條件"
    )
    return {
        "batch": f"{DESIGN}-1",
        "decision": DECISION,
        "base": "H2（explore_research X2：high_gap_240 大者先，N＝20、K＝60）",
        "size": TOP,
        "days": HOLD,
        "seed": int(DESIGN),
        "control": (
            f"H2 原名單；同一天從 H2 的 20 檔裡有值的股票隨機拿掉同樣檔數、補進和定義當天相同的股票，"
            f"{SEEDS} 個種子，兩種抽法：" + "、".join(fs.KIND_NAMES.values())
            + "；差減自己隨機名單的平均、除以標準差成分數，門檻是每個種子整批最高分的第 95 百分位；"
            "兩種抽法取較低的分數比較高的門檻；分數再除以集中程度的折扣（"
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


# --- the command line ------------------------------------------------------------------------------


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
    ctx = er.load_context(db, er.LOAD_FROM, LAST, out / "raw")
    lap("load")
    days, every = build(ctx, db, source)
    lap("lists")
    report["inventory"] = inventory(days, every)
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
        digest = json.loads(freeze.read_text(encoding="utf-8"))["sha256"]
        ec.write_json(
            out / "screen.json",  # for topic_index.py screen results
            {
                "batch": frozen()["batch"],
                "sha256": digest,
                "segment": "探索段",
                **fields,
            },
        )
        ec.write_json(out / "report.json", report)
        write_names(out, ctx.market.panel, days, nets)
        (out / "summary.md").write_text(
            "\n".join(summary_lines(report)) + "\n", encoding="utf-8"
        )
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


def write_names(out: Path, panel: lib.Panel, days, nets) -> None:
    """Every name bought by H2 or a definition, its answers and its net return."""

    rows = []
    for d, known in zip(days, nets, strict=True):
        for rank, n in enumerate(d.ranked, 1):
            if n not in known:
                continue
            net = known[n]
            row = [d.day, rank, *panel.symbols[n][:2]]
            row += ["" if net is None else f"{net.value:.10f}",
                    "" if net is None else int(net.overdue)]  # fmt: skip
            for code in CODES:
                hit, why = d.answers[code][n]
                row += ["" if hit is None else int(hit), why, int(n in d.made[code].source)]  # fmt: skip
            rows.append(row)
    heads = [f"{code}_{k}" for code in CODES for k in ("warned", "why", "held")]
    mg.write_rows(
        out / "names.csv",
        ["signal_date", "rank", "exchange", "symbol", "net", "overdue", *heads],
        rows,
    )


HALF = {"all": "全期", "first": "前半", "second": "後半"}
GROUPS = {
    "out": "拿掉的", "in": "遞補的", "stayed": "有值、留下的", "no_answer": "沒有值、留下的",
    "next_ranks": "第 21 名起同樣檔數（不管條件）", "out_sold": "拿掉的：當月淨賣出",
    "out_diluted": "拿掉的：沒有淨賣出（增資稀釋等）", "in_financial": "遞補的：金融業",
    "in_other": "遞補的：非金融",
}  # fmt: skip
GAPS = {
    "out_less_stayed": "拿掉的 − 有值留下的",
    "in_less_next_ranks": "遞補的 − 第 21 名起（不管條件）",
    "sold_less_stayed": "淨賣出 − 有值留下的",
    "diluted_less_stayed": "沒有淨賣出 − 有值留下的",
    "sold_less_diluted": "淨賣出 − 沒有淨賣出",
}


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    results, blocks, twins = report["results"], report["definitions"], report["twins"]
    main, halves, parts, groups, gaps, rules = [], [], [], [], [], []
    for code in CODES:
        r, b = results[code], blocks[code]
        main.append(
            [code, NAMES[code], f"{report['inventory']['definitions'][code]['a_day']:.2f}",
             *ranges(b["gaps"]["all"]), pct(r["win_rate"], 1), pct(r["drawdown"]),
             f"{r['turnover']:.2f}", pct(r["coverage"], 1), pct(r["beat_20d"], 1),
             f"{b['scores']['raw']:.2f}／{b['scores']['discounted']:.2f}"
             f"（÷ {b['scores']['discount']:.2f}）", f"{r['score']:.2f}"]
            + [f"{points(t['each'][code]['mean'])}／{points(t['each'][code]['stdev'])}"
               f"／{t['each'][code]['score']:.2f}" for t in twins.values()]
        )  # fmt: skip
        rules.append([code, *(points(v) for v in b["other_rules"].values())])
        for half, name in HALF.items():
            g, line = b["groups"][half], report["curves"][code][half]
            halves.append([code, name, g["trades"], pct(g["net"]), *ranges(b["gaps"][half]),
                           pct(g["win_rate"], 1), *ranges(b["win_gaps"][half]),
                           pct(line["max_drawdown"]), f"{line['turnover']:.2f}"])  # fmt: skip
            for key, title in (("parts", ""), ("parts_all_20", "（從全部 20 檔抽）")):
                if key in b:
                    parts.append([code + title, name, *ranges(b[key][half]["who_left"]),
                                  *ranges(b[key][half]["who_came"])])  # fmt: skip
            mine = b["who"][half]
            groups += [[code, name, GROUPS[k], v["trades"], pct(v["net"]), pct(v["win_rate"], 1)]
                       for k, v in mine["groups"].items() if v["places"]]  # fmt: skip
            gaps += [[code, name, GAPS[k], v["dates"], *ranges(v["gap"])]
                     for k, v in mine["gaps"].items()]  # fmt: skip
    base, lines = report["H2"]["groups"], report["curves"]["H2"]
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    beside = "；".join(
        f"{code} {fs.KIND_NAMES[kind]} {one['score']:.2f}"
        for kind, each in report["twins_all_20"].items() for code, one in each.items()
    )  # fmt: skip
    return [
        f"# 第三批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同",
        *(f"- H2 {name}：每筆 {pct(base[h]['net'])}，勝率 {pct(base[h]['win_rate'], 1)}，最大回撤 "
          f"{pct(lines[h]['max_drawdown'])}，年換手 {lines[h]['turnover']:.2f}" for h, name in HALF.items()),
        f"- 提名門檻 {report['best_random_p95']:.2f}（"
        + "、".join(f"{fs.KIND_NAMES[k]} {v['threshold']:.2f}" for k, v in twins.items())
        + "）；分數取兩種抽法較低的，再和打過折的取較低的；門檻取較高的",
        f"- 提名：{report['nominated'] or '沒有，整批停'}",
        f"- 只列出：隨機名單改從全部 20 檔抽的分數 {beside}",
        "- 「20 日視窗贏 H2」是每個 20 個交易日的窗裡報酬高於 H2 的比例，不是贏過大盤或母體，也不是每筆的勝率",
        "- 讀報酬前寫死：提名用的分數沒過就不提名，和 H2 的差再大也一樣；DIR 只能寫「持股比例下降」，"
        "不能寫「董監賣股」；ACCR 與 DIR 都過線時只提名差最大的一個，另一個不能當成第二個支持",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和 H2 比，每筆扣成本後", "",
        *hp.table(["代號", "定義", "每天拿掉", *heads, "勝率", "最大回撤", "年換手", "買到的席次", "20 日視窗贏 H2",
                   "分數：原本／打過折", "提名用的分數",
                   *(f"隨機（{fs.KIND_NAMES[k]}）平均／標準差／分數" for k in twins)], main),
        "", "## 前半與後半", "",
        *hp.table(["代號", "段", "筆數", "每筆", *heads, "勝率", "勝率" + heads[0], *heads[1:], "最大回撤", "年換手"], halves),
        "", "## 差在拿掉誰，還是遞補的本來就比較好", "",
        "拿掉誰＝定義 − 平均的隨機名單；遞補＝平均的隨機名單 − H2。兩個加起來就是上表的差。", "",
        *hp.table(["代號", "段", *("拿掉誰：" + h for h in heads), *("遞補：" + h for h in heads)], parts),
        "", "## 拿掉的、遞補的、留下的", "",
        *hp.table(["代號", "段", "哪些", "筆數", "每筆", "勝率"], groups),
        "", *hp.table(["代號", "段", "比較", "兩邊都有的天數", *heads], gaps),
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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--source", required=True, help="#1985's stored source files")
    parser.add_argument("--out", required=True, help="a new directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--inventory", action="store_true", help="names and dates only: no return"
    )
    mode.add_argument("--freeze", help="freeze.json of topic_index.py screen freeze")
    parser.add_argument("--min-free-gb", type=float, default=ec.bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db, out = Path(args.db), Path(args.out)
    freeze = None if args.inventory else Path(args.freeze)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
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
