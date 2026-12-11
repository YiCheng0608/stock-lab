"""tools/research/round40_research.py: the registered BA1 (#1386).

The registered numbers (N, K, segments, start, thresholds) are asserted as
written in docs/spec/evidence.md 第四十輪：BA1.  The periods, the market
weights, the best ideas, the order and the account are checked on hand-made
rows (made-up numbers, the expected ones worked out in the test; no SITCA
file); the gate ("each once") and the reports run on a synthetic copy on a
compressed calendar (``compressed``): the segments and the floors are moved
into the fixture's 700 sessions, everything else is the registered one.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import csv
import sqlite3
import sys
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
    FundHolding,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    SharesOutstandingDaily,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1386#issuecomment-1"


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
mf = _tool("model_features")
r10 = _tool("round10_research")
r12 = _tool("round12_research")
r15 = _tool("round15_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
tool = _tool("round40_research")
NAMES = ("BA1",)
LISTED, OTC_KIND = "國內上市", "國內上櫃"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research", "round32_research", "round33_research",
              "round34_research", "round37_research", "round39_research",
              "model_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    ba1 = h["BA1"]
    assert ba1["engine"] == "portfolio" and ba1["rule"] == "daily"
    assert (ba1["top"], ba1["hold"]) == (20, 20)
    assert ba1["start"] == ("date", date(2021, 12, 1))
    assert ba1["short"] == "cash, not filled" and ba1["weight"] == "1/N"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1, 40, 1, 89,
    )  # fmt: skip
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.449
    assert round(ex.validation_min_t(89), 3) == 3.449
    assert tool.SEGMENTS == {
        "exploration": (date(2021, 12, 1), date(2024, 9, 27)),
        "validation": (date(2024, 9, 30), date(2026, 11, 13)),
    }
    assert tool.START == date(2021, 12, 1)
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "ceaf9e99" and tool.DESIGN == "1386"
    assert "ceaf9e999".startswith(tool.REGISTRATION_COMMIT)
    assert (tool.HOLDINGS_TABLE, tool.DISCLOSURE, tool.FUND_TYPE) == (
        "fund_holdings", "top10_monthly", "AA1",
    )  # fmt: skip
    assert tool.HOLDING_FIELDS == (
        "period", "fund_name", "rank", "asset_kind", "instrument_id", "nav_pct",
        "available_date",
    )  # fmt: skip
    from worker import fund_holdings

    assert (
        tool.TW_KINDS == fund_holdings.TW_KINDS == ("國內上市", "國內上櫃", "國內興櫃")
    )
    assert tool.MEMBER_TYPES == lib.research_report().BENCHMARK_TYPES
    assert (tool.SHARES_TABLE, tool.SHARES_SOURCES) == (
        "shares_outstanding_daily",
        {"TWSE": ("twse_mi_qfiis",), "TPEx": ("tpex_daily_quotes", "tpex_daily_close_quotes")},
    )  # fmt: skip
    assert (tool.NAV_SCALE, tool.RANK_LAST, tool.LOOKBACK_SESSIONS) == (100, 10, 60)
    assert tool.LOAD_FROM == date(2021, 1, 1) and tool.CAPITAL_REDUCTION is True
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert tool.ORDER_KEYS == ("consensus", "tilt")
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.rank_j2 is r12.rank_j2 and tool.trust_flow_20 is r12.trust_flow_20
    assert tool._fillable is r33._fillable and tool.percentile is r37.percentile
    assert issubclass(tool.Context, r12.Context)
    assert "load_context" in tool.load.__code__.co_names
    assert "load_shares" in tool.load.__code__.co_names
    assert "simulate" in tool.engines.__code__.co_names
    inner = [c for c in tool.ranked.__code__.co_consts if hasattr(c, "co_names")]
    assert any("ranking_key" in c.co_names for c in inner)


def _swap(key: str, value):
    return {"BA1": {**tool.HYPOTHESES["BA1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1386 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.446),
        # 第 2 點: the table and its fields
        (tool, "HOLDINGS_TABLE", "holdings"),
        (tool, "DISCLOSURE", "over1pct_quarterly"),
        (tool, "FUND_TYPE", "AA2"),
        (tool, "HOLDING_FIELDS", tool.HOLDING_FIELDS[:-1]),
        (tool, "TW_KINDS", tool.TW_KINDS[:2]),
        (tool, "MEMBER_TYPES", ("stock",)),
        (tool, "ROW_RULE", "every row"),
        # 第 3 點: the period, the shares, the weights, the tilt, the order
        (tool, "PERIOD_RULE", "available_date <= T"),
        (tool, "SHARES_TABLE", "shares"),
        (tool, "SHARES_SOURCES", {"TWSE": ("tpex_daily_quotes",)}),
        (tool, "SHARES_RULE", "the latest earlier row"),
        (tool, "MARKET_VALUE", "the adjusted close"),
        (mf, "VERSION", 2),
        (tool, "WEIGHT_RULE", "the listed board only"),
        (tool, "NAV_SCALE", 1),
        (tool, "SUM_RULE", "the larger row"),
        (tool, "TILT", "nav_pct"),
        (tool, "BEST_RULE", "the larger instrument_id"),
        (tool, "ORDER_KEYS", ("tilt", "consensus")),
        (tool, "ORDER", "the tilt only"),
        (tool, "MEMBER_RULE", "followed by its symbol"),
        # 第 5、6 點: K, N, the weights, the benchmark
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 10)),
        (tool, "HYPOTHESES", _swap("order", "the hash only")),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the TAIEX"),
        (ex, "VERSION", 3),  # the population, the loading, explore_judge
        # 第 9、10 點: the start, the segments, the bar exclusions
        (tool, "START", date(2022, 1, 3)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2022, 1, 3)))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (date(2021, 12, 1), date(2024, 9, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2024, 10, 1), date(2026, 11, 13))}),
        (tool, "SEGMENT_RULE", "the common segments"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 7 點: the listed parts, J2's list with its tool
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "j2": "another share"}),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "counts": "the mean"}),
        (tool, "TRANSFERRED_STATUS", "delisted"),
        (tool, "RANK_LAST", 5),
        (tool, "EXCHANGES", ("TWSE",)),
        (tool, "PERCENTILES", (0.25, 0.5, 0.75)),
        (tool, "FUNDS_REPORTED", 138),
        (tool, "FUNDS_SHORT", 0.2),
        (tool, "PERIOD_KEYS", tool.PERIOD_KEYS[1:]),
        (r12, "VERSION", 2),  # J2's list and trust_flow_20
        (r12, "HYPOTHESES", {**r12.HYPOTHESES, "J2": {**r12.HYPOTHESES["J2"], "top": 19}}),
        (r10, "VERSION", 2),  # overlap_share's tool
        (r37, "VERSION", 4),  # percentile's tool
        (r33, "VERSION", 2),  # _fillable's tool
        (r15, "VERSION", 2),  # load_statuses' tool
        # common
        (tool, "MIN_LOTS", 500),
        (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 10)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        (er, "LIMIT", Fraction(1, 20)),
        (tool, "LOAD_RULE", "from the copy's start"),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "LOOKBACK_SESSIONS", 20),
        (tool, "LOOKBACK_RULE", "no check"),
        (tool, "MIN_T", 1.96),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 400, "validation": 250}),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 90),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # evidence.md 開頭「還原」
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the reference ÷ the close before, on R"),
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


# AC-1: the values on master 9005eb4a (#1386's start): test_round39_research's
# FROZEN with round39_research's own.  forward_watch's F2, P2 and A1 rows read
# round10, round15 and round17; BA1 reads round12 (J2's list, trust_flow_20),
# round10 (the share), round15 (the statuses), round33 (_fillable) and
# round37 (percentile).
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
    assert unfrozen(folder, FROZEN, "round40_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name", ["round10_research", "round12_research", "round33_research"]
)
def test_the_tools_ba1_reads_are_the_ledgers(name):
    """AC-1: the hashes BA1 reads are the ones in the public ledger."""

    entries = json.loads(
        (ROOT / "tools" / "research" / "explore_ledger.json").read_text(
            encoding="utf-8"
        )
    )["entries"]
    module = sys.modules.get(name) or _tool(name)
    found = {
        e["definitions_sha256"]
        for e in entries
        if e.get("tool") == name and e.get("version") == module.VERSION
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
    section = doc.split("**第四十輪 BA1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.449 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round40_research.py" in section
    assert "本輪 1 個、累計 89 個" in section
    for name in ("picks.csv", "trades.csv"):
        assert f"`{name}` 不公開" in section, name


# --- the periods, the weights and the best ideas by hand ---------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2021, 1, 4), 400)  # 2021-01-04 (Mon) .. 2022-07


def month(y: int, m: int) -> date:
    return date(y, m, 1)


def last_session(m: date, sessions=SESSIONS) -> date:
    return sessions[tool.month_end(sessions, m)]


def holding(m, fund, iid, nav, rank=1, kind=LISTED, kind_type="stock", available=None):
    """An AA1 top-ten row; available on M+1's last session by default."""

    available = available or last_session(tool._add_months(m, 1))
    return tool.Holding(m, fund, rank, kind, iid, kind_type, nav, available)


