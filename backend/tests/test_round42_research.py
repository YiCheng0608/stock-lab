"""tools/research/round42_research.py: the registered BC1 (#1401).

The registered numbers (N, K, start, window, thresholds) are asserted as
written in docs/spec/evidence.md 第四十二輪：BC1.  The event day, the events,
the division rule, the 365-day window and the account are checked on
hand-made rows (made-up subjects and numbers, the expected ones worked out in
the test); the gate ("each once") and the reports run on a synthetic copy on
a compressed calendar (``compressed``): the segments and the floors are moved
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
from worker import management_changes as mc

ROOT = Path(__file__).resolve().parents[1].parent
URL = "https://github.com/YiCheng0608/stock-lab/issues/1401#issuecomment-1"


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
r34 = _tool("round34_research")
r37 = _tool("round37_research")
tool = _tool("round42_research")
NAMES = ("BC1",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", "model_research",
              *(f"round{n}_research" for n in (*range(4, 27), 29, 30, *range(32, 35),
                                                37, 39, 40, 41)),
              "round28_al1_research", "round28_al2_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    bc1 = h["BC1"]
    assert bc1["engine"] == "portfolio" and bc1["rule"] == "event_list"
    assert (bc1["top"], bc1["hold"], bc1["window_days"]) == (20, 60, 365)
    assert bc1["start"] == ("session", date(2007, 12, 3), 20)
    assert bc1["short"] == "cash, not filled" and bc1["weight"] == "1/n"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        2,  # 2: an account without cash does not buy (#1411)
        42,
        1,
        91,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.455
    assert round(ex.validation_min_t(91), 3) == 3.455
    assert tool.SEGMENTS == ex.SEGMENTS == r14.SEGMENTS
    assert tool.SEGMENTS["exploration"][1] == date(2019, 12, 31)
    assert tool.SEGMENTS["validation"] == (date(2020, 1, 2), date(2024, 9, 27))
    assert tool.SEGMENTS["used"] == (date(2024, 9, 30), date(2026, 11, 13))
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "27f964c6" and tool.DESIGN == "1401"
    assert tool.DECISION.endswith("issues/1396#issuecomment-7516480069")
    assert (tool.CHANGE_TABLE, tool.RULE_VERSION) == (
        "management_changes",
        "management_change_v2",
    )
    assert tool.RULE_VERSION == mc.RULE_VERSION
    assert tool.FIELDS == ("instrument_id", "announced_date", "announced_time", "role",
                           "change_hint", "amendment", "title", "rule_version")  # fmt: skip
    assert tool.ROLES == ("總經理", "執行長")
    assert set(tool.ROLES) <= set(mc.ROLES)
    assert tool.DIVISION_WORDS == ("事業部", "事業群", "事業處", "事業本部", "事業單位",
                                   "營運中心", "分公司", "區")  # fmt: skip
    assert tool.LEAVE_WORDS == ("辭任", "辭職", "請辭", "解任", "退休", "離職", "卸任")
    assert (tool.MIN_FILL_DAYS, tool.WINDOW_DAYS, tool.NEAR_DAYS) == (60, 365, 90)
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert tool.REGISTERED == {
        "exploration": (2008, 2019, 2533),
        "validation": (2020, 2024, 1291),
    }
    assert tool.CAPITAL_REDUCTION is True
    assert "both markets in one list" in tool.ORDER
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "d itself not in it" in tool.WINDOW_RULE
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.fill_days is r14.fill_days
    assert tool._fillable is r33._fillable
    assert tool.no_news_20 is r34.no_news_20
    assert tool.code_reuse_ranges is r34.code_reuse_ranges
    assert tool.reused is r34.reused
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate_with_cash" in tool.engines.__code__.co_names
    assert "simulate" in tool.simulate_with_cash.__code__.co_names


def test_the_officers_are_found_as_the_classifier_finds_them():
    """實作釋義「事業部類的比對」: 同分類程式 (the same names, longest first,
    and the same ACTING words)."""

    assert tool._names().pattern == mc._NAMES.pattern
    for title in (
        "本公司代理總經理異動",
        "本公司副總經理及總經理異動",
        "總經理室主任異動",
    ):
        text_ = mc.normalised(title)
        mine = tool.role_places(title, "總經理")
        theirs = [m.start for m in mc._mentions(text_) if "總經理" in m.roles]
        assert mine == theirs, title


def _swap(key: str, value):
    return {"BC1": {**tool.HYPOTHESES["BC1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1401 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.452),
        # 第 3～4 點: the table, rule version and fields, the time a row is
        # known, T, the event
        (tool, "CHANGE_TABLE", "events"),
        (tool, "RULE_VERSION", "management_change_v1"),
        (tool, "FIELDS", tool.FIELDS[:-1]),
        (tool, "ROLES", ("總經理",)),
        (tool, "EVENT_DAY_RULE", "T = d when d is a session"),
        (tool, "KNOWN_RULE", "announced_date <= T"),
        (tool, "EVENT_RULE", "amendments too"),
        # the division rule and the classifier's names
        (tool, "DIVISION_WORDS", tool.DIVISION_WORDS[:-1]),
        (tool, "DIVISION_RULE", "any place"),
        (mc, "NOT_ROLES", mc.NOT_ROLES[1:]),
        (mc, "ACTING", ("代理",)),
        (mc, "ROLES", mc.ROLES[:-1]),
        (mc, "JOINT_ROLES", {}),
        (mc, "_SPACE", re.compile(r"[ \t]+")),
        # the 365-day rule, one event per instrument and T, the population
        (tool, "WINDOW_DAYS", 366),
        (tool, "WINDOW_RULE", "[d - 365, d]"),
        (tool, "SAME_T_RULE", "each row"),
        (tool, "MEMBER_RULE", "any instrument"),
        # 第 2 點: K, N, the weights, the benchmark, the floor
        (tool, "HYPOTHESES", _swap("hold", 59)),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("window_days", 366)),
        (tool, "ORDER", "by the code"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/20 each"),
        (tool, "BENCHMARK", "the whole population every day"),
        (tool, "MIN_FILL_DAYS", 59),
        (tool, "FILL_RULE", "a signal date with a list"),
        # 第四十二輪實作釋義 (#1411): an account without cash does not buy
        (tool, "NO_CASH_RULE", "a buy of cost 0 counts"),
        (tool, "NO_CASH_COST", 0.0),
        (r14, "VERSION", 2),  # K1's account (segment_window, fill_days)
        (r14, "WEIGHT", "another weight"),  # in round14's own hash
        (r33, "VERSION", 2),  # AR2's account (_fillable)
        (ex, "VERSION", 3),  # the population, the loading, explore_judge
        # 第 6、7 點: the start, the segments, the bar exclusions
        (tool, "OTC_ANCHOR", date(2007, 12, 4)),
        (tool, "START_SESSIONS", 21),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2007, 12, 3), 21))),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENTS", {**tool.SEGMENTS, "used": (date(2024, 10, 1), date(2026, 11, 13))}),
        (r14, "SEGMENTS", {**r14.SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "SEGMENT_RULE", "the round's own"),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # 第 9 點: the listed parts, AU1's no_news_20 with its tool
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "au1": "another check"}),
        (tool, "NEAR_DAYS", 60),
        (tool, "LEAVE_WORDS", tool.LEAVE_WORDS[:-1]),
        (tool, "SAME_DAY_ROLES", {"finance": ("財務主管",)}),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "CODE_REUSE_RULE", "never"),
        (tool, "REGISTERED", {**tool.REGISTERED, "validation": (2020, 2024, 1290)}),
        (tool, "REGISTRATION_LAST", date(2024, 9, 27)),
        (tool, "REGISTERED_SHARE", 0.2),
        (r34, "VERSION", 2),  # AU1's no_news_20, the code reuse
        (r34, "HYPOTHESES", {**r34.HYPOTHESES, "AU1": {**r34.HYPOTHESES["AU1"], "top": 19}}),
        (r34, "NEWS_SESSIONS", 21),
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
        (tool, "CUMULATIVE", 92),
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


# AC-1: the values on master 82ec00f7 (#1401's start): test_round41_research's
# FROZEN with round41_research's own.  forward_watch's F2, P2 and A1 rows read
# round10, round15 and round17; BC1 reads round14 (K1's account), round33
# (_fillable), round34 (AU1's no_news_20, the code reuse), round37
# (reduction_summary) and explore_research (the loading, the population).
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
    assert unfrozen(folder, FROZEN, "round42_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["explore_research", "round14_research", "round33_research", "round34_research"],
)
def test_the_tools_bc1_reads_are_the_ledgers(name):
    """AC-1: the hashes BC1 reads are the ones in the public ledger."""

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
    section = doc.split("**第四十二輪 BC1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.455 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round42_research.py" in section
    assert "本輪 1 個、累計 91 個" in section


# --- the events by hand -----------------------------------------------------------


def weekdays(first: date, count: int, skip=()) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5 and day not in skip:
            out.append(day)
        day += timedelta(days=1)
    return out


HOLIDAY = date(2018, 2, 28)  # a Wednesday the market is shut
SESSIONS = weekdays(date(2017, 1, 2), 400, skip={HOLIDAY})  # 2017-01-02 (Mon) ..
MON = date(2018, 3, 5)
FRI, SAT, SUN = (
    MON - timedelta(days=3),
    MON - timedelta(days=2),
    MON - timedelta(days=1),
)


def row(iid, day, role="總經理", title=None, at="17:30:00", amendment=False, hint=None):
    return tool.Change(
        iid, day, at, role, hint, amendment, title or f"本公司{role}異動"
    )


def events_of(rows, sessions=SESSIONS):
    out = tool.ceo_events(rows, sessions)
    return {
        (sessions[at], iid): [r.day for r in event.rows]
        for at, on in out.by_at.items()
        for iid, event in on.items()
    }, Counter(fate.fate for fate in out.fates)


def after(day: date) -> date:
    """The first session after ``day`` (a session or not)."""

    return SESSIONS[tool.event_index(SESSIONS, day)]


def test_t_is_the_first_session_after_d():
    """第 3 點 (方案 A): d a session (before, during or after the session): T
    is the next session; d a Saturday, a Sunday or a holiday: the first
    session after it; a row announced on T is T's next session's."""

    tue = MON + timedelta(days=1)
    rows = [row(1, MON, at="17:30:00"), row(2, MON, at="08:10:00"),
            row(3, MON, at="10:30:00"), row(4, SAT), row(5, SUN), row(6, HOLIDAY),
            row(7, tue)]  # fmt: skip
    found, fates = events_of(rows)
    assert set(found) == {(tue, 1), (tue, 2), (tue, 3), (MON, 4), (MON, 5),
                          (date(2018, 3, 1), 6), (after(tue), 7)}  # fmt: skip
    assert fates == {"event": 7}
    # T is never d: no row of T is used on T (announced_date < T)
    for (t, _iid), days in found.items():
        assert all(d < t for d in days)
    assert tool.event_index(SESSIONS, SESSIONS[-1]) is None


def test_t_counts_the_market_sessions_not_the_stocks_bars(monkeypatch):
    """實作釋義: T is the market's next session even when the stock has no
    bar (suspended) that day; it is then not in T's population and not put
    off to its next bar."""

    tue = MON + timedelta(days=1)
    planned = plan(monkeypatch, [row(1, MON)], members=[], members_on={after(tue): [1]})
    assert planned.picks == {} and planned.coverage["2018"]["outside"] == 1
    assert planned.event_days == 0


def test_the_event_rows():
    """第 4 點: an amendment, another role (財務主管) and a NULL instrument are
    no event; 執行長 is."""

    rows = [row(1, MON, amendment=True), row(2, MON, role="財務主管"),
            row(None, MON), row(3, MON, role="執行長")]  # fmt: skip
    found, fates = events_of(rows)
    assert set(found) == {(after(MON), 3)}
    assert fates == {"event": 1, "null": 1}  # 財務主管 and the amendment unread


def test_only_rule_version_v2_is_read(tmp_path):
    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table management_changes (instrument_id int, announced_date text, "
        "announced_time text, role text, change_hint text, amendment int, title text, "
        "rule_version text)"
    )
    con.executemany(
        "insert into management_changes values (?, ?, '17:30:00', '總經理', NULL, 0, "
        "'本公司總經理異動', ?)",
        [(1, "2018-03-05", "management_change_v2"), (2, "2018-03-05", "management_change_v1"),
         (3, "2018-03-06", "management_change_v2")],
    )  # fmt: skip
    con.commit()
    con.close()
    assert [r.instrument_id for r in tool.load_changes(db, date(2018, 3, 5))] == [1]
    assert [r.instrument_id for r in tool.load_changes(db, date(2018, 3, 6))] == [1, 3]


@pytest.mark.parametrize(
    "title, role, expected",
    [
        ("本公司事業部總經理異動", "總經理", True),
        ("本公司大中華區總經理異動", "總經理", True),
        ("本公司營運中心執行長異動", "執行長", True),
        # 同一則還有公司層級的總經理: 照算
        ("本公司總經理及事業群總經理異動", "總經理", False),
        # 副總經理 (NOT_ROLES) is not 總經理: the company's 總經理 is left
        ("本公司事業部副總經理及總經理異動", "總經理", False),
        # 代理總經理 (ACTING) is skipped: only the division's is left
        ("本公司代理總經理及事業部總經理異動", "總經理", True),
        ("本公司總經理異動", "總經理", False),
        # no place left (副總經理 only): not of a division, counted apart
        ("本公司事業部副總經理異動", "總經理", None),
    ],
)
def test_the_division_rule(title, role, expected):
    assert tool.division(row(1, MON, role=role, title=title)) is expected


def test_each_row_of_a_subject_on_its_own():
    """實作釋義: the 總經理 row of 「事業部總經理及執行長」 is of a division, its
    執行長 row is not."""

    title = "本公司事業部總經理及執行長異動"
    rows = [row(1, MON, title=title), row(1, MON, role="執行長", title=title)]
    found, fates = events_of(rows)
    assert found == {(after(MON), 1): [MON]}
    assert fates == {"division": 1, "event": 1}


def test_the_365_day_window_excludes_d():
    """第 4 點: an earlier qualifying row at d − 365 blocks, at d − 366 does not."""

    found, fates = events_of([row(1, MON - timedelta(days=365)), row(1, MON)])
    assert (after(MON), 1) not in found and fates["window"] == 1
    found, _ = events_of([row(1, MON - timedelta(days=366)), row(1, MON)])
    assert (after(MON), 1) in found


def test_a_removed_qualifying_row_still_blocks():
    """實作釋義「365 日規則看的是符合列」: the row 200 days before is removed
    by the one 400 days before, and still blocks MON."""

    rows = [row(1, MON - timedelta(days=400)), row(1, MON - timedelta(days=200)),
            row(1, MON)]  # fmt: skip
    found, fates = events_of(rows)
    assert fates == {"event": 1, "window": 2}
    assert list(found) == [(after(MON - timedelta(days=400)), 1)]


def test_division_rows_and_amendments_do_not_block():
    rows = [row(1, MON - timedelta(days=100), title="本公司事業部總經理異動"),
            row(1, MON - timedelta(days=50), amendment=True), row(1, MON)]  # fmt: skip
    found, fates = events_of(rows)
    assert list(found) == [(after(MON), 1)]
    assert fates == {"division": 1, "event": 1}


def test_one_event_per_instrument_and_t():
    """實作釋義 (a) two subjects of one d are one event; (b) Friday after the
    close and Saturday roll to the same T: Saturday's row is in Friday's
    window."""

    rows = [row(1, MON, at="14:00:00"), row(1, MON, role="執行長", at="17:00:00"),
            row(2, FRI, at="17:30:00"), row(2, SAT)]  # fmt: skip
    found, fates = events_of(rows)
    assert found == {(after(MON), 1): [MON, MON], (MON, 2): [FRI]}
    assert fates == {"event": 2, "same_t": 1, "window": 1}


def test_the_near_rows_of_the_365_day_rule():
    """第 9 點: of the rows removed by the 365-day rule, those whose latest
    qualifying row is fewer than 90 calendar days before."""

    rows = [row(1, MON - timedelta(days=300)), row(1, MON - timedelta(days=211)),
            row(1, MON - timedelta(days=120))]  # fmt: skip
    out = tool.ceo_events(rows, SESSIONS)
    assert [(f.fate, f.near) for f in out.fates] == [
        ("event", False), ("window", True), ("window", False),  # 89 and 91 days
    ]  # fmt: skip


def ctx_of(changes, sessions=SESSIONS, statuses=None, quote=None, symbols=None,
           news=None):  # fmt: skip
    panel = SimpleNamespace(sessions=sessions, symbols=symbols or {}, index_close={})
    return SimpleNamespace(
        panel=panel, changes=changes, statuses=statuses or {},
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        seconds=Counter(), news=news if news is not None else {}, base=None,
    )  # fmt: skip


def members_of(ids):
    return [(SimpleNamespace(instrument_id=i), 0) for i in ids]


def plan(monkeypatch, changes, members, members_on=None, first=1, last=None, **parts):
    members_on = members_on or {}
    monkeypatch.setattr(
        lib,
        "universe",
        lambda panel, day, lots: members_of(members_on.get(day, members)),
    )
    ctx = ctx_of(changes, **parts)
    sessions = ctx.panel.sessions
    return tool.plan_bc1(
        ctx,
        tool.HYPOTHESES["BC1"],
        first,
        last if last is not None else len(sessions) - 1,
    )


def test_only_members_are_listed_at_most_20_by_the_hash(monkeypatch):
    rows = [row(i, MON) for i in range(1, 26)]
    planned = plan(monkeypatch, rows, members=range(2, 25))  # 1 and 25 outside
    at = SESSIONS.index(after(MON))
    by_hash = sorted(range(2, 25), key=lambda i: pr.tie_break(after(MON), i))
    assert planned.picks == {at + 1: by_hash[:20]}
    assert planned.population[at + 1] == list(range(2, 25))
    year = planned.coverage["2018"]
    assert (year["rows"], year["events"], year["outside"], year["members"],
            year["capped"], year["listed"], year["filled"], year["fill_days"]) == (
        25, 25, 2, 23, 3, 20, 20, 1)  # fmt: skip
    assert planned.rows[0]["events"] == 23 and planned.rows[0]["rank"] == 1


def test_a_day_without_an_event_has_no_list_nor_population(monkeypatch):
    planned = plan(monkeypatch, [row(1, MON)], members=[1, 2])
    assert (
        list(planned.picks)
        == list(planned.population)
        == [SESSIONS.index(after(MON)) + 1]
    )


def test_the_validations_first_events_read_2019(monkeypatch):
    """實作釋義「段的邊界」: the validation's first signal date is the session
    before 2020-01-02, and the 365-day rule reads 2019's rows."""

    days = weekdays(date(2019, 11, 1), 60, skip={date(2020, 1, 1)})
    first, last = tool.segment_window(days, "validation", tool.HYPOTHESES["BC1"])
    assert days[first - 1] == date(2019, 12, 31) and days[first] == date(2020, 1, 2)
    rows = [row(1, date(2019, 3, 1)), row(1, date(2019, 12, 30)),  # blocked by March
            row(2, date(2019, 12, 30))]  # fmt: skip
    planned = plan(monkeypatch, rows, members=[1, 2], first=first, last=last,
                   sessions=days)  # fmt: skip
    assert planned.picks == {first: [2]}
    assert planned.coverage["2019"]["window"] == 1


