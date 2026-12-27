"""tools/research/round61_research.py: the registered CE1's runs (#1783).

The registered numbers are asserted as written in docs/spec/evidence.md
第六十一輪：CE1; the gate ("each once"), the refusals, the joined transfer and
the reports run on a synthetic copy (made-up values and fictional names) on a
compressed calendar: the segments and the floors are moved into the fixture's
sessions, everything else is the registered one.  The signal by hand is in
test_round61_signal.py.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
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
from test_round49_research import fixture_value, io_db

from app.models import (
    CorporateAction,
    Instrument,
    MarketBar,
    TradingHalt,
    UsPatent,
    UsPatentAssignee,
    UsPatentClass,
)

ROOT = Path(__file__).resolve().parents[2]
URL = "https://github.com/YiCheng0608/stock-lab/issues/1783#issuecomment-1"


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
im = _tool("industry_members")
ms = _tool("mainstream_research")
r5 = _tool("round5_research")
r10 = _tool("round10_research")
r11 = _tool("round11_research")
r14 = _tool("round14_research")
r15 = _tool("round15_research")
r23 = _tool("round23_research")
r37 = _tool("round37_research")
r42 = _tool("round42_research")
r49 = _tool("round49_research")
r50 = _tool("round50_research")
r55 = _tool("round55_research")
r58 = _tool("round58_research")
tool = _tool("round61_research")
report_tool = lib.research_report()


# --- the registration, as written -------------------------------------------------


def test_the_hypothesis_is_the_registration():
    assert list(tool.HYPOTHESES) == ["CE1"]
    ce1 = tool.HYPOTHESES["CE1"]
    assert (ce1["engine"], ce1["rule"], ce1["hold"]) == (
        "events",
        "month_end",
        "next_event",
    )
    assert ce1["keys"] == (("tech_ret", "high"),) and ce1["top"] == 20
    assert ce1["start"] == ("date", date(2013, 6, 28))
    assert ce1["short"] == "cash, not filled"
    for path in (ROOT / "tools" / "research").glob("*_research.py"):
        if path.stem != "round61_research":
            assert '"CE1"' not in path.read_text(encoding="utf-8"), path.stem


def test_the_round_and_the_thresholds():
    assert (tool.VERSION, tool.ROUND, tool.ROUND_SIZE, tool.CUMULATIVE) == (
        1,
        61,
        1,
        113,
    )
    assert (tool.MIN_T, tool.VALIDATION_MIN_T) == (2.0, 3.513)
    assert round(ex.validation_min_t(113), 3) == 3.513
    assert tool.SEGMENTS == ex.SEGMENTS and tool.MIN_SEGMENT_DAYS == ex.MIN_SEGMENT_DAYS
    assert (tool.REGISTRATION_COMMIT, tool.DESIGN) == ("daa5d781", "1783")
    assert tool.DECISION.endswith("issues/1779#issuecomment-7969526451")
    assert (tool.MIN_LOTS, tool.JOIN_TRANSFERS, tool.CAPITAL_REDUCTION) == (
        1000.0,
        True,
        True,
    )
    assert (tool.TURN_MONTH, tool.WINDOW_YEARS, tool.MIN_PEERS) == (6, 5, 5)
    assert (tool.PATENT_TYPE, tool.SCHEME) == ("utility", "cpc_current")
    assert tool.MISSING_ORDER == ("no_patents", "few_peers")
    assert tool.OVERLAPS == ("M1", "BL1", "L4", "BU1", "BX3", "OWN")
    assert tool.overlap_versions() == {}
    assert tool.REGISTERED_DAYS == {"exploration": 1601, "validation": 1153}
    assert len(tool.REGISTERED_COUNTS) == 12


def test_the_registered_table_is_the_docs():
    doc = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    section = doc.split("### 第六十一輪：CE1", 1)[1].split("\n#### ", 1)[0]
    numbers = section.replace(",", "")
    for day, row in tool.REGISTERED_COUNTS.items():
        line = next(x for x in numbers.splitlines() if x.startswith(f"| {day}"))
        assert [int(n) for n in re.findall(r"\d+", line)[5:11]] == list(row), day


def _definitions_sha256(m: pytest.MonkeyPatch) -> str:
    """Each imported tool hashed once per changed value (#1758)."""

    for module in list(sys.modules.values()):
        if (
            "definitions_sha256" in getattr(module, "__dict__", {})
            and Path(module.__file__).parent == ROOT / "tools" / "research"
        ):
            m.setattr(
                module, "definitions_sha256", functools.cache(module.definitions_sha256)
            )
    return tool.definitions_sha256()


def _another(*args):
    """Another source in place of a hashed function."""


def _swap(key: str, value):
    return {"CE1": {**tool.HYPOTHESES["CE1"], key: value}}


def test_the_definitions_hash_holds_every_value_the_verdicts_depend_on(
    monkeypatch, tmp_path
):
    before = tool.definitions_sha256()
    exclusions = tmp_path / "exclusions.json"
    exclusions.write_bytes(report_tool.EXCLUSIONS_PATH.read_bytes() + b"\n")
    links = tmp_path / "links.json"
    links.write_bytes(report_tool.TRANSFER_LINKS_PATH.read_bytes() + b"\n")
    segments, notes = tool.SEGMENTS, tool.OVERLAP_NOTE
    for module, name, value in (
        # 第 1、5 點 and Q1、Q2: the month ends, the window
        (tool, "FIRST_SIGNAL", date(2013, 7, 31)),
        (tool, "MONTH_END_RULE", "no Saturday"),
        (tool, "SEGMENT_RULE", "from the T before"),
        (tool, "TURN_MONTH", 7),
        (tool, "WINDOW_YEARS", 3),
        (tool, "WINDOW_RULE", "monthly"),
        # 第 2～4 點
        (tool, "PATENT_COLUMNS", {**tool.PATENT_COLUMNS, "us_patents": ()}),
        (tool, "PATENT_TYPE", "design"),
        (tool, "SCHEME", "cpc_at_issue"),
        (tool, "ALWAYS_AVAILABLE", "never"),
        (tool, "DATED_RULE", "same_day"),
        (tool, "AVAILABLE_RULE", "the grant date"),
        (tool, "COMPANY_RULE", "split"),
        (tool, "OWNED", "a.instrument_id is not null"),
        (tool, "CLASS_RULE", "every class"),
        # 第 6～9 點
        (tool, "SIMILARITY_RULE", "TECH over 0.1"),
        (tool, "PEER_RULE", "the population only"),
        (tool, "RETURN_RULE", "20 sessions"),
        (tool, "TECH_RULE", "all in the denominator"),
        (tool, "MIN_PEERS", 4),
        (tool, "MISSING_ORDER", tool.MISSING_ORDER[::-1]),
        (tool, "MISSING_RULE", "0"),
        (tool, "NO_FILTER_RULE", "no financials"),
        (tool, "RANK_KEY", "tech"),
        # 第 10～12 點
        (tool, "HYPOTHESES", _swap("keys", (("tech_ret", "low"),))),
        (tool, "HYPOTHESES", _swap("top", 30)),
        (tool, "HYPOTHESES", _swap("hold", 20)),
        (tool, "HYPOTHESES", _swap("start", ("date", date(2013, 7, 31)))),
        (tool, "ORDER", "by market"),
        (tool, "SHORT_RULE", "filled"),
        (tool, "WEIGHT", "1/n"),
        (tool, "SALE", "at the open"),
        (tool, "BENCHMARK", "TAIEX"),
        (tool, "JOIN_TRANSFERS", False),
        (tool, "JOIN_RULE", "from the transfer's day"),
        (tool, "CAPITAL_REDUCTION", False),
        (tool, "ADJUST_RULE", "raw"),
        (tool, "MIN_LOTS", 500),
        (tool, "LOAD_FROM", date(2004, 1, 1)),
        (tool, "LOAD_RULE", "from 2007"),
        (report_tool, "TRANSFER_LINKS_PATH", links),
        (report_tool, "EXCLUSIONS_PATH", exclusions),
        (report_tool, "LIMIT_BEFORE", 0.1),
        (report_tool, "LIMIT_AFTER", 0.07),
        (report_tool, "LIMIT_CHANGE", date(2015, 6, 2)),
        (report_tool, "BENCHMARK_TYPES", ("stock",)),
        # the segments and the thresholds
        (tool, "SEGMENTS", {**segments, "exploration": (None, date(2019, 12, 30))}),
        (tool, "SEGMENTS", {**segments, "validation": (date(2020, 1, 3), date(2024, 9, 27))}),
        (tool, "MIN_SEGMENT_DAYS", {"exploration": 1, "validation": 1}),
        (tool, "MIN_T", 1.9),
        (tool, "VALIDATION_MIN_T", 3.5),
        (tool, "ROUND_SIZE", 2),
        (tool, "CUMULATIVE", 112),
        (pr, "SLIPPAGE", 0.001),
        (pr, "FEE", 0.001),
        (pr, "TAX", 0.0015),
        (pr, "REDUCTION_RULE", "another"),
        (er, "LIMIT", Fraction(1, 20)),
        (er, "LIMIT_WIDENED_ON", date(2015, 6, 2)),
        # the imported tools
        *((module, "VERSION", 9) for module in (ex, ms, r5, r10, r11, r14, r15, r23, r37,
                                                r42, r49, r50, r55, r58)),
        # PR #1786 review 必修 2: the shared constants and the functions
        (lib, "LIQUIDITY_WINDOW", 19),
        (lib, "SHARES_PER_LOT", 100),
        (report_tool, "PRODUCT_FACTOR_ACTIONS", ()),
        (report_tool, "INDEX_SYMBOL", "TWII"),
        *((module, name, _another) for module, name in (
            (lib, "t_stat"), (tool, "technology_on"), (tool, "moved_ids"), (tool, "load"),
            (tool, "_session_at"), (tool, "_prerequisites"), (ex, "delisted_count"),
            (report_tool, "excluded_ranges"), (report_tool, "last_kept_bars"),
        )),
        (lib.Series, "is_suspended", _another),
        # listed only
        (tool, "SUBSET_RULE", "the first 50"),
        (tool, "BU1_SAME_DAY", False),
        (tool, "OTHER_TOP", 10),
        (tool, "OVERLAPS", tool.OVERLAPS[:-1]),
        (tool, "LISTED_RULES", {**tool.LISTED_RULES, "same_industry": "another"}),
        (tool, "MAIN_CLASS_RULE", "the largest code"),
        (tool, "GONE_KEYS", tool.GONE_KEYS[:-1]),
        (tool, "DELISTED_STATUSES", ("delisted",)),
        (tool, "TOP_INDUSTRIES", 5),
        (tool, "REGISTERED_DAYS", {**tool.REGISTERED_DAYS, "validation": 1152}),
        (tool, "REGISTERED_SHARE", 0.2),
        (tool, "FEW_NAMES", 10),
        (tool, "CHECK_RULE", "none"),
        (tool, "OVERLAP_NOTE", {**notes, "private": "public"}),
        (tool, "PICK_FIELDS", tool.PICK_FIELDS[:-1]),
        (ms, "MEMBERS_SHA256", "0" * 64),
        (r49, "MAP_SHA256", "0" * 64),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(module, name, value)
            assert _definitions_sha256(m) != before, (module.__name__, name)
    # the code: every function in hashed_functions is in by its source
    keys = tool.definitions()["sources"]
    assert {"round42_research.reduction_adjusted", "research_report.transfer_pairs",
            "round61_research.month_ends", "round61_research.segment_window",
            "explore_research.simulate_events", "evidence_lib.universe"} <= set(keys)  # fmt: skip
    for k in range(0, len(keys), 7):
        with monkeypatch.context() as m:
            functions = tool.hashed_functions()
            functions[k] = _swap  # another source
            m.setattr(tool, "hashed_functions", lambda: functions)
            assert _definitions_sha256(m) != before
    with monkeypatch.context() as m:
        assert _definitions_sha256(m) == before


# --- the product's code in the hash (#1801) ---------------------------------------

LEVELS, PIPELINE, SOURCES = (
    "app/strategies/levels.py",
    "worker/pipeline.py",
    "worker/sources.py",
)


def _changed(text: str, name: str) -> str:
    """``text`` with the top-level ``name`` changed: a function's first line
    of code, a constant's value."""

    lines = text.splitlines(keepends=True)
    for node in ast.parse(text).body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            at = node.body[0].lineno - 1
            return "".join([*lines[:at], "    another = 1\n", *lines[at:]])
        target = (
            getattr(node, "target", None)
            or (getattr(node, "targets", None) or [None])[0]
        )
        if isinstance(target, ast.Name) and target.id == name:
            head, tail = lines[: node.lineno - 1], lines[node.end_lineno :]
            return "".join([*head, f"{name} = ('another',)\n", *tail])
    raise AssertionError(name)


def test_the_hash_holds_the_products_factors_and_ticks(monkeypatch):
    """AC-1: each function and constant changed in the file's text; and the
    capital reductions' in portfolio_research."""

    code = {
        LEVELS: {"tick_ceil", "tick_floor", "_ladder", "_band", "_price", "TICK_LADDERS"},
        PIPELINE: {"_corporate_action_factor", "_explicit_price_factor",
                   "official_reference_factor", "_field_action_factor"},
        SOURCES: {"parse_number"},
    }  # fmt: skip
    for path, names in code.items():
        assert names <= set(tool.PRODUCT_CODE[path])
    _definitions_sha256(monkeypatch)  # the other tools' hashes once
    before, real = tool.definitions_sha256.__wrapped__(), tool._product_text
    for path, names in tool.PRODUCT_CODE.items():
        for name in names:
            with monkeypatch.context() as m:
                m.setattr(
                    tool, "_product_text",
                    lambda p: _changed(real(p), name) if p == path else real(p),
                )  # fmt: skip
                assert tool.definitions_sha256.__wrapped__() != before, (path, name)
    for owner, name in (
        (pr, "reduction_prices"), (pr, "Reduction"), (tool.Context, "quote"),
        (tool.Technology, "total"),
    ):  # fmt: skip
        with monkeypatch.context() as m:
            m.setattr(owner, name, _another)
            assert tool.definitions_sha256.__wrapped__() != before, name
    # a comment elsewhere in the file changes nothing
    with monkeypatch.context() as m:
        m.setattr(tool, "_product_text", lambda p: real(p) + "\n# another\n")
        assert tool.definitions_sha256.__wrapped__() == before


def test_the_product_names_a_hashed_one_uses_are_hashed():
    """The constants too, which a trace does not show: what a listed function
    or constant reads of its own module is listed; an imported one is listed
    under its own file or is named here."""

    elsewhere = {
        "ActionRecord", "CorporateAction",  # the ORM row and its collected form
        "parse_number",  # worker/sources.py
    }  # fmt: skip
    for path, names in tool.PRODUCT_CODE.items():
        tree = ast.parse(tool._product_text(path))
        own, imported = {}, set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                own[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = getattr(node, "targets", None) or [node.target]
                own.update({t.id: node for t in targets if isinstance(t, ast.Name)})
            elif isinstance(node, ast.ImportFrom) and (
                node.level or (node.module or "").split(".")[0] in ("app", "worker")
            ):
                imported.update(a.asname or a.name for a in node.names)
        for name in names:
            node = own[name]
            body = (
                [*node.body, node.args]
                if isinstance(node, ast.FunctionDef)
                else [node.value]
            )
            read = {
                n.id for part in body for n in ast.walk(part) if isinstance(n, ast.Name)
            }
            assert (read & set(own)) <= set(names), (path, name)
            assert (read & imported) <= elsewhere, (path, name)


# Ran on the way and is not in a verdict's numbers: name -> why.
NOT_JUDGED = {
    "round61_research": {
        "Context.panel": "a name for the panel",
        "gone_kind": "listed", "industry_shares": "listed", "june_counts": "listed",
        "main_class": "listed", "first_names": "the other lists",
        "gone_by_year": "listed", "_by_year": "listed", "_listed": "listed",
        "_started": "the other lists", "bu1_event": "the other lists",
        "joined_grants": "BU1's", "joined_q4": "BU1's", "off_share": "listed",
    },
    "round55_research": {"_summary": "listed", "load_grants": "BU1's", "load_q4": "BU1's"},
    "round50_research": {
        "industries_of": "listed", "_fillable": "listed", "_timed": "seconds",
    },
    "round49_research": {"read_map": "BL1's", "group_of_sector": "BL1's"},
    "round23_research": {"_timed": "seconds"},
    "round15_research": {
        "load_statuses": "listed", "_pick_row": "picks.csv", "_year": "listed",
    },
    "round10_research": {"overlap_share": "listed", "overlap_summary": "listed"},
    "round5_research": {"_window_facts": "the report's counts"},
    # ctx.groups: the industries and the other lists, not CE1's list
    "mainstream_research": dict.fromkeys(
        ("build_context", "read_members", "group_members", "members_path",
         "snapshot_on", "Context.panel", "group_of", "instrument_on"), "the industries",
    ),
    "industry_members": dict.fromkeys(
        ("definitions", "definitions_sha256", "group_id", "retroactive"),
        "the industries",
    ),
    "explore_research": {
        "_taiex": "listed", "_turnover": "listed", "win_rate": "listed",
        "start_index": "listed",
    },
    "portfolio_research": {
        "curve_metrics": "listed", "max_drawdown": "listed",
        "no_cash": "the win rate's (#1934)",
    },
    "evidence_lib": {
        "_load": "an import", "research_report": "an import",
        "connect_read_only": "the connection",
        "Series.<lambda>": "an empty array",
        "owner": "the chips' ids", "owners": "the chips' ids",
        "_load_chips": "CE1 reads no chip", "_load_revenues": "no revenue",
        "_load_quarters": "no EPS", "_joined_periods": "no EPS",
    },
    "research_report": {"connect_read_only": "the connection"},
    "read_db": dict.fromkeys(
        ("connect", "open_db", "_stamp", "_side_files", "_changed", "_check",
         "_ImmutableConnection"), "the connection",
    ),
    "app/json_storage.py": dict.fromkeys(
        ("json_reader", "read_stage", "stage_path"), "the connection"
    ),
    "app/models.py": {
        "_events_corrected_by_statement": "the news projection's hook on any session"
    },
    "app/packed_json.py": {"_register": "the connection"},
    "app/response_cache.py": dict.fromkeys(
        ("_after_cursor_execute", "_on_rollback"), "the API's hooks on any engine"
    ),
}  # fmt: skip


def test_every_function_the_verdict_runs_is_in_the_hash(copied, tmp_path, monkeypatch):
    """AC-2: the fixture's exploration traced from the load to the verdict, the
    other rounds' lists left out: a function of tools/research, backend/app or
    backend/worker that ran is hashed (itself or the one it is in) or in
    NOT_JUDGED.  A module's own body is its import."""

    for name in ("m1_names", "bl1_names", "l4_names", "bu1_names", "bx3_names"):
        monkeypatch.setattr(tool, name, lambda *a: set())
    monkeypatch.setattr(r49, "read_io", lambda db: None)
    backend, research = ROOT / "backend", ROOT / "tools" / "research"
    roots = tuple(str(p) for p in (research, backend / "app", backend / "worker"))
    # imported first: what a module runs as it is imported is not the run's
    from app.strategies import levels  # noqa: F401
    from worker import pipeline  # noqa: F401

    ran: set[tuple[str, str]] = set()

    def profile(frame, event, arg):
        code = frame.f_code
        if event == "call" and code.co_filename.startswith(roots):
            ran.add((code.co_filename, code.co_qualname))

    def traced():
        ctx = tool.load(copied, ms.members_path(copied), tool.LOAD_FROM,
                        SPANS["exploration"][1], tmp_path / "raw")  # fmt: skip
        return tool.run_portfolio(ctx, copied, "CE1", "exploration")

    sys.setprofile(profile)
    try:
        result = one_process(traced)
    finally:
        sys.setprofile(None)
    assert result["verdict"] != ex.UNDECIDED
    hashed = set(tool.definitions()["sources"])
    product = {
        f"{path}:{name}" for path, names in tool.PRODUCT_CODE.items() for name in names
    }

    def known(file: str, qualname: str) -> bool:
        parts = qualname.split(".")
        names = {".".join(parts[: k + 1]) for k in range(len(parts))}
        path = Path(file)
        if path.is_relative_to(research):
            key, listed = path.stem, {f"{path.stem}.{n}" for n in names} & hashed
        else:
            key = path.relative_to(backend).as_posix()
            listed = {f"{key}:{n}" for n in names} & product
        return bool(listed or names & set(NOT_JUDGED.get(key, ())))

    loose = sorted(
        f"{Path(f).relative_to(ROOT)}:{q}"
        for f, q in ran
        if not q.startswith("<") and not known(f, q)
    )
    assert loose == [], "\n".join(loose)
    # the reductions' and the ex-rights' factors and the ticks did run
    names = {q for _f, q in ran}
    assert {"reduction_prices", "Reduction.factor", "_corporate_action_factor",
            "official_reference_factor", "_field_action_factor", "tick_ceil",
            "tick_floor"} <= names  # fmt: skip


def test_the_hash_is_the_same_from_the_command_line_and_an_import():
    """PR #1786 review 必修 1: the file run as ``__main__`` (--help ends it,
    -i keeps its names) and imported."""

    path = ROOT / "tools" / "research" / "round61_research.py"
    done = subprocess.run(
        [sys.executable, "-B", "-i", str(path), "--help"],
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


@pytest.mark.parametrize(
    "module", [ex, ms, r11, r42, r49, r50, r55, r58], ids=lambda m: m.__name__
)
def test_the_tools_ce1_reads_are_the_ledgers(module):
    """AC-1: the hashes CE1 reads are the ones in the public ledger."""

    ledger = ROOT / "tools" / "research" / "explore_ledger.json"
    found = {
        e["definitions_sha256"]
        for e in json.loads(ledger.read_text(encoding="utf-8"))["entries"]
        if e.get("tool", "explore_research") == module.__name__
        and e.get("version") == module.VERSION
    }
    assert found == {module.definitions_sha256()}


def test_the_command_has_no_parameter_flags():
    flags = {o for action in tool._parser()._actions for o in action.option_strings}
    assert flags == {
        "-h", "--help", "--db", "--out", "--segment", "--members", "--min-free-gb",
        "--coverage-only", "--hypotheses", "--exploration-report", "--exploration-sha256",
        "--exploration-url",
    }  # fmt: skip


def test_the_docs_tool_section_says_what_the_code_judges():
    doc = (ROOT / "docs" / "spec" / "evidence.md").read_text(encoding="utf-8")
    section = doc.split("**第六十一輪 CE1 的假設**", 1)[1].split("#### 實作釋義", 1)[0]
    assert tool.DEGENERATE["CE1"] in section and tool.LIMITS["CE1"] in section
    assert any(tool.DEGENERATE["CE1"] in line for line in tool.COVERAGE_NOTES)
    for name, note in tool.OVERLAP_NOTE.items():
        assert note in section, name
    for note in (tool.COVERAGE_NOTES[0], *tool.COVERAGE_NOTES[2:]):
        assert note[2:] in section, note
    assert "`VALIDATION_MIN_T`＝3.513" in section
    assert "t < 3.513 判「前瞻觀察」，沒有 t 下限" in section
    assert "tools/research/round61_research.py" in section
    assert "本輪 1 個、累計 113 個" in section


@pytest.mark.parametrize(
    "segment, t, verdict",
    [("validation", 2.0, "前瞻觀察"), ("validation", 3.5129, "前瞻觀察"),
     ("validation", 3.513, "通過"), ("exploration", 2.0, "探索通過"),
     ("exploration", 1.99, "沒有通過（探索段）")],
)  # fmt: skip
def test_the_verdicts(segment, t, verdict):
    min_t = tool.VALIDATION_MIN_T if segment == "validation" else tool.MIN_T
    excess = {"mean": 0.001, "t": t}
    assert ex.explore_judge(segment, 2000, True, excess, 0.0005, min_t) == verdict


def judged(monkeypatch, delisted=1):
    """``run_portfolio`` on three sessions with the three accounts' equity
    given; the judge's arguments."""

    def engine(equity):
        return SimpleNamespace(equity=equity, invested=[0.5] * 3, positions=[],
                               counts=Counter(), bought=[0.0] * 3)  # fmt: skip

    accounts = (
        engine([1.02, 1.0098, 1.029996]),  # CE1: .02, -.01, .02
        engine([1.01, 1.01, 1.01]),  # the population: .01, 0, 0
        engine([1.0, 1.03, 1.03]),  # the sub-population: 0, .03, 0
    )
    days = [date(2013, 6, 28), date(2013, 7, 1), date(2013, 7, 2), date(2013, 7, 3)]
    panel = lib.Panel(days, {}, {}, {d: 100.0 for d in days}, {})
    ctx = SimpleNamespace(panel=panel, end=days[-1], seconds=Counter())
    calls = []
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 3))
    monkeypatch.setattr(tool, "plan_ce1", lambda *a, **k: tool.Plan())
    monkeypatch.setattr(tool, "engines", lambda *a: accounts)
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 3, "validation": 3})
    monkeypatch.setattr(ex, "delisted_count", lambda *a: delisted)
    monkeypatch.setattr(ex, "explore_judge", lambda *a: calls.append(a) or ex.PASSED)
    result = tool.run_portfolio(ctx, Path("x.db"), "CE1", "validation", min_t=3.513)
    return result, calls


