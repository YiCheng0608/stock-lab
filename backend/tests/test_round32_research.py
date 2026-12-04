"""tools/research/round32_research.py: the registered AQ2 (#1264).

The registered numbers (N, start, thresholds) are asserted as written in
docs/spec/evidence.md 第三十二輪：AQ2.  The feature and the account are
checked on hand-made rows (the expected numbers worked out in the test, two
decimals); the gate ("each once") and the reports run on a synthetic copy on
a compressed calendar (``compressed``): the segments and the floors are moved
into the fixture's 700 sessions, everything else is the registered one.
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
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session

from app.models import Base, IngestionRun, Instrument, MarketBar, RawPayload

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1264#issuecomment-1"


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
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r20 = _tool("round20_research")
r23 = _tool("round23_research")
r24 = _tool("round24_research")
r25 = _tool("round25_research")
r29 = _tool("round29_research")
tool = _tool("round32_research")
NAMES = ("AQ2",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    aq2 = h["AQ2"]
    assert aq2["engine"] == "events"
    assert aq2["keys"] == (("rd_at", "high"),)
    assert (aq2["top"], aq2["hold"], aq2["start"], aq2["rule"]) == (
        20, "next_event", ("date", date(2014, 5, 15)), "quarterly",
    )  # fmt: skip
    assert aq2["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        32,
        1,
        82,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.427
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(82), 3) == 3.427
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "fcf9d3ed" and tool.DESIGN == "1264"
    assert "fcf9d3edb379377d0e6c6f7345f060705a136be2".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.RD, tool.ASSETS, tool.OPEX, tool.SELLING, tool.ADMIN) == (
        "rd_expense_ytd", "total_assets", "operating_expense_ytd",
        "selling_expense_ytd", "admin_expense_ytd",
    )  # fmt: skip
    assert (tool.OPERATING, tool.ASSETS_MIN, tool.LAG) == (
        "operating_income_ytd", 0.0, 4,
    )  # fmt: skip
    assert (tool.STATEMENT_TABLE, tool.STATEMENT_SOURCE) == (
        "quarterly_statements", "mops_tifrs_zip",
    )  # fmt: skip
    assert tool.NOT_APPLICABLE_KEY == "not_applicable"
    assert tool.FINANCIAL_CODES == ("basi", "fh", "ins", "bd")
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert tool.OVERLAPS == ("AH1", "AG2", "AB1", "AF1")
    assert tool.MISSING_ORDER == (
        "stale", "rows", "mismatch", "financial", "total_only", "no_rd_line",
        "assets_null", "assets",
    )  # fmt: skip
    # the rule strings of the order (PR #1204 review 7366139579)
    assert "both markets in one order" in tool.ORDER
    assert "financial formats not excluded" in tool.ORDER
    assert "high first" in tool.ORDER and "sha256(<T>:<instrument_id>)" in tool.ORDER
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool._known is r23._known is r15._known
    assert tool._ttm is r23._ttm and tool._year_before_q4 is r23._year_before_q4
    assert tool._quarter_back is r15._quarter_back
    assert tool.load_valuations is r23.load_valuations
    assert tool.delisted_by_year is r23.delisted_by_year
    assert tool.turnover_shares is r29.turnover_shares
    assert tool.turnover_summary is r29.turnover_summary
    assert issubclass(tool.RdStatement, r25.LevStatement)
    assert issubclass(tool.RdStatement, r23.QuarterStatement)
    assert "load_context" in tool.load.__code__.co_names
    assert {"load_statuses", "load_statements", "quarter_events"} <= set(
        tool.load.__code__.co_names
    )
    assert "quarter_events" in tool.plan_events.__code__.co_names
    assert "quarter_events" in tool.segment_window.__code__.co_names
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "turnover_60" in tool.turnover_of.__code__.co_names
    source = inspect.getsource(tool._other_value)
    for call in (
        "r25.book_lev(",
        "r24.cash_to_assets(",
        "r20.op_margin_4q(",
        "r23.pb(",
    ):
        assert call in source, call
    assert "r5.order_key(" in inspect.getsource(tool.other_names)
    assert "r5.order_key(" in inspect.getsource(tool.plan_events)
    assert "r23.foreign_late(" in inspect.getsource(tool.foreign_late)
    # the financial format is not_applicable's: fundamental_snapshots is not
    # read for it (only AB1's list reads it, through round15_research)
    for function in (tool.rd_at, tool.load_quarter_statements, tool.financial_name):
        assert "fundamental_snapshots" not in inspect.getsource(function)
        assert "report_format" not in inspect.getsource(function)


def _swap(key: str, value):
    return {"AQ2": {**tool.HYPOTHESES["AQ2"], key: value}}


def _other(module, name: str, key: str, value):
    return {**module.HYPOTHESES, name: {**module.HYPOTHESES[name], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1264 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.427
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.424),
        # AQ2: the table, source and fields, the availability, the latest
        # quarter, TTM, the mean of q and q-4, the formula
        (tool, "STATEMENT_TABLE", "fundamental_snapshots"),
        (tool, "STATEMENT_SOURCE", "mops_t163sb04"),
        (tool, "RD", "operating_expense_ytd"),
        (tool, "ASSETS", "equity_total"),
        (tool, "OPEX", "cost_ytd"),
        (tool, "SELLING", "admin_expense_ytd"),
        (tool, "ADMIN", "selling_expense_ytd"),
        (tool, "INDUSTRY_KEY", "report_format"),
        (tool, "NOT_APPLICABLE_KEY", "elements"),
        (tool, "LATEST_RULE", "the latest quarter with every field"),
        (tool, "LAG", 1),
        (tool, "TTM_RULE", "the sum of four single quarters"),
        (tool, "RD_AT", "TTM(rd) / total_assets(q)"),
        (tool, "ASSETS_MIN", -1.0),
        # the missing reasons, their order and their rules
        (tool, "MISSING_ORDER", ("rows", "stale", "mismatch", "financial", "total_only",
                                 "no_rd_line", "assets_null", "assets")),
        (tool, "MISSING_RULES", "financial: the industry code"),
        (tool, "FINANCIAL_CODES", ("basi", "fh", "ins")),
        (tool, "FOREIGN_KEY", "deadline"),
        (tool, "FOREIGN_RULE", "foreign"),
        # high first, N 20, the start, held to the next event day, the order
        (tool, "HYPOTHESES", _swap("keys", (("rd_at", "low"),))),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2013, 5, 15)))),
        (tool, "HYPOTHESES", _swap("hold", 60)),
        (tool, "ORDER", "high first, missing last"),
        (tool, "SHORT_RULE", "filled by the hash"),
        (tool, "SALE", "at T'+1's open"),
        # the event days and the account, with their tools
        (r14, "DEADLINES", ((3, 31, 12, -1), (5, 15, 3, 0), (8, 14, 6, 0), (11, 15, 9, 0))),
        (r14, "EVENT_DAY_RULE", "the first session on or after the deadline"),
        (r14, "VERSION", 2),  # quarter_events' tool
        (r14, "LATEST_RULE", "another reading"),  # in round14's own hash
        (ex, "VERSION", 3),  # simulate_events' and turnover_60's tool
        (ex, "TURNOVER_WINDOW", 20),
        (r15, "VERSION", 2),  # _known's tool
        (r15, "EVENT_DAY_RULE", "another rule"),  # in round15's own hash
        # round23_research: the reading of the latest quarter and the TTM, AF1
        (r23, "VERSION", 2),
        (r23, "TTM_RULE", "another difference"),
        (r23, "FINANCIAL_CODES", ("basi",)),
        (r23, "HYPOTHESES", _other(r23, "AF1", "top", 19)),
        (r23, "HYPOTHESES", _other(r23, "AF1", "keys", (("pb", "high"),))),
        (r23, "PB_MIN", -1.0),
        # AH1, AG2, AB1: their lists and their tools
        (r25, "VERSION", 2),
        (r25, "HYPOTHESES", _other(r25, "AH1", "top", 19)),
        (r25, "HYPOTHESES", _other(r25, "AH1", "keys", (("book_lev", "high"),))),
        (r25, "BOOK_LEV", "another formula"),
        (r25, "LIABILITIES", "current_liabilities"),
        (r24, "VERSION", 2),
        (r24, "HYPOTHESES", _other(r24, "AG2", "top", 19)),
        (r24, "CASH", "current_assets"),
        (r20, "VERSION", 2),
        (r20, "HYPOTHESES", _other(r20, "AB1", "top", 19)),
        (r20, "HYPOTHESES", _other(r20, "AB1", "keys", (("op_margin_4q", "low"),))),
        (r20, "REVENUE_MIN", -1.0),
        # the listed parts
        (tool, "OVERLAPS", ("AH1", "AG2", "AB1")),
        (tool, "OVERLAP_RULE", "the union"),
        (r10, "VERSION", 2),
        (tool, "TURNOVER_RULE", "another share"),
        (tool, "LOW_SHARE", 0.1),
        (r29, "VERSION", 2),  # turnover_shares' tool
        (tool, "OPERATING", "net_income_ytd"),
        (tool, "OPERATING_RULE", "q only"),
        (tool, "FINANCIAL_NAMES_RULE", "the code only"),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "MISSING_LABELS", {**tool.MISSING_LABELS, "stale": "x"}),
        # common
        (tool, "MIN_LOTS", 500),
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "the warm-up before a later segment"),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "MIN_T", 1.96),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 83),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, (module.__name__, name)
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--coverage-only",
        "--hypotheses", "--exploration-report", "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master fcf9d3ed (#1264's start), the same as
# test_round30_research's FROZEN with round30_research's own (PR #1243).
# forward_watch's F2 row reads round10_research's hash, its P2 row
# round15_research's and its A1 row round17_research's; AQ2 reads
# explore_research (simulate_events, turnover_60), round14 (quarter_events),
# round15 (_known), round23 (the reading, the TTM, AF1), round24 (AG2),
# round25 (AH1), round20 (AB1), round29 (turnover_shares) and round10.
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


def unfrozen(folder: Path, frozen, own: str, own_round: int) -> list[str]:
    """The research entries in ``folder`` (a top-level ``definitions_sha256``)
    that break FROZEN: a frozen one gone, or one not frozen whose ``ROUND``
    is not above ``own_round`` (no ``ROUND`` line too).  An entry newer than
    this round does not count (#1264 決定 7412127167)."""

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
    """AC-1: every research entry on master but this one is in FROZEN."""

    folder = ROOT / "tools" / "research"
    assert unfrozen(folder, FROZEN, "round32_research", tool.ROUND) == []


def _entry(folder: Path, name: str, round_line: str | None) -> None:
    head = "" if round_line is None else round_line + "\n"
    (folder / f"{name}.py").write_text(
        head + "def definitions_sha256():\n    return ''\n", encoding="utf-8"
    )


def test_the_frozen_check_fails_on_a_gone_or_an_older_entry(tmp_path):
    """The check's counter-examples: a frozen entry missing; an entry not
    frozen whose ROUND is not above this one's (or has none)."""

    frozen = {"round30_research": None, "round25_research": None}
    for name, line in (("round30_research", "ROUND = 30"),
                       ("round25_research", "ROUND = 25"),
                       ("round32_research", "ROUND = 32")):  # fmt: skip
        _entry(tmp_path, name, line)
    (tmp_path / "evidence_lib.py").write_text("X = 1\n", encoding="utf-8")
    assert unfrozen(tmp_path, frozen, "round32_research", 32) == []
    _entry(tmp_path, "round33_research", "ROUND = 33")  # newer: not counted
    assert unfrozen(tmp_path, frozen, "round32_research", 32) == []
    (tmp_path / "round25_research.py").unlink()  # a frozen one gone
    assert unfrozen(tmp_path, frozen, "round32_research", 32) == [
        "round25_research is gone"
    ]
    _entry(tmp_path, "round25_research", "ROUND = 25")
    for name, line in (("round31_research", "ROUND = 31"),
                       ("round32_x_research", "ROUND = 32"),
                       ("round_other_research", None)):  # fmt: skip
        _entry(tmp_path, name, line)
        assert unfrozen(tmp_path, frozen, "round32_research", 32) == [
            f"{name} is not frozen"
        ], name
        (tmp_path / f"{name}.py").unlink()


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round14_research", "round15_research", "round17_research",
     "round20_research", "round23_research", "round24_research", "round25_research",
     "round29_research", None],
)  # fmt: skip
def test_the_tools_aq2_reads_are_the_ledgers(name):
    """AC-1: the hashes AQ2 and forward_watch read are the ones in the public
    ledger (explore_research's entries have no ``tool``)."""

    entries = json.loads(
        (ROOT / "tools" / "research" / "explore_ledger.json").read_text(
            encoding="utf-8"
        )
    )["entries"]
    module = ex if name is None else (sys.modules.get(name) or _tool(name))
    found = {
        e["definitions_sha256"]
        for e in entries
        if e.get("tool") == name and e.get("version") == module.VERSION
    }
    assert found == {module.definitions_sha256()}


