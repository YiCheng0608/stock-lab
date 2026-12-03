"""tools/research/round26_research.py: the registered AJ1 (#1126).

The registered numbers (N, K, start, thresholds) are asserted as written in
docs/spec/evidence.md 第二十六輪：AJ1.  The feature and the account are
checked on hand-made rows (the expected numbers worked out in the test); the
gate ("each once") and the reports run on a synthetic copy on a compressed
calendar (``compressed``): the segments and the floors are moved into the
fixture's 700 sessions, everything else is the registered one.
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
from array import array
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
URL = "https://github.com/YiCheng0608/stock-lab/issues/1126#issuecomment-1"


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
tool = _tool("round26_research")
NAMES = ("AJ1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    for name in ("mainstream_research", *(f"round{n}_research" for n in range(4, 26))):
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    aj1 = h["AJ1"]
    assert aj1["engine"] == "portfolio"
    assert aj1["keys"] == (("foreign_pct", "high"),)
    assert (aj1["top"], aj1["hold"], aj1["start"], aj1["rule"]) == (
        20, 60, ("session", date(2007, 12, 3), 20), "daily",
    )  # fmt: skip
    assert aj1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        26,
        1,
        77,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.410
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(77), 3) == 3.410
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "999b2d92" and tool.DESIGN == "1126"
    assert "999b2d92a8f45284e5b7194f9b195e8185ba2823".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.FOREIGN_TABLE, tool.FOREIGN_FIELD, tool.FOREIGN_DATE) == (
        "foreign_holdings_daily", "foreign_held_pct", "trading_date",
    )  # fmt: skip
    assert tool.FOREIGN_SOURCES == {"TWSE": "twse_mi_qfiis", "TPEx": "tpex_insti_qfii"}
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert tool.X5 == "X5" and tool.TDR_PREFIX == "91"
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.delisted_by_year is r23.delisted_by_year
    assert "load_context" in tool.load.__code__.co_names
    assert "load_statuses" in tool.load.__code__.co_names
    assert tool.engines.__code__.co_names.count("simulate") >= 1
    assert "pr.simulate(" in inspect.getsource(tool.engines)
    source = inspect.getsource(tool.x5_names)
    assert "ex._rank(" in source and "ex.HYPOTHESES[X5]" in source
    assert "r5.order_key(" in inspect.getsource(tool.plan)
    assert "lib.universe(" in inspect.getsource(tool.plan)


def _swap(key: str, value):
    return {"AJ1": {**tool.HYPOTHESES["AJ1"], key: value}}


def _other(module, name: str, key: str, value):
    return {**module.HYPOTHESES, name: {**module.HYPOTHESES[name], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1126 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.410
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.407),
        # AJ1: the table, field and date, the two sources, T's row of the
        # bar's market, not carried forward, the missing reasons, 0 by value
        (tool, "FOREIGN_TABLE", "shares_outstanding_daily"),
        (tool, "FOREIGN_FIELD", "foreign_limit_pct"),
        (tool, "FOREIGN_DATE", "data_as_of"),
        (tool, "FOREIGN_SOURCES", {"TWSE": "twse_mi_qfiis", "TPEx": "twse_mi_qfiis"}),
        (tool, "FOREIGN_SOURCES", {"TWSE": "tpex_insti_qfii", "TPEx": "tpex_insti_qfii"}),
        (tool, "MARKET_RULE", "either market's row"),
        (tool, "CARRY", "the latest row on or before T"),
        (tool, "ZERO_RULE", "0 is missing"),
        (tool, "FOREIGN_MISSING", "reasons: no_row"),
        (tool, "NULL", 0),
        # high first, N 20, K 60, the start
        (tool, "HYPOTHESES", _swap("keys", (("foreign_pct", "low"),))),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2007, 12, 3), 60))),
        # T+1's open, the hash, the cash, the account
        (tool, "ORDER", "low first"),
        (tool, "SHORT_RULE", "filled by the hash"),
        (tool, "SALE", "at T's close"),
        (pr, "VERSION", 2),  # simulate's module
        (ex, "VERSION", 3),  # X4's tool (simulate) and X5's list
        # X5's list and the overlap
        (ex, "HYPOTHESES", _other(ex, "X5", "top", 49)),
        (ex, "HYPOTHESES", _other(ex, "X5", "subset", ("turnover_60", 49))),
        (ex, "TURNOVER_WINDOW", 20),  # in explore_research's own hash
        (r10, "VERSION", 2),
        # the listed parts
        (tool, "KY_RULE", "the name starts with F-"),
        (tool, "TDR_PREFIX", "910"),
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


# AC-1: the values #1123 AC-1 listed (test_round25_research.FROZEN, master
# 866fb994 when PR #1159 was merged) and round25_research's at that merge.
# forward_watch's F2 row reads round10_research's hash, its P2 row
# round15_research's and its A1 row round17_research's; AJ1 reads
# explore_research (X4's simulate, X5), round10 (the overlap), round15 (the
# statuses) and round23 (the members by year).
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round15_research", "round17_research", "round23_research",
     "round24_research", "round25_research", None],
)  # fmt: skip
def test_the_tools_aj1_reads_are_the_ledgers(name):
    """AC-1: the hashes AJ1 and forward_watch read are the ones in the public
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
    section = doc.split("**第二十六輪的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.41 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round26_research.py" in section
    assert "本輪 1 個、累計 77 個" in section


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


def foreign_of(*states: tuple[int, float | None]) -> tool.Foreign:
    """Bar k's (state, value): NO_ROW, NULL or VALUED with its %."""

    values = array("d", [lib.NAN]) * len(states)
    marks = bytearray(len(states))
    for k, (state, value) in enumerate(states):
        marks[k] = state
        if value is not None:
            values[k] = value
    return tool.Foreign(values, marks)


def ctx_of(symbols=None, **parts) -> tool.Context:
    panel = lib.Panel([], {}, {}, {}, symbols or {})
    base = ex.Context(pr.Market(panel, {}, {}, None))
    return tool.Context(base, **parts)


V, N, X = tool.VALUED, tool.NULL, tool.NO_ROW


def test_foreign_pct_by_hand():
    """AJ1 第 2、3 點: T's row, 0 by value, NULL and no row missing, the
    day before not carried forward."""

    foreign = {1: foreign_of((V, 54.47), (X, None), (N, None), (V, 0.0))}
    ctx = ctx_of(foreign=foreign)
    item = item_of(1)
    assert tool.foreign_pct(ctx, item, 0) == tool.ForeignPct(54.47)
    # no row on bar 1: missing, bar 0's 54.47 not carried forward
    assert tool.foreign_pct(ctx, item, 1) == tool.ForeignPct(None, "no_row")
    assert tool.foreign_pct(ctx, item, 2) == tool.ForeignPct(None, "null")
    assert tool.foreign_pct(ctx, item, 3) == tool.ForeignPct(0.0)  # 0 shares held
    # an instrument without a row at all
    assert tool.foreign_pct(ctx, item_of(2), 0) == tool.ForeignPct(None, "no_row")


def test_ky_and_tdr_by_hand():
    symbols = {1: ("TWSE", "4141", "龍燈-KY"), 2: ("TWSE", "9105", "泰金寶-DR"),
               3: ("TPEx", "1258", "其祥-KY "), 4: ("TWSE", "2330", "台積電"),
               5: ("TWSE", "1910", "KY名")}  # fmt: skip
    ctx = ctx_of(symbols)
    assert [tool.is_ky(ctx, i) for i in range(1, 6)] == [
        True,
        False,
        True,
        False,
        False,
    ]
    assert [tool.is_tdr(ctx, i) for i in range(1, 6)] == [
        False,
        True,
        False,
        False,
        False,
    ]


def planning_ctx(sessions, foreign, symbols, statuses=None):
    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols=symbols),
        seconds=Counter(),
        statuses=statuses or {},
        foreign=foreign,
    )