def test_the_judge_gets_the_excess_over_the_population_and_ce1s_own_return(monkeypatch):
    """By hand: CE1 less the population is .01, -.01, .02: mean .02/3, sample
    variance (.0006 - 3(.02/3)^2)/2 = 7/30000, t = (.02/3)/sqrt(7/90000) =
    2/sqrt(7); CE1's own mean .01 (the population's is .01/3); over the
    sub-population the mean is .0 (.02, -.04, .02)."""

    result, calls = judged(monkeypatch)
    assert len(calls) == 1
    segment, days, delisted, excess, absolute, min_t = calls[0]
    assert (segment, days, delisted, min_t) == ("validation", 3, True, 3.513)
    assert excess["mean"] == pytest.approx(0.02 / 3)
    assert excess["t"] == pytest.approx(2 / 7**0.5)
    assert absolute == pytest.approx(0.01)
    assert result["excess"][tool.SUBSET]["mean"] == pytest.approx(0.0, abs=1e-12)
    assert result["verdict"] == ex.PASSED


def test_a_segment_without_a_delisted_company_is_not_judged(monkeypatch):
    result, calls = judged(monkeypatch, delisted=0)
    assert calls == [] and "excess" not in result
    assert (result["verdict"], result["reason"]) == (ex.UNDECIDED, "no_delisted")


