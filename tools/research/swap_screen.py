"""The second cheap screen: leave an H2 name half way when it says so (#2012).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  At most one definition is nominated, and at most for forward watching.

- **Base**: the frozen H2, 20 names, 60 sessions, bought at the open after T.
- **Definitions** (``CODES``), each seat swapped at most once, decided at the close
  of its sessions 1～59 and dealt at the next open:
  ``SUP`` was in X4's or F2's 20 at T and is now in neither; ``MARG`` the 20-day
  rise of the margin balance, in shares, was under the mean volume of the 20 days
  before and now reaches it; ``LIQ`` the 20-day mean volume was 1,000 lots or more
  and now is not.  Lists are the decision day's own; balances and volumes stop one
  session earlier, for a balance is published after the close.
- **The name that comes in** is the best of H2's list of the evening before the deal
  that the batch does not hold or reserve; it is sold on the seat's own due day.  A
  seat that cannot be sold (no bar, suspended, locked at limit down) waits, and its
  replacement is chosen again each evening; on the due day's close the engine's own
  rule takes over.  A name that cannot be bought leaves the seat in cash.
- **No volume has a reason** (``Tape``): an official no-trade day counts 0 and is
watched on (a balance missing that day decides nothing that day); a halt (capital reduction) is not watched, and the watch starts afresh
  once the whole window lies after it; after the last bar, or without a reason, the
  watch ends and is counted.  Every seat stays in the denominator.
- **Random twins**: the same batch, day and number of seats, drawn from the seats
  still held and observable that day, whether or not they could then be sold; the
  same dealing, cost and days left.  Two kinds of draw (``KINDS``).

Scores, threshold and nomination are ``first_screen``'s, imported; so is the
reconciliation with #864, which comes before any definition is measured (exit 3).
``--inventory`` reads names, volumes and margin balances: no price, no return.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import random
import statistics
import sys
import time
from array import array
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
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2012"
TOOL = "swap_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
DECISION = _ISSUE + "2012#issuecomment-8277097534"  # empty: --inventory only
RULING = _ISSUE + "1314#issuecomment-8275758110"
LABEL = fs.LABEL

TOP, HOLD, LAST = fs.TOP, fs.HOLD, fs.LAST
WINDOW = 20
LOTS = 1_000  # shares a lot
FLOOR = 1_000 * LOTS  # LIQ: mean shares a day
MIN_SHARE = 0.10  # of all seats: fewer swaps drop the definition
MIN_DEFINITIONS = 2
SEEDS = 1_000
KINDS = fs.KINDS  # day, year
KIND_NAMES = fs.KIND_NAMES
BACK = 5  # sessions after a trigger in which it may undo itself
CODES = ("SUP", "MARG", "LIQ")
NAMES = {"SUP": "失去另一榜支持", "MARG": "融資擁擠", "LIQ": "流動性跌破 1,000 張"}
# the recount this must give back with the old treatment (evidence/1314/recount-171)
RECOUNT = {"SUP": 2752, "MARG": 2966, "LIQ": 5413}
APPROVED = {"SUP": 2752, "MARG": 3043, "LIQ": 5529}  # the swaps the approval is for
RECOUNT_MISSING = {"SUP": (0, 0), "MARG": (376, 418), "LIQ": (248, 378)}

ScreenError = fs.ScreenError
HALT = "halt"  # not watched now, afresh later
SKIP = "skip"  # nothing to read today, watched on; every other reason ends the watch


# --- what is known of a name: volumes, balances and why one is missing --------------------


@dataclass
class Tape:
    """One name on the list dates.  ``volume`` is 0 on an official no-trade day;
    ``why`` says why a day has none; ``base`` is the first list date on the same
    shares (after the last halt)."""

    traded: list[float | None]
    volume: list[float | None]
    margin: list[float | None]
    why: list[str | None]
    base: list[int]
    barred: tuple[int, ...] = ()  # days of a halt that have a bar all the same


def tape(
    axis: Sequence[date],
    bars: Mapping[date, float | None],
    margins: Mapping[date, float | None],
    no_trade: Iterable[date],
    halts: Iterable[tuple[date, date]],
    last_bar: date,
) -> Tape:
    """A bar outranks every reason; then the last bar, a halt, a no-trade day."""

    size, none = len(axis), set(no_trade)
    traded = [bars.get(d) for d in axis]
    halted, base = [False] * size, [0] * size
    for start, resume in sorted(halts):
        again = bisect_left(axis, resume)
        for t in range(bisect_left(axis, start), again):
            halted[t] = True
        if resume > axis[0]:
            for t in range(again, size):
                base[t] = again
    why: list[str | None] = []
    for t, d in enumerate(axis):
        if traded[t] is not None:
            why.append(None)
        elif d > last_bar:
            why.append("delisted")
        elif halted[t]:
            why.append(HALT)
        else:
            why.append("no_trade" if d in none else "unknown")
    volume = [0.0 if w == "no_trade" else v for v, w in zip(traded, why, strict=True)]
    barred = tuple(t for t in range(size) if halted[t] and traded[t] is not None)
    return Tape(traded, volume, [margins.get(d) for d in axis], why, base, barred)


def missing(one: Tape, low: int, high: int) -> str | None:
    """Why the days ``low``..``high`` cannot be added up; None: they can."""

    if low < 0:
        return "unknown"
    if one.why[high] in ("delisted", HALT):
        return one.why[high]
    # a hole since the last halt ends the watch, also while the days are too few
    for t in range(max(low, one.base[high]), high + 1):
        if one.volume[t] is None:
            return one.why[t] or "unknown"
    return HALT if low < one.base[high] else None


def crowded(one: Tape, u: int) -> bool | str:
    """MARG at ``u``: shares of margin added in 20 days against a day's volume."""

    gone = missing(one, u - WINDOW, u)
    if gone:
        return gone
    new, old = one.margin[u], one.margin[u - WINDOW]
    gaps = {one.why[t] for t in (u, u - WINDOW) if one.margin[t] is None}
    if gaps:  # never filled in; passed over only when no-trade days are all of it
        return SKIP if gaps == {"no_trade"} else "no_margin"
    base = math.fsum(one.volume[u - WINDOW : u]) / WINDOW
    return (new - old) * LOTS >= base if base > 0 else "no_volume"


def thin(one: Tape, u: int) -> bool | str:
    """LIQ at ``u``."""

    gone = missing(one, u - WINDOW + 1, u)
    return gone or math.fsum(one.volume[u - WINDOW + 1 : u + 1]) / WINDOW < FLOOR


