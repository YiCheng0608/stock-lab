"""tools/research/round47_research.py: the registered BH2 (#1495).

The registered numbers (the top 20 %, no cap, 1/n, the start, the segments,
the thresholds) are asserted as written in docs/spec/evidence.md 第四十七輪：
BH2.  The editions, the rebalance days, the top 20 %, the population, the
account and the listed parts are checked on hand-made bars and rating rows
(made-up codes, bands and editions, the expected numbers worked out in the
test); the gate ("each once") and the reports run on a synthetic copy on a
compressed calendar (``compressed``): the segments and the floors are moved
into the fixture's sessions, everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import weakref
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
    ForeignHoldingsDaily,
    GovernanceEvaluation,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1495#issuecomment-1"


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
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r26 = _tool("round26_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
tool = _tool("round47_research")
NAMES = ("BH2",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44), 46)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bh2 = h["BH2"]
    assert bh2["engine"] == "events" and bh2["rule"] == "governance"
    assert bh2["top"] is None and bh2["hold"] == "next_rebalance"
    assert bh2["start"] == ("date", date(2015, 5, 4))
    assert bh2["short"] == "cash, not filled" and bh2["weight"] == "1/n"
    assert bh2["conditions"] == (("group_name", "=", "market"), ("status", "=", "rated"),
                                 ("pct_to", "<=", 20))  # fmt: skip
    assert bh2["markets"] == ("sii", "otc")


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        47,
        1,
        94,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.464
    assert round(ex.validation_min_t(94), 3) == 3.464
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "48fc3c89" and tool.DESIGN == "1495"
    assert tool.DECISION.endswith("issues/1488#issuecomment-7607488686")
    assert tool.FIRST_SIGNAL == date(2015, 5, 4)
    assert tool.MIN_LOTS == 1000.0
    assert (tool.MARKET_GROUP, tool.RATED, tool.TOP_PCT) == ("market", "rated", 20)
    assert tool.GOV_TABLE == "governance_evaluations"
    assert tool.GOV_FIELDS == ("edition", "group_name", "status", "pct_to",
                               "instrument_id", "available_date")  # fmt: skip
    assert set(tool.GOV_FIELDS) <= set(GovernanceEvaluation.__table__.columns.keys())
    for unread in ("market", "symbol", "name_in_source", "data_as_of"):
        assert unread not in tool.GOV_FIELDS
    assert tool.GROUPS == ("financial", "cap100_electronics", "cap100_non_electronics",
                           "cap50_100", "cap_under50")  # fmt: skip
    assert tool.GROUP_FROM == 5
    assert tool.CAPITAL_REDUCTION is True
    assert tool.REGISTERED_DAYS[1] == date(2015, 5, 4)
    assert (
        tool.REGISTERED_DAYS[12] == date(2026, 5, 4) and len(tool.REGISTERED_DAYS) == 12
    )
    assert tool.REGISTERED == {"exploration": (143, 148, 147, 140, 152),
                               "validation": (152, 169, 205, 174, 200, 198)}  # fmt: skip
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert tool.overlap_share is r10.overlap_share
    assert "universe" in tool.plan_bh2.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert {"load_foreign", "load_statuses"} <= set(tool.load.__code__.co_names)
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "x5_names" in tool.x5_names.__code__.co_names
    assert "r26.foreign_pct(" in inspect.getsource(tool.aj1_names)


def _swap(key: str, value):
    return {"BH2": {**tool.HYPOTHESES["BH2"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1495 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.461),
        # 第 3 點: the table and its fields, the time a row is known
        (tool, "GOV_TABLE", "governance_evaluation"),
        (tool, "GOV_FIELDS", tool.GOV_FIELDS[:-1]),
        (tool, "KNOWN_RULE", "available_date < T"),
        # the top 20 %: the four conditions, the two markets, once an edition
        (tool, "MARKET_GROUP", "financial"),
        (tool, "RATED", "excluded"),
        (tool, "TOP_PCT", 5),
        (tool, "TOP_RULE", "the TWSE list only"),
        (tool, "HYPOTHESES", _swap("conditions", (("pct_to", "<=", 35),))),
        (tool, "HYPOTHESES", _swap("markets", ("sii",))),
        (tool, "MEMBER_RULE", "by symbol"),
        # 第 2、4、5 點: the rebalance days, no cap, 1/n, the sale, the benchmark
        (tool, "REBALANCE_RULE", "every available_date moved to the next session"),
        (tool, "HYPOTHESES", _swap("top", 150)),
        (tool, "HYPOTHESES", _swap("hold", 250)),
        (tool, "ORDER", "by symbol, the first 100"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/20 each"),
        (tool, "SALE", "sold at T+1's open"),
        (tool, "BENCHMARK", "the population on the editions' days only"),
        # the tools imported: the account, the population, the loading and
        # explore_judge (explore_research), the window (round14), the
        # adjustment (round42), the statuses (round15)
        (ex, "VERSION", 3),
        (r14, "VERSION", 2),
        (r42, "VERSION", 3),
        (r15, "VERSION", 2),
        # 第 6、7 點: the start, the segments, the bar exclusions
        (tool, "FIRST_SIGNAL", date(2017, 4, 17)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2017, 4, 17)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by the edition's day"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts, held when delisted or transferred
        (tool, "GONE_RULE", "the last bar on the last session"),
        (tool, "TRANSFER_RULE", "by the rating's market"),
        (tool, "GROUP_RULE", "rated group rows only"),
        (tool, "GROUP_FROM", 7),
        (tool, "GROUPS", tool.GROUPS[:-1]),
        (tool, "DELISTED", "gone"),
        (tool, "TRANSFERRED", "moved"),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "invested": "another"}),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, 3: date(2017, 4, 18)}),
        (tool, "REGISTERED", {**tool.REGISTERED, "exploration": (143, 148, 147, 140, 153)}),
        (tool, "REGISTERED_SHARE", 0.2),
        # X5's, AJ1's and the overlap's tools (as round23_research's overlaps)
        (r26, "VERSION", 2),
        (r26, "FOREIGN_TABLE", "foreign_holding"),
        (r10, "VERSION", 2),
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
        (tool, "CUMULATIVE", 95),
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
    # X5's and AJ1's definitions
    with monkeypatch.context() as m:
        m.setitem(ex.HYPOTHESES, "X5", {**ex.HYPOTHESES["X5"], "top": 49})
        assert tool.definitions_sha256() != before
    with monkeypatch.context() as m:
        m.setitem(r26.HYPOTHESES, "AJ1", {**r26.HYPOTHESES["AJ1"], "top": 19})
        assert tool.definitions_sha256() != before
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--coverage-only",
        "--hypotheses", "--exploration-report", "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master 48fc3c89 (#1495's start): test_round46_research's
# FROZEN with round46_research 第 1 版's own.  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BH2 reads explore_research (the
# account, the loading, the population, X5), round14 (segment_window),
# round15 (load_statuses), round26 (load_foreign, foreign_pct, x5_names),
# round10 (overlap_share), round42 (reduction_adjusted) and round37
# (reduction_summary).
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
    assert unfrozen(folder, FROZEN, "round47_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round10_research", "round14_research", "round15_research",
     "round26_research", "round37_research", "round42_research"],
)  # fmt: skip
def test_the_tools_bh2_reads_are_the_ledgers(name):
    """AC-1: the hashes BH2 reads are the ones in the public ledger."""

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
    section = doc.split("**第四十七輪 BH2 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in tool.COVERAGE_NOTES[8:]:  # the others are DEGENERATE's, OVERLAP_NOTE's
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.464 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round47_research.py" in section
    assert "本輪 1 個、累計 94 個" in section


# --- hand-made bars and rating rows -----------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2016, 1, 4), 80)  # 2016-01-04 is a Monday
T = 30  # a rebalance day's index (bars from 0, more than 20 before it)


def series(iid, closes, sessions=SESSIONS, suspended=(), volume=2_000_000.0):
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


def flat(iid, close=10.0, count=80, **kw):
    return series(iid, [close] * count, **kw)


def ctx_of(items, ratings, statuses=None, exchanges=None, instruments=None,
           quote=None, sessions=SESSIONS):  # fmt: skip
    """A context of hand-made series and rating rows; every instrument TWSE
    with the symbol S<id> unless ``exchanges``／``instruments`` say."""

    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    exchanges = exchanges or {}
    symbols = {i: (exchanges.get(i, "TWSE"), f"S{i}", "") for i in series_}
    known = {i: (exchanges.get(i, "TWSE"), f"S{i}") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    return SimpleNamespace(
        panel=panel, ratings=list(ratings), statuses=statuses or {},
        instruments=known | (instruments or {}), seconds=Counter(),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def rt(edition, iid, pct=5, day=SESSIONS[10], group="market", status="rated"):
    return tool.Rating(edition, group, status, pct, iid, day)


def plan(ctx, first, last, x5=(), aj1=()):
    """BH2 on the segment ``first`` .. ``last`` (X5's and AJ1's lists given)."""

    with pytest.MonkeyPatch.context() as m:
        m.setattr(tool, "x5_names", lambda c, d, members: set(x5))
        m.setattr(tool, "aj1_names", lambda c, d, members: set(aj1))
        return tool.plan_bh2(ctx, first, last)


def test_an_edition_is_used_from_its_available_date():
    """第 3 點「最新一屆」: the edition whose available_date is T is used on
    T; the one of T+1 is not (whatever its data_as_of, not read), T uses the
    edition before."""

    ratings = [rt(1, 1, day=SESSIONS[5]), rt(2, 2, day=SESSIONS[T]),
               rt(3, 3, day=SESSIONS[T + 1])]  # fmt: skip
    assert tool.latest_edition(ratings, SESSIONS[T]) == 2
    assert tool.latest_edition(ratings, SESSIONS[T - 1]) == 1
    assert tool.latest_edition(ratings, SESSIONS[4]) is None
    ctx = ctx_of([flat(i) for i in (1, 2, 3)], ratings)
    on = plan(ctx, T, 60)  # T − 1 is the segment's first signal date
    assert on.picks == {T: [1], T + 1: [2], T + 2: [3]}
    assert [e["edition"] for e in on.rebalances] == [1, 2, 3]
    # only the rows of the edition known on T: a later edition's row of an
    # earlier day is not mixed in
    assert tool.top_ids(tool.top_rows(ratings, 2, SESSIONS[T])) == {2}


def test_the_validations_first_t_reads_the_latest_edition():
    """實作釋義「段首調倉用哪一屆」: the validation's first T is 2019-12-31
    and reads the edition of 2019-05-06, not waiting for the next one."""

    days = weekdays(date(2019, 10, 1), 160, skip={date(2020, 1, 1)})
    spec = tool.HYPOTHESES["BH2"]
    first, last = tool.segment_window(days, "validation", spec)
    assert days[first - 1] == date(2019, 12, 31)
    ratings = [rt(4, 2, day=date(2018, 5, 3)), rt(5, 1, day=date(2019, 5, 6)),
               rt(6, 3, day=date(2020, 5, 4))]  # fmt: skip
    ctx = ctx_of([flat(i, count=160, sessions=days) for i in (1, 2, 3)], ratings,
                 sessions=days)  # fmt: skip
    on = plan(ctx, first, last)
    assert on.picks[first] == [1]
    assert on.rebalances[0]["kind"] == "start" and on.rebalances[0]["edition"] == 5
    at = days.index(date(2020, 5, 4))
    assert on.picks[at + 1] == [3] and on.rebalances[1]["kind"] == "edition"
    assert on.dues[first] == at  # the old list sold at the next rebalance's close


def test_the_explorations_first_t_is_the_first_editions_day_once():
    """第 6 點, 實作釋義: the exploration's first T is 2015-05-04 (the first
    equity 2015-05-05), the first edition's day: one rebalance only; nothing
    bought before."""

    days = weekdays(date(2015, 3, 2), 120)
    first, last = tool.segment_window(days, "exploration", tool.HYPOTHESES["BH2"])
    assert (days[first - 1], days[first]) == (date(2015, 5, 4), date(2015, 5, 5))
    ratings = [rt(1, 1, day=date(2015, 5, 4))]
    ctx = ctx_of([flat(1, count=120, sessions=days)], ratings, sessions=days)
    on = plan(ctx, first, last)
    assert list(on.picks) == [first] and on.signal_days == 1
    assert on.rebalances[0]["kind"] == "start+edition"
    assert on.dues[first] == last + 1  # no next rebalance: held to the end


def test_no_rebalance_between_and_none_on_the_last_session():
    """第 4 點, 實作釋義「換屆日落在段外」: no buy between two rebalance
    days; an edition's day on the segment's last session (T+1 outside) is no
    rebalance: the list is held to the end and unsold."""

    ratings = [rt(1, 1, day=SESSIONS[10]), rt(2, 2, day=SESSIONS[60])]
    ctx = ctx_of([flat(1), flat(2)], ratings)
    first, last = T + 1, 60
    on = plan(ctx, first, last)
    assert on.picks == {first: [1]} and on.dues == {first: last + 1}
    mine, _population = tool.engines(ctx, "BH2", on, first, last)
    (position,) = mine.positions
    assert position.how == "unsold" and position.sold is None
    assert tool.fates_of(ctx, mine.positions, last)["end"] == 1
    assert mine.counts["bought"] == 1


def test_the_top_20_rows():
    """第 3、5 點: pct_to 5 and 20 in, 35 out; excluded, a group row, a NULL
    instrument and a NULL pct_to out; one instrument twice in an edition
    once; the TWSE and TPEx lists together; the rows' order does not
    matter."""

    rows = [
        rt(1, 1, 5), rt(1, 2, 20), rt(1, 3, 35), rt(1, 4, None, status="excluded"),
        rt(1, 5, 5, group="financial"), rt(1, None, 5), rt(1, 6, 5), rt(1, 6, 20),
        rt(1, 7, None),
    ]  # fmt: skip
    items = [flat(i) for i in range(1, 9)]
    exchanges = {2: "TPEx", 6: "TPEx"}
    on = plan(ctx_of(items, rows, exchanges=exchanges), T + 1, 60)
    assert on.picks[T + 1] == [1, 2, 6]
    e = on.rebalances[0]
    assert (e["top"], e["null"], e["names"], e["twse"], e["tpex"]) == (3, 1, 3, 1, 2)
    # 「不列入受評」 and no row: in the population and the benchmark only
    assert on.population[T + 1] == list(range(1, 9))
    for seed in range(5):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        again = plan(ctx_of(items, shuffled, exchanges=exchanges), T + 1, 60)
        assert again.picks == on.picks and again.population == on.population
        assert again.rebalances == on.rebalances


def test_a_transferred_company_is_out_until_the_next_edition():
    """第 3 點「對應」: the OTC instrument with a top row is transferred to
    TWSE (a new instrument, the same symbol): not in the list (not in T's
    population, not matched by its symbol) until the next edition rates the
    new instrument; counted apart.  The population is bought that day."""

    old = series(1, [10.0] * 21 + [None] * 59)
    new = series(11, [None] * 21 + [10.0] * 59)
    ratings = [rt(1, 1, day=SESSIONS[10]), rt(2, 11, day=SESSIONS[50])]
    ctx = ctx_of([old, new, flat(3)], ratings, statuses={1: "transferred"},
                 exchanges={1: "TPEx"}, instruments={11: ("TWSE", "S1")})  # fmt: skip
    on = plan(ctx, T + 1, 70)
    assert on.picks == {T + 1: [], 51: [11]}
    assert on.rebalances[0]["transfers"] == 1 and on.rebalances[1]["transfers"] == 0
    # the new instrument has 10 bars on T: not in T's population yet
    assert on.empty == 1 and on.population[T + 1] == [3]
    assert tool.transferred(ctx, 1) and not tool.transferred(ctx, 11)


def test_a_company_not_yet_transferred_is_not_counted():
    """TRANSFER_RULE (PR #1497 review): a company transferred years later
    but still trading on T, out of T's population only by its volume, is no
    transfer on T; after its last bar it is.  A ``transferred`` status
    without an instrument of its symbol on another exchange is not counted
    as transferred later."""

    old = series(1, [10.0] * 40 + [None] * 40, volume=100_000.0)  # 100 lots
    new = series(11, [None] * 40 + [10.0] * 40, volume=100_000.0)
    ratings = [rt(1, 1), rt(1, 7), rt(2, 1, day=SESSIONS[50]),
               rt(2, 7, day=SESSIONS[50])]  # fmt: skip
    ctx = ctx_of([old, new, flat(7), flat(3)], ratings,
                 statuses={1: "transferred", 7: "transferred"},
                 exchanges={1: "TPEx"}, instruments={11: ("TWSE", "S1")})  # fmt: skip
    on = plan(ctx, T + 1, 70)
    first, second = on.rebalances
    assert (first["signal_date"], second["signal_date"]) == (
        SESSIONS[T].isoformat(), SESSIONS[50].isoformat(),
    )  # fmt: skip
    assert (first["outside"], first["transfers"]) == (1, 0)  # a bar on T
    assert (second["outside"], second["transfers"]) == (1, 1)  # last bar 39
    assert not tool.moved_before(ctx, 1, SESSIONS[39])
    assert tool.moved_before(ctx, 1, SESSIONS[40])
    assert tool.transferred(ctx, 1) and not tool.transferred(ctx, 7)
    assert on.picks == {T + 1: [7], 51: [7]}
    assert first["transferred_later"] == 0 and second["transferred_later"] == 0


def test_a_name_out_of_ts_population_is_not_put_off():
    """第 5 點: a top company suspended on T, without a bar on T or below the
    volume is not listed, and not bought at T+1 nor before the next
    rebalance day."""

    items = [
        flat(1, suspended={T}),
        series(2, [10.0] * T + [None] + [10.0] * (79 - T)),
        flat(3, volume=100_000.0),  # 100 lots
        flat(4),
    ]
    ratings = [rt(1, i) for i in (1, 2, 3, 4)]
    on = plan(ctx_of(items, ratings), T + 1, 70)
    assert on.picks == {T + 1: [4]} and on.population == {T + 1: [4]}
    assert on.rebalances[0]["outside"] == 3


def quote_of(prices, locked=(), down=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(found[0], found[1], True,
                        locked_up=(instrument_id, s) in locked,
                        locked_down=(instrument_id, s) in down)  # fmt: skip

    return quote


def test_the_account_by_hand():
    """第 2、5 點: each name 1/n of T+1's cash (n the list); one not bought
    (no bar, locked up) leaves its share in cash, not replaced; an empty
    list leaves the account in cash while the population buys that day."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(0, 30)}
    del prices[(3, 1)]  # no bar at T+1
    planned = tool.Plan(picks={1: [1, 2, 3], 11: []},
                        population={1: [1, 2, 3, 4], 11: [1, 4]},
                        dues={1: 10, 11: 21})  # fmt: skip
    ctx = SimpleNamespace(quote=quote_of(prices, locked={(2, 1)}))
    mine, population = tool.engines(ctx, "BH2", planned, 1, 20)
    (only,) = mine.positions
    assert only.cost == pytest.approx(1 / 3)  # 1/n of the cash, n = 3
    assert (only.bought, only.due, only.sold, only.how) == (1, 10, 10, "close")
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert mine.equity[0] == pytest.approx(2 / 3 + only.units * 10.0)
    # after the sale at 10's close the empty list of 11 leaves the cash
    assert mine.equity[11 - 1] == pytest.approx(mine.equity[10 - 1])
    # the population: 1/4 each, names 2 and 3 not bought either
    bought = [p for p in population.positions if p.bought == 1]
    assert [(p.instrument_id, p.cost) for p in bought] == [
        (1, pytest.approx(0.25)), (4, pytest.approx(0.25)),
    ]  # fmt: skip
    second = [p for p in population.positions if p.bought == 11]
    assert len(second) == 2
    assert second[0].cost == pytest.approx(population.equity[10 - 1] / 2)


def test_the_names_not_bought_at_t_plus_1_by_hand():
    """第 7 點 (PR #1497 review): of T's list, T+1 without a bar or not
    tradable, and T+1 locked up, counted by ``plan_bh2``; T's or T+2's
    quotes do not count."""

    def quote(instrument_id, s):
        if (instrument_id, s) == (2, T + 1) or (instrument_id, s) == (5, T + 2):
            return None
        tradable = (instrument_id, s) != (1, T + 1)
        locked = (instrument_id, s) in {(3, T + 1), (4, T)}
        return pr.Quote(10.0, 10.0, tradable, locked_up=locked)

    items = [flat(i) for i in (1, 2, 3, 4, 5)]
    ctx = ctx_of(items, [rt(1, i) for i in (1, 2, 3, 4, 5)], quote=quote)
    (event,) = plan(ctx, T + 1, 70).rebalances
    assert event["names"] == 5
    assert (event["not_tradable"], event["limit_up"]) == (2, 1)
    assert tool.invested_estimate([event]) == pytest.approx(2 / 5)


def test_the_invested_share_of_a_rebalance_by_hand():
    """第 11 點 (PR #1497 review): each rebalance's invested share is the
    positions' value at T+1's close ÷ the equity; one of three names
    bought (one without a bar, one locked up) at 10, closing at 12."""

    sessions = SESSIONS[:30]
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(30)}
    prices[(1, 1)] = (10.0, 12.0)
    del prices[(3, 1)]
    ctx = ctx_of([flat(i, count=30, sessions=sessions) for i in (1, 2, 3)], [],
                 quote=quote_of(prices, locked={(2, 1)}), sessions=sessions)  # fmt: skip
    planned = tool.Plan(picks={1: [1, 2, 3]}, population={1: [1]}, dues={1: 31},
                        rebalances=[{"signal_date": sessions[0].isoformat()},
                                    {"signal_date": sessions[20].isoformat()}])  # fmt: skip
    mine, _p = tool.engines(ctx, "BH2", planned, 1, 20)
    tool.rebalance_results(ctx, planned, mine, 1, 20)
    (only,) = mine.positions
    cash = 1.0 - only.cost  # 2/3: the other two shares left in cash
    assert only.cost == pytest.approx(1 / 3)
    held = only.units * 12.0
    first, second = planned.rebalances
    assert first["invested"] == pytest.approx(held / (cash + held))
    assert first["invested"] == pytest.approx(0.375, abs=0.002)
    assert second["invested"] is None  # T+1 = 21 after the end (20)
    assert first["fates"]["end"] == 1 and sum(second["fates"].values()) == 0


