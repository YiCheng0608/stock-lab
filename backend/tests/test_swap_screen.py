"""#2012: the second cheap screen (tools/research/swap_screen.py)."""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import first_screen as fs  # noqa: E402
import portfolio_research as pr  # noqa: E402
import swap_screen as tool  # noqa: E402
import topic_index  # noqa: E402

SIZE = 130
AXIS = [date(2016, 3, 1) + timedelta(days=n) for n in range(SIZE)]
LOT = tool.LOTS


def tape(volume=2_000.0, margin=0.0, holes=(), no_trade=(), halts=(), last=SIZE - 1):
    """``volume`` in lots and ``margin``: a number or a function of the day."""

    def of(value, t):
        return value(t) if callable(value) else value

    gone = {*holes, *no_trade, *range(last + 1, SIZE)}
    for start, resume in halts:
        gone |= set(range(start, resume))
    return tool.tape(
        AXIS,
        {AXIS[t]: of(volume, t) * LOT for t in range(SIZE) if t not in gone},
        {AXIS[t]: of(margin, t) for t in range(SIZE)},
        [AXIS[t] for t in no_trade],
        [(AXIS[a], AXIS[b]) for a, b in halts],
        AXIS[last],
    )


def watch(value, one, at=40):
    return tool.watch(lambda j: value(one, at + j - 1))


# --- the three signals read nothing of the decision day ------------------------------------


def test_margin_by_hand():
    """2,000 lots a day: 1,999 more lots of margin in 20 days are not enough, 2,000 are."""

    assert tool.crowded(tape(margin=lambda t: 1_999.0 * (t >= 60)), 60) is False
    assert tool.crowded(tape(margin=lambda t: 2_000.0 * (t >= 60)), 60) is True
    # the mean volume is of the 20 days before u: u's own volume is not in it
    loud = tape(lambda t: 2_000.0 + 1e6 * (t == 60), lambda t: 2_000.0 * (t >= 60))
    assert tool.crowded(loud, 60) is True


def test_liquidity_by_hand():
    """Nineteen days of 1,000 lots and u's 999 are under the floor; 1,000 are not."""

    assert tool.thin(tape(1_000.0), 60) is False
    assert tool.thin(tape(lambda t: 1_000.0 - (t == 60)), 60) is True


def test_a_balance_and_a_volume_are_known_a_session_later():
    """Both change on list day 60.  The seat of T = 40 decides at the close of its
    session 21 (day 61), not of 20 (day 60)."""

    for value, one in (
        (tool.crowded, tape(margin=lambda t: 5_000.0 * (t >= 60))),
        (tool.thin, tape(lambda t: 1_000.0 - (t >= 60))),
    ):
        found = watch(value, one)
        assert (found.how, found.day) == ("swap", 21)


def test_what_comes_later_changes_no_decision():
    now = tape(margin=lambda t: 5_000.0 * (t == 60))
    later = tape(
        lambda t: 2_000.0 if t <= 60 else 1.0,
        lambda t: 5_000.0 * (t == 60) + 9e9 * (t > 60),
    )
    assert watch(tool.crowded, now).day == watch(tool.crowded, later).day == 21


def book_of(h2, others, tapes, batches=(0,)):
    made = [tool.Batch(i, AXIS[i], h2[i]) for i in batches]
    return tool.watched(tool.Book(AXIS, h2, others, made, tapes, {}))


def test_support_is_lost_on_the_evening_neither_list_has_it():
    names = list(range(1, 21))
    others = [{1, 2, 3}] * 10 + [{2, 3}] * 5 + [{1, 2, 3}] * (SIZE - 15)
    others[60] = {2}  # session 60 is too late for name 3
    found = book_of([names] * SIZE, others, {n: tape() for n in names})
    first, second, third, fourth = found.batches[0].watches["SUP"][:4]
    assert (first.how, first.day) == ("swap", 10)
    assert (second.how, third.how, third.day) == ("never", "day60", 60)
    assert fourth.how == "already"  # never had it: no signal, yet observable
    assert fourth.seen >> 30 & 1


