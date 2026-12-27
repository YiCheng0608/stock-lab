"""tools/research/round64_research.py: the registered CH1's runs (#1791).

The gate ("each once"), the refusals, the joined transfer, the public files
and the code the verdict runs, on test_round61_research.py's synthetic copy
(made-up values and fictional names) with investee tables and a name map
added; the segments are moved into its sessions, everything else is the
registered one.  The hash is in test_round64_definitions.py.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
import weakref
from datetime import date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import test_round61_research as base
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session
from test_round64_links import _tool, one_source  # noqa: F401

from app.models import XbrlInvestee

# the tools the fixture's helpers patch are the ones round64_research imports
for _module in [m for m in vars(base).values() if isinstance(m, ModuleType)]:
    if Path(getattr(_module, "__file__", None) or "/").parent.name == "research":
        sys.modules[_module.__name__] = _module
tool = _tool("round64_research")
lib, pr, ex, ms = base.lib, base.pr, base.ex, base.ms
r23, r49, r50, r61 = base.r23, base.r49, base.r50, base.tool
assert tool.r61 is r61 and tool.r49 is r49 and tool.ex is ex

URL = "https://github.com/YiCheng0608/stock-lab/issues/1791#issuecomment-1"
DAYS, OLD, NEW = base.DAYS, base.OLD, base.NEW
MOVED = date(2014, 6, 16)  # after the first T
pytestmark = pytest.mark.usefixtures("one_source")
SETTINGS = {
    "DELISTED": {29: date(2014, 6, 16), 30: date(2014, 9, 16)},
    "MOVED": MOVED,
    "DIVIDEND": (3, date(2014, 5, 15), 0.9),
    # both in May, between two T: 54 / 62, and 1.2 on the bars before the stop
    "EX_RIGHTS": (12, date(2014, 5, 20), "62.00", "54.00"),
    "REDUCTION": (11, date(2014, 5, 12), date(2014, 5, 19), "50.00", "60.00"),
}
MAY_FACTORS = {3: 0.9, 11: 60 / 50, 12: 54 / 62}
# parent -> {child: ownership}; 24 holds 25 under 20 %; 29, the parent of 26
# and 27, is delisted in the exploration
HOLDINGS = {
    1: {2: 0.5, 3: 0.018, 4: 0.6, 5: 0.7, 6: 0.2},
    7: {8: 0.5, 9: 0.5, OLD: 0.5, 30: 0.5},
    10: {11: 0.9, 12: 0.9, 13: 0.9},
    14: {15: 0.4}, 16: {17: 0.4}, 18: {19: 0.4}, 20: {21: 0.4}, 22: {23: 0.4},
    24: {25: 0.19},
    29: {26: 0.5, 27: 0.5},
    OLD: {24: 0.1}, NEW: {24: 0.1},  # the same table under both ids
}  # fmt: skip
NOT_RELATED = {24, 25}
# The exploration ends on its last T (listed, not bought); the validation in a
# month not over.
SPANS = {
    "exploration": (None, date(2014, 7, 31)),
    "validation": (date(2014, 8, 1), date(2014, 10, 30)),
    "used": (date(2014, 10, 31), base.LAST_DAY),
}
EXPLORATION_T = ["2014-04-30", "2014-05-30", "2014-06-30", "2014-07-31"]
VALIDATION_T = ["2014-08-29", "2014-09-30"]


def full(i: int) -> str:
    return f"虛構{i}號股份有限公司"


def investee_rows() -> list[dict]:
    rows = []
    for parent, held in HOLDINGS.items():
        lines = [(full(i), owned) for i, owned in held.items()]
        if parent == 1:
            lines += [(full(3), 0.182), ("海外虛構有限公司", 1.0)]
        for n, (name, owned) in enumerate(lines, 1):
            rows.append(
                {"instrument_id": parent, "period_end": date(2013, 12, 31),
                 "fiscal_period": "Q4", "announcement_date": date(2014, 4, 1),
                 "announcement_basis": "filing_upload", "report_kind": "cr",
                 "industry_code": "ci", "source": "test", "data_as_of": date(2013, 12, 31),
             "collected_at": datetime(2026, 12, 12),
                 "table_kind": "general", "row_order": n, "investee_name": name,
                 "ownership": owned, "raw_payload_id": 1}
            )  # fmt: skip
    return rows


def write_map(folder: Path) -> str:
    entries = [
        {"name": full(i), "symbol": f"ZX{i}", "valid_from": None, "valid_to": None,
         "method": "exact", "relation": "self", "basis": "xbrl"} for i in base.STOCKS
    ]  # fmt: skip
    path = folder / "patent_gazette" / "name_map.json"
    path.parent.mkdir()
    body = {"generated_at": tool.NAME_MAP_GENERATED, "entries": entries}
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("round64")
    with pytest.MonkeyPatch.context() as m:
        for name, value in SETTINGS.items():
            m.setattr(base, name, value)
        db = base.build(folder / "stock.db")
    write_map(folder)
    engine = create_engine(f"sqlite:///{db}")
    with Session(engine) as session:
        session.execute(insert(XbrlInvestee), investee_rows())
        session.commit()
    engine.dispose()
    return db


def compressed(m: pytest.MonkeyPatch, tmp_path: Path, db: Path) -> None:
    base.compressed(m, tmp_path, db)
    floors = {"exploration": 30, "validation": 10}
    m.setattr(tool, "SEGMENTS", SPANS)
    m.setattr(tool, "MIN_SEGMENT_DAYS", floors)
    sha256 = hashlib.sha256(tool.name_map_path(db).read_bytes()).hexdigest()
    m.setattr(tool, "NAME_MAP_SHA256", sha256)


def copy_of(db: Path, tmp_path: Path) -> Path:
    copied = base.copy_of(db, tmp_path)
    shutil.copytree(db.parent / "patent_gazette", copied.parent / "patent_gazette")
    return copied


def run(db: Path, out: Path, segment: str, *extra: str) -> int:
    argv = [
        "--db",
        str(db),
        "--out",
        str(out),
        "--min-free-gb",
        "0",
        "--segment",
        segment,
    ]
    return base.one_process(lambda: tool.main([*argv, *extra]))


def explore(db: Path, out: Path, *extra: str) -> int:
    chosen = [] if "--coverage-only" in extra else ["--hypotheses", "CH1"]
    return run(db, out, "exploration", *chosen, *extra)


def validate(db: Path, out: Path, report: Path | None, sha=None, url=URL) -> int:
    gate = []
    if report is not None:
        gate = ["--exploration-report", str(report), "--exploration-sha256",
                sha or ex.file_sha256(report), "--exploration-url", url]  # fmt: skip
    return run(db, out, "validation", *gate)


read_json, refused, execute = base.read_json, base.refused, base.execute


@pytest.fixture
def copied(fixture_db, tmp_path, monkeypatch) -> Path:
    db = copy_of(fixture_db, tmp_path)
    compressed(monkeypatch, tmp_path, db)
    return db


@pytest.fixture(scope="module")
def explored_once(fixture_db, tmp_path_factory):
    folder = tmp_path_factory.mktemp("explored")
    with pytest.MonkeyPatch.context() as m:
        db = copy_of(fixture_db, folder)
        compressed(m, folder, db)
        assert explore(db, folder / "exploration") == 0
    return db, folder / "exploration"


@pytest.fixture
def explored(explored_once, tmp_path, monkeypatch):
    db, out = explored_once
    folder = Path(shutil.copytree(db.parent, tmp_path / "copy"))
    copied_out = Path(shutil.copytree(out, tmp_path / "exploration"))
    compressed(monkeypatch, tmp_path, folder / db.name)
    return folder / db.name, copied_out


def passed_report(out: Path, tmp_path: Path) -> Path:
    data = read_json(out / "explore.json")
    data["hypotheses"]["CH1"]["verdict"] = ex.EXPLORATION_PASSED
    path = tmp_path / "passed.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def keep_hash(m: pytest.MonkeyPatch, report: Path) -> None:
    """The hash holds explore_judge's source: a test that replaces the judge
    (or asks many times) keeps the report's."""

    sha256 = read_json(report)["definitions_sha256"]
    assert tool.definitions_sha256() == sha256
    m.setattr(tool, "definitions_sha256", lambda: sha256)