def test_a_name_in_both_lists_is_sold_and_bought_again():
    """第 2 點: a name in the old and the new list is sold at T′'s close and
    bought at T′+1's open, both with their costs."""

    prices = {(1, s): (10.0, 10.0) for s in range(0, 30)}
    planned = tool.Plan(picks={1: [1], 11: [1]}, population={1: [1], 11: [1]},
                        dues={1: 10, 11: 21})  # fmt: skip
    mine, _p = tool.engines(
        SimpleNamespace(quote=quote_of(prices)), "BH2", planned, 1, 20
    )
    first, second = mine.positions
    assert (first.how, first.sold, second.bought) == ("close", 10, 11)
    assert first.proceeds < first.cost  # the round trip's costs
    assert second.cost == pytest.approx(first.proceeds)


def delayed_case():
    """Names 1 and 2 bought at 1 (T = 0), due at 10; name 1 has no bar on 10
    (sold at 11's open), name 2 none on 10 and 11 (sold at 12's open); name 3
    bought at 11 (due 20), name 4 at 21 (held to the end, 30)."""

    sessions = SESSIONS[:40]
    prices = {(i, s): (10.0, 10.0 + 0.1 * s) for i in (1, 2, 3, 4) for s in range(40)}
    for key in ((1, 10), (2, 10), (2, 11)):
        del prices[key]
    planned = tool.Plan(picks={1: [1, 2], 11: [3], 21: [4]},
                        population={1: [1], 11: [1], 21: [1]},
                        dues={1: 10, 11: 20, 21: 31})  # fmt: skip
    ctx = ctx_of([flat(i, count=40, sessions=sessions) for i in (1, 2, 3, 4)], [],
                 quote=quote_of(prices), sessions=sessions)  # fmt: skip
    return ctx, planned


