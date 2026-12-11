"""tools/research/round33_research.py: the registered AR2 (#1287).

The registered numbers (N, K, start, window, thresholds) are asserted as
written in docs/spec/evidence.md 第三十三輪：AR2.  The events and the account
are checked on hand-made rows (the expected numbers worked out in the test);
the gate ("each once") and the reports run on a synthetic copy on a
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
URL = "https://github.com/YiCheng0608/stock-lab/issues/1287#issuecomment-1"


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
r14 = _tool("round14_research")
r17 = _tool("round17_research")
r18 = _tool("round18_research")
r28 = _tool("round28_al2_research")
tool = _tool("round33_research")
NAMES = ("AR2",)


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    h = tool.HYPOTHESES
    assert list(h) == list(NAMES)
    others = ("mainstream_research", *(f"round{n}_research" for n in range(4, 27)),
              "round28_al1_research", "round28_al2_research", "round29_research",
              "round30_research", "round32_research")  # fmt: skip
    for name in others:
        other = sys.modules.get(name) or _tool(name)
        assert not set(h) & set(other.HYPOTHESES), name
    tr = sys.modules.get("trade_research") or _tool("trade_research")
    for other in (ex, tr):
        assert not set(h) & set(other.HYPOTHESES)
    ar2 = h["AR2"]
    assert ar2["engine"] == "portfolio" and ar2["rule"] == "event_list"
    assert (ar2["top"], ar2["hold"], ar2["window_days"]) == (20, 60, 365)
    assert ar2["start"] == ("session", date(2007, 12, 3), 20)
    assert ar2["short"] == "cash, not filled" and ar2["weight"] == "1/n"


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        33,
        1,
        83,
    )
    assert tool.MIN_T == 2.0
    assert tool.VALIDATION_MIN_T == 3.431
    assert round(ex.validation_min_t(83), 3) == 3.431
    assert tool.SEGMENTS == ex.SEGMENTS
    assert tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert tool.REGISTRATION_COMMIT == "3f420ebe" and tool.DESIGN == "1287"
    assert "3f420ebe6ece01c047c2a392066df69537a7389d".startswith(
        tool.REGISTRATION_COMMIT
    )
    assert (tool.DECISION_TABLE, tool.DECISION_SOURCE, tool.RULE_VERSION, tool.KIND) == (
        "corporate_decisions", "mops_t05st02", "board_decision_v1",
        "capital_reduction_cash",
    )  # fmt: skip
    assert tool.FIELDS == ("kind", "announced_date", "announced_time", "instrument_id")
    assert tool.DIVIDEND_KINDS == ("dividend", "no_dividend")
    assert tool.AMENDMENT == "amendment"
    assert tool.DELISTED_STATUSES == ("delisted", "transferred")
    assert (tool.MIN_FILL_DAYS, tool.WINDOW_DAYS) == (60, 365)
    # the rule string of the order (PR #1204 review 7366139579)
    assert "both markets in one list" in tool.ORDER
    assert "sha256(<T>:<instrument_id>)" in tool.ORDER
    assert "d itself not in it" in tool.WINDOW_RULE
    # imported, not rewritten
    assert tool.segment_window is r14.segment_window
    assert tool.fill_days is r14.fill_days
    assert tool.overlap_share is r10.overlap_share
    assert tool.overlap_summary is r10.overlap_summary
    assert tool.a1_days is r28.a1_days and tool.a1_list is r28.a1_list
    assert tool.A1_START == date(2014, 5, 15)
    assert "load_context" in tool.load.__code__.co_names
    assert "simulate" in tool.engines.__code__.co_names


def _swap(key: str, value):
    return {"AR2": {**tool.HYPOTHESES["AR2"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    """#1287 範圍第 1 項: each value that changes a verdict changes the hash."""

    before = tool.definitions_sha256()
    research = lib.research_report()
    # Not beside the repo file: another test of the suite (xdist) would delete it (#1478).
    other_exclusions = tmp_path / research.EXCLUSIONS_PATH.name
    for module, name, value in (
        (tool, "VALIDATION_MIN_T", 3.427),
        # the table, source, rule version, kind and fields
        (tool, "DECISION_TABLE", "events"),
        (tool, "DECISION_SOURCE", "mops_t05st01"),
        (tool, "RULE_VERSION", "board_decision_v2"),
        (tool, "KIND", "capital_reduction_other"),
        (tool, "FIELDS", ("kind", "announced_date", "instrument_id")),
        # 第 3～5 點
        (tool, "EVENT_DAY_RULE", "T = the session after d"),
        (tool, "KNOWN_RULE", "announced_date < T"),
        (tool, "AMENDMENT", "correction"),
        (tool, "WINDOW_DAYS", 366),
        (tool, "WINDOW_RULE", "[d - 365, d]"),
        (tool, "SAME_T_RULE", "each row"),
        (tool, "MEMBER_RULE", "any instrument"),
        # 第 6 點: K, N, the weights, the benchmark, the floor
        (tool, "HYPOTHESES", _swap("hold", 59)),
        (tool, "HYPOTHESES", _swap("top", 19)),
        (tool, "HYPOTHESES", _swap("window_days", 366)),
        (tool, "ORDER", "by the code"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/20 each"),
        (tool, "BENCHMARK", "the whole population every day"),
        (tool, "MIN_FILL_DAYS", 59),
        (tool, "FILL_RULE", "a signal date with a list"),
        (r14, "VERSION", 2),  # K1's account
        (r14, "WEIGHT", "another weight"),  # in round14's own hash
        # 第 8 點: the start and the bar exclusions
        (tool, "OTC_ANCHOR", date(2007, 12, 4)),
        (tool, "START_SESSIONS", 21),
        (tool, "HYPOTHESES", _swap("start", ("session", date(2007, 12, 3), 21))),
        (research, "EXCLUSIONS_PATH", other_exclusions),
        # the listed parts and A1's list with its tools
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "a1": "another share"}),
        (tool, "DIVIDEND_KINDS", ("dividend",)),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "CODE_REUSE_RULE", "never"),
        (tool, "VALIDATION_BOUND_RULE", "the bars"),
        (r17, "VERSION", 2),
        (r17, "HYPOTHESES", {**r17.HYPOTHESES, "A1": {**r17.HYPOTHESES["A1"], "top": 19}}),
        (r18, "VERSION", 2),  # a1_names' tool
        (r28, "VERSION", 2),  # a1_list's tool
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
        (tool, "CUMULATIVE", 84),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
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


