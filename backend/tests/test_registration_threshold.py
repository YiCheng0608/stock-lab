"""tools/research/registration_threshold.py: cost, samples and the IR for 20% (#1916)."""

from __future__ import annotations

import math

import pytest
from test_trade_research import _tool

rt = _tool("registration_threshold")
ex = rt.ex
PHI = 0.009


def test_the_cost_is_the_round_trip_spread_over_the_holding():
    assert rt.cost(5) == pytest.approx(0.137)
    assert rt.cost(5, 21) == pytest.approx(2.877)
    assert rt.cost(20, 252) == pytest.approx(8.631)
    assert rt.gross_needed(0.0, 5, 21) == pytest.approx(2.877)
    assert rt.gross_needed(1.0, 5, 21) == pytest.approx(3.877)


def test_the_independent_samples_drop_the_unfinished_one():
    assert [rt.independent(1227, k) for k in (5, 10, 20)] == [245, 122, 61]


def test_each_holding_uses_its_version_of_the_judgement():
    assert [rt.version(k) for k in (5, 10, 20)] == [1, 2, 2]


def test_the_chance_is_the_published_formula():
    # evidence/1827 out/cal_sim.json A1227, 116 registered; its phi widens t a little
    sd = math.sqrt((1 + PHI) / (1 - PHI))
    for ir, judge, stored in ((1.0, 1, 0.04969), (1.5, 1, 0.3419), (1.0, 2, 0.2954)):
        got = rt.both_pass(ir, 1227, 1153, 116, judge, sd)
        assert got == pytest.approx(stored, abs=1e-4)


def test_the_stored_cells_are_compared_with_and_without_that_width():
    row = {"ir": 1.0, "now": {"both": {"formula": 0.04969, "p": 0.04935}}}
    sim = {"daily": {"A1227": {"process": {"phi": PHI}, "rows": [row]}}}
    cells = rt.compare(sim, {"rows": [{"ir": 1.0, "p": 0.2974}]})
    assert [c["stored"] for c in cells] == [0.04969, 0.04935, 0.2974]
    assert cells[0]["here"] == pytest.approx(0.04864, abs=1e-5)
    assert cells[0]["same"] == pytest.approx(0.04969, abs=1e-4)
    assert cells[2]["here"] == pytest.approx(0.29441, abs=1e-5)
    assert rt.compare(None, None) == []


@pytest.mark.parametrize("judge", [1, 2])
@pytest.mark.parametrize("n1", [735, 1227])
def test_the_needed_ir_is_where_the_chance_crosses_20_percent(judge, n1):
    ir = rt.needed_ir(n1, 1153, 117, judge)
    assert rt.both_pass(ir, n1, 1153, 117, judge) == pytest.approx(0.20, abs=1e-9)
    assert rt.both_pass(ir - 1e-6, n1, 1153, 117, judge) < 0.20
    assert rt.both_pass(ir + 1e-6, n1, 1153, 117, judge) > 0.20


def test_exactly_20_percent_goes_to_the_coordinator_and_just_below_stops():
    assert rt.decide(0.20) == rt.ASK
    assert rt.decide(0.20 + 1e-12) == rt.ASK
    assert rt.decide(0.20 - 1e-12) == rt.STOP
    with pytest.raises(ValueError):
        rt.decide(float("nan"))


def test_the_two_sides_of_the_needed_ir_are_judged_differently():
    ir = rt.needed_ir(1227, 1153, 117, 1)
    assert rt.assess(ir - 1e-6, 5, 1227, 1153)["verdict"] == rt.STOP
    assert rt.assess(ir + 1e-6, 5, 1227, 1153)["verdict"] == rt.ASK


def test_no_effect_size_stops_without_a_number():
    got = rt.assess(None, 5, 1227, 1153)
    assert got == {"version": 1, "chance": None, "verdict": rt.UNKNOWN}


@pytest.mark.parametrize("days", [(None, 1153), (1227, None), (499, 1153), (1227, 249)])
def test_missing_or_short_segments_are_undecided_whatever_the_effect(days):
    for ir in (None, 5.0):
        got = rt.assess(ir, 5, *days)
        assert (got["chance"], got["verdict"]) == (None, ex.UNDECIDED)


def test_the_shortest_allowed_segments_are_judged():
    assert rt.assess(5.0, 5, 500, 250)["verdict"] == rt.ASK


def test_the_table_says_what_was_not_computed(capsys):
    assert rt.main([]) == 0
    lines = [x for x in capsys.readouterr().out.splitlines() if "第 " in x]
    assert len(lines) == 6
    assert all("沒有算" in x and rt.UNKNOWN in x for x in lines)
    assert [("第 1 版" in x) for x in lines] == [True, True] + [False] * 4