def test_the_period_of_t_is_available_before_t():
    """第 4 點, 實作釋義: a period whose available_date is T is not used, the
    day after it is; M's table is first used on M+2's first session."""

    sep, oct_ = month(2021, 9), month(2021, 10)
    rows = [holding(sep, "A", 1, 5.0), holding(oct_, "A", 1, 5.0)]
    seen = tool.periods_seen(rows)
    oct_end = last_session(month(2021, 10))  # Sep's available date
    nov_end = last_session(month(2021, 11))  # Oct's
    assert seen == [(oct_end, sep), (nov_end, oct_)]
    assert tool.period_on(seen, oct_end) is None  # = T: not yet
    after_oct = SESSIONS[SESSIONS.index(oct_end) + 1]
    assert after_oct == date(2021, 11, 1)  # Sep's table on Nov's first session
    assert tool.period_on(seen, after_oct) == sep
    assert tool.period_on(seen, nov_end) == sep
    dec_first = SESSIONS[SESSIONS.index(nov_end) + 1]
    assert dec_first == date(2021, 12, 1)
    assert tool.period_on(seen, dec_first) == oct_
    # a row with NULL available_date is not used
    null = [tool.Holding(month(2021, 11), "A", 1, LISTED, 1, "stock", 5.0, None)]
    assert tool.periods_seen(null) == []
    assert tool._lag(dec_first, oct_) == 0 and tool._lag(dec_first, sep) == 1


