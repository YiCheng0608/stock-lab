"""勞動部職類別薪資調查 of the research DB (Issue #1487).

The files are made up here in the source's layouts: a spreadsheet a table
(a title, a row of industry groups over a row of 受僱員工… metrics, an
occupation a row: 總計, the 7 major classes and their occupations), 表1 (an
industry a row, 總計 and the 7 major classes), and the lines of the report PDF
(111 on: a page of groups, no 總計 row, 3 metrics).  The Excel 97-2003 file is
built record by record in a compound file; the PDF is a few text operators.  No
published value is in this file.
"""

from __future__ import annotations

import argparse
import itertools
import json
import struct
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
    MarketBar,
    OccupationEmployment,
    RawPayload,
    TradingCalendarDay,
)
from worker import occupation_survey as occ
from worker import sources

# Taipei 2026-12-11 11:00: outside the quiet times.
MORNING = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)
YEAR = 106  # 第 9 次 industries, 第 6 次 occupations, 4 metrics, a 總計 row
MAJORS = occ.MAJORS[6]
DETAILS = {
    MAJORS[0]: ["甲主管"],
    MAJORS[3]: ["乙事務", "丙事務"],
    MAJORS[6]: ["丁勞力"],
}
C_GROUPS = ["食品製造業", "紡織業"]


# --- the files ----------------------------------------------------------------------


def occupations(year: int = YEAR) -> list[str]:
    names = [occ.TOTAL] if occ.has_total_row(year) else []
    for major in MAJORS:
        names.append(major)
        names.extend(DETAILS.get(major, []))
    return names


def major_employees(group: int, major: str) -> int:
    """A class with occupations is their sum; one without, a number of its own."""

    if major in DETAILS:
        return len(DETAILS[major]) * (3 + group)
    return 10 * (MAJORS.index(major) + 1) + group


def cells(group: int, name: str, year: int = YEAR) -> list[str]:
    """The made-up values of an occupation of a group (its index; 0 the 大行業)."""

    metrics = occ.metrics_of(year)
    if name == occ.TOTAL:
        employees = sum(major_employees(group, major) for major in MAJORS)
    elif name in MAJORS:
        employees = major_employees(group, name)
    else:
        employees = 3 + group
    out = [f"{employees:,}"]
    if name == "丙事務":
        # 數字不詳 and 無數字 cells.
        out += ["…", "—"] if len(metrics) == 3 else ["…", "…", "—"]
        return out
    if len(metrics) == 4:
        out += ["50,123", "45,000", "5,123"]
    else:
        out += ["45,000", "61.5"]
    return out


def table_grid(table: int, groups: list[str], year: int = YEAR) -> list[list[str]]:
    metrics = ["受僱員工人數(人)", "總薪資", "經常性薪資", "非經常性薪資"]
    width = len(occ.metrics_of(year))
    names_row, metric_row = [""], ["職類別"]
    for group in [occ.TOTAL, *groups]:
        names_row += [group] + [""] * (width - 1)
        metric_row += metrics[:width]
    # The title's second half in a cell of its own (107 表12).
    title = [f"表{table} 各業", "", "", "受僱員工人數、每人每月薪資—按職類別分"]
    rows = [title, ["單位：人；元"], names_row, metric_row]
    for name in occupations(year):
        row = [name]
        for index, _group in enumerate([occ.TOTAL, *groups]):
            row += cells(index, name, year)
        rows.append(row)
    rows.append(["說明：…表示數字不詳；—表示無數字"])
    return rows


LARGE = {
    "B": "礦業及土石採取業",
    "C": "製造業",
    "D": "電力及燃氣供應業",
    "E": "用水供應及污染整治業",
    "F": "營造業",
    "G": "批發及零售業",
    "H": "運輸及倉儲業",
    "I": "住宿及餐飲業",
    "J": "資訊及通訊傳播業",
    "K": "金融及保險業",
    "L": "不動產業",
    "M": "專業、科學及技術服務業",
    "N": "支援服務業",
    "P": "教育服務業",
    "Q": "醫療保健服務業",
    "R": "藝術、娛樂及休閒服務業",
    "S": "其他服務業",
}


def groups_of(letter: str) -> list[str]:
    return C_GROUPS if letter == "C" else []


def table1_row(name: str, group: int) -> list[str]:
    return [name] + [cells(group, n)[0] for n in [occ.TOTAL, *MAJORS]]


def table1_grid() -> list[list[str]]:
    rows = [["表1 各業受僱員工人數－按職類分"], ["行業別", "總計", *MAJORS]]
    rows.append(table1_row("工業及服務業", 0))
    for letter, name in LARGE.items():
        rows.append(table1_row(name, 0))
        for index, group in enumerate(groups_of(letter), start=1):
            rows.append(table1_row(group, index))
    return rows