def test_the_start_is_the_20th_session_from_2007_12_03(monkeypatch):
    sessions = weekdays(date(2007, 11, 1), 400)
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["BC1"])
    assert sessions[first - 1] == date(2007, 12, 28)
    assert sessions[first - 1] == weekdays(date(2007, 12, 3), 20)[-1]
    # a row of 12-26 has T 12-27, before the start: not bought; 12-27's T is
    # the start
    rows = [row(1, date(2007, 12, 26)), row(2, date(2007, 12, 27))]
    planned = plan(monkeypatch, rows, members=[1, 2], first=first, last=last,
                   sessions=sessions)  # fmt: skip
    assert planned.picks == {first: [2]}


def test_the_listed_parts_by_hand(monkeypatch):
    """第 9 點: the same day's other officers, a leave word, the delisted and
    transferred, the code reuse."""

    rows = [row(1, MON, hint="辭任、新任"), row(1, MON, role="財務主管"),
            row(2, MON, hint="新任"), row(2, MON, role="稽核主管"),
            row(2, MON, role="董事長", amendment=True),  # an amendment: not counted
            row(3, MON), row(3, MON + timedelta(days=1), role="董事長")]  # fmt: skip
    planned = plan(monkeypatch, rows, members=[1, 2, 3],
                   statuses={1: "delisted", 2: "transferred", 3: "active"})  # fmt: skip
    assert dict(planned.same_day) == {"finance": 1, "audit": 1, "chairman": 0,
                                      "leave": 1, "events": 3}  # fmt: skip
    assert planned.coverage["2018"]["delisted"] == 2
    assert planned.flagged == {"null": 0, "code_reuse": 0}


