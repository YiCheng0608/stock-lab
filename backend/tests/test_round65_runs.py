"""tools/research/round65_research.py: the registered CJ1's runs (#1810).

The gate ("each once"), the refusals, the joined transfer, the public files
and the code the verdict runs, on test_round61_research.py's synthetic copy
(made-up values and fictional names) with citations and the cited patents'
classes added; the segments are moved into its sessions, everything else is
the registered one.  The hash is in test_round65_definitions.py.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import sys
import weakref
from datetime import date
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import test_round61_research as base
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session
from test_round64_links import _tool, one_source  # noqa: F401

from app.models import UsPatentCitation, UsPatentClass

# the tools the fixture's helpers patch are the ones round65_research imports
for _module in [m for m in vars(base).values() if isinstance(m, ModuleType)]:
    if Path(getattr(_module, "__file__", None) or "/").parent.name == "research":
        sys.modules[_module.__name__] = _module
tool = _tool("round65_research")
lib, pr, ex, ms = base.lib, base.pr, base.ex, base.ms
r23, r50, r55, r61 = base.r23, base.r50, base.r55, base.tool
r32, r64 = tool.r32, tool.r64
assert tool.r61 is r61 and tool.r55 is r55 and tool.ex is ex

URL = "https://github.com/YiCheng0608/stock-lab/issues/1810#issuecomment-1"
DAYS, OLD, NEW = base.DAYS, base.OLD, base.NEW
pytestmark = pytest.mark.usefixtures("one_source")
SETTINGS = {"DELISTED": {29: date(2013, 9, 16), 30: date(2014, 9, 16)}}
# One June T in each; the used one starts before the validation ends, so that
# both have June 2014's.
SPANS = {
    "exploration": (None, date(2013, 12, 31)),
    "validation": (date(2014, 1, 2), date(2014, 10, 30)),
    "used": (date(2014, 6, 16), base.LAST_DAY),
}
T, NEXT = "2013-06-28", "2014-06-30"
# the cited patents: C0 .. C7 one class more each; C8 only section Y, C9 none
CITED = {
    "C0": ["C07D"], "C1": ["F21V"], "C2": ["H01L"], "C3": ["H10B", "E04B"],
    "C4": ["G02B", "Y02E"], "C5": ["G03F"], "C6": ["A63B"], "C7": ["D06F"],
    "C8": ["Y10T"], "C9": [],
}  # fmt: skip
FEW = 9  # four patents with an originality only


def classes_of(pid: str) -> int:
    """The fixture's originality of a patent: 0 .. 8."""

    return hashlib.sha256(pid.encode()).digest()[0] % 9


def citation_rows(db: Path) -> tuple[list[dict], list[dict]]:
    """A patent of n classes cites C0 .. Cn-1, C8 and C9."""

    con = sqlite3.connect(db)
    pids = con.execute("select patent_id, patent_date from us_patents").fetchall()
    con.close()
    cites, seen = [], 0
    for pid, day in sorted(pids):
        n = classes_of(pid)
        if pid[0] == "U" and int(pid[5:7]) == FEW and n:
            seen += 1
            n = n if seen <= 4 else 0
        cites += [
            {"patent_id": pid, "cited_patent_id": f"C{k}", "raw_payload_id": 1,
             "citing_date": date.fromisoformat(day)} for k in (*range(n), 8, 9)
        ]  # fmt: skip
    classes = [
        {"patent_id": pid, "scheme": "cpc_current", "class_code": code, "sequence": k,
         "raw_payload_id": 1}
        for pid, codes in CITED.items() for k, code in enumerate(codes)
    ]  # fmt: skip
    return cites, classes


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("round65")
    with pytest.MonkeyPatch.context() as m:
        for name, value in SETTINGS.items():
            m.setattr(base, name, value)
        db = base.build(folder / "stock.db")
    engine = create_engine(f"sqlite:///{db}")
    cites, classes = citation_rows(db)
    with Session(engine) as session:
        session.execute(insert(UsPatentCitation), cites)
        session.execute(insert(UsPatentClass), classes)
        session.commit()
    engine.dispose()
    return db


def register(m: pytest.MonkeyPatch, db: Path) -> None:
    """The fixture's matching and rows in place of the registered ones."""

    con = sqlite3.connect(db)
    rows = {
        table: con.execute(f"select count(*) from {table}").fetchone()[0]
        for table in tool.REGISTERED_ROWS
    }
    con.close()
    m.setattr(tool, "REGISTERED_ROWS", rows)
    m.setattr(tool, "ASSIGNEE_SHA256", tool.assignee_digest(db))


