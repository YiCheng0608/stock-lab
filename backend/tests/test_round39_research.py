"""tools/research/round39_research.py: the registered AZ1 (#1371).

The registered numbers (N, K, window, start, thresholds) are asserted as
written in docs/spec/evidence.md 第三十九輪：AZ1.  The events, the eligible
names and the account are checked on hand-made rows (the expected numbers
worked out in the test); the gate ("each once") and the reports run on a
synthetic copy on a compressed calendar (``compressed``): the segments and
the floors are moved into the fixture's 700 sessions, everything else is the
registered one.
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
    DirectorShortfallMonthly,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1371#issuecomment-1"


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
r17 = _tool("round17_research")
r18 = _tool("round18_research")
r28 = _tool("round28_al2_research")
r33 = _tool("round33_research")
r37 = _tool("round37_research")
tool = _tool("round39_research")
NAMES = ("AZ1",)
SII, OTC = "sii", "otc"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research", "round32_research", "round33_research",
              "round34_research", "round37_research", "model_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    az1 = h["AZ1"]
    assert az1["engine"] == "portfolio" and az1["rule"] == "daily"
    assert (az1["top"], az1["hold"], az1["window_sessions"]) == (10, 20, 240)
    assert az1["start"] == ("event_month", date(2008, 6, 1), 241)
    assert az1["short"] == "cash, not filled" and az1["weight"] == "1/N"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1, 39, 1, 88,
    )  # fmt: skip
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.446
    assert round(ex.validation_min_t(88), 3) == 3.446
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "ba724838" and tool.DESIGN == "1371"
    assert "ba72483847d9f7a9d968c01919ed21997799c52a".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.SHORTFALL_TABLE, tool.SHORTFALL_SOURCE) == (
        "director_shortfall_monthly", "siis_irb100",
    )  # fmt: skip
    assert tool.SHORTFALL_FIELDS == (
        "period_month", "market", "symbol", "instrument_id", "shares_issued",
        "director_shortfall", "data_as_of",
    )  # fmt: skip
    assert tool.MARKETS == (SII, OTC)
    assert tool.RUN_KEY.format(feed=tool.RUN_FEED, market=SII, period="2008-06") == (
        "insider_backfill:irb100:sii:2008-06"
    )
    assert (tool.RUN_TYPE, tool.SUCCESS) == ("insider_backfill_period", "success")
    assert (tool.WINDOW_SESSIONS, tool.SHORTFALL_MIN, tool.ISSUED_MIN) == (240, 0, 0)
    assert (tool.START_MONTH, tool.START_SESSIONS) == (date(2008, 6, 1), 241)
    assert tool.CAPITAL_TIERS == (3e8, 1e9, 2e9, 4e9, 1e10, 5e10, 1e11)
    assert (tool.PAR_VALUE, tool.NEAR_SHARE, tool.RELAPSE_MONTHS, tool.JUNE) == (
        10, 0.15, 12, 6,
    )  # fmt: skip
    assert (tool.DELISTED_STATUS, tool.TRANSFERRED_STATUS, tool.IRB210_SOURCE) == (
        "delisted", "transferred", "siis_irb210",
    )  # fmt: skip
    assert tool.CAPITAL_REDUCTION is True
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "(sessions[T - 240], sessions[T]]" in tool.WINDOW_RULE
    # imported, not rewritten
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.a1_days is r28.a1_days and tool.a1_list is r28.a1_list
    assert tool.plan_events is r28.plan_events and tool.dir_net_buy is r28.dir_net_buy
    assert tool._fillable is r33._fillable and tool.percentile is r37.percentile
    assert issubclass(tool.Context, r28.Context)
    assert "load" in tool.load.__code__.co_names  # round28_al2_research.load
    assert "simulate" in tool.engines.__code__.co_names
    assert "segment_window" in tool.segment_window.__code__.co_names
    inner = [c for c in tool.ranked.__code__.co_consts if hasattr(c, "co_names")]
    assert any("ranking_key" in c.co_names for c in inner)


def _swap(key: str, value):
    return {"AZ1": {**tool.HYPOTHESES["AZ1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1371 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.443),
        # 第 2 點: the table, source, fields and runs
        (tool, "SHORTFALL_TABLE", "shortfalls"),
        (tool, "SHORTFALL_SOURCE", "siis_irb210"),
        (tool, "SHORTFALL_FIELDS", tool.SHORTFALL_FIELDS[:-1]),
        (tool, "MARKETS", (SII,)),
        (tool, "RUN_TYPE", "insider_backfill"),
        (tool, "RUN_FEED", "irb210"),
        (tool, "RUN_KEY", "{feed}:{market}:{period}"),
        (tool, "SUCCESS", "done"),
        # 第 3 點: the event day, the success rule, the cure
        (tool, "EVENT_DAY_RULE", "the earlier data_as_of"),
        (tool, "SUCCESS_RULE", "any run"),
        (tool, "CURE_RULE", "by instrument_id"),
        (tool, "SHORTFALL_MIN", -1),
        (tool, "WINDOW_SESSIONS", 241),
        (tool, "WINDOW_RULE", "[sessions[T - 240], sessions[T]], the bars"),
        (tool, "LATEST_RULE", "the earliest"),
        (tool, "MEMBER_RULE", "any instrument"),
        (tool, "RELAPSE_RULE", "the latest month, any status"),
        # 第 4 點
        (tool, "FIX_SIZE", "director_shortfall"),
        (tool, "ISSUED_MIN", 1),
        (tool, "ORDER", "fix_size low first"),
        # 第 5、6 點: K, N, the weights, the benchmark
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 20)),
        (tool, "HYPOTHESES", _swap("window_sessions", 250)),
        (tool, "HYPOTHESES", _swap("order", "the hash only")),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the TAIEX"),
        (ex, "VERSION", 3),  # segment_window's tool
        # 第 9 點: the start and the bar exclusions
        (tool, "START_MONTH", date(2008, 7, 1)),
        (tool, "START_SESSIONS", 240),
        (tool, "HYPOTHESES", _swap("start", ("event_month", date(2008, 6, 1), 240))),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 7 點: the listed parts, AL2's and A1's lists with their tools
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "al2": "another share"}),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "counts": "the mean"}),
        (tool, "DELISTED_STATUS", "transferred"),
        (tool, "TRANSFERRED_STATUS", "delisted"),
        (tool, "IRB210_SOURCE", "siis_irb100"),
        (tool, "JUNE", 7),
        (tool, "PAR_VALUE", 1),
        (tool, "CAPITAL_TIERS", tool.CAPITAL_TIERS[1:]),
        (tool, "NEAR_SHARE", 0.10),
        (tool, "RELAPSE_MONTHS", 6),
        (tool, "CODE_REUSE_RULE", "never"),
        (tool, "PERCENTILES", (0.25, 0.5, 0.75)),
        (tool, "MONTH_KINDS", {**tool.MONTH_KINDS, "event": "x"}),
        (r28, "VERSION", 2),  # AL2's list, dir_net_buy, a1_list
        (r28, "HYPOTHESES", {"AL2": {**r28.HYPOTHESES["AL2"], "top": 19}}),
        (r17, "VERSION", 2),
        (r17, "HYPOTHESES", {**r17.HYPOTHESES, "A1": {**r17.HYPOTHESES["A1"], "top": 19}}),
        (r18, "VERSION", 2),  # a1_names' tool
        (r10, "VERSION", 2),  # overlap_share's tool
        (r37, "VERSION", 4),  # percentile's tool
        (r33, "VERSION", 2),  # _fillable's tool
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
        (tool, "CUMULATIVE", 89),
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


# AC-1: the values on master ba724838 (#1371's start), test_round37_research's
# FROZEN with round37_research's own.  forward_watch's F2, P2 and A1 rows read
# round10, round15 and round17; AZ1 reads round17 and round18 (A1's list),
# round28_al2 (AL2's list, dir_net_buy, a1_list), round10 (the share),
# round33 (_fillable) and round37 (percentile).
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
    assert unfrozen(folder, FROZEN, "round39_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round17_research", "round18_research",
     "round28_al2_research", "round33_research"],
)  # fmt: skip
def test_the_tools_az1_reads_are_the_ledgers(name):
    """AC-1: the hashes AZ1 reads are the ones in the public ledger."""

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
    section = doc.split("**第三十九輪 AZ1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.446 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round39_research.py" in section
    assert "本輪 1 個、累計 88 個" in section


# --- the events by hand -----------------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2008, 1, 1), 700)  # 2008-01-01 (Tue) .. 2010-09


def month(y: int, m: int) -> date:
    return date(y, m, 1)


def after(m: date, day: int) -> date:
    """Day ``day`` of the month after ``m``."""

    return date(m.year + m.month // 12, m.month % 12 + 1, day)


def row(m, market, symbol, iid, shortfall=1000, issued=1_000_000, as_of=None):
    """An IRB100 row; ``data_as_of`` the 25th (sii)／18th (otc) of the next month."""

    as_of = as_of or after(m, 25 if market == SII else 18)
    return tool.Shortfall(m, market, symbol, iid, issued, shortfall, as_of)


def months_between(first: date, last: date) -> list[date]:
    out, m = [], first
    while m <= last:
        out.append(m)
        m = after(m, 1)
    return out


FIRST, LAST = month(2008, 5), month(2010, 6)


def fillers(first=FIRST, last=LAST, as_of=None) -> list:
    """Each market's every month: a shortfall row of a symbol that never
    leaves (instrument_id NULL), so every month has both files."""

    return [
        row(m, market, f"F{market}", None, as_of=(as_of or {}).get((market, m)))
        for m in months_between(first, last)
        for market in tool.MARKETS
    ]


def files_of(rows) -> dict:
    out: dict = {}
    for r in rows:
        key = (r.market, r.month)
        found = out.get(key)
        latest = r.as_of if found is None else max(found.as_of, r.as_of)
        out[key] = tool.MonthFile(latest, (found.rows if found else 0) + 1)
    return out


def runs_of(rows, failed=()) -> dict:
    out = {(r.market, r.month): "success" for r in rows}
    for key in failed:
        out[key] = "failed"
    return out


def events_of(rows, failed=(), sessions=SESSIONS):
    return tool.cure_events(rows, files_of(rows), runs_of(rows, failed), sessions)


def test_the_event_day_is_after_both_markets_data_as_of():
    """第 3 點: E is the first session after the later of the two dates."""

    m = month(2008, 6)
    rows = [
        *fillers(as_of={(SII, m): date(2008, 7, 25), (OTC, m): date(2008, 7, 10)}),
        row(month(2008, 5), SII, "1101", 1),
    ]
    events, records = events_of(rows)
    (event,) = [e for e in events if e.month == m]
    assert event.day == date(2008, 7, 28)  # 07-25 is a Friday
    assert (event.instrument_id, event.symbol, event.market) == (1, "1101", SII)
    record = next(r for r in records if r["month"] == m)
    assert (record["kind"], record["as_of_sii"], record["as_of_otc"]) == (
        "event", date(2008, 7, 25), date(2008, 7, 10),
    )  # fmt: skip
    # the otc file later than the sii one: E after the otc date
    rows = [
        *fillers(as_of={(SII, m): date(2008, 7, 14), (OTC, m): date(2008, 7, 29)}),
        row(month(2008, 5), OTC, "6101", 2),
    ]
    (event,) = [e for e in events_of(rows)[0] if e.month == m]
    assert event.day == date(2008, 7, 30)


def test_a_run_not_success_leaves_the_month_without_events():
    """第 3 點: any market's m or m − 1 not success: no event in m."""

    base = [*fillers(), row(month(2008, 5), SII, "1101", 1),
            row(month(2008, 6), SII, "1102", 2)]  # fmt: skip
    events, _ = events_of(base)
    assert [(e.instrument_id, e.month) for e in events] == [
        (1, month(2008, 6)), (2, month(2008, 7)),
    ]  # fmt: skip
    events, records = events_of(base, failed=[(OTC, month(2008, 6))])
    assert events == []  # m = 2008-06 (m) and 2008-07 (m − 1)
    kinds = {r["month"]: r["kind"] for r in records}
    assert kinds[month(2008, 6)] == kinds[month(2008, 7)] == "not_success"
    assert kinds[month(2008, 8)] == "event"
    # a run missing is not success either
    rows = [r for r in base if not (r.market == OTC and r.month == month(2008, 5))]
    runs = runs_of(rows)
    events, records = tool.cure_events(rows, files_of(rows), runs, SESSIONS)
    assert [e.month for e in events] == [month(2008, 7)]


