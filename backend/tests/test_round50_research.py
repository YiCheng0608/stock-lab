"""tools/research/round50_research.py: the registered BM1 (#1538).

The registered numbers (the regimes, the formula, N, the start, the blank
event days, the segments, the thresholds) are asserted as written in
docs/spec/evidence.md 第五十輪：BM1.  ``cpl``, ``cpl_chg``, the missing
reasons, the list, the account, the blank event days and the listed parts
are checked on hand-made bars and statement rows (made-up values, the
expected numbers worked out in the test); the gate ("each once") and the
reports run on a synthetic copy on a compressed calendar (``compressed``):
the segments and the floors are moved into the fixture's sessions,
everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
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
    QuarterlyStatement,
    RawPayload,
)
from app.strategies import levels

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1538#issuecomment-1"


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
im = _tool("industry_members")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r23 = _tool("round23_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
tool = _tool("round50_research")
NAMES = ("BM1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), *range(46, 50))),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bm1 = h["BM1"]
    assert bm1["engine"] == "events" and bm1["rule"] == "quarterly"
    assert bm1["keys"] == (("cpl_chg", r5.HIGH),)
    assert bm1["top"] == 20 and bm1["hold"] == "next_event"
    assert bm1["start"] == ("date", date(2014, 5, 15))
    assert bm1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        50,
        1,
        97,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.473
    assert round(ex.validation_min_t(97), 3) == 3.473
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "5c2be420" and tool.DESIGN == "1538"
    assert tool.DECISION.endswith("issues/1533#issuecomment-7640396927")
    assert tool.FIRST_SIGNAL == date(2014, 5, 15)
    assert tool.MIN_LOTS == 1000.0
    assert (tool.OLD_LAST, tool.NEW_FIRST) == (date(2017, 12, 31), date(2018, 3, 31))
    assert (tool.ADVANCE, tool.CONTRACT, tool.ASSETS) == (
        "advance_receipts", "contract_liabilities_current", "total_assets",
    )  # fmt: skip
    columns = set(QuarterlyStatement.__table__.columns.keys())
    assert set(tool.NEEDED_COLUMNS) <= columns
    for unread in ("contract_liabilities_noncurrent",):
        assert unread not in tool.NEEDED_COLUMNS and unread in tool.UNREAD
    assert tool.FINANCIAL_CODES == ("basi", "fh", "ins", "bd")
    assert tool.LAG == 4 and tool.ASSETS_MIN == 0.0
    assert tool.CAPITAL_REDUCTION is True
    assert tool.REGISTERED_DAYS == {
        "exploration": 1385,
        "blank": 245,
        "validation": 1153,
    }
    assert tool.BLANK_DAYS == (date(2018, 5, 15), date(2018, 8, 14), date(2018, 11, 14),
                               date(2019, 4, 1))  # fmt: skip
    assert tool.REGISTERED_EVENTS == {"exploration": (23, 19), "validation": (19, 19)}
    assert tool.REGISTERED_ACCOUNTS == {"exploration": {"advance": 16, "contract": 3},
                                        "validation": {"advance": 0, "contract": 19}}  # fmt: skip
    assert [row[2:] for row in tool.REGISTERED_RANGES] == [
        (66, 131),
        (226, 235),
        (261, 491),
    ]
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.quarter_events is r14.quarter_events
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool._known is r15._known and tool._quarter_back is r15._quarter_back
    assert tool.overlap_share is r10.overlap_share
    assert tool.foreign_late is r23.foreign_late
    assert tool.delisted_by_year is r23.delisted_by_year
    assert "universe" in tool.plan_bm1.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert {"load_quarter_statements", "read_members", "build_context",
            "load_statuses"} <= set(tool.load.__code__.co_names)  # fmt: skip
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "ms.group_members" in inspect.getsource(tool.industries_of)


def _swap(key: str, value):
    return {"BM1": {**tool.HYPOTHESES["BM1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1538 AC-2: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.470),
        # 第 2、3 點: the table, the fields, the regimes
        (tool, "STATEMENT_TABLE", "quarterly_statement"),
        (tool, "STATEMENT_SOURCE", "mops_t163sb05"),
        (tool, "ADVANCE", "current_advances"),
        (tool, "CONTRACT", "contract_liabilities_noncurrent"),
        (tool, "ASSETS", "total_liabilities"),
        (tool, "UNREAD", ()),
        (tool, "NEEDED_COLUMNS", tool.NEEDED_COLUMNS[:-1]),
        (tool, "INDUSTRY_KEY", "report_format"),
        (tool, "OLD_LAST", date(2018, 3, 31)),
        (tool, "NEW_FIRST", date(2019, 3, 31)),
        (tool, "REGIME_RULE", "by announcement_date"),
        # 第 4～6 點: q − 4, the latest quarter, the formula, the missing
        (tool, "LAG", 1),
        (tool, "LATEST_RULE", "any quarter"),
        (tool, "BACK_RULE", "q-4 known on T"),
        (tool, "FORMULA", "over the market value"),
        (tool, "ASSETS_MIN", -1.0),
        (tool, "FINANCIAL_CODES", ("basi", "fh")),
        (tool, "MISSING_REASONS", tool.MISSING_REASONS[:-1]),
        (tool, "MISSING_RULE", "a NULL is 0"),
        (tool, "FOREIGN_RULE", "foreign"),
        # 第 7、8 點: the order, N, the account, the blank days
        (tool, "HYPOTHESES", _swap("keys", (("cpl_chg", r5.LOW),))),
        (tool, "HYPOTHESES", _swap("top", 30)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "ORDER", "by industry"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "SALE", "sold at T+1's open"),
        (tool, "BENCHMARK", "the population on the signal days only"),
        (tool, "BLANK_RULE", "the population buys on a blank day"),
        (tool, "SUBSET_RULE", "the first 50"),
        # the tools imported: the account, the population, the loading and
        # explore_judge (explore_research), the event days and the window
        # (round14), the adjustment (round42), AF2 (round23), P2 (round15)
        (ex, "VERSION", 3),
        (r14, "VERSION", 2),
        (r42, "VERSION", 3),
        (r23, "VERSION", 2),
        (r15, "VERSION", 2),
        # 第 10 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2015, 5, 15)),
        (tool, "VALIDATION_FIRST_EVENT", date(2020, 5, 15)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2015, 5, 15)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by the signal day"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "invested": "another"}),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "TOP_INDUSTRIES", 5),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "blank": 244}),
        (tool, "BLANK_DAYS", tool.BLANK_DAYS[:-1]),
        (tool, "BLANK_SPAN", (date(2018, 5, 16), date(2019, 5, 16))),
        (tool, "REGISTERED_EVENTS", {**tool.REGISTERED_EVENTS, "validation": (19, 18)}),
        (tool, "REGISTERED_ACCOUNTS", {**tool.REGISTERED_ACCOUNTS,
                                       "exploration": {"advance": 15, "contract": 4}}),
        (tool, "REGISTERED_RANGES", tool.REGISTERED_RANGES[:-1]),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "DAYS_RULE", "the panel's sessions"),
        (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (tool, "REGIME_NAMES", {**tool.REGIME_NAMES, "advance": "預收"}),
        (tool, "REASON_NAMES", {**tool.REASON_NAMES, "stale": "舊"}),
        (ms, "MEMBERS_SHA256", "0" * 64),
        (ms, "VERSION", 2),
        (r10, "VERSION", 2),
        (r37, "VERSION", 4),
        (r5, "VERSION", 2),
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
        (tool, "CUMULATIVE", 98),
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
    # AF2's definition (the overlap's list)
    with monkeypatch.context() as m:
        m.setitem(r23.HYPOTHESES, "AF2", {**r23.HYPOTHESES["AF2"], "top": 19})
        assert tool.definitions_sha256() != before
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members", "--min-free-gb",
        "--coverage-only", "--hypotheses", "--exploration-report", "--exploration-sha256",
        "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master 61d9c7ba (#1538's start): test_round49_research's
# FROZEN with round49_research 第 1 版's own.  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BM1 reads explore_research (the
# account, the loading, the population), round14 (quarter_events,
# segment_window), round15 (_known, load_statuses), round23 (AF2), round10
# (overlap_share), round42 (reduction_adjusted), round37 (reduction_summary),
# round5 (order_key) and mainstream_research (the member table).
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
    "round48_research": (1, "66dcd53d930bd2ffb24632dcc9ab8dc855c31f7771da19183fc3d1839b50646a"),
    "round49_research": (1, "ad84afcb0eea513719fa11921d26cc7cc929d3f0aa35d2ce4527e7b881ef3d23"),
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
    assert unfrozen(folder, FROZEN, "round50_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round10_research", "round14_research", "round15_research",
     "round23_research", "round37_research", "round42_research"],
)  # fmt: skip
def test_the_tools_bm1_reads_are_the_ledgers(name):
    """AC-1: the hashes BM1 reads are the ones in the public ledger."""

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
    section = doc.split("**第五十輪 BM1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[6:]):
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.473 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round50_research.py" in section
    assert "本輪 1 個、累計 97 個" in section


# --- hand-made bars and statement rows --------------------------------------------


def weekdays(first: date, count: int, skip=(), extra=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if (day.weekday() < 5 and day not in skip) or day in extra:
            out.append(day)
        day += timedelta(days=1)
    return out


def series(iid, closes, sessions, suspended=(), volume=2_000_000.0):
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
    return item


def flat(iid, sessions, close=10.0, **kw):
    return series(iid, [close] * len(sessions), sessions, **kw)


def deadline(quarter: date) -> date:
    return {3: date(quarter.year, 5, 15), 6: date(quarter.year, 8, 14),
            9: date(quarter.year, 11, 14), 12: date(quarter.year + 1, 3, 31)}[quarter.month]  # fmt: skip


def stmt(end, advance=None, contract=None, assets=10_000.0, industry="ci",
         announced=None, foreign=False):  # fmt: skip
    return tool.Statement(announced or deadline(end), end, industry, advance, contract,
                          assets, foreign)  # fmt: skip


def member(i: int, code: str, day: date, exchange: str = "TWSE"):
    label = im.GROUP_LABELS[exchange][code]
    return ms.Member(exchange, code, label, im.group_id(label), f"S{i}",
                     im.retroactive(exchange, code, day.isoformat()))  # fmt: skip


def hand_ctx(items, statements, sessions, snapshots=None, statuses=None, quote=None):
    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    symbols = {i: ("TWSE", f"S{i}", "") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    groups = ms.build_context(SimpleNamespace(panel=panel), snapshots or {})
    return SimpleNamespace(
        panel=panel, statements=statements,
        by_end={i: tool._known(rows, date.max) for i, rows in statements.items()},
        af2=SimpleNamespace(statements={}), groups=groups, statuses=statuses or {},
        seconds=Counter(), quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def item_of(iid):
    return SimpleNamespace(instrument_id=iid)


Q, Q4 = date(2017, 6, 30), date(2016, 6, 30)  # q and q − 4 of 2017-08-14
T_DAY = date(2017, 8, 14)
# 2017-07-03 is a Monday: 2017-08-14 is the 31st session (index 30)
SESSIONS = weekdays(date(2017, 7, 3), 60)
T = SESSIONS.index(T_DAY)


def chg(rows, iid=1, day=T_DAY, quarter=Q):
    ctx = hand_ctx([], {iid: rows}, SESSIONS)
    return tool.cpl_chg(ctx, item_of(iid), day, quarter)


def test_cpl_reads_one_column_by_period_end():
    """第 3 點, 實作釋義「制度看 q 的 period_end」: ≤ 2017-12-31 the advance
    receipts, ≥ 2018-03-31 the current contract liabilities; 2018 on, the
    advance receipts with a value are not read."""

    assert tool.cpl(stmt(date(2017, 12, 31), advance=5.0, contract=7.0)) == 5.0
    assert tool.cpl(stmt(date(2018, 3, 31), advance=5.0, contract=7.0)) == 7.0
    assert tool.cpl(stmt(date(2018, 6, 30), advance=9.0, contract=None)) is None
    assert tool.regime(date(2018, 1, 31)) is None  # not a quarter's end: neither
    # q in 2018 and q − 4 in 2017: not one regime, missing
    rows = [
        stmt(date(2017, 6, 30), advance=100.0),
        stmt(date(2018, 6, 30), contract=300.0),
    ]
    got = chg(rows, day=date(2018, 8, 14), quarter=date(2018, 6, 30))
    assert (got.value, got.reason) == (None, "regime")
    assert tool.blank(date(2018, 3, 31)) and tool.blank(date(2018, 12, 31))
    assert not tool.blank(date(2017, 12, 31)) and not tool.blank(date(2019, 3, 31))


def statements_db(path: Path, rows: list[dict]) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    con = sqlite3.connect(path)
    for k, row in enumerate(rows, 1):
        values = {"id": k, "instrument_id": 1, "fiscal_period": f"F{k}",
                  "source": "mops_tifrs_zip", "raw_payload_id": 1, "data_as_of": "2020-01-01",
                  "collected_at": "2026-12-11 00:00:00",
                  "data_json": json.dumps({"industry_code": "ci"}), **row}  # fmt: skip
        con.execute(
            f"insert into quarterly_statements ({', '.join(values)}) values "
            f"({', '.join('?' for _ in values)})",
            list(values.values()),
        )
    con.commit()
    con.close()
    return path


def test_the_noncurrent_contract_liabilities_are_not_read(tmp_path):
    """第 3 點: ``contract_liabilities_noncurrent`` with a value and the
    current NULL: cpl is NULL (both quarters: both_null); the rows announced
    after the end are not read; a period_end not a quarter's end is counted."""

    db = statements_db(tmp_path / "s.db", [
        {"period_end": "2018-06-30", "announcement_date": "2018-08-14",
         "contract_liabilities_noncurrent": 50.0, "advance_receipts": 9.0,
         "total_assets": 1000.0},
        {"period_end": "2019-06-30", "announcement_date": "2019-08-14",
         "contract_liabilities_noncurrent": 70.0, "total_assets": 1000.0},
        {"period_end": "2019-09-30", "announcement_date": "2019-11-14",
         "contract_liabilities_current": 1.0, "total_assets": 1000.0},
        {"period_end": "2019-02-28", "announcement_date": "2019-05-15",
         "total_assets": 1000.0},
    ])  # fmt: skip
    rows, odd = tool.load_statements(db, {1: None}, date(2019, 8, 14))
    assert [r.period_end for r in rows[1]] == [date(2018, 6, 30), date(2019, 2, 28),
                                               date(2019, 6, 30)]  # fmt: skip
    assert odd == 1
    assert all(r.contract is None for r in rows[1])
    ctx = SimpleNamespace(statements=rows, by_end={1: tool._known(rows[1], date.max)})
    got = tool.cpl_chg(ctx, item_of(1), date(2019, 8, 14), date(2019, 6, 30))
    assert got.reason == "both_null"


