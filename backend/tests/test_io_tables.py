"""Input-output tables of the research DB (Issue #1453).

The annual page has the shape of 統計表—年表 captured on 2026-12-10 (a base line
「以 N 年基本表為編製基礎」, then a ``<li>`` a year whose xls／xlsx link names
the table and is followed by its ODF link; a 基本表 year links a page instead).
The tables are made up in the two layouts of the source (106 on: a title, a
單位 line, a row of codes and a row of names; 95～104: the 單位 line on the code
row): a few sectors with totals.  No published value is in this file.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import zipfile
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    IoFlow,
    IoSector,
    MarketBar,
    RawPayload,
    TradingCalendarDay,
)
from worker import io_tables as io
from worker import sources

# Taipei 2026-12-10 11:00: outside the quiet times.
MORNING = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)

HOST = "https://ws.dgbas.gov.tw"
URL_SUPPLY = f"{HOST}/001/Upload/463/relfile/11077/232821/f113ia.ods"
URL_USE = f"{HOST}/001/Upload/463/relfile/11077/232821/f113ib.ods"
URL_OLD = f"{HOST}/public/attachment/7122914175example.ods"
URL_OLD_NEW = f"{HOST}/public/attachment/8010110000example.ods"
CREATE_PAGE = "https://www.stat.gov.tw/News_Content.aspx?Create=1&n=2781&s=234130"


# --- the fixtures ------------------------------------------------------------------


def annual_page(old_url: str = URL_OLD, extra: str = "") -> bytes:
    return f"""<html><body>
    <ul><li><a href="News.aspx?n=2781">統計表</a></li></ul>
    <div class="essay"><p><span>
    <p style="padding-left: 40px;">以110年基本表為編製基礎</p>
    <ul style="margin-top: 0;">
    <li>113年<a href="{URL_SUPPLY[:-4]}.xlsx" title="">供給表</a>(<a href="{URL_SUPPLY}"
      title="">ODF</a>)、<a href="{URL_USE[:-4]}.xlsx" title="">購買者價格使用表</a>(<a
      href="{URL_USE}" title="">ODF</a>)</li>
    <li>110年<a href="{CREATE_PAGE}">供給表、購買者價格使用表</a></li>
    </ul>
    <p style="padding-left: 40px;">以100年基本表為編製基礎</p>
    <ul style="margin-top: 0;">
    <li><a href="{old_url[:-4]}.xlsx" target="_new"
      title="104年購買者交易表.xlsx">104年購買者交易表</a>(<a href="{old_url}"
      target="_new" title="ODF">ODF</a>)</li>{extra}
    </ul></span></p></div></body></html>""".encode("utf-8")


def ods(*sheets: list[list[object]], mimetype: bytes = io.ODS_MIMETYPE) -> bytes:
    """An ODF spreadsheet of the given rows: a number is a float cell, a str a
    text cell, None a blank one; each row ends with a repeated blank span."""

    def cell(value: object) -> str:
        if value is None:
            return "<table:table-cell/>"
        if isinstance(value, (int, float)):
            return (
                f'<table:table-cell office:value-type="float" office:value="{value}">'
                f"<text:p>{value:,}</text:p></table:table-cell>"
            )
        return (
            '<table:table-cell office:value-type="string">'
            f"<text:p>{escape(str(value))}</text:p></table:table-cell>"
        )

    tables = []
    for number, rows in enumerate(sheets, start=1):
        body = "".join(
            "<table:table-row>"
            + "".join(cell(v) for v in row)
            + '<table:table-cell table:number-columns-repeated="1000"/>'
            + "</table:table-row>"
            for row in rows
        )
        body += (
            '<table:table-row table:number-rows-repeated="1048000">'
            '<table:table-cell table:number-columns-repeated="1024"/>'
            "</table:table-row>"
        )
        tables.append(f'<table:table table:name="S{number}">{body}</table:table>')
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:'
        'xmlns:office:1.0" xmlns:table="urn:oasis:names:tc:opendocument:xmlns:'
        'table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:spreadsheet>{''.join(tables)}"
        "</office:spreadsheet></office:body></office:document-content>"
    )
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        # A fixed time: the same rows make the same bytes.
        for name, data in (("mimetype", mimetype), ("content.xml", content)):
            archive.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


# 106 on: supply-and-use layout.  AA-AB adds AA and AB; C1 is final demand;
# AA-C1 adds AA, AB and C1 (AA-AB inside, through its parts).  P1 is 原始投入.
USE_ROWS: list[list[object]] = [
    ["113年供給使用表(CxI)"],
    ["單位：新台幣百萬元"],
    ["產業產品", None, "AA", "AB", "AA-AB", "C1", "AA-C1"],
    [None, None, "農耕業", "畜牧業", "中間需要合計", "民間消費", "總需要"],
    ["01", "農產品", 10, 5, 15, 7, 22],
    ["02", "畜牧產品", 3, None, 3, 1, 4],
    ["01-02", "中間投入合計", 13, 5, 18, 8, 26],
    ["P1", "受僱人員報酬", 2, 4, 6],
    ["01-P1", "總投入", 15, 9, 24],
    ["註：本表不含…"],
]
USE_CELLS = 5 + 4 + 5 + 3 + 3  # AB of 02 is blank

# 106 on: the supply table, its total code S1 the alias of a range.
SUPPLY_ROWS: list[list[object]] = [
    ["113年供給表"],
    ["單位：新台幣百萬元"],
    ["產業產品", None, "AA", "AB", "S1=AA-AB", "S2", "S1-S2"],
    [None, None, "農耕業", "畜牧業", "國內生產合計", "商品及服務輸入", "總供給"],
    ["01", "農產品", 9, 1, 10, 12, 22],
    ["02", "畜牧產品", 0, 3, 3, 1, 4],
    ["01-02", "合計", 9, 4, 13, 13, 26],
]

# 95～104: the 單位 line on the code row, 52 products by 63 industries (here 2 by
# 2), A-B=C-D: total demand is total supply.  The 01-02 of AB is off by 1 (the
# source's rounding) and the 01-02 of 58 by 5.
OLD_ROWS: list[list[object]] = [
    ["單位：新台幣百萬元", None, "AA", "AB", "AA-AB", "53", "AA-53=58-59", "58", "59"],
    [
        None,
        None,
        "農耕業",
        "畜牧業",
        "中間需要合計",
        "民間消費",
        "總需要‖總供給",
        "國內生產總額",
        "輸入",
    ],
    ["01 ", "農產", 4, 6, 10, 2, 12, 8, 4],
    ["02 ", "畜產", 1, 1, 2, 1, 3, 2, 1],
    ["01-02", "中間投入", 5, 8, 12, 3, 15, 15, 5],
    ["53", "受僱人員報酬", 1, "－"],
]


def use_file() -> bytes:
    return ods(USE_ROWS)


def supply_file() -> bytes:
    return ods(SUPPLY_ROWS)


def old_file() -> bytes:
    return ods(OLD_ROWS)


# 2024-12-31 + 2: 2026-12-31 has no session in the research DB; 2017-12-29 (Fri)
# is the old file's date, 2018-01-02 its next session.
OLD_MODIFIED = "Fri, 29 Dec 2017 06:17:53 GMT"
S2018 = date(2018, 1, 2)


def answers() -> dict[str, io.Answer]:
    return {
        io.ANNUAL_PAGE: io.Answer(annual_page()),
        URL_SUPPLY: io.Answer(supply_file()),
        URL_USE: io.Answer(use_file()),
        URL_OLD: io.Answer(old_file(), OLD_MODIFIED),
    }


class Fetcher:
    def __init__(self, given: dict[str, io.Answer] | None = None) -> None:
        self.given = answers() if given is None else given
        self.calls: list[str] = []

    def __call__(self, url: str) -> io.Answer:
        self.calls.append(url)
        answer = self.given.get(url)
        if answer is None:
            raise RuntimeError(f"not served: {url}")
        return answer


def add_bars(db, days: list[date]) -> None:
    instrument = Instrument(
        market="TW",
        exchange="TWSE",
        symbol=f"{1101 + len(days)}{days[0].year}",
        name="甲",
        instrument_type="stock",
        status="active",
    )
    db.add(instrument)
    db.flush()
    for day in days:
        db.add(
            MarketBar(
                instrument_id=instrument.id,
                trading_date=day,
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1,
                source="twse",
            )
        )
    db.flush()


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    # The annual tables only; the basic tests give their own list.
    monkeypatch.setattr(io, "BASIC_FILES", ())
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_bars(db, [date(2017, 12, 28), S2018, date(2026, 12, 9)])
        db.commit()
    yield maker
    engine.dispose()


def counter():
    ticks = itertools.count()
    return lambda: next(ticks) * 100.0


def run(factory, fetch, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("monotonic", counter())
    with factory() as db:
        return io.backfill(db, fetch=fetch, **kwargs)


def flows(factory, **where):
    with factory() as db:
        return db.scalars(
            select(IoFlow)
            .filter_by(**where)
            .order_by(IoFlow.year, IoFlow.table_kind, IoFlow.row_code, IoFlow.col_code)
        ).all()


def sectors(factory, **where):
    with factory() as db:
        return db.scalars(
            select(IoSector)
            .filter_by(**where)
            .order_by(IoSector.axis, IoSector.position)
        ).all()


def runs(factory):
    with factory() as db:
        return {
            run_.request_key: run_
            for run_ in db.scalars(
                select(IngestionRun).where(IngestionRun.run_type == io.RUN_TYPE)
            )
        }


# --- the annual page ----------------------------------------------------------------


def test_the_annual_page_gives_each_table_its_odf_file():
    page = io.parse_annual_page(annual_page().decode("utf-8"))
    assert sorted(page.tables) == [
        (2015, "transactions_purchaser"),
        (2024, "supply"),
        (2024, "use_purchaser"),
    ]
    use = page.tables[(2024, "use_purchaser")]
    assert use.url == URL_USE and use.label == "購買者價格使用表"
    assert use.base_year == 2021 and use.edition == "annual"
    old = page.tables[(2015, "transactions_purchaser")]
    assert old.url == URL_OLD and old.base_year == 2011
    # 110 links the basic tables' page, not a file.
    assert list(page.years_elsewhere) == [2021]
    assert page.unknown == []


def test_a_link_naming_no_known_table_is_listed():
    extra = (
        f'<li>103年<a href="{HOST}/x.xls">延長表</a>'
        f'(<a href="{HOST}/x.ods">ODF</a>)購買者交易表</li>'
    )
    page = io.parse_annual_page(annual_page(extra=extra).decode("utf-8"))
    assert page.unknown == ["2014: 延長表"]


def test_a_table_linked_twice_raises():
    extra = (
        f'<li>104年<a href="{HOST}/y.xls">104年購買者交易表</a>'
        f'(<a href="{HOST}/y.ods">ODF</a>)</li>'
    )
    with pytest.raises(io.IoTableError, match="2015 transactions_purchaser twice"):
        io.parse_annual_page(annual_page(extra=extra).decode("utf-8"))


# --- the file -----------------------------------------------------------------------


def test_the_new_layout_reads_codes_names_cells_and_notes():
    parsed = io.parse_table(io.read_ods(use_file()))
    assert parsed.title == "113年供給使用表(CxI)"
    assert parsed.unit == "新台幣百萬元"
    assert parsed.columns[:2] == [("AA", "農耕業"), ("AB", "畜牧業")]
    assert [code for code, _ in parsed.columns] == ["AA", "AB", "AA-AB", "C1", "AA-C1"]
    assert [code for code, _ in parsed.rows] == ["01", "02", "01-02", "P1", "01-P1"]
    assert parsed.rows[0] == ("01", "農產品")
    assert len(parsed.cells) == USE_CELLS
    assert parsed.cells[("01", "AA")] == 10 and ("02", "AB") not in parsed.cells
    # The blank AB of 02 and the cells P1 and 01-P1 leave empty.
    assert parsed.blank_cells == 1 + 2 + 2
    assert parsed.skipped_rows == ["註：本表不含…"]
    assert parsed.text_cells == []


def test_the_old_layout_reads_the_unit_on_the_code_row_and_keeps_text_cells():
    parsed = io.parse_table(io.read_ods(old_file()))
    assert parsed.unit == "新台幣百萬元" and parsed.title == ""
    assert [code for code, _ in parsed.rows] == ["01", "02", "01-02", "53"]
    assert parsed.columns[4] == ("AA-53=58-59", "總需要‖總供給")
    # A text cell is listed, never a value.
    assert parsed.text_cells == [{"row": "53", "column": "AB", "text": "－"}]
    assert ("53", "AB") not in parsed.cells


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        ([["單位：元"], ["01", "x", 1]], "no row of column codes"),
        ([["表"], [None, None, "AA", "AB"], ["01", "x", 1, 2]], "no 單位"),
        ([["單位：元", None, "AA", "AA"], ["01", "x", 1, 2]], "column code twice"),
        ([["單位：元", None, "AA", None, "AB"], ["01", "x", 1]], "without a code"),
        (
            [["單位：元", None, "AA"], ["01", "x", 1], ["01", "y", 2]],
            "row code 01 twice",
        ),
        ([["單位：元", None, "AA"], [None, "x", 1]], "without a code"),
        ([["單位：元", None, "AA"], ["01", "x", "a"]], "no row of numbers"),
    ],
)
def test_a_table_that_does_not_read_raises(rows, error):
    with pytest.raises(io.IoTableError, match=error):
        io.parse_table(io.read_ods(ods(rows)))


def test_a_file_that_is_not_one_ods_sheet_raises():
    with pytest.raises(io.IoTableError, match="2 sheets"):
        io.parse_table(io.read_ods(ods(USE_ROWS, OLD_ROWS)))
    with pytest.raises(io.IoTableError, match="not an ODF spreadsheet"):
        io.read_ods(ods(USE_ROWS, mimetype=b"application/zip"))
    with pytest.raises(io.IoTableError, match="does not read as ODF"):
        io.read_ods(b"<html>error</html>")


# --- the totals ---------------------------------------------------------------------


def test_ranges_of_a_total_code():
    assert io.ranges_of("01-63") == [("01", "63")]
    assert io.ranges_of("S1=AA-SC") == [("AA", "SC")]
    assert io.ranges_of("AA-57=58-64") == [("AA", "57"), ("58", "64")]
    assert io.ranges_of("AA") == [] and io.ranges_of("S2") == []


def test_totals_that_add_up_have_no_mismatch():
    for rows in (USE_ROWS, SUPPLY_ROWS):
        totals = io.check_totals(io.parse_table(io.read_ods(ods(rows))))
        assert totals["mismatches"] == 0, totals
        assert totals["checked"] > 0 and totals["unchecked"] == []


def test_each_total_that_does_not_add_up_is_listed():
    totals = io.check_totals(io.parse_table(io.read_ods(old_file())))
    listed = {(m["axis"], m["total"], m["at"]): m for m in totals["listed"]}
    # AB: 6 + 1 is 7, the total 8; 58: 8 + 2 is 10, the total 15.
    assert listed[("row", "01-02", "AB")]["sum"] == 7
    assert listed[("row", "01-02", "58")]["value"] == 15
    # 1 off over 2 terms is the rounding's; 5 off is not, and is listed first.
    # The 01-02 row under AA-53=58-59 is checked once a range: 16 and 20.
    assert totals["mismatches"] == 5 and totals["beyond_rounding"] == 2
    assert {(m["axis"], m["total"], m["at"]) for m in totals["listed"][:2]} == {
        ("row", "01-02", "58"),
        ("column", "AA-53=58-59", "01-02"),
    }
    # The 53 row has no total under AB-AA, 53 or 58: blank, not a difference.
    assert totals["blank_totals"] > 0
    # 12 = 10 + 2 (AA-53) and 12 = 8 + 4 (58-59): both ranges of one code.
    assert ("column", "AA-53=58-59", "01") not in listed


# --- dates --------------------------------------------------------------------------


def test_a_file_date_on_or_before_the_rule_is_taken_else_the_rule():
    assert io.published(2015, OLD_MODIFIED, base_year=2011) == (
        date(2017, 12, 29),
        io.FILE_DATE,
        date(2017, 12, 29),
    )
    # Put up again in 2015: later than 2010-12-31, the rule stays (2008's base,
    # the 95 basic table, came out 2010-01).
    again = "Mon, 20 Apr 2015 08:49:01 GMT"
    assert io.published(2008, again, base_year=2006) == (
        date(2010, 12, 31),
        io.CONSERVATIVE,
        date(2015, 4, 20),
    )
    assert io.published(2024, None, base_year=2021) == (
        date(2026, 12, 31),
        io.CONSERVATIVE,
        None,
    )
    with pytest.raises(io.IoTableError, match="no base year"):
        io.published(2024, None)


@pytest.mark.parametrize(
    ("year", "base", "last_modified", "expected"),
    [
        # No file date: 2024-12-31 would be before the 110 report (2025-01).
        (2022, 2021, None, date(2025, 1, 31)),
        # A later file date: 2013-12-31 would be before the 100 report (2015-01).
        (2011, 2011, "Thu, 31 Dec 2015 00:42:40 GMT", date(2015, 1, 31)),
        # A file date before the report: pulled up too.
        (2011, 2011, "Wed, 31 Dec 2014 00:00:00 GMT", date(2015, 1, 31)),
        # 2006 on the 95 basic table (2010-01): 2008-12-31 is pulled up.
        (2006, 2006, "Mon, 20 Apr 2015 08:49:01 GMT", date(2010, 1, 31)),
    ],
)
def test_an_annual_table_is_never_dated_before_its_base_report(
    year, base, last_modified, expected
):
    day, basis, _found = io.published(year, last_modified, io.ANNUAL, base)
    assert (day, basis) == (expected, io.BASE_REPORT_COVER)
    assert day >= io.cover_end(base)


def test_a_new_file_is_never_dated_before_the_day_it_came():
    day, basis, _ = io.published(
        2015, OLD_MODIFIED, io.ANNUAL, 2011, date(2026, 12, 10)
    )
    assert (day, basis) == (date(2026, 12, 10), io.REVISED)
    # An earlier day than the rule's leaves the rule.
    day, basis, _ = io.published(2024, None, io.ANNUAL, 2021, date(2026, 12, 10))
    assert (day, basis) == (date(2026, 12, 31), io.CONSERVATIVE)
    # 16:30 UTC is the next day in Taipei.
    assert io.file_date("Sun, 31 Dec 2017 16:30:00 GMT") == date(2018, 1, 1)
    assert io.file_date("not a date") is None


# --- the run ------------------------------------------------------------------------


def test_every_table_is_asked_once_and_written_with_its_provenance(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["status"] == "success", result
    assert fetch.calls == [io.ANNUAL_PAGE, URL_OLD, URL_SUPPLY, URL_USE]
    assert result["requests"] == 4 and result["success"] == 3
    assert result["years_elsewhere"] == {"2021": "110年供給表、購買者價格使用表"}
    # 2006～2024 without a listed table: all but 2015 and 2024.
    assert 2015 not in result["years_without_table"]
    assert 2021 in result["years_without_table"]
    assert len(result["years_without_table"]) == 17
    use = flows(factory, year=2024, table_kind="use_purchaser")
    assert len(use) == USE_CELLS
    for row in use:
        assert row.source == "dgbas_io_table" and row.edition == "annual"
        assert row.unit == "新台幣百萬元" and row.raw_payload_id is not None
        assert row.data_as_of == date(2026, 12, 31)
        assert row.available_basis == "conservative"
        # No session after 2026-12-31 is known yet.
        assert row.available_date is None
    assert result["pending_available"] == [
        "annual:2024:supply",
        "annual:2024:use_purchaser",
    ]
    old = flows(factory, year=2015)
    assert {row.data_as_of for row in old} == {date(2017, 12, 29)}
    assert {row.available_basis for row in old} == {"file_date"}
    assert {row.available_date for row in old} == {S2018}
    names = sectors(factory, year=2024, table_kind="use_purchaser")
    assert [(s.axis, s.code, s.is_total) for s in names][:3] == [
        ("column", "AA", False),
        ("column", "AB", False),
        ("column", "AA-AB", True),
    ]
    assert len(names) == 5 + 5
    manifest = runs(factory)
    table = manifest["io_tables:annual:2015:transactions_purchaser"]
    assert table.status == "success" and table.records == len(old)
    assert table.metadata_json["url"] == URL_OLD
    assert table.metadata_json["last_modified"] == OLD_MODIFIED
    assert table.metadata_json["file_sha256"] == hashlib.sha256(old_file()).hexdigest()
    assert table.metadata_json["totals"]["mismatches"] >= 2
    assert table.metadata_json["text_cells"] == [
        {"row": "53", "column": "AB", "text": "－"}
    ]
    assert result["tables"]["annual:2015:transactions_purchaser"]["rows"] == 4
    assert "io_tables:annual-page:2026-12-10" in manifest
    with factory() as db:
        raw = db.get(RawPayload, table.metadata_json["raw_payload_id"])
        assert raw.endpoint == URL_OLD and raw.source == "dgbas"


def test_a_second_run_asks_only_the_page_and_writes_nothing(factory):
    run(factory, Fetcher())
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [io.ANNUAL_PAGE]
    assert again["status"] == "success" and again["requests"] == 1
    # The 2024 tables are reread for their first session (still unknown): no
    # request and no change.
    assert again["done_before"] == 1 and again["changed"] == 0
    assert again["inserted"] == 0


def test_a_later_run_fills_the_available_date_with_no_request(factory):
    run(factory, Fetcher())
    with factory() as db:
        add_bars(db, [date(2027, 1, 4)])
        db.commit()
    fetch = Fetcher()
    later = run(factory, fetch)
    assert fetch.calls == [io.ANNUAL_PAGE]
    # The 15 cells of the supply table and the 20 of the use table.
    assert later["updated"] == 15 + USE_CELLS and later["pending_available"] == []
    assert {row.available_date for row in flows(factory, year=2024)} == {
        date(2027, 1, 4)
    }


def test_the_stored_calendar_gives_a_session_after_the_bars(factory):
    with factory() as db:
        raw = RawPayload(source="fixture", endpoint="fixture")
        db.add(raw)
        db.flush()
        # The walk from 2026-12-31 reads both years; 2027-01-01 is closed.
        for day in (date(2026, 10, 10), date(2027, 1, 1)):
            db.add(
                TradingCalendarDay(
                    exchange="TWSE",
                    calendar_date=day,
                    year=day.year,
                    kind="closed",
                    name="放假",
                    source="fixture",
                    collected_at=datetime(2026, 1, 1),
                    raw_payload_id=raw.id,
                )
            )
        db.commit()
    result = run(factory, Fetcher())
    assert result["pending_available"] == []
    assert {row.available_date for row in flows(factory, year=2024)} == {
        date(2027, 1, 4)
    }


def test_the_same_file_under_a_new_link_is_not_written_again(factory):
    run(factory, Fetcher())
    given = answers()
    given[io.ANNUAL_PAGE] = io.Answer(annual_page(URL_OLD_NEW))
    given[URL_OLD_NEW] = io.Answer(old_file(), OLD_MODIFIED)
    fetch = Fetcher(given)
    again = run(factory, fetch)
    assert fetch.calls == [io.ANNUAL_PAGE, URL_OLD_NEW]
    assert again["same_file"] == 1 and again["changed"] == 0
    assert (
        runs(factory)["io_tables:annual:2015:transactions_purchaser"].metadata_json[
            "url"
        ]
        == URL_OLD_NEW
    )
    # And the next run does not ask it again.
    third = Fetcher(given)
    run(factory, third)
    assert third.calls == [io.ANNUAL_PAGE]


def test_a_changed_file_rewrites_only_the_cells_that_changed(factory):
    run(factory, Fetcher())
    rows = [list(row) for row in OLD_ROWS]
    rows[2][2] = 5  # 01 AA
    rows[3] = rows[3][:3]  # 02 keeps only AA
    given = answers()
    given[io.ANNUAL_PAGE] = io.Answer(annual_page(URL_OLD_NEW))
    given[URL_OLD_NEW] = io.Answer(ods(rows), OLD_MODIFIED)
    result = run(factory, Fetcher(given))
    table = result["tables"]["annual:2015:transactions_purchaser"]
    # 02 loses its 6 cells but AA; the rest (16 cells, 4 + 7 codes) point to the
    # new file's raw.
    assert table["removed"] == 6 and table["inserted"] == 0
    assert table["updated"] == 16 + 4 + 7
    assert flows(factory, year=2015, row_code="01", col_code="AA")[0].value == 5
    # The new values are dated the day they came (Taipei 2026-12-10), not back
    # at the old file's date; a reapply keeps that.
    assert table["available_basis"] == "revised"
    assert {row.data_as_of for row in flows(factory, year=2015)} == {date(2026, 12, 10)}
    manifest = runs(factory)["io_tables:annual:2015:transactions_purchaser"]
    assert manifest.metadata_json["revised_on"] == "2026-12-10"
    again = run(factory, Fetcher({}), reapply=True)
    assert again["changed"] == 0
    assert {row.available_basis for row in flows(factory, year=2015)} == {"revised"}


def test_reapply_rereads_the_stored_raw_with_no_request(factory):
    run(factory, Fetcher())
    again = run(factory, Fetcher({}), reapply=True)
    assert again["requests"] == 0 and again["reapplied"] == 3
    assert again["changed"] == 0 and again["status"] == "success"
    chosen = run(factory, Fetcher({}), reapply=True, first=2020)
    assert chosen["reapplied"] == 2


def test_a_file_that_does_not_read_writes_nothing_and_is_asked_again(factory):
    given = answers()
    given[URL_USE] = io.Answer(ods([["單位：元"], ["01", "x", 1]]))
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial" and result["failed"] == 1
    assert result["failed_tables"][0]["table"] == "annual:2024:use_purchaser"
    assert flows(factory, table_kind="use_purchaser") == []
    fetch = Fetcher()
    retry = run(factory, fetch)
    assert URL_USE in fetch.calls and retry["status"] == "success"


def test_an_error_page_is_not_stored(factory):
    given = answers()
    given[URL_USE] = io.Answer(b"<html>busy</html>")
    result = run(factory, Fetcher(given))
    assert "not ODF" in result["failed_tables"][0]["error"]
    with factory() as db:
        endpoints = set(db.scalars(select(RawPayload.endpoint)))
    assert URL_USE not in endpoints


def test_a_page_with_no_table_fails_the_run(factory):
    given = {io.ANNUAL_PAGE: io.Answer(b"<html><body>maintenance</body></html>")}
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial"
    assert result["page_failed"].endswith("the annual page links no table")
    assert result["requests"] == 1


def test_an_unknown_link_makes_the_run_partial(factory):
    extra = f'<li>103年<a href="{HOST}/x.xls">延長表</a>(<a href="{HOST}/x.ods">ODF</a>)購買者交易表</li>'
    given = answers()
    given[io.ANNUAL_PAGE] = io.Answer(annual_page(extra=extra))
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial" and result["unknown_links"] == ["2014: 延長表"]


def test_the_years_asked_can_be_chosen(factory):
    fetch = Fetcher()
    result = run(factory, fetch, first=2016, last=2024)
    assert fetch.calls == [io.ANNUAL_PAGE, URL_SUPPLY, URL_USE]
    assert 2015 not in result["years_without_table"]
    assert result["years_without_table"][0] == 2016


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"max_requests": 0}, "--max-requests"),
        ({"first": 2005}, "--first-year must be 2006"),
        ({"first": 2010, "last": 2009}, "before --first-year"),
    ],
)
def test_bad_arguments_are_refused(factory, kwargs, error):
    with pytest.raises(io.Refused, match=error):
        run(factory, Fetcher({}), **kwargs)


def test_max_requests_stops_and_the_next_run_resumes(factory):
    fetch = Fetcher()
    result = run(factory, fetch, max_requests=2)
    assert result["aborted"] == "--max-requests 2 reached"
    assert result["status"] == "partial" and fetch.calls == [io.ANNUAL_PAGE, URL_OLD]
    fetch = Fetcher()
    rest = run(factory, fetch)
    assert fetch.calls == [io.ANNUAL_PAGE, URL_SUPPLY, URL_USE]
    assert rest["status"] == "success" and rest["done_before"] == 1


def test_failed_requests_in_a_row_abort(factory):
    given = {io.ANNUAL_PAGE: io.Answer(annual_page())}
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert result["aborted"] == "3 failed requests in a row"
    assert result["failed"] == 3 and len(fetch.calls) == 4


def test_requests_are_spaced_and_wait_out_the_quiet_hours(factory):
    # Taipei 21:20: the daily's quiet time, until 23:30.
    late = datetime(2026, 12, 10, 13, 20, tzinfo=timezone.utc)
    # The first is the page's run date, the second its request.
    moments = iter([late, late] + [MORNING] * 20)
    slept: list[float] = []
    ticks = iter([0.0, 1.0, 1.5, 10.0, 10.5, 20.0, 20.5, 30.0, 30.5])
    result = run(
        factory,
        Fetcher(),
        now=lambda: next(moments),
        sleep=slept.append,
        monotonic=lambda: next(ticks),
    )
    assert result["status"] == "success"
    assert slept[0] == 130 * 60
    assert slept[1] == pytest.approx(io.REQUEST_INTERVAL_SECONDS - 1.0)


def test_without_the_tables_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    maker = sessionmaker(bind=engine)
    try:
        with maker() as db, pytest.raises(io.Refused, match="init-db"):
            io.backfill(db, fetch=Fetcher({}))
    finally:
        engine.dispose()


# --- the industry map ---------------------------------------------------------------


def _industry_members():
    import importlib.util
    import sys

    path = Path(io.SECTOR_MAP).parent / "industry_members.py"
    spec = importlib.util.spec_from_file_location("industry_members_io", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["industry_members_io"] = module
    spec.loader.exec_module(module)
    return module


def test_the_map_covers_every_industry_code_and_holds_together():
    mapping = io.load_sector_map()
    data = json.loads(io.SECTOR_MAP.read_text(encoding="utf-8"))
    members = _industry_members()
    listed = {code for *_period, codes in members.CODE_PERIODS for code in codes}
    # The members table's codes, 19 綜合 (TWSE, 0 rows) and the codes the
    # classification lists as no industry.
    general = listed | {"19"}
    covered = set(mapping) | set(data["unmapped"])
    assert general <= covered, sorted(general - covered)
    assert covered | set(data["not_industries"]) == general | {"07", "13", "80", "91"}
    # Each sector a code names is one of the 63 of the annual tables.
    assert len(data["sectors"]) == 63
    assert {s for weights in mapping.values() for s in weights} <= set(data["sectors"])
    # The electronics codes fall on two manufacturing sectors (and GA, JC).
    electronics = {
        s for code in ("24", "25", "26", "27", "28", "31") for s in mapping[code]
    }
    assert electronics == {"CR", "CS"}


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda d: d["codes"]["01"].update(sectors={"ZZ": 1.0}), "unknown sectors"),
        (lambda d: d["codes"]["01"].update(sectors={"CO": 0.5}), "add up to 1"),
        (
            lambda d: d["codes"]["01"].update(sectors={"CO": 1.5, "CN": -0.5}),
            "positive",
        ),
        (lambda d: d["codes"]["01"].update(reason=""), "no reason"),
        (lambda d: d["unmapped"].update({"01": {"name": "x", "reason": "y"}}), "both"),
    ],
)
def test_a_map_that_does_not_hold_together_raises(tmp_path, change, error):
    data = json.loads(io.SECTOR_MAP.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "map.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        io.load_sector_map(path)


# --- the command --------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "io-tables", "backfill"])
    monkeypatch.setattr(
        cli, "run_io_backfill", lambda *a, **k: pytest.fail("ran without the marker")
    )
    monkeypatch.setattr(
        cli.scheduled_job,
        "MaintenanceHold",
        lambda *a, **k: pytest.fail("held maintenance mode before refusing"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        io, "fetch_official", lambda *a, **k: pytest.fail("sent a request")
    )
    assert io.run_io_backfill(db_path=tmp_path / "stock.db")["status"] == "refused"


def test_the_runner_passes_its_arguments(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append((first, last, kwargs))
        if first == 9:
            raise io.Refused("no")
        return {"status": "success"}

    monkeypatch.setattr(io, "backfill", backfill)
    result = io.run_io_backfill(
        2006, 2010, max_requests=5, db_path=tmp_path / "stock.db"
    )
    assert result == {"status": "success"}
    assert seen == [(2006, 2010, {"reapply": False, "max_requests": 5})]
    refused = io.run_io_backfill(9, db_path=tmp_path / "stock.db")
    assert refused == {"status": "refused", "error": "no"}


def test_the_command_holds_maintenance_but_not_the_official_host_floor():
    from worker import cli

    args = argparse.Namespace(command="io-tables", io_tables_command="backfill")
    assert cli.maintenance_guarded(args) == "io-tables backfill"
    # The module paces its own requests (one try, 3.5 seconds).
    assert cli.backfill_command(args) is None


def test_the_command_passes_its_arguments(monkeypatch):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_io_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "io-tables",
            "backfill",
            "--first-year",
            "2006",
            "--last-year",
            "2010",
            "--reapply",
            "--max-requests",
            "4",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["first"] == 2006 and seen["last"] == 2010
    assert seen["reapply"] is True and seen["max_requests"] == 4


# --- the migration ------------------------------------------------------------------

TABLES = ("io_flows", "io_sectors")
REVISION = "0072_io_tables"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_empty_tables_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    assert previous == "0071_drop_redundant_indexes"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, REVISION)
        present = inspect(engine)
        for table in TABLES:
            assert table in present.get_table_names()
            with engine.connect() as connection:
                count = connection.exec_driver_sql(f"SELECT count(*) FROM {table}")
                assert count.scalar() == 0
            referred = {
                item["referred_table"] for item in present.get_foreign_keys(table)
            }
            assert referred == {"raw_payloads"}
        unique = {
            table: [
                item["column_names"] for item in present.get_unique_constraints(table)
            ]
            for table in TABLES
        }
        assert unique == {
            "io_flows": [["edition", "year", "table_kind", "row_code", "col_code"]],
            "io_sectors": [["edition", "year", "table_kind", "axis", "code"]],
        }
        nullable = {c["name"]: c["nullable"] for c in present.get_columns("io_flows")}
        assert nullable["available_date"] is True and nullable["value"] is False
        assert nullable["data_as_of"] is False and nullable["raw_payload_id"] is False
        command.downgrade(config, previous)
        names = inspect(engine).get_table_names()
        assert not set(TABLES) & set(names)
        command.upgrade(config, REVISION)
        assert set(TABLES) <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(_alembic(engine), REVISION)
        Base.metadata.create_all(
            created, tables=[Base.metadata.tables[t] for t in TABLES]
        )

        def shape(bind, table):
            columns = [
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(table)
            ]
            indexes = sorted(
                tuple(i["column_names"]) for i in inspect(bind).get_indexes(table)
            )
            return sorted(columns), indexes

        for table in TABLES:
            assert shape(engine, table) == shape(created, table)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_tables(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert set(TABLES) <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM schema_migrations WHERE version='{REVISION}'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()


# --- the basic tables (XML) ---------------------------------------------------------

URL_BASIC = f"{HOST}/001/Upload/461/relfile/11525/234912/f110c20.xml"


def basic_xml(
    cells: list[tuple[str, str, str]], title: str = "110年63部門購買者價格交易表"
) -> bytes:
    body = "".join(
        f"<OBS><OUTPUT_IO>{column}</OUTPUT_IO><INPUT_IO>{row}</INPUT_IO>"
        f"<ItemValue>{value}</ItemValue></OBS>"
        for row, column, value in cells
    )
    return (
        '\ufeff<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<document title="{title}" domain="IO" Sender_Name="行政院主計總處">'
        f"{body}</document>"
    ).encode("utf-8")


# Rows (INPUT_IO): 01, 02, 01~02, P4, P4-(1) (a breakdown of P4), 01~P4.
# Columns (OUTPUT_IO): 01, 02, 01~02, and the code with a line break.
BASIC_CELLS = [
    (r, c, v)
    for c, values in (
        ("01_農產品", ["3", "1", "4", "2", "1", "6"]),
        ("02_畜牧產品", ["5", "", "5", "1", "0", "6"]),
        ("01~02_中間需要合計", ["8", "1", "9", "3", "1", "12"]),
        ("01~02=\nS1~S2_總需要∥總供給", ["8", "1", "9", "", "", ""]),
    )
    for r, v in zip(
        [
            "01_農產品",
            "02_畜牧產品",
            "01~02_中間投入合計",
            "P4_稅",
            "P4-(1)_貨物稅",
            "01~P4_投入合計",
        ],
        values,
    )
]


def test_the_xml_reads_rows_columns_and_blanks():
    parsed = io.parse_xml(basic_xml(BASIC_CELLS))
    assert parsed.title == "110年63部門購買者價格交易表"
    assert parsed.unit == io.BASIC_UNIT
    assert [code for code, _ in parsed.rows] == [
        "01",
        "02",
        "01~02",
        "P4",
        "P4-(1)",
        "01~P4",
    ]
    assert parsed.columns[3] == ("01~02=S1~S2", "總需要∥總供給")
    # INPUT_IO is the row, OUTPUT_IO the column.
    assert parsed.cells[("02", "01")] == 1 and parsed.cells[("01", "02")] == 5
    # 02 of 02 and four of the last column are empty.
    assert parsed.blank_cells == 1 + 3
    totals = io.check_totals(parsed)
    # P4-(1) is in P4, not added again; 01~P4 under the last column is blank.
    assert totals["mismatches"] == 0, totals
    assert io.ranges_of("P4-(1)") == [] and io.is_detail("P4-(1)")
    assert io.ranges_of("01~02=S1~S2") == [("01", "02"), ("S1", "S2")]


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"<html>busy</html>", "no <OBS>"),
        (b"<document", "does not read as XML"),
        (basic_xml([("01_a", "01_a", "1"), ("01_b", "02_a", "1")]), "two names"),
        (basic_xml([("01_a", "01_a", "1"), ("01_a", "01_a", "2")]), "twice"),
        (basic_xml([("_a", "01_a", "1")]), "without a code"),
    ],
)
def test_an_xml_that_does_not_read_raises(data, error):
    with pytest.raises(io.IoTableError, match=error):
        io.parse_xml(data)


def test_the_cover_month_gives_the_basic_date(monkeypatch):
    monkeypatch.setattr(io, "BASIC_COVERS", {2021: (2025, 1), 2016: (2019, 12)})
    assert io.published(2021, None, io.BASIC) == (
        date(2025, 1, 31),
        "report_cover",
        None,
    )
    assert io.cover_end(2016) == date(2019, 12, 31)
    with pytest.raises(io.IoTableError, match="no report cover month"):
        io.cover_end(2011)


@pytest.fixture
def basic(factory, monkeypatch):
    monkeypatch.setattr(
        io,
        "BASIC_FILES",
        (
            (
                2021,
                "transactions_purchaser_63",
                URL_BASIC,
                "110年63部門購買者價格交易表",
            ),
        ),
    )
    monkeypatch.setattr(io, "BASIC_COVERS", {**io.BASIC_COVERS, 2021: (2017, 12)})
    return factory


def test_a_basic_table_is_written_from_its_xml_with_the_cover_date(basic):
    given = answers()
    given[URL_BASIC] = io.Answer(basic_xml(BASIC_CELLS))
    fetch = Fetcher(given)
    result = run(basic, fetch)
    assert result["status"] == "success", result
    assert fetch.calls[-1] == URL_BASIC and len(fetch.calls) == 5
    rows = flows(basic, edition="basic")
    assert len(rows) == 6 * 4 - 4
    assert {row.table_kind for row in rows} == {"transactions_purchaser_63"}
    # The cover month's end; used from the next month's first session.
    assert {row.data_as_of for row in rows} == {date(2017, 12, 31)}
    assert {row.available_basis for row in rows} == {"report_cover"}
    assert {row.available_date for row in rows} == {S2018}
    assert {row.unit for row in rows} == {"新台幣百萬元"}
    names = {(s.axis, s.code): s for s in sectors(basic, edition="basic")}
    assert names[("row", "01~02")].is_total and not names[("row", "P4-(1)")].is_total
    table = runs(basic)["io_tables:basic:2021:transactions_purchaser_63"]
    assert table.metadata_json["totals"]["mismatches"] == 0
    again = Fetcher(given)
    second = run(basic, again)
    assert again.calls == [io.ANNUAL_PAGE] and second["changed"] == 0


def test_the_basic_tables_are_asked_when_the_page_fails(basic):
    given = {URL_BASIC: io.Answer(basic_xml(BASIC_CELLS))}
    fetch = Fetcher(given)
    result = run(basic, fetch)
    assert fetch.calls == [io.ANNUAL_PAGE, URL_BASIC]
    assert result["status"] == "partial" and result["success"] == 1


def test_an_html_answer_for_a_basic_table_is_not_stored(basic):
    given = answers()
    given[URL_BASIC] = io.Answer(b"<html>busy</html>")
    result = run(basic, Fetcher(given))
    assert "not XML" in result["failed_tables"][0]["error"]


def test_the_basic_list_is_dgbas_xml_only():
    for year, kind, url, title in io.BASIC_FILES:
        assert url.startswith("https://ws.dgbas.gov.tw/") and url.endswith(".xml")
        assert io.refused_url(url) is None
        assert f"{year - io.ROC_OFFSET}年" in title
    # Every basic year asked has its cover; 2006 (95) dates the 2006-2010 tables.
    assert set(io.BASIC_COVERS) == {year for year, *_ in io.BASIC_FILES} | {2006}


@pytest.mark.parametrize(
    "url",
    [
        CREATE_PAGE,
        "https://www.stat.gov.tw/News_Content.aspx?n=1&state=1327FD6AD8DCDA52",
        "https://example.org/f113ia.ods",
        "http://ws.dgbas.gov.tw/f113ia.ods",
    ],
)
def test_a_disallowed_or_foreign_link_is_never_asked(factory, url, monkeypatch):
    assert io.refused_url(url) is not None
    with pytest.raises(sources.OfficialDataError, match="robots|https link"):
        io.fetch_official(url)
    monkeypatch.setattr(io, "BASIC_FILES", ((2021, "supply_163", url, "110年"),))
    fetch = Fetcher()
    result = run(factory, fetch)
    assert url not in fetch.calls and result["status"] == "partial"
    assert result["failed_tables"][0]["table"] == "basic:2021:supply_163"


def test_an_ods_link_to_a_disallowed_page_is_listed_not_asked(factory):
    extra = (
        f'<li><a href="{HOST}/y.xls">103年購買者交易表</a>'
        f'(<a href="{CREATE_PAGE}&f=x.ods">ODF</a>)</li>'
        '<li><a href="/x.xls">102年購買者交易表</a>(<a href="/x.ods">ODF</a>)</li>'
    )
    page = io.parse_annual_page(annual_page(extra=extra).decode())
    assert (2014, "transactions_purchaser") not in page.tables
    assert any("robots" in item for item in page.unknown)
    # A relative link is the page's host.
    assert page.tables[(2013, "transactions_purchaser")].url == (
        "https://www.stat.gov.tw/x.ods"
    )


@pytest.mark.parametrize("value", ["NaN", "inf", "-Infinity"])
def test_a_value_that_is_not_finite_fails_the_table(value):
    with pytest.raises(io.IoTableError, match="not finite|is "):
        io.parse_xml(basic_xml([("01_a", "01_a", value)]))
    # The cell's office:value is the float's repr: nan, inf, -inf.
    bad = ods([["單位：元"], ["", "", "AA"], ["", "", "x"], ["01", "y", float(value)]])
    with pytest.raises(io.IoTableError, match="not finite"):
        io.read_ods(bad)


def test_a_basic_table_notes_its_unit_is_inferred(basic):
    given = answers()
    given[URL_BASIC] = io.Answer(basic_xml(BASIC_CELLS))
    run(basic, Fetcher(given))
    manifest = runs(basic)
    assert manifest["io_tables:basic:2021:transactions_purchaser_63"].metadata_json[
        "unit_inferred"
    ]
    assert not manifest["io_tables:annual:2024:supply"].metadata_json["unit_inferred"]