# --- the synthetic copy ---------------------------------------------------------

FIRST_DAY, LAST_DAY = date(2012, 1, 2), date(2014, 12, 31)
STOCKS = range(1, 31)
NO_PATENTS, ALONE = 7, 8  # no patent; the only one of its class
DELISTED = {29: date(2013, 9, 16), 30: date(2014, 3, 14)}  # exploration, validation
OLD, NEW = 28, 31  # one transfer, joined: TPEx to 2013-08-14, TWSE from the 15th
MOVED = date(2013, 8, 15)
DIVIDEND = (3, date(2013, 7, 15), 0.9)
# a cash dividend with a subscription: the official reference decides (54 / 62)
EX_RIGHTS = (12, date(2013, 10, 15), "62.00", "54.00")
# (id, first stopped day, resumption, the close before, the reference): no bar
# in the stop, the factor 1.2 on the bars before it
REDUCTION = (11, date(2013, 9, 10), date(2013, 9, 17), "50.00", "60.00")
INDEX_ID = 90
MAKE_UP = date(2013, 11, 30)  # a Saturday session, November's last
CODES = ("H01L", "G06F", "H04L", "H05K")


def trading_days() -> list[date]:
    out, day = [], FIRST_DAY
    while day <= LAST_DAY:
        if (day.weekday() < 5 and (day.month, day.day) != (1, 1)) or day == MAKE_UP:
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = trading_days()