def test_a_delayed_sale_by_hand():
    """第 7 點「持有中停牌與下市」: a sale put off to T′+1's open goes into
    T′+1's new list (1/n of the cash then); one sold later waits in cash for
    the next rebalance day; a session without a bar keeps the last close."""

    ctx, planned = delayed_case()
    mine, _p = tool.engines(ctx, "BH2", planned, 1, 30)
    one, two, three, four = mine.positions
    assert (one.how, one.sold, two.how, two.sold) == ("delayed", 11, "delayed", 12)
    assert three.bought == 11 and three.cost == pytest.approx(one.proceeds)
    assert four.bought == 21
    assert four.cost == pytest.approx(two.proceeds + three.proceeds)
    # session 10: names 1 and 2 marked at session 9's close (10.9)
    assert mine.equity[10 - 1] == pytest.approx((one.units + two.units) * 10.9)
    # session 15: name 2's money idle in cash beside name 3
    assert mine.equity[15 - 1] == pytest.approx(two.proceeds + three.units * 11.5)
    fates = tool.fates_of(ctx, mine.positions, 30)
    assert (fates["delayed_next"], fates["delayed_later"], fates["sold"],
            fates["end"]) == (1, 1, 1, 1)  # fmt: skip
    assert tool.fates_estimate(ctx, planned, 30) == fates


