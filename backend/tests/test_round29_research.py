"""tools/research/round29_research.py: the registered AM1 (#1207).

The registered numbers (N, start, thresholds) are asserted as written in
docs/spec/evidence.md 第二十九輪：AM1.  The event days (AL2's, imported), the
feature and the account are checked on hand-made rows (the expected numbers
worked out in the test); the gate ("each once") and the reports run on a
synthetic copy on a compressed calendar (``compressed``): the segments and the
floors are moved into the fixture's 700 sessions, everything else is the
registered one.  The companies are made up: only ids and counts.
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
from datetime import date, datetime, timedelta
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    CorporateAction,
    IngestionRun,
    InsiderHoldingsMonthly,
    Instrument,
    MarketBar,
    RawPayload,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1207#issuecomment-1"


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
al2 = _tool("round28_al2_research")
tool = _tool("round29_research")
NAMES = ("AM1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    for name in ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
                 "round28_al1_research", "round28_al2_research"):  # fmt: skip
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    am1 = h["AM1"]
    assert am1["engine"] == "events"
    assert am1["keys"] == (("mgr_own", "high"),)
    assert (am1["top"], am1["hold"], am1["start"]) == (
        20, "next_event", ("month", date(2007, 12, 1)),
    )  # fmt: skip
    assert am1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1, 29, 1, 80,
    )  # fmt: skip
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.421
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(80), 3) == 3.421
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "3eef1ac6" and tool.DESIGN == "1207"
    assert "3eef1ac680a3579fb29300d633daf241b3ee1f4c".startswith(
        tool.REGISTRATION_COMMIT
    )
    # backend/app/models.py InsiderHoldingsMonthly
    columns = InsiderHoldingsMonthly.__table__.columns
    for name in (tool.MANAGER, tool.ISSUED, tool.DIRECTOR_PCT, tool.MONTH, tool.AS_OF,
                 tool.MARKET):  # fmt: skip
        assert name in columns, name
    assert tool.HOLDINGS_TABLE == InsiderHoldingsMonthly.__tablename__
    assert (tool.HOLDINGS_SOURCE, tool.MARKETS) == ("siis_irb110", ("sii", "otc"))
    assert (tool.ISSUED_MIN, tool.BUY_MIN) == (0, 0.0)
    assert tool.MISSING_ORDER == ("rows", "manager", "issued")
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert (tool.AM2_TOP, tool.AM2_KEYS) == (20, (("director_held_pct", "high"),))
    # AL2's event days, imported, not rewritten (第 3 點、實作釋義「AM1 的事件日」)
    assert tool.load_files is al2.load_files
    assert tool.load_runs is al2.load_runs
    assert tool.month_events is al2.month_events
    assert (tool.EVENT_DAY_RULE, tool.NO_FILE_RULE, tool.NOT_LATER_RULE) == (
        al2.EVENT_DAY_RULE, al2.NO_FILE_RULE, al2.NOT_LATER_RULE,
    )  # fmt: skip
    assert {"load_files", "load_runs"} <= set(tool.load.__code__.co_names)
    assert "month_events" in inspect.getsource(tool.Context)
    # the other imports
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.delisted_by_year is r23.delisted_by_year
    assert tool._timed is r23._timed
    assert {"load_context", "load_statuses"} <= set(tool.load.__code__.co_names)
    assert "simulate_events" in tool.engines.__code__.co_names
    assert "ex.turnover_60(" in inspect.getsource(tool.turnover_of)
    assert "r5.order_key(" in inspect.getsource(tool.plan_events)
    assert "r5.order_key(" in inspect.getsource(tool.am2_names)
    assert "r10.overlap_share(" in inspect.getsource(tool.plan_events)


def _swap(key: str, value):
    return {"AM1": {**tool.HYPOTHESES["AM1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1207 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.421
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.417),
        # AM1: the table, source and fields, the formula, the row read
        (tool, "HOLDINGS_TABLE", "insider_pledges_monthly"),
        (tool, "HOLDINGS_SOURCE", "siis_irb130"),
        (tool, "MANAGER", "major_holder_held"),
        (tool, "ISSUED", "director_held"),
        (tool, "MONTH", "data_as_of"),
        (tool, "AS_OF", "collected_at"),
        (tool, "MARKET", "source"),
        (tool, "MGR_OWN", "manager_held(m) / director_held(m)"),
        (tool, "READ_RULE", "the row of month m of the instrument's own market"),
        # the event days: AL2's tool and rules, both markets, the start
        (al2, "VERSION", 2),
        (al2, "EVENT_DAY_RULE", "the first session on or after data_as_of"),  # in AL2's
        (tool, "EVENT_DAY_RULE", "the first session on or after data_as_of"),
        (tool, "NO_FILE_RULE", "a month with one market's file has an event day"),
        (tool, "NOT_LATER_RULE", "every event day rebalances"),
        (tool, "MARKETS", ("sii",)),
        (tool, "START_MONTH", date(2008, 1, 1)),
        (tool, "HYPOTHESES", _swap("start", ("month", date(2007, 11, 1)))),
        # the missing reasons, their order, ≤ 0, no ex-right rule
        (tool, "MISSING_ORDER", ("manager", "rows", "issued")),
        (tool, "MANAGER_RULE", "manager_held NULL or 0"),
        (tool, "ISSUED_RULE", "shares_issued NULL"),
        (tool, "ISSUED_MIN", -1),
        (tool, "EXRIGHT_RULE", "a stock dividend's ex-right day in m: missing"),
        # only > 0, high first, N 20, held to the next event day, T+1's open
        (tool, "BUY_MIN", -1.0),
        (tool, "HYPOTHESES", _swap("keys", (("mgr_own", "low"),))),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("hold", 60)),
        (tool, "ORDER", "low first"),
        # both markets together, financials not left out (PR #1204 必修 1)
        (tool, "ORDER", tool.ORDER.replace("both markets ranked together", "each market alone")),
        (tool, "ORDER", tool.ORDER.replace("financials not left out", "financials left out")),
        (tool, "SHORT_RULE", "filled by the hash"),
        (tool, "SALE", "at T'+1's open"),
        (ex, "VERSION", 3),  # simulate_events' and turnover_60's tool
        (ex, "EVENT_DAY", 11),  # in explore_research's own hash
        (ex, "TURNOVER_WINDOW", 20),
        (ex, "TURNOVER_AVAILABLE", "any"),
        # the listed parts: turnover, AM2's order, the overlap
        (tool, "TURNOVER", "turnover_20"),
        (tool, "TURNOVER_RULE", "the rank from the largest"),
        (tool, "LOW_SHARE", 0.1),
        (tool, "DIRECTOR_PCT", "director_held"),
        (tool, "AM2_TOP", 10),
        (tool, "AM2_KEYS", (("director_held_pct", "low"),)),
        (tool, "AM2_RULE", "a missing value first"),
        (r10, "VERSION", 2),
        (tool, "RUN_TYPE", "insider_backfill"),
        (tool, "RUN_FEED", "irb130"),
        (tool, "RUN_KEY", "insider_backfill:{feed}:{period}:{market}"),
        (tool, "MONTH_KINDS", {**tool.MONTH_KINDS, "not_later": "調倉"}),
        (tool, "DELISTED_STATUSES", ("delisted",)),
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
        (tool, "CUMULATIVE", 79),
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


# AC-1: the values #1194 AC-1 listed (test_round28_al2_research.FROZEN) and
# round28_al2_research's when PR #1204 was merged into master (f9a1eafe).
# forward_watch's F2 row reads round10_research's hash, its P2 row
# round15_research's and its A1 row round17_research's; AM1 reads
# explore_research (simulate_events, turnover_60), round28_al2_research (the
# event days), round15 (the statuses), round23 (the members by year) and
# round10 (the overlap).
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round15_research", "round17_research", "round23_research",
     None],
)  # fmt: skip
def test_the_tools_am1_reads_are_the_ledgers(name):
    """AC-1: the hashes AM1 and forward_watch read are the ones in the public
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
    section = doc.split("**第二十九輪 AM1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    section = section.split("\n**第三十", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.421 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round29_research.py" in section
    assert "本輪 1 個、累計 80 個" in section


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


M = date(2016, 6, 1)  # month m
T = date(2016, 7, 25)  # its event day


def holding(manager=30_000, issued=1_000_000, pct=10.0, market="sii",
            as_of=date(2016, 7, 20), month=M):  # fmt: skip
    return tool.Holding(month, manager, issued, pct, market, as_of)


def own_of(row=None, day=T, month=M):
    holdings = {} if row is None else {1: {row.month: row}}
    return tool.mgr_own(ctx_of(holdings=holdings), item_of(), day, month)


def test_mgr_own_by_hand():
    """AM1 第 4 點: manager_held ÷ shares_issued of month m's row."""

    got = own_of(holding())
    assert (got.value, got.reason) == (0.03, None)
    # 0: a value (not listed by 第 6 點), not missing
    assert (own_of(holding(manager=0)).value, own_of(holding(manager=0)).reason) == (
        0.0, None,
    )  # fmt: skip
    # the row of month m, any market: an OTC company moved to TWSE that month
    # is in the TWSE (sii) report, a TWSE one moved to OTC in the otc one
    assert own_of(holding(market="otc")).value == 0.03
    # a row made on T is not known on T; one made the day before is
    assert own_of(holding(as_of=T)).reason == "rows"
    assert own_of(holding(as_of=T - timedelta(days=1))).value == 0.03
    # only month m: May's row is not carried forward
    assert own_of(holding(month=date(2016, 5, 1))).reason == "rows"


def test_the_missing_reasons_in_the_registered_order():
    """AM1 第 5 點: no row (a TDR has none), manager_held NULL, shares_issued
    NULL or ≤ 0; the first only; no ex-right rule (the context has no stock
    dividend at all: 第 5 點 a level, unlike AL2)."""

    assert own_of(None).reason == "rows"  # a listed TDR: not in the report
    assert own_of(holding(manager=None)).reason == "manager"
    for row in (holding(issued=None), holding(issued=0), holding(issued=-5)):
        assert own_of(row).reason == "issued", row
    # two reasons at once: only the first is counted
    assert own_of(holding(manager=None, issued=0)).reason == "manager"
    assert own_of(holding(manager=None, as_of=T)).reason == "rows"
    assert not hasattr(tool.Context, "dividends") and "exrights" not in (
        tool.Context.__dataclass_fields__
    )
    # AM2's value is the same row's director_held_pct; none without the row
    assert tool.director_pct(own_of(holding(manager=None))) == 10.0
    assert tool.director_pct(own_of(holding(pct=None))) is None
    assert tool.director_pct(own_of(None)) is None


def test_the_turnover_rank_share_by_hand():
    """第 11 點 (TURNOVER_RULE): (below + 1) ÷ n; ties share the lower rank."""

    shares = tool.turnover_shares({1: 50.0, 2: 10.0, 3: 30.0, 4: 30.0, 5: 90.0})
    assert shares == {1: 0.8, 2: 0.2, 3: 0.4, 4: 0.4, 5: 1.0}
    assert tool.turnover_shares({}) == {}
    summary = tool.turnover_summary({"2016": [0.2, 0.4, 1.0], "2017": [0.1]})
    assert (summary["names"], summary["median"], summary["low"]) == (
        4,
        pytest.approx(0.3),
        2,
    )
    assert summary["years"]["2016"] == {"names": 3, "median": 0.4, "low": 1,
                                        "low_share": pytest.approx(1 / 3)}  # fmt: skip
    assert tool.turnover_summary({})["median"] is None


def file_of(as_of: date, rows: int = 10):
    return al2.MonthFile(as_of, as_of, rows)


def test_the_event_days_are_al2s():
    """第 3 點, 實作釋義「AM1 的事件日」: AL2's month_events itself (the same
    files give the same T); a month with a market missing has none and the
    positions are held to the next one."""

    sessions = weekdays(date(2016, 1, 4), 200)
    jan, feb, mar = (date(2016, m, 1) for m in (1, 2, 3))
    files = {
        ("sii", jan): file_of(date(2016, 2, 18)), ("otc", jan): file_of(date(2016, 2, 22)),
        ("sii", feb): file_of(date(2016, 3, 18)),  # otc of Feb: none
        ("sii", mar): file_of(date(2016, 4, 20)), ("otc", mar): file_of(date(2016, 4, 20)),
    }  # fmt: skip
    ctx = ctx_of(files=files)
    ctx.base.market.panel.sessions[:] = sessions
    events, records = ctx.events
    assert (events, records) == al2.month_events(files, sessions)
    assert [(sessions[at], m) for at, m in events] == [
        (date(2016, 2, 23), jan), (date(2016, 4, 21), mar),
    ]  # fmt: skip
    assert records == [{"month": feb, "kind": "no_file", "markets": ["otc"]}]


def planning_ctx(sessions, files, holdings=None, statuses=None, symbols=None,
                 runs=None):  # fmt: skip
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols=symbols or {}),
        seconds=Counter(),
        statuses=statuses or {},
        holdings=holdings or {},
        files=files,
        runs=runs or {},
    )
    ctx.events = tool.month_events(files, sessions)
    return ctx