def test_aj1_ranks_high_first_missing_last_with_the_listed_counts(monkeypatch):
    """AJ1 第 3、4、8 點: high first (0 by value), ties and the missing ones
    by the hash; each reason counted; X5's overlap on the same T; the
    listed markets, KY, 91 and the delisted members."""

    sessions = weekdays(date(2016, 1, 4), 10)
    items = {i: item_of(i) for i in range(1, 10)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    foreign = {
        1: foreign_of((V, 5.0)),
        2: foreign_of((V, 0.0)),
        3: foreign_of((V, 12.34)),
        4: foreign_of((V, 5.0)),
        5: foreign_of((N, None)),
        6: foreign_of((X, None)),
        7: foreign_of((V, 50.0)),
        8: foreign_of((V, 3.0)),
    }  # 9: no row at all
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"{1100 + i}", f"N{i}") for i in items}
    symbols[7] = ("TWSE", "9107", "N7-DR")
    symbols[8] = ("TPEx", "1108", "N8-KY")
    ctx = planning_ctx(sessions, foreign, symbols, {6: "delisted", 3: "transferred"})
    calls = []

    def x5(c, day, members):
        calls.append(day)
        return {7, 3, 99} if day == sessions[0] else set()

    monkeypatch.setattr(tool, "x5_names", x5)
    planned = tool.plan(ctx, "AJ1", 1, 2)  # signal days 0 and 1
    assert calls == sessions[:2]
    ties = sorted((1, 4), key=lambda i: pr.tie_break(sessions[0], i))  # 5.0 and 5.0
    tail = sorted((5, 6, 9), key=lambda i: pr.tie_break(sessions[0], i))
    assert planned.picks[1] == [7, 3, *ties, 8, 2, *tail]
    assert set(planned.picks) == {1, 2}
    assert planned.population[1] == list(range(1, 10))
    day = planned.days[0]
    counts = {k: day[k] for k in ("members", "valued", "no_row", "null", "names",
                                  "named_valued")}  # fmt: skip
    assert counts == {"members": 9, "valued": 6, "no_row": 2, "null": 1, "names": 9,
                      "named_valued": 6}  # fmt: skip
    # the list (all 9: fewer than 20): TWSE 1, 3, 5, 7, 9; TPEx 2, 4, 6, 8
    assert (day["twse"], day["tpex"], day["ky"], day["tdr"]) == (5, 4, 1, 1)
    assert (day["delisted"], day["delisted_missing"]) == (2, 1)  # 6 missing
    assert day["overlap"] == {"X5": pytest.approx(2 / 9)}
    assert planned.days[1]["overlap"] == {"X5": None}  # X5 without a list
    assert planned.overlap == {"AJ1_X5": {"2016": [pytest.approx(2 / 9)]}}
    rows = [r for r in planned.rows if r["signal_date"] == sessions[0].isoformat()]
    assert [r["foreign_pct"] for r in rows] == [50.0, 12.34, 5.0, 5.0, 3.0, 0.0,
                                                None, None, None]  # fmt: skip
    assert [r["symbol"] for r in rows][:2] == ["9107", "1103"]
    year = planned.coverage["2016"]
    assert (year["days"], year["members"], year["valued"], year["min_valued"]) == (
        2, 18, 12, 6,
    )  # fmt: skip
    assert (year["no_row"], year["null"], year["ky"], year["tdr"]) == (4, 2, 2, 2)
    by_year = tool.delisted_by_year(planned.coverage)["2016"]
    assert (by_year["delisted"], by_year["delisted_missing"]) == (4, 2)
    assert by_year["delisted_share"] == pytest.approx(2 / 4)
    assert by_year["others_share"] == pytest.approx(4 / 14)
    assert set(ctx.seconds) == {"foreign_pct", "listed"}


