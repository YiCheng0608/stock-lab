"""tools/research/round46_research.py: the registered BG2 (#1474).

The registered numbers (N, K, start, segments, thresholds, the exchange) are
asserted as written in docs/spec/evidence.md 第四十六輪：BG2.  T, the
events, the vwap, ``prem_close``, the population of TWSE, the order, the
account and the listed parts are checked on hand-made bars and block rows
(made-up numbers, the expected ones worked out in the test); the gate ("each
once") and the reports run on a synthetic copy on a compressed calendar
(``compressed``): the segments and the floors are moved into the fixture's
sessions, everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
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

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    BlockTrade,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1474#issuecomment-1"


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
r14 = _tool("round14_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
tool = _tool("round46_research")
NAMES = ("BG2",)
MATCHED, SINGLE = "配對交易", "逐筆交易"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, *range(39, 44))),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bg2 = h["BG2"]
    assert bg2["engine"] == "portfolio" and bg2["rule"] == "event_list"
    assert (bg2["top"], bg2["hold"]) == (20, 20)
    assert bg2["start"] == ("date", date(2008, 5, 13))
    assert bg2["short"] == "cash, not filled" and bg2["weight"] == "1/n"
    assert bg2["conditions"] == (("prem_close", ">", 0),)
    assert bg2["exchange"] == "TWSE"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        46,
        1,
        93,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.461
    assert round(ex.validation_min_t(93), 3) == 3.461
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "cbf2c330" and tool.DESIGN == "1474"
    assert tool.DECISION.endswith("issues/1470#issuecomment-7597273581")
    assert (tool.EVENT_START, tool.FIRST_SIGNAL) == (
        date(2008, 5, 12),
        date(2008, 5, 13),
    )
    assert tool.MIN_LOTS == 1000.0
    assert (tool.EXCHANGE, tool.TYPES) == ("TWSE", ("stock", "ipo"))
    assert tool.BLOCK_TABLE == "block_trades"
    assert tool.BLOCK_FIELDS == ("trade_date", "instrument_id", "price", "shares")
    assert set(tool.BLOCK_FIELDS) | {tool.KIND_FIELD} <= set(
        BlockTrade.__table__.columns.keys()
    )
    assert "settlement" not in tool.BLOCK_FIELDS and "symbol" not in tool.BLOCK_FIELDS
    assert tool.CAPITAL_REDUCTION is True
    assert tool.REGISTERED == {"exploration": (9305, 2551), "validation": (5104, 1110)}
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.fill_days is r14.fill_days
    assert tool._fillable is r33._fillable
    assert tool.simulate_with_cash is r42.simulate_with_cash
    assert tool.held_estimate is r42.held_estimate
    assert tool.reduction_adjusted is r42.reduction_adjusted
    assert "universe" in tool.plan_bg2.__code__.co_names
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate_with_cash" in tool.engines.__code__.co_names
    assert "explore_judge" in tool.run_portfolio.__code__.co_names


def _swap(key: str, value):
    return {"BG2": {**tool.HYPOTHESES["BG2"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1474 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.458),
        # 第 3、4 點: the table and its fields, the time a row is known, T
        (tool, "BLOCK_TABLE", "block_trade"),
        (tool, "BLOCK_FIELDS", tool.BLOCK_FIELDS[:-1]),
        (tool, "INSTRUMENT_FIELDS", ("id", "exchange")),
        (tool, "KNOWN_RULE", "trade_date ≤ T"),
        (tool, "EVENT_DAY_RULE", "T = D + 1 calendar day"),
        # the event, the vwap, prem_close, the exact sign, the removed ones
        (tool, "EVENT_RULE", "a NULL row matched by its symbol"),
        (tool, "EXCHANGE", "TPEx"),
        (tool, "TYPES", ("stock",)),
        (tool, "VWAP_RULE", "the highest price"),
        (tool, "PREMIUM_RULE", "on the adjusted close"),
        (tool, "EXACT_RULE", "floats"),
        (tool, "MISSING_RULE", "a suspended bar removed"),
        # 第 2 點: the population of TWSE, the order, N, K, 1/n, the benchmark
        (tool, "MEMBER_RULE", "both exchanges"),
        (tool, "ORDER", "the hash only"),
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("exchange", "TPEx")),
        (tool, "HYPOTHESES", _swap("conditions", (("prem_close", ">=", 0),))),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/20 each"),
        (tool, "BENCHMARK", "the whole population every day"),
        (tool, "FILL_RULE", "a fill of the population"),
        # the tools imported: the account without cash (round42), the
        # segments and fill_days (round14), _fillable (round33), the
        # population, the loading and explore_judge (explore_research)
        (r42, "VERSION", 3),
        (r42, "NO_CASH_COST", 0.0),
        (r42, "NO_CASH_RULE", "a buy of cost 0 counts"),
        (r14, "VERSION", 2),
        (r33, "VERSION", 2),
        (ex, "VERSION", 3),
        # 第 6、7 點: the start, the segments, the bar exclusions
        (tool, "EVENT_START", date(2008, 5, 9)),
        (tool, "FIRST_SIGNAL", date(2008, 5, 12)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2008, 5, 12)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "by D's segment"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 11 點: the listed parts
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "rows": "another"}),
        (tool, "KINDS", {"matched": "配對交易"}),
        (tool, "QUANTILES", (25, 50, 75)),
        (tool, "QUANTILE_RULE", "exclusive"),
        (tool, "REGISTERED", {**tool.REGISTERED, "exploration": (9300, 2551)}),
        (tool, "REGISTERED_SHARE", 0.2),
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
        (tool, "CUMULATIVE", 94),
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
    assert tool.definitions_sha256() == before


def test_the_command_has_no_parameter_flags():
    flags = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--min-free-gb", "--coverage-only",
        "--hypotheses", "--exploration-report", "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


# AC-1: the values on master cbf2c330 (#1474's start): test_round43_research's
# FROZEN with round43_research 第 1 版's own.  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; BG2 reads round14 (segment_window,
# fill_days), round33 (_fillable), round42 (simulate_with_cash,
# held_estimate, reduction_adjusted), round37 (reduction_summary) and
# explore_research (the loading, the population).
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
    assert unfrozen(folder, FROZEN, "round46_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round14_research", "round33_research", "round37_research",
     "round42_research"],
)  # fmt: skip
def test_the_tools_bg2_reads_are_the_ledgers(name):
    """AC-1: the hashes BG2 reads are the ones in the public ledger."""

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
    section = doc.split("**第四十六輪 BG2 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in tool.COVERAGE_NOTES[7:]:  # the others are DEGENERATE's, OVERLAP_NOTE's
        assert note[2:] in section, note
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.461 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round46_research.py" in section
    assert "本輪 1 個、累計 93 個" in section
    rules = doc.split("#### 第四十六輪實作釋義", 1)[1].split("## 隔夜美股條件研究", 1)[
        0
    ]
    assert "**子帳戶沒有現金的那一天不買**" in rules and "#1411" in rules


# --- hand-made bars and block rows ------------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2016, 1, 4), 80)  # 2016-01-04 is a Monday
TWSE_STOCK, TPEX_STOCK, ETF = ("TWSE", "stock"), ("TPEx", "stock"), ("TWSE", "etf")


def series(iid, closes, sessions=SESSIONS, suspended=(), scale=1.0, volume=2_000_000.0):
    """One instrument's bars on ``sessions`` (None: no bar that session);
    adjusted prices are the raw ones times ``scale``."""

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
            getattr(item, name).append(close * scale)
        item.volume.append(volume)
        item.scale.append(scale)
        stopped += k in suspended
        item.suspended.append(stopped)
    return item


def ctx_of(items, blocks, instruments=None, raw=None, quote=None, sessions=SESSIONS):
    """A context of hand-made series: ``raw`` {iid: raw closes by bar}
    (default: the adjusted close ÷ scale)."""

    series_ = {item.instrument_id: item for item in items}
    listed: dict[date, list[int]] = {}
    for item in items:
        for day in item.dates:
            listed.setdefault(day, []).append(item.instrument_id)
    raws = {}
    for item in items:
        closes = (raw or {}).get(item.instrument_id) or [
            c / s for c, s in zip(item.close, item.scale)
        ]
        flags = [int(item.is_suspended(k)) for k in range(len(item.dates))]
        raws[item.instrument_id] = (array("d", closes), array("d", closes),
                                    array("d", closes), array("b", flags))  # fmt: skip
    instruments = {i.instrument_id: TWSE_STOCK for i in items} | (instruments or {})
    symbols = {i: (instruments[i][0], f"S{i}", "") for i in series_}
    panel = lib.Panel(sessions, series_, listed, {}, symbols)
    return SimpleNamespace(
        panel=panel, market=SimpleNamespace(raw=raws), blocks=list(blocks),
        instruments=instruments, seconds=Counter(),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def blk(day, iid, price, shares=1000, kind=MATCHED):
    return tool.Block(day, iid, price, shares, kind)


def flat(iid, close=10.0, count=80, **kw):
    return series(iid, [close] * count, **kw)


def plan(ctx, first, last=None):
    """BG2 on the signal dates ``first − 1`` .. ``last − 1``."""

    return tool.plan_bg2(ctx, tool.HYPOTHESES["BG2"], first, last or first)


T = 30  # a signal date's index (bars from 0, more than 20 before it)


def test_t_is_the_next_market_session_whatever_the_stocks_bars():
    """第 4 點, 實作釋義: D a Friday, T the next Monday (the market's
    sessions); the stock has no bar after D, T is the same."""

    friday = SESSIONS[4]
    assert friday.weekday() == 4 and SESSIONS[5].weekday() == 0
    by_at, _ = tool.bg2_events([blk(friday, 1, 10.5)], {1: TWSE_STOCK}, SESSIONS)
    assert list(by_at) == [5]
    item = series(1, [10.0] * 5)  # bars to D only
    on = plan(ctx_of([item], [blk(friday, 1, 10.5)]), 6)
    assert on.years["2016"]["premium"] == 1 and on.years["2016"]["outside"] == 1
    assert on.picks == {}


def test_a_row_of_t_is_not_in_ts_list():
    """第 4 點: only rows with trade_date < T are used; a row of T is the
    next session's."""

    by_at, _ = tool.bg2_events([blk(SESSIONS[T], 1, 10.5)], {1: TWSE_STOCK}, SESSIONS)
    assert list(by_at) == [T + 1]
    ctx = ctx_of([flat(1)], [blk(SESSIONS[T], 1, 10.5)])
    assert plan(ctx, T + 1).picks == {}
    assert plan(ctx, T + 2).picks == {T + 2: [1]}