def xlsx(grid: list[list[str]]) -> bytes:
    """An xlsx of one sheet: text as shared strings, numbers as numbers."""

    shared: list[str] = []
    rows_xml = []
    for r, row in enumerate(grid, start=1):
        cells_xml = []
        for c, text in enumerate(row):
            if text == "":
                continue
            ref = f"{chr(65 + c % 26) if c < 26 else 'A' + chr(65 + c - 26)}{r}"
            number = text.replace(",", "")
            if number.replace(".", "", 1).isdigit():
                cells_xml.append(f'<c r="{ref}"><v>{number}</v></c>')
            else:
                shared.append(text)
                cells_xml.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
        rows_xml.append(f'<row r="{r}">{"".join(cells_xml)}</row>')
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as plain:

        class Fixed:
            # One date for every member: the same grid is the same bytes.
            @staticmethod
            def writestr(name: str, text: str) -> None:
                plain.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), text)

        archive = Fixed
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>'
            '<sheet name="t" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" '
            'Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{main}">'
            + "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
            + "</sst>",
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{main}"><sheetData>{"".join(rows_xml)}'
            "</sheetData></worksheet>",
        )
    return out.getvalue()


def record(kind: int, body: bytes) -> bytes:
    return struct.pack("<HH", kind, len(body)) + body


def biff_string(text: str, length_bytes: int = 2) -> bytes:
    size = "<H" if length_bytes == 2 else "<B"
    return struct.pack(size, len(text)) + b"\x01" + text.encode("utf-16-le")


def rk_int(value: int) -> int:
    return (value << 2) | 2


def compound_file(stream: bytes, name: str = "Workbook") -> bytes:
    """A compound file (version 3, 512-byte sectors) of one stream of at least
    4,096 bytes: sector 0 the FAT, 1 the directory, then the stream."""

    stream = stream.ljust(max(4096, -(-len(stream) // 512) * 512), b"\0")
    count = len(stream) // 512
    end, free = 0xFFFFFFFE, 0xFFFFFFFF
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16
    header += struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
    header += struct.pack("<IIIIIIIII", 0, 1, 1, 0, 4096, end, 0, end, 0)
    header += struct.pack("<I", 0) + struct.pack("<I", free) * 108
    fat = [0xFFFFFFFD, end] + [3 + n for n in range(count - 1)] + [end]
    fat += [free] * (128 - len(fat))

    def entry(title: str, kind: int, child: int, start: int, size: int) -> bytes:
        encoded = (title + "\0").encode("utf-16-le") if title else b""
        body = encoded.ljust(64, b"\0") + struct.pack("<HBB", len(encoded), kind, 1)
        body += struct.pack("<III", free, free, child) + b"\0" * 36
        return body + struct.pack("<IQ", start, size)

    directory = entry("Root Entry", 5, 1, end, 0) + entry(name, 2, free, 2, len(stream))
    directory += entry("", 0, free, 0, 0) * 2
    return header + struct.pack("<128I", *fat) + directory + stream


def xls_workbook() -> bytes:
    shared = ["總計", "一個很長的職類名稱"]
    sst_strings = biff_string(shared[0]) + biff_string(shared[1])
    # The second string goes on in a CONTINUE record, which starts again with
    # the option byte.
    cut = len(biff_string(shared[0])) + 3 + 2 * 3
    sst_head = struct.pack("<II", 2, 2)
    first, rest = sst_strings[:cut], sst_strings[cut:]
    globals_ = (
        record(0x0809, struct.pack("<HH", 0x0600, 0x0005) + b"\0" * 12)
        + record(0x0042, struct.pack("<H", 1200))
        + record(0x00FC, sst_head + first)
        + record(0x003C, b"\x01" + rest)
        + record(0x000A, b"")
    )
    sheet = (
        record(0x0809, struct.pack("<HH", 0x0600, 0x0010) + b"\0" * 12)
        + record(0x00FD, struct.pack("<HHHI", 0, 0, 0, 0))
        + record(0x0204, struct.pack("<HHH", 0, 1, 0) + biff_string("受僱員工"))
        + record(0x0203, struct.pack("<HHHd", 1, 0, 0, 1234.0))
        + record(0x027E, struct.pack("<HHHI", 1, 1, 0, rk_int(56)))
        + record(0x00BD, struct.pack("<HHHIHIH", 1, 2, 0, rk_int(7), 0, rk_int(8), 3))
        + record(0x00FD, struct.pack("<HHHI", 2, 0, 0, 1))
        + record(0x0203, struct.pack("<HHHd", 2, 1, 0, 61.5))
        # A chart inside the sheet: its records are not the sheet's cells.
        + record(0x0809, struct.pack("<HH", 0x0600, 0x0020) + b"\0" * 12)
        + record(0x0203, struct.pack("<HHHd", 9, 9, 0, 99.0))
        + record(0x000A, b"")
        + record(0x000A, b"")
    )
    return compound_file(globals_ + sheet)


def pdf_file(content: str) -> bytes:
    """A one-page PDF of the content stream, Helvetica as /F1."""

    stream = content.encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return out


# --- the readers --------------------------------------------------------------------


def test_an_xls_reads_shared_strings_labels_numbers_and_rks():
    sheets = occ.read_xls(xls_workbook())
    assert sheets == [
        [
            ["總計", "受僱員工"],
            ["1234", "56", "7", "8"],
            ["一個很長的職類名稱", "61.5"],
        ]
    ]


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"not an ole file", "not an OLE file"),
        (compound_file(b"\0" * 8, name="Other"), "no workbook stream"),
        (compound_file(record(0x0203, b"\0" * 14)), "does not start with BOF"),
        (
            compound_file(
                record(0x0809, struct.pack("<HH", 0x0600, 0x0010) + b"\0" * 12)
                + record(0x0203, b"\0" * 4)
            ),
            "does not read",
        ),
    ],
    ids=["not-ole", "no-workbook", "no-bof", "short-record"],
)
def test_an_xls_that_does_not_read_raises(data, error):
    with pytest.raises(occ.SurveyFileError, match=error):
        occ.read_xls(data)