def test_the_seats_are_watched_with_that_lag():
    """The same through the batch: day 60 changes, session 21 of T = 40 decides."""

    names = list(range(1, 21))
    tapes = {n: tape() for n in names}
    tapes[1] = tape(margin=lambda t: 5_000.0 * (t >= 60))
    tapes[2] = tape(lambda t: 1_000.0 - (t >= 60))
    found = book_of([names] * SIZE, [set()] * SIZE, tapes, batches=(40,))
    b = found.batches[0]
    assert b.orders("MARG") == {21: [0]} and b.orders("LIQ") == {21: [1]}
    assert tool.state_of(found, "MARG", b, 0)(20) is False
    assert tool.state_of(found, "MARG", b, 0)(21) is True
    assert tool.margin_step(found, b, 0, 21) == "up"
    assert tool.margin_step(found, b, 0, 22) == "flat"


# --- why a volume is missing ------------------------------------------------------------------


def test_a_no_trade_day_counts_zero_and_is_watched_on():
    """21,000 lots in 20 days less one day of 1,050 are 997.5 a day: under the floor."""

    one = tape(1_050.0, no_trade=[60])
    assert tool.thin(one, 60) is True
    assert (watch(tool.thin, one).how, watch(tool.thin, one).day) == ("swap", 21)
    assert watch(tool.thin, tape(2_000.0, no_trade=[60])).how == "never"
    assert watch(tool.crowded, tape(2_000.0, no_trade=[60])).how == "never"


def test_a_balance_missing_on_a_no_trade_day_is_passed_over_not_filled():
    """Nothing is decided that evening nor twenty days later; the watch goes on and
    a rise that came meanwhile is the next day's signal."""

    def margin(t):
        return None if t == 60 else 9_000.0 * (t >= rise)

    rise = 999
    quiet = watch(tool.crowded, tape(margin=margin, no_trade=[60]))
    assert quiet.how == "never" and not quiet.paused
    assert [j for j in range(1, 60) if not quiet.seen >> j & 1] == [21, 41]
    rise = 60
    found = watch(tool.crowded, tape(margin=margin, no_trade=[60]))
    assert (found.how, found.day) == ("swap", 22)


def test_a_halt_is_not_watched_and_the_twenty_days_start_again():
    """Halted on days 50 to 54.  LIQ sees 20 days from day 74, MARG a day later."""

    one = tape(2_000.0, halts=[(50, 55)])
    assert [tool.thin(one, u) for u in (49, 50, 54, 55, 73)] == [False] + ["halt"] * 4
    assert tool.thin(one, 74) is False
    assert tool.crowded(one, 74) == "halt" and tool.crowded(one, 75) is False
    found = watch(tool.thin, one)
    assert found.how == "never" and found.paused
    # session j knows day 39 + j: 11 to 34 know a halt or too few days after it
    assert [j for j in range(1, 60) if not found.seen >> j & 1] == list(range(11, 35))


def test_shares_before_and_after_a_halt_are_never_one_window():
    """Fewer shares trade after it: no signal by that alone, and only a later fall is."""

    lower = tape(lambda t: 2_000.0 if t < 50 else 500.0, halts=[(50, 55)])
    assert watch(tool.thin, lower).how == "already_after_halt"
    falls = tape(lambda t: 2_000.0 if t < 50 else 1_000.0 - (t >= 80), halts=[(50, 55)])
    assert (watch(tool.thin, falls).how, watch(tool.thin, falls).day) == ("swap", 41)


def test_a_halt_with_bars_on_its_days_still_parts_the_shares():
    bars = {d: 2_000.0 * LOT for d in AXIS}
    one = tool.tape(AXIS, bars, {}, [], [(AXIS[50], AXIS[52])], AXIS[-1])
    assert tool.thin(one, 51) is False  # a bar outranks the halt
    assert [tool.thin(one, u) for u in (52, 70, 71)] == ["halt", "halt", False]