# AC-1: the values on master 3f420ebe (#1287's start), test_round32_research's
# FROZEN with round32_research's own (PR #1265).  forward_watch's F2, P2 and
# A1 rows read round10, round15 and round17; AR2 reads round14 (K1's
# account), round17 and round18 (A1's list), round28_al2 (a1_list) and
# round10 (the share).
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
    assert unfrozen(folder, FROZEN, "round33_research", tool.ROUND) == []


@pytest.mark.parametrize(
    "name",
    ["round10_research", "round14_research", "round17_research", "round18_research",
     "round28_al2_research"],
)  # fmt: skip
def test_the_tools_ar2_reads_are_the_ledgers(name):
    """AC-1: the hashes AR2 reads are the ones in the public ledger."""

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
    section = doc.split("**第三十三輪 AR2 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    for name in NAMES:
        assert tool.DEGENERATE[name] in section, name
        assert tool.LIMITS[name] in section, name
        assert any(tool.DEGENERATE[name] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    assert f"`VALIDATION_MIN_T`＝{tool.threshold(tool.VALIDATION_MIN_T)}" in section
    assert "t < 3.431 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round33_research.py" in section
    assert "本輪 1 個、累計 83 個" in section
    assert "7436868885" in section  # the validation's bound, no bar read


# --- the events by hand -----------------------------------------------------------


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def row(iid, day, at="15:00:00", kind="capital_reduction_cash"):
    return tool.Decision(iid, day, at, kind)


SESSIONS = weekdays(date(2017, 1, 2), 400)  # 2017-01-02 (Mon) .. 2018-07
MON = date(2018, 3, 5)


def events_of(rows):
    out = tool.cash_events(rows, SESSIONS)
    return {
        (SESSIONS[at], iid): [r.day for r in event.rows]
        for at, on in out.by_at.items()
        for iid, event in on.items()
    }, Counter(fate for _d, _at, fate in out.fates)


def test_the_event_day_is_d_or_the_first_session_after_it():
    """第 3 點: d a session (after, before or during the session): T = d;
    d a weekend: T is the next session.  Bought at T+1 (the picks)."""

    rows = [row(1, MON, "17:30:00"), row(2, MON, "08:10:00"), row(3, MON, "10:30:00"),
            row(4, MON - timedelta(days=1)), row(5, MON - timedelta(days=2))]  # fmt: skip
    found, fates = events_of(rows)
    assert set(found) == {(MON, i) for i in (1, 2, 3, 4, 5)}
    assert fates == {"event": 5}
    assert tool.event_index(SESSIONS, date(2030, 1, 1)) is None


def test_the_365_day_window_excludes_d():
    """第 5 點: an earlier row at d − 365 blocks, at d − 366 does not."""

    blocked = [row(1, MON - timedelta(days=365)), row(1, MON)]
    found, fates = events_of(blocked)
    assert (MON, 1) not in found and fates["window"] == 1
    free = [row(1, MON - timedelta(days=366)), row(1, MON)]
    found, _ = events_of(free)
    assert (MON, 1) in found


def test_one_event_per_instrument_and_t():
    """Several rows on d, and a Saturday's and a Sunday's rows on the same T,
    are one event; NULL, amendment and other kinds are none."""

    sat, sun = MON - timedelta(days=2), MON - timedelta(days=1)
    rows = [row(1, MON, "14:00:00"), row(1, MON, "17:00:00"),
            row(2, sat), row(2, sun),
            row(None, MON), row(3, MON, kind="amendment"),
            row(4, MON, kind="dividend"), row(5, MON, kind="capital_reduction_loss")]  # fmt: skip
    found, fates = events_of(rows)
    assert found == {(MON, 1): [MON, MON], (MON, 2): [sat]}
    # Sunday's row has Saturday's in [d − 365, d): the window takes it
    assert fates == {"event": 2, "same_t": 1, "window": 1, "null": 1}


def ctx_of(decisions, sessions=SESSIONS, statuses=None, quote=None, symbols=None):
    panel = SimpleNamespace(sessions=sessions, symbols=symbols or {}, index_close={})
    return SimpleNamespace(
        panel=panel, decisions=decisions, statuses=statuses or {},
        quote=quote or (lambda i, s: pr.Quote(10.0, 10.0, True)),
        seconds=Counter(), halts={},
    )  # fmt: skip


def members_of(ids):
    return [(SimpleNamespace(instrument_id=i), 0) for i in ids]


def plan(monkeypatch, decisions, members, a1=(None, set()), **parts):
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of(members))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: a1)
    ctx = ctx_of(decisions, **parts)
    return tool.plan_ar2(ctx, tool.HYPOTHESES["AR2"], 1, len(SESSIONS) - 1)