def test_the_delisted_count_reads_this_tools_statuses(monkeypatch):
    """Review 7363811680 建議 1: the count reads the hashed DELISTED_STATUSES."""

    ctx = SimpleNamespace(statuses={1: "delisted", 2: "transferred", 3: "active"})
    members = [(item_of(i), 0) for i in (1, 2, 3)]
    assert tool._gone(ctx, members, {2, 3}) == (2, 1)
    monkeypatch.setattr(tool, "DELISTED_STATUSES", ("delisted",))
    assert tool._gone(ctx, members, {2, 3}) == (1, 0)


def test_coverage_only_plans_no_picks(monkeypatch):
    sessions = weekdays(date(2016, 1, 4), 3)
    items = {i: item_of(i) for i in (1, 2)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    calls = []
    monkeypatch.setattr(tool, "x5_names", lambda c, d, m: calls.append(d) or {1})
    ctx = planning_ctx(sessions, {1: foreign_of((V, 1.0))}, {})
    planned = tool.plan(ctx, "AJ1", 1, 2, keep_rows=False)
    assert planned.picks == {} and planned.days == [] and planned.rows == []
    assert planned.overlap == {"AJ1_X5": {}}
    assert calls == sessions[:2]  # timed in the coverage too
    assert planned.coverage["2016"]["days_list"][0]["no_row"] == 1


def test_x5_is_its_tools_own_list(monkeypatch):
    """實作釋義「重疊比例只列出」: ``explore_research`` 第 2 版的
    ``HYPOTHESES["X5"]`` (``_rank``: the 50 highest ``turnover_60``) on the
    same T; none before its first signal day."""

    sessions = weekdays(date(2007, 4, 23), 200)
    members = [(item_of(i), 0) for i in range(1, 61)]
    seen = []

    def rank(base, spec, day, ms):
        seen.append((spec is ex.HYPOTHESES["X5"], day, len(ms)))
        return [(i, {}, "") for i in range(60, 0, -1)], {}

    monkeypatch.setattr(ex, "_rank", rank)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions), base="base",
                          seconds=Counter())  # fmt: skip
    first = sessions[59]  # the 60th session from 2007-04-23
    assert tool.x5_names(ctx, first, members) == set(range(11, 61))
    assert seen == [(True, first, 60)]
    assert tool.x5_names(ctx, sessions[58], members) == set()
    assert set(ctx.seconds) == {"x5_order"}