def test_am1_ranks_only_the_positive_high_first_with_the_listed_counts(monkeypatch):
    """AM1 第 6、11 點: > 0 only, high first, ties by the hash, both markets
    together, a financial one not left out; each missing reason counted; the
    markets of the list, the turnover rank shares, AM2's order and the
    overlap, the delisted."""

    sessions = weekdays(date(2016, 1, 4), 250)
    items = {i: item_of(i) for i in range(1, 13)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    jun, jul = date(2016, 6, 1), date(2016, 7, 1)
    files = {(market, m): file_of(date(m.year, m.month + 1, 20))
             for market in ("sii", "otc") for m in (jun, jul)}  # fmt: skip
    rows = {
        1: holding(manager=3000, pct=5.0),  # 0.003
        2: holding(manager=1500, issued=500_000, pct=None, market="otc"),  # 0.003, tie
        3: holding(manager=5000, pct=1.0),  # 0.005 (a bank: not left out)
        4: holding(manager=0, pct=40.0),  # 0: not listed, not missing
        6: holding(manager=None, pct=30.0),
        7: holding(issued=0, pct=20.0),
        10: holding(manager=1000, issued=None, pct=50.0),
        11: holding(manager=2000, market="otc", pct=2.0),  # 0.002
        12: holding(manager=9000, pct=4.0),  # 0.009
    }  # 5, 8, 9: no row
    holdings = {i: {jun: row} for i, row in rows.items()}
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"S{i}", f"N{i}") for i in items}
    # turnover_60: 2..11 at 200..1100, 12 at 1 (the smallest), 1 none
    turnover = {i: 100.0 * i for i in items if i not in (1, 12)}
    turnover[12] = 1.0
    monkeypatch.setattr(
        tool, "turnover_of", lambda c, item, k: turnover.get(item.instrument_id)
    )
    ctx = planning_ctx(sessions, files, holdings, {6: "delisted", 9: "transferred"},
                       symbols)  # fmt: skip
    t_jun = sessions.index(date(2016, 7, 21))
    t_jul = sessions.index(date(2016, 8, 22))
    last = sessions.index(date(2016, 9, 30))
    planned = tool.plan_events(ctx, "AM1", t_jun + 1, last)
    ties = sorted((1, 2), key=lambda i: pr.tie_break(date(2016, 7, 21), i))
    assert planned.picks[t_jun + 1] == [12, 3, *ties, 11]
    assert planned.picks[t_jul + 1] == []  # no July row: everyone missing
    assert planned.dues == {t_jun + 1: t_jul, t_jul + 1: last + 1}
    event = planned.rebalances[0]
    assert (event["signal_date"], event["month"], event["as_of_sii"]) == (
        "2016-07-21", "2016-06", "2016-07-20",
    )  # fmt: skip
    counts = {k: event[k] for k in ("members", "valued", "positive", "zero",
                                    "negative", "rows", "manager", "issued", "issued_null",
                                    "issued_low")}  # fmt: skip
    assert counts == {"members": 12, "valued": 6, "positive": 5, "zero": 1,
                      "negative": 0, "rows": 3, "manager": 1, "issued": 2, "issued_null": 1,
                      "issued_low": 1}  # fmt: skip
    assert (event["names"], event["twse"], event["tpex"]) == (5, 3, 2)
    assert (event["delisted"], event["delisted_missing"]) == (2, 2)
    # turnover rank shares among the 11 valued: 12 → 1/11, 2 → 2/11, 3 → 3/11,
    # 11 → 1; 1 has none; ≤ 0.2: 12 and 2
    assert (event["turnover_valued"], event["turnover_low"]) == (4, 2)
    assert event["turnover_median"] == pytest.approx(5 / 22)
    # AM2: director_held_pct high first, missing last: 10, 4, 6, 7, 1, 12, 11,
    # 3, then the missing (2 and the rows-less 5, 8, 9) by the hash: all 12
    # are in its top 20, so the 5 names are all common
    assert (event["am2_names"], event["am2_common"]) == (12, 5)
    assert event["overlap"] == {"AM2": 1.0}
    assert planned.rebalances[1]["overlap"] == {"AM2": None}  # AM1 has no list
    assert planned.overlap == {"AM1_AM2": {"2016": [1.0]}}
    assert sorted(planned.turnover["2016"]) == pytest.approx(
        [1 / 11, 2 / 11, 3 / 11, 1]
    )
    picks = [r for r in planned.rows if r["signal_date"] == "2016-07-21"]
    assert [r["mgr_own"] for r in picks] == [0.009, 0.005, 0.003, 0.003, 0.002]
    assert (picks[0]["month"], picks[0]["manager_held"], picks[0]["shares_issued"],
            picks[0]["market"], picks[0]["exchange"], picks[0]["turnover_share"]) == (
        "2016-06", 9000, 1_000_000, "sii", "TPEx", pytest.approx(1 / 11),
    )  # fmt: skip
    by_year = tool.delisted_by_year(planned.coverage)["2016"]
    assert (by_year["events"], by_year["members"], by_year["missing"]) == (2, 24, 18)
    assert (by_year["delisted"], by_year["delisted_missing"]) == (4, 4)
    zero = tool.zero_by_year(planned.coverage)["2016"]
    assert (zero["zero"], zero["zero_share"], zero["missing"]) == (1, 1 / 24, 18)
    assert (zero["rows"], zero["manager"], zero["issued"]) == (3 + 12, 1, 2)
    assert set(ctx.seconds) == {"mgr_own", "turnover_60", "am2_order"}


