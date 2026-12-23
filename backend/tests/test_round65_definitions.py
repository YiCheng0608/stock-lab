"""tools/research/round65_research.py: the registration and its hash (#1810).

The registered numbers are asserted as written in docs/spec/evidence.md
第六十五輪：CJ1; the hash holds every value that changes a verdict, the same
from the command line and an import.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path

import pytest
from test_round64_links import ROOT, _tool, one_source  # noqa: F401

lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("exit_research")
ex = _tool("explore_research")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r20 = _tool("round20_research")
r23 = _tool("round23_research")
r32 = _tool("round32_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r50 = _tool("round50_research")
r55 = _tool("round55_research")
r61 = _tool("round61_research")
r64 = _tool("round64_research")
tool = _tool("round65_research")
report = lib.research_report()
RESEARCH = ROOT / "tools" / "research"
pytestmark = pytest.mark.usefixtures("one_source")


def evidence() -> str:
    return (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")


def registration() -> str:
    return evidence().split("### 第六十五輪：CJ1", 1)[1].split("\n### ", 1)[0]


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    assert list(tool.HYPOTHESES) == ["CJ1"]
    cj1 = tool.HYPOTHESES["CJ1"]
    assert (cj1["engine"], cj1["rule"], cj1["hold"]) == (
        "events",
        "june_end",
        "next_event",
    )
    assert cj1["keys"] == (("orig", "high"),) and cj1["top"] == 20
    assert cj1["start"] == ("date", date(2013, 6, 28))
    assert cj1["short"] == "cash, not filled"
    for path in RESEARCH.glob("*_research.py"):
        if path.stem != "round65_research":
            # registered there: a later round may name CJ1 in its overlaps
            text = path.read_text(encoding="utf-8")
            assert not re.search(r'"CJ1"\s*:', text), path.stem


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        65,
        1,
        115,
    )
    assert (tool.MIN_T, tool.VALIDATION_MIN_T) == (2.0, 3.518)
    assert round(ex.validation_min_t(115), 3) == 3.518
    assert tool.SEGMENTS == ex.SEGMENTS and tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert (tool.REGISTRATION_COMMIT, tool.DESIGN) == ("a1d32f22", "1810")
    assert (tool.MIN_LOTS, tool.JOIN_TRANSFERS, tool.CAPITAL_REDUCTION) == (
        1000.0,
        True,
        True,
    )
    assert (tool.WINDOW_YEARS, tool.MIN_PATENTS, tool.DIGITS) == (5, 5, 10)
    assert (tool.PATENT_TYPE, tool.SCHEME) == ("utility", "cpc_current")
    assert (tool.LEFT_OUT_SECTION, tool.SPLIT_PREFIX, tool.SPLIT_FROM) == (
        "Y",
        "H10",
        "H01L",
    )
    assert tool.REGISTERED_CLASSES == (True, True)
    assert tool.OVERLAPS == ("CE1", "AQ2", "AB1", "BU1")
    assert tool.overlap_versions() == {}


def test_the_registered_tables_are_the_docs():
    lines = registration().replace(",", "").splitlines()
    for day, row in tool.REGISTERED_EVENTS.items():
        line = next(x for x in lines if x.startswith(f"| {day} |"))
        cells = [c.strip() for c in line.strip("|").split("|")][1:]
        *numbers, industries, top, repeat, bu1 = row
        expected = [f"{n:g}" for n in numbers]
        expected.append(f"{industries}（{'、'.join(map(str, top))}）")
        expected += ["—" if n is None else str(n) for n in (repeat, bu1)]
        assert cells == expected, day
    for segment, words in (("exploration", "| 探索 |"), ("validation", "| 驗證 |")):
        line = next(x for x in lines if x.startswith(words)).replace("*", "")
        days, equity = (
            tool.REGISTERED_DAYS[segment],
            tool.REGISTERED_EQUITY_DAYS[segment],
        )
        assert f"| {days} | {equity}（" in line


def test_the_registered_rows_are_research_dbs():
    text = (ROOT / "docs" / "ops" / "RESEARCH_DB.md").read_text(encoding="utf-8")
    for table, n in tool.REGISTERED_ROWS.items():
        assert f"`{table}` {n:,}" in text, table


def test_the_docs_write_the_matching_down():
    """決定 7984341234: how the rows are joined, so another can compute it."""

    section = registration()
    assert tool.ASSIGNEE_SHA256 in section and re.fullmatch(
        r"[0-9a-f]{64}", tool.ASSIGNEE_SHA256
    )
    assert (
        "`<patent_id>|<assignee_sequence>|<instrument_id>|<parent_instrument_id>`"
        in (section)
    )


def test_the_docs_tool_section_says_what_the_code_judges():
    section = evidence().split("**第六十五輪 CJ1 的假設**", 1)[1]
    section = section.split("#### 實作釋義", 1)[0]
    assert tool.DEGENERATE["CJ1"] in section and tool.LIMITS["CJ1"] in section
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[2:]):
        assert note[2:] in section, note
    assert "`VALIDATION_MIN_T`＝3.518" in section
    assert "t < 3.518 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round65_research.py" in section
    assert "本輪 1 個、累計 115 個" in section


def test_the_command_has_no_parameter_flags():
    flags = {o for action in tool._parser()._actions for o in action.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members",
        "--min-free-gb", "--coverage-only", "--hypotheses", "--exploration-report",
        "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


@pytest.mark.parametrize(
    "segment, t, verdict",
    [("validation", 2.0, "前瞻觀察"), ("validation", 3.5179, "前瞻觀察"),
     ("validation", 3.518, "通過"), ("exploration", 2.0, "探索通過"),
     ("exploration", 1.99, "沒有通過（探索段）")],
)  # fmt: skip
def test_the_verdicts(segment, t, verdict):
    min_t = tool.VALIDATION_MIN_T if segment == "validation" else tool.MIN_T
    excess = {"mean": 0.001, "t": t}
    assert ex.explore_judge(segment, 2000, True, excess, 0.0005, min_t) == verdict


# --- the hash -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module", [ex, ms, r20, r32, r42, r50, r55], ids=lambda m: m.__name__
)
def test_the_tools_cj1_reads_are_the_ledgers(module):
    """AC-1: the hashes CJ1 reads are the ones in the public ledger."""

    ledger = json.loads((RESEARCH / "explore_ledger.json").read_text(encoding="utf-8"))
    found = {
        e["definitions_sha256"]
        for e in ledger["entries"]
        if e.get("tool", "explore_research") == module.__name__
        and e.get("version") == module.VERSION
    }
    assert found == {module.definitions_sha256()}


def _definitions_sha256(m: pytest.MonkeyPatch) -> str:
    """Each imported tool hashed once per changed value (#1758)."""

    for module in list(sys.modules.values()):
        if (
            "definitions_sha256" in getattr(module, "__dict__", {})
            and Path(module.__file__).parent == RESEARCH
        ):
            m.setattr(
                module, "definitions_sha256", functools.cache(module.definitions_sha256)
            )
    return tool.definitions_sha256()


def _another(*args):
    """Another source in place of a hashed function."""


def _swap(key: str, value):
    return {"CJ1": {**tool.HYPOTHESES["CJ1"], key: value}}


SEGMENTS = tool.SEGMENTS
CHANGES = [
    # 第 1 點
    (tool, "FIRST_SIGNAL", date(2014, 6, 30)),
    (tool, "EVENT_MONTH", 7),
    (tool, "MONTH_END_RULE", "no Saturday"),
    (tool, "SEGMENT_RULE", "carried into the next"),
    # 第 2、3、10 點 and the matching
    (tool, "PATENT_TYPE", "design"),
    (tool, "ALWAYS_AVAILABLE", "never"),
    (tool, "AVAILABLE_RULE", "the grant date"),
    (tool, "WINDOW_YEARS", 3),
    (tool, "WINDOW_RULE", "with T's year"),
    (tool, "OWNED", "a.instrument_id is not null"),
    (tool, "COMPANY_RULE", "split"),
    (tool, "JOIN_RULE", "from the transfer's day"),
    (tool, "PATENT_TABLE", "patent_grants"),
    (tool, "CITATION_COLUMNS", tool.CITATION_COLUMNS[:-1]),
    (tool, "ASSIGNEE_SHA256", "0" * 64),
    (tool, "ASSIGNEE_RULE", "the name map's"),
    *((tool, "REGISTERED_ROWS", {**tool.REGISTERED_ROWS, table: 1})
      for table in tool.REGISTERED_ROWS),
    # 第 4～6 點
    (tool, "SCHEME", "cpc_at_issue"),
    (tool, "LEFT_OUT_SECTION", "Z"),
    (tool, "SPLIT_PREFIX", "H11"),
    (tool, "SPLIT_FROM", "H01M"),
    (tool, "REGISTERED_CLASSES", (True, False)),
    (tool, "REGISTERED_CLASSES", (False, True)),
    (tool, "CLASS_RULE", "the first class"),
    (tool, "NO_VALUE_RULE", "0"),
    (tool, "MIN_PATENTS", 1),
    (tool, "DIGITS", 6),
    (tool, "ORIG_RULE", "the median"),
    (tool, "RANK_KEY", "citations"),
    (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
    (tool, "MISSING_RULE", "0"),
    # 第 7～9 點
    (tool, "HYPOTHESES", _swap("keys", (("orig", "low"),))),
    (tool, "HYPOTHESES", _swap("top", 30)),
    (tool, "HYPOTHESES", _swap("hold", 20)),
    (tool, "HYPOTHESES", _swap("start", ("date", date(2014, 6, 30)))),
    (tool, "ORDER", "by market"),
    (tool, "SHORT_RULE", "filled"),
    (tool, "WEIGHT", "1/n"),
    (tool, "SALE", "at the open"),
    (tool, "BENCHMARK", "TAIEX"),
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
    (tool, "VALIDATION_MIN_T", 3.516),
    (tool, "ROUND_SIZE", 2),
    (tool, "CUMULATIVE", 114),
    (pr, "SLIPPAGE", 0.001),
    (pr, "FEE", 0.001),
    (pr, "TAX", 0.0015),
    (pr, "REDUCTION_RULE", "another"),
    (pr, "REDUCTION_TABLE", "halts"),
    (pr, "REDUCTION_REASONS", pr.REDUCTION_REASONS[:1]),
    (pr, "REDUCTION_FIELDS", pr.REDUCTION_FIELDS[::-1]),
    (pr, "reduction_prices", _another),
    (pr, "Reduction", _another),
    (r61, "PRODUCT_CODE", {}),
    (er, "LIMIT", Fraction(1, 20)),
    (er, "LIMIT_BEFORE_WIDENING", Fraction(1, 20)),
    (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
    # the imported tools and the shared constants
    *((module, "VERSION", 9) for module in (ex, ms, r5, r10, r14, r15, r20, r23, r32, r37,
                                            r42, r50, r55, r61)),
    (lib, "LIQUIDITY_WINDOW", 19),
    (lib, "SHARES_PER_LOT", 100),
    (report, "PRODUCT_FACTOR_ACTIONS", ()),
    (report, "INDEX_SYMBOL", "TWII"),
    # the functions
    *((tool, name, _another) for name in (
        "class_of", "originality", "load_patents", "assignee_digest", "window_of",
        "patents_on", "orig_of", "ranked", "june_ends", "load", "segment_ends",
        "segment_window", "plan_cj1", "engines", "_prerequisites", "run_portfolio",
    )),
    (tool.Patent, "known", _another),
    (tool.Inputs, "load", _another),
    (r61.Context, "quote", _another),
    *((r61, name, _another) for name in ("month_ends", "moved_ids", "_session_at")),
    *((module, name, _another) for module, name in (
        (lib, "t_stat"), (lib, "universe"), (ex, "delisted_count"), (ex, "simulate_events"),
        (ex, "explore_judge"), (report, "excluded_ranges"), (report, "transfer_pairs"),
        (r42, "reduction_adjusted"),
    )),
    # listed only
    (tool, "SUBSET_RULE", "the first 50"),
    (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
    *((tool, "LISTED_RULES", {**tool.LISTED_RULES, name: "another"})
      for name in tool.LISTED_RULES),
    (tool, "OTHER_CLASSES", {}),
    (tool, "FEW_PATENTS", 5),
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
    (tool, "joined_statements", _another),
    (r64, "ce1_names", _another),
    (r64, "month_returns", _another),
    (r55, "aq2_order", _another),
    (r32, "other_names", _another),
    (r61, "bu1_names", _another),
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
            assert _definitions_sha256(m) != before, (module.__name__, name)
    with monkeypatch.context() as m:
        assert _definitions_sha256(m) == before


def test_ch1s_own_changes_leave_the_hash(monkeypatch):
    """PR #1811 review: CH1 is still open, and CJ1's exploration runs once."""

    before = tool.definitions_sha256()
    monkeypatch.setattr(r64, "VERSION", 9)
    monkeypatch.setattr(r64, "HYPOTHESES", {})
    monkeypatch.setattr(r64, "definitions_sha256", lambda: "0" * 64)
    assert tool.definitions_sha256() == before


def test_the_hash_holds_the_products_factors_and_ticks(monkeypatch):
    """Each of round61_research.PRODUCT_CODE's by itself, CE1's own hash held
    still; that a changed file text changes them is test_round61_research's."""

    _definitions_sha256(monkeypatch)
    before, real = tool.definitions_sha256.__wrapped__(), r61.product_sources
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
            assert tool.definitions_sha256.__wrapped__() != before, name


def test_what_is_only_listed_is_marked_not_judged():
    features = tool.definitions()["features"]
    assert features["listed"]["judged"] is False
    judged = json.dumps(
        {k: v for k, v in features.items() if k != "listed"}, default=str
    )
    for rule in ("main_classes", "other_classes", "overlaps", "spearman"):
        assert tool.LISTED_RULES[rule] not in judged, rule


def test_the_hash_is_the_same_from_the_command_line_and_an_import():
    """The file run as ``__main__`` (--help ends it, -i keeps its names) and
    imported (PR #1786 review 必修 1)."""

    done = subprocess.run(
        [sys.executable, "-B", "-i", str(RESEARCH / "round65_research.py"), "--help"],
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
