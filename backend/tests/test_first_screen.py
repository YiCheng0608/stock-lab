"""#2004: the first cheap screen (tools/research/first_screen.py)."""

from __future__ import annotations

import hashlib
import random
import sqlite3
import statistics
import sys
from array import array
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import evidence_lib as lib  # noqa: E402
import first_screen as tool  # noqa: E402
import portfolio_research as pr  # noqa: E402

DEFINITIONS_SHA256 = "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166"

DAY = date(2016, 3, 1)
H2 = list(range(1, 26))  # ranks 1 to 25
X4 = [101, 1, 102, 2, 103, *range(104, 119)]  # 20 names, H2's 1 and 2 in it
F2 = [201, 101, 202, 3, 203, *range(204, 219)]  # X4's first and H2's third in it
LISTS = {"H2": H2, "X4": X4, "F2": F2}
TIE = {n: f"{n:03d}" for n in H2}


# --- the seats ----------------------------------------------------------------------


def test_three_lists_take_turns_and_a_taken_name_moves_the_list_on():
    made = tool.rotate(LISTS, 0)
    # by hand: H2 1, X4 101, F2 201; H2 2, X4 102 (1 is taken), F2 202 (101 is)
    assert made.names[:6] == (1, 101, 201, 2, 102, 202)
    assert made.source[102] == ("X4", 3) and made.source[202] == ("F2", 3)
    # H2 3, X4 103 (2 is taken), F2 203 (3 is taken)
    assert made.names[6:9] == (3, 103, 203)
    assert made.jumps == {"H2": 0, "X4": 2, "F2": 2}
    assert len(made.names) == len(set(made.names)) == 20
    assert Counter(key for key, _ in made.source.values()) == {
        "H2": 7,
        "X4": 7,
        "F2": 6,
    }


def test_the_list_that_starts_moves_on_by_one_a_day():
    assert [tool.rotate(LISTS, turn).names[0] for turn in range(4)] == [1, 101, 201, 1]


def test_the_tail_control_takes_ranks_11_to_20_only():
    made = tool.rotate(LISTS, 0, tool.TAIL_FROM)
    assert made.names[:3] == (11, X4[10], F2[10])
    assert {rank for _, rank in made.source.values()} <= set(range(11, 21))
    assert len(made.names) == 20


def test_a_list_missing_that_day_is_passed_over():
    made = tool.rotate({"H2": H2, "X4": [], "F2": F2}, 1)
    assert Counter(key for key, _ in made.source.values()) == {"H2": 10, "F2": 10}


# --- the exclusions --------------------------------------------------------------------


def test_the_worst_five_leave_and_the_next_ranks_come_in():
    values = {n: float(n) for n in H2[:20]}
    low = tool.exclude(H2, values, -1, TIE)
    assert low.out == (1, 2, 3, 4, 5) and low.into == (21, 22, 23, 24, 25)
    high = tool.exclude(H2, values, +1, TIE)
    assert high.out == (16, 17, 18, 19, 20) and len(high.names) == 20
    assert high.source[21] == ("H2", 21)


def test_a_missing_value_never_excludes():
    values = dict.fromkeys(H2[:20]) | {7: 1.0, 9: 2.0}
    made = tool.exclude(H2, values, -1, TIE)
    assert made.out == (7, 9) and made.into == (21, 22)


def series(months):
    """Bars on 30 days; ``months``: (announced, month, revenue, a year before)."""

    item = lib.Series(1)
    for n in range(30):
        day = DAY + timedelta(days=n)
        item.position[day] = n
        item.dates.append(day)
        item.volume.append(1000.0)
        item.close.append(10.0)
    item.revenues = months
    item.chips = {
        name: array("d", [0.0] * 29 + [5000.0])
        for name in ("foreign_buy", "trust_buy", "dealer_buy")
    }
    return item


def test_a_signal_reads_nothing_of_the_signal_date():
    """The last bar's flows and balances, and a revenue announced that day, are
    there but not seen; a day later they would be."""

    last = DAY + timedelta(days=29)
    item = series(
        [
            (DAY, date(2016, 2, 1), 100.0, 100.0),
            (last, date(2016, 3, 1), 300.0, 100.0),
        ]
    )
    assert tool.signal("institutional_flow_20", item, 29) == 0.0
    assert tool.signal("revenue_yoy", item, 29) == 0.0
    for name in tool.SIGNALS:  # the same functions at the bar itself see it
        assert tool.SIGNALS[name](item, 29) > 0
    assert tool.signal("revenue_yoy", item, 0) is None