def test_an_xlsx_reads_its_cells():
    grid = [["總計", "", "1,234"], ["", "…"]]
    assert occ.read_xlsx(xlsx(grid)) == [[["總計", "", "1234"], ["", "…"]]]
    with pytest.raises(occ.SurveyFileError, match="xlsx"):
        occ.read_xlsx(b"PK not a zip")


def test_pdf_text_is_read_by_place_once_and_inside_the_clip():
    content = "\n".join(
        [
            # Two digits drawn a character a piece, then a value apart.
            "BT /F1 10 Tf 1 0 0 1 50 700 Tm (1) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 55.6 700 Tm (2) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 100 700 Tm (34) Tj ET",
            # A bold label drawn twice a fraction of a point apart.
            "BT /F1 10 Tf 1 0 0 1 50 650 Tm (Bold) Tj ET",
            "BT /F1 10 Tf 1 0 0 1 50.3 650.01 Tm (Bold) Tj ET",
            # The same text placed twice, each copy clipped to a strip: only
            # the copy inside its strip is on the page.
            "q 0 0 300 800 re W n BT /F1 10 Tf 1 0 0 1 50 600 Tm (Left) Tj ET Q",
            "q 300 0 300 800 re W n BT /F1 10 Tf 1 0 0 1 50 600 Tm (Left) Tj ET Q",
        ]
    )
    assert occ.pdf_pages(pdf_file(content)) == [["12 34", "Bold", "Left"]]
    with pytest.raises(occ.SurveyFileError, match="PDF"):
        occ.pdf_pages(b"%PDF-1.4 broken")


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1,234", (1234.0, "value")),
        ("61.5", (61.5, "value")),
        ("…", (None, "unknown")),
        ("…  …", (None, "unknown")),
        ("---", (None, "unknown")),
        ("—", (None, "none")),
        ("-", (None, "none")),
        ("", None),
        ("製造業", None),
    ],
)
def test_a_cell_is_a_number_or_a_status_never_zero(text, value):
    assert occ.cell_value(text) == value


def test_the_marks_mean_what_the_year_s_legend_says():
    assert occ.year_status(108, "none") == "none"
    assert occ.year_status(109, "none") == "unknown_or_none"
    assert occ.year_status(111, "none") == "unknown_or_none"
    assert occ.year_status(112, "none") == "none"
    assert occ.year_status(110, "unknown") == "unknown"


# --- the tables ---------------------------------------------------------------------


def test_a_spreadsheet_table_reads_groups_occupations_and_statuses():
    parsed = occ.parse_grid_table(YEAR, 5, table_grid(5, C_GROUPS))
    assert parsed.groups == [occ.TOTAL, *C_GROUPS]
    assert len(parsed.rows) == 3 * len(occupations())
    rows = {(r.group, r.name): r for r in parsed.rows}
    total = rows[(occ.TOTAL, occ.TOTAL)]
    assert (total.level, total.major, total.position) == ("total", occ.TOTAL, 1)
    clerk = rows[("紡織業", "丙事務")]
    assert (clerk.level, clerk.major) == ("detail", MAJORS[3])
    assert clerk.values == {
        "employees": (5.0, "value"),
        "total_wage": (None, "unknown"),
        "regular_wage": (None, "unknown"),
        "irregular_wage": (None, "none"),
    }
    assert rows[("食品製造業", MAJORS[5])].values["employees"] == (61.0, "value")
    assert rows[("食品製造業", MAJORS[3])].values["employees"] == (8.0, "value")


def test_a_table_of_one_industry_names_it_instead_of_the_total():
    grid = table_grid(17, [])
    grid[2][1] = "教 育 服 務 業"
    parsed = occ.parse_grid_table(YEAR, 17, grid)
    assert parsed.groups == [occ.TOTAL]
    with pytest.raises(occ.SurveyFileError, match="not 總計"):
        occ.parse_grid_table(
            YEAR,
            16,
            table_grid(16, [])[:2] + [["", "教育服務業"]] + table_grid(16, [])[3:],
        )


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda g: g.__setitem__(3, ["職類別"]), "no row of 受僱員工"),
        (lambda g: g[2].__setitem__(5, ""), "no name"),
        (lambda g: g[3].__setitem__(6, ""), "metric columns"),
        (lambda g: g[5].__setitem__(3, ""), "blank value"),
        (lambda g: g[5].__setitem__(0, "不知名"), "under no major class"),
        (lambda g: g.__setitem__(6, list(g[5])), "twice"),
    ],
)
def test_a_spreadsheet_table_that_does_not_read_raises(change, error):
    grid = table_grid(5, C_GROUPS)
    change(grid)
    with pytest.raises(occ.SurveyFileError, match=error):
        occ.parse_grid_table(YEAR, 5, grid)


