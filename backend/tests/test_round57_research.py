"""tools/research/round57_research.py: the registered BW1 (#1592).

The registered numbers (the event day, 10 days, 60 months, the formula, N,
the start, the segments, the thresholds) are asserted as written in
docs/spec/evidence.md 第五十七輪：BW1.  to(d), TO(m), ``vt_60``, the missing
reasons, the list, the account and the listed parts are checked on
hand-made months, bars and share rows (made-up values and fictional names,
the expected numbers worked out in the test); the gate ("each once"), the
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
from array import array
from collections import Counter
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    SharesOutstandingDaily,
    ValuationDaily,
    DayTradeDaily,
)
from app.strategies import levels

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1592#issuecomment-1"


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
mf = _tool("model_features")
r5 = _tool("round5_research")
r6 = _tool("round6_research")
r7 = _tool("round7_research")
r8 = _tool("round8_research")
r10 = _tool("round10_research")
r12 = _tool("round12_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r23 = _tool("round23_research")
r24 = _tool("round24_research")
r26 = _tool("round26_research")
r29 = _tool("round29_research")
r30 = _tool("round30_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r50 = _tool("round50_research")
r55 = _tool("round55_research")
tool = _tool("round57_research")
NAMES = ("BW1",)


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
    bw1 = h["BW1"]
    assert bw1["engine"] == "events" and bw1["rule"] == "monthly"
    assert bw1["keys"] == (("vt_60", r5.LOW),)
    assert bw1["top"] == 20 and bw1["hold"] == "next_event"
    assert bw1["start"] == ("date", date(2012, 12, 3))
    assert bw1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        57,
        1,
        100,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.481
    assert round(ex.validation_min_t(100), 3) == 3.481
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "075e1639" and tool.DESIGN == "1592"
    assert tool.DECISION.endswith("issues/1586#issuecomment-7684847504")
    assert tool.FIRST_SIGNAL == date(2012, 12, 3)
    assert tool.VALIDATION_FIRST_EVENT == date(2020, 1, 2)
    assert tool.MIN_LOTS == 1000.0
    assert tool.CAPITAL_REDUCTION is True
    # 第 2 點, 實作釋義「發行股數的取法」
    assert tool.SHARES_TABLE == "shares_outstanding_daily"
    assert tool.SHARES_COLUMNS == ("instrument_id", "trading_date", "shares_issued",
                                   "source")  # fmt: skip
    assert set(tool.SHARES_COLUMNS) <= set(
        SharesOutstandingDaily.__table__.columns.keys()
    )
    assert tool.SHARES_SOURCES == {
        "TWSE": ("twse_mi_qfiis",),
        "TPEx": ("tpex_daily_quotes", "tpex_daily_close_quotes"),
    }
    assert (tool.BARS_TABLE, tool.VOLUME) == ("market_bars", "volume")
    # 第 3～5 點
    assert (tool.MONTHS, tool.MIN_DAYS, tool.RECENT_MONTHS) == (60, 10, 12)
    assert tool.K_MID == 30.5 and tool.SXX == 17995.0
    assert tool.MEAN_MIN == 0.0 and tool.WEEKDAYS == 5
    # 統籌已定: the reasons in their order
    assert tool.MISSING_ORDER == ("no_bars", "short", "nonpositive")
    assert tool.DB_START == {"TWSE": (2004, 2), "TPEx": (2007, 12)}
    assert tool.OVERLAPS == ("Z1", "Y2", "W1", "W2", "J4", "AN1", "X5", "AF1")
    assert tool.OVERLAP_TOOLS == {
        "Z1": ("round8_research", 1), "Y2": ("round7_research", 1),
        "W1": ("round6_research", 1), "W2": ("round6_research", 1),
        "J4": ("round12_research", 1), "AN1": ("round30_research", 1),
        "X5": ("explore_research", 2), "AF1": ("round23_research", 1),
    }  # fmt: skip
    assert tool.SPEARMAN_KEYS == {"Y2": "turnover_cv_240", "W1": "amihud_60",
                                  "W2": "reversal_720_240"}  # fmt: skip
    assert tool.AF1_SAME_DAY is True
    # 範圍第 5 項: the registration's numbers
    assert tool.REGISTERED_DAYS == {"exploration": 1738, "validation": 1153}
    assert tool.REGISTERED_EVENTS == {
        "exploration": (85, date(2012, 12, 3), date(2019, 12, 2)),
        "validation": (57, date(2020, 1, 2), date(2024, 9, 2)),
    }
    assert tool.REGISTERED_RANGE == {
        "exploration": (267, 537),
        "validation": (401, 798),
    }
    assert len(tool.REGISTERED_COUNTS) == 24
    assert sum(d <= date(2019, 12, 31) for d in tool.REGISTERED_COUNTS) == 14
    assert tool.REGISTERED_COUNTS[date(2013, 1, 2)] == (410, 1015, 324)
    assert tool.REGISTERED_COUNTS[date(2019, 6, 3)] == (396, 1332, 363)
    assert tool.REGISTERED_COUNTS[date(2020, 1, 2)] == (453, 1359, 413)
    assert tool.REGISTERED_COUNTS[date(2024, 6, 3)] == (724, 1546, 688)
    assert (tool.REGISTERED_SHARE, tool.FEW_NAMES) == (0.1, 20)
    # imported, not rewritten
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.overlap_share is r10.overlap_share
    assert tool.delisted_by_year is r23.delisted_by_year
    for name in (
        "average_ranks",
        "spearman",
        "_summary",
        "_num",
        "taiex_days",
        "_labels",
        "_cell",
    ):  # PR #1593 review 必修 4
        assert getattr(tool, name) is getattr(r55, name), name
    assert tool.turnover_summary is r29.turnover_summary
    assert tool.industries_of is r50.industries_of
    assert tool._fillable is r50._fillable
    assert "ms.group_members" in inspect.getsource(r50.industries_of)
    assert "universe" in tool.plan_bw1.__code__.co_names
    assert "turnover_60" in inspect.getsource(tool.plan_bw1)
    assert "load_context" in tool.load.__code__.co_names
    assert {"load_shares", "load_day_trades", "load_valuations", "read_members",
            "build_context", "load_statuses", "quarter_events"} <= set(
        tool.load.__code__.co_names)  # fmt: skip
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "r26.x5_names(" in inspect.getsource(tool.x5_names)
    assert "r24.af_names(" in inspect.getsource(tool.af1_names)
    assert "r30.dt_ratio_60(" in inspect.getsource(tool.an1_names)
    assert "quarter_events" in inspect.getsource(tool.af1_event)
    for name in ("r8.rank", "r7.rank", "r6.rank", "r12.rank_j4"):
        assert name in inspect.getsource(tool.ranked_names), name


def _swap(key: str, value):
    return {"BW1": {**tool.HYPOTHESES["BW1"], key: value}}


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
    """#1592 AC-2: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.48),
        # 第 1 點: the event day
        (tool, "WEEKDAYS", 6),
        (tool, "EVENT_RULE", "TAIEX's sessions"),
        (r14, "VERSION", 2),
        # 第 2、9、10 點: the table, the columns, the sources, the reading
        (tool, "SHARES_TABLE", "shares"),
        (tool, "SHARES_COLUMNS", tool.SHARES_COLUMNS[:-1]),
        (tool, "SHARES_SOURCES", {"TWSE": ("twse_mi_qfiis",), "TPEx": ("tpex_daily_quotes",)}),
        (tool, "BARS_TABLE", "bars"),
        (tool, "VOLUME", "turnover"),
        (tool, "TO_RULE", "the shares carried forward"),
        (tool, "NO_FILTER_RULE", "block trades split off"),
        (mf, "VERSION", 2),
        (mf, "SHARES_RULE", "the latest row"),
        (mf, "SHARES_SOURCES", {"TWSE": ("twse_mi_qfiis",), "TPEx": ("tpex_daily_quotes",)}),
        # 第 3～6、13 點: the month, the window, the formula, the reasons
        (tool, "MONTHS", 30),
        (tool, "MIN_DAYS", 1),
        (tool, "MONTH_RULE", "by the session's month"),
        (tool, "WINDOW_RULE", "T's month included"),
        (tool, "K_MID", 30.0),
        (tool, "SXX", 17996.0),
        (tool, "FORMULA", "trimmed 1 %"),
        (tool, "MEAN_MIN", -1.0),
        (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
        (tool, "MISSING_RULE", "0 is missing"),
        # 第 7、8 點: the order, N, the account
        (tool, "HYPOTHESES", _swap("keys", (("vt_60", r5.HIGH),))),
        (tool, "HYPOTHESES", _swap("top", 30)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "ORDER", "by industry"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "SALE", "sold at T+1's open"),
        (tool, "BENCHMARK", "the population on the signal days only"),
        (tool, "SUBSET_RULE", "the first 50"),
        # the tools imported
        (ex, "VERSION", 3),
        (r42, "VERSION", 3),
        (r23, "VERSION", 2),
        (r24, "VERSION", 2),
        (r26, "VERSION", 2),
        (r29, "VERSION", 2),
        (r30, "VERSION", 2),
        (r30, "DT_TABLE", "day_trades"),
        (r6, "VERSION", 2),
        (r7, "VERSION", 2),
        (r8, "VERSION", 2),
        (r12, "VERSION", 2),
        (r50, "VERSION", 2),
        (r15, "VERSION", 2),
        # 第 16 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2013, 1, 2)),
        (tool, "VALIDATION_FIRST_EVENT", date(2020, 2, 3)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2013, 1, 2)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by the signal day"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 17 點: the listed parts and the registration's numbers
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "invested": "another"}),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "TOP_INDUSTRIES", 5),
        (tool, "RECENT_MONTHS", 6),
        (tool, "DB_START", {"TWSE": (2004, 2), "TPEx": (2007, 4)}),
        (tool, "CONCENTRATION_RULE", "the to(d) mean"),
        (tool, "AF1_SAME_DAY", False),
        (tool, "AF1_RULE", "the next one"),
        (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
        (tool, "OVERLAP_TOOLS", {**tool.OVERLAP_TOOLS, "Z1": ("round8_research", 2)}),
        (tool, "SPEARMAN_KEYS", {"Y2": "turnover_cv_240"}),
        (tool, "RANK_CONTEXTS", {**tool.RANK_CONTEXTS, "W2": "z1"}),
        (tool, "SPEARMAN_RULE", "Pearson"),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
        (tool, "REGISTERED_EVENTS", {**tool.REGISTERED_EVENTS,
                                     "validation": (56, date(2020, 1, 2), date(2024, 9, 2))}),
        (tool, "REGISTERED_RANGE", {**tool.REGISTERED_RANGE, "exploration": (267, 538)}),
        (tool, "REGISTERED_COUNTS", {**tool.REGISTERED_COUNTS,
                                     date(2013, 1, 2): (410, 1015, 325)}),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "DAYS_RULE", "the panel's sessions"),
        (tool, "CHECK_RULE", "no check"),
        (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (tool, "REASON_NAMES", {**tool.REASON_NAMES, "short": "沒有"}),
        (ms, "MEMBERS_SHA256", "0" * 64),
        (ms, "VERSION", 2),
        (r10, "VERSION", 2),
        (r37, "VERSION", 4),
        (r5, "VERSION", 2),
        (r55, "VERSION", 2),
        (tool, "LIST_TOOLS", {**tool.LIST_TOOLS, "AF1": ("round24_research", 2)}),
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
    for module, key in ((r8, "Z1"), (r7, "Y2"), (r6, "W1"), (r6, "W2"), (r12, "J4"),
                        (r30, "AN1"), (ex, "X5"), (r23, "AF1")):  # fmt: skip
        with monkeypatch.context() as m:
            m.setitem(module.HYPOTHESES, key, {**module.HYPOTHESES[key], "top": 19})
            assert _definitions_sha256(m) != before, key
    # load_shares' code
    with monkeypatch.context() as m:
        m.setattr(mf, "_source_sha256", lambda function: "changed")
        assert _definitions_sha256(m) != before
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


# AC-1: the values on master 075e1639 (#1592's start): test_round55_research's
# FROZEN with round55_research 第 1 版's own, and round56_research 第 1 版
# (#1588, merged at 5c255a49 after this one was cut).  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BW1 reads explore_research,
# round42 (reduction_adjusted), model_features (load_shares), round6, round7,
# round8, round12, round30, round26, round24, round23 and round14 (the
# overlap's lists), round29 (the rank share), round50 (the industries),
# round15, round10, round37, round5 and mainstream_research.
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
    "round56_research": (1, "9611b9f60d3a779b8906281ec39ba2808d667fa5184d74b19fceaf07d4237e34"),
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
    assert unfrozen(folder, FROZEN, "round57_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round6_research", "round7_research", "round8_research",
     "round12_research", "round23_research", "round24_research", "round26_research",
     "round29_research", "round30_research", "round42_research", "round50_research"],
)  # fmt: skip
def test_the_tools_bw1_reads_are_the_ledgers(name):
    """AC-1: the hashes BW1 reads are the ones in the public ledger."""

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
    section = doc.split("**第五十七輪 BW1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[10:]):
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.481 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round57_research.py" in section
    assert "本輪 1 個、累計 100 個" in section


# --- hand-made months, bars and shares --------------------------------------------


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
        item.volume.append(volume(k) if callable(volume) else volume)
        item.scale.append(1.0)
        stopped += k in suspended
        item.suspended.append(stopped)
    return item


def flat(iid, sessions, close=10.0, **kw):
    return series(iid, [close] * len(sessions), sessions, **kw)


def month(year: int, m: int) -> int:
    return year * 12 + m - 1


def months_of(values: dict[int, float], days: int = 20, low=1000.0, high=1000.0):
    """Months with TO(m) = ``values[key]`` (``days`` days each)."""

    first = min(values)
    out = tool.Months(first)
    for key in range(first, max(values) + 1):
        value = values.get(key)
        n = (
            0
            if value is None
            else (days if not isinstance(days, dict) else days.get(key, 20))
        )
        out.days.append(n)
        out.total.append(0.0 if value is None else value * n)
        out.low.append(low)
        out.high.append(high)
    return out


T_DAY = date(2013, 3, 1)  # a Friday: the first session of March 2013
WINDOW = [month(2008, 3) + k for k in range(60)]  # 2008-03 .. 2013-02


def window_of(to: list[float], **kw) -> Any:
    return months_of(dict(zip(WINDOW, to)), **kw)


def hand_ctx(items, months=None, sessions=None, statuses=None, quote=None,
             snapshots=None, symbols=None):  # fmt: skip
    series_ = {item.instrument_id: item for item in items}
    sessions = sessions or sorted({d for item in items for d in item.dates})
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    marks = {i: ("TWSE", f"S{i}", "") for i in series_}
    marks.update(symbols or {})
    panel = lib.Panel(sessions, series_, listed, {}, marks)
    groups = ms.build_context(SimpleNamespace(panel=panel), snapshots or {})
    return SimpleNamespace(
        panel=panel, months=months or {}, groups=groups, statuses=statuses or {},
        seconds=Counter(), base=SimpleNamespace(turnover={}),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


LINEAR = [round(1.00 + 0.01 * k, 2) for k in range(1, 61)]  # TO(k) = 1 + k/100


def trend_months(iid_values: dict[int, list[float]]) -> dict[int, Any]:
    return {iid: window_of(values) for iid, values in iid_values.items()}


def plan(ctx, lists=None, first=None, **kw):
    """``plan_bw1`` from T's next session (or ``first``) to the last with the
    overlap's lists given (none by default)."""

    lists = lists or {}
    sessions = ctx.panel.sessions
    if first is None:
        first = sessions.index(T_DAY) + 1
    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            tool,
            "ranked_names",
            lambda c, name, d, members: (
                set(lists.get(name, ())),
                lists.get(f"{name}_values", {}),
            ),
        )
        m.setattr(tool, "an1_names", lambda c, d, members: set(lists.get("AN1", ())))
        m.setattr(tool, "x5_names", lambda c, d, members: set(lists.get("X5", ())))
        m.setattr(
            tool,
            "af1_names",
            lambda c, at: (lists.get("AF1_day"), set(lists.get("AF1", ()))),
        )
        return tool.plan_bw1(ctx, first, len(sessions) - 1, **kw)


def one_event_ctx(months, n_items, **kw):
    """Bars on 2013-01-30 .. 2013-03-12 (T = 2013-03-01, 22 bars to T), the
    given months."""

    days = weekdays(date(2013, 1, 30), 30)
    items = [flat(i, days) for i in range(1, n_items + 1)]
    return hand_ctx(items, months, sessions=days, **kw), days


# --- 第 1 點: the event days ------------------------------------------------------


def test_the_month_s_first_weekday_session():
    """實作釋義「事件日的取法」: the month's first Monday-to-Friday session;
    a month whose 1st is not a session takes the next one; a Saturday make-up
    session (the month's first session) is skipped."""

    days = weekdays(date(2013, 1, 2), 120, skip={date(2013, 4, 1)},
                    extra={date(2013, 6, 1)})  # fmt: skip
    found = [days[at] for at in tool.monthly_events(days)]
    assert found == [
        date(2013, 1, 2),
        date(2013, 2, 1),
        date(2013, 3, 1),
        date(2013, 4, 2),  # 4/1 not a session
        date(2013, 5, 1),
        date(2013, 6, 3),  # Saturday 6/1 skipped
    ]
    assert date(2013, 6, 1) in days


def test_the_first_event_days_and_the_hold():
    """第 16 點: the exploration's first T is 2012-12-03 (the months before not
    bought, equity from the next session), the validation's 2020-01-02; a
    list is held to the next event day's close; the last list past the end
    is unsold."""

    spec = tool.HYPOTHESES["BW1"]
    early = weekdays(date(2012, 10, 1), 80)
    first, _last = tool.segment_window(early, "exploration", spec)
    assert (early[first - 1], early[first]) == (date(2012, 12, 3), date(2012, 12, 4))
    later = weekdays(date(2019, 11, 1), 80, skip={date(2020, 1, 1)})
    first, _last = tool.segment_window(later, "validation", spec)
    assert later[first - 1] == date(2020, 1, 2) == tool.VALIDATION_FIRST_EVENT
    # held from 2012-12-04 to 2013-01-02's close; nothing in October, November
    early = weekdays(date(2012, 10, 1), 80)
    months = {1: months_of({month(2007, 10) + k: 1.0 for k in range(80)})}
    ctx = hand_ctx([flat(1, early)], months, sessions=early)
    on = plan(ctx, first=1)
    dec, jan = early.index(date(2012, 12, 3)), early.index(date(2013, 1, 1))
    assert [e["signal_date"] for e in on.events] == ["2012-12-03", "2013-01-01"]
    assert on.picks[dec + 1] == [1] and on.dues[dec + 1] == jan
    assert on.dues[jan + 1] == len(early)  # past the end: unsold


# --- 第 2 點: to(d) -----------------------------------------------------------------


def shares_db(path: Path, rows, bars=()) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    SharesOutstandingDaily.__table__.create(engine)
    MarketBar.__table__.create(engine)
    Instrument.__table__.create(engine)
    ids = sorted({row[0] for row in (*rows, *bars)})
    with Session(engine) as db:
        db.execute(insert(Instrument), [
            {"id": iid, "exchange": "TWSE", "symbol": f"ZX{iid}", "name": "虛構",
             "instrument_type": "stock"} for iid in ids
        ])  # fmt: skip
        db.commit()
    engine.dispose()
    con = sqlite3.connect(path)
    for iid, day, count, source in rows:
        con.execute(
            "insert into shares_outstanding_daily (instrument_id, trading_date, "
            "shares_issued, source, data_as_of, raw_payload_id, collected_at) "
            "values (?, ?, ?, ?, ?, 1, '2026-12-14 00:00:00')",
            (iid, day.isoformat(), count, source, day.isoformat()),
        )
    for iid, day, volume in bars:
        con.execute(
            "insert into market_bars (instrument_id, trading_date, open, high, low, close, "
            "adj_close, volume, turnover, turnover_status, source, is_suspended, "
            "collected_at) values (?, ?, 10, 10, 10, 10, 10, ?, 0, 'available', 'test', 0, "
            "'2026-12-14 00:00:00')",
            (iid, day.isoformat(), volume),
        )
    con.commit()
    con.close()
    return path


def test_to_d_reads_each_market_s_own_source_and_no_earlier_day(tmp_path):
    """實作釋義「發行股數的取法」 (model_features.load_shares): TWSE reads
    twse_mi_qfiis only; TPEx tpex_daily_quotes first, that day without it
    tpex_daily_close_quotes; the other market's source not read; a day
    without a row has no to(d) (not carried)."""

    days = weekdays(date(2013, 1, 2), 4)
    items = [flat(1, days, volume=1000.0), flat(2, days, volume=1000.0)]
    rows = [
        (1, days[0], 100, "twse_mi_qfiis"),
        (1, days[1], 200, "tpex_daily_quotes"),  # another market's: not read
        (2, days[0], 400, "tpex_daily_quotes"),
        (2, days[0], 999, "tpex_daily_close_quotes"),  # the first source kept
        (2, days[1], 500, "tpex_daily_close_quotes"),  # the second when no first
        (1, days[3], 250, "twse_mi_qfiis"),
    ]  # day 2 of 1, days 2～3 of 2: no row
    db = shares_db(tmp_path / "s.db", rows)
    ctx = hand_ctx(items, sessions=days, symbols={2: ("TPEx", "S2", "")})
    shares = mf.load_shares(db, ctx.panel, days[-1])
    months, skipped = tool.build_months(ctx.panel, shares, {})
    one, two = months[1], months[2]
    assert (one.days[0], one.total[0]) == (2, 1000 / 100 + 1000 / 250)
    assert (two.days[0], two.total[0]) == (2, 1000 / 400 + 1000 / 500)
    assert (one.low[0], one.high[0], two.low[0], two.high[0]) == (100, 250, 400, 500)
    assert skipped == Counter(no_shares=4)


def test_a_null_volume_and_a_suspended_bar_have_no_to_d_a_zero_volume_has(tmp_path):
    days = weekdays(date(2013, 1, 2), 4)
    item = series(1, [10.0] * 4, days, suspended={1},
                  volume=lambda k: [600.0, 800.0, 0.0, 0.0][k])  # fmt: skip
    rows = [(1, d, 100, "twse_mi_qfiis") for d in days]
    bars = [(1, days[0], 600), (1, days[1], 800), (1, days[2], 0), (1, days[3], None)]
    db = shares_db(tmp_path / "s.db", rows, bars)
    ctx = hand_ctx([item], sessions=days)
    nulls = tool.load_null_volumes(db, ctx.panel, days[-1])
    assert nulls == {1: {days[3]}}
    months, skipped = tool.build_months(ctx.panel, mf.load_shares(db, ctx.panel, days[-1]),
                                        nulls)  # fmt: skip
    # day 0: 6.0; day 1 suspended; day 2: 0 (valued); day 3: NULL
    assert (months[1].days[0], months[1].total[0]) == (2, 6.0)
    assert skipped == Counter(null_volume=1)


def test_the_month_is_the_trading_date_s_and_9_days_is_missing_10_valued():
    """實作釋義「窗口的月份」, 第 3 點."""

    days = weekdays(date(2013, 1, 21), 15)  # 1/21 .. 2/8: 9 January, 6 February days
    item = flat(1, days, volume=500.0)
    shares = {1: array("d", [100.0] * len(days))}
    months, _skipped = tool.build_months(
        hand_ctx([item], sessions=days).panel, shares, {}
    )
    assert months[1].first == month(2013, 1)
    assert list(months[1].days) == [9, 6]
    assert list(months[1].total) == [45.0, 30.0]
    to = [1.0] * 60
    nine = window_of(to, days={WINDOW[5]: 9})
    ten = window_of(to, days={WINDOW[5]: 10})
    ctx = SimpleNamespace(months={1: nine, 2: ten})
    assert tool.vt_60(ctx, 1, T_DAY).reason == "short"
    assert tool.vt_60(ctx, 2, T_DAY).value == 0.0


# --- 第 4、5 點: the window and vt_60 ---------------------------------------------


def test_vt_60_by_hand():
    """TO(k) = 1 + k/100: slope 0.01, mean 1.305, vt_60 = 0.01 ÷ 1.305; TO(k)
    = 2.00 for k ≤ 30 and 1.00 after: mean 1.5, slope Σ(k − 30.5)(TO − 1.5) ÷
    17,995 = (−0.5 × 450) ÷ 17,995 … ÷ 1.5."""

    ctx = SimpleNamespace(months=trend_months({1: LINEAR,
                                               2: [2.00] * 30 + [1.00] * 30}))  # fmt: skip
    got = tool.vt_60(ctx, 1, T_DAY)
    assert got.value == pytest.approx(0.01 / 1.305)
    assert got.mean == pytest.approx(1.305)
    assert got.recent == pytest.approx(sum(LINEAR[-12:]) / 12)
    # Σ_{k≤30}(k − 30.5) = −450, Σ_{k>30}(k − 30.5) = 450: (0.5·(−450) − 0.5·450) ÷ 17,995
    two = tool.vt_60(ctx, 2, T_DAY)
    assert two.value == pytest.approx((-450.0 / 17995) / 1.5)


def test_the_window_leaves_t_s_own_month_out():
    """T in 2013-03: the window is 2008-03 .. 2013-02; a month of TO in
    2013-03 (T's) or 2008-02 (before the window) changes nothing."""

    base = dict(zip(WINDOW, LINEAR))
    with_t = {**base, month(2013, 3): 99.0, month(2008, 2): 77.0}
    ctx = SimpleNamespace(months={1: months_of(base), 2: months_of(with_t)})
    assert tool.vt_60(ctx, 1, T_DAY) == tool.vt_60(ctx, 2, T_DAY)
    # the same months are the window of any T in March
    assert tool.vt_60(ctx, 1, date(2013, 3, 29)) == tool.vt_60(ctx, 1, T_DAY)


def test_a_mean_not_above_0_is_missing_and_0_or_positive_is_ranked():
    ctx = SimpleNamespace(
        months=trend_months({1: [0.0] * 60, 2: [1.0] * 60, 3: list(reversed(LINEAR))})
    )
    assert tool.vt_60(ctx, 1, T_DAY).reason == "nonpositive"
    assert tool.vt_60(ctx, 2, T_DAY).value == 0.0
    assert tool.vt_60(ctx, 3, T_DAY).value == pytest.approx(-0.01 / 1.305)


# --- 第 6 點: the missing reasons -----------------------------------------------------


def test_each_missing_reason_and_the_first_only():
    """實作釋義「缺值原因的順序」: no_bars (a month without a to(d), the window
    before the first bar), short (< 10 days), nonpositive; each the first."""

    gap = dict(zip(WINDOW, [1.0] * 60))
    gap[WINDOW[10]] = None
    late = dict(zip(WINDOW[1:], [1.0] * 59))  # the first bar after the window's start
    both = dict(zip(WINDOW, [0.0] * 60))
    both[WINDOW[3]] = None  # no bars and a mean 0: no_bars only
    short_zero = window_of([0.0] * 60, days={WINDOW[7]: 3})  # short and 0: short only
    ctx = SimpleNamespace(
        months={
            1: months_of(gap),
            2: months_of(late),
            3: months_of(both),
            4: short_zero,
        }
    )
    assert [tool.vt_60(ctx, i, T_DAY).reason for i in (1, 2, 3, 4, 5)] == [
        "no_bars", "no_bars", "no_bars", "short", "no_bars",
    ]  # fmt: skip


def test_the_list_small_first_both_markets_ties_by_the_hash_and_missing_apart():
    """第 7 點: 25 valued take the first 20 small first; two of the same
    value by sha256(<T>:<instrument_id>); the missing ones (each reason) are
    not in the sub-population, they stay in the population."""

    to = {i: [1.0 + (i / 100) * k / 60 for k in range(1, 61)] for i in range(1, 26)}
    to[24] = list(to[25])  # a tie with 25
    months = trend_months(to)
    months[26] = months_of(dict(zip(WINDOW[1:], [1.0] * 59)))  # no_bars
    months[27] = window_of([1.0] * 60, days={WINDOW[0]: 9})  # short
    months[28] = window_of([0.0] * 60)  # nonpositive
    symbols = {i: ("TPEx", f"S{i}", "") for i in range(1, 29, 2)}
    ctx, days = one_event_ctx(months, 29, symbols=symbols)  # 29: no months at all
    on = plan(ctx)
    at = days.index(T_DAY)
    tie = sorted((24, 25), key=lambda i: pr.tie_break(T_DAY, i))
    # vt_60 grows with i: small first is 1, 2, …; 24 and 25 tie at the end
    assert on.picks[at + 1] == list(range(1, 21))
    assert tie[0] in (24, 25)
    (e,) = on.events
    assert (e["valued"], e["names"]) == (25, 20)
    assert (e["no_bars"], e["short"], e["nonpositive"]) == (2, 1, 1)
    assert on.subset[at + 1] == list(range(1, 26))
    assert on.population[at + 1] == list(range(1, 30))
    # the hash orders a tie
    months2 = trend_months({1: LINEAR, 2: LINEAR})
    ctx2, _d = one_event_ctx(months2, 2)
    assert plan(ctx2).picks[at + 1] == sorted(
        (1, 2), key=lambda i: pr.tie_break(T_DAY, i)
    )


def test_a_transferred_company_s_two_instruments_each_on_its_own():
    """第 12 點: the TPEx instrument (transferred) and the TWSE one of the same
    code are two; each its own months, not joined."""

    months = {1: window_of(LINEAR), 2: months_of(dict(zip(WINDOW[40:], [1.0] * 20)))}
    symbols = {1: ("TPEx", "S9", ""), 2: ("TWSE", "S9", "")}
    ctx, days = one_event_ctx(months, 2, symbols=symbols, statuses={1: "transferred"})
    (e,) = plan(ctx).events
    assert (e["valued"], e["no_bars"]) == (1, 1)


# --- 第 8 點: the account ---------------------------------------------------------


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
    cash (not filled); held to the next event day's close (the last one past
    the end: unsold); the population and the sub-population 1/n each."""

    names = list(range(1, 16))
    prices = {(i, s): (10.0, 10.0) for i in range(1, 18) for s in range(0, 30)}
    del prices[(3, 1)]  # no bar at T+1
    planned = tool.Plan(picks={1: names, 11: [16]}, population={1: [*names, 16, 17], 11: [17]},
                        subset={1: names, 11: [16]}, dues={1: 10, 11: 21})  # fmt: skip
    ctx = SimpleNamespace(quote=quote_of(prices, locked={(2, 1)}, suspended={(4, 1)}))
    mine, population, subset = tool.engines(ctx, "BW1", planned, 1, 20)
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
        months = trend_months({i: LINEAR for i in range(1, n + 1)})
        ctx, days = one_event_ctx(months, n)
        on = plan(ctx)
        prices = {
            (i, s): (10.0, 10.0) for i in range(1, n + 1) for s in range(len(days))
        }
        at = days.index(T_DAY)
        mine, _p, _s = tool.engines(SimpleNamespace(quote=quote_of(prices)), "BW1", on,
                                    at + 1, len(days) - 1)  # fmt: skip
        assert len(mine.positions) == bought
        assert all(p.cost == pytest.approx(1 / 20) for p in mine.positions)
        assert mine.invested[0] == pytest.approx(bought / 20, abs=0.01)


def test_the_limit_is_7_percent_to_2015_05_29_then_10():
    """實作釋義「漲跌幅依日期」 (exit_research.daily_limit, #922)."""

    assert er.daily_limit(date(2013, 3, 4)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)
    assert er.daily_limit(date(2020, 1, 3)) == Fraction(1, 10)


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
    """PR #1593 review 必修 2: 107 over 100 is locked up at ±7 % on
    2015-05-29 (pr.Market.quote → price_limits by the date → the account: not
    bought, its share in cash) and not at ±10 % on 2015-06-01."""

    market, at = limit_market(day)
    assert market.quote(1, at).locked_up is locked
    planned = tool.Plan(picks={at: [1, 2]}, population={at: [1, 2]},
                        subset={at: [1, 2]}, dues={at: at})  # fmt: skip
    mine, _p, _s = tool.engines(market, "BW1", planned, at, at)
    assert len(mine.positions) == (0 if locked else 2)
    assert mine.counts.get("limit_up", 0) == (2 if locked else 0)
    assert all(p.cost == pytest.approx(1 / 20) for p in mine.positions)


# --- 第 17 點: the listed parts -----------------------------------------------------


def test_the_reasons_and_the_delisted_by_year_with_their_reasons():
    months = {1: window_of(LINEAR), 2: window_of([1.0] * 60, days={WINDOW[2]: 5})}
    statuses = {1: "delisted", 2: "transferred", 3: "delisted"}  # 3: no months
    ctx, _d = one_event_ctx(months, 4, statuses=statuses,
                            quote=lambda i, s: None if i == 1 else pr.Quote(10.0, 10.0, True))  # fmt: skip
    on = plan(ctx)
    (e,) = on.events
    assert (e["delisted"], e["delisted_missing"]) == (3, 2)
    assert e["delisted_reasons"] == {"no_bars": 1, "short": 1, "nonpositive": 0}
    row = tool.delisted_rows(on.coverage)["2013"]
    assert (row["members"], row["missing"], row["delisted"], row["delisted_missing"]) == (
        4, 3, 3, 2,
    )  # fmt: skip
    assert row["reasons"] == {"no_bars": 1, "short": 1, "nonpositive": 0}
    assert e["fillable"] == 0  # 1 is the list, without a quote
    assert tool.invested_estimate(on.events) == 0.0


def test_the_rank_shares_take_the_mean_rank_of_ties():
    """#1592 決定 7686907487: a tie takes its mean rank ÷ n (not the lowest,
    round29_research.turnover_shares'); None not ranked."""

    got = tool.rank_shares({1: 5.0, 2: 5.0, 3: 7.0, 4: None, 5: 1.0})
    assert got == {1: 2.5 / 4, 2: 2.5 / 4, 3: 1.0, 5: 0.25}
    assert r29.turnover_shares({1: 5.0, 2: 5.0, 3: 7.0, 5: 1.0})[1] == 0.5  # the lowest


def test_two_names_at_the_db_start_month_tie_at_their_mean_age_rank():
    """Two names whose first bar is in TWSE's DB start month (2004-02) have
    the same listing months, the largest of 4: their mean rank (3.5) ÷ 4."""

    to = {i: [1.0 + (i / 100) * k / 60 for k in range(1, 61)] for i in range(1, 5)}
    days = weekdays(date(2013, 1, 30), 30)
    items = [flat(i, days) for i in range(1, 5)]
    starts = {1: date(2004, 2, 11), 2: date(2004, 2, 16), 3: date(2006, 1, 2),
              4: date(2007, 1, 2)}  # fmt: skip
    for i, item in enumerate(items, 1):
        item.dates[0] = starts[i]
    ctx = hand_ctx(items, trend_months(to), sessions=days)
    with pytest.MonkeyPatch.context() as m:
        m.setitem(tool.HYPOTHESES["BW1"], "top", 2)  # the list: 1 and 2
        (e,) = plan(ctx).events
    assert e["age_median"] == pytest.approx(3.5 / 4)
    assert e["at_start"] == 2


def test_the_concentration_by_hand():
    """第 17 點 (CONCENTRATION_RULE): 21 valued, the list the 20 smallest
    vt_60; each rank share among the sub-population (mean rank ÷ 21), the
    list's median: recent TO (i), the shares' largest ÷ smallest, the
    listing months."""

    to = {i: [1.0 + (i / 100) * k / 60 for k in range(1, 61)] for i in range(1, 22)}
    months = {}
    for i, values in to.items():
        months[i] = window_of(values, low=1000.0, high=1000.0 * (1 + i / 100))
    days = weekdays(date(2013, 1, 30), 30)
    items = [flat(i, days) for i in range(1, 22)]
    # the first bars: 21 starts in 2004-02 (TWSE's start), the others later
    for i, item in enumerate(items, 1):
        start = (
            date(2004, 2, 11) if i == 21 else date(2005, 1, 3) + timedelta(days=31 * i)
        )
        item.dates[0] = start  # only the first bar's month is read
    ctx = hand_ctx(items, months, sessions=days)
    on = plan(ctx)
    (e,) = on.events
    at = days.index(T_DAY)
    assert on.picks[at + 1] == list(range(1, 21))
    # recent TO grows with i: the list 1 .. 20 has shares 1/21 .. 20/21
    assert e["recent_median"] == pytest.approx(10.5 / 21)
    assert e["shares_median"] == pytest.approx(10.5 / 21)
    # age: 21 is the oldest (largest), the others' age falls with i
    assert e["age_median"] == pytest.approx(10.5 / 21)
    assert e["at_start"] == 0  # 21 is not in the list
    got = tool.vt_60(ctx, 3, T_DAY)
    assert got.shares_ratio == pytest.approx(1.03)


def test_the_turnover_rank_and_the_industries_by_hand():
    """實作釋義「產業分布的取法」: a name with two codes counted in each; one
    not in the member table is unknown; before the first snapshot (e.g.
    2012-12-03) every name is unknown."""

    months = trend_months({i: LINEAR for i in range(1, 5)})
    days = weekdays(date(2013, 1, 30), 30)
    items = [flat(i, days) for i in range(1, 5)]
    d0 = days[0]

    def member(i, code):
        label = im.GROUP_LABELS["TWSE"][code]
        return ms.Member("TWSE", code, label, im.group_id(label), f"S{i}",
                         im.retroactive("TWSE", code, d0.isoformat()))  # fmt: skip

    rows = [member(1, "24"), member(2, "24"), member(2, "25"), member(3, "25")]
    ctx = hand_ctx(items, months, sessions=days, snapshots={d0: rows})
    ctx.base.turnover = {i: array("d", [float(i)] * 30) for i in range(1, 5)}
    with pytest.MonkeyPatch.context() as m:
        m.setattr(ex, "TURNOVER_WINDOW", 3)
        on = plan(ctx)
    part = on.events[0]["industries"]
    g = {code: im.group_id(im.GROUP_LABELS["TWSE"][code]) for code in ("24", "25")}
    assert sorted(part["top"]) == sorted([[g["24"], 2], [g["25"], 2]])
    assert part["unknown"] == 1
    assert on.events[0]["turnover_median"] == pytest.approx(2.5 / 4)
    # no snapshot on or before T
    late = hand_ctx(items, months, sessions=days, snapshots={days[-1]: rows})
    assert plan(late).events[0]["industries"]["unknown"] == 4


def test_the_overlaps_and_the_days_not_counted():
    """實作釋義「重疊比例只列出」: |BW1 ∩ other| ÷ BW1's names; a day without
    either list (AF1 before 2013-05-15) is not averaged, counted apart."""

    months = trend_months({i: LINEAR for i in range(1, 5)})
    ctx, _d = one_event_ctx(months, 5)
    lists = {"Z1": {1, 2, 5}, "Y2": {1}, "W1": set(), "W2": {1, 2, 3, 4}, "J4": {9},
             "AN1": {3}, "X5": {1, 2, 3}, "AF1": set(), "AF1_day": None}  # fmt: skip
    on = plan(ctx, lists=lists)
    assert on.events[0]["overlap"] == {"Z1": 0.5, "Y2": 0.25, "W1": None, "W2": 1.0,
                                       "J4": 0.0, "AN1": 0.25, "X5": 0.75, "AF1": None}  # fmt: skip
    assert on.apart == Counter(W1=1, AF1=1)
    assert on.overlap["Z1"] == {"2013": [0.5]}
    assert on.events[0]["af1_day"] is None
    empty = plan(hand_ctx(ctx.panel.series.values(), {}, sessions=ctx.panel.sessions),
                 lists=lists)  # fmt: skip
    assert all(share is None for share in empty.events[0]["overlap"].values())
    assert empty.apart == Counter({name: 1 for name in tool.OVERLAPS})


def test_af1_takes_the_latest_quarter_event_on_or_before_t():
    """AF1_RULE: E ≤ T (2018-04-02 is both AF1's 3/31 event day and BW1's
    April T: the same day's list); before it the previous one (2017-11-14)."""

    days = weekdays(date(2017, 10, 2), 140)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=days))
    april = days.index(date(2018, 4, 2))
    e, quarter = tool.af1_event(ctx, april)
    assert (days[e], quarter) == (date(2018, 4, 2), date(2017, 12, 31))
    e, quarter = tool.af1_event(ctx, days.index(date(2018, 3, 1)))
    assert (days[e], quarter) == (date(2017, 11, 14), date(2017, 9, 30))
    with pytest.MonkeyPatch.context() as m:
        m.setattr(tool, "AF1_SAME_DAY", False)
        e, _q = tool.af1_event(ctx, april)
        assert days[e] == date(2017, 11, 14)


