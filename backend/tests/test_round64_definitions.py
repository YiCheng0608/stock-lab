"""tools/research/round64_research.py: the registration and its hash (#1791).

The registered numbers are asserted as written in docs/spec/evidence.md
第六十四輪：CH1; the hash holds every value that changes a verdict, the same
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

from worker import patent_gazette as gz

lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("exit_research")
ex = _tool("explore_research")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r11 = _tool("round11_research")
r15 = _tool("round15_research")
r23 = _tool("round23_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r49 = _tool("round49_research")
r50 = _tool("round50_research")
r55 = _tool("round55_research")
r58 = _tool("round58_research")
r61 = _tool("round61_research")
tool = _tool("round64_research")
report = lib.research_report()
RESEARCH = ROOT / "tools" / "research"
pytestmark = pytest.mark.usefixtures("one_source")


def evidence() -> str:
    return (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")


def registration() -> str:
    return evidence().split("### 第六十四輪：CH1", 1)[1].split("\n### ", 1)[0]


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    assert list(tool.HYPOTHESES) == ["CH1"]
    ch1 = tool.HYPOTHESES["CH1"]
    assert (ch1["engine"], ch1["rule"], ch1["hold"]) == (
        "events",
        "month_end",
        "next_event",
    )
    assert ch1["keys"] == (("group_ret", "high"),) and ch1["top"] == 20
    assert ch1["start"] == ("date", date(2014, 4, 30))
    assert ch1["short"] == "cash, not filled"
    for path in RESEARCH.glob("*_research.py"):
        if path.stem != "round64_research":
            # registered there: a later round may name CH1 in its overlaps
            text = path.read_text(encoding="utf-8")
            assert not re.search(r'"CH1"\s*:', text), path.stem


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        64,
        1,
        114,
    )
    assert (tool.MIN_T, tool.VALIDATION_MIN_T) == (2.0, 3.516)
    assert round(ex.validation_min_t(114), 3) == 3.516
    assert tool.SEGMENTS == ex.SEGMENTS and tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert (tool.REGISTRATION_COMMIT, tool.DESIGN) == ("5440709a", "1791")
    assert (tool.MIN_LOTS, tool.JOIN_TRANSFERS, tool.CAPITAL_REDUCTION) == (
        1000.0,
        True,
        True,
    )
    assert (tool.MIN_OWNERSHIP, tool.OWNERSHIP_DIGITS) == (0.2, 6)
    assert (tool.MAX_YEARS, tool.MIN_RELATED) == (2, 1)
    assert tool.FINANCIAL_FORMATS == ("bd", "basi", "fh", "ins")
    assert tool.OVERLAPS == ("CE1", "BL1", "L4", "M1", "BX3", "OWN")
    assert tool.overlap_versions() == {}
    section = registration()
    assert tool.NAME_MAP_SHA256 in section and tool.NAME_MAP_GENERATED in section


def test_the_registered_tables_are_the_docs():
    lines = registration().replace(",", "").splitlines()
    for year, row in tool.REGISTERED_YEARS.items():
        line = next(x for x in lines if x.startswith(f"| {year} |"))
        numbers = [int(n) for n in re.findall(r"\d+", line)[1:]]
        shares = [round(100 * v) for v in row[-2:]]
        assert numbers == [*row[:-2], *shares], year
    for segment, words in (("exploration", "| 探索 |"), ("validation", "| 驗證 |")):
        line = next(x for x in lines if x.startswith(words))
        days, count = tool.REGISTERED_DAYS[segment], tool.REGISTERED_EVENTS[segment][0]
        assert f"| {days}（" in line and f"| {count}" in line


def test_the_docs_tool_section_says_what_the_code_judges():
    section = evidence().split("**第六十四輪 CH1 的假設**", 1)[1]
    section = section.split("#### 實作釋義", 1)[0]
    assert tool.DEGENERATE["CH1"] in section and tool.LIMITS["CH1"] in section
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[2:]):
        assert note[2:] in section, note
    assert "`VALIDATION_MIN_T`＝3.516" in section
    assert "t < 3.516 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round64_research.py" in section
    assert "本輪 1 個、累計 114 個" in section


def test_the_command_has_no_parameter_flags():
    flags = {o for action in tool._parser()._actions for o in action.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members", "--name-map",
        "--min-free-gb", "--coverage-only", "--hypotheses", "--exploration-report",
        "--exploration-sha256", "--exploration-url",
    }  # fmt: skip


@pytest.mark.parametrize(
    "segment, t, verdict",
    [("validation", 2.0, "前瞻觀察"), ("validation", 3.5159, "前瞻觀察"),
     ("validation", 3.516, "通過"), ("exploration", 2.0, "探索通過"),
     ("exploration", 1.99, "沒有通過（探索段）")],
)  # fmt: skip
def test_the_verdicts(segment, t, verdict):
    min_t = tool.VALIDATION_MIN_T if segment == "validation" else tool.MIN_T
    excess = {"mean": 0.001, "t": t}
    assert ex.explore_judge(segment, 2000, True, excess, 0.0005, min_t) == verdict


# --- the hash -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module", [ex, ms, r11, r42, r49, r50, r55, r58], ids=lambda m: m.__name__
)
def test_the_tools_ch1_reads_are_the_ledgers(module):
    """AC-1: the hashes CH1 reads are the ones in the public ledger."""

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
    return {"CH1": {**tool.HYPOTHESES["CH1"], key: value}}


SEGMENTS = tool.SEGMENTS
CHANGES = [
    # 第 1 點
    (tool, "FIRST_SIGNAL", date(2014, 5, 30)),
    (tool, "MONTH_END_RULE", "no Saturday"),
    (tool, "SEGMENT_RULE", "from the T before"),
    # 第 2、3 點, Q1 and Q3
    (tool, "INVESTEE_TABLE", "xbrl_mainland_investees"),
    (tool, "INVESTEE_COLUMNS", tool.INVESTEE_COLUMNS[:-1]),
    (tool, "FISCAL_PERIOD", "Q2"),
    (tool, "MAX_YEARS", 3),
    (tool, "TABLE_RULE", "the first announcement"),
    (tool, "FINANCIAL_FORMATS", ("bd", "basi", "fh")),
    (tool, "FINANCIAL_RULE", "back to the table before"),
    (tool, "JOIN_RULE", "both tables summed"),
    # 第 4 點, Q2 and Q6
    (tool, "NAME_MAP_SHA256", "0" * 64),
    (tool, "NAME_MAP_GENERATED", "2027-01-01T00:00:00"),
    (tool, "NAME_RULE", "the longer name first"),
    (tool, "SELF", "subsidiary"),
    (tool, "COMPANY", "廠"),
    (tool, "LIMITED", "無限公司"),
    (tool, "FULL", "有限公司"),
    (tool, "SYMBOL_RULE", "the newest"),
    (gz, "VARIANTS", {}),
    (gz, "MAINLAND_PREFIX", ""),
    # 第 5、6 點 and Q4
    (tool, "MIN_OWNERSHIP", 0.5),
    (tool, "OWNERSHIP_DIGITS", 4),
    (tool, "HOLDING_RULE", "NULL is 0"),
    (tool, "NO_SECOND_LAYER_RULE", "two layers"),
    (tool, "RELATED_RULE", "co-investors too"),
    # 第 7、8 點
    (tool, "RETURN_RULE", "20 sessions"),
    (tool, "MIN_RELATED", 2),
    (tool, "GROUP_RULE", "0 for a missing one"),
    (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
    (tool, "MISSING_RULE", "0"),
    (tool, "RANK_KEY", "ret"),
    # 第 9～11 點
    (tool, "HYPOTHESES", _swap("keys", (("group_ret", "low"),))),
    (tool, "HYPOTHESES", _swap("top", 30)),
    (tool, "HYPOTHESES", _swap("hold", 20)),
    (tool, "HYPOTHESES", _swap("start", ("date", date(2014, 5, 30)))),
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
    (tool, "VALIDATION_MIN_T", 3.513),
    (tool, "ROUND_SIZE", 2),
    (tool, "CUMULATIVE", 113),
    (pr, "SLIPPAGE", 0.001),
    (pr, "FEE", 0.001),
    (pr, "TAX", 0.0015),
    (pr, "REDUCTION_RULE", "another"),
    (pr, "reduction_prices", _another),
    (pr, "Reduction", _another),
    (r61, "PRODUCT_CODE", {}),
    (er, "LIMIT", Fraction(1, 20)),
    (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
    # the imported tools and the shared constants
    *((module, "VERSION", 9) for module in (ex, ms, r5, r10, r11, r15, r23, r37, r42, r49,
                                            r50, r55, r58, r61)),
    (lib, "LIQUIDITY_WINDOW", 19),
    (lib, "SHARES_PER_LOT", 100),
    (report, "PRODUCT_FACTOR_ACTIONS", ()),
    (report, "INDEX_SYMBOL", "TWII"),
    # the functions
    *((tool, name, _another) for name in (
        "read_name_map", "full_name", "symbol_owners", "owner_on", "load_filings", "filing_of",
        "filing_on", "links_on", "link", "group_ret", "load",
        "month_returns", "segment_ends", "segment_window", "plan_ch1", "engines",
        "_prerequisites", "run_portfolio",
    )),
    *((tool.Names, name, _another) for name in ("__init__", "on", "match")),
    (tool.Inputs, "load", _another),
    (r61.Context, "quote", _another),
    *((tool.Links, name, _another) for name in ("direct", "related")),
    *((r61, name, _another) for name in (
        "month_ends", "previous_end", "month_return", "moved_ids", "_session_at",
    )),
    *((gz, name, _another) for name in ("normalize", "NameEntry", "entry_of", "_day")),
    *((module, name, _another) for module, name in (
        (lib, "t_stat"), (lib, "universe"), (ex, "delisted_count"), (ex, "simulate_events"),
        (ex, "explore_judge"), (report, "excluded_ranges"), (report, "transfer_pairs"),
        (r42, "reduction_adjusted"),
    )),
    # listed only
    (tool, "SUBSET_RULE", "the first 50"),
    (tool, "OTHER_TOP", 10),
    (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
    (tool, "LISTED_RULES", {**tool.LISTED_RULES, "group": "the parent's"}),
    (tool, "TOP_GROUPS", 3),
    (tool, "TOP_INDUSTRIES", 5),
    (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
    (tool, "REGISTERED_YEARS", {}),
    (tool, "REGISTERED_SHARE", 0.2),
    (tool, "REGISTERED_PAIRS_OVER_1", 2),
    (tool, "FEW_NAMES", 10),
    (tool, "CHECK_RULE", "none"),
    (tool, "ASKED_CHECKS", tool.ASKED_CHECKS[:-1]),
    (tool, "OVERLAP_NOTE", {**tool.OVERLAP_NOTE, "private": "public"}),
    (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
    (tool, "ce1_names", _another),
    (ms, "MEMBERS_SHA256", "0" * 64),
    (r49, "MAP_SHA256", "0" * 64),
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
    for rule in ("group", "same_industry", "spearman"):
        assert tool.LISTED_RULES[rule] not in judged, rule


def test_the_hash_is_the_same_from_the_command_line_and_an_import():
    """The file run as ``__main__`` (--help ends it, -i keeps its names) and
    imported (PR #1786 review 必修 1)."""

    done = subprocess.run(
        [sys.executable, "-B", "-i", str(RESEARCH / "round64_research.py"), "--help"],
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