def test_a_hole_soon_after_a_halt_is_not_hidden_by_it():
    """Trading again on day 55, a hole on day 56, due on the tenth day: that seat was
    never seen again, and it counts as unexplained, not as halted."""

    at = 55 + 9 - tool.HOLD
    one = tape(halts=[(50, 55)], holes=[56])
    assert [tool.thin(one, u) for u in (55, 56, 57, 64)] == ["halt"] + ["unknown"] * 3
    for value in (tool.thin, tool.crowded):
        found = watch(value, one, at=at + 21)
        assert (found.how, found.began) == ("unknown", True)
    assert watch(tool.thin, tape(halts=[(50, 55)]), at=at + 21).how == "never"


@pytest.mark.parametrize("quiet, blank", [(60, 40), (40, 60)])
def test_a_balance_nobody_reported_is_not_hidden_by_a_no_trade_day(quiet, blank):
    def margin(t):
        return None if t in (quiet, blank) else 0.0

    assert tool.crowded(tape(margin=margin, no_trade=[quiet]), 60) == "no_margin"
    assert tool.crowded(tape(margin=margin, no_trade=[quiet, blank]), 60) == "skip"


def test_bars_inside_a_halt_are_counted_by_seat():
    names = list(range(1, 21))
    bars = {d: 2_000.0 * LOT for d in AXIS}
    tapes = {n: tape() for n in names}
    tapes[3] = tool.tape(AXIS, bars, {}, [], [(AXIS[50], AXIS[52])], AXIS[-1])
    made = [tool.Batch(i, AXIS[i], names) for i in (0, 69, 72)]
    found = tool.Book(AXIS, [], [], made, tapes, {})
    found.symbols = {n: ("TWSE", str(n), "") for n in names}
    assert tool.halted_bars(found) == {  # 72 reads from day 51 on
        "seat_days": 5,
        "which": [["TWSE/3", AXIS[50], 2], ["TWSE/3", AXIS[51], 3]],
    }


def test_after_the_last_bar_and_without_a_reason_the_watch_ends():
    gone = watch(tool.thin, tape(last=59))
    assert (gone.how, gone.day, gone.began) == ("delisted", 21, True)
    lost = watch(tool.thin, tape(holes=[60]))
    assert (lost.how, lost.day) == ("unknown", 21)  # never a zero
    for found in (gone, lost):
        assert found.seen >> 20 & 1 and not found.seen >> 21 & 1
    start = watch(tool.thin, tape(holes=[35]))
    assert (start.how, start.day, start.began) == ("unknown", 0, False)
    blank = watch(tool.crowded, tape(margin=lambda t: None if t == 60 else 0.0))
    assert (blank.how, blank.day) == ("no_margin", 21)


def test_the_recounts_treatment_ends_at_any_missing_day():
    for one in (tape(no_trade=[60]), tape(halts=[(60, 65)]), tape(last=59)):
        for value in (tool.thin_before, tool.crowded_before):
            found = watch(value, one)
            assert (found.how, found.day) == ("missing", 21)


def test_a_bar_outranks_a_halt_and_the_last_bar_outranks_both():
    bars = {AXIS[3]: 7.0, AXIS[5]: 8.0}
    made = tool.tape(AXIS, bars, {}, [AXIS[4]], [(AXIS[2], AXIS[5])], AXIS[5])
    assert made.why[:7] == [
        "unknown", "unknown", "halt", None, "halt", None, "delisted",
    ]  # fmt: skip
    assert made.base[4] == 0 and made.base[5] == 5


# --- dealing --------------------------------------------------------------------------------------


NAMES = list(range(1, 21))
YES = [True] * 20


def always(_a, _b):
    return True


def test_two_that_leave_take_two_names_nobody_holds():
    """Held names, the ones about to leave too, are passed over; H2's rank at T goes
    first.  The next day the names sold are free again, the new ones are not."""

    lists = {5: [1, 30, 2, 31, 32], 6: [1, 30, 31, 2, 32]}
    moves = tool.play(NAMES, YES, lists.get, {5: [1, 0], 6: [2]}, always, always)
    assert [(m.seat, m.dealt, m.new, m.how) for m in moves] == [
        (0, 6, 30, "replaced"),
        (1, 6, 31, "replaced"),
        (2, 7, 1, "replaced"),
    ]


