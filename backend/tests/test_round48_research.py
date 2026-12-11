"""tools/research/round48_research.py: the registered BJ1 (#1501).

The registered numbers (N, K, start, segments, thresholds, the exchange) are
asserted as written in docs/spec/evidence.md 第四十八輪：BJ1.  The window,
``put_share_5``, the eligibility, the population of TPEx, the order, the
account and the listed parts are checked on hand-made bars and warrant rows
(made-up numbers, the expected ones worked out in the test); the gate ("each
once") and the reports run on a synthetic copy on a compressed calendar
(``compressed``): the segments and the floors are moved into the fixture's
sessions, everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import sqlite3
import sys
import weakref
from array import array
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    Warrant,
    WarrantUnderlyingDaily,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1501#issuecomment-1"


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
r9 = _tool("round9_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r43 = _tool("round43_research")
tool = _tool("round48_research")
NAMES = ("BJ1",)
V2, SOURCE = "tpex_warrants_v2", "tpex_dailyquotes_warrant"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), 46, 47)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bj1 = h["BJ1"]
    assert bj1["engine"] == "portfolio" and bj1["rule"] == "daily"
    assert (bj1["top"], bj1["hold"], bj1["window"]) == (10, 5, 5)
    assert bj1["start"] == ("date", date(2017, 4, 27))
    assert bj1["short"] == "cash, not filled" and bj1["weight"] == "1/N"
    assert bj1["exchange"] == "TPEx"
    assert bj1["amounts"] == ("call_amount", "put_amount")


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        48,
        1,
        95,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.467
    assert round(ex.validation_min_t(95), 3) == 3.467
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "3af9becb" and tool.DESIGN == "1501"
    assert tool.DECISION.endswith("issues/1496#issuecomment-7609682580")
    assert tool.FIRST_SIGNAL == date(2017, 4, 27)
    assert tool.OLD_FORMAT_LAST == date(2017, 4, 20)
    assert tool.MIN_LOTS == 1000.0
    assert tool.EXCHANGE == "TPEx" and tool.WINDOW == 5
    assert (tool.RULE_VERSION, tool.SOURCE) == (V2, SOURCE)
    assert tool.WARRANT_TABLE == "warrant_underlying_daily"
    columns = set(WarrantUnderlyingDaily.__table__.columns.keys())
    assert set(tool.WARRANT_FIELDS) | set(tool.LISTED_FIELDS) <= columns
    assert {tool.RULE_FIELD, tool.SOURCE_FIELD} <= columns
    read = (*tool.WARRANT_FIELDS, *tool.LISTED_FIELDS)
    assert not [name for name in read if name.endswith(("_new", "_issued_units"))]
    assert set(tool.ISSUE_FIELDS) <= set(Warrant.__table__.columns.keys())
    assert tool.CAPITAL_REDUCTION is True
    assert tool.REGISTERED_DAYS == {"exploration": 662, "validation": 1153}
    assert tool.REGISTERED_ROWS["rows"] == 522707
    assert tool.REGISTERED_GAPS["綠界*"] == (77, 0, 10)
    assert tool.REGISTERED_GAPS["藏壽司"] == (61, 0, 700)
    assert tool.REGISTERED_GAPS["綠界*"][0] + tool.REGISTERED_GAPS["藏壽司"][0] == 138
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.fill_days is r14.fill_days
    assert tool._fillable is r33._fillable
    assert tool.simulate_with_cash is r43.simulate_with_cash
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.percentile is r37.percentile
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.short_margin_ratio is r9.short_margin_ratio
    assert "universe" in tool._members.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate_with_cash" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "rank" in tool.plan_bj1.__code__.co_names


def _swap(key: str, value):
    return {"BJ1": {**tool.HYPOTHESES["BJ1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1501 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    gaps = list(tool.GAPS)
    gaps[2] = {**gaps[2], "symbols": ()}
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.464),
        # the table, its fields, rule_version and source, the time a row is known
        (tool, "WARRANT_TABLE", "warrant_underlying"),
        (tool, "WARRANT_FIELDS", tool.WARRANT_FIELDS[:-1]),
        (tool, "LISTED_FIELDS", ("call_volume", "put_volume")),
        (tool, "RULE_VERSION", "tpex_warrants_v1"),
        (tool, "SOURCE", "tpex_warrants"),
        (tool, "RULE_FIELD", "version"),
        (tool, "SOURCE_FIELD", "origin"),
        (tool, "VERSION_RULE", "every version"),
        (tool, "INSTRUMENT_FIELDS", ("id", "exchange")),
        (tool, "KNOWN_RULE", "trade_date < T"),
        # the window: the market's sessions, no row 0, a suspended day's row
        (tool, "WINDOW", 4),
        (tool, "WINDOW_RULE", "the instrument's own bars"),
        # put_share_5, its exact order, the eligibility, the duplicates
        (tool, "SHARE_RULE", "the volumes"),
        (tool, "EXACT_RULE", "floats"),
        (tool, "ELIGIBLE_RULE", "no put listing needed"),
        (tool, "REASON_RULE", "every reason"),
        (tool, "DUPLICATE_RULE", "summed"),
        # the population of TPEx, the order, N, K, 1/N, the benchmark
        (tool, "EXCHANGE", "TWSE"),
        (tool, "MEMBER_RULE", "both exchanges"),
        (tool, "ORDER", "the hash only"),
        (tool, "HYPOTHESES", _swap("hold", 4)),
        (tool, "HYPOTHESES", _swap("top", 9)),
        (tool, "HYPOTHESES", _swap("window", 4)),
        (tool, "HYPOTHESES", _swap("amounts", ("call_volume", "put_volume"))),
        (tool, "HYPOTHESES", _swap("exchange", "TWSE")),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "both exchanges"),
        (tool, "SUBSET", "subset"),
        (tool, "SUBSET_RULE", "the first 20"),
        (tool, "FILL_RULE", "a fill of the population"),
        # the tools imported: the account without cash (round43), the
        # reduction (round42), the segments and fill_days (round14),
        # _fillable (round33), the population, the loading and explore_judge
        # (explore_research), B1 (round9), the overlap (round10), the
        # percentiles (round37)
        (r43, "VERSION", 2),
        (r43, "NO_CASH_COST", 0.0),
        (r43, "NO_CASH_RULE", "a buy of cost 0 counts"),
        (r42, "VERSION", 3),
        (r14, "VERSION", 2),
        (r33, "VERSION", 2),
        (ex, "VERSION", 3),
        (r9, "VERSION", 2),
        (r9, "HYPOTHESES", {**r9.HYPOTHESES, "B1": {**r9.HYPOTHESES["B1"], "top": 10}}),
        (r10, "VERSION", 2),
        (r37, "VERSION", 4),
        # 第 5 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2017, 1, 3)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2017, 1, 3)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by T's segment"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "b1": "another"}),
        (tool, "ISSUE_TABLE", "warrant"),
        (tool, "ISSUE_FIELDS", tool.ISSUE_FIELDS[:-1]),
        (tool, "ISSUE_RULE", "every version"),
        (tool, "GAPS", tuple(gaps)),
        (tool, "GAP_KINDS", ("call", "put", "bull")),
        (tool, "GAP_RULE", "another"),
        (tool, "OLD_FORMAT", "old_format"),
        (tool, "OLD_FORMAT_LAST", date(2017, 3, 15)),
        (tool, "OLD_FORMAT_RULE", "another"),
        (tool, "PERCENTILES", (0.25, 0.5, 0.75)),
        (tool, "FEW_NAMES", 20),
        (tool, "BJ2_WINDOW", 5),
        (tool, "BJ2_RULE", "a 5-day version"),
        (tool, "UNITS_RULE", "Pearson"),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "exploration": 661}),
        (tool, "REGISTERED_YEARS", {**tool.REGISTERED_YEARS, "2018": (12, 114, 60.5, 60.5, 34.5, 1, 0.4)}),
        (tool, "REGISTERED_YEAR_KEYS", tool.REGISTERED_YEAR_KEYS[:-1]),
        (tool, "WHOLE_YEARS", ("2018", "2019")),
        (tool, "REGISTERED_ROWS", {**tool.REGISTERED_ROWS, "put_count_zero": 1}),
        (tool, "REGISTERED_GAPS", {**tool.REGISTERED_GAPS, "綠界*": (77, 0, 11)}),
        (tool, "REGISTERED_SHARE", 0.2),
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
        (tool, "CUMULATIVE", 96),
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


# AC-1: the values on master 3af9becb (#1501's start): test_round46_research's
# FROZEN with round46_research 第 1 版's own; round47_research 第 1 版 as merged
# (PR #1497, 1f1c9d8d).  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BJ1 reads round43
# (simulate_with_cash), round42 (reduction_adjusted), round14
# (segment_window, fill_days), round33 (_fillable), round9 (B1's list),
# round10 (the overlap), round37 (percentile, reduction_summary) and
# explore_research (the loading, the population).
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
    "round43_research": (1, "5249d5942578ba68afc2dd12fd76ef37236500616e2c6cc014a3e7fcc8739d19"),
    "round46_research": (1, "88248b235dc7d608e6c4c313c30088196244c6d9ad3237eddc6015ba54e30385"),
    "round47_research": (1, "3236614c5f4c5cbf2445d0fdbd9b4e546463a1d3f832f77ab9e35cdee81f7b26"),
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
    assert unfrozen(folder, FROZEN, "round48_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round9_research", "round10_research", "round14_research",
     "round33_research", "round37_research", "round42_research", "round43_research"],
)  # fmt: skip
def test_the_tools_bj1_reads_are_the_ledgers(name):
    """AC-1: the hashes BJ1 reads are the ones in the public ledger."""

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
    section = doc.split("**第四十八輪 BJ1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in tool.COVERAGE_NOTES[8:]:  # the others are DEGENERATE's, OVERLAP_NOTE's
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.467 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round48_research.py" in section
    assert "本輪 1 個、累計 95 個" in section
    rules = doc.split("#### 第四十八輪實作釋義", 1)[1].split("## 隔夜美股條件研究", 1)[
        0
    ]
    assert "**只讀推法 v2 的列**" in rules and "**窗口數全市場交易日**" in rules


# --- hand-made bars and warrant rows ----------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2018, 1, 1), 80)  # 2018-01-01 is a Monday
TPEX_STOCK, TWSE_STOCK, TPEX_ETF = ("TPEx", "stock"), ("TWSE", "stock"), ("TPEx", "etf")


def series(
    iid, closes, sessions=SESSIONS, suspended=(), volume=2_000_000.0, chips=None
):
    """One instrument's bars on ``sessions`` (None: no bar that session)."""

    item = lib.Series(iid)
    item.suspended.append(0)
    stopped = 0
    for k, close in enumerate(closes):
        if close is None:
            continue
        day = sessions[k]
        item.position[day] = len(item.dates)
        item.dates.append(day)
        item.session.append(k)
        for name in ("open", "high", "low", "close"):
            getattr(item, name).append(close)
        item.volume.append(volume)
        item.scale.append(1.0)
        stopped += k in suspended
        item.suspended.append(stopped)
    for name, values in (chips or {}).items():
        item.chips[name] = array("d", values)
    return item


