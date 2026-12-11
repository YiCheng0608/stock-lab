"""tools/research/round43_research.py: the registered BD1 (#1413).

The registered numbers (N, K, start, segments, thresholds, the bases, the
maintenance ratios) are asserted as written in docs/spec/evidence.md
第四十三輪：BD1.  p, r(d), m(T), the line, the conditions, the order, the
account and the listed parts are checked on hand-made bars and rows
(made-up numbers, the expected ones worked out in the test); the gate ("each
once") and the reports run on a synthetic copy on a compressed calendar
(``compressed``): the segments and the floors are moved into the fixture's
sessions, everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import sys
import weakref
from array import array
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    ChipSnapshot,
    IngestionRun,
    Instrument,
    MarginList,
    MarginRatioAdjustment,
    MarketBar,
    RawPayload,
)
from worker import margin_ratio as mr

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1413#issuecomment-1"


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("exit_research")
ex = _tool("explore_research")
r10 = _tool("round10_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
tool = _tool("round43_research")
NAMES = ("BD1",)
TWSE, TPEX = tool.SOURCES["TWSE"], tool.SOURCES["TPEx"]
GENERAL, VOLUME, DISPOSAL = "股價波動過度劇烈", "成交量過度異常", "監視第二次處置"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, 39, 40, 41, 42)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bd1 = h["BD1"]
    assert bd1["engine"] == "portfolio" and bd1["rule"] == "daily"
    assert (bd1["top"], bd1["hold"]) == (20, 20)
    assert bd1["start"] == ("date", date(2011, 4, 20))
    assert bd1["short"] == "cash, not filled" and bd1["weight"] == "1/N"
    # F3's own, unchanged: BD1 only swaps condition (a)'s line
    f3 = r10.HYPOTHESES["F3"]
    assert (f3["top"], f3["hold"], f3["keys"]) == (20, 20, (("margin_drop_5", "low"),))
    assert tool.ORDER_KEYS == f3["keys"]


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        43,
        1,
        92,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.458
    assert round(ex.validation_min_t(92), 3) == 3.458
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "61240a41" and tool.DESIGN == "1413"
    assert tool.DECISION.endswith("issues/1406#issuecomment-7529055907")
    assert tool.START == date(2011, 4, 20)
    assert tool.RATIO_TABLE == "margin_ratio_adjustments"
    assert tool.SOURCES == mr.SOURCES
    assert set(tool.GENERAL_REASONS) <= set(mr.REASONS)
    assert set(mr.REASONS) - set(tool.GENERAL_REASONS) == {
        "監視第二次處置", "TDR兌回異常", "監視業務督導會報決議處置增加調整成數",
    }  # fmt: skip
    assert (tool.GENERAL_CAP, tool.TOTAL_CAP, tool.NULL_CUT) == (1, 6, 1)
    assert tool.BASES == {
        "TWSE": ((None, 6),),
        "TPEx": ((None, 5), (date(2014, 11, 3), 6)),
    }
    assert tool.MAINTENANCE == (
        (None, Fraction(12, 10)),
        (date(2015, 5, 4), Fraction(13, 10)),
        (date(2026, 11, 24), Fraction(12, 10)),
    )
    assert (tool.PEAK_WINDOW, tool.MARGIN_DROP_MAX) == (60, -0.10)
    assert tool.PEAK_WINDOW == r10.DRAWDOWN_WINDOW
    assert tool.OPEN_QUARTER == "2026Q4" and tool.STOP_MARK == "O"
    assert tool.CAPITAL_REDUCTION is True
    assert tool.NO_CASH_COST == 1e-12
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "both exchanges in one list" in tool.ORDER
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool._fillable is r33._fillable
    assert {"drawdown_60", "margin_drop_5", "at_most", "drawdown_parts",
            "margin_parts"} <= set(tool.judge.__code__.co_names)  # fmt: skip
    assert "rank_f3" in tool.plan_bd1.__code__.co_names
    assert "universe" in tool.plan_bd1.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate_with_cash" in tool.engines.__code__.co_names
    assert "simulate" in tool.simulate_with_cash.__code__.co_names


def _swap(key: str, value):
    return {"BD1": {**tool.HYPOTHESES["BD1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1413 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.455),
        # 第 2 點: the table, its fields, the time a row is known, the rows in
        # effect (calendar dates), the match and the transfers
        (tool, "RATIO_TABLE", "margin_ratios"),
        (tool, "RATIO_FIELDS", tool.RATIO_FIELDS[:-1]),
        (tool, "SOURCES", {"TWSE": "twse_bfib9u"}),
        (tool, "KNOWN_RULE", "start_date ≤ T"),
        (tool, "ACTIVE_RULE", "sessions, not calendar dates"),
        (tool, "MATCH_RULE", "by the symbol"),
        # 第 4 點: resume_date NULL, the bases, the cut, NULL as 1 成
        (tool, "OPEN_QUARTER", "2026Q3"),
        (tool, "OPEN_RULE", "resume_date NULL is still in effect"),
        (tool, "BASES", {**tool.BASES, "TPEx": ((None, 6),)}),
        (tool, "BASES", {**tool.BASES, "TPEx": ((None, 5), (date(2014, 10, 31), 6))}),
        (tool, "BASES", {**tool.BASES, "TWSE": ((None, 5),)}),
        (tool, "GENERAL_REASONS", tool.GENERAL_REASONS[:-1]),
        (tool, "GENERAL_CAP", 2),
        (tool, "TOTAL_CAP", 5),
        (tool, "NULL_CUT", 2),
        (tool, "CUT_RULE", "the TPEx rows not readable are 0"),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "ratios": "another"}),
        # 第 5 點: m(T), the line, p, −0.10, the condition, the order
        (tool, "MAINTENANCE", tool.MAINTENANCE[:2]),
        (tool, "MAINTENANCE", ((None, Fraction(13, 10)),) + tool.MAINTENANCE[1:]),
        (tool, "MAINTENANCE", (tool.MAINTENANCE[0], (date(2015, 5, 5), Fraction(13, 10)),
                               tool.MAINTENANCE[2])),  # fmt: skip
        (tool, "LINE", "m(p) × r(p) − 1"),
        (tool, "PEAK_WINDOW", 59),
        (tool, "PEAK_RULE", "the first of equal ones"),
        (tool, "MARGIN_DROP_MAX", -0.11),
        (tool, "CONDITION_RULE", "r(p) missing is 60 %"),
        (tool, "ORDER", "by the code"),
        (tool, "ORDER_KEYS", (("margin_drop_5", "high"),)),
        # F3's functions, its list and its tool
        (r10, "VERSION", 2),
        (r10, "DRAWDOWN_WINDOW", 59),
        (r10, "NEAR", 1e-8),
        (r10, "HYPOTHESES", {**r10.HYPOTHESES, "F3": {**r10.HYPOTHESES["F3"], "top": 19}}),
        # 第 2 點: K, N, the weights, the benchmark, an account without cash
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the whole population every other day"),
        (tool, "NO_CASH_RULE", "a buy of cost 0 counts"),
        (tool, "NO_CASH_COST", 0.0),
        (r33, "VERSION", 2),  # _fillable
        (ex, "VERSION", 3),  # the population, the loading, explore_judge
        # 第 7、8 點: the start, the segments, the bar exclusions
        (tool, "START", date(2011, 4, 21)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2011, 4, 21)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "the round's own"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 10 點: the listed parts
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "check": "another check"}),
        (tool, "EXCHANGES", ("TWSE",)),
        (tool, "CLASSES", tool.CLASSES[:-1]),
        (tool, "STOP_MARK", "X"),
        (r37, "VERSION", 4),  # reduction_summary's tool
        # common
        (tool, "MIN_LOTS", 500),
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "from 2007"),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "MIN_T", 1.96),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 93),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # evidence.md 開頭「還原」
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the raw prices"),
        (pr, "REDUCTION_FIELDS", (("停止買賣前收盤價格",), ("恢復買賣參考價",))),
        (pr, "REDUCTION_RULE", "the close before ÷ the reference"),
        (pr, "REDUCTION_REASONS", ("capital_reduction",)),
        (pr, "REDUCTION_TABLE", "halts"),
    ):  # fmt: skip
        if name == "EXCLUSIONS_PATH":
            other_exclusions.write_bytes(research.EXCLUSIONS_PATH.read_bytes() + b"\n")
        try:
            with monkeypatch.context() as m:
                m.setattr(module, name, value)
                assert tool.definitions_sha256() != before, (module.__name__, name)
        finally:
            other_exclusions.unlink(missing_ok=True)
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--coverage-only",
        "--hypotheses", "--exploration-report", "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master bdae2945 (#1413's start): test_round42_research's
# FROZEN with round42_research 第 2 版's own.  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BD1 reads round10 (F3), round33
# (_fillable), round37 (reduction_summary) and explore_research (the loading,
# the population).
FROZEN = {
    "explore_research": (2, "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"),
    "trade_research": (1, "80329d4669123683783a2153a132931fe90eecfbbe8fbfa382cfed345d8cfbfb"),
    "mainstream_research": (1, "5e776480b0fa7d023c9f217671c856ac81ea8d4115d7ff94aac7446a263371f2"),
    "round4_research": (1, "2fa7f1826fc1b1b962eb63b45b6a238122d74fd4912e0a14c8eed0a0cf63aa56"),
    "round5_research": (1, "a3409f1b9dd24a8e32c04148f5d1e36a5e8282e96df975bd0b36a21101993d75"),
    "round6_research": (1, "b8e1eb89a20b9ea97db4d6ba38a1461d5ff5bf05b26eb9619c353db7020ac51e"),
    "round7_research": (1, "180c21a4307b5cfd16db0b246478f5da3406a9779b0956dfc13cb32dc0cd47d7"),
    "round8_research": (1, "cd00cd2d201893370ec706168af5a30cb8e1e684c47ba30fc91356447876d757"),
    "round9_research": (1, "1a79970f76ed6e92884000623ab38e61eae3f201ff10a457d5dead96b5858680"),
    "round10_research": (1, "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9"),
    "round11_research": (1, "5c326147823f78ca203db3b127b6369a63305e3b62839479bf39f2ac161b67bb"),
    "round12_research": (1, "12f24befd44c279118ade14460c722f968849a00c48a27b4def7690ca3f0954f"),
    "round13_research": (1, "cb2415931db08b31d37318b164056bd30c35c9ff53b6d01627c54c7bab88bc21"),
    "round14_research": (1, "3c8cf489dd99778e71d29215b1bd7e8b8d63607c902500c9e9ac122bbe0a0044"),
    "round15_research": (1, "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e"),
    "round16_research": (1, "28c4651b1574b8ecc3cd60757c067322532c3ddf62d27291c6e5579ac4016edc"),
    "round17_research": (1, "505666ec2537fdb6b77086ce6b633bd6b58b4a61de8b7aa5f6213ef18d4c95df"),
    "round18_research": (1, "5e840aa8361f40ae87e783caa907b86ea5daafbd02c741e5aeb50df8a25adc73"),
    "round19_research": (1, "f54483a3ad84d6a3d97215bdfb64834c8b94d175effab458795a49ff3def233e"),
    "round20_research": (1, "c0274f4166204624fe02a090adaf95d81688c869049bc362620cfca04436f854"),
    "round21_research": (1, "2c8d393563383ff5bc4376e0fdb7ebbc4df435074c4cf4c7b9fadf48a5984220"),
    "round22_research": (1, "c678bfcb6acb7f1b72470ffeea3f14afe9b254359db508357346180d0fdfdb47"),
    "round23_research": (1, "0aa26f8290aded954b67122053228285d0b8cb9ea5ebb321211d44caadf835c2"),
    "round24_research": (1, "c14a6fdbbde1674ec23b7ad7a0a3a0066bbd30a1405225f927d6d94887f04b64"),
    "round25_research": (1, "c3ce6509ee7f35c3173a8b112373b13697a2cea5ddac893bcab2a2d9d58c8f6b"),
    "round26_research": (1, "8501bf1b8127c7ab6eaf8fecb977f62fd2ca069ffbd59dd2ac2f47b2c11d3319"),
    "round28_al1_research": (1, "a34ed3093b2572b2923531d92c27eb743a1a20ed855517b4ab4232828fa3190c"),
    "round28_al2_research": (1, "70bad8634aaaa307abf022b3ffed0e3c4db825f995ee40d3115183f4b5209e80"),
    "round29_research": (1, "20c7b0062e703caf16de672fc8a294419e5164e0ac263defcca54d0c8a2ccb75"),
    "round30_research": (1, "fd3833bfcd1104e2dda9c60197c78b510b0ac3eff7e671a6b3875df20b664140"),
    "round32_research": (1, "cf612911b4ffde1fbe3d93473af640989cf946a4007ed479a0a1a20f98c37eef"),
    "round33_research": (1, "465a197ea5921642d667c9040f4bf3f38ae06fb2a6ab94ca44839859db9bd644"),
    "round34_research": (1, "737845ea9d23531bc11c7e72caf45e717fb8a766c4d37af2c637522764cab90c"),
    "round37_research": (3, "c9a76aa0268158bb8aa27a1efcb995976893e74927b8c5ec601ff6dbd3a2c1d2"),
    "round39_research": (1, "e8220349c0ef41c074ce6e6acb32e94a6d0bd7c1edf53b7aaefe85bdf6b66f79"),
    "round40_research": (1, "820f57e4a3538a2e29e84d8bcaad16df48c5e046dd8925491fc9c83d11e7de79"),
    "round41_research": (1, "8a47f430aca0c639ef21edfbc013245e7e7813bb813d7b5249fa5b9cb8ed639d"),
    "round42_research": (2, "c777acde6906ff02f85db4f172e244a5bf5ce93710f0329e6482556c1055b51b"),
    "model_research": (1, "8491925d223f5c1f5fcf997c07b6605964033fdebb97b7ce22c75417264270b2"),
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


def unfrozen(folder: Path, frozen, own: str, own_round: int) -> list[str]:
    """The research entries in ``folder`` that break FROZEN: a frozen one
    gone, or one not frozen whose ``ROUND`` is not above ``own_round``
    (#1264 決定 7412127167)."""

    entries = {
        path.stem: path.read_text(encoding="utf-8")
        for path in folder.glob("*_research.py")
        if "def definitions_sha256" in path.read_text(encoding="utf-8")
    }
    found = set(entries) - {own}
    problems = [f"{name} is gone" for name in sorted(set(frozen) - found)]
    for name in sorted(found - set(frozen)):
        match = re.search(r"^ROUND = (\d+)", entries[name], re.MULTILINE)
        if match is None or int(match.group(1)) <= own_round:
            problems.append(f"{name} is not frozen")
    return problems


def test_every_other_research_tool_is_frozen():
    folder = ROOT / "tools" / "research"
    assert unfrozen(folder, FROZEN, "round43_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round10_research", "round33_research", "round37_research"],
)
def test_the_tools_bd1_reads_are_the_ledgers(name):
    """AC-1: the hashes BD1 reads are the ones in the public ledger."""

    entries = json.loads(
        (ROOT / "tools" / "research" / "explore_ledger.json").read_text(
            encoding="utf-8"
        )
    )["entries"]
    module = sys.modules.get(name) or _tool(name)
    found = {
        e["definitions_sha256"]
        for e in entries
        if e.get("tool", "explore_research") == name
        and e.get("version") == module.VERSION
    }
    assert found == {module.definitions_sha256()}