def assert_public(folder: Path) -> None:
    """範圍第 4 項: ``assert_public`` of CE1's, and no filed name."""

    base.assert_public(folder)
    for path in folder.rglob("*"):
        if path.name in base.PUBLIC:
            assert "海外" not in path.read_text(encoding="utf-8")


# --- the runs -----------------------------------------------------------------------


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["round"], report["cumulative"]) == (
        "round64_research", "1791", 64, 114,
    )  # fmt: skip
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.516)
    row = report["hypotheses"]["CH1"]
    days = sum(date(2014, 5, 1) <= d <= SPANS["exploration"][1] for d in DAYS)
    assert row["window"]["days"] == row["days"] == days
    assert (row["window"]["event_days"], row["window"]["bought_days"]) == (4, 3)
    assert row["subset_excess"]["mean"] is not None and 0 < row["invested"] <= 1
    text = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 114 個" in text and "驗證段 t ≥ 3.516" in text
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["segment"], e["version"]) for e in entries
    ] == [("CH1", "round64_research", "exploration", 1)]
    summary = (out / "CH1" / "summary.md").read_text(encoding="utf-8")
    for key, note in tool.OVERLAP_NOTE.items():
        assert key == "private" or note in summary, key
    assert tool.DEGENERATE["CH1"] in summary and tool.LIMITS["CH1"] in summary
    assert "只留在本機" in (out / "CH1" / "README.md").read_text(encoding="utf-8")
    picks = (out / "CH1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert picks[0] == ",".join(tool.PICK_FIELDS) and len(picks) == 1 + 20 * 3
    assert_public(out)
    events = read_json(out / "CH1" / "tables.json")["events"]
    assert [e["signal_date"] for e in events] == EXPLORATION_T
    assert events[-1]["bought"] is False and events[-1]["names"] == 20
    first = events[0]
    # 28 and 31 are one company; 24 and 25 have no related company
    assert (first["members"], first["no_related"], first["no_return"]) == (30, 2, 0)
    assert first["valued"] == 28 and first["ages"] == {"0": 0, "1": 11, "2": 0}
    assert (first["gone"]["delisted"], first["gone"]["joined"]) == (2, 1)
    for name in tool.OVERLAPS:
        assert first["overlap"][name] is not None, name
    # 29 gone from June 16th on: 26 and 27 are still siblings
    assert events[2]["members"] == 29 and events[2]["valued"] == 27


def test_the_list_is_the_months_returns_of_the_holdings_by_hand(explored):
    """group_ret from the fixture's closes and HOLDINGS alone."""

    _db, out = explored
    rows = (out / "CH1" / "picks.csv").read_text(encoding="utf-8").splitlines()[1:]
    for before, day in (("2014-03-31", "2014-04-30"), ("2014-04-30", "2014-05-30")):
        a, b = (DAYS.index(date.fromisoformat(d)) for d in (before, day))

        def ret(i):
            prices = base.closes(i)
            factor = MAY_FACTORS.get(i, 1.0) if day == "2014-05-30" else 1.0
            return prices[b] / (prices[a] * factor) - 1

        related: dict[int, set[int]] = {}
        for parent, held in HOLDINGS.items():
            kids = [k for k, owned in held.items() if owned >= 0.2 or k == 3]
            for i in [parent, *kids] if kids else []:
                related.setdefault(i, set()).update({parent, *kids} - {i})
        value = {i: sum(map(ret, js)) / len(js) for i, js in related.items()}
        expected = sorted(value, key=lambda i: -value[i])[:20]
        mine = [r.split(",") for r in rows if r.startswith(day)]
        assert [r[3] for r in mine] == [f"ZX{i}" for i in expected], day
        for r, i in zip(mine, expected):
            assert float(r[4]) == pytest.approx(value[i]), (day, i)
            assert int(r[5]) == len(related[i])


def test_the_joined_transfer_is_one_company_before_its_day(copied, tmp_path):
    ctx = base.one_process(
        lambda: tool.load(copied, ms.members_path(copied), tool.name_map_path(copied),
                          tool.LOAD_FROM, DAYS[-1], tmp_path / "raw")
    )  # fmt: skip
    assert OLD not in ctx.panel.series and NEW in ctx.panel.series
    day = date(2014, 4, 30)
    assert day < MOVED
    links, _ages = tool.links_on(ctx, day)
    assert links.related(NEW) == (7, 8, 9, 30) and OLD not in links.group
    assert OLD not in ctx.filings and ctx.filing_checks["twins"] == 1
    # 0.1 under both ids is 10 %, not 20 %
    assert ctx.filings[NEW][0].holdings == {24: 0.1}
    members = lib.universe(ctx.panel, day, tool.MIN_LOTS)
    assert NEW in {item.instrument_id for item, _k in members}
    groups = ms.group_members(ctx.groups, day)[0]
    assert len([g for g, ids in groups.items() if NEW in ids]) == 1
    at = ctx.panel.sessions.index(day)
    assert NEW in ms.signal_day(ctx.groups, at).universe
    assert NEW in r49.signal_day(ctx, at).comps
    l4 = base.r11.industry_day(ctx, base.r11.HYPOTHESES["L4"], day, members)
    assert l4.follow[NEW].groups == 1
    ends = r61.month_ends(tool.taiex_days(ctx), ctx.end)
    tech = r61.technology_on(ctx, ends, day)
    assert OLD not in tech.counts and tech.counts[NEW]  # CE1's
    assert tool.industries_of(ctx, day, [NEW])["unknown"] == 0
    # the return over the join and over the dividend (factor 0.9)
    before, day = date(2014, 5, 30), date(2014, 6, 30)
    prices = base.closes(NEW)
    returns = tool.month_returns(ctx, [NEW, OLD, 3], before, day)
    assert returns[NEW] == pytest.approx(
        prices[DAYS.index(day)] / prices[DAYS.index(before)] - 1
    )
    assert OLD not in returns


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("CH1 already in" in line for line in refused(capsys))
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
    """The ledger before the data; one panel at a time: the validation's is
    gone before the used one."""

    db, out = explored
    report = passed_report(out, tmp_path)
    real_load, real_judge, real_write = tool.load, ex.explore_judge, ex.write_ledger
    loads: list[tuple] = []
    thresholds, order = [], []

    def loading(*args):
        order.append("load")
        alive = [ref() is not None for _e, ref, _a in loads]
        ctx = real_load(*args)
        loads.append((args[4], weakref.ref(ctx.panel), alive))
        return ctx

    def judge(*args):
        thresholds.append(args[-1])
        real_judge(*args)
        return ex.PASSED

    def write(path, entries):
        order.append([e["status"] for e in entries if e["segment"] == "validation"])
        real_write(path, entries)

    keep_hash(monkeypatch, report)
    monkeypatch.setattr(ex, "write_ledger", write)
    monkeypatch.setattr(tool, "load", loading)
    monkeypatch.setattr(ex, "explore_judge", judge)
    assert validate(db, tmp_path / "v", report) == 0
    assert thresholds == [3.516]
    assert order[:3] == [["started"], "load", ["finished"]]
    assert [end for end, _r, _a in loads] == [SPANS["validation"][1], base.LAST_DAY]
    assert loads[1][2] == [False]
    body = read_json(tmp_path / "v" / "explore.json")
    assert list(body["used"]) == ["CH1"] and body["read_until"] == "2014-10-30"
    tables = read_json(tmp_path / "v" / "CH1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == VALIDATION_T
    assert_public(tmp_path / "v")
    capsys.readouterr()
    assert validate(db, tmp_path / "v2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))


def test_a_t_between_2_and_3_516_is_a_forward_watch(explored, tmp_path, monkeypatch):
    """The real judge on a given excess; no used segment loaded."""

    db, out = explored
    real, real_excess, ends = tool.load, pr.excess_metrics, []

    def spy(*args):
        ends.append(args[4])
        return real(*args)

    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(tool, "load", spy)
    monkeypatch.setattr(
        pr, "excess_metrics", lambda v: {**real_excess(v), "mean": 0.001, "t": 3.5159}
    )
    monkeypatch.setattr(pr, "daily_returns", lambda equity: [0.001] * len(equity))
    assert validate(db, tmp_path / "v", passed_report(out, tmp_path)) == 0
    assert ends == [SPANS["validation"][1]]
    row = read_json(tmp_path / "v" / "explore.json")["hypotheses"]["CH1"]
    assert row["verdict"] == ex.FORWARD_WATCH
    text = (tmp_path / "v" / "explore.md").read_text(encoding="utf-8")
    assert "前瞻觀察" in text and "t < 3.516（沒有 t 下限）" in text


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
    assert list(body["segments"]) == ["exploration"]
    part = body["segments"]["exploration"]
    row = part["hypotheses"]["CH1"]
    assert set(part["load_seconds_parts"]) == {
        "names", "panel", "investees", "patents", "io", "members",
    }  # fmt: skip
    assert set(row["seconds"]) >= {"plan", "links", "group_ret", *tool.OVERLAPS[:-1]}
    checks = part["checks"]
    assert {k: checks[k] for k in tool.ASKED_CHECKS} == dict.fromkeys(
        tool.ASKED_CHECKS, 0
    )
    # 12 filers' ids, 28 and 31 one; 1's own rows of 3 in two parts
    assert (checks["tables"], checks["twins"], checks["rounded"]) == (11, 1, 1)
    held = sum(o >= 0.2 for i, h in HOLDINGS.items() if i != OLD for o in h.values())
    assert checks["held"] == held + 1  # 3's sum
    q = row["questions"]
    assert q["events"][0] == [4, "2014-04-30", "2014-07-31"] and q["ask"] is True
    assert q["sessions_differ"] == [] and q["versions"] == {} and q["data"] == {}
    assert [r["year"] for r in q["rows"]] == [2014]
    tables = read_json(explored_once[1] / "CH1" / "tables.json")
    for key in ("events", "gone", "overlap", "spearman", "same_industry"):
        assert row[key] == tables[key], key
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in text and "峰值記憶體" in text


def test_the_validations_coverage_is_its_own_run_without_a_report(copied, tmp_path):
    out = tmp_path / "coverage"
    assert run(copied, out, "validation", "--coverage-only") == 0
    body = read_json(out / "coverage.json")
    assert list(body["segments"]) == ["validation"]
    assert body["read_until"] == "2014-10-30"
    row = body["segments"]["validation"]["hypotheses"]["CH1"]
    assert [e["signal_date"] for e in row["events"]] == VALIDATION_T
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert_public(out)


@pytest.mark.parametrize(
    "extra", [["--hypotheses", "CH1"], ["--exploration-url", URL]], ids=lambda e: e[0]
)
@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_coverage_only_takes_no_hypotheses_nor_report(tmp_path, segment, extra):
    with pytest.raises(SystemExit):
        run(tmp_path / "x.db", tmp_path, segment, "--coverage-only", *extra)


def test_data_after_the_exploration_do_not_change_it(
    explored_once, fixture_db, tmp_path
):
    """The bars and the tables after the segment's end changed: the same."""

    _db, out = explored_once
    other = copy_of(fixture_db, tmp_path)
    end = SPANS["exploration"][1].isoformat()
    columns = ("fiscal_period, announcement_basis, report_kind, industry_code, source, "
               "data_as_of, collected_at, table_kind, row_order, investee_name, "
               "raw_payload_id")  # fmt: skip
    execute(
        other,
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5, volume = 7 where trading_date > '{end}'",
        "insert into xbrl_investees (instrument_id, period_end, announcement_date, "
        f"ownership, {columns}) select instrument_id, '2014-06-30', '2014-08-01', 1.0, "
        f"{columns} from xbrl_investees",
        "insert into corporate_actions (instrument_id, action_date, action_type, "
        "details_json, source, collected_at) values (2, '2014-09-05', 'ex_dividend', "
        "'{\"price_factor\": 0.5}', 'test', '2026-12-23 00:00:00')",
    )
    with pytest.MonkeyPatch.context() as m:
        compressed(m, tmp_path, other)
        assert explore(other, tmp_path / "again") == 0
    for name in ("equity.csv", "picks.csv", "trades.csv"):
        assert (out / "CH1" / name).read_bytes() == (
            tmp_path / "again" / "CH1" / name
        ).read_bytes(), name
    mine, theirs = (
        read_json(d / "CH1" / "tables.json") for d in (out, tmp_path / "again")
    )
    for key in ("events", "excess", "absolute", "verdict"):
        assert mine[key] == theirs[key], key


# --- the code the verdict runs (PR #1786 review 必修 2) ---------------------------------

# Called on the way and not in a verdict's numbers: the listed parts, the
# report's metrics, times and labels; the connections and paths; the chips,
# the revenues and the quarters of the shared loader, which CH1 does not read.
LISTED_ONLY = {
    "round64_research": {
        "listed_event", "valued_facts", "industry_shares", "_listed", "gazette",
        "name_map_problems", "name_map_path",
    },
    "round61_research": {"Context.panel", "gone_kind", "gone_by_year", "_by_year", "first_names"},
    "round55_research": {"_summary"},
    "round50_research": {"industries_of", "_fillable", "_timed"},
    "round49_research": {"read_map", "group_of_sector"},
    "round23_research": {"_timed"},
    "round15_research": {"load_statuses", "_pick_row", "_year"},
    "round10_research": {"overlap_share", "overlap_summary"},
    "round5_research": {"_window_facts"},
    "mainstream_research": {
        "build_context", "read_members", "group_members", "members_path", "snapshot_on",
    },
    "explore_research": {"_taiex", "_turnover", "win_rate", "start_index"},
    "portfolio_research": {"curve_metrics", "max_drawdown", "no_cash"},
    "evidence_lib": {
        "_load", "research_report", "connect_read_only", "Series.<lambda>", "owner", "owners",
        "_load_chips", "_load_revenues", "_load_quarters", "_joined_periods",
    },
    "research_report": {"connect_read_only"},
    "read_db": {
        "connect", "open_db", "_stamp", "_side_files", "_changed", "_check",
        "_ImmutableConnection",
    },
    # the connection; the news projection's hook on any session (#1869); the API's on any engine
    "app/json_storage.py": {"json_reader", "read_stage", "stage_path"},
    "app/models.py": {"_events_corrected_by_statement"},
    "app/packed_json.py": {"_register"},
    "app/response_cache.py": {"_after_cursor_execute", "_on_rollback"},
}  # fmt: skip


def test_every_function_the_verdict_runs_is_in_the_hash(copied, tmp_path, monkeypatch):
    """The fixture's exploration traced from ``load`` to the verdict, the other
    rounds' lists left out: a function of tools/research, backend/app or
    backend/worker that ran is hashed by its source (itself or the one it is
    in) or named in LISTED_ONLY.  A module's own body is its import."""

    empty = lambda *a: set()  # noqa: E731
    monkeypatch.setattr(tool, "ce1_names", empty)
    for name in ("m1_names", "bl1_names", "l4_names", "bx3_names"):
        monkeypatch.setattr(r61, name, empty)
    monkeypatch.setattr(r61, "load_patents", lambda *a: ([], {}))
    monkeypatch.setattr(r49, "read_io", lambda db: None)
    monkeypatch.setattr(ms, "group_members", lambda *a: ({}, set(), set()))
    monkeypatch.setattr(ms, "read_members", lambda *a: {})
    backend, research = base.ROOT / "backend", base.ROOT / "tools" / "research"
    roots = tuple(str(p) for p in (research, backend / "app", backend / "worker"))
    # imported first: what a module runs as it is imported is not the run's
    from app.strategies import levels  # noqa: F401
    from worker import patent_gazette, pipeline  # noqa: F401

    ran: set[tuple[str, str]] = set()

    def profile(frame, event, arg):
        code = frame.f_code
        if event == "call" and code.co_filename.startswith(roots):
            ran.add((code.co_filename, code.co_qualname))

    def traced():
        inputs = tool.Inputs(
            copied, ms.members_path(copied), tool.name_map_path(copied)
        )
        ctx = inputs.load("exploration", tmp_path / "raw")
        return tool.run_portfolio(ctx, copied, "CH1", "exploration")

    sys.setprofile(profile)
    try:
        result = base.one_process(traced)
    finally:
        sys.setprofile(None)
    assert result["verdict"] != ex.UNDECIDED
    definitions = tool.definitions()
    hashed = set(definitions["sources"]) | set(definitions["product"])

    def known(file: str, qualname: str) -> bool:
        parts = qualname.split(".")
        names = {".".join(parts[: k + 1]) for k in range(len(parts))}
        path = Path(file)
        if path.is_relative_to(research):
            key, listed = path.stem, {f"{path.stem}.{n}" for n in names}
        else:
            key = path.relative_to(backend).as_posix()
            listed = {f"{key}:{n}" for n in names} | {f"{path.stem}.{n}" for n in names}
        return bool(listed & hashed or names & LISTED_ONLY.get(key, set()))

    loose = sorted(
        f"{Path(f).relative_to(base.ROOT)}:{q}"
        for f, q in ran
        if not q.startswith("<") and not known(f, q)
    )
    assert loose == [], "\n".join(loose)
    # the reductions' and the ex-rights' factors and the ticks did run
    assert {"reduction_prices", "Reduction.factor", "_corporate_action_factor",
            "official_reference_factor", "_field_action_factor", "tick_ceil",
            "tick_floor"} <= {q for _f, q in ran}  # fmt: skip


# --- the refusals --------------------------------------------------------------------


def runs(db, tmp_path, report):
    return {
        "exploration": lambda: explore(db, tmp_path / "x"),
        "validation": lambda: validate(db, tmp_path / "x", report),
        "coverage": lambda: explore(db, tmp_path / "x", "--coverage-only"),
    }


@pytest.fixture(params=["exploration", "validation", "coverage"])
def refusing(request, explored, tmp_path, monkeypatch, capsys):
    """(the DB, one of the runs); a load would fail the test."""

    db, out = explored
    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])  # once more

    def load(*args):
        raise AssertionError("the bars were read")

    monkeypatch.setattr(tool, "load", load)
    capsys.readouterr()
    yield db, runs(db, tmp_path, passed_report(out, tmp_path))[request.param]
    assert not (tmp_path / "x").exists()


def test_the_investee_table_and_its_columns_refuse_every_run(
    refusing, monkeypatch, capsys
):
    _db, go = refusing
    has, columns = r23.has_table, r50.columns_of
    with monkeypatch.context() as m:
        m.setattr(r23, "has_table", lambda d, t: t != "xbrl_investees" and has(d, t))
        assert go() == 2
        assert any("has no xbrl_investees table" in line for line in refused(capsys))
    for column in tool.INVESTEE_COLUMNS:
        with monkeypatch.context() as m:
            m.setattr(
                r50, "columns_of",
                lambda d, t, column=column: set(columns(d, t))
                - ({column} if t == "xbrl_investees" else set()),
            )  # fmt: skip
            assert go() == 2
            words = f"the xbrl_investees table has no {column} column"
            assert any(words in line for line in refused(capsys)), words


def test_a_db_without_the_tables_is_refused(copied, tmp_path, capsys):
    execute(copied, "drop table xbrl_investees", "drop table us_patent_classes")
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    text = " ".join(refused(capsys))
    assert "has no xbrl_investees table" in text
    assert "has no us_patent_classes table" in text  # CE1's list
    assert not (tmp_path / "x").exists()


def test_a_changed_member_table_or_name_map_refuses(refusing, capsys):
    db, go = refusing
    path = tool.name_map_path(db)
    content = path.read_bytes()
    path.write_bytes(content + b" ")
    assert go() == 2
    (line,) = refused(capsys)
    assert "not the registered name map's" in line and "--name-map" in line
    path.unlink()
    assert go() == 2
    assert "does not exist" in refused(capsys)[0]
    path.write_bytes(content)
    members = ms.members_path(db)
    members.write_bytes(members.read_bytes() + b" ")
    assert go() == 2
    assert any("not the member table's" in line for line in refused(capsys))


def test_the_name_map_can_be_given_elsewhere(copied, tmp_path):
    path = tool.name_map_path(copied)
    other = Path(shutil.move(path, tmp_path / "fixed.json"))
    path.write_text("{}", encoding="utf-8")  # made again since
    out = tmp_path / "c"
    args = ("--coverage-only", "--name-map", str(other))
    assert run(copied, tmp_path / "x", "validation", "--coverage-only") == 2
    assert run(copied, out, "validation", *args) == 0


@pytest.mark.parametrize("mode", ["exploration", "validation"])
def test_an_unwritable_ledger_refuses_before_anything_is_read(
    explored, tmp_path, monkeypatch, capsys, mode
):
    db, out = explored
    go = runs(db, tmp_path, passed_report(out, tmp_path))[mode]
    problem = "x/explore-ledger.json is not writable"
    monkeypatch.setattr(ex, "ledger_write_problem", lambda db: problem)
    monkeypatch.setattr(ex, "read_ledger", lambda where: [])

    def connect(*args, **kwargs):
        raise AssertionError(f"the DB was opened: {args}")

    monkeypatch.setattr(sqlite3, "connect", connect)
    capsys.readouterr()
    assert go() == 2
    assert refused(capsys) == [problem]
    assert not (tmp_path / "x").exists()


def test_an_error_that_names_a_stock_stays_in_the_local_log(
    copied, tmp_path, monkeypatch, capsys
):
    def conflict(*args):
        raise lib.TransferConflict("2 revenues differ: TPEx→TWSE ZX28 虛構28號")

    monkeypatch.setattr(tool, "load", conflict)
    capsys.readouterr()
    assert explore(copied, tmp_path / "x", "--coverage-only") == 1
    said = capsys.readouterr()
    assert json.loads(said.out)["failed"] == "TransferConflict"
    assert not re.search(r"ZX|虛構", said.out + said.err)
    assert "ZX28" in (tmp_path / "x" / r61.ERROR_LOG).read_text(encoding="utf-8")


# --- the judge's input ------------------------------------------------------------------


def judged(monkeypatch, delisted=1):
    """``run_portfolio`` on three sessions with the three accounts' equity
    given; the judge's arguments."""

    def engine(equity):
        return SimpleNamespace(equity=equity, invested=[0.5] * 3, positions=[],
                               counts=base.Counter(), bought=[0.0] * 3)  # fmt: skip

    accounts = (
        engine([1.02, 1.0098, 1.029996]),  # CH1: .02, -.01, .02
        engine([1.01, 1.01, 1.01]),  # the population: .01, 0, 0
        engine([1.0, 1.03, 1.03]),  # the sub-population: 0, .03, 0
    )
    days = [date(2014, 4, 30), date(2014, 5, 1), date(2014, 5, 2), date(2014, 5, 5)]
    panel = lib.Panel(days, {}, {}, {d: 100.0 for d in days}, {})
    ctx = SimpleNamespace(panel=panel, end=days[-1], seconds=base.Counter())
    calls = []
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 3))
    monkeypatch.setattr(tool, "plan_ch1", lambda *a, **k: tool.Plan())
    monkeypatch.setattr(tool, "engines", lambda *a: accounts)
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 3, "validation": 3})
    monkeypatch.setattr(ex, "delisted_count", lambda *a: delisted)
    monkeypatch.setattr(ex, "explore_judge", lambda *a: calls.append(a) or ex.PASSED)
    result = tool.run_portfolio(ctx, Path("x.db"), "CH1", "validation", min_t=3.516)
    return result, calls


