"""tools/research/round41_research.py: the registered BB1 (#1394).

The registered numbers (N, K, segments, start, thresholds) are asserted as
written in docs/spec/evidence.md 第四十一輪：BB1.  The contract of a day,
``basis_5``, the last trading day, the dividend exclusions, the order and the
account are checked on hand-made rows (made-up numbers, the expected ones
worked out in the test; no TAIFEX file); the gate ("each once") and the
reports run on a synthetic copy on a compressed calendar (``compressed``):
the segments and the floors are moved into the fixture's 700 sessions,
everything else is the registered one.
"""

from __future__ import annotations

import csv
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
    ChipSnapshot,
    CorporateAction,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    StockFuturesDaily,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1394#issuecomment-1"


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
r9 = _tool("round9_research")
r10 = _tool("round10_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
tool = _tool("round41_research")
NAMES = ("BB1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research", "round32_research", "round33_research",
              "round34_research", "round37_research", "round39_research",
              "round40_research", "model_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bb1 = h["BB1"]
    assert bb1["engine"] == "portfolio" and bb1["rule"] == "daily"
    assert (bb1["top"], bb1["hold"]) == (10, 20)
    assert (bb1["basis_days"], bb1["basis_min_days"]) == (5, 3)
    assert bb1["start"] == ("date", date(2014, 5, 9))
    assert bb1["short"] == "cash, not filled" and bb1["weight"] == "1/N"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1, 41, 1, 90,
    )  # fmt: skip
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.452
    assert round(ex.validation_min_t(90), 3) == 3.452
    assert tool.SEGMENTS == {
        "exploration": (None, date(2019, 12, 31)),
        "validation": (date(2020, 1, 2), date(2024, 9, 27)),
        "used": (date(2024, 9, 30), date(2026, 11, 13)),
    }
    assert tool.START == date(2014, 5, 9)
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "0492eade" and tool.DESIGN == "1394"
    assert tool.FUTURES_TABLE == "stock_futures_daily"
    assert tool.FUTURES_FIELDS == (
        "trade_date", "contract", "instrument_id", "near_month", "close", "open_interest",
    )  # fmt: skip
    from app.models import StockFuturesDaily as table

    assert set(tool.FUTURES_FIELDS) <= set(table.__table__.columns.keys())
    assert (tool.BASIS_DAYS, tool.BASIS_MIN_DAYS, tool.YEAR_DAYS) == (5, 3, 365)
    assert tool.LOAD_FROM == ex.LOAD_FROM and tool.CAPITAL_REDUCTION is True
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.short_margin_ratio is r9.short_margin_ratio
    assert tool._fillable is r33._fillable and tool.percentile is r37.percentile
    assert "load_context" in tool.load.__code__.co_names
    assert "load_actions" in tool.load.__code__.co_names
    assert "simulate" in tool.engines.__code__.co_names
    assert {"rank", "_rank", "universe"} <= set(tool.plan_bb1.__code__.co_names)
    inner = [c for c in tool.ranked.__code__.co_consts if hasattr(c, "co_names")]
    assert any("ranking_key" in c.co_names for c in inner)


def _swap(key: str, value):
    return {"BB1": {**tool.HYPOTHESES["BB1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1394 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.449),
        # 第 2 點: the table, its fields, the contracts, the time a row is known
        (tool, "FUTURES_TABLE", "futures"),
        (tool, "FUTURES_FIELDS", tool.FUTURES_FIELDS[:-1]),
        (tool, "STANDARD", r"^[A-Z]{2}[A-Z]$"),
        (tool, "ADJUSTED", r"^[A-Z]{2}$"),
        (tool, "CONTRACT_RULE", "the adjusted ones too"),
        (tool, "AVAILABLE_RULE", "trade_date <= T"),
        (tool, "CHOICE_RULE", "the smaller open_interest"),
        # 第 3 點: basis_5, the eligibility, the order
        (tool, "BASIS_DAYS", 10),
        (tool, "BASIS_MIN_DAYS", 5),
        (tool, "BASIS", "settlement_price / raw_close - 1"),
        (tool, "BASIS_RULE", "the stock's own bars"),
        (tool, "ELIGIBLE_RULE", "every stock with futures"),
        (tool, "ORDER", "basis_5 small first"),
        # 第 4 點 and 實作釋義: the last trading day, the exclusions
        (tool, "YEAR_DAYS", 364),
        (tool, "EXPIRY_WEEKDAY", 4),
        (tool, "EXPIRY_WEEK", 2),
        (tool, "LAST_DAY_RULE", "always the third Wednesday"),
        (tool, "ACTION_RULE", "the cash dividends only"),
        (tool, "EXCLUDE_YEAR", "an action_date in [T - 365, T]"),
        (tool, "EXCLUDE_RECENT", "none"),
        (research, "PRODUCT_FACTOR_ACTIONS", ("capital_reduction",)),
        # 第 5、6 點: K, N, the weights, the benchmark
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 20)),
        (tool, "HYPOTHESES", _swap("order", "the hash only")),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the TAIEX"),
        (ex, "VERSION", 3),  # the population, the loading, explore_judge
        # 第 9、10 點: the start, the segments, the bar exclusions
        (tool, "START", date(2014, 5, 12)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2014, 5, 12)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "the round's own"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 7 點: the listed parts, B1's and X6's lists with their tools
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "b1": "another share"}),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "counts": "the mean"}),
        (tool, "SUBSET_RULE", "the top 50"),
        (tool, "SUBSET", "population"),
        (tool, "EXCHANGES", ("TWSE",)),
        (tool, "ETF_TYPE", "fund"),
        (tool, "PERCENTILES", (0.25, 0.5, 0.75)),
        (tool, "FEW_NAMES", 5),
        (tool, "DAY_KEYS", tool.DAY_KEYS[1:]),
        (r9, "VERSION", 2),  # B1's list and short_margin_ratio
        (r9, "HYPOTHESES", {**r9.HYPOTHESES, "B1": {**r9.HYPOTHESES["B1"], "top": 19}}),
        (ex, "HYPOTHESES", {**ex.HYPOTHESES, "X6": {**ex.HYPOTHESES["X6"], "top": 9}}),
        (r10, "VERSION", 2),  # overlap_share's tool
        (r37, "VERSION", 4),  # percentile's tool
        (r33, "VERSION", 2),  # _fillable's tool
        # common
        (tool, "MIN_LOTS", 500),
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "from 2013"),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "MIN_T", 1.96),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 91),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # evidence.md 開頭「還原」
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the adjusted close in basis_5"),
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


