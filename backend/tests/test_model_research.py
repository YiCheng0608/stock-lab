"""tools/research/model_research.py and model_features.py: AV1 and AV2 (#1297).

The registered numbers (19 features and their directions, N, K, the start,
the refit days, purge, embargo, α's formula, thresholds) are asserted as
written in docs/spec/evidence.md 第三十五輪：AV1、AV2.  The cross section,
the ridge and the target are checked on hand-made numbers (the expected
values worked out in the test, the ridge against its closed form); the gate
("each once"), the golden lists and the reports run on a synthetic copy
(2013～2018 weekdays) with the segments compressed into it: everything else
is the registered one (the training from 2014-12-26, the signals from 2017's
first session, a refit on each year's first session).
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import math
import os
import shutil
import sqlite3
import sys
import weakref
from array import array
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
    ForeignHoldingsDaily,
    IngestionRun,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    QuarterlyStatement,
    RawPayload,
    SecuritiesLendingDaily,
    SharesOutstandingDaily,
    ValuationDaily,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1297#issuecomment-1"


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
fe = sys.modules.get("feature_evidence") or _tool("feature_evidence")
im = sys.modules.get("industry_members") or _tool("industry_members")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r6 = _tool("round6_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r17 = _tool("round17_research")
r23 = _tool("round23_research")
r26 = _tool("round26_research")
mf = _tool("model_features")
tool = _tool("model_research")
NAMES = ("AV1", "AV2")


# --- the registration, as written -------------------------------------------------


def _entries() -> list[str]:
    return sorted(
        path.stem
        for path in (ROOT / "tools" / "research").glob("*_research.py")
        if "def definitions_sha256" in path.read_text(encoding="utf-8")
    )


REGISTERED = (
    ("log_size", -1), ("log_pb", -1), ("mom_240_20", 1), ("log_issues_36", -1),
    ("accruals_4q", -1), ("roa_4q", 1), ("log_ag", -1), ("reversal_720_240", -1),
    ("log_issues_12", -1), ("vol_240", -1), ("turnover_240", -1), ("debt_price", 1),
    ("sales_price", 1), ("revenue_yoy", 1), ("foreign_flow_20", 1), ("short_int", -1),
    ("sbl_sell_20", -1), ("foreign_pct", 1), ("ind_mom_120", 1),
)  # fmt: skip


def test_the_hypotheses_are_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    for name in _entries():
        if name == "model_research":
            continue
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    assert not set(h) & set(tr.HYPOTHESES)
    for name, model in (("AV1", tool.EQUAL), ("AV2", tool.RIDGE)):
        spec = h[name]
        assert (spec["engine"], spec["rule"], spec["model"]) == (
            "portfolio",
            "daily",
            model,
        )
        assert (spec["top"], spec["hold"]) == (20, 20)
        assert spec["start"] == ("date", date(2017, 1, 1))
    assert h["AV2"]["train"] == ("session", date(2014, 12, 1), 20)
    # the 19 features in the registered order and directions
    assert [(n, d) for n, d, *_ in mf.FEATURES] == list(REGISTERED)
    assert mf.WIDTH == 19 and len(set(mf.NAMES)) == 19
    assert set(mf.MEMBER_FEATURES) | {"ind_mom_120"} == set(mf.NAMES)


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        35,
        2,
        86,
    )
    assert tool.MIN_T == 2.0 and tool.VALIDATION_MIN_T == 3.440
    assert round(ex.validation_min_t(86), 3) == 3.440
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "9bf99a4e" and tool.DESIGN == "1297"
    assert "9bf99a4e2831f3fb47179044f72ee6a2e10bde21".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.HORIZON, tool.PURGE, tool.EMBARGO) == (20, 20, 20)
    assert tool.MIN_LOTS == lib.DEFAULT_MIN_LOTS == 1000.0
    assert (mf.ISSUES_LONG, mf.ISSUES_SHORT, mf.VOL_WINDOW, mf.TURNOVER_WINDOW) == (
        720, 240, 240, 240,
    )  # fmt: skip
    assert (mf.FLOW_WINDOW, mf.FLOW_SCALE, mf.SBL_WINDOW, mf.IND_WINDOW) == (
        20,
        20,
        20,
        120,
    )
    assert mf.DEBT_MISSING_CODES == ("basi", "fh", "ins")
    assert lib.REVENUE_STALE_DAYS == 80 and mf.REVENUE_MONTHS == 12
    assert (r10.MOM_FAR, r10.MOM_NEAR) == (240, 20)
    assert (r6.REVERSAL_FAR, r6.REVERSAL_RECENT) == (720, 240)
    assert "both markets in one order" in tool.ORDER and "high first" in tool.ORDER
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    # imported, not rewritten (登記段「工具」第 2 點)
    assert tool.overlap_summary is r10.overlap_summary
    assert "load_context" in mf.load.__code__.co_names
    assert "simulate" in tool.engines.__code__.co_names
    assert "universe" in mf.day_of.__code__.co_names
    for function, called in ((mf.mom_240_20, "mom_240_20"), (mf.log_pb, "pb"),
                             (mf.accruals_4q, "accruals_4q"), (mf.foreign_pct, "foreign_pct"),
                             (mf.reversal_720_240, "reversal_720_240"),
                             (mf.revenue_yoy, "revenue_yoy"), (mf.vol_240, "_prefix"),
                             (mf.roa_4q, "_ttm"), (mf.ind_mom_120, "group_members"),
                             (mf.sales_price, "_latest_revenue"),
                             (tool.other_lists, "x2_names"),
                             (tool.other_lists, "x4_names")):  # fmt: skip
        assert called in function.__code__.co_names, (function, called)
    assert "pr.ranking_key(" in inspect.getsource(tool.ranked)
    assert mf.FOREIGN_FLOW.__qualname__.startswith("_flow")


def _swap(name: str, key: str, value):
    return {**tool.HYPOTHESES, name: {**tool.HYPOTHESES[name], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1297 範圍第 2 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    feature = list(mf.FEATURES)
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.437),
        (tool, "MIN_T", 1.96),
        (tool, "ROUND_SIZE", 1),
        (tool, "CUMULATIVE", 85),
        # the models, N, K, the start
        (tool, "HYPOTHESES", _swap("AV1", "top", 19)),
        (tool, "HYPOTHESES", _swap("AV2", "hold", 10)),
        (tool, "HYPOTHESES", _swap("AV1", "start", ("date", date(2017, 1, 3)))),
        (tool, "EQUAL_SCORE", "the median"),
        (tool, "RIDGE_SCORE", "the sign of β"),
        (tool, "ORDER", "low first"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "SALE", "sold at T+20's open"),
        (tool, "TRAIN_START", ("session", date(2014, 12, 1), 21)),
        (tool, "SIGNAL_START", ("date", date(2017, 1, 4))),
        (tool, "_exclusions_sha256", lambda: "0" * 64),
        # the target, the ridge
        (tool, "HORIZON", 10),
        (tool, "TARGET_RULE", "the raw return"),
        (tool, "PURGE", 10),
        (tool, "EMBARGO", 0),
        (tool, "REFIT_RULE", "a rolling window"),
        (tool, "ESTIMATE_RULE", "with an intercept"),
        (tool, "ALPHA_RULE", "alpha = 1"),
        (tool, "DEGENERATE_FIT", "the last β"),
        (tool, "STAND_IN", "zeros"),
        # the features: list, table, formula, window, direction
        (mf, "FEATURES", tuple(feature[:-1])),
        (mf, "FEATURES", (feature[0][:1] + (1,) + feature[0][2:], *feature[1:])),
        (mf, "FEATURES", ((feature[0][0], -1, "another table", feature[0][3]), *feature[1:])),
        (mf, "FEATURES", ((*feature[0][:3], "ln(shares)"), *feature[1:])),
        (mf, "RANK_RULE", "ranks among every member"),
        (mf, "MIN_VALUED", 3),
        (mf, "STORE", "d"),
        (mf, "BAR_RULE", "market sessions"),
        (mf, "ISSUES_LONG", 750),
        (mf, "ISSUES_SHORT", 250),
        (mf, "VOL_WINDOW", 250),
        (mf, "VOL_DDOF", 0),
        (mf, "VOL_RULE", "suspended bars kept"),
        (mf, "TURNOVER_WINDOW", 250),
        (mf, "TURNOVER_RULE", "suspended bars kept"),
        (mf, "FLOW_WINDOW", 10),
        (mf, "FLOW_SCALE", 1),
        (mf, "FLOW_FIELDS", ("foreign_buy", "trust_buy")),
        (mf, "SBL_WINDOW", 10),
        (mf, "SBL_FIELD", "borrowed_sell"),
        (mf, "SBL_RULE", "no row is 0"),
        (mf, "SHORT_FIELD", "margin_balance"),
        (mf, "LOTS", 1),
        (mf, "IND_WINDOW", 60),
        (mf, "IND_RULE", "itself not counted"),
        (mf, "SHARES_SOURCES", {"TWSE": ("twse_mi_qfiis",), "TPEx": ("tpex_daily_quotes",)}),
        (mf, "SHARES_RULE", "the latest row"),
        (mf, "MARKET_VALUE", "adjusted close"),
        (mf, "QUARTER_RULE", "200 days"),
        (mf, "DEBTS", mf.DEBTS[:4]),
        (mf, "DEBT_RULE", "NULL is missing"),
        (mf, "DEBT_MISSING_CODES", ("basi", "fh", "ins", "bd")),
        (mf, "ROA_RULE", "net ÷ assets(q)"),
        (mf, "AG_RULE", "assets(q) ÷ assets(q−1)"),
        (mf, "REVENUE_MONTHS", 11),
        (mf, "REVENUE_RULE", "from the announcement"),
        (mf, "THOUSANDS", 1),
        (mf, "DELISTED_STATUSES", ("delisted",)),
        (mf, "VERSION", 2),
        (lib, "REVENUE_STALE_DAYS", 90),
        # the imported tools and functions
        (r6, "VERSION", 2),
        (r10, "VERSION", 2),
        (r10, "MOM_NEAR", 21),  # mom_240_20, in round10's own hash
        (r14, "VERSION", 2),
        (r15, "VERSION", 2),
        (r17, "VERSION", 2),
        (r23, "VERSION", 2),
        (r23, "PB_SOURCES", {"TWSE": "x", "TPEx": "y"}),
        (r26, "VERSION", 2),
        (ex, "VERSION", 3),
        (ex, "HYPOTHESES", {**ex.HYPOTHESES, "X2": {**ex.HYPOTHESES["X2"], "top": 19}}),
        (ms, "MEMBERS_SHA256", "0" * 64),
        # ind_mom_120 reads the member rules through ms.group_members
        (ms, "RETROACTIVE", "keep"),
        (ms, "REMAP_2023", {}),
        (ms, "SOURCE_EXCHANGES", ("TWSE",)),
        (mf, "IMPORTED", mf.IMPORTED[:-1]),
        (mf, "_source_sha256", lambda function: "0" * 64),
        # the listed parts and the coverage's questions
        (tool, "OVERLAP_RULE", "the union"),
        (tool, "LISTED_RULES", "the transferred too"),
        (tool, "DELISTED_STATUS", "transferred"),
        (tool, "VALUED_FLOOR", 0.4),
        (tool, "BREAK_SHARE", 0.3),
        (tool, "QUESTION_RULE", "the shares only"),
        (tool, "QUESTION_LABELS", {**tool.QUESTION_LABELS, "low": "x"}),
        # common
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "the warm-up only"),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, (module.__name__, name)
    assert tool.definitions_sha256() == before


def test_every_constant_of_the_features_is_in_the_hash():
    """model_features is not a ``*_research`` entry, so the static check of
    test_research_definitions does not read it: every upper-case constant of
    it is named in its definitions() (or is a table of functions)."""

    import ast

    source = (ROOT / "tools" / "research" / "model_features.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    constants = set()
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for sub in ast.walk(target):
                    if isinstance(sub, ast.Name) and sub.id.isupper():
                        constants.add(sub.id)
    definitions = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "definitions"
    )
    named = {n.id for n in ast.walk(definitions) if isinstance(n, ast.Name)}
    built = {"NAMES", "DIRECTIONS", "WIDTH", "HIGH", "LOW", "LOAD_FROM", "CHUNK"}
    tables = {"MEMBER_FEATURES", "FOREIGN_FLOW", "MOMENTUM_120"}
    assert constants - named - built - tables == set()
    # what the built ones come from is hashed: FEATURES (names, directions)
    assert {"FEATURES", "MIN_LOTS"} <= named


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--members",
        "--coverage-only", "--hypotheses", "--exploration-report",
        "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-4: the values on master 9bf99a4e (#1297's start).  forward_watch's F2
# row reads round10_research's hash, its P2 row round15_research's and its A1
# row round17_research's.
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


def test_every_other_research_tool_is_frozen():
    """AC-4: every research entry on master but this one is in FROZEN (an
    entry of a later round does not count, #1264 決定 7412127167)."""

    import re

    folder = ROOT / "tools" / "research"
    problems = []
    for path in sorted(folder.glob("*_research.py")):
        text = path.read_text(encoding="utf-8")
        if path.stem == "model_research" or "def definitions_sha256" not in text:
            continue
        if path.stem in FROZEN:
            continue
        match = re.search(r"^ROUND = (\d+)", text, re.MULTILINE)
        if match is None or int(match.group(1)) <= tool.ROUND:
            problems.append(path.stem)
    assert problems == []
    assert set(FROZEN) <= {p.stem for p in folder.glob("*_research.py")}


@pytest.mark.parametrize(
    "name",
    ["round6_research", "round10_research", "round14_research", "round15_research",
     "round17_research", "round23_research", "round26_research", None],
)  # fmt: skip
def test_the_tools_the_models_read_are_the_ledgers(name):
    """AC-4: the hashes AV1／AV2 and forward_watch read are the ones in the
    public ledger (explore_research's entries have no ``tool``)."""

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


# AC-4: portfolio_research.ranking_key's source on master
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
    code's own strings (PR #913 review); the registration is not changed."""

    doc = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    section = doc.split("**第三十五輪 AV1、AV2 的假設**", 1)[1].split(
        "#### 實作釋義", 1
    )[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for label in tool.QUESTION_LABELS.values():
        assert label in section, label
    assert f"`VALIDATION_MIN_T`＝{tool.VALIDATION_MIN_T:.3f}" in section
    assert "t < 3.440 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/model_research.py" in section
    assert "本輪 2 個、累計 86 個" in section


# --- the cross section (AC-3) -----------------------------------------------------


def test_the_cross_section_by_hand():
    """第 1～4 點: average ranks among the valued, 2(r − 1)/(n − 1) − 1, the
    direction, missing 0, fewer than 2 values all 0."""

    values = [3.0, None, 1.0, 2.0, 2.0]
    # ranks among the valued: 1.0 → 1, 2.0 twice → 2.5, 3.0 → 4; n = 4
    assert mf.cross_section(values, mf.HIGH) == [1.0, 0.0, -1.0, 0.0, 0.0]
    assert mf.cross_section(values, mf.LOW) == [-1.0, 0.0, 1.0, -0.0, -0.0]
    assert mf.cross_section([5.0, 1.0, 3.0], mf.HIGH) == [1.0, -1.0, 0.0]
    assert mf.cross_section([None, 7.0, None], mf.HIGH) == [0.0, 0.0, 0.0]
    assert mf.cross_section([None, None], mf.LOW) == [0.0, 0.0]
    assert mf.cross_section([4.0, 4.0], mf.HIGH) == [0.0, 0.0]  # a tie: the mean rank


def test_the_scores_and_the_tie_by_hand():
    """AV1: fsum ÷ 19 (missing 0 counts in the denominator); AV2: x·β; equal
    scores by the hash, both markets in one order."""

    row = [1.0, -1.0, 0.5] + [0.0] * 16
    assert tool.score_equal(row) == 0.5 / 19
    beta = [2.0, 1.0, -4.0] + [0.0] * 16
    assert tool.score_ridge(row, beta) == 2.0 - 1.0 - 2.0
    day = date(2017, 3, 1)
    built = mf.Day(array("i", [7, 3, 5]), array("f", [0.0] * 57))
    built.x[0] = 1.0  # member 7 ahead, 3 and 5 tied at 0
    models = SimpleNamespace(panel=SimpleNamespace(days={0: built}))
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=[day]))
    order = tool.ranked(ctx, models, "AV1", 0)
    assert [row[0] for row in order][0] == 7
    tied = sorted((3, 5), key=lambda i: pr.tie_break(day, i))
    assert [row[0] for row in order][1:] == tied