def quote_of(prices: dict[tuple[int, int], tuple[float, float]], locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_k_accounts_by_hand():
    """共同「調倉」: T+1's open, 1/20 of the account's cash (1/60 of the
    equity) each, held 60 sessions (sold at the 60th close); one not bought
    (limit up or no bar) is skipped, not replaced; fewer than 20 leave cash."""

    prices = {
        (i, s): (10.0, 10.0 + s / 100) for i in (1, 2, 3, 4) for s in range(1, 66)
    }
    del prices[(4, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 4], 2: [3]}, population={1: [1, 2]})
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AJ1", planned, 1, 65
    )
    first, second = mine.positions
    assert (first.instrument_id, first.bought, first.due, first.sold, first.how) == (
        1, 1, 60, 60, "close",
    )  # fmt: skip
    assert first.cost == pytest.approx(1 / 60 / 20)
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert (second.instrument_id, second.bought, second.account) == (3, 2, 1)
    assert second.cost == pytest.approx(1 / 60 / 20)
    units = pr.buy_units(1 / 1200, 10.0)
    assert mine.equity[0] == pytest.approx(1 - 1 / 1200 + units * 10.01)
    assert first.proceeds == pytest.approx(pr.sale_proceeds(units, 10.6))
    assert population.positions[0].cost == pytest.approx(1 / 60 / 2)  # 2 names
    assert population.counts["limit_up"] == 1


def test_invested_and_the_overview_row_by_hand(monkeypatch):
    sessions = weekdays(date(2016, 3, 28), 6)
    prices = {(1, s): (10.0, (11.0, 12.0, 12.0, 13.0)[s - 1]) for s in (1, 2, 3, 4)}
    prices.update({(2, s): (10.0, 10.0) for s in (1, 2, 3, 4)})
    days = [{"signal_date": sessions[0].isoformat(), "names": 1, "twse": 1, "tpex": 0,
             "ky": 0, "tdr": 0},
            {"signal_date": sessions[1].isoformat(), "names": 2, "twse": 1, "tpex": 1,
             "ky": 1, "tdr": 0}]  # fmt: skip
    plan = tool.Plan(picks={1: [1], 2: [1, 2]}, population={1: [1, 2], 2: [1, 2]},
                     days=days, overlap={"AJ1_X5": {"2016": [0.5]}})  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 4))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan", lambda *a, **k: plan)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices))  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AJ1", "exploration")
    units1 = pr.buy_units(1 / 1200, 10.0)
    eq1 = 1 - 1 / 1200 + units1 * 11.0
    assert result["days"][0]["invested"] == pytest.approx(units1 * 11 / eq1)
    assert result["unsold_share"] == 1.0  # every position due after the segment
    row = tool._row(result)
    assert row["names"] == 1.5
    assert row["overlap_x5"] == {"days": 1, "mean": 0.5}
    listed = result["listed"]["2016"]
    assert (listed["days"], listed["names"], listed["twse"], listed["tpex"]) == (
        2,
        1.5,
        2,
        1,
    )
    assert (listed["ky"], listed["tdr"]) == (1, 0)


