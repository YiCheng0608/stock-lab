"""tools/research/registration_threshold.py: cost, samples and the IR for 20% (#1916)."""

from __future__ import annotations

import json
import math
import re

import pytest
from test_trade_research import ROOT, _tool

rt = _tool("registration_threshold")
ex = rt.ex
PHI = 0.009
EVIDENCE = ROOT / "docs" / "spec" / "evidence.md"


def _last_registered(text: str) -> tuple[int, str]:
    """The last count of evidence.md 多重比較 and the threshold written after it."""

    section = re.search(r"^### 多重比較\n(.*?)(?=^#{1,6} |\Z)", text, re.M | re.S)
    assert section, "evidence.md: no section 多重比較"
    lines = [
        x for x in section[1].splitlines() if x.startswith("- 報告寫明「本輪 m 個")
    ]
    assert len(lines) == 1, f"evidence.md 多重比較: {len(lines)} lines of counts, not 1"
    # Loose on what follows the number, so a new wording is not skipped for an older count.
    counts = list(re.finditer(r"累計[^\d。（）]*(\d+)", lines[0]))
    assert counts, "evidence.md 多重比較: no count in the line"
    min_t = re.search(r"t ≥ (\d+\.\d+)", lines[0][counts[-1].end() :])
    assert min_t, f"evidence.md 多重比較: no threshold after 累計 {counts[-1][1]}"
    return int(counts[-1][1]), min_t[1]


def test_the_current_count_is_the_last_one_of_evidence_md():
    count, min_t = _last_registered(EVIDENCE.read_text(encoding="utf-8"))
    assert rt.CURRENT_REGISTERED == count, (
        f"evidence.md 多重比較 ends at {count}: set CURRENT_REGISTERED of "
        "tools/research/registration_threshold.py to it"
    )
    assert f"{ex.validation_min_t(count):.3f}" == min_t


LINE = "- 報告寫明「本輪 m 個、累計 M 個」。累計超過 20 個之後改用 Bonferroni"


@pytest.mark.parametrize(
    "text",
    [
        "### 別的\n",
        "### 多重比較\n\n- 改寫過的一行，累計 121 個，t ≥ 3.531\n",
        f"### 多重比較\n\n{LINE}，t ≥ 3.0\n{LINE}，t ≥ 3.0\n",
        "### 多重比較\n\n- 報告寫明「本輪 m 個、累計 M 個」。t ≥ 3.531\n",
        f"### 多重比較\n\n{LINE}：t ≥ 3.0。起累計 121 個\n",
        f"### 多重比較\n\n### 下一節\n\n{LINE}，t ≥ 3.0\n",
    ],
    ids=["no section", "no line", "two lines", "no number", "no t", "other section"],
)
def test_a_count_that_cannot_be_read_fails(text):
    with pytest.raises(AssertionError, match="evidence.md"):
        _last_registered(text)


def test_a_count_in_another_wording_is_still_the_last_one():
    text = f"### 多重比較\n\n{LINE}：累計 121 個，t ≥ 3.531。累計達 123 個，t ≥ 3.536\n"
    assert _last_registered(text) == (123, "3.536")


def test_the_next_hypothesis_is_one_more_than_the_current_count():
    nth = rt.CURRENT_REGISTERED + 1
    assert rt.PUBLISHED_REGISTERED == 116
    assert {r["cumulative"] for r in rt.table()} == {nth}
    ir = rt.needed_ir(1227, 1153, nth, 1)
    assert rt.assess(ir, 5, 1227, 1153)["chance"] == pytest.approx(0.20, abs=1e-9)


def test_the_threshold_of_number_122_by_hand():
    # 0.025 / 122 = 0.00020492 in one tail is t = 3.5337; number 117 had 3.5226.
    rows = rt.table(122)
    assert all(r["min_t"] == pytest.approx(3.5337, abs=5e-5) for r in rows)
    tail = math.erfc(rows[0]["min_t"] / math.sqrt(2)) / 2
    assert tail == pytest.approx(0.025 / 122, rel=1e-9)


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
    ir = rt.needed_ir(1227, 1153, rt.CURRENT_REGISTERED + 1, 1)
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
    assert all(f"| {rt.CURRENT_REGISTERED + 1} | " in x for x in lines)
    assert all("沒有算" in x and rt.UNKNOWN in x for x in lines)
    assert [("第 1 版" in x) for x in lines] == [True, True] + [False] * 4


def test_repeating_the_published_report_keeps_its_count(tmp_path, capsys):
    path = tmp_path / "A1227.json"
    path.write_text(json.dumps({"rows": [{"ir": 1.0, "p": 0.2974}]}), encoding="utf-8")
    assert rt.main(["--sim-1852", str(path)]) == 0
    out = capsys.readouterr().out
    lines = [x for x in out.splitlines() if "沒有算" in x]
    assert len(lines) == 6
    assert all("| 117 | 3.523 |" in x for x in lines)
    assert "不用訓練 1.30、先訓練兩年 1.39" in out  # evidence.md 第六十九輪