def test_without_a_name_to_buy_the_seat_stays_in_cash():
    lists = {5: [1, 2, 30], 6: [30, 31]}
    moves = tool.play(NAMES, YES, lists.get, {5: [0, 1], 6: [2]}, always, always)
    assert [(m.new, m.how) for m in moves] == [
        (30, "replaced"), (None, "no_candidate"), (31, "replaced"),
    ]  # fmt: skip
    locked = tool.play(NAMES, YES, lists.get, {5: [0]}, always, lambda n, _j: n != 30)
    assert [(m.new, m.how) for m in locked] == [(30, "not_bought")]  # no second choice


def test_a_sale_that_waits_chooses_again_every_evening():
    lists = {5: [30], 6: [31], 7: [32, 33]}
    moves = tool.play(
        NAMES, YES, lists.get, {5: [3], 7: [1]}, lambda s, j: s != 3 or j >= 8, always
    )
    assert [(m.seat, m.decided, m.dealt, m.new) for m in moves] == [
        (1, 7, 8, 32), (3, 5, 8, 33),
    ]  # fmt: skip


def test_a_seat_that_cannot_be_sold_keeps_its_reserve_from_the_next_one():
    """Both chose the evening before: seat 0 is stuck, seat 1 still takes the second
    name.  Seat 0 chooses again that evening, and the first is still there."""

    lists = {5: [30, 31, 32], 6: [30, 31, 32]}
    moves = tool.play(
        NAMES, YES, lists.get, {5: [0, 1]}, lambda s, j: s != 0 or j >= 7, always
    )
    assert [(m.seat, m.dealt, m.new) for m in moves] == [(1, 6, 31), (0, 7, 30)]


def test_a_seat_never_sold_keeps_its_name_and_session_60_is_the_last_open():
    asked = []

    def sellable(seat, j):
        asked.append(j)
        return False

    (move,) = tool.play(NAMES, YES, lambda _j: [30], {58: [0]}, sellable, always)
    assert (move.dealt, move.new, move.how) == (None, None, "unsold")
    assert asked == [59, 60]


# --- the random twins -------------------------------------------------------------------------------


def seeded_batch(at=0, hidden=()):
    one = tool.Batch(at, AXIS[at], NAMES)
    every = (1 << 60) - 2
    seats = [tool.Watch("never", None, True, False, every) for _ in NAMES]
    for seat, day in ((0, 5), (1, 5), (2, 9)):
        seats[seat] = tool.Watch("swap", day, True, False, every)
    for seat in hidden:
        seats[seat] = tool.Watch("unknown", 7, True, False, (1 << 7) - 2)
    one.watches["LIQ"] = seats
    return one


@pytest.mark.parametrize("kind", tool.KINDS)
def test_a_twin_leaves_as_many_seats_on_the_same_evenings(kind):
    b = seeded_batch(hidden=[10])
    bought = [n != 15 for n in range(20)]
    found, short = tool.twins_of(b, "LIQ", bought, tool.Draws("LIQ", kind, 200), AXIS)
    assert short == 0 and len(set(found)) > 100
    for orders in found:
        assert [(j, len(seats)) for j, seats in orders] == [(5, 2), (9, 1)]
        drawn = [s for _, seats in orders for s in seats]
        assert len(set(drawn)) == 3 and 15 not in drawn
        assert 10 not in orders[1][1]  # not observable any more on session 9
    assert any(10 in orders[0][1] for orders in found)
    again, _ = tool.twins_of(b, "LIQ", bought, tool.Draws("LIQ", kind, 200), AXIS)
    assert again == found