def series(iid, sessions=SESSIONS, skip=(), suspended=()):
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
            getattr(item, name).append(10.0)
        item.volume.append(1e6)
        item.scale.append(1.0)
        count += at in suspended
        item.suspended.append(count)
    return item


def market_of(
    closes, shares, sessions=SESSIONS, skip=None, suspended=None, symbols=None
):
    """A panel of the ids in ``closes`` (raw close by id) with ``shares``
    by id (missing: no row)."""

    skip, suspended = skip or {}, suspended or {}
    items = {
        i: series(i, sessions, skip.get(i, ()), suspended.get(i, ())) for i in closes
    }
    raw = {}
    held = {}
    for i, item in items.items():
        n = len(item.dates)
        raw[i] = (array("d", [0.0]) * n, array("d", [0.0]) * n,
                  array("d", [closes[i]]) * n, array("d", [0.0]) * n)  # fmt: skip
        if i in shares:
            held[i] = array("d", [float(shares[i])]) * n
    panel = SimpleNamespace(sessions=sessions, series=items, symbols=symbols or {},
                            index_close={})  # fmt: skip
    return SimpleNamespace(panel=panel, market=SimpleNamespace(raw=raw), shares=held)


def test_the_market_weights_of_the_months_last_session():
    """第 3 點, 實作釋義: market value ÷ every stock's with a close and shares
    on M's last session; a halted one (no bar, a suspended bar) or one without
    shares is missing, not in the sum, no weight; both boards in one sum."""

    at = tool.month_end(SESSIONS, month(2021, 10))
    assert SESSIONS[at] == date(2021, 10, 29)
    ctx = market_of(
        {1: 10.0, 2: 20.0, 3: 30.0, 4: 50.0, 5: 50.0, 6: 50.0, 7: 40.0},
        {1: 100, 2: 100, 3: 100, 4: 100, 5: 100, 7: 100},  # 6: no shares
        skip={4: (at,)},  # no bar on the day
        suspended={5: (at,)},
        symbols={i: ("TWSE" if i % 2 else "TPEx", f"S{i}", "") for i in range(1, 8)},
    )
    got = tool.market_weights(ctx, at)
    assert got.weights == pytest.approx({1: 0.1, 2: 0.2, 3: 0.3, 7: 0.4})
    assert (got.members, got.missing) == (4, 3)
    # one listed before the month only: not spanning the session, not missing
    late = market_of({1: 10.0, 8: 10.0}, {1: 100, 8: 100}, skip={8: range(at - 5, 400)})
    assert tool.market_weights(late, at).missing == 0
    assert tool.month_end(SESSIONS, month(2020, 12)) is None  # before the panel


def test_each_exchange_reads_its_own_shares_source(fixture_db, tmp_path):
    """第 3 點 (同 model_features.load): a TWSE stock with only a TPEx row of
    shares has none, so no market weight."""

    ctx = one_process(
        lambda: tool.load(fixture_db, tool.LOAD_FROM, DAYS[300], tmp_path / "raw")
    )
    at = tool.month_end(ctx.panel.sessions, month(2021, 10))
    assert ctx.panel.symbols[OWN_SOURCE_ID][0] == "TWSE"
    assert OWN_SOURCE_ID in ctx.panel.series and OWN_SOURCE_ID not in ctx.shares
    weights = tool.market_weights(ctx, at)
    assert OWN_SOURCE_ID not in weights.weights and weights.missing >= 1
    assert 2 in weights.weights and 1 in weights.weights  # TPEx and TWSE


def best_of(rows, weights):
    period = tool.Period(month(2021, 10))
    tool.fund_best(rows, weights, period)
    return period


def test_the_best_idea_of_each_fund():
    """第 3 點, 實作釋義 by hand.  Weights 1: 30 %, 2: 1 %, 3: 2 %.

    A: nav 8 (1), 5 (2), 4 (3): tilts −0.22, 0.04, 0.02 → 2 (not the
       largest nav_pct); its rank-10 row (foreign) 3 %: 0.04 ≥ 0.03.
    B: 3 has two rows 3 + 3 = 6 → 0.04, 2 nav 4.5 → 0.035 → 3 (one row
       alone, 0.01, would leave 2); rank 10 at 5 %: 0.04 < 0.05.
    C: nav NULL, a preferred share, one without a weight → no best idea.
    D: an ETF row, a foreign row, 2 nav 3 → 2 (0.02); no rank-10 row.
    """

    m, w = month(2021, 10), {1: 0.30, 2: 0.01, 3: 0.02}
    rows = [
        holding(m, "A", 1, 8.0, 1), holding(m, "A", 2, 5.0, 2), holding(m, "A", 3, 4.0, 3),
        holding(m, "A", None, 3.0, 10, kind="國外上市", kind_type=None),
        holding(m, "B", 3, 3.0, 1), holding(m, "B", 3, 3.0, 2), holding(m, "B", 2, 4.5, 3),
        holding(m, "B", 1, 5.0, 10),
        holding(m, "C", 2, None, 1), holding(m, "C", None, 4.0, 2), holding(m, "C", 9, 3.0, 3),
        holding(m, "D", 50, 6.0, 1, kind_type="etf"),
        holding(m, "D", None, 5.0, 2, kind="國外上市", kind_type=None),
        holding(m, "D", 2, 3.0, 3),
    ]  # fmt: skip
    period = best_of(rows, w)
    assert period.ideas == {2: [2, pytest.approx(0.04)], 3: [1, pytest.approx(0.04)]}
    stats = period.stats
    assert (stats["funds"], stats["with_best"], stats["distinct"], stats["no_best"]) == (
        4, 3, 2, 1,
    )  # fmt: skip
    assert (stats["nav_null"], stats["preferred"], stats["tilt_missing"],
            stats["other_type"]) == (1, 1, 1, 1)  # fmt: skip
    assert (stats["rank10_funds"], stats["below_rank10"], stats["no_rank10"]) == (
        2,
        1,
        1,
    )
    assert period.consensus == Counter({2: 1, 1: 1})
    # without adding B's two rows of 3, B's best idea would be 2
    single = best_of([holding(m, "B", 3, 3.0, 1), holding(m, "B", 2, 4.5, 3)], w)
    assert single.ideas == {2: [1, pytest.approx(0.035)]}