# AC-1: portfolio_research.ranking_key's source on master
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
    section = doc.split("**第三十二輪 AQ2 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.427 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round32_research.py" in section
    assert "本輪 1 個、累計 82 個" in section
    for key in tool.MISSING_ORDER:
        assert f"`{key}`" in section, key


# --- hand-made rows ---------------------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def item_of(instrument_id: int = 1) -> lib.Series:
    return lib.Series(instrument_id)


def ctx_of(**parts) -> tool.Context:
    panel = lib.Panel([], {}, {}, {}, {})
    base = ex.Context(pr.Market(panel, {}, {}, None))
    return tool.Context(base, **parts)


DAY = date(2016, 5, 16)  # the 5/15 deadline (a Sunday)
Q1_15, Q4_15, Q1_16 = date(2015, 3, 31), date(2015, 12, 31), date(2016, 3, 31)
Q4_14 = date(2014, 12, 31)
NA = ("rd_expense_ytd", "selling_expense_ytd", "admin_expense_ytd")


def statement(
    end, announced=None, industry="ci", rd=30.0, assets=1000.0, opex=200.0,
    selling=80.0, admin=90.0, na=(), operating=50.0, foreign=False,
):  # fmt: skip
    due = {3: (5, 15), 6: (8, 14), 9: (11, 14), 12: (3, 31)}[end.month]
    year = end.year + (1 if end.month == 12 else 0)
    return tool.RdStatement(
        announced or date(year, *due), end, industry, operating, None, assets,
        foreign, 10.0, 100.0, rd, opex, selling, admin, tuple(na),
    )  # fmt: skip


def three(q=None, q4=None, back=None):
    """q = 2016Q1, the year before's Q4 = 2015Q4, q-4 = 2015Q1."""

    return [back or statement(Q1_15, rd=20.0, assets=1200.0),
            q4 or statement(Q4_15, rd=100.0),
            q or statement(Q1_16, rd=30.0)]  # fmt: skip


def rd_of(rows, day=DAY, quarter=Q1_16):
    return tool.rd_at(ctx_of(statements={1: rows}), item_of(), day, quarter)


def test_rd_at_by_hand():
    """AQ2 第 5～7 點: q not a Q4: TTM = 30 + 100 − 20 = 110, the mean of
    q's 1,000 and q−4's 1,200 is 1,100: 0.10.  q a Q4 (2015Q4 on
    2016-03-31): TTM = q's YTD 100, the mean of 1,000 and 2014Q4's 1,500
    is 1,250: 0.08."""

    got = rd_of(three())
    assert (got.value, got.reason, got.rd, got.assets) == (
        pytest.approx(0.10), None, 110.0, 1100.0,
    )  # fmt: skip
    rows = [statement(Q4_14, rd=999.0, assets=1500.0), statement(Q1_15, rd=None),
            statement(Q4_15, rd=100.0, assets=1000.0)]  # fmt: skip
    got = rd_of(rows, date(2016, 3, 31), Q4_15)
    assert (got.value, got.rd, got.assets) == (pytest.approx(0.08), 100.0, 1250.0)
    # a filed 0 is a value; a negative TTM by value (30 + 10 − 60 = −20)
    zero = three(q=statement(Q1_16, rd=0.0), q4=statement(Q4_15, rd=20.0))
    assert rd_of(zero).value == 0.0 and rd_of(zero).reason is None
    negative = three(back=statement(Q1_15, rd=60.0, assets=1000.0),
                     q4=statement(Q4_15, rd=10.0))  # fmt: skip
    got = rd_of(negative)
    assert (got.value, got.rd) == (pytest.approx(-0.02), -20.0)
    # only rows announced <= T: a later corrected q is not read before T
    later = [*three(), statement(Q1_16, date(2016, 5, 17), rd=300.0)]
    assert rd_of(later).rd == 110.0
    corrected = [*three(), statement(Q1_16, date(2016, 5, 16), rd=300.0)]
    assert rd_of(corrected).rd == 380.0  # announced on T: read
    # the other columns AH1 and AG2 read are not read here
    assert rd_of(three(q=statement(Q1_16, opex=None, selling=None))).value == (
        pytest.approx(0.10)
    )


def test_rd_at_is_missing_in_the_registered_order():
    """AQ2 第 8 點, 第 9 點 ①, 實作釋義: each reason once; only the first of
    MISSING_ORDER counts."""

    # stale: no row, the Q1 not out yet, q announced after T, a newer quarter
    assert rd_of([]).reason == "stale"
    assert rd_of(three()[:2]).reason == "stale"
    assert rd_of([*three()[:2], statement(Q1_16, date(2016, 5, 17))]).reason == "stale"
    newer = [*three(), statement(date(2016, 6, 30), date(2016, 5, 10))]
    assert rd_of(newer).reason == "stale"
    # the foreign issuers' Q2: announced 8/31, the event day 8/14 (2017, a Monday)
    q2_16, q4_16, q2_17 = date(2016, 6, 30), date(2016, 12, 31), date(2017, 6, 30)
    aug14 = date(2017, 8, 14)
    rows = [statement(q2_16), statement(q4_16),
            statement(q2_17, date(2017, 8, 31), foreign=True)]  # fmt: skip
    ctx = ctx_of(statements={1: rows})
    assert tool.rd_at(ctx, item_of(), aug14, q2_17).reason == "stale"
    assert tool.foreign_late(ctx, item_of(), aug14, q2_17)
    assert tool.rd_at(ctx, item_of(), date(2017, 9, 1), q2_17).reason is None
    assert not tool.foreign_late(ctx, item_of(), date(2017, 9, 1), q2_17)
    # rows: q-4 or the year before's Q4 not known
    assert rd_of(three()[1:]).reason == "rows"
    assert rd_of([three()[0], three()[2]]).reason == "rows"
    # mismatch: not_applicable without a financial code, or the other way
    assert rd_of(three(q=statement(Q1_16, rd=None, na=NA))).reason == "mismatch"
    assert rd_of(three(q=statement(Q1_16, industry="fh"))).reason == "mismatch"
    # q's row only (實作釋義): q-4 coded basi without not_applicable is a
    # value, TTM = 30 + 100 − 30 = 100 over (1,000 + 1,200) / 2 = 1,100
    late = rd_of(three(back=statement(Q1_15, industry="basi", assets=1200.0)))
    assert (late.value, late.reason, late.rd, late.assets) == (
        pytest.approx(100 / 1100), None, 100.0, 1100.0,
    )  # fmt: skip
    # financial: not_applicable names rd and the code is financial
    for code in ("basi", "fh", "ins", "bd"):
        rows = three(q=statement(Q1_16, industry=code, rd=None, na=NA))
        assert rd_of(rows).reason == "financial", code
    # q a general one, q-4 (or the Q4) a consistent financial format: read
    # from not_applicable, even with rd valued there, not total_only
    for back in (statement(Q1_15, industry="fh", rd=None, na=NA, assets=1200.0),
                 statement(Q1_15, industry="fh", rd=20.0, na=NA, assets=1200.0)):  # fmt: skip
        assert rd_of(three(back=back)).reason == "financial"
    q4 = statement(Q4_15, industry="ins", rd=None, opex=500.0, selling=None,
                   admin=None, na=NA)  # fmt: skip
    assert rd_of(three(q4=q4)).reason == "financial"
    # only the total filed / no R&D line
    total = three(q=statement(Q1_16, rd=None, selling=None, admin=None, opex=500.0))
    assert rd_of(total).reason == "total_only"
    line = three(q=statement(Q1_16, rd=None))
    assert rd_of(line).reason == "no_rd_line"
    assert rd_of(three(q=statement(Q1_16, rd=None, selling=None, admin=None,
                                   opex=None))).reason == "no_rd_line"  # fmt: skip
    # the first R&D row with rd NULL decides (q, the Q4, q-4)
    first = three(q4=statement(Q4_15, rd=None),
                  back=statement(Q1_15, rd=None, selling=None, admin=None))  # fmt: skip
    assert rd_of(first).reason == "no_rd_line"
    # total_assets NULL (q or q-4), the mean <= 0
    assert rd_of(three(q=statement(Q1_16, assets=None))).reason == "assets_null"
    back = statement(Q1_15, rd=20.0, assets=None)
    assert rd_of(three(back=back)).reason == "assets_null"
    for assets in (-1200.0, -2000.0):  # the mean 0 and −400
        assert rd_of(three(q=statement(Q1_16, assets=assets))).reason == "assets"
    # a Q4's q-4 rd is not read: NULL there is no reason
    rows = [statement(Q4_14, rd=None, assets=1500.0), statement(Q4_15, rd=100.0)]
    assert rd_of(rows, date(2016, 3, 31), Q4_15).reason is None
    # two reasons at once: only the first is counted
    both = three(q=statement(Q1_16, industry="fh", rd=None, na=NA, assets=None))
    assert rd_of(both).reason == "financial"  # not assets_null
    both = three(q=statement(Q1_16, rd=None, na=NA))[1:]
    assert rd_of(both).reason == "rows"  # not mismatch


def test_the_gone_count_reads_this_modules_statuses(monkeypatch):
    """第 9 點 ⑤ counts by this module's DELISTED_STATUSES (the hashed one):
    members 1 delisted (missing), 2 transferred, 3 listed."""

    ctx = ctx_of(statuses={1: "delisted", 2: "transferred", 3: "listed"})
    members = [(item_of(i), None) for i in (1, 2, 3)]
    assert tool._gone(ctx, members, {1, 3}) == (2, 1)
    monkeypatch.setattr(tool, "DELISTED_STATUSES", ("transferred",))
    assert tool._gone(ctx, members, {1, 3}) == (1, 0)


def test_the_operating_income_and_the_financial_names():
    """第 9 點 ①③: TTM(operating income) by the same difference; q's row
    says a financial format by its code or by not_applicable."""

    ctx = ctx_of(statements={1: three(q=statement(Q1_16, operating=-40.0))})
    # −40 + 50 − 50 = −40
    assert tool.operating_ttm(ctx, item_of(), DAY, Q1_16) == -40.0
    ctx = ctx_of(statements={1: three(q4=statement(Q4_15, operating=None))})
    assert tool.operating_ttm(ctx, item_of(), DAY, Q1_16) is None
    for row, expected in ((statement(Q1_16), False),
                          (statement(Q1_16, industry="ins"), True),
                          (statement(Q1_16, na=("rd_expense_ytd",)), True)):  # fmt: skip
        ctx = ctx_of(statements={1: three(q=row)})
        assert tool.financial_name(ctx, item_of(), DAY, Q1_16) is expected


def planning_ctx(sessions, statuses=None, statements=None, symbols=None):
    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols=symbols or {}),
        seconds=Counter(),
        statuses=statuses or {},
        statements=statements or {},
        valuations={},
        base=None,
    )