def flat(iid, close=10.0, count=80, **kw):
    return series(iid, [close] * count, **kw)


def wrow(iid, day, call, put, put_count=1, cv=None, pv=None, call_count=1):
    """A row as read: (instrument_id, trade_date, call_amount, put_amount,
    put_count, call_volume, put_volume, call_count)."""

    return (iid, day, call, put, put_count, call if cv is None else cv,
            put if pv is None else pv, call_count)  # fmt: skip


def ctx_of(items, rows, instruments=None, issues=(), quote=None, sessions=SESSIONS,
           turnover=None):  # fmt: skip
    """A context of hand-made series and warrant rows."""

    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    instruments = {i.instrument_id: TPEX_STOCK for i in items} | (instruments or {})
    symbols = {i: (instruments[i][0], str(i), "") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    ordered = sorted(rows, key=lambda r: (r[0], r[1]))
    return SimpleNamespace(
        panel=panel, base=SimpleNamespace(turnover=turnover or {}),
        warrants=tool.warrants_of(ordered), issues=list(issues),
        instruments=instruments, seconds=Counter(), market=SimpleNamespace(raw={}),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def plan(ctx, first, last=None):
    """BJ1 on the signal dates ``first − 1`` .. ``last − 1``."""

    return tool.plan_bj1(ctx, tool.HYPOTHESES["BJ1"], first, last or first)


T = 30  # a signal date's index (bars from 0, more than 20 before it)
D = SESSIONS  # short


def test_the_window_by_hand():
    """實作釋義「窗口數全市場交易日」: T−4..T of the market's sessions; a
    suspended day's row and a row of a day without a bar count; a day
    without a row is 0; T's row counts, T+1's does not."""

    closes = [10.0] * 80
    closes[T - 3] = None  # no bar on T−3
    item = series(1, closes, suspended={T - 2})
    rows = [
        wrow(1, D[T - 5], 900, 900),  # before the window
        wrow(1, D[T - 4], 100, 50),
        wrow(1, D[T - 3], 20, 0),  # no bar that day, the row counts
        wrow(1, D[T - 2], 0, 30),  # suspended that day, the row counts
        # T−1: no row, 0
        wrow(1, D[T], 80, 20, put_count=2),
        wrow(1, D[T + 1], 0, 999),  # T+1: not in T's window
    ]
    ctx = ctx_of([item], rows)
    judged = tool.judge(ctx.warrants.rows[1], tool.window(D, T), 1)
    assert (judged.call, judged.put) == (200, 100)  # 100+20+0+80, 50+0+30+20
    assert judged.share == Fraction(1, 3) and judged.reason is None
    assert judged.missing_days == 1
    on = plan(ctx, T + 1)
    assert on.picks == {T + 1: [1]}
    assert on.rows[0]["put_share_5"] == f"{1 / 3:.8f}"
    assert (on.rows[0]["call_amount_5"], on.rows[0]["put_amount_5"]) == (200, 100)


def test_a_put_listed_the_day_before_but_not_on_t_is_not_eligible():
    """第 3 點: put_count > 0 only on T's row; no row on T is not eligible."""

    rows = [
        wrow(2, D[T - 1], 100, 50, put_count=3), wrow(2, D[T], 100, 50, put_count=0),
        wrow(3, D[T - 1], 100, 50, put_count=3),  # no row on T
        wrow(4, D[T], 100, 50, put_count=1),
    ]  # fmt: skip
    on = plan(ctx_of([flat(2), flat(3), flat(4)], rows), T + 1)
    assert on.picks == {T + 1: [4]}
    year = on.years["2018"]
    assert (year["no_put"], year["no_row"], year["eligible"]) == (1, 1, 1)
    assert (year["population"], year["with_row"]) == (3, 2)


def test_put_share_5_uses_the_amounts_and_ties_by_the_hash():
    """單位還是金額: the volumes ranked the other way do not change the list;
    1/3 and 2/6 are the same value, ordered by sha256(<T>:<id>)."""

    rows = [
        wrow(6, D[T], 90, 10, cv=10, pv=90),  # 0.1 by amount, 0.9 by units
        wrow(7, D[T], 80, 20, cv=90, pv=10),  # 0.2 by amount, 0.1 by units
        wrow(4, D[T], 2, 1),  # 1/3
        wrow(5, D[T], 4, 2),  # 2/6
    ]
    on = plan(ctx_of([flat(i) for i in (4, 5, 6, 7)], rows), T + 1)
    day = D[T]
    tied = sorted([4, 5], key=lambda i: pr.tie_break(day, i))
    assert on.picks == {T + 1: [6, 7, *tied]}
    assert tool.judge(ctx_of([flat(4)], rows).warrants.rows[4], [day], 4).share == (
        tool.judge(ctx_of([flat(5)], rows).warrants.rows[5], [day], 5).share
    )


def test_the_eligibility_and_its_reasons():
    """第 3 點, 實作釋義「退化情況」: the window's amounts 0 not eligible;
    a NULL in the window not eligible, counted; a row of amount 0 counts 0
    (put 0 and call > 0 is put_share_5 0, eligible)."""

    rows = [
        wrow(8, D[T - 1], 0, 0), wrow(8, D[T], 0, 0),  # no trade
        wrow(9, D[T - 1], 100, None), wrow(9, D[T], 100, 50),  # NULL
        wrow(10, D[T - 2], 100, 0), wrow(10, D[T], 0, 0),  # put 0, eligible
    ]  # fmt: skip
    on = plan(ctx_of([flat(8), flat(9), flat(10)], rows), T + 1)
    assert on.picks == {T + 1: [10]}
    assert on.rows[0]["put_share_5"] == f"{0:.8f}"
    year = on.years["2018"]
    assert (year["no_trade"], year["null"], year["eligible"], year["zero_put"]) == (
        1, 1, 1, 1,
    )  # fmt: skip
    # the window's (T, name, session) of the names with a put listed on T
    assert (year["null_days"], year["zero_days"]) == (1, 3)
    assert year["missing_days"] == 3 + 3 + 3  # 8, 9: 3 sessions; 10: 3


def test_only_v2_rows_of_the_source_and_one_row_a_day(tmp_path):
    """實作釋義「只讀推法 v2 的列」「同一檔同一個 T 只算一次」: a row of
    another source is not read; two rows of an (instrument, day) are read
    once (the smallest id), counted; no row after the end."""

    db = tmp_path / "w.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table warrant_underlying_daily (id integer primary key, instrument_id int, "
        "trade_date date, call_count int, call_volume int, call_amount int, put_count int, "
        "put_volume int, put_amount int, source text, rule_version text)"
    )
    for k, (day, call, source) in enumerate(
        (("2018-01-02", 100, SOURCE), ("2018-01-02", 999, SOURCE),
         ("2018-01-03", 100, "other_source"), ("2018-01-04", 100, SOURCE),
         ("2018-01-05", 100, SOURCE)),
        start=1,
    ):  # fmt: skip
        con.execute(
            "insert into warrant_underlying_daily values (?, 1, ?, 1, ?, ?, 1, 5, 5, ?, ?)",
            (k, day, call, call, source, V2),
        )
    con.commit()
    con.close()
    read = tool.load_warrants(db, date(2018, 1, 4))
    assert sorted(read.rows[1]) == [date(2018, 1, 2), date(2018, 1, 4)]
    assert read.rows[1][date(2018, 1, 2)].call_amount == 100  # id 1, not 2
    assert read.duplicates == [(1, date(2018, 1, 2))] and read.count == 3
    assert tool.rule_problems(db) == []
    con = sqlite3.connect(db)
    con.execute("update warrant_underlying_daily set rule_version = 'tpex_warrants_v1' "
                "where id = 5")  # fmt: skip
    con.commit()
    con.close()
    (problem,) = tool.rule_problems(db)
    assert "tpex_warrants_v1: 1" in problem and "tpex_warrants_v2: 4" in problem


def test_only_tpex_in_the_population_and_the_benchmark():
    """實作釋義「只取上櫃」: a TWSE stock and an ETF with rows are not in the
    population nor the benchmark; of a stock moved to TWSE only the TPEx
    instrument is; a stock suspended on T, without a bar on T or of too
    little volume is not eligible with its rows."""

    instruments = {50: TWSE_STOCK, 60: TPEX_ETF, 70: TPEX_STOCK, 71: TWSE_STOCK}
    old = series(70, [10.0] * (T + 1) + [None] * (79 - T))  # the TPEx one, to T
    new = series(71, [None] * (T + 1) + [10.0] * (79 - T))  # the TWSE one, after
    items = [flat(1), flat(50), old, new, flat(80, suspended={T}),
             series(81, [10.0] * T + [None] * (80 - T)), flat(82, volume=500_000.0)]  # fmt: skip
    rows = [wrow(i, D[T], 100, 10) for i in (1, 50, 60, 70, 80, 81, 82)]
    rows += [wrow(i, D[T + 1], 100, 10) for i in (1, 71)]
    ctx = ctx_of(items, rows, instruments)
    on = plan(ctx, T + 1)
    assert on.population == {T + 1: [1, 70]}
    assert sorted(on.picks[T + 1]) == [1, 70]
    year = on.years["2018"]
    assert (year["outside"], year["other"]) == (3, 2)  # 80, 81, 82; 50, 60
    after = plan(ctx, T + 2)  # 80 is back in the population, without a row
    assert after.population == {T + 2: [1, 80]} and after.picks == {T + 2: [1]}
    assert after.years["2018"]["other"] == 1  # 71's row on TWSE


def test_the_list_by_hand():
    """第 2 點: put_share_5 small first, the first 10 of 12; the population
    is every TPEx member of T; the sub-population every eligible one."""

    puts = {i: (i * 7) % 12 for i in range(1, 13)}
    rows = [wrow(i, D[T], 100, puts[i]) for i in puts]
    on = plan(ctx_of([flat(i) for i in range(1, 15)], rows), T + 1)
    day = D[T]
    expected = sorted(puts, key=lambda i: (Fraction(puts[i], 100 + puts[i]),
                                           pr.tie_break(day, i)))  # fmt: skip
    assert on.picks == {T + 1: expected[:10]}
    assert on.subset == {T + 1: expected}
    assert on.population == {T + 1: list(range(1, 15))}
    assert on.rows[0]["eligible"] == 12 and len(on.rows) == 10


def quote_of(prices, locked=(), suspended=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0],
            found[1],
            (instrument_id, s) not in suspended,
            locked_up=(instrument_id, s) in locked,
        )

    return quote


