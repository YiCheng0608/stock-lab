"""tools/research/round34_research.py: the registered AU1 (#1294).

AU1 is AB2 (``round20_research``) with only its input changed, so the plan
is AB2's own and the test checks it is: on one synthetic copy AU1's lists are
AB2's, day by day.  The registered numbers (N, K, start, thresholds) are
asserted as written in docs/spec/evidence.md 第三十四輪：AU1.  The window, the
order and the account are checked on hand-made series (the expected numbers
worked out in the test); the gate ("each once") and the reports run on the
synthetic copy on a compressed calendar (``compressed``): the segments and
the floors are moved into the fixture's 700 sessions, everything else is the
registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import math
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

from app.models import Base, Event, IngestionRun, Instrument, MarketBar, RawPayload

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1294#issuecomment-1"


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
im = sys.modules.get("industry_members") or _tool("industry_members")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r7 = _tool("round7_research")
r10 = _tool("round10_research")
r15 = _tool("round15_research")
r20 = _tool("round20_research")
tool = _tool("round34_research")
NAMES = ("AU1",)
OTC = date(2007, 12, 3)


# --- the registration, as written -------------------------------------------------


def _entries() -> list[str]:
    return sorted(
        path.stem
        for path in (ROOT / "tools" / "research").glob("*_research.py")
        if "def definitions_sha256" in path.read_text(encoding="utf-8")
    )


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    for name in _entries():
        if name == "round34_research":
            continue
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    assert not set(h) & set(tr.HYPOTHESES)
    au1 = h["AU1"]
    assert au1["engine"] == "portfolio" and au1["rule"] == "daily"
    assert au1["keys"] == (("momentum_20", "low"),)
    assert au1["condition"] == "no_news_20"
    assert (au1["top"], au1["hold"], au1["start"]) == (20, 20, ("session", OTC, 21))
    assert au1["short"] == "cash, not filled"
    # 定義照 AB2、只換輸入: every parameter is AB2's
    ab2 = r20.HYPOTHESES["AB2"]
    same = ("engine", "rule", "condition", "keys", "short", "top", "hold", "start")
    assert {k: au1[k] for k in same} == {k: ab2[k] for k in same}
    assert set(au1) == set(ab2)


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        34,
        1,
        84,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.434
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(84), 3) == 3.434
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "c1a01a98" and tool.DESIGN == "1294"
    assert "c1a01a98986e2c5bc9d81ca217c67350923fc9a0".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.NEWS_SOURCE, tool.NEWS_EVENT_TYPE) == (
        "mops_material_information", "material_information",
    )  # fmt: skip
    assert tool.NEWS_SESSIONS == 20 and tool.START_SESSIONS == 21
    assert tool.MIN_LOTS == lib.DEFAULT_MIN_LOTS == r20.MIN_LOTS
    assert tool.WEEKEND_SPLIT == date(2012, 4, 1)
    assert (tool.SHARE_FLOOR, tool.SHARE_CEILING, tool.BREAK_SHARE) == (0.01, 0.99, 0.5)
    # the rule strings (PR #1204 review 7366139579)
    assert "both markets in one order" in tool.ORDER
    assert "small first" in tool.ORDER and "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "missing last and not dropped" in tool.ORDER
    for words in ("instrument_id is not null", "event_date", "details_json.reread not read",
                  "not merged", "event_date <= T"):  # fmt: skip
        assert words in tool.NEWS_READING, words
    # imported, not rewritten (登記段「工具」第 2 點)
    assert tool.Context is r20.Context
    assert tool.plan_ab2 is r20.plan_ab2
    assert tool.no_news_20 is r20.no_news_20 and tool.news_days is r20.news_days
    assert tool.delisted_summary is r20.delisted_summary
    assert tool.news_by_year is r20.news_by_year
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.NEWS_RULE is r20.NEWS_RULE
    assert "load_context" in tool.load.__code__.co_names
    assert "load_statuses" in tool.load.__code__.co_names
    assert "plan_ab2" in tool.plan_au1.__code__.co_names
    assert "simulate" in tool.engines.__code__.co_names
    # AB2's plan reads its tools as AB2 did
    source = inspect.getsource(r20.plan_ab2)
    for call in ("no_news_20(", "r5.momentum_20(", "v2_names(", "y4_names(",
                 "lib.universe("):  # fmt: skip
        assert call in source, call


def _swap(key: str, value):
    return {"AU1": {**tool.HYPOTHESES["AU1"], key: value}}


def _other(module, name: str, key: str, value):
    return {**module.HYPOTHESES, name: {**module.HYPOTHESES[name], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1294 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.434
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.431),
        # the source, the reading of events and no_news_20's window
        (tool, "NEWS_SOURCE", "mops_t05st01"),
        (tool, "NEWS_EVENT_TYPE", "treasury_stock"),
        (tool, "NEWS_READING", "the rows without details_json.reread only"),
        (tool, "NEWS_SESSIONS", 21),
        (tool, "NEWS_RULE", "sessions only, not the calendar days"),
        (tool, "NEWS_MISSING", "no row is missing"),
        # momentum_20 small first, N, K, the start, the order with both markets
        (tool, "MOMENTUM_RULE", "large first"),
        (tool, "HYPOTHESES", _swap("keys", (("momentum_20", "high"),))),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("hold", 10)),
        (tool, "HYPOTHESES", _swap("condition", None)),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2007, 4, 23), 21))),
        (tool, "ORDER", "by momentum_20, small first, each market apart"),
        (tool, "SHORT_RULE", "filled by the hash"),
        (tool, "SALE", "sold at T+20's open"),
        (tool, "OTC_ANCHOR", date(2007, 4, 23)),
        (tool, "START_SESSIONS", 20),
        (tool, "_exclusions_sha256", lambda: "0" * 64),  # the bar exclusions
        # the tools imported: AB2's plan, momentum_20, V2's and Y4's lists
        (r20, "VERSION", 2),
        (r20, "NEWS_RULE", "another window"),  # in round20's own hash
        (r20, "HYPOTHESES", _other(r20, "AB2", "top", 19)),
        (r20, "MIN_LOTS", 500),  # plan_ab2's population
        (r5, "VERSION", 2),
        (r5, "MOMENTUM_WINDOW", 10),
        (r5, "HYPOTHESES", _other(r5, "V2", "top", 19)),
        (r7, "VERSION", 2),
        (r7, "HYPOTHESES", _other(r7, "Y4", "top", 19)),
        (ms, "MEMBERS_SHA256", "0" * 64),  # Y4's member table
        (r10, "VERSION", 2),  # overlap_summary's tool
        (r15, "VERSION", 2),  # load_statuses's tool
        (ex, "VERSION", 3),  # load_context, explore_judge, the gate
        # the listed parts and the coverage's questions
        (tool, "OVERLAP_RULE", "the union"),
        (tool, "LISTED_RULES", "the delisted and transferred"),
        (tool, "DELISTED_STATUS", "transferred"),
        (tool, "CODE_REUSE_RULE", "not counted"),
        (tool, "WEEKEND_SPLIT", date(2012, 5, 1)),
        (tool, "WEEKEND_RULE", "Sundays only"),
        (tool, "SHARE_FLOOR", 0.05),
        (tool, "SHARE_CEILING", 0.95),
        (tool, "BREAK_SHARE", 0.3),
        (tool, "QUESTION_RULE", "the rows only"),
        (tool, "QUESTION_LABELS", {**tool.QUESTION_LABELS, "share": "x"}),
        (tool, "OVERLAP_KEYS", {"AB2_V2": "AU1_V2"}),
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
        (tool, "CUMULATIVE", 85),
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
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--members",
        "--coverage-only", "--hypotheses", "--exploration-report",
        "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master 660d6589 (#1294's start), test_round32_research's
# FROZEN with round32_research's own (PR #1265), and round33_research's as
# merged after #1294's start (PR #1291, master dc7fe6e3).  forward_watch's F2 row reads
# round10_research's hash, its P2 row round15_research's and its A1 row
# round17_research's; AU1 reads round5 (momentum_20, V2), round7 (Y4),
# round10, round15 (load_statuses) and round20 (AB2's plan).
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
    assert unfrozen(folder, FROZEN, "round34_research", tool.ROUND) == []


def _entry(folder: Path, name: str, round_line: str | None) -> None:
    head = "" if round_line is None else round_line + "\n"
    (folder / f"{name}.py").write_text(
        head + "def definitions_sha256():\n    return ''\n", encoding="utf-8"
    )


def test_the_frozen_check_fails_on_a_gone_or_an_older_entry(tmp_path):
    frozen = {"round32_research": None, "round20_research": None}
    for name, line in (("round32_research", "ROUND = 32"),
                       ("round20_research", "ROUND = 20"),
                       ("round34_research", "ROUND = 34")):  # fmt: skip
        _entry(tmp_path, name, line)
    (tmp_path / "evidence_lib.py").write_text("X = 1\n", encoding="utf-8")
    assert unfrozen(tmp_path, frozen, "round34_research", 34) == []
    _entry(tmp_path, "round35_research", "ROUND = 35")  # newer: not counted
    assert unfrozen(tmp_path, frozen, "round34_research", 34) == []
    (tmp_path / "round20_research.py").unlink()  # a frozen one gone
    assert unfrozen(tmp_path, frozen, "round34_research", 34) == [
        "round20_research is gone"
    ]
    _entry(tmp_path, "round20_research", "ROUND = 20")
    for name, line in (("round33_research", "ROUND = 33"),
                       ("round34_x_research", "ROUND = 34"),
                       ("round_other_research", None)):  # fmt: skip
        _entry(tmp_path, name, line)
        assert unfrozen(tmp_path, frozen, "round34_research", 34) == [
            f"{name} is not frozen"
        ], name
        (tmp_path / f"{name}.py").unlink()


@pytest.mark.parametrize(
    "name",
    ["round5_research", "round7_research", "round10_research", "round15_research",
     "round17_research", "round20_research", None],
)  # fmt: skip
def test_the_tools_au1_reads_are_the_ledgers(name):
    """AC-1: the hashes AU1 and forward_watch read are the ones in the public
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
    section = doc.split("**第三十四輪 AU1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for label in tool.QUESTION_LABELS.values():
        assert label in section, label
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.434 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round34_research.py" in section
    assert "本輪 1 個、累計 84 個" in section


# --- hand-made series -------------------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def make_item(closes, instrument_id=1):
    item = lib.Series(instrument_id)
    days = weekdays(date(2016, 1, 4), len(closes))
    item.suspended.append(0)
    for at, close in enumerate(closes):
        item.position[days[at]] = at
        item.dates.append(days[at])
        item.session.append(at)
        item.open.append(close)
        item.high.append(close)
        item.low.append(close)
        item.close.append(close)
        item.volume.append(2_000_000.0)
        item.scale.append(1.0)
        item.suspended.append(0)
    return item


def context_for(sessions=None, news=(), statuses=None):
    panel = lib.Panel(sessions or [], {}, {}, {}, {})
    base = ex.Context(pr.Market(panel, {}, {}, None))
    base.announcements.extend(news)
    return tool.Context(base, statuses=statuses or {})


def news_on(*days: date, instrument_id: int = 1, title: str = "x"):
    return [(0, instrument_id, title, day) for day in days]


SESSIONS = weekdays(date(2016, 1, 4), 30)  # sessions[4] Fri 01-08, [24] Fri 02-05
S = 24


def quiet(news, s=S, sessions=SESSIONS, instrument_id=1) -> bool:
    ctx = context_for(sessions=sessions, news=news)
    return tool.no_news_20(ctx, instrument_id, s)


def test_no_news_20_window_by_hand():
    """AU1 第 2 點, 實作釋義: (session T − 20, T] by calendar day; T after
    its close too; several on a day once."""

    t, before = SESSIONS[S], SESSIONS[S - 20]
    assert (before, t) == (date(2016, 1, 8), date(2016, 2, 5))
    assert quiet([])
    assert quiet(news_on(before))  # T − 20 itself is out
    assert not quiet(news_on(before + timedelta(days=1)))  # the next calendar day in
    assert not quiet(news_on(date(2016, 1, 10)))  # a Sunday
    assert not quiet(news_on(t))  # T itself, after the close too
    assert quiet(news_on(t + timedelta(days=1)))  # after T: not read
    assert quiet(news_on(t, instrument_id=2))  # another instrument's
    ctx = context_for(sessions=SESSIONS, news=news_on(t, t, t, t - timedelta(days=1)))
    assert tool.news_days(ctx) == {1: [t - timedelta(days=1), t]}  # once a day


def test_a_holiday_counts_and_the_window_is_the_markets_sessions():
    holiday = date(2016, 1, 20)
    sessions = [d for d in weekdays(date(2016, 1, 4), 31) if d != holiday]
    s = sessions.index(date(2016, 2, 5))
    assert sessions[s - 20] == date(2016, 1, 7)
    assert not quiet(news_on(holiday), s=s, sessions=sessions)
    assert quiet(news_on(date(2016, 1, 7)), s=s, sessions=sessions)
    # fewer than 20 sessions before T: from the first one (實作釋義)
    assert not quiet(news_on(SESSIONS[0]), s=5)
    assert quiet(news_on(SESSIONS[0] - timedelta(days=1)), s=5)


def plan_ctx(sessions, statuses=None, symbols=None):
    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols=symbols or {}),
        seconds=Counter(), statuses=statuses or {}, v2=None,
    )  # fmt: skip


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 else "TPEx"