def test_a_seat_that_was_not_bought_gives_no_signal_to_match():
    b = seeded_batch()
    bought = [n != 0 for n in range(20)]
    found, _ = tool.twins_of(b, "LIQ", bought, tool.Draws("LIQ", "day", 20), AXIS)
    assert all([len(seats) for _, seats in orders] == [1, 1] for orders in found)


def test_seats_that_cannot_be_drawn_are_counted():
    b = seeded_batch(hidden=range(3, 20))
    found, short = tool.twins_of(b, "LIQ", YES, tool.Draws("LIQ", "day", 30), AXIS)
    assert short == 0  # three seats are left and three are wanted
    bought = [n in (0, 1) or n == 2 for n in range(20)]
    b.watches["LIQ"][2] = tool.Watch("swap", 9, True, False, 1 << 5)
    found, short = tool.twins_of(b, "LIQ", bought, tool.Draws("LIQ", "day", 30), AXIS)
    assert short == sum(len(orders[1][1]) == 0 for orders in found) > 0


def test_a_score_is_shared_by_the_batches_for_a_day_or_a_year():
    day, year = (tool.Draws("LIQ", kind, 5) for kind in ("day", "year"))
    first, second, other = date(2016, 3, 1), date(2016, 3, 2), date(2017, 1, 3)
    kept = day.of(7, second)
    assert day.of(7, first) != kept and len(kept) == 5
    assert year.of(7, first) is year.of(7, second)
    assert year.of(7, first) != year.of(7, other) and year.of(7, first) != year.of(
        8, first
    )
    day.forget(second)
    assert list(day.known) == [(7, second)] and day.of(7, second) is kept
    year.forget(second)
    assert len(year.known) == 3
    year.forget(other)
    assert len(year.known) == 1


# --- money -----------------------------------------------------------------------------------------------


def market(seed, names, sessions):
    """Random prices with missing bars, suspensions and locked limits."""

    rng, quotes = random.Random(seed), {}
    for name in names:
        price = 20.0
        for s in range(sessions):
            price *= 1 + rng.uniform(-0.05, 0.05)
            kind = rng.random()
            quotes[name, s] = pr.Quote(
                price,
                price * (1 + rng.uniform(-0.03, 0.03)),
                kind > 0.05,
                locked_up=0.05 < kind < 0.15,
                locked_down=0.15 < kind < 0.3,
            )
    for s in range(70, sessions):
        quotes[names[0], s] = None  # its bars end
    return lambda name, s: quotes[name, s]


def small_book(count=66):
    """Batches on sessions 0.. with H2's list moving on by one a day; random signals."""

    rng = random.Random(4)
    pool = list(range(1, 61))
    h2 = [[pool[(t + k) % 60] for k in range(20)] for t in range(SIZE)]
    found = tool.Book(AXIS, h2, [set() for _ in h2], [], {}, {})
    every = (1 << 60) - 2
    for i in range(count):
        b = tool.Batch(i, AXIS[i], h2[i])
        for code in tool.CODES:
            b.watches[code] = [
                tool.Watch("swap", rng.randrange(1, 60), True, False, every)
                if rng.random() < 0.3
                else tool.Watch("never", None, True, False, every)
                for _ in range(20)
            ]
        found.batches.append(b)
    found.tapes = {n: tape() for n in pool}
    return found, pool


def test_held_to_the_end_a_seat_is_first_screens_trade():
    quote = market(5, NAMES, SIZE)
    for name in NAMES:
        for buy in range(1, 60):
            assert tool.net_until(
                quote, name, buy, buy + 59, SIZE - 1
            ) == fs.net_of(quote, name, buy, SIZE - 1)  # fmt: skip