def test_no_data_as_of_no_event_day():
    """A market of m without a row: E cannot be read (listed, a question)."""

    rows = [r for r in fillers() if not (r.market == OTC and r.month == month(2008, 9))]
    rows.append(row(month(2008, 8), SII, "1101", 1))
    runs = runs_of(rows)
    runs[(OTC, month(2008, 9))] = "success"  # success with no row (empty)
    events, records = tool.cure_events(rows, files_of(rows), runs, SESSIONS)
    record = next(r for r in records if r["month"] == month(2008, 9))
    assert record["kind"] == "no_as_of" and record["as_of_otc"] is None
    assert events == []


def test_what_a_cure_event_is():
    """第 3 點: by symbol in both markets of m; a moved board is not one; a
    NULL instrument_id is not one (counted); 0 or NULL shortfall not one."""

    m, before = month(2008, 6), month(2008, 5)
    rows = [
        *fillers(),
        row(before, SII, "1101", 1),  # gone in m: an event
        row(before, SII, "1102", 2), row(m, OTC, "1102", 2),  # still on otc's
        row(before, SII, "1103", 3), row(m, OTC, "1103", 4),  # moved board
        row(before, OTC, "6104", None),  # no instrument: not an event
        row(before, SII, "1105", 5, shortfall=0),  # no director shortfall
        row(before, SII, "1106", 6, shortfall=None),  # supervisors only
        row(before, SII, "1107", 7), row(m, SII, "1107", 7, shortfall=None),
        row(before, SII, "1108", 8), row(before, OTC, "1108", 8, shortfall=500),
    ]  # fmt: skip
    events, records = events_of(rows)
    found = [e for e in events if e.month == m]
    assert [(e.instrument_id, e.market, e.shortfall) for e in found] == [
        (1, SII, 1000), (8, SII, 1000),  # 8 once, the sii row first
    ]  # fmt: skip
    record = next(r for r in records if r["month"] == m)
    assert (record["events"], record["null"]) == (2, 1)


