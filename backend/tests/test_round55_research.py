"""tools/research/round55_research.py: the registered BU1 (#1576).

The registered numbers (the event day, the kind, the window, the Q4 row, N,
the start, the segments, the thresholds) are asserted as written in
docs/spec/evidence.md 第五十五輪：BU1.  P_i, R_i, IE, the missing reasons,
the list, the account and the listed parts are checked on hand-made bars,
patent rows and Q4 rows (made-up values and fictional applicants, the
expected numbers worked out in the test); the gate ("each once"), the
refusals and the reports run on a synthetic copy on a compressed calendar
(``compressed``): the segments and the floors are moved into the fixture's
sessions, everything else is the registered one.
"""

from __future__ import annotations

import functools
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
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    IngestionRun,
    Instrument,
    MarketBar,
    PatentGrant,
    QuarterlyStatement,
    RawPayload,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1576#issuecomment-1"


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
r20 = _tool("round20_research")
r23 = _tool("round23_research")
r24 = _tool("round24_research")
r25 = _tool("round25_research")
r26 = _tool("round26_research")
r29 = _tool("round29_research")
r32 = _tool("round32_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r47 = _tool("round47_research")
r50 = _tool("round50_research")
tool = _tool("round55_research")
NAMES = ("BU1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), *range(46, 51))),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bu1 = h["BU1"]
    assert bu1["engine"] == "events" and bu1["rule"] == "annual"
    assert bu1["keys"] == (("ie", r5.HIGH),)
    assert bu1["top"] == 20 and bu1["hold"] == "next_event"
    assert bu1["start"] == ("date", date(2016, 3, 31))
    assert bu1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        55,
        1,
        98,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.475
    assert round(ex.validation_min_t(98), 3) == 3.475
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "8db60955" and tool.DESIGN == "1576"
    assert tool.DECISION.endswith("issues/1574#issuecomment-7669364763")
    assert tool.FIRST_SIGNAL == date(2016, 3, 31)
    assert tool.VALIDATION_FIRST_EVENT == date(2020, 3, 31)
    assert tool.MIN_LOTS == 1000.0
    assert tool.CAPITAL_REDUCTION is True
    # 第 2 點: the table and the columns read (no applicant name)
    assert tool.PATENT_TABLE == "patent_grants"
    assert tool.PATENT_COLUMNS == ("announce_date", "available_date", "kind",
                                   "certificate_number", "instrument_id",
                                   "parent_instrument_id")  # fmt: skip
    assert set(tool.PATENT_COLUMNS) <= set(PatentGrant.__table__.columns.keys())
    assert not any("name" in column for column in tool.PATENT_COLUMNS)
    assert tool.INVENTION == "B" and tool.WINDOW_YEARS_BACK == 1
    # 第 3 點, 實作釋義「Q4 列的取法」
    assert (tool.STATEMENT_TABLE, tool.STATEMENT_SOURCE) == (
        "quarterly_statements", r23.STATEMENT_SOURCE,
    )  # fmt: skip
    assert tool.STATEMENT_SOURCE == "mops_tifrs_zip"
    assert (tool.RD, tool.FISCAL, tool.Q4, tool.RD_YEARS_BACK) == (
        "rd_expense_ytd", "fiscal_period", "Q4", 3,
    )  # fmt: skip
    assert set(tool.NEEDED_COLUMNS) <= set(QuarterlyStatement.__table__.columns.keys())
    assert tool.FINANCIAL_CODES == ("basi", "fh", "ins", "bd")
    # 統籌已定: the reasons in their order
    assert tool.MISSING_ORDER == ("no_q4", "financial", "mismatch", "rd_null",
                                  "rd_zero", "rd_negative", "no_patents")  # fmt: skip
    assert tool.REGISTERED_DAYS == {"exploration": 923, "validation": 1153}
    assert tool.REGISTERED_EVENTS["exploration"] == (
        date(2016, 3, 31), date(2017, 3, 31), date(2018, 4, 2), date(2019, 4, 1),
    )  # fmt: skip
    assert len(tool.REGISTERED_EVENTS["validation"]) == 5
    assert tool.REGISTERED_COUNTS[date(2016, 3, 31)] == (614, 1257, 519, 229, 477)
    assert tool.REGISTERED_COUNTS[date(2024, 4, 1)] == (620, 1493, 541, 284, 711)
    assert len(tool.REGISTERED_COUNTS) == 11
    assert (tool.REGISTERED_SHARE, tool.FEW_NAMES, tool.PERIODS_PER_YEAR) == (
        0.1,
        20,
        36,
    )
    assert tool.KNOWN_KINDS == ("B", "U", "S", "B1", "U1", "S1")
    # imported, not rewritten
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.overlap_share is r10.overlap_share
    assert tool.delisted_by_year is r23.delisted_by_year and tool._gone is r23._gone
    assert tool.rank_shares is r29.turnover_shares
    assert tool.industries_of is r50.industries_of
    assert tool._says_not_applicable is r32._says_not_applicable
    assert "ms.group_members" in inspect.getsource(r50.industries_of)
    assert "quarter_events" in tool.annual_events.__code__.co_names
    assert "universe" in tool.plan_bu1.__code__.co_names
    assert "turnover_60" in inspect.getsource(tool.plan_bu1)
    assert "load_context" in tool.load.__code__.co_names
    assert {"load_quarter_statements", "load_statements", "load_foreign", "read_members",
            "build_context", "load_statuses"} <= set(tool.load.__code__.co_names)  # fmt: skip
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "r32.rd_at(" in inspect.getsource(tool.aq2_order)
    assert "r32.other_names(" in inspect.getsource(tool.other_names)
    assert "r47.aj1_names(" in inspect.getsource(tool.other_names)


def _swap(key: str, value):
    return {"BU1": {**tool.HYPOTHESES["BU1"], key: value}}


def _definitions_sha256(m: pytest.MonkeyPatch) -> str:
    """``tool.definitions_sha256()`` with each tool it imports hashed once.  A tool's
    definitions hold the hashes of the tools it imports, theirs again and so on, so one
    value changed used to hash the same tool many times over (#1758).  The hashes are kept
    only in ``m``, the context of that one value: the next one hashes every tool anew."""

    for module in list(sys.modules.values()):
        if (
            "definitions_sha256" in getattr(module, "__dict__", {})
            and Path(module.__file__).parent == ROOT / "tools" / "research"
        ):
            m.setattr(
                module, "definitions_sha256", functools.cache(module.definitions_sha256)
            )
    return tool.definitions_sha256()


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1576 AC-2: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.47),
        # 第 1 點: only 3/31
        (tool, "EVENT_QUARTER_MONTH", 3),
        (tool, "EVENT_RULE", "every deadline"),
        (r14, "DEADLINES", r14.DEADLINES[1:]),
        # 第 2、7 點: the table, the columns, the kind, the window, a row's company
        (tool, "PATENT_TABLE", "patents"),
        (tool, "PATENT_COLUMNS", tool.PATENT_COLUMNS[:-1]),
        (tool, "INVENTION", "U"),
        (tool, "WINDOW_YEARS_BACK", 2),
        (tool, "PATENT_RULE", "available_date not looked at"),
        (tool, "BOTH_RULE", "the parent first"),
        # 第 3、8 點: the Q4 row
        (tool, "STATEMENT_TABLE", "quarterly_statement"),
        (tool, "STATEMENT_SOURCE", "mops_t163sb05"),
        (tool, "RD", "operating_expense_ytd"),
        (tool, "FISCAL", "period"),
        (tool, "Q4", "Q3"),
        (tool, "RD_YEARS_BACK", 2),
        (tool, "Q4_RULE", "the latest row"),
        (tool, "NEEDED_COLUMNS", tool.NEEDED_COLUMNS[:-1]),
        (tool, "INDUSTRY_KEY", "report_format"),
        (tool, "NOT_APPLICABLE_KEY", "missing"),
        (tool, "FINANCIAL_CODES", ("basi", "fh")),
        # 第 4 點: IE and the missing reasons in their order
        (tool, "FORMULA", "P over the mean R"),
        (tool, "RD_MIN", -1.0),
        (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
        (tool, "RD_REASONS", tool.RD_REASONS[:-1]),
        (tool, "MISSING_RULE", "0 patents is IE 0"),
        (tool, "NO_FILTER_RULE", "the financial industries excluded"),
        # 第 5、6 點: the order, N, the account
        (tool, "HYPOTHESES", _swap("keys", (("ie", r5.LOW),))),
        (tool, "HYPOTHESES", _swap("top", 30)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "ORDER", "by industry"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "SALE", "sold at T+1's open"),
        (tool, "BENCHMARK", "the population on the signal days only"),
        (tool, "SUBSET_RULE", "the first 50"),
        # the tools imported: the account, the population, the loading,
        # turnover_60 and explore_judge (explore_research), quarter_events
        # (round14), the adjustment (round42), the Q4 reading and AQ2
        # (round32), the overlaps, the industries (round50)
        (ex, "VERSION", 3),
        (r14, "VERSION", 2),
        (r42, "VERSION", 3),
        (r32, "VERSION", 2),
        (r24, "VERSION", 2),
        (r25, "VERSION", 2),
        (r20, "VERSION", 2),
        (r26, "VERSION", 2),
        (r26, "FOREIGN_TABLE", "foreign"),
        (r47, "VERSION", 2),
        (r50, "VERSION", 2),
        (r29, "VERSION", 2),
        (r23, "VERSION", 2),
        (r15, "VERSION", 2),
        # 第 10 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2017, 3, 31)),
        (tool, "VALIDATION_FIRST_EVENT", date(2021, 3, 31)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2017, 3, 31)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by the signal day"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "invested": "another"}),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "TOP_INDUSTRIES", 5),
        (tool, "PATENT_BANDS", ((1, 2), (3, None))),
        (tool, "KY_MARK", "-KY"),
        (tool, "RANK_RULE", "the largest first"),
        (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
        (tool, "REGISTERED_EVENTS", {**tool.REGISTERED_EVENTS,
                                     "validation": tool.REGISTERED_EVENTS["validation"][:-1]}),
        (tool, "REGISTERED_COUNTS", {**tool.REGISTERED_COUNTS,
                                     date(2016, 3, 31): (614, 1257, 519, 230, 477)}),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "PERIODS_PER_YEAR", 35),
        (tool, "KNOWN_KINDS", ("B", "U", "S")),
        (tool, "DAYS_RULE", "the panel's sessions"),
        (tool, "CHECK_RULE", "no check"),
        (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (tool, "REASON_NAMES", {**tool.REASON_NAMES, "no_q4": "沒有"}),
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
        (tool, "CUMULATIVE", 99),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # evidence.md 開頭「還原」
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the raw prices"),
        (pr, "REDUCTION_RULE", "the close before ÷ the reference"),
        (pr, "REDUCTION_TABLE", "halts"),
    ):  # fmt: skip
        if name == "EXCLUSIONS_PATH":
            other_exclusions.write_bytes(research.EXCLUSIONS_PATH.read_bytes() + b"\n")
        try:
            with monkeypatch.context() as m:
                m.setattr(module, name, value)
                assert _definitions_sha256(m) != before, (module.__name__, name)
        finally:
            other_exclusions.unlink(missing_ok=True)
    # keeping the hashes changes none: with no value changed it is the same
    with monkeypatch.context() as m:
        assert _definitions_sha256(m) == before
    # the overlap's lists (their definitions)
    for module, key in ((r32, "AQ2"), (r24, "AG2"), (r25, "AH1"), (r20, "AB1"),
                        (r26, "AJ1")):  # fmt: skip
        with monkeypatch.context() as m:
            m.setitem(module.HYPOTHESES, key, {**module.HYPOTHESES[key], "top": 19})
            assert _definitions_sha256(m) != before, key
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


# AC-1: the values on master 8db60955 (#1576's start): test_round50_research's
# FROZEN with round50_research 第 1 版's own.  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BU1 reads explore_research,
# round14 (quarter_events), round42 (reduction_adjusted), round32 (the Q4
# reading, AQ2, AG2/AH1/AB1 through other_names), round24, round25, round20,
# round26 and round47 (AJ1), round29 (the rank share), round50 (the
# industries), round23 and round15, round10, round37, round5 and
# mainstream_research.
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
    "round50_research": (1, "9c3ea29207559533218bfb9883feb75b6d69051d4c19a5fd427b390d09fced7e"),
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
    assert unfrozen(folder, FROZEN, "round55_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round10_research", "round14_research", "round15_research",
     "round20_research", "round23_research", "round24_research", "round25_research",
     "round26_research", "round29_research", "round32_research", "round37_research",
     "round42_research", "round47_research", "round50_research"],
)  # fmt: skip
def test_the_tools_bu1_reads_are_the_ledgers(name):
    """AC-1: the hashes BU1 reads are the ones in the public ledger."""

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
    section = doc.split("**第五十五輪 BU1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[12:]):
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.475 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round55_research.py" in section
    assert "本輪 1 個、累計 98 個" in section


def test_the_patent_grant_docstring_names_the_2013_kinds():
    """#1576 範圍第 6 項 (#1574 決定 7669364763 第 4 項)."""

    doc = " ".join((PatentGrant.__doc__ or "").split())
    assert "2013-01-01" in doc and "2013-09-21" in doc and "2013-10-01" in doc
    assert "B1" in doc and "U1" in doc and "S1" in doc and "first letter" in doc


# --- hand-made bars, patent rows and Q4 rows --------------------------------------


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


# 2017-03-01 is a Wednesday: 2017-03-31 (a Friday) is the 23rd session
SESSIONS = weekdays(date(2017, 3, 1), 60)
T_DAY = date(2017, 3, 31)
T = SESSIONS.index(T_DAY)
QUARTER = date(2016, 12, 31)  # T's quarter: the window is 2016, R is 2014's Q4
RD_END = date(2014, 12, 31)


def grant(cert, announced=date(2016, 6, 1), available="auto", kind="B", own=True):
    if available == "auto":
        available = announced + timedelta(days=2)
    return tool.Grant(announced, available, kind, cert, own)


def index(rows_by_company: dict[int, list]) -> dict[int, dict[int, list]]:
    out: dict[int, dict[int, list]] = {}
    for company, rows in rows_by_company.items():
        for row in rows:
            out.setdefault(company, {}).setdefault(row.announced.year, []).append(row)
    return out


def q4(rd, announced=date(2015, 3, 31), industry="ci", na=(), end=RD_END):
    return {end: tool.Q4Row(announced, end, rd, industry, tuple(na))}


def n_grants(company: int, n: int) -> list:
    return [grant(f"I{company:03d}{k:03d}") for k in range(n)]


def hand_ctx(items, grants, q4s, sessions=SESSIONS, statuses=None, quote=None,
             snapshots=None, names=None):  # fmt: skip
    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    symbols = {i: ("TWSE", f"S{i}", (names or {}).get(i, "")) for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    groups = ms.build_context(SimpleNamespace(panel=panel), snapshots or {})
    aq2 = SimpleNamespace(panel=panel, statements={}, ab1=SimpleNamespace(statements={}),
                          seconds=Counter())  # fmt: skip
    return SimpleNamespace(
        panel=panel, grants=index(grants), q4=q4s, groups=groups, statuses=statuses or {},
        seconds=Counter(), base=SimpleNamespace(turnover={}), aq2=aq2, foreign={},
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def value_of(grants=(), rd=None, row="auto", iid=1, day=T_DAY, first_bar=None):
    """IE of ``iid`` on ``day`` with its rows."""

    q4s = {iid: q4(rd) if row == "auto" else row}
    ctx = hand_ctx([], {iid: list(grants)}, q4s)
    return tool.ie(ctx, iid, day, QUARTER, first_bar)


def plan(ctx, first=T + 1, last=59, lists=None, **kw):
    """``plan_bu1`` with the overlap's lists given (none by default)."""

    lists = lists or {}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            tool,
            "aq2_order",
            lambda c, d, members, q: (
                set(lists.get("AQ2", ())),
                lists.get("rd_at", {}),
            ),
        )
        m.setattr(
            tool, "other_names", lambda c, name, d, members, q: set(lists.get(name, ()))
        )
        return tool.plan_bu1(ctx, first, last, **kw)  # fmt: skip


# --- 第 1 點: the event days ------------------------------------------------------


def test_only_the_3_31_event_day_and_its_next_session():
    """實作釋義「只用 3/31 的事件日」: 5/15, 8/14, 11/14 are no event days; a
    3/31 not a session moves to the next one; a Saturday make-up session is
    skipped."""

    days = weekdays(date(2017, 3, 1), 300, skip={date(2017, 3, 31)},
                    extra={date(2018, 3, 31)})  # fmt: skip
    found = [(days[at], q) for at, q in tool.annual_events(days)]
    assert found == [
        (date(2017, 4, 3), date(2016, 12, 31)),  # 3/31 not a session
        (date(2018, 4, 2), date(2017, 12, 31)),  # the Saturday skipped
    ]
    every = [days[at] for at, _q in r14.quarter_events(days)]
    assert date(2017, 5, 15) in every and date(2017, 8, 14) in every
    assert date(2017, 11, 14) in every


def test_the_first_event_days_and_the_hold():
    """第 10 點: the exploration's first T is 2016-03-31 (2015's 3/31 not
    bought, equity from the next session), the validation's 2020-03-31; a
    list is held to the next year's 3/31 event day's close."""

    spec = tool.HYPOTHESES["BU1"]
    early = weekdays(date(2015, 1, 5), 650)
    assert date(2015, 3, 31) in early
    first, _last = tool.segment_window(early, "exploration", spec)
    assert (early[first - 1], early[first]) == (date(2016, 3, 31), date(2016, 4, 1))
    later = weekdays(date(2019, 10, 1), 200, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(later, "validation", spec)
    assert later[first - 1] == date(2020, 3, 31) == tool.VALIDATION_FIRST_EVENT
    # held from 2016-04-01 to 2017-03-31's close
    items = [flat(i, early) for i in (1, 2)]
    grants = {1: [grant("I1", date(2015, 6, 1))], 2: [grant("I2", date(2016, 6, 1))]}
    q4s = {1: q4(10.0, end=date(2013, 12, 31), announced=date(2014, 3, 31)),
           2: q4(10.0, end=date(2014, 12, 31))}  # fmt: skip
    first, last = tool.segment_window(early, "exploration", spec)
    on = plan(hand_ctx(items, grants, q4s, sessions=early), first, len(early) - 1)
    second = early.index(date(2017, 3, 31))
    assert on.dues[first] == second and on.picks[first] == [1]
    assert on.picks[second + 1] == [2] and on.dues[second + 1] == len(early)


# --- 第 2 點: P_i -----------------------------------------------------------------


def test_the_window_is_the_announce_year():
    ends = [grant("I1", date(2016, 12, 31)), grant("I2", date(2017, 1, 1))]
    got = value_of(ends, 100.0)
    assert got.patents.count == 1 and got.value == pytest.approx(0.01)


def test_available_later_than_t_or_null_is_not_counted():
    rows = [grant("I1", available=T_DAY), grant("I2", available=T_DAY + timedelta(1)),
            grant("I3", available=None)]  # fmt: skip
    assert value_of(rows, 100.0).patents.count == 1


def test_only_the_inventions_count():
    rows = [grant("I1", kind="B1"), grant("I2", kind="B"), grant("M3", kind="U"),
            grant("M4", kind="U1"), grant("D5", kind="S"), grant("D6", kind="S1"),
            grant("X7", kind=None)]  # fmt: skip
    assert value_of(rows, 100.0).patents.count == 2


def test_a_rows_company_and_the_dedup():
    """實作釋義「一列的歸屬」: instrument_id's row is its own, a row with only
    the parent's counts for the parent, a row with neither for none; one
    certificate of one company (its own and its subsidiary's, several
    applicants) once; two companies each."""

    grants = {
        1: [grant("I1"), grant("I1"), grant("I1", own=False), grant("I2", own=False)],
        2: [grant("I1")],
    }
    ctx = hand_ctx([], grants, {1: q4(100.0), 2: q4(100.0)})
    one = tool.ie(ctx, 1, T_DAY, QUARTER)
    two = tool.ie(ctx, 2, T_DAY, QUARTER)
    assert (one.patents.count, one.patents.own) == (2, 1)
    assert two.patents.count == 1
    # the loader: neither column, none; the parent's row is the parent's
    assert tool.ie(ctx, 3, T_DAY, QUARTER).reason == "no_q4"


def test_a_company_with_only_its_subsidiaries_patents_and_one_before_its_listing():
    rows = [grant("I1", own=False), grant("I2", date(2016, 2, 1), own=False)]
    got = value_of(rows, 50.0, first_bar=date(2016, 3, 1))
    assert (got.patents.count, got.patents.own, got.patents.prelisting) == (2, 0, 1)
    assert got.value == pytest.approx(0.04)


def test_the_loader_reads_a_rows_company(tmp_path):
    """The SQL of ``load_grants``: no applicant name read, a row with
    neither column not read, the parent's row is the parent's."""

    db = tmp_path / "p.db"
    engine = create_engine(f"sqlite:///{db}")
    PatentGrant.__table__.create(engine)
    engine.dispose()
    con = sqlite3.connect(db)
    for n, (own, parent) in enumerate(((7, None), (None, 7), (None, None), (8, None))):
        con.execute(
            "insert into patent_grants (volume, issue, announce_date, kind, "
            "certificate_number, applicant_count, applicant_seq, applicant_name_zh, "
            "instrument_id, parent_instrument_id, available_date, available_rule, source, "
            "raw_payload_id, data_as_of, collected_at) values (43, 16, '2016-06-01', 'B', ?, "
            "1, ?, '虛構申請人股份有限公司', ?, ?, '2016-06-03', 'x', 'tipo', 1, "
            "'2016-06-01', '2026-12-13 00:00:00')",
            (f"I{n}", n, own, parent),
        )
    con.execute(
        "insert into patent_grants (volume, issue, announce_date, kind, certificate_number, "
        "applicant_count, applicant_seq, instrument_id, available_date, available_rule, "
        "source, raw_payload_id, data_as_of, collected_at) values (44, 1, '2017-01-01', 'B', "
        "'I9', 1, 1, 7, '2017-01-04', 'x', 'tipo', 1, '2017-01-01', '2026-12-13 00:00:00')"
    )
    con.commit()
    con.close()
    loaded = tool.load_grants(db, date(2016, 12, 31))
    assert set(loaded) == {7, 8}
    assert sorted((g.certificate, g.own) for g in loaded[7][2016]) == [
        ("I0", True), ("I1", False),
    ]  # fmt: skip
    assert 2017 not in loaded[7]  # after the end: not read


def test_the_q4_loader_reads_only_the_tifrs_q4_rows(tmp_path):
    """實作釋義「Q4 列的取法」 (PR #1577 review): a Q4 row of another
    ``source`` and a 12-31 row whose ``fiscal_period`` is not ``Q4`` are not
    read; nor a row announced after the end."""

    db = tmp_path / "q.db"
    engine = create_engine(f"sqlite:///{db}")
    QuarterlyStatement.__table__.create(engine)
    engine.dispose()
    rows = []
    for iid, source, fiscal, announced in (
        (1, "mops_tifrs_zip", "Q4", "2015-03-31"),
        (2, "mops_t163sb05", "Q4", "2015-03-31"),
        (3, "mops_tifrs_zip", "FY", "2015-03-31"),
        (4, "mops_tifrs_zip", "Q4", "2017-04-01"),
    ):  # fmt: skip
        rows.append(
            {"instrument_id": iid, "period_end": "2014-12-31", "fiscal_period": fiscal,
             "announcement_date": announced, "rd_expense_ytd": 12.5, "source": source,
             "raw_payload_id": 1, "data_as_of": announced,
             "collected_at": "2026-12-13 00:00:00",
             "data_json": json.dumps({"industry_code": "ci"})}
        )  # fmt: skip
    con = sqlite3.connect(db)
    _insert(con, "quarterly_statements", rows)
    con.commit()
    con.close()
    loaded = tool.load_q4(db, date(2017, 3, 31))
    assert list(loaded) == [1]
    assert loaded[1][RD_END] == tool.Q4Row(date(2015, 3, 31), RD_END, 12.5, "ci", ())


def test_aq2_order_is_round32s_aq2_list(copied, tmp_path):
    """``aq2_order`` (PR #1577 review): on each 3/31 event day of the
    fixture, the same names as ``round32_research.plan_events``' AQ2 list."""

    end = date(2019, 12, 31)
    ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                        end, tmp_path / "raw"))  # fmt: skip
    sessions = ctx.panel.sessions
    theirs = r32.plan_events(ctx.aq2, "AQ2", 1, len(sessions) - 1)
    start = ex.start_index(sessions, r32.HYPOTHESES["AQ2"]["start"])
    compared = 0
    for at, quarter in tool.annual_events(sessions):
        if at + 1 >= len(sessions):
            continue
        members = lib.universe(ctx.panel, sessions[at], tool.MIN_LOTS)
        mine, rd_at = tool.aq2_order(ctx, sessions[at], members, quarter)
        if start is None or sessions[at] < sessions[start]:
            assert mine == set()
            continue
        assert mine == set(theirs.picks[at + 1]), sessions[at]
        assert rd_at
        compared += 1
    assert compared >= 3


# --- 第 3、4 點: R_i, IE and the missing reasons ------------------------------------


def test_ie_by_hand():
    """IE = P ÷ R: 3 ÷ 150 = 0.02, 7 ÷ 100 = 0.07, 1 ÷ 25 = 0.04."""

    assert value_of(n_grants(1, 3), 150.0).value == pytest.approx(0.02)
    assert value_of(n_grants(1, 7), 100.0).value == pytest.approx(0.07)
    assert value_of(n_grants(1, 1), 25.0).value == pytest.approx(0.04)


def test_the_q4_row_is_y_minus_3s():
    """實作釋義「Q4 列的取法」: (y − 3)-12-31's row; another year's or one
    announced after T is no row."""

    rows = n_grants(1, 2)
    assert value_of(rows, row=q4(40.0)).value == pytest.approx(0.05)
    assert value_of(rows, row=q4(40.0, end=date(2015, 12, 31))).reason == "no_q4"
    late = q4(40.0, announced=T_DAY + timedelta(days=1))
    assert value_of(rows, row=late).reason == "no_q4"


@pytest.mark.parametrize(
    "rows, row, reason",
    [
        ((), q4(100.0), "no_patents"),
        ("two", q4(None), "rd_null"),
        ("two", q4(None, industry="basi", na=("rd_expense_ytd",)), "financial"),
        ("two", q4(0.0), "rd_zero"),
        ("two", q4(-10.0), "rd_negative"),
        ("two", {}, "no_q4"),
        ("two", q4(100.0, industry="basi"), "mismatch"),
        ("two", q4(None, industry="ci", na=("rd_expense_ytd",)), "financial"),
    ],
)  # fmt: skip
def test_each_missing_reason(rows, row, reason):
    grants = n_grants(1, 2) if rows == "two" else ()
    got = value_of(grants, row=row)
    assert got.value is None and got.reason == reason


def test_the_first_reason_only():
    """統籌已定: the denominator's reasons first, then 0 patents."""

    assert value_of((), row={}).reason == "no_q4"
    assert value_of(
        (), row=q4(None, industry="basi", na=("rd_expense_ytd",))
    ).reason == ("financial")
    assert value_of((), row=q4(0.0)).reason == "rd_zero"
    assert value_of((), row=q4(-1.0)).reason == "rd_negative"


def test_the_list_large_first_both_markets_and_ties_by_the_hash():
    """第 5 點: 25 valued take the first 20 large first (IE i ÷ 100); two of
    the same value by sha256(<T>:<instrument_id>); the missing ones are not
    in the sub-population (no fill), they stay in the population."""

    grants = {i: n_grants(i, i) for i in range(1, 26)}
    grants[24] = n_grants(24, 25)  # a tie with 25
    q4s = {i: q4(100.0) for i in range(1, 27)}  # 26: 0 patents
    items = [flat(i, SESSIONS) for i in range(1, 27)]
    ctx = hand_ctx(items, grants, q4s)
    ctx.panel.symbols.update({i: ("TPEx", f"S{i}", "") for i in range(1, 26, 2)})
    on = plan(ctx)
    tie = sorted((24, 25), key=lambda i: pr.tie_break(T_DAY, i))
    assert on.picks[T + 1] == [*tie, *range(23, 5, -1)]
    assert on.subset[T + 1] == list(range(1, 26))
    assert on.population[T + 1] == list(range(1, 27))
    (event,) = on.events
    assert (event["valued"], event["names"], event["no_patents"]) == (25, 20, 1)
    assert event["patent_bands"] == [0, 0, 20]
    assert on.signal_days == 1 and on.event_days == 1


def test_the_missing_reasons_are_counted_apart():
    grants = {i: n_grants(i, 2) for i in range(1, 9)}
    q4s = {
        2: q4(None, industry="basi", na=("rd_expense_ytd",)),
        3: q4(100.0, industry="ins"),
        4: q4(None),
        5: q4(0.0),
        6: q4(-5.0),
        7: q4(100.0),  # valued
        8: q4(20.0),  # valued
        9: q4(100.0),  # no patents
    }  # 1: no Q4 row
    items = [flat(i, SESSIONS) for i in range(1, 10)]
    on = plan(hand_ctx(items, grants, q4s))
    (e,) = on.events
    assert {k: e[k] for k in tool.MISSING_ORDER} == {
        "no_q4": 1, "financial": 1, "mismatch": 1, "rd_null": 1, "rd_zero": 1,
        "rd_negative": 1, "no_patents": 1,
    }  # fmt: skip
    assert (e["members"], e["valued"], e["names"]) == (9, 2, 2)
    assert on.picks[T + 1] == [8, 7]
    assert on.subset[T + 1] == [7, 8] and len(on.population[T + 1]) == 9


def test_the_unrestricted_counts_are_not_limited_to_the_population():
    """登記段「依事件日的檔數」的三欄: every company of the rows read."""

    grants = {
        1: n_grants(1, 1),
        2: n_grants(2, 1),
        50: n_grants(50, 2),
        51: n_grants(51, 1),
    }
    q4s = {1: q4(10.0), 50: q4(10.0), 52: q4(5.0), 53: q4(0.0)}
    items = [flat(i, SESSIONS) for i in (1, 2)]  # 50～53 not in the population
    on = plan(hand_ctx(items, grants, q4s))
    assert on.events[0]["unrestricted"] == {"inventions": 4, "rd_positive": 3,
                                            "ie_valued": 2}  # fmt: skip
    assert on.events[0]["valued"] == 1


# --- 第 6 點: the account ---------------------------------------------------------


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
    """第 6 點: each name 1/20 of T+1's cash; 15 names leave 5/20 in cash, not
    filled; a name without a bar, suspended or locked up leaves its share in
    cash (not filled); held to the next event day's close (the last one past
    the end: unsold); the population and the sub-population 1/n each."""

    names = list(range(1, 16))
    prices = {(i, s): (10.0, 10.0) for i in range(1, 18) for s in range(0, 30)}
    del prices[(3, 1)]  # no bar at T+1
    planned = tool.Plan(picks={1: names, 11: [16]}, population={1: [*names, 16, 17], 11: [17]},
                        subset={1: names, 11: [16]}, dues={1: 10, 11: 21})  # fmt: skip
    ctx = SimpleNamespace(quote=quote_of(prices, locked={(2, 1)}, suspended={(4, 1)}))
    mine, population, subset = tool.engines(ctx, "BU1", planned, 1, 20)
    first = [p for p in mine.positions if p.bought == 1]
    assert {p.instrument_id for p in first} == set(names) - {2, 3, 4}
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert all((p.due, p.sold, p.how) == (10, 10, "close") for p in first)
    assert mine.counts["limit_up"] == 1
    assert mine.counts["not_tradable"] == 2  # 3 without a bar, 4 suspended
    assert mine.invested[0] == pytest.approx(12 / 20, abs=0.01)  # 8/20 in cash
    second = [p for p in mine.positions if p.bought == 11]
    assert second[0].cost == pytest.approx(mine.equity[10 - 1] / 20)
    assert mine.counts["unsold"] == 1 and second[0].sold is None  # due 21 > 20
    pop = [p for p in population.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 17) for p in pop) and len(pop) == 14
    sub = [p for p in subset.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 15) for p in sub)