def test_table1_gives_the_industries_and_their_groups():
    table1 = occ.parse_grid_table1(YEAR, table1_grid())
    tree = occ.hierarchy(table1)
    assert list(tree) == list(LARGE)
    assert tree["C"] == ("製造業", C_GROUPS)
    assert tree["B"] == ("礦業及土石採取業", [])


def parsed_tables(year: int = YEAR) -> dict[int, occ.ParsedTable]:
    return {
        table: occ.parse_grid_table(
            year, table, table_grid(table, groups_of(occ.TABLE_LETTERS[table]), year)
        )
        for table in occ.TABLES
    }


def test_the_tables_agree_with_table1_and_each_difference_is_listed():
    table1 = occ.parse_grid_table1(YEAR, table1_grid())
    check = occ.check_against_table1(YEAR, table1, parsed_tables())
    # 17 大行業 and 2 groups, each 總計 and 7 classes.
    assert check["checked"] == (17 + 2) * 8
    assert check["mismatches"] == 0 and check["group_differences"] == []
    grid = table1_grid()
    food = next(row for row in grid if row[0] == "食品製造業")
    food[2] = "…"
    check = occ.check_against_table1(
        YEAR, occ.parse_grid_table1(YEAR, grid), parsed_tables()
    )
    assert check["mismatches"] == 1
    assert check["listed"] == [
        {
            "table": 5,
            "industry": "食品製造業",
            "occupation": MAJORS[0],
            "value": 4.0,
            "status": "value",
            "table1": None,
            "table1_status": "unknown",
        }
    ]


def test_the_cells_are_counted_by_status():
    counts = occ.cell_counts(parsed_tables())
    rows = (17 + 2) * len(occupations())
    unknown_rows = 17 + 2  # 丙事務 of every group
    assert counts == {
        "value": rows * 4 - unknown_rows * 3,
        "unknown": unknown_rows * 2,
        "none": unknown_rows,
        "unknown_or_none": 0,
    }


def pdf_lines(year: int, groups: dict[str, int], names: bool = True) -> list[str]:
    """A report page of a table: its title, the groups' names ({name: index}),
    a row a line."""

    lines = ["表5 製造業受僱員工人數及薪資－按職類分", "  ".join(groups)]
    lines.append("受僱員工人數 經常性薪資 全年總薪資 " * len(groups))
    for name in occupations(year):
        values = [v for index in groups.values() for v in cells(index, name, year)]
        values = [v.replace("…", "---").replace("—", "-") for v in values]
        lines.append(" ".join(([name] if names else []) + values))
    lines.append("— 12 —")
    return lines


def test_a_report_table_reads_its_pages_and_the_unnamed_right_hand_page():
    year = 112
    pages = [
        pdf_lines(year, {occ.TOTAL: 0, "食品製造業": 1}),
        # The right-hand page has no names of its own.
        pdf_lines(year, {"紡織業": 2}, names=False),
    ]
    parsed = occ.parse_pdf_table(year, 5, pages, C_GROUPS)
    assert parsed.groups == [occ.TOTAL, *C_GROUPS]
    rows = {(r.group, r.name): r for r in parsed.rows}
    assert occ.TOTAL not in {r.name for r in parsed.rows}  # 111 on: no 總計 row
    assert rows[("紡織業", "丙事務")].values == {
        "employees": (5.0, "value"),
        "regular_wage": (None, "unknown"),
        "annual_wage": (None, "none"),
    }
    assert rows[("紡織業", MAJORS[1])].values["annual_wage"] == (61.5, "value")


def test_the_report_pages_start_at_the_statistical_tables():
    pages = [
        ["表5 本文的小表", "1 2 3"],
        ["統計表"],
        ["表1 各業受僱員工人數", "x"],
        ["表5 製造業", "y"],
        ["z"],
        [],
    ]
    found = occ._table_pages(pages)
    assert found == {1: [pages[2]], 5: [pages[3], pages[4]], -5: [[]]}


def test_a_class_a_table_lacks_is_filled_from_the_other_tables():
    tables = parsed_tables()
    textile = tables[5]
    # The 事務支援人員 row is not in the file: its occupations land under the
    # class before.
    textile.rows = [r for r in textile.rows if r.name != MAJORS[3]]
    for row in textile.rows:
        if row.name in ("乙事務", "丙事務"):
            row.major = MAJORS[2]
    repair = occ.repair_majors(YEAR, tables)
    assert repair["lacking"] == [f"表5: {MAJORS[3]}"]
    majors = {(r.group, r.name): r.major for r in textile.rows}
    assert majors[("紡織業", "乙事務")] == MAJORS[3]
    assert majors[("紡織業", "丙事務")] == MAJORS[3]


def drop(parsed: occ.ParsedTable, *names: str) -> None:
    """The rows of these occupations are not in the file (every group)."""

    parsed.rows = [r for r in parsed.rows if r.name not in names]