RANKING_KEY_SHA256 = "65054614e007a2baa499baa6253d01e411b9b6f7b24d2acc0d50107d000291e0"


def test_the_ranking_key_is_unchanged():
    import ast

    path = ROOT / "tools" / "research" / "portfolio_research.py"
    source_text = path.read_text(encoding="utf-8")
    node = next(
        n
        for n in ast.parse(source_text).body
        if isinstance(n, ast.FunctionDef) and n.name == "ranking_key"
    )
    source = ast.get_source_segment(source_text, node)
    assert hashlib.sha256(source.encode("utf-8")).hexdigest() == RANKING_KEY_SHA256


def test_the_docs_tool_section_says_what_the_code_judges():
    """The degenerate cases, notes and limits in the tool section are the
    code's own strings, and coverage.md／summary.md print the same (PR #913
    review)."""

    doc = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    section = doc.split("**第四十三輪 BD1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.458 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round43_research.py" in section
    assert "本輪 1 個、累計 92 個" in section
    rules = doc.split("#### 第四十三輪實作釋義", 1)[1].split("## 隔夜美股條件研究", 1)[
        0
    ]
    assert "**子帳戶沒有現金的那一天不買**" in rules and "#1411" in rules


# --- hand-made bars and rows ------------------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2016, 1, 4), 200)


def series(iid: int, closes, margins=None, sessions=SESSIONS, first=0):
    """One instrument's bars on ``sessions[first:]``, adjusted closes only."""

    item = lib.Series(iid)
    item.suspended.append(0)
    for k, close in enumerate(closes):
        day = sessions[first + k]
        item.position[day] = k
        item.dates.append(day)
        item.session.append(first + k)
        for name in ("open", "high", "low", "close"):
            getattr(item, name).append(close)
        item.volume.append(2_000_000.0)
        item.scale.append(1.0)
        item.suspended.append(0)
    if margins is not None:
        item.chips = {"margin_balance": array("d", margins)}
    return item


def adj(rid, iid, start, resume=None, cut=None, reason=GENERAL, source=TWSE,
        readable=True, seen=None, exchange=None, ended=None):  # fmt: skip
    """A ``margin_ratio_adjustments`` row as ``ratios_of`` reads it."""

    if source == TWSE:
        detail = {"seen": seen if seen is not None else {"2016Q1": {"listings": []}}}
        reasons = [reason]
    else:
        detail = {"ended_list_date": ended}
        reasons = [reason] if reason else []
    return (rid, source, exchange or ("TWSE" if source == TWSE else "TPEx"), iid,
            start, resume, cut, json.dumps(reasons, ensure_ascii=False), readable,
            json.dumps(detail))  # fmt: skip


def ratios(*rows, exchanges=None):
    exchanges = exchanges or {}
    default = {r[3]: r[2] for r in rows if r[3] is not None}
    return tool.ratios_of(iter(rows), {**default, **exchanges})


def ctx_of(ratios_=None, symbols=None, stops=None, quote=None, sessions=SESSIONS):
    panel = SimpleNamespace(sessions=sessions, symbols=symbols or {}, index_close={},
                            series={})  # fmt: skip
    return SimpleNamespace(
        panel=panel, ratios=ratios_ or tool.Ratios(), stops=stops or tool.Stops(),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        seconds=Counter(), prefix={}, cache={},
    )  # fmt: skip


def r_on(rows_, iid, exchange, day, **kw):
    ctx = ctx_of(ratios(*rows_, **kw))
    return tool.ratio_on(ctx, iid, exchange, day)


def test_p_is_the_highest_close_of_the_60_the_latest_of_equal_ones():
    closes = [50.0] * 60
    closes[10] = closes[30] = 90.0  # equal: the later one
    closes[59] = 60.0
    item = series(1, closes)
    assert tool.peak(item, 59) == 30
    closes[45] = 90.0
    assert tool.peak(series(1, closes), 59) == 45
    closes[45] = 89.99
    assert tool.peak(series(1, closes), 59) == 30
    # the window is the 60 bars to at: a higher close before it is not p
    longer = [200.0] + closes
    assert tool.peak(series(1, longer), 60) == 31


def test_r_is_taken_on_p_not_on_t():
    """第 3 點: a cut starting after p and in effect on T leaves r(p) at 60 %."""

    closes = [100.0] * 30 + [70.0] * 30  # p is bar 29
    margins = [1000.0] * 55 + [800.0] * 5
    item = series(1, closes, margins)
    p_day, t_day = SESSIONS[29], SESSIONS[59]
    ctx = ctx_of(
        ratios(adj(1, 1, SESSIONS[40], cut=1)), symbols={1: ("TWSE", "S1", "")}
    )
    judged = tool.judge(ctx, item, 59, t_day, "TWSE")
    assert judged.peak_day == p_day
    assert judged.on.ratio == Fraction(6, 10) and judged.on.rows == ()
    assert judged.line == Fraction(-22, 100) and judged.ok  # 2016: m 1.3
    # on T itself the cut is in effect (r would be 50 %)
    assert tool.ratio_on(ctx, 1, "TWSE", t_day).ratio == Fraction(5, 10)


def test_the_twse_cut_by_hand():
    """第 2 點: the three general reasons together at most 1 成, the others
    added, at most 6 成; financing_cut NULL is 1 成 (第 4 點)."""

    d = date(2016, 3, 1)
    start = date(2016, 2, 1)
    rows_ = [adj(1, 1, start, cut=1, reason=GENERAL),
             adj(2, 1, start, cut=1, reason=VOLUME),
             adj(3, 1, start, cut=None, reason="股權過度集中")]  # fmt: skip
    on = r_on(rows_, 1, "TWSE", d)
    assert (on.cut, on.ratio, on.null_rows) == (1, Fraction(5, 10), (3,))
    on = r_on([*rows_, adj(4, 1, start, cut=None, reason="TDR兌回異常")], 1, "TWSE", d)
    assert (on.cut, on.ratio) == (2, Fraction(4, 10))
    on = r_on([*rows_, adj(4, 1, start, cut=6, reason=DISPOSAL)], 1, "TWSE", d)
    assert (on.cut, on.ratio) == (6, Fraction(0))  # 1 + 6, at most 6
    on = r_on([adj(1, 1, start, cut=None, reason=GENERAL)], 1, "TWSE", d)
    assert (on.cut, on.ratio, on.null_rows) == (1, Fraction(5, 10), (1,))
    # no row in effect: 0
    assert r_on([], 1, "TWSE", d).ratio == Fraction(6, 10)


def test_the_tpex_base_and_the_missing_cut():
    """上櫃: 2014-10-31 base 5 成, 2014-11-03 6 成; a row not readable or with
    financing_cut NULL makes r missing, and the member not eligible."""

    assert r_on([], 2, "TPEx", date(2014, 10, 31)).ratio == Fraction(5, 10)
    assert r_on([], 2, "TPEx", date(2014, 11, 3)).ratio == Fraction(6, 10)
    start = date(2016, 2, 1)
    on = r_on(
        [adj(1, 2, start, cut=2, source=TPEX, reason="A")], 2, "TPEx", date(2016, 3, 1)
    )
    assert (on.cut, on.ratio) == (2, Fraction(4, 10))
    for row in (adj(1, 2, start, cut=None, source=TPEX),
                adj(1, 2, start, cut=1, source=TPEX, readable=False)):  # fmt: skip
        on = r_on([row], 2, "TPEx", date(2016, 3, 1))
        assert on.ratio is None and on.cut is None
    # the member: drawdown −0.40, margin −0.20, would qualify on any line
    item = series(2, [100.0] * 59 + [60.0], [1000.0] * 55 + [800.0] * 5)
    ctx = ctx_of(ratios(adj(1, 2, SESSIONS[0], cut=None, source=TPEX)))
    judged = tool.judge(ctx, item, 59, SESSIONS[59], "TPEx")
    assert judged.on.ratio is None and judged.line is None and not judged.ok


def test_the_start_date_is_in_effect_the_resume_date_is_not():
    rows_ = [adj(1, 1, date(2016, 3, 1), resume=date(2016, 3, 10), cut=1)]
    assert r_on(rows_, 1, "TWSE", date(2016, 2, 29)).cut == 0
    assert r_on(rows_, 1, "TWSE", date(2016, 3, 1)).cut == 1
    assert r_on(rows_, 1, "TWSE", date(2016, 3, 9)).cut == 1
    assert r_on(rows_, 1, "TWSE", date(2016, 3, 10)).cut == 0


def test_a_twse_row_without_a_resume_date():
    """第 4 點: last seen in 2026Q4, still in effect; earlier, in effect to
    that quarter's last day (included), not the day after."""

    open_ = adj(1, 1, date(2016, 3, 1), cut=1, seen={"2016Q1": {}, "2026Q4": {}})
    ended = adj(2, 3, date(2016, 3, 1), cut=1, seen={"2016Q1": {}, "2016Q2": {}})
    found = ratios(open_, ended)
    assert (found.read["twse_open"], found.read["twse_ended"]) == (1, 1)
    assert r_on([open_], 1, "TWSE", date(2026, 11, 13)).cut == 1
    assert r_on([ended], 3, "TWSE", date(2016, 6, 30)).cut == 1
    assert r_on([ended], 3, "TWSE", date(2016, 7, 1)).cut == 0
    assert tool.quarter_end("2016Q1") == date(2016, 3, 31)
    assert tool.quarter_end("2016Q4") == date(2016, 12, 31)


def test_a_tpex_row_without_a_resume_date():
    open_ = adj(1, 2, date(2016, 3, 1), cut=1, source=TPEX, ended=None)
    ended = adj(2, 4, date(2016, 3, 1), cut=1, source=TPEX, ended="2016-05-02")
    assert r_on([open_], 2, "TPEx", date(2026, 11, 13)).cut == 1
    assert r_on([ended], 4, "TPEx", date(2016, 5, 2)).cut == 1
    assert r_on([ended], 4, "TPEx", date(2016, 5, 3)).cut == 0


def test_rows_not_used():
    """start_date NULL, instrument_id NULL and another exchange's rows
    (a transferred stock reads only its new instrument's rows)."""

    d = date(2016, 3, 1)
    rows_ = [adj(1, 1, None, cut=1), adj(2, None, date(2016, 2, 1), cut=1),
             adj(3, 1, date(2016, 2, 1), cut=1, source=TPEX, exchange="TPEx")]  # fmt: skip
    found = ratios(*rows_, exchanges={1: "TWSE"})
    assert (found.read["no_start"], found.read["no_instrument"],
            found.read["other_exchange"]) == (1, 1, 1)  # fmt: skip
    assert found.rows == {}
    ctx = ctx_of(found)
    assert tool.ratio_on(ctx, 1, "TWSE", d).ratio == Fraction(6, 10)


def test_r_at_most_0_is_not_eligible():
    """TWSE cut 6 成 (r 0), TPEx cut 5 成 on the 5 成 base (r 0): not eligible
    whatever the drop."""

    closes, margins = [100.0] * 59 + [10.0], [1000.0] * 55 + [100.0] * 5
    item = series(1, closes, margins)
    ctx = ctx_of(ratios(adj(1, 1, SESSIONS[0], cut=6, reason=DISPOSAL)))
    judged = tool.judge(ctx, item, 59, SESSIONS[59], "TWSE")
    assert judged.on.ratio == 0 and judged.line is None and not judged.ok
    sessions = weekdays(date(2014, 6, 2), 60)  # p before 2014-11-03
    item = series(2, closes, margins, sessions=sessions)
    ctx = ctx_of(ratios(adj(1, 2, sessions[0], cut=5, source=TPEX, reason="D")))
    judged = tool.judge(ctx, item, 59, sessions[59], "TPEx")
    assert judged.on.ratio == 0 and judged.line is None and not judged.ok


def test_m_by_the_date_of_t_and_the_lines_of_the_registration():
    """第 5 點's table and its examples."""

    assert tool.maintenance(date(2015, 4, 30)) == Fraction(12, 10)
    assert tool.maintenance(date(2015, 5, 3)) == Fraction(12, 10)
    assert tool.maintenance(date(2015, 5, 4)) == Fraction(13, 10)
    assert tool.maintenance(date(2026, 11, 23)) == Fraction(13, 10)
    assert tool.maintenance(date(2026, 11, 24)) == Fraction(12, 10)
    assert tool.maintenance(date(2011, 4, 20)) == Fraction(12, 10)
    line = tool.line_60
    m130, m120 = Fraction(13, 10), Fraction(12, 10)
    assert line(m130, Fraction(6, 10)) == Fraction(-22, 100)
    assert line(m120, Fraction(6, 10)) == Fraction(-28, 100)
    assert line(m130, Fraction(5, 10)) == Fraction(-35, 100)
    assert line(m120, Fraction(5, 10)) == Fraction(-40, 100)
    assert line(m130, Fraction(4, 10)) == Fraction(-48, 100)
    # the same r on T = 2015-04-30 and 2015-05-04: a deeper line before
    sessions = weekdays(date(2015, 1, 26), 80)
    at = sessions.index(date(2015, 4, 30))
    item = series(1, [100.0] * (at - 59) + [100.0] * 59 + [75.0],
                  [1000.0] * (at - 4) + [800.0] * 5, sessions=sessions)  # fmt: skip
    ctx = ctx_of()
    early = tool.judge(ctx, item, at, sessions[at], "TWSE")
    assert early.line == Fraction(-28, 100) and not early.ok  # −0.25 > −0.28
    at2 = sessions.index(date(2015, 5, 4))
    item2 = series(2, [100.0] * (at2 - 59) + [100.0] * 59 + [75.0],
                   [1000.0] * (at2 - 4) + [800.0] * 5, sessions=sessions)  # fmt: skip
    later = tool.judge(ctx, item2, at2, sessions[at2], "TWSE")
    assert later.line == Fraction(-22, 100) and later.ok


def test_the_conditions_on_the_line_and_on_minus_0_10():
    """at_most: drawdown_60 exactly line_60 and margin_drop_5 exactly −0.10
    qualify; a cent over does not; a missing value does not."""

    margins = [1000.0] * 55 + [900.0] * 5  # −0.10 exactly
    ctx = ctx_of()
    exact = series(1, [100.0] * 59 + [78.0], margins)  # −0.22 on m 1.3, r 0.6
    assert tool.judge(ctx, exact, 59, SESSIONS[59], "TWSE").ok
    above = series(2, [100.0] * 59 + [78.01], margins)
    assert not tool.judge(ctx, above, 59, SESSIONS[59], "TWSE").ok
    less = series(3, [100.0] * 59 + [78.0], [1000.0] * 55 + [900.01] * 5)
    assert not tool.judge(ctx, less, 59, SESSIONS[59], "TWSE").ok
    no_margin = series(4, [100.0] * 59 + [50.0])
    judged = tool.judge(ctx, no_margin, 59, SESSIONS[59], "TWSE")
    assert judged.margin is None and judged.on is None and not judged.ok
    short = series(5, [100.0] * 58 + [50.0], [1000.0] * 54 + [500.0] * 5)
    judged = tool.judge(ctx, short, 58, SESSIONS[58], "TWSE")
    assert judged.drawdown is None and not judged.ok


def members_of(items):
    return [(item, len(item.dates) - 1) for item in items]


def plan(monkeypatch, items, ctx, first=60, last=60):
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of(items))
    return tool.plan_bd1(ctx, tool.HYPOTHESES["BD1"], first, last)