def test_af1_names_has_no_list_before_2013_05_15(monkeypatch):
    days = weekdays(date(2013, 2, 1), 120)
    items = [flat(i, days) for i in range(1, 4)]
    ctx = hand_ctx(items, sessions=days)
    ctx.valuations = {i: {d: 0.5 + i / 10 for d in days} for i in range(1, 4)}
    ctx.af1_lists = {}
    day, names = tool.af1_names(ctx, days.index(date(2013, 4, 1)))
    assert day == date(2013, 3, 29) or day == date(2013, 4, 1)
    assert names == set()  # AF1 starts on 2013-05-15
    day, names = tool.af1_names(ctx, days.index(date(2013, 6, 3)))
    assert day == date(2013, 5, 15) and names == {1, 2, 3}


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


def test_the_spearman_is_among_the_sub_population_with_the_other_valued():
    to = {i: [1.0 + (i / 100) * k / 60 for k in range(1, 61)] for i in range(1, 6)}
    months = trend_months(to)  # vt_60 grows with i
    ctx, _d = one_event_ctx(months, 7)  # 6, 7 not in the sub-population
    lists = {"Y2_values": {1: 0.5, 2: 0.4, 3: 0.3, 6: 9.0},
             "W1_values": {1: 1.0, 2: 1.0, 3: 2.0, 4: 3.0},
             "W2_values": {}}  # fmt: skip
    e = plan(ctx, lists=lists).events[0]
    assert e["spearman_n"] == {"Y2": 3, "W1": 4, "W2": 0}
    assert e["spearman"]["Y2"] == pytest.approx(-1.0)
    # ranks (1, 2, 3, 4) and (1.5, 1.5, 3, 4): 4.5 ÷ √(5 × 4.5)
    assert e["spearman"]["W1"] == pytest.approx(4.5 / (5 * 4.5) ** 0.5)
    assert e["spearman"]["W2"] is None


