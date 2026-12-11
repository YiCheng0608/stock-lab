"""tools/research/round37_research.py: the registered AX1 (#1339).

The registered numbers (N, K, window, start, thresholds) are asserted as
written in docs/spec/evidence.md 第三十七輪：AX1.  The eligible names and the
account are checked on hand-made rows (the expected numbers worked out in the
test); the gate ("each once") and the reports run on a synthetic copy on a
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
URL = "https://github.com/YiCheng0608/stock-lab/issues/1339#issuecomment-1"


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
tool = _tool("round37_research")
NAMES = ("AX1",)
CASH, TPEX_CASH, LOSS = "退還股款", "現金減資", "彌補虧損"


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research", "round32_research", "round33_research",
              "round34_research", "model_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    ax1 = h["AX1"]
    assert ax1["engine"] == "portfolio" and ax1["rule"] == "daily"
    assert (ax1["top"], ax1["hold"], ax1["window_sessions"]) == (10, 20, 240)
    assert ax1["start"] == ("session", date(2013, 1, 4), 241)
    assert ax1["short"] == "cash, not filled" and ax1["weight"] == "1/N"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        3,  # 第 3 版: the par value change stops adjusted too (#1349)
        37,
        1,
        87,
    )
    # 第 2 版's hash (#1343, master 4f397fb9): 第 3 版 is another definition
    assert tool.definitions_sha256() != (
        "b7b1ca072081e28aaaba7bb5173c7247c252fd7887b5543f18124725d69a5b4b"
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.443
    assert round(ex.validation_min_t(87), 3) == 3.443
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "ca57ab11" and tool.DESIGN == "1339"
    assert "ca57ab11edcb31fc0359bd32f2a42cc8ce1b0c21".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.HALT_TABLE, tool.TERMS_TABLE) == (
        "trading_halts",
        "capital_reduction_terms",
    )
    assert tool.HALT_FIELDS == (
        "reason_detail",
        "halt_start",
        "resume_date",
        "instrument_id",
    )
    assert tool.TERMS_FIELDS == ("trading_halt_id", "new_shares_per_thousand")
    assert tool.REASON_DETAILS == (CASH, TPEX_CASH)
    assert (tool.WINDOW_SESSIONS, tool.PER_THOUSAND) == (240, 1000.0)
    assert tool.DELISTED_STATUS == "delisted"
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "both markets in one list" in tool.ORDER
    assert "(sessions[T - 240], sessions[T]]" in tool.WINDOW_RULE
    # imported, not rewritten
    assert tool.segment_window is ex.segment_window
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.a1_days is r28.a1_days and tool.a1_list is r28.a1_list
    assert tool.plan_ar2 is r33.plan_ar2 and tool.held_parts is r33.held_parts
    assert tool._fillable is r33._fillable
    assert issubclass(tool.Context, r33.Context)
    assert "load" in tool.load.__code__.co_names  # round33_research.load
    assert "simulate" in tool.engines.__code__.co_names
    inner = [c for c in tool.ranked.__code__.co_consts if hasattr(c, "co_names")]
    assert any("ranking_key" in c.co_names for c in inner)


def _swap(key: str, value):
    return {"AX1": {**tool.HYPOTHESES["AX1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1339 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.440),
        # the tables and fields
        (tool, "HALT_TABLE", "halts"),
        (tool, "TERMS_TABLE", "terms"),
        (tool, "HALT_FIELDS", ("reason_detail", "resume_date", "instrument_id")),
        (tool, "TERMS_FIELDS", ("trading_halt_id", "refund_per_share")),
        (tool, "JOIN_RULE", "by the resume date"),
        (tool, "REASON_DETAILS", (CASH,)),
        (tool, "REASON_DETAILS", (CASH, TPEX_CASH, LOSS)),
        # 第 3～5 點
        (tool, "WINDOW_SESSIONS", 241),
        (tool, "WINDOW_RULE", "[sessions[T - 240], sessions[T]], the bars"),
        (tool, "LATEST_RULE", "the earliest"),
        (tool, "MISSING_RULE", "a missing ratio is 0"),
        (tool, "KNOWN_RULE", "halt_start <= T"),
        (tool, "MEMBER_RULE", "any instrument"),
        (tool, "PER_THOUSAND", 100.0),
        (tool, "ORDER", "ratio low first"),
        # 第 6 點: K, N, the weights, the benchmark
        (tool, "HYPOTHESES", _swap("hold", 19)),
        (tool, "HYPOTHESES", _swap("top", 20)),
        (tool, "HYPOTHESES", _swap("window_sessions", 250)),
        (tool, "HYPOTHESES", _swap("order", "the hash only")),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n each"),
        (tool, "BENCHMARK", "the TAIEX"),
        (ex, "VERSION", 3),  # segment_window's tool
        # 第 10 點: the start and the bar exclusions
        (tool, "OTC_ANCHOR", date(2013, 1, 7)),
        (tool, "START_SESSIONS", 240),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2013, 1, 4), 240))),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # the listed parts and A1's and AR2's lists with their tools
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "ar2": "another share"}),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "counts": "the mean"}),
        (tool, "DELISTED_STATUS", "transferred"),
        (tool, "CODE_REUSE_RULE", "never"),
        (tool, "PERCENTILES", (0.25, 0.5, 0.75)),
        (r17, "VERSION", 2),
        (r17, "HYPOTHESES", {**r17.HYPOTHESES, "A1": {**r17.HYPOTHESES["A1"], "top": 19}}),
        (r18, "VERSION", 2),  # a1_names' tool
        (r28, "VERSION", 2),  # a1_list's tool
        (r33, "VERSION", 2),  # AR2's events
        (r33, "HYPOTHESES", {"AR2": {**r33.HYPOTHESES["AR2"], "hold": 59}}),
        (r33, "DECISION_TABLE", "events"),
        (r10, "VERSION", 2),  # overlap_share's tool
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
        (tool, "CUMULATIVE", 88),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        # #1343: the adjusted prices with the capital reduction stops
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "the reference ÷ the close before, on R"),
        (pr, "REDUCTION_FIELDS", (("停止買賣前收盤價格",), ("恢復買賣參考價",))),
        (pr, "REDUCTION_RULE", "the close before ÷ the reference"),
        # #1349: the par value change stops by the same parameter
        (pr, "REDUCTION_REASONS", ("capital_reduction",)),
        (pr, "REDUCTION_FIELDS", (pr.REDUCTION_FIELDS[0], pr.REDUCTION_FIELDS[1][:2])),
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


# AC-1: the values on master ca57ab11 (#1339's start), test_model_research's
# FROZEN with model_research's own (PR #1302).  forward_watch's F2, P2 and A1
# rows read round10, round15 and round17; AX1 reads round17 and round18 (A1's
# list), round28_al2 (a1_list), round33 (AR2's events) and round10 (the share).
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
    assert unfrozen(folder, FROZEN, "round37_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round17_research", "round18_research",
     "round28_al2_research", "round33_research"],
)  # fmt: skip
def test_the_tools_ax1_reads_are_the_ledgers(name):
    """AC-1: the hashes AX1 reads are the ones in the public ledger."""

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
    section = doc.split("**第三十七輪 AX1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.443 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round37_research.py" in section
    assert "本輪 1 個、累計 87 個" in section


# --- the eligible names by hand ---------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2017, 1, 2), 400)  # 2017-01-02 (Mon) .. 2018-07
T = 300  # the signal date's index


def halt(hid, iid, at, shares=800.0, detail=CASH, start=None, sessions=SESSIONS):
    """A trading_halts row resumed on session ``at`` (halt_start 5 sessions
    before unless given)."""

    resume = sessions[at]
    begin = sessions[at - 5] if start is None else start
    return tool.Halt(hid, iid, begin, resume, detail, shares)


def ctx_of(reductions, sessions=SESSIONS, statuses=None, quote=None, halts=None):
    panel = SimpleNamespace(sessions=sessions, symbols={}, index_close={})
    return SimpleNamespace(
        panel=panel, reductions=reductions, statuses=statuses or {},
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        seconds=Counter(), halts=halts or {}, decisions=[], a1_lists={},
    )  # fmt: skip


def members_of(ids):
    return [(SimpleNamespace(instrument_id=i), 0) for i in ids]


def plan(monkeypatch, reductions, members, first=T + 1, last=T + 1, a1=(None, set()),
         ar2=None, listed=True, **parts):  # fmt: skip
    """AX1 on the signal dates ``first − 1`` .. ``last − 1`` (T alone by default)."""

    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of(members))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: a1)
    monkeypatch.setattr(
        tool, "plan_ar2", lambda *a, **k: SimpleNamespace(picks=ar2 or {})
    )
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: {})
    ctx = ctx_of(reductions, **parts)
    return tool.plan_ax1(ctx, tool.HYPOTHESES["AX1"], first, last, listed=listed)


def test_the_window_is_the_240_market_sessions_before_t(monkeypatch):
    """第 3 點, 實作釋義: R = the 240th session before T is out, the 239th in;
    R = T in and bought at T+1."""

    rows = [halt(1, 1, T - 240), halt(2, 2, T - 239), halt(3, 3, T), halt(4, 4, T + 1)]
    planned = plan(monkeypatch, rows, members=[1, 2, 3, 4])
    assert sorted(planned.picks[T + 1]) == [2, 3]
    assert set(planned.picks) == {T + 1}  # bought at T+1's open
    rows = tool.window_rows(rows, [r.resume for r in rows], SESSIONS, T)
    assert [r.halt_id for r in rows] == [2, 3]
    # fewer than 240 sessions before T: the window starts at the first session
    early = [halt(5, 5, 5), halt(6, 6, 10)]
    found = tool.window_rows(early, [r.resume for r in early], SESSIONS, 20)
    assert [r.halt_id for r in found] == [5, 6]


def own_bars(skip: range) -> lib.Series:
    """A series on SESSIONS without the bars of ``skip`` (its own stop)."""

    item = lib.Series(0)
    for at, day in enumerate(SESSIONS):
        if at not in skip:
            item.position[day] = len(item.dates)
            item.dates.append(day)
            item.session.append(at)
    return item


def test_an_own_stop_does_not_lengthen_the_window(monkeypatch):
    """#1343 範圍第 4 項第 4 點 (PR #1341 review): the 240 are market sessions, not the
    instrument's own bars.  1, 2 and 3 have no bar for 100 sessions before T
    (240 own bars reach back to T − 340): R = T − 300 and T − 240 stay out,
    T − 239 in; a stop on the list's T+1 does not move the window either."""

    stopped = range(T - 150, T - 50)
    series = {i: own_bars(stopped) for i in (1, 2, 3)}
    series[4] = own_bars(range(T - 5, T + 2))
    for iid, item in series.items():
        item.instrument_id = iid
    rows = [halt(1, 1, T - 300), halt(2, 2, T - 240), halt(3, 3, T - 239),
            halt(4, 4, T - 239)]  # fmt: skip
    monkeypatch.setattr(
        lib, "universe", lambda panel, day, lots: members_of([1, 2, 3, 4])
    )
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: (None, set()))
    monkeypatch.setattr(tool, "plan_ar2", lambda *a, **k: SimpleNamespace(picks={}))
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: {})
    ctx = ctx_of(rows)
    ctx.panel.series = series
    planned = tool.plan_ax1(ctx, tool.HYPOTHESES["AX1"], T + 1, T + 1)
    assert sorted(planned.picks[T + 1]) == [3, 4]
    assert planned.days[str(SESSIONS[T].year)]["window"] == 2