def test_a_stock_suspended_on_t_is_not_listed_nor_put_off():
    """第 5 點: T not in the population (suspended): not listed, not put off
    to the next session; otherwise bought at T+1's open."""

    stopped = flat(1, suspended={T})
    ctx = ctx_of([stopped, flat(2)], [blk(SESSIONS[T - 1], 1, 10.5),
                                      blk(SESSIONS[T - 1], 2, 10.5)])  # fmt: skip
    on = plan(ctx, T + 1, T + 10)
    assert on.picks == {T + 1: [2]}
    assert on.population == {T + 1: [2]}
    assert on.years["2016"]["outside"] == 1 and on.years["2016"]["members"] == 1


def test_the_event_rows():
    """第 3、5 點: a NULL instrument, an OTC stock and an ETF are no event;
    a row of price NULL or shares 0 is not in the vwap."""

    d = SESSIONS[T - 1]
    rows = [blk(d, None, 11.0), blk(d, 50, 11.0), blk(d, 60, 11.0),
            blk(d, 1, None), blk(d, 1, 30.0, 0), blk(d, 1, 10.5, 1000)]  # fmt: skip
    instruments = {1: TWSE_STOCK, 50: TPEX_STOCK, 60: ETF}
    by_at, fates = tool.bg2_events(rows, instruments, SESSIONS)
    (event,) = by_at[T].values()
    assert event.instrument_id == 1 and event.rows == [rows[-1]]
    assert (len(fates.null), len(fates.other), len(fates.no_value)) == (1, 2, 2)
    ctx = ctx_of([flat(1), flat(50)], rows, instruments)  # an ETF is not in the panel
    on = plan(ctx, T + 1)
    assert on.picks == {T + 1: [1]}
    assert on.population == {T + 1: [1]}  # neither the OTC stock nor the ETF
    assert on.null["rows"] == 1