def test_aq2_ranks_high_first_with_the_listed_counts(monkeypatch):
    """AQ2 第 8、9 點: high first (0 by value, after the others), ties by
    the hash, both markets in one order, a missing value not listed; each
    reason counted; ①～⑥ on the same T."""

    sessions = weekdays(date(2016, 1, 4), 250)
    items = {i: item_of(i) for i in range(1, 12)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], i) for i in items]
    )
    # rd_at: 1 → 0.10, 2 → 0.10 (a tie), 3 → 0.05, 4 → 0 (filed 0), 5 → −0.02
    q = {1: three(), 2: three(),
         3: three(q=statement(Q1_16, rd=30.0), q4=statement(Q4_15, rd=45.0)),
         4: three(q=statement(Q1_16, rd=0.0), q4=statement(Q4_15, rd=20.0)),
         5: three(back=statement(Q1_15, rd=60.0, assets=1000.0),
                  q4=statement(Q4_15, rd=10.0), q=statement(Q1_16, operating=-40.0)),
         6: three(q=statement(Q1_16, industry="fh", rd=None, na=NA)),
         7: three(q=statement(Q1_16, rd=None, na=NA)),
         8: three(q=statement(Q1_16, rd=None, selling=None, admin=None)),
         9: three(q=statement(Q1_16, rd=None)),
         10: three(q=statement(Q1_16, assets=None)),
         11: three()[:2]}  # fmt: skip
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"S{i}", "") for i in items}
    ctx = planning_ctx(sessions, {9: "delisted", 3: "transferred"}, q, symbols)
    may, aug = date(2016, 5, 16), date(2016, 8, 15)
    calls = []

    def other(c, name, day, members, quarter):
        calls.append((name, day, quarter))
        if day != may:
            return set()
        return {"AH1": {1, 2, 3, 4}, "AG2": {5}, "AB1": set(), "AF1": {1, 9}}[name]

    monkeypatch.setattr(tool, "other_names", other)
    # turnover_60 = the instrument id; 11 has none
    monkeypatch.setattr(
        tool, "turnover_of", lambda c, item, k: None if k == 11 else float(k)
    )
    s = [sessions.index(d) + 1 for d in (date(2016, 3, 31), may, aug)]
    last = sessions.index(date(2016, 8, 31))
    planned = tool.plan_events(ctx, "AQ2", s[0], last)
    assert calls[4:8] == [("AH1", may, Q1_16), ("AG2", may, Q1_16),
                          ("AB1", may, Q1_16), ("AF1", may, Q1_16)]  # fmt: skip
    ties = sorted((1, 2), key=lambda i: pr.tie_break(may, i))
    assert planned.picks[s[1]] == [*ties, 3, 4, 5]  # no missing one listed
    assert planned.dues == {s[0]: s[1] - 1, s[1]: s[2] - 1, s[2]: last + 1}
    event = planned.rebalances[1]
    counts = {k: event[k] for k in ("valued", *tool.MISSING_ORDER, "zero", "negative")}
    assert counts == {"valued": 5, "stale": 1, "rows": 0, "mismatch": 1,
                      "financial": 1, "total_only": 1, "no_rd_line": 1,
                      "assets_null": 1, "assets": 0, "zero": 1,
                      "negative": 1}  # fmt: skip
    # ②: 5 names (fewer than 20), TWSE 1, 3, 5 and TPEx 2, 4; ① none financial
    assert (event["names"], event["twse"], event["tpex"]) == (5, 3, 2)
    assert event["financial_names"] == 0
    # ③: 5's TTM operating income −40 + 50 − 50 < 0
    assert (event["operating_negative"], event["operating_missing"]) == (1, 0)
    # ⑥: shares among the 10 valued turnovers 1..10: names 1..5 → 0.1..0.5
    assert event["turnover_median"] == pytest.approx(0.3)
    assert (event["turnover_valued"], event["turnover_low"]) == (5, 2)
    # ④: |{1..5} ∩ AH1| = 4 of 5, AG2 1 of 5, AB1 none (no list), AF1 1 of 5
    assert event["overlap"] == {"AH1": pytest.approx(0.8), "AG2": pytest.approx(0.2),
                                "AB1": None, "AF1": pytest.approx(0.2)}  # fmt: skip
    assert (event["ah1_common"], event["ah1_names"], event["af1_common"]) == (4, 4, 1)
    # ⑤: 3 (valued) and 9 (missing) are delisted or transferred
    assert (event["delisted"], event["delisted_missing"]) == (2, 1)
    # the August event: everyone stale (no Q2 row), so no list and no overlap
    assert planned.rebalances[2]["stale"] == 11
    assert planned.rebalances[2]["names"] == 0
    assert planned.rebalances[2]["overlap"] == dict.fromkeys(tool.OVERLAPS)
    assert planned.overlap == {"AQ2_AH1": {"2016": [pytest.approx(0.8)]},
                               "AQ2_AG2": {"2016": [pytest.approx(0.2)]},
                               "AQ2_AB1": {},
                               "AQ2_AF1": {"2016": [pytest.approx(0.2)]}}  # fmt: skip
    summary = tool.overlap_summary(planned.overlap["AQ2_AH1"])
    assert (summary["days"], summary["mean"]) == (1, pytest.approx(0.8))
    rows = [r for r in planned.rows if r["signal_date"] == may.isoformat()]
    assert [r["rd_at"] for r in rows] == [pytest.approx(v) for v in
                                          (0.10, 0.10, 0.05, 0.0, -0.02)]  # fmt: skip
    assert (rows[0]["quarter"], rows[0]["rd_ttm"], rows[0]["mean_assets"]) == (
        "2016-03-31", 110.0, 1100.0,
    )  # fmt: skip
    by_year = tool.delisted_by_year(planned.coverage)["2016"]
    # 3/31 (2015Q4 on rows 2015Q1, 2015Q4, no 2014Q4): everyone "rows"
    assert planned.rebalances[0]["rows"] == 11 and planned.rebalances[0]["stale"] == 0
    assert (by_year["events"], by_year["members"], by_year["missing"]) == (3, 33, 28)
    assert (by_year["delisted"], by_year["delisted_missing"]) == (6, 5)
    missing = tool.missing_by_year(planned.coverage)["2016"]
    assert missing["min_valued"] == 0 and missing["valued"] == 5
    assert missing["stale"] == 0 + 1 + 11
    assert missing["shares"]["stale"] == pytest.approx(12 / 33)
    turnover = tool.turnover_summary(planned.turnover)
    assert turnover["names"] == 5 and turnover["median"] == pytest.approx(0.3)