def test_who_is_eligible(monkeypatch):
    """第 3、5 點: 彌補虧損 no; the terms missing no; two in the window, the
    latest decides (its NULL is not replaced by the earlier one); not in T's
    population no; 現金減資 (TPEx) yes."""

    rows = [
        halt(1, 1, T - 10, detail=LOSS),
        halt(2, 2, T - 10, shares=None),
        halt(3, 3, T - 200, shares=500.0), halt(4, 3, T - 20, shares=900.0),
        halt(5, 4, T - 200, shares=500.0), halt(6, 4, T - 20, shares=None),
        halt(7, 5, T - 10),  # not in the population
        halt(8, 6, T - 10, shares=700.0, detail=TPEX_CASH),
    ]  # fmt: skip
    planned = plan(monkeypatch, rows, members=[1, 2, 3, 4, 6])
    assert planned.picks[T + 1] == [6, 3]  # 0.3 before 0.1
    year = planned.days[str(SESSIONS[T].year)]
    # in the window (latest per instrument): 2, 3, 4, 5, 6; missing 2 and 4
    assert (year["window"], year["missing"], year["outside"], year["eligible"]) == (
        5, 2, 1, 2,
    )  # fmt: skip
    assert planned.rows[1]["resume_date"] == SESSIONS[T - 20].isoformat()
    assert planned.rows[1]["ratio"] == pytest.approx(0.1)