def test_25_valued_buy_20_and_15_leave_5_20_in_cash():
    for n, bought in ((25, 20), (15, 15)):
        grants = {i: n_grants(i, i) for i in range(1, n + 1)}
        q4s = {i: q4(100.0) for i in range(1, n + 1)}
        items = [flat(i, SESSIONS) for i in range(1, n + 1)]
        on = plan(hand_ctx(items, grants, q4s))
        prices = {(i, s): (10.0, 10.0) for i in range(1, n + 1) for s in range(60)}
        mine, _p, _s = tool.engines(SimpleNamespace(quote=quote_of(prices)), "BU1", on,
                                    T + 1, 59)  # fmt: skip
        assert len(mine.positions) == bought
        assert all(p.cost == pytest.approx(1 / 20) for p in mine.positions)
        assert mine.invested[0] == pytest.approx(bought / 20, abs=0.01)


def test_a_name_locked_up_at_10_percent_is_cash():
    """實作釋義「漲跌幅依日期」: from 2016 on ±10 % (exit_research.daily_limit)."""

    assert er.daily_limit(date(2016, 4, 1)) == Fraction(1, 10)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)


# --- 第 11 點: the listed parts -----------------------------------------------------


def test_the_rd_rank_median_by_hand():
    """R_i's rank share in the sub-population ((below + 1) ÷ n), the
    list's median: 21 valued with R = 10 × i, the list is the 20 of the
    largest IE (P = 22 − i ... i.e. 1～20 by IE), their R rank shares."""

    grants = {i: n_grants(i, 1) for i in range(1, 22)}
    q4s = {i: q4(10.0 * i) for i in range(1, 22)}  # IE = 1 ÷ (10 i): small R first
    items = [flat(i, SESSIONS) for i in range(1, 22)]
    on = plan(hand_ctx(items, grants, q4s))
    (e,) = on.events
    assert on.picks[T + 1] == list(range(1, 21))
    # shares of R: i ÷ 21 for 1～20, the median of 1/21 .. 20/21 is 10.5/21
    assert e["rd_rank_median"] == pytest.approx(10.5 / 21)
    assert e["patent_bands"] == [20, 0, 0]