def test_price_to_book_is_the_bar_before_the_signal_date(monkeypatch, tmp_path):
    """Whatever the signal date's own row says, or without one, the same five
    leave; the row of each name's bar before it decides.  Name 3 did not trade
    the session before, so its bar is one earlier."""

    sessions = [DAY + timedelta(days=n) for n in range(31)]
    today, before, earlier = sessions[29], sessions[28], sessions[27]
    items = {n: series([]) for n in H2}
    halted = items[3] = lib.Series(3)
    for at, day in enumerate(d for d in sessions[:30] if d != before):
        halted.position[day] = at
        halted.dates.append(day)
        halted.volume.append(1000.0)
        halted.close.append(10.0)
    halted.revenues = []
    halted.chips = {k: array("d", [0.0] * 29) for k in items[1].chips}
    panel = SimpleNamespace(
        sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in H2}, series=items
    )
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel))
    rows = [(n, {"high_gap_240": 0.0}) for n in H2]
    stored = {"H2": {today: H2[:20]}, "X4": {today: X4}, "F2": {today: F2}}
    monkeypatch.setattr(tool, "stored_lists", lambda *_args: stored)
    monkeypatch.setattr(tool, "window", lambda _sessions: (29, 29))
    monkeypatch.setattr(tool.er, "start_index", lambda *_args: 0)
    monkeypatch.setattr(tool.er, "_rank", lambda *_args: (rows, None))
    monkeypatch.setattr(tool.lib, "universe", lambda *_args: [])

    def made(name, todays, top):
        """PB's list; ``top``: the names dearest at the bar before."""

        db = tmp_path / f"{name}.sqlite"
        with sqlite3.connect(db) as con:
            con.execute(
                "create table valuation_daily (instrument_id, data_as_of, "
                f"trading_date, {tool.r23.PB_COLUMN}, source)"
            )
            known = {n: 9.0 if n in top else 1.0 for n in H2}
            # the session before, name 3 has a row but no bar: not its bar's
            old = [(n, before, v if n != 3 else 50.0) for n, v in known.items()]
            old.append((3, earlier, known[3]))
            new = [(n, today, v) for n, v in todays.items()]
            con.executemany(
                "insert into valuation_daily values (?, ?, ?, ?, ?)",
                [
                    (n, str(day), str(day), v, tool.r23.PB_SOURCES["TWSE"])
                    for n, day, v in old + new
                ],
            )
        con.close()
        (one,) = tool.build_days(ctx, db, tmp_path)
        assert one.signals["pb"] == {n: known[n] for n in H2[:20]}
        return one.made["PB"]

    top = [6, 7, 8, 9, 10]
    left = made("none", {}, top)
    assert left == made("cheap", {n: 0.5 if n in top else 99.0 for n in H2}, top)
    assert left == made("dear", {n: 99.0 for n in H2[10:20]}, top)
    assert left != made("other", {}, [11, 12, 13, 14, 15])  # the bar before decides


# --- the random twins --------------------------------------------------------------------


@pytest.mark.parametrize("kind", tool.KINDS)
@pytest.mark.parametrize("code", tool.CODES)
def test_a_twin_swaps_as_many_names_from_the_same_sources(code, kind):
    if code in tool.SEATS:
        made = tool.rotate(LISTS, 1, tool.SEATS[code])
    else:
        made = tool.exclude(H2, {n: float(n) for n in H2[:17]}, 1, TIE)
    one = tool.Day(0, DAY, LISTS, [], made={code: made})
    seen = set()
    for seed in range(50):
        gone, into = tool.draw(code, one, tool.Scores(code, kind, seed))
        seen.add(tuple(gone))
        assert (
            len(gone) == len(set(gone)) == len(made.out) == len(set(into)) == len(into)
        )
        assert set(gone) <= set(H2[:20]) and not set(into) & set(H2[:20])
        if code in tool.EXCLUSIONS:
            assert tuple(into) == made.into
        else:
            wanted = Counter(made.source[n][0] for n in made.into)
            assert sum(n in X4 for n in into[: wanted["X4"]]) == wanted["X4"]
            assert sum(n in F2 for n in into[wanted["X4"] :]) == wanted["F2"]
    assert len(seen) > 10