def test_the_unrestricted_count_is_not_limited_to_the_population():
    months = trend_months({i: LINEAR for i in (1, 2, 50, 51)})
    ctx, _d = one_event_ctx(months, 2)
    for iid in (50, 51, 52):  # not in the population (no bar on T)
        ctx.panel.series[iid] = lib.Series(iid)
    assert plan(ctx).events[0]["unrestricted"] == 4


def test_the_questions_by_hand():
    """範圍第 5 項: the counts against the registration's."""

    sessions = weekdays(date(2012, 11, 1), 2000)
    events = [
        {"signal_date": "2012-12-03", "valued": 300, "members": 400, "unrestricted": 1000},
        # 324 × 1.1 = 356.4: 357 is off; 1015
        {"signal_date": "2013-01-02", "valued": 357, "members": 410, "unrestricted": 1015},
        {"signal_date": "2013-02-01", "valued": 19, "members": 410, "unrestricted": 900},
    ]  # fmt: skip
    checks = {"null_volume": 0, "zero_volume": 2, "suspended": 0, "both_tpex_sources": 0,
              "no_shares": 7}  # fmt: skip
    q = tool.questions({"events": events}, "exploration", sessions, checks, sessions)
    assert q["events"][0] == [3, "2012-12-03", "2013-02-01"] and q["events"][2] is True
    assert q["ranges"] == [["2013-01-02", 357, 324]]
    assert q["few"] == [["2013-02-01", 19]]
    assert q["outside"] == [["2013-02-01", 19]]
    assert q["data"] == {"zero_volume": 2} and q["versions"] == {}
    assert q["rows"] == [{"signal_date": "2013-01-02", "valued": 357, "members": 410,
                          "unrestricted": 1015, "registered": [410, 1015, 324]}]  # fmt: skip
    assert q["ask"] is True
    assert q["days"][0] == sum(
        date(2012, 12, 3) <= d <= date(2019, 12, 31) for d in sessions
    )
    # 決定 7686188236 第 4 點: the registered rows' dates not among the events
    registered = [
        d.isoformat() for d in tool.REGISTERED_COUNTS if d <= date(2019, 12, 31)
    ]
    assert q["not_events"] == registered[1:]  # only 2013-01-02 is an event here
    # TAIEX's events differ from the panel's: listed and asked
    assert q["taiex_events"] == len(tool.segment_events(sessions, "exploration"))
    assert "2013-03-01" in q["taiex_differs"]
    with pytest.MonkeyPatch.context() as m:
        m.setitem(tool.OVERLAP_TOOLS, "Z1", ("round8_research", 2))
        q = tool.questions(
            {"events": events}, "exploration", sessions, checks, sessions
        )
        assert q["versions"] == {"Z1": ["round8_research", 1, 2, True]}
    with pytest.MonkeyPatch.context() as m:
        m.setitem(tool.LIST_TOOLS, "AF1", ("round24_research", 2))
        q = tool.questions(
            {"events": events}, "exploration", sessions, checks, sessions
        )
        assert q["versions"] == {"AF1_list": ["round24_research", 1, 2, True]}