def test_the_vwap_by_hand():
    """第 3 點: the shares-weighted mean of the rows, matched and single
    together; one row above and one below the close: the sign of the
    whole."""

    d = SESSIONS[T - 1]
    # 1000 × 10.0 + 3000 × 10.5 = 41,500 over 4,000 = 10.375; ÷ 10.25 − 1 = 1/82
    up = [blk(d, 1, 10.0, 1000, SINGLE), blk(d, 1, 10.5, 3000, MATCHED)]
    # 3000 × 10.0 + 1000 × 10.5 = 40,500 over 4,000 = 10.125 < 10.25
    down = [blk(d, 2, 10.0, 3000, MATCHED), blk(d, 2, 10.5, 1000, SINGLE)]
    ctx = ctx_of([flat(1, 10.25), flat(2, 10.25)], up + down)
    on = plan(ctx, T + 1)
    assert on.picks == {T + 1: [1]}
    events = tool.bg2_events(ctx.blocks, ctx.instruments, SESSIONS)[0][T]
    first, second = events[(1, d)], events[(2, d)]
    tool.premium(ctx, first)
    tool.premium(ctx, second)
    assert first.vwap() == Fraction(83, 8) and first.premium == Fraction(1, 82)
    assert second.vwap() == Fraction(81, 8) and second.premium < 0
    assert on.kinds["mixed"] == 2 and on.kinds["both"] == 2 and on.kinds["multi"] == 2