def test_equal_tilts_take_the_smaller_instrument_id():
    """#1386 決定 7511317175 第 3 點."""

    m = month(2021, 10)
    period = best_of(
        [holding(m, "A", 7, 5.0), holding(m, "A", 4, 5.0)], {7: 0.01, 4: 0.01}
    )
    assert list(period.ideas) == [4]


# --- the order, the account and the segments -------------------------------------


def test_rows_with_no_available_date_are_not_used():
    """PERIOD_RULE, #1386 review 7512340186 必修 1: a row whose available
    date is NULL is never seen by T, so not a fund, not a best idea, not in
    the consensus; the period's other fund as usual."""

    m = month(2021, 10)
    ctx = market_of({1: 10.0, 2: 10.0}, {1: 100, 2: 100})
    ctx.holdings = [
        holding(m, "A", 1, 9.0),
        tool.Holding(m, "B", 1, LISTED, 2, "stock", 60.0, None),
        tool.Holding(m, "B", 2, LISTED, 1, "stock", 1.0, None),
    ]
    period = tool.best_ideas(ctx, m)
    assert period.ideas == {1: [1, pytest.approx(0.09 - 0.5)]}
    assert (period.stats["funds"], period.stats["with_best"]) == (1, 1)
    assert period.consensus == Counter({1: 1})
    assert period.available == last_session(month(2021, 11))


T = 230  # the signal date's index (2021-11-22)


def members_of(ids):
    return [(SimpleNamespace(instrument_id=i), 0) for i in ids]


def period_with(ideas, m=month(2021, 9)):
    period = tool.Period(m)
    period.ideas = {i: list(v) for i, v in ideas.items()}
    return period


def ctx_of(periods, sessions=SESSIONS, statuses=None, quote=None, symbols=None,
           series=None):  # fmt: skip
    """``periods``: period month -> Period; its available date the session
    after M+1's last (so M+2's first T uses it)."""

    holdings = [
        holding(
            m, "x", 1, 1.0, available=last_session(tool._add_months(m, 1), sessions)
        )
        for m in periods
    ]
    panel = SimpleNamespace(sessions=sessions, symbols=symbols or {}, index_close={},
                            series=series or {})  # fmt: skip
    return SimpleNamespace(
        panel=panel, holdings=holdings, statuses=statuses or {},
        period_of=lambda m: periods[m], seconds=Counter(),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
    )  # fmt: skip


def plan(monkeypatch, periods, members, first=T + 1, last=T + 1, j2=(), trust=None,
         **parts):  # fmt: skip
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of(members))

    def rank_j2(ctx, spec, day, members_):
        # J2 on the same T and the same population as BA1
        assert spec is tool.r12.HYPOTHESES[tool.J2]
        assert day in SESSIONS[first - 1 : last]
        assert [item.instrument_id for item, _ in members_] == list(members)
        return SimpleNamespace(rows=[(i, {}, "") for i in j2])

    monkeypatch.setattr(tool, "rank_j2", rank_j2)
    trust = trust or {}
    monkeypatch.setattr(
        tool, "trust_flow_20", lambda item, at: trust.get(item.instrument_id)
    )
    series = {i: SimpleNamespace(instrument_id=i, position={SESSIONS[a]: 0 for a in
              range(len(SESSIONS))}) for i in members}  # fmt: skip
    ctx = ctx_of(periods, series=series, **parts)
    return tool.plan_ba1(ctx, tool.HYPOTHESES["BA1"], first, last)


SEP = month(2021, 9)


