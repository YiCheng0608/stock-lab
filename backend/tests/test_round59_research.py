"""round59_research (#1607): BZ1～BZ5, four orderings of one fixed pool and
their blend, 新進 and 續抱 apart.

Every number below is worked by hand from the fixture (made-up values and
names)."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

import importlib.util
import sys

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_round59_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_round59_base"] = base
_spec.loader.exec_module(base)
# #1604's fixture database (four stocks over 262 sessions), reused as is.
copy_db = base.copy_db
SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
ex = _tool("explore_research")
tool = _tool("round59_research")

ROOT = Path(__file__).resolve().parents[2]


# --- the scores ---------------------------------------------------------------------


def test_a_percentile_score_shares_a_tie_and_gives_a_missing_value_zero():
    values = {11: 3.0, 12: 1.0, 13: None, 14: 3.0, 15: 2.0, 16: float("nan")}
    # 4 names with a value: 3.0, 3.0 share ranks 1 and 2 (1.5), 2.0 is 3rd, 1.0 4th.
    assert tool.percentile_scores(values) == {
        11: pytest.approx(1 - 0.5 / 4),
        14: pytest.approx(1 - 0.5 / 4),
        15: pytest.approx(1 - 2 / 4),
        12: pytest.approx(1 - 3 / 4),
        13: 0.0,
        16: 0.0,
    }


def test_the_five_groups_score_and_order_one_days_pool():
    # Pool order (the baseline's): 21, 22, 23.
    values = {
        21: {
            "revenue_yoy": 0.30,
            "eps_growth_yield": 0.01,
            "eps_yield_raw": 0.05,
            "momentum_60": -0.10,
            "institutional_flow_20": None,
        },
        22: {
            "revenue_yoy": 0.10,
            "eps_growth_yield": 0.03,
            "eps_yield_raw": 0.02,
            "momentum_60": 0.20,
            "institutional_flow_20": 0.4,
        },
        23: {
            "revenue_yoy": None,
            "eps_growth_yield": 0.02,
            "eps_yield_raw": 0.08,
            "momentum_60": 0.05,
            "institutional_flow_20": 0.1,
        },
    }
    scores = tool.group_scores(values)
    # revenue_yoy: 21 → 1, 22 → 1/2, 23 → 0; eps_growth_yield: 22 → 1, 23 → 2/3, 21 → 1/3.
    assert scores["BZ1"] == pytest.approx({21: 2 / 3, 22: 3 / 4, 23: 1 / 3})
    # eps_yield_raw: 23 → 1, 21 → 2/3, 22 → 1/3.
    assert scores["BZ2"] == pytest.approx({21: 2 / 3, 22: 1 / 3, 23: 1.0})
    # momentum_60: 22 → 1, 23 → 2/3, 21 → 1/3.
    assert scores["BZ3"] == pytest.approx({21: 1 / 3, 22: 1.0, 23: 2 / 3})
    # institutional_flow_20 (2 with a value): 22 → 1, 23 → 1/2, 21 → 0.
    assert scores["BZ4"] == pytest.approx({21: 0.0, 22: 1.0, 23: 0.5})
    # BZ5: the mean of the four.
    assert scores["BZ5"] == pytest.approx(
        {
            21: (2 / 3 + 2 / 3 + 1 / 3 + 0) / 4,
            22: (3 / 4 + 1 / 3 + 1 + 1) / 4,
            23: (1 / 3 + 1 + 2 / 3 + 0.5) / 4,
        }
    )
    pool = [21, 22, 23]
    assert tool.ordered(pool, scores["BZ1"]) == [22, 21, 23]
    assert tool.ordered(pool, scores["BZ2"]) == [23, 21, 22]
    assert tool.ordered(pool, scores["BZ5"]) == [22, 23, 21]
    # Equal scores keep the pool's order.
    assert tool.ordered(pool, {21: 0.5, 22: 0.5, 23: 0.5}) == pool
    assert tool.ordered([23, 21, 22], {21: 0.0, 22: 0.0, 23: 0.0}) == [23, 21, 22]


# --- 新進 and 續抱 -------------------------------------------------------------------------


def test_a_name_in_the_groups_top_the_list_date_before_is_held():
    # List dates at 10, 11, 12 (bought 11, 12, 13); TOP is 5.
    picks = {
        11: [1, 2, 3, 4, 5, 6],
        12: [2, 7, 1, 8, 9, 6],  # 6 was 6th on the 11th: not held
        13: [10, 11, 12, 13, 14],
    }
    tags = tool.tags_of(picks, [10, 11, 12])
    assert {iid for (s, iid), t in tags.items() if s == 11} == {1, 2, 3, 4, 5}
    assert all(t == tool.NEW for (s, _), t in tags.items() if s == 11)
    assert {iid: tags[(12, iid)] for iid in (2, 7, 1, 8, 9)} == {
        2: tool.HELD,
        7: tool.NEW,
        1: tool.HELD,
        8: tool.NEW,
        9: tool.NEW,
    }
    assert (12, 6) not in tags  # not in the top 5
    assert all(tags[(13, iid)] == tool.NEW for iid in (10, 11, 12, 13, 14))


@dataclass
class Trade:
    instrument_id: int
    bought: int
    cost: float
    proceeds: float | None


def test_new_and_held_trades_are_measured_apart_against_the_same_day_pool():
    pool = [
        Trade(1, 1, 1.0, 1.10),  # +10%
        Trade(2, 1, 1.0, 1.00),  # 0%: the 1st's pool mean is +5%
        Trade(1, 2, 1.0, 1.02),  # +2%
        Trade(3, 2, 1.0, 0.98),  # −2%: the 2nd's pool mean is 0
        Trade(4, 2, 1.0, None),  # unsold: not counted
    ]
    mine = [
        Trade(1, 1, 0.2, 0.22),  # new, +10%: +5% over the pool
        Trade(1, 2, 0.2, 0.204),  # held, +2%: +2%
        Trade(3, 2, 0.2, 0.196),  # new, −2%: −2%
    ]
    tags = {(1, 1): tool.NEW, (2, 1): tool.HELD, (2, 3): tool.NEW}
    split = tool.split_block(mine, pool, tags, hold=20)
    new, held = split[tool.NEW], split[tool.HELD]
    assert new["list_dates"] == 2 and new["trades"] == 2
    assert new["excess_mean"] == pytest.approx((0.05 - 0.02) / 2)
    assert new["win_rate"] == pytest.approx(0.5)
    assert new["expectancy"] == pytest.approx((0.10 - 0.02) / 2)
    # Two list dates over an overlap of 20 is under 2 effective: no t.
    assert new["t"] is None
    assert held["list_dates"] == 1 and held["trades"] == 1
    assert held["excess_mean"] == pytest.approx(0.02)
    assert split["held_share"] == pytest.approx(1 / 3)


def test_the_t_of_a_split_counts_overlapping_holds_once_per_k():
    series = [0.01, 0.03, -0.01, 0.02, 0.0, 0.01]
    assert lib.t_stat(series, overlap=2) == pytest.approx(
        statistics.fmean(series) / (statistics.stdev(series) / (3**0.5))
    )


# --- the verdicts --------------------------------------------------------------------------


def entry(days, mean, t, absolute, base=None):
    return {
        "days": days,
        "absolute": absolute,
        "all": {
            "vs_pool": {"days": days, "daily_mean": mean, "t": t},
            "vs_baseline": {"days": days, "daily_mean": base},
        },
    }


def test_the_judge_is_explore_judge_against_the_whole_pool():
    assert tool.judge(entry(600, 0.001, 2.1, 0.0005), "exploration", True, 2.0) == (
        ex.EXPLORATION_PASSED
    )
    assert tool.judge(entry(600, 0.001, 2.1, -0.0001), "exploration", True, 2.0) == (
        ex.EXPLORATION_FAILED
    )
    assert tool.judge(entry(499, 0.001, 5.0, 0.001), "exploration", True, 2.0) == (
        ex.UNDECIDED
    )
    v = tool.VALIDATION_MIN_T
    assert tool.judge(entry(300, 0.001, 3.6, 0.001), "validation", True, v) == ex.PASSED
    assert tool.judge(entry(300, 0.001, 3.5, 0.001), "validation", True, v) == (
        ex.FORWARD_WATCH
    )
    assert tool.judge(entry(300, -0.001, -1.0, 0.001), "validation", True, v) == (
        ex.REVERSED
    )


def test_the_three_ac3_classes():
    assert tool.ac3_class(ex.PASSED, 0.0001) == tool.REPLACE
    assert tool.ac3_class(ex.PASSED, -0.0001) == tool.ALONGSIDE
    assert tool.ac3_class(ex.PASSED, None) == tool.ALONGSIDE
    assert tool.ac3_class(ex.FORWARD_WATCH, 0.01) == tool.ALONGSIDE
    for verdict in (ex.REVERSED, ex.VALIDATION_FAILED, ex.UNDECIDED, None):
        assert tool.ac3_class(verdict, 0.01) == tool.KEEP


def test_the_registered_numbers():
    assert list(tool.HYPOTHESES) == ["BZ1", "BZ2", "BZ3", "BZ4", "BZ5"]
    assert (tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (59, 5, 109)
    # 1 − Φ(z) = 0.025 ÷ 109.
    z = statistics.NormalDist().inv_cdf(1 - 0.025 / 109)
    assert tool.VALIDATION_MIN_T == round(z, 3) == 3.504
    assert (tool.TOP, tool.HOLDS, tool.MAIN_HOLD) == (5, (5, 10, 20), 20)
    sessions = trading_days(30)
    sessions = [d for d in sessions if d >= date(2024, 1, 2)]
    # The 20th session counting the anchor as the first.
    assert ex.start_index(sessions, ("session", sessions[0], 20)) == 19
    assert tool.START == ("session", date(2014, 12, 1), 20)


# --- on the fixture database ------------------------------------------------------------


def test_the_pool_with_fundamentals_is_1604s(copy_db):  # noqa: F811
    days = trading_days(SESSIONS)
    plain = portfolio.load_market(copy_db, date(2023, 1, 1), copy_db.parent / "raw")
    full = portfolio.load_market(
        copy_db, date(2023, 1, 1), copy_db.parent / "raw", fundamentals=True
    )
    session, engine = bb.orm_session(copy_db)
    try:
        for at in (241, 250, SESSIONS - 5, SESSIONS - 4):
            pools = []
            for market in (plain, full):
                panel = market.panel
                taiex = [d for d in panel.sessions if d in panel.index_close]
                item = bb.slim(bb.rebuild_day(panel, taiex, at, session))
                pools.append([p.instrument_id for p in item.candidate])
            assert pools[0] == pools[1], days[at]
    finally:
        session.close()
        engine.dispose()
    # Stock 2's revenue (+40%) is known from the session it was announced.
    item = full.panel.series[2]
    on = days[SESSIONS - 5]
    assert tool.factor_values(full, 2, on)["revenue_yoy"] == pytest.approx(0.4)
    assert tool.factor_values(full, 2, days[SESSIONS - 6])["revenue_yoy"] is None
    assert item.position[on] == SESSIONS - 5


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def research_db(copy_db, tmp_path, monkeypatch):  # noqa: F811
    path = tmp_path / "research" / "stock.db"
    path.parent.mkdir()
    shutil.copy(copy_db, path)
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    days = trading_days(SESSIONS)
    # The fixture's dates stand for the exploration: list dates from session
    # 240, the segment's last day the fixture's last session.
    monkeypatch.setitem(tool.SEGMENTS, tool.EXPLORATION, (None, days[-1]))
    monkeypatch.setattr(tool, "START", ("date", days[240]))
    return path


def test_the_exploration_writes_the_groups_the_ledger_and_not_the_database(
    research_db, tmp_path, capsys
):
    before = digest(research_db)
    out = tmp_path / "out"
    code = tool.main(
        [
            "--db", str(research_db),
            "--out", str(out),
            "--segment", "exploration",
            "--hypotheses", "BZ1,BZ2,BZ3,BZ4,BZ5",
            "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 0
    assert digest(research_db) == before
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    report = json.loads((out / "explore.json").read_text(encoding="utf-8"))
    assert line["sha256"] == ex.file_sha256(out / "explore.json")
    assert report["design"] == "1607" and report["segment"] == "exploration"
    assert report["definitions_sha256"] == tool.definitions_sha256()
    assert report["source_kind"] == "historical_sim"
    part = report["segments"]["exploration"]
    days = trading_days(SESSIONS)
    assert part["first_list_date"] == days[240].isoformat()
    assert part["list_dates"] == 21  # sessions 240..260, each bought in the segment
    groups = part["groups"]
    assert set(groups) == {*tool.HYPOTHESES, "baseline", "pool"}
    # K=20 keeps the list dates 240 and 241 (241 + 20 = 261, the last session).
    main = groups["BZ1"]["20"]
    assert (main["list_dates"], main["last_session"]) == (2, days[261].isoformat())
    assert set(main["all"]) >= {"vs_pool", "vs_baseline", "vs_taiex"}
    assert set(main["split"]) == {"new", "held", "held_share"}
    assert "vs_pool" not in groups["pool"]["20"]["all"]
    # 2 list dates of K=20 are under 500 days: 無法判定, the same for every group.
    assert part["verdicts"] == dict.fromkeys(tool.HYPOTHESES, ex.UNDECIDED)
    assert report["hypotheses"]["BZ3"]["verdict"] == ex.UNDECIDED
    # The baseline is #1604's top 5: the pool's order.
    with (out / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert {row["group"] for row in picks} == {*tool.HYPOTHESES, "baseline"}
    assert all(row["source_kind"] == "historical_sim" for row in picks)
    assert {row["tag"] for row in picks} <= {"new", "held", ""}
    ledger = ex.read_ledger(ex.ledger_path(research_db))
    assert [e["hypothesis"] for e in ledger] == list(tool.HYPOTHESES)
    assert all(e["tool"] == "round59_research" for e in ledger)
    summary = (out / "explore.md").read_text(encoding="utf-8")
    assert "歷史模擬" in summary and "新進與續抱" in summary
    # The exploration runs once per version.
    code = tool.main(
        [
            "--db", str(research_db),
            "--out", str(tmp_path / "again"),
            "--segment", "exploration",
            "--hypotheses", "BZ2",
            "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 2
    assert "runs once" in capsys.readouterr().out


def test_the_coverage_writes_no_ledger_and_no_return(research_db, tmp_path):
    out = tmp_path / "cov"
    code = tool.main(
        [
            "--db", str(research_db),
            "--out", str(out),
            "--segment", "exploration",
            "--coverage-only",
            "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 0
    assert not ex.ledger_path(research_db).exists()
    body = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    part = body["segments"]["exploration"]
    assert "groups" not in part
    year = part["coverage"]["2024"]
    assert set(year) == {"days", "names", *tool.FACTORS}


def test_the_validation_needs_a_published_exploration(research_db, tmp_path, capsys):
    code = tool.main(
        [
            "--db", str(research_db),
            "--out", str(tmp_path / "v"),
            "--segment", "validation",
            "--min-free-gb", "0",
        ]
    )  # fmt: skip
    assert code == 2
    assert "refused" in capsys.readouterr().out


def test_the_registration_is_in_evidence_md():
    text = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    assert "### 第五十九輪：BZ1～BZ5" in text
    section = text.split("### 第五十九輪：BZ1～BZ5", 1)[1]
    assert "t ≥ 3.504" in section and "累計 109 個" in section
    for name, spec in tool.HYPOTHESES.items():
        assert name in section and spec["name"] in section
    assert "`round59_research`" in text
