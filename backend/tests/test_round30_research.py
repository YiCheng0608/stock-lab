"""tools/research/round30_research.py: the registered AN1 (#1240).

The registered numbers (N, K, start, thresholds) are asserted as written in
docs/spec/evidence.md 第三十輪：AN1.  The feature and the account are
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
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session

from app.models import Base, IngestionRun, Instrument, MarketBar, RawPayload

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1240#issuecomment-1"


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
r7 = _tool("round7_research")
r8 = _tool("round8_research")
r10 = _tool("round10_research")
r15 = _tool("round15_research")
r23 = _tool("round23_research")
r29 = _tool("round29_research")
tool = _tool("round30_research")
NAMES = ("AN1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    an1 = h["AN1"]
    assert an1["engine"] == "portfolio"
    assert an1["keys"] == (("dt_ratio_60", "low"),)
    assert (an1["top"], an1["hold"], an1["start"], an1["rule"]) == (
        20, 60, ("session", date(2016, 7, 1), 62), "daily",
    )  # fmt: skip
    assert an1["short"] == "cash, not filled"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        30,
        1,
        81,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.424
    # the registered algorithm, to the 3rd decimal (the tool does not compute it)
    assert round(ex.validation_min_t(81), 3) == 3.424
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "6e28608b" and tool.DESIGN == "1240"
    assert "6e28608b281bb97fe938f415d04ef849da9861e2".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.DT_TABLE, tool.DT_FIELD, tool.DT_AS_OF) == (
        "day_trade_daily", "day_trade_shares", "data_as_of",
    )  # fmt: skip
    assert tool.DT_SOURCES == {"TWSE": "twse_twtb4u", "TPEx": "tpex_intraday_stat"}
    assert (tool.WINDOW, tool.LAG, tool.VOLUME_MIN) == (60, 2, 0)
    assert tool.MISSING_ORDER == ("short", "no_row", "null", "volume")
    assert tool.TAX_CUT == date(2017, 4, 28)
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert "both markets ranked together, financials not left out" in tool.ORDER
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.delisted_by_year is r23.delisted_by_year
    assert tool.turnover_shares is r29.turnover_shares
    assert "load_context" in tool.load.__code__.co_names
    assert "load_statuses" in tool.load.__code__.co_names
    assert "pr.simulate(" in inspect.getsource(tool.engines)
    assert "ex.turnover_60(" in inspect.getsource(tool.turnover_of)
    for function, call in ((tool.v1_names, "r5.rank("), (tool.y2_names, "r7.rank("),
                           (tool.z2_names, "r8.rank(")):  # fmt: skip
        assert call in inspect.getsource(function)
    assert "r5.order_key(" in inspect.getsource(tool.plan)
    assert "lib.universe(" in inspect.getsource(tool.plan)


def _swap(key: str, value):
    return {"AN1": {**tool.HYPOTHESES["AN1"], key: value}}


def _other(module, name: str, key: str, value):
    return {**module.HYPOTHESES, name: {**module.HYPOTHESES[name], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(monkeypatch):
    """#1240 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    assert tool.definitions()["validation_min_t"] == 3.424
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.421),
        # AN1: the table, the fields, the two sources, the item's market, the
        # bar of data_as_of, two rows on one bar, the denominator
        (tool, "DT_TABLE", "securities_lending_daily"),
        (tool, "DT_FIELD", "day_trade_buy_value"),
        (tool, "DT_AS_OF", "trading_date"),
        (tool, "DT_DATE", "data_as_of"),
        (tool, "DT_SOURCES", {"TWSE": "twse_twtb4u", "TPEx": "twse_twtb4u"}),
        (tool, "DT_SOURCES", {"TWSE": "tpex_intraday_stat", "TPEx": "tpex_intraday_stat"}),
        (tool, "MARKET_RULE", "either market's row"),
        (tool, "AS_OF_RULE", "the bar of trading_date"),
        (tool, "DUPLICATE_RULE", "the sum of the rows"),
        (tool, "VOLUME_RULE", "turnover in NTD"),
        # the window: 60 own non-suspended bars to T−2, sum over sum
        (tool, "WINDOW", 59),
        (tool, "LAG", 0),
        (tool, "WINDOW_RULE", "the market's sessions"),
        (tool, "RATIO_RULE", "the mean of the daily ratios"),
        # the four missing reasons and their order, 0 valued
        (tool, "MISSING_ORDER", ("short", "null", "no_row", "volume")),
        (tool, "MISSING_RULES", {**tool.MISSING_RULES, "volume": "the sum < 0"}),
        (tool, "VOLUME_MIN", -1),
        (tool, "ZERO_RULE", "0 is missing"),
        (tool, "NULL", 3),
        # small first, N 20, K 60, the start
        (tool, "HYPOTHESES", _swap("keys", (("dt_ratio_60", "high"),))),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2016, 7, 1), 61))),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2016, 1, 4), 62))),
        # the order (both markets together, financials kept), T+1's open, the
        # cash, the account
        (tool, "ORDER", "small first, TWSE and TPEx apart"),
        (tool, "ORDER", "small first, both markets, financials left out"),
        (tool, "SHORT_RULE", "filled by the missing ones"),
        (tool, "SALE", "at T's close"),
        (pr, "VERSION", 2),  # simulate's module
        (ex, "VERSION", 3),  # X4's tool (simulate) and turnover_60
        (ex, "TURNOVER_WINDOW", 20),  # turnover_60
        (ex, "TURNOVER_AVAILABLE", "any"),
        # the listed parts: the rank share, the tax cut, V1, Y2, Z2
        (tool, "TURNOVER_RULE", "the rank of all members"),
        (tool, "LOW_SHARE", 0.25),
        (tool, "HIGH_SHARE", 0.75),
        (r29, "VERSION", 2),  # turnover_shares
        (tool, "TAX_CUT", date(2017, 5, 1)),
        (tool, "MEDIAN_RULE", "the pooled median"),
        (r5, "HYPOTHESES", _other(r5, "V1", "top", 19)),
        (r5, "VERSION", 2),
        (r7, "HYPOTHESES", _other(r7, "Y2", "keys", (("turnover_cv_240", "high"),))),
        (r7, "VERSION", 2),
        (r8, "HYPOTHESES", _other(r8, "Z2", "top", 30)),
        (r8, "VERSION", 2),
        (tool, "OVERLAP_RULE", "over V1's names"),
        (r10, "VERSION", 2),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "MISSING_LABELS", {**tool.MISSING_LABELS, "short": "短"}),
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
        (tool, "CUMULATIVE", 82),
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