def test_only_members_are_listed_at_most_20_by_the_hash(monkeypatch):
    rows = [row(i, MON) for i in range(1, 26)]
    planned = plan(monkeypatch, rows, members=range(2, 25))  # 1 and 25 outside
    at = SESSIONS.index(MON)
    by_hash = sorted(range(2, 25), key=lambda i: pr.tie_break(MON, i))
    assert planned.picks == {at + 1: by_hash[:20]}
    assert planned.population[at + 1] == list(range(2, 25))
    year = planned.coverage["2018"]
    assert (year["rows"], year["matched"], year["events"], year["outside"],
            year["members"], year["capped"], year["listed"], year["filled"],
            year["fill_days"]) == (25, 25, 25, 2, 23, 3, 20, 20, 1)  # fmt: skip
    assert planned.rows[0]["events"] == 23 and planned.rows[0]["rank"] == 1


def test_the_rows_fates_are_counted_apart(monkeypatch):
    """第 9 點 ①, 實作釋義「退化情況」: NULL, the window and not in the
    population, apart."""

    rows = [row(None, MON), row(1, MON - timedelta(days=100)), row(1, MON),
            row(2, MON), row(2, MON, "16:00:00"), row(3, MON)]  # fmt: skip
    planned = plan(monkeypatch, rows, members=[1, 2])
    y = planned.coverage["2018"]
    # the row 100 days before is 2017's (its own event, in 2017)
    assert (y["rows"], y["null"], y["matched"], y["window"], y["same_t"]) == (
        5,
        1,
        4,
        1,
        1,
    )
    assert (y["events"], y["outside"], y["members"]) == (2, 1, 1)  # 3 is outside
    assert planned.coverage["2017"]["rows"] == 1