def test_the_occupations_add_up_to_their_class_in_the_fixture():
    tables = parsed_tables()
    details = occ.check_details(
        YEAR, tables, occ.repair_majors(YEAR, tables)["lacking"]
    )
    assert details == {
        "sum_mismatches": 0,
        "sum_mismatches_listed": [],
        "absent_blocks": [],
    }


def test_a_lost_occupation_row_is_listed_against_its_class():
    tables = parsed_tables()
    # A PDF row not in the text layer (113 表10's 收票員…): gone in every group.
    drop(tables[5], "乙事務")
    details = occ.check_details(
        YEAR, tables, occ.repair_majors(YEAR, tables)["lacking"]
    )
    assert details["sum_mismatches"] == 3
    assert details["sum_mismatches_listed"][1] == {
        "table": 5,
        "industry": "食品製造業",
        "code": "08",
        "major": MAJORS[3],
        "value": 8.0,
        "sum": 4.0,
        "details": 1,
    }
    assert {d["code"] for d in details["sum_mismatches_listed"]} == {"C", "08", "11"}
    assert details["absent_blocks"] == []


def test_a_class_with_no_row_at_all_is_an_absent_block():
    tables = parsed_tables()
    # 113 表20: the last page is an image, the class and its occupations gone.
    drop(tables[20], MAJORS[6], "丁勞力")
    repair = occ.repair_majors(YEAR, tables)
    assert repair["lacking"] == [f"表20: {MAJORS[6]}"]
    details = occ.check_details(YEAR, tables, repair["lacking"])
    assert details["absent_blocks"] == [f"表20: {MAJORS[6]}"]
    # Only the class row lost (113 表10's 事務支援人員): its occupations are
    # put back under it, no block is absent.
    tables = parsed_tables()
    drop(tables[10], MAJORS[3])
    for row in tables[10].rows:
        if row.name in DETAILS[MAJORS[3]]:
            row.major = MAJORS[2]
    repair = occ.repair_majors(YEAR, tables)
    assert repair["lacking"] == [f"表10: {MAJORS[3]}"]
    assert occ.check_details(YEAR, tables, repair["lacking"])["absent_blocks"] == []


def test_an_occupation_only_one_table_has_takes_its_neighbours_class():
    tables = parsed_tables()
    textile = tables[5]
    drop(textile, MAJORS[3])
    for row in textile.rows:
        if row.name in ("乙事務", "丙事務"):
            row.major = MAJORS[2]
        if row.name == "丙事務":
            row.name = "戊事務"  # no other table has it
    repair = occ.repair_majors(YEAR, tables)
    assert repair["inferred"] == [f"表5 戊事務: {MAJORS[3]}"]
    assert {r.major for r in textile.rows if r.name == "戊事務"} == {MAJORS[3]}


def test_an_occupation_whose_class_may_be_the_lacking_one_raises():
    tables = parsed_tables()
    textile = tables[5]
    drop(textile, MAJORS[3], "乙事務")
    for row in textile.rows:
        if row.name == "丙事務":
            row.name, row.major = "戊事務", MAJORS[2]
    # Between 技術員… and 服務及銷售… lies the lacking 事務支援人員.
    with pytest.raises(
        occ.SurveyFileError, match="戊事務: its major class is not known"
    ):
        occ.repair_majors(YEAR, tables)


def test_from_111_the_classes_are_summed_against_table1s_total():
    year = 112
    tables = {
        table: occ.parse_grid_table(
            year, table, table_grid(table, groups_of(occ.TABLE_LETTERS[table]), year)
        )
        for table in occ.TABLES
    }
    grid = table1_grid()
    check = occ.check_against_table1(year, occ.parse_grid_table1(year, grid), tables)
    assert check["checked"] == (17 + 2) * 7  # no 總計 row to compare
    assert check["mismatches"] == 0 and check["total_vs_majors"] == 0
    food = next(row for row in grid if row[0] == "食品製造業")
    food[1] = "999"
    check = occ.check_against_table1(year, occ.parse_grid_table1(year, grid), tables)
    assert check["mismatches"] == 0
    assert check["total_vs_majors_listed"] == [
        {
            "table": 5,
            "industry": "食品製造業",
            "sum": float(food_sum()),
            "table1": 999.0,
        }
    ]


def food_sum() -> int:
    return sum(major_employees(1, major) for major in MAJORS)


@pytest.mark.parametrize(
    ("name", "siblings", "code"),
    [
        ("零售業", {"批發業", "零售業", "綜合商品零售業"}, "47-48ex47a"),
        ("零售業", {"批發業", "零售業"}, "47-48"),
        ("其他專業、科學及技術服務業", {"研究發展服務業"}, "75-76"),
        ("其他專業、科學及技術服務業", set(), "72+75-76"),
        ("海洋水運業", set(), "50a"),
    ],
)
def test_a_group_code_may_depend_on_the_other_groups(name, siblings, code):
    assert occ.group_code(name, siblings) == code


def test_an_unknown_group_raises():
    with pytest.raises(occ.SurveyFileError, match="not in GROUP_CODES"):
        occ.group_code("不知名業", set())