# AC-1: the values #1207 AC-1 listed (test_round29_research.FROZEN) and
# round29_research's on master 6e28608b (the registration's merge, #1237),
# the start of this task; no research tool was merged since.
# forward_watch's F2 row reads round10_research's hash, its P2 row
# round15_research's and its A1 row round17_research's; AN1 reads
# explore_research (simulate, turnover_60), round5／7／8 (V1, Y2, Z2),
# round10 (the overlap), round15 (the statuses), round23 (the members by
# year) and round29 (the rank share).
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
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_the_other_tools_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == FROZEN[name]


def test_every_other_research_tool_is_frozen():
    """AC-1: every research entry on master but this one is in FROZEN; an
    entry newer than this round (its ``ROUND`` above 30) does not count
    (#1264 決定 7412127167)."""

    entries = {
        path.stem: path.read_text(encoding="utf-8")
        for path in (ROOT / "tools" / "research").glob("*_research.py")
        if "def definitions_sha256" in path.read_text(encoding="utf-8")
    }
    found = set(entries) - {"round30_research"}
    assert set(FROZEN) <= found  # none of the frozen ones is gone
    for name in sorted(found - set(FROZEN)):
        match = re.search(r"^ROUND = (\d+)", entries[name], re.MULTILINE)
        assert match is not None and int(match.group(1)) > 30, name


@pytest.mark.parametrize(
    "name",
    ["round5_research", "round7_research", "round8_research", "round10_research",
     "round15_research", "round17_research", "round23_research", None],
)  # fmt: skip
def test_the_tools_an1_reads_are_the_ledgers(name):
    """AC-1: the hashes AN1 and forward_watch read are the ones in the public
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
    section = doc.split("**第三十輪 AN1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.424 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round30_research.py" in section
    assert "本輪 1 個、累計 81 個" in section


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


def series_of(volumes: list[float], suspended=(), instrument_id: int = 1, dates=None):
    """A series with these volumes; the bars in ``suspended`` are suspended."""

    item = lib.Series(instrument_id)
    item.dates = dates or weekdays(date(2016, 1, 4), len(volumes))
    item.volume = array("d", volumes)
    item.suspended = array("i", [0])
    for k in range(len(volumes)):
        item.suspended.append(item.suspended[-1] + (k in suspended))
    return item


V, N, X = tool.VALUED, tool.NULL, tool.NO_ROW


def trades_of(states: list[tuple[int, float]]) -> tool.DayTrades:
    """Bar k's (state, shares): NO_ROW, NULL or VALUED with its shares."""

    shares = array("d", [0.0]) * len(states)
    marks = bytearray(len(states))
    for k, (state, value) in enumerate(states):
        marks[k] = state
        if state == V:
            shares[k] = value
    return tool.DayTrades(shares, marks)


def ctx_of(symbols=None, **parts) -> tool.Context:
    panel = lib.Panel([], {}, {}, {}, symbols or {})
    base = ex.Context(pr.Market(panel, {}, {}, None))
    return tool.Context(base, **parts)


def on(item, trades, k):
    ctx = ctx_of(trades={item.instrument_id: trades} if trades else {})
    return tool.dt_ratio_60(ctx, item, k)


def test_dt_ratio_60_is_the_sum_over_the_sum():
    """AN1 第 4 點: 60 day-trade shares summed over the 60 volumes summed, not
    the mean of the daily ratios."""

    item = series_of([1000.0] + [100.0] * 61)  # T is bar 61, T−2 bar 59
    trades = trades_of([(V, 900.0)] + [(V, 0.0)] * 61)
    got = on(item, trades, 61)
    assert got == tool.DtRatio(900 / 6900, None, 900.0, 6900.0)
    mean_of_ratios = (0.9 + 0.0 * 59) / 60
    assert got.value != pytest.approx(mean_of_ratios)
    # 0 day-trade shares: valued, 0
    zero = on(item, trades_of([(V, 0.0)] * 62), 61)
    assert zero.value == 0.0 and zero.reason is None


def test_the_window_ends_at_t_minus_2():
    """第 3 點: T−1's and T's rows (missing or huge) do not change it."""

    item = series_of([100.0] * 62)
    base = [(V, 10.0)] * 60
    first = on(item, trades_of(base + [(V, 10.0), (V, 10.0)]), 61)
    assert first.value == pytest.approx(600 / 6000)
    for tail in ([(X, 0.0), (X, 0.0)], [(N, 0.0), (V, 1e9)], [(V, 1e9), (V, 1e9)]):
        assert on(item, trades_of(base + tail), 61) == first
    # bar 0 is in the window (T−2 is bar 59, back 60 bars): a missing row there
    assert on(item, trades_of([(X, 0.0)] + base[1:] + [(V, 0.0)] * 2), 61).reason == (
        "no_row"
    )