def crash(iid, drop=0.30, margin=-0.20):
    return series(iid, [100.0] * 59 + [100.0 * (1 - drop)],
                  [1000.0] * 55 + [1000.0 * (1 + margin)] * 5)  # fmt: skip


def test_the_list_by_hand(monkeypatch):
    """第 2 點: margin_drop_5 small first, ties by the hash, the first 20 of
    25; a name not bought is not replaced; the population is all of T's
    members."""

    drops = [-0.11 - 0.01 * (i % 12) for i in range(1, 26)]
    items = [crash(i, margin=drops[i - 1]) for i in range(1, 26)]
    items.append(crash(26, drop=0.10))  # above the line: not eligible
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"S{i}", "") for i in range(1, 27)}
    locked = {(3, 60)}

    def quote(i, s):
        return pr.Quote(10.0, 10.0, True, locked_up=(i, s) in locked)

    ctx = ctx_of(symbols=symbols, quote=quote)
    planned = plan(monkeypatch, items, ctx)
    day = SESSIONS[59]
    balance = {i: items[i - 1].chips["margin_balance"][59] for i in range(1, 26)}
    expected = sorted(
        range(1, 26), key=lambda i: (balance[i] / 1000 - 1, pr.tie_break(day, i))
    )
    assert planned.picks == {60: expected[:20]}
    assert planned.population == {60: list(range(1, 27))}
    assert planned.rows[0]["eligible"] == 25 and planned.rows[0]["rank"] == 1
    # ties: equal margin_drop_5 in hash order
    tied = [i for i in expected if balance[i] == balance[2]]
    assert tied == sorted(tied, key=lambda i: pr.tie_break(day, i)) and len(tied) > 1
    # a name locked up is not bought nor replaced; 19 filled
    assert planned.filled == {60: 20 - (3 in expected[:20])}
    year = planned.hits["2016"]
    assert sum(c["bd1"] for c in year.values()) == 25
    assert sum(c["f3"] for c in year.values()) == 25  # 26 is −0.10 on F3's −0.22