# the weekday holidays that move a registered row's date (TWSE's calendar)
HOLIDAYS = {date(y, 1, 1) for y in range(2013, 2026)} | {
    date(2015, 1, 2), date(2017, 1, 2), date(2023, 1, 2), date(2014, 6, 2),
}  # fmt: skip


def test_a_registered_row_that_is_no_event_day_asks():
    """決定 7686188236 第 4 點: every one of the 24 rows' dates is an event
    day on the weekday sessions; one not (2013-06-03 a holiday here) asks."""

    sessions = weekdays(date(2012, 11, 1), 3200, skip=HOLIDAYS)
    events = [{"signal_date": sessions[at].isoformat(), "valued": 300, "members": 400,
               "unrestricted": 1000} for at in tool.monthly_events(sessions)]  # fmt: skip
    for segment in ("exploration", "validation"):
        q = tool.questions({"events": events}, segment, sessions, {}, sessions)
        assert q["not_events"] == [], segment
    found = {date.fromisoformat(e["signal_date"]) for e in events}
    assert set(tool.REGISTERED_COUNTS) <= found
    holiday = [d for d in sessions if d != date(2013, 6, 3)]
    events = [{"signal_date": holiday[at].isoformat(), "valued": 300, "members": 400,
               "unrestricted": 1000} for at in tool.monthly_events(holiday)]  # fmt: skip
    q = tool.questions({"events": events}, "exploration", holiday, {}, holiday)
    assert q["not_events"] == ["2013-06-03"] and q["ask"] is True


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.48, "前瞻觀察"), (3.4809, "前瞻觀察"),
     (3.481, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_481(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the overlap's lists are their tools' --------------------------------------------


def test_the_overlap_lists_are_their_tools_lists(copied, tmp_path):
    """On a fixture day: Y2's names are ``round30_research.y2_names``', X5's
    ``round26_research.x5_names``', Z1's ``round12_research.z1_names``'; W1,
    W2 and J4 the first 20 of their tools' ``rank``."""

    ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                        date(2013, 6, 28), tmp_path / "raw"))  # fmt: skip
    day = date(2013, 3, 1)
    members = lib.universe(ctx.panel, day, tool.MIN_LOTS)
    assert len(members) > 20
    y2, values = tool.ranked_names(ctx, "Y2", day, members)
    an1 = r30.Context(ctx.base)
    assert y2 == r30.y2_names(an1, day, members) and len(y2) == 20
    assert values and all(v is not None for v in values.values())
    z1, _v = tool.ranked_names(ctx, "Z1", day, members)
    assert z1 == r12.z1_names(r12.Context(ctx.base), day, members)
    for name, module, rank in (("W1", r6, r6.rank), ("W2", r6, r6.rank),
                               ("J4", r12, r12.rank_j4)):  # fmt: skip
        spec = module.HYPOTHESES[name]
        got, _v = tool.ranked_names(ctx, name, day, members)
        sub = r6.Context(ctx.base) if module is r6 else r12.Context(ctx.base)
        assert got == {row[0] for row in rank(sub, spec, day, members).rows[:20]}, name
    assert tool.x5_names(ctx, day, members) == r26.x5_names(ctx, day, members)