def noise(i: int, t: int) -> float:
    return hashlib.sha256(f"{i}:{t}".encode()).digest()[0] / 255.0 - 0.5


def closes(i: int) -> list[float]:
    i = OLD if i == NEW else i  # one company, one price
    out, previous = [], 50.0 + i
    for t in range(len(DAYS)):
        previous = round(previous * (1 + 0.0005 + 0.02 * noise(i, t)), 2)
        out.append(previous)
    return out


def exchange_of(i: int) -> str:
    return "TWSE" if i % 2 else "TPEx"  # NEW is odd, OLD even


def has_bar(i: int, day: date) -> bool:
    if i in DELISTED:
        return day <= DELISTED[i]
    if i == REDUCTION[0] and REDUCTION[1] <= day < REDUCTION[2]:
        return False
    return day < MOVED if i == OLD else i != NEW or day >= MOVED


def member_rows() -> list[list]:
    rows = []
    for day in (date(2013, 1, 2), date(2013, 9, 2)):
        for i in range(1, 29):
            code = "24" if i < 10 or i == OLD else "25" if i < 19 else "14"
            exchange = "TWSE" if i == OLD and day >= MOVED else exchange_of(i)
            label = im.GROUP_LABELS[exchange][code]
            rows.append(
                [day.isoformat(), exchange, code, "", label, im.group_id(label), f"ZX{i}",
                 f"N{i}", im.retroactive(exchange, code, day.isoformat())]
            )  # fmt: skip
    return sorted(rows)