def test_the_start_is_the_registered_one():
    sessions = weekdays(date(2007, 1, 1), 5000)  # to 2026
    spec = tool.HYPOTHESES["AJ1"]
    first, last = tool.segment_window(sessions, "exploration", spec)
    # the 20th session from 2007-12-03 (weekdays here: 2007-12-28)
    assert sessions[first - 1] == weekdays(date(2007, 12, 3), 20)[-1]
    assert sessions[last] == date(2019, 12, 31)
    first, last = tool.segment_window(sessions, "validation", spec)
    assert sessions[first] == date(2020, 1, 2) and sessions[last] == date(2024, 9, 27)
    first, _ = tool.segment_window(sessions, "used", spec)
    assert sessions[first] == date(2024, 9, 30)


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
        (3.407, "前瞻觀察"),  # round 25's threshold is not this round's
        (3.409, "前瞻觀察"),
        (3.41, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_410(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

SESSIONS = 700
STOCKS = range(1, 25)
DELISTED = {25: 570, 26: 450}  # the last bar's index
TRANSFERRED, TWIN, MOVED = 27, 28, 400  # TPEx to 399, TWSE from 400
INDEX_ID = 90
ZERO = 9  # 0 shares held
NO_ROWS = 11  # never a row
NULL_PCT = 13  # foreign_held_pct NULL
OTHER_MARKET = 15  # a TWSE stock with TPEx rows only
GAP, GAP_DAY = 5, 300  # no row on that day only
KY, TDR = 23, 7  # both in the 20 of day 100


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
    if i == TRANSFERRED:
        return "TPEx"
    if i == TWIN:
        return "TWSE"
    return "TWSE" if i % 2 else "TPEx"


def bar_range(i: int) -> range:
    if i == TRANSFERRED:
        return range(0, MOVED)
    if i == TWIN:
        return range(MOVED, SESSIONS)
    return range(0, DELISTED.get(i, SESSIONS - 1) + 1)


def pct_of(i: int) -> float:
    return 0.0 if i == ZERO else round(2.0 * i + 0.25, 2)


def foreign_rows(days: list[date]) -> list[dict]:
    """``foreign_held_pct`` 2·i + 0.25 (rises with i); the special cases."""

    rows = []
    for i in (*STOCKS, *DELISTED, TRANSFERRED, TWIN):
        if i == NO_ROWS:
            continue
        own = "twse_mi_qfiis" if exchange_of(i) == "TWSE" else "tpex_insti_qfii"
        source = "tpex_insti_qfii" if i == OTHER_MARKET else own
        for t in bar_range(i):
            if i == GAP and t == GAP_DAY:
                continue
            rows.append(
                {"instrument_id": i, "trading_date": days[t].isoformat(),
                 "foreign_held_pct": None if i == NULL_PCT else pct_of(i),
                 "source": source}
            )  # fmt: skip
    # the other market's rows of the transferred pair (not read): 27 on a TWSE
    # row, 28 on a TPEx one, at 99.0 (they would top the list)
    rows.append({"instrument_id": TRANSFERRED, "trading_date": days[100].isoformat(),
                 "foreign_held_pct": 99.0, "source": "twse_mi_qfiis"})  # fmt: skip
    rows.append({"instrument_id": TWIN, "trading_date": days[500].isoformat(),
                 "foreign_held_pct": 99.0, "source": "tpex_insti_qfii"})  # fmt: skip
    for row in rows:
        row.update(data_as_of=row["trading_date"], raw_payload_id=1,
                   collected_at="2026-12-01 00:00:00")  # fmt: skip
    return rows


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, TRANSFERRED, TWIN]
    status = {**{i: "delisted" for i in DELISTED}, TRANSFERRED: "transferred"}
    names = {KY: f"N{KY}-KY"}
    symbols = {TDR: "9107", TWIN: f"S{TRANSFERRED}"}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=days[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": exchange_of(i), "symbol": symbols.get(i, f"S{i}"),
                 "name": names.get(i, f"N{i}"), "instrument_type": "stock",
                 "status": status.get(i, "active")}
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
                "insert into foreign_holdings_daily (instrument_id, trading_date, "
                "foreign_held_pct, source, data_as_of, raw_payload_id, collected_at) "
                "values (:instrument_id, :trading_date, :foreign_held_pct, :source, "
                ":data_as_of, :raw_payload_id, :collected_at)"
            ),
            foreign_rows(days),
        )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round26") / "stock.db")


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
    return one_process(lambda: tool.load(fixture_db, date(1990, 1, 1), days[599], raw))