def test_a_report_token_that_is_no_value_raises():
    year = 112
    page = pdf_lines(year, {occ.TOTAL: 0, "食品製造業": 1})
    page[4] = page[4].rsplit(" ", 1)[0] + " --"
    with pytest.raises(occ.SurveyFileError, match="does not read"):
        occ.parse_pdf_table(year, 5, [page], C_GROUPS)


# --- the industry map ---------------------------------------------------------------


def _industry_members():
    import importlib.util
    import sys

    path = occ.INDUSTRY_MAP.parent / "industry_members.py"
    spec = importlib.util.spec_from_file_location("industry_members_occ", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["industry_members_occ"] = module
    spec.loader.exec_module(module)
    return module


def test_the_map_covers_every_industry_code_and_holds_together():
    mapping = occ.load_industry_map()
    data = json.loads(occ.INDUSTRY_MAP.read_text(encoding="utf-8"))
    assert set(mapping) == {8, 9, 10, 11}
    members = _industry_members()
    listed = {code for *_period, codes in members.CODE_PERIODS for code in codes}
    general = listed | {"19"}
    for revision in mapping.values():
        covered = set(revision) | set(data["unmapped"])
        assert general <= covered, sorted(general - covered)
        assert covered | set(data["not_industries"]) == general | {
            "07",
            "13",
            "80",
            "91",
        }
        # Weights add up to 1 and every entry says why.
        for weights in revision.values():
            assert abs(sum(weights.values()) - 1) <= occ.WEIGHT_TOLERANCE
    for revision in data["revisions"].values():
        assert all(entry["reason"] for entry in revision["codes"].values())
    assert all(entry["reason"] for entry in data["unmapped"].values())
    # The electronics codes fall on two manufacturing groups (and 45-46, 62/63).
    for revision in mapping.values():
        electronics = {
            g for code in ("24", "25", "26", "27", "28", "31") for g in revision[code]
        }
        assert electronics == {"26", "27"}
    # The retail group is split while 綜合商品零售業 is a group of its own.
    assert mapping[8]["18"] == {"45-46": 0.5, "47a": 0.5}
    assert mapping[10]["18"] == {"45-46": 0.5, "47-48": 0.5}


def _write_map(tmp_path, change):
    data = json.loads(occ.INDUSTRY_MAP.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "map.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (
            lambda d: d["revisions"]["8"]["codes"]["01"].update(groups={"ZZ": 1.0}),
            "unknown groups",
        ),
        (
            lambda d: d["revisions"]["8"]["codes"]["01"].update(groups={"23": 0.5}),
            "add up to 1",
        ),
        (
            lambda d: d["revisions"]["8"]["codes"]["01"].update(
                groups={"23": 1.5, "22": -0.5}
            ),
            "positive",
        ),
        (lambda d: d["revisions"]["9"]["codes"]["01"].update(reason=""), "no reason"),
        (lambda d: d["unmapped"]["20"].update(reason=""), "no reason"),
        (
            lambda d: d["unmapped"].update({"01": {"name": "x", "reason": "y"}}),
            "both",
        ),
        (lambda d: d["revisions"]["9"]["years"].append(107), "revision 9 alone"),
        (lambda d: d["revisions"]["9"]["years"].remove(106), "do not cover"),
        (lambda d: d["revisions"]["11"]["codes"].pop("01"), "same codes"),
    ],
)
def test_a_map_that_does_not_hold_together_raises(tmp_path, change, error):
    with pytest.raises(ValueError, match=error):
        occ.load_industry_map(_write_map(tmp_path, change))


# --- the database -------------------------------------------------------------------

URLS = {
    part: url.replace(".xls", ".xlsx")
    for part, url in occ.YEAR_FILES[YEAR].urls().items()
}


def year_answers(table1: list[list[str]] | None = None) -> dict[str, occ.Answer]:
    out = {URLS["t01"]: occ.Answer(xlsx(table1 or table1_grid()))}
    for table in occ.TABLES:
        grid = table_grid(table, groups_of(occ.TABLE_LETTERS[table]))
        out[URLS[f"t{table:02d}"]] = occ.Answer(xlsx(grid))
    return out


class Fetcher:
    def __init__(self, given: dict[str, occ.Answer] | None = None) -> None:
        self.given = year_answers() if given is None else given
        self.calls: list[str] = []

    def __call__(self, url: str) -> occ.Answer:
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
    # The made-up year is one xlsx a table.
    monkeypatch.setitem(occ.YEAR_FILES, YEAR, occ.YearFiles(YEAR, "xlsx", "svy06/0635"))
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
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
        return occ.backfill(db, YEAR, YEAR, fetch=fetch, **kwargs)


def rows(factory, **where):
    with factory() as db:
        return db.scalars(
            select(OccupationEmployment)
            .filter_by(**where)
            .order_by(
                OccupationEmployment.table_no,
                OccupationEmployment.industry_code,
                OccupationEmployment.position,
            )
        ).all()


def runs(factory):
    with factory() as db:
        return {
            r.request_key: r
            for r in db.scalars(
                select(IngestionRun).where(IngestionRun.run_type == occ.RUN_TYPE)
            )
        }


