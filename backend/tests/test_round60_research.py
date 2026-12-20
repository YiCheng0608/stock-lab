"""round60_research (#1701): CC1～CC3, three conditions that reorder #1604's
rebuilt pools, judged against the same pool.

Every number below is worked by hand from made-up values and names."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import shutil
import sys
from datetime import date
from pathlib import Path
from statistics import NormalDist
from types import SimpleNamespace

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_round60_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_round60_base"] = base
_spec.loader.exec_module(base)
# #1604's fixture database (four stocks over 262 sessions), reused as is.
copy_db = base.copy_db
SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
ex = _tool("explore_research")
hg = _tool("hold_grid")
ms = _tool("mainstream_research")
tool = _tool("round60_research")

ROOT = Path(__file__).resolve().parents[2]
# The registered definitions (docs 第六十輪): a change of any of them, or of
# the code they run, is a new version and a new code.
DEFINITIONS_SHA256 = "77b512942490bf3df4c1c1ce1fb0f9587d017e1761e1080ee611bdf3046d2a54"


# --- the conditions -------------------------------------------------------------------


def bars(instrument_id, closes, highs=None):
    from app.candidate_pool import Bars

    n = len(closes)
    highs = list(highs) if highs is not None else list(closes)
    return Bars(
        instrument_id, list(closes), list(closes), highs, list(closes),
        [1_000_000.0] * n, [None] * n,
    )  # fmt: skip


def new_high(held):
    days = trading_days(241)
    panel = SimpleNamespace(series={})
    return tool.new_high_ids(panel, days[-1], days, [1.0] * 241, list(held), held)


def test_cc1_is_a_close_above_the_240_highs_before_t():
    flat = [10.0] * 240
    held = {
        1: bars(1, [*flat, 10.5]),  # above 10: met
        2: bars(2, [*flat, 10.0]),  # equal: not
        # a session without a high reads its close (11): not met
        3: bars(3, [*flat, 10.5], highs=[None, *flat[1:], 10.5]),
        4: bars(4, [*flat[:-1], 9.0, 10.5]),  # met: T's own high is not counted
        5: bars(5, [*flat[:200], 12.0, *flat[201:], 11.0]),  # 12 at 200: not
        6: bars(6, [*flat[:200], 9.0, *flat[201:], 10.5]),  # met
    }
    held[3].close[0] = 11.0
    # A session with neither a high nor a close: not met.
    held[7] = bars(7, [*flat, 10.5], highs=[None, *flat[1:], 10.5])
    held[7].close[0] = None
    assert new_high(held) == {1, 4, 6}
    # 239 sessions before T: not met.
    assert new_high({8: bars(8, [*flat[1:], 10.5])}) == set()


def test_cc3_is_close_over_a_rising_ma20_over_ma60():
    up = [100.0 + k for k in range(241)]
    down = list(reversed(up))
    # MA20 falls: 35 at 100, 20 at 120, 4 at 100, then 119 on T.
    # MA20 = (15 × 120 + 4 × 100 + 119) ÷ 20 = 115.95 < 120 five sessions back;
    # close 119 > 115.95 > MA60 = 6,419 ÷ 60 = 106.98 holds.
    falling = [100.0] * 181 + [100.0] * 35 + [120.0] * 20 + [100.0] * 4 + [119.0]
    under = [*up[:-1], up[-21]]  # T's close under its MA20
    hole = list(up)
    hole[-60] = None  # a missing close among the last 60
    old_hole = list(up)
    old_hole[-61] = None  # before the last 60: not read
    held = {
        1: bars(1, up),
        2: bars(2, down),
        3: bars(3, falling),
        4: bars(4, under),
        5: bars(5, hole),
        6: bars(6, old_hole),
        7: bars(7, up[-59:]),  # 59 closes
    }
    assert tool.trend_ids(list(held), held) == {1, 6}
    closes = falling[-60:]
    assert sum(closes[-20:]) / 20 == pytest.approx(115.95)
    assert sum(closes) / 60 == pytest.approx(6419 / 60)


def test_cc3_is_strict_when_the_values_are_equal():
    # MA20 = (5 × 130 + 15 × 120) ÷ 20 = 122.5, the same 5 sessions back:
    # close 130 > 122.5 > MA60 = 110, but MA20 does not rise.
    level = [100.0] * 216 + [130.0] * 5 + [120.0] * 15 + [130.0] * 5
    # Close 120 equals MA20 (the last 20 all 120); MA20 rose from 115.
    touch = [100.0] * 221 + [120.0] * 20
    held = {1: bars(1, level), 2: bars(2, touch)}
    assert tool.trend_ids(list(held), held) == set()
    assert sum(level[-20:]) / 20 == sum(level[-25:-5]) / 20 == 122.5


def test_cc2_takes_the_members_of_the_days_mainstream_groups(monkeypatch):
    panel = SimpleNamespace(sessions=[date(2024, 1, 2), date(2024, 1, 3)])
    ctx = SimpleNamespace(panel=panel)
    seen = []

    def day_of(groups, taiex=True):
        return lambda c, at: (
            seen.append(at),
            SimpleNamespace(
                taiex=taiex,
                groups=[ms.RankedGroup(g, 0.1, 5, 3) for g in groups],
            ),
        )[1]

    members = {"g1": {1, 2}, "g2": {3}, "g9": {4}}
    monkeypatch.setattr(ms, "group_members", lambda c, day: (members, set(), set()))
    monkeypatch.setattr(ms, "signal_day", day_of(["g1", "g2"]))
    met, info = tool.mainstream_ids(ctx, 1, [4, 3, 2, 5])
    assert met == {3, 2} and seen == [1]
    assert info == {"taiex": True, "groups": ["g1", "g2"]}
    # No TAIEX 240-session return: signal_day ranks no group, none is met.
    monkeypatch.setattr(ms, "signal_day", day_of([], taiex=False))
    assert tool.mainstream_ids(ctx, 1, [1, 2, 3]) == (
        set(),
        {"taiex": False, "groups": []},
    )


def test_the_met_names_go_first_then_the_pool_order_fills_the_list():
    pool = [11, 12, 13, 14, 15, 16, 17]
    assert tool.ordered(pool, {16, 12}) == [12, 16, 11, 13, 14, 15, 17]
    assert tool.ordered(pool, set()) == pool  # the grid's cell
    assert tool.share([1, 2, 3, 4, 5], [5, 4, 9]) == pytest.approx(2 / 5)
    assert tool.share([], [1]) is None and tool.share([1], []) is None


def test_the_attribution_is_written_before_any_return():
    passed = ex.PASSED
    assert tool.attribution(passed, -0.2) == tool.POOL_ORDER
    assert tool.attribution(passed, 0.0) == tool.POOL_ORDER
    assert tool.attribution(passed, None) == tool.POOL_ORDER
    assert tool.attribution(passed, 0.4) == tool.CONDITION
    assert tool.attribution(ex.FORWARD_WATCH, 3.0) is None
    assert tool.POOL_ORDER == "超額主要來自池的名次，條件沒有看出額外的貢獻"


def test_the_registered_numbers():
    assert tool.CUMULATIVE == 112 and tool.ROUND_SIZE == 3 and tool.ROUND == 60
    z = NormalDist().inv_cdf(1 - 0.025 / tool.CUMULATIVE)
    assert round(z, 3) == tool.VALIDATION_MIN_T == 3.511
    assert {k: (v["pool"], v["hold"]) for k, v in tool.HYPOTHESES.items()} == {
        "CC1": ("short_pool", 5),
        "CC2": ("candidate_pool", 10),
        "CC3": ("candidate_pool", 10),
    }
    assert (tool.NEW_HIGH_SESSIONS, tool.TREND_FAST, tool.TREND_SLOW) == (240, 20, 60)
    assert tool.TREND_SLOPE == 5 and tool.TOP == 5
    assert tool.SEGMENTS["exploration"] == (date(2014, 12, 5), date(2019, 12, 31))
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert ex.HYPOTHESES["X2"]["top"] == 20 and ex.VERSION == 2


def test_the_definitions_hash_is_pinned_and_holds_every_value(monkeypatch):
    before = tool.definitions_sha256()
    assert before == DEFINITIONS_SHA256
    spec = tool.HYPOTHESES["CC2"]
    for module, name, value in (
        (tool, "HYPOTHESES", {**tool.HYPOTHESES, "CC2": {**spec, "hold": 15}}),
        (tool, "NEW_HIGH_SESSIONS", 250),
        (tool, "TREND_SLOPE", 10),
        (tool, "TOP", 10),
        (tool, "LOAD_DAYS", 300),
        (tool, "VALIDATION_MIN_T", 3.5),
        (tool, "CUMULATIVE", 113),
        (tool, "POOL_ORDER", "x"),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (date(2015, 1, 5), date(2019, 12, 31))}),
        (portfolio, "SLIPPAGE", 0.001),
        (ms, "GROUP_COUNT", 3),
        (ms, "TOP_SHARE_DIVISOR", 2),
        (ms, "REMAP_2023", {}),
        (ms, "MIN_LOTS", 500),
        (ms, "MEMBERS_SHA256", "0" * 64),
        (bb, "VERSION", 2),
        (hg, "VERSION", 2),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, name
    with monkeypatch.context() as m:
        m.setattr(tool, "_source_sha256", lambda f: "x")
        assert tool.definitions_sha256() != before
    with monkeypatch.context() as m:
        m.setattr(bb, "MIN_FREE_GB", 1.0)  # the start's floor is not a definition
        assert tool.definitions_sha256() == before
    assert tool.definitions_sha256() == before


# --- on the fixture database ------------------------------------------------------------

DAYS = trading_days(SESSIONS)
URL = "https://github.com/YiCheng0608/stock-lab/issues/1701#issuecomment-1"
SHORT_HOLDS = {"CC1": 1, "CC2": 2, "CC3": 2}


def member(symbol, group_id):
    return ms.Member("TWSE", "99", group_id, group_id, symbol, False)


def no_member_table(monkeypatch):
    monkeypatch.setattr(ms, "members_problems", lambda path: [])
    snapshot = [member("1101", "g1"), member("1102", "g1"), member("1104", "g2")]
    monkeypatch.setattr(ms, "read_members", lambda path, end: {DAYS[0]: snapshot})


def compressed(monkeypatch, tmp_path: Path) -> None:
    """The fixture's last 22 sessions as three segments (list dates from
    session 240, the pools' 241 of history); K 1 and 2."""

    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (DAYS[240], DAYS[248]),
            "validation": (DAYS[249], DAYS[254]),
            "used": (DAYS[255], DAYS[261]),
        },
    )
    floors = {"exploration": 3, "validation": 2}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(
        tool,
        "HYPOTHESES",
        {k: {**v, "hold": SHORT_HOLDS[k]} for k, v in tool.HYPOTHESES.items()},
    )
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    no_member_table(monkeypatch)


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


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_pools_and_the_cells_are_1604s_and_the_grids(
    copy_db, tmp_path, monkeypatch
):  # noqa: F811
    """AC-3: the rebuilt pools are ``rebuild_day``'s, and each pool's top 5 and
    whole pool (the judged benchmark) are the grid's cells (#1697), same K."""

    no_member_table(monkeypatch)
    monkeypatch.setattr(
        tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (DAYS[240], DAYS[-1])}
    )
    mine = tool.load(copy_db, Path("unused"), "exploration", tmp_path / "raw")
    theirs = portfolio.load_market(
        copy_db, DAYS[0], tmp_path / "raw2", capital_reduction=True
    )
    end = tool.segment_end(mine.panel, "exploration")
    days = tool.rebuild(mine, copy_db, "exploration", end, lambda text: None)
    taiex = [d for d in theirs.panel.sessions if d in theirs.panel.index_close]
    chosen = [at for at in range(240, len(taiex) - 1)]
    session, engine = bb.orm_session(copy_db)
    try:
        rebuilt = [
            bb.slim(bb.rebuild_day(theirs.panel, taiex, at, session)) for at in chosen
        ]
    finally:
        session.close()
        engine.dispose()
    assert [item.day for item in rebuilt] == [item["day"] for item in days]
    for item, ours in zip(rebuilt, days):
        assert [p.instrument_id for p in item.short] == ours["pools"]["short_pool"]
        assert [p.instrument_id for p in item.candidate] == ours["pools"][
            "candidate_pool"
        ]
    # Both pools have names: the comparison below is not of empty curves.
    assert any(d["pools"]["short_pool"] for d in days)
    assert any(d["pools"]["candidate_pool"] for d in days)
    statuses = tool.statuses_of(copy_db)
    groups = tool.simulate_segment(
        mine.market, days, statuses, end, bb.regimes_by_day(mine.panel), ["CC1", "CC3"]
    )
    grid = hg.grid_segment(
        theirs, rebuilt, statuses, end, bb.regimes_by_day(theirs.panel), [],
        "exploration",
    )  # fmt: skip
    for pool, hold in (("short_pool", 5), ("candidate_pool", 10)):
        for key in ("top5", "pool"):
            ours = groups[f"{pool}:{key}"]
            cell = grid[pool][str(hold)][key]
            assert ours["all"] == cell["all"], (pool, key)
            assert ours["list_dates"] == cell["list_dates"]
            assert ours["fills"] == cell["fills"], (pool, key)