def test_the_close_of_d_is_the_raw_one():
    """第 3 點: close(D) is the raw close (Market.raw), not the adjusted one
    (a dividend after D: the adjusted close is half)."""

    d = SESSIONS[T - 1]
    above = series(1, [10.0] * 80, scale=0.5)  # adjusted 5.0, raw 10.0
    below = series(2, [10.5] * 80, scale=0.5)  # adjusted 5.25, raw 10.5
    rows = [blk(d, 1, 10.2), blk(d, 2, 10.2)]
    on = plan(ctx_of([above, below], rows), T + 1)
    assert on.picks == {T + 1: [1]}
    assert on.values == [Fraction(10.2) / Fraction(10.0) - 1,
                         Fraction(10.2) / Fraction(10.5) - 1]  # fmt: skip
    assert on.rows[0]["close"] == 10.0


def test_a_premium_of_exactly_0_is_no_event():
    """第 3 點, ``EXACT_RULE``: rows all at the close are 0 however the floats
    round (the float vwap here is 2.2e-16 above it)."""

    d = SESSIONS[T - 1]
    close, shares = 717.28, (1902333, 4209007, 4734007, 3762007)
    floats = sum(close * s for s in shares) / sum(shares) / close - 1
    assert floats > 0  # what a float test would take for an event
    rows = [blk(d, 1, close, s) for s in shares] + [blk(d, 2, 10.0, 1000)] * 2
    on = plan(ctx_of([flat(1, close), flat(2, 10.0)], rows), T + 1)
    assert on.picks == {}
    assert on.values == [0, 0] and on.years["2016"]["premium"] == 0


def test_no_bar_or_no_close_on_d_is_removed_and_listed():
    """第 5 點: no bar on D, a close missing (0) or ≤ 0 removed and counted;
    a suspended bar on D with a close is an event, counted apart; one in
    both counted in both."""

    d = T - 1
    closes = [10.0] * 80
    items = [
        series(1, closes[:d] + [None] + closes[d + 1 :]),  # no bar on D
        flat(2),  # raw close 0 on D
        flat(3),  # raw close −1 on D
        flat(4, suspended={d}),  # suspended, close 10
        flat(5, suspended={d}),  # suspended, close 0: both
    ]
    raw = {i: list(closes) for i in (2, 3, 5)}
    raw[2][d], raw[3][d], raw[5][d] = 0.0, -1.0, 0.0
    rows = [blk(SESSIONS[d], i, 10.5) for i in range(1, 6)]
    on = plan(ctx_of(items, rows, raw=raw), T + 1)
    assert on.removed == Counter(removed=4, suspended=2, both=1)
    year = on.years["2016"]
    assert (year["events"], year["removed"], year["suspended"], year["premium"]) == (
        5, 4, 2, 1,
    )  # fmt: skip
    assert on.picks == {T + 1: [4]}


def test_only_twse_in_the_population_and_the_benchmark():
    """實作釋義「只取上市」: an OTC stock in T's evidence_lib.universe is not
    in the population nor the benchmark; of a transferred stock only the
    TWSE instrument is."""

    d = SESSIONS[T - 1]
    instruments = {1: TWSE_STOCK, 50: TPEX_STOCK, 70: TPEX_STOCK, 71: TWSE_STOCK}
    old = series(70, [10.0] * (T + 1) + [None] * (79 - T))  # the OTC one, to T
    new = flat(71)  # the TWSE one
    ctx = ctx_of([flat(1), flat(50), old, new], [blk(d, 1, 10.5), blk(d, 71, 10.5)],
                 instruments)  # fmt: skip
    members = {
        item.instrument_id for item, _ in lib.universe(ctx.panel, SESSIONS[T], 1000)
    }
    assert members == {1, 50, 70, 71}
    on = plan(ctx, T + 1)
    assert on.population == {T + 1: [1, 71]}
    assert sorted(on.picks[T + 1]) == [1, 71]


