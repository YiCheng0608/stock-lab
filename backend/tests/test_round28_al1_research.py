"""tools/research/round28_al1_research.py: the registered AL1 (#1193).

The registered numbers (N, start, thresholds) are asserted as written in
docs/spec/evidence.md 第二十八輪：AL1、AL2.  The buy day, the members, the sale
day and the account are checked on hand-made rows (the expected numbers
worked out in the test); the gate ("each once") and the reports run on a
synthetic copy on a compressed calendar (``compressed``): the segments and
the floors are moved into the fixture's 700 sessions, everything else is the
registered one.  The reviews in the fixture are rows written here (codes
and dates only), not TIP's notices.
"""

from __future__ import annotations

import hashlib
import importlib.util
import inspect
import json
import os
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
URL = "https://github.com/YiCheng0608/stock-lab/issues/1193#issuecomment-1"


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
r15 = _tool("round15_research")
r23 = _tool("round23_research")
tool = _tool("round28_al1_research")
NAMES = ("AL1",)


# --- the registration, as written -------------------------------------------------


def _research_modules() -> list[str]:
    found = sorted(
        path.stem
        for path in (ROOT / "tools" / "research").glob("round*_research.py")
        if path.stem != "round28_al1_research"
    )
    return ["mainstream_research", "trade_research", *found]


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    for name in _research_modules():
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    assert not set(h) & set(ex.HYPOTHESES)
    assert "AL2" not in h  # AL2 has its own entry (#1194)
    al1 = h["AL1"]
    assert al1["engine"] == "events" and al1["rule"] == "window"
    assert (al1["top"], al1["hold"], al1["start"]) == (
        20, "sale_day", ("date", date(2005, 3, 1)),
    )  # fmt: skip
    assert al1["short"] == "cash, not filled"
    assert "keys" not in al1  # no ranking feature: the hash orders the members


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        28,
        2,
        79,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.417
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(79), 3) == 3.417
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "2afdca02" and tool.DESIGN == "1193"
    assert "2afdca02e080a07d978f239483a1927af1aeba64".startswith(
        tool.REGISTRATION_COMMIT
    )
    # PR #1150's model, 第 1 點's columns
    assert tool.CHANGES_TABLE == "index_constituent_changes"
    from app.models import IndexConstituentChange

    columns = set(IndexConstituentChange.__table__.columns.keys())
    assert set(tool.CHANGE_COLUMNS) <= columns
    assert set(tool.CHANGE_COLUMNS) >= {
        "index_code", "action", "review_kind", "announced_date", "site_file_date",
        "effective_date", "source_doc_id", "instrument_id",
    }  # fmt: skip
    assert (tool.TW50, tool.TWMC100, tool.ADD, tool.DELETE, tool.REVIEW_KIND) == (
        "TW50", "TWMC100", "add", "delete", "periodic",
    )  # fmt: skip
    assert tool.ACTIONS == ("add", "delete")  # reserve is not read
    assert tool.DELISTED_STATUSES == ("delisted",)
    # imported, not rewritten
    assert "load_context" in tool.load.__code__.co_names
    assert "load_statuses" in tool.load.__code__.co_names
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "universe" in tool.plan_al1.__code__.co_names
    assert "tie_break" in tool.plan_al1.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names
    assert "start_index" in tool.segment_window.__code__.co_names
    assert tool._pick_row is r15._pick_row
    assert tool._window_facts is r5._window_facts
    assert tool.has_table is r23.has_table
    source = inspect.getsource(tool.engines)
    assert source.count("ex.simulate_events(") == 2 and "None" in source


def _swap(key: str, value):
    return {"AL1": {**tool.HYPOTHESES["AL1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1193 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.417
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.410),
        # the table and its columns, codes, actions, review kind
        (tool, "CHANGES_TABLE", "index_constituents_daily"),
        (tool, "CHANGE_COLUMNS", tool.CHANGE_COLUMNS[:-1]),
        (tool, "TW50", "TW150"),
        (tool, "TWMC100", "TWMC"),
        (tool, "INDEX_CODES", ("TW50",)),
        (tool, "ADD", "reserve"),
        (tool, "DELETE", "reserve"),
        (tool, "ACTIONS", ("add", "delete", "reserve")),
        (tool, "REVIEW_KIND", "ad_hoc"),
        # 第 3～6 點, 實作釋義: the buy day, the members, the sale day, the
        # windows, N, the hash order, the share, the account, the judgement
        (tool, "BUY_DAY_RULE", "T = the first session after announced_date"),
        (tool, "MEMBER_RULE", "TW50 add and every TWMC100 add"),
        (tool, "SALE_DAY_RULE", "the close of effective_date"),
        (tool, "WINDOW_RULE", "T+1 on the sale day is bought"),
        (tool, "WINDOW_DAYS", "T to the sale day"),
        (tool, "ORDER", "at most 20 members by free float"),
        (tool, "SHORT_RULE", "filled by the hash"),
        (tool, "SHARE_RULE", "each member 1/20 of the cash"),
        (tool, "SALE", "sold at the effective day's open"),
        (tool, "JUDGED_ON", "the window days only"),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("hold", "effective_day")),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2005, 1, 1)))),
        (tool, "AL1_START", date(2005, 1, 1)),
        # the listed parts
        (tool, "DELISTED_STATUSES", ("delisted", "transferred")),
        # imported: the account's and the statuses' tools
        (ex, "VERSION", 3),
        (r15, "VERSION", 2),
        (r15, "EVENT_DAY_RULE", "another rule"),  # in round15's own hash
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
        (tool, "ROUND_SIZE", 1),
        (tool, "CUMULATIVE", 78),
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