def compressed(m: pytest.MonkeyPatch, tmp_path: Path, db: Path) -> None:
    base.compressed(m, tmp_path, db)
    m.setattr(tool, "SEGMENTS", SPANS)
    m.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 30, "validation": 10})
    register(m, db)


copy_of = base.copy_of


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
    chosen = [] if "--coverage-only" in extra else ["--hypotheses", "CJ1"]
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
    data["hypotheses"]["CJ1"]["verdict"] = ex.EXPLORATION_PASSED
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
    """範圍第 4 項: ``assert_public`` of CE1's, and no class nor patent."""

    base.assert_public(folder)
    codes = {code for mine in CITED.values() for code in mine}
    for path in folder.rglob("*"):
        if path.name in base.PUBLIC:
            text = path.read_text(encoding="utf-8")
            assert not [c for c in codes if c in text], path.name
            assert not re.search(r"\b[UNSD]20\d{2}", text), path.name


# --- the runs -----------------------------------------------------------------------


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["round"], report["cumulative"]) == (
        "round65_research", "1810", 65, 115,
    )  # fmt: skip
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.518)
    row = report["hypotheses"]["CJ1"]
    days = sum(date(2013, 7, 1) <= d <= SPANS["exploration"][1] for d in DAYS)
    assert row["window"]["days"] == row["days"] == days
    assert (row["window"]["event_days"], row["window"]["bought_days"]) == (1, 1)
    # held to the segment's end: none sold before it
    assert row["invested"] == pytest.approx(1.0) and row["unsold_share"] == 1.0
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["segment"], e["version"]) for e in entries
    ] == [("CJ1", "round65_research", "exploration", 1)]
    summary = (out / "CJ1" / "summary.md").read_text(encoding="utf-8")
    for key, note in tool.OVERLAP_NOTE.items():
        assert key == "private" or note in summary, key
    assert tool.DEGENERATE["CJ1"] in summary and tool.LIMITS["CJ1"] in summary
    assert "只留在本機" in (out / "CJ1" / "README.md").read_text(encoding="utf-8")
    assert_public(out)
    (event,) = read_json(out / "CJ1" / "tables.json")["events"]
    # 28 and 31 are one company; 7 has no patent, 9 four with an originality
    assert (event["members"], event["no_patent"], event["few"]) == (30, 1, 1)
    assert (event["valued"], event["names"], event["late"]) == (28, 20, 0)
    assert (event["gone"]["delisted"], event["gone"]["joined"]) == (2, 1)
    assert event["repeat"] is None and event["overlap"]["BU1"] is None
    assert event["overlap"]["CE1"] is not None


def test_the_subpopulations_excess_stands_beside_the_verdict(explored):
    """第 9 點: its mean and t in the overview's verdict row and the first
    lines of the summary, both files public."""

    _db, out = explored
    row = read_json(out / "explore.json")["hypotheses"]["CJ1"]
    sub = row["subset_excess"]
    assert sub["mean"] is not None and sub["t"] is not None
    cells = [tool._pct(sub["mean"], 3), tool._t(sub["t"])]
    text = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 115 個" in text and "驗證段 t ≥ 3.518" in text
    lines = text.splitlines()
    head = next(x for x in lines if x.startswith("| 代號 |"))
    mine = next(x for x in lines if x.startswith("| CJ1 |"))
    names = [c.strip() for c in head.strip("|").split("|")]
    values = [c.strip() for c in mine.strip("|").split("|")]
    at = names.index("對有值子母體超額（只列出）")
    assert names.index("判定") == at - 1 and values[at : at + 2] == cells
    assert row["verdict"] in values[at - 1]
    summary = (out / "CJ1" / "summary.md").read_text(encoding="utf-8").splitlines()
    at = next(k for k, x in enumerate(summary) if x.startswith("- 判定："))
    assert "對有值子母體的超額" in summary[at + 1]
    assert all(cell in summary[at + 1] for cell in cells)