def test_cpl_chg_by_hand():
    """第 4 點: (300 − 100) ÷ ((1,000 + 3,000) / 2) = 0.1; q − 4 by
    period_end, its announcement_date after T used all the same."""

    rows = [stmt(Q4, advance=100.0, assets=3000.0, announced=date(2017, 9, 1)),
            stmt(Q, advance=300.0, assets=1000.0)]  # fmt: skip
    got = chg(rows)
    assert got.value == pytest.approx(0.1)
    assert (got.now, got.back, got.assets, got.regime) == (
        300.0,
        100.0,
        2000.0,
        "advance",
    )
    # negative, and both quarters 0: values
    assert chg([stmt(Q4, advance=500.0), stmt(Q, advance=0.0)]).value == pytest.approx(
        -0.05
    )
    zero = chg([stmt(Q4, advance=0.0), stmt(Q, advance=0.0)])
    assert zero.value == 0.0 and zero.reason is None
    # contract liabilities, both in 2019
    q = date(2019, 6, 30)
    rows = [stmt(date(2018, 6, 30), contract=200.0, advance=1e9),
            stmt(q, contract=600.0, advance=1e9)]  # fmt: skip
    assert chg(rows, day=date(2019, 8, 14), quarter=q).value == pytest.approx(0.04)