def test_the_flags_and_the_ky_names():
    grants = {1: [grant("I1", own=False)], 2: [grant("I2", date(2016, 1, 4))],
              3: [grant("I3")]}  # fmt: skip
    q4s = {i: q4(100.0) for i in (1, 2, 3)}
    days = weekdays(date(2016, 1, 4), 400)
    items = [flat(1, days), series(2, [None] * 5 + [10.0] * 395, days), flat(3, days)]
    ctx = hand_ctx(items, grants, q4s, sessions=days, names={3: "虛構科技-KY"})
    at = days.index(T_DAY)
    on = plan(ctx, at + 1, len(days) - 1)
    e = on.events[0]
    assert (e["subsidiary_only"], e["prelisting"], e["ky"]) == (1, 1, 1)


def test_the_industries_by_hand():
    """實作釋義「產業分布的取法」: a name with two codes counted in each; one
    not in the member table is unknown (round50_research.industries_of)."""

    grants = {i: n_grants(i, i) for i in range(1, 5)}
    q4s = {i: q4(100.0) for i in range(1, 5)}
    items = [flat(i, SESSIONS) for i in range(1, 5)]
    d0 = SESSIONS[0]

    def member(i, code):
        label = im.GROUP_LABELS["TWSE"][code]
        return ms.Member("TWSE", code, label, im.group_id(label), f"S{i}",
                         im.retroactive("TWSE", code, d0.isoformat()))  # fmt: skip

    rows = [member(1, "24"), member(2, "24"), member(2, "25"), member(3, "25")]
    ctx = hand_ctx(items, grants, q4s, snapshots={d0: rows})
    on = plan(ctx)
    part = on.events[0]["industries"]
    g = {code: im.group_id(im.GROUP_LABELS["TWSE"][code]) for code in ("24", "25")}
    assert sorted(part["top"]) == sorted([[g["24"], 2], [g["25"], 2]])
    assert part["unknown"] == 1