def test_no_name_on_a_day_not_tradable_and_months_dividends_delisted(monkeypatch):
    rows = [row(1, MON), row(1, MON, kind="dividend"), row(2, MON)]
    quote = lambda i, s: pr.Quote(10.0, 10.0, True, locked_up=(i == 2))  # noqa: E731
    planned = plan(monkeypatch, rows, members=[1, 2], statuses={2: "delisted"},
                   quote=quote)  # fmt: skip
    assert planned.months == {"03": {"events": 2, "dividend": 1}}
    y = planned.coverage["2018"]
    assert (y["delisted"], y["filled"], y["fill_days"]) == (1, 1, 1)
    none = plan(monkeypatch, rows[:1], members=[1],
                quote=lambda i, s: pr.Quote(10.0, 10.0, False))  # fmt: skip
    assert none.fill_days == 0 and none.event_days == 1


def test_a1_overlap_and_the_days_before_a1(monkeypatch):
    rows = [row(1, MON), row(2, MON)]
    planned = plan(monkeypatch, rows, members=[1, 2], a1=(MON, {2, 9}))
    assert planned.overlap == {"2018": [0.5]}
    assert planned.a1_common == {"2018": [1]}
    before = plan(monkeypatch, rows, members=[1, 2])
    assert before.overlap == {} and before.before_a1 == {"days": 1, "names": 2}
    empty = plan(monkeypatch, rows, members=[1, 2], a1=(MON, set()))
    assert empty.overlap == {} and empty.a1_empty == 1


def test_the_start_is_the_20th_session_from_2007_12_03():
    sessions = weekdays(date(2007, 11, 1), 400)
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AR2"])
    start = sessions[first - 1]
    assert start == weekdays(date(2007, 12, 3), 20)[-1] == date(2007, 12, 28)


def test_no_event_before_the_start_is_bought(monkeypatch):
    sessions = weekdays(date(2007, 11, 1), 400)
    monkeypatch.setattr(lib, "universe", lambda panel, day, lots: members_of([1, 2]))
    monkeypatch.setattr(tool, "a1_list", lambda ctx, at, days: (None, set()))
    rows = [row(1, date(2007, 12, 27)), row(2, date(2007, 12, 28))]
    first, last = tool.segment_window(sessions, "exploration", tool.HYPOTHESES["AR2"])
    planned = tool.plan_ar2(ctx_of(rows, sessions), tool.HYPOTHESES["AR2"], first, last)
    assert planned.picks == {first: [2]}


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
    """第 6 點: n names each 1/n of T's account (1/60 of the cash); one not
    bought skipped, not replaced; held 60 sessions; a day without events
    leaves cash; the population on the same days, 1/n each."""

    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(1, 80)}
    del prices[(3, 1)]  # no bar on T+1
    planned = SimpleNamespace(picks={1: [1, 2, 3]}, population={1: [1, 2, 3, 4]})
    mine, population = tool.engines(
        SimpleNamespace(quote=quote_of(prices, locked={(2, 1)})), "AR2", planned, 1, 79
    )
    (only,) = mine.positions
    assert only.cost == pytest.approx(1 / 60 / 3)  # 1/n of the account
    assert (only.bought, only.due, only.sold, only.how) == (1, 60, 60, "close")
    assert mine.counts["limit_up"] == 1 and mine.counts["not_tradable"] == 1
    assert population.positions[0].cost == pytest.approx(1 / 60 / 4)
    assert mine.equity[1] == pytest.approx(mine.equity[0])  # no event: cash
    assert tool.fill_days(mine) == 1