def test_the_list_is_the_means_of_the_fixtures_patents_by_hand(explored, fixture_db):
    """orig from the fixture's rows alone: the utility patents of 2008～2012."""

    _db, out = explored
    con = sqlite3.connect(fixture_db)
    rows = con.execute(
        "select p.patent_id, coalesce(a.instrument_id, a.parent_instrument_id) from "
        "us_patents p join us_patent_assignees a using (patent_id) where "
        "p.patent_type = 'utility' and p.patent_date between '2008-01-01' and '2012-12-31'"
    ).fetchall()
    cited = dict(con.execute(
        "select patent_id, count(*) - 2 from us_patent_citations group by patent_id"
    ))  # fmt: skip
    con.close()
    of: dict[int, dict[str, int]] = {}
    for pid, company in rows:
        if cited[pid]:
            of.setdefault(NEW if company == OLD else company, {})[pid] = cited[pid]
    assert len(of[FEW]) == 4 and base.NO_PATENTS not in of
    value = {i: sum(v.values()) / len(v) for i, v in of.items() if len(v) >= 5}
    day = date.fromisoformat(T)
    expected = sorted(
        value, key=lambda i: (-round(value[i], 10), pr.tie_break(day, i))
    )[:20]
    lines = (out / "CJ1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(tool.PICK_FIELDS)
    picks = [line.split(",") for line in lines[1:]]
    assert [p[3] for p in picks] == [f"ZX{OLD if i == NEW else i}" for i in expected]
    for p, i in zip(picks, expected):
        assert float(p[4]) == pytest.approx(value[i], abs=1e-9)
        assert int(p[5]) == len(of[i]) and float(p[6]) == pytest.approx(value[i])


def test_the_joined_transfer_is_one_company_before_its_day(copied, tmp_path):
    ctx = base.one_process(
        lambda: tool.load(copied, ms.members_path(copied), tool.LOAD_FROM, DAYS[-1],
                          tmp_path / "raw")
    )  # fmt: skip
    assert OLD not in ctx.panel.series and NEW in ctx.panel.series
    day = date.fromisoformat(T)
    assert day < base.MOVED
    mine, _late = tool.patents_on(ctx.citing, day)
    assert OLD not in mine
    both = [p.patent_id for p in mine[NEW] if p.patent_id[0] == "N"]
    assert both == [f"N{y}" for y in range(2008, 2013)]  # of both ids, once
    assert any(p.patent_id[5:7] == str(OLD) for p in mine[NEW])
    assert ctx.checks["repeated"] == 6  # 2008 .. 2013
    ends = r61.month_ends(tool.taiex_days(ctx), ctx.end)
    tech = r61.technology_on(ctx, ends, day)
    assert OLD not in tech.counts and tech.counts[NEW]
    assert tool.industries_of(ctx, day, [NEW])["unknown"] == 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("CJ1 already in" in line for line in refused(capsys))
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
        loads.append((args[3], weakref.ref(ctx.panel), alive))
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
    assert thresholds == [3.518]
    assert order[:3] == [["started"], "load", ["finished"]]
    assert [end for end, _r, _a in loads] == [SPANS["validation"][1], base.LAST_DAY]
    assert loads[1][2] == [False]
    body = read_json(tmp_path / "v" / "explore.json")
    assert list(body["used"]) == ["CJ1"] and body["read_until"] == "2014-10-30"
    tables = read_json(tmp_path / "v" / "CJ1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == [NEXT]
    # AB1's own start is in March 2014; the fixture has no R&D for AQ2
    overlap = tables["events"][0]["overlap"]
    assert overlap["AB1"] is not None and overlap["AQ2"] is None
    # the June before is not in the segment: counted
    assert tables["events"][0]["repeat"] is not None
    assert tables["window"]["first_session"] == "2014-07-01"
    days = sum(date(2014, 7, 1) <= d <= SPANS["validation"][1] for d in DAYS)
    assert body["hypotheses"]["CJ1"]["days"] == days
    assert_public(tmp_path / "v")
    capsys.readouterr()
    assert validate(db, tmp_path / "v2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))


def test_a_t_between_2_and_3_518_is_a_forward_watch(explored, tmp_path, monkeypatch):
    """The real judge on a given excess; no used segment loaded."""

    db, out = explored
    real, real_excess, ends = tool.load, pr.excess_metrics, []

    def spy(*args):
        ends.append(args[3])
        return real(*args)

    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(tool, "load", spy)
    monkeypatch.setattr(
        pr, "excess_metrics", lambda v: {**real_excess(v), "mean": 0.001, "t": 3.5179}
    )
    monkeypatch.setattr(pr, "daily_returns", lambda equity: [0.001] * len(equity))
    assert validate(db, tmp_path / "v", passed_report(out, tmp_path)) == 0
    assert ends == [SPANS["validation"][1]]
    row = read_json(tmp_path / "v" / "explore.json")["hypotheses"]["CJ1"]
    assert row["verdict"] == ex.FORWARD_WATCH
    text = (tmp_path / "v" / "explore.md").read_text(encoding="utf-8")
    assert "前瞻觀察" in text and "t < 3.518（沒有 t 下限）" in text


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
    for word in ("excess", "absolute", "verdict", '"equity"', '"curves"', "invested",
                 "fillable"):  # fmt: skip
        assert word not in dumped, word
    assert_public(out)
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert list(body["segments"]) == ["exploration"]
    part = body["segments"]["exploration"]
    row = part["hypotheses"]["CJ1"]
    assert set(part["load_seconds_parts"]) == {
        "panel", "citations", "ce1", "bu1", "statements", "members",
    }  # fmt: skip
    checks = part["checks"]
    assert {checks.get(k, 0) for k in tool.ASKED_CHECKS} == {0}
    assert checks["repeated"] == 6 and checks["companies"] == 0
    assert checks["unclassed"] == checks["patents"]  # C9, once a patent
    assert 0 < checks["no_class"] and checks["no_citation"] == 0
    q = row["questions"]
    assert q["events"][0] == [T] and q["ask"] is True
    assert q["sessions_differ"] == [] and q["versions"] == {} and q["data"] == {}
    assert [r["day"] for r in q["rows"]] == [T]
    tables = read_json(explored_once[1] / "CJ1" / "tables.json")
    for key in ("events", "gone", "overlap", "spearman"):
        assert row[key] == tables[key], key
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in text and "峰值記憶體" in text
    share = checks["unclassed"] / checks["citations"]
    assert f"被引專利沒有任何類別的比例 {tool._pct(share, 1)}" in text


def test_the_validations_coverage_is_its_own_run_without_a_report(copied, tmp_path):
    out = tmp_path / "coverage"
    assert run(copied, out, "validation", "--coverage-only") == 0
    body = read_json(out / "coverage.json")
    assert list(body["segments"]) == ["validation"]
    assert body["read_until"] == "2014-10-30"
    row = body["segments"]["validation"]["hypotheses"]["CJ1"]
    assert [e["signal_date"] for e in row["events"]] == [NEXT]
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert_public(out)


@pytest.mark.parametrize(
    "extra", [["--hypotheses", "CJ1"], ["--exploration-url", URL]], ids=lambda e: e[0]
)
@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_coverage_only_takes_no_hypotheses_nor_report(tmp_path, segment, extra):
    with pytest.raises(SystemExit):
        run(tmp_path / "x.db", tmp_path, segment, "--coverage-only", *extra)


def later(day: str) -> tuple[str, ...]:
    """Every bar, dividend and patent after ``day`` changed; not the bars of
    the transfer: whether the two are joined is read from its own day's
    (第 10 點), after a T before it."""

    return (
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5, volume = 9000000 where trading_date > '{day}' "
        f"and instrument_id not in ({OLD}, {NEW})",
        f"delete from corporate_actions where action_date > '{day}'",
        "insert into corporate_actions (instrument_id, action_date, action_type, "
        "details_json, source, collected_at) select id, date('" + day + "', '+' || "
        "(3 + id) || ' days'), 'ex_dividend', '{\"price_factor\": 0.5}', 'test', "
        "'2026-12-23 00:00:00' from instruments where id between 1 and 9",
        "delete from us_patent_citations where patent_id in (select patent_id from "
        f"us_patents where patent_date > '{day}')",
    )


def test_data_after_the_exploration_do_not_change_it(
    explored_once, fixture_db, tmp_path
):
    """The bars, the dividends and the patents after the segment's end."""

    _db, out = explored_once
    other = copy_of(fixture_db, tmp_path)
    execute(other, *later(SPANS["exploration"][1].isoformat()))
    with pytest.MonkeyPatch.context() as m:
        compressed(m, tmp_path, other)
        assert explore(other, tmp_path / "again") == 0
    for name in ("equity.csv", "picks.csv", "trades.csv"):
        assert (out / "CJ1" / name).read_bytes() == (
            tmp_path / "again" / "CJ1" / name
        ).read_bytes(), name
    mine, theirs = (
        read_json(d / "CJ1" / "tables.json") for d in (out, tmp_path / "again")
    )
    for key in ("events", "excess", "absolute", "verdict"):
        assert mine[key] == theirs[key], key


def covered(fixture_db, folder: Path, *sql: str) -> dict:
    """--coverage-only of a segment with both June T, after ``sql``."""

    folder.mkdir()
    db = copy_of(fixture_db, folder)
    execute(db, *sql)
    with pytest.MonkeyPatch.context() as m:
        compressed(m, folder, db)
        m.setattr(tool, "SEGMENTS", {**SPANS, "exploration": (None, DAYS[-1])})
        assert explore(db, folder / "out", "--coverage-only") == 0
    body = read_json(folder / "out" / "coverage.json")
    return body["segments"]["exploration"]["hypotheses"]["CJ1"]


def test_no_column_of_the_coverage_reads_after_its_t(fixture_db, tmp_path):
    """決定 7984341234 第 2 點: with everything after the last T changed no
    column moves; after the first T, that T's columns do not (the second's do),
    the overlap with CE1, on the month's returns, too."""

    plain = covered(fixture_db, tmp_path / "plain")
    assert [e["signal_date"] for e in plain["events"]] == [T, NEXT]
    assert all(e["overlap"]["CE1"] is not None for e in plain["events"])
    after = covered(fixture_db, tmp_path / "after", *later(NEXT))
    for key in ("events", "gone", "overlap", "spearman", "window"):
        assert after[key] == plain[key], key
    middle = covered(fixture_db, tmp_path / "middle", *later(T))
    assert middle["events"][0] == plain["events"][0]
    assert middle["events"][1] != plain["events"][1]


# --- the code the verdict runs (PR #1786 review 必修 2) ---------------------------------

# Called on the way and not in a verdict's numbers: the listed parts, the
# report's metrics, times and labels; the connections and paths; the chips,
# the revenues and the quarters of the shared loader, which CJ1 does not read.
LISTED_ONLY = {
    "round65_research": {
        "listed_event", "_listed", "quarter_on", "spread", "joined_statements",
    },
    "round61_research": {"Context.panel", "gone_kind", "gone_by_year", "_by_year", "table_checks", "main_class"},
    "round55_research": {"_summary"},
    "round50_research": {"industries_of", "_timed"},
    "round23_research": {"_timed"},
    "round14_research": {"quarter_events"},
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

    monkeypatch.setattr(r64, "ce1_names", lambda *a: set())
    monkeypatch.setattr(r55, "aq2_order", lambda *a: (set(), {}))
    monkeypatch.setattr(r32, "other_names", lambda *a: set())
    monkeypatch.setattr(r61, "bu1_names", lambda *a: set())
    monkeypatch.setattr(r61, "load_patents", lambda *a: ([], {}))
    monkeypatch.setattr(r55, "load_grants", lambda *a: {})
    monkeypatch.setattr(r55, "load_q4", lambda *a: {})
    monkeypatch.setattr(r61, "joined_grants", lambda *a: {})
    monkeypatch.setattr(r61, "joined_q4", lambda *a: {})
    monkeypatch.setattr(r32, "load_quarter_statements", lambda *a: {})
    monkeypatch.setattr(tool.r15, "load_statements", lambda *a: {})
    monkeypatch.setattr(ms, "group_members", lambda *a: ({}, set(), set()))
    monkeypatch.setattr(ms, "read_members", lambda *a: {})
    backend, research = base.ROOT / "backend", base.ROOT / "tools" / "research"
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
        inputs = tool.Inputs(copied, ms.members_path(copied))
        ctx = inputs.load("exploration", tmp_path / "raw")
        return tool.run_portfolio(ctx, copied, "CJ1", "exploration")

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


def test_the_tables_and_the_columns_refuse_every_run(refusing, monkeypatch, capsys):
    _db, go = refusing
    has, columns = r23.has_table, r50.columns_of
    needed = [
        *((t, c) for t, names in r61.PATENT_COLUMNS.items() for c in names),
        (tool.ASSIGNEE_TABLE, "assignee_sequence"),
        *((tool.CITATION_TABLE, c) for c in tool.CITATION_COLUMNS),
    ]
    for table in (*r61.PATENT_COLUMNS, "fundamental_snapshots"):
        with monkeypatch.context() as m:
            m.setattr(r23, "has_table", lambda d, t, x=table: t != x and has(d, t))
            assert go() == 2
            assert any(f"has no {table} table" in x for x in refused(capsys)), table
    for table, column in needed:
        with monkeypatch.context() as m:
            m.setattr(
                r50, "columns_of",
                lambda d, t, x=(table, column): set(columns(d, t))
                - ({x[1]} if t == x[0] else set()),
            )  # fmt: skip
            assert go() == 2
            words = f"the {table} table has no {column} column"
            assert any(words in line for line in refused(capsys)), words


def test_a_db_without_the_tables_is_refused(copied, tmp_path, capsys):
    execute(copied, "drop table us_patent_citations", "drop table patent_grants",
            "drop table quarterly_statements")  # fmt: skip
    capsys.readouterr()
    assert explore(copied, tmp_path / "x") == 2
    text = " ".join(refused(capsys))
    for table in ("us_patent_citations", "patent_grants", "quarterly_statements"):
        assert f"has no {table} table" in text
    assert not (tmp_path / "x").exists()


def test_another_matching_or_member_table_refuses(refusing, capsys):
    """決定 7984341234 第 1 點: the companies matched again, or the cited
    patents' rows collected again."""

    db, go = refusing
    execute(db, "update us_patent_assignees set instrument_id = 2 where patent_id = "
                "(select min(patent_id) from us_patent_assignees where instrument_id = 1)")  # fmt: skip
    assert go() == 2
    (line,) = refused(capsys)
    assert "the matching was run again" in line
    execute(db, "delete from us_patent_classes where patent_id = 'C0'")
    assert go() == 2
    assert any("us_patent_classes has" in line for line in refused(capsys))
    members = ms.members_path(db)
    members.write_bytes(members.read_bytes() + b" ")
    assert go() == 2
    assert any("not the member table's" in line for line in refused(capsys))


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
        engine([1.02, 1.0098, 1.029996]),  # CJ1: .02, -.01, .02
        engine([1.01, 1.01, 1.01]),  # the population: .01, 0, 0
        engine([1.0, 1.03, 1.03]),  # the sub-population: 0, .03, 0
    )
    days = [date(2014, 4, 30), date(2014, 5, 1), date(2014, 5, 2), date(2014, 5, 5)]
    panel = lib.Panel(days, {}, {}, {d: 100.0 for d in days}, {})
    ctx = SimpleNamespace(panel=panel, end=days[-1], seconds=base.Counter())
    calls = []
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 3))
    monkeypatch.setattr(tool, "plan_cj1", lambda *a, **k: tool.Plan())
    monkeypatch.setattr(tool, "engines", lambda *a: accounts)
    monkeypatch.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 3, "validation": 3})
    monkeypatch.setattr(ex, "delisted_count", lambda *a: delisted)
    monkeypatch.setattr(ex, "explore_judge", lambda *a: calls.append(a) or ex.PASSED)
    result = tool.run_portfolio(ctx, Path("x.db"), "CJ1", "validation", min_t=3.518)
    return result, calls