def test_the_order_the_ties_and_the_first_20(monkeypatch):
    """第 3 點: consensus high first, then the largest tilt, then sha256;
    more than 20 in the population: the first 20; one not in T's population
    (a moved board's old id) out, not replaced."""

    assert SESSIONS[T] == date(2021, 11, 22)  # uses Sep (available 10-29)
    ideas = {1: (3, 0.01), 2: (2, 0.10), 3: (2, 0.10), 4: (2, 0.08), 99: (5, 0.5),
             **{i: (1, 0.001 * i) for i in range(5, 30)}}  # fmt: skip
    members = [i for i in ideas if i != 99]
    planned = plan(
        monkeypatch, {SEP: period_with(ideas)}, members, statuses={99: "transferred"}
    )
    day = SESSIONS[T]
    ties = sorted([2, 3], key=lambda i: pr.tie_break(day, i))
    singles = sorted(range(5, 30), key=lambda i: -i)  # tilt high first
    assert planned.picks[T + 1] == [1, *ties, 4, *singles[:16]]
    year = planned.days["2021"]
    assert (year["ideas"], year["outside"], year["outside_transferred"],
            year["eligible"], year["listed"]) == (30, 1, 1, 29, 20)  # fmt: skip
    # ties on consensus and tilt: the hash
    same = {i: (1, 0.05) for i in (1, 2, 3)}
    planned = plan(monkeypatch, {SEP: period_with(same)}, [1, 2, 3])
    assert planned.picks[T + 1] == sorted([1, 2, 3], key=lambda i: pr.tie_break(day, i))


