"""round59_research (#1607): BZ1～BZ5, four orderings of one fixed pool and
their blend, 新進 and 續抱 apart.

Every number below is worked by hand from the fixture (made-up values and
names)."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import sqlite3
import statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace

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
            "eps_growth_yield_raw": 0.01,
            "eps_yield_raw": 0.05,
            "momentum_60": -0.10,
            "institutional_flow_20": None,
        },
        22: {
            "revenue_yoy": 0.10,
            "eps_growth_yield_raw": 0.03,
            "eps_yield_raw": 0.02,
            "momentum_60": 0.20,
            "institutional_flow_20": 0.4,
        },
        23: {
            "revenue_yoy": None,
            "eps_growth_yield_raw": 0.02,
            "eps_yield_raw": 0.08,
            "momentum_60": 0.05,
            "institutional_flow_20": 0.1,
        },
    }
    scores = tool.group_scores(values)
    # revenue_yoy: 21 → 1, 22 → 1/2, 23 → 0; eps_growth_yield_raw: 22 → 1, 23 → 2/3, 21 → 1/3.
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


# --- no look-ahead in the factors (PR #1629 review 必修 1) ------------------------------


def quarter_item(scale: float):
    """One stock on 2024-06-03 (raw close 50): Q1 2024 EPS 2.0 announced
    2024-05-15, Q1 2023 EPS 1.0; ``scale`` the factor of the actions after
    T (0.9: a dividend after T, known only to a panel read past it)."""

    day = date(2024, 6, 3)
    item = base.series(7, [50.0 * scale])
    item.dates[0] = day
    item.position = {day: 0}
    item.scale[0] = scale
    item.quarters = [
        (date(2023, 5, 15), date(2023, 3, 31), 1.0),
        (date(2024, 5, 15), date(2024, 3, 31), 2.0),
    ]
    raw = {7: ([50.0], [50.0], [50.0], [0])}
    market = SimpleNamespace(panel=SimpleNamespace(series={7: item}), raw=raw)
    return market, item, day


def test_the_eps_factors_do_not_read_the_actions_after_t():
    to_t, _i, day = quarter_item(1.0)  # the panel read to T: no later action
    past, item, _d = quarter_item(0.9)  # read past T: a dividend after T
    for market in (to_t, past):
        values = tool.factor_values(market, 7, day)
        # (2.0 − 1.0) ÷ 50 and 2.0 × 4 ÷ 50, on the unadjusted close.
        assert values["eps_growth_yield_raw"] == pytest.approx(0.02)
        assert values["eps_yield_raw"] == pytest.approx(0.16)
    # Over the adjusted close the value moves with the action after T: what
    # BZ1 read before the correction.  feature_evidence 第 4 版 (#1636) made
    # the same correction, so its value is BZ1's.
    assert (2.0 - 1.0) / item.close[0] == pytest.approx(1.0 / 45.0)
    features = _tool("feature_evidence")
    assert features.eps_growth_yield(item, 0) == pytest.approx(0.02)


def test_bz2_is_x4s_eps_yield_raw():
    market, item, day = quarter_item(0.9)
    assert tool.factor_values(market, 7, day)["eps_yield_raw"] == (
        ex.eps_yield_raw(SimpleNamespace(market=market), item, 0)
    )


def test_values_equal_to_ten_decimals_are_a_tie():
    a = 0.1 + 0.2  # 0.30000000000000004
    assert tool.percentile_scores({1: a, 2: 0.3}) == {1: 0.75, 2: 0.75}


# --- the definitions hash (PR #1629 review 必修 2) -------------------------------------


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    from app import candidate_pool as cp

    before = tool.definitions_sha256()
    er = lib._load("exit_research")
    research = lib.research_report()
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    other_exclusions.write_text("[]\n", encoding="utf-8")
    spec = tool.HYPOTHESES["BZ1"]
    for module, name, value in (
        (tool, "HYPOTHESES", {**tool.HYPOTHESES, "BZ1": {**spec, "factors": ("revenue_yoy",)}}),
        (tool, "FACTOR_LABELS", {**tool.FACTOR_LABELS, "momentum_60": "120 日報酬"}),
        (tool, "TIE_DIGITS", 8),
        (tool, "TOP", 10),
        (tool, "HOLDS", (20,)),
        (tool, "MAIN_HOLD", 10),
        (tool, "START", ("session", date(2014, 12, 1), 5)),
        (tool, "LOAD_DAYS", 300),
        (tool, "FUNDAMENTALS", False),
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "VALIDATION_MIN_T", 3.5),
        (tool, "CUMULATIVE", 110),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2018, 12, 31))}),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (pr_module(), "REDUCTION_RULE", "no reduction"),
        (pr_module(), "REDUCTION_REASONS", ("capital_reduction",)),
        (pr_module(), "SLIPPAGE", 0.001),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        (bb, "VERSION", 2),
        (bb, "CANDIDATE_KEPT", ("revenue",)),
        (bb, "THEME_TABLE_DATE", date(2026, 1, 1)),
        (cp, "SOURCE_TIERS", {**cp.SOURCE_TIERS, "volume": 4}),
        (cp, "ORDERLESS_TIER", 4),
        (cp, "CANDIDATE_POOL_VERSION", "candidate_pool_v3"),
        (cp, "DEFAULT_CONFIG", cp.PoolConfig(evening_cap=30)),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, name
    assert tool.definitions_sha256() == before
    # The code by source: a changed function of the pool changes the hash.
    with monkeypatch.context() as m:
        m.setattr(tool, "_source_sha256", lambda f: "x" if f is cp.price_hits else "y")
        changed = tool.definitions_sha256()
        m.setattr(tool, "_source_sha256", lambda f: "y")
        assert tool.definitions_sha256() != changed
    # The start's memory floor is not a definition.
    with monkeypatch.context() as m:
        m.setattr(bb, "MIN_FREE_GB", 1.0)
        assert tool.definitions_sha256() == before


def pr_module():
    return portfolio


# --- on the fixture database ------------------------------------------------------------

DAYS = trading_days(SESSIONS)
URL = "https://github.com/YiCheng0608/stock-lab/issues/1607#issuecomment-1"


def compressed(monkeypatch, tmp_path: Path) -> None:
    """The fixture's last 22 sessions as three segments: list dates from
    session 240 (the pool's 241 of history), the exploration to session 248,
    the validation 249～254, the used 255～261; K 1 and 2, 2 judged."""

    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, DAYS[248]),
            "validation": (DAYS[249], DAYS[254]),
            "used": (DAYS[255], DAYS[261]),
        },
    )
    floors = {"exploration": 3, "validation": 2}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(tool, "START", ("date", DAYS[240]))
    monkeypatch.setattr(tool, "HOLDS", (1, 2))
    monkeypatch.setattr(tool, "MAIN_HOLD", 2)
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))


def copy_of(db: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "research"
    folder.mkdir()
    (folder / "research-db.json").write_text(
        '{"purpose": "research_history", "issue": 692}\n', encoding="utf-8"
    )
    return Path(shutil.copy(db, folder / "stock.db"))


@pytest.fixture
def research_db(copy_db, tmp_path, monkeypatch):  # noqa: F811
    db = copy_of(copy_db, tmp_path)
    compressed(monkeypatch, tmp_path)
    return db


APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def one_process(run):
    """``main`` points the app's paths at the copy; restore them, as a
    second run is a second process."""

    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = None) -> int:
    chosen = ["--hypotheses", hypotheses or ",".join(tool.HYPOTHESES)]
    if "--coverage-only" in extra:
        chosen = []
    return one_process(
        lambda: tool.main(["--db", str(db), "--out", str(out), "--segment",
                           "exploration", "--min-free-gb", "0", *chosen, *extra])
    )  # fmt: skip


def validate(db: Path, out: Path, report: Path | None, sha: str | None = None):
    argv = ["--db", str(db), "--out", str(out), "--segment", "validation",
            "--min-free-gb", "0"]  # fmt: skip
    if report is not None:
        sha = sha if sha is not None else ex.file_sha256(report)
        argv += ["--exploration-report", str(report), "--exploration-sha256", sha]
        argv += ["--exploration-url", URL]
    return one_process(lambda: tool.main(argv))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def refused(capsys) -> list[str]:
    return json.loads(capsys.readouterr().out)["refused"]


def passed_report(out: Path, tmp_path: Path, names=("BZ1", "BZ3")) -> Path:
    data = read_json(out / "explore.json")
    for name in names:
        data["hypotheses"][name]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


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


def test_the_pool_and_the_baseline_are_1604s(copy_db, tmp_path, monkeypatch):  # noqa: F811
    """PR #1629 review 建議 1: through the tool's own ``load`` (fundamentals,
    capital reduction), the baseline's and the pool's K=5 blocks are
    ``backtest_baseline.baseline``'s on the same list dates."""

    monkeypatch.setattr(
        tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, DAYS[-1])}
    )
    monkeypatch.setattr(tool, "START", ("date", DAYS[240]))
    monkeypatch.setattr(tool, "HOLDS", (5,))
    mine = tool.load(copy_db, "exploration", tmp_path / "raw")
    theirs = portfolio.load_market(
        copy_db, DAYS[0], tmp_path / "raw2", capital_reduction=True
    )
    end = tool.segment_end(mine.panel, "exploration")
    days = tool.rebuild(mine, copy_db, "exploration", end, lambda text: None)
    statuses = tool.statuses_of(copy_db)
    regimes = bb.regimes_by_day(mine.panel)
    groups = tool.simulate_segment(mine, days, statuses, end, regimes, ["BZ1"])
    chosen, taiex_days = tool.list_positions(theirs.panel, "exploration", end)
    session, engine = bb.orm_session(copy_db)
    try:
        rebuilt = [
            bb.slim(bb.rebuild_day(theirs.panel, taiex_days, at, session))
            for at in chosen
        ]
    finally:
        session.close()
        engine.dispose()
    assert [item.day for item in rebuilt] == [item["day"] for item in days]
    assert [[p.instrument_id for p in item.candidate] for item in rebuilt] == [
        item["pool"] for item in days
    ]
    their = bb.baseline(theirs, rebuilt, statuses, end, bb.regimes_by_day(theirs.panel))
    for key, name in (("top5", "baseline"), ("pool", "pool")):
        variant = their["variants"][f"candidate_pool:K5:{key}"]
        assert groups[name]["5"]["all"] == variant["all"], name
        assert groups[name]["5"]["list_dates"] == variant["list_dates"]