# AC-1: #1123 AC-1's values (round25_research's test, measured on master
# c4437d55, 6fc1bb19 and fd56a674) and round25_research's when PR #1159 was
# merged (866fb994, unchanged to this task's start, master 68b2015b); round26_research's
# when PR #1198 was merged into master (dd9a12cc).  forward_watch's
# F2 row reads round10_research's hash, its P2 row round15_research's and its
# A1 row round17_research's; AL1 reads explore_research (simulate_events) and
# round15 (load_statuses).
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round15_research", "round17_research", None],
)
def test_the_tools_al1_reads_are_the_ledgers(name):
    """AC-1: the hashes AL1 and forward_watch read are the ones in the public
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
    section = doc.split("**第二十八輪的假設（AL1）**", 1)[1].split("#### 實作釋義", 1)[
        0
    ]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for line in tool.COVERAGE_NOTES[1:]:
        assert line[2:] in section
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.417 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round28_al1_research.py" in section
    assert "本輪 2 個、累計 79 個" in section


# --- hand-made rows ---------------------------------------------------------------


def weekdays(first: date, count: int, holidays=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in holidays:
            out.append(day)
        day += timedelta(days=1)
    return out


def change(code, symbol, action="add", effective=date(2005, 3, 18), instrument_id=None):
    if instrument_id is None and symbol.isdigit() and len(symbol) < 4:
        instrument_id = int(symbol)
    return tool.Change(code, symbol, instrument_id, action, effective)


def notice(doc="1", announced=date(2005, 3, 3), site=date(2005, 3, 3), rows=()):
    return tool.Notice(doc, announced, site, site is None, list(rows))


def test_the_buy_day_is_the_session_after_the_later_date():
    """第 3 點: T is the first session after the later of ``announced_date``
    and ``site_file_date``."""

    sessions = weekdays(date(2005, 2, 1), 120)
    # announced Thu 03-03, the site's file Fri 03-04 (a day later): T is Mon 03-07
    later = notice(announced=date(2005, 3, 3), site=date(2005, 3, 4))
    assert sessions[tool.buy_index(sessions, later)] == date(2005, 3, 7)
    # both on Thu 03-03: T is Fri 03-04
    same = notice(announced=date(2005, 3, 3), site=date(2005, 3, 3))
    assert sessions[tool.buy_index(sessions, same)] == date(2005, 3, 4)
    # the later day is a Saturday (no session): T is the Monday after
    saturday = notice(announced=date(2005, 6, 3), site=date(2005, 6, 4))
    assert sessions[tool.buy_index(sessions, saturday)] == date(2005, 6, 6)
    # the site's date earlier than the text's: the text's (the later) one
    earlier = notice(announced=date(2005, 3, 4), site=date(2005, 3, 3))
    assert sessions[tool.buy_index(sessions, earlier)] == date(2005, 3, 7)
    # no site_file_date: no T, announced_date is not used instead
    missing = notice(site=None)
    assert missing.later is None and tool.buy_index(sessions, missing) is None
    # before the copy's first session: T is not known
    assert (
        tool.buy_index(
            sessions, notice(announced=date(2004, 12, 1), site=date(2004, 12, 1))
        )
        is None
    )


def test_the_members_are_tw50_adds_and_mid_cap_adds_not_moved_down():
    """第 4 點: 臺灣50's adds all; 臺灣中型100's adds without a 臺灣50 delete of
    the same symbol in the review; one row per symbol."""

    rows = [
        change("TW50", "1"), change("TW50", "2"), change("TW50", "9999"),
        change("TWMC100", "3"),
        change("TWMC100", "5"), change("TW50", "5", "delete"),  # moved down
        change("TW50", "6", "delete"), change("TWMC100", "6", "delete"),
        change("TWMC100", "2"),  # the same symbol once (TW50's row)
    ]  # fmt: skip
    got = tool.members_of(notice(rows=rows))
    assert [r.symbol for r in got.rows] == ["1", "2", "9999", "3"]
    assert (got.tw50, got.twmc100, got.downward) == (3, 1, 1)
    assert got.rows[2].instrument_id is None  # NULL: kept, not bought (plan_al1)


def test_the_sale_day_is_the_session_before_the_effective_one():
    """第 5 點, 實作釋義「AL1 的生效日」."""

    sessions = weekdays(date(2005, 2, 1), 120)
    # effective Fri 03-18, a session: sold at Thu 03-17's close
    assert sessions[tool.sale_index(sessions, date(2005, 3, 18))] == date(2005, 3, 17)
    # effective on a Sunday: the first session on or after it is Mon 03-21,
    # sold on Fri 03-18
    assert sessions[tool.sale_index(sessions, date(2005, 3, 20))] == date(2005, 3, 18)
    # 2018-06-18 (端午節, Monday) as #1130: the first session is Tue 06-19,
    # sold at Fri 06-15's close
    holiday = date(2018, 6, 18)
    june = weekdays(date(2018, 6, 1), 30, holidays={holiday})
    assert holiday not in june
    assert june[tool.sale_index(june, holiday)] == date(2018, 6, 15)
    # after the copy's last session: no sale day (held to the segment's end)
    assert tool.sale_index(june, june[-1] + timedelta(days=1)) is None


def test_the_effective_date_must_be_one_value():
    rows = [change("TW50", "1"), change("TWMC100", "3")]
    assert tool.effective_of(rows) == (date(2005, 3, 18), [])
    mixed = [change("TW50", "1"), change("TWMC100", "3", effective=date(2005, 3, 25))]
    assert tool.effective_of(mixed) == (None, mixed)
    null = [change("TW50", "1"), change("TW50", "9999", effective=None)]
    assert tool.effective_of(null) == (None, null)
    assert tool.effective_of([]) == (None, [])


def window_ctx(sessions, notices):
    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions), notices=notices, seconds=Counter()
    )


def test_every_add_row_of_the_review_must_share_the_effective_date():
    """實作釋義「AL1 的窗口」: the review's 納入列 are all its add rows, the
    moved-down, NULL instrument_id and repeated-symbol ones too (PR #1201
    review 7365390145 必修 2); reserve is not one."""

    sessions = weekdays(date(2005, 2, 1), 120)
    later = date(2005, 3, 25)
    cases = {
        # 5 moved down from TW50: not a member, its add row still counts
        "down": [change("TW50", "1"), change("TWMC100", "5", effective=later),
                 change("TW50", "5", "delete")],
        "null": [change("TW50", "1"), change("TW50", "9999", effective=None)],
        # the same symbol twice: the second row is not a member, still counts
        "twice": [change("TW50", "2"), change("TWMC100", "2", effective=later)],
        # a delete's own date does not count
        "delete": [change("TW50", "1"), change("TW50", "6", "delete", effective=later)],
    }  # fmt: skip
    notices = [notice(doc, rows=rows) for doc, rows in cases.items()]
    found = {w.notice.doc_id: w for w in tool.windows(window_ctx(sessions, notices))}
    down = found["down"]
    assert [r.symbol for r in down.members.rows] == ["1"] and down.members.downward == 1
    assert down.reason == "effective_unclear" and down.effective is None
    assert [r.symbol for r in down.unclear] == ["1", "5"]  # every add row listed
    assert found["null"].reason == "effective_unclear"
    assert found["twice"].reason == "effective_unclear"
    assert [r.index_code for r in found["twice"].unclear] == ["TW50", "TWMC100"]
    assert found["delete"].reason is None and found["delete"].unclear == []


def test_a_review_without_adds_and_a_second_window_on_the_same_t():
    """PR #1201 review 7365390145 建議 1、4: a review with no add row and a
    second window on an earlier bought window's T are not bought, counted."""

    sessions = weekdays(date(2005, 2, 1), 120)
    notices = [
        notice("a", rows=[change("TW50", "1")]),
        notice("b", rows=[change("TW50", "2")]),  # the same T (03-04)
        notice("c", announced=date(2005, 6, 2), site=date(2005, 6, 2), rows=[]),
        notice(
            "d",
            announced=date(2005, 6, 2),
            site=date(2005, 6, 2),
            rows=[change("TW50", "3", effective=date(2005, 6, 17))],
        ),  # fmt: skip
    ]
    found = {w.notice.doc_id: w for w in tool.windows(window_ctx(sessions, notices))}
    assert found["a"].reason is None and found["b"].reason == "same_buy_day"
    assert found["a"].at == found["b"].at
    assert found["c"].reason == "no_adds"
    # an unbought window on that T does not block the next one
    assert found["d"].reason is None and found["d"].at == found["c"].at