def test_the_order_the_ties_and_the_first_10(monkeypatch):
    """第 5 點: the ratio high first, ties by sha256(<T>:<id>), the first 10."""

    shares = {
        1: 700.0,
        2: 800.0,
        3: 800.0,
        4: 800.0,
        **{i: 900.0 for i in range(5, 13)},
    }
    rows = [halt(i, i, T - i, shares=s) for i, s in shares.items()]
    planned = plan(monkeypatch, rows, members=list(shares))
    day = SESSIONS[T]
    ties = sorted([2, 3, 4], key=lambda i: pr.tie_break(day, i))
    rest = sorted(range(5, 13), key=lambda i: pr.tie_break(day, i))
    assert planned.picks[T + 1] == [1, *ties, *rest[:6]]
    assert planned.rows[0]["eligible"] == 12 and len(planned.rows) == 10
    year = planned.days[str(day.year)]
    assert (year["eligible"], year["listed"]) == (12, 10)
    few = plan(monkeypatch, rows[:3], members=list(shares))
    assert few.picks[T + 1] == [1, *sorted([2, 3], key=lambda i: pr.tie_break(day, i))]


def test_a_day_without_a_name_keeps_the_population(monkeypatch):
    planned = plan(monkeypatch, [], members=[1, 2])
    assert planned.picks == {} and planned.population == {T + 1: [1, 2]}
    assert planned.list_days == 0 and planned.counts == {"2018": [0]}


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
    """第 6 點: each name 1/10 of T's account (1/20 of the cash), fewer than
    10 leave the rest in cash; one not bought skipped, not replaced; held 20
    sessions; the population every day, 1/n."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 40)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3]}, population={1: [1, 2, 3, 4]})
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AX1", planned, 1, 39
    )
    (only,) = mine.positions
    assert only.cost == pytest.approx(1 / 20 / 10)  # 1/N, not 1/n
    assert (only.bought, only.due, only.sold, only.how) == (1, 20, 20, "close")
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert mine.invested[0] == pytest.approx(
        only.units * 10.0 / mine.equity[0]
    )  # the rest in cash
    assert {p.instrument_id for p in population.positions} == {1, 4}  # 2 locked up
    assert population.positions[0].cost == pytest.approx(1 / 20 / 4)


def test_the_start_is_the_241st_session_from_2013_01_04():
    sessions = weekdays(date(2012, 12, 3), 600)
    first, _last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AX1"])
    assert sessions[first - 1] == weekdays(date(2013, 1, 4), 241)[-1]
    assert sessions[first - 1] == date(2013, 12, 6)


def test_nothing_before_the_start_is_bought(monkeypatch):
    sessions = weekdays(date(2012, 12, 3), 600)
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AX1"])
    rows = [halt(1, 1, first - 3, sessions=sessions)]
    planned = plan(monkeypatch, rows, members=[1], first=first, last=first + 5,
                   sessions=sessions)  # fmt: skip
    assert min(planned.picks) == first  # the start's list, bought the session after
    assert planned.signal_days == 6


# --- the listed parts by hand -----------------------------------------------------


def test_the_resumptions_by_year(monkeypatch):
    """第 7 點: by R's year, R on a signal date of the segment only."""

    rows = [halt(1, 1, T), halt(2, 2, T + 1, shares=None), halt(3, 3, T + 2),
            halt(4, 4, T + 3, detail=LOSS), halt(5, 5, T + 50)]  # fmt: skip
    planned = plan(monkeypatch, rows, members=[1, 2], first=T + 1, last=T + 4,
                   statuses={2: "delisted", 3: "delisted", 1: "transferred"})  # fmt: skip
    assert planned.years == {
        "2018": {"resumes": 3, "missing": 1, "delisted": 2, "members": 2,
                 "members_delisted": 1},
    }  # fmt: skip