def test_the_judge_gets_the_excess_over_the_population_and_ch1s_own_return(monkeypatch):
    """By hand: CH1 less the population is .01, -.01, .02: mean .02/3, sample
    variance (.0006 - 3(.02/3)^2)/2 = 7/30000, t = (.02/3)/sqrt(7/90000) =
    2/sqrt(7); CH1's own mean .01 (the population's is .01/3); over the
    sub-population the mean is .0 (.02, -.04, .02)."""

    result, calls = judged(monkeypatch)
    assert len(calls) == 1
    segment, days, delisted, excess, absolute, min_t = calls[0]
    assert (segment, days, delisted, min_t) == ("validation", 3, True, 3.516)
    assert excess["mean"] == pytest.approx(0.02 / 3)
    assert excess["t"] == pytest.approx(2 / 7**0.5)
    assert absolute == pytest.approx(0.01)
    assert result["excess"][tool.SUBSET]["mean"] == pytest.approx(0.0, abs=1e-12)
    assert result["verdict"] == ex.PASSED


def test_a_segment_without_a_delisted_company_is_not_judged(monkeypatch):
    result, calls = judged(monkeypatch, delisted=0)
    assert calls == [] and "excess" not in result
    assert (result["verdict"], result["reason"]) == (ex.UNDECIDED, "no_delisted")