def test_a_sale_locked_down_is_put_off_alike_in_the_estimate():
    """PR #1497 review: a name locked down on its due day (10) and the next
    (11) is sold at 12's open, one locked down only on 10 at 11's open; the
    --coverage-only estimate counts them as the simulation does."""

    sessions = SESSIONS[:30]
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(30)}
    down = {(1, 10), (2, 10), (2, 11)}
    ctx = ctx_of([flat(i, count=30, sessions=sessions) for i in (1, 2, 3)], [],
                 quote=quote_of(prices, down=down), sessions=sessions)  # fmt: skip
    planned = tool.Plan(picks={1: [1, 2], 11: [3]}, population={1: [3], 11: [3]},
                        dues={1: 10, 11: 31})  # fmt: skip
    mine, _p = tool.engines(ctx, "BH2", planned, 1, 20)
    one, two, three = mine.positions
    assert (one.how, one.sold, two.how, two.sold) == ("delayed", 11, "delayed", 12)
    fates = tool.fates_of(ctx, mine.positions, 20)
    assert (fates["delayed_next"], fates["delayed_later"], fates["end"]) == (1, 1, 1)
    assert tool.fates_estimate(ctx, planned, 20) == fates


def gone_case():
    """Name 1 delisted after session 5, name 5 transferred after session 5
    (TPEx, a TWSE instrument 55 of its symbol), name 2 sold at 10, name 3
    bought at 11 and held to the end (20), name 6 suspended from 10 to the
    end (bars, no fill)."""

    sessions = SESSIONS[:30]
    prices = {(i, s): (10.0, 10.0) for i in (2, 3, 6) for s in range(30)}
    prices |= {(i, s): (10.0, 12.0) for i in (1, 5) for s in range(6)}
    for s in range(10, 30):
        del prices[(6, s)]
    items = [series(1, [12.0] * 6 + [None] * 24, sessions=sessions),
             series(5, [12.0] * 6 + [None] * 24, sessions=sessions),
             *(flat(i, count=30, sessions=sessions) for i in (2, 3, 6, 55))]  # fmt: skip
    ctx = ctx_of(items, [], statuses={1: "delisted", 5: "transferred"},
                 exchanges={5: "TPEx"}, instruments={55: ("TWSE", "S5")},
                 quote=quote_of(prices), sessions=sessions)  # fmt: skip
    planned = tool.Plan(picks={1: [1, 2, 5, 6], 11: [3]}, population={1: [2]},
                        dues={1: 10, 11: 21})  # fmt: skip
    return ctx, planned