def patent_rows() -> tuple[list[dict], list[dict], list[dict]]:
    patents, assignees, classes = [], [], []

    def add(pid, day, owners, code, kind="utility"):
        old = day < DAYS[0]
        patents.append(
            {"patent_id": pid, "patent_date": day, "patent_type": kind,
             "available_date": None if old else day + timedelta(days=2),
             "available_rule": tool.ALWAYS_AVAILABLE if old else tool.DATED_RULE,
             "source": "test", "raw_payload_id": 1, "data_as_of": LAST_DAY}
        )  # fmt: skip
        for n, (own, parent) in enumerate(owners):
            assignees.append({"patent_id": pid, "assignee_sequence": n, "instrument_id": own,
                              "parent_instrument_id": parent, "raw_payload_id": 1})  # fmt: skip
        for n, c in enumerate((code, "B60R")):
            classes.append({"patent_id": pid, "scheme": "cpc_current", "class_code": c,
                            "sequence": n, "raw_payload_id": 1})  # fmt: skip

    for year in range(2008, 2014):
        for i in STOCKS:
            if i == NO_PATENTS:
                continue
            for k in range(1 + (i + year) % 3):
                code = "A61K" if i == ALONE else CODES[(i * 3 + k * year) % len(CODES)]
                add(f"U{year}{i:02d}{k}", date(year, 1 + i % 12, 5), [(i, None)], code)
            add(f"D{year}{i:02d}", date(year, 2, 1), [(i, None)], "H01L", "design")
        add(f"N{year}", date(year, 3, 1), [(NEW, None), (OLD, None)], "H01L")
        add(f"S{year}", date(year, 4, 1), [(None, 5)], "G06F")
    return patents, assignees, classes


IO_TABLES = {
    (2010, r49.OLD_KIND): (date(2012, 6, 1), date(2012, 6, 1)),
    (2012, r49.OLD_KIND): (date(2013, 10, 1), date(2013, 10, 1)),
}
SWITCHES = tuple((v[0], year, kind) for (year, kind), v in IO_TABLES.items())
# the session after each file_date
STRICT = tuple((v[0] + timedelta(days=n), year, kind)
               for n, ((year, kind), v) in zip((3, 1), IO_TABLES.items()))  # fmt: skip


def build(path: Path) -> Path:
    io_db(path, {key: (day, file.isoformat(), fixture_value(key[0]))
                 for key, (day, file) in IO_TABLES.items()})  # fmt: skip
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        status = {**dict.fromkeys(DELISTED, "delisted"), OLD: "transferred"}
        db.execute(
            insert(Instrument),
            [{"id": i, "exchange": exchange_of(i), "symbol": f"ZX{OLD if i == NEW else i}",
              "name": f"虛構{OLD if i == NEW else i}號", "instrument_type": "stock",
              "status": status.get(i, "active")} for i in (*STOCKS, NEW)]
            + [{"id": INDEX_ID, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
                "instrument_type": "index", "status": "active"}],
        )  # fmt: skip
        bars = []

        def bar(i, day, open_, close, volume, **kw):
            bars.append(
                {"instrument_id": i, "trading_date": day, "open": open_,
                 "high": round(max(open_, close) * 1.004, 2),
                 "low": round(min(open_, close) * 0.996, 2), "close": close,
                 "adj_close": close, "volume": volume, "turnover": close * volume,
                 "turnover_status": "available", "source": "test", "is_suspended": False,
                 **kw}
            )  # fmt: skip

        for i in (*STOCKS, NEW):
            prices = closes(i)
            for t, day in enumerate(DAYS):
                if has_bar(i, day):
                    bar(
                        i, day, prices[max(t - 1, 0)], prices[t], 2_000_000 + 10_000 * i
                    )
        for t, day in enumerate(DAYS):
            bar(INDEX_ID, day, 7000.0 + 2 * t, 7000.0 + 2 * t, 0, source="twse_index")
        db.execute(insert(MarketBar), bars)
        iid, day, factor = DIVIDEND
        db.add(CorporateAction(instrument_id=iid, action_date=day, action_type="ex_dividend",
                               details_json={"price_factor": factor}, source="test"))  # fmt: skip
        iid, day, before, quote = EX_RIGHTS
        db.add(CorporateAction(instrument_id=iid, action_date=day, action_type="ex_dividend",
                               cash_dividend=2.0, source="test",
                               details_json={"除權息前收盤價": before, "除權息參考價": quote}))  # fmt: skip
        iid, start, resume, before, quote = REDUCTION
        db.add(TradingHalt(instrument_id=iid, exchange="TWSE", halt_start=start,
                           resume_date=resume, reason="capital_reduction", source="test",
                           endpoint="test", data_as_of=start.isoformat(),
                           collected_at=datetime(2026, 12, 12), raw_payload_id=1,
                           details_json={"停止買賣前收盤價格": before,
                                         "恢復買賣參考價": quote}))  # fmt: skip
        for model, rows in zip(
            (UsPatent, UsPatentAssignee, UsPatentClass), patent_rows()
        ):
            db.execute(insert(model), rows)
        db.commit()
    engine.dispose()
    target = path.parent.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(member_rows(), "2013-01", "2013-09"))
    return path


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("round61") / "stock.db")


def one_process(run):
    keys = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")
    saved = {key: os.environ.get(key) for key in keys}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# The exploration ends on its last T (listed, not bought); the validation in a
# month not over (June 2014 has no T in it).
SPANS = {
    "exploration": (None, date(2013, 12, 31)),
    "validation": (date(2014, 1, 2), date(2014, 6, 27)),
    "used": (date(2014, 6, 30), LAST_DAY),
}
EXPLORATION_T = ["2013-06-28", "2013-07-31", "2013-08-30", "2013-09-30", "2013-10-31",
                 "2013-11-30", "2013-12-31"]  # fmt: skip
VALIDATION_T = ["2014-01-31", "2014-02-28", "2014-03-31", "2014-04-30", "2014-05-30"]