@pytest.mark.parametrize(
    "rows, reason",
    [
        ([stmt(Q4, advance=1.0), stmt(date(2017, 3, 31), advance=1.0)], "stale"),
        ([stmt(Q4, advance=1.0),
          stmt(Q, advance=2.0, announced=date(2017, 8, 31), foreign=True)], "stale"),
        ([stmt(Q4, advance=1.0), stmt(Q, advance=2.0, industry="basi")], "financial"),
        ([stmt(Q4, advance=1.0), stmt(Q, advance=2.0, industry="fh")], "financial"),
        ([stmt(Q4, advance=1.0), stmt(Q, advance=2.0, industry="ins")], "financial"),
        ([stmt(Q4, advance=1.0), stmt(Q, advance=2.0, industry="bd")], "financial"),
        ([stmt(date(2016, 9, 30), advance=1.0), stmt(Q, advance=2.0)], "rows"),
        ([stmt(Q4), stmt(Q)], "both_null"),
        ([stmt(Q4, advance=1.0), stmt(Q)], "one_null"),
        ([stmt(Q4), stmt(Q, advance=2.0)], "one_null"),
        ([stmt(Q4, advance=1.0, assets=None), stmt(Q, advance=2.0)], "assets_null"),
        ([stmt(Q4, advance=1.0), stmt(Q, advance=2.0, assets=None)], "assets_null"),
        ([stmt(Q4, advance=1.0, assets=-300.0), stmt(Q, advance=2.0, assets=100.0)],
         "assets_nonpositive"),
        ([stmt(Q4, advance=1.0, assets=-100.0), stmt(Q, advance=2.0, assets=100.0)],
         "assets_nonpositive"),
    ],
)  # fmt: skip
def test_each_missing_reason(rows, reason):
    """第 6 點, one example each (the foreign issuer's Q2 on 8/14 is stale)."""

    got = chg(rows)
    assert (got.value, got.reason) == (None, reason)


def test_the_industry_code_is_q_s_and_mim_is_computed():
    """實作釋義「產業碼看 q 那一列」: q − 4 a bank's format, q a general one:
    computed; q ``mim``: computed; q a bank's, q − 4 general: missing."""

    assert chg([stmt(Q4, advance=1.0, industry="basi"), stmt(Q, advance=3.0)]).value
    assert chg([stmt(Q4, advance=1.0), stmt(Q, advance=3.0, industry="mim")]).value
    assert chg(
        [stmt(Q4, advance=1.0), stmt(Q, advance=3.0, industry="basi")]
    ).reason == ("financial")


def valued_rows(value: float):
    """q − 4 0, q ``value`` × 10,000 over assets 10,000: cpl_chg = value."""

    return [stmt(Q4, advance=0.0), stmt(Q, advance=value * 10_000.0)]


def plan(ctx, first=T + 1, last=59, af2=None, **kw):
    with pytest.MonkeyPatch.context() as m:
        if af2 is not None:
            m.setattr(tool, "af2_names", lambda c, d, members, q: set(af2))
        return tool.plan_bm1(ctx, first, last, **kw)


def test_the_list_large_first_among_the_valued_and_ties_by_the_hash():
    """第 7 點: 25 valued take the first 20 large first; two of the same value
    by sha256(<T>:<instrument_id>); the missing ones are not in the
    sub-population (no fill), they stay in the population."""

    values = {i: 0.01 * i for i in range(1, 26)}
    values[24] = values[25]  # a tie
    statements = {i: valued_rows(v) for i, v in values.items()}
    statements[26] = [stmt(Q4), stmt(Q)]  # both NULL
    items = [flat(i, SESSIONS) for i in range(1, 27)]
    on = plan(hand_ctx(items, statements, SESSIONS))
    tie = sorted((24, 25), key=lambda i: pr.tie_break(T_DAY, i))
    assert on.picks[T + 1] == [*tie, *range(23, 5, -1)]
    assert on.subset[T + 1] == list(range(1, 26))
    assert on.population[T + 1] == list(range(1, 27))
    (event,) = on.events
    assert (event["valued"], event["names"], event["both_null"]) == (25, 20, 1)
    assert on.signal_days == 1 and on.event_days == 1
    assert on.accounts == Counter(advance=1)