def crowded_before(one: Tape, u: int) -> bool | str:
    """The recount's MARG: a day without a bar is missing, whatever the reason."""

    days = one.traded[max(0, u - WINDOW) : u + 1]
    new, old = one.margin[u], one.margin[u - WINDOW]
    if u < WINDOW or None in days or new is None or old is None or not sum(days[:-1]):
        return "missing"
    return (new - old) * LOTS >= sum(days[:-1]) / WINDOW


def thin_before(one: Tape, u: int) -> bool | str:
    days = one.traded[max(0, u - WINDOW + 1) : u + 1]
    return "missing" if u < WINDOW - 1 or None in days else sum(days) / WINDOW < FLOOR


# --- one seat from T to its due day ---------------------------------------------------------


@dataclass(frozen=True)
class Watch:
    """``state`` is True when the reason to leave holds."""

    how: str  # swap, day60, never, already, already_after_halt, unwatched, a reason
    day: int | None = None  # the session of the seat on which it was decided
    began: bool = False  # the seat could have given the signal at some time
    paused: bool = False
    seen: int = 0  # bit j: observable at the close of session j


def watch(state: Callable[[int], bool | str]) -> Watch:
    """``state(j)``: what the evening of the seat's session j (0 is T) knows.

    The first state seen must be False, and so must the first one after a halt;
    the first True after that is the signal, on session 60 too late to deal."""

    values: list[bool | str] = []
    for j in range(HOLD + 1):
        values.append(state(j))
        if isinstance(values[-1], str) and values[-1] not in (HALT, SKIP):
            break
    seen = sum(
        1 << j for j, v in enumerate(values) if 0 < j < HOLD and isinstance(v, bool)
    )
    watching = began = paused = False
    for j, v in enumerate(values):
        if v == HALT:
            watching, paused = False, True
        elif v == SKIP:
            continue
        elif isinstance(v, str):
            return Watch(v, j, began, paused, seen)
        elif not watching:
            if v:
                how = "already_after_halt" if paused else "already"
                return Watch(how, j, began, paused, seen)
            watching = began = True
        elif v:
            return Watch("swap" if j < HOLD else "day60", j, True, paused, seen)
    return Watch("never" if began else "unwatched", None, began, paused, seen)


# --- dealing ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    seat: int
    decided: int
    dealt: int | None  # the seat's session at whose open it was sold; None: never
    new: int | None = None
    how: str = "unsold"  # replaced, no_candidate, not_bought, unsold


def play(
    names: Sequence[int],
    bought: Sequence[bool],
    ranked: Callable[[int], Sequence[int]],
    orders: Mapping[int, Sequence[int]],
    sellable: Callable[[int, int], bool],
    buyable: Callable[[int, int], bool],
) -> list[Move]:
    """Deal one batch.  ``orders``: session j -> seats decided at its close;
    ``ranked(j)``: H2's list of that evening."""

    held = {n for n, here in zip(names, bought, strict=True) if here}
    moves: list[Move] = []
    waiting: list[tuple[int, int]] = []  # (seat, decided), by H2's rank at T
    todo = sorted(orders)
    at = 0
    j = todo[0] if todo else HOLD
    while j < HOLD:
        if at < len(todo) and todo[at] == j:
            waiting = sorted(waiting + [(seat, j) for seat in orders[j]])
            at += 1
        free = [n for n in ranked(j) if n not in held]
        left, gone, came = [], [], []
        for k, (seat, decided) in enumerate(waiting):
            if not sellable(seat, j + 1):
                left.append((seat, decided))
                continue
            gone.append(names[seat])
            new = free[k] if k < len(free) else None
            if new is None:
                how = "no_candidate"
            elif buyable(new, j + 1):
                how = "replaced"
                came.append(new)
            else:
                how = "not_bought"
            moves.append(Move(seat, decided, j + 1, new, how))
        held.difference_update(gone)
        held.update(came)
        waiting = left
        if waiting:
            j += 1
        else:
            j = todo[at] if at < len(todo) else HOLD
    return moves + [Move(seat, decided, None) for seat, decided in waiting]


# --- the lists, the batches and who leaves when --------------------------------------------------


@dataclass
class Batch:
    at: int  # T on the axis
    day: date
    names: list[int]
    watches: dict[str, list[Watch]] = field(default_factory=dict)

    def orders(self, code: str) -> dict[int, list[int]]:
        out: dict[int, list[int]] = defaultdict(list)
        for seat, one in enumerate(self.watches[code]):
            if one.how == "swap":
                out[one.day].append(seat)
        return dict(out)


@dataclass
class Book:
    axis: list[date]  # the dates with a list
    h2: list[list[int]]
    others: list[set[int]]  # X4's and F2's
    batches: list[Batch]
    tapes: dict[int, Tape]
    before: dict[str, list[list[Watch]]]  # the recount's treatment
    symbols: Mapping[int, tuple[str, str, str]] = field(default_factory=dict)


def batches_of(
    lists: Mapping[str, Mapping[date, Sequence[int]]],
) -> tuple[list[date], list[list[int]], list[set[int]], list[Batch]]:
    """A batch needs three full lists on T and the 60 list dates after it."""

    axis = sorted({d for mine in lists.values() for d in mine if d <= LAST})
    full = [all(len(lists[k].get(d, ())) == TOP for k in fs.LISTS) for d in axis]
    h2 = [list(lists["H2"].get(d, ())) for d in axis]
    others = [set(lists["X4"].get(d, ())) | set(lists["F2"].get(d, ())) for d in axis]
    batches = [
        Batch(i, axis[i], h2[i])
        for i in range(len(axis) - HOLD)
        if all(full[i : i + HOLD + 1])
    ]
    return axis, h2, others, batches


def read_tapes(
    con, axis: Sequence[date], names: Iterable[int], since: date
) -> dict[int, Tape]:
    """Volumes, margin balances and the official reasons from ``since`` on, the
    first day any window asks for.  No price column."""

    span = (since.isoformat(), axis[-1].isoformat())
    day = date.fromisoformat

    def rows(sql: str, *values):
        return con.execute(sql, values).fetchall()

    out = {}
    for n in sorted(names):
        between = "where instrument_id = ? and trading_date between ? and ?"
        ((last,),) = rows(
            "select max(trading_date) from market_bars where instrument_id = ?", n
        )
        out[n] = tape(
            axis,
            {day(d): v for d, v in rows(
                f"select trading_date, volume from market_bars {between}", n, *span)},
            {day(d): v for d, v in rows(
                f"select trading_date, margin_balance from chip_snapshots {between}",
                n, *span)},
            [day(d) for (d,) in rows(
                f"select trading_date from no_trade_days {between}", n, *span)],
            [(day(a), day(b)) for a, b in rows(
                "select halt_start, resume_date from trading_halts "
                "where instrument_id = ?", n)],
            day(last),
        )  # fmt: skip
    return out