def cure(iid, at, shortfall=1000, issued=1_000_000, symbol=None, m=None,
         sessions=SESSIONS):  # fmt: skip
    day = sessions[at]
    return tool.Cure(iid, symbol or f"S{iid}", SII, m or month(day.year, day.month),
                     at, day, shortfall, issued)  # fmt: skip


T = 500  # the signal date's index (2009-12-01)


def ctx_of(cures, sessions=SESSIONS, statuses=None, shortfalls=(), files=None,
           runs=None, quote=None, irb210=None, series=None):  # fmt: skip
    panel = SimpleNamespace(sessions=sessions, symbols={}, index_close={},
                            series=series or {})  # fmt: skip
    cures = sorted(cures, key=lambda e: (e.at, e.month, e.instrument_id))
    return SimpleNamespace(
        panel=panel, cures=(cures, []), statuses=statuses or {},
        shortfalls=list(shortfalls), shortfall_files=files or {},
        shortfall_runs=runs or {}, irb210=irb210 or {}, events=([], []),
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        seconds=Counter(), a1_lists={},
    )  # fmt: skip


def members_of(ids):
    return [(SimpleNamespace(instrument_id=i), 0) for i in ids]


def plan(monkeypatch, cures, members, first=T + 1, last=T + 1, a1=(None, set()),
         al2=([], {}), **parts):  # fmt: skip
    """AZ1 on the signal dates ``first − 1`` .. ``last − 1`` (T alone by default)."""

    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of(members))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: a1)
    monkeypatch.setattr(tool, "al2_lists", lambda ctx, first, last: al2)
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: {})
    ctx = ctx_of(cures, **parts)
    return tool.plan_az1(ctx, tool.HYPOTHESES["AZ1"], first, last)