def test_the_an1_and_af1_lists_are_their_tools_lists(copied, tmp_path, monkeypatch):
    """PR #1593 review 建議 3: on the fixture's day trades and pb, AN1's list
    is ``round30_research.plan``'s (AN1's start moved into the fixture, both
    read the same ``HYPOTHESES``) and AF1's list of E is
    ``round23_research.plan_events``' on E."""

    end = date(2014, 6, 30)
    monkeypatch.setitem(r30.HYPOTHESES, "AN1",
                        {**r30.HYPOTHESES["AN1"], "start": ("date", date(2013, 1, 2))})  # fmt: skip
    ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                        end, tmp_path / "raw"))  # fmt: skip
    sessions = ctx.panel.sessions
    theirs = r30.plan(r30.load(copied, tool.LOAD_FROM, end, tmp_path / "raw30"), "AN1",
                      1, len(sessions) - 1)  # fmt: skip
    compared = 0
    for at in tool.monthly_events(sessions):
        day = sessions[at]
        if not date(2013, 1, 2) <= day < end:
            continue
        members = lib.universe(ctx.panel, day, tool.MIN_LOTS)
        mine = tool.an1_names(ctx, day, members)
        assert mine == set(theirs.picks[at + 1]) and len(mine) == 20, day
        compared += 1
    assert compared >= 12
    af1 = r23.Context(ctx.base, valuations=ctx.valuations, statuses=ctx.statuses)
    planned = r23.plan_events(af1, "AF1", 1, len(sessions) - 1)
    seen = set()
    for at in tool.monthly_events(sessions):
        day, names = tool.af1_names(ctx, at)
        if day is None or day < date(2013, 5, 15):
            assert names == set()
            continue
        e = sessions.index(day)
        assert names == set(planned.picks[e + 1]) and len(names) == 20, day
        seen.add(day)
    assert len(seen) >= 3