def test_the_au1_check(monkeypatch):
    """第 9 點: AU1's no_news_20 on the signal dates whose window holds d; the
    MOPS list without the event's own announcement shows up."""

    at = SESSIONS.index(MON)  # d = MON, T = MON's next session (at + 1)
    news = {1: [MON], 2: []}  # 2's announcement is not in the MOPS list
    planned = plan(monkeypatch, [row(1, MON), row(2, MON)], members=[1, 2], news=news)
    # from T (at + 1) while sessions[s − 20] < MON: s − 20 < at, s ≤ at + 19
    checked = (at + 19) - (at + 1) + 1
    assert planned.au1 == {"checked": 2 * checked, "no_news": checked, "events": 1}
    assert tool.au1_line(planned.au1).endswith("涉及 1 件事件。")


def test_again_while_held():
    """第 9 點: another 總經理／執行長 row (amendments and divisions too) from
    the buy session to the sale session."""

    sessions = weekdays(date(2018, 1, 1), 100)
    held = [pr.Position(0, 1, 1.0, 10, 69, 0.1, 10.0, 69, 1.0, "close"),
            pr.Position(0, 2, 1.0, 10, 69, 0.1, 10.0, 69, 1.0, "close"),
            pr.Position(0, 3, 1.0, 10, 69, 0.1, 10.0, None, None, "unsold"),
            pr.Position(0, 4, 1.0, 10, 69, 0.1, 10.0, 69, 1.0, "close")]  # fmt: skip
    changes = [row(1, sessions[69], amendment=True),
               row(2, sessions[30], title="本公司事業部總經理異動"),
               row(3, sessions[95], role="執行長"),
               row(4, sessions[70]), row(4, sessions[40], role="財務主管")]  # fmt: skip
    ctx = ctx_of(changes, sessions)
    assert tool.again_parts(ctx, held, 99) == {"bought": 4, "again": 3}