def test_au1_ranks_momentum_small_first_both_markets_in_one_order(monkeypatch):
    """第 3～5 點: the members with no_news_20, momentum_20 small first,
    missing last and not dropped, ties by sha256(<T>:<id>), TWSE and TPEx in
    one order, the first 20; fewer than 20: what qualifies (the rest cash).
    The plan is AB2's: the same calls give AB2's picks."""

    sessions = weekdays(date(2016, 1, 4), 30)
    items = {i: make_item([10.0], instrument_id=i) for i in range(1, 31)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )

    def no_news(ctx, instrument_id, s):
        return instrument_id % 6 != 0 if s == 1 else instrument_id <= 5

    # ties: −1.0 for i % 4 == 0 across both markets; missing every 5th
    values = {i: (None if i % 5 == 0 else float(i % 4) - 1.0) for i in items}
    monkeypatch.setattr(r20, "no_news_20", no_news)
    monkeypatch.setattr(
        r5, "momentum_20", lambda ctx, item, at: values[item.instrument_id]
    )
    monkeypatch.setattr(r20, "v2_names", lambda ctx, day, members: {1, 2, 7})
    monkeypatch.setattr(r20, "y4_names", lambda ctx, day, members: set())
    symbols = {i: (exchange_of(i), f"S{i}", "") for i in items}
    planned = tool.plan_au1(
        plan_ctx(sessions, symbols=symbols), tool.HYPOTHESES["AU1"], 2, 3
    )
    day = sessions[1]
    found = [i for i in items if i % 6 != 0]
    order = sorted(
        found, key=lambda i: (values[i] is None, values[i] or 0, pr.tie_break(day, i))
    )
    assert planned.picks[2] == order[:20]
    assert {exchange_of(i) for i in order[:20]} == {"TWSE", "TPEx"}
    tied = [i for i in order if values[i] == -1.0]
    assert tied == sorted(tied, key=lambda i: pr.tie_break(day, i))
    missing = [i for i in found if values[i] is None]
    assert order[-len(missing) :] == sorted(
        missing, key=lambda i: pr.tie_break(day, i)
    )  # last, not dropped
    assert planned.picks[3] == sorted(
        range(1, 6),
        key=lambda i: (values[i] is None, values[i] or 0, pr.tie_break(sessions[2], i)),
    )  # 5 qualify: 5 names, the rest in cash
    assert planned.rows[0]["no_news_20"] is True
    # the same call on AB2's plan: the same lists
    theirs = r20.plan_ab2(
        plan_ctx(sessions, symbols=symbols), r20.HYPOTHESES["AB2"], 2, 3
    )
    assert theirs.picks == planned.picks