def run_with_fills(monkeypatch, fills: int, segment: str):
    sessions = weekdays(date(2016, 1, 4), 200)
    picks = {s: [1] for s in range(1, fills + 1)}
    prices = {(1, s): (10.0, 10.0 + 0.01 * s) for s in range(0, 200)}
    planned = tool.Plan(picks=picks, population={s: [1, 2] for s in picks})
    prices.update({(2, s): (10.0, 10.0) for s in range(0, 200)})
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_ar2", lambda *a, **k: planned)
    monkeypatch.setattr(ex, "explore_judge", lambda *a, **k: ex.EXPLORATION_PASSED)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
                          seconds=Counter(), quote=quote_of(prices), decisions=[], halts={})  # fmt: skip
    return tool.run_portfolio(ctx, Path("unused"), "AR2", segment)


def test_the_invested_share_and_the_unsold_share_by_hand(monkeypatch):
    """第 9 點 ⑦ (同 K1 第 8 點): at a flat 10, two names bought on session 1
    (half the account each) and sold at their 60th session's close, one
    bought on session 150 (due 209) still held at the segment's end (199):
    unsold 1 of 3 bought (2 event days with a fill); the invested share is
    the mean of the 199 closes' position ÷ equity of AR2's account, not the
    population's (name 3 has no bar on session 1, so the population holds
    less)."""

    sessions = weekdays(date(2016, 1, 4), 200)
    prices = {(i, s): (10.0, 10.0) for i in (1, 2, 3) for s in range(0, 200)}
    del prices[(3, 1)]
    planned = tool.Plan(
        picks={1: [1, 2], 150: [1]}, population={1: [1, 2, 3], 150: [1, 2, 3]}
    )
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 199))
    monkeypatch.setattr(tool, "_prerequisites", lambda *a: True)
    monkeypatch.setattr(tool, "plan_ar2", lambda *a, **k: planned)
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=sessions, index_close={}, symbols={}),
        seconds=Counter(), quote=quote_of(prices), decisions=[], halts={},
    )  # fmt: skip
    result = tool.run_portfolio(ctx, Path("unused"), "AR2", "exploration")
    assert result["fill_days"]["days"] == 2
    assert result["unsold_share"] == pytest.approx(1 / 3)  # ÷ 3 bought, not ÷ 2 days
    share = 1 / 60  # each day's names share all of its account's cash
    value = 2 * pr.buy_units(share / 2, 10.0) * 10.0  # == one name of 1/60
    first = value / (1 - share + value)  # sessions 1..59
    proceeds = 2 * pr.sale_proceeds(pr.buy_units(share / 2, 10.0), 10.0)
    after = 1 - share + proceeds  # sold at session 60's close: 0 held to 149
    second = value / (after - share + value)  # sessions 150..199
    invested = (59 * first + 50 * second) / 199
    assert result["curves"]["AR2"]["invested"] == pytest.approx(invested)
    row = tool._row(result)
    assert row["invested"] == pytest.approx(invested)
    assert row["unsold_share"] == pytest.approx(1 / 3)
    assert result["curves"]["population"]["invested"] != pytest.approx(invested)
    summary = tool.portfolio_markdown(
        result, {"definitions_sha256": "0" * 64, "command": "x",
                 "copy": {"latest": "x", "alembic": "x"}},
    )  # fmt: skip
    assert f"期末未賣的比例 {tool._pct(1 / 3, 1)}" in summary


@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_fewer_than_60_event_days_with_a_fill_is_undecided(monkeypatch, segment):
    result = run_with_fills(monkeypatch, 59, segment)
    assert result["fill_days"]["days"] == 59
    assert (
        result["verdict"] == ex.UNDECIDED and result["reason"] == "too_few_event_days"
    )
    result = run_with_fills(monkeypatch, 60, segment)
    assert result["fill_days"]["days"] == 60
    assert result["verdict"] == ex.EXPLORATION_PASSED and result["reason"] is None


def test_amendments_and_halts_while_held():
    """第 9 點 ③④."""

    sessions = weekdays(date(2018, 1, 1), 100)
    held = [pr.Position(0, 1, 1.0, 10, 69, 0.1, 10.0, 69, 1.0, "close"),
            pr.Position(0, 2, 1.0, 10, 69, 0.1, 10.0, 75, 1.0, "delayed"),
            pr.Position(0, 3, 1.0, 10, 69, 0.1, 10.0, None, None, "unsold"),
            pr.Position(0, 4, 1.0, 10, 69, 0.1, 10.0, 69, 1.0, "close")]  # fmt: skip
    decisions = [row(1, sessions[69], kind="amendment"),
                 row(4, sessions[70], kind="amendment"),
                 row(4, sessions[9], kind="amendment")]  # fmt: skip
    ctx = ctx_of(decisions, sessions)
    ctx.halts = {2: [(sessions[60], sessions[75])], 3: [(sessions[68], sessions[90])],
                 4: [(sessions[70], sessions[80])]}  # fmt: skip
    assert tool.held_parts(ctx, held, 99) == {
        "bought": 4, "amendment": 1, "halted": 2, "delayed": 2,
    }  # fmt: skip