def hand_ctx(sessions, notices, population, statuses=None):
    """A context whose population on each T is ``population[T]`` (ids)."""

    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols={}),
        notices=notices, statuses=statuses or {}, seconds=Counter(),
        population=population,
    )  # fmt: skip


@pytest.fixture
def fake_universe(monkeypatch):
    def universe(panel, day, min_lots):
        assert min_lots == tool.MIN_LOTS
        return [
            (SimpleNamespace(instrument_id=i), 0)
            for i in fake_universe.population.get(day, ())
        ]

    monkeypatch.setattr(lib, "universe", universe)
    return fake_universe


def test_the_plan_by_hand(fake_universe):
    """第 4、6、10 點: 20 by the hash, NULL and outside-the-population members
    not bought and counted, the later delisted counted; the late window is
    not bought; a window crossing the segment's end is held to it."""

    sessions = weekdays(date(2005, 2, 1), 260)
    at = sessions.index
    big = [change("TW50", str(i)) for i in range(1, 23)]  # 22 members
    big += [change("TW50", "9999"), change("TWMC100", "40"),
            change("TWMC100", "41"), change("TW50", "41", "delete")]  # fmt: skip
    first_t = date(2005, 3, 4)
    notices = [
        notice("1", date(2005, 3, 3), date(2005, 3, 3), big),
        # late: T Fri 06-03, T+1 Mon 06-06 is the sale day (effective 06-07)
        notice("2", date(2005, 6, 2), date(2005, 6, 2),
               [change("TW50", "1", effective=date(2005, 6, 7))]),
        # T+1 one session before the sale day: bought (a 2-session window)
        notice("3", date(2005, 9, 1), date(2005, 9, 1),
               [change("TW50", "2", effective=date(2005, 9, 7))]),
        # site_file NULL and mixed effective dates: not bought, listed
        notice("4", date(2005, 10, 3), None, [change("TW50", "3")]),
        notice("5", date(2005, 10, 13), date(2005, 10, 13),
               [change("TW50", "3", effective=date(2005, 10, 21)),
                change("TWMC100", "4", effective=date(2005, 10, 28))]),
        # crosses the segment's end: sale after ``last``
        notice("6", date(2005, 11, 1), date(2005, 11, 1),
               [change("TW50", "5", effective=date(2005, 11, 15))]),
    ]  # fmt: skip
    population = {first_t: list(range(1, 23)) + [41]}
    population[date(2005, 9, 2)] = [2]
    population[date(2005, 11, 2)] = [5, 6]
    fake_universe.population = population
    ctx = hand_ctx(
        sessions, notices, population, statuses={7: "delisted", 30: "delisted"}
    )
    first, last = at(first_t) + 1, at(date(2005, 11, 8))
    plan = tool.plan_al1(ctx, first, last)
    s = at(first_t) + 1
    hashed = sorted(range(1, 23), key=lambda i: pr.tie_break(first_t, i))[:20]
    assert plan.picks[s] == hashed  # the 20 smallest sha256("<T>:<id>")
    assert set(range(1, 23)) - set(hashed) and len(hashed) == 20
    assert plan.population[s] == list(range(1, 23)) + [41]
    assert sessions[plan.dues[s]] == date(2005, 3, 17)
    w = plan.windows[0]
    assert (w["tw50"], w["twmc100"], w["downward"], w["null_id"]) == (23, 1, 1, 1)
    # 40 has an id but is not in T's population; 9999 is NULL
    assert (w["in_population"], w["not_in_population"], w["names"]) == (22, 1, 20)
    assert w["delisted"] == (7 in hashed)
    assert (w["signal_date"], w["buy_date"], w["sale_date"], w["days"]) == (
        "2005-03-04", "2005-03-07", "2005-03-17", 9,
    )  # fmt: skip
    # the 2-session window: T+1 Mon 09-05, sold Tue 09-06
    s3 = at(date(2005, 9, 5))
    assert plan.picks[s3] == [2] and sessions[plan.dues[s3]] == date(2005, 9, 6)
    # the crossing one: due after the segment (unsold), flagged
    s6 = at(date(2005, 11, 3))
    assert plan.dues[s6] == last + 1 and plan.windows[-1]["unsold"] is True
    skipped = {e["source_doc_id"]: e["reason"] for e in plan.skipped}
    assert skipped == {"2": "late", "4": "site_file_null", "5": "effective_unclear"}
    assert at(date(2005, 6, 6)) not in plan.picks  # the late one: cash
    assert len(plan.picks) == 3 and plan.event_days == 3 and plan.signal_days == 5
    assert set(ctx.seconds) >= {"members", "buy_day", "sale_day", "population"}
    # picks.csv's rows
    assert [r["rank"] for r in plan.rows[:3]] == [1, 2, 3]
    assert {r["source_doc_id"] for r in plan.rows} == {"1", "3", "6"}