def compressed(m: pytest.MonkeyPatch, tmp_path: Path, db: Path) -> None:
    floors = {"exploration": 30, "validation": 10}
    m.setattr(tool, "SEGMENTS", SPANS)
    m.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    m.setattr(ex, "MIN_SEGMENT_DAYS", floors)  # explore_judge's
    m.setattr(r49, "SWITCHES", SWITCHES)
    m.setattr(r49, "STRICT_SWITCHES", STRICT)
    m.setattr(ms, "MEMBERS_SHA256", ex.file_sha256(ms.members_path(db)))
    m.setattr(ex, "REPO_LEDGER", tmp_path / "repo-ledger.json")
    m.setattr(lib._load("backtest_research"), "daily_window_problem", lambda now: None)


def copy_of(db: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "copy"
    folder.mkdir()
    (folder / "research-db.json").write_text(
        '{"purpose": "research_history", "issue": 692}\n', encoding="utf-8"
    )
    shutil.copytree(db.parent / ms.MEMBERS_DIR[0], folder / ms.MEMBERS_DIR[0])
    return Path(shutil.copy(db, folder / "stock.db"))


def explore(db: Path, out: Path, *extra: str) -> int:
    chosen = [] if "--coverage-only" in extra else ["--hypotheses", "CE1"]
    return one_process(
        lambda: tool.main(["--db", str(db), "--out", str(out), "--segment",
                           "exploration", "--min-free-gb", "0", *chosen, *extra])
    )  # fmt: skip


def validate(db: Path, out: Path, report: Path | None, sha=None, url=URL) -> int:
    argv = ["--db", str(db), "--out", str(out), "--segment", "validation",
            "--min-free-gb", "0"]  # fmt: skip
    if report is not None:
        argv += ["--exploration-report", str(report), "--exploration-sha256",
                 sha or ex.file_sha256(report), "--exploration-url", url]  # fmt: skip
    return one_process(lambda: tool.main(argv))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def refused(capsys) -> list[str]:
    return json.loads(capsys.readouterr().out)["refused"]


@pytest.fixture
def copied(fixture_db, tmp_path, monkeypatch) -> Path:
    db = copy_of(fixture_db, tmp_path)
    compressed(monkeypatch, tmp_path, db)
    return db


@pytest.fixture(scope="module")
def explored_once(fixture_db, tmp_path_factory):
    base = tmp_path_factory.mktemp("explored")
    with pytest.MonkeyPatch.context() as m:
        db = copy_of(fixture_db, base)
        compressed(m, base, db)
        assert explore(db, base / "exploration") == 0
    return db, base / "exploration"


@pytest.fixture
def explored(explored_once, tmp_path, monkeypatch):
    db, out = explored_once
    folder = Path(shutil.copytree(db.parent, tmp_path / "copy"))
    copied_out = Path(shutil.copytree(out, tmp_path / "exploration"))
    compressed(monkeypatch, tmp_path, folder / db.name)
    return folder / db.name, copied_out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["CE1"]["verdict"] = ex.EXPLORATION_PASSED
    path = tmp_path / "passed.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def keep_hash(m: pytest.MonkeyPatch, report: Path) -> None:
    """The hash holds explore_judge's source: a test that replaces the judge
    (or asks many times) keeps the report's."""

    sha256 = read_json(report)["definitions_sha256"]
    assert tool.definitions_sha256() == sha256
    m.setattr(tool, "definitions_sha256", lambda: sha256)


def execute(db: Path, *sql: str) -> None:
    con = sqlite3.connect(db)
    for line in sql:
        con.execute(line)
    con.commit()
    con.close()


PUBLIC = ("explore.md", "explore.json", "summary.md", "tables.json", "equity.csv",
          "coverage.md", "coverage.json", "ledger-entries.json")  # fmt: skip
SEPARATOR = re.compile(r"^\|(?: *:?-+:? *\|)+$")


def assert_public(folder: Path) -> None:
    """範圍第 4 項: no symbol, name nor patent in the public files; every
    Markdown table's separator as wide as its header."""

    files = [p for p in sorted(folder.rglob("*")) if p.is_file()]
    text = "\n".join(p.read_text(encoding="utf-8") for p in files if p.name in PUBLIC)
    assert text and "虛構" not in text and not re.search(r"ZX\d+|U20\d{5}", text)
    for code in (*CODES, "A61K", "B60R"):
        assert code not in text
    assert {p.name for p in files} <= {*PUBLIC, "picks.csv", "trades.csv", "README.md"}
    tables = 0
    for path in (p for p in files if p.suffix == ".md"):
        lines = path.read_text(encoding="utf-8").splitlines()
        for head, line in zip(lines, lines[1:]):
            if head.startswith("|") and SEPARATOR.match(line):
                tables += 1
                assert head.count("|") == line.count("|"), (path.name, head)
    assert tables


# --- the runs -----------------------------------------------------------------------


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["round"], report["cumulative"]) == (
        "round61_research", "1783", 61, 113,
    )  # fmt: skip
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.513)
    row = report["hypotheses"]["CE1"]
    days = sum(date(2013, 7, 1) <= d <= SPANS["exploration"][1] for d in DAYS)
    assert row["window"]["days"] == row["days"] == days
    assert (row["window"]["event_days"], row["window"]["bought_days"]) == (7, 6)
    assert row["subset_excess"]["mean"] is not None and 0 < row["invested"] <= 1
    text = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 113 個" in text and "驗證段 t ≥ 3.513" in text
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["segment"], e["version"]) for e in entries
    ] == [("CE1", "round61_research", "exploration", 1)]
    summary = (out / "CE1" / "summary.md").read_text(encoding="utf-8")
    for key in ("literature", "events", "industries", "same_industry", "overlaps",
                "spearman", "gone", "subset", "invested"):  # fmt: skip
        assert tool.OVERLAP_NOTE[key] in summary, key
    assert tool.DEGENERATE["CE1"] in summary and tool.LIMITS["CE1"] in summary
    assert "只留在本機" in (out / "CE1" / "README.md").read_text(encoding="utf-8")
    picks = (out / "CE1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) == 1 + 20 * 6
    assert_public(out)
    events = read_json(out / "CE1" / "tables.json")["events"]
    assert [e["signal_date"] for e in events] == EXPLORATION_T  # the Saturday too
    assert events[-1]["bought"] is False and events[-1]["names"] == 20
    first = events[0]
    # 7 has no patent, 8 no peer; 28 and 31 are one company
    assert (first["members"], first["no_patents"], first["few_peers"]) == (30, 1, 1)
    assert (first["gone"]["delisted"], first["gone"]["joined"]) == (2, 1)
    for name in ("M1", "BL1", "L4", "BX3", "OWN"):
        assert first["overlap"][name] is not None, name
    assert first["overlap"]["BU1"] is None  # from 2016 on


def test_the_joined_transfer_is_one_company_before_its_day(copied, tmp_path):
    """決定 7970412031 補充第 1 點: on a T before the transfer the new id is in
    the population, CE1's values, the industries and M1's, L4's and BL1's
    groups, never without an industry."""

    end = date(2013, 7, 31)
    calls = []
    real = pr.load_market

    def spy(*args, **kwargs):
        calls.append(kwargs.get("capital_reduction"))
        return real(*args, **kwargs)

    pr.load_market = spy
    try:
        ctx = one_process(
            lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM, DAYS[-1],
                              tmp_path / "raw")
        )  # fmt: skip
    finally:
        pr.load_market = real
    assert calls == [True]
    assert OLD not in ctx.panel.series and NEW in ctx.panel.series
    at = ctx.panel.sessions.index(end)
    members = lib.universe(ctx.panel, end, tool.MIN_LOTS)
    assert NEW in {item.instrument_id for item, _k in members}
    groups = ms.group_members(ctx.groups, end)[0]
    mine = [g for g, ids in groups.items() if NEW in ids]
    assert len(mine) == 1
    assert tool.industries_of(ctx, end, [NEW])["unknown"] == 0
    m1 = ms.signal_day(ctx.groups, at)
    assert NEW in m1.universe and m1.selectable == 28  # 1 .. 27 and 31
    bl1 = r49.signal_day(ctx, at)
    assert NEW in bl1.comps and NEW not in bl1.reasons
    assert NEW in r49.values_of(bl1, ctx.io.on(end))[0]
    l4 = r11.industry_day(ctx, r11.HYPOTHESES["L4"], end, members)
    follow = l4.follow[NEW]
    assert follow.groups == 1
    # one company: its patents and the old id's
    assert all(OLD not in p.companies for p in ctx.patents)
    ends = tool.month_ends(tool.taiex_days(ctx), ctx.end)
    tech = tool.technology_on(ctx, ends, end)
    assert OLD not in tech.counts and tech.counts[NEW]
    # the month of the transfer: May's … August's return across the join
    prices, item = closes(NEW), ctx.panel.series[NEW]
    before, day = date(2013, 7, 31), date(2013, 8, 30)
    assert tool.month_return(item, before, day) == pytest.approx(
        prices[DAYS.index(day)] / prices[DAYS.index(before)] - 1
    )
    # 第 8 點: the month's return holds the dividend (factor 0.9)
    iid, _day, factor = DIVIDEND
    prices = closes(iid)
    a, b = DAYS.index(date(2013, 6, 28)), DAYS.index(date(2013, 7, 31))
    assert tool.month_return(ctx.panel.series[iid], DAYS[a], DAYS[b]) == pytest.approx(
        prices[b] / (prices[a] * factor) - 1
    )
    # and the official reference of an ex-right, and a capital reduction (#1801)
    for iid, before, day, factor in (
        (EX_RIGHTS[0], date(2013, 9, 30), date(2013, 10, 31), 54 / 62),
        (REDUCTION[0], date(2013, 8, 30), date(2013, 9, 30), 60 / 50),
    ):
        prices = closes(iid)
        a, b = DAYS.index(before), DAYS.index(day)
        value = tool.month_return(ctx.panel.series[iid], before, day)
        assert value == pytest.approx(prices[b] / (prices[a] * factor) - 1), iid


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("CE1 already in" in line for line in refused(capsys))
    assert not (out.parent / "again").exists()