def test_the_overlaps_their_denominators_and_the_days_apart(monkeypatch):
    """第 7 點, 實作釋義「重疊比例只列出」: ÷ AX1's names; a day without an
    A1 list or an AR2 name held is not in the share, counted apart."""

    rows = [halt(1, 1, T - 5, shares=600.0), halt(2, 2, T - 5)]
    ar2 = {T - 59: [1, 9], T - 60: [2]}  # bought T−59 still held on T; T−60 sold
    planned = plan(monkeypatch, rows, members=[1, 2], a1=(SESSIONS[T], {2, 7}), ar2=ar2)
    assert planned.overlap == {"A1": {"2018": [0.5]}, "AR2": {"2018": [0.5]}}
    none = plan(monkeypatch, rows, members=[1, 2])
    assert none.overlap == {"A1": {}, "AR2": {}}
    assert none.apart == {"before_a1": 1, "a1_empty": 0, "ar2_empty": 1}
    empty = plan(monkeypatch, rows, members=[1, 2], a1=(SESSIONS[T], set()))
    assert empty.apart["a1_empty"] == 1
    nothing = plan(monkeypatch, [], members=[1, 2], a1=(SESSIONS[T], {2}), ar2=ar2)
    assert nothing.apart == {"before_a1": 0, "a1_empty": 0, "ar2_empty": 0}


def test_ar2_held_on_a_session():
    picks = {5: [1], 6: [2], 66: [3]}
    assert tool.ar2_held(picks, 64, 60) == {1, 2}
    assert tool.ar2_held(picks, 65, 60) == {2}
    assert tool.ar2_held(picks, 66, 60) == {3}


def test_the_daily_counts_and_the_days_with_10_or_fewer():
    """第 7 點 (決定 7471137860 第 1 點)."""

    summary = tool.count_summary({"2015": [0, 3, 12, 20, 5, 9, 11, 10, 30, 2]})
    assert summary["2015"] == {"days": 10, "p10": 0, "p50": 9, "p90": 20,
                               "at_most_n": 0.6}  # fmt: skip
    assert summary["all"]["days"] == 10
    assert tool.count_summary({})["all"]["p50"] is None


def test_the_stop_prices_from_details_json():
    """決定 7472004318: TWSE and TPEx field names, as #1322 reads them back."""

    twse = json.dumps({"停止買賣前收盤價格": "3.40", "恢復買賣參考價": "8.50"})
    tpex = json.dumps(
        {"最後交易日之收盤價格": "19.80", "減資恢復買賣開始日參考價格": "27.72"}
    )
    assert tool.stop_prices(twse) == (3.4, 8.5)
    assert tool.stop_prices(tpex) == (19.8, 27.72)
    assert tool.stop_prices(
        json.dumps({"停止買賣前收盤價格": "3.40", "恢復買賣參考價": "-"})
    ) == (3.4, None)
    assert tool.stop_prices(None) == (None, None)
    row = tool.Halt(1, 1, date(2014, 1, 1), date(2014, 1, 13), LOSS, 400.0, 3.4, 8.5)
    assert row.fake == pytest.approx(8.5 / 3.4 - 1)
    assert (
        tool.Halt(2, 1, date(2014, 1, 1), date(2014, 1, 13), LOSS, 400.0).fake is None
    )


