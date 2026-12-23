"""tools/research/round66_research.py: the registration and its hash (#1822).

The registered numbers are asserted as written in docs/spec/evidence.md
第六十六輪：CK1; the hash holds every value that changes a verdict, the same
from the command line and an import, and nothing of the older rounds' tools
that CK1 does not use.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import types
from datetime import date
from fractions import Fraction

import pytest
from test_round64_links import ROOT, _tool, one_source  # noqa: F401

tool = _tool("round66_research")
# the modules the tool imported: another test file may have loaded newer ones
lib, pr, er, ex, ms = tool.lib, tool.pr, tool.er, tool.ex, tool.ms
r5, r10, r14, r15, r32 = tool.r5, tool.r10, tool.r14, tool.r15, tool.r32
r42, r50, r55, r61 = tool.r42, tool.r50, tool.r55, tool.r61
r64, r65 = tool.r64, tool.r65
report = lib.research_report()
RESEARCH = ROOT / "tools" / "research"
pytestmark = pytest.mark.usefixtures("one_source")


def evidence() -> str:
    return (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")


def registration() -> str:
    return evidence().split("### 第六十六輪：CK1", 1)[1].split("\n### ", 1)[0]


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    assert list(tool.HYPOTHESES) == ["CK1"]
    ck1 = tool.HYPOTHESES["CK1"]
    assert (ck1["engine"], ck1["rule"], ck1["hold"]) == (
        "events",
        "june_end",
        "next_event",
    )
    assert ck1["keys"] == (("trat", "high"),) and ck1["top"] == 20
    assert ck1["start"] == ("date", date(2014, 6, 30))
    assert ck1["short"] == "cash, not filled"
    for path in RESEARCH.glob("*_research.py"):
        if path.stem != "round66_research":
            text = path.read_text(encoding="utf-8")
            assert not re.search(r'"CK1"\s*:', text), path.stem


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        66,
        1,
        116,
    )
    assert (tool.MIN_T, tool.VALIDATION_MIN_T) == (2.0, 3.520)
    assert round(ex.validation_min_t(116), 3) == 3.520
    assert (tool.threshold(2.0), tool.threshold(3.520)) == ("2", "3.520")
    assert tool.SEGMENTS == ex.SEGMENTS and tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert (tool.REGISTRATION_COMMIT, tool.DESIGN) == ("7ee467d6", "1822")
    assert tool.DECISION.endswith("issues/1815#issuecomment-7989435142")
    assert (tool.MIN_LOTS, tool.JOIN_TRANSFERS, tool.CAPITAL_REDUCTION) == (
        1000.0,
        True,
        True,
    )
    assert (tool.MARK_TYPE, tool.WINDOW_YEARS, tool.MIN_MARKS) == ("0", 1, 1)
    assert (tool.STATEMENT_SOURCE, tool.Q4, tool.ASSETS) == (
        "mops_tifrs_zip",
        "Q4",
        "total_assets",
    )
    assert tool.OVERLAPS == ("BU1", "AQ2", "CJ1") and tool.overlap_versions() == {}
    assert tool.SMALL_KEYS == (("assets", "low"),)
    assert tool.ACCOUNTS == ("CK1", tool.POPULATION, tool.SUBSET, tool.SMALL)


def test_the_registered_matching_is_the_name_maps_and_the_tables():
    assert re.fullmatch(r"[0-9a-f]{64}", tool.MARKS_SHA256)
    section = evidence()
    assert tool.MARKS_SHA256 in section and r64.NAME_MAP_SHA256 in section
    assert tool.REGISTERED_ROWS == {"rows": 484085, "matched": 57127, "marks": 57117}
    assert tool.SIZE_SENTENCE in registration()


def test_the_registered_tables_are_the_docs():
    """Every cell of each T's row of 「每次換倉的檔數」, in order."""

    def shown(value):
        return "—" if value is None else f"{value:g}"

    lines = registration().replace(",", "").splitlines()
    for day, row in tool.REGISTERED_EVENTS.items():
        *numbers, groups, top, biotech, share, repeat, overlap = row
        expected = [
            *map(shown, numbers),
            f"{groups}（{'、'.join(map(str, top))}）",
            shown(biotech),
            f"{share:g}%",
            shown(repeat),
            "／".join(map(shown, overlap)),
        ]
        rows = [
            [cell.strip() for cell in line.strip("|").split("|")][1:]
            for line in lines
            if line.startswith(f"| {day} |")
        ]
        assert expected in rows, day
    for segment, words in (("exploration", "| 探索"), ("validation", "| 驗證")):
        line = " ".join(x for x in lines if x.startswith(words)).replace("*", "")
        for days in (tool.REGISTERED_DAYS, tool.REGISTERED_EQUITY_DAYS):
            assert str(days[segment]) in line, (segment, line)