def test_the_held_estimate():
    """--coverage-only: each fill held 60 sessions from its buy session."""

    held = tool.held_estimate({1: 2, 50: 1}, 1, 100, 60)
    # sessions 1..49: 2, 50..60: 3, 61..100: 1 (session 109 beyond)
    assert held["days"] == 100 and held["max"] == 3
    assert held["mean"] == pytest.approx((49 * 2 + 11 * 3 + 40 * 1) / 100)


def test_the_registration_counts(tmp_path):
    """第 7 點's counts: (instrument, d) pairs, the 365-day rule without and
    with the division rule, rows only."""

    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table management_changes (instrument_id int, announced_date text, "
        "announced_time text, role text, change_hint text, amendment int, title text, "
        "rule_version text)"
    )
    rows = [
        (1, "2008-03-03", "總經理", 0, "本公司總經理異動"),
        (1, "2008-03-03", "執行長", 0, "本公司執行長異動"),  # the same pair
        (1, "2008-09-01", "總經理", 0, "本公司總經理異動"),  # in the window
        (2, "2008-03-03", "總經理", 0, "本公司事業部總經理異動"),  # a division
        (2, "2008-06-02", "總經理", 0, "本公司總經理異動"),  # counted only with it
        (3, "2020-05-04", "總經理", 1, "補充本公司總經理異動"),  # an amendment
        (3, "2020-05-05", "財務主管", 0, "本公司財務主管異動"),  # another role
        (4, "2024-12-31", "執行長", 0, "本公司執行長異動"),
        (5, "2025-01-02", "執行長", 0, "本公司執行長異動"),  # after the last day
    ]
    con.executemany(
        "insert into management_changes values (?, ?, '17:30:00', ?, NULL, ?, ?, "
        "'management_change_v2')",
        rows,
    )
    con.commit()
    con.close()
    reg = tool.registration_counts(db)
    assert reg["years"] == {
        "2008": {"pairs": 4, "division": 1, "kept_all": 2, "kept": 2},
        "2024": {"pairs": 1, "division": 0, "kept_all": 1, "kept": 1},
    }
    assert reg["exploration"]["kept_all"] == 2 and reg["exploration"]["ask"]
    assert reg["validation"]["kept"] == 1