def test_the_validation_bound_reads_no_bar(tmp_path):
    db = tmp_path / "x.db"
    con = sqlite3.connect(db)
    con.execute(
        "create table corporate_decisions (instrument_id int, announced_date text, "
        "announced_time text, kind text, source text, rule_version text)"
    )
    rows = [(1, "2019-06-01"), (1, "2020-03-02"), (2, "2020-03-02"), (2, "2020-03-02"),
            (None, "2020-04-01"), (3, "2021-05-03"), (3, "2024-09-30")]  # fmt: skip
    con.executemany(
        "insert into corporate_decisions values (?, ?, '15:00:00', "
        "'capital_reduction_cash', 'mops_t05st02', 'board_decision_v1')",
        rows,
    )
    con.commit()
    con.close()
    bound = tool.validation_bound(db)
    assert {k: bound[k] for k in ("rows", "null", "window", "events", "days")} == {
        "rows": 5, "null": 1, "window": 1, "events": 3, "days": 2,
    }  # fmt: skip


# --- the verdicts -----------------------------------------------------------------


def judged(stage, t):
    excess = {"mean": 0.001, "t": t}
    return ex.explore_judge(
        stage, 2000, True, excess, 0.0005,
        tool.VALIDATION_MIN_T if stage == "validation" else tool.MIN_T,
    )  # fmt: skip


@pytest.mark.parametrize(
    "t, verdict",
    [(2.0, "前瞻觀察"), (3.0, "前瞻觀察"), (3.427, "前瞻觀察"), (3.430, "前瞻觀察"),
     (3.431, "通過"), (4.0, "通過")],
)  # fmt: skip
def test_the_validation_passes_from_3_431(t, verdict):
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