# AC-1: the values on master 0492eade (#1394's start): test_round39_research's
# FROZEN with round39_research's own.  forward_watch's F2, P2 and A1 rows read
# round10, round15 and round17; BB1 reads round9 (B1's list,
# short_margin_ratio), explore_research (X6's list, the loading), round10
# (the share), round33 (_fillable) and round37 (percentile).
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
    assert unfrozen(folder, FROZEN, "round41_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round9_research", "round10_research", "round33_research"],
)
def test_the_tools_bb1_reads_are_the_ledgers(name):
    """AC-1: the hashes BB1 reads are the ones in the public ledger."""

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
    section = doc.split("**第四十一輪 BB1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.452 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round41_research.py" in section
    assert "本輪 1 個、累計 90 個" in section
    for name in ("picks.csv", "trades.csv"):
        assert f"`{name}` 不公開" in section, name


# --- the futures, basis_5, the last trading day and the exclusions by hand --------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2021, 1, 4), 400)  # 2021-01-04 (Mon) .. 2022-07
AT = 100  # the signal date T's index; T−5 .. T−1 are 95 .. 99


def series(iid, sessions=SESSIONS, skip=(), suspended=(), close=50.0):
    """A stock's bars (adjusted close ``close``), ``skip``: no bar."""

    item = lib.Series(iid)
    count = 0
    item.suspended.append(0)
    for at, day in enumerate(sessions):
        if at in skip:
            continue
        item.position[day] = len(item.dates)
        item.dates.append(day)
        item.session.append(at)
        for name in ("open", "high", "low", "close"):
            getattr(item, name).append(close)
        item.volume.append(1e6)
        item.scale.append(1.0)
        count += at in suspended
        item.suspended.append(count)
    return item


def futures_row(
    at, contract, iid, close, month="202106", interest=100, sessions=SESSIONS
):
    return (sessions[at], contract, iid, month, close, interest)


def ctx_of(rows, raw=None, sessions=SESSIONS, skip=None, suspended=None, ex_dates=None,
           kinds=None, ids=None, quote=None, symbols=None):  # fmt: skip
    """``raw``: id -> the raw close (a number, or {index: value}); the
    adjusted close is 50 throughout."""

    raw = raw or {}
    skip, suspended = skip or {}, suspended or {}
    ids = (
        ids
        if ids is not None
        else sorted({row[2] for row in rows if row[2]} | set(raw))
    )
    items = {i: series(i, sessions, skip.get(i, ()), suspended.get(i, ())) for i in ids}
    arrays = {}
    for i, item in items.items():
        given = raw.get(i, 100.0)
        values = [
            given.get(item.session[k], 100.0) if isinstance(given, dict) else given
            for k in range(len(item.dates))
        ]
        zeros = array("d", [0.0]) * len(item.dates)
        arrays[i] = (zeros, zeros, array("d", values), zeros)
    panel = SimpleNamespace(sessions=sessions, series=items, symbols=symbols or {},
                            index_close={})  # fmt: skip
    return SimpleNamespace(
        panel=panel, market=SimpleNamespace(raw=arrays), futures=tool.futures_of(rows),
        ex_dates=ex_dates or {}, kinds=kinds or {}, seconds=Counter(), base=None,
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def test_the_contract_of_a_day():
    """第 2 點: XX# not used (counted); two XXF: the larger open_interest,
    equal ones the smaller code, NULL below 0; instrument_id NULL not used
    (counted); another code not read."""

    rows = [
        futures_row(95, "AAF", 1, 101.0, interest=10),
        futures_row(95, "QAF", 1, 105.0, interest=20),  # the larger: chosen
        futures_row(95, "AA1", 1, 999.0, interest=500),  # adjusted: not used
        futures_row(95, "BBF", 2, 101.0, interest=30),
        futures_row(95, "QBF", 2, 107.0, interest=30),  # equal: BBF (smaller code)
        futures_row(95, "CCF", 3, 101.0, interest=None),
        futures_row(95, "QCF", 3, 109.0, interest=0),  # NULL below 0: QCF
        futures_row(95, "ZZF", None, 101.0),  # no instrument
        futures_row(95, "TXF1", None, 101.0),  # not a stock future code
    ]
    f = tool.futures_of(rows)
    day = SESSIONS[95]
    assert {i: (r.contract, r.close, r.count) for i, r in f.days[day].items()} == {
        1: ("QAF", 105.0, 2), 2: ("BBF", 101.0, 2), 3: ("QCF", 109.0, 2),
    }  # fmt: skip
    assert f.rows["2021"] == {"standard": 7, "adjusted": 1, "unmatched": 1, "other": 1}
    assert f.dates == [day]


def test_only_rows_before_t_are_used(monkeypatch):
    """第 2 點「可得時點」: a row whose trade_date is T is not used; T−1's is."""

    rows = [futures_row(k, "AAF", 1, 101.0) for k in range(95, 100)]
    rows += [futures_row(k, "BBF", 2, 101.0) for k in range(95, 99)]
    rows += [futures_row(AT, "BBF", 2, 150.0), futures_row(AT, "CCF", 3, 150.0)]
    planned = plan(monkeypatch, ctx_of(rows, ids=[1, 2, 3]), [1, 2, 3])
    # 2 has no T−1 row (only T's): not eligible; 3 only on T: not eligible
    assert planned.picks[AT + 1] == [1]
    assert tool.previous_date(tool.futures_of(rows), SESSIONS[AT]) == SESSIONS[99]
    year = planned.days["2021"]
    assert (year["candidates"], year["eligible"]) == (1, 1)


def test_basis_5_by_hand():
    """第 3 點, 實作釋義 by hand.  Raw close 100, adjusted 50 throughout.

    1: futures 101, 102, NULL, 103, NULL → (0.01 + 0.02 + 0.03) / 3 = 0.02
       (2 NULL days, 3 counted: a value; on the adjusted close it would be 1.02).
    2: three NULL days → missing.
    3: suspended on 96 → 95, 97, 98, 99 counted: 0.01 each.
    4: no bar on 97 → still T−5 .. T−1 (the market's sessions): 94's 200 is
       not read; 4 days of 0.01.
    5: a futures close 0 on 95 and a raw close 0 on 96 → 3 days (0.01).
    6: raw 80 on 95..99, adjusted 50 → 101 / 80 − 1 = 0.2625 each.
    """

    rows = []
    closes = {1: [101.0, 102.0, None, 103.0, None], 2: [101.0, None, None, None, 102.0]}
    for i in (3, 4, 5, 6):
        closes[i] = [101.0] * 5
    closes[5][0] = 0.0
    for i, values in closes.items():
        rows += [futures_row(95 + k, "AAF", i, v) for k, v in enumerate(values)]
    rows.append(futures_row(94, "AAF", 4, 200.0))
    ctx = ctx_of(rows, raw={5: {96: 0.0}, 6: 80.0}, suspended={3: (96,)},
                 skip={4: (97,)})  # fmt: skip
    got = {
        i: tool.basis_5(ctx, ctx.panel.series[i], AT) for i in range(1, 7)
    }  # fmt: skip
    assert got[1] == (pytest.approx(0.02), 3)
    assert got[2] == (None, 2)
    assert got[3] == (pytest.approx(0.01), 4)
    assert got[4] == (pytest.approx(0.01), 4)
    assert got[5] == (pytest.approx(0.01), 3)
    assert got[6] == (pytest.approx(101 / 80 - 1), 5)
    # the raw close, not the adjusted one (50): 101 / 50 − 1 would be 1.02
    assert got[6][0] != pytest.approx(101 / 50 - 1)


JUNE = [d for d in weekdays(date(2021, 5, 3), 60)]


def test_the_last_trading_day_of_the_near_month():
    """實作釋義「近月最後交易日」: the last trade_date of near_month M; at the
    data's tail M's third Wednesday, a holiday the session after, after the
    panel's last session the Wednesday itself."""

    june_expiry = date(2021, 6, 16)
    assert tool.third_wednesday("202106") == june_expiry
    assert tool.third_wednesday("202109") == date(2021, 9, 15)
    rows = [(d, "AAF", 1, "202106" if d <= june_expiry else "202107", 100.0, 1)
            for d in JUNE if d <= date(2021, 7, 2)]  # fmt: skip
    f = tool.futures_of(rows)
    assert tool.last_trading_day(f, JUNE, "202106") == june_expiry
    # the table's last day is still 202107's: the tail, the third Wednesday
    assert tool.last_trading_day(f, JUNE, "202107") == date(2021, 7, 21)
    holiday = [d for d in JUNE if d != date(2021, 7, 21)]
    assert tool.last_trading_day(f, holiday, "202107") == date(2021, 7, 22)
    short = [d for d in JUNE if d <= date(2021, 7, 9)]
    assert tool.last_trading_day(f, short, "202107") == date(2021, 7, 21)


def test_the_dividend_rows():
    """實作釋義「除權息列」: a cash dividend or a stock dividend > 0; a split
    or a capital reduction alone is not one."""

    def row(day, cash=None, stock=None, split=None, kind="dividend"):
        return SimpleNamespace(action_date=day, cash_dividend=cash, action_type=kind,
                               stock_dividend_ratio=stock, split_ratio=split)  # fmt: skip

    rows = [row(date(2021, 7, 1), cash=2.0), row(date(2021, 8, 1), stock=0.1),
            row(date(2021, 9, 1), split=2.0, kind="split"),
            row(date(2021, 10, 1), cash=0.0, stock=0.0),
            row(date(2021, 11, 1), kind="capital_reduction"),  # a reduction alone
            row(date(2021, 6, 1), cash=None, stock=0.05)]  # fmt: skip
    assert tool.actions_of(rows) == [
        date(2021, 6, 1),
        date(2021, 7, 1),
        date(2021, 8, 1),
    ]


def test_the_year_before_exclusion_and_its_bounds():
    """第 4 點: (T − 365 日, 近月最後交易日 − 365 日]: T − 365 itself not
    excluded, the last trading day − 365 itself excluded, a day after not."""

    t, last_day = date(2022, 6, 1), date(2022, 6, 15)
    left, right = date(2021, 6, 1), date(2021, 6, 15)
    assert t - timedelta(days=365) == left and last_day - timedelta(days=365) == right
    for found, excluded in ((left, False), (left + timedelta(days=1), True),
                            (right, True), (right + timedelta(days=1), False)):  # fmt: skip
        ctx = SimpleNamespace(ex_dates={1: [found]})
        assert tool.excluded_year(ctx, 1, t, last_day) is excluded, found


def test_the_recent_exclusion():
    """第 4 點: an ex-date in T−5 .. T−1 (the sessions' dates) excludes; T
    itself or T−6 does not."""

    for k, excluded in ((95, True), (97, True), (99, True), (94, False), (AT, False)):
        ctx = ctx_of([], ids=[1], ex_dates={1: [SESSIONS[k]]})
        assert tool.excluded_recent(ctx, 1, AT) is excluded, k
    # a weekend inside T−5 .. T−1 counts (calendar days between the sessions)
    weekend = SESSIONS[97] + timedelta(days=1)
    if weekend.weekday() >= 5:
        assert tool.excluded_recent(ctx_of([], ids=[1], ex_dates={1: [weekend]}), 1, AT)


def members_of(ctx, ids):
    return [(ctx.panel.series[i], 0) for i in ids]


def plan(
    monkeypatch, ctx, members, first=AT + 1, last=AT + 1, b1=(), x6=(), ratios=None
):
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: members_of(ctx, members)
    )

    def rank_b1(ctx_, spec, day, members_):
        # B1 on the same T and the same population as BB1
        assert spec is r9.HYPOTHESES["B1"]
        assert [item.instrument_id for item, _ in members_] == list(members)
        return SimpleNamespace(rows=[(i, {}, "") for i in b1])

    def rank_x6(base, spec, day, members_):
        assert spec is ex.HYPOTHESES["X6"]
        assert [item.instrument_id for item, _ in members_] == list(members)
        return [(i, {}, "") for i in x6], {}

    monkeypatch.setattr(tool.r9, "rank", rank_b1)
    monkeypatch.setattr(tool.ex, "_rank", rank_x6)
    ratios = ratios or {}
    monkeypatch.setattr(
        tool, "short_margin_ratio", lambda item, at: ratios.get(item.instrument_id)
    )
    return tool.plan_bb1(ctx, tool.HYPOTHESES["BB1"], first, last)


def basis_rows(values: dict[int, float], days=range(95, 100), month="202106"):
    """XXF rows with close 100 × (1 + value): basis_5 = value (raw 100)."""

    return [
        futures_row(k, f"A{chr(64 + i % 26)}F" if i < 26 else f"B{chr(64 + i % 26)}F", i,
                    100.0 * (1 + v), month=month)
        for i, v in values.items()
        for k in days
    ]  # fmt: skip


def test_the_order_the_ties_and_the_first_10(monkeypatch):
    """第 3 點: basis_5 high first, ties by sha256; one outside T's population
    not chosen, not replaced; more than 10 eligible: the first 10."""

    values = {i: 0.001 * i for i in range(1, 13)}
    values[13] = values[14] = 0.05  # a tie
    values[99] = 0.5  # the largest, not in the population
    ctx = ctx_of(basis_rows(values))
    members = [i for i in values if i != 99]
    planned = plan(monkeypatch, ctx, members)
    day = SESSIONS[AT]
    ties = sorted([13, 14], key=lambda i: pr.tie_break(day, i))
    assert planned.picks[AT + 1] == [*ties, 12, 11, 10, 9, 8, 7, 6, 5]
    assert planned.subset[AT + 1][:10] == planned.picks[AT + 1]
    assert sorted(planned.subset[AT + 1]) == sorted(members)
    year = planned.days["2021"]
    assert (year["candidates"], year["eligible"], year["listed"]) == (14, 14, 10)
    assert planned.population == {AT + 1: members}


def test_fewer_than_10_leave_cash_and_a_day_without_one(monkeypatch):
    ctx = ctx_of(basis_rows({1: 0.01, 2: 0.03}), ids=[1, 2, 3])
    planned = plan(monkeypatch, ctx, [1, 2, 3])
    assert planned.picks[AT + 1] == [2, 1]
    assert planned.population == {AT + 1: [1, 2, 3]}
    none = plan(monkeypatch, ctx_of([], ids=[1, 2]), [1, 2])
    assert none.picks == {} and none.population == {AT + 1: [1, 2]}
    assert none.apart["no_list"] == 1 and none.subset == {AT + 1: []}


def test_the_exclusions_and_the_missing_in_the_plan(monkeypatch):
    """第 3、4 點: basis_5 missing, the year before and T−5 .. T−1 each
    counted apart (a name may count twice), none of them eligible."""

    rows = basis_rows({1: 0.01, 2: 0.02, 3: 0.03, 4: 0.04})
    rows = [r for r in rows if not (r[2] == 1 and r[0] in SESSIONS[95:98])]  # 2 days
    t = SESSIONS[AT]
    last_day = tool.last_trading_day(tool.futures_of(rows), SESSIONS, "202106")
    assert last_day == date(2021, 6, 16)
    a_year = t - timedelta(days=200)  # in (T − 365, last − 365]? no: too late
    in_year = last_day - timedelta(days=365)
    ex_dates = {2: [in_year], 3: [SESSIONS[96]], 4: [in_year, SESSIONS[98], a_year]}
    planned = plan(monkeypatch, ctx_of(rows, ex_dates=ex_dates), [1, 2, 3, 4])
    year = planned.days["2021"]
    assert (year["basis_missing"], year["excluded_year"], year["excluded_recent"]) == (
        1, 2, 2,
    )  # fmt: skip
    assert planned.picks == {} and year["eligible"] == 0


def test_the_listed_counts_by_hand(monkeypatch):
    """第 7 點: the T−1 XXF instruments by board and type, two XXF on one
    day, the held ex-dates, the rows read."""

    rows = basis_rows({1: 0.01, 2: 0.02, 3: 0.03})
    rows += [futures_row(99, "QAF", 1, 101.0, interest=1),  # 1: two XXF on T−1
             futures_row(99, "EEF", 40, 101.0),  # an ETF
             futures_row(99, "ZZF", None, 101.0),
             futures_row(99, "AA1", 1, 101.0)]  # fmt: skip
    kinds = {1: ("stock", "TWSE"), 2: ("ipo", "TPEx"), 3: ("stock", "TPEx"),
             40: ("etf", "TWSE")}  # fmt: skip
    ctx = ctx_of(rows, kinds=kinds, ids=[1, 2, 3])
    planned = plan(monkeypatch, ctx, [1, 2, 3])
    year = planned.days["2021"]
    assert (year["futures_twse"], year["futures_tpex"], year["futures_etf"],
            year.get("futures_other", 0), year["multi"]) == (1, 2, 1, 0, 1)  # fmt: skip
    # held: an ex-date in (the buy session, the 20th], to the segment's end
    held = {2: [SESSIONS[AT + 5]], 3: [SESSIONS[AT + 1]], 4: [SESSIONS[AT + 20]],
            5: [SESSIONS[AT + 21]], 6: [SESSIONS[AT + 15]]}  # fmt: skip
    ctx = SimpleNamespace(ex_dates=held, panel=SimpleNamespace(sessions=SESSIONS))
    assert [tool.held_ex(ctx, i, AT, 20, AT + 30) for i in range(2, 7)] == [
        True, False, True, False, True,
    ]  # fmt: skip
    assert not tool.held_ex(ctx, 6, AT, 20, AT + 10)  # after the segment's end
    assert planned.rows_read == {
        "2021": {"standard": 18, "adjusted": 1, "unmatched": 1}
    }
    # a T whose T−1 session has no futures row
    gap = [r for r in rows if r[0] != SESSIONS[99]]
    planned = plan(monkeypatch, ctx_of(gap, ids=[1, 2, 3]), [1, 2, 3])
    assert planned.days["2021"]["futures_gap"] == 1
    assert planned.gaps == [SESSIONS[AT].isoformat()]
    # its latest trade_date < T is T−2: those rows are T−1's
    assert planned.days["2021"]["candidates"] == 3


def test_the_overlaps_their_denominators_and_the_days_apart(monkeypatch):
    """第 7 點, 實作釋義「重疊比例只列出」: ÷ BB1's names; a day without a
    BB1 list, before the other's start or with its list empty is not in
    the share; short_margin_ratio over the names with a value."""

    ctx = ctx_of(basis_rows({1: 0.01, 2: 0.02}), ids=[1, 2, 9])
    b1 = [1, 9, *range(20, 40)]  # 1 in B1's first 20; 39 past them
    planned = plan(monkeypatch, ctx, [1, 2, 9], b1=b1, x6=[2], ratios={1: 0.2, 2: 0.4})
    assert planned.overlap == {"B1": {"2021": [0.5]}, "X6": {"2021": [0.5]}}
    assert planned.margin == {"2021": [pytest.approx(0.3)]}
    empty = plan(monkeypatch, ctx, [1, 2, 9], b1=[], x6=[])
    assert empty.overlap == {"B1": {}, "X6": {}}
    assert (empty.apart["b1_empty"], empty.apart["x6_empty"],
            empty.apart["margin_missing"]) == (1, 1, 1)  # fmt: skip
    # before X6's start (the 60th session from 2014-12-01): apart
    early = ctx_of(basis_rows({1: 0.01}, days=range(25, 30)), ids=[1])
    got = plan(monkeypatch, early, [1], first=31, last=31, b1=[1], x6=[1])
    assert ex.start_index(SESSIONS, ex.HYPOTHESES["X6"]["start"]) > 30
    assert got.apart["before_x6"] == 1 and got.overlap["X6"] == {}
    assert got.overlap["B1"] == {"2021": [1.0]}


def test_the_daily_counts_and_the_days_with_10_or_fewer():
    summary = tool.count_summary({"2022": [0, 3, 25, 10, 5, 9, 11, 30, 40, 2]})
    assert summary["2022"] == {"days": 10, "p10": 0, "p50": 9, "p90": 30,
                               "at_most_n": 0.6}  # fmt: skip
    assert summary["all"]["days"] == 10
    assert tool.count_summary({})["all"]["p50"] is None


def test_the_questions_before_the_exploration():
    result = {
        "counts": {"2015": {"p50": 9}, "2016": {"p50": 10}, "all": {"p50": 9}},
        "months": {"2015-07": {"p50": 0}, "2015-08": {"p50": 3}, "all": {"p50": 0}},
        "gaps": ["2015-02-26"],
    }
    q = tool.questions(result)
    assert q == {"few_years": ["2015"], "zero_months": ["2015-07"],
                 "futures_gaps": ["2015-02-26"]}  # fmt: skip


# --- the account, the segments and the verdicts ------------------------------------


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
    """第 5 點: each name 1/10 of T's account (1/200 of the cash), one not
    bought skipped, not replaced; held 20 sessions; K = 20 accounts; the
    population and the sub-population every day, 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 40)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 2: [4]}, subset={1: [1, 2]},
                              population={1: [1, 2, 3, 4]})  # fmt: skip
    mine, population, subset = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "BB1", planned, 1, 39
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 20 / 10)  # 1/N, not 1/n
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert second.account != first.account and second.bought == 2
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert {p.instrument_id for p in population.positions} == {1, 4}
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)
    assert [p.instrument_id for p in subset.positions] == [1]  # 2 locked up
    assert subset.positions[0].cost == pytest.approx(1 / 20 / 2)


def test_the_subset_excess_by_hand(monkeypatch):
    """第 7 點 ①: the excess over the sub-population is BB1's daily return
    minus the sub-population's (not the population's), by hand (PR #1395
    review 7515468745, 4)."""

    def engine(equity):
        return SimpleNamespace(equity=equity, invested=[0.5] * len(equity),
                               positions=[], counts=Counter())  # fmt: skip

    curves = {  # three sessions; daily returns in the comments
        "mine": engine([1.02, 1.0098, 1.029996]),  # .02, -.01, .02
        "population": engine([1.01, 1.01, 1.01]),  # .01, 0, 0
        "subset": engine([1.0, 1.02, 1.02]),  # 0, .02, 0
    }
    planned = SimpleNamespace(signal_days=3, list_days=3, days={}, rows_read={},
                              counts={}, months={}, gaps=[], rows=[])  # fmt: skip
    monkeypatch.setattr(tool, "segment_window", lambda sessions, segment: (1, 3))
    monkeypatch.setattr(tool, "plan_bb1", lambda *args, **kwargs: planned)
    monkeypatch.setattr(tool, "_overlaps", lambda planned: {})
    monkeypatch.setattr(tool, "questions", lambda result: {})
    monkeypatch.setattr(tool, "engines", lambda *args: tuple(curves.values()))
    monkeypatch.setattr(ex, "_taiex", lambda panel, first, last: [None] * 3)
    monkeypatch.setattr(ex, "_turnover", lambda engine: [0.0])
    monkeypatch.setattr(ex, "win_rate", lambda engine: None)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=SESSIONS[:4]), seconds=Counter()
    )
    result = tool.run_portfolio(ctx, Path("unused.db"), "BB1", tool.USED)
    subset = result["excess"][tool.SUBSET]
    assert subset["days"] == 3
    assert subset["mean"] == pytest.approx((0.02 - 0.03 + 0.02) / 3)
    population = result["excess"][tool.POPULATION]
    assert population["mean"] == pytest.approx((0.01 - 0.01 + 0.02) / 3)


ALL_DAYS = [d for d in weekdays(date(2014, 1, 2), 3400, skip={date(2020, 1, 1)})
            if d <= date(2026, 11, 13)]  # fmt: skip


def test_the_segments():
    """第 9、10 點: the exploration's first signal date 2014-05-09, its last
    equity session 2019-12-31; the validation's first signal date the session
    before 2020-01-02, to 2024-09-27; the used one to 2026-11-13."""

    first, last = tool.segment_window(ALL_DAYS, "exploration")
    assert ALL_DAYS[first - 1] == date(2014, 5, 9) and ALL_DAYS[last] == date(
        2019, 12, 31
    )
    first, last = tool.segment_window(ALL_DAYS, "validation")
    assert ALL_DAYS[first - 1] == date(2019, 12, 31)
    assert ALL_DAYS[first] == date(2020, 1, 2) and ALL_DAYS[last] == date(2024, 9, 27)
    first, last = tool.segment_window(ALL_DAYS, "used")
    assert ALL_DAYS[first] == date(2024, 9, 30) and ALL_DAYS[last] == date(2026, 11, 13)
    # the same windows as explore_research's on a daily rule from START
    for segment in ("exploration", "validation", "used"):
        assert tool.segment_window(ALL_DAYS, segment) == ex.segment_window(
            ALL_DAYS, segment, tool.HYPOTHESES["BB1"]
        )


def test_nothing_before_the_start_is_bought(monkeypatch):
    days = weekdays(date(2014, 3, 3), 120)
    first, _last = tool.segment_window(days, "exploration")
    assert days[first - 1] == date(2014, 5, 9)
    at = first - 1
    rows = [(days[k], "AAF", 1, "201405", 101.0, 1) for k in range(at - 30, at + 5)]
    ctx = ctx_of(rows, sessions=days, ids=[1])
    planned = plan(monkeypatch, ctx, [1], first=first, last=first + 3)
    assert min(planned.picks) == first and planned.signal_days == 4


def test_the_validations_first_day_reads_before_the_segment(monkeypatch):
    """實作釋義「段的邊界」: the validation's first signal date (the session
    before 2020-01-02) uses T−5 .. T−1 of 2019-12."""

    days = [d for d in weekdays(date(2019, 11, 1), 60) if d != date(2020, 1, 1)]
    first, _last = tool.segment_window(days, "validation")
    t = days[first - 1]
    assert t == date(2019, 12, 31) and days[first] == date(2020, 1, 2)
    window = days[first - 6 : first - 1]
    assert window[0] == date(2019, 12, 24) and window[-1] == date(2019, 12, 30)
    rows = [(d, "AAF", 1, "202001", 102.0, 1) for d in window]
    ctx = ctx_of(rows, sessions=days, ids=[1])
    planned = plan(monkeypatch, ctx, [1], first=first, last=first)
    assert planned.picks == {first: [1]}
    value, counted = tool.basis_5(ctx, ctx.panel.series[1], first - 1)
    assert value == pytest.approx(0.02) and counted == 5


def test_the_limits_by_date():
    """#922: ±7 % to 2015-05-29, ±10 % from 2015-06-01 (the engine's)."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2014, 5, 9)) == Fraction(7, 100)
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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BB1"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.449, "前瞻觀察"), (3.451, "前瞻觀察"),
     (3.452, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_452(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy -----------------------------------------------------------

N_SESSIONS = 700
DAYS = weekdays(date(2021, 1, 4), N_SESSIONS)  # to 2023-09
STOCKS = range(1, 25)
FUTURES = range(1, 17)  # the stocks with a stock future
DELISTED = {25: 400, 27: 550}  # the last bar's index, one in each segment
ETF_ID, INDEX_ID = 40, 90


def code(i: int) -> str:
    """A made-up symbol, found by CODE in a report."""

    return f"X{i:03d}Q"


CODE = re.compile(r"X\d{3}Q")


def contract(i: int) -> str:
    return "A" + chr(64 + i) + "F"


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def path(i: int) -> list[tuple[float, float, float, float]]:
    out, previous = [], 50.0 + i
    for t in range(N_SESSIONS):
        close = round(previous * (1 + (i - 12) * 0.0002 + 0.002 * i * noise(i, t)), 2)
        open_ = round(previous * (1 + 0.004 * noise(i, t, "o")), 2)
        high = round(max(open_, close) * 1.004, 2)
        low = round(min(open_, close) * 0.996, 2)
        out.append((open_, high, low, close))
        previous = close
    return out


def near(day: date) -> str:
    """The near month: this month to its third Wednesday, then the next."""

    month = f"{day:%Y%m}"
    if day > tool.third_wednesday(month):
        nxt = date(day.year + day.month // 12, day.month % 12 + 1, 1)
        month = f"{nxt:%Y%m}"
    return month


def build(path_: Path) -> Path:
    engine = create_engine(f"sqlite:///{path_}")
    Base.metadata.create_all(engine)
    ids = [*STOCKS, *DELISTED]
    status = {i: "delisted" for i in DELISTED}
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=DAYS[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": "TWSE" if i % 2 else "TPEx", "symbol": code(i),
                 "name": f"N{i}", "instrument_type": "stock", "status": status.get(i, "active")}
                for i in ids
            ]
            + [{"id": ETF_ID, "exchange": "TWSE", "symbol": code(ETF_ID), "name": "E",
                "instrument_type": "etf", "status": "active"},
               {"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, chips, futures, actions = [], [], [], []
        collected = datetime(2026, 12, 8)
        for i in ids:
            prices = path(i)
            for t, day in enumerate(DAYS):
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
                chips.append({"instrument_id": i, "trading_date": day,
                              "foreign_buy": float((i - 12) * 100 + 50 * noise(i, t, "f")),
                              "trust_buy": 0.0, "dealer_buy": 0.0,
                              "margin_balance": 1000.0 + i, "short_balance": 10.0 * i,
                              "source": "test"})  # fmt: skip
                if i in FUTURES:
                    base = {"trade_date": day, "near_month": near(day), "source": "taifex_web",
                            "data_as_of": day, "raw_payload_id": 1, "collected_at": collected}  # fmt: skip
                    premium = 0.002 * (i - 8) + 0.004 * noise(i, t, "b")
                    futures.append({**base, "contract": contract(i), "instrument_id": i,
                                    "close": round(close * (1 + premium), 2),
                                    "open_interest": 1000 + i})  # fmt: skip
                    if i == 1:  # an adjusted contract and a mini one
                        futures.append({**base, "contract": "AA1", "instrument_id": i,
                                        "close": 1.0, "open_interest": 5})  # fmt: skip
                        futures.append({**base, "contract": "QAF", "instrument_id": i,
                                        "close": round(close, 2), "open_interest": 1})  # fmt: skip
        for t, day in enumerate(DAYS):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
            base = {"trade_date": day, "near_month": near(day), "source": "taifex_web",
                    "data_as_of": day, "raw_payload_id": 1, "collected_at": collected}  # fmt: skip
            futures.append({**base, "contract": "ZZF", "instrument_id": None, "close": 1.0,
                            "open_interest": 1})  # fmt: skip
            futures.append({**base, "contract": "EEF", "instrument_id": ETF_ID, "close": 1.0,
                            "open_interest": 1})  # fmt: skip
        for i in (2, 3, 4):  # cash dividends every July, a split-only row
            for year in (2021, 2022, 2023):
                actions.append({"instrument_id": i, "action_date": date(year, 7, 14 + i),
                                "action_type": "dividend", "cash_dividend": 1.0,
                                "reference_price": 50.0, "source": "test"})  # fmt: skip
        actions.append({"instrument_id": 5, "action_date": date(2022, 3, 15),
                        "action_type": "split", "split_ratio": 2.0, "reference_price": 50.0,
                        "source": "test"})  # fmt: skip
        # a capital reduction returning cash: load_actions leaves the row out
        # (PRODUCT_FACTOR_ACTIONS), so 6 is never excluded (PR #1395 review 3)
        actions.append({"instrument_id": 6, "action_date": date(2022, 4, 15),
                        "action_type": "capital_reduction", "cash_dividend": 1.0,
                        "reference_price": 50.0, "source": "test"})  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(ChipSnapshot), chips)
        db.execute(insert(StockFuturesDaily), futures)
        db.execute(insert(CorporateAction), actions)
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round41") / "stock.db")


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
        "exploration": (None, DAYS[480]),
        "validation": (DAYS[481], DAYS[580]),
        "used": (DAYS[581], DAYS[699]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(ex, "SEGMENTS", segments)
    monkeypatch.setattr(tool, "START", DAYS[230])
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BB1") -> int:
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
    data["hypotheses"]["BB1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


PUBLIC = ("explore.json", "explore.md", "BB1/summary.md", "BB1/tables.json",
          "BB1/equity.csv")  # fmt: skip


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round41_research", "1394", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (41, 1, 90)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.452)
    assert report["read_until"] == DAYS[480].isoformat()
    row_ = report["hypotheses"]["BB1"]
    assert row_["engine"] == "portfolio" and row_["verdict"] is not None
    assert row_["at_most_n"] is not None and row_["subset_excess"]["days"] > 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 90 個" in text_ and "驗證段 t ≥ 3.452" in text_
    for key in ("summary_only", "BB1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BB1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BB1", "round41_research", 41, "exploration", 1)]
    assert sorted(p.name for p in (out / "BB1").iterdir()) == [
        "equity.csv", "summary.md", "tables.json",
    ]  # fmt: skip
    for file in ("picks.csv", "trades.csv"):
        assert (out / "private" / "BB1" / file).is_file(), file
    summary = (out / "BB1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BB1_survivor"]
    assert tool.DEGENERATE["BB1"] in summary and tool.LIMITS["BB1"] in summary
    for key in ("days", "counts", "subset", "BB1_B1", "BB1_X6", "margin", "held",
                "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    with (out / "private" / "BB1" / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert list(picks[0]) == list(tool.PICK_FIELDS)
    # nothing before the start: the first list is the start's (DAYS[230])
    assert min(row["signal_date"] for row in picks) == DAYS[230].isoformat()
    assert {row["contract"] for row in picks} <= {contract(i) for i in FUTURES}
    assert all(row["contract"] != "QAF" for row in picks)  # 1's larger one
    tables = read_json(out / "BB1" / "tables.json")
    days = tables["days"]
    assert (
        sum(y["futures_etf"] for y in days.values()) == tables["window"]["signal_days"]
    )
    # 1 has two XXF (AAF, QAF) every day: AAF, the larger open_interest
    assert sum(y["multi"] for y in days.values()) == tables["window"]["signal_days"]
    # the July dividends of 2, 3, 4 a year before exclude them in late June 2022
    assert sum(y["excluded_year"] for y in days.values()) > 0
    assert sum(y["excluded_recent"] for y in days.values()) > 0
    assert tables["rows_read"]["2021"]["adjusted"] > 0
    assert tables["rows_read"]["2021"]["unmatched"] > 0
    assert tables["overlap"]["B1"]["days"] > 0 and tables["overlap"]["X6"]["days"] >= 0


def test_the_public_files_hold_no_futures_price_and_no_code(explored):
    """範圍第 5 項: the public files hold no symbol and no basis by day;
    equity.csv only dates and values."""

    _db, out = explored
    for name in PUBLIC:
        text_ = (out / name).read_text(encoding="utf-8")
        assert not CODE.search(text_), name
        assert 'basis_5":' not in text_ and "AAF" not in text_, name
    header = (out / "BB1" / "equity.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header == "date,BB1,population,futures_population,taiex_close"


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BB1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_exploration_needs_the_futures_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table stock_futures_daily")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no stock_futures_daily table" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()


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


def test_the_validation_runs_once_with_3_452(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BB1", "round41_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.452
    assert validation["read_until"] == DAYS[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.452（沒有 t 下限）" in text_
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
        (tool.LOAD_FROM, DAYS[580]),
        (tool.LOAD_FROM, DAYS[699]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["used"]) == ["BB1"]
    assert (tmp_path / "validation" / "BB1" / "used" / "summary.md").is_file()
    # the private files stay out of the published BB1/ folder (PR #1395
    # review 7515468745, 1): the used segment's go under private/BB1/used/
    public = [p.name for p in (tmp_path / "validation" / "BB1").rglob("*")]
    assert not {"picks.csv", "trades.csv", "private"} & set(public), public
    for segment in ("", "used"):
        for file in ("picks.csv", "trades.csv"):
            assert (
                tmp_path / "validation" / "private" / "BB1" / segment / file
            ).is_file()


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
    assert ends == [DAYS[580]]
    assert "used" not in read_json(tmp_path / "validation" / "explore.json")


def test_coverage_only_computes_no_return_and_the_same_lists(
    copied, tmp_path, monkeypatch
):
    real_load = tool.load
    loads: list[tuple] = []

    def spy(db, start, end, raw_dir):
        alive = [ref() is not None for _e, ref, _a in loads]
        ctx = real_load(db, start, end, raw_dir)
        loads.append((end, weakref.ref(ctx.panel), alive))
        return ctx

    monkeypatch.setattr(tool, "load", spy)
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert [end for end, _r, _a in loads] == [DAYS[480], DAYS[580]]
    assert loads[1][2] == [False]  # one panel at a time
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", '"invested"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert body["tables"] == {"stock_futures_daily": True}
    assert list(body["segments"]) == ["exploration", "validation"]
    row_ = body["segments"]["exploration"]["hypotheses"]["BB1"]
    assert set(row_["seconds"]) >= {"plan", "names", "b1", "x6"}
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) >= {
        "panel", "actions", "futures",
    }  # fmt: skip
    assert row_["questions"]["futures_gaps"] == []
    # the same lists as the exploration's
    explored_out = tmp_path / "exploration"
    monkeypatch.setattr(tool, "load", real_load)
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BB1" / "tables.json")
    for key in ("days", "counts", "months", "rows_read", "overlap"):
        assert row_[key] == tables[key], key
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert tool.DEGENERATE["BB1"] in md
    assert not CODE.search(md) and "AAF" not in md


def test_the_panel_is_adjusted_for_the_stops(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True`` and puts ``load_market`` back."""

    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, DAYS[480], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]
    # the actions: the cash dividends of 2, 3, 4, not 5's split nor 6's
    # capital reduction
    assert sorted(ctx.ex_dates) == [2, 3, 4]
    assert ctx.futures.table_last == DAYS[480]


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BB1"])  # fmt: skip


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