def test_each_file_is_asked_once_and_every_row_has_its_provenance(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["status"] == "success", result
    assert sorted(fetch.calls) == sorted(URLS.values())
    assert result["requests"] == 18 and result["requested_files"] == 18
    written = rows(factory)
    groups = 17 + 2
    assert len(written) == result["rows"] == groups * len(occupations())
    assert result["inserted"] == len(written) and result["changed"] == len(written)
    assert result["years"][str(YEAR)]["table1_mismatches"] == 0
    food = {r.occupation_name: r for r in rows(factory, industry_code="08")}
    assert food[occ.TOTAL].industry_name == "食品製造業"
    assert food[occ.TOTAL].industry_level == "group" and food[occ.TOTAL].table_no == 5
    clerk = food["丙事務"]
    assert (clerk.occupation_level, clerk.occupation_major) == ("detail", MAJORS[3])
    assert clerk.employees == 4 and clerk.total_wage is None
    assert clerk.regular_wage is None and clerk.irregular_wage is None
    assert clerk.value_status == "mixed"
    assert clerk.cell_status == {
        "employees": "value",
        "total_wage": "unknown",
        "regular_wage": "unknown",
        "irregular_wage": "none",
    }
    manager = food[MAJORS[0]]
    assert manager.value_status == "value" and manager.total_wage == 50123
    assert manager.annual_wage is None and manager.annual_wage_period is None
    assert (manager.industry_rev, manager.occupation_rev) == (9, 6)
    assert manager.data_month == "2017-07" and manager.full_time_only is False
    assert manager.source == occ.SOURCE and manager.occupation_code is None
    assert manager.available_rule == occ.AVAILABLE_RULE
    # No bar after June 2018 and no stored calendar: not yet available.
    assert manager.available_date is None and result["pending_available"] == [YEAR]
    large = rows(factory, industry_code="C", occupation_name=occ.TOTAL)
    assert large[0].industry_level == "major" and large[0].industry_name == "製造業"
    with factory() as db:
        raw = db.get(RawPayload, manager.raw_payload_id)
        assert raw.source == occ.RAW_SOURCE and raw.endpoint == URLS["t05"]
        assert occ._body(raw) == year_answers()[URLS["t05"]].body
    manifest = runs(factory)
    part = manifest["occupation_survey:106:t05"].metadata_json
    assert part["url"] == URLS["t05"] and part["raw_payload_id"] == raw.id
    assert len(part["file_sha256"]) == 64
    year = manifest["occupation_survey:106:year"]
    assert year.status == "success" and year.records == len(written)
    assert year.metadata_json["cells"]["unknown"] == groups * 2


def test_a_second_run_asks_nothing_and_writes_nothing(factory):
    run(factory, Fetcher())
    with factory() as db:
        add_bars(db, [date(2018, 6, 29), date(2018, 7, 2)])
        db.commit()
    # The June session is known now: the stored raw is written again, no request.
    fetch = Fetcher()
    second = run(factory, fetch)
    assert fetch.calls == [] and second["requests"] == 0
    assert second["reapplied"] == 1 and second["updated"] == second["rows"]
    assert {r.available_date for r in rows(factory)} == {date(2018, 6, 29)}
    third = run(factory, fetch)
    assert fetch.calls == [] and third["done_before"] == 1
    assert third["changed"] == 0 and third["rows"] == 0
    again = run(factory, fetch, reapply=True)
    assert fetch.calls == [] and again["reapplied"] == 1
    assert again["changed"] == 0 and again["unchanged"] == again["rows"]


def test_the_stored_calendar_gives_the_last_june_session(factory):
    with factory() as db:
        raw = RawPayload(source="fixture", endpoint="fixture")
        db.add(raw)
        db.flush()
        for day, kind in ((date(2018, 6, 30), "closed"), (date(2018, 6, 29), "closed")):
            db.add(
                TradingCalendarDay(
                    exchange="TWSE",
                    calendar_date=day,
                    year=2018,
                    kind=kind,
                    name="休市",
                    source="fixture",
                    collected_at=MORNING,
                    raw_payload_id=raw.id,
                )
            )
        db.commit()
        # 06-30 is a Saturday, 06-29 closed (made up): 06-28.
        assert occ.last_june_session(db, 2018) == date(2018, 6, 28)
        assert occ.last_june_session(db, 2019) is None


def test_a_file_that_does_not_read_writes_nothing_and_is_asked_again(factory):
    given = year_answers()
    given[URLS["t05"]] = occ.Answer(xlsx([["表5"], ["空的"]]))
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial" and rows(factory) == []
    assert "受僱員工" in result["failed_years"][0]["error"]
    # The stored file is the source's: the year is parsed again once the code
    # reads it, with no request.
    assert runs(factory)["occupation_survey:106:year"].status == "failed"


def test_an_error_page_is_not_stored(factory):
    given = year_answers()
    given[URLS["t07"]] = occ.Answer(b"<html>error</html>")
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial"
    assert "not a xlsx file" in result["failed_years"][0]["error"]
    assert runs(factory)["occupation_survey:106:t07"].status == "failed"
    fetch = Fetcher()
    second = run(factory, fetch)
    # The parts stored before it are not asked again.
    assert fetch.calls == [URLS[f"t{t:02d}"] for t in range(7, 21)]
    assert second["status"] == "success"


def test_max_requests_stops_and_the_next_run_resumes(factory):
    first = run(factory, Fetcher(), max_requests=5)
    assert first["status"] == "partial" and first["requests"] == 5
    assert "--max-requests" in first["aborted"] and rows(factory) == []
    fetch = Fetcher()
    second = run(factory, fetch)
    assert len(fetch.calls) == 13 and second["status"] == "success"


def test_failed_requests_in_a_row_abort(factory):
    fetch = Fetcher({})
    with factory() as db:
        result = occ.backfill(
            db, 103, 108, fetch=fetch, now=lambda: MORNING, monotonic=counter()
        )
    assert result["aborted"] == "3 failed requests in a row"
    assert len(fetch.calls) == 3 and result["status"] == "partial"


def test_requests_are_spaced_and_wait_out_the_quiet_hours(factory):
    slept: list[float] = []
    # Taipei 22:00: the daily run.
    night = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
    moments = iter([night] + [MORNING] * 100)
    run(
        factory,
        Fetcher(),
        now=lambda: next(moments),
        sleep=slept.append,
        monotonic=lambda: 0.0,
        max_requests=2,
    )
    assert slept[0] > 3600 and slept[1:] == [occ.REQUEST_INTERVAL_SECONDS]
    assert occ.REQUEST_INTERVAL_SECONDS >= 3.6


def test_only_files_of_the_host_are_asked():
    assert occ.refused_url(URLS["t05"]) is None
    for url in (
        "http://statdb.mol.gov.tw/html/svy06/0635005.xls",
        "https://www.mol.gov.tw/Umbraco/x.xls",
        "https://statdb.mol.gov.tw/other/x.xls",
        "https://statdb.mol.gov.tw/html/../x.xls",
        "https://statdb.mol.gov.tw/html/x.xls?a=1",
    ):
        assert occ.refused_url(url) is not None, url
    assert all(
        occ.refused_url(u) is None
        for f in occ.YEAR_FILES.values()
        for u in f.urls().values()
    )


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"first": 98, "last": 99}, "within"),
        ({"first": 105, "last": 104}, "within"),
        ({"first": 100, "last": 100, "max_requests": 0}, "1 or more"),
    ],
)
def test_bad_arguments_are_refused(factory, kwargs, error):
    with factory() as db, pytest.raises(occ.Refused, match=error):
        occ.backfill(db, fetch=Fetcher(), **kwargs)