def test_a_window_is_in_the_segment_by_its_buy_day(fake_universe):
    """實作釋義「AL1 的窗口」: across segments only the window whose T+1 is in
    the segment is bought; the start is the first review with T on or after
    2005-03-01 (an earlier one is not bought)."""

    sessions = weekdays(date(2005, 1, 3), 300)
    notices = [
        notice("0", date(2005, 1, 13), date(2005, 1, 13), [change("TW50", "1", effective=date(2005, 1, 21))]),
        notice("1", date(2005, 3, 3), date(2005, 3, 4), [change("TW50", "1")]),
        notice("2", date(2005, 6, 2), date(2005, 6, 2), [change("TW50", "1", effective=date(2005, 6, 17))]),
    ]  # fmt: skip
    fake_universe.population = {}
    ctx = hand_ctx(sessions, notices, {})
    spec = tool.HYPOTHESES["AL1"]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(tool, "SEGMENTS", {
            "exploration": (None, date(2005, 6, 3)),
            "validation": (date(2005, 6, 6), date(2005, 9, 30)),
            "used": (date(2005, 10, 3), date(2005, 12, 30)),
        })  # fmt: skip
        first, last = tool.segment_window(ctx, "exploration", spec)
        assert sessions[first - 1] == date(2005, 3, 7)  # not 01-14 (before the start)
        assert sessions[last] == date(2005, 6, 3)
        # notice 2's T (06-03) is the exploration's last session: its T+1
        # (06-06) is the validation's, so only the validation buys it
        explored = tool.plan_al1(ctx, first, last)
        assert [e["source_doc_id"] for e in explored.windows] == ["1"]
        first, last = tool.segment_window(ctx, "validation", spec)
        assert sessions[first] == date(2005, 6, 6)
        validated = tool.plan_al1(ctx, first, last)
        assert [e["source_doc_id"] for e in validated.windows] == ["2"]
    # a review without site_file_date between the segment's nominal start and
    # the first window's T is listed with ``since`` (建議 3)
    ctx.notices.append(notice("s", date(2005, 3, 2), None, [change("TW50", "1")]))
    ctx.notices.sort(key=lambda n: (n.announced, n.doc_id))
    with pytest.MonkeyPatch.context() as m:
        m.setattr(
            tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2005, 6, 3))}
        )
        first, last = tool.segment_window(ctx, "exploration", spec)
    assert sessions[first - 1] == date(2005, 3, 7)
    assert tool.plan_al1(ctx, first, last).skipped == []
    since = tool.plan_al1(ctx, first, last, since=date(2005, 3, 1)).skipped
    assert [(e["source_doc_id"], e["reason"]) for e in since] == [
        ("s", "site_file_null")
    ]