# --- the ridge (AC-2) -------------------------------------------------------------


def exact_solve(matrix, vector):
    n = len(vector)
    a = [
        [Fraction(v) for v in row] + [Fraction(vector[i])]
        for i, row in enumerate(matrix)
    ]
    for k in range(n):
        pivot = next(i for i in range(k, n) if a[i][k] != 0)
        a[k], a[pivot] = a[pivot], a[k]
        for i in range(n):
            if i != k and a[i][k] != 0:
                factor = a[i][k] / a[k][k]
                a[i] = [x - factor * y for x, y in zip(a[i], a[k])]
    return [a[i][n] / a[i][i] for i in range(n)]


def test_the_solver_against_the_exact_solution():
    matrix = [[4.0, 1.0, 0.5], [1.0, 3.0, -1.0], [0.5, -1.0, 2.0]]
    vector = [1.0, -2.0, 0.25]
    found = tool.solve(matrix, vector)
    exact = exact_solve(matrix, vector)
    assert found == pytest.approx([float(v) for v in exact], rel=1e-14)
    assert tool.solve([[1.0, 2.0], [2.0, 4.0]], [1.0, 2.0]) is None  # singular
    assert tool.solve([[0.0, 1.0], [1.0, 0.0]], [2.0, 3.0]) == [
        3.0,
        2.0,
    ]  # a pivot swap