def test_without_the_table_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    maker = sessionmaker(bind=engine)
    try:
        with maker() as db, pytest.raises(occ.Refused, match="init-db"):
            occ.backfill(db, fetch=Fetcher({}))
    finally:
        engine.dispose()


# --- the command --------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "occupation-survey", "backfill"])
    monkeypatch.setattr(
        cli, "run_occupation_backfill", lambda *a, **k: pytest.fail("ran")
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
        occ, "fetch_official", lambda *a, **k: pytest.fail("sent a request")
    )
    result = occ.run_occupation_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_but_not_the_official_host_floor():
    from worker import cli

    args = argparse.Namespace(
        command="occupation-survey", occupation_survey_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "occupation-survey backfill"
    # The module paces its own requests (one try, 3.7 seconds).
    assert cli.backfill_command(args) is None


def test_the_command_passes_its_arguments(monkeypatch):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_occupation_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "occupation-survey",
            "backfill",
            "--first-year",
            "100",
            "--last-year",
            "102",
            "--reapply",
            "--max-requests",
            "4",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["first"] == 100 and seen["last"] == 102
    assert seen["reapply"] is True and seen["max_requests"] == 4


# --- the migration ------------------------------------------------------------------

TABLE = "occupation_employment"
REVISION = "0076_occupation_employment"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    assert previous == "0075_xbrl_notes"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, REVISION)
        present = inspect(engine)
        assert TABLE in present.get_table_names()
        with engine.connect() as connection:
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}")
            assert count.scalar() == 0
        referred = {i["referred_table"] for i in present.get_foreign_keys(TABLE)}
        assert referred == {"raw_payloads"}
        unique = [i["column_names"] for i in present.get_unique_constraints(TABLE)]
        assert unique == [
            ["survey_year", "industry_code", "occupation_major", "occupation_name"]
        ]
        nullable = {c["name"]: c["nullable"] for c in present.get_columns(TABLE)}
        assert nullable["available_date"] is True and nullable["employees"] is True
        assert nullable["value_status"] is False and nullable["raw_payload_id"] is False
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
        assert TABLE in inspect(engine).get_table_names()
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
        Base.metadata.create_all(created, tables=[Base.metadata.tables[TABLE]])

        def shape(bind):
            columns = [
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(TABLE)
            ]
            indexes = sorted(
                tuple(i["column_names"]) for i in inspect(bind).get_indexes(TABLE)
            )
            return sorted(columns), indexes

        assert shape(engine) == shape(created)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM schema_migrations WHERE version='{REVISION}'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