def test_the_account_by_hand():
    """第 2 點: each name 1/10 of T's account (the account 1/5 of the
    equity); 7 names leave 3/10 in cash, not replaced; one not bought (no
    bar, suspended, locked up) is cash, not replaced; held 5 sessions; the 6th signal
    date is the first one's account; the population 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in range(1, 30) for s in range(1, 80)}
    del prices[(3, 6)]  # no bar on T+1
    planned = SimpleNamespace(
        picks={1: list(range(1, 8)), 6: list(range(1, 13))[:10]},
        population={1: [1, 2, 3, 4]}, subset={1: [1, 2]},
    )  # fmt: skip
    mine, population, subset = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(4, 6)}, suspended={(5, 6)})),
        "BJ1",
        planned,
        1,
        79,
    )
    first = [p for p in mine.positions if p.bought == 1]
    assert len(first) == 7 and all(p.cost == pytest.approx(1 / 5 / 10) for p in first)
    assert (first[0].bought, first[0].due, first[0].sold, first[0].how) == (
        1,
        5,
        5,
        "close",
    )
    later = [p for p in mine.positions if p.bought == 6]
    # the account's cash after the first sale (costs paid), 1/10 each
    assert len(later) == 7 and len({p.cost for p in later}) == 1
    assert later[0].cost == pytest.approx(1 / 5 / 10, rel=1e-2)
    assert {p.account for p in first} == {p.account for p in later} == {0}
    # T+1 without a bar (3), suspended (5) and locked up (4): cash, not replaced
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 2
    assert {p.instrument_id for p in later} == {1, 2, 6, 7, 8, 9, 10}
    # session 1: 7 of 10 shares invested, 3/10 of the account in cash
    assert mine.invested[0] == pytest.approx(7 / 10 / 5, rel=1e-2)
    assert population.positions[0].cost == pytest.approx(1 / 5 / 4)
    assert subset.positions[0].cost == pytest.approx(1 / 5 / 2)
    assert "no_cash" not in mine.counts


def no_cash_case(monkeypatch):
    """Session 1's account buys 10 names (all its cash) that have no bar on
    their 5th session (5) nor on 6, sold at 7's open; session 6 is the same
    account, its cash is 0 when it would buy name 11 (and the population
    and the sub-population names 11 and 12)."""

    sessions = weekdays(date(2018, 1, 1), 200)
    names = list(range(1, 11))
    prices = {
        (i, s): (10.0, 10.0 + 0.01 * s) for i in range(1, 13) for s in range(0, 200)
    }
    for i in names:
        del prices[(i, 5)], prices[(i, 6)]
    planned = tool.Plan(
        picks={1: names, 6: [11], 30: [11]},
        population={1: names, 6: [11, 12], 30: [11, 12]},
        subset={1: names, 6: [11, 12], 30: [11, 12]},
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bj1", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), issues=[], warrants=tool.Warrants(),
    )  # fmt: skip
    return ctx, planned


def test_an_account_without_cash_does_not_buy(monkeypatch):
    """第四十八輪實作釋義 (as #1411): T's account with no cash (its earlier
    positions due but unsold) buys nothing that day; listed as no_cash, not
    in the buys, the win rate or the unsold share; BJ1, the population and
    the sub-population each."""

    ctx, planned = no_cash_case(monkeypatch)
    old = pr.simulate(planned.picks, ctx.quote, 1, 199, 5, 10)
    costs = [p.cost for p in old.positions if p.bought == 6]
    assert len(costs) == 1 and abs(costs[0]) < r43.NO_CASH_COST
    result = tool.run_portfolio(ctx, Path("unused"), "BJ1", "exploration")
    mine = result["counts_traded"]["BJ1"]
    assert (mine["bought"], mine["no_cash"], mine["no_cash_days"]) == (11, 1, 1)
    for key in (tool.POPULATION, tool.SUBSET):
        other = result["counts_traded"][key]
        assert (other["bought"], other["no_cash"], other["no_cash_days"]) == (12, 2, 1)
    assert [p.bought for p in result["_positions"]].count(6) == 0
    assert all(p.cost > 0 for p in result["_positions"])
    assert result["win"]["bought"] == 11
    assert result["fill_days"] == {"days": 2}
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    line = ("：BJ1 1 檔次（1 個訊號日）、上櫃母體 2 檔次（1 個訊號日）、"
            "合格子母體 2 檔次（1 個訊號日）")  # fmt: skip
    head = "子帳戶沒有現金不買（第四十八輪實作釋義，不算進買進、勝率與期末未賣）"
    assert f"{head}{line}。" in summary
    overview = tool.overview_markdown(
        {"segment": "exploration", "round": 48, "round_size": 1, "cumulative": 95,
         "definitions_sha256": "0" * 64, "hypotheses": {"BJ1": tool._row(result)},
         "command": "x", "copy": {"latest": "x", "alembic": "x"},
         "min_t": tool.MIN_T, "read_until": "2019-12-31"},
        "0" * 64,
    )  # fmt: skip
    assert f"- {head}{line}" in overview


def test_the_limits_by_date():
    """#922: ±10 % from 2015-06-01 (the engine's); BJ1 is all after it."""

    assert er.daily_limit(date(2017, 4, 27)) == Fraction(1, 10)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert {"LIMIT_BEFORE_WIDENING", "LIMIT_WIDENED_ON", "LIMIT"} <= set(
        tool.definitions.__code__.co_names
    )