def test_the_overlaps_and_the_days_not_counted():
    """實作釋義「重疊比例只列出」: |BU1 ∩ other| ÷ BU1's names; a day without
    either list is not averaged, counted apart."""

    grants = {i: n_grants(i, i) for i in range(1, 5)}
    q4s = {i: q4(100.0) for i in range(1, 5)}
    items = [flat(i, SESSIONS) for i in range(1, 6)]
    lists = {
        "AQ2": {1, 2, 5},
        "AG2": {1},
        "AH1": set(),
        "AB1": {1, 2, 3, 4},
        "AJ1": {9},
    }
    on = plan(hand_ctx(items, grants, q4s), lists=lists)
    assert on.events[0]["overlap"] == {"AQ2": 0.5, "AG2": 0.25, "AH1": None, "AB1": 1.0,
                                       "AJ1": 0.0}  # fmt: skip
    assert on.apart == Counter(AH1=1)
    assert on.overlap["AQ2"] == {"2017": [0.5]}
    empty = plan(hand_ctx(items, {}, q4s), lists=lists)
    assert all(share is None for share in empty.events[0]["overlap"].values())
    assert empty.apart == Counter({name: 1 for name in tool.OVERLAPS})


@pytest.mark.parametrize(
    "xs, ys, rho",
    [
        ([1, 2, 3, 4], [10, 20, 30, 40], 1.0),
        ([1, 2, 3, 4], [40, 30, 20, 10], -1.0),
        # ties: ranks (1, 2.5, 2.5, 4) and (1, 2, 3, 4): 4.5 ÷ √(4.5 × 5)
        ([1, 2, 2, 3], [1, 2, 3, 4], 4.5 / (4.5 * 5) ** 0.5),
        ([1], [1], None),
        ([2, 2, 2], [1, 2, 3], None),
    ],
)
def test_spearman_with_ties_takes_their_mean_rank(xs, ys, rho):
    got = tool.spearman([float(x) for x in xs], [float(y) for y in ys])
    assert got == (None if rho is None else pytest.approx(rho))
    assert tool.average_ranks([5.0, 1.0, 5.0, 3.0]) == [3.5, 1.0, 3.5, 2.0]