def one_hot_samples(p: int = 19):
    """Each sample has one non-zero value (±1 or ±0.5) so XᵀX is diagonal and
    every sum is exact: the closed form is one division per coefficient."""

    rows, ys = [], []
    for k in range(4 * p):
        j = k % p
        x = [0.0] * p
        x[j] = (1.0, -0.5, 0.5, -1.0)[(k // p) % 4]
        rows.append(x)
        ys.append(((k * 7) % 9 - 4) / 4.0)
    return rows, ys


def models_of(rows_by_day: dict[int, list[list[float]]], ys_by_day, sessions):
    days = {}
    for at, rows in rows_by_day.items():
        x = array("f", [v for row in rows for v in row])
        days[at] = mf.Day(array("i", range(1, len(rows) + 1)), x)
    models = tool.Models(mf.Panel(days=days), min(days))
    models.labels = {at: list(ys) for at, ys in ys_by_day.items()}
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions))
    return ctx, models


def test_the_ridge_is_the_closed_form_digit_for_digit():
    """AV2 第 3、4 點 on a diagonal XᵀX: β̂_i = b_i ÷ a_ii, s² = Σ(y − Xβ̂)² ÷
    (n − p), α = p·s² ÷ β̂ᵀβ̂, β_i = b_i ÷ (a_ii + α), equal to the last bit."""

    p = 19
    rows, ys = one_hot_samples(p)
    sessions = [date(2016, 1, 4) + timedelta(days=k) for k in range(200)]
    # two days of samples, far enough before the refit on session 150
    ctx, models = models_of(
        {10: rows[:40], 11: rows[40:]}, {10: ys[:40], 11: ys[40:]}, sessions
    )
    fit = tool.fit_for(ctx, models, 150)
    a = [math.fsum(r[i] * r[i] for r in rows) for i in range(p)]
    b = [math.fsum(r[i] * y for r, y in zip(rows, ys)) for i in range(p)]
    ols = [b[i] / a[i] for i in range(p)]
    residual = math.fsum(
        (y - math.fsum(r[j] * ols[j] for j in range(p))) ** 2 for r, y in zip(rows, ys)
    )
    n = len(rows)
    s2 = residual / (n - p)
    alpha = p * s2 / math.fsum(v * v for v in ols)
    beta = [b[i] / (a[i] + alpha) for i in range(p)]
    assert fit.n == n == 76
    assert fit.ols == ols and fit.s2 == s2 and fit.alpha == alpha
    assert fit.beta == beta
    assert (fit.first, fit.last) == (sessions[10], sessions[11])


def test_the_ridge_against_the_exact_solution_on_a_full_matrix():
    rows = [[math.sin(k * 0.7 * (j + 1) + j) for j in range(3)] for k in range(12)]
    ys = [math.cos(k * 0.3) for k in range(12)]
    xtx = [[math.fsum(r[i] * r[j] for r in rows) for j in range(3)] for i in range(3)]
    xty = [math.fsum(r[i] * y for r, y in zip(rows, ys)) for i in range(3)]

    def residuals(beta):
        return math.fsum((y - math.fsum(r[j] * beta[j] for j in range(3))) ** 2
                         for r, y in zip(rows, ys))  # fmt: skip

    beta, parts = tool.ridge(xtx, xty, residuals, len(rows))
    ols = exact_solve(xtx, xty)
    s2 = sum((Fraction(y) - sum(Fraction(r[j]) * ols[j] for j in range(3))) ** 2
             for r, y in zip(rows, ys)) / (len(rows) - 3)  # fmt: skip
    alpha = 3 * s2 / sum(v * v for v in ols)
    shrunk = [[Fraction(v) + (alpha if i == j else 0) for j, v in enumerate(row)]
              for i, row in enumerate(xtx)]  # fmt: skip
    exact = exact_solve(shrunk, xty)
    assert parts["alpha"] == pytest.approx(float(alpha), rel=1e-12)
    assert beta == pytest.approx([float(v) for v in exact], rel=1e-12)