def test_the_missing_reasons_are_counted_apart():
    statements = {
        1: [stmt(Q4, advance=1.0), stmt(date(2017, 3, 31), advance=1.0)],  # stale
        2: [stmt(Q4, advance=1.0),
            stmt(Q, advance=2.0, announced=date(2017, 8, 31), foreign=True)],  # stale, foreign
        3: [stmt(Q4, advance=1.0), stmt(Q, advance=2.0, industry="ins")],
        4: [stmt(Q)],  # rows
        5: [stmt(Q4), stmt(Q)],
        6: [stmt(Q4, advance=1.0), stmt(Q)],
        7: [stmt(Q4, advance=1.0, assets=None), stmt(Q, advance=2.0)],
        8: [stmt(Q4, advance=1.0, assets=-50.0), stmt(Q, advance=2.0, assets=10.0)],
        9: valued_rows(0.0),  # both 0: valued, 0
        10: [stmt(Q4, advance=0.0), stmt(Q, advance=0.0)],
    }  # fmt: skip
    items = [flat(i, SESSIONS) for i in range(1, 12)]  # 11 without rows: stale
    on = plan(hand_ctx(items, statements, SESSIONS))
    (e,) = on.events
    assert {k: e[k] for k in tool.MISSING_REASONS} == {
        "stale": 3, "financial": 1, "regime": 0, "rows": 1, "both_null": 1,
        "one_null": 1, "assets_null": 1, "assets_nonpositive": 1,
    }  # fmt: skip
    assert (e["members"], e["arrived"], e["valued"], e["names"]) == (11, 8, 2, 2)
    assert (e["zero_subset"], e["zero_names"], e["foreign_stale"]) == (2, 2, 1)
    assert on.subset[T + 1] == [9, 10] and len(on.population[T + 1]) == 11


def quote_of(prices, locked=(), suspended=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        tradable = (instrument_id, s) not in suspended
        return pr.Quote(
            found[0], found[1], tradable, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_account_by_hand():
    """第 7 點: each name 1/20 of T+1's cash; 15 names leave 5/20 in cash, not
    filled; a name without a bar, suspended or locked up leaves its share in
    cash (not filled); held to the next event day's close (the last one past the
    end: unsold); the population 1/n each."""

    names = list(range(1, 16))
    prices = {(i, s): (10.0, 10.0) for i in range(1, 18) for s in range(0, 30)}
    del prices[(3, 1)]  # no bar at T+1
    planned = tool.Plan(picks={1: names, 11: [16]}, population={1: [*names, 16, 17], 11: [17]},
                        subset={1: names, 11: [16]}, dues={1: 10, 11: 21})  # fmt: skip
    ctx = SimpleNamespace(quote=quote_of(prices, locked={(2, 1)}, suspended={(4, 1)}))
    mine, population, subset = tool.engines(ctx, "BM1", planned, 1, 20)
    first = [p for p in mine.positions if p.bought == 1]
    assert len(first) == 12 and {p.instrument_id for p in first} == set(names) - {
        2,
        3,
        4,
    }
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert all((p.due, p.sold, p.how) == (10, 10, "close") for p in first)
    assert mine.counts["limit_up"] == 1
    assert mine.counts["not_tradable"] == 2  # 3 without a bar, 4 suspended
    assert mine.invested[0] == pytest.approx(12 / 20, abs=0.01)  # after the costs
    second = [p for p in mine.positions if p.bought == 11]
    assert second[0].cost == pytest.approx(mine.equity[10 - 1] / 20)
    assert mine.counts["unsold"] == 1 and second[0].sold is None  # due 21 > 20
    pop = [p for p in population.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 17) for p in pop) and len(pop) == 14
    sub = [p for p in subset.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 15) for p in sub)


def limit_market(day: date) -> tuple[object, int]:
    """Two names at 100 the session before ``day``, both at 107 on ``day``."""

    sessions = [
        date(2015, 5, 28),
        date(2015, 5, 29),
        date(2015, 6, 1),
        date(2015, 6, 2),
    ]
    at = sessions.index(day)
    items = {}
    for i in (1, 2):
        closes = [100.0 if k < at else 107.0 for k in range(len(sessions))]
        items[i] = series(i, closes, sessions)
    listed = {d: [1, 2] for d in sessions}
    symbols = {i: ("TWSE", f"S{i}", "") for i in items}
    panel = lib.Panel(sessions, items, listed, {}, symbols)
    zero = array("d", [0.0] * len(sessions))
    raw = {i: (item.low, item.high, item.close, zero) for i, item in items.items()}
    return pr.Market(panel, raw, {1: "stock", 2: "stock"}, levels), at


@pytest.mark.parametrize(
    "day, locked", [(date(2015, 5, 29), True), (date(2015, 6, 1), False)]
)
def test_a_name_locked_up_at_its_dates_limit_is_cash(day, locked):
    """實作釋義「漲跌幅依日期」, one example each: 107 over 100 is locked up
    at ±7 % on 2015-05-29 and not at ±10 % on 2015-06-01."""

    market, at = limit_market(day)
    assert market.quote(1, at).locked_up is locked
    planned = tool.Plan(picks={at: [1, 2]}, population={at: [1, 2]},
                        subset={at: [1, 2]}, dues={at: at})  # fmt: skip
    mine, _population, _subset = tool.engines(market, "BM1", planned, at, at)
    assert len(mine.positions) == (0 if locked else 2)
    assert mine.counts.get("limit_up", 0) == (2 if locked else 0)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)