def test_the_docs_tool_section_says_what_the_code_judges():
    section = evidence().split("**第六十六輪 CK1 的假設**", 1)[1]
    section = section.split("#### 實作釋義", 1)[0]
    assert tool.DEGENERATE["CK1"] in section and tool.LIMITS["CK1"] in section
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[2:]):
        assert note[2:] in section, note
    assert "`VALIDATION_MIN_T`＝3.520" in section
    assert "t < 3.520 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round66_research.py" in section
    assert "本輪 1 個、累計 116 個" in section


def test_the_command_has_no_parameter_flags():
    flags = {o for action in tool._parser()._actions for o in action.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members", "--name-map",
        "--min-free-gb", "--coverage-only", "--hypotheses", "--exploration-report",
        "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


@pytest.mark.parametrize(
    "segment, t, verdict",
    [("validation", 2.0, "前瞻觀察"), ("validation", 3.5199, "前瞻觀察"),
     ("validation", 3.520, "通過"), ("exploration", 2.0, "探索通過"),
     ("exploration", 1.99, "沒有通過（探索段）")],
)  # fmt: skip
def test_the_verdicts(segment, t, verdict):
    min_t = tool.VALIDATION_MIN_T if segment == "validation" else tool.MIN_T
    excess = {"mean": 0.001, "t": t}
    assert ex.explore_judge(segment, 2000, True, excess, 0.0005, min_t) == verdict


# --- the hash -------------------------------------------------------------------------


def _another(*args):
    """Another source in place of a hashed function."""


def _swap(key: str, value):
    return {"CK1": {**tool.HYPOTHESES["CK1"], key: value}}


SEGMENTS = tool.SEGMENTS
CHANGES = [
    # 第 1 點
    (tool, "FIRST_SIGNAL", date(2015, 6, 30)),
    (tool, "EVENT_MONTH", 7),
    (tool, "MONTH_END_RULE", "no Saturday"),
    (tool, "SEGMENT_RULE", "carried into the next"),
    # 第 2、3、11 點 and the matching
    (tool, "MARK_TYPE", "1"),
    (tool, "KNOWN_RULE", "same_day"),
    (tool, "AVAILABLE_RULE", "the announcement"),
    (tool, "WINDOW_YEARS", 2),
    (tool, "WINDOW_RULE", "twelve months to T"),
    (tool, "OWNED", "instrument_id is not null"),
    (tool, "COMPANY_RULE", "split"),
    (tool, "JOIN_RULE", "from the transfer's day"),
    (tool, "MARK_TABLE", "patent_grants"),
    (tool, "MARK_FIELDS", tool.MARK_FIELDS[:-1]),
    (tool, "MARK_KEY", tool.MARK_KEY[::-1]),
    (tool, "MARKS_SHA256", "0" * 64),
    (tool, "MARKS_RULE", "by id"),
    *((tool, "REGISTERED_ROWS", {**tool.REGISTERED_ROWS, key: 1})
      for key in tool.REGISTERED_ROWS),
    (r64, "NAME_MAP_SHA256", "0" * 64),
    (r64, "NAME_MAP_GENERATED", "2026-12-14"),
    (r64, "SELF", "subsidiary"),
    # 第 4～6 點
    (tool, "STATEMENT_TABLE", "fundamental_snapshots"),
    (tool, "STATEMENT_SOURCE", "another"),
    (tool, "FISCAL", "quarter"),
    (tool, "Q4", "Q3"),
    (tool, "ASSETS", "equity_total"),
    (tool, "ASSETS_RULE", "the latest"),
    (tool, "RANK_KEY", "marks"),
    (tool, "MIN_MARKS", 3),
    (tool, "TRAT_RULE", "rounded"),
    (tool, "NAME_RULE", "any name"),
    (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
    (tool, "MISSING_RULE", "0"),
    # 第 7～10 點
    (tool, "HYPOTHESES", _swap("keys", (("trat", "low"),))),
    (tool, "HYPOTHESES", _swap("top", 30)),
    (tool, "HYPOTHESES", _swap("hold", 20)),
    (tool, "HYPOTHESES", _swap("start", ("date", date(2015, 6, 30)))),
    (tool, "ORDER", "by market"),
    (tool, "SHORT_RULE", "filled"),
    (tool, "WEIGHT", "1/n"),
    (tool, "SALE", "at the open"),
    (tool, "BENCHMARK", "TAIEX"),
    (tool, "SMALL_RULE", "of the population"),
    (tool, "SMALL_KEYS", (("assets", "high"),)),
    (tool, "SIZE_RULE", "< 0"),
    (tool, "SIZE_SENTENCE", "another"),
    (tool, "ACCOUNTS", tool.ACCOUNTS[:-1]),
    (tool, "SUBSET_RULE", "the first 50"),
    (tool, "JOIN_TRANSFERS", False),
    (tool, "CAPITAL_REDUCTION", False),
    (tool, "ADJUST_RULE", "raw"),
    (tool, "MIN_LOTS", 500),
    (tool, "LOAD_FROM", date(2004, 1, 1)),
    (tool, "LOAD_RULE", "from 2007"),
    (report, "LIMIT_BEFORE", 0.1),
    (report, "LIMIT_AFTER", 0.07),
    (report, "LIMIT_CHANGE", date(2015, 6, 2)),
    (report, "BENCHMARK_TYPES", ("stock",)),
    # the segments, the thresholds, the costs
    (tool, "SEGMENTS", {**SEGMENTS, "exploration": (None, date(2019, 12, 30))}),
    (tool, "SEGMENTS", {**SEGMENTS, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
    (tool, "MIN_SEGMENT_DAYS", {"exploration": 1, "validation": 1}),
    (tool, "MIN_T", 1.9),
    (tool, "VALIDATION_MIN_T", 3.518),
    (tool, "ROUND", 65),
    (tool, "ROUND_SIZE", 2),
    (tool, "CUMULATIVE", 115),
    (pr, "SLIPPAGE", 0.001),
    (pr, "FEE", 0.001),
    (pr, "TAX", 0.0015),
    (pr, "REDUCTION_RULE", "another"),
    (pr, "REDUCTION_TABLE", "halts"),
    (pr, "REDUCTION_REASONS", pr.REDUCTION_REASONS[:1]),
    (pr, "REDUCTION_FIELDS", pr.REDUCTION_FIELDS[::-1]),
    (r61, "PRODUCT_CODE", {}),
    (er, "LIMIT", Fraction(1, 20)),
    (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 20)),
    (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
    (lib, "LIQUIDITY_WINDOW", 19),
    (lib, "SHARES_PER_LOT", 100),
    (report, "PRODUCT_FACTOR_ACTIONS", ()),
    (report, "INDEX_SYMBOL", "TWII"),
    # the functions
    *((tool, name, _another) for name in (
        "load_marks", "marks_digest", "load_assets", "window_of", "marks_on", "assets_on",
        "signal_of", "ranked", "first_names", "names_of", "named_in", "on_day",
        "june_ends", "load", "segment_ends", "segment_window", "plan_ck1", "engines",
        "size_note", "_prerequisites", "run_portfolio",
    )),
    (tool.Mark, "known", _another),
    (tool.Inputs, "load", _another),
    (r61.Context, "quote", _another),
    *((r61, name, _another) for name in
      ("month_ends", "moved_ids", "_session_at", "joined_q4", "_day")),
    *((module, name, _another) for module, name in (
        (lib, "t_stat"), (lib, "universe"), (ex, "delisted_count"), (ex, "simulate_events"),
        (ex, "explore_judge"), (report, "excluded_ranges"), (report, "transfer_pairs"),
        (r42, "reduction_adjusted"), (r55, "taiex_days"), (r5, "order_key"),
        (pr, "tie_break"), (pr, "excess_metrics"), (pr, "reduction_prices"),
        (pr, "Reduction"), (r64, "read_name_map"),
    )),
    # listed only
    (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
    *((tool, "LISTED_RULES", {**tool.LISTED_RULES, name: "another"})
      for name in tool.LISTED_RULES),
    (tool, "FEW_MARKS", 1),
    (tool, "MORE_MARKS", 5),
    (tool, "VARIANTS", {}),
    (tool, "BIOTECH", "Semiconductor"),
    (tool, "TOP_INDUSTRIES", 5),
    (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
    (tool, "REGISTERED_EQUITY_DAYS", {**tool.REGISTERED_EQUITY_DAYS, "validation": 1153}),
    (tool, "REGISTERED_EVENTS", {}),
    (tool, "REGISTERED_SHARE", 0.2),
    (tool, "FEW_NAMES", 10),
    (tool, "CHECK_RULE", "none"),
    (tool, "ASKED_CHECKS", tool.ASKED_CHECKS[:-1]),
    (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
    (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
    *((module, "VERSION", 9) for module in (r55, r32, r65)),
    (r55, "aq2_order", _another),
    (r61, "bu1_names", _another),
    (r65, "orig_of", _another),
    (ms, "MEMBERS_SHA256", "0" * 64),
]  # fmt: skip


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    before = tool.definitions_sha256()
    files = []
    for name in ("EXCLUSIONS_PATH", "TRANSFER_LINKS_PATH"):
        path = tmp_path / f"{name}.json"
        path.write_bytes(getattr(report, name).read_bytes() + b"\n")
        files.append((report, name, path))
    for module, name, value in [*CHANGES, *files]:
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert tool.definitions_sha256() != before, (module.__name__, name)
    assert tool.definitions_sha256() == before


# read by a hashed function and not in the hash: why a verdict does not move
NOT_HASHED = {
    "evidence_lib.NAN": "not a number",
    "explore_research.MOPS_EVENT_TYPE": "the news, cleared as loaded",
    "explore_research.MOPS_SOURCE": "the news, cleared as loaded",
    "explore_research.TURNOVER_AVAILABLE": "the turnover, not used",
    "portfolio_research.TRADING_DAYS": "the year's figures, listed",
    "research_report.EXCLUSION_REASONS": "a check of the hashed file",
    "research_report.ROOT": "a path",
    "round66_research.POPULATION": "a label",
    "round66_research.RAW_DIR_NAME": "a folder",
    "round66_research.TAIEX": "a label",
    "round66_research.USED": "a segment's key, in SEGMENTS",
}


def _code_names(code: types.CodeType) -> set[str]:
    inner = [c for c in code.co_consts if isinstance(c, types.CodeType)]
    return set(code.co_names).union(*map(_code_names, inner))


def test_every_constant_a_hashed_function_reads_is_in_the_hash(monkeypatch):
    """Each upper-case global of each hashed function's module, changed by
    itself: the hash holds only the functions of the older rounds, so what
    they read must be there by value."""

    before = tool.definitions_sha256()
    read: dict[tuple[str, str], dict] = {}
    for function in tool.hashed_functions():
        code = getattr(function, "__code__", None)  # a class has none
        for name in _code_names(code) if code else ():
            names = function.__globals__
            if re.fullmatch(r"_?[A-Z][A-Z0-9_]+", name) and name in names:
                read[names["__name__"], name] = names
    assert len(read) > 20
    loose = []
    for (module, name), names in sorted(read.items(), key=lambda item: item[0]):
        with monkeypatch.context() as m:
            m.setitem(names, name, "another")
            try:
                same = tool.definitions_sha256() == before
            except (TypeError, AttributeError, KeyError, ValueError):
                same = False  # definitions() itself reads it
            if same:
                loose.append(f"{module}.{name}")
    assert sorted(loose) == sorted(NOT_HASHED), "\n".join(loose)


def test_the_older_rounds_own_changes_leave_the_hash(monkeypatch):
    """PR #1811 review: only what is used of a round is in; an open round's
    own later change does not ask for CK1's exploration again."""

    before = tool.definitions_sha256()
    monkeypatch.setattr(r64, "VERSION", 9)
    monkeypatch.setattr(r64, "HYPOTHESES", {})
    monkeypatch.setattr(r61, "VERSION", 9)
    monkeypatch.setattr(r61, "HYPOTHESES", {})
    monkeypatch.setattr(r65, "CUMULATIVE", 9)
    for module in (ex, ms, r5, r10, r14, r15, r32, r42, r50, r55, r61, r64, r65):
        if hasattr(module, "definitions_sha256"):
            monkeypatch.setattr(module, "definitions_sha256", lambda: "0" * 64)
    assert tool.definitions_sha256() == before


def test_the_hash_holds_the_products_factors_and_ticks(monkeypatch):
    """Each of round61_research.PRODUCT_CODE's by itself; that a changed file text changes them is test_round61_research's."""

    before, real = tool.definitions_sha256(), r61.product_sources
    names = set(real(r61.PRODUCT_CODE))
    assert {
        "app/strategies/levels.py:TICK_LADDERS",
        "app/strategies/levels.py:tick_ceil",
        "app/strategies/levels.py:tick_floor",
        "worker/pipeline.py:_corporate_action_factor",
    } <= names
    for name in names:
        with monkeypatch.context() as m:
            m.setattr(
                r61, "product_sources", lambda code: {**real(code), name: "another"}
            )
            assert tool.definitions_sha256() != before, name


def test_what_is_only_listed_is_marked_not_judged():
    features = tool.definitions()["features"]
    assert features["listed"]["judged"] is False
    judged = json.dumps(
        {k: v for k, v in features.items() if k != "listed"}, default=str
    )
    for rule in ("variants", "overlaps", "spearman", "share"):
        assert tool.LISTED_RULES[rule] not in judged, rule


def test_the_hash_is_the_same_from_the_command_line_and_an_import():
    """The file run as ``__main__`` (--help ends it, -i keeps its names) and
    imported (PR #1786 review 必修 1)."""

    done = subprocess.run(
        [sys.executable, "-B", "-i", str(RESEARCH / "round66_research.py"), "--help"],
        input="print('HASH', __name__, definitions_sha256())\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "backend"),
            "PYTHONIOENCODING": "utf-8",
        },
        timeout=120,
    )
    found = re.search(r"HASH (\S+) (\w+)", done.stdout)
    assert found, done.stderr[-2000:]
    assert found.groups() == ("__main__", tool.definitions_sha256())