def test_the_questions_before_the_exploration():
    """PR #1402 review 7526681197 第 1、2 點: only the years whose signal dates
    are all in the segment are checked (a year without a row is 0), the
    partial years at the ends are listed apart; a role with no place left is
    asked about."""

    sessions = weekdays(date(2007, 12, 3), 600)  # to 2010-04
    first = sessions.index(date(2007, 12, 28)) + 1  # the first signal date
    result = {
        "coverage": {"2007": {"events": 0}, "2008": {"events": 3, "no_place": 1},
                     "2010": {"events": 2}},
        "fill_days": {"days": 59},
        "flagged": {"null": 0, "code_reuse": 1},
    }  # fmt: skip
    assert tool.questions(result, sessions, first, date(2009, 12, 31)) == {
        "few_fill_days": True, "flagged": 1, "zero_years": ["2009"],
        "partial_years": {"2007": 0}, "no_place": 1,
    }  # fmt: skip
    # the validation's 2019 (one signal date) and a segment ending in September
    days = weekdays(date(2019, 11, 1), 300, skip={date(2020, 1, 1)})
    first = days.index(date(2019, 12, 31)) + 1
    result = {"coverage": {"2019": {"events": 0}, "2020": {"events": 4}},
              "fill_days": {"days": 60}, "flagged": {}}  # fmt: skip
    q = tool.questions(result, days, first, date(2020, 9, 30))
    assert q["zero_years"] == [] and q["partial_years"] == {"2019": 0, "2020": 4}
    assert q["no_place"] == 0 and not q["few_fill_days"]
    q = tool.questions(result, days, first, date(2020, 12, 31))
    assert q["zero_years"] == [] and q["partial_years"] == {"2019": 0}