def build(db: Path, source: Path) -> Book:
    con = lib.connect_read_only(db)
    try:
        symbols = {
            n: (exchange, symbol, "")
            for n, exchange, symbol in con.execute(
                "select id, exchange, symbol from instruments"
            )
        }
        axis, h2, others, batches = batches_of(fs.stored_lists(source, symbols))
        since = axis[max(0, batches[0].at - 1 - WINDOW)]
        tapes = read_tapes(con, axis, {n for b in batches for n in b.names}, since)
    finally:
        con.close()
    return watched(Book(axis, h2, others, batches, tapes, {}, symbols))


def watched(book: Book) -> Book:
    """Every seat under every definition, and under the recount's treatment."""

    def states(value: Callable[[Tape, int], bool | str]):
        known: dict[tuple[int, int], bool | str] = {}

        def of(name: int, i: int) -> Callable[[int], bool | str]:
            def state(j: int) -> bool | str:
                key = name, i + j - 1
                if key not in known:
                    known[key] = value(book.tapes[name], i + j - 1)
                return known[key]

            return state

        return of

    def supported(name: int, i: int) -> Callable[[int], bool | str]:
        return lambda j: name not in book.others[i + j]

    rules = {"SUP": supported, "MARG": states(crowded), "LIQ": states(thin)}
    before = {
        "SUP": supported,
        "MARG": states(crowded_before),
        "LIQ": states(thin_before),
    }
    for code in CODES:
        for b in book.batches:
            b.watches[code] = [watch(rules[code](n, b.at)) for n in b.names]
        book.before[code] = [
            [watch(before[code](n, b.at)) for n in b.names] for b in book.batches
        ]
    return book


# --- the random twins ------------------------------------------------------------------------------


class Draws:
    """Random scores for ``SEEDS`` seeds at once, whichever batch holds the name: a
    signal strikes every batch that holds it.  ``day``: a new score each decision
    day.  ``year``: one score for the calendar year, which takes the same names out
    of batch after batch, as the signals do (an inventory without prices showed the
    daily draws only half as concentrated)."""

    def __init__(self, code: str, kind: str, seeds: int):
        self.key, self.kind, self.seeds = f"{DESIGN}:{code}:{kind}", kind, seeds
        self.known: dict[tuple[int, date], array] = {}

    def _from(self, day: date) -> date:
        return day if self.kind == "day" else day.replace(month=1, day=1)

    def of(self, name: int, day: date) -> array:
        key = name, self._from(day)
        found = self.known.get(key)
        if found is None:
            draw = random.Random(f"{self.key}:{name}:{key[1]}").random
            found = self.known[key] = array("d", (draw() for _ in range(self.seeds)))
        return found

    def forget(self, day: date) -> None:
        """Nothing before ``day`` is asked for again."""

        low = self._from(day)
        self.known = {k: v for k, v in self.known.items() if k[1] >= low}


Orders = tuple[tuple[int, tuple[int, ...]], ...]


def twins_of(
    b: Batch, code: str, bought: Sequence[bool], draws: Draws, axis: Sequence[date]
) -> tuple[list[Orders], int]:
    """Each seed's orders of one batch, and the seats no seed could draw: as many
    a day as the definition's own orders, from the seats bought, not yet drawn and
    observable that evening."""

    want = {
        j: count
        for j, seats in sorted(b.orders(code).items())
        if (count := sum(bought[s] for s in seats))
    }
    pools = {
        j: [
            (s, draws.of(b.names[s], axis[b.at + j]))
            for s, one in enumerate(b.watches[code])
            if bought[s] and one.seen >> j & 1
        ]
        for j in want
    }
    out, short = [], 0
    for seed in range(draws.seeds):
        gone: set[int] = set()
        orders = []
        for j, count in want.items():
            pool = [(scores[seed], s) for s, scores in pools[j] if s not in gone]
            short += max(0, count - len(pool))
            if count == 1 and pool:
                seats = (min(pool)[1],)
            else:
                seats = tuple(sorted(s for _, s in sorted(pool)[:count]))
            gone.update(seats)
            orders.append((j, seats))
        out.append(tuple(orders))
    return out, short


# --- the inventory: no price --------------------------------------------------------------------------


def undone(state: Callable[[int], bool | str], day: int) -> str:
    """Is the reason gone again within ``BACK`` sessions?  All five must be seen
    and lie before the due day, else it cannot be told."""

    if day + BACK > HOLD:
        return "unknown"
    after = [state(day + n) for n in range(1, BACK + 1)]
    if any(isinstance(v, str) for v in after):
        return "unknown"
    return "no" if all(after) else "yes"


def state_of(book: Book, code: str, b: Batch, seat: int) -> Callable[[int], bool | str]:
    name = b.names[seat]
    if code == "SUP":
        return lambda j: name not in book.others[b.at + j]
    value = {"MARG": crowded, "LIQ": thin}[code]
    return lambda j: value(book.tapes[name], b.at + j - 1)


def margin_step(book: Book, b: Batch, seat: int, day: int) -> str:
    """Did the balance itself rise on the day MARG crossed?"""

    balance, u = book.tapes[b.names[seat]].margin, b.at + day - 1
    if balance[u] is None or balance[u - 1] is None:
        return "unknown"
    change = balance[u] - balance[u - 1]
    return "up" if change > 0 else "down" if change < 0 else "flat"


def _tally(found: Iterable[Watch]) -> dict[str, Any]:
    count: Counter = Counter()
    for one in found:
        if one.how in (
            "swap",
            "day60",
            "never",
            "already",
            "already_after_halt",
            "unwatched",
        ):
            count[one.how] += 1
        else:
            count[f"{'midway' if one.began else 'start'}:{one.how}"] += 1
    return dict(sorted(count.items()))


def halted_bars(book: Book) -> dict[str, Any]:
    """The bars inside a halt (the bar counts, as ``TradingHalt`` says), over the days
    any window of a seat reads, and whose they are."""

    days: Counter = Counter()
    for b in book.batches:
        for n in b.names:
            for t in book.tapes[n].barred:
                if b.at - 1 - WINDOW <= t < b.at + HOLD:
                    days["/".join(book.symbols[n][:2]), book.axis[t]] += 1
    return {
        "seat_days": sum(days.values()),
        "which": [[name, day, count] for (name, day), count in sorted(days.items())],
    }