def test_one_panel_serves_aj1_and_x5(loaded):
    days = trading_days()
    assert set(loaded.load_seconds) == {"panel", "foreign", "statuses"}
    assert loaded.tables == {"foreign_holdings_daily": True}
    # rows after the end are not read; the other market's rows are not used
    # 15's TPEx rows to the end (600 days) and the transferred pair's two
    assert loaded.skipped == {"other_market": 600 + 2}
    assert "no_bar" not in loaded.skipped
    assert loaded.statuses[25] == "delisted"
    assert loaded.statuses[TRANSFERRED] == "transferred"
    assert loaded.panel.sessions[-1] == days[599]


def test_foreign_pct_on_the_copy(loaded):
    """T's row of the bar's market only; no row, NULL, 0; not carried
    forward; the transferred pair each on its own market's rows."""

    days = trading_days()
    series = loaded.panel.series

    def on(i, t):
        item = series[i]
        return tool.foreign_pct(loaded, item, item.position[days[t]])

    assert on(1, 50) == tool.ForeignPct(2.25)
    assert on(ZERO, 50) == tool.ForeignPct(0.0)
    assert on(NO_ROWS, 50) == tool.ForeignPct(None, "no_row")
    assert on(NULL_PCT, 50) == tool.ForeignPct(None, "null")
    assert on(OTHER_MARKET, 50) == tool.ForeignPct(None, "no_row")
    assert on(GAP, GAP_DAY - 1) == tool.ForeignPct(10.25)
    assert on(GAP, GAP_DAY) == tool.ForeignPct(None, "no_row")  # not carried
    assert on(GAP, GAP_DAY + 1) == tool.ForeignPct(10.25)
    # TPEx 27 reads its TPEx rows, not the TWSE 99.0 of day 100; TWSE 28 its
    # TWSE rows, not the TPEx 99.0 of day 500
    assert on(TRANSFERRED, 100) == tool.ForeignPct(54.25)
    assert on(TWIN, 500) == tool.ForeignPct(56.25)
    assert days[MOVED] not in series[TRANSFERRED].position
    assert days[MOVED - 1] not in series[TWIN].position


def test_x5_on_the_copy_is_explore_researchs_list(loaded):
    days = trading_days()
    day = days[300]
    members = lib.universe(loaded.panel, day, tool.MIN_LOTS)
    mine = tool.x5_names(loaded, day, members)
    rows, _missing = ex._rank(loaded.base, ex.HYPOTHESES["X5"], day, members)
    assert mine == {row[0] for row in rows[:50]}
    assert mine == {item.instrument_id for item, _k in members}  # fewer than 50