def test_the_validation_needs_a_published_exploration_report(
    explored, tmp_path, capsys
):
    db, out = explored
    report = out / "explore.json"
    capsys.readouterr()
    for kwargs, words in (
        ({"report": None}, "needs --exploration-report"),
        ({"report": report, "sha": "0" * 64}, "not the published one"),
        ({"report": report, "url": "https://example.com/x"}, "--exploration-url"),
    ):
        assert validate(db, tmp_path / "v", **kwargs) == 2
        assert any(words in line for line in refused(capsys)), words
    assert not (tmp_path / "v").exists()


def test_the_validation_runs_once_and_the_used_only_when_passed(
    explored, tmp_path, monkeypatch, capsys
):
    """One panel at a time: the validation's is gone before the used one."""

    db, out = explored
    report = passed_report(out, tmp_path)
    real_load, real_judge = tool.load, ex.explore_judge
    loads: list[tuple] = []

    def spy(db, members, start, end, raw_dir):
        alive = [ref() is not None for _e, ref, _a in loads]
        ctx = real_load(db, members, start, end, raw_dir)
        loads.append((end, weakref.ref(ctx.panel), alive))
        return ctx

    thresholds = []

    def judge(*args):
        thresholds.append(args[-1])
        real_judge(*args)
        return ex.PASSED

    keep_hash(monkeypatch, report)
    order: list = []
    real_write = ex.write_ledger

    def write(path, entries):
        order.append([e["status"] for e in entries if e["segment"] == "validation"])
        real_write(path, entries)

    def loading(*args):
        order.append("load")
        return spy(*args)

    monkeypatch.setattr(ex, "write_ledger", write)
    monkeypatch.setattr(tool, "load", loading)
    monkeypatch.setattr(ex, "explore_judge", judge)
    assert validate(db, tmp_path / "v", report) == 0
    assert thresholds == [3.513]
    # the one run is in the ledger before any validation data is read
    assert order[:3] == [["started"], "load", ["finished"]]
    assert [end for end, _r, _a in loads] == [SPANS["validation"][1], LAST_DAY]
    assert loads[1][2] == [False]
    body = read_json(tmp_path / "v" / "explore.json")
    assert list(body["used"]) == ["CE1"] and body["read_until"] == "2014-06-27"
    tables = read_json(tmp_path / "v" / "CE1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == VALIDATION_T
    assert {e["vector_date"] for e in tables["events"]} == {"2013-06-28"}
    used = read_json(tmp_path / "v" / "CE1" / "used" / "tables.json")
    assert used["events"][0]["vector_date"] == "2014-06-30"
    assert_public(tmp_path / "v")
    capsys.readouterr()
    assert validate(db, tmp_path / "v2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))


def test_a_validation_not_passed_loads_no_used_segment(explored, tmp_path, monkeypatch):
    db, out = explored
    real, ends = tool.load, []

    def spy(*args):
        ends.append(args[3])
        return real(*args)

    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(ex, "explore_judge", lambda *a: ex.FORWARD_WATCH)
    monkeypatch.setattr(tool, "load", spy)
    assert validate(db, tmp_path / "v", passed_report(out, tmp_path)) == 0
    assert ends == [SPANS["validation"][1]]
    text = (tmp_path / "v" / "explore.md").read_text(encoding="utf-8")
    assert "前瞻觀察" in text and "t < 3.513（沒有 t 下限）" in text


def test_coverage_only_has_no_return_and_the_explorations_counts(
    copied, explored_once, tmp_path
):
    out = tmp_path / "coverage"
    assert explore(copied, out, "--coverage-only") == 0
    assert sorted(p.name for p in out.iterdir() if p.is_file()) == [
        "coverage.json", "coverage.md",
    ]  # fmt: skip
    body = read_json(out / "coverage.json")
    dumped = json.dumps(body, ensure_ascii=False)
    for word in ("excess", "absolute", "verdict", "equity", '"curves"'):
        assert word not in dumped, word
    assert_public(out)
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert (
        list(body["segments"]) == ["exploration"] and body["segment"] == "exploration"
    )
    part = body["segments"]["exploration"]
    row = part["hypotheses"]["CE1"]
    assert set(part["load_seconds_parts"]) == {
        "panel",
        "patents",
        "bu1",
        "io",
        "members",
    }
    assert set(row["seconds"]) >= {"plan", "vectors", "tech_ret", "M1", "BL1", "L4", "BU1",
                                   "BX3"}  # fmt: skip
    assert part["adjusted"]["joined"] == 1
    assert {k: part["checks"][k] for k in tool.ASKED_CHECKS} == dict.fromkeys(
        tool.ASKED_CHECKS, 0
    )
    q = row["questions"]
    assert q["events"][0] == [7, "2013-06-28", "2013-12-31"] and q["ask"] is True
    assert q["sessions_differ"] == [] and q["versions"] == {}
    assert [r["signal_date"] for r in q["rows"]] == ["2013-06-28"]
    mine = dict(zip(tool.REGISTERED_KEYS, q["rows"][0]["mine"]))
    # 31 less the old id and 7; valued: less the lonely one
    assert (mine["vectors"], mine["valued_all"], mine["valued"], mine["members"]) == (
        29, 28, 28, 30,
    )  # fmt: skip
    tables = read_json(explored_once[1] / "CE1" / "tables.json")
    for key in ("events", "gone", "overlap", "spearman", "same_industry"):
        assert row[key] == tables[key], key
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in text and "峰值記憶體" in text


def test_the_validations_coverage_is_its_own_run_without_a_report(copied, tmp_path):
    """#1783 決定 7972040220: one segment a run; no ledger, no gate."""

    out = tmp_path / "coverage"
    argv = ["--db", str(copied), "--out", str(out), "--min-free-gb", "0", "--segment",
            "validation", "--coverage-only"]  # fmt: skip
    assert one_process(lambda: tool.main(argv)) == 0
    body = read_json(out / "coverage.json")
    assert list(body["segments"]) == ["validation"]
    assert body["read_until"] == "2014-06-27"
    row = body["segments"]["validation"]["hypotheses"]["CE1"]
    assert [e["signal_date"] for e in row["events"]] == VALIDATION_T
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert_public(out)


@pytest.mark.parametrize(
    "extra", [["--hypotheses", "CE1"], ["--exploration-url", URL]], ids=lambda e: e[0]
)
@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_coverage_only_takes_no_hypotheses_nor_report(tmp_path, segment, extra):
    with pytest.raises(SystemExit):
        tool.main(["--db", str(tmp_path / "x.db"), "--out", str(tmp_path), "--segment",
                   segment, "--coverage-only", *extra])  # fmt: skip


def test_data_after_the_exploration_do_not_change_it(
    explored_once, fixture_db, tmp_path
):
    """The bars and the patents after the segment's end changed: the same."""

    _db, out = explored_once
    other = copy_of(fixture_db, tmp_path)
    end = SPANS["exploration"][1].isoformat()
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5, volume = 7 where trading_date > '{end}'",
        f"delete from us_patents where patent_date > '{end}'",
        "insert into corporate_actions (instrument_id, action_date, action_type, "
        "details_json, source, collected_at) values (2, '2014-02-05', 'ex_dividend', "
        "'{\"price_factor\": 0.5}', 'test', '2026-12-23 00:00:00')",
    )
    with pytest.MonkeyPatch.context() as m:
        compressed(m, tmp_path, other)
        assert explore(other, tmp_path / "again") == 0
    for name in ("equity.csv", "picks.csv", "trades.csv"):
        assert (out / "CE1" / name).read_bytes() == (
            tmp_path / "again" / "CE1" / name
        ).read_bytes(), name
    mine, theirs = (
        read_json(d / "CE1" / "tables.json") for d in (out, tmp_path / "again")
    )
    for key in ("events", "excess", "absolute", "verdict"):
        assert mine[key] == theirs[key], key


# --- the refusals --------------------------------------------------------------------


def runs(db, tmp_path, report):
    return {
        "exploration": lambda: explore(db, tmp_path / "x"),
        "validation": lambda: validate(db, tmp_path / "x", report),
        "coverage": lambda: explore(db, tmp_path / "x", "--coverage-only"),
    }


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
def test_the_patent_tables_and_columns_refuse_every_run_before_the_bars(
    explored, tmp_path, monkeypatch, capsys, mode
):
    db, out = explored
    run = runs(db, tmp_path, passed_report(out, tmp_path))[mode]
    loads: list = []
    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(tool, "load", lambda *a: loads.append(a))
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])  # once more
    has, columns = r23.has_table, r50.columns_of
    capsys.readouterr()
    for table, needed in tool.PATENT_COLUMNS.items():
        with monkeypatch.context() as m:
            m.setattr(
                r23, "has_table", lambda d, t, table=table: t != table and has(d, t)
            )
            assert run() == 2
            assert any(f"has no {table} table" in line for line in refused(capsys))
        for column in needed:
            with monkeypatch.context() as m:
                m.setattr(
                    r50, "columns_of",
                    lambda d, t, table=table, column=column: set(columns(d, t))
                    - ({column} if t == table else set()),
                )  # fmt: skip
                assert run() == 2
                words = f"the {table} table has no {column} column"
                assert any(words in line for line in refused(capsys)), words
    assert loads == [] and not (tmp_path / "x").exists()