def quote_of(prices: dict[tuple[int, int], tuple[float, float]], locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_account_by_hand():
    """第 6 點: each name the cash at T+1's open ÷ n; a name not bought (limit
    up or no bar) is skipped, its share left in cash, not replaced; all sold
    at the sale day's close, cash between the windows; the population on the
    same T+1 and sale days."""

    prices = {(i, s): (10.0, 10.0 + s) for i in (1, 2, 3, 4, 5) for s in range(1, 9)}
    del prices[(4, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 4], 5: [3]},
                              population={1: [1, 2, 5], 5: [3, 5]},
                              dues={1: 2, 5: 6})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AL1", planned, 1, 8
    )
    first, second = mine.positions
    assert (first.instrument_id, first.bought, first.sold, first.how) == (
        1,
        1,
        2,
        "close",
    )
    assert first.cost == pytest.approx(1 / 3)  # n = 3, two shares stay cash
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    cash = 1 - 1 / 3 + first.proceeds
    assert mine.equity[2 - 1] == pytest.approx(cash)  # sold at day 2's close
    assert mine.equity[3 - 1] == mine.equity[4 - 1] == pytest.approx(cash)  # cash
    assert (second.instrument_id, second.bought, second.sold) == (3, 5, 6)
    assert second.cost == pytest.approx(cash)  # n = 1: all the cash
    assert mine.equity[7 - 1] == mine.equity[8 - 1]  # after the sale: cash
    p = population.positions
    assert [(x.instrument_id, x.bought, x.due) for x in p] == [
        (1, 1, 2), (5, 1, 2), (3, 5, 6), (5, 5, 6),
    ]  # fmt: skip
    assert p[0].cost == pytest.approx(1 / 3) and population.counts["limit_up"] == 1


def test_the_judgement_is_on_every_day_of_the_segment(monkeypatch):
    """第 6 點: the excess and t are the whole segment's daily returns less the
    population's, the cash days between the windows 0 on both sides."""

    sessions = weekdays(date(2016, 3, 1), 12)
    prices = {
        (1, s): (10.0, (10, 11, 12, 12, 12, 12, 13, 14, 14, 14)[s - 1])
        for s in range(1, 11)
    }
    prices.update({(2, s): (10.0, 10.0 + 0.5 * s) for s in range(1, 11)})
    plan = tool.Plan(picks={1: [1], 6: [1]}, population={1: [1, 2], 6: [1, 2]},
                     dues={1: 3, 6: 8},
                     windows=[{"buy_date": sessions[1].isoformat(), "names": 1},
                              {"buy_date": sessions[6].isoformat(), "names": 1}])  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 10))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_al1", lambda *a, **k: plan)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices))  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AL1", "exploration")
    mine, population = result["_equity"]
    a, b = pr.daily_returns(mine), pr.daily_returns(population)
    assert len(a) == len(b) == 10  # every session of the segment, not the windows'
    for cash_day in (3, 4, 8, 9):  # 0-based returns of sessions 4, 5, 9, 10
        assert a[cash_day] == 0.0 and b[cash_day] == 0.0
    assert result["excess"][tool.POPULATION] == pr.excess_metrics(
        [x - y for x, y in zip(a, b)]
    )
    assert result["excess"][tool.POPULATION]["days"] == 10
    # the listed facts: invested at T+1's close, nothing not bought
    w = result["windows"][0]
    assert (w["limit_up"], w["not_tradable"]) == (0, 0)
    assert 0 < w["invested"] <= 1
    row = tool._row(result)
    assert (row["windows"], row["skipped"], row["names"]) == (2, 0, 1)