# --- the account by hand ----------------------------------------------------------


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
    """第 2 點: n names each 1/n of T's account (1/60 of the cash); one not
    bought skipped, not replaced; held 60 sessions; a day without events
    leaves cash; the population on the same days, 1/n each; T's account is
    the one of T (two event days 60 sessions apart use the same account)."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3, 4) for s in range(1, 140)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3], 61: [4]},
                              population={1: [1, 2, 3, 4], 61: [1, 4]})  # fmt: skip
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "BC1", planned, 1, 139
    )
    first, second = mine.positions
    assert first.cost == pytest.approx(1 / 60 / 3)  # 1/n of the account
    assert (first.bought, first.due, first.sold, first.how) == (1, 60, 60, "close")
    assert first.account == second.account  # session 61 is session 1's account
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert population.positions[0].cost == pytest.approx(1 / 60 / 4)
    assert mine.equity[1] == pytest.approx(mine.equity[0])  # no event: cash
    assert tool.fill_days(mine) == 2


def run_with_fills(monkeypatch, fills: int, segment: str, empty=0):
    sessions = weekdays(date(2016, 1, 4), 200)
    picks = {s: [1] for s in range(1, fills + 1)}
    picks.update({s: [3] for s in range(fills + 1, fills + 1 + empty)})  # no bar
    prices = {(1, s): (10.0, 10.0 + 0.01 * s) for s in range(0, 200)}
    planned = tool.Plan(picks=picks, population={s: [1, 2] for s in picks})
    prices.update({(2, s): (10.0, 10.0) for s in range(0, 200)})
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bc1", lambda *a, **k: planned)
    monkeypatch.setattr(ex, "explore_judge", lambda *a, **k: ex.EXPLORATION_PASSED)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices), changes=[])  # fmt: skip
    return tool.run_portfolio(ctx, Path("unused"), "BC1", segment)


@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_fewer_than_60_event_days_with_a_fill_is_undecided(monkeypatch, segment):
    result = run_with_fills(monkeypatch, 59, segment, empty=5)
    # five more event days on which nothing was bought do not count
    assert result["fill_days"]["days"] == 59
    assert (
        result["verdict"] == ex.UNDECIDED and result["reason"] == "too_few_event_days"
    )
    result = run_with_fills(monkeypatch, 60, segment)
    assert result["fill_days"]["days"] == 60
    assert result["verdict"] == ex.EXPLORATION_PASSED and result["reason"] is None


def test_the_invested_share_and_the_unsold_share_by_hand(monkeypatch):
    """第 9 點 (同 K1 第 8 點): at a flat 10, two names bought on session 1
    (half the account each) and sold at their 60th session's close, one
    bought on session 150 (due 209) still held at the segment's end (199)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(0, 200)}
    planned = tool.Plan(
        picks={1: [1, 2], 150: [1]}, population={1: [1, 2, 3], 150: [1, 2, 3]}
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bc1", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), changes=[],
    )  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "BC1", "exploration")
    assert result["fill_days"]["days"] == 2
    assert result["unsold_share"] == pytest.approx(1 / 3)
    share = 1 / 60
    value = 2 * pr.buy_units(share / 2, 10.0) * 10.0
    first = value / (1 - share + value)  # sessions 1..59
    proceeds = 2 * pr.sale_proceeds(pr.buy_units(share / 2, 10.0), 10.0)
    after_ = 1 - share + proceeds
    second = value / (after_ - share + value)  # sessions 150..199
    invested = (59 * first + 50 * second) / 199
    assert result["curves"]["BC1"]["invested"] == pytest.approx(invested)
    row_ = tool._row(result)
    assert row_["invested"] == pytest.approx(invested)
    assert row_["unsold_share"] == pytest.approx(1 / 3)
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    assert f"期末未賣的比例 {tool._pct(1 / 3, 1)}" in summary


