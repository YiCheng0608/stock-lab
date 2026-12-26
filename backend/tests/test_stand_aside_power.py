"""tools/research/stand_aside_power.py: states, exposure and the 20% rule (#1921)."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import pytest
from test_trade_research import _tool

sa = _tool("stand_aside_power")
rt = sa.rt


def _days(n: int, start: str = "2014-01-01") -> list[str]:
    first = date.fromisoformat(start)
    return [str(first + timedelta(i)) for i in range(n)]


def _blocks(n: int, on: int, off: int) -> list[bool]:
    return [i % (on + off) < on for i in range(n)]


SEGMENTS = [_blocks(1242, 13, 7), _blocks(1153, 13, 7)]


def test_the_state_uses_the_close_of_the_day_and_a_tie_is_not_above():
    days = _days(60)
    closes = {"TAIEX": dict.fromkeys(days, 100.0)}
    assert sa.condition(closes, days, "TAIEX", days[-1]) is False
    closes["TAIEX"][days[-1]] = 101.0
    assert sa.condition(closes, days, "TAIEX", days[-1]) is True


def test_sox_uses_only_the_us_session_before_the_day():
    days = _days(62)
    closes = {"SOX": dict.fromkeys(days, 100.0)}
    closes["SOX"][days[60]] = 1.0  # the same date closes after Taipei's evening
    closes["SOX"][days[59]] = 101.0
    assert sa.condition(closes, days, "SOX", days[60]) is True
    assert sa.condition(closes, days, "SOX", days[61]) is False


def test_a_missing_close_is_missing_not_filled():
    days = _days(60)
    full = dict.fromkeys(days, 100.0)
    for broken in ({days[30]: None}, {days[30]: 0.0}):
        assert sa.condition({"TX": full}, days, "TX", days[45]) is False
        assert sa.condition({"TX": full | broken}, days, "TX", days[45]) is None
    gone = {d: c for d, c in full.items() if d != days[30]}
    assert sa.condition({"TX": gone}, days, "TX", days[45]) is None
    assert sa.condition({"TAIEX": full}, days, "TAIEX", days[58]) is None  # 59 closes
    assert sa.condition({"TAIEX": full}, days, "TAIEX", "2015-01-01") is None
    old = {"SOX": dict.fromkeys(_days(60, "2013-10-20"), 100.0)}
    assert sa.condition(old, days, "SOX", "2014-01-30") is None  # stale


def test_the_description_counts_runs_and_years():
    days = _days(6, "2014-12-29")  # 3 days of 2014, 3 of 2015
    got = sa.describe(days, [False, False, True, False, True, None])
    assert (got["on"], got["missing"], got["coverage"]) == (2, 1, 0.4)
    assert (got["out_runs"], got["longest_out"]) == (2, 2)
    assert got["top_years"] == ["2014", "2015"]
    assert got["top_years_share"] == 1.0


def test_lists_bought_before_standing_aside_are_still_held():
    got = sa.book([True] * 5 + [False] * 5, 5)
    assert got["full"] == pytest.approx([0.2, 0.4, 0.6, 0.8] + [1.0] * 6)
    assert got["held"] == pytest.approx([0.2, 0.4, 0.6, 0.8, 1, 0.8, 0.6, 0.4, 0.2, 0])


def test_random_standing_aside_is_the_average_of_every_shift():
    states = _blocks(40, 13, 7)
    shifts = [sa.book(states[i:] + states[:i], 5)["held"] for i in range(40)]
    full = sa.book(states, 5)["full"]
    for t in range(40):
        average = sum(s[t] for s in shifts) / 40
        assert average == pytest.approx(0.65 * full[t])


@pytest.mark.parametrize("rho", [0.0, 0.5, 1.0])
def test_the_noise_is_the_sum_over_the_lists_held(rho):
    states, hold = _blocks(30, 4, 3), 5
    got = sa.daily(states, hold, rho, True)
    c = got["coverage"]
    for t in range(30):
        a = [(s - c) / hold for s in states[max(0, t - hold + 1) : t + 1]]
        var = sum(
            x * y * (1 if i == j else rho)
            for i, x in enumerate(a)
            for j, y in enumerate(a)
        ) / (rho + (1 - rho) / hold)
        assert got["s"][t] == pytest.approx(math.sqrt(var), abs=1e-12)


def test_costs_and_a_constant_return_cancel_against_random_standing_aside():
    b = sa.book(SEGMENTS[0], 5)
    c = b["coverage"]
    left = math.fsum(w - c * f for w, f in zip(b["held"], b["full"], strict=True))
    assert left == pytest.approx(0, abs=1e-9)


def test_the_mean_and_ir_of_the_difference_follow_the_coverage():
    got = sa.daily(SEGMENTS[0], 5, 0.0, True)
    c, n = got["coverage"], len(SEGMENTS[0])
    assert math.fsum(got["m"]) / n == pytest.approx(c * (1 - c), rel=0.01)
    ir = sa.drift(got["m"], got["s"]) * math.sqrt(252 / n)
    assert ir == pytest.approx(math.sqrt(c * (1 - c)), rel=0.01)


@pytest.mark.parametrize("judge", [1, 2])
def test_always_invested_is_the_formula_of_the_registration_threshold(judge):
    d = [sa.drift([1.0] * n, [1.0] * n) for n in (1227, 1153)]
    got = sa.both_pass(*d, 1227, 1153, 117, judge)
    assert got == pytest.approx(rt.both_pass(1.0, 1227, 1153, 117, judge))


def test_the_threshold_counts_the_three_conditions():
    assert sa.CUMULATIVE == 119
    assert sa.ex.validation_min_t(119) == pytest.approx(3.527, abs=5e-4)


def test_the_needed_gap_and_length_are_where_the_chance_is_20_percent():
    row = sa.assess(SEGMENTS, 5)["cells"][0]
    d = [x * math.sqrt(n / 252) for x, n in zip(row["series_ir"], (1242, 1153))]
    for k in (row["needed_gap"], math.sqrt(row["needed_length"])):
        got = sa.both_pass(k * d[0], k * d[1], 1242, 1153, 119, 1)
        assert got == pytest.approx(0.20, abs=1e-9)


def _fixed(low: float, high: float):
    """The lowest cell gets ``low``; the population, which must not decide, 0."""

    def chances(found, judge):
        p = [0.0 if c["kind"] == sa.POPULATION else high for c in found]
        p[0] = low
        return [{str(ir): {"p": x, "se": 0.0} for ir in sa.IRS} for x in p]

    return chances


def test_the_lowest_cell_decides_on_both_sides_of_20_percent():
    assert sa.assess(SEGMENTS, 5, _fixed(0.20, 0.9))["verdict"] == rt.ASK
    below = sa.assess(SEGMENTS, 5, _fixed(0.1999, 0.9))
    assert (below["lowest"], below["verdict"]) == (0.1999, rt.STOP)


@pytest.mark.parametrize("state", [True, False])
def test_always_in_or_always_out_has_nothing_to_compare(state):
    got = sa.assess([[state] * 1242, SEGMENTS[1]], 5)
    assert (got["cells"], got["verdict"]) == ([], sa.ex.UNDECIDED)


def test_a_missing_state_or_a_short_segment_is_undecided():
    missing = [None, *SEGMENTS[0][1:]]
    assert sa.assess([missing, SEGMENTS[1]], 5)["verdict"] == sa.ex.UNDECIDED
    assert sa.assess([SEGMENTS[0][:499], SEGMENTS[1]], 5)["verdict"] == sa.ex.UNDECIDED
    assert sa.assess([SEGMENTS[0], SEGMENTS[1][:249]], 5)["verdict"] == sa.ex.UNDECIDED


def test_a_published_value_must_be_within_three_standard_errors():
    stored = {"p": 0.05, "se": 0.0003}
    assert sa.matches(stored, {"p": 0.0514, "se": 0.0004})
    assert not sa.matches(stored, {"p": 0.0516, "se": 0.0004})


def test_the_report_classifies_only_five_sessions():
    rng = random.Random(1)
    days = _days(4000, "2013-12-01")
    walk, closes = 100.0, {}
    for d in days:
        walk *= 1 + rng.gauss(0, 0.01)
        closes[d] = walk
    data = {"TAIEX": closes, "TX": closes, "SOX": closes}
    result = {"published": [], "conditions": sa.run(data, None, 0)}
    text = sa.markdown(result)
    assert text.count("只當對照，不分類") == 6