def test_the_window_facts_count_the_names_not_bought():
    sessions = weekdays(date(2016, 3, 1), 6)
    prices = {(i, s): (10.0, 11.0) for i in (1, 2) for s in range(1, 5)}
    plan = tool.Plan(
        picks={1: [1, 2, 3]}, windows=[{"buy_date": sessions[1].isoformat()}]
    )
    mine = SimpleNamespace(invested=[0.5, 0.0, 0.0, 0.0])
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions),
                          quote=quote_of(prices, locked={(2, 1)}))  # fmt: skip
    tool.window_facts(ctx, plan, mine, 1, 4)
    w = plan.windows[0]
    assert (w["limit_up"], w["not_tradable"], w["invested"]) == (1, 1, 0.5)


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
        (3.410, "前瞻觀察"),  # round 26's threshold is not this round's
        (3.416, "前瞻觀察"),
        (3.417, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_417(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

SESSIONS = 700
HOLIDAY = date(2005, 6, 17)  # a Friday with no session: an effective_date on it
STOCKS = range(1, 31)
ILLIQUID = 7  # 100 lots a day: never in the population
LOCKED = 10  # +7% locked limit up on doc 101's T+1 (2005-03-08)
DELISTED = {31: 300, 32: 550}  # the last bar's index
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2005, 1, 3), SESSIONS, holidays={HOLIDAY})


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    days = trading_days()
    if i == LOCKED:
        lock = days.index(date(2005, 3, 8))
        return [(50.0,) * 4 if t < lock else (53.5,) * 4 for t in range(SESSIONS)]
    out, previous = [], 50.0 + i
    for t in range(SESSIONS):
        close = round(
            previous * (1 + (i - 15) * 0.0002 + 0.002 * (i % 9) * noise(i, t)), 2
        )
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def notice_rows() -> list[dict]:
    """The reviews: codes and dates written here (第 2～5 點's cases)."""

    days = trading_days()

    def at(k: int) -> date:
        return days[k]

    docs = [
        # (doc, kind, announced, site_file, rows: (code, symbol, id, action, effective))
        ("100", "periodic", date(2005, 1, 13), date(2005, 1, 13),
         [("TW50", "S1", 1, "add", date(2005, 1, 21))]),  # T before 2005-03-01
        ("101", "periodic", date(2005, 3, 3), date(2005, 3, 4),  # the site a day later
         [("TW50", "S1", 1, "add", date(2005, 3, 18)), ("TW50", "S2", 2, "add", date(2005, 3, 18)),
          ("TW50", "S10", LOCKED, "add", date(2005, 3, 18)),
          ("TW50", "S31", 31, "add", date(2005, 3, 18)),
          ("TW50", "9999", None, "add", date(2005, 3, 18)),
          ("TWMC100", "S3", 3, "add", date(2005, 3, 18)),
          ("TWMC100", "S5", 5, "add", date(2005, 3, 18)),
          ("TW50", "S5", 5, "delete", date(2005, 3, 18)),  # 5 moved down
          ("TWMC100", "S7", ILLIQUID, "add", date(2005, 3, 18)),
          ("TW50", "S6", 6, "reserve", None)]),
        ("900", "ad_hoc", date(2005, 3, 3), date(2005, 3, 4),
         [("TW50", "S8", 8, "add", date(2005, 3, 7))]),
        # the site on a Saturday, effective on the holiday: sold 06-16
        ("102", "periodic", date(2005, 6, 3), date(2005, 6, 4),
         [("TW50", f"S{i}", i, "add", HOLIDAY) for i in (*range(1, 7), *range(8, 24))]),
        ("103", "periodic", date(2005, 9, 1), date(2005, 9, 1),  # late
         [("TW50", "S4", 4, "add", date(2005, 9, 2))]),
        ("104", "periodic", date(2005, 12, 1), None,  # no site_file_date
         [("TW50", "S4", 4, "add", date(2005, 12, 16))]),
        ("105", "periodic", date(2006, 3, 2), date(2006, 3, 2),  # mixed effective dates
         [("TW50", "S4", 4, "add", date(2006, 3, 17)),
          ("TWMC100", "S9", 9, "add", date(2006, 3, 24))]),
        ("106", "periodic", date(2006, 6, 1), date(2006, 6, 1),
         [("TW50", "S11", 11, "add", date(2006, 6, 16)),
          ("TWMC100", "S12", 12, "add", date(2006, 6, 16))]),
        # T is days[478], the sale day days[484]: after the exploration's end
        ("107", "periodic", at(477), at(477), [("TW50", "S13", 13, "add", at(485))]),
        ("108", "periodic", at(500), at(500),
         [("TW50", "S14", 14, "add", at(510)), ("TWMC100", "S15", 15, "add", at(510))]),
        ("109", "periodic", at(560), at(560), [("TW50", "S16", 16, "add", at(570))]),
        ("110", "periodic", at(600), at(600), [("TW50", "S17", 17, "add", at(610))]),
        # only a reserve row: counted by year, not bought (no add row)
        ("111", "periodic", date(2006, 9, 1), date(2006, 9, 1),
         [("TW50", "S18", 18, "reserve", None)]),
    ]  # fmt: skip
    out = []
    for doc, kind, announced, site, rows in docs:
        for code, symbol, instrument_id, action, effective in rows:
            out.append(
                {"index_code": code, "symbol": symbol, "instrument_id": instrument_id,
                 "name_in_source": symbol, "action": action, "review_kind": kind,
                 "announced_date": announced.isoformat(),
                 "site_file_date": None if site is None else site.isoformat(),
                 "effective_date": None if effective is None else effective.isoformat(),
                 "source": "test", "source_doc_id": doc,
                 "data_as_of": announced.isoformat(), "raw_payload_id": 1,
                 "collected_at": "2026-12-03 00:00:00"}
            )  # fmt: skip
    return out