def test_the_window_is_the_240_market_sessions_before_t(monkeypatch):
    """第 3 點, 實作釋義: E = the 240th session before T is out, the 239th in;
    E = T in and bought at T+1."""

    cures = [cure(1, T - 240), cure(2, T - 239), cure(3, T), cure(4, T + 1)]
    planned = plan(monkeypatch, cures, members=[1, 2, 3, 4])
    assert sorted(planned.picks[T + 1]) == [2, 3]
    assert set(planned.picks) == {T + 1}  # bought at T+1's open
    found = tool.window_events(cures, [e.at for e in cures], T)
    assert [e.instrument_id for e in found] == [2, 3]
    early = [cure(5, 5), cure(6, 10)]
    found = tool.window_events(early, [e.at for e in early], 20)
    assert [e.instrument_id for e in found] == [5, 6]


def own_bars(skip: range) -> lib.Series:
    """A series on SESSIONS without the bars of ``skip`` (its own halt)."""

    item = lib.Series(0)
    for at, day in enumerate(SESSIONS):
        if at not in skip:
            item.position[day] = len(item.dates)
            item.dates.append(day)
            item.session.append(at)
    return item


def test_a_halt_does_not_lengthen_the_window(monkeypatch):
    """實作釋義: the 240 are market sessions, not the instrument's own bars:
    without a bar for 100 sessions, E = T − 240 stays out, T − 239 in."""

    series = {i: own_bars(range(T - 150, T - 50)) for i in (1, 2)}
    for iid, item in series.items():
        item.instrument_id = iid
    cures = [cure(1, T - 240), cure(2, T - 239)]
    planned = plan(monkeypatch, cures, members=[1, 2], series=series)
    assert planned.picks[T + 1] == [2]
    assert planned.days[str(SESSIONS[T].year)]["window"] == 1


def test_who_is_eligible(monkeypatch):
    """第 3、4 點: two in the window, the latest decides (its NULL issued is
    not replaced by the earlier one); issued ≤ 0 no; not in T's population no."""

    cures = [
        cure(1, T - 200, shortfall=10), cure(1, T - 20, shortfall=30),
        cure(2, T - 200, shortfall=50), cure(2, T - 20, issued=None),
        cure(3, T - 10, issued=0), cure(4, T - 10, issued=-5),
        cure(5, T - 10),  # not in the population
        cure(6, T - 10, shortfall=20),
    ]  # fmt: skip
    planned = plan(monkeypatch, cures, members=[1, 2, 3, 4, 6])
    assert planned.picks[T + 1] == [1, 6]  # 30 ÷ 10⁶ before 20 ÷ 10⁶
    year = planned.days[str(SESSIONS[T].year)]
    assert (year["window"], year["relapsed"], year["missing"], year["outside"],
            year["eligible"]) == (6, 0, 3, 1, 2)  # fmt: skip
    assert planned.rows[0]["event_date"] == SESSIONS[T - 20].isoformat()
    assert planned.rows[0]["fix_size"] == pytest.approx(30 / 1_000_000)


def seen_of(rows, failed=()):
    ctx = SimpleNamespace(shortfalls=rows, shortfall_files=files_of(rows),
                          shortfall_runs=runs_of(rows, failed))  # fmt: skip
    return tool.Seen(ctx)


