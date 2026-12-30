"""tools/research/forward_statements.py: P2's and A1's fields for the quarters
the daily snapshot wrote (#1986).

One company set twice: every quarter from ``t163sb04`` (how the definitions were
judged), and the production database from 2026Q2 on: the snapshot's rows, 2026Q2
in ``quarterly_statements`` from the companies' pages (``mops_t164sb03_04``: no
``report_format``, ``fallbacks``) and 2026Q3 from the OpenAPI feeds
(``twse_t187ap06_07``／``tpex_t187ap06_07``: the feeds' format codes).  Filled, the
second must read as the first.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import Base, FundamentalSnapshot, Instrument, QuarterlyStatement

ROOT = Path(__file__).resolve().parents[1].parent


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fs = _tool("forward_statements")
fw = _tool("forward_watch")
r15, r17 = fs.r15, fs.r17

Q = {
    "2025Q2": (date(2025, 6, 30), date(2025, 8, 14)),
    "2025Q3": (date(2025, 9, 30), date(2025, 11, 14)),
    "2025Q4": (date(2025, 12, 31), date(2026, 3, 31)),
    "2026Q1": (date(2026, 3, 31), date(2026, 5, 15)),
    "2026Q2": (date(2026, 6, 30), date(2026, 8, 14)),
    "2026Q3": (date(2026, 9, 30), date(2026, 11, 16)),
}
PAGES, FEEDS = "2026Q2", "2026Q3"
CONSOLIDATED, INDIVIDUAL, BANK, OTHER, BLANK, NEW, ALONE, ARCHIVE, NO_ROW = range(1, 10)
IDS = range(1, 10)
END = date(2026, 12, 30)
FIRST = {NEW: "2026Q2", ALONE: "2026Q2"}  # listed since: no quarter before
FORMATS = {BANK: ("bank", "basi"), OTHER: ("other", "mim")}


def truth(i: int, name: str) -> dict | None:
    """The company's quarter; None before its first or, for ALONE, after it."""

    at = list(Q).index(name)
    if name in ("2026Q3",) and i == ALONE:
        return None
    if at < list(Q).index(FIRST.get(i, "2025Q2")):
        return None
    k = Q[name][0].month // 3
    general = i not in FORMATS
    return {
        "format": FORMATS.get(i, ("general", "ci"))[0],
        "code": FORMATS.get(i, ("general", "ci"))[1],
        "revenue": 1000.0 * k + i,
        "gross": 300.0 * k + at if general and i != BLANK else None,
        "operating": 200.0 * k + at if general else None,
        "net": 100.0 * k + at,
        "parent": None if i == INDIVIDUAL else 90.0 * k + at,
        "eps": 1.5 * k,
    }


def cell(value: float | None) -> str:
    return "--" if value is None else f"{value:,.0f}"


def t163sb04(v: dict) -> dict:
    data = {"report_format": v["format"], r17.EPS: str(v["eps"])}
    if v["format"] == "general":
        data |= {
            r15.REVENUE: cell(v["revenue"]),
            r15.GROSS[0]: cell(v["gross"]),
            r15.OPERATING: cell(v["operating"]),
            r15.NET: cell(v["net"]),
            r17.NET: cell(v["parent"]),
        }
    return data