def test_the_listed_parts_by_hand(monkeypatch):
    """第 7 點: no_news_20's members and share by year, the overlap with V2
    and Y4 (a day without AU1's or the other's list not in the mean), the
    later delisted names by year; the code reuse count."""

    sessions = weekdays(date(2016, 12, 26), 6)  # 2016-12-26 .. 2017-01-02
    items = {i: make_item([10.0], instrument_id=i) for i in range(1, 11)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    # s 0: 1..4 qualify; s 1: none; s 4 (2016-12-30): 1..2; s 5 (2017): 1..10
    hits = {0: range(1, 5), 1: (), 2: range(1, 3), 3: range(1, 3), 4: range(1, 3),
            5: range(1, 11)}  # fmt: skip
    monkeypatch.setattr(r20, "no_news_20", lambda ctx, i, s: i in hits[s])
    monkeypatch.setattr(r5, "momentum_20", lambda ctx, item, at: item.instrument_id)
    v2 = {0: {1, 2}, 1: {1}, 2: set(), 3: {9}, 4: {2}, 5: {1, 2, 3, 4, 5}}
    monkeypatch.setattr(
        r20, "v2_names", lambda ctx, day, members: v2[sessions.index(day)]
    )
    monkeypatch.setattr(r20, "y4_names", lambda ctx, day, members: {1, 2, 3})
    reuse = {("TWSE", "S1"): [(None, date(2016, 12, 27))]}
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: reuse)
    symbols = {i: (exchange_of(i), f"S{i}", "") for i in items}
    ctx = plan_ctx(sessions, statuses={2: "delisted", 7: "delisted"}, symbols=symbols)
    planned = tool.plan_au1(ctx, tool.HYPOTHESES["AU1"], 1, 6)
    y2016, y2017 = planned.coverage["2016"], planned.coverage["2017"]
    assert (y2016["days"], y2016["members"], y2016["hits"]) == (5, 50, 4 + 0 + 2 * 3)
    assert (y2017["days"], y2017["members"], y2017["hits"]) == (1, 10, 10)
    assert (y2016["hits_delisted"], y2017["hits_delisted"]) == (1 + 3, 2)
    assert (y2016["empty_days"], y2016["short_days"]) == (1, 5)
    # 1 is a code reuse name on 2016-12-26 and 12-27 (in the lists of s 0, 2)
    assert (y2016["code_reuse"], y2017["code_reuse"]) == (1, 0)
    # V2: s 0 2/4, s 1 no AU1 list, s 2 no V2 list, s 3 0/2, s 4 1/2
    assert planned.overlap["AU1_V2"]["2016"] == [0.5, 0.0, 0.5]
    assert planned.overlap["AU1_V2"]["2017"] == [0.5]
    summary = tool.overlap_summary(planned.overlap["AU1_V2"])
    assert summary["days"] == 4 and summary["mean"] == pytest.approx(0.375)
    assert planned.overlap["AU1_Y4"]["2016"] == [0.75, 1.0, 1.0, 1.0]
    # the later delisted names: 2016 2 in 4 + 2 in each of 3 days; 2017 2 in 10
    assert planned.delisted == {"2016": [10, 4], "2017": [10, 2]}
    assert tool.delisted_summary(planned.delisted)["share"] == pytest.approx(6 / 20)
    # --coverage-only keeps the counts only
    covered = tool.plan_au1(ctx, tool.HYPOTHESES["AU1"], 1, 6, keep_rows=False)
    assert covered.coverage == planned.coverage
    assert not (covered.picks or covered.rows or covered.overlap or covered.delisted)