def test_am2s_order_and_the_overlap_by_hand(monkeypatch):
    """實作釋義「重疊比例只列出」: AM2 is the top 20 of T's population by
    director_held_pct (missing last, ties by the hash); the share's
    denominator is AM1's names."""

    sessions = weekdays(date(2016, 1, 4), 250)
    items = {i: item_of(i) for i in range(1, 31)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    monkeypatch.setattr(tool, "turnover_of", lambda c, item, k: None)
    files = {(market, M): file_of(date(2016, 7, 20)) for market in ("sii", "otc")}
    # mgr_own rises with i (30 listed, AM1 takes 11..30); director_held_pct
    # falls with i (AM2 takes 1..20): 11..20 common
    holdings = {i: {M: holding(manager=100 * i, pct=100.0 - i)} for i in items}
    ctx = planning_ctx(sessions, files, holdings)
    at = sessions.index(date(2016, 7, 21))
    planned = tool.plan_events(ctx, "AM1", at + 1, at + 10)
    assert planned.picks[at + 1] == list(range(30, 10, -1))
    event = planned.rebalances[0]
    assert (event["positive"], event["am2_names"], event["am2_common"]) == (30, 20, 10)
    assert event["overlap"] == {"AM2": 0.5}
    assert (event["turnover_valued"], event["turnover_median"]) == (0, None)
    # a tie on director_held_pct goes by the hash; a missing one is last
    rows = [(items[i], tool.Own(None, None, holding(pct=p)), pr.tie_break(T, i))
            for i, p in ((1, 7.0), (2, 7.0), (3, None), (4, 9.0))]  # fmt: skip
    ties = sorted((1, 2), key=lambda i: pr.tie_break(T, i))
    assert tool.am2_names(rows) == [4, *ties, 3]


def test_the_months_without_an_event_day_are_listed_with_the_runs(monkeypatch):
    sessions = weekdays(date(2016, 1, 4), 250)
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: [])
    may, jun, jul, aug = (date(2016, m, 1) for m in (5, 6, 7, 8))
    files = {("sii", may): file_of(date(2016, 6, 20)), ("otc", may): file_of(date(2016, 6, 20)),
             ("sii", jun): file_of(date(2016, 7, 20), 7),
             ("sii", jul): file_of(date(2016, 9, 20)), ("otc", jul): file_of(date(2016, 8, 22)),
             ("sii", aug): file_of(date(2016, 9, 19)), ("otc", aug): file_of(date(2016, 9, 19))}  # fmt: skip
    runs = {("sii", jun): "success", ("otc", jun): "not_published", ("otc", may): "success",
            ("sii", aug): "success"}  # fmt: skip
    ctx = planning_ctx(sessions, files, runs=runs)
    first = sessions.index(date(2016, 6, 21)) + 1
    last = len(sessions) - 1
    planned = tool.plan_events(ctx, "AM1", first, last)
    assert planned.event_days == 2  # May, July
    # 實作釋義「AM1 的事件日」: May's list is held across June (no file) and
    # August (not later) to July's event day, July's to the segment's end
    t_may, t_jul = (sessions.index(d) for d in (date(2016, 6, 21), date(2016, 9, 21)))
    assert planned.dues == {t_may + 1: t_jul, t_jul + 1: last + 1}
    assert planned.months == [
        {"month": "2016-06", "kind": "no_file", "rows_sii": 7, "as_of_sii": "2016-07-20",
         "run_sii": "success", "rows_otc": 0, "as_of_otc": None, "run_otc": "not_published"},
        {"month": "2016-08", "kind": "not_later", "rows_sii": 10, "as_of_sii": "2016-09-19",
         "run_sii": "success", "rows_otc": 10, "as_of_otc": "2016-09-19", "run_otc": None,
         "signal_date": "2016-09-20", "previous": "2016-09-21"},
    ]  # fmt: skip
    # a success run without a row (#1133 expects none); before the start: not listed
    ctx.runs[("otc", date(2016, 9, 1))] = "success"
    ctx.runs[("otc", date(2007, 11, 1))] = "success"
    assert tool.success_without_rows(ctx, tool.START_MONTH) == ["otc:2016-09"]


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
    """第 1、6 點: T+1's open, 1/20 of the cash each; sold at the next event
    day's close, the new list at its T+1 open; one not bought (limit up or
    no bar) is skipped, not replaced; fewer than 20 leave cash."""

    prices = {(i, s): (10.0, 10.0 + s) for i in (1, 2, 3, 4) for s in range(1, 8)}
    del prices[(4, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 4], 4: [3]}, population={1: [1, 2], 4: [3]},
                              dues={1: 3, 4: 8})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AM1", planned, 1, 7
    )
    first, second = mine.positions
    assert (first.instrument_id, first.bought, first.sold, first.how) == (
        1, 1, 3, "close",
    )  # fmt: skip
    assert first.cost == pytest.approx(0.05)  # 19/20 stays cash
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert (second.instrument_id, second.bought) == (3, 4)
    assert second.cost == pytest.approx((1.0 - 0.05 + first.proceeds) / 20)
    assert mine.equity[0] == pytest.approx(0.95 + pr.buy_units(0.05, 10.0) * 11.0)
    assert population.positions[0].cost == pytest.approx(0.5)  # 1/2 of the cash
    assert population.counts["limit_up"] == 1