def test_held_through_a_stop_ax1_and_the_population(monkeypatch):
    """決定 7472004318 第 3 點: halt_start in the holding (T+1 .. the sale,
    the delay in), by year and reason; the fake return and its daily
    weight, AX1 1/(K × N), the population 1/(K × n)."""

    stop = halt(10, 1, T + 25, start=SESSIONS[T + 20], shares=500.0, detail=LOSS)
    stop = tool.Halt(
        *[
            getattr(stop, f)
            for f in (
                "halt_id",
                "instrument_id",
                "halt_start",
                "resume",
                "reason_detail",
                "new_shares",
            )
        ],
        4.0,
        8.0,
    )  # fake +100%
    late = halt(11, 2, T + 40, start=SESSIONS[T + 22], detail=CASH)  # no price: counted
    rows = [halt(1, 1, T - 5), halt(2, 2, T - 5), stop, late]
    no_bar = {(2, T + 21), (2, T + 22)}  # 2 stopped from T+21

    def quote(i, s):
        return None if (i, s) in no_bar else pr.Quote(10.0, 10.0, True)

    planned = plan(monkeypatch, rows, members=[1, 2, 3], quote=quote, last=T + 30)
    held = planned.planned_halts
    ax1, population = held["AX1"], held["population"]
    days = planned.signal_days
    assert days == 30  # T .. T+29, bought T+1 .. T+30, due 19 sessions later
    # 1 (stop from T+20): bought s in T+1 .. T+20 (s ≤ T+20 ≤ s+19)
    # 2 (stop from T+22): bought s in T+2 .. T+22 but not T+21, T+22 (no bar);
    #   s = T+2 is due T+21 (no bar) and sold T+23: the delay is in the holding
    assert ax1["years"]["2018"][LOSS] == {
        "count": 20,
        "priced": 20,
        "p50": 1.0,
        "max": 1.0,
        "left_priced": 0,  # no series in this panel: nothing read as left
        "left_nonzero": 0,
    }
    assert ax1["years"]["2018"][CASH] == {
        "count": 19,
        "priced": 0,
        "p50": None,
        "max": None,
        "left_priced": 0,
        "left_nonzero": 0,
    }
    # no series in the panel: nothing read as left, the official jump beside
    assert ax1["daily_unadjusted"] == pytest.approx(20 * 1.0 / (20 * 10) / days)
    assert ax1["daily"] == 0.0 and ax1["left_priced"] == 0
    assert population["years"] == ax1["years"]  # the same two names, every day
    assert population["daily_unadjusted"] == pytest.approx(20 * 1.0 / (20 * 3) / days)
    first = held["examples"][0]
    assert first["signal_date"] == SESSIONS[T].isoformat() and first["fake"] in (
        None,
        1.0,
    )
    lines = tool.held_lines(held)
    assert any("日均約多出" in line for line in lines)


def test_a_par_value_change_held_through_is_its_own_reason():
    """The reason column groups every par value change (#1349): TWSE's
    「變更面額」 and TPEx's 「變更面額 10→2.5 元」 as 「變更面額」, not 「其他」."""

    assert [tool.held_reason(d) for d in (CASH, TPEX_CASH, LOSS)] == [
        CASH,
        TPEX_CASH,
        LOSS,
    ]
    assert tool.held_reason("變更面額") == "變更面額"
    assert tool.held_reason("變更面額 10→2.5 元") == "變更面額"
    assert tool.held_reason("合併") == "其他" and tool.held_reason(None) == "其他"
    tally = tool.HeldTally()
    day = date(2022, 12, 1)
    for hid, detail in enumerate(("變更面額", "變更面額 10→2.5 元", LOSS, "合併")):
        stop = tool.Halt(
            hid, hid, day, day + timedelta(days=11), detail, None, 109.5, 27.38
        )
        tally.add(stop, 0.1, 0.0)
    assert {key: cell["count"] for key, cell in tally.rows.items()} == {
        ("2022", "變更面額"): 2,
        ("2022", LOSS): 1,
        ("2022", "其他"): 1,
    }


def test_halts_while_held_by_the_positions():
    sessions = weekdays(date(2018, 1, 1), 100)
    held = [pr.Position(0, 1, 1.0, 10, 29, 0.1, 10.0, 29, 1.0, "close"),
            pr.Position(0, 2, 1.0, 10, 29, 0.1, 10.0, 35, 1.0, "delayed"),
            pr.Position(0, 3, 1.0, 10, 29, 0.1, 10.0, None, None, "unsold")]  # fmt: skip
    ctx = ctx_of([], sessions, halts={2: [(sessions[25], sessions[35])],
                                      3: [(sessions[28], sessions[90])]})  # fmt: skip
    parts = tool.held_parts(ctx, held, 99)
    assert (parts["bought"], parts["halted"], parts["delayed"]) == (3, 2, 2)


