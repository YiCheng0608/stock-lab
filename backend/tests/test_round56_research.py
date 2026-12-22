"""tools/research/round56_research.py: the registered BV1 (#1588).

The registered numbers (the event days, the table and its columns, which
NULL is 0, the quarters, the revenue months, N, the start, the segments, the
thresholds) are asserted as written in docs/spec/evidence.md 第五十六輪：BV1.
NOA, REV12, ``d_ato``, the missing reasons, the list, the account and the
listed parts are checked on hand-made rows (made-up values, the expected
numbers worked out in the test); the gate ("each once"), the refusals and
the reports run on a synthetic copy on a compressed calendar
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
    MonthlyRevenue,
    QuarterlyStatement,
    RawPayload,
)
from app.strategies import levels

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1588#issuecomment-1"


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
fe = _tool("feature_evidence")
im = _tool("industry_members")
ms = _tool("mainstream_research")
mf = _tool("model_features")
mr = _tool("model_research")
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r16 = _tool("round16_research")
r17 = _tool("round17_research")
r20 = _tool("round20_research")
r23 = _tool("round23_research")
r24 = _tool("round24_research")
r25 = _tool("round25_research")
r26 = _tool("round26_research")
r29 = _tool("round29_research")
r32 = _tool("round32_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r50 = _tool("round50_research")
r55 = _tool("round55_research")
tool = _tool("round56_research")
NAMES = ("BV1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), *range(46, 51), 55)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bv1 = h["BV1"]
    assert bv1["engine"] == "events" and bv1["rule"] == "quarterly"
    assert bv1["keys"] == (("d_ato", r5.HIGH),)
    assert bv1["top"] == 20 and bv1["hold"] == "next_event"
    assert bv1["start"] == ("date", date(2015, 5, 15))
    assert bv1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        56,
        1,
        99,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.478
    assert round(ex.validation_min_t(99), 3) == 3.478
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "d3bcc94c" and tool.DESIGN == "1588"
    assert tool.DECISION.endswith("issues/1585#issuecomment-7684430607")
    assert tool.FIRST_SIGNAL == date(2015, 5, 15)
    assert tool.VALIDATION_FIRST_EVENT == date(2020, 3, 31)
    assert tool.MIN_LOTS == 1000.0
    assert tool.CAPITAL_REDUCTION is True
    # 第 3 點: the table, the 16 columns, which NULL is 0
    assert (tool.STATEMENT_TABLE, tool.STATEMENT_SOURCE) == (
        "quarterly_statements", "mops_tifrs_zip",
    )  # fmt: skip
    assert tool.REQUIRED == ("total_assets", "total_liabilities", "cash")
    assert tool.INVESTMENTS == ("st_inv_fvtpl", "st_inv_fvoci", "st_inv_amortised",
                                "st_inv_afs", "st_inv_htm", "st_inv_no_active_market",
                                "st_inv_at_cost")  # fmt: skip
    assert tool.OTHER_FINANCIAL == "other_current_financial_assets"
    assert tool.DEBTS == mf.DEBTS == ("short_term_borrowings", "short_term_bills_payable",
                                      "long_term_current_portion",
                                      "bonds_payable_noncurrent",
                                      "long_term_borrowings")  # fmt: skip
    assert len(tool.NOA_FIELDS) == 16
    assert not set(tool.UNREAD) & set(tool.NOA_FIELDS)
    columns = set(QuarterlyStatement.__table__.columns.keys())
    assert set(tool.NEEDED_COLUMNS) <= columns and set(tool.UNREAD) <= columns
    assert set(tool.REVENUE_COLUMNS) <= set(MonthlyRevenue.__table__.columns.keys())
    assert tool.FINANCIAL_CODES == ("basi", "fh", "ins", "bd")
    assert tool.BACK == (4, 8) and tool.REVENUE_MONTHS == 12
    assert (tool.NOA_MIN, tool.REVENUE_MIN) == (0.0, 0.0)
    assert tool.MISSING_ORDER == ("stale", "financial", "rows", "fields", "noa",
                                  "months", "revenue")  # fmt: skip
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert tool.REFERENCE_REASON == "months"
    assert tool.REGISTERED_DAYS == {"exploration": 1139, "validation": 1153}
    assert tool.REGISTERED_EVENTS["exploration"] == (
        19, date(2015, 5, 15), date(2019, 11, 14),
    )  # fmt: skip
    assert tool.REGISTERED_EVENTS["validation"] == (
        19, date(2020, 3, 31), date(2024, 8, 14),
    )  # fmt: skip
    assert len(tool.REGISTERED_COUNTS) == 19
    assert tool.REGISTERED_COUNTS[date(2015, 5, 15)] == (
        1595, 30, 70, 30, 21, 3, 131, 1309, 466, 379, 47, 34, 379,
    )  # fmt: skip
    assert tool.REGISTERED_COUNTS[date(2019, 11, 14)] == (
        1730, 28, 30, 41, 35, 2, 77, 1515, 433, 383, 21, 11, 383,
    )  # fmt: skip
    assert all(
        len(v) == len(tool.REGISTERED_FIELDS) for v in tool.REGISTERED_COUNTS.values()
    )
    assert tool.REGISTERED_RANGES["valued_population"] == (392, 778)
    assert (tool.REGISTERED_SHARE, tool.FEW_NAMES, tool.Q2_MONTH) == (0.1, 20, 6)
    assert tool.OVERLAPS == ("AF2", "P2", "AB1", "AG2", "AH1", "BM1", "X7", "A2", "AV1")
    assert tool.OVERLAP_TOOLS == {
        "AF2": ("round23_research", 1), "P2": ("round15_research", 1),
        "AB1": ("round20_research", 1), "AG2": ("round24_research", 1),
        "AH1": ("round25_research", 1), "BM1": ("round50_research", 1),
        "X7": ("explore_research", 2), "A2": ("round17_research", 1),
        "AV1": ("model_research", 1),
    }  # fmt: skip
    assert all(not row[3] for row in tool.tool_versions().values())
    # imported, not rewritten
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.overlap_share is r10.overlap_share
    assert tool.delisted_by_year is r23.delisted_by_year and tool._gone is r23._gone
    assert tool._known is r23._known and tool._quarter_back is r23._quarter_back
    assert tool.rank_shares is r29.turnover_shares
    assert tool.industries_of is r50.industries_of
    assert tool.spearman is r55.spearman
    assert tool.quarter_events is r14.quarter_events
    assert "_revenues_known" in inspect.getsource(tool.known_revenues)
    assert "universe" in tool.plan_bv1.__code__.co_names
    assert "turnover_60" in inspect.getsource(tool.plan_bv1)
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    source = inspect.getsource(tool.other_lists)
    for call in ("r50.af2_names(", "r16.p2_names(", "r32.other_names(", "bm1_names(",
                 "x7_names(", "a2_names(", "av1_names("):  # fmt: skip
        assert call in source, call
    assert "r17.x7_names(" in inspect.getsource(tool.x7_names)
    assert "r17.sales_growth_36(" in inspect.getsource(tool.a2_names)
    assert "r50.cpl_chg(" in inspect.getsource(tool.bm1_names)
    assert "mr.ranked(" in inspect.getsource(tool.av1_names)


def _swap(key: str, value):
    return {"BV1": {**tool.HYPOTHESES["BV1"], key: value}}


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
    """#1588 AC-2: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.47),
        # 第 1 點: the event days
        (tool, "EVENT_RULE", "only 3/31"),
        (r14, "DEADLINES", r14.DEADLINES[1:]),
        (r14, "EVENT_DAY_RULE", "the deadline itself"),
        # 第 2、3 點: the table, the columns, which NULL is 0, the quarters
        (tool, "STATEMENT_TABLE", "quarterly_statement"),
        (tool, "STATEMENT_SOURCE", "mops_t163sb05"),
        (tool, "REQUIRED", tool.REQUIRED[:-1]),
        (tool, "INVESTMENTS", tool.INVESTMENTS[:-1]),
        (tool, "OTHER_FINANCIAL", "other_receivables"),
        (tool, "DEBTS", (*tool.DEBTS, "lease_liabilities_current")),
        (tool, "ZERO_WHEN_NULL", tool.ZERO_WHEN_NULL[:-1]),
        (tool, "UNREAD", ()),
        (tool, "NEEDED_COLUMNS", tool.NEEDED_COLUMNS[:-1]),
        (tool, "INDUSTRY_KEY", "report_format"),
        (tool, "FINANCIAL_CODES", ("basi", "fh")),
        (tool, "FOREIGN_RULE", "none"),
        (tool, "NOA_FORMULA", "the sum form"),
        (tool, "LATEST_RULE", "any quarter"),
        (tool, "BACK", (4, 12)),
        (tool, "BACK_RULE", "by fiscal_period"),
        # 第 4 點: the revenue months
        (tool, "REVENUE_TABLE", "monthly_revenue"),
        (tool, "REVENUE_COLUMNS", tool.REVENUE_COLUMNS[:-1]),
        (tool, "REVENUE_MONTHS", 11),
        (tool, "REVENUE_RULE", "annualised"),
        (fe, "SHARED_VERSION", fe.SHARED_VERSION + 1),
        # 第 5、6 點: the formula and the missing reasons in their order
        (tool, "FORMULA", "without the mean"),
        (tool, "NOA_MIN", -1.0),
        (tool, "REVENUE_MIN", -1.0),
        (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
        (tool, "MISSING_RULE", "missing filled with 0"),
        (tool, "NO_FILTER_RULE", "the financial industries excluded"),
        # 第 7、8 點: the order, N, the account
        (tool, "HYPOTHESES", _swap("keys", (("d_ato", r5.LOW),))),
        (tool, "HYPOTHESES", _swap("top", 30)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "ORDER", "by industry"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "SALE", "sold at T+1's open"),
        (tool, "BENCHMARK", "the population on the signal days only"),
        (tool, "SUBSET_RULE", "the first 50"),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "REFERENCE_REASON", "noa"),
        (tool, "REFERENCE_RULE", "every delisted name off"),
        # the tools imported
        (ex, "VERSION", 3),
        (r14, "VERSION", 2),
        (r42, "VERSION", 3),
        (r23, "VERSION", 2),
        (r15, "VERSION", 2),
        (r16, "VERSION", 2),
        (r17, "VERSION", 2),
        (r20, "VERSION", 2),
        (r24, "VERSION", 2),
        (r25, "VERSION", 2),
        (r32, "VERSION", 2),
        (r50, "VERSION", 2),
        (r55, "VERSION", 2),
        (r29, "VERSION", 2),
        (mr, "VERSION", 2),
        (mf, "VERSION", 2),
        (r26, "FOREIGN_TABLE", "foreign"),
        (mf, "SHARES_TABLE", "shares"),
        # the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2015, 8, 14)),
        (tool, "VALIDATION_FIRST_EVENT", date(2020, 5, 15)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2016, 3, 31)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by the signal day"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 16 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "invested": "another"}),
        (tool, "TOP_INDUSTRIES", 5),
        (tool, "RANK_RULE", "the largest first"),
        (tool, "CONCENTRATION", tool.CONCENTRATION[:-1]),
        (tool, "CONCENTRATION_RULE", "the total assets alone"),
        (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
        (tool, "OVERLAP_TOOLS", {**tool.OVERLAP_TOOLS, "X7": ("explore_research", 1)}),
        (tool, "OVERLAP_RULE", "the same day for X7"),
        (tool, "SPEARMAN_RULE", "Pearson"),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
        (tool, "REGISTERED_EVENTS", {**tool.REGISTERED_EVENTS,
                                     "validation": (18, date(2020, 3, 31), date(2024, 8, 14))}),
        (tool, "REGISTERED_COUNTS", {**tool.REGISTERED_COUNTS,
                                     date(2015, 5, 15): (1595,) * 13}),
        (tool, "REGISTERED_RANGES", {**tool.REGISTERED_RANGES,
                                     "valued_population": (392, 779)}),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "Q2_MONTH", 3),
        (tool, "DAYS_RULE", "the panel's sessions"),
        (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (tool, "REASON_NAMES", {**tool.REASON_NAMES, "stale": "舊"}),
        (tool, "FIELD_NAMES", {**tool.FIELD_NAMES, "latest": "最新"}),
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
        (tool, "CUMULATIVE", 100),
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
    for module, key in ((r23, "AF2"), (r15, "P2"), (r20, "AB1"), (r24, "AG2"),
                        (r25, "AH1"), (r50, "BM1"), (ex, "X7"), (r17, "A2"),
                        (mr, "AV1")):  # fmt: skip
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


# AC-1: the values on master d3bcc94c (#1588's start): test_round55_research's
# FROZEN with round55_research 第 1 版's own.  BV1 reads explore_research,
# round14 (quarter_events), round42 (reduction_adjusted), round23 (the
# quarter reading, AF2), round15 and round16 (P2), round20, round24, round25
# and round32 (AB1, AG2, AH1), round50 (BM1, the industries), round17 (X7,
# A2), model_research and model_features (AV1), round26, round29 (the rank
# share), round55 (the Spearman), round10, round37, round5 and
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
    "round55_research": (1, "6ef336b9460037a72a285301d88d9db2bbc60d52cb799c65fd7f8f681b0cde0b"),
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
    assert unfrozen(folder, FROZEN, "round56_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "model_research", "round10_research", "round14_research",
     "round15_research", "round16_research", "round17_research", "round20_research",
     "round23_research", "round24_research", "round25_research", "round26_research",
     "round29_research", "round32_research", "round37_research", "round42_research",
     "round50_research", "round55_research"],
)  # fmt: skip
def test_the_tools_bv1_reads_are_the_ledgers(name):
    """AC-1: the hashes BV1 reads are the ones in the public ledger."""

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
    section = doc.split("**第五十六輪 BV1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[11:]):
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.478 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round56_research.py" in section
    assert "本輪 1 個、累計 99 個" in section


# --- hand-made rows ---------------------------------------------------------------


def weekdays(first: date, count: int, skip=(), extra=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if (day.weekday() < 5 and day not in skip) or day in extra:
            out.append(day)
        day += timedelta(days=1)
    return out


def series(iid, closes, sessions, suspended=(), volume=2_000_000.0, revenues=()):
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
    item.revenues.extend(sorted(revenues))
    return item


# 2017-03-01 is a Wednesday: 2017-03-31 (a Friday) is the 23rd session
SESSIONS = weekdays(date(2017, 3, 1), 60)
T_DAY = date(2017, 3, 31)
T = SESSIONS.index(T_DAY)
QUARTER = date(2016, 12, 31)  # T's quarter q; q−4 2015-12-31, q−8 2014-12-31
BACK1, BACK2 = date(2015, 12, 31), date(2014, 12, 31)
NEXT_DAY = date(2017, 5, 15)  # the next event day (2017Q1, no rows here: stale)


def months_of(end: date, n: int = 24) -> list[date]:
    first = date(end.year, end.month, 1)
    return [tool._month_back(first, k) for k in range(n)]


def revenue_rows(by_month: dict[date, float | None], announced=None) -> list:
    """(announced, month, revenue, prior): announced the 10th of the next month."""

    out = []
    for month, revenue in by_month.items():
        day = announced or (tool._month_back(month, -1) + timedelta(days=9))
        out.append((day, month, revenue, None))
    return out


def flat_revenues(per_month=100.0, back=90.0) -> dict[date, float]:
    """2016's months at ``per_month``, 2015's at ``back``."""

    return {m: (per_month if m.year == 2016 else back) for m in months_of(QUARTER)}


def row(end, assets=1000.0, liabilities=600.0, cash=100.0, investments=(None,) * 7,
        other=None, debts=(None,) * 5, industry="ci", announced=None, foreign=False):  # fmt: skip
    if announced is None:
        announced = (date(end.year + 1, 3, 31) if end.month == 12 else
                     {3: date(end.year, 5, 15), 6: date(end.year, 8, 14),
                      9: date(end.year, 11, 14)}[end.month])  # fmt: skip
    return tool.Statement(announced, end, industry, assets, liabilities, cash,
                          tuple(investments), other, tuple(debts), foreign)  # fmt: skip


def three(now=None, back=None, back2=None) -> list:
    """q, q−4, q−8 (NOA 420, 400, 500 by default, worked out below)."""

    return [
        row(BACK2, assets=800.0, liabilities=400.0, cash=50.0,
            debts=(150.0, None, None, None, None)),
        row(BACK1, assets=900.0, liabilities=500.0, cash=100.0,
            debts=(100.0, None, None, None, None)),
        row(QUARTER, assets=1000.0, liabilities=600.0, cash=100.0,
            investments=(10.0, None, 0.0, None, None, None, None), other=20.0,
            debts=(100.0, None, 50.0, 0.0, None)),
    ] if now is None else [r for r in (back2, back, now) if r is not None]  # fmt: skip


def hand_ctx(items, statements, sessions=SESSIONS, statuses=None, quote=None,
             snapshots=None, af2=None):  # fmt: skip
    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    symbols = {i: ("TWSE", f"S{i}", "") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    groups = ms.build_context(SimpleNamespace(panel=panel), snapshots or {})
    return SimpleNamespace(
        panel=panel, statements=statements, groups=groups, statuses=statuses or {},
        seconds=Counter(), base=SimpleNamespace(turnover={}),
        af2=SimpleNamespace(statements=af2 or {}),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def item_of(iid, revenues=None, sessions=SESSIONS):
    by_month = flat_revenues() if revenues is None else revenues
    return series(
        iid, [10.0] * len(sessions), sessions, revenues=revenue_rows(by_month)
    )


def value_of(rows=None, revenues=None, iid=1, day=T_DAY):
    """``d_ato`` of ``iid`` on ``day`` with its rows."""

    ctx = hand_ctx([item_of(iid, revenues)], {iid: three() if rows is None else rows})
    return tool.d_ato(ctx, iid, day, QUARTER)


def plan(ctx, first=T + 1, last=59, lists=None, **kw):
    """``plan_bv1`` with the overlap's lists given (none by default)."""

    lists = lists or {}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            tool,
            "other_lists",
            lambda c, at, members, q: {n: set(lists.get(n, ())) for n in tool.OVERLAPS},
        )
        return tool.plan_bv1(ctx, first, last, **kw)


# --- 第 1 點: the event days ------------------------------------------------------


def test_the_four_deadlines_and_the_first_event_days():
    """第 1 點: K2's four deadlines (the next session when one is not a
    session, a Saturday make-up session skipped); the exploration's first T
    is 2015-05-15, the validation's 2020-03-31."""

    days = weekdays(date(2017, 3, 1), 300, skip={date(2017, 3, 31)},
                    extra={date(2018, 3, 31)})  # fmt: skip
    found = [(days[at], q) for at, q in tool.quarter_events(days)]
    assert found[:4] == [
        (date(2017, 4, 3), date(2016, 12, 31)),
        (date(2017, 5, 15), date(2017, 3, 31)),
        (date(2017, 8, 14), date(2017, 6, 30)),
        (date(2017, 11, 14), date(2017, 9, 30)),
    ]
    # 2018-03-31 a Saturday make-up session: skipped, the next Monday
    assert (date(2018, 4, 2), date(2017, 12, 31)) in found
    spec = tool.HYPOTHESES["BV1"]
    early = weekdays(date(2015, 1, 5), 300)
    first, _last = tool.segment_window(early, "exploration", spec)
    assert (early[first - 1], early[first]) == (date(2015, 5, 15), date(2015, 5, 18))
    later = weekdays(date(2019, 10, 1), 200, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(later, "validation", spec)
    assert later[first - 1] == date(2020, 3, 31) == tool.VALIDATION_FIRST_EVENT


# --- 第 3～6 點: NOA, REV12, d_ato -------------------------------------------------


def test_noa_by_hand():
    """NOA(q) = (1000 − 100 − 10 − 0 − 20) − (600 − 100 − 50 − 0) = 870 − 450
    = 420; the NULL investments, other and debts are 0; NOA(q−4) = 800 −
    400 = 400; NOA(q−8) = 750 − 250 = 500."""

    rows = three()
    assert [tool.noa(r) for r in rows] == [500.0, 400.0, 420.0]
    for name in ("assets", "liabilities", "cash"):
        broken = row(QUARTER, **{name: None})
        assert tool.noa(broken) is None, name
    # the leases are not read: the Statement has no field for them
    assert "lease" not in " ".join(tool.Statement.__dataclass_fields__)


def test_rev12_by_hand():
    """實作釋義「月營收的月份對法」: the 12 months to the quarter-end month."""

    assert tool.revenue_months(QUARTER) == [date(2016, m, 1) for m in range(12, 0, -1)]
    assert tool.revenue_months(date(2017, 3, 31))[-1] == date(2016, 4, 1)
    months = {m: float(m.month) for m in months_of(QUARTER)}
    assert tool.rev12(months, QUARTER) == 78.0
    del months[date(2015, 2, 1)]
    assert tool.rev12(months, QUARTER) == 78.0
    assert tool.rev12(months, BACK1) is None


def test_d_ato_by_hand():
    """d_ato = 1200 ÷ ((420 + 400) ÷ 2) − 1080 ÷ ((400 + 500) ÷ 2) =
    1200/410 − 1080/450 = 120/41 − 12/5 = 108/205."""

    got = value_of()
    assert got.reason is None
    assert got.value == pytest.approx(float(Fraction(108, 205)), abs=1e-12)
    assert got.noas == (420.0, 400.0, 500.0) and got.revenues == (1200.0, 1080.0)
    parts = got.concentration()
    assert parts["noa_assets"] == pytest.approx(410 / 950)
    assert parts["ato_back"] == pytest.approx(1080 / 450)
    assert parts["revenue_growth"] == pytest.approx(1200 / 1080 - 1)
    assert parts["noa_growth"] == pytest.approx(820 / 900 - 1)
    # 0 and negative by value: 2015's revenue higher
    lower = value_of(revenues=flat_revenues(per_month=100.0, back=150.0))
    assert lower.reason is None and lower.value < 0


def test_only_rows_announced_by_t_and_months_announced_by_t():
    late = three()
    late[2] = row(QUARTER, announced=date(2017, 4, 1))  # after T: q not known
    assert value_of(rows=late).reason == "stale"
    revenues = revenue_rows(flat_revenues())
    revenues = [(date(2017, 4, 1) if m == date(2016, 12, 1) else a, m, r, p)
                for a, m, r, p in revenues]  # fmt: skip
    item = series(1, [10.0] * 60, SESSIONS, revenues=revenues)
    ctx = hand_ctx([item], {1: three()})
    assert tool.d_ato(ctx, 1, T_DAY, QUARTER).reason == "months"
    assert tool.d_ato(ctx, 1, date(2017, 4, 3), QUARTER).reason is None


def test_a_foreign_issuers_q2_is_no_signal_on_8_14():
    """限制 ⑨: the Q2 row of a foreign issuer comes after 8/14 (its own
    deadline): stale on the 8/14 event day, counted apart."""

    q2 = date(2017, 6, 30)
    rows = [row(date(2016, 6, 30)), row(date(2015, 6, 30)),
            row(q2, announced=date(2017, 8, 31), foreign=True)]  # fmt: skip
    ctx = hand_ctx([item_of(1)], {1: rows})
    got = tool.d_ato(ctx, 1, date(2017, 8, 14), q2)
    assert (got.value, got.reason) == (None, "stale")
    assert tool.foreign_late(ctx, ctx.panel.series[1], date(2017, 8, 14), q2) is True
    assert tool.foreign_late(ctx, ctx.panel.series[1], date(2017, 9, 1), q2) is False


@pytest.mark.parametrize("back", [BACK1, BACK2])
def test_a_q4_or_q8_row_announced_after_t_is_not_used(back):
    """PR #1591 review: q−4's or q−8's row announced after T is no row; an
    earlier row of the same period_end (announced by T) is the one used."""

    rows = [r for r in three() if r.period_end != back]
    rows.append(row(back, announced=date(2017, 4, 1)))
    got = value_of(rows=rows)
    assert (got.reason, got.detail) == ("rows", "q4" if back == BACK1 else "q8")
    rows = three()
    rows.append(
        row(back, assets=99_999.0, announced=date(2017, 4, 1))
    )  # a revision after T
    assert value_of(rows=rows).value == value_of().value


def test_q4_and_q8_by_period_end_not_by_fiscal_period():
    """實作釋義「q−4、q−8 以 period_end 對季」: a later row of the same
    period_end (announced by T) replaces it (round23_research._known)."""

    rows = three()
    rows.append(row(BACK1, assets=1000.0, liabilities=500.0, cash=100.0,
                    debts=(100.0, None, None, None, None),
                    announced=date(2017, 3, 1)))  # fmt: skip
    got = value_of(rows=rows)
    assert got.noas == (420.0, 500.0, 500.0)
    assert got.value == pytest.approx(1200 / 460 - 1080 / 500)


@pytest.mark.parametrize(
    "case, reason, detail",
    [
        ("stale", "stale", None),
        ("financial", "financial", None),
        ("no_q4", "rows", "q4"),
        ("no_q8", "rows", "q8"),
        ("cash_null", "fields", None),
        ("noa_q", "noa", "recent"),
        ("noa_q8", "noa", "q8"),
        ("month", "months", None),
        ("revenue", "revenue", None),
    ],
)
def test_each_missing_reason(case, reason, detail):
    rows, revenues = three(), flat_revenues()
    if case == "stale":
        rows = rows[:2]  # the latest is q−4
    elif case == "financial":
        rows[2] = row(QUARTER, industry="fh")
    elif case == "no_q4":
        rows = [rows[0], rows[2]]
    elif case == "no_q8":
        rows = rows[1:]
    elif case == "cash_null":
        rows[0] = row(BACK2, cash=None)
    elif case == "noa_q":
        rows[2] = row(QUARTER, liabilities=5000.0)
    elif case == "noa_q8":
        rows[0] = row(
            BACK2, assets=100.0, liabilities=100.0
        )  # (100 − 100) − 100 = 0 ≤ 0
    elif case == "month":
        revenues[date(2015, 1, 1)] = None  # a NULL revenue is no row
    elif case == "revenue":
        revenues = {m: (0.0 if m.year == 2016 else 90.0) for m in revenues}
    got = value_of(rows=rows, revenues=revenues)
    assert (got.value, got.reason, got.detail) == (None, reason, detail)


def test_the_first_reason_only():
    rows = [
        row(BACK1, cash=None),
        row(QUARTER, industry="ins"),
    ]  # financial, rows, fields
    assert value_of(rows=rows, revenues={}).reason == "financial"
    rows = [row(BACK2), row(BACK1, cash=None), row(QUARTER, liabilities=5000.0)]
    assert value_of(rows=rows, revenues={}).reason == "fields"  # not noa, not months


def test_the_financial_code_is_read_on_qs_row_only():
    rows = three()
    rows[0] = row(BACK2, assets=800.0, liabilities=400.0, cash=50.0,
                  debts=(150.0, None, None, None, None), industry="basi")  # fmt: skip
    assert value_of(rows=rows).reason is None


# --- 第 7、8 點: the list and the account --------------------------------------------


def revenues_for(i: int) -> dict[date, float]:
    """d_ato rising with i: 2016's revenue 100 + i a month."""

    return flat_revenues(per_month=100.0 + i, back=90.0)


def ctx_of(n, extra=(), statements=None, **kw):
    ids = [*range(1, n + 1), *extra]
    items = [item_of(i, revenues_for(i)) for i in ids]
    rows = (
        statements if statements is not None else {i: three() for i in range(1, n + 1)}
    )
    return hand_ctx(items, rows, **kw)


def test_the_list_large_first_both_markets_and_ties_by_the_hash():
    """第 7 點: 25 valued take the first 20 large first; two of the same value
    by sha256(<T>:<instrument_id>); the missing ones are not in the
    sub-population (no fill), they stay in the population."""

    ctx = ctx_of(25, extra=(26,))
    ctx.panel.series[24].revenues[:] = sorted(revenue_rows(revenues_for(25)))
    ctx.panel.symbols.update({i: ("TPEx", f"S{i}", "") for i in range(1, 26, 2)})
    on = plan(ctx)
    tie = sorted((24, 25), key=lambda i: pr.tie_break(T_DAY, i))
    assert on.picks[T + 1] == [*tie, *range(23, 5, -1)]
    assert on.subset[T + 1] == list(range(1, 26))
    assert on.population[T + 1] == list(range(1, 27))
    first = on.events[0]
    assert (first["valued"], first["names"], first["stale"]) == (25, 20, 1)
    assert on.dues[T + 1] == SESSIONS.index(NEXT_DAY)
    assert on.events[1]["valued"] == 0 and on.picks[SESSIONS.index(NEXT_DAY) + 1] == []
    assert on.signal_days == 1 and on.event_days == 2


def test_the_missing_reasons_are_counted_apart():
    rows = {i: three() for i in range(1, 10)}
    rows[2][2] = row(QUARTER, industry="basi")
    rows[3] = rows[3][1:]
    rows[4] = [rows[4][0], rows[4][2]]
    rows[5][0] = row(BACK2, cash=None)
    rows[6][2] = row(QUARTER, liabilities=5000.0)
    rows[7][0] = row(BACK2, liabilities=5000.0)
    del rows[1]  # stale
    items = [item_of(i, revenues_for(i)) for i in range(1, 10)]
    items[7] = item_of(8, {})  # months
    items[8] = item_of(9, flat_revenues(per_month=-1.0))  # revenue
    on = plan(hand_ctx(items, rows))
    e = on.events[0]
    assert {k: e[k] for k in tool.MISSING_ORDER} == {
        "stale": 1, "financial": 1, "rows": 2, "fields": 1, "noa": 2, "months": 1,
        "revenue": 1,
    }  # fmt: skip
    assert (e["rows_q4"], e["rows_q8"], e["noa_recent"], e["noa_q8"]) == (1, 1, 1, 1)
    assert (e["members"], e["valued"], e["names"]) == (9, 0, 0)
    assert on.picks[T + 1] == [] and on.signal_days == 0


def test_the_unrestricted_counts_are_not_limited_to_the_population():
    """登記段「依事件日的檔數」: every instrument of the panel."""

    items = [item_of(i, revenues_for(i)) for i in (1, 2)]
    # 50, 51: in the panel, no bar on T (not in the population)
    items += [series(i, [10.0] * 5 + [None] * 55, SESSIONS,
                     revenues=revenue_rows(revenues_for(i))) for i in (50, 51)]  # fmt: skip
    rows = {1: three(), 50: three(), 51: [row(QUARTER, industry="bd")]}
    on = plan(hand_ctx(items, rows))
    u = on.events[0]["unrestricted"]
    assert (u["instruments"], u["latest"], u["stale"], u["financial"], u["valued"]) == (
        4, 3, 1, 1, 2,
    )  # fmt: skip
    assert on.events[0]["valued"] == 1 and on.events[0]["members"] == 2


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
    """第 8 點: each name 1/20 of T+1's cash; 15 names leave 5/20 in cash, not
    filled; a name without a bar, suspended or locked up leaves its share in
    cash; held to the next event day's close (the last one past the end:
    unsold); the population, the sub-population and the reference 1/n each."""

    names = list(range(1, 16))
    prices = {(i, s): (10.0, 10.0) for i in range(1, 18) for s in range(0, 30)}
    del prices[(3, 1)]  # no bar at T+1
    planned = tool.Plan(picks={1: names, 11: [16]}, population={1: [*names, 16, 17], 11: [17]},
                        subset={1: names, 11: [16]}, reference={1: [*names, 16], 11: [17]},
                        dues={1: 10, 11: 21})  # fmt: skip
    ctx = SimpleNamespace(quote=quote_of(prices, locked={(2, 1)}, suspended={(4, 1)}))
    mine, population, subset, reference = tool.engines(ctx, "BV1", planned, 1, 20)
    first = [p for p in mine.positions if p.bought == 1]
    assert {p.instrument_id for p in first} == set(names) - {2, 3, 4}
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert all((p.due, p.sold, p.how) == (10, 10, "close") for p in first)
    assert mine.counts["limit_up"] == 1
    assert mine.counts["not_tradable"] == 2  # 3 without a bar, 4 suspended
    assert mine.invested[0] == pytest.approx(12 / 20, abs=0.01)
    second = [p for p in mine.positions if p.bought == 11]
    assert second[0].cost == pytest.approx(mine.equity[10 - 1] / 20)
    assert mine.counts["unsold"] == 1 and second[0].sold is None
    pop = [p for p in population.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 17) for p in pop) and len(pop) == 14
    sub = [p for p in subset.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 15) for p in sub)
    ref = [p for p in reference.positions if p.bought == 1]
    assert all(p.cost == pytest.approx(1 / 16) for p in ref)


def test_25_valued_buy_20_and_15_leave_5_20_in_cash():
    for n, bought in ((25, 20), (15, 15)):
        on = plan(ctx_of(n))
        prices = {(i, s): (10.0, 10.0) for i in range(1, n + 1) for s in range(60)}
        mine, *_rest = tool.engines(SimpleNamespace(quote=quote_of(prices)), "BV1", on,
                                    T + 1, 59)  # fmt: skip
        assert len([p for p in mine.positions if p.bought == T + 1]) == bought
        assert all(p.cost == pytest.approx(1 / 20) for p in mine.positions
                   if p.bought == T + 1)  # fmt: skip
        assert mine.invested[0] == pytest.approx(bought / 20, abs=0.01)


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
    """PR #1591 review: 107 over 100 is locked up at ±7 % on 2015-05-29 (not
    bought through simulate_events, not filled) and not at ±10 % on
    2015-06-01."""

    market, at = limit_market(day)
    assert market.quote(1, at).locked_up is locked
    planned = tool.Plan(picks={at: [1, 2]}, population={at: [1, 2]},
                        subset={at: [1, 2]}, reference={at: [1, 2]},
                        dues={at: at})  # fmt: skip
    mine, *_rest = tool.engines(market, "BV1", planned, at, at)
    assert len(mine.positions) == (0 if locked else 2)
    assert mine.counts.get("limit_up", 0) == (2 if locked else 0)


def test_the_limits_by_date():
    """實作釋義「漲跌幅依日期」: ±7 % before 2015-06-01, ±10 % from it."""

    assert er.daily_limit(date(2016, 4, 1)) == Fraction(1, 10)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)


# --- 第 16 點: the listed parts -----------------------------------------------------


def test_the_reference_takes_off_the_delisted_with_months_missing():
    """第 16 點 對照基準: a delisted or transferred member missing for the
    months is off; one missing for another reason or an active one stays."""

    ids = range(1, 7)
    items = [item_of(i, revenues_for(i)) for i in ids]
    items[0] = item_of(1, {})  # delisted, months: off
    items[1] = item_of(2, {})  # transferred, months: off
    items[2] = item_of(3, {})  # active, months: stays
    rows = {i: three() for i in ids}
    rows[4] = rows[4][1:]  # 4 delisted, rows: stays
    statuses = {1: "delisted", 2: "transferred", 4: "delisted", 5: "delisted"}
    on = plan(hand_ctx(items, rows, statuses=statuses))
    assert on.reference[T + 1] == [3, 4, 5, 6]
    e = on.events[0]
    assert e["reference_excluded"] == 2
    assert (e["delisted"], e["delisted_missing"]) == (4, 3)
    assert e["delisted_reasons"]["months"] == 2 and e["delisted_reasons"]["rows"] == 1
    assert on.delisted_reasons["2017"]["months"] == 2


def test_the_concentration_and_turnover_rank_medians_by_hand(monkeypatch):
    """RANK_RULE: (below + 1) ÷ n among the sub-population; 21 valued with
    total assets rising, the list the 20 of the largest d_ato."""

    rows = {}
    for i in range(1, 22):
        rows[i] = three()
        rows[i][2] = row(QUARTER, assets=1000.0 + i, liabilities=600.0 + i, cash=100.0,
                         investments=(10.0, None, 0.0, None, None, None, None), other=20.0,
                         debts=(100.0, None, 50.0, 0.0, None))  # fmt: skip
    ctx = ctx_of(21, statements=rows)
    monkeypatch.setattr(ex, "TURNOVER_WINDOW", 5)
    ctx.base.turnover = {i: [float(i)] * 60 for i in range(1, 22)}
    on = plan(ctx)
    e = on.events[0]
    assert on.picks[T + 1] == list(range(21, 1, -1))
    # NOA(q) is 420 for all: noa_assets falls with i, its shares (22 − i) ÷ 21
    expected = statistics_median([(22 - i) / 21 for i in range(2, 22)])
    assert e["concentration"]["noa_assets"] == pytest.approx(expected)
    # revenue growth rises with i: i ÷ 21
    assert e["concentration"]["revenue_growth"] == pytest.approx(
        statistics_median([i / 21 for i in range(2, 22)])
    )
    assert e["turnover_median"] == pytest.approx(
        statistics_median([i / 21 for i in range(2, 22)])
    )


def statistics_median(values):
    import statistics

    return statistics.median(values)


def test_the_industries_by_hand():
    """實作釋義「產業分布的取法」: a name with two codes counted in each; one
    not in the member table is unknown (round50_research.industries_of)."""

    d0 = SESSIONS[0]

    def member(i, code):
        label = im.GROUP_LABELS["TWSE"][code]
        return ms.Member("TWSE", code, label, im.group_id(label), f"S{i}",
                         im.retroactive("TWSE", code, d0.isoformat()))  # fmt: skip

    members = [member(1, "24"), member(2, "24"), member(2, "25"), member(3, "25")]
    on = plan(ctx_of(4, snapshots={d0: members}))
    part = on.events[0]["industries"]
    g = {code: im.group_id(im.GROUP_LABELS["TWSE"][code]) for code in ("24", "25")}
    assert sorted(part["top"]) == sorted([[g["24"], 2], [g["25"], 2]])
    assert part["unknown"] == 1


def test_the_overlaps_and_the_days_not_counted():
    """實作釋義「重疊比例只列出」: |BV1 ∩ other| ÷ BV1's names; a day without
    either list is not averaged, counted apart."""

    lists = {"AF2": {1, 2, 5}, "P2": {1}, "AB1": set(), "AG2": {1, 2, 3, 4},
             "AH1": {9}, "BM1": {4}, "X7": {3, 4}, "A2": set(), "AV1": {2}}  # fmt: skip
    on = plan(ctx_of(4, extra=(5,)), lists=lists)
    assert on.events[0]["overlap"] == {
        "AF2": 0.5, "P2": 0.25, "AB1": None, "AG2": 1.0, "AH1": 0.0, "BM1": 0.25,
        "X7": 0.5, "A2": None, "AV1": 0.25,
    }  # fmt: skip
    assert on.apart == Counter({"AB1": 2, "A2": 2, **{n: 1 for n in tool.OVERLAPS
                                                      if n not in ("AB1", "A2")}})  # fmt: skip
    assert on.overlap["AF2"] == {"2017": [0.5]}


def test_the_lists_before_their_start_are_none(monkeypatch):
    """X7 and A2 the latest of their event days on or before T; A2 none
    before 2017-01-10, AV1 none before 2017."""

    days = weekdays(date(2016, 11, 1), 120)
    items = [series(i, [10.0] * 120, days) for i in range(1, 4)]
    ctx = hand_ctx(items, {}, sessions=days)
    ctx.features = None
    at = days.index(date(2016, 12, 30))
    assert tool.a2_names(ctx, at) == set() and tool.av1_names(ctx, at) == set()
    seen = []
    monkeypatch.setattr(
        r17, "x7_names", lambda c, day, members: seen.append(day) or {1}
    )
    later = days.index(date(2017, 3, 31))
    assert tool.x7_names(ctx, later) == {1}
    events = [days[e] for e in ex.event_days(days) if e <= later]
    assert seen == [events[-1]]


@pytest.mark.parametrize(
    "xs, ys, rho",
    [
        ([1, 2, 3, 4], [10, 20, 30, 40], 1.0),
        ([1, 2, 3, 4], [40, 30, 20, 10], -1.0),
        ([1, 2, 2, 3], [1, 2, 3, 4], 4.5 / (4.5 * 5) ** 0.5),
        ([1], [1], None),
        ([2, 2, 2], [1, 2, 3], None),
    ],
)
def test_spearman_with_ties_takes_their_mean_rank(xs, ys, rho):
    got = tool.spearman([float(x) for x in xs], [float(y) for y in ys])
    assert got == (None if rho is None else pytest.approx(rho))


def test_the_delisted_by_year_and_the_invested_estimate():
    ctx = ctx_of(3, statuses={1: "delisted", 2: "transferred"},
                 quote=lambda i, s: None if i == 2 else pr.Quote(10.0, 10.0, True))  # fmt: skip
    ctx.statements[1] = ctx.statements[1][1:]  # missing
    on = plan(ctx)
    by_year = tool.delisted_by_year(on.coverage)["2017"]
    assert (by_year["members"], by_year["missing"], by_year["delisted"],
            by_year["delisted_missing"]) == (6, 4, 4, 3)  # fmt: skip
    # two event days: 2017-05-15's quarter has no rows (all stale)
    assert on.events[0]["fillable"] == 1
    assert tool.invested_estimate(on.events) == pytest.approx(1 / 20)


def test_the_questions_by_hand():
    """範圍第 5 項: the counts against the registration's."""

    sessions = weekdays(date(2015, 1, 5), 1300)
    day = date(2015, 5, 15)
    registered = dict(zip(tool.REGISTERED_FIELDS, tool.REGISTERED_COUNTS[day]))
    u = {"latest": 1595, "financial": 30, "rows_q4": 70, "rows_q8": 30,
         "noa_recent": 21, "noa_q8": 3, "months": 131, "valued": 1309}  # fmt: skip
    events = [
        {"signal_date": "2015-05-15", "quarter": "2015-03-31", "members": 466,
         "valued": 379 + 37, "financial": 0, "delisted": 47, "reference_excluded": 34,
         "unrestricted": u},  # 37 ≤ 37.9
        {"signal_date": "2015-08-14", "quarter": "2015-06-30", "members": 372,
         "valued": 300 - 31, "financial": 1, "delisted": 45, "reference_excluded": 31,
         "unrestricted": {**u, "financial": 1}},  # 31 > 30.0; a financial on 8/14
        {"signal_date": "2015-11-16", "quarter": "2015-09-30", "members": 450,
         "valued": 19, "financial": 0, "delisted": 49, "reference_excluded": 35,
         "unrestricted": u},
    ]  # fmt: skip
    q = tool.questions({"events": events}, "exploration", sessions)
    assert q["events"][2] is True  # 3 event days, not 19
    assert len(q["unmatched"]) == 16 and q["unmatched"][0] == "2016-03-31"
    assert q["ranges"] == [["2015-08-14", 269, 300], ["2015-11-16", 19, 364]]
    assert q["few"] == [["2015-11-16", 19]]
    assert q["financial"] == [["2015-08-14", 1]]
    assert q["rows"][0]["registered"] == registered
    assert q["rows"][0]["mine"]["subset"] == 416
    assert q["ask"] is True
    assert q["days"][0] == sum(date(2015, 5, 15) <= d <= date(2019, 12, 31)
                               for d in sessions)  # fmt: skip
    # the validation: the range 392～778 ± 10 %
    v = [{**events[0], "signal_date": "2020-03-31", "quarter": "2019-12-31",
          "valued": 353},
         {**events[0], "signal_date": "2020-05-15", "quarter": "2020-03-31",
          "valued": 352}]  # fmt: skip
    q = tool.questions({"events": v}, "validation", sessions)
    assert q["ranges"] == [["2020-05-15", 352, [392, 778]]]


def test_every_registered_date_must_be_an_event_day():
    """PR #1591 review: a registered date not among the tool's event days
    asks; the tool's event days not in the table do not (it is a sample)."""

    u = {"latest": 0, "financial": 0, "rows_q4": 0, "rows_q8": 0, "noa_recent": 0,
         "noa_q8": 0, "months": 0, "valued": 0}  # fmt: skip

    def event(day, valued):
        return {"signal_date": day.isoformat(), "quarter": "2015-03-31", "members": 500,
                "valued": valued, "financial": 0, "delisted": 0, "reference_excluded": 0,
                "unrestricted": u}  # fmt: skip

    def registered(day):
        return dict(zip(tool.REGISTERED_FIELDS, tool.REGISTERED_COUNTS[day]))["subset"]

    days = sorted(tool.REGISTERED_COUNTS)
    exact = [event(d, registered(d)) for d in days]
    q = tool.questions({"events": exact}, "exploration", [])
    assert q["unmatched"] == [] and not q["ranges"] and not q["few"]
    shifted = [*exact[:3], event(days[3] + timedelta(days=1), registered(days[3])),
               *exact[4:], event(date(2019, 12, 2), 400)]  # fmt: skip
    q = tool.questions({"events": shifted}, "exploration", [])
    assert q["unmatched"] == [days[3].isoformat()] and q["ask"] is True
    assert tool.questions({"events": []}, "validation", [])["unmatched"] == []


def test_the_tool_versions_ask_when_they_differ(monkeypatch):
    monkeypatch.setattr(r50, "VERSION", 2)
    found = tool.tool_versions()
    assert found["BM1"] == ["round50_research", 1, 2, True]
    q = tool.questions({"events": []}, "exploration", [])
    assert q["ask"] is True


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.475, "前瞻觀察"), (3.477, "前瞻觀察"),
     (3.478, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_478(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 1000
STOCKS = range(1, 31)
DELISTED = {
    29: 300,
    30: 640,
}  # the last bar: 2016-02 (exploration), 2017-06 (validation)
INDEX_ID = 90
MONTHS_NULL = 21  # 2014-06's revenue NULL
ROWS_LATE = 23  # statements from 2014 only
NOA_NEGATIVE = 24
FINANCIAL = 25
CASH_NULL = 26  # 2013Q3's cash NULL
NO_REVENUE = 27
NO_ROWS = 28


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


def quarters() -> list[date]:
    return [date(y, m, d) for y in range(2012, 2019)
            for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))]  # fmt: skip