def test_the_seats_add_up_to_the_curve_and_the_curve_to_the_engine():
    """Every swap by hand: one yuan out at the open, in again, sold on the due day."""

    book, pool = small_book()
    last = SIZE - 1
    quote = market(7, pool, SIZE)
    priced = [tool.Priced(b, book.h2, quote, b.at, last) for b in book.batches]
    tool.check_engine(SimpleNamespace(quote=quote), priced, 1, last)  # or it raises
    moves = [p.play(tool.own_orders(p, "LIQ")) for p in priced]
    run = tool.simulate(priced, moves, 1, last)
    flat = [m for mine in moves for m in mine]
    assert {m.how for m in flat} >= {"replaced", "not_bought"}
    assert any(m.dealt and m.dealt > m.decided + 1 for m in flat)
    assert run.counts["swapped"] == sum(m.dealt is not None for m in flat)
    up, down = (
        (1 + pr.SLIPPAGE) * (1 + pr.FEE),
        (1 - pr.SLIPPAGE) * (1 - pr.FEE - pr.TAX),
    )
    checked = 0
    for p, mine in zip(priced, moves, strict=True):
        for m in mine:
            q = quote(m.new, p.due) if m.new else None
            if m.how != "replaced" or q is None or not q.tradable or q.locked_down:
                continue
            buy, name = p.session + 1, p.b.names[m.seat]
            s = p.session + m.dealt
            wanted = quote(name, s).open / quote(name, buy).open * down / up
            wanted *= q.close / quote(m.new, s).open * down / up
            assert p.net(m).value == pytest.approx(wanted - 1)
            checked += 1
    assert checked > 50
    # the first account's first batch: its cash on its last day is the seats' worth
    first = priced[0]
    worth = [0.0 if n is None else n.value for n in first.hold]
    for m in moves[0]:
        worth[m.seat] = first.net(m).value
    alone = tool.simulate(priced[:1], moves[:1], 1, last)
    held = math.fsum(1 + v for v in worth) / 20
    assert alone.equity[-1] == pytest.approx((59 + held) / 60, rel=1e-9)


def test_a_twins_gain_is_what_the_dealing_makes():
    book, pool = small_book(1)
    one = tool.Priced(book.batches[0], book.h2, market(3, pool, SIZE), 0, SIZE - 1)
    seats = tuple(s for s in range(20) if one.bought[s])[:3]
    orders = ((4, seats[:2]), (30, seats[2:]))
    wanted = sum(
        one.net(m).value - one.hold[m.seat].value for m in one.play(dict(orders))
    )
    assert one.gain(orders) == pytest.approx(wanted)


def test_the_bar_is_in_each_definitions_own_noise():
    """By hand, over this batch's codes: -1, 0 and 1 each, whatever the spread."""

    batch = {"SUP": [0.0, 0.1, 0.2], "MARG": [0.02, 0.0, 0.01], "LIQ": [1.0, 3.0, 2.0]}
    found = fs.standardised(batch, {"SUP": 0.15, "MARG": 0.03, "LIQ": 2.0})
    # best a seed: max(-1, 1, -1), max(0, -1, 1), max(1, 0, 0)
    assert found["threshold"] == pytest.approx(1.0)
    assert [found["each"][c]["score"] for c in tool.CODES] == pytest.approx([0.5, 2, 0])