def inventory(book: Book) -> dict[str, Any]:
    batches = book.batches
    seats = TOP * len(batches)
    lost = {
        (b.at, s): w.day
        for b in batches
        for s, w in enumerate(b.watches["SUP"])
        if w.how == "swap"
    }
    out: dict[str, Any] = {
        "first": batches[0].day,
        "last": batches[-1].day,
        "batches": len(batches),
        "seats": seats,
        "second_half_from": batches[len(batches) // 2].day,
        "names": len(book.tapes),
        "bars_in_a_halt": halted_bars(book),
        "definitions": {},
    }
    for code in CODES:
        before = [w for one in book.before[code] for w in one]
        now = [w for b in batches for w in b.watches[code]]
        old = {
            "swaps": sum(w.how == "swap" for w in before),
            "start_missing": sum(w.how == "missing" and not w.began for w in before),
            "midway_missing": sum(w.how == "missing" and w.began for w in before),
        }
        wanted = (RECOUNT[code], *RECOUNT_MISSING[code])
        days, years, months, how = Counter(), Counter(), Counter(), Counter()
        back, step, no_bar, pool, risk, together = Counter(), Counter(), 0, [], [], []
        struck: dict[tuple[int, int], int] = Counter()
        for b in batches:
            mine = b.orders(code)
            for m in play(
                b.names, [True] * TOP, lambda j, b=b: book.h2[b.at + j], mine,
                lambda _seat, _j: True, lambda _name, _j: True,
            ):  # fmt: skip
                how[m.how] += 1
            together += map(len, mine.values())
            for j, chosen in mine.items():
                watches = b.watches[code]
                pool.append(sum(w.seen >> j & 1 for w in watches))
                risk.append(sum(_at_risk(w, j) for w in watches))
                for s in chosen:
                    struck[b.names[s], b.at + j] += 1
                    days[j] += 1
                    years[b.day.year] += 1
                    months[book.axis[b.at + j + 1].year] += 1
                    back[undone(state_of(book, code, b, s), j)] += 1
                    if code == "MARG":
                        step[margin_step(book, b, s, j)] += 1
                    no_bar += book.tapes[b.names[s]].traded[b.at + j + 1] is None
        lags = sorted(days.elements())
        swaps = len(lags)
        block: dict[str, Any] = {
            "recount": {**old, "same": tuple(old.values()) == wanted},
            "changed": dict(sorted(Counter(
                f"{_short(a)} -> {_short(b)}"
                for a, b in zip(before, now, strict=True)
                if (a.how, a.day) != (b.how, b.day)
            ).items())),
            "outcomes": _tally(now),
            "seats_with_a_halt": sum(w.paused for w in now),
            "swaps": swaps,
            "share": swaps / seats,
            "a_batch": swaps / len(batches),
            "median_day": statistics.median(lags) if lags else None,
            "mean_days_left": HOLD - statistics.fmean(lags) if lags else None,
            "by_signal_year": dict(sorted(years.items())),
            "by_deal_year": dict(sorted(months.items())),
            "without_prices": dict(how),
            "no_bar_on_the_next_session": no_bar,
            "undone_within_5": dict(back),
            "decision_dates": len({d for _, d in struck}),
            "names_and_dates": len(struck),
            "batches_struck_together": swaps / len(struck) if struck else None,
            "most_a_batch_a_day": max(together, default=0),
            "pool_mean": statistics.fmean(pool) if pool else None,
            "at_risk_mean": statistics.fmean(risk) if risk else None,
            "also_SUP": sum(
                (b.at, s) in lost
                for b in batches for c in b.orders(code).values() for s in c
            ),
            "also_SUP_same_day": sum(
                lost.get((b.at, s)) == j
                for b in batches for j, c in b.orders(code).items() for s in c
            ),
            "kept": swaps / seats >= MIN_SHARE,
        }  # fmt: skip
        if step:
            block["margin_that_day"] = dict(step)
        block["twins"] = {k: _twin_counts(book, code, k) for k in KINDS}
        out["definitions"][code] = block
    return out


def _short(one: Watch) -> str:
    return one.how if one.how != "missing" else ("midway" if one.began else "start")


def _at_risk(one: Watch, j: int) -> bool:
    """Watched, and the signal still to come (or come just now)."""

    return one.began and bool(one.seen >> j & 1) and (one.day is None or one.day >= j)


def _twin_counts(book: Book, code: str, kind: str, seeds: int = 20) -> dict[str, Any]:
    draws, struck, drawn, short = Draws(code, kind, seeds), Counter(), 0, 0
    for b in book.batches:
        draws.forget(b.day)
        found, missed = twins_of(b, code, [True] * TOP, draws, book.axis)
        short += missed
        for seed, orders in enumerate(found):
            for j, seats in orders:
                drawn += len(seats)
                struck.update((seed, b.names[s], b.at + j) for s in seats)
    return {
        "batches_struck_together": drawn / len(struck) if struck else None,
        "not_drawn": short / seeds,
    }


# --- money ------------------------------------------------------------------------------------------------


def net_until(
    quote: Callable[[int, int], pr.Quote | None],
    name: int,
    buy: int,
    due: int,
    last: int,
) -> fs.Net | None:
    """``first_screen.net_of`` with any due session."""

    q = quote(name, buy)
    if q is None or not q.tradable or q.locked_up:
        return None
    units = pr.buy_units(1.0, q.open)
    for s in range(due, last + 1):
        q = quote(name, s)
        if q is not None and q.tradable and not q.locked_down:
            price = q.close if s == due else q.open
            return fs.Net(pr.sale_proceeds(units, price) - 1.0)
    for s in range(last, buy - 1, -1):
        q = quote(name, s)
        if q is not None and q.tradable:
            return fs.Net(pr.sale_proceeds(units, q.close) - 1.0, True)
    raise AssertionError("the buy itself was tradable")


class Priced:
    """One batch's seats in money, asked once each."""

    def __init__(self, b: Batch, h2, quote, session: int, last: int):
        self.b, self.h2, self.quote = b, h2, quote
        self.session, self.last = session, last  # T's market session
        self.due = session + HOLD
        self.hold = [net_until(quote, n, session + 1, self.due, last) for n in b.names]
        self.bought = [net is not None for net in self.hold]
        self._out: dict[tuple[int, int], float | None] = {}
        self._into: dict[tuple[int, int], fs.Net | None] = {}
        self._gain: dict[Orders, float] = {}

    def out(self, seat: int, j: int) -> float | None:
        """What 1 paid at the first open is worth sold at the open of session j."""

        key = seat, j
        if key not in self._out:
            name = self.b.names[seat]
            q = self.quote(name, self.session + j)
            good = q is not None and q.tradable and not q.locked_down
            units = pr.buy_units(1.0, self.quote(name, self.session + 1).open)
            self._out[key] = pr.sale_proceeds(units, q.open) if good else None
        return self._out[key]

    def into(self, name: int, j: int) -> fs.Net | None:
        key = name, j
        if key not in self._into:
            self._into[key] = net_until(
                self.quote, name, self.session + j, self.due, self.last
            )
        return self._into[key]

    def play(self, orders: Mapping[int, Sequence[int]]) -> list[Move]:
        return play(
            self.b.names, self.bought, lambda j: self.h2[self.b.at + j], orders,
            lambda seat, j: self.out(seat, j) is not None,
            lambda name, j: self.into(name, j) is not None,
        )  # fmt: skip

    def net(self, move: Move) -> fs.Net:
        if move.dealt is None:
            return self.hold[move.seat]
        worth = self.out(move.seat, move.dealt)
        if move.how != "replaced":
            return fs.Net(worth - 1.0)
        into = self.into(move.new, move.dealt)
        return fs.Net(worth * (1.0 + into.value) - 1.0, into.overdue)

    def gain(self, orders: Orders) -> float:
        """The sum over the batch's seats, less the same seats held."""

        if orders not in self._gain:
            self._gain[orders] = math.fsum(
                self.net(m).value - self.hold[m.seat].value
                for m in self.play(dict(orders))
            )
        return self._gain[orders]

    def forget(self) -> None:
        """A thousand seeds' orders of every batch would not fit in memory."""

        self._gain.clear()


def own_orders(one: Priced, code: str) -> dict[int, list[int]]:
    """The definition's orders on the seats that were bought."""

    found = {
        j: [s for s in seats if one.bought[s]]
        for j, seats in one.b.orders(code).items()
    }
    return {j: seats for j, seats in found.items() if seats}


def simulate(
    priced: Sequence[Priced], moves: Sequence[Sequence[Move]], first: int, last: int
) -> pr.Simulation:
    """``portfolio_research.simulate`` with the moves: a seat's proceeds buy its
    replacement at the same open, due the same day, or stay in the account."""

    cash = [1.0 / HOLD] * HOLD
    result = pr.Simulation([], [], [])
    starts = {p.session + 1: at for at, p in enumerate(priced)}
    deals: dict[int, list[tuple[int, Move]]] = defaultdict(list)
    for at, (p, mine) in enumerate(zip(priced, moves, strict=True)):
        for m in mine:
            if m.dealt is not None:
                deals[p.session + m.dealt].append((at, m))
    seats: dict[tuple[int, int], pr.Position] = {}
    held: list[pr.Position] = []
    for s in range(first, last + 1):
        quote = priced[0].quote
        for p in held:
            if p.due < s and p.sold is None:
                q = quote(p.instrument_id, s)
                if q is not None and q.tradable and not q.locked_down:
                    pr._sell(p, s, q.open, "delayed", cash)
        paid = 0.0
        for at, m in deals.get(s, ()):
            p = seats[at, m.seat]
            pr._sell(p, s, quote(p.instrument_id, s).open, "swapped", cash)
            result.counts["swapped"] += 1
            if m.how == "replaced":
                price = quote(m.new, s).open
                new = pr.Position(p.account, m.new, pr.buy_units(p.proceeds, price), s,
                                  p.due, p.proceeds, price)  # fmt: skip
                cash[p.account] -= new.cost
                paid += new.cost
                held.append(new)
                result.positions.append(new)
        if s in starts:
            batch, account = priced[starts[s]], (s - first) % HOLD
            share = cash[account] / TOP
            for seat, name in enumerate(batch.b.names):
                if not batch.bought[seat]:
                    result.counts["not_bought"] += 1
                    continue
                price = quote(name, s).open
                p = pr.Position(account, name, pr.buy_units(share, price), s, batch.due,
                                share, price)  # fmt: skip
                cash[account] -= share
                paid += share
                held.append(p)
                seats[starts[s], seat] = p
                result.positions.append(p)
                result.counts["bought"] += 1
        value = 0.0
        for p in held:
            if p.sold is not None:
                continue
            q = quote(p.instrument_id, s)
            if q is not None and q.tradable:
                p.mark = q.close
                if p.due == s and not q.locked_down:
                    pr._sell(p, s, q.close, "close", cash)
                    continue
            value += p.units * p.mark
        held = [p for p in held if p.sold is None]
        equity = sum(cash) + value
        result.equity.append(equity)
        result.invested.append(value / equity if equity > 0 else 0.0)
        result.bought.append(paid)
    result.counts["unsold"] = len(held)
    return result


def curve(simulation: pr.Simulation) -> dict[str, Any]:
    returns = pr.daily_returns(simulation.equity)
    return {
        "returns": returns,
        "counts": dict(simulation.counts),
        **pr.curve_metrics(returns, simulation.invested, er._turnover(simulation)),
    }


def check_engine(
    ctx: er.Context, priced: Sequence[Priced], first: int, last: int
) -> dict:
    """Held to the end, the seats and the curve here are the engine's own."""

    picks = {p.session + 1: p.b.names for p in priced}
    theirs = pr.with_cash(
        pr.simulate(picks, ctx.quote, first, last, HOLD, TOP), ctx.quote, last
    )
    mine = simulate(priced, [()] * len(priced), first, last)
    at = {p.session + 1: p for p in priced}
    for p in theirs.positions:
        batch = at[p.bought]
        net, paid = batch.hold[batch.b.names.index(p.instrument_id)], pr.paid_return(p)
        if net is None or net.overdue != (paid is None) or (
            paid is not None and not math.isclose(net.value, paid, rel_tol=1e-9, abs_tol=1e-9)
        ):  # fmt: skip
            raise ScreenError(f"{p.instrument_id} is not the engine's trade")
    if len(theirs.positions) != sum(sum(p.bought) for p in priced) or not all(
        math.isclose(a, b, rel_tol=1e-9)
        for a, b in zip(mine.equity, theirs.equity, strict=True)
    ):
        raise ScreenError("the curve held to the end is not the engine's")
    return curve(mine)


def moved_block(
    book: Book, code: str, priced: Sequence[Priced], moves: Sequence[Sequence[Move]]
) -> dict[str, Any]:
    """What became of the signals, and the difference each kind of end made."""

    places = sum(sum(p.bought) for p in priced)
    gains: dict[str, list[float]] = defaultdict(list)
    counts: Counter = Counter()
    waits: list[int] = []
    for p, mine in zip(priced, moves, strict=True):
        counts["signals_not_held"] += sum(
            not p.bought[s] for seats in p.b.orders(code).values() for s in seats
        )
        for m in mine:
            gain = p.net(m).value - p.hold[m.seat].value
            counts["signals"] += 1
            counts[m.how] += 1
            if m.dealt is not None:
                counts["sold"] += 1
                waits.append(m.dealt - m.decided - 1)
            groups = ["all", m.how]
            groups.append(
                "undone:" + undone(state_of(book, code, p.b, m.seat), m.decided)
            )
            if code == "MARG":
                groups.append("margin:" + margin_step(book, p.b, m.seat, m.decided))
            for key in groups:
                gains[key].append(gain)
    counts["sold_late"] = sum(w > 0 for w in waits)
    in_cash = math.fsum(gains["no_candidate"] + gains["not_bought"]) / places
    return {
        "counts": dict(sorted(counts.items())),
        "most_sessions_late": max(waits, default=0),
        "gain_a_swap": {
            k: {"seats": len(v), "mean": statistics.fmean(v), "better": sum(x > 0 for x in v) / len(v)}
            for k, v in sorted(gains.items()) if v
        },
        "of_the_difference_in_cash": in_cash,
    }  # fmt: skip


def measured(
    ctx: er.Context, book: Book, progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[Priced], dict[str, list[list[Move]]]]:
    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    shift = bisect_left(sessions, book.batches[0].day) - book.batches[0].at
    low, high = book.batches[0].at, book.batches[-1].at + HOLD
    if list(sessions[low + shift : high + shift + 1]) != book.axis[low : high + 1]:
        raise ScreenError("the list dates are not the market's sessions")
    quote = ctx.market.quote
    priced = [Priced(b, book.h2, quote, b.at + shift, last) for b in book.batches]
    first = priced[0].session + 1
    progress("held")
    lines = {"H2": check_engine(ctx, priced, first, last)}
    progress("engine")

    change = {
        "main": fs.value,
        "overdue_left_out": lambda n: None if n is None or n.overdue else n.value,
        "overdue_lost": lambda n: None if n is None else -1.0 if n.overdue else n.value,
        "not_bought_is_zero": lambda n: 0.0 if n is None else n.value,
    }
    halves = fs.halves(priced)
    nets = {"H2": [p.hold for p in priced]}
    moves: dict[str, list[list[Move]]] = {}
    for code in CODES:
        moves[code] = [p.play(own_orders(p, code)) for p in priced]
        nets[code] = []
        for p, mine in zip(priced, moves[code], strict=True):
            seats = list(p.hold)
            for m in mine:
                seats[m.seat] = p.net(m)
            nets[code].append(seats)
        lines[code] = curve(simulate(priced, moves[code], first, last))
    progress("definitions")

    def arm(code: str, how=fs.value) -> list[list[float | None]]:
        return [[how(n) for n in seats] for seats in nets[code]]

    base = arm("H2")
    results: dict[str, dict[str, Any]] = {}
    blocks: dict[str, Any] = {}
    for code in CODES:
        mine = arm(code)
        parts = {h: fs.gap(mine[p], base[p]) for h, p in halves.items()}
        whole = fs.group(mine)
        results[code] = {
            "first_delta": parts["first"]["mean"],
            "second_delta": parts["second"]["mean"],
            "mean_delta": parts["all"]["mean"],
            "win_rate": whole["win_rate"],
            "drawdown": lines[code]["max_drawdown"],
            "turnover": lines[code]["turnover"],
            "coverage": whole["trades"] / (TOP * len(priced)),
            "beat_20d": ss.share(
                ss.wins(lines[code]["returns"], lines["H2"]["returns"])
            ),
        }
        moved = {
            h: moved_block(book, code, priced[p], moves[code][p])
            for h, p in halves.items()
        }
        rest = results[code]["mean_delta"] - moved["all"]["of_the_difference_in_cash"]
        blocks[code] = {
            "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
            "gaps": parts,
            "other_rules": {
                name: fs.pooled(arm(code, how)) - fs.pooled(arm("H2", how))
                for name, how in change.items()
            },
            "moved": moved,
            "difference_without_cash": rest,
            "only_by_cash": results[code]["mean_delta"] > 0 >= rest,
        }
    twins: dict[str, Any] = {}
    places = {h: sum(sum(x.bought) for x in priced[p]) for h, p in halves.items()}
    for kind in KINDS:
        batch, short, split = {}, {}, {}
        for code in CODES:
            draws, missed = Draws(code, kind, SEEDS), 0
            totals = {h: [0.0] * SEEDS for h in ("first", "second")}
            for at, p in enumerate(priced):
                draws.forget(p.b.day)
                found, lost = twins_of(p.b, code, p.bought, draws, book.axis)
                missed += lost
                into = totals["first" if at < halves["first"].stop else "second"]
                for seed, orders in enumerate(found):
                    into[seed] += p.gain(orders)
                p.forget()
            batch[code] = [
                (a + b) / places["all"] for a, b in zip(*totals.values(), strict=True)
            ]
            short[code] = missed / SEEDS
            split[code] = {
                h: statistics.fmean(v) / places[h] for h, v in totals.items()
            }
            progress(f"twins-{kind}-{code}")
        twins[kind] = {
            **fs.standardised(batch, {c: results[c]["mean_delta"] for c in CODES}),
            "not_drawn": short,
            "halves": split,
        }
    bar = max(one["threshold"] for one in twins.values())
    for code in CODES:
        results[code]["score"] = min(t["each"][code]["score"] for t in twins.values())
    order = {code: results[code] for code in sorted(CODES, reverse=True)}
    nominated = fs.nominate(order, bar)  # a tie goes to the last code
    return (
        {"best_random_p95": bar, "results": results},
        {
            "H2": {
                "groups": {h: fs.group(base[p]) for h, p in halves.items()},
                "overdue": sum(
                    n is not None and n.overdue for s in nets["H2"] for n in s
                ),
            },
            "definitions": blocks,
            "curves": {
                c: {k: v for k, v in one.items() if k != "returns"}
                for c, one in lines.items()
            },
            "twins": twins,
            "nominated": nominated,
            "outcome": outcome(nominated, blocks),
        },
        priced,
        moves,
    )


def outcome(nominated: str | None, blocks: Mapping[str, Any]) -> str:
    """Fixed before any return: a nominee better only by its cash stops the whole
    batch, and no second one takes its place."""

    if nominated is None:
        return "stopped"
    return "only_by_cash" if blocks[nominated]["only_by_cash"] else "nominated"


# --- what is frozen -------------------------------------------------------------------------------------------


def definitions_sha256() -> str:
    """Every fixed number and every function that makes an order or a number."""

    mine = (
        Tape, tape, missing, crowded, thin, Watch, watch, Move, play, Batch, batches_of,
        read_tapes, build, watched, Draws, twins_of, undone, state_of, margin_step, net_until,
        Priced, own_orders, simulate, curve, check_engine, moved_block, measured, outcome,
    )  # fmt: skip
    theirs = (
        fs.stored_lists, fs.pooled, fs.centred, fs.gap, fs.group, fs.percentile_95,
        fs.best_of, fs.standardised, fs.nominate, fs.halves,
    )  # fmt: skip
    body = {
        "version": VERSION, "names": NAMES, "codes": CODES,
        "numbers": [TOP, HOLD, LAST, WINDOW, LOTS, FLOOR, MIN_SHARE, MIN_DEFINITIONS,
                    SEEDS, KINDS, BACK, mg.MEANINGFUL],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "files": {k: v for k, v in ss.FILES.items() if k.endswith("picks.csv")},
        "sources": [inspect.getsource(f) for f in (*mine, *theirs)],
    }  # fmt: skip
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen() -> dict[str, Any]:
    """The batch for ``topic_index.py screen freeze``."""

    signals = {
        "SUP": "名單日在 X4 或 F2 前 20 名，持有中當天收盤後兩榜都沒有它",
        "MARG": "（融資餘額 u 減 u−20）× 1,000 股，從低於變成達到或超過 u 前 20 日平均成交股數；u＝決定日的前一個交易日",
        "LIQ": "u 在內 20 日平均成交量從至少 1,000 張變成低於 1,000 張；u＝決定日的前一個交易日",
    }  # fmt: skip
    rest = (
        "；第 1～59 個交易日收盤決定，次一開盤換成 H2 前一晚最前面、還沒持有的一檔，抱到原到期日，"
        "每席最多一次；賣不掉就每天重試，買不到就留現金；無成交記 0，停牌後重新累積，下市與原因不明停止觀察"
    )
    return {
        "batch": f"{DESIGN}-1",
        "decision": DECISION,
        "base": "H2（explore_research X2：high_gap_240 大者先，N＝20、K＝60），一直抱到期",
        "size": TOP,
        "days": HOLD,
        "seed": int(DESIGN),
        "control": (
            f"一直抱到期；同批、同日、同檔數、同剩餘天數的隨機換股 {SEEDS} 個種子，從當天還持有而且"
            "看得到訊號資料的席次抽，不看賣不賣得掉；兩種抽法：" + "、".join(KIND_NAMES.values())
            + "；差減自己隨機換股的平均、除以標準差成分數，門檻是每個種子整批最高分的第 95 百分位；"
            "兩種抽法取較低的分數比較高的門檻；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": code,
                "role": "進出場",
                "signal": f"{signals[code]}{rest}；{TOOL} 第 {VERSION} 版 {definitions_sha256()[:8]}",
                "direction": "每席扣成本後平均比一直抱到期高",
            }
            for code in CODES
        ],
    }  # fmt: skip