def test_the_foreign_q2_is_counted_on_8_14(monkeypatch):
    sessions = weekdays(date(2017, 1, 2), 250)
    items = {i: item_of(i) for i in (1, 2)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    q2_16, q4_16, q2 = date(2016, 6, 30), date(2016, 12, 31), date(2017, 6, 30)
    base = [statement(q2_16), statement(q4_16)]
    statements = {1: [*base, statement(q2, date(2017, 8, 31), foreign=True)],
                  2: [*base, statement(q2)]}  # fmt: skip
    monkeypatch.setattr(tool, "other_names", lambda *a: set())
    monkeypatch.setattr(tool, "turnover_of", lambda *a: None)
    ctx = planning_ctx(sessions, {}, statements)
    aug = date(2017, 8, 14)
    s = sessions.index(aug) + 1
    planned = tool.plan_events(ctx, "AQ2", s, sessions.index(date(2017, 9, 29)))
    event = planned.rebalances[0]
    assert (event["valued"], event["stale"], event["foreign_stale"]) == (1, 1, 1)
    assert planned.picks[s] == [2]


def test_the_other_lists_are_their_tools_own(monkeypatch):
    """實作釋義「重疊比例只列出」: AH1's ``book_lev`` low first, AG2's
    ``cash_to_assets`` high first, AB1's ``op_margin_4q`` high first, AF1's
    ``pb`` low first, 20, on the same T; none before each first signal day."""

    sessions = weekdays(date(2013, 1, 1), 800)
    ab1 = {"x": 1}
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions), seconds=Counter(),
                          ab1=ab1)  # fmt: skip
    members = [(item_of(i), 0) for i in range(1, 26)]
    seen = []

    def value(i):
        return None if i == 25 else float(i)

    def lev(c, item, day, q):
        seen.append(q)
        return r25.BookLev(value(item.instrument_id))

    def margin(c, item, day, q):
        assert c is ab1  # AB1's own statements
        return r20.Margin(value(item.instrument_id))

    monkeypatch.setattr(r25, "book_lev", lev)
    monkeypatch.setattr(
        r24,
        "cash_to_assets",
        lambda c, item, d, q: r24.CashToAssets(value(item.instrument_id)),
    )
    monkeypatch.setattr(r20, "op_margin_4q", margin)
    monkeypatch.setattr(
        r23, "pb", lambda c, item, day: r23.Pb(value(item.instrument_id))
    )
    may14, q1 = date(2014, 5, 15), date(2014, 3, 31)
    low, high = set(range(1, 21)), set(range(5, 25))
    expected = {"AH1": low, "AG2": high, "AB1": high, "AF1": low}
    for name, names in expected.items():
        assert tool.other_names(ctx, name, may14, members, q1) == names, name
    assert set(seen) == {q1}
    # before the first signal days (AH1, AG2, AF1 2013-05-15; AB1 2014-03-31)
    assert tool.other_names(ctx, "AB1", date(2014, 3, 28), members, q1) == set()
    assert tool.other_names(ctx, "AH1", date(2013, 5, 14), members, q1) == set()
    assert tool.other_names(ctx, "AH1", date(2013, 5, 15), members, q1) == low
    assert set(ctx.seconds) == {"ah1_order", "ag2_order", "ab1_order", "af1_order"}