def test_the_whole_report(monkeypatch, tmp_path):
    monkeypatch.setattr(tool, "SEEDS", 20)
    monkeypatch.setattr(tool, "LAST", AXIS[-1])
    book, pool = small_book()
    quote = market(11, pool, SIZE)
    panel = SimpleNamespace(
        sessions=AXIS, symbols={n: ("TWSE", str(n), "") for n in pool}
    )
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    fields, blocks, priced, moves = tool.measured(ctx, book, lambda _text: None)
    for code, one in fields["results"].items():
        assert set(one) == {
            "first_delta", "second_delta", "mean_delta", "win_rate", "drawdown",
            "turnover", "coverage", "beat_20d", "score",
        }  # fmt: skip
        by_kind = [t["each"][code]["score"] for t in blocks["twins"].values()]
        assert one["score"] == min(by_kind)
        whole = blocks["definitions"][code]["moved"]["all"]
        counts = whole["counts"]
        assert counts["signals"] == counts["sold"] + counts.get("unsold", 0)
        assert counts["sold"] == sum(
            counts.get(k, 0) for k in ("replaced", "no_candidate", "not_bought")
        )
        gain = whole["gain_a_swap"]["all"]
        places = blocks["H2"]["groups"]["all"]["trades"]
        assert one["mean_delta"] == pytest.approx(gain["mean"] * gain["seats"] / places)
    for t in blocks["twins"].values():  # the halves of a twin make its whole
        sizes = [blocks["H2"]["groups"][h]["trades"] for h in ("first", "second")]
        for code in tool.CODES:
            halves = [t["halves"][code][h] for h in ("first", "second")]
            assert t["each"][code]["mean"] == pytest.approx(
                statistics.fmean(halves, weights=sizes)
            )
    head = {"tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1}}
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert all(name in text for name in tool.NAMES.values()) and text.count("## ") == 6
    tool.write_seats(tmp_path, panel, book, priced, moves)
    with (tmp_path / "seats.csv").open(encoding="utf-8") as handle:
        assert sum(1 for _ in handle) == 1 + 20 * len(book.batches)
    book.symbols = panel.symbols
    json.dumps(tool.inventory(tool.watched(book)), default=str)


# --- what it counts, and what it refuses ---------------------------------------------------------------------


def test_undone_needs_five_sessions_before_the_due_day():
    back = {23: False}.get
    assert tool.undone(lambda j: back(j, True), 20) == "yes"
    assert tool.undone(lambda j: back(j, True), 24) == "no"
    assert tool.undone(lambda j: "halt" if j == 22 else False, 20) == "unknown"
    assert tool.undone(lambda _j: False, 56) == "unknown"
    assert tool.undone(lambda _j: False, 55) == "yes"


def counted(shares, same=True):
    return {
        "definitions": {
            code: {
                "recount": {"same": same},
                "kept": share >= tool.MIN_SHARE,
                "swaps": tool.APPROVED[code],
            }
            for code, share in zip(tool.CODES, shares, strict=True)
        }
    }


def test_too_few_swaps_or_another_recount_stop_the_batch():
    assert tool.stopped_by(counted((0.11, 0.12, 0.2))) == []
    assert "dropped" in tool.stopped_by(counted((0.09, 0.12, 0.2)))[0]
    assert "only" in tool.stopped_by(counted((0.09, 0.09, 0.2)))[0]
    assert len(tool.stopped_by(counted((0.2, 0.2, 0.2), same=False))) == 3


def test_other_swaps_than_the_approved_ones_stop_it():
    found = counted((0.11, 0.12, 0.2))
    found["definitions"]["MARG"]["swaps"] += 1
    assert tool.stopped_by(found) == ["MARG: 3044 swaps, approved for 3043"]


def test_a_nominee_better_only_by_cash_stops_the_batch():
    blocks = {"SUP": {"only_by_cash": True}, "LIQ": {"only_by_cash": False}}
    assert tool.outcome("SUP", blocks) == "only_by_cash"  # LIQ does not step in
    assert tool.outcome("LIQ", blocks) == "nominated"
    assert tool.outcome(None, blocks) == "stopped"


def test_no_option_changes_a_definition():
    options = {a.dest for a in tool._parser()._actions} - {"help"}
    assert options == {"db", "source", "out", "inventory", "freeze", "min_free_gb"}


def test_only_the_published_freeze_of_these_definitions_is_taken(monkeypatch, tmp_path):
    monkeypatch.setattr(tool, "DECISION", "")
    path = tmp_path / "freeze.json"
    assert "not approved" in tool.freeze_problems(path)[0]
    monkeypatch.setattr(tool, "DECISION", fs.DECISION)
    assert tool.freeze_problems(path)  # no file
    topic_index.screen(tmp_path, "freeze", tool.frozen())
    assert tool.freeze_problems(path) == []
    monkeypatch.setattr(tool, "FLOOR", tool.FLOOR + 1)
    assert "not the freeze" in tool.freeze_problems(path)[0]


def test_first_screens_definitions_are_untouched():
    assert fs.definitions_sha256().startswith("bdf92f1b")