# --- the command line --------------------------------------------------------------------------------------------


def stopped_by(counted: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on: the recount, or too few swaps."""

    each = counted["definitions"]
    problems = [
        f"{c}: not the recount" for c in CODES if not each[c]["recount"]["same"]
    ]
    problems += [
        f"{c}: {each[c]['swaps']} swaps, approved for {APPROVED[c]}"
        for c in CODES
        if each[c]["swaps"] != APPROVED[c]
    ]
    kept = [c for c in CODES if each[c]["kept"]]
    if len(kept) < MIN_DEFINITIONS:
        problems.append(f"only {kept} swap {MIN_SHARE:.0%} of the seats")
    elif len(kept) < len(CODES):
        problems.append(f"{sorted(set(CODES) - set(kept))} must be dropped first")
    return problems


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
    book = build(db, source)
    lap("signals")
    report["inventory"] = inventory(book)
    ec.write_json(out / "inventory.json", report)
    lap("inventory")
    problems = stopped_by(report["inventory"])
    if problems:
        raise ScreenError("; ".join(problems))
    if freeze is not None:
        ctx = er.load_context(db, er.LOAD_FROM, LAST, out / "raw")
        lap("load")
        report["h2_again"] = fs.same_as_864(ctx, db, source, out)
        lap("h2-again")
        fields, blocks, priced, moves = measured(ctx, book, lap)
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
        write_seats(out, ctx.market.panel, book, priced, moves)
        (out / "summary.md").write_text(
            "\n".join(summary_lines(report)) + "\n", encoding="utf-8"
        )
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


def write_seats(out: Path, panel, book: Book, priced, moves) -> None:
    """Every seat: held to the end, and under each definition."""

    def put(net: fs.Net | None) -> str:
        return "" if net is None else f"{net.value:.10f}"

    rows = []
    for at, p in enumerate(priced):
        mine = {code: {m.seat: m for m in moves[code][at]} for code in CODES}
        for seat, name in enumerate(p.b.names):
            row = [p.b.day, seat + 1, *panel.symbols[name][:2], put(p.hold[seat])]
            for code in CODES:
                m = mine[code].get(seat)
                if m is None:
                    row += [""] * 5
                    continue
                dealt = "" if m.dealt is None else book.axis[p.b.at + m.dealt]
                new = "" if m.new is None else "/".join(panel.symbols[m.new][:2])
                row += [book.axis[p.b.at + m.decided], dealt, new, m.how, put(p.net(m))]
            rows.append(row)
    heads = [
        f"{c}_{k}" for c in CODES for k in ("decided", "dealt", "new", "how", "net")
    ]
    mg.write_rows(
        out / "seats.csv",
        ["signal_date", "rank", "exchange", "symbol", "held_net", *heads],
        rows,
    )


ENDS = {
    "all": "全部換股訊號", "replaced": "換到新股", "no_candidate": "沒有可補的，留現金",
    "not_bought": "補位買不到，留現金", "unsold": "一直賣不掉，抱到期",
    "undone:yes": "5 日內訊號消失", "undone:no": "5 日內沒有消失", "undone:unknown": "看不滿 5 日",
    "margin:up": "觸發當天融資增加", "margin:flat": "觸發當天融資不變",
    "margin:down": "觸發當天融資減少", "margin:unknown": "觸發當天融資缺",
}  # fmt: skip


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    _pct, _points, half = (
        ec._pct,
        ec._points,
        {"all": "全期", "first": "前半", "second": "後半"},
    )
    results, blocks, twins = report["results"], report["definitions"], report["twins"]
    main, halves, dealt, ends, rules = [], [], [], [], []
    for code in CODES:
        r, b = results[code], blocks[code]
        main.append(
            [code, NAMES[code], *fs._ranges(b["gaps"]["all"]), _points(r["first_delta"]),
             _points(r["second_delta"]), _pct(r["win_rate"], 1), _pct(r["drawdown"]),
             f"{r['turnover']:.2f}", _pct(r["coverage"], 1), _pct(r["beat_20d"], 1)]
            + [f"{_points(t['each'][code]['mean'])}／{_points(t['each'][code]['stdev'])}"
               f"／{t['each'][code]['score']:.2f}" for t in twins.values()]
        )  # fmt: skip
        rules.append([code, *(_points(v) for v in b["other_rules"].values()),
                      _points(b["difference_without_cash"])])  # fmt: skip
        for h, name in half.items():
            g, c = b["groups"][h], b["moved"][h]["counts"]
            halves.append([code, name, g["trades"], _pct(g["net"]), _pct(g["win_rate"], 1),
                           *fs._ranges(b["gaps"][h])])  # fmt: skip
            dealt.append([code, name, *(c.get(k, 0) for k in (
                "signals", "signals_not_held", "sold", "sold_late", "unsold", "replaced",
                "no_candidate", "not_bought"))])  # fmt: skip
            ends += [[code, name, ENDS[k], v["seats"], _points(v["mean"]), _pct(v["better"], 1)]
                     for k, v in b["moved"][h]["gain_a_swap"].items()]  # fmt: skip
    base, line = report["H2"]["groups"], report["curves"]["H2"]
    ranges = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    only = [c for c in CODES if blocks[c]["only_by_cash"]]
    ends_as = {
        "stopped": "沒有，整批停",
        "nominated": f"{report['nominated']}（最多到前瞻觀察）",
        "only_by_cash": f"{report['nominated']} 過線，但改善只來自留現金：不支持換股、不登記，"
        "也不改提名第二名，整批停",
    }
    unpaired = "、".join(
        f"{c} {KIND_NAMES[k]} {t['not_drawn'][c]:.2f} 席"
        for k, t in twins.items() for c in CODES if t["not_drawn"][c]
    )  # fmt: skip
    return [
        f"# 第二批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同；一直抱到期的每席與淨值和原引擎相同",
        f"- 一直抱到期：每席 {_pct(base['all']['net'])}（前半 {_pct(base['first']['net'])}、後半 "
        f"{_pct(base['second']['net'])}），勝率 {_pct(base['all']['win_rate'], 1)}，最大回撤 "
        f"{_pct(line['max_drawdown'])}，年換手 {line['turnover']:.2f}",
        f"- 提名門檻 {report['best_random_p95']:.2f}（"
        + "、".join(f"{KIND_NAMES[k]} {v['threshold']:.2f}" for k, v in twins.items())
        + "）；分數取兩種抽法較低的，門檻取較高的",
        f"- 提名：{ends_as[report['outcome']]}",
        f"- 改善只來自留現金、不支持換股的：{'、'.join(only) or '沒有'}",
        "- 「20 日視窗贏」是每個 20 個交易日的窗裡報酬高於一直抱到期的比例，不是贏過大盤或母體，也不是每席的勝率",
        f"- 隨機換股抽不滿的（每個種子平均）：{unpaired + '，沒有完全配對' if unpaired else '沒有'}",
        "", "## 限制", "",
        "- 兩種抽法取低的分數、高的門檻，偏保守，可能漏掉真的有用的",
        "- 每年重抽的順位整年固定，後來才看得到資料的席次比較容易被抽到，不是完全均勻",
        "- SUP 和隨機換股比，對 SUP 不利：它換掉的是買進時另一榜也選到的，#1985 公開過這一類每筆多 1.44 個百分點"
        "（區間含 0）。沒過只能寫「分不出來」或「沒有比隨機換股好」，不能寫成「失去支持沒有用」",
        "- 融資觸發後多半 5 日內就恢復，可能只是在門檻附近來回；量縮可能是惜售",
        "- 滑價是固定的，證明不了退出成本真的變低",
        "- 換進來的是當天最強的 H2，贏過一直抱到期可能只是換成新的強股", "",
        "## 和一直抱到期比，每席扣成本後", "",
        *hp.table(["代號", "定義", *ranges, "前半", "後半", "勝率", "最大回撤", "年換手", "買到的席次",
                   "20 日視窗贏", *(f"隨機（{KIND_NAMES[k]}）平均／標準差／分數" for k in twins)], main),
        "", "## 前半與後半", "",
        *hp.table(["代號", "段", "席", "每席", "勝率", *ranges], halves),
        "", "## 訊號之後怎麼了（席）", "",
        *hp.table(["代號", "段", "觸發", "觸發但一開始沒買到", "賣出", "其中延後才賣出", "一直賣不掉",
                   "換到新股", "沒有可補的", "補位買不到"], dealt),
        "", "## 換的那一席比抱著差多少", "",
        *hp.table(["代號", "段", "哪些", "席", "每席差（百分點）", "比抱著好的比例"], ends),
        "", "## 換一種算法，和一直抱到期的差（百分點）", "",
        *hp.table(["代號", "主要算法", "賣不掉的不算", "賣不掉的全部賠光", "買不到的算 0", "扣掉留現金那些的差"], rules),
    ]  # fmt: skip


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--source", required=True, help="#1985's stored source files")
    parser.add_argument("--out", required=True, help="a new directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--inventory", action="store_true", help="counts only: no price is read"
    )
    mode.add_argument("--freeze", help="freeze.json of topic_index.py screen freeze")
    parser.add_argument("--min-free-gb", type=float, default=ec.bb.MIN_FREE_GB)
    return parser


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
