"""tools/research/round66_research.py: the registered CK1's runs (#1822).

The gate ("each once"), the refusals, the joined transfer, the public files
and the code the verdict runs, on test_round61_research.py's synthetic copy
(made-up values and fictional names) with trademarks, year-end total assets
and a name map added; the segments and the first T are moved into its
sessions, everything else is the registered one.  The hash is in
test_round66_definitions.py.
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
from types import ModuleType

import pytest
import test_round61_research as base
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session
from test_round64_links import _tool, entry, one_source  # noqa: F401

from app.models import QuarterlyStatement, TrademarkRegistration, UsPatentCitation

# the tools the fixture's helpers patch are the ones round66_research imports
for _module in [m for m in vars(base).values() if isinstance(m, ModuleType)]:
    if Path(getattr(_module, "__file__", None) or "/").parent.name == "research":
        sys.modules[_module.__name__] = _module
tool = _tool("round66_research")
lib, pr, ex, ms = base.lib, base.pr, base.ex, base.ms
r23, r50, r55, r61 = base.r23, base.r50, base.r55, base.tool
r32, r64, r65 = tool.r32, tool.r64, tool.r65
assert tool.r61 is r61 and tool.r55 is r55 and tool.ex is ex

URL = "https://github.com/YiCheng0608/stock-lab/issues/1822#issuecomment-1"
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
NO_MARK, NO_NAME, NO_ASSETS = 5, 9, 11
MARK = re.compile(r"R20\d{2}")


def marks_of(company: int, year: int) -> int:
    """The fixture's number of trademarks: 1 .. 12."""

    if company in (NO_MARK, NO_NAME):
        return 0
    return 1 + hashlib.sha256(f"{company}:{year}".encode()).digest()[0] % 12


def assets_of(company: int, year: int) -> float:
    return 1e6 * (1 + hashlib.sha256(f"a{company}:{year}".encode()).digest()[0] % 50)


def mark_rows() -> list[dict]:
    """The transfer's last mark of a year is both ids'; every company's first
    of an even id is its subsidiary's."""

    rows = []

    def add(number, day, company, seq=0, sub=False, kind="0"):
        rows.append(
            {"volume": day.year - 1973, "issue": 9, "announce_date": day,
             "register_number": number, "mark_type": kind, "owner_count": 1,
             "owner_seq": seq, "owner_name_zh": f"虛構{company}號",
             "instrument_id": None if sub else company,
             "parent_instrument_id": company if sub else None,
             "available_date": day.replace(day=day.day + 2),
             "available_rule": tool.KNOWN_RULE, "source": "test", "raw_payload_id": 1,
             "data_as_of": day, "collected_at": datetime(2026, 12, 12)}
        )  # fmt: skip

    for year in (2012, 2013, 2014):
        for company in base.STOCKS:
            n = marks_of(company, year)
            for k in range(n):
                number = f"R{year}{company:02d}{k:02d}"
                day = date(year, 1 + k, 16)
                add(number, day, company, sub=company % 2 == 0 and k == 0)
                if company == OLD and k == n - 1:
                    add(number, day, NEW, seq=1)
        add(f"R{year}9999", date(year, 5, 16), 1, kind="2")
    return rows


def statement_rows() -> list[dict]:
    return [
        {"instrument_id": i, "period_end": date(year, 12, 31), "fiscal_period": "Q4",
         "announcement_date": date(year + 1, 3, 31), "total_assets": assets_of(i, year),
         "source": "mops_tifrs_zip", "raw_payload_id": 1, "data_as_of": date(year, 12, 31),
         "collected_at": datetime(2026, 12, 12), "data_json": {}}
        for year in (2011, 2012, 2013)
        for i in base.STOCKS if i != NO_ASSETS
    ]  # fmt: skip


def name_map(path: Path) -> None:
    """The company's own names; NO_NAME's is of other years only."""

    entries = [entry(f"虛構{i}號", f"ZX{i}") for i in base.STOCKS if i != NO_NAME]
    entries.append(entry("虛構九號", f"ZX{NO_NAME}", date(2020, 1, 1)))
    body = {"generated_at": tool.r64.NAME_MAP_GENERATED,
            "entries": [e.to_json() for e in entries]}  # fmt: skip
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")