def test_a_db_without_the_patent_tables_is_refused(copied, tmp_path, capsys):
    execute(copied, "drop table us_patent_citations", "drop table us_patent_classes",
            "alter table us_patents rename column available_rule to rule_x")  # fmt: skip
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    text = " ".join(refused(capsys))
    for words in ("has no us_patent_citations table", "has no us_patent_classes table",
                  "the us_patents table has no available_rule column"):  # fmt: skip
        assert words in text
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("mode", ["exploration", "validation", "coverage"])
def test_a_changed_member_table_refuses(explored, tmp_path, monkeypatch, capsys, mode):
    db, out = explored
    run = runs(db, tmp_path, passed_report(out, tmp_path))[mode]
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])
    members = ms.members_path(db)
    members.write_bytes(members.read_bytes() + b" ")
    capsys.readouterr()
    assert run() == 2
    assert any("not the member table's" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()


@pytest.mark.parametrize("mode", ["exploration", "validation"])
def test_an_unwritable_ledger_refuses_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys, mode
):
    db, out = explored
    run = runs(db, tmp_path, passed_report(out, tmp_path))[mode]
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])

    def connect(*args, **kwargs):
        raise AssertionError(f"the DB was opened: {args}")

    monkeypatch.setattr(sqlite3, "connect", connect)
    capsys.readouterr()
    assert run() == 2
    assert refused(capsys) == [problem]
    assert not (tmp_path / "x").exists()


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0,
    reason="a read-only directory needs a non-root POSIX user (CI's runner)",
)
def test_a_read_only_ledger_folder_refuses_the_exploration(copied, tmp_path, capsys):
    capsys.readouterr()
    copied.parent.chmod(0o555)
    try:
        assert explore(copied, tmp_path / "x") == 2
    finally:
        copied.parent.chmod(0o755)
    assert any("not writable" in line for line in refused(capsys))
    assert not (tmp_path / "x").exists()


def test_an_error_that_names_a_stock_stays_in_the_local_log(
    copied, tmp_path, monkeypatch, capsys
):
    """決定 7970412031 補充第 3 點: the terminal has the type only."""

    def conflict(*args):
        raise lib.TransferConflict("2 revenues differ: TPEx→TWSE ZX28 虛構28號")

    monkeypatch.setattr(tool, "load", conflict)
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", "--coverage-only") == 1
    said = capsys.readouterr()
    assert json.loads(said.out)["failed"] == "TransferConflict"
    assert "ZX" not in said.out + said.err and "虛構" not in said.out + said.err
    assert "ZX28" in (tmp_path / "x" / tool.ERROR_LOG).read_text(encoding="utf-8")