def build(path: Path, production: bool) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    snapshots, statements = [], []
    for i in IDS:
        for name, (end, announced) in Q.items():
            v = truth(i, name)
            if v is None:
                continue
            daily = production and name in (PAGES, FEEDS) and i != ARCHIVE
            source = "mops_fundamental" if daily else "mops_t163sb04"
            data = t163sb04(v)
            if i == ARCHIVE:  # a delisted company: EPS and the format only
                source, data = "mops_tifrs_zip", {"report_format": "general"}
            elif daily:
                data = {"營業收入": f"{v['revenue']:.2f}", "營業利益": "1.00",
                        "稅後淨利": "1.00", "基本每股盈餘(元)": "1"}  # fmt: skip
            snapshots.append(
                {
                    "instrument_id": i,
                    "period_end": end,
                    "fiscal_period": f"Q{end.month // 3}",
                    "announcement_date": announced,
                    "revenue": v["revenue"],
                    "eps": v["eps"],
                    "data_json": data,
                    "source": source,
                }
            )
            if name not in (PAGES, FEEDS) or i == NO_ROW:
                continue
            exchange = "twse" if i % 2 else "tpex"
            details: dict = {
                "fallbacks": ["net_income_parent_ytd"] if v["parent"] is None else []
            }
            if name == FEEDS:
                details["report_format"] = v["code"]
            statements.append(
                {
                    "instrument_id": i,
                    "period_end": end,
                    "fiscal_period": f"Q{end.month // 3}",
                    # first fetched months after the event day
                    "announcement_date": date(2026, 12, 19),
                    "gross_profit_ytd": v["gross"],
                    "operating_income_ytd": v["operating"],
                    "net_income_ytd": v["net"],
                    "net_income_parent_ytd": v["net"]
                    if v["parent"] is None
                    else v["parent"],
                    "source": f"{exchange}_t187ap06_07"
                    if name == FEEDS
                    else "mops_t164sb03_04",
                    "raw_payload_id": 1,
                    "data_as_of": end,
                    "collected_at": datetime(2026, 12, 19),
                    "data_json": details,
                }
            )
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [
                {"id": i, "exchange": "TWSE" if i % 2 else "TPEx", "symbol": f"S{i}",
                 "name": f"N{i}", "instrument_type": "stock", "status": "active"}
                for i in IDS
            ],
        )  # fmt: skip
        db.execute(insert(FundamentalSnapshot), snapshots)
        db.execute(insert(QuarterlyStatement), statements)
        db.commit()
    engine.dispose()
    return path


@pytest.fixture(scope="module")
def dbs(tmp_path_factory) -> SimpleNamespace:
    folder = tmp_path_factory.mktemp("statements")
    return SimpleNamespace(
        judged=build(folder / "judged.db", False),
        production=build(folder / "production.db", True),
    )


LOAD = {"P2": r15.load_statements, "A1": r17.load_share_statements}


def load(db: Path, code: str) -> dict:
    return LOAD[code](db, dict.fromkeys(IDS), END)


def rows_of(history: list) -> dict:
    """By quarter, without P2's note of which gross column it read."""

    out = {}
    for row in history:
        values = dict(vars(row))
        values.pop("gross_fallback", None)
        out[row.period_end] = values
    return out


@pytest.mark.parametrize("code", ["P2", "A1"])
@pytest.mark.parametrize("i", [CONSOLIDATED, INDIVIDUAL, NEW, OTHER, BANK])
def test_the_filled_rows_are_t163sb04s(dbs, code, i):
    filled, _counts = fs.fill(dbs.production, code, load(dbs.production, code), END)
    got, judged = rows_of(filled[i]), rows_of(load(dbs.judged, code)[i])
    assert got.keys() == judged.keys()
    for end, row in judged.items():
        # another format is refused by its name: its fields are never read
        keys = ("announced", "period_end", "report_format")
        assert {k: got[end][k] for k in keys} == {k: row[k] for k in keys}
        if row["report_format"] == "general":
            assert got[end] == row


def test_without_the_fill_the_quarters_lack_the_fields(dbs):
    for code in ("P2", "A1"):
        for row in load(dbs.production, code)[CONSOLIDATED][-2:]:
            assert row.report_format is None and row.net is None


def test_an_individual_reports_parent_share_stays_missing(dbs):
    filled, _counts = fs.fill(dbs.production, "A1", load(dbs.production, "A1"), END)
    assert [row.net for row in filled[INDIVIDUAL]] == [None] * len(Q)
    # P2 reads the whole net income, which it has
    p2, _counts = fs.fill(dbs.production, "P2", load(dbs.production, "P2"), END)
    assert all(row.net is not None for row in p2[INDIVIDUAL])


def test_only_the_snapshots_rows_are_replaced(dbs):
    """Both sources have a t163sb04 quarter and an archive's: they keep their row."""

    for code in ("P2", "A1"):
        before = load(dbs.production, code)
        after, _counts = fs.fill(dbs.production, code, before, END)
        for i in IDS:
            for old, new in zip(before[i], after[i], strict=True):
                daily = old.period_end >= Q[PAGES][0] and i not in (ARCHIVE, NO_ROW)
                assert (new is old) is not daily
        judged = load(dbs.judged, code)
        same, counts = fs.fill(dbs.judged, code, judged, END)
        assert same is judged and counts.listed() == {}