# --- the synthetic copy ---------------------------------------------------------

FIRST_DAY, LAST_DAY = date(2007, 4, 2), date(2014, 6, 30)
STOCKS = range(1, 31)
LATE = 25  # first bar 2010-01: no_bars until 2015
SHORT = 26  # 2011-03 with 5 bars: short until 2016-03
DELISTED = {29: date(2013, 3, 29), 30: date(2013, 9, 30)}  # exploration, validation
TRANSFERRED = 28  # TPEx to 2012-12-28, TWSE 31 (same code) from 2013-01-02
INDEX_ID = 90
MAKE_UP = date(2013, 6, 1)  # a Saturday session
COLLECTED = datetime(2026, 12, 14)
DT_FROM = date(2012, 6, 1)


def trading_days() -> list[date]:
    out, day = [], FIRST_DAY
    while day <= LAST_DAY:
        if (day.weekday() < 5 and (day.month, day.day) != (1, 1)) or day == MAKE_UP:
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = trading_days()


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(len(DAYS)):
        close = round(previous * (1 + 0.0005 + 0.02 * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 or i == 31 else "TPEx"


def has_bar(i: int, day: date) -> bool:
    if exchange_of(i) == "TPEx" and day < date(2007, 4, 23):
        return False  # the TPEx bars in the DB start on 2007-04-23
    if i == LATE and day < date(2010, 1, 4):
        return False
    if i == SHORT and date(2011, 3, 8) <= day <= date(2011, 3, 31):
        return False
    if i in DELISTED and day > DELISTED[i]:
        return False
    if i == TRANSFERRED and day > date(2012, 12, 28):
        return False
    if i == 31 and day < date(2013, 1, 2):
        return False
    return True


def volume_of(i: int, t: int) -> int:
    # a trend by stock: some fall, some rise over the years
    slope = ((i * 7) % 11 - 5) / 20000
    return int(2_000_000 * (1 + slope * t) * (1 + 0.3 * noise(i, t, "v"))) + 10_000 * i


def shares_of(i: int, day: date) -> int:
    return 100_000_000 + 1_000_000 * i + (5_000_000 if day >= date(2011, 7, 1) else 0)


STOCK_CODES = {**{i: "24" for i in range(1, 10)}, **{i: "25" for i in range(10, 19)},
               **{i: "01" for i in range(19, 28)}}  # fmt: skip


def member_rows() -> list[list]:
    rows = []
    for day in (date(2013, 1, 2), date(2013, 9, 2)):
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
    target.write_bytes(im.table_bytes(member_rows(), "2013-01", "2013-09"))
    return target


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=DAYS[-1])
        db.add(run)
        db.flush()
        payload = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(payload)
        db.flush()
        status = {**{i: "delisted" for i in DELISTED}, TRANSFERRED: "transferred"}
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchange_of(i),
                 "symbol": "ZX28" if i == 31 else f"ZX{i}", "name": f"虛構{i}號",
                 "instrument_type": "stock", "status": status.get(i, "active")}
                for i in (*STOCKS, 31)
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, shares, trades, values = [], [], [], []
        quarter_days = {DAYS[at] for at, _q in r14.quarter_events(DAYS)}
        for i in (*STOCKS, 31):
            prices = path(i)
            for t, day in enumerate(DAYS):
                if not has_bar(i, day):
                    continue
                open_, high, low, close = prices[t]
                volume = volume_of(i, t)
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
                source = (
                    "twse_mi_qfiis" if exchange_of(i) == "TWSE" else "tpex_daily_quotes"
                )
                shares.append(
                    {"instrument_id": i, "trading_date": day, "shares_issued": shares_of(i, day),
                     "source": source, "data_as_of": day, "raw_payload_id": payload.id,
                     "collected_at": COLLECTED}
                )  # fmt: skip
                twse = exchange_of(i) == "TWSE"
                if day >= DT_FROM:  # AN1's day trades (PR #1593 review 建議 3)
                    trades.append(
                        {"instrument_id": i, "trading_date": day, "data_as_of": day,
                         "day_trade_shares": int(volume * (0.1 + 0.08 * noise(i, t, "d"))),
                         "source": "twse_twtb4u" if twse else "tpex_intraday_stat",
                         "raw_payload_id": payload.id, "collected_at": COLLECTED}
                    )  # fmt: skip
                if day in quarter_days:  # AF1's pb on the quarter event days
                    values.append(
                        {"instrument_id": i, "trading_date": day, "data_as_of": day,
                         "pb_ratio": round(1.5 + noise(i, t, "pb"), 3),
                         "source": "twse_bwibbu_d" if twse else "tpex_pe_qry_date",
                         "raw_payload_id": payload.id, "collected_at": COLLECTED}
                    )  # fmt: skip
        for t, day in enumerate(DAYS):
            level = 7000.0 + 2 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(SharesOutstandingDaily), shares)
        db.execute(insert(DayTradeDaily), trades)
        db.execute(insert(ValuationDaily), values)
        db.commit()
    engine.dispose()
    write_members(path_.parent)
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round57") / "stock.db")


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