def test_a_yearly_score_stays_and_a_daily_one_does_not():
    year, day = (tool.Scores("REV", kind, 3) for kind in ("year", "day"))
    next_day, next_year = DAY + timedelta(days=1), date(2017, 1, 3)
    first = year.on(DAY)(7)
    assert year.on(next_day)(7) == first != year.on(next_year)(7)
    first = day.on(DAY)(7)
    assert day.on(next_day)(7) != first
    assert tool.Scores("REV", "year", 3).on(DAY)(7) == tool.Scores("REV", "year", 3).on(
        DAY
    )(7)


def test_how_long_a_name_stays_out():
    # 1 is out three dates, 2 one and then one again: 5 name-dates in 3 runs
    assert tool.stays([[1, 2], [1], [1, 2]]) == pytest.approx(5 / 3)


# --- the window ----------------------------------------------------------------------------


def test_the_last_signal_dates_sixty_sessions_end_in_the_segment():
    sessions = [
        d
        for n in range(2500)
        if (d := date(2014, 7, 1) + timedelta(days=n)).weekday() < 5
    ]
    first, last = tool.window(sessions)
    assert sessions[first] == date(2014, 8, 14)
    buy = last + 1
    assert sessions[buy + tool.HOLD - 1] <= tool.LAST < sessions[buy + tool.HOLD]


def test_no_option_changes_a_definition():
    options = {a.dest for a in tool._parser()._actions} - {"help"}
    assert options == {"db", "source", "out", "inventory", "min_free_gb"}


def test_without_the_approval_only_the_inventory_runs(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(tool, "DECISION", "")
    assert (
        tool.main(
            [
                "--db",
                str(tmp_path / "x.db"),
                "--source",
                ".",
                "--out",
                str(tmp_path / "o"),
            ]
        )
        == 2
    )
    assert "not approved" in capsys.readouterr().out


# --- a trade, against the engine ----------------------------------------------------------


def market(seed, names, sessions):
    """Random prices with suspensions, missing bars and locked limits."""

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
                locked_up=0.05 < kind < 0.12,
                locked_down=0.12 < kind < 0.25,
            )
    for s in range(70, sessions):
        quotes[names[0], s] = None  # its bars end: bought, never sold
    return lambda name, s: quotes[name, s]


def test_a_trade_is_what_the_engine_makes_of_it():
    names, last = list(range(1, 21)), 139
    quote = market(5, names, last + 1)
    picks = {s: names for s in range(1, 81)}
    run = pr.with_cash(pr.simulate(picks, quote, 1, last, tool.HOLD, 20), quote, last)
    bought = {(p.bought, p.instrument_id): pr.paid_return(p) for p in run.positions}
    overdue = 0
    for s in picks:
        for name in names:
            net = tool.net_of(quote, name, s, last)
            assert (net is not None) == ((s, name) in bought)
            if net is None:
                continue
            assert net.overdue == (bought[s, name] is None)
            overdue += net.overdue
            if not net.overdue:
                assert net.value == pytest.approx(bought[s, name], abs=1e-12)
    assert overdue and len(bought) > 500


def test_an_overdue_trade_is_worth_its_last_close_less_the_costs():
    bar = pr.Quote(10.0, 12.0, True)
    net = tool.net_of(lambda _n, s: bar if s < 30 else None, 1, 0, 80)
    assert net.overdue
    wanted = 12 * (1 - pr.SLIPPAGE) * (1 - pr.FEE - pr.TAX)
    wanted /= 10 * (1 + pr.SLIPPAGE) * (1 + pr.FEE)
    assert net.value == pytest.approx(wanted - 1)
    with pytest.raises(tool.ScreenError):  # the window must leave it room
        tool.net_of(lambda _n, s: bar, 1, 30, 80)


# --- the numbers -----------------------------------------------------------------------------


def test_the_mean_is_over_trades_and_the_daily_series_has_the_same_mean():
    mine = [[0.1, None], [0.2, 0.3], [None, None]]
    assert tool.pooled(mine) == pytest.approx(0.2)
    assert statistics.fmean(tool.centred(mine)) == pytest.approx(0.2)
    found = tool.gap(mine * 100, [[0.0, 0.1]] * 300)
    assert found["mean"] == pytest.approx(0.15)
    assert found["interval"]["main"]["mean"] == pytest.approx(0.15)
    assert [found["interval"][k]["block"] for k in ("main", "wide")] == [120, 60]