def quote_of(prices: dict[tuple[int, int], tuple[float, float]], locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_k20_accounts_by_hand():
    """第 5 點: 20 accounts, 1/20 of the account's cash each, fewer than 20
    names leave cash, a name not bought (locked limit up) is skipped and not
    filled, sold at the close of the 20th session."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 40)}
    prices.update({(1, s): (10.0, 12.0) for s in range(20, 40)})
    planned = SimpleNamespace(picks={1: [1, 2, 3], 2: [4], 21: [2]},
                              population={1: [1, 2, 3, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(3, 1)})), "AU1", planned, 1, 39
    )
    first, second, third, fourth = mine.positions
    assert [p.instrument_id for p in mine.positions] == [1, 2, 4, 2]  # 3 skipped
    assert mine.counts["limit_up"] == 1 and mine.counts["bought"] == 4
    assert first.cost == pytest.approx(1 / 20 / 20) == second.cost == third.cost
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert first.proceeds is not None and first.proceeds > first.cost  # 10 → 12
    assert third.account != first.account and fourth.account == first.account
    # day 1: 2 of the account's 20 shares in, the rest of it in cash
    assert mine.invested[0] == pytest.approx(2 / 20 / 20, rel=1e-2)
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)


def test_no_list_before_the_start(monkeypatch):
    """起日: the 21st session from 2007-12-03 is the first signal date; the
    sessions before it are not planned."""

    sessions = weekdays(date(2007, 11, 26), 60)
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AU1"])
    assert sessions[first - 1] == weekdays(OTC, 21)[-1] == date(2007, 12, 31)
    items = {i: make_item([10.0], instrument_id=i) for i in range(1, 4)}
    days = []

    def universe(panel, day, lots):
        days.append(day)
        return [(items[i], 0) for i in items]

    monkeypatch.setattr(lib, "universe", universe)
    monkeypatch.setattr(r20, "no_news_20", lambda ctx, i, s: True)
    monkeypatch.setattr(r5, "momentum_20", lambda ctx, item, at: 0.0)
    monkeypatch.setattr(r20, "v2_names", lambda *a: set())
    monkeypatch.setattr(r20, "y4_names", lambda *a: set())
    planned = tool.plan_au1(plan_ctx(sessions), tool.HYPOTHESES["AU1"], first, last)
    assert min(planned.picks) == first and min(days) == date(2007, 12, 31)
    assert all(sessions[s - 1] >= date(2007, 12, 31) for s in planned.picks)
    validation, _ = tool.segment_window(
        weekdays(date(2019, 12, 2), 60), "validation", tool.HYPOTHESES["AU1"]
    )
    assert weekdays(date(2019, 12, 2), 60)[validation] == date(2020, 1, 2)


def test_weekend_rows_split_at_2012_04_by_hand():
    """--coverage-only 第 6 點的規模: Saturday and Sunday rows by year, 2012
    in two rows, and the estimate after 2012-04 (inferred)."""

    news = news_on(
        date(2011, 12, 31),  # Sat
        date(2012, 1, 2), date(2012, 1, 3), date(2012, 1, 4),  # Mon..Wed
        date(2012, 3, 31),  # Sat
        date(2012, 4, 1),  # Sun: after the split
        date(2012, 4, 2), date(2012, 4, 3), date(2012, 4, 4), date(2012, 4, 5),
        date(2013, 1, 5),  # Sat
        date(2013, 1, 7), date(2013, 1, 8), date(2013, 1, 9), date(2013, 1, 10),
    )  # fmt: skip
    weekend = tool.weekend_by_year(context_for(news=news))
    assert weekend["years"] == {
        "2011": {"rows": 1, "weekend": 1},
        "2012-01～03": {"rows": 4, "weekend": 1},
        "2012-04～12": {"rows": 5, "weekend": 1},
        "2013": {"rows": 5, "weekend": 1},
    }
    assert weekend["before"] == {"rows": 5, "weekend": 2}
    assert weekend["after"] == {"rows": 10, "weekend": 2}
    # 2 weekend rows per 3 weekday rows before; 8 weekday rows after: 16/3
    assert weekend["ratio"] == pytest.approx(2 / 3)
    assert weekend["expected_after"] == pytest.approx(16 / 3)
    assert weekend["missed_after"] == pytest.approx(16 / 3 - 2)
    lines = "\n".join(tool.weekend_lines(weekend))
    assert "**推論**" in lines and "2012-04～12" in lines


def test_the_questions_before_the_exploration():
    coverage = {
        "2010": {"members": 1000, "hits": 5},  # 0.5%
        "2011": {"members": 1000, "hits": 500},
        "2012": {"members": 1000, "hits": 995, "code_reuse": 2},  # 99.5%
        "2013": {"members": 1000, "hits": 990},  # 99.0%: not above
    }
    news = {
        "2009": {"rows": 100, "instruments": 50},
        "2010": {"rows": 100, "instruments": 50},
        "2011": {"rows": 40, "instruments": 30},  # rows < half of both sides
        "2012": {"rows": 100, "instruments": 50},
        "2013": {"rows": 49, "instruments": 50},  # one side: 2012 only
    }
    assert tool.questions(coverage, news) == {
        "share": ["2010", "2012"],
        "break": ["2011 rows", "2013 rows"],
        "code_reuse": ["2 rows"],
    }
    quiet_ = {"2011": {"members": 1000, "hits": 500}}
    flat = {y: {"rows": 100, "instruments": 50} for y in ("2010", "2011", "2012")}
    assert tool.questions(quiet_, flat) == {"share": [], "break": [], "code_reuse": []}
    lines = tool.question_lines(tool.questions(quiet_, flat))
    assert all(line.endswith("：沒有") for line in lines) and len(lines) == 3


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
        (3.384, "前瞻觀察"),  # AB2's threshold is not this round's
        (3.431, "前瞻觀察"),  # round 33's neither
        (3.433, "前瞻觀察"),
        (3.434, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_434(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

DAYS = 700
STOCKS = range(1, 25)
DELISTED = {25: 570, 26: 450}  # the last bar's index
OLD, NEW, MOVED_AT = 27, 28, 300  # a transfer: TPEx 27 to t 300, TWSE 28 after
INDEX_ID = 90
NEWS = {3: 15, 6: 25, 25: 10}  # an announcement every n sessions
REREAD = 5  # #1277's rows (details_json.reread), every 30 sessions
DUAL = range(320, DAYS, 40)  # one announcement on both 27 and 28


def trading_days() -> list[date]:
    return weekdays(date(2016, 1, 4), DAYS)


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def index_level(t: int) -> float:
    return 9000.0 * (1 + 0.004 * math.sin(t * 0.7)) + 5 * t


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(DAYS):
        m = index_level(t) / index_level(t - 1) - 1 if t else 0.0
        drift = (i - 12) * 0.0002 + 0.7 * m
        close = round(previous * (1 + drift + 0.004 * i * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def bar_range(i: int) -> range:
    if i == OLD:
        return range(0, MOVED_AT + 1)
    if i == NEW:
        return range(MOVED_AT + 1, DAYS)
    return range(0, DELISTED.get(i, DAYS - 1) + 1)


def mops(i, day, title, reread=False):
    return {"instrument_id": i, "event_date": day, "event_type": ex.MOPS_EVENT_TYPE,
            "title": title, "source": ex.MOPS_SOURCE,
            "details_json": {"reread": "events_reread_v1"} if reread else {}}  # fmt: skip


def event_rows() -> list[dict]:
    days = trading_days()
    rows = []
    for i, step in NEWS.items():
        for t in range(3, DAYS, step):
            if t in bar_range(i):
                rows.append(mops(i, days[t], f"公告 {t}"))
    rows += [
        mops(REREAD, days[t], f"重讀 {t}", reread=True) for t in range(7, DAYS, 30)
    ]
    for t in DUAL:  # the old company's row is #1277's, the new one's collect's
        rows += [
            mops(OLD, days[t], f"轉板 {t}", reread=True),
            mops(NEW, days[t], f"轉板 {t}"),
        ]
    rows.append(mops(1, date(2017, 5, 13), "週六"))  # a Saturday
    # no instrument (unmatched): not read
    rows += [mops(None, days[t], f"對不到 {t}") for t in range(0, DAYS, 3)]
    rows.append({**mops(2, date(2017, 5, 12), "其他"), "source": "other",
                 "event_type": "treasury_stock"})  # fmt: skip
    return rows


def member_rows() -> list[list]:
    day = trading_days()[0].isoformat()
    out = []
    for code, ids in (("24", range(1, 9)), ("25", range(9, 17))):
        label = im.GROUP_LABELS["TWSE"][code]
        out += [[day, "TWSE", code, "", label, im.group_id(label), f"S{i}", f"N{i}",
                 im.retroactive("TWSE", code, day)] for i in ids]  # fmt: skip
    return sorted(out)


def write_members(folder: Path) -> Path:
    target = folder.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(member_rows(), "2016-01", "2016-01"))
    return target


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, OLD, NEW]
    status = {**{i: "delisted" for i in DELISTED}, OLD: "transferred"}
    exchanges = {OLD: "TPEx", NEW: "TWSE"}
    symbols = {NEW: f"S{OLD}"}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchanges.get(i, exchange_of(i)),
                 "symbol": symbols.get(i, f"S{i}"), "name": f"N{i}",
                 "instrument_type": "stock", "status": status.get(i, "active")}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
        for i in ids:
            prices = path(i)
            for t in bar_range(i):
                open_, high, low, close = prices[t]
                volume = 2_000_000 + 10_000 * i + 5_000 * (t % 7)
                bars.append(
                    {"instrument_id": i, "trading_date": days[t], "open": open_,
                     "high": high, "low": low, "close": close, "adj_close": close,
                     "volume": volume, "turnover": close * volume,
                     "turnover_status": "available", "source": "test",
                     "is_suspended": False}
                )  # fmt: skip
        for t, day in enumerate(days):
            level = round(index_level(t), 2)
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(Event), event_rows())
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("round34")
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


END = 479  # the compressed exploration's last session


@pytest.fixture(scope="module")
def loaded(fixture_db, tmp_path_factory):
    days = trading_days()
    raw = tmp_path_factory.mktemp("raw")
    members = ms.members_path(fixture_db)
    return one_process(
        lambda: tool.load(fixture_db, members, date(1990, 1, 1), days[END], raw)
    )


def test_one_panel_reads_every_row_of_events_with_an_instrument(loaded):
    """第 1 點: #1277's rows (details_json.reread) with the others, each
    instrument_id on its own, no row without an instrument, nothing after the
    end; the other contexts on the same base."""

    assert set(loaded.load_seconds) == {"panel", "statuses", "members"}
    assert loaded.v2.base is loaded.base and loaded.y4.base is loaded.base
    assert loaded.y4.groups is loaded.groups and loaded.statements == {}
    assert loaded.statuses[OLD] == "transferred" and loaded.statuses[25] == "delisted"
    days = trading_days()
    end = days[END]
    listed = Counter((i, day) for _at, i, _t, day in loaded.base.announcements)
    expected = Counter(
        (r["instrument_id"], r["event_date"])
        for r in event_rows()
        if r["source"] == ex.MOPS_SOURCE
        and r["instrument_id"] is not None
        and r["event_date"] <= end
    )
    assert listed == expected
    assert all(i is not None for i, _d in listed)  # no unmatched row
    assert all(i != 2 or d != date(2017, 5, 12) for i, d in listed)  # another source
    assert all(day <= end for _i, day in listed)
    news = tool.news_days(loaded)
    reread = [days[t] for t in range(7, END + 1, 30)]
    assert news[REREAD] == reread  # #1277's rows are read
    both = [days[t] for t in DUAL if t <= END]
    assert news[OLD] == both and news[NEW] == both  # each instrument_id its own
    s = days.index(reread[3])
    assert not tool.no_news_20(loaded, REREAD, s)
    assert tool.no_news_20(loaded, REREAD, s - 1)
    at = DUAL[0]
    assert not tool.no_news_20(loaded, NEW, at)
    assert tool.no_news_20(loaded, NEW, at - 1)


def test_au1s_lists_are_ab2s_on_the_same_copy(loaded, fixture_db, tmp_path):
    """AC-2「和 AB2 同定義」: on one copy, AU1's list each day is
    round20_research's AB2 list (its own load and plan)."""

    days = trading_days()
    members = ms.members_path(fixture_db)
    theirs_ctx = one_process(
        lambda: r20.load(fixture_db, members, date(1990, 1, 1), days[END], tmp_path)
    )
    spec = tool.HYPOTHESES["AU1"]
    first, last = tool.segment_window(days, "exploration", spec)
    last = min(last, END)
    mine = tool.plan_au1(loaded, spec, first, last)
    theirs = r20.plan_ab2(theirs_ctx, r20.HYPOTHESES["AB2"], first, last)
    assert len(mine.picks) == last - first + 1 > 400
    assert mine.picks == theirs.picks and mine.population == theirs.population
    assert mine.rows == theirs.rows and mine.delisted == theirs.delisted
    assert {tool.OVERLAP_KEYS[k]: v for k, v in theirs.overlap.items()} == mine.overlap
    assert any(len(names) == 20 for names in mine.picks.values())
    # the lists have names of both markets and the reread instrument stays out
    # of the days its row is in the window
    assert {exchange_of(i) for names in mine.picks.values() for i in names} == {
        "TWSE", "TPEx",
    }  # fmt: skip


def compressed(monkeypatch, tmp_path: Path, db: Path) -> None:
    days = trading_days()
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[END]),
            "validation": (days[480], days[580]),
            "used": (days[581], days[699]),
        },
    )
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
    write_members(folder)
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AU1") -> int:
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