def compressed(monkeypatch, tmp_path: Path) -> None:
    days = trading_days()
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[479]),
            "validation": (days[480], days[580]),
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AJ1") -> int:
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
    data["hypotheses"]["AJ1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round26_research", "1126", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (26, 1, 77)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.41)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AJ1"]
    assert row["engine"] == "portfolio" and row["names"] == 20
    assert row["overlap_x5"]["days"] > 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 77 個" in text_ and "驗證段 t ≥ 3.41" in text_
    for key in ("summary_only", "AJ1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AJ1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AJ1", "round26_research", 26, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AJ1" / file).is_file(), file
    summary = (out / "AJ1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AJ1_survivor"]
    assert tool.DEGENERATE["AJ1"] in summary and tool.LIMITS["AJ1"] in summary
    for key in ("AJ1_X5", "delisted", "listed"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert "## 依年的下市、轉板股" in summary and "## 每天的名單" in summary
    picks = (out / "AJ1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == "signal_date,rank,exchange,symbol,foreign_pct,tie"
    on = [
        line.split(",") for line in picks[1:] if line.startswith(days[100].isoformat())
    ]
    # high first: 27 (TPEx, 54.25, not its TWSE 99.0), 26, 25, 24 ...
    assert [r[3] for r in on[:4]] == ["S27", "S26", "S25", "S24"]
    assert on[0][2] == "TPEx" and on[0][4] == "54.25"
    assert len(on) == 20  # 24 valued of 27: the missing ones are not reached
    assert not {f"S{i}" for i in (NO_ROWS, NULL_PCT, OTHER_MARKET, ZERO)} & {
        r[3] for r in on
    }
    tables = read_json(out / "AJ1" / "tables.json")
    assert "days_list" not in json.dumps(tables["coverage"])
    assert len(tables["days"]) == tables["window"]["signal_days"]
    assert all(set(day["overlap"]) == {"X5"} for day in tables["days"])


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AJ1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AJ1,AH1") == 2
    assert any("AH1 not registered" in line for line in refused(capsys))


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table foreign_holdings_daily")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no foreign_holdings_daily table" in line for line in refused(capsys))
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
    data["hypotheses"]["AJ1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_410(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AJ1", "round26_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AJ1"]
    assert validation["min_t"] == 3.41
    tables = read_json(tmp_path / "validation" / "AJ1" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.41
    days = trading_days()
    assert tables["window"]["first_session"] == days[480].isoformat()
    assert validation["read_until"] == days[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.41（沒有 t 下限）" in text_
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
    assert validation["hypotheses"]["AJ1"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AJ1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AJ1" / "used" / file).is_file(), file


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
    assert body["tables"] == {"foreign_holdings_daily": True}
    days = trading_days()
    row = body["hypotheses"]["AJ1"]
    entries = {e["signal_date"]: e for year in row["coverage"].values()
               for e in year["days_list"]}  # fmt: skip
    assert len(entries) == row["window"]["signal_days"]
    usual = entries[days[100].isoformat()]
    # 11 and 15 without a row of their market, 13 NULL; 0 shares (9) valued
    assert (usual["no_row"], usual["null"], usual["valued"]) == (
        2,
        1,
        usual["members"] - 3,
    )
    gap = entries[days[GAP_DAY].isoformat()]
    assert (gap["no_row"], gap["null"]) == (3, 1)  # 5's row is missing that day
    assert (usual["ky"], usual["tdr"]) == (1, 1)  # 23 and 7 in the 20
    assert usual["twse"] + usual["tpex"] == usual["names"] == 20
    assert (usual["delisted"], usual["delisted_missing"]) == (3, 0)  # 25, 26, 27
    assert set(row["delisted"]) == {"2016", "2017"}
    assert set(row["seconds"]) == {"plan", "foreign_pct", "listed", "x5_order"}
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "foreign", "statuses"}
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "## 耗時" in md and "峰值記憶體" in md and "每個訊號日：" in md
    assert "沒有列" in md and "單日最少有值檔數" in md and "`91` 開頭" in md
    assert "依年的下市、轉板股" in md and "其他檔次的缺值比例" in md
    assert "2009-04-30／05-04" in md
    assert tool.DEGENERATE["AJ1"] in md


def test_coverage_only_lists_a_missing_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table foreign_holdings_daily")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"] == {"foreign_holdings_daily": False}
    years = body["hypotheses"]["AJ1"]["coverage"].values()
    assert all(y["valued"] == 0 and y["no_row"] == y["members"] for y in years)
    assert "`foreign_holdings_daily` 沒有（全部缺值）" in (
        out / "coverage.md"
    ).read_text(encoding="utf-8")


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AJ1"])  # fmt: skip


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