def test_the_spearman_is_among_the_sub_population_with_rd_at():
    grants = {i: n_grants(i, i) for i in range(1, 6)}  # IE 0.01 .. 0.05
    q4s = {i: q4(100.0) for i in range(1, 6)}
    items = [flat(i, SESSIONS) for i in range(1, 7)]
    rd_at = {
        1: 0.5,
        2: 0.4,
        3: 0.3,
        6: 9.0,
    }  # 4, 5 without; 6 not in the sub-population
    on = plan(hand_ctx(items, grants, q4s), lists={"rd_at": rd_at})
    e = on.events[0]
    assert e["spearman_n"] == 3 and e["spearman"] == pytest.approx(-1.0)


def test_the_delisted_by_year_and_the_invested_estimate():
    grants = {2: n_grants(2, 2), 3: n_grants(3, 3)}
    q4s = {i: q4(100.0) for i in (1, 2, 3)}
    items = [flat(i, SESSIONS) for i in (1, 2, 3)]
    ctx = hand_ctx(items, grants, q4s, statuses={1: "delisted", 2: "transferred"},
                   quote=lambda i, s: None if i == 2 else pr.Quote(10.0, 10.0, True))  # fmt: skip
    on = plan(ctx)
    by_year = tool.delisted_by_year(on.coverage)["2017"]
    assert (by_year["members"], by_year["missing"], by_year["delisted"],
            by_year["delisted_missing"]) == (3, 1, 2, 1)  # fmt: skip
    assert on.events[0]["fillable"] == 1
    assert tool.invested_estimate(on.events) == pytest.approx(1 / 20)