EXPLORATION_END = date(2013, 6, 28)
VALIDATION_SPAN = (date(2013, 7, 1), date(2013, 12, 31))
EXPLORATION_EVENTS = ["2012-12-03", "2013-01-02", "2013-02-01", "2013-03-01",
                      "2013-04-01", "2013-05-01", "2013-06-03"]  # fmt: skip
VALIDATION_EVENTS = ["2013-07-01", "2013-08-01", "2013-09-02", "2013-10-01",
                     "2013-11-01", "2013-12-02"]  # fmt: skip


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    """The exploration from 2012-12-03 to 2013-06-28 (7 event days), the
    validation 2013-07-01～2013-12-31 (6), the used from 2014-01-02."""

    segments = {
        "exploration": (None, EXPLORATION_END),
        "validation": VALIDATION_SPAN,
        "used": (date(2014, 1, 2), DAYS[-1]),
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BW1") -> int:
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
    data["hypotheses"]["BW1"]["verdict"] = ex.EXPLORATION_PASSED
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
    """範圍第 4 項: no symbol and no company name in the public files."""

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
        "round57_research", "1592", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (57, 1, 100)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.481)
    assert report["read_until"] == EXPLORATION_END.isoformat()
    row_ = report["hypotheses"]["BW1"]
    assert row_["engine"] == "events" and row_["subset_excess"]["mean"] is not None
    assert row_["window"]["first_signal"] == "2012-12-03"
    assert (row_["window"]["event_days"], row_["window"]["signal_days"]) == (7, 7)
    assert 0 < row_["invested"] <= 1 and row_["unsold_share"] is not None
    days = sum(date(2012, 12, 4) <= d <= EXPLORATION_END for d in DAYS)
    assert row_["window"]["days"] == row_["days"] == days
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 100 個" in text_ and "驗證段 t ≥ 3.481" in text_
    for key in ("literature", "BW1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BW1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BW1", "round57_research", 57, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BW1" / file).is_file(), file
    summary = (out / "BW1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["literature"]
    assert lines[3] == tool.OVERLAP_NOTE["BW1_survivor"]
    assert tool.DEGENERATE["BW1"] in summary and tool.LIMITS["BW1"] in summary
    for key in ("events", "concentration", "turnover", "industries", "unrestricted",
                "overlaps", "spearman", "delisted", "subset", "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    readme = (out / "BW1" / "README.md").read_text(encoding="utf-8")
    assert tool.OVERLAP_NOTE["private"] in readme
    assert_private(out)
    assert "| 事件日 | 母體 |" in summary
    picks = (out / "BW1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BW1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == EXPLORATION_EVENTS
    first = tables["events"][0]
    # 25 starts in 2010 (no bars), 26 has 5 bars in 2011-03 (short), the
    # transferred 28 and 31 are two: 31 has no months before 2013
    assert (first["no_bars"], first["short"], first["nonpositive"]) == (1, 1, 0)
    assert first["valued"] == first["members"] - 2 and first["names"] == 20
    assert first["industries"]["unknown"] == 20  # before the first snapshot
    assert set(first["overlap"]) == set(tool.OVERLAPS)
    assert first["overlap"]["AF1"] is None and first["af1_day"] is not None
    june = tables["events"][-1]
    assert june["signal_date"] == "2013-06-03"  # the Saturday 2013-06-01 skipped
    assert june["no_bars"] == 2  # 25 and 31
    assert june["delisted"] == 1  # 30 (29 gone in March, 28 in December)


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BW1 already in" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_481(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BW1", "round57_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.481
    assert validation["read_until"] == VALIDATION_SPAN[1].isoformat()
    tables = read_json(tmp_path / "validation" / "BW1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == VALIDATION_EVENTS
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.481（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BW1"]
    used = read_json(tmp_path / "validation" / "BW1" / "used" / "tables.json")
    assert used["events"][0]["signal_date"] == "2014-01-02"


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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BW1"], Path("m")),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c", Path("m"))):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_panel_is_adjusted_and_the_rows_read_to_the_end(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True``; the shares, the months and the member
    snapshots to the segment's last day; the bar exclusions (TPEx
    2007-04-23～2007-11-30) not read."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    end = date(2012, 9, 28)
    try:
        ctx = one_process(lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                                            end, tmp_path / "raw"))  # fmt: skip
    finally:
        pr.load_market = original
    assert calls == [True]
    for iid, months in ctx.months.items():
        assert months.first + len(months.days) - 1 <= tool.month_key(end)
    assert ctx.months[1].first == month(2007, 4)  # TWSE from its first bar
    assert ctx.months[2].first == month(2007, 12)  # TPEx after the exclusion
    assert ctx.months[LATE].first == month(2010, 1)
    assert ctx.months[SHORT].days[month(2011, 3) - ctx.months[SHORT].first] == 5
    assert ctx.groups.snapshot_days == []  # the first snapshot is 2013-01
    assert ctx.statuses[29] == "delisted" and ctx.statuses[TRANSFERRED] == "transferred"
    assert ctx.skipped == {}  # every bar has its shares row here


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
    assert "| 事件日 | 母體 |" in (out / "coverage.md").read_text(encoding="utf-8")
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    part = body["segments"]["exploration"]
    row_ = part["hypotheses"]["BW1"]
    assert set(row_["seconds"]) >= {"plan", "vt_60", "listed", "z1_order", "y2_order",
                                    "w1_order", "w2_order", "j4_order", "an1_order",
                                    "x5_order", "af1_order", "industries", "spearman",
                                    "unrestricted"}  # fmt: skip
    assert set(part["load_seconds_parts"]) == {
        "panel", "shares", "null_volumes", "months", "day_trades", "valuations", "members",
    }  # fmt: skip
    assert 0 < row_["invested"] <= 1
    assert part["checks"] == {"null_volume": 0, "zero_volume": 0, "suspended": 0,
                              "both_tpex_sources": 0, "no_shares": 0}  # fmt: skip
    q = row_["questions"]
    assert q["events"][0] == [7, "2012-12-03", "2013-06-03"]
    assert q["ask"] is True  # a small fixture: the registered counts differ
    assert q["taiex_differs"] == [] and q["data"] == {} and q["versions"] == {}
    assert q["not_events"] == []
    assert [r["signal_date"] for r in q["rows"]] == ["2013-01-02", "2013-06-03"]
    validation = body["segments"]["validation"]["hypotheses"]["BW1"]
    assert validation["questions"]["events"][0][0] == len(VALIDATION_EVENTS)
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BW1" / "tables.json")
    for key in (
        "coverage",
        "delisted",
        "overlap",
        "spearman",
        "concentration",
        "turnover",
    ):
        assert row_[key] == tables[key], key
    simulated = [
        {k: v for k, v in e.items() if k != "invested"} for e in tables["events"]
    ]
    assert row_["events"] == simulated
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段的對照" in md
    assert tool.DEGENERATE["BW1"] in md


def test_coverage_only_counts_null_and_zero_volumes_and_both_sources(copied, tmp_path):
    execute(
        copied,
        "update market_bars set volume = null where instrument_id = 3 "
        "and trading_date = '2012-06-04'",
        "update market_bars set volume = 0 where instrument_id = 5 "
        "and trading_date = '2012-06-05'",
        "insert into shares_outstanding_daily (instrument_id, trading_date, shares_issued, "
        "source, data_as_of, raw_payload_id, collected_at) values (2, '2012-06-04', 1, "
        "'tpex_daily_close_quotes', '2012-06-04', 1, '2026-12-14 00:00:00')",
        "delete from shares_outstanding_daily where instrument_id = 7 "
        "and trading_date = '2012-06-06'",
        "update market_bars set is_suspended = 1 where instrument_id = 9 "
        "and trading_date = '2012-06-07'",
    )
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    part = read_json(out / "coverage.json")["segments"]["exploration"]
    assert part["checks"] == {"null_volume": 1, "zero_volume": 1, "suspended": 1,
                              "both_tpex_sources": 1, "no_shares": 1}  # fmt: skip
    q = part["hypotheses"]["BW1"]["questions"]
    assert q["data"] == {"null_volume": 1, "zero_volume": 1, "suspended": 1,
                         "both_tpex_sources": 1}  # fmt: skip
    assert q["ask"] is True


@pytest.mark.parametrize("sql, key", [
    ("update market_bars set volume = null where instrument_id = 3 "
     "and trading_date = '2012-06-04'", "null_volume"),
    ("update market_bars set volume = 0 where instrument_id = 5 "
     "and trading_date = '2012-06-05'", "zero_volume"),
    ("update market_bars set is_suspended = 1 where instrument_id = 9 "
     "and trading_date = '2012-06-07'", "suspended"),
])  # fmt: skip
def test_each_of_the_three_row_counts_alone_asks(copied, tmp_path, sql, key):
    """決定 7686188236 第 3 點 (PR #1593 review 必修 3): each count on its own."""

    execute(copied, sql)
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    part = read_json(out / "coverage.json")["segments"]["exploration"]
    assert part["checks"][key] == 1
    q = part["hypotheses"]["BW1"]["questions"]
    assert q["data"] == {key: 1} and q["ask"] is True


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BW1"])  # fmt: skip


REFUSALS = {
    "no shares_outstanding_daily": ("drop table shares_outstanding_daily",
                                    "has no shares_outstanding_daily table"),
    **{
        f"no {column}": (
            f"alter table shares_outstanding_daily rename column {column} to {column}_x",
            f"the shares_outstanding_daily table has no {column} column",
        )
        for column in ("instrument_id", "trading_date", "shares_issued", "source")
    },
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
def test_the_shares_table_and_its_columns_refuse_every_run_before_the_bars(
    explored, tmp_path, monkeypatch, capsys, mode, case
):
    """AC-3: ``model_features.load_shares`` returns nothing without the
    table (no refusal there): the tool checks it first."""

    db, out = explored
    report = passed_report(out, tmp_path)
    sql, words = REFUSALS[case]
    if case == "no instrument_id" or case == "no trading_date":
        execute(db, "drop index if exists ix_shares_outstanding_daily_trading_date")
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


def test_load_shares_alone_does_not_refuse_a_db_without_the_table(tmp_path):
    db = tmp_path / "none.db"
    sqlite3.connect(db).close()
    panel = lib.Panel([], {}, {}, {}, {})
    assert mf.load_shares(db, panel, date(2013, 1, 1)) == {}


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
    """AC-2 段落: bars and shares after the exploration's end changed, the
    exploration's numbers are the same."""

    _db, out = explored
    base = tmp_path / "other"
    base.mkdir()
    other = copy_of(fixture_db, base)
    end = EXPLORATION_END.isoformat()
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5, volume = volume * 3 where trading_date > '{end}'",
        f"update shares_outstanding_daily set shares_issued = 7 where trading_date > '{end}'",
    )
    with pytest.MonkeyPatch.context() as m:
        compressed(m, base, other)
        assert explore(other, base / "exploration") == 0
    mine, theirs = (
        read_json(folder / "explore.json")["hypotheses"]["BW1"]
        for folder in (out, base / "exploration")
    )
    keys = ("window", "excess", "absolute_mean", "taiex_excess", "subset_excess",
            "invested", "overlaps", "spearman", "verdict")  # fmt: skip
    for key in keys:
        assert mine[key] == theirs[key], key
    tables = [read_json(folder / "BW1" / "tables.json")["events"]
              for folder in (out, base / "exploration")]  # fmt: skip
    assert tables[0] == tables[1]
    assert (out / "BW1" / "equity.csv").read_bytes() == (
        base / "exploration" / "BW1" / "equity.csv"
    ).read_bytes()