def decision_rows(days: list[date]) -> list[dict]:
    """One capital_reduction_cash row per stock a year (every 10th session
    from session 30), a NULL row and an amendment now and then."""

    out = []
    ids = [*STOCKS, *DELISTED, TRANSFERRED]
    for n, t in enumerate(range(30, N_SESSIONS, 10)):
        iid = ids[n % len(ids)]
        out.append((iid, days[t], "capital_reduction_cash"))
        if n % 7 == 0:
            out.append((None, days[t], "capital_reduction_cash"))
            out.append((iid, days[t + 3], "amendment"))
    return [
        {"instrument_id": iid, "symbol": f"S{iid}", "announced_date": day.isoformat(),
         "announced_time": "17:30:00", "serial_number": k, "kind": kind, "title": "t",
         "market_kind_at_query": "sii", "query_date": day.isoformat(), "raw_payload_id": 1,
         "source": "mops_t05st02", "rule_version": "board_decision_v1"}
        for k, (iid, day, kind) in enumerate(out)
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
        db.execute(
            text(
                "insert into trading_halts (instrument_id, exchange, halt_start, "
                "resume_date, reason, source, endpoint, data_as_of, collected_at, "
                "raw_payload_id, details_json) values (3, 'TWSE', :start, :resume, "
                "'capital_reduction', 'test', 'test', :start, '2026-12-05 00:00:00', "
                "1, '{}')"
            ),
            {"start": days[60].isoformat(), "resume": days[64].isoformat()},
        )
        db.commit()
    engine.dispose()
    return path_


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round33") / "stock.db")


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
    monkeypatch.setattr(
        tool,
        "SEGMENTS",
        {
            "exploration": (None, days[479]),
            "validation": (days[480], days[580]),
            "used": (days[581], days[699]),
        },
    )
    monkeypatch.setattr(r14, "SEGMENTS", tool.SEGMENTS)  # segment_window's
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


def explore(db: Path, out: Path, *extra: str, hypotheses: str | None = "AR2") -> int:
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
    data["hypotheses"]["AR2"]["verdict"] = ex.EXPLORATION_PASSED
    report = tmp_path / "passed.json"
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return report


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    days = trading_days()
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["segment"]) == (
        "round33_research", "1287", "exploration",
    )  # fmt: skip
    assert (report["round"], report["round_size"], report["cumulative"]) == (33, 1, 83)
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.431)
    assert report["read_until"] == days[479].isoformat()
    row = report["hypotheses"]["AR2"]
    assert row["engine"] == "portfolio" and row["fill_days"]["days"] > 5
    assert row["overlap_a1"]["days"] > 0 and row["held"]["bought"] > 0
    text_ = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 83 個" in text_ and "驗證段 t ≥ 3.431" in text_
    for key in ("summary_only", "AR2_survivor"):
        assert tool.OVERLAP_NOTE[key] in text_, key
    assert tool.LIMITS["AR2"] in text_
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["round"], e["segment"], e["version"])
        for e in entries
    ] == [("AR2", "round33_research", 33, "exploration", 1)]
    for file in ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv"):
        assert (out / "AR2" / file).is_file(), file
    summary = (out / "AR2" / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[2] == "- " + tool.OVERLAP_NOTE["summary_only"]
    assert lines[3] == tool.OVERLAP_NOTE["AR2_survivor"]
    assert tool.DEGENERATE["AR2"] in summary and tool.LIMITS["AR2"] in summary
    for key in (
        "rows",
        "months",
        "amendments",
        "halts",
        "AR2_A1",
        "delisted",
        "invested",
    ):
        assert tool.OVERLAP_NOTE[key] in summary, key
    picks = (out / "AR2" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert (
        picks[0] == "signal_date,rank,exchange,symbol,announced,times,rows,events,tie"
    )
    tables = read_json(out / "AR2" / "tables.json")
    assert sum(y.get("null", 0) for y in tables["coverage"].values()) > 0
    assert tables["flagged"] == {"null": 0, "code_reuse": 0}


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("AR2 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_exploration_needs_the_tables(copied, tmp_path, capsys):
    con = sqlite3.connect(copied)
    con.execute("drop table corporate_decisions")
    con.commit()
    con.close()
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    assert any("no corporate_decisions table" in line for line in refused(capsys))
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


def test_the_validation_runs_once_with_3_431(explored, tmp_path, capsys):
    db, out = explored
    report = passed_report(out, tmp_path)
    capsys.readouterr()
    assert validate(db, tmp_path / "validation", report) == 0
    entries = [
        (e["hypothesis"], e["tool"], e["status"])
        for e in ex.read_ledger(db.parent / ex.LEDGER_NAME)
        if e["segment"] == "validation"
    ]
    assert entries == [("AR2", "round33_research", "finished")]
    validation = read_json(tmp_path / "validation" / "explore.json")
    assert validation["min_t"] == 3.431
    assert validation["read_until"] == trading_days()[580].isoformat()
    text_ = (tmp_path / "validation" / "explore.md").read_text(encoding="utf-8")
    assert "t < 3.431（沒有 t 下限）" in text_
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
    assert list(validation["used"]) == ["AR2"]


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
    row = body["hypotheses"]["AR2"]
    assert row["flagged"] == {"null": 0, "code_reuse": 0}
    assert set(row["seconds"]) >= {"plan", "events", "a1_list"}
    bound = body["validation"]  # the compressed validation's rows, no bar
    assert bound["rows"] > 0 and bound["days"] <= bound["events"] <= bound["rows"]
    assert set(body["load_seconds_parts"]) == {"panel", "decisions", "a1"}
    # the same fills as the exploration's simulation
    explored_out = tmp_path / "exploration"
    assert explore(copied, explored_out) == 0
    report = read_json(explored_out / "explore.json")
    assert row["fill_days"]["days"] == report["hypotheses"]["AR2"]["fill_days"]["days"]
    md = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的三種情況" in md and "峰值記憶體" in md
    assert "上限、未扣週末併到同一個 T" in md and tool.DEGENERATE["AR2"] in md


def test_coverage_only_takes_no_hypotheses(tmp_path):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   "exploration", "--coverage-only", "--hypotheses", "AR2"])  # fmt: skip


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