def test_the_questions_by_hand():
    """範圍第 5 項: the counts against the registration's."""

    sessions = weekdays(date(2016, 3, 1), 1000)
    unrestricted = {"inventions": 614, "rd_positive": 1257, "ie_valued": 519}
    events = [
        {"signal_date": "2016-03-31", "window_year": 2015, "rd_year": 2013,
         "valued": 251, "members": 480, "unrestricted": unrestricted},  # 229 + 22 (≤ 22.9)
        {"signal_date": "2017-03-31", "window_year": 2016, "rd_year": 2014,
         "valued": 240, "members": 500,
         "unrestricted": {**unrestricted, "inventions": 600}},  # 219 + 21 (≤ 21.9)
        {"signal_date": "2018-04-02", "window_year": 2017, "rd_year": 2015,
         "valued": 19, "members": 500, "unrestricted": unrestricted},
    ]  # fmt: skip
    checks = {
        "years": {2015: {"issues": 36}, 2016: {"issues": 35}, 2017: {"issues": 36}},
        "kinds": {"B": 3, "B1": 1, "X": 2},
        "unavailable": {2014: 3, 2016: 2},
    }
    rd_years = {2013: {"negative": 0}, 2014: {"negative": 1}, 2019: {"negative": 4}}
    q = tool.questions({"events": events}, "exploration", sessions, checks, rd_years)
    assert q["events"][2] is True  # 2019-04-01 missing
    assert q["ranges"] == [["2018-04-02", 19, 221]]
    assert q["few"] == [["2018-04-02", 19]]
    assert q["unrestricted"] == [
        ["2017-03-31", {"inventions": [600, 603], "rd_positive": [1257, 1318],
                        "ie_valued": [519, 513]}],
        ["2018-04-02", {"rd_positive": [1257, 1389], "ie_valued": [519, 535],
                        "inventions": [614, 620]}],
    ]  # fmt: skip
    assert q["odd_periods"] == {2016: 35} and q["odd_kinds"] == {"X": 2}
    assert q["unavailable"] == {2016: 2} and q["negative"] == {2014: 1}
    assert q["ask"] is True
    assert q["days"][0] == sum(
        date(2016, 3, 31) <= d <= date(2019, 12, 31) for d in sessions
    )


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.47, "前瞻觀察"), (3.474, "前瞻觀察"),
     (3.475, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_475(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 1440
STOCKS = range(1, 31)
DELISTED = {
    29: 380,
    30: 1150,
}  # the last bar: 2016-06 (exploration), 2019-05 (validation)
INDEX_ID = 90
FINANCIAL = 25  # basi, rd not_applicable
RD_NULL = 26
NO_PATENTS = 27
NO_Q4 = 28
SUBSIDIARY = 5  # has a subsidiary's grants too
APPLICANT = "虛構申請人{}號股份有限公司"


def trading_days() -> list[date]:
    return weekdays(date(2015, 1, 5), N_SESSIONS)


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


def statement_rows() -> list[dict]:
    rows = []
    for i in STOCKS:
        if i == NO_Q4:
            continue
        for year in range(2013, 2020):
            for k, (month, day) in enumerate(((3, 31), (6, 30), (9, 30), (12, 31)), 1):
                end = date(year, month, day)
                announced = (date(year + 1, 3, 31) if month == 12 else
                             {3: date(year, 5, 15), 6: date(year, 8, 14),
                              9: date(year, 11, 14)}[month])  # fmt: skip
                data = {"industry_code": "basi" if i == FINANCIAL else "ci"}
                rd = 100.0 * k + 37 * ((i * 7 + year) % 23) + i
                if i == FINANCIAL:
                    data["not_applicable"] = ["rd_expense_ytd"]
                    rd = None
                if i == RD_NULL:
                    rd = None
                rows.append(
                    {"instrument_id": i, "period_end": end.isoformat(), "fiscal_period": f"Q{k}",
                     "announcement_date": announced.isoformat(), "rd_expense_ytd": rd,
                     "total_assets": 40_000.0 + 900 * i + 100 * k, "cash": 5000.0 + 70 * i,
                     "total_liabilities": 10_000.0 + 300 * i,
                     "operating_income_ytd": 1000.0 + 50 * i * k,
                     "operating_expense_ytd": 2000.0, "selling_expense_ytd": 500.0,
                     "admin_expense_ytd": 600.0, "source": "mops_tifrs_zip",
                     "raw_payload_id": 1, "data_as_of": announced.isoformat(),
                     "collected_at": "2026-12-13 00:00:00", "data_json": json.dumps(data)}
                )  # fmt: skip
    return rows


def patent_rows() -> list[dict]:
    rows = []

    def row(cert, day, kind, own, parent, seq=1, name=None):
        issue = (day.month - 1) * 3 + 1
        rows.append(
            {"volume": day.year - 1973, "issue": issue, "announce_date": day.isoformat(),
             "kind": kind, "certificate_number": cert, "applicant_count": 1,
             "applicant_seq": seq, "applicant_name_zh": name or APPLICANT.format(own or parent),
             "applicant_country": "TW", "instrument_id": own,
             "parent_instrument_id": parent,
             "available_date": (day + timedelta(days=2)).isoformat(),
             "available_rule": "second_session_after_announce", "source": "tipo",
             "raw_payload_id": 1, "data_as_of": day.isoformat(),
             "collected_at": "2026-12-13 00:00:00"}
        )  # fmt: skip

    for year in range(2014, 2020):
        for i in STOCKS:
            if i == NO_PATENTS:
                continue
            day = date(year, 1 + (i % 12), 1)
            first = "B1" if year == 2013 else "B"
            for k in range(1 + (i * 3 + year) % 6):
                row(f"I{year}{i:03d}{k}", day, first, i, None)
            row(f"M{year}{i:03d}", day, "U", i, None)
            row(f"D{year}{i:03d}", day, "S", i, None)
        for k in range(2):
            row(f"I{year}9{k}", date(year, 7, 1), "B", None, SUBSIDIARY, 2,
                "虛構子公司五號股份有限公司")  # fmt: skip
        row(f"I{year}99", date(year, 8, 1), "B", None, None, 1, "虛構個人申請人")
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
                [day.isoformat(), "TWSE", code, "", label, im.group_id(label), f"ZX{i}",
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


def _insert(con: sqlite3.Connection, table: str, rows: list[dict]) -> None:
    keys = list(rows[0])
    con.executemany(
        f"insert into {table} ({', '.join(keys)}) values ({', '.join('?' for _ in keys)})",
        [[row[k] for k in keys] for row in rows],
    )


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
                {"id": i, "exchange": "TWSE" if i % 2 else "TPEx", "symbol": f"ZX{i}",
                 "name": f"N{i}" + ("-KY" if i == 3 else ""),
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
    _insert(con, "quarterly_statements", statement_rows())
    _insert(con, "patent_grants", patent_rows())
    con.commit()
    con.close()
    write_members(path_.parent)
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round55") / "stock.db")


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
VALIDATION_SPAN = (date(2019, 1, 2), date(2019, 12, 31))
EXPLORATION_EVENTS = ["2016-03-31", "2017-03-31", "2018-04-02"]


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    """The exploration from 2016-03-31 to 2018-12-31 (3 event days), the
    validation 2019-01-02～2019-12-31 (2019-04-01), the used from 2020-01-02
    (2020-03-31)."""

    segments = {
        "exploration": (None, EXPLORATION_END),
        "validation": VALIDATION_SPAN,
        "used": (date(2020, 1, 2), DAYS[-1]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BU1") -> int:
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
    data["hypotheses"]["BU1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def execute(db: Path, *sql: str) -> None:
    con = sqlite3.connect(db)
    for line in sql:
        con.execute(line)
    con.commit()
    con.close()


SYMBOL = re.compile(r"ZX\d+")


def public_text(folder: Path) -> str:
    names = ("explore.md", "explore.json", "summary.md", "tables.json", "equity.csv",
             "coverage.md", "coverage.json", "ledger-entries.json")  # fmt: skip
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(folder.rglob("*"))
        if path.is_file() and path.name in names
    )


def assert_private(folder: Path) -> None:
    """範圍第 4 項: no applicant's name and no symbol in the public files."""

    text = public_text(folder)
    assert text
    assert "虛構" not in text
    assert not SYMBOL.search(text)
    assert_tables(folder)


SEPARATOR = re.compile(r"^\|(?: *:?-+:? *\|)+$")


def assert_tables(folder: Path) -> None:
    """PR #1577 review 7670851331: every Markdown table's separator row has
    as many cells as its header (GFM shows no table otherwise)."""

    found = 0
    for path in sorted(folder.rglob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for head, line in zip(lines, lines[1:]):
            if head.startswith("|") and SEPARATOR.match(line):
                found += 1
                cells = head.strip().strip("|").split("|")
                assert len(cells) == line.count("|") - 1, (path.name, head)
    assert found


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round55_research", "1576", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (55, 1, 98)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.475)
    assert report["read_until"] == EXPLORATION_END.isoformat()
    row_ = report["hypotheses"]["BU1"]
    assert row_["engine"] == "events" and row_["subset_excess"]["mean"] is not None
    assert row_["window"]["first_signal"] == "2016-03-31"
    assert (row_["window"]["event_days"], row_["window"]["signal_days"]) == (3, 3)
    assert 0 < row_["invested"] <= 1 and row_["unsold_share"] is not None
    days = sum(date(2016, 4, 1) <= d <= EXPLORATION_END for d in DAYS)
    assert row_["window"]["days"] == row_["days"] == days
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 98 個" in text_ and "驗證段 t ≥ 3.475" in text_
    for key in ("literature", "BU1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BU1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BU1", "round55_research", 55, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BU1" / file).is_file(), file
    summary = (out / "BU1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["literature"]
    assert lines[3] == tool.OVERLAP_NOTE["BU1_survivor"]
    assert tool.DEGENERATE["BU1"] in summary and tool.LIMITS["BU1"] in summary
    for key in ("events", "patents", "rd_rank", "flags", "turnover", "industries",
                "unrestricted", "overlaps", "spearman", "delisted", "subset", "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    readme = (out / "BU1" / "README.md").read_text(encoding="utf-8")
    assert tool.OVERLAP_NOTE["private"] in readme
    assert_private(out)
    assert "| 事件日 | 窗口年 |" in summary
    picks = (out / "BU1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    assert "虛構" not in "\n".join(picks)  # no applicant name read at all
    tables = read_json(out / "BU1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == EXPLORATION_EVENTS
    first = tables["events"][0]
    assert (first["window_year"], first["rd_year"]) == (2015, 2013)
    # 25 basi (not_applicable), 26 NULL, 27 no patents, 28 no Q4 rows
    assert (first["financial"], first["rd_null"], first["no_patents"], first["no_q4"]) == (
        1, 1, 1, 1,
    )  # fmt: skip
    assert first["valued"] == first["members"] - 4 and first["names"] == 20
    assert first["industries"]["unknown"] >= 1  # 28～30 are not in the members
    assert set(first["overlap"]) == set(tool.OVERLAPS)
    assert first["overlap"]["AQ2"] is not None  # AQ2's rd_at on the same rows


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BU1 already in" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_475(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BU1", "round55_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.475
    assert validation["read_until"] == VALIDATION_SPAN[1].isoformat()
    tables = read_json(tmp_path / "validation" / "BU1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == ["2019-04-01"]
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.475（沒有 t 下限）" in text_
    assert_private(tmp_path / "validation")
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
    assert list(validation["used"]) == ["BU1"]
    used = read_json(tmp_path / "validation" / "BU1" / "used" / "tables.json")
    assert [e["signal_date"] for e in used["events"]] == ["2020-03-31"]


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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BU1"], Path("m")),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c", Path("m"))):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_panel_is_adjusted_and_the_rows_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True``; the patent rows announced and the Q4 rows
    announced to the segment's last day; the member snapshots to the last
    day; the statuses."""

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
    finally:
        pr.load_market = original
    assert calls == [True]
    last = max(g.announced for years in ctx.grants.values() for rows in years.values()
               for g in rows)  # fmt: skip
    assert last <= end and last.year == 2017
    assert max(r.announced for rows in ctx.q4.values() for r in rows.values()) == (
        date(2017, 3, 31)
    )
    assert all(
        r.period_end.month == 12 for rows in ctx.q4.values() for r in rows.values()
    )
    assert SUBSIDIARY in ctx.grants and NO_PATENTS not in ctx.grants
    assert NO_Q4 not in ctx.q4
    assert ctx.groups.snapshot_days == [DAYS[0], DAYS[400]]
    assert ctx.statuses[29] == "delisted"


def test_coverage_only_computes_no_return_and_the_same_counts(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body, ensure_ascii=False)
    for word in ("excess", "absolute", "verdict", "equity", '"curves"'):
        assert word not in dumped, word
    assert_private(out)
    assert "| 事件日 | 窗口年 |" in (out / "coverage.md").read_text(encoding="utf-8")
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    assert body["both_columns"] == 0
    part = body["segments"]["exploration"]
    row_ = part["hypotheses"]["BU1"]
    assert set(row_["seconds"]) >= {"plan", "ie", "listed", "aq2_order", "ag2_order",
                                    "ah1_order", "ab1_order", "aj1_order", "industries",
                                    "spearman", "unrestricted"}  # fmt: skip
    assert set(part["load_seconds_parts"]) == {
        "panel", "patents", "q4", "overlap_statements", "foreign", "members",
    }  # fmt: skip
    assert 0 < row_["invested"] <= 1
    q = row_["questions"]
    assert q["events"][0] == EXPLORATION_EVENTS and q["ask"] is True  # small fixture
    assert q["periods"] == {
        "2015": 12,
        "2016": 12,
        "2017": 12,
    }  # one issue a month here
    assert q["odd_kinds"] == {} and q["unavailable"] == {} and q["negative"] == {}
    # the checks: the issues by year, the kinds, the Q4 R by year
    checks = part["checks"]
    assert checks["years"]["2015"]["issues"] == 12
    assert set(checks["kinds"]) == {"B", "U", "S"}
    rd_years = part["rd_years"]
    assert rd_years["2013"]["not_applicable"] == 1 and rd_years["2013"]["null"] == 1
    assert rd_years["2013"]["rows"] == len(STOCKS) - 1
    first = row_["events"][0]
    assert first["unrestricted"]["inventions"] == len(STOCKS) - 1  # 27 has none
    validation = body["segments"]["validation"]["hypotheses"]["BU1"]
    assert validation["questions"]["events"][0] == ["2019-04-01"]
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BU1" / "tables.json")
    for key in ("coverage", "delisted", "overlap", "spearman"):
        assert row_[key] == tables[key], key
    simulated = [
        {k: v for k, v in e.items() if k != "invested"} for e in tables["events"]
    ]
    assert row_["events"] == simulated
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段的對照" in md and "都有值的列：0" in md
    assert tool.DEGENERATE["BU1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BU1"])  # fmt: skip


REFUSALS = {
    "no patent_grants": ("drop table patent_grants", "has no patent_grants table"),
    "no kind": ("alter table patent_grants rename column kind to kind_x",
                "the patent_grants table has no kind column"),
    "no available_date": (
        "alter table patent_grants rename column available_date to available_x",
        "the patent_grants table has no available_date column"),
    "no quarterly_statements": ("drop table quarterly_statements",
                                "has no quarterly_statements table"),
    "no rd_expense_ytd": (
        "alter table quarterly_statements rename column rd_expense_ytd to rd_x",
        "the quarterly_statements table has no rd_expense_ytd column"),
    "no fiscal_period": (
        "alter table quarterly_statements rename column fiscal_period to fiscal_x",
        "the quarterly_statements table has no fiscal_period column"),
}  # fmt: skip


def runs(db, tmp_path, report):
    return {
        "exploration": lambda: explore(db, tmp_path / "x"),
        "validation": lambda: validate(db, tmp_path / "x", report),
        "coverage": lambda: explore(
            db, tmp_path / "x", "--coverage-only", hypotheses=None
        ),
    }


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
@pytest.mark.parametrize("case", list(REFUSALS))
def test_the_tables_and_their_columns_refuse_every_run_before_the_bars(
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
    capsys.readouterr()
    assert runs(db, tmp_path, report)[mode]() == 2
    assert any(words in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
def test_a_row_with_both_columns_refuses_every_run_with_its_count_only(
    explored, tmp_path, monkeypatch, capsys, mode
):
    """PR #1575 review: the whole table's rows with both instrument_id and
    parent_instrument_id; the message has the count only."""

    db, out = explored
    report = passed_report(out, tmp_path)
    execute(db, "update patent_grants set parent_instrument_id = 9 where instrument_id "
                "is not null and announce_date >= '2019-01-01' and kind = 'U'")  # fmt: skip
    con = sqlite3.connect(db)
    n = con.execute("select count(*) from patent_grants where instrument_id is not null "
                    "and parent_instrument_id is not null").fetchone()[0]  # fmt: skip
    con.close()
    assert n == len(STOCKS) - 1
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])
    capsys.readouterr()
    assert runs(db, tmp_path, report)[mode]() == 2
    (line,) = refused(capsys)
    assert f"has {n} rows with both instrument_id and parent_instrument_id" in line
    assert "虛構" not in line and not SYMBOL.search(line)
    assert loads == [] and not (tmp_path / "x").exists()


@pytest.mark.parametrize("mode", ["exploration", "coverage"])
def test_the_member_table_refuses(copied, tmp_path, monkeypatch, capsys, mode):
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    run = runs(copied, tmp_path, None)[mode]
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


def test_data_after_the_exploration_do_not_change_it(explored, fixture_db, tmp_path):
    """AC-2 段落: bars, patent rows and Q4 rows after the exploration's end
    changed, the exploration's numbers are the same."""

    _db, out = explored
    base = tmp_path / "other"
    base.mkdir()
    other = copy_of(fixture_db, base)
    end = EXPLORATION_END.isoformat()
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5 where trading_date > '{end}'",
        f"update quarterly_statements set rd_expense_ytd = 1.0 where announcement_date > '{end}'",
        f"update patent_grants set kind = 'B', available_date = '2018-01-02' "
        f"where announce_date > '{end}'",
        "insert into patent_grants (volume, issue, announce_date, kind, certificate_number, "
        "applicant_count, applicant_seq, instrument_id, available_date, available_rule, "
        "source, raw_payload_id, data_as_of, collected_at) values (46, 1, '2019-01-01', 'B', "
        "'I2019X', 1, 1, 1, '2017-01-03', 'x', 'tipo', 1, '2019-01-01', '2026-12-13 00:00:00')",
    )  # fmt: skip
    with pytest.MonkeyPatch.context() as m:
        compressed(m, base, other)
        assert explore(other, base / "exploration") == 0
    mine, theirs = (
        read_json(folder / "explore.json")["hypotheses"]["BU1"]
        for folder in (out, base / "exploration")
    )
    keys = ("window", "excess", "absolute_mean", "taiex_excess", "subset_excess",
            "invested", "overlaps", "spearman", "verdict")  # fmt: skip
    for key in keys:
        assert mine[key] == theirs[key], key
    tables = [read_json(folder / "BU1" / "tables.json")["events"]
              for folder in (out, base / "exploration")]  # fmt: skip
    assert tables[0] == tables[1]
    assert (out / "BU1" / "equity.csv").read_bytes() == (
        base / "exploration" / "BU1" / "equity.csv"
    ).read_bytes()