def test_the_limit_is_7_percent_before_2015_06():
    """實作釋義「漲跌幅依日期」: ±7% to 2015-05-29 (#922's daily_limit)."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2015, 6, 1)) == Fraction(1, 10)
    assert tool.definitions()["limit"] == ["7/100", "2015-06-01", "1/10"]


def test_invested_and_the_overview_row_by_hand(monkeypatch):
    sessions = weekdays(date(2016, 3, 28), 6)
    prices = {(1, s): (10.0, (11.0, 12.0, 12.0, 13.0)[s - 1]) for s in (1, 2, 3, 4)}
    prices.update({(2, s): (10.0, 10.0) for s in (1, 2, 3, 4)})
    events = [{"signal_date": sessions[0].isoformat(), "names": 1, "month": "2016-02",
               "positive": 1},
              {"signal_date": sessions[2].isoformat(), "names": 2, "month": "2016-03",
               "positive": 2}]  # fmt: skip
    plan = tool.Plan(picks={1: [1], 3: [1]}, population={1: [1, 2], 3: [1, 2]},
                     dues={1: 2, 3: 5}, rebalances=events,
                     coverage={"2016": {"days": 2, "members": 4, "zero": 1,
                                        "valued": 3, "events": events}},
                     overlap={"AM1_AM2": {"2016": [0.5]}},
                     turnover={"2016": [0.1, 0.5, 0.9]})  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 4))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_events", lambda *a, **k: plan)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices), events=([], []))  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AM1", "exploration")
    units1 = pr.buy_units(0.05, 10.0)
    eq1 = 0.95 + units1 * 11.0
    assert result["rebalances"][0]["invested"] == pytest.approx(units1 * 11 / eq1)
    assert result["unsold_share"] == 0.5  # the second due after the segment
    assert result["zero"]["2016"]["zero_share"] == 0.25
    row = tool._row(result)
    assert row["names"] == 1.5
    assert row["overlap_am2"] == {"days": 1, "mean": 0.5}
    assert row["turnover_median"] == 0.5


def test_the_start_and_the_first_events_are_the_registered_ones():
    """AM1 第 8 點: month 2007-12's event day first; 2007-11's is not bought."""

    sessions = weekdays(date(2007, 10, 1), 4600)  # to 2025
    files = {}
    month = date(2007, 10, 1)
    while month <= date(2024, 12, 1):
        made = al2._next_month(month) + timedelta(days=19)
        files[("sii", month)] = files[("otc", month)] = file_of(made)
        month = al2._next_month(month)
    events, _r = tool.month_events(files, sessions)
    spec = tool.HYPOTHESES["AM1"]
    first, last = tool.segment_window(sessions, events, "exploration", spec)
    assert sessions[first - 1] == date(2008, 1, 21)  # 2007-12's file made 2008-01-20
    assert sessions[last] == date(2019, 12, 31)
    assert (sessions[first - 1], date(2007, 12, 1)) in [
        (sessions[at], m) for at, m in events
    ]
    first, _ = tool.segment_window(sessions, events, "validation", spec)
    # the first event day on or after the session before 2020-01-02
    assert sessions[first - 1] == date(2020, 1, 21)
    first, _ = tool.segment_window(sessions, events, "used", spec)
    assert sessions[first - 1] == date(2024, 10, 21)
    assert tool.segment_window(sessions, [], "exploration", spec) is None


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
        (3.417, "前瞻觀察"),  # round 28's threshold is not this round's
        (3.42, "前瞻觀察"),
        (3.421, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_421(t, verdict):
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
NO_ROW = 3  # never in the report (as a TDR)
NULL_MANAGER = 5  # manager_held NULL
ZERO_ISSUED = 7  # shares_issued 0
DIVIDEND = 9  # a stock dividend on 2016-07-15: still valued (unlike AL2)
NULL_PCT = 11  # director_held_pct NULL
ZERO_MANAGER = 13  # manager_held 0
NULL_ISSUED = 15  # shares_issued NULL
FINANCIAL = 23  # a financial company (instruments.industry): not left out
NO_OTC = date(2017, 3, 1)  # otc's file not made (not_published)
EMPTY_RUN = date(2018, 1, 1)  # sii's run success, no row
LATE = date(2017, 8, 1)  # sii's file made 2017-10-25: 2017-09 is not later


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


def months() -> list[date]:
    out, month = [], date(2015, 12, 1)
    while month <= date(2018, 7, 1):
        out.append(month)
        month = al2._next_month(month)
    return out


def made(market: str, month: date) -> date:
    if market == "sii" and month == LATE:
        return date(2017, 10, 25)
    following = al2._next_month(month)
    return following + timedelta(days=19 if market == "sii" else 21)


def holding_rows(raw_id: int) -> list[dict]:
    rows = []
    for i in (*STOCKS, *DELISTED, TRANSFERRED):
        if i == NO_ROW:
            continue
        market = "sii" if exchange_of(i) == "TWSE" else "otc"
        for month in months():
            if (market == "otc" and month == NO_OTC) or (
                market == "sii" and month == EMPTY_RUN
            ):
                continue
            issued = {ZERO_ISSUED: 0, NULL_ISSUED: None}.get(i, 1_000_000)
            manager = {NULL_MANAGER: None, ZERO_MANAGER: 0}.get(i, 1000 * i)
            rows.append(
                {"instrument_id": i, "period_month": month, "shares_issued": issued,
                 "manager_held": manager,
                 "director_held_pct": None if i == NULL_PCT else 40.0 - i,
                 "director_increase": 1000, "director_decrease": 0,
                 "market": market, "source": "siis_irb110",
                 "data_as_of": made(market, month), "raw_payload_id": raw_id,
                 "collected_at": datetime(2026, 12, 1)}
            )  # fmt: skip
    return rows


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    status = {**{i: "delisted" for i in DELISTED}, TRANSFERRED: "transferred"}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        raw = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(raw)
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchange_of(i), "symbol": f"S{i}", "name": f"N{i}",
                 "instrument_type": "stock", "status": status.get(i, "active"),
                 "industry": "金融保險業" if i == FINANCIAL else None}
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
        db.execute(insert(InsiderHoldingsMonthly), holding_rows(raw.id))
        runs = []
        for month in months():
            for market in ("sii", "otc"):
                runs.append(
                    {"run_type": "insider_backfill_period", "source": "irb110",
                     "run_date": month,
                     "status": "not_published" if (market, month) == ("otc", NO_OTC)
                     else "success",
                     "request_key": f"insider_backfill:irb110:{market}:{month:%Y-%m}",
                     "data_as_of": f"{month:%Y-%m}", "metadata_json": {"market": market}}
                )  # fmt: skip
        db.execute(insert(IngestionRun), runs)
        db.execute(
            insert(CorporateAction),
            [
                {"instrument_id": DIVIDEND, "action_date": date(2016, 7, 15),
                 "action_type": "ex_rights", "stock_dividend_ratio": 0.05,
                 "source": "test"},
            ],
        )  # fmt: skip
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round29") / "stock.db")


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


def test_one_panel_serves_am1(loaded):
    days = trading_days()
    end = days[499]
    assert set(loaded.load_seconds) == {"panel", "holdings", "statuses"}
    assert loaded.tables == {"insider_holdings_monthly": True}
    assert all(
        r.as_of <= end for rows in loaded.holdings.values() for r in rows.values()
    )
    row = loaded.holdings[4][date(2016, 6, 1)]
    assert (row.manager, row.issued, row.director_pct, row.market) == (
        4000, 1_000_000, 36.0, "otc",
    )  # fmt: skip
    assert NO_ROW not in loaded.holdings
    assert loaded.files[("otc", date(2016, 6, 1))].as_of == date(2016, 7, 22)
    assert ("otc", NO_OTC) not in loaded.files
    assert loaded.runs[("otc", NO_OTC)] == "not_published"
    assert loaded.statuses[25] == "delisted"
    assert loaded.statuses[TRANSFERRED] == "transferred"


def test_the_event_days_are_al2s_on_the_same_copy(fixture_db, loaded, tmp_path):
    """AC-2「事件日」: one fixture, both entries, the same T."""

    days = trading_days()
    theirs = one_process(
        lambda: al2.load(fixture_db, date(1990, 1, 1), days[499], tmp_path / "raw")
    )
    assert loaded.events == theirs.events
    assert len(loaded.events[0]) > 10


def test_the_features_and_the_events_on_the_copy(loaded):
    series = loaded.panel.series
    events, records = loaded.events
    on = {month: loaded.panel.sessions[at] for at, month in events}
    jun = date(2016, 6, 1)
    assert on[jun] == date(2016, 7, 25)  # otc's 7/22 (a Friday), not sii's 7/20
    assert NO_OTC not in on and date(2017, 9, 1) not in on and LATE in on
    kinds = {r["month"]: r["kind"] for r in records}
    assert kinds[NO_OTC] == "no_file" and kinds[date(2017, 9, 1)] == "not_later"
    t = on[jun]
    assert tool.mgr_own(loaded, series[4], t, jun).value == pytest.approx(0.004)
    assert tool.mgr_own(loaded, series[NO_ROW], t, jun).reason == "rows"
    assert tool.mgr_own(loaded, series[NULL_MANAGER], t, jun).reason == "manager"
    assert tool.mgr_own(loaded, series[ZERO_ISSUED], t, jun).reason == "issued"
    assert tool.mgr_own(loaded, series[NULL_ISSUED], t, jun).reason == "issued"
    assert tool.mgr_own(loaded, series[ZERO_MANAGER], t, jun).value == 0.0
    jul = date(2016, 7, 1)  # a stock dividend in July: valued (第 5 點)
    assert tool.mgr_own(loaded, series[DIVIDEND], on[jul], jul).value == 0.009
    # turnover_of is explore_research.turnover_60 on the member's own bar
    sessions = loaded.panel.sessions
    day = sessions[200]
    item = series[4]
    k = item.position[day]
    assert tool.turnover_of(loaded, item, k) == ex.turnover_60(loaded.base, item, k)
    assert tool.turnover_of(loaded, item, k) is not None


def compressed(monkeypatch, tmp_path: Path) -> None:
    days = trading_days()
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[479]),
            "validation": (days[480], days[580]),  # the 2017-10 .. 2018-02 events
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AM1") -> int:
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
    data["hypotheses"]["AM1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round29_research", "1207", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (29, 1, 80)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.421)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AM1"]
    # 20 event days (2015-12 .. 2017-09 less 2017-03 and 2017-09); on the first
    # (2016-01-25) nobody has 20 sessions of volume yet: 19 × 20 ÷ 20
    assert row["engine"] == "events" and row["names"] == 19.0
    assert row["overlap_am2"]["days"] == 19
    assert row["turnover_median"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 80 個" in text_ and "驗證段 t ≥ 3.421" in text_
    for key in ("summary_only", "AM1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AM1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AM1", "round29_research", 29, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AM1" / file).is_file(), file
    summary = (out / "AM1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AM1_survivor"]
    assert tool.DEGENERATE["AM1"] in summary and tool.LIMITS["AM1"] in summary
    for key in ("AM1_AM2", "delisted", "listed", "zero", "turnover", "months"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert "## 依年的下市、轉板股" in summary and "## 成交金額名次分位" in summary
    assert (
        "| 2017-03 | 沒有事件日（任一市場沒有列） | 13 | success | 0 | not_published"
        in summary
    )
    assert "| 2017-09 | 不調倉（T 不晚於前一個事件日）" in summary
    picks = (out / "AM1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == (
        "signal_date,rank,exchange,symbol,month,mgr_own,manager_held,shares_issued,"
        "market,turnover_share,tie"
    )
    on = [line.split(",")[3] for line in picks[1:] if line.startswith("2016-07-25")]
    # high first; the missing (3, 5, 7, 15) and 0 (13) never listed
    assert on[:3] == ["S27", "S26", "S25"]
    assert len(on) == 20
    # 第 6 點: financials not left out (23 is 金融保險業)
    con = sqlite3.connect(db)
    industry = con.execute(
        "select industry from instruments where id = ?", (FINANCIAL,)
    )
    assert industry.fetchone() == ("金融保險業",)
    con.close()
    assert f"S{FINANCIAL}" in on
    assert not {f"S{i}" for i in (NO_ROW, NULL_MANAGER, ZERO_ISSUED, NULL_ISSUED,
                                  ZERO_MANAGER)} & set(on)  # fmt: skip
    # July: 9 has a stock dividend that month and is still listed (第 5 點)
    july = [line.split(",")[3] for line in picks[1:] if line.startswith("2016-08-23")]
    assert f"S{DIVIDEND}" in july and len(july) == 20


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AM1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AM1,AM2") == 2
    assert any("AM2 not registered" in line for line in refused(capsys))


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table insider_holdings_monthly")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no insider_holdings_monthly table" in line for line in refused(capsys))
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
    data["design"] = "1194"
    data["hypotheses"]["AM1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_421(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AM1", "round29_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AM1"]
    assert validation["min_t"] == 3.421
    tables = read_json(tmp_path / "validation" / "AM1" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.421
    assert tables["window"]["first_signal"] == "2017-11-23"  # 2017-10's
    assert validation["read_until"] == trading_days()[580].isoformat()
    months_ = {row["month"]: row["kind"] for row in tables["months"]}
    assert months_["2018-01"] == "no_file"  # sii's run success, no row
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.421（沒有 t 下限）" in text_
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
    assert validation["hypotheses"]["AM1"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AM1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AM1" / "used" / file).is_file(), file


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
    assert body["tables"] == {"insider_holdings_monthly": True}
    row = body["hypotheses"]["AM1"]
    events = [e for year in row["coverage"].values() for e in year["events"]]
    assert events[0]["signal_date"] == "2016-01-25"  # 2015-12's, otc's 1/22
    jun = next(e for e in events if e["month"] == "2016-06")
    assert (jun["as_of_sii"], jun["as_of_otc"]) == ("2016-07-20", "2016-07-22")
    # 27 members: 3 no row, 5 manager NULL, 7 and 15 shares issued 0／NULL;
    # 13 is 0; the other 22 > 0
    assert (jun["members"], jun["valued"]) == (27, 23)
    assert (jun["rows"], jun["manager"], jun["issued"]) == (1, 1, 2)
    assert (jun["issued_null"], jun["issued_low"]) == (1, 1)
    assert (jun["positive"], jun["zero"], jun["negative"]) == (22, 1, 0)
    assert jun["names"] == 20 and jun["twse"] + jun["tpex"] == 20
    assert jun["turnover_valued"] == 20 and 0 < jun["turnover_median"] <= 1
    # AM2 (40 − i, 11 NULL last, 3 no row): {1, 2, 4..10, 12..22}; AM1:
    # {27..16, 14, 12, 11, 10, 9, 8, 6, 4}; 14 in both
    assert (jun["am2_names"], jun["am2_common"]) == (20, 14)
    jul = next(e for e in events if e["month"] == "2016-07")
    assert jul["positive"] == 22  # the stock dividend in July: still valued
    assert {"2017-03", "2017-09"} <= {r["month"] for r in row["months"]}
    assert row["success_without_rows"] == []
    end = trading_days()[479]
    late = next(r for r in row["months"] if r["month"] == "2017-10")
    assert (late["kind"], late["as_of_sii"], late["as_of_otc"]) == (
        "no_session", "2017-11-20", "2017-11-22",
    )  # fmt: skip
    assert end == date(2017, 11, 3) and late["rows_sii"] == 13
    assert all(e["signal_date"] <= end.isoformat() for e in events)
    assert set(row["delisted"]) == {"2016", "2017"}
    zero = row["zero"]["2016"]
    assert zero["zero"] == zero["events"] - 1  # 13 is 0 on every event but the first
    assert zero["manager"] == zero["events"] - 1
    assert row["turnover"]["names"] > 0 and row["turnover"]["median"] is not None
    assert set(row["seconds"]) == {"plan", "mgr_own", "turnover_60", "am2_order"}
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "holdings", "statuses"}
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "## 耗時" in md and "峰值記憶體" in md and "成交金額名次分位" in md
    assert (
        "沒有事件日與不調倉的月份" in md and "依年的 `manager_held` 是 0 與缺值" in md
    )
    assert "依年的下市、轉板股" in md and "其他檔次的缺值比例" in md
    assert tool.DEGENERATE["AM1"] in md


def test_coverage_only_lists_a_missing_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table insider_holdings_monthly")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"] == {"insider_holdings_monthly": False}
    assert body["hypotheses"]["AM1"]["window"] == {"days": 0}  # no event day
    assert "`insider_holdings_monthly` 沒有（沒有事件日）" in (
        out / "coverage.md"
    ).read_text(encoding="utf-8")


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AM1"])  # fmt: skip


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