def quote_of(prices: dict[tuple[int, int], tuple[float, float]], locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_event_account_by_hand():
    """AQ2 第 2 點: T+1's open, 1/20 of the cash each; sold at the next
    event day's close, the new list at its T+1 open; one not bought (limit up
    or no bar) is skipped, not replaced; fewer than 20 leave cash."""

    prices = {(i, s): (10.0, 10.0 + s) for i in (1, 2, 3, 4) for s in range(1, 8)}
    del prices[(4, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 4], 4: [3]}, population={1: [1, 2], 4: [3]},
                              dues={1: 3, 4: 8})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AQ2", planned, 1, 7
    )
    first, second = mine.positions
    assert (first.instrument_id, first.bought, first.sold, first.how) == (
        1,
        1,
        3,
        "close",
    )
    assert first.cost == pytest.approx(0.05)  # 19/20 stays cash
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert (second.instrument_id, second.bought) == (3, 4)
    assert second.cost == pytest.approx((1.0 - 0.05 + first.proceeds) / 20)
    assert mine.equity[0] == pytest.approx(0.95 + pr.buy_units(0.05, 10.0) * 11.0)
    assert population.positions[0].cost == pytest.approx(0.5)  # 1/2 of the cash
    assert population.counts["limit_up"] == 1