def test_the_exploration_loads_nothing_after_its_end(monkeypatch, tmp_path):
    ends = []

    def spy(db, start, end, raw_dir):
        ends.append((start, end))
        raise RuntimeError("stop")

    monkeypatch.setattr(tool, "load", spy)
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BJ1"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_first_t_is_2017_04_27():
    """第 5 點: no list before 2017-04-27; its window reads 2017-04-21.."""

    days = weekdays(date(2017, 3, 1), 80, skip={date(2017, 4, 3), date(2017, 4, 4)})
    first, _last = tool.segment_window(days, "exploration", tool.HYPOTHESES["BJ1"])
    assert days[first - 1] == date(2017, 4, 27)
    at = first - 1
    assert tool.window(days, at)[0] == date(2017, 4, 21)
    rows = [wrow(1, d, 100, 10) for d in days]
    ctx = ctx_of([flat(1, sessions=days)], rows, sessions=days)
    on = plan(ctx, first, first + 3)
    assert sorted(on.picks) == [first, first + 1, first + 2, first + 3]
    assert on.signal_days == 4


def test_the_exploration_does_not_see_after_its_end():
    """改了 2019-12-31 以後的權證列，探索段的結果不變: the last signal date
    is 2019-12-30 and the rows after T are not read."""

    days = weekdays(date(2019, 10, 1), 80, skip={date(2020, 1, 1)})
    spec = tool.HYPOTHESES["BJ1"]
    _f, last = tool.segment_window(days, "exploration", spec)
    assert days[last - 1] == date(2019, 12, 30) and days[last] == date(2019, 12, 31)
    base = [
        wrow(i, d, 100, 10 * i) for i in (1, 2) for d in days if d <= days[last - 1]
    ]
    after = [
        wrow(i, d, 1, 999 * (3 - i)) for i in (1, 2) for d in days if d > days[last - 1]
    ]
    items = [flat(i, sessions=days) for i in (1, 2)]
    one = plan(ctx_of(items, base, sessions=days), last - 4, last)
    two = plan(ctx_of(items, base + after, sessions=days), last - 4, last)
    assert one.picks == two.picks and one.rows == two.rows