def test_the_listed_stops_are_planned_only_for_coverage_only(monkeypatch):
    """#1343 範圍第 4 項第 2 點 (PR #1341 review): the held-through-a-stop listing is only in
    ``--coverage-only``; a run with returns never looks for the stops."""

    rows = [halt(1, 1, T - 5), halt(2, 1, T + 10, start=SESSIONS[T + 5])]

    def never(*args, **kwargs):
        raise AssertionError("met_stops on a run with returns")

    monkeypatch.setattr(tool, "met_stops", never)
    planned = plan(monkeypatch, rows, members=[1], last=T + 20, listed=False)
    assert planned.planned_halts == {} and planned.picks
    monkeypatch.undo()
    listed = plan(monkeypatch, rows, members=[1], last=T + 20)
    assert listed.planned_halts["AX1"]["count"] > 0


def test_the_unsold_share_by_hand(monkeypatch):
    """#1343 範圍第 4 項第 3 點 (PR #1341 review): 期末未賣的比例 = the positions unsold at the
    segment's end ÷ the positions bought.  Sessions 0..39, the list bought
    on 1 (1 and 2) and 25 (3), held 20: 1 sold on 20; 2 has no bar from 18
    (its sale delayed past the end: unsold); 3 due on 44 (after the end:
    unsold).  2 of 3."""

    sessions = weekdays(date(2018, 1, 1), 40)
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(40)}
    for s in range(18, 40):
        del prices[(2, s)]
    planned = tool.Plan(picks={1: [1, 2], 25: [3]}, population={1: [1, 2, 3]})
    monkeypatch.setattr(tool, "plan_ax1", lambda *a, **k: planned)
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 39))
    ctx = ctx_of([], sessions, quote=quote_of(prices))
    result = tool.run_portfolio(ctx, Path("unused.db"), "AX1", tool.USED)
    assert result["trade_counts"]["AX1"]["unsold"] == 2
    assert result["held"]["bought"] == 3
    assert result["unsold_share"] == pytest.approx(2 / 3)


def series_of(iid: int, scale: dict[int, float], sessions=SESSIONS) -> lib.Series:
    """A series with a bar on each session of ``scale`` (index: scale)."""

    item = lib.Series(iid)
    for at in sorted(scale):
        item.position[sessions[at]] = len(item.dates)
        item.dates.append(sessions[at])
        item.session.append(at)
        item.scale.append(scale[at])
    return item


def test_what_a_stop_leaves_in_the_panel():
    """#1343: the jump a stop leaves in the adjusted prices, reference ×
    scale after ÷ (close before × scale before) − 1; 0 with the factor, the
    official jump without it; None with its reason when it cannot be read."""

    before, after = range(0, 10), range(15, 30)
    adjusted = series_of(1, {**{a: 2.0 for a in before}, **{a: 1.0 for a in after}})
    plain = series_of(2, {a: 1.0 for a in (*before, *after)})
    gone = series_of(3, {a: 1.0 for a in before})  # no bar from R
    panel = SimpleNamespace(sessions=SESSIONS, series={1: adjusted, 2: plain, 3: gone})
    start, resume = SESSIONS[10], SESSIONS[15]

    def stop(iid, pre=4.0, reference=8.0):
        return tool.Halt(iid, iid, start, resume, LOSS, 500.0, pre, reference)

    assert tool.left_in_panel(panel, stop(1)) == (pytest.approx(0.0, abs=1e-12), None)
    assert tool.left_in_panel(panel, stop(2)) == (pytest.approx(1.0), "no_factor")
    assert tool.left_in_panel(panel, stop(2, reference=None)) == (None, "no_reference")
    assert tool.left_in_panel(panel, stop(3)) == (None, "no_bar_after")
    assert tool.left_in_panel(panel, stop(9)) == (None, "no_bar_before")
    early = tool.Halt(1, 1, SESSIONS[0], SESSIONS[5], LOSS, 500.0, 4.0, 8.0)
    assert tool.left_in_panel(panel, early) == (None, "no_bar_before")