def test_a_name_delisted_or_transferred_while_held():
    """第 7 點: delisted (or transferred) while held, marked at its last
    close to the end, unsold without a sale cost, its money never back (the
    next list buys with the account's cash only); counted apart from the
    names held to the end as usual (GONE_RULE)."""

    ctx, planned = gone_case()
    mine, _p = tool.engines(ctx, "BH2", planned, 1, 20)
    one, two, five, six, three = mine.positions
    assert (one.how, five.how, six.how) == ("unsold", "unsold", "unsold")
    assert one.proceeds is None and one.mark == 12.0
    assert three.cost == pytest.approx(two.proceeds)  # only the account's cash
    assert mine.equity[-1] == pytest.approx(
        (one.units + five.units) * 12.0 + six.units * 10.0 + three.units * 10.0
    )
    fates = tool.fates_of(ctx, mine.positions, 20)
    assert fates == {"sold": 1, "delayed_next": 0, "delayed_later": 0,
                     "unsold_due": 1, "end": 1, "gone_delisted": 1,
                     "gone_transferred": 1, "gone_other": 0}  # fmt: skip
    assert tool.fates_estimate(ctx, planned, 20) == fates


def test_the_limits_by_date():
    """#922: ±7 % to 2015-05-29 (the exploration's 2015-05-05 too), ±10 %
    from 2015-06-01 (the engine's)."""

    assert er.daily_limit(date(2015, 5, 5)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BH2"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_ratings_are_read_to_the_end(tmp_path):
    """``KNOWN_RULE``: no row available after the segment's last day is read."""

    db = tmp_path / "g.db"
    con = sqlite3.connect(db)
    con.execute("create table governance_evaluations (id integer primary key, "
                "edition int, group_name text, status text, pct_to int, "
                "instrument_id int, available_date date)")  # fmt: skip
    for k, day in enumerate(("2019-05-06", "2019-12-31", "2020-05-04")):
        con.execute("insert into governance_evaluations values (?, ?, 'market', "
                    "'rated', 5, 1, ?)", (k + 1, k + 5, day))  # fmt: skip
    con.commit()
    con.close()
    rows = tool.load_ratings(db, date(2019, 12, 31))
    assert [row.edition for row in rows] == [5, 6]


def test_the_listed_parts_by_hand():
    """第 11 點: the overlap's denominator is BH2's list; the groups from the
    5th edition (a name in two groups in each, apart as multi); the names
    later delisted or transferred by T's year; the empty days."""

    ratings = [*(rt(5, i, day=SESSIONS[10]) for i in (1, 2, 3, 4)),
               rt(5, 1, None, SESSIONS[10], "financial"),
               rt(5, 1, None, SESSIONS[10], "cap50_100"),
               rt(5, 2, 20, SESSIONS[10], "cap_under50", "excluded"),
               rt(5, 9, 5, SESSIONS[10], "cap50_100")]  # fmt: skip
    # 4 transferred later: TPEx, a TWSE instrument 44 of its symbol
    ctx = ctx_of([flat(i) for i in (1, 2, 3, 4, 9)], ratings,
                 statuses={3: "delisted", 4: "transferred"},
                 exchanges={4: "TPEx"}, instruments={44: ("TWSE", "S4")})  # fmt: skip
    on = plan(ctx, T + 1, 60, x5={1, 9}, aj1={1, 2, 3})
    e = on.rebalances[0]
    assert e["overlap"] == {"X5": 0.25, "AJ1": 0.75}
    assert e["groups"] == {"financial": 1, "cap100_electronics": 0,
                           "cap100_non_electronics": 0, "cap50_100": 1,
                           "cap_under50": 1, "multi": 1, "none": 2}  # fmt: skip
    assert (e["delisted_later"], e["transferred_later"]) == (1, 1)
    assert on.years["2016"] == Counter(rebalances=1, names=4, delisted=1, transferred=1)
    assert on.overlap == {"X5": {"2016": [0.25]}, "AJ1": {"2016": [0.75]}}
    # an empty X5 list does not count
    assert plan(ctx, T + 1, 60).rebalances[0]["overlap"] == {"X5": None, "AJ1": None}
    # before the 5th edition: no group
    early = [tool.Rating(4, r.group, r.status, r.pct_to, r.instrument_id, r.available)
             for r in ratings]  # fmt: skip
    assert plan(ctx_of([flat(1)], early), T + 1, 60).rebalances[0]["groups"] is None


def test_the_coverage_estimates_and_questions():
    """--coverage-only: the invested share without prices and the cases to
    ask about before the exploration (範圍第 4 項)."""

    rebalances = [
        {"names": 4, "not_tradable": 1, "limit_up": 0, "signal_date": "2015-05-04"},
        {"names": 0, "not_tradable": 0, "limit_up": 0, "signal_date": "2016-04-27"},
        {"names": 2, "not_tradable": 0, "limit_up": 1, "signal_date": "2017-04-17"},
    ]
    assert tool.invested_estimate(rebalances) == pytest.approx((0.75 + 0.5) / 2)
    sessions = [date(2015, 5, 4), date(2016, 4, 27), date(2017, 4, 17)]
    editions = {1: [date(2015, 5, 4)], 2: [date(2016, 4, 27)],
                3: [date(2017, 4, 15), date(2017, 4, 17)]}  # fmt: skip
    q = tool.questions("exploration", rebalances, editions, sessions, 1)
    assert q["zero_days"] == ["2016-04-27"] and q["null"] == 1
    assert q["registered_ask"] is True  # 4 vs 143, and 3 rebalances, not 5
    assert q["editions"] == {"3": {"days": ["2017-04-15", "2017-04-17"],
                                   "problems": ["more_than_one", "not_a_session",
                                                "not_registered"]}}  # fmt: skip
    near = [{"names": n, "not_tradable": 0, "limit_up": 0, "signal_date": "x"}
            for n in (143, 148, 147, 140, 152)]  # fmt: skip
    q = tool.questions("exploration", near, {}, sessions, 0)
    assert q["registered_ask"] is False and q["zero_days"] == []
    near[3]["names"] = 125  # −10.7 %
    assert tool.questions("exploration", near, {}, sessions, 0)["registered_ask"]
    assert q["registered"][0] == [143, 143, 0.0]


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.461, "前瞻觀察"), (3.463, "前瞻觀察"),
     (3.464, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_464(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 500
STOCKS = range(1, 25)
OTC = 30
DELISTED = {25: 300, 27: 400}  # the last bar's index, one in each segment
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2014, 6, 2), N_SESSIONS)