def build(path_: Path, with_changes: bool = True) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED]
    status = {i: "delisted" for i in DELISTED}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": "TWSE", "symbol": f"S{i}", "name": f"N{i}",
                 "instrument_type": "stock", "status": status.get(i, "active")}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
        for i in ids:
            prices = path(i)
            for t, day in enumerate(days):
                if t > DELISTED.get(i, SESSIONS):
                    break
                open_, high, low, close = prices[t]
                volume = (
                    100_000
                    if i == ILLIQUID
                    else 2_000_000 + 10_000 * i + 5_000 * (t % 7)
                )
                bars.append(
                    {"instrument_id": i, "trading_date": day, "open": open_, "high": high,
                     "low": low, "close": close, "adj_close": close, "volume": volume,
                     "turnover": close * volume, "turnover_status": "available",
                     "source": "test", "is_suspended": False}
                )  # fmt: skip
        for t, day in enumerate(days):
            level = 6000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        if with_changes:
            columns = list(notice_rows()[0])
            db.execute(
                text(
                    f"insert into index_constituent_changes ({', '.join(columns)}) "
                    f"values ({', '.join(':' + c for c in columns)})"
                ),
                notice_rows(),
            )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round28") / "stock.db")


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
    return one_process(lambda: tool.load(fixture_db, date(1990, 1, 1), days[479], raw))


def test_the_reviews_read_are_the_periodic_adds_and_deletes(loaded):
    days = trading_days()
    assert set(loaded.load_seconds) == {"panel", "notices", "statuses"}
    assert loaded.tables == {"index_constituent_changes": True}
    # ad_hoc (900) is not read; nothing announced after the end
    assert [n.doc_id for n in loaded.notices] == [
        "100",
        "101",
        "102",
        "103",
        "104",
        "105",
        "106",
        "111",
        "107",
    ]
    assert all(n.announced <= days[479] for n in loaded.notices)
    assert loaded.notices[7].rows == []  # 111: the reserve row is not kept
    d101 = loaded.notices[1]
    assert d101.site_file == date(2005, 3, 4) and d101.later == date(2005, 3, 4)
    assert {r.action for r in d101.rows} == {"add", "delete"}  # reserve not read
    assert "S6" not in {r.symbol for r in d101.rows}
    assert loaded.notices[4].site_file_null and loaded.notices[4].later is None
    assert loaded.statuses[31] == "delisted"


def test_the_windows_on_the_copy(loaded):
    """The buy days, sale days and members on the copy: 2005-03-04's file
    (a day after the text) gives T 03-07; the holiday's effective date
    sells on 06-16; the limit-up at +7% (before 2015-05-29) is counted."""

    sessions = loaded.panel.sessions
    assert HOLIDAY not in sessions
    found = {w.notice.doc_id: w for w in tool.windows(loaded)}
    w101 = found["101"]
    assert sessions[w101.at] == date(2005, 3, 7)
    assert sessions[w101.sale] == date(2005, 3, 17)
    w102 = found["102"]
    assert sessions[w102.at] == date(2005, 6, 6)
    assert sessions[w102.sale] == date(2005, 6, 16)
    assert found["103"].reason == "late"
    assert found["104"].reason == "site_file_null"
    assert found["105"].reason == "effective_unclear"
    spec = tool.HYPOTHESES["AL1"]
    first, last = tool.segment_window(loaded, "exploration", spec)
    assert sessions[first - 1] == date(
        2005, 3, 7
    )  # 100's T (01-14) is before the start
    plan = tool.plan_al1(loaded, first, last)
    w = plan.windows[0]
    assert (w["tw50"], w["twmc100"], w["downward"], w["null_id"]) == (5, 2, 1, 1)
    # 1, 2, 10, 31, 3 in the population; 7 is not; 9999 is NULL
    assert (w["in_population"], w["not_in_population"], w["names"]) == (5, 1, 5)
    assert w["delisted"] == 1  # 31
    assert sorted(plan.picks[first]) == [1, 2, 3, LOCKED, 31]
    assert len(plan.picks[sessions.index(date(2005, 6, 7))]) == 20  # 22 members
    q = loaded.quote(LOCKED, first)
    assert q.tradable and q.locked_up  # 50 → 53.5 is +7%, the limit then
    assert er.daily_limit(date(2005, 3, 8)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)