def test_the_judge_gets_the_excess_over_the_population_and_cj1s_own_return(monkeypatch):
    """By hand: CJ1 less the population is .01, -.01, .02: mean .02/3, sample
    variance (.0006 - 3(.02/3)^2)/2 = 7/30000, t = (.02/3)/sqrt(7/90000) =
    2/sqrt(7); CJ1's own mean .01 (the population's is .01/3); over the
    sub-population the mean is .0 (.02, -.04, .02)."""

    result, calls = judged(monkeypatch)
    assert len(calls) == 1
    segment, days, delisted, excess, absolute, min_t = calls[0]
    assert (segment, days, delisted, min_t) == ("validation", 3, True, 3.518)
    assert excess["mean"] == pytest.approx(0.02 / 3)
    assert excess["t"] == pytest.approx(2 / 7**0.5)
    assert absolute == pytest.approx(0.01)
    assert result["excess"][tool.SUBSET]["mean"] == pytest.approx(0.0, abs=1e-12)
    assert result["verdict"] == ex.PASSED


def test_a_segment_without_a_delisted_company_is_not_judged(monkeypatch):
    result, calls = judged(monkeypatch, delisted=0)
    assert calls == [] and "excess" not in result
    assert (result["verdict"], result["reason"]) == (ex.UNDECIDED, "no_delisted")