def test_back_on_the_latest_list_is_not_eligible(monkeypatch):
    """第 3 點最後一項, 實作釋義「T 日看得到的最新一期」: each market's latest
    month whose data_as_of < T; not success: the latest earlier success."""

    aug, sep = month(2009, 8), month(2009, 9)
    rows = [*fillers(), row(aug, SII, "S1", 1), row(sep, SII, "S2", 2),
            row(aug, OTC, "S3", 3, shortfall=None)]  # fmt: skip
    seen = seen_of(rows)
    day = date(2009, 10, 26)  # sii's Sep file (10-25) and otc's (10-18) seen
    assert seen.months(day) == (sep, sep)
    assert seen.symbols(day) == {"Fsii", "Fotc", "S2"}
    # Sep of sii not success: Aug of sii, where S1 is short
    seen = seen_of(rows, failed=[(SII, sep)])
    assert seen.months(day) == (aug, sep)
    assert seen.symbols(day) == {"Fsii", "Fotc", "S1"}
    # the two markets on different months: otc's Sep seen, sii's not yet
    day = date(2009, 10, 20)
    assert seen_of(rows).months(day) == (aug, sep)
    assert "S1" in seen_of(rows).symbols(day) and "S2" not in seen_of(rows).symbols(day)
    # a supervisors-only row is not back on the list
    assert "S3" not in seen_of(rows).symbols(date(2009, 9, 30))
    # in the plan: T = 2009-12-01 sees Oct's files; S1 short in Oct again
    assert SESSIONS[T] == date(2009, 12, 1)
    oct_ = month(2009, 10)
    back = [*fillers(), row(oct_, SII, "S1", 1), row(oct_, OTC, "S9", 9)]
    cures = [cure(1, T - 30), cure(2, T - 30), cure(9, T - 30)]
    planned = plan(monkeypatch, cures, members=[1, 2, 9], shortfalls=back,
                   files=files_of(back), runs=runs_of(back))  # fmt: skip
    assert planned.picks[T + 1] == [2]
    assert planned.days["2009"]["relapsed"] == 2


def test_the_order_the_ties_and_the_first_10(monkeypatch):
    """第 4 點: fix_size high first, ties by sha256(<T>:<id>), the first 10."""

    sizes = {1: 900, 2: 500, 3: 500, 4: 500, **{i: 100 for i in range(5, 13)}}
    cures = [cure(i, T - i, shortfall=s) for i, s in sizes.items()]
    planned = plan(monkeypatch, cures, members=list(sizes))
    day = SESSIONS[T]
    ties = sorted([2, 3, 4], key=lambda i: pr.tie_break(day, i))
    rest = sorted(range(5, 13), key=lambda i: pr.tie_break(day, i))
    assert planned.picks[T + 1] == [1, *ties, *rest[:6]]
    assert planned.rows[0]["eligible"] == 12 and len(planned.rows) == 10
    year = planned.days[str(day.year)]
    assert (year["eligible"], year["listed"]) == (12, 10)
    few = plan(monkeypatch, cures[:3], members=list(sizes))
    assert few.picks[T + 1] == [1, *sorted([2, 3], key=lambda i: pr.tie_break(day, i))]