def test_fewer_than_20_leave_cash_and_a_day_without_a_list(monkeypatch):
    items = [crash(1), crash(2, drop=0.05)]
    ctx = ctx_of(symbols={1: ("TWSE", "S1", ""), 2: ("TWSE", "S2", "")})
    planned = plan(monkeypatch, items, ctx)
    assert planned.picks == {60: [1]}
    planned = plan(monkeypatch, [crash(2, drop=0.05)], ctx)
    assert planned.picks == {} and planned.apart["no_list"] == 1
    assert planned.population == {60: [2]}  # the population every signal date


def quote_of(prices, locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_account_by_hand():
    """第 2 點: each name 1/20 of T's account (1/20 of the cash); one not
    bought skipped, not replaced; held 20 sessions; T's account is the one
    of T (two signal dates 20 sessions apart use the same account); the
    population on the same account, 1/n each."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 80)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 21: [4]},
                              population={1: [1, 2, 3, 4], 21: [1, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "BD1", planned, 1, 79
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 20 / 20)  # 1/N of the account
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert first.account == second.account  # session 21 is session 1's account
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)
    assert mine.equity[1] == pytest.approx(mine.equity[0])  # no list: cash
    assert "no_cash" not in mine.counts


def no_cash_case(monkeypatch):
    """Session 1's account buys 20 names (all its cash) that have no bar on
    their 20th session (20) nor on 21, sold at 22's open; session 21 is the
    same account, its cash is 0 when it would buy name 21 (and the
    population names 21 and 22)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    names = list(range(1, 21))
    prices = {
        (i, s): (10.0, 10.0 + 0.01 * s) for i in range(1, 23) for s in range(0, 200)
    }
    for i in names:
        del prices[(i, 20)], prices[(i, 21)]
    planned = tool.Plan(
        picks={1: names, 21: [21], 60: [21]},
        population={1: names, 21: [21, 22], 60: [21, 22]},
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bd1", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), ratios=tool.Ratios(),
    )  # fmt: skip
    return ctx, planned


def test_an_account_without_cash_does_not_buy(monkeypatch):
    """#1413 (第四十三輪實作釋義, as #1411): T's account with no cash (its
    earlier positions due but unsold) buys nothing that day; listed as
    no_cash, not in the buys, the win rate or the unsold share; the equity
    is the engine's."""

    ctx, planned = no_cash_case(monkeypatch)
    # the engine alone builds positions of cost 0 (a float's residue, below
    # NO_CASH_COST) on session 21
    old = pr.simulate(planned.picks, ctx.quote, 1, 199, 20, 20)
    costs = [p.cost for p in old.positions if p.bought == 21]
    assert len(costs) == 1 and abs(costs[0]) < tool.NO_CASH_COST
    old_population = pr.simulate(planned.population, ctx.quote, 1, 199, 20, None)
    costs = [p.cost for p in old_population.positions if p.bought == 21]
    assert len(costs) == 2 and all(abs(c) < tool.NO_CASH_COST for c in costs)
    result = tool.run_portfolio(ctx, Path("unused"), "BD1", "exploration")
    mine = result["counts"]["BD1"]
    assert (mine["bought"], mine["no_cash"], mine["no_cash_days"]) == (21, 1, 1)
    population = result["counts"][tool.POPULATION]
    assert (population["bought"], population["no_cash"],
            population["no_cash_days"]) == (22, 2, 1)  # fmt: skip
    assert [p.bought for p in result["_positions"]].count(21) == 0
    assert all(p.cost > 0 for p in result["_positions"])
    assert result["win"]["bought"] == 21
    assert result["_equity"] == (old.equity, old_population.equity)
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    line = "：BD1 1 檔次（1 個訊號日）、母體 2 檔次（1 個訊號日）"
    assert (
        f"子帳戶沒有現金不買（第四十三輪實作釋義，不算進買進、勝率與期末未賣）{line}。"
        in summary
    )
    overview = tool.overview_markdown(
        {"segment": "exploration", "round": 43, "round_size": 1, "cumulative": 92,
         "definitions_sha256": "0" * 64, "hypotheses": {"BD1": tool._row(result)},
         "command": "x", "copy": {"latest": "x", "alembic": "x"},
         "min_t": tool.MIN_T, "read_until": "2016-12-30"},
        "0" * 64,
    )  # fmt: skip
    assert (
        f"- 子帳戶沒有現金不買（第四十三輪實作釋義，不算進買進、勝率與期末未賣）{line}"
        in overview
    )


def test_the_limits_by_date():
    """#922: ±7 % to 2015-05-29, ±10 % from 2015-06-01 (the engine's)."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2011, 4, 21)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)
    assert {"LIMIT_BEFORE_WIDENING", "LIMIT_WIDENED_ON", "LIMIT"} <= set(
        tool.definitions.__code__.co_names
    )


def test_the_exploration_loads_nothing_after_its_end(monkeypatch, tmp_path):
    ends = []

    def spy(db, start, end, raw_dir):
        ends.append((start, end))
        raise RuntimeError("stop")

    monkeypatch.setattr(tool, "load", spy)
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BD1"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_start_and_a_signal_in_the_segment_of_ts_next_session():
    """第 7 點: the first signal date is 2011-04-20, nothing bought before;
    實作釋義: the exploration's last signal date is the session before
    2019-12-31, 2019-12-31 is the validation's first."""

    days = weekdays(date(2011, 3, 1), 40)
    first, _last = tool.segment_window(days, "exploration")
    assert days[first - 1] == date(2011, 4, 20)
    days = weekdays(date(2019, 6, 3), 200, skip={date(2020, 1, 1)})
    _first, last = tool.segment_window(days, "exploration")
    assert days[last - 1] == date(2019, 12, 30) and days[last] == date(2019, 12, 31)
    first, _last = tool.segment_window(days, "validation")
    assert days[first - 1] == date(2019, 12, 31)


def test_the_validations_first_p_reads_a_row_before_the_segment():
    """實作釋義「段的邊界」: T = 2019-12-31 (the validation's first signal
    date) with p in 2019 reads a row that started in 2019."""

    sessions = weekdays(date(2019, 9, 2), 100, skip={date(2020, 1, 1)})
    at = sessions.index(date(2019, 12, 31))
    closes = [80.0] * (at - 59) + [80.0] * 10 + [100.0] + [70.0] * 49
    item = series(1, closes, [1000.0] * (at - 4) + [800.0] * 5, sessions=sessions)
    p_day = sessions[at - 49]
    assert p_day.year == 2019
    ctx = ctx_of(ratios(adj(1, 1, p_day - timedelta(days=3), date(2020, 6, 1), cut=1)))
    judged = tool.judge(ctx, item, at, sessions[at], "TWSE")
    assert judged.peak_day == p_day and judged.on.ratio == Fraction(5, 10)
    assert judged.line == Fraction(-35, 100) and not judged.ok  # −0.30


# --- 第 4 點's check --------------------------------------------------------------


def test_the_check_by_hand():
    """Consistent, inconsistent, not comparable (a blank 累計, no listing on
    or before p)."""

    def listing(number, cumulative, resume=None):
        return [number, None, None, resume, cumulative, None]

    p = date(2016, 3, 1)
    start = date(2016, 2, 1)

    def checked(seen, other=None):
        rows_ = [adj(1, 1, start, cut=None, seen=seen)]
        if other:
            rows_.append(other)
        ctx = ctx_of(ratios(*rows_))
        on = tool.ratio_on(ctx, 1, "TWSE", p)
        return tool.check_one(ctx, 1, p, on)

    assert checked({"2016Q1": {"listings": [listing(5, 1)]}})["result"] == "consistent"
    assert (
        checked({"2016Q1": {"listings": [listing(5, 2)]}})["result"] == "inconsistent"
    )
    assert checked({"2016Q1": {"listings": [listing(5, None)]}})["result"] == "blank"
    # the only listing is dated after p: another row in it starts later
    later = adj(2, 1, date(2016, 3, 5), cut=1, reason=VOLUME,
                seen={"2016Q1": {"listings": [listing(6, 1)]}})  # fmt: skip
    found = checked({"2016Q1": {"listings": [listing(6, 1)]}}, later)
    assert found["result"] == "no_listing"
    assert checked({})["result"] == "no_listing"
    # the last listing dated on or before p: 6 (start of row 2 on 02-10) over 5
    two = adj(2, 1, date(2016, 2, 10), cut=6, reason=DISPOSAL,
              seen={"2016Q1": {"listings": [listing(6, 6)]}})  # fmt: skip
    found = checked({"2016Q1": {"listings": [listing(5, 1), listing(6, 6)]}}, two)
    assert (found["result"], found["number"], found["cumulative"], found["cut"]) == (
        "consistent", 6, 6, 6,
    )  # fmt: skip
    # an end with 累計 blank is dated by its 恢復日; one with 累計 not lower
    # is not
    resumed = {"2016Q1": {"listings": [listing(5, 1), listing(7, None, "2016-03-02")]}}
    assert checked(resumed)["number"] == 5
    resumed = {"2016Q1": {"listings": [listing(5, 1), listing(7, 1, "2016-03-02")]}}
    assert checked(resumed)["number"] == 7


def listing_rows(*rows_):
    """The listings of TWSE rows ``(id, start, resume, cut, reason, seen)``."""

    found = ratios(*(adj(rid, 1, start, resume, cut=cut, reason=reason, seen=seen)
                     for rid, start, resume, cut, reason, seen in rows_))  # fmt: skip
    return found.listings[1]


def entry(number, cumulative, resume=None):
    return [number, None, None, resume, cumulative, None]


def test_the_listings_are_dated_as_starts_and_ends():
    """#1413 決定 7533543135 第 2 點, with 3054's 2013 rows in made-up
    numbers: a start announcement shows its row's planned 恢復日 (not its
    date); an end announcement (the same newest row, 累計 lower) is dated
    by it; a later listing of the NULL row alone in the next quarter is at
    least that quarter's first day."""

    q2, q3 = "2013Q2", "2013Q3"
    null_row = (1, date(2013, 3, 26), date(2013, 7, 8), None, GENERAL,
                {"2013Q1": {"listings": [entry(53, 1)]},
                 q2: {"listings": [entry(58, 2), entry(59, 1), entry(60, 1)]},
                 q3: {"listings": [entry(80, 1), entry(81, None, "2013-07-08")]}})  # fmt: skip
    disposal = (2, date(2013, 6, 6), date(2013, 6, 21), 1, DISPOSAL,
                {q2: {"listings": [entry(58, 2, "2013-06-21"),
                                   entry(59, 1, "2013-06-21")]}})  # fmt: skip
    days = {(x.quarter, x.number): x.day for x in listing_rows(null_row, disposal)}
    assert days == {
        ("2013Q1", 53): date(2013, 3, 26),
        (q2, 58): date(2013, 6, 6),  # a start: not 06-21 (old: 06-21)
        (q2, 59): date(2013, 6, 21),  # the end of row 2
        (q2, 60): date(2013, 6, 21),  # not before the one before it
        (q3, 80): date(2013, 7, 1),  # old: 2013-03-26
        (q3, 81): date(2013, 7, 8),  # an end with 累計 blank: its 恢復日
    }
    ctx = ctx_of(ratios(*(adj(rid, 1, start, resume, cut=cut, reason=reason, seen=seen)
                          for rid, start, resume, cut, reason, seen in (null_row, disposal))))  # fmt: skip
    for day in (date(2013, 6, 6), date(2013, 6, 10)):
        on = tool.ratio_on(ctx, 1, "TWSE", day)
        found = tool.check_one(ctx, 1, day, on)
        assert (found["number"], found["result"]) == (58, "consistent"), day


def test_a_start_with_a_blank_cumulative_is_dated_by_its_start():
    """The end needs the previous listing's newest row (2431 2014Q1 36 號
    in made-up numbers): a start announcement of another row showing its
    planned 恢復日 with 累計 blank is dated by its start."""

    q = "2014Q1"
    rows_ = ((1, date(2014, 3, 3), None, None, GENERAL, {q: {"listings": [entry(10, 1)]}}),
             (2, date(2014, 3, 10), date(2014, 3, 20), 1, DISPOSAL,
              {q: {"listings": [entry(11, None, "2014-03-20")]}}))  # fmt: skip
    days = {x.number: x.day for x in listing_rows(*rows_)}
    assert days == {10: date(2014, 3, 3), 11: date(2014, 3, 10)}


def test_a_listing_before_the_rows_used_is_not_comparable():
    """#1413 review 7535133131 必修 1: the listing of p dated before a row
    r(p) used (NULL or not) is stale, even with 累計 equal to the cut (old:
    consistent)."""

    p = date(2016, 2, 15)
    # an earlier row's listing, 累計 1; the NULL row (1 成) has none
    rows_ = [adj(1, 1, date(2016, 1, 4), date(2016, 1, 20), cut=1, reason=DISPOSAL,
                 seen={"2016Q1": {"listings": [entry(5, 1)]}}),
             adj(2, 1, date(2016, 2, 1), cut=None, seen={"2016Q1": {"listings": []}})]  # fmt: skip
    ctx = ctx_of(ratios(*rows_))
    on = tool.ratio_on(ctx, 1, "TWSE", p)
    assert (on.cut, on.rows) == (1, (2,))
    found = tool.check_one(ctx, 1, p, on)
    assert (found["number"], found["cumulative"], found["result"]) == (5, 1, "stale")
    assert found["used_from"] == "2016-02-01"
    # a row with a cut starting after the NULL row's listing: stale too
    rows_ = [adj(1, 1, date(2016, 1, 4), cut=None, seen={"2016Q1": {"listings": [entry(5, 2)]}}),
             adj(2, 1, date(2016, 2, 1), cut=1, reason=DISPOSAL,
                 seen={"2016Q1": {"listings": []}})]  # fmt: skip
    ctx = ctx_of(ratios(*rows_))
    on = tool.ratio_on(ctx, 1, "TWSE", p)
    assert on.cut == 2
    assert tool.check_one(ctx, 1, p, on)["result"] == "stale"
    summary = tool.check_summary(ctx, {(1, p): tool.check_one(ctx, 1, p, on)})
    assert (summary["stale"], summary["consistent"]) == (1, 0)
    assert any(
        "比不了（清單早於用到的列） 1" in line for line in tool.check_lines(summary)
    )


def test_one_other_reason_in_effect_twice_counts_once():
    """第四十三輪實作釋義 (#1413 決定 7533543135 第 1 點), 9136's 2012Q1 in
    made-up numbers: the NULL general row (1) and two 監視第二次處置 rows of
    1 in effect together: 2, not 3; the listing of p is the start of the
    second (累計 2); another other reason adds."""

    seen238 = {"2012Q1": {"listings": [entry(92, 2), entry(93, 2), entry(94, 2),
                                       entry(95, 1), entry(96, 1)]}}  # fmt: skip
    rows_ = [adj(238, 1, date(2012, 2, 2), date(2012, 3, 22), cut=None, seen=seen238),
             adj(239, 1, date(2012, 2, 2), date(2012, 2, 15), cut=1, reason=DISPOSAL,
                 seen={"2012Q1": {"listings": [entry(92, 2, "2012-02-15")]}}),
             adj(240, 1, date(2012, 2, 10), date(2012, 2, 24), cut=1, reason=DISPOSAL,
                 seen={"2012Q1": {"listings": [entry(93, 2, "2012-02-24")]}}),
             adj(241, 1, date(2012, 2, 23), date(2012, 3, 9), cut=1, reason=DISPOSAL,
                 seen={"2012Q1": {"listings": [entry(94, 2, "2012-03-09"),
                                               entry(95, 1, "2012-03-09")]}})]  # fmt: skip
    ctx = ctx_of(ratios(*rows_))
    p = date(2012, 2, 14)
    on = tool.ratio_on(ctx, 1, "TWSE", p)
    assert (on.cut, on.ratio, on.merged) == (2, Fraction(4, 10), (DISPOSAL,))
    found = tool.check_one(ctx, 1, p, on)
    assert (found["number"], found["cumulative"], found["result"]) == (
        93,
        2,
        "consistent",
    )
    # one row of the reason: nothing merged
    on = tool.ratio_on(ctx, 1, "TWSE", date(2012, 2, 20))
    assert (on.cut, on.merged) == (2, ())
    # the largest of one reason, then other reasons added, at most 6
    d = date(2016, 3, 1)
    start = date(2016, 2, 1)
    on = r_on([adj(1, 1, start, cut=2, reason=DISPOSAL), adj(2, 1, start, cut=3, reason=DISPOSAL),
               adj(3, 1, start, cut=1, reason="TDR兌回異常")], 1, "TWSE", d)  # fmt: skip
    assert (on.cut, on.merged) == (4, (DISPOSAL,))
    on = r_on([adj(1, 1, start, cut=6, reason=DISPOSAL), adj(2, 1, start, cut=6, reason=DISPOSAL)],
              1, "TWSE", d)  # fmt: skip
    assert (on.cut, on.merged) == (6, ())  # 6 + 6 is capped at 6 either way
    # TPEx: two rows in effect still add (and are listed apart)
    on = r_on([adj(1, 2, start, cut=1, source=TPEX, reason="A"),
               adj(2, 2, start, cut=2, source=TPEX, reason="A")], 2, "TPEx", d)  # fmt: skip
    assert (on.cut, on.merged) == (3, ())


def test_the_check_and_the_listed_ratios_in_the_plan(monkeypatch):
    seen = {"2016Q1": {"listings": [[5, None, None, None, 2, None]]}}
    found = ratios(adj(1, 1, SESSIONS[0], cut=None, seen=seen))
    ctx = ctx_of(found, symbols={1: ("TWSE", "S1", "")})
    planned = plan(monkeypatch, [crash(1)], ctx)
    assert list(planned.checked) == [(1, SESSIONS[58])]
    assert planned.ratios["2016"]["null_used"] == 1
    summary = tool.check_summary(ctx, planned.checked)
    assert (summary["checked"], summary["consistent"], summary["inconsistent"]) == (
        1,
        0,
        1,
    )
    (row,) = summary["inconsistent_rows"]
    assert (row["symbol"], row["day"], row["cut"], row["cumulative"]) == (
        "S1", SESSIONS[58].isoformat(), 1, 2,
    )  # fmt: skip
    assert [r["id"] for r in row["rows"]] == [1] and summary["uncomparable_rows"] == []
    lines = tool.check_lines(summary)
    assert any("| S1 | TWSE |" in line and "不一致" in line for line in lines)


# --- 第 10 點: the listed parts ---------------------------------------------------


def test_the_classes_of_f3_hits_that_are_not_bd1s():
    six = tool.RatioOn(Fraction(6, 10), 0, 6, (), ())
    judged = tool.Judged(-0.25, -0.2, date(2015, 3, 2), six, Fraction(12, 10))
    assert tool.classes(judged, "TWSE") == ["m120"]
    five = tool.RatioOn(Fraction(5, 10), 0, 5, (), ())
    judged = tool.Judged(-0.3, -0.2, date(2014, 10, 31), five, Fraction(12, 10))
    assert tool.classes(judged, "TPEx") == ["m120", "tpex50"]
    cut = tool.RatioOn(Fraction(5, 10), 1, 6, (9,), ())
    judged = tool.Judged(-0.3, -0.2, date(2016, 3, 1), cut, Fraction(13, 10))
    assert tool.classes(judged, "TWSE") == ["cut_on_p"]
    zero = tool.RatioOn(Fraction(0), 6, 6, (9,), ())
    judged = tool.Judged(-0.3, -0.2, date(2016, 3, 1), zero, Fraction(13, 10))
    assert tool.classes(judged, "TWSE") == ["cut_on_p", "r_nonpositive"]
    missing = tool.RatioOn(None, None, 6, (9,), ())
    judged = tool.Judged(-0.3, -0.2, date(2016, 3, 1), missing, Fraction(13, 10))
    assert tool.classes(judged, "TPEx") == ["cut_on_p", "r_missing"]


def test_the_hits_and_the_classes_in_the_plan(monkeypatch):
    """F3 hits on −0.22; BD1 needs −0.35 for a TWSE stock cut on p."""

    items = [crash(1, drop=0.30), crash(2, drop=0.30), crash(3, drop=0.40)]
    symbols = {i: ("TWSE", f"S{i}", "") for i in (1, 2, 3)}
    found = ratios(adj(1, 2, SESSIONS[0], cut=1), adj(2, 3, SESSIONS[0], cut=1))
    planned = plan(monkeypatch, items, ctx_of(found, symbols=symbols))
    cell = planned.hits["2016"]["TWSE"]
    assert (cell["members"], cell["measured"], cell["f3"], cell["bd1"]) == (3, 3, 3, 2)
    assert (cell["cut_on_p"], cell["m120"], cell["r_missing"]) == (1, 0, 0)
    day = SESSIONS[59]
    assert planned.picks == {60: sorted([1, 3], key=lambda i: pr.tie_break(day, i))}


def test_stopped_on_p_reads_the_list_of_the_session_before(monkeypatch):
    """第 10 點: the 'O' mark on the list of the session before p; a day
    without a list is counted apart."""

    items = [crash(1), crash(2), crash(3)]  # p is bar 58 (the last 100.0)
    before = SESSIONS[57]
    symbols = {1: ("TWSE", "S1", ""), 2: ("TWSE", "S2", ""), 3: ("TPEx", "S3", "")}
    stops = tool.stops_of(iter([
        ("TWSE", before.isoformat(), json.dumps({"S1": "O", "S2": "X"})),
        ("TWSE", SESSIONS[58].isoformat(), json.dumps({"S2": "O"})),  # p itself: not read
    ]))  # fmt: skip
    planned = plan(monkeypatch, items, ctx_of(symbols=symbols, stops=stops))
    assert planned.stopped["2016"]["TWSE"] == Counter({"stopped": 1})
    assert planned.stopped["2016"]["TPEx"] == Counter({"no_list": 1})
    assert planned.no_list_days == {("TPEx", before)}


def test_the_overlap_with_f3(monkeypatch):
    """|BD1 ∩ F3's first 20| ÷ BD1's names: 22 F3 hits, 4 of them BD1's
    (cut on p), two of those outside F3's first 20."""

    items = []
    for i in range(1, 23):
        items.append(crash(i, drop=0.30, margin=-0.11 - 0.01 * i))
    symbols = {i: ("TWSE", f"S{i}", "") for i in range(1, 23)}
    # 1..18 cut 1 成 on p (line −0.35: not BD1's); 19..22 BD1's
    found = ratios(*(adj(i, i, SESSIONS[0], cut=1) for i in range(1, 19)))
    planned = plan(monkeypatch, items, ctx_of(found, symbols=symbols))
    assert planned.picks == {60: [22, 21, 20, 19]}
    # F3's first 20 are 22 .. 3 (margin small first): all four in it
    assert planned.overlap == {"2016": [1.0]}
    found = ratios(*(adj(i, i, SESSIONS[0], cut=1) for i in range(3, 23)))
    planned = plan(monkeypatch, items, ctx_of(found, symbols=symbols))
    assert planned.picks == {60: [2, 1]}  # outside F3's first 20 (22 .. 3)
    assert planned.overlap == {"2016": [0.0]}


def test_the_held_estimate():
    held = tool.held_parts({1: 2, 30: 1}, 1, 60, 20)
    assert held["days"] == 60 and held["max"] == 2
    assert held["held_days"] == 40
    assert held["mean"] == pytest.approx((20 * 2 + 20 * 1) / 60)


def test_the_questions_before_the_exploration():
    result = {"check": {"inconsistent": 1}, "picks_null": 0,
              "held": {"held_days": 600}}  # fmt: skip
    assert tool.questions(result, "exploration") == {
        "inconsistent": 1, "picks_null": 0, "short": False,
    }  # fmt: skip
    result = {"check": {"inconsistent": 0}, "picks_null": 0, "held": {"held_days": 249}}
    assert tool.questions(result, "validation")["short"] is True


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.455, "前瞻觀察"), (3.457, "前瞻觀察"),
     (3.458, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_458(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 500
STOCKS = range(1, 25)
DELISTED = {25: 300, 27: 400}  # the last bar's index, one in each segment
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2014, 6, 2), N_SESSIONS)