def test_the_list_by_hand():
    """第 2 點: prem_close large first, ties by sha256(<T>:<id>), the first
    20 of 25; the population is every TWSE member of T, with or without an
    event; the listed parts of the cap."""

    d = SESSIONS[T - 1]
    prices = {
        i: 10.05 + 0.1 * (i % 7) + (0.1 if i <= 20 else 0.0) for i in range(1, 26)
    }
    rows = [blk(d, i, p) for i, p in prices.items()]
    items = [flat(i) for i in range(1, 28)]
    on = plan(ctx_of(items, rows), T + 1)
    day = SESSIONS[T]
    expected = sorted(range(1, 26), key=lambda i: (-Fraction(prices[i]),
                                                     pr.tie_break(day, i)))  # fmt: skip
    assert on.picks == {T + 1: expected[:20]}
    assert on.population == {T + 1: list(range(1, 28))}
    tied = [i for i in expected if prices[i] == prices[expected[0]]]
    assert len(tied) > 1 and tied == sorted(tied, key=lambda i: pr.tie_break(day, i))
    assert on.capped == 1 and on.years["2016"]["capped"] == 5
    assert on.rows[0]["rank"] == 1 and on.rows[0]["events"] == 25
    assert on.rows[0]["prem_close"] == f"{prices[expected[0]] / 10 - 1:.8f}"
    assert [row["symbol"] for row in on.rows] == [f"S{i}" for i in expected[:20]]


def test_a_day_without_an_event_has_no_list_nor_population():
    ctx = ctx_of([flat(1), flat(2)], [blk(SESSIONS[T - 1], 1, 9.5)])
    on = plan(ctx, T + 1)
    assert on.picks == {} and on.population == {} and on.event_days == 0


def quote_of(prices, locked=()):
    def quote(instrument_id, s):
        found = prices.get((instrument_id, s))
        if found is None:
            return None
        return pr.Quote(
            found[0], found[1], True, locked_up=(instrument_id, s) in locked
        )

    return quote


def test_the_account_by_hand():
    """第 2 點: each name 1/n of T's account (1/20 of the cash); one not
    bought (no bar, locked up) skipped, not replaced; held 20 sessions; T's
    account is the one of T (two signal dates 20 sessions apart use the same
    account); the population of TWSE on the same account, 1/n each."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 80)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 21: [4]},
                              population={1: [1, 2, 3, 4], 21: [1, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "BG2", planned, 1, 79
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 20 / 3)  # 1/n of the account
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert first.account == second.account  # session 21 is session 1's account
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)
    assert mine.equity[1] == pytest.approx(mine.equity[0])  # no list: cash
    assert "no_cash" not in mine.counts


def no_cash_case(monkeypatch):
    """Session 1's account buys 20 names (all its cash) that have no bar on
    their 20th session (20) nor on 21, sold at 22's open; session 21 is the
    same account, its cash is 0 when it would buy name 21 (and the
    population names 21 and 22)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    names = list(range(1, 21))
    prices = {
        (i, s): (10.0, 10.0 + 0.01 * s) for i in range(1, 23) for s in range(0, 200)
    }
    for i in names:
        del prices[(i, 20)], prices[(i, 21)]
    planned = tool.Plan(
        picks={1: names, 21: [21], 60: [21]},
        population={1: names, 21: [21, 22], 60: [21, 22]},
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bg2", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices),
    )  # fmt: skip
    return ctx, planned


def test_an_account_without_cash_does_not_buy(monkeypatch):
    """第四十六輪實作釋義 (as #1411): T's account with no cash (its earlier
    positions due but unsold) buys nothing that day; listed as no_cash, not
    in the buys, the win rate or the unsold share; the equity is the
    engine's; BG2 and the population each."""

    ctx, planned = no_cash_case(monkeypatch)
    old = pr.simulate(planned.picks, ctx.quote, 1, 199, 20, None)
    costs = [p.cost for p in old.positions if p.bought == 21]
    assert len(costs) == 1 and abs(costs[0]) < r42.NO_CASH_COST
    old_population = pr.simulate(planned.population, ctx.quote, 1, 199, 20, None)
    costs = [p.cost for p in old_population.positions if p.bought == 21]
    assert len(costs) == 2 and all(abs(c) < r42.NO_CASH_COST for c in costs)
    result = tool.run_portfolio(ctx, Path("unused"), "BG2", "exploration")
    mine = result["counts"]["BG2"]
    assert (mine["bought"], mine["no_cash"], mine["no_cash_days"]) == (21, 1, 1)
    population = result["counts"][tool.POPULATION]
    assert (population["bought"], population["no_cash"],
            population["no_cash_days"]) == (22, 2, 1)  # fmt: skip
    assert [p.bought for p in result["_positions"]].count(21) == 0
    assert all(p.cost > 0 for p in result["_positions"])
    assert result["win"]["bought"] == 21
    assert result["fill_days"] == {"days": 2}
    assert result["_equity"] == (old.equity, old_population.equity)
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    line = "：BG2 1 檔次（1 個訊號日）、母體 2 檔次（1 個訊號日）"
    head = "子帳戶沒有現金不買（第四十六輪實作釋義，不算進買進、有成交的事件日、勝率與期末未賣）"
    assert f"{head}{line}。" in summary
    overview = tool.overview_markdown(
        {"segment": "exploration", "round": 46, "round_size": 1, "cumulative": 93,
         "definitions_sha256": "0" * 64, "hypotheses": {"BG2": tool._row(result)},
         "command": "x", "copy": {"latest": "x", "alembic": "x"},
         "min_t": tool.MIN_T, "read_until": "2016-12-30"},
        "0" * 64,
    )  # fmt: skip
    assert f"- {head}{line}" in overview