def test_a_day_without_a_name_keeps_the_population(monkeypatch):
    planned = plan(monkeypatch, [], members=[1, 2])
    assert planned.picks == {} and planned.population == {T + 1: [1, 2]}
    assert planned.list_days == 0 and planned.counts == {"2009": [0]}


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
    """第 5 點: each name 1/10 of T's account (1/20 of the cash), fewer than
    10 leave the rest in cash; one not bought skipped, not replaced; held 20
    sessions; K = 20 accounts; the population every day, 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 40)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 2: [4]},
                              population={1: [1, 2, 3, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AZ1", planned, 1, 39
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 20 / 10)  # 1/N, not 1/n
    assert (first.bought, first.due, first.sold, first.how) == (1, 20, 20, "close")
    assert second.account != first.account and second.bought == 2
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert {p.instrument_id for p in population.positions} == {1, 4}  # 2 locked up
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)


def test_the_invested_and_unsold_shares_by_hand(monkeypatch):
    """第 2 點 (PR #1373 review): 平均投入比例 = the mean of AZ1's own curve's
    share in positions at each close; 期末未賣的比例 = the positions unsold at
    the segment's end ÷ the positions bought.  Sessions 1..39, no cost, price
    10 throughout: AZ1 buys 1 and 2 on 1 (1/200 each) and 3 on 25 (1/200);
    1 sold on 20; 2 has no bar from 18 (its sale delayed past the end:
    unsold); 3 due on 44 (after the end: unsold).  Invested 0.01 on 1..19,
    0.005 on 20..24, 0.01 on 25..39; the population (1, 2 and 3 on 1, 1/60
    each) is another curve."""

    for name in ("SLIPPAGE", "FEE", "TAX"):
        monkeypatch.setattr(pr, name, 0.0)
    sessions = weekdays(date(2018, 1, 1), 40)
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(40)}
    for s in range(18, 40):
        del prices[(2, s)]
    planned = tool.Plan(picks={1: [1, 2], 25: [3]}, population={1: [1, 2, 3]})
    monkeypatch.setattr(tool, "plan_az1", lambda *a, **k: planned)
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 39))
    ctx = ctx_of([], sessions, quote=quote_of(prices))
    result = tool.run_portfolio(ctx, Path("unused.db"), "AZ1", tool.USED)
    assert result["trade_counts"]["AZ1"]["bought"] == 3
    assert result["trade_counts"]["AZ1"]["unsold"] == 2
    assert result["unsold_share"] == pytest.approx(2 / 3)
    assert result["curves"]["AZ1"]["days"] == 39
    assert result["curves"]["AZ1"]["invested"] == pytest.approx(
        (19 * 0.01 + 5 * 0.005 + 15 * 0.01) / 39
    )
    # the population: 0.05 on 1..19, then 2 alone (1/60) on 20..39
    assert result["curves"][tool.POPULATION]["invested"] == pytest.approx(
        (19 * 0.05 + 20 / 60) / 39
    )


def test_the_start_is_the_241st_session_from_june_2008s_event_day():
    """第 9 點: E of 2008-06 counted as the first session."""

    rows = fillers()
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=SESSIONS),
                          cures=events_of(rows))  # fmt: skip
    e = SESSIONS.index(date(2008, 7, 28))  # after sii's 2008-07-25
    assert tool.start_rule(ctx) == ("session", date(2008, 7, 28), 241)
    first, _last = tool.segment_window(ctx, "exploration", tool.HYPOTHESES["AZ1"])
    assert first - 1 == e + 240
    # no E of 2008-06 (a run failed): no exploration
    ctx.cures = events_of(rows, failed=[(SII, month(2008, 6))])
    assert tool.segment_window(ctx, "exploration", tool.HYPOTHESES["AZ1"]) is None


def test_nothing_before_the_start_is_bought(monkeypatch):
    first = T - 3
    planned = plan(monkeypatch, [cure(1, T - 100)], members=[1], first=first,
                   last=first + 5)  # fmt: skip
    assert min(planned.picks) == first  # the start's list, bought the session after
    assert planned.signal_days == 6
    rows = fillers()
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=SESSIONS), cures=events_of(rows)
    )
    start, _ = tool.segment_window(ctx, "exploration", tool.HYPOTHESES["AZ1"])
    planned = plan(monkeypatch, [cure(1, start - 10)], members=[1], first=start,
                   last=start + 2)  # fmt: skip
    assert min(planned.picks) == start and start - 1 not in planned.picks


# --- the listed parts by hand -----------------------------------------------------


def test_the_capital_tiers_and_their_15_percent():
    """第 7 點: shares_issued × 10 in [0.85 × tier, tier)."""

    assert tool.near_tier(25_500_000)  # 2.55 億 = 0.85 × 3 億
    assert not tool.near_tier(25_499_999)
    assert tool.near_tier(29_999_999)
    assert not tool.near_tier(30_000_000)  # 3 億 itself
    assert tool.near_tier(9_000_000_000)  # 900 億, under 1,000 億
    assert not tool.near_tier(None) and not tool.near_tier(0)


def test_the_cure_events_by_year(monkeypatch):
    """第 7 點: by E's year: in the population on E, delisted, June and the
    others, in IRB210 of m − 1, near a tier, back within 12 months; the NULL
    rows apart."""

    may, jun, jul = month(2009, 5), month(2009, 6), month(2009, 7)
    shortfalls = [
        row(month(2010, 6), SII, "S2", 2),  # 12 months after 2: back
        row(month(2010, 8), SII, "S3", 3),
    ]  # 13 months after 3: not
    cures = [
        cure(1, T - 30, m=jun, issued=25_500_000),
        cure(2, T - 30, m=jun),
        cure(3, T - 20, m=jul),
        cure(4, T + 5, m=jul),  # E after the last signal date: not listed
    ]  # fmt: skip
    planned = plan(monkeypatch, cures, members=[1, 3], shortfalls=shortfalls,
                   statuses={2: "delisted", 3: "transferred"},
                   irb210={may: {"S1"}})  # fmt: skip
    assert planned.years == {
        "2009": {"events": 3, "members": 2, "delisted": 1, "transferred": 1, "june": 2, "other": 1,
                 "irb210": 1, "near_tier": 1, "relapse_12m": 1},
    }  # fmt: skip
    assert planned.flagged["transferred"] == 1
    assert planned.net_buy == {"no_al2_day": 3}


def test_the_moved_and_reused_symbols_in_a_window(monkeypatch):
    """--coverage-only: a symbol with two instruments' events in a window, a
    move when one of them is transferred, else code reuse."""

    cures = [cure(1, T - 30, symbol="X"), cure(2, T - 20, symbol="X"),
             cure(3, T - 30, symbol="Y"), cure(4, T - 20, symbol="Y")]  # fmt: skip
    planned = plan(monkeypatch, cures, members=[1, 2, 3, 4],
                   statuses={1: "transferred"})  # fmt: skip
    assert (planned.flagged["moved"], planned.flagged["reused"]) == (2, 2)
    assert planned.flagged["transferred"] == 1


def test_the_relapsed_names_by_year(monkeypatch):
    """第 7 點 (決定 7504862635 第 2 點): the (instrument, T) back on the list."""

    oct_ = month(2009, 10)
    back = [*fillers(), row(oct_, SII, "S1", 1)]
    planned = plan(monkeypatch, [cure(1, T - 30), cure(2, T - 30)], members=[1, 2],
                   first=T, last=T + 1, shortfalls=back, files=files_of(back),
                   runs=runs_of(back))  # fmt: skip
    assert planned.days["2009"]["relapsed"] == 2  # T − 1 and T


def test_the_overlaps_their_denominators_and_the_days_apart(monkeypatch):
    """第 7 點, 實作釋義「重疊比例只列出」: ÷ AZ1's names; a day before the
    first AL2 or A1 list or with an empty one is not in the share."""

    cures = [cure(1, T - 5, shortfall=600), cure(2, T - 5)]
    al2 = ([T - 30, T + 3], {T - 30: [1, 9], T + 3: [2]})  # the latest ≤ T: T − 30
    planned = plan(
        monkeypatch, cures, members=[1, 2], a1=(SESSIONS[T], {2, 7}), al2=al2
    )
    assert planned.overlap == {"AL2": {"2009": [0.5]}, "A1": {"2009": [0.5]}}
    none = plan(monkeypatch, cures, members=[1, 2])
    assert none.overlap == {"AL2": {}, "A1": {}}
    assert none.apart == {
        "before_al2": 1,
        "al2_empty": 0,
        "before_a1": 1,
        "a1_empty": 0,
    }
    empty = plan(monkeypatch, cures, members=[1, 2], a1=(SESSIONS[T], set()),
                 al2=([T - 30], {T - 30: []}))  # fmt: skip
    assert empty.apart == {
        "before_al2": 0,
        "al2_empty": 1,
        "before_a1": 0,
        "a1_empty": 1,
    }
    nothing = plan(monkeypatch, [], members=[1, 2], a1=(SESSIONS[T], {2}), al2=al2)
    assert nothing.apart == {"before_al2": 0, "al2_empty": 0, "before_a1": 0,
                             "a1_empty": 0}  # fmt: skip


def test_the_net_buy_of_the_events(monkeypatch):
    """第 7 點: dir_net_buy of m on AL2's event day of m, the share > 0."""

    jun = month(2009, 6)
    cures = [cure(1, T - 30, m=jun), cure(2, T - 30, m=jun), cure(3, T - 30, m=jun)]
    values = {1: r28.NetBuy(0.01), 2: r28.NetBuy(-0.01), 3: r28.NetBuy(None, "rows")}
    seen: list = []

    def net(ctx, item, day, m):
        seen.append((item.instrument_id, day, m))
        return values[item.instrument_id]

    monkeypatch.setattr(tool, "dir_net_buy", net)
    series = {i: SimpleNamespace(instrument_id=i) for i in (1, 2, 3)}
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of([1]))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: (None, set()))
    monkeypatch.setattr(tool, "al2_lists", lambda ctx, first, last: ([], {}))
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: {})
    ctx = ctx_of(cures, series=series)
    ctx.events = ([(T - 40, jun)], [])
    planned = tool.plan_az1(ctx, tool.HYPOTHESES["AZ1"], T + 1, T + 1)
    assert planned.net_buy == {"valued": 2, "positive": 1, "rows": 1}
    assert {day for _i, day, _m in seen} == {SESSIONS[T - 40]}
    assert "50.0%" in tool.net_buy_line(planned.net_buy)