def test_fewer_than_20_leave_cash_and_a_day_without_a_period(monkeypatch):
    planned = plan(
        monkeypatch, {SEP: period_with({1: (1, 0.1), 2: (1, 0.2)})}, [1, 2, 3]
    )
    assert planned.picks[T + 1] == [2, 1]
    assert planned.population == {T + 1: [1, 2, 3]}
    # before Sep's table is available: no period, no list, the population kept
    early = plan(
        monkeypatch, {SEP: period_with({1: (1, 0.1)})}, [1, 2], first=200, last=200
    )
    assert early.picks == {} and early.population == {200: [1, 2]}
    assert early.days["2021"]["no_period"] == 1 and early.used[0]["period"] is None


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
    """第 5 點: each name 1/20 of T's account (1/400 of the cash), one not
    bought skipped, not replaced; held 20 sessions; K = 20 accounts; the
    population every day, 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 40)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 2: [4]},
                              population={1: [1, 2, 3, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "BA1", planned, 1, 39
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 20 / 20)  # 1/N, not 1/n
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert second.account != first.account and second.bought == 2
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert {p.instrument_id for p in population.positions} == {1, 4}
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)


def test_the_invested_and_unsold_shares_by_hand(monkeypatch):
    """第 7 點 (#1386 review 7512340186 必修 2): 平均投入比例 = the mean of
    BA1's own curve's share in positions at each close; 期末未賣的比例 = the
    positions unsold at the segment's end ÷ the positions bought.  Sessions
    1..39, no cost, price 10 throughout: BA1 buys 1 and 2 on 1 (1/400 each)
    and 3 on 25 (1/400); 1 sold on 20; 2 has no bar from 18 (its sale
    delayed past the end: unsold); 3 due on 44 (after the end: unsold).
    Invested 0.005 on 1..19, 0.0025 on 20..24, 0.005 on 25..39; the
    population (1, 2 and 3 on 1, 1/60 each) is another curve."""

    for name in ("SLIPPAGE", "FEE", "TAX"):
        monkeypatch.setattr(pr, name, 0.0)
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(40)}
    for s in range(18, 40):
        del prices[(2, s)]
    planned = tool.Plan(picks={1: [1, 2], 25: [3]}, population={1: [1, 2, 3]})
    monkeypatch.setattr(tool, "plan_ba1", lambda *a, **k: planned)
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 39))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    ctx = ctx_of({}, quote=quote_of(prices))
    result = tool.run_portfolio(ctx, Path("unused.db"), "BA1", "exploration")
    assert result["trade_counts"]["BA1"]["unsold"] == 2
    assert len(result["_positions"]) == 3
    assert result["unsold_share"] == pytest.approx(2 / 3)
    assert result["curves"]["BA1"]["days"] == 39
    assert result["curves"]["BA1"]["invested"] == pytest.approx(
        (19 * 0.005 + 5 * 0.0025 + 15 * 0.005) / 39
    )
    # the population: 0.05 on 1..19, then 2 alone (1/60) on 20..39
    assert result["curves"][tool.POPULATION]["invested"] == pytest.approx(
        (19 * 0.05 + 20 / 60) / 39
    )


ALL_DAYS = [d for d in weekdays(date(2021, 1, 4), 1600) if d <= date(2026, 11, 13)]


def test_the_segments_of_this_round():
    """第 9、10 點: the exploration's first signal date 2021-12-01 (bought the
    session after), its last equity session 2024-09-27; the validation's
    first signal date 2024-09-27, bought 2024-09-30, to 2026-11-13."""

    first, last = tool.segment_window(ALL_DAYS, "exploration")
    assert ALL_DAYS[first - 1] == date(2021, 12, 1) and ALL_DAYS[last] == date(
        2024, 9, 27
    )
    first, last = tool.segment_window(ALL_DAYS, "validation")
    assert ALL_DAYS[first - 1] == date(2024, 9, 27)
    assert ALL_DAYS[first] == date(2024, 9, 30) and ALL_DAYS[last] == date(2026, 11, 13)


def test_nothing_before_the_start_is_bought(monkeypatch):
    first, _last = tool.segment_window(SESSIONS, "exploration")
    assert SESSIONS[first - 1] == date(2021, 12, 1)
    ideas = {
        SEP: period_with({1: (1, 0.1)}),
        month(2021, 10): period_with({1: (1, 0.1)}),
    }
    planned = plan(monkeypatch, ideas, [1], first=first, last=first + 3)
    assert min(planned.picks) == first and planned.signal_days == 4


def test_the_validation_starts_on_month_ends_before_it(monkeypatch):
    """實作釋義「段的邊界」: the validation's first signal date 2024-09-27 uses
    2024-07 (available 2024-08-30), whose market weights are of 2024-07-31,
    before the segment."""

    days = weekdays(date(2024, 6, 3), 120)
    first, _last = tool.segment_window(days, "validation")
    t = days[first - 1]
    jul = month(2024, 7)
    rows = [holding(jul, "A", 1, 9.0, available=date(2024, 8, 30)),
            holding(jul, "A", 2, 1.0, available=date(2024, 8, 30))]  # fmt: skip
    assert tool.period_on(tool.periods_seen(rows), t) == jul
    ctx = market_of({1: 10.0, 2: 10.0}, {1: 100, 2: 100}, sessions=days)
    ctx.holdings = rows
    period = tool.best_ideas(ctx, jul)
    assert days[period.session] == date(2024, 7, 31) < tool.SEGMENTS["validation"][0]
    assert period.ideas == {1: [1, pytest.approx(0.09 - 0.5)]}


def test_the_exploration_loads_nothing_after_its_end(monkeypatch, tmp_path):
    ends = []

    def spy(db, start, end, raw_dir):
        ends.append((start, end))
        raise RuntimeError("stop")

    monkeypatch.setattr(tool, "load", spy)
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BA1"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(date(2021, 1, 1), date(2024, 9, 27))] * 2


# --- the listed parts by hand -----------------------------------------------------


def test_the_overlap_its_denominator_and_the_days_apart(monkeypatch):
    """第 7 點, 實作釋義「重疊比例只列出」: ÷ BA1's names; a day without a
    BA1 list or with an empty J2 list is not in the share."""

    ideas = {SEP: period_with({1: (2, 0.1), 2: (1, 0.1)})}
    planned = plan(monkeypatch, ideas, [1, 2, 9], j2=[1, 9], trust={1: 0.2, 2: 0.4})
    assert planned.overlap == {"2021": [0.5]}  # {1} of BA1's 2, not of J2's
    assert planned.trust == {"2021": [pytest.approx(0.3)]}
    empty = plan(monkeypatch, ideas, [1, 2], j2=[])
    assert empty.overlap == {} and empty.apart["j2_empty"] == 1
    assert empty.apart["trust_missing"] == 1
    none = plan(monkeypatch, {SEP: period_with({5: (1, 0.1)})}, [1, 2], j2=[1])
    assert none.overlap == {} and none.apart == {"no_list": 1, "j2_empty": 0,
                                                 "trust_missing": 0}  # fmt: skip


def test_the_exchanges_and_the_outside_ones(monkeypatch):
    symbols = {1: ("TWSE", "S1", ""), 2: ("TPEx", "S2", ""), 3: ("TPEx", "S3", "")}
    ideas = {SEP: period_with({1: (1, 0.1), 2: (1, 0.1), 3: (1, 0.1), 4: (1, 0.1)})}
    planned = plan(
        monkeypatch, ideas, [1, 2, 3], symbols=symbols, statuses={4: "delisted"}
    )
    year = planned.days["2021"]
    assert (year["TWSE"], year["TPEx"], year["outside"], year["outside_transferred"]) == (
        1, 2, 1, 0,
    )  # fmt: skip


def test_the_daily_counts_and_the_days_with_20_or_fewer():
    summary = tool.count_summary({"2022": [0, 3, 25, 20, 5, 19, 21, 30, 40, 2]})
    assert summary["2022"] == {"days": 10, "p10": 0, "p50": 19, "p90": 30,
                               "at_most_n": 0.6}  # fmt: skip
    assert summary["all"]["days"] == 10
    assert tool.count_summary({})["all"]["p50"] is None


def test_the_questions_before_the_exploration():
    result = {
        "counts": {"2022": {"p50": 0}, "2023": {"p50": 4}, "all": {"p50": 0}},
        "used": [{"period": None, "days": 2, "lag": None},
                 {"period": "2021-10", "days": 5, "lag": 0},
                 {"period": "2021-10", "days": 3, "lag": 1}],
        "periods": [{"period": "2021-10", "funds": 121, "with_best": 121},
                    {"period": "2021-11", "funds": 134, "with_best": 120}],
    }  # fmt: skip
    q = tool.questions(result)
    assert q["zero_years"] == ["2022"] and q["no_period"] == 2
    assert [row["days"] for row in q["lagged"]] == [3]
    assert q["few_funds"] == ["2021-11"]  # 120 < 134 × 0.9 = 120.6


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.446, "前瞻觀察"), (3.448, "前瞻觀察"),
     (3.449, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_449(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy -----------------------------------------------------------

N_SESSIONS = 700
DAYS = weekdays(date(2021, 1, 4), N_SESSIONS)  # to 2023-09
STOCKS = range(1, 25)
DELISTED = {25: 400, 27: 600}  # the last bar's index, one in each segment
OWN_SOURCE_ID = 3  # TWSE with only a TPEx shares row
INDEX_ID = 90
FUNDS = 12


def code(i: int) -> str:
    """A made-up symbol, found by CODE in a report."""

    return f"X{i:03d}Q"


CODE = re.compile(r"X\d{3}Q")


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


def months_between(first: date, last: date) -> list[date]:
    out, m = [], first
    while m <= last:
        out.append(m)
        m = tool._add_months(m, 1)
    return out


def holding_rows(collected: datetime) -> list[dict]:
    """FUNDS AA1 funds, 10 rows each, every month; one preferred row a
    month; an AH11 fund and a quarterly row not read.  Made-up names."""

    out = []
    for m in months_between(month(2021, 1), month(2023, 7)):
        available = last_session(tool._add_months(m, 1), DAYS)
        k = (m.year * 12 + m.month) % 24
        base = {"period": f"{m:%Y-%m}", "available_date": available,
                "available_rule": "m1_last_session", "first_seen_at": collected,
                "collected_at": collected, "raw_payload_id": 1, "source": "test",
                "security_name": "x", "amount": 1.0}  # fmt: skip
        for f in range(FUNDS):
            for rank in range(1, 11):
                iid = (f * 3 + rank * 5 + k) % 24 + 1
                out.append({**base, "disclosure": "top10_monthly", "fund_type": "AA1",
                            "fund_name": f"fund{f}", "line_no": rank, "rank": rank,
                            "asset_kind": LISTED if iid % 2 else OTC_KIND,
                            "security_code": code(iid), "instrument_id": iid,
                            "nav_pct": round(9.5 - 0.6 * rank + 0.1 * f, 2)})  # fmt: skip
        out.append({**base, "disclosure": "top10_monthly", "fund_type": "AA1",
                    "fund_name": "fund0", "line_no": 11, "rank": None,
                    "asset_kind": LISTED, "security_code": "1101A",
                    "instrument_id": None, "nav_pct": 1.0})  # fmt: skip
        out.append({**base, "disclosure": "top10_monthly", "fund_type": "AH11",
                    "fund_name": "etf0", "line_no": 1, "rank": 1, "asset_kind": LISTED,
                    "security_code": code(1), "instrument_id": 1, "nav_pct": 40.0})  # fmt: skip
        out.append({**base, "disclosure": "over1pct_quarterly", "fund_type": "AA1",
                    "fund_name": "fund0", "line_no": 1, "rank": None,
                    "asset_kind": LISTED, "security_code": code(5), "instrument_id": 5,
                    "nav_pct": 30.0})  # fmt: skip
    return out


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
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars, shares, chips = [], [], []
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
                source = "twse_mi_qfiis" if i % 2 else "tpex_daily_quotes"
                if i == OWN_SOURCE_ID:
                    source = "tpex_daily_quotes"
                shares.append({"instrument_id": i, "trading_date": day,
                               "shares_issued": 10_000_000 * (1 + i % 5), "source": source,
                               "data_as_of": day, "raw_payload_id": 1,
                               "collected_at": collected})  # fmt: skip
                chips.append({"instrument_id": i, "trading_date": day,
                              "trust_buy": float((i - 12) * 100 + 50 * noise(i, t, "trust")),
                              "source": "test"})  # fmt: skip
        for t, day in enumerate(DAYS):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        db.execute(insert(SharesOutstandingDaily), shares)
        db.execute(insert(ChipSnapshot), chips)
        db.execute(insert(FundHolding), holding_rows(collected))
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round40") / "stock.db")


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
        "exploration": (DAYS[230], DAYS[480]),
        "validation": (DAYS[481], DAYS[699]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BA1") -> int:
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
    data["hypotheses"]["BA1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


PUBLIC = (
    "explore.json",
    "explore.md",
    "BA1/summary.md",
    "BA1/tables.json",
    "BA1/equity.csv",
)


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round40_research", "1386", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (40, 1, 89)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.449)
    assert report["read_until"] == DAYS[480].isoformat()
    row_ = report["hypotheses"]["BA1"]
    assert row_["engine"] == "portfolio" and row_["verdict"] is not None
    assert row_["at_most_n"] is not None and row_["below_rank10"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 89 個" in text_ and "驗證段 t ≥ 3.449" in text_
    for key in ("summary_only", "BA1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BA1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BA1", "round40_research", 40, "exploration", 1)]
    assert sorted(p.name for p in (out / "BA1").iterdir()) == [
        "equity.csv", "summary.md", "tables.json",
    ]  # fmt: skip
    for file in ("picks.csv", "trades.csv"):  # 決定 7511317175 第 1 點
        assert (out / "private" / "BA1" / file).is_file(), file
    summary = (out / "BA1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BA1_survivor"]
    assert tool.DEGENERATE["BA1"] in summary and tool.LIMITS["BA1"] in summary
    for key in ("periods", "below_rank10", "counts", "BA1_J2", "trust", "exchanges",
                "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    with (out / "private" / "BA1" / "picks.csv").open(encoding="utf-8") as handle:
        picks = list(csv.DictReader(handle))
    assert list(picks[0]) == list(tool.PICK_FIELDS)
    # nothing before the start: the first list is the start's (DAYS[230])
    assert min(row["signal_date"] for row in picks) == DAYS[230].isoformat()
    tables = read_json(out / "BA1" / "tables.json")
    assert tables["periods"] and all(p["funds"] == FUNDS for p in tables["periods"])
    assert all(p["preferred"] == 1 for p in tables["periods"])
    # J2 leaves turnover_60's top 150 out: the fixture's 26 stocks all are,
    # so every list day is apart (the share is checked by hand above)
    assert tables["overlap"]["J2"]["days"] == 0
    assert tables["overlap"]["apart"]["j2_empty"] == tables["window"]["list_days"] > 0


def test_the_public_files_hold_no_fund_name_and_no_code(explored):
    """範圍第 5 項, 決定 7511317175 第 1 點: the five public files have no
    fund name and no symbol; equity.csv only dates and values."""

    _db, out = explored
    for name in PUBLIC:
        text_ = (out / name).read_text(encoding="utf-8")
        assert "fund0" not in text_ and "etf0" not in text_, name
        assert not CODE.search(text_), name
    header = (out / "BA1" / "equity.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header == "date,BA1,population,taiex_close"


def test_the_validation_gate_reads_only_the_public_report(explored, tmp_path, capsys):
    """決定 7511317175 第 1 點: the gate passes with the five public files only."""

    db, out = explored
    public = tmp_path / "public"
    for name in PUBLIC:
        (public / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(out / name, public / name)
    report = passed_report(public, tmp_path)
    shutil.rmtree(out)
    assert validate(db, tmp_path / "validation", report) == 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BA1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


@pytest.mark.parametrize("table", ["fund_holdings", "shares_outstanding_daily"])
def test_the_exploration_needs_the_tables(copied, tmp_path, capsys, table):
    con = sqlite3.connect(copied)
    con.execute(f"drop table {table}")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()


def test_a_short_look_back_refuses(copied, tmp_path, monkeypatch, capsys):
    """決定 7511317175 第 2 點: LOAD_FROM later than START − 60 sessions
    refuses every run, no value left missing silently."""

    monkeypatch.setattr(tool, "LOAD_FROM", DAYS[200])  # 30 sessions before START
    for run in (lambda: explore(copied, tmp_path / "e"),
                lambda: explore(copied, tmp_path / "c", "--coverage-only", hypotheses=None)):  # fmt: skip
        capsys.readouterr()
        assert run() == 2
        assert any(
            "fewer than LOOKBACK_SESSIONS 60" in line for line in refused(capsys)
        )
    assert not (tmp_path / "e").exists() and not (tmp_path / "c").exists()
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    monkeypatch.setattr(tool, "LOAD_FROM", DAYS[170])  # exactly 60
    assert tool.lookback_problems(copied) == []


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


def test_the_validation_runs_once_with_3_449_and_one_panel(
    explored, tmp_path, capsys, monkeypatch
):
    db, out = explored
    report = passed_report(out, tmp_path)
    real_load = tool.load
    ends = []

    def spy(db, start, end, raw_dir):
        ends.append(end)
        return real_load(db, start, end, raw_dir)

    monkeypatch.setattr(tool, "load", spy)
    monkeypatch.setattr(ex, "explore_judge", lambda stage, *a, **k: ex.PASSED)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    assert ends == [DAYS[699]]  # no used segment after it
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BA1", "round40_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.449 and "used" not in validation
    assert validation["read_until"] == DAYS[699].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.449（沒有 t 下限）" in text_
    capsys.readouterr()
    assert validate(db, tmp_path / "validation-2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))
    assert not (tmp_path / "validation-2").exists()


def test_coverage_only_computes_no_return_and_the_same_lists(copied, tmp_path):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json",
        "coverage.md",
    ]
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body)
    for word in ("excess", "absolute", "verdict", "equity", '"invested"'):
        assert word not in dumped, word
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    row_ = body["hypotheses"]["BA1"]
    assert set(row_["seconds"]) >= {"plan", "periods", "names", "j2", "ba1_trust"}
    assert set(body["load_seconds_parts"]) >= {"panel", "shares", "holdings"}
    assert body["tables"] == {"fund_holdings": True, "shares_outstanding_daily": True}
    made = [m for m in months_between(month(2021, 1), month(2023, 7))
            if last_session(tool._add_months(m, 1), DAYS) <= DAYS[480]]  # fmt: skip
    assert body["holding_rows"] == len(made) * (FUNDS * 10 + 1)  # AA1 top ten only
    assert row_["used"][0]["period"] == "2021-09" and row_["used"][0]["lag"] == 0
    assert row_["questions"]["no_period"] == 0 and row_["questions"]["lagged"] == []
    assert row_["questions"]["few_funds"] == [p["period"] for p in row_["periods"]]
    # the same lists as the exploration's
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "BA1" / "tables.json")
    for key in ("days", "counts", "periods", "used", "overlap", "below_rank10"):
        assert row_[key] == tables[key], key
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert tool.DEGENERATE["BA1"] in md
    assert "fund0" not in md and not CODE.search(md)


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
        one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, DAYS[480], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BA1"])  # fmt: skip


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