def test_the_limits_by_date():
    """#922: ±7 % to 2015-05-29, ±10 % from 2015-06-01 (the engine's)."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2008, 5, 14)) == Fraction(7, 100)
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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BG2"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_the_blocks_are_read_from_the_start_to_the_end(tmp_path):
    """``KNOWN_RULE``: no row after the segment's last day nor before
    2008-05-12 is read."""

    db = tmp_path / "b.db"
    con = sqlite3.connect(db)
    con.execute("create table block_trades (id integer primary key, trade_date date, "
                "instrument_id int, price float, shares int, trade_kind text)")  # fmt: skip
    for k, day in enumerate(("2008-05-09", "2008-05-12", "2019-12-31", "2020-01-02")):
        con.execute("insert into block_trades values (?, ?, 1, 10.0, 1000, null)",
                    (k + 1, day))  # fmt: skip
    con.commit()
    con.close()
    rows = tool.load_blocks(db, date(2019, 12, 31))
    assert [row.day for row in rows] == [date(2008, 5, 12), date(2019, 12, 31)]


def test_the_start_is_d_2008_05_12():
    """第 6 點: D 2008-05-09 (T 2008-05-12) is not counted, D 2008-05-12
    (T 2008-05-13) is."""

    days = weekdays(date(2008, 3, 3), 80)
    first, _last = tool.segment_window(days, "exploration", tool.HYPOTHESES["BG2"])
    assert days[first - 1] == date(2008, 5, 13)
    rows = [blk(date(2008, 5, 9), 1, 10.5), blk(date(2008, 5, 12), 2, 10.5)]
    ctx = ctx_of([flat(1, sessions=days), flat(2, sessions=days)], rows, sessions=days)
    on = plan(ctx, first, first + 5)
    assert on.picks == {first: [2]}
    assert on.years["2008"]["events"] == 1


def test_a_signal_is_in_the_segment_of_ts_next_session():
    """實作釋義「段的邊界」 (the rule of the general 實作釋義): the
    exploration's last signal date is 2019-12-30; the validation's first is
    2019-12-31, its D 2019-12-30 before the segment and read."""

    days = weekdays(date(2019, 10, 1), 80, skip={date(2020, 1, 1)})
    spec = tool.HYPOTHESES["BG2"]
    _first, last = tool.segment_window(days, "exploration", spec)
    assert days[last - 1] == date(2019, 12, 30) and days[last] == date(2019, 12, 31)
    first, _last = tool.segment_window(days, "validation", spec)
    assert days[first - 1] == date(2019, 12, 31)
    ctx = ctx_of([flat(1, sessions=days)], [blk(date(2019, 12, 30), 1, 10.5)],
                 sessions=days)  # fmt: skip
    assert plan(ctx, first).picks == {first: [1]}
    assert plan(ctx, last).picks == {}  # the exploration's last signal date


def test_the_listed_parts_by_hand():
    """第 11 點: by T's year, the rows (multi, mixed, the kinds, trade_kind
    NULL or another), the cap, the removed ones and the quantiles."""

    d = SESSIONS[T - 1]
    rows = [
        blk(d, 1, 10.5, 1000, MATCHED), blk(d, 1, 10.5, 1000, MATCHED),  # multi
        blk(d, 2, 10.5, 3000, SINGLE), blk(d, 2, 9.5, 1000, MATCHED),  # mixed, both
        blk(d, 3, 9.0, 1000, None),  # trade_kind NULL
        blk(d, 4, 10.0, 1000, "其他"), blk(d, 4, 10.0, 1000, SINGLE),  # another
    ]  # fmt: skip
    on = plan(ctx_of([flat(i) for i in range(1, 5)], rows), T + 1)
    assert dict(on.kinds) == {"events": 4, "multi": 3, "mixed": 1, "matched": 1,
                              "both": 1, "other_events": 2, "other_rows": 2}  # fmt: skip
    year = on.years["2016"]
    assert (year["events"], year["premium"], year["members"], year["listed"]) == (
        4, 2, 2, 2,
    )  # fmt: skip
    assert (year["event_days"], year["fill_days"], year["filled"]) == (1, 1, 2)
    assert on.capped == 0
    parts = tool.quantile_parts(on.values)
    assert parts["all"]["count"] == 4 and parts["above"]["count"] == 2


def test_the_quantiles_by_hand():
    values = [Fraction(v, 100) for v in (-1, 0, 1, 2, 3)]
    parts = tool.quantile_parts(values)
    assert parts["all"]["values"] == pytest.approx(
        {"p10": -0.006, "p25": 0.0, "p50": 0.01, "p75": 0.02, "p90": 0.026}
    )
    assert parts["above"]["count"] == 3
    assert parts["above"]["values"]["p10"] == pytest.approx(0.012)
    assert parts["above"]["values"]["p50"] == pytest.approx(0.02)
    assert tool.quantile_parts([Fraction(1, 100)])["all"]["values"] is None


def test_the_coverage_estimates_by_hand():
    """--coverage-only: the held names (round42_research.held_estimate) and
    the invested share without prices."""

    filled = {1: 3, 5: 1}
    # sessions 1..8 have one fill in the last 4 buy sessions, 9 and 10 none
    assert tool.invested_estimate(filled, 1, 10, 4) == pytest.approx(0.2)
    assert tool.held_estimate(filled, 1, 10, 4)["mean"] == pytest.approx(
        (3 * 4 + 1 * 4) / 10
    )


def test_the_questions_before_the_exploration():
    days = weekdays(date(2016, 1, 4), 3 * 261)
    result = {"years": {"2016": {"members": 5}, "2018": {"members": 1}},
              "null": {"picks": 0}}  # fmt: skip
    q = tool.questions(result, days, 1, date(2018, 12, 31))
    assert q == {"picks_null": 0, "zero_years": ["2017"], "partial_years": {}}
    q = tool.questions(result, days, 10, date(2018, 12, 31))
    assert q["zero_years"] == ["2017"] and q["partial_years"] == {"2016": 5}
    assert tool.registered("exploration", 9305, 2551)["ask"] is False
    assert tool.registered("exploration", 8300, 2551)["ask"] is True  # −10.8 %
    assert tool.registered("validation", 5104, 1250)["ask"] is True
    reg = tool.registered("validation", 5000, 1110)
    assert reg["members"] == [5000, 5104, pytest.approx(5000 / 5104 - 1)]


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.458, "前瞻觀察"), (3.46, "前瞻觀察"),
     (3.461, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_461(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 500
STOCKS = range(1, 25)
OTC = 30
ETF_ID = 31
DELISTED = {25: 300, 27: 400}  # the last bar's index, one in each segment
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2014, 6, 2), N_SESSIONS)


DAYS = trading_days()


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


def block_rows(ids, prices, payload: int) -> list[dict]:
    """A few block trades a session: premiums and discounts, a NULL
    instrument, an OTC stock and an ETF (no events)."""

    out, number = [], 0
    for t, day in enumerate(DAYS):
        for i in [*ids, None]:
            if noise(i or 0, t, "b") < 0.2:
                continue
            last = DELISTED.get(i, N_SESSIONS) if i else N_SESSIONS
            if t > last:
                continue
            close = prices[i][t][3] if i in prices else 20.0
            for k in range(1 + (t + (i or 0)) % 2):
                number += 1
                price = round(close * (1 + 0.02 * noise(i or 0, t, f"p{k}")), 2)
                out.append(
                    {"trade_date": day, "instrument_id": i, "symbol": f"S{i}",
                     "name": None, "trade_kind": MATCHED if k == 0 else SINGLE,
                     "settlement": None, "price": price, "shares": 1000 * (1 + k),
                     "amount": price * 1000 * (1 + k), "row_number": number,
                     "source": "twse_bfiauu", "data_as_of": day,
                     "raw_payload_id": payload, "collected_at": datetime(2026, 12, 10)}
                )  # fmt: skip
    return out


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    days = trading_days()
    ids = [*STOCKS, *DELISTED, OTC, ETF_ID]
    kinds = {OTC: ("TPEx", "stock"), ETF_ID: ("TWSE", "etf")}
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
                {"id": i, "exchange": kinds.get(i, TWSE_STOCK)[0], "symbol": f"S{i}",
                 "name": f"N{i}", "instrument_type": kinds.get(i, TWSE_STOCK)[1],
                 "status": "delisted" if i in DELISTED else "active"}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, prices = [], {}
        for i in ids:
            prices[i] = path(i)
            for t, day in enumerate(days):
                if t > DELISTED.get(i, N_SESSIONS):
                    break
                open_, high, low, close = prices[i][t]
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
        db.execute(insert(BlockTrade), block_rows(ids, prices, payload.id))
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round46") / "stock.db")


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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BG2") -> int:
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
    data["hypotheses"]["BG2"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def drop_blocks(db: Path) -> None:
    con = sqlite3.connect(db)
    con.execute("drop table block_trades")
    con.commit()
    con.close()


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round46_research", "1474", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (46, 1, 93)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.461)
    assert report["read_until"] == DAYS[349].isoformat()
    row_ = report["hypotheses"]["BG2"]
    assert row_["engine"] == "portfolio" and row_["fill_days"]["days"] > 0
    assert 0 < row_["invested"] <= 1  # 第 11 點: the simulation's
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 93 個" in text_ and "驗證段 t ≥ 3.461" in text_
    for key in ("summary_only", "BG2_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BG2"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BG2", "round46_research", 46, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "BG2" / file).is_file(), file
    summary = (out / "BG2" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BG2_survivor"]
    assert tool.DEGENERATE["BG2"] in summary and tool.LIMITS["BG2"] in summary
    for key in ("years", "rows", "capped", "removed", "quantiles", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "BG2" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) > 1
    tables = read_json(out / "BG2" / "tables.json")
    assert sum(row["members"] for row in tables["years"].values()) > 0
    assert tables["null"]["rows"] > 0 and tables["null"].get("picks", 0) == 0
    assert tables["rows"]["matched"] > 0 and tables["rows"]["both"] > 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BG2 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_exploration_needs_the_table(copied, tmp_path, monkeypatch, capsys):
    drop_blocks(copied)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no block_trades table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "x").exists()


def test_the_validation_needs_the_table(explored, tmp_path, monkeypatch, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    drop_blocks(db)
    loads: list = []
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    capsys.readouterr()
    assert validate(db, tmp_path / "v", report) == 2
    assert any("no block_trades table" in line for line in refused(capsys))
    assert loads == [] and not (tmp_path / "v").exists()
    assert not [e for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
                if e["segment"] == "validation"]  # fmt: skip


def test_coverage_only_runs_without_the_table(copied, tmp_path):
    drop_blocks(copied)
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert read_json(out / "coverage.json")["tables"] == {"block_trades": False}
    assert "`block_trades` 沒有" in (out / "coverage.md").read_text(encoding="utf-8")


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


def test_the_validation_runs_once_with_3_461(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BG2", "round46_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.461
    assert validation["read_until"] == DAYS[429].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.461（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BG2"]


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
    ``capital_reduction=True`` and puts ``load_market`` back; the block rows
    to the segment's last day; the instruments' exchange and type."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, DAYS[200], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]
    assert max(row.day for row in ctx.blocks) == DAYS[200]
    assert min(row.day for row in ctx.blocks) == DAYS[0]
    assert any(row.instrument_id is None for row in ctx.blocks)
    assert ctx.instruments[OTC] == ("TPEx", "stock")
    assert ctx.instruments[ETF_ID] == ("TWSE", "etf")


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
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration", "validation"]
    assert body["tables"] == {"block_trades": True}
    row_ = body["segments"]["exploration"]["hypotheses"]["BG2"]
    assert set(row_["seconds"]) >= {"plan", "events"}
    assert row_["held"]["mean"] > 0 and 0 < row_["invested"] <= 1
    assert row_["null"]["rows"] > 0 and row_["null"].get("picks", 0) == 0
    assert set(row_["questions"]) == {"picks_null", "zero_years", "partial_years",
                                      "registered"}  # fmt: skip
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "blocks",
    }  # fmt: skip
    # the same counts as the exploration
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BG2" / "tables.json")
    for key in ("years", "rows", "capped", "removed", "quantiles", "null"):
        assert row_[key] == tables[key], key
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段第 7 點的對照" in md
    assert tool.DEGENERATE["BG2"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BG2"])  # fmt: skip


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