DAYS = trading_days()


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def falling(i: int, t: int) -> bool:
    """Stock i falls 6 % a session for 6 sessions every 50 sessions."""

    return 70 <= t and (t + 7 * i) % 50 < 6


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(N_SESSIONS):
        move = -0.06 if falling(i, t) else 0.004 + 0.01 * noise(i, t)
        close = round(previous * (1 + move), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def margins(i: int) -> list[float]:
    out, level = [], 10_000.0 + 100 * i
    for t in range(N_SESSIONS):
        level *= 0.95 if falling(i, t) else 1.004
        out.append(round(level, 1))
    return out


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 else "TPEx"


def adjustments(days: list[date]) -> list[dict]:
    """TWSE rows (one with financing_cut NULL and a 累計 of 1), TPEx rows
    (one not readable), a row without start_date and one without an
    instrument."""

    def row(k, iid, start, resume, cut, reason, source, readable=True, detail=None):
        exchange = "TWSE" if source == TWSE else "TPEx"
        return {
            "exchange": exchange, "instrument_id": iid, "symbol": f"S{iid}",
            "start_date": start, "resume_date": resume, "financing_cut": cut,
            "short_margin_raise": None, "reasons_json": [reason] if reason else [],
            "readable": readable, "entry_key": f"k{k}", "detail_json": detail or {},
            "source": source, "data_as_of": days[-1],
            "collected_at": datetime(2026, 12, 8),
        }  # fmt: skip

    def seen(quarter, cumulative):
        return {
            "seen": {quarter: {"listings": [[1, None, None, None, cumulative, None]]}}
        }

    out = []
    k = 0
    for i in STOCKS:
        for t in range(70, N_SESSIONS - 60, 100):
            k += 1
            start, resume = days[t + (i % 5)], days[t + 40]
            if exchange_of(i) == "TWSE":
                null = i % 3 == 0
                quarter = f"{start.year}Q{(start.month - 1) // 3 + 1}"
                out.append(row(k, i, start, resume, None if null else 1, GENERAL, TWSE,
                               detail=seen(quarter, 1)))  # fmt: skip
            else:
                out.append(row(k, i, start, resume, 2, "A", TPEX, readable=i % 4 != 0))
    out.append(row(k + 1, 1, None, None, 1, GENERAL, TWSE))
    out.append(row(k + 2, None, days[100], None, 1, GENERAL, TWSE))
    return out


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED]
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        payload = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(payload)
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchange_of(i), "symbol": f"S{i}", "name": f"N{i}",
                 "instrument_type": "stock",
                 "status": "delisted" if i in DELISTED else "active"}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, chips = [], []
        for i in ids:
            prices, balances = path(i), margins(i)
            for t, day in enumerate(days):
                if t > DELISTED.get(i, N_SESSIONS):
                    break
                open_, high, low, close = prices[t]
                volume = 2_000_000 + 10_000 * i + 5_000 * (t % 7)
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
                chips.append(
                    {"instrument_id": i, "trading_date": day, "margin_balance": balances[t],
                     "short_balance": 10.0, "source": "test"}
                )  # fmt: skip
        for t, day in enumerate(days):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(ChipSnapshot), chips)
        db.execute(insert(MarginRatioAdjustment), adjustments(days))
        lists = []
        for exchange in ("TWSE", "TPEx"):
            mine = [i for i in ids if exchange_of(i) == exchange]
            for t, day in enumerate(days):
                if exchange == "TPEx" and t % 97 == 5:
                    continue  # a day without a list
                members = {f"S{i}": ("O" if (i + t) % 11 == 0 else "") for i in mine}
                lists.append(
                    {"exchange": exchange, "trading_date": day, "source": "test",
                     "endpoint": "test", "data_as_of": day.isoformat(),
                     "collected_at": datetime(2021, 1, 1), "raw_payload_id": payload.id,
                     "member_count": len(members), "members_json": members}
                )  # fmt: skip
        db.execute(insert(MarginList), lists)
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round43") / "stock.db")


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