def test_the_best_of_the_batch_by_hand():
    batch = {"SEAT": [0.1, 0.0, -0.3], "REV": [0.0, 0.2, -0.1]}
    assert tool.best_of(batch) == [0.1, 0.2, -0.1]
    assert tool.percentile_95(list(range(1, 101))) == 95
    assert tool.percentile_95([3, 1, 2]) == 3


def test_the_bar_is_in_each_definitions_own_noise():
    """By hand: SEAT swaps more and its twins spread ten times as wide, yet both
    have the same scores, -1, 0 and 1, and the same chance to pass."""

    batch = {"SEAT": [0.0, 0.1, 0.2], "PB": [0.02, 0.0, 0.01]}
    found = tool.standardised(batch, {"SEAT": 0.15, "PB": 0.03})
    assert found["each"]["SEAT"]["stdev"] == pytest.approx(0.1)
    assert found["each"]["PB"]["stdev"] == pytest.approx(0.01)
    # best a seed: max(-1, 1), max(0, -1), max(1, 0) = 1, 0, 1
    assert found["threshold"] == pytest.approx(1.0)
    assert found["each"]["SEAT"]["score"] == pytest.approx(0.5)
    assert found["each"]["PB"]["score"] == pytest.approx(2.0)
    assert found["best_points_p95"] == pytest.approx(0.2)  # SEAT's alone: listed
    with pytest.raises(tool.ScreenError):
        tool.standardised({"PB": [0.1, 0.1]}, {"PB": 0.2})


def screen_days(count, signal_out=None):
    """Signal dates with fixed lists; REV swaps H2's ``signal_out``."""

    days = []
    for n in range(count):
        made = {code: tool.rotate(LISTS, n, rank) for code, rank in tool.SEATS.items()}
        for code in tool.EXCLUSIONS:
            values = {m: float(m in (signal_out or H2[15:20])) for m in H2[:20]}
            made[code] = tool.exclude(H2, values, 1, TIE)
        days.append(tool.Day(n, DAY + timedelta(days=n), LISTS, [], made=made))
    return days


def test_a_twins_mean_is_the_list_it_drew(monkeypatch):
    monkeypatch.setattr(tool, "SEEDS", 5)
    days = screen_days(12)
    rng = random.Random(1)
    names = {*H2, *X4, *F2}
    nets = [
        {n: None if rng.random() < 0.1 else tool.Net(rng.gauss(0, 0.2)) for n in names}
        for _ in days
    ]
    for code in tool.CODES:
        for kind in tool.KINDS:
            found = tool.twin_deltas(code, kind, days, nets, 0.01)
            for seed in range(5):
                scores = tool.Scores(code, kind, seed)
                held = []
                for d, known in zip(days, nets):
                    gone, into = tool.draw(code, d, scores)
                    held += [known[n] for n in [*(set(H2[:20]) - set(gone)), *into]]
                wanted = statistics.fmean(n.value for n in held if n is not None)
                assert found[seed] == pytest.approx(wanted - 0.01)


def result(first, second, mean, score):
    return {
        "first_delta": first,
        "second_delta": second,
        "mean_delta": mean,
        "score": score,
    }


def test_at_most_one_is_nominated_and_never_the_control():
    good, better = result(0.01, 0.01, 0.01, 4.0), result(0.02, 0.02, 0.02, 3.0)
    # both pass: the larger difference, not the larger score
    assert (
        tool.nominate({"SEAT": good, "REV": better, "TAIL": result(1, 1, 1, 9)}, 2.3)
        == "REV"
    )
    assert tool.nominate({"TAIL": better}, 2.3) is None
    assert tool.nominate({"REV": better}, 3.0) is None  # as good as luck: not better
    assert tool.nominate({"REV": result(-0.001, 0.05, 0.02, 5.0)}, 2.3) is None


