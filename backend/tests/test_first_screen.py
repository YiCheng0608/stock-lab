"""#2004: the first cheap screen (tools/research/first_screen.py)."""

from __future__ import annotations

import sys
from array import array
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import evidence_lib as lib  # noqa: E402
import first_screen as tool  # noqa: E402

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
        for name in ("foreign_buy", "trust_buy", "dealer_buy", "margin_balance")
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
    assert tool.signal("margin_flow_20", item, 29) == 0.0
    assert tool.signal("revenue_yoy", item, 29) == 0.0
    for name in tool.SIGNALS:  # the same functions at the bar itself see it
        assert tool.SIGNALS[name](item, 29) > 0
    assert tool.signal("revenue_yoy", item, 0) is None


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
    year, day = (tool.Scores("E1", kind, 3) for kind in ("year", "day"))
    next_day, next_year = DAY + timedelta(days=1), date(2017, 1, 3)
    first = year.on(DAY)(7)
    assert year.on(next_day)(7) == first != year.on(next_year)(7)
    first = day.on(DAY)(7)
    assert day.on(next_day)(7) != first
    assert tool.Scores("E1", "year", 3).on(DAY)(7) == tool.Scores("E1", "year", 3).on(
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


def test_without_the_approval_only_the_inventory_runs(tmp_path, capsys):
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