def test_a_fit_without_enough_samples_or_a_zero_column_has_no_beta():
    sessions = [date(2016, 1, 4) + timedelta(days=k) for k in range(200)]
    rows, ys = one_hot_samples(19)
    ctx, models = models_of({10: rows[:19]}, {10: ys[:19]}, sessions)
    assert tool.fit_for(ctx, models, 150).reason == "samples"  # n = p
    zero = [[0.0] + row[1:] for row in rows]
    ctx, models = models_of({10: zero}, {10: ys}, sessions)
    fit = tool.fit_for(ctx, models, 150)
    assert fit.beta is None and fit.reason == "singular"
    ctx, models = models_of({10: rows}, {10: [0.0] * len(rows)}, sessions)
    assert tool.fit_for(ctx, models, 150).reason == "zero_beta"


def test_the_purge_and_the_embargo_bounds():
    """AV2 第 6 點: T′ ≤ R − 41 (T′+K ≤ R − 1, then K more); the first T′ is
    the training's start; T′+K never reaches K sessions before R."""

    days = {at: mf.Day(array("i"), array("f")) for at in range(5, 120)}
    models = tool.Models(mf.Panel(days=days), 7)
    found = tool.training_days(models, 100)
    assert found[0] == 7 and found[-1] == 59 == 100 - 41
    assert all(at + tool.HORIZON <= 100 - tool.EMBARGO - 1 for at in found)
    assert 60 not in found  # R − 40: its T′+K would be R − 20
    assert tool.training_days(tool.Models(mf.Panel(days=days), None), 100) == []


def test_the_refit_is_the_years_first_session(monkeypatch):
    """AV2 第 6 點: R's scores on use R's β; the day before R the year
    before's; the refit sees nothing at or after R − 40."""

    sessions = [date(2016, 12, 26) + timedelta(days=k) for k in range(20)]
    sessions = [d for d in sessions if d.weekday() < 5]
    r = sessions.index(date(2017, 1, 2))
    assert mf.year_start(sessions, r) == r == mf.year_start(sessions, r + 3)
    assert mf.year_start(sessions, r - 1) == 0  # 2016's first in the list
    asked = []

    def fit_for(ctx, models, refit):
        asked.append(refit)
        return tool.Fit(sessions[refit], [1.0] + [0.0] * 18)

    monkeypatch.setattr(tool, "fit_for", fit_for)
    built = mf.Day(array("i", [1]), array("f", [0.0] * 19))
    models = SimpleNamespace(
        panel=SimpleNamespace(days={at: built for at in range(len(sessions))})
    )
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions))
    for at in (r - 1, r, r + 2):
        tool.ranked(ctx, models, "AV2", at)
    assert asked == [0, r, r]


# --- the target (AV2 第 2 點) -----------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def make_item(opens, closes, instrument_id=1, skip=(), suspended=()):
    """One series on the sessions 0 .. len − 1 but ``skip`` (no bar)."""

    item = lib.Series(instrument_id)
    days = weekdays(date(2016, 1, 4), len(closes))
    item.suspended.append(0)
    for s, (o, c) in enumerate(zip(opens, closes)):
        if s in skip:
            continue
        at = len(item.dates)
        item.position[days[s]] = at
        item.dates.append(days[s])
        item.session.append(s)
        for name, value in (("open", o), ("high", c), ("low", c), ("close", c)):
            getattr(item, name).append(value)
        item.volume.append(2_000_000.0)
        item.scale.append(1.0)
        item.suspended.append(item.suspended[-1] + (s in suspended))
    return item, days


def test_the_target_return_by_hand():
    """T′+1's open to T′+K's close; T′+1 not buyable: no sample; T′+K without
    a usable bar: the last usable close before it."""

    n = 30
    opens = [10.0] * n
    closes = [10.0 + 0.5 * s for s in range(n)]
    a, days = make_item(opens, closes, 1)
    b, _ = make_item(opens, closes, 2, skip={21})  # no bar on T′+K (21)
    c, _ = make_item(opens, closes, 3, suspended={2})  # T′+1 suspended
    d, _ = make_item(opens, closes, 4, skip=set(range(15, 30)))  # delisted after 14
    e, _ = make_item(opens, closes, 5, suspended={21})  # T′+K suspended
    panel = lib.Panel(days, {i.instrument_id: i for i in (a, b, c, d, e)}, {}, {}, {})
    ctx = SimpleNamespace(panel=panel)
    found = tool.target_returns(ctx, 1, [1, 2, 3, 4, 5])
    assert found == [closes[21] / 10.0 - 1, closes[20] / 10.0 - 1, None,
                     closes[14] / 10.0 - 1, closes[20] / 10.0 - 1]  # fmt: skip
    # the target: the excess over the day's mean, ranked to [−1, 1]
    models = tool.Models(
        mf.Panel(days={1: mf.Day(array("i", [1, 2, 3, 4, 5]), array("f"))}), 0
    )
    ys = tool.targets(ctx, models, 1)
    assert ys[2] is None
    valued = [v for v in found if v is not None]
    mean = math.fsum(valued) / len(valued)
    excess = [None if v is None else v - mean for v in found]
    assert ys == [None if e_ is None else r for e_, r in
                  zip(excess, mf.cross_section(excess, 1))]  # fmt: skip
    assert ys[0] == 1.0 and ys[3] == -1.0


# --- the features by hand ---------------------------------------------------------


def feature_ctx(items, raw_close=None, shares=None):
    sessions = items[0].dates
    panel = lib.Panel(sessions, {i.instrument_id: i for i in items}, {}, {}, {})
    raw = {
        i.instrument_id: (
            array("d"),
            array("d"),
            array("d", raw_close or i.close),
            array("b"),
        )
        for i in items
    }
    base = ex.Context(pr.Market(panel, raw, {}, None))
    return mf.Context(base, shares=shares or {})