def test_the_exploration_writes_the_groups_the_ledger_and_not_the_database(
    research_db, tmp_path, capsys
):
    before = digest(research_db)
    out = tmp_path / "out"
    assert explore(research_db, out) == 0
    assert digest(research_db) == before
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    report = read_json(out / "explore.json")
    assert line["sha256"] == ex.file_sha256(out / "explore.json")
    assert report["design"] == "1607" and report["segment"] == "exploration"
    assert report["definitions_sha256"] == tool.definitions_sha256()
    assert report["source_kind"] == "historical_sim"
    part = report["segments"]["exploration"]
    assert part["first_list_date"] == DAYS[240].isoformat()
    # List dates 240..247: each bought (the next session) in the segment.
    assert part["list_dates"] == 8
    groups = part["groups"]
    assert set(groups) == {*tool.HYPOTHESES, "baseline", "pool"}
    # K=2 keeps the list dates whose 2nd session is 248 at the latest: 240..246.
    main = groups["BZ1"]["2"]
    assert (main["list_dates"], main["last_session"]) == (7, DAYS[248].isoformat())
    assert set(main["all"]) >= {"vs_pool", "vs_baseline", "vs_taiex"}
    assert set(main["split"]) == {"new", "held", "held_share"}
    assert "vs_pool" not in groups["pool"]["2"]["all"]
    assert set(part["verdicts"]) == set(tool.HYPOTHESES)
    assert report["hypotheses"]["BZ3"]["verdict"] == part["verdicts"]["BZ3"]
    with (out / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert {row["group"] for row in picks} == {*tool.HYPOTHESES, "baseline"}
    assert all(row["source_kind"] == "historical_sim" for row in picks)
    # Every listed name is tagged (建議 2); the first list date is all new.
    assert all(row["tag"] in ("new", "held") for row in picks)
    assert all(
        row["tag"] == "new"
        for row in picks
        if row["list_date"] == DAYS[240].isoformat()
    )
    ledger = ex.read_ledger(ex.ledger_path(research_db))
    assert [e["hypothesis"] for e in ledger] == list(tool.HYPOTHESES)
    assert all(e["tool"] == "round59_research" for e in ledger)
    assert all(e["segment"] == "exploration" for e in ledger)
    text = (out / "explore.md").read_text(encoding="utf-8")
    # 必修 4: the first line is the sha256 the public comment quotes.
    assert text.splitlines()[0] == f"explore.json 的 sha256：`{line['sha256']}`"
    assert "歷史模擬" in text and "新進與續抱" in text
    # The exploration runs once per version.
    assert explore(research_db, tmp_path / "again", hypotheses="BZ2") == 2
    assert any("runs once" in problem for problem in refused(capsys))
    assert not (tmp_path / "again").exists()


def test_the_exploration_loads_nothing_after_its_end(research_db, tmp_path):
    market = tool.load(research_db, "exploration", tmp_path / "raw")
    assert market.panel.sessions[-1] == DAYS[248]
    assert all(d <= DAYS[248] for d in market.panel.index_close)


def test_the_coverage_writes_no_ledger_and_no_return(research_db, tmp_path):
    out = tmp_path / "cov"
    assert explore(research_db, out, "--coverage-only") == 0
    assert not ex.ledger_path(research_db).exists()
    body = read_json(out / "coverage.json")
    part = body["segments"]["exploration"]
    assert "groups" not in part
    year = part["coverage"]["2024"]
    assert set(year) == {"days", "names", *tool.FACTORS}
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == (
        f"coverage.json 的 sha256：`{ex.file_sha256(out / 'coverage.json')}`"
    )


@pytest.fixture
def explored(research_db, tmp_path):
    out = tmp_path / "exploration"
    assert explore(research_db, out) == 0
    return research_db, out


def test_the_validation_runs_once_and_the_used_only_for_the_passed(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    judge = tool.judge

    def passing(entry, stage, has_delisted, min_t):
        # BZ1 passes the validation, BZ3 does not: told apart by its curve
        if stage == "validation" and entry is passing.bz1:
            return ex.PASSED
        return judge(entry, stage, has_delisted, min_t)

    original = tool.simulate_segment

    def spy(*args, **kwargs):
        groups = original(*args, **kwargs)
        passing.bz1 = groups["BZ1"][str(tool.MAIN_HOLD)]
        return groups

    monkeypatch.setattr(tool, "simulate_segment", spy)
    monkeypatch.setattr(tool, "judge", passing)
    capsys.readouterr()
    v = tmp_path / "v"
    assert validate(db, v, report) == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert set(line["verdicts"]) == {"BZ1", "BZ3"}
    assert line["verdicts"]["BZ1"] == ex.PASSED
    result = read_json(v / "explore.json")
    assert result["segment"] == "validation"
    assert result["exploration"]["url"] == URL
    assert set(result["segments"]) == {"validation", "used"}
    assert set(result["segments"]["validation"]["classes"]) == {"BZ1", "BZ3"}
    assert result["segments"]["validation"]["classes"]["BZ3"] in (
        tool.KEEP, tool.ALONGSIDE,
    )  # fmt: skip
    used = result["segments"]["used"]["groups"]
    assert set(used) == {"BZ1", "baseline", "pool"}  # only the passed one
    assert result["segments"]["used"]["verdicts"] == {}
    entries = ex.read_ledger(ex.ledger_path(db))
    validation = [e for e in entries if e["segment"] == "validation"]
    assert [(e["hypothesis"], e["status"]) for e in validation] == [
        ("BZ1", "finished"),
        ("BZ3", "finished"),
    ]
    mine = read_json(v / "ledger-entries.json")["entries"]
    assert {e["segment"] for e in mine} == {"validation"}
    text = (v / "explore.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == f"explore.json 的 sha256：`{line['sha256']}`"
    assert f"探索段報告：{URL}" in text
    # The validation runs once.
    assert validate(db, tmp_path / "again", report) == 2
    assert any("runs once" in problem for problem in refused(capsys))


def test_the_validation_refuses_another_tools_or_a_wrong_report(
    explored, tmp_path, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "v1", report, sha="0" * 64) == 2
    assert any("sha256" in p for p in refused(capsys))
    data = read_json(report)
    data["design"] = "1592"
    other = tmp_path / "other.json"
    other.write_text(json.dumps(data), encoding="utf-8")
    assert validate(db, tmp_path / "v2", other) == 2
    assert any("not an exploration report of this tool" in p for p in refused(capsys))
    data = read_json(report)
    data["definitions_sha256"] = "1" * 64
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    assert validate(db, tmp_path / "v3", changed) == 2
    assert any("definitions_sha256" in p for p in refused(capsys))
    assert validate(db, tmp_path / "v4", None) == 2
    assert refused(capsys)
    for name in ("v1", "v2", "v3", "v4"):
        assert not (tmp_path / name).exists()


# --- the ledger must be writable (#899) -------------------------------------------

READ_ONLY = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="a read-only directory needs a non-root POSIX user (CI's runner)",
)


def no_reads(monkeypatch) -> list:
    opened: list = []

    def connect(*args, **kwargs):
        opened.append(args)
        raise AssertionError(f"the DB was opened: {args}")

    monkeypatch.setattr(sqlite3, "connect", connect)
    return opened


def unwritable(problems: list[str], db: Path) -> bool:
    return len(problems) == 1 and all(
        str(db.parent / ex.LEDGER_NAME) in line
        and "not writable" in line
        and ":ro" in line
        and "第 2 步的工具" in line
        for line in problems
    )


def test_an_unwritable_ledger_refuses_the_exploration_before_anything_is_read(
    research_db, tmp_path, monkeypatch, capsys
):
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    assert explore(research_db, tmp_path / "out") == 2
    assert refused(capsys) == [problem]
    assert opened == [] and not (tmp_path / "out").exists()


def test_an_unwritable_ledger_refuses_the_validation_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert refused(capsys) == [problem]
    assert opened == [] and not (tmp_path / "v").exists()


@READ_ONLY
def test_a_read_only_ledger_folder_refuses_the_exploration_before_anything_is_read(
    research_db, tmp_path, monkeypatch, capsys
):
    opened = no_reads(monkeypatch)
    out = tmp_path / "out"
    research_db.parent.chmod(0o555)
    try:
        assert explore(research_db, out) == 2
    finally:
        research_db.parent.chmod(0o755)
    assert unwritable(refused(capsys), research_db)
    assert opened == [] and not out.exists()


@READ_ONLY
def test_a_read_only_ledger_refuses_the_validation_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    ledger = db.parent / ex.LEDGER_NAME
    before = ledger.read_bytes()
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    db.parent.chmod(0o555)
    ledger.chmod(0o444)
    try:
        assert validate(db, tmp_path / "v", report) == 2
    finally:
        ledger.chmod(0o644)
        db.parent.chmod(0o755)
    assert unwritable(refused(capsys), db)
    assert opened == [] and not (tmp_path / "v").exists()
    assert ledger.read_bytes() == before


def test_the_registration_is_in_evidence_md():
    text = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    assert "### 第五十九輪：BZ1～BZ5" in text
    section = text.split("### 第五十九輪：BZ1～BZ5", 1)[1]
    assert "t ≥ 3.504" in section and "累計 109 個" in section
    assert "`eps_growth_yield_raw`" in section and "未還原收盤" in section
    for name, spec in tool.HYPOTHESES.items():
        assert name in section and spec["name"] in section
    assert "`round59_research`" in text