def test_who_leaves_and_who_comes_in():
    days = screen_days(300)
    nets = [
        {n: tool.Net(-0.1 if n in H2[15:20] else 0.05) for n in {*H2, *X4, *F2}}
        for _ in days
    ]
    found = tool.swapped_block("REV", days, nets)["all"]
    assert found["out"]["net"] == pytest.approx(-0.1) and found["out"]["win_rate"] == 0
    assert found["in"]["net"] == pytest.approx(0.05) and found["in"]["trades"] == 1500
    assert found["in_less_out"]["mean"] == pytest.approx(0.15)
    seats = tool.swapped_block("SEAT", days, nets)["all"]["sources"]
    assert sum(one["places"] for one in seats.values()) == 6000
    ranks = tool.rank_block(days, nets)
    assert ranks["all"]["same_rank"]["X4-H2 8-20"]["gap"]["mean"] > 0
    # 150 dates in a half are too few: no number, not another way to compare
    assert ranks["first"]["same_rank"]["X4-H2 8-20"] == {"dates": 150, "gap": None}


def test_sources_that_lose_on_the_same_dates_and_ones_that_do_not(monkeypatch):
    monkeypatch.setattr(tool, "SHIFTS", 400)
    rng = random.Random(3)
    one = [float(rng.random() < 0.2) for _ in range(600)]
    same = tool.together({"H2": one, "X4": one, "F2": one})
    assert same["joint_high_loss"]["actual"] == pytest.approx(sum(one) / 600)
    assert (
        same["joint_high_loss"]["reads"] == same["mean_correlation"]["reads"] == "more"
    )
    assert same["correlations"]["H2-X4"] == pytest.approx(1.0)
    apart = {
        key: [float(n % 3 == at and rng.random() < 0.8) for n in range(600)]
        for at, key in enumerate(tool.LISTS)
    }
    assert tool.together(apart)["mean_correlation"]["actual"] < 0
    assert tool.together({key: one[:300] for key in tool.LISTS}) is None


def test_the_turn_used_for_the_flags_is_the_one_used_for_the_correlation():
    a, b = [1.0, 0.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0, 0.0]
    assert tool.lagged(a, b)[2] == pytest.approx(1.0)  # date 0 meets date 0 + 2
    assert tool.far(120, 600) and tool.far(480, 600)
    assert not tool.far(119, 600) and not tool.far(-119, 600)


# --- what is frozen ------------------------------------------------------------------------------


def test_the_frozen_file_has_2003s_fields():
    found = tool.frozen()
    assert set(found) == {
        "batch", "decision", "base", "size", "days", "seed", "control",
        "validation_seen", "definitions",
    }  # fmt: skip
    assert found["validation_seen"] is True and 1 <= len(found["definitions"]) <= 8
    for one in found["definitions"]:
        assert set(one) == {"id", "role", "signal", "direction"}
        assert one["role"] in ("補席", "排除")