def test_a_field_that_is_missing_stays_missing(dbs):
    filled, _counts = fs.fill(dbs.production, "P2", load(dbs.production, "P2"), END)
    # no gross profit: the page's row is not called general, the feed's says it is
    pages, feeds = filled[BLANK][-2:]
    assert (pages.report_format, pages.gross) == (None, None)
    assert (feeds.report_format, feeds.gross) == ("general", None)
    # quarterly_statements has no row: as it was
    assert all(row.report_format is None for row in filled[NO_ROW][-2:])
    # listed since, no quarter before nor after
    assert filled[ALONE][-1].report_format is None


def test_the_counts_name_where_a_format_came_from(dbs):
    _filled, counts = fs.fill(dbs.production, "P2", load(dbs.production, "P2"), END)
    assert counts.listed() == {
        # pages: 1 to 4 from the quarter before, NEW from the one after
        "2026-06-30": {
            "replaced": 7, "previous": 4, "next": 1, "no_format": 2, "no_row": 1,
        },
        "2026-09-30": {
            "replaced": 6, "previous": 0, "next": 0, "no_format": 0, "no_row": 1,
        },
    }  # fmt: skip
    text = "\n".join(fs.lines(counts.listed()))
    assert "| 2026Q2 | 7 | 4 | 1 | 2 | 1 |" in text
    assert "| 2026Q3 | 6 | 0 | 0 | 0 | 1 |" in text


def test_the_feeds_codes_are_t163sb04s_names():
    end = Q[FEEDS][0]
    names = {
        c: fs.format_name(c, end) for c in ("ci", "basi", "bd", "fh", "ins", "mim")
    }
    assert names == {
        "ci": "general", "basi": "bank", "bd": "securities", "fh": "holding",
        "ins": "insurance", "mim": "other",
    }  # fmt: skip
    assert fs.format_name("general", end) == "general"
    assert fs.format_name(None, end) is None


def test_an_individual_report_of_the_archive_is_known_by_its_kind(dbs, tmp_path):
    """The research database's rows: ``report_kind``, no ``fallbacks``."""

    engine = create_engine(f"sqlite:///{build(tmp_path / 'stock.db', True)}")
    with Session(engine) as db:
        for row in db.query(QuarterlyStatement):
            kind = "ir" if row.instrument_id == INDIVIDUAL else "cr"
            v = truth(row.instrument_id, PAGES)
            row.source = "mops_tifrs_zip"
            row.data_json = {"report_kind": kind, "report_format": v["format"]}
        db.commit()
    engine.dispose()
    path = tmp_path / "stock.db"
    filled, _counts = fs.fill(path, "A1", load(path, "A1"), END)
    judged = load(dbs.judged, "A1")
    for i in (CONSOLIDATED, INDIVIDUAL):
        assert rows_of(filled[i]) == rows_of(judged[i])


def test_the_definitions_are_the_judged_ones():
    for name in ("P2", "A1", "C1"):
        assert fw.source_problems(name) == []
    assert (
        fw.WATCHES["P2"]["definitions_sha256"],
        fw.WATCHES["A1"]["definitions_sha256"],
        fw.WATCHES["C1"]["definitions_sha256"],
    ) == (
        "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e",
        "505666ec2537fdb6b77086ce6b633bd6b58b4a61de8b7aa5f6213ef18d4c95df",
        "e0597e28bf5566d571776e0b70c3a0ad67d3feadb5c25455532649ca4e118291",
    )


# --- the check --------------------------------------------------------------------


def test_the_limits_are_the_largest_of_2014_to_2026q1_plus_ten_points():
    largest = {"P2": (31 + 39) / 372, "A1": (31 + 45) / 372}  # 2015-08-14
    assert fs.LIMITS == {
        code: math.ceil(share * 100 + 10) / 100 for code, share in largest.items()
    }


