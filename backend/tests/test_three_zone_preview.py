"""three_zone_preview (#1707, #1695 期 3): the short, trend and swing zones of
#1604's rebuilt pools, 5 names each at most, de-duplicated to the longest hold.

The rules are worked by hand on made-up picks; the outputs on #1604's fixture
database (four stocks over 262 sessions) are frozen by ``DIGESTS``."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import shutil
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_three_zone_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_three_zone_base"] = base
_spec.loader.exec_module(base)
# #1604's fixture database (four stocks over 262 sessions), reused as is.
copy_db = base.copy_db
SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

# round60_research imports hold_grid, which brings same_pool_compare and
# perf_panel bound to this file's portfolio_research, so leave none of those
# behind: a later file would get them bound to an older portfolio_research
# (as test_hold_grid, test_perf_panel, PR #1706).
_OWN = {"same_pool_compare", "perf_panel", "hold_grid"} - set(sys.modules)
lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
r60 = _tool("round60_research")
ms = r60.ms  # the module round60_research reads
tool = _tool("three_zone_preview")
for _name in _OWN:
    sys.modules.pop(_name, None)

DAYS = trading_days(SESSIONS)
FIRST = DAYS[240]  # the pools' 241 sessions of history
ROUND60_SHA256 = "77b512942490bf3df4c1c1ce1fb0f9587d017e1761e1080ee611bdf3046d2a54"


def pick(instrument_id: int, rank: int | None = None) -> bb.Pick:
    return bb.Pick(instrument_id, rank or instrument_id, ("volume",))


def day(short, candidate) -> bb.Day:
    return bb.Day(
        date(2026, 11, 16),
        [pick(i) for i in short],
        [pick(i) for i in candidate],
        {},
        "bull",
    )


def ids(rows, status=None):
    return [r["pick"].instrument_id for r in rows if status in (None, r["status"])]


# --- the zones -------------------------------------------------------------------------


def test_the_zones_are_the_pools_top_5_and_cc3s_order():
    item = day([1, 2, 3, 4, 5, 6], [10, 11, 12, 13, 14, 15, 16])
    lists = tool.zone_lists(item, {13, 16})
    assert [p.instrument_id for p in lists["short"]] == [1, 2, 3, 4, 5]
    assert [p.instrument_id for p in lists["swing"]] == [10, 11, 12, 13, 14]
    # CC3: the names meeting the trend first, then the pool's order; top 5.
    assert [p.instrument_id for p in lists["trend"]] == [13, 16, 10, 11, 12]
    assert [p.instrument_id for p in lists["trend"]] == r60.ordered(
        [p.instrument_id for p in item.candidate], {13, 16}
    )[:5]


def test_a_name_stays_in_the_longest_zone_and_is_not_refilled():
    # short 1..5 (3 also in the candidate pool); candidate 3, 10, 11, 12, 13, 16
    item = day([1, 2, 3, 4, 5, 6], [3, 10, 11, 12, 13, 16])
    lists = tool.zone_lists(item, {13, 16, 3})
    # trend: 3, 13, 16, 10, 11; swing: 3, 10, 11, 12, 13
    zones = tool.dedupe(lists)
    assert ids(zones["swing"], "pick") == [3, 10, 11, 12, 13]
    assert ids(zones["trend"], "pick") == [16]  # 3, 13, 10, 11 are swing's
    assert ids(zones["trend"], "also_meets") == [3, 13, 10, 11]
    assert ids(zones["short"], "pick") == [1, 2, 4, 5]  # 6 does not come in
    assert ids(zones["short"], "also_meets") == [3]
    # The rank is the rank before; the kept zone and the other zones are named.
    row3 = zones["short"][2]
    assert (row3["zone_rank"], row3["kept_zone"]) == (3, "swing")
    kept3 = zones["swing"][0]
    assert kept3["status"] == "pick" and kept3["also"] == ["short", "trend"]
    assert {r["kept_zone"] for r in zones["trend"] if r["status"] == "also_meets"} == {
        "swing"
    }
    # Overlaps before the de-duplication: |shorter ∩ longer| ÷ |shorter|.
    assert tool.overlaps(lists) == {
        "short_trend": 1 / 5,
        "trend_swing": 4 / 5,
        "short_swing": 1 / 5,
    }


def test_a_name_of_short_and_trend_only_stays_in_trend():
    item = day([16, 1], [10, 16])
    zones = tool.dedupe(tool.zone_lists(item, {16}))
    # trend 16, 10; swing 10, 16: both are swing's; 16 also short's.
    assert ids(zones["trend"], "pick") == []
    assert ids(zones["short"], "pick") == [1]
    assert zones["short"][0]["kept_zone"] == "swing"


def test_empty_pools_and_empty_zones():
    item = day([], [])
    lists = tool.zone_lists(item, set())
    zones = tool.dedupe(lists)
    assert all(rows == [] for rows in zones.values())
    assert tool.overlaps(lists) == {
        "short_trend": None,
        "trend_swing": None,
        "short_swing": None,
    }
    panel = lib.Panel([], {}, {}, {}, {}, {})
    picks, counts = tool.day_rows(panel, item, set())
    assert picks == []
    assert counts["short_empty"] and counts["trend_empty"] and counts["swing_empty"]


def test_the_stats_count_the_empty_days_and_skip_them_in_overlaps():
    days = [
        {
            "short_after": 5, "trend_after": 0, "swing_after": 5,
            "short_before": 5, "trend_before": 5, "swing_before": 5,
            "overlap_short_trend": 0.2, "overlap_trend_swing": 0.8,
            "overlap_short_swing": 0.0,
        },
        {
            "short_after": 0, "trend_after": 1, "swing_after": 3,
            "short_before": 0, "trend_before": 3, "swing_before": 3,
            "overlap_short_trend": None, "overlap_trend_swing": 2 / 3,
            "overlap_short_swing": None,
        },
    ]  # fmt: skip
    s = tool.stats(days)
    assert s["zones"]["trend"] == {
        "mean_after": 0.5,
        "mean_before": 4.0,
        "empty_days": 1,
        "under_top_days": 2,
    }
    assert s["zones"]["short"]["empty_days"] == 1
    assert (s["mean_total"], s["max_total"]) == (7.0, 10)
    assert s["overlaps"]["short_trend"] == {
        "adjacent": True,
        "mean": 0.2,
        "days": 1,
        "skipped_days": 1,
    }
    assert s["overlaps"]["trend_swing"]["mean"] == pytest.approx(0.733333, abs=1e-6)
    assert s["overlaps"]["short_swing"]["adjacent"] is False


def test_the_texts_are_the_decisions():
    assert tool.TOP == 5 and tool.TOTAL == 15
    assert tool.ORDER == ("short", "trend", "swing")
    assert [tool.ZONES[z]["hold"] for z in tool.ORDER] == [5, 10, 20]
    assert tool.ZONES["short"]["evidence"] == (
        "短線池照池的名次前 5（#1604 基線 S0，不是登記的假設）：探索段對加權指數 t −4.31"
    )
    assert tool.ZONES["trend"]["evidence"] == "CC3 趨勢延續，前瞻觀察（未通過驗證）"
    assert "驗證段對同池 t 2.15" in tool.ZONES["swing"]["evidence"]
    assert tool.EMPTY == "今天沒有"
    assert tool.FIRST_DAY == date(2026, 11, 14)
    assert tool.ZONES["trend"]["pool"] == "candidate_pool"


# --- definitions and the command --------------------------------------------------------


def test_the_sources_and_the_definitions_are_frozen():
    assert (bb.VERSION, r60.VERSION) == (1, 1)
    assert r60.definitions_sha256() == ROUND60_SHA256 == tool.ROUND60_SHA256
    assert tool.definitions_sha256() == tool.FROZEN_SHA256
    assert tool.source_problems() == []


@pytest.mark.parametrize(
    ("module", "name", "value"),
    [
        ("bb", "VERSION", 2),
        ("r60", "VERSION", 2),
        ("r60", "TREND_SLOPE", 4),
        ("tool", "TOP", 3),
        ("tool", "EMPTY", "沒有"),
        ("tool", "FIRST_DAY", date(2026, 11, 13)),
    ],
)
def test_a_changed_definition_is_refused(monkeypatch, module, name, value):
    monkeypatch.setattr({"bb": bb, "r60": r60, "tool": tool}[module], name, value)
    assert tool.source_problems() != []


def test_the_command_has_no_definition_option(tmp_path, monkeypatch):
    parser = tool._parser()
    flags = {opt for action in parser._actions for opt in action.option_strings}
    assert flags == {"-h", "--help", "--db", "--out", "--min-free-gb"}
    for extra in (["--first", "2026-11-01"], ["--top", "3"], ["--hold", "7"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["--db", "x", "--out", "y", *extra])


def test_the_command_refuses_production_and_a_changed_source(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    argv = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    assert tool.main(argv) == 2
    assert "refused" in json.loads(capsys.readouterr().out)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    monkeypatch.setattr(r60, "VERSION", 2)
    assert tool.main(argv) == 2
    assert "round60_research is version 2" in capsys.readouterr().out
    assert not (tmp_path / "o").exists()


def test_the_command_runs_from_the_frozen_start(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    seen = {}

    def spy(db, out, first=None, command="", progress=None):
        seen.update(first=first, command=command)
        return {
            "list_dates": 0, "first_list_date": None, "last_list_date": None,
            "definitions_sha256": "x", "elapsed_seconds": 0, "peak_memory_gb": None,
        }  # fmt: skip

    monkeypatch.setattr(tool, "run", spy)
    argv = ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    assert tool.main(argv) == 0
    assert seen["first"] is None
    assert seen["command"].startswith("python tools/research/three_zone_preview.py")


# --- on the fixture database --------------------------------------------------------------


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def normalized(out: Path) -> dict[str, str]:
    """The five files without what changes from run to run."""

    tables = json.loads((out / "tables.json").read_text(encoding="utf-8"))
    for key in tool.VOLATILE_KEYS:
        tables.pop(key)
    tables["copy"].pop("mtime")
    summary = [
        line
        for line in (out / "summary.md").read_text(encoding="utf-8").splitlines()
        if not line.startswith(tool.VOLATILE_LINES)
    ]
    texts = {
        "tables.json": json.dumps(tables, ensure_ascii=False, indent=2),
        "summary.md": "\n".join(summary),
    }
    for name in ("picks.csv", "days.csv", "definitions.json"):
        texts[name] = (out / name).read_text(encoding="utf-8")
    return texts


def digests(out: Path) -> dict[str, str]:
    return {
        name: hashlib.sha256(text.encode("utf-8")).hexdigest()
        for name, text in normalized(out).items()
    }


@pytest.fixture(scope="module")
def preview(copy_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("preview") / "out"
    tool.run(copy_db, out, first=FIRST)
    return out


# The preview's outputs on ``copy_db`` from session 240 (written by the commit
# that froze it, #1707): a change of a definition, a text or the format fails
# here and is a new version and a new freeze, not an edit.
DIGESTS = {
    "tables.json": "f8ff729a918d5a89b8609cdf439f0a0e6883e5e647a3566f87194e2b248d01e6",
    "summary.md": "fb853ec1a369989fa69ca0b0f4a46d52e2dd066b8c3956751a4acab3057620d4",
    "picks.csv": "ba71c0134142794da8e2e699beb02643b6de48f0d506b6a32f4e745b9978e928",
    "days.csv": "c260753b4980aef1e37edbbe1cd1a52d1d73d76b9d5608e9baae7b41abb6e706",
    "definitions.json": "473bbb7d9ebb12680c3a45cb7198010904c2950e3b5e480fac3da8b07962e876",
}


def test_the_outputs_are_frozen(preview):
    assert set(tool.FILES) == set(DIGESTS)
    assert digests(preview) == DIGESTS


def test_the_preview_holds_the_rules(preview):
    picks = read_csv(preview / "picks.csv")
    days = read_csv(preview / "days.csv")
    # Every TAIEX session from session 240 to the last, the last included.
    assert [row["list_date"] for row in days] == [d.isoformat() for d in DAYS[240:]]
    chosen = [row for row in picks if row["status"] == "pick"]
    by_day: dict[str, list[dict]] = {}
    for row in chosen:
        by_day.setdefault(row["list_date"], []).append(row)
    for rows in by_day.values():
        assert len(rows) <= 15
        assert len({row["symbol"] for row in rows}) == len(rows)  # no repeat
        for zone in tool.ORDER:
            assert sum(row["zone"] == zone for row in rows) <= 5
    also = [row for row in picks if row["status"] == "also_meets"]
    assert also, "the fixture has names in two zones"
    holds = {zone: tool.ZONES[zone]["hold"] for zone in tool.ORDER}
    for row in also:
        kept = [
            r
            for r in by_day[row["list_date"]]
            if r["symbol"] == row["symbol"] and r["zone"] == row["kept_zone"]
        ]
        assert len(kept) == 1 and holds[row["kept_zone"]] > holds[row["zone"]]
        assert row["zone"] in kept[0]["also_meets"].split("+")
    assert all(row["stop"] == row["target"] == "" for row in picks)
    assert all(row["source_kind"] == "historical_sim" for row in picks)
    assert {row["trend_met"] for row in picks if row["zone"] == "trend"} <= {"是", "否"}
    assert all(
        (row["trend_met"] == "否") == (row["trend_note"] == tool.TREND_NOT_MET)
        for row in picks
    )
    summary = (preview / "summary.md").read_text(encoding="utf-8")
    assert "研究預覽，未經驗證" in summary and tool.STOP_TARGET in summary
    empty = [row for row in days if row["trend_empty"] == "True"]
    assert empty, "the fixture has a day without a trend name"
    assert summary.count("- 今天沒有") == sum(
        row[f"{zone}_empty"] == "True" for row in days for zone in tool.ORDER
    )


def no_member_table(monkeypatch):
    monkeypatch.setattr(ms, "members_problems", lambda path: [])
    member = lambda symbol: ms.Member("TWSE", "99", "g1", "g1", symbol, False)  # noqa: E731
    monkeypatch.setattr(
        ms, "read_members", lambda path, end: {DAYS[0]: [member("1101")]}
    )


def test_the_lists_are_the_source_tools_own(preview, copy_db, tmp_path, monkeypatch):
    """Each zone before the de-duplication is ``backtest_baseline``'s pool top 5
    and ``round60_research.rebuild_one``'s CC3 order, top 5."""

    no_member_table(monkeypatch)
    monkeypatch.setattr(
        r60, "SEGMENTS", {**r60.SEGMENTS, "exploration": (FIRST, DAYS[-1])}
    )
    inputs = r60.load(copy_db, Path("unused"), "exploration", tmp_path / "raw")
    end = r60.segment_end(inputs.panel, "exploration")
    theirs = r60.rebuild(inputs, copy_db, "exploration", end, lambda text: None)
    # round60's list dates stop a session before the last (T+1 in the segment).
    assert [d["day"] for d in theirs] == DAYS[240:-1]
    market = portfolio.load_market(
        copy_db, DAYS[0], tmp_path / "raw2", capital_reduction=True
    )
    taiex = [d for d in market.panel.sessions if d in market.panel.index_close]
    session, engine = bb.orm_session(copy_db)
    try:
        baseline = [
            bb.slim(bb.rebuild_day(market.panel, taiex, at, session))
            for at in range(240, len(taiex))
        ]
    finally:
        session.close()
        engine.dispose()
    symbol = {iid: s for iid, (_e, s, _n) in market.panel.symbols.items()}
    rows = read_csv(preview / "picks.csv")

    def zone(day_, name):
        return [
            row["symbol"]
            for row in rows
            if row["list_date"] == day_.isoformat() and row["zone"] == name
        ]

    trend_names = 0
    for k, item in enumerate(baseline):
        assert zone(item.day, "short") == [
            symbol[p.instrument_id] for p in item.short[:5]
        ]
        assert zone(item.day, "swing") == [
            symbol[p.instrument_id] for p in item.candidate[:5]
        ]
        if k < len(theirs):
            mine = theirs[k]
            assert mine["day"] == item.day
            order = r60.ordered(mine["pools"]["candidate_pool"], mine["met"]["CC3"])
            assert zone(item.day, "trend") == [symbol[i] for i in order[:5]]
            assert [p.instrument_id for p in item.candidate] == mine["pools"][
                "candidate_pool"
            ]
            trend_names += len(mine["met"]["CC3"])
    assert trend_names, "the fixture has names meeting CC3's trend"


def test_more_days_at_the_end_change_no_earlier_list(preview, copy_db, tmp_path):
    cut = DAYS[255]
    short_db = tmp_path / "short.db"
    shutil.copyfile(copy_db, short_db)
    con = sqlite3.connect(short_db)
    for table in ("market_bars", "chip_snapshots"):
        con.execute(f"delete from {table} where trading_date > ?", (cut.isoformat(),))
    con.commit()
    con.close()
    out = tmp_path / "out"
    tool.run(short_db, out, first=FIRST)
    shorter = read_csv(out / "picks.csv")
    full = [
        row
        for row in read_csv(preview / "picks.csv")
        if row["list_date"] <= cut.isoformat()
    ]
    assert shorter == full and shorter
    assert read_csv(out / "days.csv") == [
        row
        for row in read_csv(preview / "days.csv")
        if row["list_date"] <= cut.isoformat()
    ]