def test_the_daily_counts_and_the_days_with_10_or_fewer():
    summary = tool.count_summary({"2015": [0, 3, 12, 20, 5, 9, 11, 10, 30, 2]})
    assert summary["2015"] == {"days": 10, "p10": 0, "p50": 9, "p90": 20,
                               "at_most_n": 0.6}  # fmt: skip
    assert summary["all"]["days"] == 10
    assert tool.count_summary({})["all"]["p50"] is None


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.443, "前瞻觀察"), (3.445, "前瞻觀察"),
     (3.446, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_446(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy -----------------------------------------------------------

N_SESSIONS = 700
STOCKS = range(1, 25)
DELISTED = {25: 450, 27: 570}  # the last bar's index, one in each segment
TRANSFERRED = 26
INDEX_ID = 90


def trading_days() -> list[date]:
    return weekdays(date(2008, 1, 1), N_SESSIONS)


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


SHORT_MONTHS = months_between(month(2008, 5), month(2010, 8))


def shortfall_rows() -> list[dict]:
    """Each market's every month: a filler that never leaves; instrument i
    short in the months whose (index + i) % 4 is 0 or 1, so it leaves every
    4 months; 5's shares_issued NULL; IRB210 for the 2nd month short."""

    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    out = []
    for k, m in enumerate(SHORT_MONTHS):
        for market in ("sii", "otc"):
            out.append({"symbol": f"F{market}", "market": market, "iid": None,
                        "m": m, "short": 1000, "issued": 10_000_000})  # fmt: skip
        for i in ids:
            phase = (k + i) % 4
            if phase > 1:
                continue
            market = "sii" if i % 2 else "otc"
            out.append({"symbol": f"S{i}", "market": market, "iid": i, "m": m,
                        "short": 1000 * i, "issued": None if i == 5 else 50_000_000 + i})  # fmt: skip
            if phase == 1:
                out.append({"symbol": f"S{i}", "market": market, "iid": i, "m": m,
                            "source": "siis_irb210"})  # fmt: skip
    return out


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
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": "TWSE" if i % 2 else "TPEx", "symbol": f"S{i}",
                 "name": f"N{i}", "instrument_type": "stock", "status": status.get(i, "active")}
                for i in ids
            ]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []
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
        for t, day in enumerate(days):
            level = 9000.0 + 5 * t
            bars.append(
                {"instrument_id": INDEX_ID, "trading_date": day, "open": level,
                 "high": level, "low": level, "close": level, "adj_close": level,
                 "volume": 0, "turnover": 0.0, "turnover_status": "unknown",
                 "source": "twse_index", "is_suspended": False}
            )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        collected = datetime(2026, 12, 8)
        db.execute(
            insert(DirectorShortfallMonthly),
            [
                {"period_month": r["m"], "market": r["market"], "instrument_id": r["iid"],
                 "symbol": r["symbol"], "source": r.get("source", "siis_irb100"),
                 "shares_issued": r.get("issued"), "director_shortfall": r.get("short"),
                 "data_as_of": after(r["m"], 25 if r["market"] == "sii" else 18),
                 "raw_payload_id": 1, "collected_at": collected}
                for r in shortfall_rows()
            ],
        )  # fmt: skip
        for feed in ("irb100", "irb210"):
            for m in SHORT_MONTHS:
                for market in ("sii", "otc"):
                    db.add(
                        IngestionRun(
                            run_type="insider_backfill_period", source=feed,
                            run_date=m, status="success",
                            request_key=f"insider_backfill:{feed}:{market}:{m:%Y-%m}",
                            data_as_of=f"{m:%Y-%m}", metadata_json={"market": market},
                        )
                    )  # fmt: skip
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round39") / "stock.db")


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
    days = trading_days()
    segments = {
        "exploration": (None, days[479]),
        "validation": (days[480], days[580]),
        "used": (days[581], days[699]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(ex, "SEGMENTS", segments)  # segment_window's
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AZ1") -> int:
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
    data["hypotheses"]["AZ1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round39_research", "1371", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (39, 1, 88)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.446)
    assert report["read_until"] == days[479].isoformat()
    row_ = report["hypotheses"]["AZ1"]
    assert row_["engine"] == "portfolio" and row_["verdict"] is not None
    assert row_["at_most_n"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 88 個" in text_ and "驗證段 t ≥ 3.446" in text_
    for key in ("summary_only", "AZ1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AZ1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AZ1", "round39_research", 39, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AZ1" / file).is_file(), file
    summary = (out / "AZ1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["AZ1_survivor"]
    assert tool.DEGENERATE["AZ1"] in summary and tool.LIMITS["AZ1"] in summary
    for key in ("years", "relapsed", "counts", "AZ1_AL2", "AZ1_A1", "net_buy",
                "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "AZ1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS)
    assert len(picks) > 1
    tables = read_json(out / "AZ1" / "tables.json")
    assert sum(y.get("events", 0) for y in tables["years"].values()) > 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AZ1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


@pytest.mark.parametrize(
    "table", ["director_shortfall_monthly", "insider_holdings_monthly"]
)
def test_the_exploration_needs_the_tables(copied, tmp_path, capsys, table):
    con = sqlite3.connect(copied)
    con.execute(f"drop table {table}")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any(f"no {table} table" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_446(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AZ1", "round39_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.446
    assert validation["read_until"] == trading_days()[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.446（沒有 t 下限）" in text_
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
    days = trading_days()
    assert [(start, end) for start, end, _r, _a in loads] == [
        (tool.LOAD_FROM, days[580]),
        (tool.LOAD_FROM, days[699]),
    ]
    assert loads[1][3] == [False]  # the validation's panel was gone
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert list(validation["used"]) == ["AZ1"]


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
    row_ = body["hypotheses"]["AZ1"]
    assert row_["flagged"]["reused"] == 0
    assert set(row_["seconds"]) >= {
        "plan",
        "names",
        "events",
        "listed",
        "al2",
        "a1_list",
    }
    assert set(body["load_seconds_parts"]) >= {"panel", "holdings", "shortfalls"}
    assert body["tables"] == {
        "insider_holdings_monthly": True, "director_shortfall_monthly": True,
    }  # fmt: skip
    months = row_["months"]
    assert months[0]["month"] == "2008-06" and months[0]["kind"] == "event"
    assert months[0]["event_date"] == "2008-07-28"
    assert (
        months[0]["as_of_sii"] == "2008-07-25"
        and months[0]["as_of_otc"] == "2008-07-18"
    )
    years = row_["years"]
    assert sum(y.get("irb210", 0) for y in years.values()) > 0
    # the same lists as the exploration's
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "AZ1" / "tables.json")
    assert row_["days"] == tables["days"] and row_["years"] == tables["years"]
    assert row_["counts"] == tables["counts"] and row_["overlap"] == tables["overlap"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert tool.DEGENERATE["AZ1"] in md


def test_the_panel_is_adjusted_for_the_stops(copied, tmp_path):
    """evidence.md 開頭「還原」: ``load`` reads the panel with
    ``capital_reduction=True`` and puts ``load_market`` back."""

    days = trading_days()
    original = pr.load_market
    calls: list = []

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return original(*args, **kwargs)

    pr.load_market = spy
    try:
        one_process(
            lambda: tool.load(copied, tool.LOAD_FROM, days[479], tmp_path / "raw")
        )
        assert ex.pr.load_market is spy
    finally:
        pr.load_market = original
    assert calls == [True]


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AZ1"])  # fmt: skip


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