@pytest.fixture(scope="module")
def fixture_db(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("round66")
    with pytest.MonkeyPatch.context() as m:
        for name, value in SETTINGS.items():
            m.setattr(base, name, value)
        db = base.build(folder / "stock.db")
    engine = create_engine(f"sqlite:///{db}")
    con = sqlite3.connect(db)
    pids = con.execute("select patent_id, patent_date from us_patents").fetchall()
    con.close()
    with Session(engine) as session:
        session.execute(insert(TrademarkRegistration), mark_rows())
        session.execute(insert(QuarterlyStatement), statement_rows())
        # CJ1's list: each patent cites the first two
        first = sorted(p for p, _day in pids)[:2]
        session.execute(
            insert(UsPatentCitation),
            [{"patent_id": pid, "cited_patent_id": cited, "raw_payload_id": 1,
              "citing_date": date.fromisoformat(day)}
             for pid, day in pids for cited in first],
        )  # fmt: skip
        session.commit()
    engine.dispose()
    name_map(r64.name_map_path(db))
    return db


def compressed(m: pytest.MonkeyPatch, tmp_path: Path, db: Path) -> None:
    """The fixture's rows and name map in place of the registered ones."""

    base.compressed(m, tmp_path, db)
    m.setattr(tool, "SEGMENTS", SPANS)
    m.setattr(tool, "MIN_SEGMENT_DAYS", {"exploration": 30, "validation": 10})
    m.setattr(tool, "FIRST_SIGNAL", date.fromisoformat(T))
    m.setattr(r64, "NAME_MAP_SHA256", ex.file_sha256(r64.name_map_path(db)))
    found, digest = tool.marks_digest(db)
    m.setattr(tool, "REGISTERED_ROWS", found)
    m.setattr(tool, "MARKS_SHA256", digest)


def copy_of(db: Path, tmp_path: Path) -> Path:
    copied = base.copy_of(db, tmp_path)
    shutil.copytree(r64.name_map_path(db).parent, r64.name_map_path(copied).parent)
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
    chosen = [] if "--coverage-only" in extra else ["--hypotheses", "CK1"]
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
    data["hypotheses"]["CK1"]["verdict"] = ex.EXPLORATION_PASSED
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
    """範圍: ``assert_public`` of CE1's, and no register number."""

    base.assert_public(folder)
    for path in folder.rglob("*"):
        if path.name in base.PUBLIC:
            assert not MARK.search(path.read_text(encoding="utf-8")), path.name


# --- the runs -----------------------------------------------------------------------


def test_the_exploration_reports_the_round_and_records_the_ledger(explored):
    db, out = explored
    report = read_json(out / "explore.json")
    assert (report["tool"], report["design"], report["round"], report["cumulative"]) == (
        "round66_research", "1822", 66, 116,
    )  # fmt: skip
    assert (report["min_t"], report["validation_min_t"]) == (2.0, 3.520)
    row = report["hypotheses"]["CK1"]
    days = sum(date(2013, 7, 1) <= d <= SPANS["exploration"][1] for d in DAYS)
    assert row["window"]["days"] == row["days"] == days
    assert (row["window"]["event_days"], row["window"]["bought_days"]) == (1, 1)
    # held to the segment's end: none sold before it
    assert row["invested"] == pytest.approx(1.0) and row["unsold_share"] == 1.0
    entries = ex.read_ledger(db.parent / ex.LEDGER_NAME)
    assert [
        (e["hypothesis"], e["tool"], e["segment"], e["version"]) for e in entries
    ] == [("CK1", "round66_research", "exploration", 1)]
    summary = (out / "CK1" / "summary.md").read_text(encoding="utf-8")
    for key, note in tool.OVERLAP_NOTE.items():
        assert key == "private" or note in summary, key
    assert tool.DEGENERATE["CK1"] in summary and tool.LIMITS["CK1"] in summary
    assert "只留在本機" in (out / "CK1" / "README.md").read_text(encoding="utf-8")
    assert_public(out)
    (event,) = read_json(out / "CK1" / "tables.json")["events"]
    # 28 and 31 are one company
    assert (event["members"], event["valued"], event["names"]) == (30, 27, 20)
    assert [event[k] for k in tool.MISSING_ORDER] == [1, 1, 1] and event["late"] == 0
    assert (event["gone"]["delisted"], event["gone"]["joined"]) == (2, 1)
    assert event["repeat"] is None and event["overlap"]["BU1"] is None
    assert event["overlap"]["CJ1"] is not None
    assert set(row["excess"]) == {"days", "mean", "annual", "t"}


def test_the_two_lists_stand_beside_the_verdict(explored):
    """第 9 點: both excesses and their t in the overview's verdict row and the
    line under the summary's verdict, both files public."""

    _db, out = explored
    row = read_json(out / "explore.json")["hypotheses"]["CK1"]
    text = (out / "explore.md").read_text(encoding="utf-8")
    assert "本輪 1 個、累計 116 個" in text and "驗證段 t ≥ 3.520" in text
    lines = text.splitlines()
    head = next(x for x in lines if x.startswith("| 代號 |"))
    mine = next(x for x in lines if x.startswith("| CK1 |"))
    names = [c.strip() for c in head.strip("|").split("|")]
    values = [c.strip() for c in mine.strip("|").split("|")]
    summary = (out / "CK1" / "summary.md").read_text(encoding="utf-8").splitlines()
    under = next(k for k, x in enumerate(summary) if x.startswith("- 判定：")) + 1
    for key, words in (("small_excess", "對對照名單超額（只列出）"),
                       ("subset_excess", "對有值子母體超額（只列出）")):  # fmt: skip
        part = row[key]
        assert part["mean"] is not None and part["t"] is not None
        cells = [tool._pct(part["mean"], 3), tool._t(part["t"])]
        at = names.index(words)
        assert values[at : at + 2] == cells
        assert all(cell in summary[under] for cell in cells)
    assert row["verdict"] in values[names.index("判定")]
    said = row["small_excess"]["mean"] <= 0
    assert (row["size_note"] == tool.SIZE_SENTENCE) is said
    assert any(x.startswith("**CK1：" + tool.SIZE_SENTENCE) for x in lines) is said
    head = (out / "CK1" / "equity.csv").read_text(encoding="utf-8").splitlines()[0]
    assert tool.SMALL in head.split(",") and tool.SUBSET in head.split(",")


def by_hand(year: int, picks: int = 20) -> tuple[list[int], list[int], dict, dict]:
    """T of ``year``: both lists from the fixture's own formulas."""

    of = {i: marks_of(i, year - 1) for i in base.STOCKS}
    size = {i: assets_of(i, year - 1) for i in base.STOCKS if i != NO_ASSETS}
    valued = [i for i in of if of[i] and i in size]
    day = date.fromisoformat(T if year == 2013 else NEXT)

    def tie(i):
        return pr.tie_break(day, NEW if i == OLD else i)

    return (
        sorted(valued, key=lambda i: (-of[i] / size[i], tie(i)))[:picks],
        sorted(valued, key=lambda i: (size[i], tie(i)))[:picks],
        of, size,
    )  # fmt: skip


def test_the_lists_are_the_fixtures_by_hand(explored):
    _db, out = explored
    lines = (out / "CK1" / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(tool.PICK_FIELDS)
    rows = [line.split(",") for line in lines[1:]]
    names, small, of, size = by_hand(2013)
    for label, expected in (("CK1", names), (tool.SMALL, small)):
        mine = [r for r in rows if r[1] == label]
        assert [r[4] for r in mine] == [f"ZX{i}" for i in expected]
        for r, i in zip(mine, expected):
            assert int(r[6]) == of[i] and float(r[7]) == size[i]
            assert float(r[5]) == pytest.approx(of[i] / size[i], rel=1e-5)


def test_the_joined_transfer_is_one_company_before_its_day(copied, tmp_path):
    ctx = base.one_process(
        lambda: tool.load(copied, ms.members_path(copied), r64.name_map_path(copied),
                          tool.LOAD_FROM, DAYS[-1], tmp_path / "raw")
    )  # fmt: skip
    assert OLD not in ctx.panel.series and NEW in ctx.panel.series
    day = date.fromisoformat(T)
    assert day < base.MOVED
    mine, found, _late = tool.on_day(ctx, day, [NEW])
    assert OLD not in mine
    # the mark of both ids once, and the old id's total assets
    assert found[NEW].marks == marks_of(OLD, 2012)
    assert found[NEW].assets == assets_of(OLD, 2012)
    assert ctx.checks["repeated"] == 3  # 2012 .. 2014
    # by the table's own ids: another company's
    assert (ctx.checks["extra"], ctx.checks["extra_companies"]) == (3, 3)
    assert tool.industries_of(ctx, day, [NEW])["unknown"] == 0


def test_the_exploration_runs_once(explored, capsys):
    db, out = explored
    capsys.readouterr()
    assert explore(db, out.parent / "again") == 2
    assert any("CK1 already in" in line for line in refused(capsys))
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
    assert thresholds == [3.520]
    assert order[:3] == [["started"], "load", ["finished"]]
    assert [end for end, _r, _a in loads] == [SPANS["validation"][1], base.LAST_DAY]
    assert loads[1][2] == [False]
    body = read_json(tmp_path / "v" / "explore.json")
    assert list(body["used"]) == ["CK1"] and body["read_until"] == "2014-10-30"
    tables = read_json(tmp_path / "v" / "CK1" / "tables.json")
    assert [e["signal_date"] for e in tables["events"]] == [NEXT]
    # the fixture has no R&D for AQ2
    overlap = tables["events"][0]["overlap"]
    assert overlap["CJ1"] is not None and overlap["AQ2"] is None
    # the June before is not in the segment: counted
    assert tables["events"][0]["repeat"] is not None
    assert tables["window"]["first_session"] == "2014-07-01"
    days = sum(date(2014, 7, 1) <= d <= SPANS["validation"][1] for d in DAYS)
    assert body["hypotheses"]["CK1"]["days"] == days
    assert_public(tmp_path / "v")
    capsys.readouterr()
    assert validate(db, tmp_path / "v2", report) == 2
    assert any("the validation runs once" in line for line in refused(capsys))


def test_a_t_between_2_and_3_520_is_a_forward_watch(explored, tmp_path, monkeypatch):
    """The real judge on a given excess; no used segment loaded."""

    db, out = explored
    real, real_excess, ends = tool.load, pr.excess_metrics, []

    def spy(*args):
        ends.append(args[4])
        return real(*args)

    keep_hash(monkeypatch, out / "explore.json")
    monkeypatch.setattr(tool, "load", spy)
    monkeypatch.setattr(
        pr, "excess_metrics", lambda v: {**real_excess(v), "mean": 0.001, "t": 3.5199}
    )
    monkeypatch.setattr(pr, "daily_returns", lambda equity: [0.001] * len(equity))
    assert validate(db, tmp_path / "v", passed_report(out, tmp_path)) == 0
    assert ends == [SPANS["validation"][1]]
    row = read_json(tmp_path / "v" / "explore.json")["hypotheses"]["CK1"]
    assert row["verdict"] == ex.FORWARD_WATCH
    text = (tmp_path / "v" / "explore.md").read_text(encoding="utf-8")
    assert "前瞻觀察" in text and "t < 3.520（沒有 t 下限）" in text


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
    row = part["hypotheses"]["CK1"]
    assert set(part["load_seconds_parts"]) == {
        "panel", "trademarks", "assets", "names", "cj1", "bu1", "aq2", "members",
    }  # fmt: skip
    checks = part["checks"]
    assert {checks.get(k, 0) for k in tool.ASKED_CHECKS} == {0}
    assert checks["repeated"] == 2 and checks["companies"] == 0  # to the end
    assert checks["extra"] == checks["extra_companies"] == 3  # the whole table
    assert checks["other_type"] == 2
    q = row["questions"]
    assert q["events"][0] == [T] and q["ask"] is True
    assert q["sessions_differ"] == [] and q["versions"] == {} and q["data"] == {}
    assert q["rows"] == []  # the fixture's T is not a registered one
    tables = read_json(explored_once[1] / "CK1" / "tables.json")
    for key in ("events", "gone", "overlap", "spearman"):
        assert row[key] == tables[key], key
    text = (out / "coverage.md").read_text(encoding="utf-8")
    assert "探索段前先提問的情況" in text and "峰值記憶體" in text
    for key, words in tool.CHECK_NAMES.items():
        assert f"| {words} | {checks.get(key, 0)} |" in text, key


def test_the_validations_coverage_is_its_own_run_without_a_report(copied, tmp_path):
    out = tmp_path / "coverage"
    assert run(copied, out, "validation", "--coverage-only") == 0
    body = read_json(out / "coverage.json")
    assert list(body["segments"]) == ["validation"]
    assert body["read_until"] == "2014-10-30"
    row = body["segments"]["validation"]["hypotheses"]["CK1"]
    assert [e["signal_date"] for e in row["events"]] == [NEXT]
    assert not ex.read_ledger(copied.parent / ex.LEDGER_NAME)
    assert_public(out)


@pytest.mark.parametrize(
    "extra", [["--hypotheses", "CK1"], ["--exploration-url", URL]], ids=lambda e: e[0]
)
@pytest.mark.parametrize("segment", ["exploration", "validation"])
def test_coverage_only_takes_no_hypotheses_nor_report(tmp_path, segment, extra):
    with pytest.raises(SystemExit):
        run(tmp_path / "x.db", tmp_path, segment, "--coverage-only", *extra)


def later(day: str) -> tuple[str, ...]:
    """Every bar, dividend, trademark and statement after ``day`` changed; not
    the bars of the transfer: whether the two are joined is read from its own
    day's (第 11 點), after a T before it."""

    return (
        "update market_bars set open = open * 0.7, high = high * 1.6, "
        f"close = close * 1.5, volume = 9000000 where trading_date > '{day}' "
        f"and instrument_id not in ({OLD}, {NEW})",
        f"delete from corporate_actions where action_date > '{day}'",
        "insert into corporate_actions (instrument_id, action_date, action_type, "
        "details_json, source, collected_at) select id, date('" + day + "', '+' || "
        "(3 + id) || ' days'), 'ex_dividend', '{\"price_factor\": 0.5}', 'test', "
        "'2026-12-23 00:00:00' from instruments where id between 1 and 9",
        "update trademark_registrations set instrument_id = 3, parent_instrument_id = "
        f"null where announce_date > '{day}'",
        "update quarterly_statements set total_assets = 1 where announcement_date > "
        f"'{day}' and instrument_id < 9",
    )


def test_data_after_the_exploration_do_not_change_it(
    explored_once, fixture_db, tmp_path
):
    """The bars, the dividends, the marks and the statements after the segment's end."""

    _db, out = explored_once
    other = copy_of(fixture_db, tmp_path)
    execute(other, *later(SPANS["exploration"][1].isoformat()))
    with pytest.MonkeyPatch.context() as m:
        compressed(m, tmp_path, other)
        assert explore(other, tmp_path / "again") == 0
    for name in ("equity.csv", "picks.csv", "trades.csv"):
        assert (out / "CK1" / name).read_bytes() == (
            tmp_path / "again" / "CK1" / name
        ).read_bytes(), name
    mine, theirs = (
        read_json(d / "CK1" / "tables.json") for d in (out, tmp_path / "again")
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
    return body["segments"]["exploration"]["hypotheses"]["CK1"]


def test_no_column_of_the_coverage_reads_after_its_t(fixture_db, tmp_path):
    """With everything after the last T changed no column moves; after the
    first T, that T's columns do not (the second's do)."""

    plain = covered(fixture_db, tmp_path / "plain")
    assert [e["signal_date"] for e in plain["events"]] == [T, NEXT]
    assert all(e["overlap"]["CJ1"] is not None for e in plain["events"])
    after = covered(fixture_db, tmp_path / "after", *later(NEXT))
    for key in ("events", "gone", "overlap", "spearman", "window"):
        assert after[key] == plain[key], key
    middle = covered(fixture_db, tmp_path / "middle", *later(T))
    assert middle["events"][0] == plain["events"][0]
    assert middle["events"][1] != plain["events"][1]


# --- the code the verdict runs (PR #1786 review 必修 2) ---------------------------------

# Called on the way and not in a verdict's numbers: the listed parts, the
# report's metrics, times and labels; the connections and paths; the chips,
# the revenues and the quarters of the shared loader, which CK1 does not read.
LISTED_ONLY = {
    "round66_research": {
        "listed_event", "_listed", "extra_rows", "variant_names", "assets_place",
    },
    "round65_research": {"quarter_on", "spread", "joined_statements", "window_of"},
    "round64_research": {"gazette", "name_map_path"},
    "round61_research": {"Context.panel", "gone_kind", "gone_by_year", "_by_year"},
    "round55_research": {"_summary"},
    "round50_research": {"industries_of", "_timed"},
    "industry_members": {"group_id"},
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
        "spearman", "average_ranks",
        "_load", "research_report", "connect_read_only", "Series.<lambda>", "owner", "owners",
        "_load_chips", "_load_revenues", "_load_quarters", "_joined_periods",
    },
    "research_report": {"connect_read_only"},
    "read_db": {
        "connect", "open_db", "_stamp", "_side_files", "_changed", "_check",
        "_ImmutableConnection",
    },
    # the name map's rows: which of two missing reasons, not a value
    "worker/patent_gazette.py": {"entry_of", "normalize", "_day"},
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

    monkeypatch.setattr(tool, "cj1_names", lambda *a: set())
    monkeypatch.setattr(r55, "aq2_order", lambda *a: (set(), {}))
    monkeypatch.setattr(r61, "bu1_names", lambda *a: set())
    monkeypatch.setattr(r65, "load_patents", lambda *a: ([], {}))
    monkeypatch.setattr(r55, "load_grants", lambda *a: {})
    monkeypatch.setattr(r55, "load_q4", lambda *a: {})
    monkeypatch.setattr(r61, "joined_grants", lambda *a: {})
    monkeypatch.setattr(r32, "load_quarter_statements", lambda *a: {})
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
        inputs = tool.Inputs(copied, ms.members_path(copied), r64.name_map_path(copied))
        ctx = inputs.load("exploration", tmp_path / "raw")
        return tool.run_portfolio(ctx, copied, "CK1", "exploration")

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
    statements = tool.STATEMENT_TABLE
    for table in (tool.MARK_TABLE, statements, "us_patents", "patent_grants"):
        with monkeypatch.context() as m:
            for module in (r23, r55):
                m.setattr(
                    module, "has_table", lambda d, t, x=table: t != x and has(d, t)
                )
            assert go() == 2
            assert any(f"has no {table} table" in x for x in refused(capsys)), table
    needed = [(tool.MARK_TABLE, c) for c in tool.MARK_FIELDS]
    needed += [(statements, c) for c in (tool.ASSETS, "announcement_date", "source")]
    for table, column in needed:
        with monkeypatch.context() as m:
            for module in (r50, r55):
                m.setattr(
                    module, "columns_of",
                    lambda d, t, x=(table, column): set(columns(d, t))
                    - ({x[1]} if t == x[0] else set()),
                )  # fmt: skip
            assert go() == 2
            words = f"the {table} table has no {column} column"
            assert any(words in line for line in refused(capsys)), words


def test_another_matching_name_map_or_member_table_refuses(refusing, capsys):
    """AC-3: the companies matched again, an issue collected again, another
    name map, another member table; each before the bars."""

    db, go = refusing
    execute(db, "update trademark_registrations set instrument_id = 2 where id = "
                "(select min(id) from trademark_registrations where instrument_id = 1)")  # fmt: skip
    assert go() == 2
    (line,) = refused(capsys)
    assert "the matching was run again" in line
    execute(db, "delete from trademark_registrations where instrument_id = 4")
    assert go() == 2
    assert any("trademark_registrations has" in line for line in refused(capsys))
    names, members = r64.name_map_path(db), ms.members_path(db)
    content = names.read_bytes()
    names.write_bytes(content + b" ")
    assert go() == 2
    (line,) = refused(capsys)
    assert "not the registered name map's" in line and "--name-map" in line
    names.write_bytes(content)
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