def no_cash_case(monkeypatch):
    """#1411: session 1's account buys name 1 alone (all its cash); name 1
    has no bar on its 60th session (60) nor on 61, so it is sold at 62's
    open; session 61 is the same account, its cash is 0 when it would buy
    name 2 (and the population names 2 and 3)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    prices = {(i, s): (10.0, 10.0 + 0.01 * s) for i in (1, 2, 3) for s in range(0, 200)}
    del prices[(1, 60)], prices[(1, 61)]
    planned = tool.Plan(
        picks={1: [1], 61: [2], 100: [2]},
        population={1: [1], 61: [2, 3], 100: [2, 3]},
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_bc1", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), changes=[],
    )  # fmt: skip
    return ctx, planned


def test_an_account_without_cash_does_not_buy(monkeypatch):
    """#1411 (第四十二輪實作釋義): T's account with no cash (its earlier
    position due but unsold) buys nothing that day; listed as no_cash, not
    in the buys, the fill days, the win rate or the unsold share; the
    equity is version 1's."""

    ctx, planned = no_cash_case(monkeypatch)
    # version 1's engine: a position of cost 0 on session 61
    old = pr.simulate(planned.picks, ctx.quote, 1, 199, 60, None)
    assert [p.cost for p in old.positions if p.bought == 61] == [0.0]
    old_population = pr.simulate(planned.population, ctx.quote, 1, 199, 60, None)
    result = tool.run_portfolio(ctx, Path("unused"), "BC1", "exploration")
    mine = result["counts"]["BC1"]
    assert (mine["bought"], mine["no_cash"], mine["no_cash_days"]) == (2, 1, 1)
    population = result["counts"][tool.POPULATION]
    assert (
        population["bought"],
        population["no_cash"],
        population["no_cash_days"],
    ) == (3, 2, 1)
    assert [(p.instrument_id, p.bought) for p in result["_positions"]] == [
        (1, 1),
        (2, 100),
    ]
    assert all(p.cost > 0 for p in result["_positions"])
    assert result["fill_days"]["days"] == 2  # sessions 1 and 100, not 61
    # name 1 sold at 62's open of 10 (the costs, a loss), name 2 at 11.59
    assert result["win"] == {"bought": 2, "won": 1, "rate": 0.5, "unsold": 0}
    assert result["unsold_share"] == 0.0
    assert result["_equity"] == (old.equity, old_population.equity)
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    line = "：BC1 1 檔次（1 個訊號日）、母體 2 檔次（1 個訊號日）"
    assert (
        f"子帳戶沒有現金不買（第四十二輪實作釋義，不算進買進、有成交的事件日、勝率與期末未賣）{line}。"
        in summary
    )
    overview = tool.overview_markdown(
        {"segment": "exploration", "round": 42, "round_size": 1, "cumulative": 91,
         "definitions_sha256": "0" * 64, "hypotheses": {"BC1": tool._row(result)},
         "command": "x", "copy": {"latest": "x", "alembic": "x"},
         "min_t": tool.MIN_T, "read_until": "2016-12-30"},
        "0" * 64,
    )  # fmt: skip
    assert (
        f"- 子帳戶沒有現金不買（第四十二輪實作釋義，不算進買進、有成交的事件日、勝率與期末未賣）{line}"
        in overview
    )


def test_the_limits_by_date():
    """#922: ±7 % to 2015-05-29, ±10 % from 2015-06-01 (the engine's)."""

    assert er.daily_limit(date(2015, 5, 29)) == Fraction(7, 100)
    assert er.daily_limit(date(2007, 12, 28)) == Fraction(7, 100)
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
    for run in (lambda: tool.run_exploration(Path("x.db"), tmp_path / "e", ["BC1"]),
                lambda: tool.run_coverage(Path("x.db"), tmp_path / "c")):  # fmt: skip
        with pytest.raises(RuntimeError):
            run()
    assert ends == [(ex.LOAD_FROM, date(2019, 12, 31))] * 2