def test_the_validation_starts_the_session_before_2020_01_02():
    """實作釋義「段頭的窗口」: the first T is 2019-12-31, its window reads the
    rows of 2019-12 before the segment."""

    days = weekdays(date(2019, 10, 1), 80, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(days, "validation", tool.HYPOTHESES["BJ1"])
    assert days[first - 1] == date(2019, 12, 31)
    rows = [wrow(1, date(2019, 12, 26), 100, 40), wrow(1, date(2019, 12, 31), 0, 0)]
    on = plan(ctx_of([flat(1, sessions=days)], rows, sessions=days), first)
    assert on.picks == {first: [1]}
    assert on.rows[0]["put_share_5"] == f"{40 / 140:.8f}"


# --- the listed parts by hand ------------------------------------------------------


def test_the_counts_by_hand():
    """第 11 點: p10／p50／p90 by round37_research.percentile, ≤ 10 days."""

    out = tool.count_summary({"2018": [3, 12, 7, 10, 15], "2019": [20]})
    assert out["2018"] == {"days": 5, "p10": 3, "p50": 10, "p90": 15,
                           "at_most_n_days": 3, "at_most_n": 0.6}  # fmt: skip
    assert out["all"]["days"] == 6 and out["all"]["p90"] == 20


def test_the_sub_population_and_the_few_days():
    rows = [wrow(i, D[T], 100, i) for i in range(1, 8)]
    on = plan(ctx_of([flat(i) for i in range(1, 9)], rows), T + 1, T + 2)
    assert on.subset[T + 1] == on.picks[T + 1] == list(range(1, 8))
    assert on.few == [(D[T].isoformat(), 7), (D[T + 1].isoformat(), 0)]
    assert on.apart["no_list"] == 1  # T+1 has no row on its day


def test_the_gaps_by_hand():
    """第 11 點, 資料限制: a gap's warrants by instrument_id NULL, the reason
    and the name's short name; its (T, name) when the named underlying is
    in T's population; the days of a gap that names none; old_name_format
    after 2017-04-20."""

    issues = [
        tool.Issue("凱美元01購01", D[T - 2], D[T + 2], "call", "ambiguous_name"),
        tool.Issue("凱美元02購01", D[T + 10], D[T + 20], "call", "ambiguous_name"),
        tool.Issue("凱美元03牛01", D[0], D[70], "bull", "ambiguous_name"),  # not a day
        tool.Issue(
            "凱美元04購01", D[0], D[70], "call", "no_name_match"
        ),  # another reason
        tool.Issue("宏大凱01售01", D[T], D[T], "put", "no_name_match"),
        tool.Issue("國泰XU", D[0], date(2017, 4, 21), "call", "old_name_format"),
        tool.Issue("國泰XV", D[0], date(2017, 4, 20), "call", "old_name_format"),
    ]
    ctx = ctx_of([flat(5317), flat(6554)], [wrow(5317, D[T], 100, 10)], issues=issues)
    on = plan(ctx, T + 1, T + 3)  # T, T+1, T+2
    assert on.gaps == {"凱美": Counter(signal_days=3, names=3),
                       "宏大": Counter(signal_days=1, names=0)}  # fmt: skip
    gaps = {g.label: g for g in tool.gaps_of(issues)}
    assert gaps["凱美"].warrants == 3 and gaps["宏大"].warrants == 1
    assert tool.old_format(ctx) == 1
    days = tool.gap_days(ctx, "exploration")  # the sessions to 2019-12-31
    assert days["凱美"] == {"warrants": 3, "days": 5 + 11}
    assert days["宏大"] == {"warrants": 1, "days": 1}


def ratios(values):
    """short_balance ÷ margin_balance per bar."""

    return {"short_balance": [v * 100 for v in values], "margin_balance": [100.0] * 80}


def test_the_b1_overlap_and_the_ratio_by_hand():
    """第 11 點: B1's list is round9_research.rank on the common population
    of both exchanges (B1's own), its first 20; the share's denominator is
    BJ1's names; a T before B1's start or without a BJ1 list is not in it."""

    tpex = [flat(i, chips=ratios([0.01 * i] * 80)) for i in range(1, 13)]
    twse = [flat(i, chips=ratios([0.5 + 0.01 * i] * 80)) for i in range(100, 115)]
    instruments = {i: TWSE_STOCK for i in range(100, 115)}
    # BJ1: 1..10 (puts 0..9); B1's first 20: 100..114 and 12, 11, 10, 9, 8
    rows = [wrow(i, D[T], 100, i - 1) for i in range(1, 11)]
    ctx = ctx_of(tpex + twse, rows, instruments)
    on = plan(ctx, T + 1, T + 2)
    b1 = [row[0] for row in r9.rank(ctx, r9.HYPOTHESES["B1"], D[T],
                                     lib.universe(ctx.panel, D[T], 1000)).rows]  # fmt: skip
    assert set(b1[:20]) == {*range(100, 115), 12, 11, 10, 9, 8}
    assert on.overlap["B1"] == {"2018": [3 / 10]}
    assert on.overlap["margin"] == {"2018": [pytest.approx(0.055)]}  # 0.01..0.10
    assert on.apart["no_list"] == 1 and on.apart["before_b1"] == 0
    start = ex.start_index(D, r9.HYPOTHESES["B1"]["start"])
    assert start is not None and start <= T


def test_the_b1_start_leaves_a_day_out(monkeypatch):
    monkeypatch.setitem(
        r9.HYPOTHESES, "B1", {**r9.HYPOTHESES["B1"], "start": ("date", D[T + 1])}
    )
    on = plan(ctx_of([flat(1)], [wrow(1, D[T], 100, 1)]), T + 1)
    assert on.apart["before_b1"] == 1 and on.overlap["B1"] == {}


def test_an_empty_b1_list_leaves_the_day_out(monkeypatch):
    """第 11 點: a T whose B1 list is empty is not in the overlap, counted."""

    monkeypatch.setattr(r9, "rank", lambda *a, **k: SimpleNamespace(rows=[]))
    on = plan(ctx_of([flat(1)], [wrow(1, D[T], 100, 1)]), T + 1)
    assert on.picks == {T + 1: [1]}
    assert on.apart["b1_empty"] == 1 and on.overlap["B1"] == {}
    assert on.apart["before_b1"] == 0 and on.apart["no_list"] == 0


def test_bj2_by_hand():
    """第 11 點 (BJ2 那一點的 wv_20): Σ amounts ÷ Σ turnover over T−19..T; a
    day without a bar is 0 turnover; a turnover not available (NaN) or a
    NULL amount has no value."""

    closes = [10.0] * 80
    closes[T - 5] = None
    item = series(1, closes)
    turnover = {1: array("d", [1000.0] * len(item.dates)),
                2: array("d", [1000.0] * 80), 3: array("d", [1000.0] * 80)}  # fmt: skip
    turnover[2][T - 3] = math.nan
    rows = [wrow(1, D[T - 19], 300, 100), wrow(1, D[T - 20], 9999, 9999),
            wrow(1, D[T], 500, 100), wrow(3, D[T], 1, None)]  # fmt: skip
    ctx = ctx_of([item, flat(2), flat(3)], rows, turnover=turnover)
    # (400 + 600) ÷ (19 bars × 1000)
    assert tool.wv_20(ctx, 1, D, T) == pytest.approx(1000 / 19000)
    assert tool.wv_20(ctx, 2, D, T) is None
    assert tool.wv_20(ctx, 3, D, T) is None


def test_the_units_rank_correlation_by_hand():
    """第 11 點: the units' share against the amounts' on T's eligible names;
    a NULL volume leaves a name out; fewer than 3 leaves the day out."""

    rows = [
        wrow(1, D[T], 90, 10, cv=10, pv=90),
        wrow(2, D[T], 80, 20, cv=20, pv=80),
        wrow(3, D[T], 70, 30, cv=30, pv=70),
        (4, D[T], 60, 40, 1, None, 60, 1),  # call_volume NULL
    ]
    on = plan(ctx_of([flat(i) for i in range(1, 5)], rows), T + 1)
    assert on.overlap["units"] == {"2018": [pytest.approx(-1.0)]}
    assert on.apart["units_missing"] == 1
    few = plan(ctx_of([flat(1), flat(2)], rows[:2]), T + 1)
    assert few.overlap["units"] == {} and few.apart["units_days_missing"] == 1


def test_the_coverage_estimates_by_hand():
    """--coverage-only: the invested share without prices (5 accounts, 10
    names each)."""

    filled = {1: 10, 2: 5}
    # s=1: 1.0/5; s=2..5: (1.0 + 0.5)/5; s=6: 0.5/5; s=7..10: 0
    expected = (0.2 + 4 * 0.3 + 0.1) / 10
    assert tool.invested_estimate(filled, 1, 10, 5, 10) == pytest.approx(expected)


def test_the_questions_before_the_exploration():
    sessions = weekdays(date(2017, 4, 27), 700)
    result = {
        "null_rows": 0, "few": [], "old_format": 0,
        "sample": {"2018": dict(zip(tool.REGISTERED_YEAR_KEYS,
                                    tool.REGISTERED_YEARS["2018"][1:]))},
        "gap_days": {"凱美": {"warrants": 137, "days": 482}},
    }  # fmt: skip
    q = tool.questions(result, "exploration", sessions)
    assert not any(cell[2] for row in q["years"].values() for cell in row.values())
    assert q["gaps"]["凱美"]["days"] == [482, 482, False]
    assert q["days"][1] == 662
    result["sample"]["2018"]["eligible"] = 30  # 34.5: −13 %
    result["gap_days"]["凱美"]["days"] = 0
    q = tool.questions(result, "exploration", sessions)
    assert q["years"]["2018"]["eligible"][2] is True
    assert q["gaps"]["凱美"]["days"][2] is True and q["ask"] is True
    assert tool._differs(1, 0) is True and tool._differs(0, 0) is False
    rows = tool.row_questions({**tool.REGISTERED_ROWS})
    assert rows["ask"] is False
    rows = tool.row_questions({**tool.REGISTERED_ROWS, "null_amount": 1})
    assert rows["ask"] is True and rows["null_amount"] == [1, 0, True]


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.464, "前瞻觀察"), (3.466, "前瞻觀察"),
     (3.467, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_467(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 500
STOCKS = range(1, 25)
TWSE_ID = 30
ETF_ID = 31
DELISTED = {25: 300, 27: 400}  # the last bar's index, one in each segment
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2016, 6, 1), N_SESSIONS)