def test_the_share_features_by_hand():
    n = 730
    item, _days = make_item([10.0] * n, [10.0] * n, 1)
    shares = array("d", [100.0] * n)
    shares[n - 1] = 120.0
    ctx = feature_ctx([item], raw_close=[20.0] * n, shares={1: shares})
    at = n - 1
    assert mf.log_size(ctx, item, at) == math.log(120.0 * 20.0)
    # a stock dividend of 10% in the 240 bars: g = 1.1
    ctx.dividends = {1: [(item.dates[at - 100], 0.1), (item.dates[at - 300], None)]}
    assert mf.log_issues_12(ctx, item, at) == pytest.approx(math.log(120 / (100 * 1.1)))
    assert mf.log_issues_36(ctx, item, at) == pytest.approx(math.log(120 / (100 * 1.1)))
    assert mf.log_issues_36(ctx, item, 700) is None  # fewer than 720 bars before
    shares[at - 240] = lib.NAN
    assert mf.log_issues_12(ctx, item, at) is None
    # turnover: volume ÷ shares over 240 bars; a bar without shares: missing
    assert mf.turnover_240(ctx, item, 400) == pytest.approx(2_000_000.0 / 100.0)
    shares[at - 10] = lib.NAN
    ctx.turnover_prefix.clear()  # the prefix sums are kept per load
    assert mf.turnover_240(ctx, item, at) is None
    assert mf.turnover_240(ctx, item, 238) is None  # 239 bars only
    # short interest: lots × 1,000 ÷ shares
    item.chips = {
        "short_balance": array("d", [5.0] * n),
        "sbl_sell_shares": array("d", [lib.NAN] * n),
    }
    assert mf.short_int(ctx, item, 10) == 5.0 * 1000 / 100.0
    item.chips["short_balance"][10] = lib.NAN
    assert mf.short_int(ctx, item, 10) is None
    # sbl: only the bars with a row; none: missing
    assert mf.sbl_sell_20(ctx, item, 30) is None
    item.chips["sbl_sell_shares"][25] = 1000.0
    item.chips["sbl_sell_shares"][30] = 3000.0
    assert mf.sbl_sell_20(ctx, item, 30) == 4000.0 / 4_000_000.0
    assert mf.sbl_sell_20(ctx, item, 18) is None  # fewer than 20 bars


def test_the_volatility_is_v1s_rule_on_240_returns():
    n = 300
    closes = [10.0 * (1 + 0.01 * math.sin(k)) for k in range(n)]
    item, _ = make_item(closes, closes, 1)
    ctx = feature_ctx([item])
    at = 260
    returns = [closes[k] / closes[k - 1] - 1 for k in range(at - 239, at + 1)]
    assert mf.vol_240(ctx, item, at) == pytest.approx(
        lib.statistics.stdev(returns), rel=1e-9
    )
    assert mf.vol_240(ctx, item, 239) is None
    suspended, _ = make_item(closes, closes, 2, suspended={100})
    assert mf.vol_240(feature_ctx([suspended]), suspended, at) is None


def statement(
    period_end, announced, net, assets, debts=(1.0, None, 2.0, None, 3.0), industry="ci"
):
    return mf.Statement(announced, period_end, industry, net, assets, debts)


def test_the_statement_features_by_hand():
    item, days = make_item([10.0] * 40, [10.0] * 40, 1)
    shares = array("d", [1000.0] * 40)
    ctx = feature_ctx([item], raw_close=[50.0] * 40, shares={1: shares})
    day = days[30]
    q, back, q4 = date(2016, 3, 31), date(2015, 3, 31), date(2015, 12, 31)
    ctx.extras = {1: [statement(back, day - timedelta(400), 10.0, 100.0),
                      statement(q4, day - timedelta(60), 50.0, 120.0),
                      statement(q, day, 20.0, 140.0)]}  # fmt: skip
    # TTM = 20 + 50 − 10 = 60; mean assets (140 + 100) ÷ 2 = 120
    assert mf.roa_4q(ctx, item, 30) == 60.0 / 120.0
    assert mf.log_ag(ctx, item, 30) == math.log(140.0 / 100.0)
    assert mf.debt_price(ctx, item, 30) == 6.0 * 1000 / (1000.0 * 50.0)
    assert mf.roa_4q(ctx, item, 29) is None  # q not known yet: q − 4 of the Q4 missing
    ctx.extras[1][2] = statement(q, day, 20.0, 140.0, industry="basi")
    ctx.cache.clear()
    assert mf.debt_price(ctx, item, 30) is None
    ctx.extras[1][2] = statement(q, day, 20.0, 140.0, industry="bd")
    ctx.cache.clear()
    assert mf.debt_price(ctx, item, 30) == 6.0 * 1000 / (1000.0 * 50.0)


def test_the_sales_price_needs_12_months_and_80_days():
    """12 months back from the latest known month, all present; the latest
    month within REVENUE_STALE_DAYS of T; revenue in thousands."""

    item, days = make_item([10.0] * 60, [10.0] * 60, 1)
    ctx = feature_ctx(
        [item], raw_close=[10.0] * 60, shares={1: array("d", [100.0] * 60)}
    )
    # (announced, month, revenue, prior): 2015-01 … 2015-12, out on the 10th after
    item.revenues = [
        (date(2015 + (m == 12), m % 12 + 1, 10), date(2015, m, 1), 2.0, 1.0)
        for m in range(1, 13)
    ]
    at = days.index(date(2016, 1, 18))  # 2015-12 known, 48 days after its first
    assert mf.sales_price(ctx, item, at) == 12 * 2.0 * 1000 / (100.0 * 10.0)
    assert mf.sales_price(ctx, item, days.index(date(2016, 1, 8))) is None  # 11 months
    stale = days.index(date(2016, 2, 22))  # 83 days after 2015-12-01
    assert mf.sales_price(ctx, item, stale) is None
    item.revenues = [row for row in item.revenues if row[1] != date(2015, 6, 1)]
    assert mf.sales_price(ctx, item, at) is None  # a month missing


def test_ind_mom_120_by_hand(monkeypatch):
    n = 130
    items = []
    for i, step in ((1, 0.01), (2, 0.02), (3, 0.03), (4, 0.0)):
        closes = [10.0 * (1 + step * k / 120) for k in range(n)]
        item, days = make_item(closes, closes, i)
        items.append(item)
    ctx = feature_ctx(items)
    ctx.groups = SimpleNamespace()
    groups = {"g1": {1, 2, 9}, "g2": {3, 2}}  # 2 in two groups: the first id (g1)
    monkeypatch.setattr(ms, "group_members", lambda g, day: (groups, set(), set()))
    members = [(item, 125) for item in items]
    found = mf.ind_mom_120(ctx, days[125], members)
    m = [fe._momentum(120)(item, 125) for item in items]
    assert found[0] == found[1] == math.fsum([m[0], m[1]]) / 2
    assert found[2] == m[2]
    assert found[3] is None  # no industry


# --- the synthetic copy -----------------------------------------------------------

FIRST = date(2013, 1, 1)
LAST = date(2018, 12, 31)
STOCKS = range(1, 25)
DELISTED = {25: date(2017, 6, 30), 26: date(2018, 3, 30)}
INDEX_ID = 90


def trading_days() -> list[date]:
    out, day = [], FIRST
    while day <= LAST:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 else "TPEx"