def checked(monkeypatch, db: Path, code: str, fill: bool, limit: float) -> None:
    statements = load(db, code)
    if fill:
        statements, _counts = fs.fill(db, code, statements, END)
    ids = [CONSOLIDATED, INDIVIDUAL, BANK, OTHER, NEW]
    items = [SimpleNamespace(instrument_id=i) for i in ids]
    day, quarter = date(2026, 11, 16), Q[FEEDS][0]
    ctx = SimpleNamespace(statements=statements, dividends={})
    read = r15.margins_up if code == "P2" else r17.net_issue
    reasons = [read(ctx, item, day, quarter).reason for item in items]
    event = {
        "signal_date": day.isoformat(),
        "quarter": quarter.isoformat(),
        "members": len(ids),
        "stale": reasons.count("stale"),
        "fields": reasons.count("fields"),
    }
    monkeypatch.setattr(fs.lib, "universe", lambda *a: [(item, 0) for item in items])
    monkeypatch.setitem(fs.LIMITS, code, limit)
    fs.check(code, None, statements, {"2026": {"events": [event]}})


@pytest.mark.parametrize("code", ["P2", "A1"])
def test_the_check_stops_and_names_the_quarter_the_field_and_the_next_step(
    dbs, monkeypatch, code
):
    with pytest.raises(fs.MissingFields) as stopped:
        checked(monkeypatch, dbs.production, code, fill=False, limit=0.5)
    text = str(stopped.value)
    # 3 of 5: the bank's and the other format's rows are of another format
    assert f"{code} 的事件日 2026-11-16（2026Q3）缺欄位 " in text
    assert "2026Q3 報表格式 5 家" in text
    assert ("2026Q3 營業毛利" in text) is (code == "P2")
    assert ("2026Q3 歸屬母公司淨利 5 家" in text) is (code == "A1")
    assert "等每日大項換到這一季後重跑（2026Q3）" in text
    # P2 needs the quarter before too, which the daily feeds no longer have
    assert ("較早的季每日大項不會再換回去" in text) is (code == "P2")


@pytest.mark.parametrize("code", ["P2", "A1"])
def test_the_check_passes_the_filled_rows(dbs, monkeypatch, code):
    # A1: the individual report and the company listed since lack a field
    checked(monkeypatch, dbs.production, code, fill=True, limit=0.5)


def test_the_check_is_on_more_than_the_limit(monkeypatch):
    event = {"signal_date": "2026-11-16", "quarter": "2026-09-30", "members": 100}
    monkeypatch.setitem(fs.LIMITS, "P2", 0.24)
    monkeypatch.setattr(fs.lib, "universe", lambda *a: [])
    at = {"y": {"events": [{**event, "stale": 4, "fields": 20}]}}
    fs.check("P2", None, {}, at)
    above = {"y": {"events": [{**event, "stale": 5, "fields": 20}]}}
    with pytest.raises(fs.MissingFields):
        fs.check("P2", None, {}, above)


def test_a_stopped_run_exits_3_with_the_reason_also_for_c1(
    dbs, tmp_path, monkeypatch, capsys
):
    def stop(*_args):
        raise fs.MissingFields("P2 …等每日大項換到這一季後重跑（2026Q4）")

    run = {"panel": SimpleNamespace(sessions=[]), "positions": [], "cutoff": None}
    for source in ("explore_research", "round10_research"):
        monkeypatch.setitem(fw.ENGINES, source, lambda *a: run)
    monkeypatch.setitem(fw.ENGINES, "round15_research", stop)
    monkeypatch.setattr(fw, "component_series", lambda run: {})
    monkeypatch.setattr(fw, "held_reductions", lambda *a: {})
    monkeypatch.setattr(fw, "_last_index", lambda run: 0)
    monkeypatch.setattr(
        fw.lib, "_load", lambda name: SimpleNamespace(refusals=lambda *a: [])
    )
    for name in ("P2", "C1"):
        out = tmp_path / name
        argv = ["--db", str(dbs.production), "--watch", name, "--out", str(out)]
        assert fw.main(argv) == 3
        said = json.loads(capsys.readouterr().out)
        assert said == {"stopped": "P2 …等每日大項換到這一季後重跑（2026Q4）"}
        assert list(out.iterdir()) == []