def test_invested_and_the_overview_row_by_hand(monkeypatch):
    sessions = weekdays(date(2016, 3, 28), 6)
    prices = {(1, s): (10.0, (11.0, 12.0, 12.0, 13.0)[s - 1]) for s in (1, 2, 3, 4)}
    prices.update({(2, s): (10.0, 10.0) for s in (1, 2, 3, 4)})
    events = [{"signal_date": sessions[0].isoformat(), "names": 1},
              {"signal_date": sessions[2].isoformat(), "names": 2}]  # fmt: skip
    plan = tool.Plan(picks={1: [1], 3: [1]}, population={1: [1, 2], 3: [1, 2]},
                     dues={1: 2, 3: 5}, rebalances=events,
                     overlap={"AQ2_AH1": {"2016": [0.5]}, "AQ2_AG2": {},
                              "AQ2_AB1": {}, "AQ2_AF1": {}},
                     turnover={"2016": [0.2, 0.6]})  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 4))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_events", lambda *a, **k: plan)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices))  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AQ2", "exploration")
    units1 = pr.buy_units(0.05, 10.0)
    eq1 = 0.95 + units1 * 11.0
    assert result["rebalances"][0]["invested"] == pytest.approx(units1 * 11 / eq1)
    assert result["unsold_share"] == 0.5  # the second due after the segment
    row = tool._row(result)
    assert row["names"] == 1.5
    assert row["overlap_ah1"] == {"days": 1, "mean": 0.5}
    assert row["overlap_ab1"] == {"days": 0, "mean": None}
    assert row["turnover_median"] == pytest.approx(0.4)


def test_the_start_and_the_first_events_are_the_registered_ones():
    """AQ2 第 11 點: the first signal day is 2014-05-15; the 2014-03-31
    event day before it is not bought."""

    sessions = weekdays(date(2012, 1, 2), 4000)  # to 2027
    spec = tool.HYPOTHESES["AQ2"]
    first, last = tool.segment_window(sessions, "exploration", spec)
    assert sessions[first - 1] == date(2014, 5, 15) and sessions[last] == date(
        2019, 12, 31
    )
    events = [sessions[at] for at, _q in r14.quarter_events(sessions)]
    assert date(2014, 3, 31) in events and date(2014, 3, 31) < sessions[first - 1]
    first, _ = tool.segment_window(sessions, "validation", spec)
    assert sessions[first - 1] == date(2020, 3, 31)  # 2019's annual report
    first, _ = tool.segment_window(sessions, "used", spec)
    assert sessions[first - 1] == date(2024, 11, 14)