def test_the_definitions_are_the_approved_ones():
    """Any change of a rule, a number or a seed is another batch."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256


def test_the_whole_report_from_lists_and_prices(monkeypatch, tmp_path):
    """Every table is written, and a source no list names is never asked for."""

    monkeypatch.setattr(tool, "SEEDS", 3)
    monkeypatch.setattr(tool, "SHIFTS", 50)
    monkeypatch.setattr(tool, "MIN_SHIFT", 30)
    monkeypatch.setattr(tool, "MIN_PAIRS", 80)
    count = 200
    sessions = []
    day = tool.LAST
    while len(sessions) < count + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    names = sorted({*H2, *X4, *F2})
    quote = market(9, names[::-1], len(sessions))
    panel = SimpleNamespace(
        sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in names}
    )
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    days = screen_days(count)
    for d in days:
        d.day, d.buy = sessions[d.at], sessions[d.at + 1]
        d.gaps = [0.0] * 7 + [-0.01 * n for n in range(18)]
        d.signals = {
            name: dict.fromkeys(H2[:20], 1.0) for name, _ in tool.EXCLUSIONS.values()
        }
    fields, blocks, nets = tool.measured(ctx, days, lambda _text: None)
    assert set(fields["results"]) == set(tool.CODES)
    for one in fields["results"].values():
        assert set(one) == {
            "first_delta", "second_delta", "mean_delta", "win_rate", "drawdown",
            "turnover", "coverage", "beat_20d", "score",
        }  # fmt: skip
    assert fields["best_random_p95"] == max(
        t["threshold"] for t in blocks["twins"].values()
    )
    for code, one in fields["results"].items():  # the lower of the two, by kind
        by_kind = [t["each"][code]["score"] for t in blocks["twins"].values()]
        assert len(by_kind) == 2 and one["score"] == min(by_kind) < max(by_kind)
    head = {"tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1}}
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert all(tool.NAMES[code] in text for code in tool.CODES)
    assert text.count("## ") == 6
    tool.write_trades(tmp_path, panel, days, nets)
    with (tmp_path / "trades.csv").open(encoding="utf-8") as handle:
        assert sum(1 for _ in handle) == 1 + 20 * count * (1 + len(tool.CODES))
    counted = tool.inventory(days)
    assert counted["signal_dates"] == count
    assert counted["h2_tied"]["dates_all_20_at_high"] == 0
    assert counted["definitions"]["REV"]["swapped_mean"] == 5


# --- the reconciliation's price limit ---------------------------------------------------------------


@pytest.mark.parametrize("fails", [False, True])
def test_only_the_reconciliation_goes_by_ten_percent(monkeypatch, tmp_path, fails):
    """#864 ran before #922.  Inside, 2015-05-29 is ±10% and no old quote is
    left; after it, an error included, ±7% and an empty cache."""

    rules = lib._load("exit_research")
    old, new = date(2015, 5, 29), date(2015, 6, 1)
    by_date = rules.daily_limit
    ctx = SimpleNamespace(
        quotes={1: "before"}, quotes_session=7, market=SimpleNamespace(panel=None)
    )
    seen = []

    def run_one(given, _db, name, segment):
        seen.append((name, segment, dict(given.quotes), given.quotes_session))
        seen.append((rules.daily_limit(old), rules.daily_limit(new)))
        given.quotes[1], given.quotes_session = "inside", 9
        if fails:
            raise RuntimeError("stopped")
        return {"window": {"days": 2}, "excess": {"population": {"t": 1.0}}}

    for name in ("equity", "picks", "trades"):
        path = tmp_path / f"864/exploration/X2/{name}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        digest = hashlib.sha256(b"x").hexdigest()
        monkeypatch.setitem(tool.ss.FILES, f"864/exploration/X2/{name}.csv", digest)
    monkeypatch.setattr(tool.er, "run_one", run_one)
    monkeypatch.setattr(tool.ss, "write_run", lambda *_args: None)
    monkeypatch.setattr(tool.ss, "same_h2", lambda *_args: [])
    if fails:
        with pytest.raises(RuntimeError):
            tool.same_as_864(ctx, None, tmp_path, tmp_path)
    else:
        assert tool.same_as_864(ctx, None, tmp_path, tmp_path) == {"days": 2, "t": 1.0}
    assert seen == [
        ("X2", "exploration", {}, -1),
        (Fraction(1, 10), Fraction(1, 10)),
    ]
    assert rules.daily_limit is by_date
    assert rules.daily_limit(old) == Fraction(7, 100)
    assert rules.daily_limit(new) == Fraction(1, 10)
    assert ctx.quotes == {} and ctx.quotes_session == -1


def test_one_differing_cell_still_stops(monkeypatch, tmp_path):
    monkeypatch.setattr(tool.ss, "FILES", dict.fromkeys(tool.ss.FILES, "another"))
    (tmp_path / "864/exploration/X2").mkdir(parents=True)
    (tmp_path / "864/exploration/X2/equity.csv").write_text("x", encoding="utf-8")
    with pytest.raises(tool.ScreenError, match="not the stored file"):
        tool.same_as_864(None, None, tmp_path, tmp_path)
    digest = hashlib.sha256(b"x").hexdigest()
    monkeypatch.setattr(tool.ss, "FILES", dict.fromkeys(tool.ss.FILES, digest))
    for name in ("picks", "trades"):
        (tmp_path / f"864/exploration/X2/{name}.csv").write_text("x", encoding="utf-8")
    result = {"window": {"days": 2}, "excess": {"population": {"t": 1.0}}}
    monkeypatch.setattr(tool.er, "run_one", lambda *_args: result)
    monkeypatch.setattr(tool.ss, "write_run", lambda *_args: None)
    monkeypatch.setattr(
        tool.ss, "same_h2", lambda *_args: ["equity.csv: 1 rows differ"]
    )
    ctx = SimpleNamespace(
        quotes={}, quotes_session=-1, market=SimpleNamespace(panel=None)
    )
    with pytest.raises(tool.ScreenError, match="1 rows differ"):
        tool.same_as_864(ctx, None, tmp_path, tmp_path)