def compressed(monkeypatch, tmp_path: Path) -> None:
    segments = {
        "exploration": (None, DAYS[349]),
        "validation": (DAYS[350], DAYS[429]),
        "used": (DAYS[430], DAYS[499]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    floors = {"exploration": 30, "validation": 10}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)


def copy_of(db: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "copy"
    folder.mkdir()
    (folder / "research-db.json").write_text(
        '{"purpose": "research_history", "issue": 692}\n', encoding="utf-8"
    )
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BD1") -> int:
    chosen = [] if hypotheses is None else ["--hypotheses", hypotheses]
    return one_process(
        lambda: tool.main(
            [
                "--db",
                str(db),
                "--out",
                str(out),
                "--segment",
                "exploration",
                "--min-free-gb",
                "0",
                *chosen,
                *extra,
            ]
        )  # fmt: skip
    )


def validate(db: Path, out: Path, report: Path | None, sha: str | None = None, url=URL):
    argv = ["--db", str(db), "--out", str(out), "--segment", "validation",
            "--min-free-gb", "0"]  # fmt: skip
    if report is not None:
        sha = sha if sha is not None else ex.file_sha256(report)
        argv += ["--exploration-report", str(report), "--exploration-sha256", sha]
        argv += ["--exploration-url", url]
    return one_process(lambda: tool.main(argv))


def read_json(path_: Path) -> dict:
    return json.loads(path_.read_text(encoding="utf-8"))


def refused(capsys) -> list[str]:
    return json.loads(capsys.readouterr().out)["refused"]


@pytest.fixture
def copied(fixture_db, tmp_path, monkeypatch) -> Path:
    db = copy_of(fixture_db, tmp_path)
    compressed(monkeypatch, tmp_path)
    return db


@pytest.fixture
def explored(copied, tmp_path):
    out = tmp_path / "exploration"
    assert explore(copied, out) == 0
    return copied, out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["BD1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round43_research", "1413", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (43, 1, 92)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.458)
    assert report["read_until"] == DAYS[349].isoformat()
    row_ = report["hypotheses"]["BD1"]
    assert row_["engine"] == "portfolio" and row_["check"]["checked"] > 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 92 個" in text_ and "驗證段 t ≥ 3.458" in text_
    for key in ("summary_only", "BD1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BD1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BD1", "round43_research", 43, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "BD1" / file).is_file(), file
    summary = (out / "BD1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BD1_survivor"]
    assert tool.DEGENERATE["BD1"] in summary and tool.LIMITS["BD1"] in summary
    for key in ("hits", "classes", "stopped", "ratios", "check", "BD1_F3", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "BD1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BD1" / "tables.json")
    hits = tables["hits"]
    assert sum(c.get("bd1", 0) for row in hits.values() for c in row.values()) > 0
    f3 = sum(c.get("f3", 0) for row in hits.values() for c in row.values())
    bd1 = sum(c.get("bd1", 0) for row in hits.values() for c in row.values())
    assert f3 > bd1  # BD1 ⊂ F3 (第 6 點), the fixture has cuts and m 1.2
    assert tables["picks_null"] == 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BD1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table margin_ratio_adjustments")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no margin_ratio_adjustments table" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()


def test_the_validation_needs_a_published_exploration_report(
    explored, tmp_path, capsys
):
    db, out = explored
    capsys.readouterr()
    assert validate(db, tmp_path / "v1", None) == 2
    assert any("needs --exploration-report" in line for line in refused(capsys))
    report = out / "explore.json"
    assert validate(db, tmp_path / "v2", report, sha="0" * 64) == 2
    assert any("not the published one" in line for line in refused(capsys))
    assert validate(db, tmp_path / "v3", report, url="https://example.com/x") == 2
    assert any("--exploration-url" in line for line in refused(capsys))
    for name in ("v1", "v2", "v3"):
        assert not (tmp_path / name).exists()


def test_the_validation_runs_once_with_3_458(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BD1", "round43_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.458
    assert validation["read_until"] == DAYS[429].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.458（沒有 t 下限）" in text_
    capsys.readouterr()
    assert validate(db, tmp_path / "validation-2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))
    assert not (tmp_path / "validation-2").exists()


def test_a_passed_validation_lets_its_panel_go_before_the_used_segment(
    explored, tmp_path, monkeypatch
):
    """Only one panel at a time (PR #905 review 7053124013)."""

    db, out = explored
    real_judge, real_load = ex.explore_judge, tool.load

    def judge(stage, *args, **kwargs):
        verdict = real_judge(stage, *args, **kwargs)
        return ex.PASSED if stage == "validation" else verdict

    loads: list[tuple] = []

    def spy(db, start, end, raw_dir):
        alive = [ref() is not None for _s, _e, ref, _a in loads]
        ctx = real_load(db, start, end, raw_dir)
        loads.append((start, end, weakref.ref(ctx.panel), alive))
        return ctx

    monkeypatch.setattr(ex, "explore_judge", judge)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, DAYS[429]),
        (tool.LOAD_FROM, DAYS[499]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["used"]) == ["BD1"]


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real_load = tool.load
    ends = []

    def spy(db, start, end, raw_dir):
        ends.append(end)
        return real_load(db, start, end, raw_dir)

    monkeypatch.setattr(ex, "explore_judge", lambda stage, *a, **k: ex.FORWARD_WATCH)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert ends == [DAYS[429]]
    assert "used" not in read_json(tmp_path / "validation" / "explore.json")


def test_the_panel_is_adjusted_and_the_rows_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True`` and puts ``load_market`` back; the ratio rows
    to the segment's last day, the old ones too."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, DAYS[200], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]
    starts = [r.start for rows_ in ctx.ratios.rows.values() for r in rows_]
    assert starts and max(starts) <= DAYS[200] and min(starts) < DAYS[100]
    assert ctx.ratios.read["no_start"] == 1 and ctx.ratios.read["no_instrument"] == 1
    assert max(day for _e, day in ctx.stops.present) == DAYS[200]
    assert ctx.ratios.listings  # the TWSE rows' seen


def test_coverage_only_computes_no_return_and_the_same_counts(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", '"invested"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    row_ = body["segments"]["exploration"]["hypotheses"]["BD1"]
    assert set(row_["seconds"]) >= {"plan", "bd1", "f3"}
    assert row_["held"]["mean"] > 0 and row_["picks_null"] == 0
    assert set(row_["questions"]) == {"inconsistent", "picks_null", "short"}
    check = row_["check"]
    assert check["checked"] > 0 and check["consistent"] > 0
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "ratios", "margin_lists",
    }  # fmt: skip
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BD1" / "tables.json")
    for key in ("hits", "ratios", "check", "stopped", "overlap", "fill_days"):
        assert row_[key] == tables[key], key
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert tool.DEGENERATE["BD1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BD1"])  # fmt: skip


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
    copied, tmp_path, monkeypatch, capsys
):
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    opened = no_reads(monkeypatch)
    capsys.readouterr()
    assert explore(copied, tmp_path / "out") == 2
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
    copied, tmp_path, monkeypatch, capsys
):
    opened = no_reads(monkeypatch)
    out = tmp_path / "out"
    copied.parent.chmod(0o555)
    try:
        assert explore(copied, out) == 2
    finally:
        copied.parent.chmod(0o755)
    assert unwritable(refused(capsys), copied)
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


@READ_ONLY
def test_coverage_only_runs_on_a_read_only_ledger_folder(copied, tmp_path):
    out = tmp_path / "coverage"
    copied.parent.chmod(0o555)
    try:
        assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    finally:
        copied.parent.chmod(0o755)
    assert (out / "coverage.json").is_file()