def compressed(monkeypatch, tmp_path: Path) -> None:
    days = trading_days()
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[479]),
            "validation": (days[480], days[580]),  # the 108, 109 windows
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AL1") -> int:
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
    data["hypotheses"]["AL1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round28_al1_research", "1193", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (28, 2, 79)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.417)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AL1"]
    assert row["engine"] == "events" and row["windows"] == 4 and row["skipped"] == 4
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 2 個、累計 79 個" in text_ and "驗證段 t ≥ 3.417" in text_
    for key in ("summary_only", "AL1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AL1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AL1", "round28_al1_research", 28, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AL1" / file).is_file(), file
    summary = (out / "AL1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AL1_survivor"]
    assert tool.DEGENERATE["AL1"] in summary and tool.LIMITS["AL1"] in summary
    assert tool.OVERLAP_NOTE["listed"] in summary
    assert "## 每個窗口" in summary and "T+1 已是或晚於賣出日" in summary
    assert "（期末未賣）" in summary  # 107
    tables = read_json(out / "AL1" / "tables.json")
    w101 = tables["windows"][0]
    assert (w101["buy_date"], w101["sale_date"], w101["limit_up"]) == (
        "2005-03-08", "2005-03-17", 1,
    )  # fmt: skip
    picks = (out / "AL1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert (
        picks[0]
        == "signal_date,rank,exchange,symbol,source_doc_id,index_code,sale_date,delisted,tie"
    )
    trades = (out / "AL1" / "trades.csv").read_text(encoding="utf-8")
    on = [line.split(",")[2] for line in trades.splitlines() if ",2005-03-08," in line]
    assert sorted(on) == [
        "S1",
        "S2",
        "S3",
        "S31",
    ]  # S10 limit up: not bought, not replaced
    equity = (out / "AL1" / "equity.csv").read_text(encoding="utf-8").splitlines()
    assert equity[1].startswith("2005-03-08,")  # T+1 of the first window


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AL1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AL1,AL2") == 2
    assert any("AL2 not registered" in line for line in refused(capsys))


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table index_constituent_changes")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no index_constituent_changes table" in line for line in refused(capsys))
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
    data["hypotheses"]["AL1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_417(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AL1", "round28_al1_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AL1"]
    assert validation["min_t"] == 3.417
    tables = read_json(tmp_path / "validation" / "AL1" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.417
    days = trading_days()
    assert tables["window"]["first_signal"] == days[501].isoformat()  # 108's T
    # 107 (T in the exploration) is not bought here
    assert [w["source_doc_id"] for w in tables["windows"]] == ["108", "109"]
    assert validation["read_until"] == days[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.417（沒有 t 下限）" in text_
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

    def spy(db, start, end, raw_dir, **kwargs):
        alive = [ref() is not None for _s, _e, ref, _a in loads]
        ctx = real_load(db, start, end, raw_dir, **kwargs)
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
    assert validation["hypotheses"]["AL1"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AL1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AL1" / "used" / file).is_file(), file


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real_load = tool.load
    ends = []

    def spy(db, start, end, raw_dir, **kwargs):
        ends.append(end)
        return real_load(db, start, end, raw_dir, **kwargs)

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
    for word in ("excess", "absolute", "verdict", "equity", '"invested"', "limit_up"):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert body["tables"] == {"index_constituent_changes": True}
    days = trading_days()
    assert body["read_until"] == days[479].isoformat()
    assert body["notices_until"] == days[699].isoformat()
    notices = {r["source_doc_id"]: r for r in body["notices"]["notices"]}
    # every periodic review of the table (the dates and counts after the
    # exploration's end too), the ad_hoc one not
    assert sorted(notices) == [str(n) for n in range(100, 112)]
    assert notices["111"]["reason"] == "no_adds" and notices["111"]["tw50"] == 0
    assert [r["source_doc_id"] for r in body["notices"]["years"]["2006"]] == [
        "105", "106", "111", "107", "108",
    ]  # fmt: skip
    d101 = notices["101"]
    assert (d101["signal_date"], d101["buy_date"], d101["sale_date"], d101["days"]) == (
        "2005-03-07", "2005-03-08", "2005-03-17", 8,
    )  # fmt: skip
    assert (d101["tw50"], d101["twmc100"], d101["downward"], d101["null_id"]) == (
        5,
        2,
        1,
        1,
    )
    assert (d101["in_population"], d101["not_in_population"]) == (5, 1)
    assert notices["100"]["before_start"] and not d101["before_start"]
    assert notices["108"]["signal_date"] is None and notices["108"]["tw50"] == 1
    assert notices["108"]["in_population"] is None
    assert (
        notices["104"]["site_file_null"]
        and notices["104"]["reason"] == "site_file_null"
    )
    unclear = body["notices"]["unclear_rows"]
    assert [(r["source_doc_id"], r["symbol"], r["effective_date"]) for r in unclear] == [
        ("105", "S4", "2006-03-17"), ("105", "S9", "2006-03-24"),
    ]  # fmt: skip
    years = body["notices"]["years"]
    assert [r["source_doc_id"] for r in years["2005"]] == [
        "100",
        "101",
        "102",
        "103",
        "104",
    ]
    assert set(body["seconds"]) >= {"buy_day", "sale_day", "members", "population"}
    row = body["hypotheses"]["AL1"]
    assert [w["source_doc_id"] for w in row["windows"]] == ["101", "102", "106", "107"]
    assert {e["source_doc_id"]: e["reason"] for e in row["skipped"]} == {
        "103": "late", "104": "site_file_null", "105": "effective_unclear", "111": "no_adds",
    }  # fmt: skip
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "notices", "statuses"}
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "## 耗時" in md and "峰值記憶體" in md and "## 依年的定審公告份數" in md
    assert "| 2005 | 5（不是 4 份） |" in md
    assert "## `site_file_date` 是 NULL 的公告：1 份" in md and "- 104（" in md
    assert "| 105 | TWMC100 | S9 | 2006-03-24 |" in md
    assert "買進日" in md and "賣出日" in md and "納入股" in md
    assert tool.DEGENERATE["AL1"] in md
    for line in tool.COVERAGE_NOTES:
        assert line in md


def test_coverage_only_lists_a_missing_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table index_constituent_changes")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"] == {"index_constituent_changes": False}
    assert body["notices"]["notices"] == []
    assert "`index_constituent_changes` 沒有（沒有窗口）" in (
        out / "coverage.md"
    ).read_text(encoding="utf-8")


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AL1"])  # fmt: skip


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