def test_the_event_days():
    """K2's event days: not a session, the next one; a Saturday make-up
    session is skipped; the exploration's first T is 2014-05-15 (equity from
    the next session), the validation's 2020-03-31."""

    days = weekdays(date(2017, 7, 3), 120, skip={date(2017, 8, 14)},
                    extra={date(2017, 11, 18)})  # fmt: skip
    found = [(days[at], q) for at, q in tool.quarter_events(days)]
    assert (date(2017, 8, 15), date(2017, 6, 30)) in found
    assert (date(2017, 11, 14), date(2017, 9, 30)) in found
    saturday = weekdays(date(2018, 3, 1), 40, extra={date(2018, 3, 31)})
    assert (date(2018, 4, 2), date(2017, 12, 31)) in [
        (saturday[at], q) for at, q in tool.quarter_events(saturday)
    ]
    spec = tool.HYPOTHESES["BM1"]
    early = weekdays(date(2014, 1, 2), 200)
    first, _last = tool.segment_window(early, "exploration", spec)
    assert (early[first - 1], early[first]) == (date(2014, 5, 15), date(2014, 5, 16))
    later = weekdays(date(2019, 10, 1), 200, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(later, "validation", spec)
    assert later[first - 1] == date(2020, 3, 31) == tool.VALIDATION_FIRST_EVENT


# 2018-03-01 .. 2019-06-28: the blank event days and the one after them
BLANK_SESSIONS = weekdays(date(2018, 3, 1), 345)


def blank_rows(i: int) -> list:
    rows = []
    for year in (2016, 2017, 2018, 2019):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            end = date(year, month, day)
            if end > date(2019, 3, 31):
                continue
            value = 100.0 * i + end.month + 10 * (year - 2016)
            rows.append(stmt(end, advance=value if year <= 2017 else 1e9,
                             contract=value if year >= 2018 else None))  # fmt: skip
    return rows


def test_the_blank_event_days_leave_both_sides_in_cash():
    """第 8 點, 實作釋義「空窗的帳戶」: on 2018-05-15, 08-14, 11-14 and
    2019-04-01 neither BM1 nor the population buys; 2018-04-02's positions
    are sold at 2018-05-15's close; both are in cash to 2019-05-15's close and
    buy again at 2019-05-16's open; the blank days count in the segment."""

    sessions = BLANK_SESSIONS
    items = [flat(i, sessions) for i in (1, 2, 3)]
    statements = {i: blank_rows(i) for i in (1, 2, 3)}
    ctx = hand_ctx(items, statements, sessions)
    at = sessions.index(date(2018, 4, 2))
    first, last = at + 1, len(sessions) - 1
    on = plan(ctx, first, last)
    days = [sessions[s - 1] for s in on.picks]
    assert days == [date(2018, 4, 2), *tool.BLANK_DAYS, date(2019, 5, 15)]
    assert on.blank == [d.isoformat() for d in tool.BLANK_DAYS]
    for day in tool.BLANK_DAYS:
        s = sessions.index(day) + 1
        assert on.picks[s] == [] and on.population[s] == [] and on.subset[s] == []
    assert on.dues[first] == sessions.index(date(2018, 5, 15))
    assert on.signal_days == 2 and on.event_days == 6
    assert on.accounts == Counter(advance=1, contract=1)
    assert [e["account"] for e in on.events] == [
        "advance",
        None,
        None,
        None,
        None,
        "contract",
    ]
    assert [e["regime"] for e in on.events] == [0, 3, 3, 3, 3, 0]  # the missing reason
    prices = {(i, s): (10.0, 10.0 + 0.01 * s) for i in (1, 2, 3)
              for s in range(len(sessions))}  # fmt: skip
    ctx.quote = quote_of(prices)
    mine, population, _subset = tool.engines(ctx, "BM1", on, first, last)
    sold = sessions.index(date(2018, 5, 15))
    rebought = sessions.index(date(2019, 5, 16))
    assert {p.bought for p in mine.positions} == {first, rebought}
    assert {p.bought for p in population.positions} == {first, rebought}
    assert all(p.sold == sold for p in population.positions if p.bought == first)
    for curve in (mine.equity, population.equity):
        window = curve[sold - first : rebought - first]
        assert len(set(window)) == 1  # in cash: flat


def test_fewer_than_20_valued_leave_cash_and_the_population_buys():
    """實作釋義「空窗的帳戶」: only the 4 blank days are blank; another event
    day with 3 valued names buys them (17/20 in cash) and the whole
    population."""

    statements = {i: valued_rows(0.01 * i) for i in (1, 2, 3)}
    items = [flat(i, SESSIONS) for i in range(1, 9)]
    on = plan(hand_ctx(items, statements, SESSIONS))
    assert on.picks[T + 1] == [3, 2, 1] and on.population[T + 1] == list(range(1, 9))
    assert on.blank == []


def test_a_signal_day_without_valued_names_leaves_bm1_in_cash_only():
    """實作釋義「空窗的帳戶」: a day not blank with no valued name: BM1 buys
    nothing, the population buys all of it."""

    statements = {i: [stmt(Q4), stmt(Q)] for i in (1, 2, 3)}  # both NULL
    items = [flat(i, SESSIONS) for i in (1, 2, 3)]
    on = plan(hand_ctx(items, statements, SESSIONS))
    assert on.picks[T + 1] == [] and on.subset[T + 1] == []
    assert on.population[T + 1] == [1, 2, 3] and on.blank == []
    assert on.signal_days == 0 and on.event_days == 1


def test_negative_and_zero_values_are_ordered_by_value():
    """第 6 點: a negative cpl_chg and 0 (both quarters 0) are values, large
    first: 0.02, 0, −0.01, −0.03."""

    statements = {
        1: valued_rows(-0.01),
        2: [stmt(Q4, advance=0.0), stmt(Q, advance=0.0)],
        3: valued_rows(0.02),
        4: [stmt(Q4, advance=300.0), stmt(Q, advance=0.0)],
    }
    items = [flat(i, SESSIONS) for i in (1, 2, 3, 4)]
    on = plan(hand_ctx(items, statements, SESSIONS))
    assert on.picks[T + 1] == [3, 2, 1, 4]
    assert on.events[0]["zero_subset"] == 1 and on.events[0]["zero_names"] == 1


def test_the_industries_by_hand():
    """第 11 點, 實作釋義「產業分布的取法」: a name with two codes counted in
    each; one not in the member table is unknown; the 3 largest, ties by the
    group id; the snapshot of T (snapshot_date ≤ T)."""

    statements = {i: valued_rows(0.01 * i) for i in range(1, 8)}
    items = [flat(i, SESSIONS) for i in range(1, 8)]
    d0 = SESSIONS[0]
    rows = [member(1, "24", d0), member(2, "24", d0), member(3, "24", d0),
            member(4, "24", d0), member(4, "25", d0), member(5, "25", d0),
            member(6, "01", d0)]  # fmt: skip
    later = {SESSIONS[T + 1]: [member(i, "02", SESSIONS[T + 1]) for i in range(1, 8)]}
    ctx = hand_ctx(items, statements, SESSIONS, snapshots={d0: rows, **later})
    part = tool.industries_of(ctx, T_DAY, list(range(1, 8)))
    g = {
        code: im.group_id(im.GROUP_LABELS["TWSE"][code]) for code in ("24", "25", "01")
    }
    assert part["snapshot"] == d0.isoformat()
    assert part["top"] == [[g["24"], 4], [g["25"], 2], [g["01"], 1]]
    assert part["unknown"] == 1 and part["groups"] == 3


def test_the_af2_overlap_and_the_days_not_counted():
    """第 11 點, 實作釋義「重疊比例只列出」: |BM1 ∩ AF2| ÷ BM1's names; a day
    without a BM1 list is not counted."""

    statements = {i: valued_rows(0.01 * i) for i in (1, 2, 3, 4)}
    items = [flat(i, SESSIONS) for i in range(1, 6)]
    on = plan(hand_ctx(items, statements, SESSIONS), af2={1, 2, 5})
    assert on.events[0]["af2"] == 0.5 and on.overlap == {"2017": [0.5]}
    empty = plan(hand_ctx(items, {}, SESSIONS), af2={1, 2})
    assert empty.events[0]["af2"] is None and empty.apart == 1


def test_af2_s_list_is_round23_s():
    """AF2's list: ``round23_research.accruals_4q`` small first, missing last
    by the hash, 20 (as ``round23_research.plan_events``)."""

    items = [flat(i, SESSIONS) for i in range(1, 23)]
    ctx = hand_ctx(items, {}, SESSIONS)

    def row(end, op, cfo, assets=1000.0):
        return r23.QuarterStatement(deadline(end), end, "ci", op, cfo, assets)

    ctx.af2 = SimpleNamespace(statements={
        1: [row(Q4, 10.0, 0.0), row(date(2016, 12, 31), 40.0, 0.0), row(Q, 20.0, 0.0)],
        2: [row(Q4, 10.0, 0.0), row(date(2016, 12, 31), 40.0, 0.0), row(Q, 20.0, 50.0)],
    })  # fmt: skip
    members = lib.universe(ctx.panel, T_DAY, tool.MIN_LOTS)
    names = tool.af2_names(ctx, T_DAY, members, Q)
    rest = sorted(range(3, 23), key=lambda i: pr.tie_break(T_DAY, i))[:18]
    assert names == {1, 2, *rest}


def test_the_delisted_by_year_and_the_invested_estimate():
    statements = {1: [stmt(Q)], 2: valued_rows(0.02), 3: valued_rows(0.03)}
    items = [flat(i, SESSIONS) for i in (1, 2, 3)]
    ctx = hand_ctx(items, statements, SESSIONS, statuses={1: "delisted", 2: "transferred"},
                   quote=lambda i, s: None if i == 2 else pr.Quote(10.0, 10.0, True))  # fmt: skip
    on = plan(ctx)
    by_year = tool.delisted_by_year(on.coverage)["2017"]
    assert (by_year["members"], by_year["missing"], by_year["delisted"],
            by_year["delisted_missing"]) == (3, 1, 2, 1)  # fmt: skip
    assert on.events[0]["fillable"] == 1
    assert tool.invested_estimate(on.events) == pytest.approx(1 / 20)


def test_the_questions_by_hand():
    """範圍第 4 項: the counts against the registration's."""

    sessions = weekdays(date(2014, 5, 1), 1460)
    events = [
        {"signal_date": "2014-05-15", "blank": False, "valued": 60},  # 66: −9 %
        {"signal_date": "2015-05-15", "blank": False, "valued": 59},  # −10.6 %
        {"signal_date": "2018-05-15", "blank": True, "valued": 0},
        {"signal_date": "2019-05-15", "blank": False, "valued": 19},
    ]
    result = {"window": {"event_days": 23, "signal_days": 19}, "events": events,
              "accounts": {"advance": 16, "contract": 3},
              "blank": [d.isoformat() for d in tool.BLANK_DAYS]}  # fmt: skip
    q = tool.questions(result, "exploration", sessions, 0)
    assert q["ranges"] == [
        ["2015-05-15", 59, [66, 131]],
        ["2019-05-15", 19, [226, 235]],
    ]
    assert q["few"] == [["2019-05-15", 19]]
    assert q["events"][2] is False and q["blank"][2] is False
    assert all(row[2] is False for row in q["accounts"].values())
    assert set(q["days"]) == {"exploration", "blank"}
    assert q["ask"] is True
    assert tool.questions(result, "exploration", sessions, 3)["odd_ends"] == 3


def test_the_days_count_taiex_from_the_first_t():
    days = weekdays(date(2014, 1, 2), 1600)
    n = sum(date(2014, 5, 15) <= d <= date(2019, 12, 31) for d in days)
    assert tool.segment_days(days, "exploration") == n
    blank = sum(date(2018, 5, 16) <= d <= date(2019, 5, 15) for d in days)
    assert tool.segment_days(days, "blank") == blank


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.47, "前瞻觀察"), (3.472, "前瞻觀察"),
     (3.473, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_473(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 960
STOCKS = range(1, 31)
DELISTED = {
    29: 380,
    30: 880,
}  # the last bar: 2017-06-19 (exploration), 2019-05-20 (validation)
INDEX_ID = 90
FINANCIAL = 26  # basi
NULL_ADVANCE = 27  # no advance receipts: both NULL to 2017
NO_ROWS = 28  # stale


def trading_days() -> list[date]:
    return weekdays(date(2016, 1, 4), N_SESSIONS)


DAYS = trading_days()


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(N_SESSIONS):
        close = round(previous * (1 + 0.002 + 0.02 * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def quarters() -> list[date]:
    out = []
    for year in range(2014, 2020):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            end = date(year, month, day)
            if date(2014, 12, 31) <= end <= date(2019, 6, 30):
                out.append(end)
    return out


def statement_rows() -> list[dict]:
    rows = []
    for i in STOCKS:
        if i == NO_ROWS:
            continue
        for k, end in enumerate(quarters()):
            old = end <= date(2017, 12, 31)
            advance = None if old and i == NULL_ADVANCE else (
                500.0 + 31 * ((i * 7 + k * 3) % 29) if old else 999_999.0
            )  # fmt: skip
            rows.append(
                {"instrument_id": i, "period_end": end.isoformat(), "fiscal_period": f"Q{k}",
                 "announcement_date": deadline(end).isoformat(), "advance_receipts": advance,
                 "contract_liabilities_current": None if old
                 else 800.0 + 43 * ((i * 5 + k * 2) % 31),
                 "contract_liabilities_noncurrent": 777_777.0,
                 "total_assets": 40_000.0 + 900 * i + 100 * k,
                 "operating_income_ytd": 1000.0 + 50 * i * (end.month // 3),
                 "cfo_ytd": 900.0 + 40 * i * (end.month // 3) + 30 * (k % 5),
                 "source": "mops_tifrs_zip", "raw_payload_id": 1,
                 "data_as_of": deadline(end).isoformat(),
                 "collected_at": "2026-12-12 00:00:00",
                 "data_json": json.dumps({"industry_code": "basi" if i == FINANCIAL
                                          else "mim" if i == 25 else "ci"})}
            )  # fmt: skip
    return rows


STOCK_CODES = {**{i: "24" for i in range(1, 10)}, **{i: "25" for i in range(10, 19)},
               **{i: "01" for i in range(19, 28)}}  # fmt: skip


def member_rows() -> list[list]:
    rows = []
    for day in (DAYS[0], DAYS[400]):
        codes = [(i, c) for i, c in STOCK_CODES.items()] + [(5, "14")]
        for i, code in codes:
            label = im.GROUP_LABELS["TWSE"][code]
            rows.append(
                [day.isoformat(), "TWSE", code, "", label, im.group_id(label), f"S{i}",
                 f"N{i}", im.retroactive("TWSE", code, day.isoformat())]
            )  # fmt: skip
    rows.sort()
    return rows


def write_members(folder: Path) -> Path:
    target = folder.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(member_rows(), DAYS[0].isoformat()[:7],
                                      DAYS[400].isoformat()[:7]))  # fmt: skip
    return target


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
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
                {"id": i, "exchange": "TWSE", "symbol": f"S{i}", "name": f"N{i}",
                 "instrument_type": "stock",
                 "status": "delisted" if i in DELISTED else "active"}
                for i in STOCKS
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
        for i in STOCKS:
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
        db.commit()
    engine.dispose()
    con = sqlite3.connect(path_)
    rows = statement_rows()
    keys = list(rows[0])
    con.executemany(
        f"insert into quarterly_statements ({', '.join(keys)}) values "
        f"({', '.join('?' for _ in keys)})",
        [[row[k] for k in keys] for row in rows],
    )
    con.commit()
    con.close()
    write_members(path_.parent)
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round50") / "stock.db")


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


EXPLORATION_END = date(2018, 12, 31)
VALIDATION_SPAN = (date(2019, 1, 2), date(2019, 5, 31))


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    """The exploration from the fixture's first event day (2016-03-31) to
    2018-12-31 (the 3 blank days of 2018 in it), the validation 2019-01-02～
    2019-05-31 (2019-04-01 blank, 2019-05-15), the used from 2019-06-03."""

    segments = {
        "exploration": (None, EXPLORATION_END),
        "validation": VALIDATION_SPAN,
        "used": (date(2019, 6, 3), DAYS[-1]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(r14, "SEGMENTS", segments)  # segment_window's
    floors = {"exploration": 30, "validation": 10}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(ms, "MEMBERS_SHA256", ex.file_sha256(ms.members_path(db)))
    monkeypatch.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)


def copy_of(db: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "copy"
    folder.mkdir()
    (folder / "research-db.json").write_text(
        '{"purpose": "research_history", "issue": 692}\n', encoding="utf-8"
    )
    shutil.copytree(db.parent / ms.MEMBERS_DIR[0], folder / ms.MEMBERS_DIR[0])
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BM1") -> int:
    chosen = [] if hypotheses is None else ["--hypotheses", hypotheses]
    return one_process(
        lambda: tool.main(["--db", str(db), "--out", str(out), "--segment",
                           "exploration", "--min-free-gb", "0", *chosen, *extra])
    )  # fmt: skip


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
    compressed(monkeypatch, tmp_path, db)
    return db


@pytest.fixture(scope="module")
def explored_once(fixture_db, tmp_path_factory):
    base = tmp_path_factory.mktemp("explored")
    with pytest.MonkeyPatch.context() as m:
        db = copy_of(fixture_db, base)
        compressed(m, base, db)
        out = base / "exploration"
        assert explore(db, out) == 0
    return db, out


@pytest.fixture
def explored(explored_once, tmp_path, monkeypatch):
    db, out = explored_once
    folder = Path(shutil.copytree(db.parent, tmp_path / "copy"))
    copied_out = Path(shutil.copytree(out, tmp_path / "exploration"))
    compressed(monkeypatch, tmp_path, folder / db.name)
    return folder / db.name, copied_out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["BM1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def execute(db: Path, *sql: str) -> None:
    con = sqlite3.connect(db)
    for line in sql:
        con.execute(line)
    con.commit()
    con.close()


EXPLORATION_EVENTS = [date(2016, 3, 31), date(2016, 5, 16), date(2016, 8, 15),
                      date(2016, 11, 14), date(2017, 3, 31), date(2017, 5, 15),
                      date(2017, 8, 14), date(2017, 11, 14), date(2018, 4, 2),
                      date(2018, 5, 15), date(2018, 8, 14), date(2018, 11, 14)]  # fmt: skip


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round50_research", "1538", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (50, 1, 97)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.473)
    assert report["read_until"] == EXPLORATION_END.isoformat()
    row_ = report["hypotheses"]["BM1"]
    assert row_["engine"] == "events" and row_["subset_excess"]["mean"] is not None
    assert row_["window"]["first_signal"] == "2016-03-31"
    assert (row_["window"]["event_days"], row_["window"]["signal_days"]) == (12, 9)
    assert row_["blank"] == ["2018-05-15", "2018-08-14", "2018-11-14"]
    assert row_["accounts"] == {"advance": 9, "contract": 0}  # 2018 on: blank
    assert 0 < row_["invested"] <= 1 and row_["unsold_share"] is not None
    # the blank days in the length: every session from 2016-04-01 to the end
    days = sum(date(2016, 4, 1) <= d <= EXPLORATION_END for d in DAYS)
    assert row_["window"]["days"] == row_["days"] == days
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 97 個" in text_ and "驗證段 t ≥ 3.473" in text_
    for key in ("literature", "BM1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BM1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BM1", "round50_research", 50, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BM1" / file).is_file(), file
    summary = (out / "BM1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["literature"]
    assert lines[3] == tool.OVERLAP_NOTE["BM1_survivor"]
    assert tool.DEGENERATE["BM1"] in summary and tool.LIMITS["BM1"] in summary
    for key in ("events", "industries", "af2", "delisted", "subset", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    # the public files have counts, no symbol
    for file in ("summary.md", "tables.json"):
        assert not re.search(r"\bS\d+\b", (out / "BM1" / file).read_text("utf-8")), file
    assert not re.search(r"\bS\d+\b", text_)
    picks = (out / "BM1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BM1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == [
        d.isoformat() for d in EXPLORATION_EVENTS
    ]
    first = tables["events"][0]
    # 26 basi, 27 both NULL (advance receipts), 28 no rows (stale)
    assert (first["financial"], first["both_null"], first["stale"]) == (1, 1, 1)
    assert first["industries"]["unknown"] >= 1  # 28～30 are not in the members
    # the 2018 days: nobody valued, all regime (but the stale and the bank)
    blank = tables["events"][9]
    assert blank["blank"] and blank["valued"] == 0 and blank["names"] == 0
    assert blank["account"] is None and blank["financial"] == 1
    assert blank["regime"] == blank["members"] - blank["stale"] - 1 > 0


def test_the_blank_days_are_flat_in_the_equity(explored):
    _db, out = explored
    lines = (out / "BM1" / "equity.csv").read_text(encoding="utf-8").splitlines()[1:]
    rows = {line.split(",")[0]: line.split(",") for line in lines}
    window = [
        rows[d.isoformat()] for d in DAYS if date(2018, 5, 16) <= d <= EXPLORATION_END
    ]
    assert len({row[1] for row in window}) == 1  # BM1 in cash
    assert (
        len({row[2] for row in window}) <= 2
    )  # the population (a delayed sale at most)


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BM1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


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


def test_the_validation_runs_once_with_3_473(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BM1", "round50_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.473
    assert validation["read_until"] == VALIDATION_SPAN[1].isoformat()
    tables = read_json(tmp_path / "validation" / "BM1" / "tables.json")
    assert [(e["signal_date"], e["blank"]) for e in tables["events"]] == [
        ("2019-04-01", True), ("2019-05-15", False),
    ]  # fmt: skip
    assert tables["window"]["first_signal"] == "2019-04-01"
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.473（沒有 t 下限）" in text_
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

    def spy(db, members, start, end, raw_dir):
        alive = [ref() is not None for _s, _e, ref, _a in loads]
        ctx = real_load(db, members, start, end, raw_dir)
        loads.append((start, end, weakref.ref(ctx.panel), alive))
        return ctx

    monkeypatch.setattr(ex, "explore_judge", judge)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, VALIDATION_SPAN[1]),
        (tool.LOAD_FROM, DAYS[-1]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["used"]) == ["BM1"]
    used = read_json(tmp_path / "validation" / "BM1" / "used" / "tables.json")
    assert [e["signal_date"] for e in used["events"]] == ["2019-08-14"]


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real_load = tool.load
    ends = []

    def spy(db, members, start, end, raw_dir):
        ends.append(end)
        return real_load(db, members, start, end, raw_dir)

    monkeypatch.setattr(ex, "explore_judge", lambda stage, *a, **k: ex.FORWARD_WATCH)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "validation", passed_report(out, tmp_path)) == 0
    assert ends == [VALIDATION_SPAN[1]]
    assert "used" not in read_json(tmp_path / "validation" / "explore.json")


def test_the_exploration_loads_nothing_after_its_end(monkeypatch, tmp_path):
    ends = []

    def spy(db, members, start, end, raw_dir):
        ends.append((start, end))
        raise RuntimeError("stop")

    monkeypatch.setattr(tool, "load", spy)
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BM1"], Path("m")),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c", Path("m"))):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_panel_is_adjusted_and_the_rows_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True`` and puts ``load_market`` back; the statements
    announced to the segment's last day, AF2's too; the members' snapshots
    to the last day; the statuses."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    end = date(2017, 9, 1)
    try:
        ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                            end, tmp_path / "raw"))  # fmt: skip
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]
    last = max(row.announced for rows in ctx.statements.values() for row in rows)
    assert last == date(2017, 8, 14)
    assert (
        max(r.announced for rows in ctx.af2_statements.values() for r in rows) == last
    )
    assert ctx.groups.snapshot_days == [DAYS[0], DAYS[400]]  # 2017-07-17 ≤ the end
    assert ctx.statuses[29] == "delisted" and ctx.odd_ends == 0
    assert NO_ROWS not in ctx.statements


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
    assert not re.search(r"\bS\d+\b", dumped)
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    row_ = body["segments"]["exploration"]["hypotheses"]["BM1"]
    assert set(row_["seconds"]) >= {"plan", "cpl_chg", "af2_order", "industries"}
    assert 0 < row_["invested"] <= 1
    q = row_["questions"]
    assert set(q) == {"days", "events", "accounts", "blank", "ranges", "unranged",
                      "few", "odd_ends", "ask"}  # fmt: skip
    assert q["events"][0] == [12, 9] and q["ask"] is True  # the fixture is small
    assert q["blank"][0] == ["2018-05-15", "2018-08-14", "2018-11-14"]
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "statements", "members", "statuses",
    }  # fmt: skip
    validation = body["segments"]["validation"]["hypotheses"]["BM1"]
    assert validation["questions"]["events"][0] == [2, 1]
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BM1" / "tables.json")
    for key in ("coverage", "delisted", "overlap", "accounts", "blank"):
        assert row_[key] == tables[key], key
    simulated = [
        {k: v for k, v in e.items() if k != "invested"} for e in tables["events"]
    ]
    assert row_["events"] == simulated
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段的對照" in md
    assert tool.DEGENERATE["BM1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BM1"])  # fmt: skip


REFUSALS = {
    "no table": ("drop table quarterly_statements", "has no quarterly_statements table"),
    "no advance_receipts": ("alter table quarterly_statements drop column advance_receipts",
                            "has no advance_receipts column"),
    "no contract_liabilities_current": (
        "alter table quarterly_statements drop column contract_liabilities_current",
        "has no contract_liabilities_current column"),
}  # fmt: skip


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
@pytest.mark.parametrize("case", list(REFUSALS))
def test_the_table_and_its_columns_refuse_every_run_before_the_bars(
    explored, tmp_path, monkeypatch, capsys, mode, case
):
    db, out = explored
    report = passed_report(out, tmp_path)
    sql, words = REFUSALS[case]
    execute(db, sql)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    monkeypatch.setattr(
        ex, "read_ledger", lambda where: []
    )  # the exploration once more
    run = {
        "exploration": lambda: explore(db, tmp_path / "x"),
        "validation": lambda: validate(db, tmp_path / "x", report),
        "coverage": lambda: explore(
            db, tmp_path / "x", "--coverage-only", hypotheses=None
        ),
    }[mode]
    capsys.readouterr()
    assert run() == 2
    assert any(words in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


@pytest.mark.parametrize("mode", ["exploration", "coverage"])
def test_the_member_table_refuses(copied, tmp_path, monkeypatch, capsys, mode):
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    run = {
        "exploration": lambda: explore(copied, tmp_path / "x"),
        "coverage": lambda: explore(
            copied, tmp_path / "x", "--coverage-only", hypotheses=None
        ),
    }[mode]
    with monkeypatch.context() as m:
        m.setattr(ms, "MEMBERS_SHA256", "0" * 64)
        capsys.readouterr()
        assert run() == 2
        assert any("not the member table's" in line for line in refused(capsys))
    ms.members_path(copied).unlink()
    capsys.readouterr()
    assert run() == 2
    assert any("does not exist" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


def test_the_validation_refuses_a_changed_member_table(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    members = ms.members_path(db)
    members.write_bytes(members.read_bytes() + b" ")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert any("not the member table's" in line for line in refused(capsys))
    assert not (tmp_path / "v").exists()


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


def test_bars_after_the_exploration_do_not_change_it(explored, fixture_db, tmp_path):
    """AC-2 段落: bars and statement rows after the exploration's end changed,
    the exploration's numbers are the same."""

    _db, out = explored
    base = tmp_path / "other"
    base.mkdir()
    other = copy_of(fixture_db, base)
    end = EXPLORATION_END.isoformat()
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5 where trading_date > '{end}'",
        "update quarterly_statements set contract_liabilities_current = 1.0, "
        f"total_assets = 2.0 where announcement_date > '{end}'",
    )
    assert explore(other, base / "exploration") == 0
    mine, theirs = (
        read_json(folder / "explore.json")["hypotheses"]["BM1"]
        for folder in (out, base / "exploration")
    )
    keys = ("window", "excess", "absolute_mean", "taiex_excess", "subset_excess",
            "invested", "overlap_af2", "verdict")  # fmt: skip
    for key in keys:
        assert mine[key] == theirs[key], key
    tables = [read_json(folder / "BM1" / "tables.json")["events"]
              for folder in (out, base / "exploration")]  # fmt: skip
    assert tables[0] == tables[1]
    assert (out / "BM1" / "equity.csv").read_bytes() == (
        base / "exploration" / "BM1" / "equity.csv"
    ).read_bytes()