def test_no_list_before_the_start(monkeypatch):
    sessions = weekdays(date(2014, 1, 1), 200)
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: [])
    monkeypatch.setattr(tool, "other_names", lambda *a: set())
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AQ2"])
    planned = tool.plan_events(planning_ctx(sessions), "AQ2", first, last)
    days = sorted(sessions[s - 1] for s in planned.picks)
    assert days[0] == date(2014, 5, 15)
    assert date(2014, 3, 31) not in days


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [
        (2.0, "前瞻觀察"),
        (2.5, "前瞻觀察"),
        (3.424, "前瞻觀察"),  # round 30's threshold is not this round's
        (3.426, "前瞻觀察"),
        (3.427, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_427(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

SESSIONS = 700
STOCKS = range(1, 25)
DELISTED = {25: 570, 26: 450}  # the last bar's index
TRANSFERRED = 27
INDEX_ID = 90
BANK = 9  # industry code basi, rd not_applicable
MISMATCH = 10  # rd not_applicable, industry code ci
TOTAL_ONLY = 13  # only operating_expense_ytd
NO_RD = 14  # rd NULL, selling and admin filed
ZERO_ASSETS = 11  # total_assets 0
FOREIGN = 15  # Q2 announced on 8/31


def trading_days() -> list[date]:
    return weekdays(date(2016, 1, 4), SESSIONS)


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(SESSIONS):
        close = round(previous * (1 + (i - 12) * 0.0002 + 0.002 * i * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 else "TPEx"


ENDS = lambda y: [date(y, 3, 31), date(y, 6, 30), date(y, 9, 30), date(y, 12, 31)]  # noqa: E731
DUES = lambda y: [date(y, 5, 15), date(y, 8, 14), date(y, 11, 14), date(y + 1, 3, 31)]  # noqa: E731


def statement_rows() -> list[dict]:
    """2014～2018: rd YTD 10·i·q over 10,000 (rd_at = 40·i / 10,000 rises with
    i); AG2's cash, AH1's liabilities 100·i."""

    rows = []
    for i in (*STOCKS, *DELISTED, TRANSFERRED):
        for year in range(2014, 2019):
            for q, (end, due) in enumerate(zip(ENDS(year), DUES(year)), 1):
                if i == FOREIGN and q == 2:
                    due = date(year, 8, 31)
                data = {"industry_code": "basi" if i == BANK else "ci"}
                if i in (BANK, MISMATCH):
                    data["not_applicable"] = ["rd_expense_ytd", "selling_expense_ytd"]
                if i == FOREIGN and q == 2:
                    data["deadline_rule"] = "foreign_issuer_q2_two_months"
                null_rd = i in (BANK, MISMATCH, TOTAL_ONLY, NO_RD)
                parts = None if i in (BANK, MISMATCH, TOTAL_ONLY) else 30.0 * q
                rows.append(
                    {"instrument_id": i, "period_end": end.isoformat(),
                     "fiscal_period": f"Q{q}", "announcement_date": due.isoformat(),
                     "total_assets": 0.0 if i == ZERO_ASSETS else 10_000.0,
                     "total_liabilities": 100.0 * i, "cash": 100.0 * i,
                     "rd_expense_ytd": None if null_rd else 10.0 * i * q,
                     "selling_expense_ytd": parts, "admin_expense_ytd": parts,
                     "operating_expense_ytd": 100.0 * q,
                     "cfo_ytd": 1200.0 * q,
                     "operating_income_ytd": (-1 if i == 24 else 1) * 100.0 * q * i,
                     "source": "mops_tifrs_zip", "raw_payload_id": 1,
                     "data_as_of": end.isoformat(), "collected_at": "2026-12-04 00:00:00",
                     "data_json": json.dumps(data)}
                )  # fmt: skip
    return rows


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    status = {**{i: "delisted" for i in DELISTED}, TRANSFERRED: "transferred"}
    events = {days[at] for at, _q in r14.quarter_events(days)}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchange_of(i), "symbol": f"S{i}", "name": f"N{i}",
                 "instrument_type": "stock", "status": status.get(i, "active")}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, valuations = [], []
        for i in ids:
            prices = path(i)
            for t, day in enumerate(days):
                if t > DELISTED.get(i, SESSIONS):
                    break
                open_, high, low, close = prices[t]
                volume = 2_000_000 + 10_000 * i + 5_000 * (t % 7)
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
                if day in events:
                    source = (
                        "twse_bwibbu_d"
                        if exchange_of(i) == "TWSE"
                        else "tpex_pe_qry_date"
                    )
                    valuations.append(
                        {"instrument_id": i, "trading_date": day.isoformat(),
                         "pb_ratio": round(0.5 + 0.1 * i, 2), "source": source,
                         "data_as_of": day.isoformat(), "raw_payload_id": 1,
                         "collected_at": "2026-12-04 00:00:00"}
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
        db.execute(
            text(
                "insert into valuation_daily (instrument_id, trading_date, pb_ratio, "
                "source, data_as_of, raw_payload_id, collected_at) values (:instrument_id, "
                ":trading_date, :pb_ratio, :source, :data_as_of, :raw_payload_id, "
                ":collected_at)"
            ),
            valuations,
        )
        columns = ("instrument_id", "period_end", "fiscal_period", "announcement_date",
                   "total_assets", "total_liabilities", "cash", "rd_expense_ytd",
                   "selling_expense_ytd", "admin_expense_ytd", "operating_expense_ytd",
                   "cfo_ytd", "operating_income_ytd", "source", "raw_payload_id",
                   "data_as_of", "collected_at", "data_json")  # fmt: skip
        db.execute(
            text(
                f"insert into quarterly_statements ({', '.join(columns)}) values "
                f"({', '.join(':' + c for c in columns)})"
            ),
            statement_rows(),
        )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round32") / "stock.db")


APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def one_process(run):
    """research_report points these at the copy for app.config."""

    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@pytest.fixture(scope="module")
def loaded(fixture_db, tmp_path_factory):
    days = trading_days()
    raw = tmp_path_factory.mktemp("raw")
    return one_process(lambda: tool.load(fixture_db, date(1990, 1, 1), days[499], raw))


def test_one_panel_serves_aq2_and_the_four_lists(loaded):
    days = trading_days()
    end = days[499]
    assert set(loaded.load_seconds) == {"panel", "valuations", "statements",
                                        "ab1_statements"}  # fmt: skip
    assert loaded.tables == {"valuation_daily": True, "quarterly_statements": True}
    assert all(r.announced <= end for rows in loaded.statements.values() for r in rows)
    first = loaded.statements[5][0]
    assert (first.rd, first.assets, first.opex, first.selling, first.admin) == (
        50.0, 10_000.0, 100.0, 30.0, 30.0,
    )  # fmt: skip
    assert (first.liabilities, first.cash, first.operating) == (500.0, 500.0, 500.0)
    assert first.not_applicable == () and first.cfo is None
    assert loaded.statements[BANK][0].not_applicable == (
        "rd_expense_ytd", "selling_expense_ytd",
    )  # fmt: skip
    assert loaded.statements[BANK][0].industry == "basi"
    assert any(r.foreign for r in loaded.statements[FOREIGN])
    assert loaded.valuations[3][date(2017, 5, 15)] == pytest.approx(0.8)
    assert loaded.statuses[25] == "delisted"
    assert loaded.statuses[TRANSFERRED] == "transferred"


def _their_ctx(loaded, statements=None):
    return SimpleNamespace(
        panel=loaded.panel, seconds=Counter(), statuses=loaded.statuses,
        valuations=loaded.valuations, statements=statements or loaded.statements,
        formats={}, ab1=loaded.ab1, ab1_statements=loaded.ab1_statements,
        base=loaded.base, market=loaded.market,
    )  # fmt: skip


def test_the_features_and_the_lists_on_the_copy(loaded):
    series = loaded.panel.series
    may, q1 = date(2017, 5, 15), date(2017, 3, 31)
    # TTM 10·5 + 40·5 − 10·5 = 200 over 10,000
    assert tool.rd_at(loaded, series[5], may, q1).value == pytest.approx(0.02)
    for i, reason in ((BANK, "financial"), (MISMATCH, "mismatch"),
                      (TOTAL_ONLY, "total_only"), (NO_RD, "no_rd_line"),
                      (ZERO_ASSETS, "assets")):  # fmt: skip
        assert tool.rd_at(loaded, series[i], may, q1).reason == reason, i
    aug, q2 = date(2017, 8, 14), date(2017, 6, 30)
    assert tool.rd_at(loaded, series[FOREIGN], aug, q2).reason == "stale"
    # AH1's, AG2's, AB1's and AF1's lists are their plan_events's own picks
    sessions = loaded.panel.sessions
    at = sessions.index(may)
    members = lib.universe(loaded.panel, may, tool.MIN_LOTS)
    their = _their_ctx(loaded)
    for name, module in (("AH1", r25), ("AG2", r24), ("AF1", r23)):
        mine = tool.other_names(loaded, name, may, members, q1)
        theirs = module.plan_events(their, name, at + 1, at + 1).picks[at + 1]
        assert mine == set(theirs) and len(mine) == 20, name
    # AB1 reads its own statements (fundamental_snapshots, none in the copy):
    # every op_margin_4q missing, so its 20 are the first by the hash
    assert loaded.ab1.statements is loaded.ab1_statements
    assert all(
        r20.op_margin_4q(loaded.ab1, item, may, q1).value is None
        for item, _k in members
    )
    by_hash = sorted(members, key=lambda m: pr.tie_break(may, m[0].instrument_id))
    assert tool.other_names(loaded, "AB1", may, members, q1) == {
        item.instrument_id for item, _k in by_hash[:20]
    }


def compressed(monkeypatch, tmp_path: Path) -> None:
    days = trading_days()
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[479]),
            "validation": (days[480], days[580]),  # the 2017-11-14 .. 2018-03-31 events
            "used": (days[581], days[699]),
        },
    )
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AQ2") -> int:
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
    data["hypotheses"]["AQ2"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round32_research", "1264", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (32, 1, 82)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.427)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AQ2"]
    assert row["engine"] == "events" and row["names"] == 20
    for other in ("ah1", "ag2", "ab1", "af1"):
        assert row[f"overlap_{other}"]["days"] > 0, other
    assert row["turnover_median"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 82 個" in text_ and "驗證段 t ≥ 3.427" in text_
    for key in ("summary_only", "AQ2_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AQ2"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AQ2", "round32_research", 32, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AQ2" / file).is_file(), file
    summary = (out / "AQ2" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AQ2_survivor"]
    assert tool.DEGENERATE["AQ2"] in summary and tool.LIMITS["AQ2"] in summary
    for key in ("AQ2_AH1", "AQ2_AG2", "AQ2_AB1", "AQ2_AF1", "delisted", "listed",
                "operating", "turnover"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert "## 依年的下市、轉板股" in summary and "## 依年的缺值" in summary
    picks = (out / "AQ2" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == (
        "signal_date,rank,exchange,symbol,quarter,rd_at,rd_ttm,mean_assets,"
        "operating_ttm,turnover_share,tie"
    )
    on = [line.split(",")[3] for line in picks[1:] if line.startswith("2017-05-15")]
    assert on[:3] == ["S27", "S26", "S25"]  # rd_at rises with i: high first
    assert len(on) == 20  # 22 valued of 27: the missing ones are not listed
    assert not {
        f"S{i}" for i in (BANK, MISMATCH, TOTAL_ONLY, NO_RD, ZERO_ASSETS)
    } & set(on)
    tables = read_json(out / "AQ2" / "tables.json")
    may = next(e for e in tables["rebalances"] if e["signal_date"] == "2017-05-15")
    assert may["operating_negative"] == 1  # 24's operating income is negative
    assert may["financial_names"] == 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AQ2 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AQ2,AH1") == 2
    assert any("AH1 not registered" in line for line in refused(capsys))


def test_the_exploration_needs_the_tables(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table quarterly_statements")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no quarterly_statements table" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)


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


def test_the_validation_refuses_another_tools_report(explored, tmp_path, capsys):
    db, out = explored
    data = read_json(out / "explore.json")
    data["design"] = "1123"
    data["hypotheses"]["AQ2"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_427(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AQ2", "round32_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AQ2"]
    assert validation["min_t"] == 3.427
    tables = read_json(tmp_path / "validation" / "AQ2" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.427
    assert tables["window"]["first_signal"] == "2017-11-14"
    assert validation["read_until"] == trading_days()[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.427（沒有 t 下限）" in text_
    capsys.readouterr()
    assert validate(db, tmp_path / "validation-2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))
    assert not (tmp_path / "validation-2").exists()


def test_the_validation_needs_the_research_marker(explored, tmp_path, capsys):
    db, out = explored
    (db.parent / "research-db.json").unlink()
    capsys.readouterr()
    assert validate(db, tmp_path / "v", out / "explore.json") == 2
    assert any("research marker" in line for line in refused(capsys))


def test_a_passed_validation_lets_its_panel_go_before_the_used_segment(
    explored, tmp_path, monkeypatch
):
    """Only one panel at a time: the validation's has no reference left when
    the used segment is loaded (PR #905 review 7053124013)."""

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
    report = passed_report(out, tmp_path)
    assert validate(db, tmp_path / "validation", report) == 0
    days = trading_days()
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, days[580]),
        (tool.LOAD_FROM, days[699]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["hypotheses"]["AQ2"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AQ2"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AQ2" / "used" / file).is_file(), file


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
    assert ends == [trading_days()[580]]
    assert "used" not in read_json(tmp_path / "validation" / "explore.json")


def test_coverage_only_computes_no_return(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", "overlap", '"invested"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert body["tables"] == {"valuation_daily": True, "quarterly_statements": True}
    row = body["hypotheses"]["AQ2"]
    events = [e for year in row["coverage"].values() for e in year["events"]]
    may = next(e for e in events if e["signal_date"] == "2017-05-15")
    assert {key: may[key] for key in tool.MISSING_ORDER} == {
        "stale": 0, "rows": 0, "mismatch": 1, "financial": 1, "total_only": 1,
        "no_rd_line": 1, "assets_null": 0, "assets": 1,
    }  # fmt: skip
    assert may["valued"] == may["members"] - 5 and may["names"] == 20
    assert (may["delisted"], may["delisted_missing"]) == (3, 0)
    assert may["financial_names"] == 0 and may["turnover_median"] is not None
    assert may["ah1_names"] == 20 and may["ah1_common"] >= 0
    aug = next(e for e in events if e["signal_date"] == "2017-08-14")
    assert (aug["stale"], aug["foreign_stale"]) == (1, 1)
    assert set(row["delisted"]) == set(row["missing"]) == {"2016", "2017"}
    assert row["missing"]["2017"]["shares"]["mismatch"] > 0
    assert row["turnover"]["names"] > 0
    assert set(row["seconds"]) == {"plan", "rd_at", "turnover_60", "foreign",
                                   "ah1_order", "ag2_order", "ab1_order",
                                   "af1_order"}  # fmt: skip
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "valuations", "statements",
                                               "ab1_statements"}  # fmt: skip
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "## 耗時" in md and "峰值記憶體" in md and "外國發行人 Q2（8/14）" in md
    assert "探索段前先提問的三種情況" in md and "名單裡金融格式：共 0 檔次" in md
    assert "依年的缺值" in md and "成交金額名次分位" in md and "和 AB1 共同" in md
    assert "依年的下市、轉板股" in md and "其他檔次的缺值比例" in md
    assert tool.DEGENERATE["AQ2"] in md


def test_coverage_only_lists_a_missing_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table quarterly_statements")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"] == {"valuation_daily": True, "quarterly_statements": False}
    events = [e for row in body["hypotheses"]["AQ2"]["coverage"].values()
              for e in row["events"]]  # fmt: skip
    assert all(e["valued"] == 0 and e["stale"] == e["members"] for e in events)
    assert "`quarterly_statements` 沒有（全部缺值）" in (out / "coverage.md").read_text(
        encoding="utf-8"
    )


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AQ2"])  # fmt: skip


# --- the ledger must be writable (#899) -------------------------------------------

READ_ONLY = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="a read-only directory needs a non-root POSIX user (CI's runner)",
)


def no_reads(monkeypatch) -> list:
    """Every sqlite3.connect from here on is recorded and fails."""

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
    """On any platform: the gate's ledger check is the one #899 added."""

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