def path(i: int, n: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 30.0 + i
    for t in range(n):
        drift = (i - 12) * 0.0001 + 0.01 * noise(i, t // 60, "m")
        close = round(previous * (1 + drift + 0.003 * (i % 5 + 1) * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.003 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def bar_days(i: int) -> list[date]:
    days = trading_days()
    end = DELISTED.get(i)
    return [d for d in days if end is None or d <= end]


def deadline(period_end: date) -> date:
    return {3: date(period_end.year, 5, 15), 6: date(period_end.year, 8, 14),
            9: date(period_end.year, 11, 14),
            12: date(period_end.year + 1, 3, 31)}[period_end.month]  # fmt: skip


def quarters() -> list[date]:
    out = []
    for year in range(2012, 2019):
        for month, day in ((3, 31), (6, 30), (9, 30), (12, 31)):
            out.append(date(year, month, day))
    return out


def member_rows() -> list[list]:
    day = trading_days()[0].isoformat()
    out = []
    for code, ids in (("24", range(1, 9)), ("25", range(9, 17)), ("26", range(17, 25))):
        label = im.GROUP_LABELS["TWSE"][code]
        out += [[day, "TWSE", code, "", label, im.group_id(label), f"S{i}", f"N{i}",
                 im.retroactive("TWSE", code, day)] for i in ids]  # fmt: skip
    return sorted(out)


def write_members(folder: Path) -> Path:
    target = folder.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(member_rows(), "2013-01", "2013-01"))
    return target


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED]
    now = datetime(2019, 1, 1)
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        payload = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(payload)
        db.flush()
        raw = payload.id
        db.execute(
            insert(Instrument),
            [{"id": i, "exchange": exchange_of(i), "symbol": f"S{i}", "name": f"N{i}",
              "instrument_type": "stock",
              "status": "delisted" if i in DELISTED else "active"} for i in ids]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, chips, shares, values, foreign, lending = [], [], [], [], [], []
        for i in ids:
            own = bar_days(i)
            prices = path(i, len(own))
            twse = exchange_of(i) == "TWSE"
            for t, day in enumerate(own):
                open_, high, low, close = prices[t]
                volume = 2_000_000 + 20_000 * i + 7_000 * (t % 11)
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
                chips.append(
                    {"instrument_id": i, "trading_date": day,
                     "foreign_buy": round(200_000 * noise(i, t, "f")),
                     "short_balance": None if i == 4 else 100 + 10 * i + t % 13,
                     "source": "test"}
                )  # fmt: skip
                # issues 36 and 12 months apart: one jump per year, sizes by name
                count = (
                    50_000_000
                    + 2_000_000 * i
                    + sum(100_000 * ((i * (k + 3)) % 7) for k in range(t // 250))
                )
                shares.append(
                    {"instrument_id": i, "trading_date": day, "shares_issued": count,
                     "source": "twse_mi_qfiis" if twse else "tpex_daily_quotes",
                     "data_as_of": day, "raw_payload_id": raw, "collected_at": now}
                )  # fmt: skip
                values.append(
                    {"instrument_id": i, "trading_date": day, "data_as_of": day,
                     "pb_ratio": -1.0 if i == 7 else round(0.8 + 0.1 * i + noise(i, t, "pb"), 3),
                     "source": r23.PB_SOURCES[exchange_of(i)], "raw_payload_id": raw,
                     "collected_at": now}
                )  # fmt: skip
                foreign.append(
                    {"instrument_id": i, "trading_date": day,
                     "foreign_held_pct": round(5 + i + 3 * noise(i, t, "fp"), 2),
                     "source": r26.FOREIGN_SOURCES[exchange_of(i)], "data_as_of": day,
                     "raw_payload_id": raw, "collected_at": now}
                )  # fmt: skip
                if t % 3 == 0:
                    lending.append(
                        {"instrument_id": i, "trading_date": day,
                         "sbl_sell_shares": 1000 * ((i * 7) % 11 + 1) + 500 * (t % 7), "source": "test",
                         "data_as_of": day, "raw_payload_id": raw, "collected_at": now}
                    )  # fmt: skip
        # TPEx 2 also has the other TPEx source on its first days: not used
        shares += [{**row, "source": "tpex_daily_close_quotes", "shares_issued": 1}
                   for row in shares[:0]]  # fmt: skip
        for t, day in enumerate(days):
            level = round(9000.0 * (1 + 0.004 * math.sin(t * 0.7)) + 2 * t, 2)
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(ChipSnapshot), chips)
        db.execute(insert(SharesOutstandingDaily), shares)
        db.execute(insert(ValuationDaily), values)
        db.execute(insert(ForeignHoldingsDaily), foreign)
        db.execute(insert(SecuritiesLendingDaily), lending)
        statements, revenues = [], []
        for i in ids:
            end = DELISTED.get(i, LAST)
            for q, period_end in enumerate(quarters()):
                announced = deadline(period_end)
                if announced > end:
                    continue
                ytd = period_end.month // 3
                statements.append(
                    {"instrument_id": i, "period_end": period_end,
                     "fiscal_period": f"{period_end.year}Q{ytd}",
                     "announcement_date": announced, "source": r23.STATEMENT_SOURCE,
                     "raw_payload_id": raw, "data_as_of": announced, "collected_at": now,
                     "data_json": {"industry_code": "basi" if i == 6 else "ci"},
                     "total_assets": 1e7 * (1 + 0.03 * i) * (1 + 0.01 * q * (i % 4)),
                     "operating_income_ytd": 1e5 * (i % 7 + 1) * ytd,
                     "cfo_ytd": 1e5 * (i % 5 + 1) * ytd * (1 + noise(i, q, "c")),
                     "net_income_ytd": 8e4 * (i % 6 + 1) * ytd * (1 + noise(i, q, "n")),
                     "short_term_borrowings": 1e5 * i, "short_term_bills_payable": None,
                     "long_term_current_portion": 5e4 * (i % 3),
                     "bonds_payable_noncurrent": None, "long_term_borrowings": 2e5 * (i % 4)}
                )  # fmt: skip
            if i == 25:  # a later delisted company without monthly revenues
                continue
            for k in range(0, 84):
                month = date(2012 + k // 12, k % 12 + 1, 1)
                announced = date(
                    month.year + (month.month == 12), month.month % 12 + 1, 10
                )
                if announced > end:
                    continue
                revenues.append(
                    {"instrument_id": i, "revenue_month": month, "announcement_date": announced,
                     "source": "mops_t21sc03", "raw_payload_id": raw, "data_as_of": "test",
                     "collected_at": now,
                     "revenue": 1e5 * (1 + 0.02 * i) * (1 + 0.01 * k + 0.2 * noise(i, k, "r")),
                     "prior_year_revenue": 1e5 * (1 + 0.02 * i) * (1 + 0.01 * (k - 12))}
                )  # fmt: skip
        db.execute(insert(QuarterlyStatement), statements)
        db.execute(insert(MonthlyRevenue), revenues)
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("model")
    write_members(folder)
    return build(folder / "stock.db")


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


END = date(2017, 12, 29)  # the compressed exploration's last session
COMPRESSED = {
    "exploration": (None, END),
    "validation": (date(2018, 1, 2), date(2018, 6, 29)),
    "used": (date(2018, 7, 2), date(2018, 12, 31)),
}


@pytest.fixture(scope="module")
def loaded(fixture_db, tmp_path_factory):
    raw = tmp_path_factory.mktemp("raw")
    members = ms.members_path(fixture_db)
    saved = tool.SEGMENTS
    tool.SEGMENTS = COMPRESSED
    try:
        ctx = one_process(
            lambda: tool.load(fixture_db, members, tool.LOAD_FROM, END, raw)
        )
        last = tool.last_signal(ctx.panel.sessions, "exploration")
        models = tool.prepare(ctx, last)
    finally:
        tool.SEGMENTS = saved
    return ctx, models


def test_the_panel_reads_every_table_to_the_end_only(fixture_db, tmp_path):
    members = ms.members_path(fixture_db)
    ctx = one_process(
        lambda: tool.load(fixture_db, members, tool.LOAD_FROM, END, tmp_path)
    )
    assert set(ctx.load_seconds) == {"panel", "lending", "shares", "foreign",
                                     "statements", "members"}  # fmt: skip
    assert ctx.panel.sessions[-1] == END
    assert ctx.base.announcements == []  # no feature reads the MOPS list
    item = ctx.panel.series[1]
    assert item.dates[-1] == END and len(ctx.shares[1]) == len(item.dates)
    assert all(row.announced <= END for rows in ctx.extras.values() for row in rows)
    assert ctx.statuses[25] == "delisted"
    # the shares of the instrument's own exchange source
    assert ctx.shares[2][0] == 50_000_000 + 4_000_000
    sold = ctx.panel.series[3].chips["sbl_sell_shares"]
    assert sold[0] == 11000 and sold[1] != sold[1]  # no row is NaN, not 0
    with pytest.raises(ValueError):
        tool.load(fixture_db, members, date(2000, 1, 1), END, tmp_path)


def test_the_panel_starts_at_the_training_and_covers_every_signal(loaded):
    ctx, models = loaded
    sessions = ctx.panel.sessions
    days = sorted(models.panel.days)
    assert sessions[days[0]] == date(2014, 12, 26)  # 2014-12-01's 20th weekday
    assert sessions[days[-1]] == date(2017, 12, 28)  # the last signal date
    assert models.train_first == days[0]
    assert ctx.shares == {} and ctx.statements == {}  # let go after the build
    every = sum(len(day.ids) for day in models.panel.days.values())
    coverage = models.panel.coverage
    assert sum(row["members"] for row in coverage.values()) == every
    assert sum(row["gone"] for row in coverage.values()) > 0
    valued = tool.valued_summary(coverage)
    # 2017: every feature has values; revenue of 25 (later delisted) never
    for name in mf.NAMES:
        assert valued["2017"]["shares"][name]["all"] > 0.5, name
    assert valued["2016"]["shares"]["sales_price"]["gone"] < 1.0
    assert valued["2017"]["shares"]["short_int"]["all"] < 1.0  # 4 is not a margin name
    assert valued["2017"]["shares"]["log_pb"]["all"] < 1.0  # 7's pb ≤ 0
    assert valued["2017"]["shares"]["debt_price"]["all"] < 1.0  # 6 is a bank


def test_a_day_reads_its_own_cross_section_only(
    fixture_db, loaded, tmp_path, monkeypatch
):
    """AC-3: the values of every other day changed, T's ranks and order stay
    (a fresh load: the module's let go of the features' inputs)."""

    _ctx, models = loaded
    members = ms.members_path(fixture_db)
    ctx = one_process(
        lambda: tool.load(fixture_db, members, tool.LOAD_FROM, END, tmp_path)
    )
    at = sorted(models.panel.days)[400]
    day = ctx.panel.sessions[at]
    before = models.panel.days[at]
    real = mf.raw_values

    def garbage(ctx_, day_, members):
        out = real(ctx_, day_, members)
        if day_ != day:
            return {
                k: [None if v is None else -v * 7.0 + 1 for v in vs]
                for k, vs in out.items()
            }
        return out

    alone = mf.build(ctx, at, at).days[at]
    assert list(alone.ids) == list(before.ids) and alone.x == before.x
    monkeypatch.setattr(mf, "raw_values", garbage)
    again = mf.build(ctx, at - 1, at + 1).days[at]
    assert list(again.ids) == list(before.ids) and again.x == before.x
    order = tool.ranked(ctx, models, "AV1", at)
    models.panel.days[at] = again
    assert tool.ranked(ctx, models, "AV1", at) == order
    models.panel.days[at] = before


def test_the_features_do_not_read_after_t(fixture_db, tmp_path):
    """The copy loaded to a later end with every bar after T changed gives
    the same values on T (the panel's prices on the end's basis: no action in
    the copy)."""

    members = ms.members_path(fixture_db)
    at_day = date(2016, 6, 30)
    first = one_process(
        lambda: tool.load(fixture_db, members, tool.LOAD_FROM, at_day, tmp_path)
    )
    later = one_process(
        lambda: tool.load(fixture_db, members, tool.LOAD_FROM, END, tmp_path)
    )
    for item in later.panel.series.values():
        for k, d in enumerate(item.dates):
            if d > at_day:
                item.close[k] *= 3.0
                item.volume[k] *= 5.0
    at = first.panel.sessions.index(at_day)
    a, _, _ = mf.day_of(first, at)
    b, _, _ = mf.day_of(later, later.panel.sessions.index(at_day))
    assert list(a.ids) == list(b.ids) and a.x == b.x


def picks_digest(planned) -> str:
    text = json.dumps({str(k): v for k, v in sorted(planned.picks.items())})
    return hashlib.sha256(text.encode()).hexdigest()


GOLDEN = {
    "AV1": "4f4002c62817aa182ab6c0d5ac240a4db37c184d8a16dd856c02a0df0d2caa45",
    "AV2": "553984f9ad0b4e45c461455d38302b85b15f03b1b5e82fbfa01c353e2cb9ce41",
}


def test_the_golden_lists(loaded, monkeypatch):
    """AC-4: AV1's and AV2's first 20 of every signal date of the compressed
    exploration on the synthetic copy."""

    ctx, models = loaded
    monkeypatch.setattr(tool, "SEGMENTS", COMPRESSED)
    found = {}
    for name in NAMES:
        first, last = tool.segment_window(
            ctx.panel.sessions, "exploration", tool.HYPOTHESES[name]
        )
        assert ctx.panel.sessions[first - 1] == date(2017, 1, 2)  # 2017's first session
        planned = tool.plan(ctx, models, name, first, last)
        assert min(planned.picks) == first  # nothing before the start
        assert all(len(names) == 20 for names in planned.picks.values())
        found[name] = picks_digest(planned)
    assert found == GOLDEN
    fits = tool.fit_rows(models)
    assert [row["refit"] for row in fits] == ["2017-01-02"]
    assert fits[0]["beta"] is not None and fits[0]["alpha"] > 0
    assert fits[0]["first"] == "2014-12-26"
    last_t = ctx.panel.sessions[ctx.panel.sessions.index(date(2017, 1, 2)) - 41]
    assert fits[0]["last"] == last_t.isoformat()


def test_the_overlap_with_h2_by_hand(loaded, monkeypatch):
    """另列: |list ∩ H2's first 20| ÷ the list's names; a day without H2's
    list not counted."""

    ctx, models = loaded
    sessions = ctx.panel.sessions
    at = sessions.index(date(2017, 3, 1))
    order = tool.ranked(ctx, models, "AV1", at)
    mine = [row[0] for row in order[:20]]
    models.others[at] = (set(mine[:5]) | {999}, set())
    models.others[at + 1] = (set(), set())
    planned = tool.plan(ctx, models, "AV1", at + 1, at + 2)
    assert planned.overlap["AV1_H2"] == {"2017": [5 / 20]}
    assert planned.overlap["AV1_X4"] == {}
    del models.others[at], models.others[at + 1]


# --- the gate, the reports (the compressed calendar) -------------------------------


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    monkeypatch.setattr(tool, "SEGMENTS", COMPRESSED)
    floors = {"exploration": 100, "validation": 50}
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
    write_members(folder)
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(
    db: Path, out: Path, *extra: str, hypotheses: str | None = "AV1,AV2"
) -> int:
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
    compressed(monkeypatch, tmp_path, db)
    return db


@pytest.fixture(scope="module")
def explored_once(fixture_db, tmp_path_factory):
    """One exploration of the copy (both models), shared by the gate tests."""

    tmp_path = tmp_path_factory.mktemp("explored")
    db = copy_of(fixture_db, tmp_path)
    with pytest.MonkeyPatch.context() as m:
        compressed(m, tmp_path, db)
        out = tmp_path / "exploration"
        assert explore(db, out) == 0
    return db, out


@pytest.fixture
def explored(explored_once, tmp_path, monkeypatch):
    db0, out = explored_once
    folder = tmp_path / "run"
    shutil.copytree(db0.parent, folder)
    db = folder / "stock.db"
    compressed(monkeypatch, tmp_path, db)
    return db, out


def passed_report(out: Path, tmp_path: Path, names=NAMES) -> Path:
    data = read_json(out / "explore.json")
    for name in NAMES:
        passed = ex.EXPLORATION_PASSED if name in names else ex.EXPLORATION_FAILED
        data["hypotheses"][name]["verdict"] = passed
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "model_research", "1297", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (35, 2, 86)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.44)
    assert report["read_until"] == END.isoformat()
    for name in NAMES:
        row = report["hypotheses"][name]
        assert row["engine"] == "portfolio" and row["days"] > 200
        assert row["overlap_h2"]["days"] > 0 and "overlap_x4" in row
        assert row["delisted"]["names"] > 0
        assert row["verdict"] in (ex.EXPLORATION_PASSED, ex.EXPLORATION_FAILED)
        for file in (
            "summary.md",
            "tables.json",
            "equity.csv",
            "picks.csv",
            "trades.csv",
        ):
            assert (out / name / file).is_file(), file
    assert (out / "AV2" / "betas.csv").is_file()
    tables = read_json(out / "AV2" / "tables.json")
    assert tables["fits"][0]["refit"] == "2017-01-02" and tables["fits"][0]["n"] > 1000
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 2 個、累計 86 個" in text_ and "驗證段 t ≥ 3.44" in text_
    lines = text_.splitlines()
    assert lines[4] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[5] == tool.OVERLAP_NOTE["survivor"]
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [(e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
            for e in entries] == [("AV1", "model_research", 35, "exploration", 1),
                                  ("AV2", "model_research", 35, "exploration", 1)]  # fmt: skip
    summary = (out / "AV2" / "summary.md").read_text(encoding="utf-8")
    assert tool.DEGENERATE["AV2"] in summary and tool.LIMITS["AV2"] in summary
    for key in ("H2", "X4", "delisted", "fits", "valued"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "AV1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == "signal_date,rank,exchange,symbol,score,tie"
    assert picks[1].startswith("2017-01-02,1,")


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again", hypotheses="AV2") == 2
    assert any("AV2 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AV1,AU1") == 2
    assert any("AU1 not registered" in line for line in refused(capsys))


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
    data["design"] = "1294"
    for name in NAMES:
        data["hypotheses"][name]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_440(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AV1", "model_research", "finished"),
                       ("AV2", "model_research", "finished")]  # fmt: skip
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == list(NAMES)
    assert validation["min_t"] == 3.44
    tables = read_json(tmp_path / "validation" / "AV2" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    # the first signal date is the session before 2018-01-02: 2018-01-01 in the
    # weekday calendar, so 2018's refit only
    assert [f["refit"] for f in tables["fits"]] == ["2018-01-01"]
    assert validation["read_until"] == "2018-06-29"
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.44（沒有 t 下限）" in text_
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

    def spy(db, members, start, end, raw_dir):
        alive = [ref() is not None for _s, _e, ref, _a in loads]
        ctx = real_load(db, members, start, end, raw_dir)
        loads.append((start, end, weakref.ref(ctx.panel), alive))
        return ctx

    monkeypatch.setattr(ex, "explore_judge", judge)
    monkeypatch.setattr(tool, "load", spy)
    report = passed_report(out, tmp_path, names=("AV1",))
    assert validate(db, tmp_path / "validation", report) == 0
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, date(2018, 6, 29)),
        (tool.LOAD_FROM, date(2018, 12, 31)),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AV1"]
    assert list(validation["used"]) == ["AV1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AV1" / "used" / file).is_file(), file


def test_coverage_only_computes_no_return(copied, tmp_path, monkeypatch):
    def no_price(*args, **kwargs):
        raise AssertionError("a return was computed")

    monkeypatch.setattr(tool, "target_returns", no_price)
    monkeypatch.setattr(pr, "simulate", no_price)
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
    assert sorted(body["valued"]) == ["2014", "2015", "2016", "2017"]
    row = body["valued"]["2017"]
    assert row["gone"] > 0 and set(row["shares"]) == set(mf.NAMES)
    assert row["shares"]["sales_price"]["gone"] < row["shares"]["sales_price"]["others"]
    fits = body["hypotheses"]["AV2"]["fits"]
    assert [f["refit"] for f in fits] == ["2017-01-02"] and fits[0]["n"] > 1000
    assert (
        fits[0]["alpha"] is None and fits[0]["s2"] is None
    )  # the stand-in's: not listed
    assert {"plan", "refits", "x2_order", "x4_order"} <= set(
        body["hypotheses"]["AV2"]["seconds"]
    )
    assert set(body["peaks"]) == {"load", "panel", "AV1", "AV2"}
    assert set(body["feature_seconds"]) >= set(mf.NAMES)
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert body["questions"]["fit"] == []
    assert "2014 sbl_sell_20" not in body["questions"]["low"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert md.splitlines()[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert md.splitlines()[3] == tool.OVERLAP_NOTE["survivor"]
    assert "## 每個特徵依年在母體內的有值比例" in md and "峰值記憶體" in md
    assert "## 探索段前先提問的三種情況" in md and "本輪 2 個、累計 86 個" in md
    assert "t < 3.44 判「前瞻觀察」，沒有 t 下限" in md
    for name in NAMES:
        assert tool.DEGENERATE[name] in md


def test_the_questions_before_the_exploration():
    def valued(shares):
        return {year: {"shares": {name: {"all": share} for name in mf.NAMES}}
                for year, share in shares.items()}  # fmt: skip

    found = tool.questions(valued({"2015": 0.9, "2016": 0.4, "2017": 0.9}), [])
    assert found["low"] == [f"2016 {name}" for name in mf.NAMES]
    assert found["break"] == [f"2016 {name}" for name in mf.NAMES]
    found = tool.questions(valued({"2015": 0.9, "2016": 0.5, "2017": 0.9}), [])
    assert found == {"low": [], "break": [], "fit": []}  # 0.5 is not below
    found = tool.questions(valued({"2015": 0.2, "2016": 0.9}),
                           [{"refit": "2017-01-03", "reason": "singular", "beta": None}])  # fmt: skip
    assert "2015 log_size" in found["low"] and "2015 log_size" in found["break"]
    assert found["fit"] == ["2017-01-03 singular"]


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AV1"])  # fmt: skip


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