def deadline(end: date) -> date:
    if end.month == 12:
        return date(end.year + 1, 3, 31)
    return {3: date(end.year, 5, 15), 6: date(end.year, 8, 14),
            9: date(end.year, 11, 14)}[end.month]  # fmt: skip


def announced_of(i: int, end: date) -> date:
    """The financial industries' Q2 deadline is 8/31: not known on 8/14."""

    if i == FINANCIAL and end.month == 6:
        return date(end.year, 8, 31)
    return deadline(end)


def statement_rows() -> list[dict]:
    rows = []
    for i in STOCKS:
        if i == NO_ROWS:
            continue
        for k, end in enumerate(quarters()):
            if i == ROWS_LATE and end.year < 2014:
                continue
            assets = 40_000.0 + 900 * i + 250 * ((i * 7 + k * 3) % 13) + 120 * k
            rows.append(
                {"instrument_id": i, "period_end": end.isoformat(),
                 "fiscal_period": f"Q{end.month // 3}",
                 "announcement_date": announced_of(i, end).isoformat(),
                 "total_assets": assets,
                 "cash": None if i == CASH_NULL and end == date(2013, 9, 30)
                 else 5000.0 + 70 * i,
                 "st_inv_fvtpl": 300.0 + 10 * (k % 5),
                 "other_current_financial_assets": 200.0,
                 "total_liabilities": 90_000.0 if i == NOA_NEGATIVE else 12_000.0 + 300 * i,
                 "short_term_borrowings": 4000.0 + 50 * ((i + k) % 7),
                 "long_term_borrowings": 3000.0,
                 "lease_liabilities_current": 999_999.0,
                 "operating_income_ytd": 1000.0 + 50 * i * (end.month // 3),
                 "cfo_ytd": 900.0 + 40 * i * (end.month // 3) + 30 * (k % 5),
                 "source": "mops_tifrs_zip", "raw_payload_id": 1,
                 "data_as_of": announced_of(i, end).isoformat(),
                 "collected_at": "2026-12-14 00:00:00",
                 "data_json": json.dumps({"industry_code": "basi" if i == FINANCIAL
                                          else "ci"})}
            )  # fmt: skip
    return rows


def revenue_db_rows() -> list[dict]:
    rows = []
    for i in STOCKS:
        if i in (NO_REVENUE, 29):
            continue
        for k in range(12 * 8):
            month = date(2011 + k // 12, k % 12 + 1, 1)
            announced = tool._month_back(month, -1) + timedelta(days=9)
            revenue = 1000.0 + 10 * i + 7 * ((i * 3 + k * (1 + i % 4)) % 17)
            if i == MONTHS_NULL and month == date(2014, 6, 1):
                revenue = None
            rows.append(
                {"instrument_id": i, "revenue_month": month.isoformat(),
                 "revenue": revenue, "prior_year_revenue": None,
                 "announcement_date": announced.isoformat(), "source": "mops",
                 "raw_payload_id": 1, "data_json": "{}",
                 "data_as_of": announced.isoformat(),
                 "collected_at": "2026-12-14 00:00:00"}
            )  # fmt: skip
    return rows


STOCK_CODES = {**{i: "24" for i in range(1, 10)}, **{i: "25" for i in range(10, 19)},
               **{i: "01" for i in range(19, 28)}}  # fmt: skip


def member_rows() -> list[list]:
    rows = []
    for day in (DAYS[0], DAYS[400]):
        for i, code in STOCK_CODES.items():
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
        [[row_[k] for k in keys] for row_ in rows],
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
                 "name": f"N{i}", "instrument_type": "stock",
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
    _insert(con, "monthly_revenues", revenue_db_rows())
    con.commit()
    con.close()
    write_members(path_.parent)
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round56") / "stock.db")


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


EXPLORATION_END = date(2016, 12, 30)
VALIDATION_SPAN = (date(2017, 1, 3), date(2017, 12, 29))
EXPLORATION_EVENTS = ["2015-05-15", "2015-08-14", "2015-11-16", "2016-03-31",
                      "2016-05-16", "2016-08-15", "2016-11-14"]  # fmt: skip
VALIDATION_EVENTS = ["2017-03-31", "2017-05-15", "2017-08-14", "2017-11-14"]


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    """The exploration from 2015-05-15 to 2016-12-30 (7 event days), the
    validation 2017-01-03～2017-12-29 (4), the used from 2018-01-02."""

    segments = {
        "exploration": (None, EXPLORATION_END),
        "validation": VALIDATION_SPAN,
        "used": (date(2018, 1, 2), DAYS[-1]),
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BV1") -> int:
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
    data["hypotheses"]["BV1"]["verdict"] = ex.EXPLORATION_PASSED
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
    """No symbol and no name in the public files."""

    text = public_text(folder)
    assert text
    assert not SYMBOL.search(text)
    assert not re.search(r"\bN\d+\b", text)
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
        "round56_research", "1588", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (56, 1, 99)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.478)
    assert report["read_until"] == EXPLORATION_END.isoformat()
    row_ = report["hypotheses"]["BV1"]
    assert row_["engine"] == "events" and row_["subset_excess"]["mean"] is not None
    assert row_["reference_excess"]["mean"] is not None
    assert row_["window"]["first_signal"] == "2015-05-15"
    assert (row_["window"]["event_days"], row_["window"]["signal_days"]) == (7, 7)
    assert 0 < row_["invested"] <= 1 and row_["unsold_share"] is not None
    days = sum(date(2015, 5, 18) <= d <= EXPLORATION_END for d in DAYS)
    assert row_["window"]["days"] == row_["days"] == days
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 99 個" in text_ and "驗證段 t ≥ 3.478" in text_
    for key in ("literature", "BV1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BV1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BV1", "round56_research", 56, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BV1" / file).is_file(), file
    summary = (out / "BV1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["literature"]
    assert lines[3] == tool.OVERLAP_NOTE["BV1_survivor"]
    assert tool.DEGENERATE["BV1"] in summary and tool.LIMITS["BV1"] in summary
    for key in ("events", "reference", "concentration", "turnover", "industries",
                "unrestricted", "overlaps", "spearman", "delisted", "subset", "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    readme = (out / "BV1" / "README.md").read_text(encoding="utf-8")
    assert tool.OVERLAP_NOTE["private"] in readme
    assert_private(out)
    picks = (out / "BV1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BV1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == EXPLORATION_EVENTS
    first = tables["events"][0]
    assert first["quarter"] == "2015-03-31"
    # 21 and 27 months, 29 months (delisted: off the reference), 23 rows (q−8),
    # 24 noa, 25 financial, 28 stale
    assert {k: first[k] for k in tool.MISSING_ORDER} == {
        "stale": 1, "financial": 1, "rows": 1, "fields": 0, "noa": 1, "months": 3,
        "revenue": 0,
    }  # fmt: skip
    assert (first["rows_q4"], first["rows_q8"]) == (0, 1)
    assert first["valued"] == first["members"] - 7 and first["names"] == 20
    assert first["reference_excluded"] == 1
    assert first["unrestricted"]["instruments"] == len(STOCKS)
    third = tables["events"][2]  # 2015Q3: q−8 2013Q3, 26's cash NULL
    assert third["fields"] == 1
    assert tables["events"][5]["months"] == 1  # 2016Q2: only 27 (29 gone)
    assert set(first["overlap"]) == set(tool.OVERLAPS)
    assert first["overlap"]["AF2"] is not None and first["overlap"]["X7"] is not None
    assert (
        first["overlap"]["A2"] is None and first["overlap"]["AV1"] is None
    )  # before 2017
    assert first["spearman_n"] == first["valued"]
    assert first["industries"]["unknown"] >= 1  # 28～30 are not in the members


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BV1 already in" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_478(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BV1", "round56_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.478
    assert validation["read_until"] == VALIDATION_SPAN[1].isoformat()
    tables = read_json(tmp_path / "validation" / "BV1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == VALIDATION_EVENTS
    assert tables["events"][0]["overlap"]["A2"] is not None  # A2 from 2017-01-10
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.478（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BV1"]
    used = read_json(tmp_path / "validation" / "BV1" / "used" / "tables.json")
    assert [e["signal_date"] for e in used["events"]][0] == "2018-04-02"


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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BV1"], Path("m")),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c", Path("m"))):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_panel_is_adjusted_and_the_rows_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True``; the statements and the monthly revenues
    announced to the segment's last day; the member snapshots to the last
    day; the statuses."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    end = date(2016, 8, 20)
    try:
        ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                            end, tmp_path / "raw"))  # fmt: skip
    finally:
        pr.load_market = original
    assert calls == [True]
    assert max(r.announced for rows in ctx.statements.values() for r in rows) == date(
        2016, 8, 14
    )
    assert max(r[0] for item in ctx.panel.series.values() for r in item.revenues) <= end
    assert NO_ROWS not in ctx.statements and ctx.odd_ends == 0
    one = ctx.statements[1][0]
    assert one.investments[0] is not None and one.investments[1:] == (None,) * 6
    assert one.other == 200.0 and one.debts[0] is not None and one.debts[4] == 3000.0
    assert ctx.groups.snapshot_days == [DAYS[0], DAYS[400]]
    assert ctx.statuses[29] == "delisted"
    assert ctx.features is not None and ctx.features.statements
    assert set(ctx.load_seconds) == {"panel", "revenues", "statements",
                                     "overlap_statements", "av1_tables", "members"}  # fmt: skip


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
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    part = body["segments"]["exploration"]
    row_ = part["hypotheses"]["BV1"]
    assert set(row_["seconds"]) >= {"plan", "d_ato", "listed", "af2_order", "p2_order",
                                    "ab1_order", "ag2_order", "ah1_order", "bm1_order",
                                    "a2_order", "av1_order", "industries", "spearman",
                                    "accruals"}  # fmt: skip
    assert set(part["load_seconds_parts"]) == {
        "panel", "revenues", "statements", "overlap_statements", "av1_tables", "members",
    }  # fmt: skip
    assert part["revenues"] > 0 and part["odd_ends"] == 0
    assert 0 < row_["invested"] <= 1
    q = row_["questions"]
    assert q["events"][0] == [7, EXPLORATION_EVENTS[0], EXPLORATION_EVENTS[-1]]
    assert q["ask"] is True  # a small fixture
    assert q["financial"] == []  # 25's Q2 row comes on 8/31: stale on 8/14
    validation = body["segments"]["validation"]["hypotheses"]["BV1"]
    assert validation["questions"]["events"][0][1] == VALIDATION_EVENTS[0]
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BV1" / "tables.json")
    for key in ("coverage", "delisted", "delisted_reasons", "overlap", "spearman",
                "concentration", "turnover"):  # fmt: skip
        assert row_[key] == tables[key], key
    simulated = [
        {k: v for k, v in e.items() if k != "invested"} for e in tables["events"]
    ]
    assert row_["events"] == simulated
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段的對照" in md
    assert tool.DEGENERATE["BV1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BV1"])  # fmt: skip


REFUSALS = {
    "no quarterly_statements": ("drop table quarterly_statements",
                                "has no quarterly_statements table"),
    "no cash": ("alter table quarterly_statements rename column cash to cash_x",
                "the quarterly_statements table has no cash column"),
    "no other_current_financial_assets": (
        "alter table quarterly_statements rename column other_current_financial_assets "
        "to other_x",
        "the quarterly_statements table has no other_current_financial_assets column"),
    "no st_inv_at_cost": (
        "alter table quarterly_statements rename column st_inv_at_cost to at_cost_x",
        "the quarterly_statements table has no st_inv_at_cost column"),
    "no long_term_borrowings": (
        "alter table quarterly_statements rename column long_term_borrowings to ltb_x",
        "the quarterly_statements table has no long_term_borrowings column"),
    "no monthly_revenues": ("drop table monthly_revenues",
                            "has no monthly_revenues table"),
    "no data_json": (
        "alter table quarterly_statements rename column data_json to data_x",
        "the quarterly_statements table has no data_json column"),
    "no revenue_month": (
        "alter table monthly_revenues rename column revenue_month to month_x",
        "the monthly_revenues table has no revenue_month column"),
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


def test_a_changed_definition_refuses_the_validation(
    explored, tmp_path, monkeypatch, capsys
):
    db, out = explored
    report = passed_report(out, tmp_path)
    monkeypatch.setattr(tool, "NOA_MIN", -1.0)
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert refused(capsys)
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
    """AC-2 段落: bars, statements and monthly revenues after the
    exploration's end changed, the exploration's numbers are the same."""

    _db, out = explored
    base = tmp_path / "other"
    base.mkdir()
    other = copy_of(fixture_db, base)
    end = EXPLORATION_END.isoformat()
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5 where trading_date > '{end}'",
        f"update quarterly_statements set total_assets = 1.0 where announcement_date > '{end}'",
        f"update monthly_revenues set revenue = 1.0 where announcement_date > '{end}'",
        "insert into monthly_revenues (instrument_id, revenue_month, revenue, "
        "announcement_date, source, raw_payload_id, data_json, data_as_of, collected_at) "
        "values (27, '2016-06-01', 5.0, '2017-01-05', 'mops', 1, '{}', '2017-01-05', "
        "'2026-12-14 00:00:00')",
    )  # fmt: skip
    with pytest.MonkeyPatch.context() as m:
        compressed(m, base, other)
        assert explore(other, base / "exploration") == 0
    mine, theirs = (
        read_json(folder / "explore.json")["hypotheses"]["BV1"]
        for folder in (out, base / "exploration")
    )
    keys = ("window", "excess", "absolute_mean", "taiex_excess", "subset_excess",
            "reference_excess", "invested", "overlaps", "spearman", "verdict")  # fmt: skip
    for key in keys:
        assert mine[key] == theirs[key], key
    tables = [read_json(folder / "BV1" / "tables.json")["events"]
              for folder in (out, base / "exploration")]  # fmt: skip
    assert tables[0] == tables[1]
    assert (out / "BV1" / "equity.csv").read_bytes() == (
        base / "exploration" / "BV1" / "equity.csv"
    ).read_bytes()