def test_a_signal_is_in_the_segment_of_ts_next_session():
    """實作釋義: the exploration's last signal date is the session before
    2019-12-31 (its T+1 is the segment's last), 2019-12-31 is the
    validation's first."""

    days = weekdays(date(2019, 6, 3), 200, skip={date(2020, 1, 1)})
    hyp = tool.HYPOTHESES["BC1"]
    _first, last = tool.segment_window(
        days, "exploration", {**hyp, "start": ("date", days[0])}
    )
    assert days[last - 1] == date(2019, 12, 30) and days[last] == date(2019, 12, 31)
    first, _last = tool.segment_window(days, "validation", hyp)
    assert days[first - 1] == date(2019, 12, 31)


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.452, "前瞻觀察"), (3.454, "前瞻觀察"),
     (3.455, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_455(t, verdict):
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


def trading_days() -> list[date]:
    return weekdays(date(2016, 1, 4), N_SESSIONS)


DAYS = trading_days()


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


def change_rows(days: list[date]) -> list[tuple]:
    """(instrument, day, role, amendment, title, hint): one 總經理 subject per
    stock every 10th session from session 30, a division one, an amendment,
    a 財務主管 and a 執行長 20 sessions later now and then."""

    out = []
    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    for n, t in enumerate(range(30, N_SESSIONS - 5, 10)):
        iid = ids[n % len(ids)]
        out.append(
            (
                iid,
                days[t],
                "總經理",
                False,
                "本公司總經理異動",
                "辭任" if n % 3 else None,
            )
        )
        if n % 7 == 0:
            out.append((iid, days[t], "財務主管", False, "本公司財務主管異動", None))
            out.append((iid, days[t + 3], "總經理", True, "補充本公司總經理異動", None))
        if n % 5 == 0 and t + 20 < N_SESSIONS:  # taken off by the 365-day rule
            out.append((iid, days[t + 20], "執行長", False, "本公司新任執行長", "新任"))
        if n % 11 == 0:
            other = ids[(n + 5) % len(ids)]
            out.append(
                (other, days[t], "總經理", False, "本公司事業部總經理異動", None)
            )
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
        for k, (iid, day, role, amendment, title, hint) in enumerate(
            change_rows(days), 1
        ):
            db.execute(
                text(
                    "insert into events (id, instrument_id, event_date, event_type, title, "
                    "details_json, source, collected_at) values (:id, :iid, :day, "
                    "'material_information', :title, '{}', 'mops_material_information', "
                    "'2026-12-09 00:00:00')"
                ),
                {"id": k, "iid": iid, "day": day.isoformat(), "title": title},
            )
            db.execute(
                text(
                    "insert into management_changes (event_id, instrument_id, "
                    "announced_date, announced_time, role, change_hint, amendment, title, "
                    "rule_version) values (:id, :iid, :day, '17:30:00', :role, :hint, "
                    ":amendment, :title, 'management_change_v2')"
                ),
                {"id": k, "iid": iid, "day": day.isoformat(), "role": role, "hint": hint,
                 "amendment": amendment, "title": title},
            )  # fmt: skip
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round42") / "stock.db")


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
        "exploration": (None, DAYS[479]),
        "validation": (DAYS[480], DAYS[580]),
        "used": (DAYS[581], DAYS[699]),
    }
    monkeypatch.setattr(tool, "SEGMENTS", segments)
    monkeypatch.setattr(r14, "SEGMENTS", segments)  # segment_window's
    floors = {"exploration": 30, "validation": 10}
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    monkeypatch.setattr(tool, "MIN_FILL_DAYS", 5)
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "BC1") -> int:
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
    data["hypotheses"]["BC1"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round42_research", "1401", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (42, 1, 91)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.455)
    assert report["read_until"] == DAYS[479].isoformat()
    row_ = report["hypotheses"]["BC1"]
    assert row_["engine"] == "portfolio" and row_["fill_days"]["days"] > 5
    assert row_["again"]["bought"] > 0 and row_["same_day"]["events"] > 0
    # the fixture's MOPS list holds every subject: AU1's check finds none
    assert row_["au1"]["checked"] > 0 and row_["au1"]["no_news"] == 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 91 個" in text_ and "驗證段 t ≥ 3.455" in text_
    for key in ("summary_only", "BC1_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["BC1"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("BC1", "round42_research", 42, "exploration", tool.VERSION)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "BC1" / file).is_file(), file
    summary = (out / "BC1" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["BC1_survivor"]
    assert tool.DEGENERATE["BC1"] in summary and tool.LIMITS["BC1"] in summary
    for key in ("rows", "same_day", "again", "delisted", "BC1_AU1", "invested"):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "BC1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS)
    tables = read_json(out / "BC1" / "tables.json")
    coverage = tables["coverage"]
    assert sum(y.get("division", 0) for y in coverage.values()) > 0
    assert sum(y.get("window", 0) for y in coverage.values()) > 0
    assert tables["flagged"] == {"null": 0, "code_reuse": 0}


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("BC1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_exploration_needs_the_table(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table management_changes")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no management_changes table" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_455(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("BC1", "round42_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.455
    assert validation["read_until"] == DAYS[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.455（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["BC1"]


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
    assert ctx.changes and max(c.day for c in ctx.changes) <= DAYS[480]


def test_coverage_only_computes_no_return_and_the_same_fills(copied, tmp_path):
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
    assert list(body["segments"]) == ["exploration", "validation"]
    row_ = body["segments"]["exploration"]["hypotheses"]["BC1"]
    assert row_["flagged"] == {"null": 0, "code_reuse": 0}
    assert set(row_["seconds"]) >= {"plan", "events", "au1"}
    assert row_["held"]["mean"] > 0 and row_["au1"]["no_news"] == 0
    assert set(body["segments"]["exploration"]["load_seconds_parts"]) == {
        "panel", "changes",
    }  # fmt: skip
    assert set(body["registration"]) == {"years", "exploration", "validation"}
    # the same fills as the exploration's simulation
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    report = read_json(explored_out / "explore.json")
    assert row_["fill_days"]["days"] == report["hypotheses"]["BC1"]["fill_days"]["days"]
    tables = read_json(explored_out / "BC1" / "tables.json")
    assert row_["coverage"] == tables["coverage"]
    assert row_["au1"] == tables["au1"] and row_["same_day"] == tables["same_day"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in md and "峰值記憶體" in md
    assert "和登記段第 7 點的對照" in md and tool.DEGENERATE["BC1"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "BC1"])  # fmt: skip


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