@pytest.fixture
def explored(copied, tmp_path):
    out = tmp_path / "exploration"
    assert explore(copied, out) == 0
    return copied, out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["AU1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round34_research", "1294", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (34, 1, 84)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.434)
    assert report["read_until"] == days[END].isoformat()
    assert report["members_sha256"] == ms.MEMBERS_SHA256
    row = report["hypotheses"]["AU1"]
    assert row["engine"] == "portfolio"
    assert row["overlap_v2"]["days"] > 0 and "overlap_y4" in row
    assert 0.5 < row["hits_share"] < 1.0
    assert row["delisted"]["names"] > 0 and row["delisted"]["delisted"] > 0
    assert row["code_reuse"] == 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 84 個" in text_ and "驗證段 t ≥ 3.434" in text_
    lines = text_.splitlines()
    assert lines[4] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[5] == tool.OVERLAP_NOTE["AU1_survivor"]
    assert tool.LIMITS["AU1"] in text_ and "和原 AB2 的關係" in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AU1", "round34_research", 34, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AU1" / file).is_file(), file
    summary = (out / "AU1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AU1_survivor"]
    assert tool.DEGENERATE["AU1"] in summary and tool.LIMITS["AU1"] in summary
    assert "本輪 1 個、累計 84 個；驗證段門檻 t ≥ 3.434" in summary
    for key in ("AU1_V2", "AU1_Y4", "AU1_listed", "AU1_delisted", "AU1_reuse"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert "## 名單裡之後下市的比例" in summary and "`no_news_20` 成立的檔次" in summary
    picks = (out / "AU1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == "signal_date,rank,exchange,symbol,no_news_20,momentum_20,tie"
    assert picks[1].startswith(weekdays(date(2016, 1, 4), 21)[-1].isoformat())


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AU1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AU1,AB2") == 2
    assert any("AB2 not registered" in line for line in refused(capsys))


def test_the_member_table_must_be_779s(copied, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ms, "MEMBERS_SHA256", "0" * 64)
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", "--coverage-only", hypotheses=None) == 2
    assert any("not the member table's" in line for line in refused(capsys))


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
    data["design"] = "1057"  # AB2's tool
    data["hypotheses"]["AU1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_434(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AU1", "round34_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AU1"]
    assert validation["min_t"] == 3.434
    tables = read_json(tmp_path / "validation" / "AU1" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.434
    assert validation["read_until"] == trading_days()[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.434（沒有 t 下限）" in text_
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
    report = passed_report(out, tmp_path)
    assert validate(db, tmp_path / "validation", report) == 0
    days = trading_days()
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, days[580]),
        (tool.LOAD_FROM, days[699]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["hypotheses"]["AU1"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AU1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AU1" / "used" / file).is_file(), file


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real_load = tool.load
    ends = []
    monkeypatch.setattr(tool, "load", lambda *a: ends.append(a[3]) or real_load(*a))
    monkeypatch.setattr(ex, "explore_judge", lambda *a, **k: ex.FORWARD_WATCH)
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
    coverage = body["hypotheses"]["AU1"]["coverage"]
    assert sorted(coverage) == ["2016", "2017"]
    members = sum(row["members"] for row in coverage.values())
    hits = sum(row.get("hits", 0) for row in coverage.values())
    assert 0 < hits < members
    assert sum(row.get("hits_delisted", 0) for row in coverage.values()) > 0
    assert sum(row.get("code_reuse", 0) for row in coverage.values()) == 0
    assert {"plan", "no_news_20", "momentum_20", "v2_order", "y4_order"} <= set(
        body["hypotheses"]["AU1"]["seconds"]
    )
    news = body["news"]
    end = trading_days()[END]
    rows = [r for r in event_rows() if r["source"] == ex.MOPS_SOURCE
            and r["instrument_id"] is not None and r["event_date"] <= end]  # fmt: skip
    assert sum(row["rows"] for row in news.values()) == len(rows)
    weekend = body["weekend"]
    assert weekend["years"]["2017"]["weekend"] == 1  # the Saturday
    assert weekend["before"] == {} and weekend["ratio"] is None
    assert body["questions"] == {"share": [], "break": [], "code_reuse": []}
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "statuses", "members"}
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert md.splitlines()[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert md.splitlines()[3] == tool.OVERLAP_NOTE["AU1_survivor"]
    assert "## 耗時" in md and "峰值記憶體" in md and "## 週末的重大訊息" in md
    assert "## 探索段前先提問的三種情況" in md and "本輪 1 個、累計 84 個" in md
    assert "t < 3.434 判「前瞻觀察」，沒有 t 下限" in md
    assert "11,768 筆雙列算兩次" in md
    assert tool.DEGENERATE["AU1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AU1"])  # fmt: skip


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