def test_a_suspended_bar_is_not_counted_and_the_window_reaches_back():
    """第 3 點: the window is 60 non-suspended bars; a suspended one (its row
    and volume) is skipped and one bar further back is read."""

    volumes = [100.0] * 63
    volumes[30] = 1e9  # the suspended bar's volume is not read
    item = series_of(volumes, suspended={30})
    states = [(V, 10.0)] * 63
    states[30] = (X, 0.0)  # nor its row
    states[0] = (V, 70.0)  # bar 0 comes into the window
    got = on(item, trades_of(states), 62)
    assert got.value == pytest.approx((70 + 10 * 59) / 6000)
    # one bar fewer: 61 non-suspended before T, T−2 back 60 still reaches bar 0
    shorter = series_of(volumes[:62], suspended={30})
    assert on(shorter, trades_of(states[:62]), 61).reason == "short"
    # a suspended bar right before T: T−1 is bar 60, T−2 bar 59 (counting the
    # suspended bar 61 as T−1 would put bar 60's 1e9 in the window)
    item = series_of([100.0] * 63, suspended={61})
    states = [(V, 10.0)] * 63
    states[60] = (V, 1e9)
    assert on(item, trades_of(states), 62).value == pytest.approx(600 / 6000)


def test_t_minus_2_counts_the_items_own_bars_not_the_sessions():
    """實作釋義: T−2 is the item's own second non-suspended bar before T, not
    the second market session (the item has no bar on many sessions)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    own = sessions[::3][:62]  # a bar on every third session only
    item = series_of([100.0] * 62, dates=own)
    states = [(V, 10.0)] * 60 + [(V, 1e9), (V, 1e9)]
    got = on(item, trades_of(states), 61)
    assert got.value == pytest.approx(0.1)
    # by sessions, T−2 would be a session without a bar of the item: the
    # window would not end on bar 59
    t = sessions.index(own[61])
    assert sessions[t - 2] not in own


@pytest.mark.parametrize(
    "volumes, states, k, reason",
    [
        # fewer than 60 bars to T−2: 61 bars, T is bar 60
        ([100.0] * 61, [(V, 1.0)] * 61, 60, "short"),
        # a bar of the window without a row
        ([100.0] * 62, [(V, 1.0)] * 30 + [(X, 0.0)] + [(V, 1.0)] * 31, 61, "no_row"),
        # a row with NULL
        ([100.0] * 62, [(V, 1.0)] * 59 + [(N, 0.0)] + [(V, 1.0)] * 2, 61, "null"),
        # the volumes' sum ≤ 0
        ([0.0] * 62, [(V, 0.0)] * 62, 61, "volume"),
    ],
)
def test_each_missing_reason(volumes, states, k, reason):
    got = on(series_of(volumes), trades_of(states), k)
    assert (got.value, got.reason) == (None, reason)


def test_two_rows_on_one_bar_and_a_row_without_a_bar(tmp_path):
    """DUPLICATE_RULE: two rows of the item's source on one bar (their
    data_as_of the same day) make that bar have no row; a row whose
    data_as_of has no bar of the item is not read (``no_bar``)."""

    days = weekdays(date(2017, 1, 2), 64)
    own = [day for at, day in enumerate(days) if at != 40]  # no bar on day 40
    item = series_of([100.0] * 63, dates=own)
    item.position = {day: k for k, day in enumerate(own)}
    db = tmp_path / "dt.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table day_trade_daily (instrument_id integer, trading_date text, "
        "day_trade_shares integer, source text, data_as_of text)"
    )
    rows = [(1, day.isoformat(), 10, "twse_twtb4u", day.isoformat()) for day in days]
    # a second row on own[10]'s bar: a trading_date no other row has (the
    # table's unique key), the same data_as_of
    rows.append((1, (days[-1] + timedelta(days=30)).isoformat(), 10,
                 "twse_twtb4u", own[10].isoformat()))  # fmt: skip
    con.executemany("insert into day_trade_daily values (?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()
    panel = lib.Panel(own, {1: item}, {}, {}, {1: ("TWSE", "1101", "N1")})
    trades, skipped = tool.load_day_trades(db, panel, days[-1])
    assert dict(skipped) == {"no_bar": 1, "duplicate": 1}
    found = trades[1]
    assert found.state[10] == tool.NO_ROW and found.shares[10] == 0.0
    assert found.state[9] == found.state[11] == tool.VALUED
    assert sum(1 for state in found.state if state == tool.VALUED) == 62
    # the bar of the two rows is in T's window (bar 62, T−2 bar 60, back to 1)
    assert on(item, found, 62).reason == "no_row"


def test_no_row_at_all_is_missing():
    assert on(series_of([100.0] * 62), None, 61).reason == "no_row"


def test_only_the_first_reason_of_the_fixed_order_is_counted():
    """第 5 點, MISSING_ORDER: short, no row, NULL, the volumes ≤ 0."""

    # short and NULL and no volume: short
    states = [(N, 0.0)] * 61
    assert on(series_of([0.0] * 61), trades_of(states), 60).reason == "short"
    # no row and NULL and no volume: no_row
    states = [(X, 0.0)] + [(N, 0.0)] * 61
    assert on(series_of([0.0] * 62), trades_of(states), 61).reason == "no_row"
    # NULL and no volume: null
    assert on(series_of([0.0] * 62), trades_of([(N, 0.0)] * 62), 61).reason == "null"


def planning_ctx(sessions, symbols, statuses=None):
    return SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, symbols=symbols),
        seconds=Counter(),
        statuses=statuses or {},
    )


def test_an1_ranks_small_first_and_lists_only_the_valued(monkeypatch):
    """AN1 第 5、6、11 點: small first (0 first), ties by the hash, a missing
    value not listed, both markets together, financials kept; each reason
    counted; V1／Y2／Z2 on the same T; the rank share; the delisted."""

    sessions = weekdays(date(2017, 4, 26), 4)  # T 0, 1 before 04-28, 2, 3 on/after
    items = {i: item_of(i) for i in range(1, 11)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    values = {1: (0.05, None), 2: (0.0, None), 3: (0.30, None), 4: (0.05, None),
              5: (None, "short"), 6: (None, "no_row"), 7: (0.01, None),
              8: (None, "null"), 9: (None, "volume"), 10: (0.20, None)}  # fmt: skip
    monkeypatch.setattr(
        tool,
        "dt_ratio_60",
        lambda c, item, k: tool.DtRatio(*values[item.instrument_id]),
    )
    turnover = {i: float(i) for i in range(1, 11)}  # 1 the smallest
    monkeypatch.setattr(
        tool, "turnover_of", lambda c, item, k: turnover[item.instrument_id]
    )
    calls = []

    def others(c, day, members):
        calls.append(day)
        if day == sessions[0]:
            return {"V1": {2, 7, 99}, "Y2": {3}, "Z2": set()}
        return {"V1": set(), "Y2": set(), "Z2": set()}

    monkeypatch.setattr(tool, "other_names", others)
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"{2880 + i}", f"N{i}") for i in items}
    ctx = planning_ctx(sessions, symbols, {6: "delisted", 3: "transferred"})
    planned = tool.plan(ctx, "AN1", 1, 4)  # signal days 0 .. 3
    assert calls == sessions
    ties = sorted((1, 4), key=lambda i: pr.tie_break(sessions[0], i))  # 0.05 and 0.05
    # 0 first; TWSE (odd) and TPEx (even) in one list; the missing not listed
    assert planned.picks[1] == [2, 7, *ties, 10, 3]
    assert set(planned.picks) == {1, 2, 3, 4}
    assert planned.population[1] == list(range(1, 11))
    day = planned.days[0]
    counts = {k: day[k] for k in ("members", "valued", "short", "no_row", "null",
                                  "volume", "zero", "names", "twse", "tpex")}  # fmt: skip
    assert counts == {"members": 10, "valued": 6, "short": 1, "no_row": 1, "null": 1,
                      "volume": 1, "zero": 1, "names": 6, "twse": 3,
                      "tpex": 3}  # fmt: skip
    assert day["median"] == pytest.approx((0.05 + 0.05) / 2)  # 0, .01, .05, .05, .2, .3
    assert (day["delisted"], day["delisted_missing"]) == (2, 1)  # 6 missing, 3 not
    # the rank shares: i / 10; the names 2, 7, 1, 4, 10, 3
    shares = sorted(i / 10 for i in (2, 7, 1, 4, 10, 3))
    assert day["turnover_median"] == pytest.approx((shares[2] + shares[3]) / 2)
    assert (day["turnover_low"], day["turnover_high"]) == (2, 1)  # 1, 2 ≤ .2; 10 > .8
    assert day["overlap"] == {"V1": pytest.approx(2 / 6), "Y2": pytest.approx(1 / 6),
                              "Z2": None}  # fmt: skip
    assert (day["v1_common"], day["v1_names"], day["y2_common"], day["z2_names"]) == (
        2, 3, 1, 0,
    )  # fmt: skip
    assert planned.overlap["AN1_V1"] == {"2017": [pytest.approx(2 / 6)]}
    assert planned.overlap["AN1_Z2"] == {}  # Z2 without a list: not averaged
    rows = [r for r in planned.rows if r["signal_date"] == sessions[0].isoformat()]
    assert [r["dt_ratio_60"] for r in rows] == [0.0, 0.01, 0.05, 0.05, 0.2, 0.3]
    assert [r["turnover_share"] for r in rows][:2] == [0.2, 0.7]
    year = planned.coverage["2017"]
    assert (year["days"], year["members"], year["valued"], year["min_valued"]) == (
        4, 40, 24, 6,
    )  # fmt: skip
    assert (year["short"], year["no_row"], year["null"], year["volume"]) == (4, 4, 4, 4)
    by_year = tool.delisted_by_year(planned.coverage)["2017"]
    assert (by_year["delisted"], by_year["delisted_missing"]) == (8, 4)
    assert by_year["others_share"] == pytest.approx(12 / 32)
    tax = tool.tax_medians(planned.medians)
    assert (tax["before"]["days"], tax["after"]["days"]) == (2, 2)
    assert tax["before"]["median"] == pytest.approx(0.05)
    assert set(ctx.seconds) == {"dt_ratio_60", "turnover_60"}


def test_a_day_without_a_list_is_not_averaged(monkeypatch):
    """實作釋義「重疊比例只列出」: AN1 without a list: no share that day."""

    sessions = weekdays(date(2018, 1, 2), 2)
    items = {i: item_of(i) for i in (1, 2)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    monkeypatch.setattr(
        tool,
        "dt_ratio_60",
        lambda c, item, k: tool.DtRatio(None, "no_row"),
    )
    monkeypatch.setattr(tool, "turnover_of", lambda c, item, k: 1.0)
    monkeypatch.setattr(
        tool, "other_names", lambda c, d, m: {"V1": {1}, "Y2": {2}, "Z2": {1, 2}}
    )
    planned = tool.plan(planning_ctx(sessions, {}), "AN1", 1, 2)
    assert planned.picks == {1: [], 2: []}
    assert all(day["overlap"] == {"V1": None, "Y2": None, "Z2": None}
               for day in planned.days)  # fmt: skip
    assert planned.overlap == {"AN1_V1": {}, "AN1_Y2": {}, "AN1_Z2": {}}
    assert planned.medians == []
    assert tool.overlap_summary(planned.overlap["AN1_V1"])["days"] == 0


def test_the_turnover_summary_counts_both_ends():
    summary = tool.turnover_summary({"2017": [0.1, 0.2, 0.5], "2018": [0.81, 0.8]})
    assert summary["names"] == 5 and summary["median"] == 0.5
    assert (summary["low"], summary["high"]) == (2, 1)  # 0.8 is not > 0.8
    assert summary["years"]["2018"]["high_share"] == 0.5


def test_coverage_only_plans_no_picks(monkeypatch):
    sessions = weekdays(date(2016, 1, 4), 3)
    items = {i: item_of(i) for i in (1, 2)}
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: [(items[i], 0) for i in items]
    )
    monkeypatch.setattr(
        tool,
        "dt_ratio_60",
        lambda c, item, k: tool.DtRatio(0.1) if item.instrument_id == 1
        else tool.DtRatio(None, "no_row"),
    )  # fmt: skip
    monkeypatch.setattr(tool, "turnover_of", lambda c, item, k: 1.0)
    calls = []
    monkeypatch.setattr(
        tool, "other_names",
        lambda c, d, m: calls.append(d) or {"V1": {1}, "Y2": set(), "Z2": {2}},
    )  # fmt: skip
    planned = tool.plan(planning_ctx(sessions, {}), "AN1", 1, 2, keep_rows=False)
    assert planned.picks == {} and planned.days == [] and planned.rows == []
    assert calls == sessions[:2]  # the lists in the coverage too (counts only)
    entry = planned.coverage["2016"]["days_list"][0]
    assert (entry["no_row"], entry["v1_common"], entry["z2_common"]) == (1, 1, 0)


def test_the_delisted_count_reads_this_tools_statuses(monkeypatch):
    ctx = SimpleNamespace(statuses={1: "delisted", 2: "transferred", 3: "active"})
    members = [(item_of(i), 0) for i in (1, 2, 3)]
    assert tool._gone(ctx, members, {2, 3}) == (2, 1)
    monkeypatch.setattr(tool, "DELISTED_STATUSES", ("delisted",))
    assert tool._gone(ctx, members, {2, 3}) == (1, 0)


def test_v1_y2_z2_are_their_tools_own_lists(monkeypatch):
    """實作釋義「重疊比例只列出」: each tool's own ``rank`` on its own
    ``HYPOTHESES`` and context, the first 20."""

    seen = []

    def ranker(module, code):
        def rank(c, spec, day, members):
            seen.append((code, spec is module.HYPOTHESES[code], c))
            return SimpleNamespace(rows=[(i, {}, "") for i in range(30, 0, -1)])

        return rank

    monkeypatch.setattr(r5, "rank", ranker(r5, "V1"))
    monkeypatch.setattr(r7, "rank", ranker(r7, "Y2"))
    monkeypatch.setattr(r8, "rank", ranker(r8, "Z2"))
    ctx = SimpleNamespace(v1="v1", y2="y2", z2="z2", seconds=Counter())
    got = tool.other_names(ctx, date(2017, 1, 3), [])
    assert got == {code: set(range(11, 31)) for code in ("V1", "Y2", "Z2")}
    assert seen == [("V1", True, "v1"), ("Y2", True, "y2"), ("Z2", True, "z2")]
    assert set(ctx.seconds) == {"v1_order", "y2_order", "z2_order"}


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
    """第 6 點「調倉」: T+1's open, 1/20 of the account's cash (1/60 of the
    equity) each, held 60 sessions (sold at the 60th close); one not bought
    (limit up or no bar) is skipped, not replaced; fewer than 20 leave cash."""

    prices = {
        (i, s): (10.0, 10.0 + s / 100) for i in (1, 2, 3, 4) for s in range(1, 66)
    }
    del prices[(4, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 4], 2: [3]}, population={1: [1, 2]})
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AN1", planned, 1, 65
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
    sessions = weekdays(date(2017, 3, 27), 6)
    prices = {(1, s): (10.0, (11.0, 12.0, 12.0, 13.0)[s - 1]) for s in (1, 2, 3, 4)}
    prices.update({(2, s): (10.0, 10.0) for s in (1, 2, 3, 4)})
    days = [{"signal_date": sessions[0].isoformat(), "names": 1, "twse": 1, "tpex": 0},
            {"signal_date": sessions[1].isoformat(), "names": 2, "twse": 1,
             "tpex": 1}]  # fmt: skip
    plan = tool.Plan(picks={1: [1], 2: [1, 2]}, population={1: [1, 2], 2: [1, 2]},
                     days=days, overlap={"AN1_V1": {"2017": [0.5]}, "AN1_Y2": {},
                                         "AN1_Z2": {"2017": [1.0, 0.0]}},
                     turnover={"2017": [0.3, 0.9]})  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 4))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan", lambda *a, **k: plan)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices))  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AN1", "exploration")
    units1 = pr.buy_units(1 / 1200, 10.0)
    eq1 = 1 - 1 / 1200 + units1 * 11.0
    assert result["days"][0]["invested"] == pytest.approx(units1 * 11 / eq1)
    assert result["unsold_share"] == 1.0  # every position due after the segment
    row = tool._row(result)
    assert row["names"] == 1.5
    assert row["overlap_v1"] == {"days": 1, "mean": 0.5}
    assert row["overlap_y2"] == {"days": 0, "mean": None}
    assert row["overlap_z2"] == {"days": 2, "mean": 0.5}
    assert row["turnover_median"] == pytest.approx(0.6)
    listed = result["listed"]["2017"]
    assert (listed["days"], listed["names"], listed["twse"], listed["tpex"]) == (
        2, 1.5, 2, 1,
    )  # fmt: skip


def test_the_start_is_the_registered_one():
    sessions = weekdays(date(2016, 1, 1), 5000)  # to 2035
    spec = tool.HYPOTHESES["AN1"]
    first, last = tool.segment_window(sessions, "exploration", spec)
    # the 62nd session from 2016-07-01 (weekdays here) is the first signal day
    assert sessions[first - 1] == weekdays(date(2016, 7, 1), 62)[-1]
    assert sessions[last] == date(2019, 12, 31)
    # the T before it does not buy
    assert first - 2 not in range(first - 1, last)
    first, last = tool.segment_window(sessions, "validation", spec)
    assert sessions[first] == date(2020, 1, 2) and sessions[last] == date(2024, 9, 27)
    first, _ = tool.segment_window(sessions, "used", spec)
    assert sessions[first] == date(2024, 9, 30)


def test_no_signal_day_before_the_start(monkeypatch):
    """第 8 點: the T before the 62nd session from 2016-07-01 buys nothing."""

    sessions = weekdays(date(2016, 6, 1), 200)
    seen = []
    monkeypatch.setattr(
        tool, "plan",
        lambda c, n, first, last, keep_rows=True: seen.append(first)
        or tool.Plan(),
    )  # fmt: skip
    monkeypatch.setattr(tool, "SEGMENTS", {**tool.SEGMENTS,
                                           "exploration": (None, sessions[-1])})  # fmt: skip
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions), seconds=Counter())
    tool.run_portfolio(ctx, Path("unused"), "AN1", "exploration", coverage_only=True)
    start = sessions.index(weekdays(date(2016, 7, 1), 62)[-1])
    assert seen == [start + 1]  # plan reads signal days first − 1 = start on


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
        (3.421, "前瞻觀察"),  # round 29's threshold is not this round's
        (3.423, "前瞻觀察"),
        (3.424, "通過"),
        (4.0, "通過"),
    ],
)
def test_the_validation_passes_from_3_424(t, verdict):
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
ZERO = 9  # 0 day-trade shares
NO_ROWS = 11  # never a row
NULL_DT = 13  # day_trade_shares NULL
OTHER_MARKET = 15  # a TWSE stock with TPEx rows only
SHIFTED = 17  # trading_date one calendar day after data_as_of
BOTH = 19  # a TWSE stock with TPEx rows too on its first 10 days
GAP, GAP_DAY = 5, 300  # no row on that day only


def trading_days() -> list[date]:
    return weekdays(date(2016, 4, 1), SESSIONS)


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


def volume_of(i: int, t: int) -> int:
    return 2_000_000 + 10_000 * i + 5_000 * (t % 7)


def rate_of(i: int) -> float:
    """The day-trade share of the volume: rises with i, 0 for ZERO."""

    return 0.0 if i == ZERO else 0.01 * i


def day_trade_rows(days: list[date]) -> list[dict]:
    rows = []
    for i in (*STOCKS, *DELISTED, TRANSFERRED, TWIN):
        if i == NO_ROWS:
            continue
        own = "twse_twtb4u" if exchange_of(i) == "TWSE" else "tpex_intraday_stat"
        source = "tpex_intraday_stat" if i == OTHER_MARKET else own
        for t in bar_range(i):
            if i == GAP and t == GAP_DAY:
                continue
            shares = None if i == NULL_DT and t == GAP_DAY else round(
                rate_of(i) * volume_of(i, t)
            )  # fmt: skip
            traded = days[t] + timedelta(days=1) if i == SHIFTED else days[t]
            rows.append({"instrument_id": i, "trading_date": traded.isoformat(),
                         "day_trade_shares": shares, "source": source,
                         "data_as_of": days[t].isoformat()})  # fmt: skip
            if i == BOTH and t < 10:
                rows.append({**rows[-1], "source": "tpex_intraday_stat",
                             "day_trade_shares": 0})  # fmt: skip
    # the other market's rows of the transferred pair (not read): 27 on a TWSE
    # row, 28 on a TPEx one, at 0 (they would top the list)
    rows.append({"instrument_id": TRANSFERRED, "trading_date": days[100].isoformat(),
                 "day_trade_shares": 0, "source": "twse_twtb4u",
                 "data_as_of": days[100].isoformat()})  # fmt: skip
    rows.append({"instrument_id": TWIN, "trading_date": days[500].isoformat(),
                 "day_trade_shares": 0, "source": "tpex_intraday_stat",
                 "data_as_of": days[500].isoformat()})  # fmt: skip
    for row in rows:
        row.update(raw_payload_id=1, collected_at="2026-12-01 00:00:00")
    return rows


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, TRANSFERRED, TWIN]
    status = {**{i: "delisted" for i in DELISTED}, TRANSFERRED: "transferred"}
    symbols = {TWIN: f"S{TRANSFERRED}"}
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
                 "name": f"N{i}", "instrument_type": "stock",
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
                volume = volume_of(i, t)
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
                "insert into day_trade_daily (instrument_id, trading_date, "
                "day_trade_shares, source, data_as_of, raw_payload_id, collected_at) "
                "values (:instrument_id, :trading_date, :day_trade_shares, :source, "
                ":data_as_of, :raw_payload_id, :collected_at)"
            ),
            day_trade_rows(days),
        )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round30") / "stock.db")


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


def test_one_panel_serves_an1_v1_y2_and_z2(loaded):
    days = trading_days()
    assert set(loaded.load_seconds) == {"panel", "day_trades", "statuses"}
    assert loaded.tables == {"day_trade_daily": True}
    # rows after the end are not read; the other market's rows are not used:
    # 15's TPEx rows to the end (600 days), 19's ten and the transferred pair's two
    assert loaded.skipped == {"other_market": 600 + 10 + 2}
    assert loaded.statuses[25] == "delisted"
    assert loaded.statuses[TRANSFERRED] == "transferred"
    assert loaded.panel.sessions[-1] == days[599]
    # 17's 600 rows have trading_date ≠ data_as_of; 19's first ten days in both
    assert loaded.facts["as_of_differs"] == 600
    # and the transferred pair's other-market rows on days 100 and 500
    assert loaded.facts["both_sources"] == 20 + 2 + 2
    for part in (loaded.v1, loaded.y2, loaded.z2):
        assert part.base is loaded.base


def test_dt_ratio_60_on_the_copy(loaded):
    """The item's market's rows on the bars of their data_as_of; no row,
    NULL, 0; the window to T−2; the transferred pair on its own rows."""

    days = trading_days()
    series = loaded.panel.series

    def at(i, t):
        item = series[i]
        return tool.dt_ratio_60(loaded, item, item.position[days[t]])

    def expected(i, t):
        window = range(t - 61, t - 1)  # T−2 back 60
        shares = sum(round(rate_of(i) * volume_of(i, u)) for u in window)
        return shares / sum(volume_of(i, u) for u in window)

    assert at(1, 200).value == pytest.approx(expected(1, 200))
    assert at(1, 60).reason == "short" and at(1, 61).value is not None
    assert at(ZERO, 200) == tool.DtRatio(0.0, None, 0.0, at(ZERO, 200).volume)
    assert at(NO_ROWS, 200).reason == "no_row"
    assert at(OTHER_MARKET, 200).reason == "no_row"
    assert at(SHIFTED, 200).value == pytest.approx(expected(SHIFTED, 200))
    assert at(BOTH, 70).value == pytest.approx(expected(BOTH, 70))  # TPEx's 0 not read
    # the gap and the NULL on day 300: missing while the window holds it
    assert at(GAP, GAP_DAY + 1).value is not None  # T−2 is day 299
    assert at(GAP, GAP_DAY + 2).reason == "no_row"
    assert at(GAP, GAP_DAY + 61).reason == "no_row"
    assert at(GAP, GAP_DAY + 62).value is not None
    assert at(NULL_DT, GAP_DAY + 2).reason == "null"
    # TPEx 27 reads its TPEx rows, not the TWSE 0 of day 100; TWSE 28 its own
    assert at(TRANSFERRED, 100).value == pytest.approx(expected(TRANSFERRED, 100))
    assert at(TWIN, MOVED + 61).value is not None
    assert at(TWIN, MOVED + 60).reason == "short"  # its own bars from day 400


def test_v1_y2_z2_on_the_copy_are_their_tools_lists(loaded):
    days = trading_days()
    day = days[300]
    members = lib.universe(loaded.panel, day, tool.MIN_LOTS)
    got = tool.other_names(loaded, day, members)
    for code, module, part in (("V1", r5, loaded.v1), ("Y2", r7, loaded.y2),
                               ("Z2", r8, loaded.z2)):  # fmt: skip
        rows = module.rank(part, module.HYPOTHESES[code], day, members).rows
        assert got[code] == {row[0] for row in rows[:20]}, code
        assert got[code]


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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AN1") -> int:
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
    data["hypotheses"]["AN1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round30_research", "1240", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (30, 1, 81)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.424)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AN1"]
    assert row["engine"] == "portfolio" and row["names"] == 20
    for key in ("overlap_v1", "overlap_y2", "overlap_z2"):
        assert row[key]["days"] > 0, key
    assert row["turnover_median"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 81 個" in text_ and "驗證段 t ≥ 3.424" in text_
    for key in ("summary_only", "AN1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AN1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AN1", "round30_research", 30, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AN1" / file).is_file(), file
    summary = (out / "AN1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]  # the report's start
    assert lines[3] == tool.OVERLAP_NOTE["AN1_survivor"]
    assert tool.DEGENERATE["AN1"] in summary and tool.LIMITS["AN1"] in summary
    for key in ("AN1_V1", "AN1_Y2", "AN1_Z2", "delisted", "listed", "turnover", "tax"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert "## 依年的下市、轉板股" in summary and "## 每天的名單" in summary
    picks = (out / "AN1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == (
        "signal_date,rank,exchange,symbol,dt_ratio_60,day_trade_shares,volume,"
        "turnover_share,tie"
    )
    on_day = [
        line.split(",") for line in picks[1:] if line.startswith(days[200].isoformat())
    ]
    # small first: 9 (0), then 1, 2, 3 ... (rate 0.01·i), both markets
    assert [r[3] for r in on_day[:4]] == ["S9", "S1", "S2", "S3"]
    assert on_day[0][4] == "0.0" and {r[2] for r in on_day} == {"TWSE", "TPEx"}
    assert len(on_day) == 20
    assert not {f"S{i}" for i in (NO_ROWS, OTHER_MARKET)} & {r[3] for r in on_day}
    tables = read_json(out / "AN1" / "tables.json")
    assert "days_list" not in json.dumps(tables["coverage"])
    assert len(tables["days"]) == tables["window"]["signal_days"]
    assert all(set(day["overlap"]) == {"V1", "Y2", "Z2"} for day in tables["days"])
    first = weekdays(date(2016, 7, 1), 62)[-1]
    assert tables["days"][0]["signal_date"] == first.isoformat()
    assert tables["tax"]["before"]["days"] > 0 and tables["tax"]["after"]["days"] > 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AN1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_unregistered_or_other_codes_are_refused(copied, tmp_path, capsys):
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", hypotheses="AN1,AM1") == 2
    assert any("AM1 not registered" in line for line in refused(capsys))


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table day_trade_daily")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no day_trade_daily table" in line for line in refused(capsys))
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
    data["design"] = "1207"
    data["hypotheses"]["AN1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "other.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert "the report is not an exploration report of this tool" in refused(capsys)


def test_the_validation_runs_once_with_3_424(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AN1", "round30_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["hypotheses"]) == ["AN1"]
    assert validation["min_t"] == 3.424
    tables = read_json(tmp_path / "validation" / "AN1" / "tables.json")
    assert tables["reason"] is None, (tables["reason"], tables["prerequisites"])
    assert tables["min_t"] == 3.424
    days = trading_days()
    assert tables["window"]["first_session"] == days[480].isoformat()
    assert validation["read_until"] == days[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.424（沒有 t 下限）" in text_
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
    assert validation["hypotheses"]["AN1"]["verdict"] == ex.PASSED
    assert list(validation["used"]) == ["AN1"]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (tmp_path / "validation" / "AN1" / "used" / file).is_file(), file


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
    for word in ("excess", "absolute", "verdict", "equity", '"overlap"', '"invested"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert body["tables"] == {"day_trade_daily": True}
    days = trading_days()
    # the exploration's rows only (data_as_of to days[479])
    assert body["facts"] == {"rows": body["facts"]["rows"], "as_of_differs": 480,
                             "both_sources": 20 + 2}  # fmt: skip
    row = body["hypotheses"]["AN1"]
    entries = {e["signal_date"]: e for year in row["coverage"].values()
               for e in year["days_list"]}  # fmt: skip
    assert len(entries) == row["window"]["signal_days"]
    usual = entries[days[200].isoformat()]
    # 11 and 15 without a row of their market; 0 shares (9) valued
    assert (usual["no_row"], usual["null"], usual["short"], usual["volume"]) == (
        2,
        0,
        0,
        0,
    )
    assert usual["valued"] == usual["members"] - 2 and usual["zero"] == 1
    gap = entries[days[GAP_DAY + 2].isoformat()]
    assert (gap["no_row"], gap["null"]) == (3, 1)  # 5's row and 13's NULL in the window
    assert usual["twse"] + usual["tpex"] == usual["names"] == 20
    assert (usual["delisted"], usual["delisted_missing"]) == (3, 0)  # 25, 26, 27
    assert usual["v1_names"] == usual["y2_names"] == usual["z2_names"] == 20
    assert usual["turnover_median"] is not None
    assert set(row["delisted"]) == {"2016", "2017", "2018"}
    assert row["turnover"]["names"] > 0
    assert row["tax"]["before"]["days"] > 0 and row["tax"]["after"]["days"] > 0
    assert set(row["seconds"]) == {"plan", "dt_ratio_60", "turnover_60", "v1_order",
                                   "y2_order", "z2_order"}  # fmt: skip
    assert body["elapsed_seconds"] >= body["load_seconds"] > 0
    assert set(body["load_seconds_parts"]) == {"panel", "day_trades", "statuses"}
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "## 耗時" in md and "峰值記憶體" in md and "每個訊號日：" in md
    assert "不足 60 根" in md and "單日最少有值檔數" in md and "母體中位數" in md
    assert "依年的下市、轉板股" in md and "其他檔次的缺值比例" in md
    assert "`trading_date` 和 `data_as_of` 不同的 480 列" in md
    assert "兩個 `source` 都有列的 22 列" in md
    assert tool.DEGENERATE["AN1"] in md


def test_coverage_only_lists_a_missing_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table day_trade_daily")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"] == {"day_trade_daily": False}
    years = body["hypotheses"]["AN1"]["coverage"].values()
    # every value missing: no row, or too few bars first (28 from day 400)
    assert all(y["valued"] == 0 and y["no_row"] + y["short"] == y["members"]
               for y in years)  # fmt: skip
    assert all(y["no_row"] > 0 and y["null"] == y["volume"] == 0 for y in years)
    assert "`day_trade_daily` 沒有（全部缺值）" in (out / "coverage.md").read_text(
        encoding="utf-8"
    )


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AN1"])  # fmt: skip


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