DAYS = trading_days()
START = DAYS.index(date(2015, 5, 4))
# the editions' days: the exploration's start, one in the exploration, one in
# the validation and one in the used segment
EDITION_DAYS = {1: DAYS[START], 2: DAYS[300], 3: DAYS[380], 4: DAYS[460]}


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


def rating_rows(payload: int) -> list[dict]:
    """Each edition: a made-up top 20 % (ids by the edition), the other
    bands, an excluded row, a group row and a NULL instrument."""

    out = []
    for edition, day in EDITION_DAYS.items():
        ids = [*STOCKS, *DELISTED, OTC]
        for k, i in enumerate(ids):
            pct = (5, 20, 35, 50)[(k + edition) % 4]
            out.append({"edition": edition, "group_name": "market",
                        "market": "otc" if i == OTC else "sii", "symbol": f"S{i}",
                        "instrument_id": i, "status": "rated", "pct_from": pct - 5,
                        "pct_to": pct})  # fmt: skip
        out += [
            {"edition": edition, "group_name": "market", "market": "sii", "symbol": "X1",
             "instrument_id": None, "status": "rated", "pct_from": 0, "pct_to": 5},
            {"edition": edition, "group_name": "market", "market": "sii", "symbol": "X2",
             "instrument_id": 1, "status": "excluded", "pct_from": None, "pct_to": None},
            {"edition": edition, "group_name": "financial", "market": "sii",
             "symbol": "S2", "instrument_id": 2, "status": "rated", "pct_from": 0,
             "pct_to": 5},
        ]  # fmt: skip
        for row in out[-len(ids) - 3 :]:
            row.update(eval_year=2013 + edition, published_to_pct=100, cover_date=day,
                       path_date=day, available_date=day, source="test", data_as_of=day,
                       raw_payload_id=payload, name_in_source=None,
                       collected_at=datetime(2026, 12, 11))  # fmt: skip
    return out


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, OTC]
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
                {"id": i, "exchange": "TPEx" if i == OTC else "TWSE", "symbol": f"S{i}",
                 "name": f"N{i}", "instrument_type": "stock",
                 "status": "delisted" if i in DELISTED else "active"}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, foreign = [], []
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
                foreign.append(
                    {"instrument_id": i, "trading_date": day,
                     "foreign_held_pct": round(10 + 30 * (noise(i, t, "f") + 0.5), 2),
                     "source": "tpex_insti_qfii" if i == OTC else "twse_mi_qfiis",
                     "data_as_of": day, "raw_payload_id": payload.id,
                     "collected_at": datetime(2026, 12, 11)}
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
        db.execute(insert(ForeignHoldingsDaily), foreign)
        db.execute(insert(GovernanceEvaluation), rating_rows(payload.id))
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round47") / "stock.db")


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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BH2") -> int:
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
    data["hypotheses"]["BH2"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def drop(db: Path, table: str) -> None:
    con = sqlite3.connect(db)
    con.execute(f"drop table {table}")
    con.commit()
    con.close()


TABLES = ("governance_evaluations", "foreign_holdings_daily")


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round47_research", "1495", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (47, 1, 94)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.464)
    assert report["read_until"] == DAYS[349].isoformat()
    row_ = report["hypotheses"]["BH2"]
    assert row_["engine"] == "events" and row_["rebalances"] == 2
    assert 0 < row_["invested"] <= 1  # 第 11 點: the simulation's
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 94 個" in text_ and "驗證段 t ≥ 3.464" in text_
    for key in ("summary_only", "BH2_survivor", "counter", "private"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BH2"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BH2", "round47_research", 47, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv",
                 "README.md"):  # fmt: skip
        assert (out / "BH2" / file).is_file(), file
    assert tool.OVERLAP_NOTE["private"] in (out / "BH2" / "README.md").read_text(
        encoding="utf-8"
    )
    summary = (out / "BH2" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BH2_survivor"]
    assert tool.DEGENERATE["BH2"] in summary and tool.LIMITS["BH2"] in summary
    for key in ("rebalances", "overlaps", "groups", "transfers", "years", "fates",
                "invested", "counter"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    # the public files have counts, no symbol
    for file in ("summary.md", "tables.json"):
        assert not re.search(r"\bS\d+\b", (out / "BH2" / file).read_text("utf-8")), file
    assert not re.search(r"\bS\d+\b", text_)
    picks = (out / "BH2" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BH2" / "tables.json")
    first, second = tables["rebalances"]
    assert (first["signal_date"], first["kind"], first["edition"]) == (
        "2015-05-04", "start+edition", 1,
    )  # fmt: skip
    assert (second["signal_date"], second["edition"]) == (DAYS[300].isoformat(), 2)
    assert first["null"] == 1 and tables["null"]["rows"] == 2
    assert first["tpex"] + first["twse"] == first["names"] > 0
    assert (
        sum(tables["fates"].values())
        == read_json(out / "BH2" / "tables.json")["win"]["bought"]
    )


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BH2 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


@pytest.mark.parametrize("table", TABLES)
def test_the_exploration_needs_the_tables(copied, tmp_path, monkeypatch, capsys, table):
    drop(copied, table)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


@pytest.mark.parametrize("table", TABLES)
def test_the_validation_needs_the_tables(
    explored, tmp_path, monkeypatch, capsys, table
):
    db, out = explored
    report = passed_report(out, tmp_path)
    drop(db, table)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "v").exists()
    assert not [e for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
                if e["segment"] == "validation"]  # fmt: skip


def test_coverage_only_runs_without_the_tables(copied, tmp_path):
    for table in TABLES:
        drop(copied, table)
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert read_json(out / "coverage.json")["tables"] == dict.fromkeys(TABLES, False)
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert (
        "`governance_evaluations` 沒有" in md and "`foreign_holdings_daily` 沒有" in md
    )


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


def test_the_validation_runs_once_with_3_464(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BH2", "round47_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.464
    assert validation["read_until"] == DAYS[429].isoformat()
    tables = read_json(tmp_path / "validation" / "BH2" / "tables.json")
    assert [(e["signal_date"], e["kind"], e["edition"]) for e in tables["rebalances"]] == [
        (DAYS[349].isoformat(), "start", 2), (DAYS[380].isoformat(), "edition", 3),
    ]  # fmt: skip
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.464（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BH2"]
    used = read_json(tmp_path / "validation" / "BH2" / "used" / "tables.json")
    assert [(e["kind"], e["edition"]) for e in used["rebalances"]] == [
        ("start", 3), ("edition", 4),
    ]  # fmt: skip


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
    ``capital_reduction=True`` and puts ``load_market`` back; the ratings
    available to the segment's last day; the foreign holdings, the statuses
    and the instruments."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, DAYS[300], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]
    assert {row.edition for row in ctx.ratings} == {1, 2}
    assert ctx.foreign and ctx.statuses[25] == "delisted"
    assert ctx.instruments[OTC] == ("TPEx", f"S{OTC}")
    assert ctx.tables == dict.fromkeys(TABLES, True)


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
    assert body["tables"] == dict.fromkeys(TABLES, True)
    row_ = body["segments"]["exploration"]["hypotheses"]["BH2"]
    assert set(row_["seconds"]) >= {"plan", "days", "list", "aj1_order"}
    assert 0 < row_["invested"] <= 1
    q = row_["questions"]
    assert set(q) == {"zero_days", "registered", "registered_ask", "null", "editions"}
    assert (
        q["null"] == 2 and q["registered_ask"] is True
    )  # the fixture's lists are small
    assert set(q["editions"]) == {"2"}  # DAYS[300] is not 2016-04-27
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "ratings", "foreign", "instruments",
    }  # fmt: skip
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BH2" / "tables.json")
    for key in ("years", "null", "empty", "overlap", "editions"):
        assert row_[key] == tables[key], key
    simulated = [{k: v for k, v in e.items() if k not in ("invested", "fates")}
                 for e in tables["rebalances"]]  # fmt: skip
    assert row_["rebalances"] == simulated
    assert row_["fates"] == tables["fates"]  # the estimate is the simulation's
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段第 7 點的對照" in md
    assert tool.DEGENERATE["BH2"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BH2"])  # fmt: skip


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