def test_held_through_a_stop_lists_what_is_left(monkeypatch):
    """#1343: AX1 held through an adjusted stop (+100% official, 0 left) and
    an unadjusted one (+50% left): the daily impact is the one left, the
    unadjusted one beside it; the rows left are listed with their reason.
    Signal dates T .. T+29; both stopped T+20 .. T+24, so each is held
    through its stop when bought on T+1 .. T+19: 19 positions each."""

    first = halt(10, 1, T + 25, start=SESSIONS[T + 20], shares=500.0, detail=LOSS)
    second = halt(11, 2, T + 25, start=SESSIONS[T + 20], detail=CASH)
    rows = [halt(1, 1, T - 5), halt(2, 2, T - 5),
            tool.Halt(10, 1, first.halt_start, first.resume, LOSS, 500.0, 4.0, 8.0),
            tool.Halt(11, 2, second.halt_start, second.resume, CASH, 800.0, 10.0, 15.0)]  # fmt: skip
    bars = [*range(0, T + 20), *range(T + 25, 400)]
    series = {
        1: series_of(1, {a: (2.0 if a < T + 20 else 1.0) for a in bars}),
        2: series_of(2, {a: 1.0 for a in bars}),
    }
    no_bar = {(i, s) for i in (1, 2) for s in range(T + 20, T + 25)}

    def quote(i, s):
        return None if (i, s) in no_bar else pr.Quote(10.0, 10.0, True)

    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of([1, 2]))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: (None, set()))
    monkeypatch.setattr(tool, "plan_ar2", lambda *a, **k: SimpleNamespace(picks={}))
    monkeypatch.setattr(tool, "code_reuse_ranges", lambda: {})
    ctx = ctx_of(rows, quote=quote)
    ctx.panel.series = series
    planned = tool.plan_ax1(ctx, tool.HYPOTHESES["AX1"], T + 1, T + 30)
    held = planned.planned_halts
    ax1 = held["AX1"]
    days = planned.signal_days
    assert days == 30
    assert (ax1["count"], ax1["left_priced"], ax1["left_nonzero"]) == (38, 38, 19)
    assert ax1["daily"] == pytest.approx(19 * 0.5 / (20 * 10) / days)
    assert ax1["daily_unadjusted"] == pytest.approx(19 * (1.0 + 0.5) / (20 * 10) / days)
    assert ax1["left_max"] == pytest.approx(0.5)
    (left,) = held["left"]
    assert (left["halt_id"], left["why"]) == (11, "no_factor")
    assert left["left"] == pytest.approx(0.5) and left["fake"] == pytest.approx(0.5)
    assert sorted({round(e["left"], 9) for e in held["examples"]}) == [0.0, 0.5]
    lines = "\n".join(tool.held_lines(held))
    assert "還原後殘留" in lines and "不還原時" in lines


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.440, "前瞻觀察"), (3.442, "前瞻觀察"),
     (3.443, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_443(t, verdict):
    assert judged("validation", t) == verdict


def test_the_exploration_passes_from_2():
    assert judged("exploration", 2.0) == "探索通過"
    assert judged("exploration", 1.99) == "沒有通過（探索段）"


# --- the synthetic copy ---------------------------------------------------------

N_SESSIONS = 700
STOCKS = range(1, 25)
DELISTED = {25: 450, 27: 570}  # the last bar's index, one in each segment
TRANSFERRED = 26
INDEX_ID = 90
SHARES = (900.0, 800.0, 750.0, 950.0, None, 600.0)


def trading_days() -> list[date]:
    return weekdays(date(2016, 1, 4), N_SESSIONS)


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


def halt_rows(days: list[date]) -> list[tuple]:
    """A reduction every 9th session from session 20: mostly cash refunds,
    a 彌補虧損 now and then, a missing ratio."""

    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    out = []
    for n, t in enumerate(range(20, N_SESSIONS, 9)):
        iid = ids[n % len(ids)]
        detail = LOSS if n % 5 == 4 else (CASH if iid % 2 else TPEX_CASH)
        out.append((n + 1, iid, days[t - 5], days[t], detail, SHARES[n % len(SHARES)]))
    return out


def decision_rows(days: list[date]) -> list[dict]:
    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    out = [
        (ids[n % len(ids)], days[t]) for n, t in enumerate(range(30, N_SESSIONS, 10))
    ]
    return [
        {"instrument_id": iid, "symbol": f"S{iid}", "announced_date": day.isoformat(),
         "announced_time": "17:30:00", "serial_number": k, "kind": "capital_reduction_cash",
         "title": "t", "market_kind_at_query": "sii", "query_date": day.isoformat(),
         "raw_payload_id": 1, "source": "mops_t05st02", "rule_version": "board_decision_v1"}
        for k, (iid, day) in enumerate(out)
    ]  # fmt: skip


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
        rows = decision_rows(days)
        columns = list(rows[0])
        db.execute(
            text(
                f"insert into corporate_decisions ({', '.join(columns)}) values "
                f"({', '.join(':' + c for c in columns)})"
            ),
            rows,
        )
        for hid, iid, start, resume, detail, shares in halt_rows(days):
            db.execute(
                text(
                    "insert into trading_halts (id, instrument_id, exchange, halt_start, "
                    "resume_date, reason, reason_detail, source, endpoint, data_as_of, "
                    "collected_at, raw_payload_id, details_json) values (:id, :iid, "
                    "'TWSE', :start, :resume, 'capital_reduction', :detail, 'test', "
                    "'test', :start, '2026-12-07 00:00:00', 1, '{}')"
                ),
                {"id": hid, "iid": iid, "start": start.isoformat(),
                 "resume": resume.isoformat(), "detail": detail},
            )  # fmt: skip
            db.execute(
                text(
                    "insert into capital_reduction_terms (trading_halt_id, source, "
                    "listed, new_shares_per_thousand, endpoint, data_as_of, "
                    "collected_at, raw_payload_id, details_json) values (:id, 'test', "
                    "1, :shares, 'test', 'x', '2026-12-07 00:00:00', 1, '{}')"
                ),
                {"id": hid, "shares": shares},
            )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round37") / "stock.db")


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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AX1") -> int:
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
    data["hypotheses"]["AX1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round37_research", "1339", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (37, 1, 87)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.443)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AX1"]
    assert row["engine"] == "portfolio" and row["held"]["bought"] > 0
    assert row["overlap"]["A1"]["days"] >= 0 and row["overlap"]["AR2"]["days"] > 0
    assert row["at_most_n"] is not None
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 87 個" in text_ and "驗證段 t ≥ 3.443" in text_
    for key in ("summary_only", "AX1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AX1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AX1", "round37_research", 37, "exploration", 3)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AX1" / file).is_file(), file
    summary = (out / "AX1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["AX1_survivor"]
    assert tool.DEGENERATE["AX1"] in summary and tool.LIMITS["AX1"] in summary
    for key in ("years", "counts", "AX1_A1", "AX1_AR2", "halts", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "AX1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS)
    assert len(picks) > 1
    tables = read_json(out / "AX1" / "tables.json")
    assert tables["flagged"] == {"null": 0, "code_reuse": 0}
    assert sum(y.get("resumes", 0) for y in tables["years"].values()) > 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AX1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


@pytest.mark.parametrize("table", ["capital_reduction_terms", "corporate_decisions"])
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


def test_the_validation_runs_once_with_3_443(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AX1", "round37_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.443
    assert validation["read_until"] == trading_days()[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.443（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["AX1"]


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
    row = body["hypotheses"]["AX1"]
    assert row["flagged"] == {"null": 0, "code_reuse": 0}
    assert set(row["seconds"]) >= {"plan", "names", "reductions", "ar2", "a1_list"}
    assert set(body["load_seconds_parts"]) == {"panel", "decisions", "a1", "reductions"}
    assert body["tables"] == {
        "trading_halts": True, "capital_reduction_terms": True,
        "corporate_decisions": True,
    }  # fmt: skip
    assert set(row["counts"]) >= {"2017", "all"}
    # the same lists as the exploration's
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    tables = read_json(explored_out / "AX1" / "tables.json")
    assert row["days"] == tables["days"] and row["years"] == tables["years"]
    assert row["counts"] == tables["counts"] and row["overlap"] == tables["overlap"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert tool.DEGENERATE["AX1"] in md


def test_coverage_only_runs_without_the_terms_table(copied, tmp_path):
    con = sqlite3.connect(copied)
    con.execute("drop table capital_reduction_terms")
    con.commit()
    con.close()
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    assert body["tables"]["capital_reduction_terms"] is False
    assert all(
        row.get("eligible", 0) == 0
        for row in body["hypotheses"]["AX1"]["days"].values()
    )
    assert "`capital_reduction_terms` 沒有" in (out / "coverage.md").read_text(
        encoding="utf-8"
    )


def test_the_panel_is_adjusted_for_the_stops(copied, tmp_path):
    """#1343: ``load`` reads the panel with ``capital_reduction=True`` (the
    reference ÷ the close before, on the bars before halt_start) and puts
    ``load_market`` back; ``--coverage-only`` lists the rows without a
    factor (the fixture's details_json is empty but for row 1)."""

    days = trading_days()
    pre = path(1)[14][3]  # row 1: instrument 1, halt_start days[15], R days[20]
    con = sqlite3.connect(copied)
    con.execute(
        "update trading_halts set details_json = ? where id = 1",
        (
            json.dumps(
                {"停止買賣前收盤價格": f"{pre:.2f}", "恢復買賣參考價": f"{2 * pre:.2f}"}
            ),
        ),
    )
    con.commit()
    con.close()
    original = pr.load_market
    ctx = one_process(
        lambda: tool.load(copied, tool.LOAD_FROM, days[479], tmp_path / "raw")
    )
    assert ex.pr.load_market is original
    item = ctx.panel.series[1]
    assert item.scale[item.position[days[14]]] == pytest.approx(2.0)
    assert item.scale[item.position[days[15]]] == 1.0
    applied = [row for row in ctx.market.reductions if row.factor is not None]
    assert [row.halt_id for row in applied] == [1]
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only", hypotheses=None) == 0
    body = read_json(out / "coverage.json")
    resumed = [row for row in halt_rows(days) if row[3] <= days[479]]
    assert body["reductions"]["applied"] == 1
    assert len(body["reductions"]["skipped"]) == len(resumed) - 1
    assert body["reductions"]["skipped"][0]["why"] == "no_reference"
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "還原的減資停止買賣" in md and "沒有給因子的列" in md


def test_a_run_with_returns_never_lists_the_stops(copied, tmp_path, monkeypatch):
    """#1343 範圍第 4 項第 2 點 (PR #1341 review), on the copy: the exploration runs without
    ``met_stops``."""

    def never(*args, **kwargs):
        raise AssertionError("met_stops on a run with returns")

    monkeypatch.setattr(tool, "met_stops", never)
    assert explore(copied, tmp_path / "exploration") == 0


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AX1"])  # fmt: skip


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