def test_the_exploration_writes_the_report_the_ledger_and_not_the_database(
    research_db, tmp_path, capsys
):
    before = digest(research_db)
    out = tmp_path / "out"
    assert explore(research_db, out) == 0
    assert digest(research_db) == before
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    report = read_json(out / "explore.json")
    assert line["sha256"] == ex.file_sha256(out / "explore.json")
    assert report["design"] == "1701" and report["segment"] == "exploration"
    assert report["definitions_sha256"] == tool.definitions_sha256()
    assert report["source_kind"] == "historical_sim"
    part = report["segments"]["exploration"]
    # List dates 240..247: each bought (the next session) in the segment.
    assert part["first_list_date"] == DAYS[240].isoformat()
    assert part["list_dates"] == 8
    groups = part["groups"]
    assert set(groups) == {
        "CC1", "CC2", "CC3", "short_pool:top5", "short_pool:pool",
        "candidate_pool:top5", "candidate_pool:pool",
    }  # fmt: skip
    # K = 2 keeps the list dates whose 2nd session is 248 at the latest: 240..246.
    cc3 = groups["CC3"]
    assert (cc3["list_dates"], cc3["last_session"]) == (7, DAYS[248].isoformat())
    assert set(cc3["all"]) >= {"vs_pool", "vs_baseline", "vs_taiex", "payoff_ratio"}
    assert "vs_pool" not in groups["candidate_pool:pool"]["all"]
    assert "vs_baseline" not in groups["candidate_pool:top5"]["all"]
    assert set(part["verdicts"]) == set(tool.HYPOTHESES)
    for name, verdict in part["verdicts"].items():
        entry = groups[name]
        vs = entry["all"]["vs_pool"]
        assert verdict == ex.explore_judge(
            "exploration", entry["days"], part["has_delisted"],
            {"mean": vs.get("daily_mean"), "t": vs.get("t")}, entry["absolute"], 2.0,
        )  # fmt: skip
    cov = part["coverage"]["2024"]
    assert set(cov) == set(tool.HYPOTHESES)
    assert {"overlap_x2", "overlap_x2_days"} <= set(cov["CC1"])
    assert {"no_taiex_days", "no_group_days"} <= set(cov["CC2"])
    with (out / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert {row["group"] for row in picks} == {
        "CC1", "CC2", "CC3", "short_pool:top5", "candidate_pool:top5",
    }  # fmt: skip
    assert all(row["source_kind"] == "historical_sim" for row in picks)
    ledger = ex.read_ledger(ex.ledger_path(research_db))
    assert [e["hypothesis"] for e in ledger] == list(tool.HYPOTHESES)
    assert all(e["tool"] == "round60_research" for e in ledger)
    text = (out / "explore.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == f"explore.json 的 sha256：`{line['sha256']}`"
    assert "歷史模擬" in text and "3.511" in text and tool.POOL_ORDER in text
    # The exploration runs once per version.
    assert explore(research_db, tmp_path / "again", hypotheses="CC2") == 2
    assert any("runs once" in problem for problem in refused(capsys))
    assert not (tmp_path / "again").exists()


def test_a_met_name_goes_first_in_the_bought_list(research_db, tmp_path, monkeypatch):
    """The fixture's stock 2 rises every session (CC3 met) and is in the
    candidate pool: CC3's list puts it first, the grid's cell does not."""

    market = tool.load(research_db, Path("unused"), "exploration", tmp_path / "raw")
    end = tool.segment_end(market.panel, "exploration")
    days = tool.rebuild(market, research_db, "exploration", end, lambda text: None)
    order = tool.orderings(days)
    moved = 0
    for k, item in enumerate(days):
        met = item["met"]["CC3"]
        assert order["CC3"][k][: len(met)] == [
            i for i in item["pools"]["candidate_pool"] if i in met
        ]
        moved += order["CC3"][k] != order["candidate_pool:top5"][k]
    assert any(2 in item["met"]["CC3"] for item in days)
    assert moved > 0


def test_the_exploration_loads_nothing_after_its_end(research_db, tmp_path):
    market = tool.load(research_db, Path("unused"), "exploration", tmp_path / "raw")
    assert market.panel.sessions[-1] == DAYS[248]
    assert all(d <= DAYS[248] for d in market.panel.index_close)


def test_the_coverage_writes_no_ledger_and_no_return(research_db, tmp_path):
    out = tmp_path / "cov"
    assert explore(research_db, out, "--coverage-only") == 0
    assert not ex.ledger_path(research_db).exists()
    body = read_json(out / "coverage.json")
    part = body["segments"]["exploration"]
    assert "groups" not in part and "verdicts" not in part
    row = part["coverage"]["2024"]["CC3"]
    assert set(row) >= {"days", "mean_pool", "mean_met", "zero_days", "full_days"}
    assert row["days"] == 8
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == (
        f"coverage.json 的 sha256：`{ex.file_sha256(out / 'coverage.json')}`"
    )


@pytest.fixture
def explored(research_db, tmp_path):
    out = tmp_path / "exploration"
    assert explore(research_db, out) == 0
    return research_db, out


def passed_report(out: Path, tmp_path: Path, names=("CC1", "CC3")) -> Path:
    data = read_json(out / "explore.json")
    for name in names:
        data["hypotheses"][name]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_validation_runs_once_and_the_used_only_for_the_passed(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    judge = tool.judge

    def passing(entry, stage, has_delisted, min_t):
        if stage == "validation" and entry is passing.cc3:
            return ex.PASSED
        return judge(entry, stage, has_delisted, min_t)

    original = tool.simulate_segment

    def spy(*args, **kwargs):
        groups = original(*args, **kwargs)
        passing.cc3 = groups.get("CC3")
        return groups

    monkeypatch.setattr(tool, "simulate_segment", spy)
    monkeypatch.setattr(tool, "judge", passing)
    capsys.readouterr()
    v = tmp_path / "v"
    assert validate(db, v, report) == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert set(line["verdicts"]) == {"CC1", "CC3"}
    assert line["verdicts"]["CC3"] == ex.PASSED
    result = read_json(v / "explore.json")
    part = result["segments"]["validation"]
    t = part["groups"]["CC3"]["all"]["vs_baseline"].get("t")
    assert part["attribution"]["CC3"] == tool.attribution(ex.PASSED, t)
    assert part["attribution"]["CC1"] is None
    used = result["segments"]["used"]["groups"]
    assert set(used) == {"CC3", "candidate_pool:top5", "candidate_pool:pool"}
    assert result["segments"]["used"]["verdicts"] == {}
    entries = ex.read_ledger(ex.ledger_path(db))
    validation = [e for e in entries if e["segment"] == "validation"]
    assert [(e["hypothesis"], e["status"]) for e in validation] == [
        ("CC1", "finished"),
        ("CC3", "finished"),
    ]
    text = (v / "explore.md").read_text(encoding="utf-8")
    assert text.splitlines()[0] == f"explore.json 的 sha256：`{line['sha256']}`"
    assert f"探索段報告：{URL}" in text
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
    data["design"] = "1607"
    other = tmp_path / "other.json"
    other.write_text(json.dumps(data), encoding="utf-8")
    assert validate(db, tmp_path / "v2", other) == 2
    assert any("not an exploration report of this tool" in p for p in refused(capsys))
    assert validate(db, tmp_path / "v3", None) == 2
    assert refused(capsys)
    for name in ("v1", "v2", "v3"):
        assert not (tmp_path / name).exists()


def test_the_command_refuses_without_the_member_table(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    argv = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0",
            "--segment", "exploration", "--hypotheses", "CC2"]  # fmt: skip
    assert tool.main(argv) == 2
    assert "member table" in capsys.readouterr().out
    assert not (tmp_path / "o").exists()


def test_the_command_refuses_coverage_with_validation_or_hypotheses(
    copy_db, tmp_path, capsys
):
    base = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    for extra in (
        ["--segment", "validation", "--coverage-only"],
        ["--segment", "exploration", "--coverage-only", "--hypotheses", "CC1"],
    ):
        with pytest.raises(SystemExit) as stop:
            tool.main([*base, *extra])
        assert stop.value.code == 2
        assert "--coverage-only" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_the_registration_is_in_evidence_md():
    text = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    start = text.index("### 第六十輪：CC1～CC3")
    section = text[start : text.index("### 同池比較", start)]
    assert "本輪 3 個、累計 112 個" in section
    assert f"t ≥ {tool.VALIDATION_MIN_T}" in section
    assert tool.POOL_ORDER in section
    for name, spec in tool.HYPOTHESES.items():
        assert name in section and spec["name"] in section
        assert f"K＝{spec['hold']}" in section
    assert "`round60_research`" in text
    assert "第六十輪起累計 112 個，驗證段門檻 t ≥ 3.511" in text