DAYS = trading_days()


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(N_SESSIONS):
        close = round(previous * (1 + 0.003 + 0.02 * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def warrant_rows(ids, payload: int) -> list[dict]:
    """Most days a row per underlying (a TWSE stock and an ETF too):
    amounts with zeros, a put listed most days."""

    out = []
    for t, day in enumerate(DAYS):
        for i in ids:
            if t > DELISTED.get(i, N_SESSIONS) or noise(i, t, "w") < -0.4:
                continue
            put_count = (
                0 if noise(i, t, "c") < -0.3 else 1 + int(4 * (noise(i, t, "n") + 0.5))
            )
            call = (
                int(10_000 * (noise(i, t, "a") + 0.5)) if noise(i, t, "z") > -0.4 else 0
            )
            put = int(5_000 * (noise(i, t, "p") + 0.5)) if put_count else 0
            out.append(
                {"instrument_id": i, "trade_date": day, "call_count": 2,
                 "call_volume": call // 3, "call_amount": call, "call_new": 0,
                 "call_issued_units": None, "put_count": put_count,
                 "put_volume": put // 2, "put_amount": put, "put_new": 0,
                 "put_issued_units": None, "source": SOURCE, "rule_version": V2,
                 "data_as_of": day, "raw_payload_id": payload}
            )  # fmt: skip
    return out


def issue_rows(payload: int) -> list[dict]:
    def one(symbol, name, first, last, kind, reason, iid=None):
        return {"exchange": "TPEx", "symbol": symbol, "name": name, "first_date": first,
                "last_date": last, "listed_before": False, "kind": kind,
                "instrument_id": iid, "unmatched_reason": reason, "rule_version": V2,
                "source": SOURCE, "raw_payload_id": payload}  # fmt: skip

    return [
        one("700001", "凱美元01購01", DAYS[200], DAYS[260], "call", "ambiguous_name"),
        one("700002", "國泰XU", DAYS[0], date(2017, 4, 20), "call", "old_name_format"),
        one("700003", "宏大凱01購01", DAYS[360], DAYS[380], "call", "no_name_match"),
        one("700004", "元大01購01", DAYS[0], DAYS[400], "call", None, 1),
    ]


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, TWSE_ID, ETF_ID]
    kinds = {TWSE_ID: TWSE_STOCK, ETF_ID: TPEX_ETF}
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
                {"id": i, "exchange": kinds.get(i, TPEX_STOCK)[0], "symbol": f"{i}",
                 "name": f"N{i}", "instrument_type": kinds.get(i, TPEX_STOCK)[1],
                 "status": "delisted" if i in DELISTED else "active"}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
        for i in ids:
            prices = path(i)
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
        for t, day in enumerate(days):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(WarrantUnderlyingDaily), warrant_rows(ids, payload.id))
        db.execute(insert(Warrant), issue_rows(payload.id))
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round48") / "stock.db")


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
    """The exploration's first T 2017-04-27 is DAYS[236]; the segments end
    at DAYS[349], DAYS[429] and DAYS[499]."""

    segments = {
        "exploration": (None, DAYS[349]),
        "validation": (DAYS[350], DAYS[429]),
        "used": (DAYS[430], DAYS[499]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(r14, "SEGMENTS", segments)  # segment_window's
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BJ1") -> int:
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
    data["hypotheses"]["BJ1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def execute(db: Path, sql: str) -> None:
    con = sqlite3.connect(db)
    con.execute(sql)
    con.commit()
    con.close()


def test_the_synthetic_copy_starts_on_2017_04_27():
    assert DAYS[236] == date(2017, 4, 27)


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round48_research", "1501", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (48, 1, 95)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.467)
    assert report["read_until"] == DAYS[349].isoformat()
    row_ = report["hypotheses"]["BJ1"]
    assert row_["engine"] == "portfolio" and row_["fill_days"]["days"] > 0
    assert 0 < row_["invested"] <= 1  # 第 11 點: the simulation's
    assert row_["subset_excess"]["mean"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 95 個" in text_ and "驗證段 t ≥ 3.467" in text_
    for key in ("summary_only", "BJ1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BJ1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BJ1", "round48_research", 48, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "BJ1" / file).is_file(), file
    summary = (out / "BJ1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BJ1_survivor"]
    assert tool.DEGENERATE["BJ1"] in summary and tool.LIMITS["BJ1"] in summary
    for key in ("years", "counts", "subset", "gaps", "b1", "bj2", "units", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "BJ1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    first_signal = picks[1].split(",")[0]
    assert first_signal == "2017-04-27"
    tables = read_json(out / "BJ1" / "tables.json")
    years = tables["years"]
    assert sum(row["eligible"] for row in years.values()) > 0
    assert sum(row.get("other", 0) for row in years.values()) > 0  # TWSE, ETF
    assert tables["gaps"]["凱美"]["signal_days"] > 0
    assert tables["overlap"]["B1"]["days"] > 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BJ1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


@pytest.mark.parametrize("table", ["warrant_underlying_daily", "warrants"])
def test_the_exploration_needs_the_tables(copied, tmp_path, monkeypatch, capsys, table):
    execute(copied, f"drop table {table}")
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


@pytest.mark.parametrize("table", ["warrant_underlying_daily", "warrants"])
def test_the_validation_needs_the_tables(
    explored, tmp_path, monkeypatch, capsys, table
):
    db, out = explored
    report = passed_report(out, tmp_path)
    execute(db, f"drop table {table}")
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "v").exists()
    assert not [e for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
                if e["segment"] == "validation"]  # fmt: skip


def test_coverage_only_runs_without_the_tables(copied, tmp_path):
    execute(copied, "drop table warrant_underlying_daily")
    execute(copied, "drop table warrants")
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert read_json(out / "coverage.json")["tables"] == {
        "warrant_underlying_daily": False, "warrants": False,
    }  # fmt: skip
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "`warrant_underlying_daily` 沒有" in md and "`warrants` 沒有" in md


def mixed(db: Path) -> None:
    execute(db, "update warrant_underlying_daily set rule_version = 'tpex_warrants_v1' "
                "where id in (1, 2, 3)")  # fmt: skip


def test_another_rule_version_refuses_every_run_before_the_data(
    explored, tmp_path, monkeypatch, capsys
):
    """實作釋義「只讀推法 v2 的列」: the exploration, the validation and
    --coverage-only refuse before loading, with the rows of each version."""

    db, out = explored
    report = passed_report(out, tmp_path)
    ledger = db.parent / ex.LEDGER_NAME
    execute(db, "delete from warrant_underlying_daily where id > 100")
    mixed(db)
    ex.write_ledger(ledger, [])  # the exploration once more, refused anyway
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    for run in (lambda: explore(db, tmp_path / "e"),
                lambda: validate(db, tmp_path / "v", report),
                lambda: explore(db, tmp_path / "c", "--coverage-only", hypotheses=None)):  # fmt: skip
        capsys.readouterr()
        assert run() == 2
        (line,) = refused(capsys)
        assert "tpex_warrants_v1: 3" in line and "tpex_warrants_v2: 97" in line
    assert loads == []
    for name in ("e", "v", "c"):
        assert not (tmp_path / name).exists()
    assert not [e for e in ex.read_ledger(ledger) if e["segment"] == "validation"]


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


def test_the_validation_runs_once_with_3_467(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BJ1", "round48_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.467
    assert validation["read_until"] == DAYS[429].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.467（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BJ1"]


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
    ``capital_reduction=True`` and puts ``load_market`` back; the warrant
    rows to the segment's last day; the gaps' warrants; the instruments."""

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
    days = {d for on in ctx.warrants.rows.values() for d in on}
    assert max(days) == DAYS[200] and min(days) == DAYS[0]
    assert sorted(i.name for i in ctx.issues) == sorted(
        ["凱美元01購01", "國泰XU", "宏大凱01購01"]
    )  # the matched one not read
    assert ctx.instruments[TWSE_ID] == TWSE_STOCK
    assert ctx.instruments[ETF_ID] == TPEX_ETF


def test_coverage_only_computes_no_return_and_the_same_counts(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", '"curves"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    assert body["tables"] == {"warrant_underlying_daily": True, "warrants": True}
    row_ = body["segments"]["exploration"]["hypotheses"]["BJ1"]
    assert set(row_["seconds"]) >= {"plan", "names", "b1", "units", "listed"}
    assert 0 < row_["invested"] <= 1
    assert set(row_["questions"]) == {"null_rows", "few", "days", "years", "gaps",
                                      "old_format", "ask"}  # fmt: skip
    assert row_["questions"]["old_format"] == 0
    assert set(row_["gap_days"]) == {gap["label"] for gap in tool.GAPS}
    state = body["row_state"]
    assert state["rows"] > 0 and state["null_amount"] == 0
    assert "TWSE/stock" in state["underlyings"] and "TPEx/etf" in state["underlyings"]
    assert body["row_questions"]["ask"] is True  # the fixture is not the registration
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "warrants",
    }  # fmt: skip
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BJ1" / "tables.json")
    for key in ("years", "counts", "months", "gaps", "overlap", "sample", "few"):
        assert row_[key] == tables[key], key
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段第 5 點的段落表對照" in md and "列的狀態" in md
    assert tool.DEGENERATE["BJ1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BJ1"])  # fmt: skip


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
