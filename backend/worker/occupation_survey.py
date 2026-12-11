"""Occupational wage survey of the research database (Issue #1487).

勞動部「職類別薪資調查」: each July (資料時期), the employees and the average
monthly pay of each 中行業 by occupation, tables 4～20 of the annual report (one
大行業 a table), into ``occupation_employment`` (a row a year, industry and
occupation).  #1483 回報 7605214152 第 2、3-2 節, 決定 7605420726; the user's
conditions in #1 7606238098: the research database only, never shown or passed
on, the files never in the repo.  勞動部's 政府網站資料開放宣告 puts its data
under the 政府資料開放授權條款 第 1 版 (attribution: 勞動部).

1. Files (``YEAR_FILES``, found in #1487 回報 7606368510): on
   ``statdb.mol.gov.tw`` only, a file a table: ``.xls`` (99～107, 110),
   ``.xlsx`` (108), else the year's report PDF (109, 111～114), read for its
   tables 1 and 4～20.  Nothing else of the site is asked; no redirect is
   followed (``refused_url``).
2. Every file becomes rows of text cells (``read_xls``: the BIFF records of the
   OLE ``Workbook`` stream, with ``olefile``; ``read_xlsx``: the XML of the
   zip; ``pdf_rows``: the PDF's text by position, with ``pypdf``).  The tables
   are print layouts: page blocks under a repeated header, an industry's name
   over its 3 or 4 value columns, the occupation in the first column, a detail
   occupation indented under its major one (``parse_occupation_table``).
3. ``…``／``---`` is 不詳 (``unknown``), ``—``／``-`` 無 (``none``): no number is
   written for either, never 0.  An industry's 總計 row is checked against table
   1 of the same year (``check_against_table1``); a difference is listed,
   nothing is corrected.

Dates (``available_date``): the data of July Y is taken as known after the
close of the last TWSE session of June Y+1 (the press releases are at the end
of May, the files' creation dates as late as June 5; #1483 2-2).  NULL while
that session is not known; filled by a later run with no request.

Manifest: one ``ingestion_runs`` row a file (``occupation_survey:<ROC
year>:<table>``).  A file written from the same URL is not asked again (a
``--refetch`` asks it and writes nothing when its sha256 is the written one's);
``reapply`` rereads every written file's raw with no request.  Requests: at
least ``REQUEST_INTERVAL_SECONDS`` apart, one try each, none in the quiet times
(``governance_evaluations.Pacer``); ``ABORT_AFTER_FAILURES`` failed requests in a
row stop the run.  Only on the research database
(``quarterly_xbrl.research_refusal``), holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import io
import re
import struct
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

from worker.sources import OfficialDataError


class SurveyFileError(OfficialDataError):
    """A file of the source that does not read; nothing of it is written."""


# --- the readers: every file is rows of text cells ----------------------------------

# A file of a table is well under 10 MB; a report PDF under 64 MB.
MAX_PART_BYTES = 64 * 1024 * 1024


def _number_text(value: float) -> str:
    """A spreadsheet number as the table prints it (integers without ``.0``)."""

    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def _rk(value: int) -> float:
    """An RK number of a BIFF record."""

    if value & 2:
        number = float(value >> 2 if value < 2**31 else (value >> 2) - 2**30)
    else:
        number = struct.unpack("<d", struct.pack("<Q", (value & 0xFFFFFFFC) << 32))[0]
    return number / 100 if value & 1 else number


class _Biff:
    """The records of a BIFF5／BIFF8 workbook stream, in order."""

    def __init__(self, data: bytes) -> None:
        self.records: list[tuple[int, bytes]] = []
        offset = 0
        while offset + 4 <= len(data):
            kind, length = struct.unpack_from("<HH", data, offset)
            self.records.append((kind, data[offset + 4 : offset + 4 + length]))
            offset += 4 + length


def _unicode_string(
    parts: list[bytes], index: int, offset: int, length_bytes: int = 2
) -> tuple[str, int, int]:
    """A BIFF8 unicode string starting at ``parts[index][offset]``, which may go
    on in the next parts (CONTINUE records: each starts again with the option
    byte while characters are left).  (text, index, offset) after it."""

    def take(count: int) -> bytes:
        nonlocal index, offset
        out = b""
        while count > 0:
            if offset >= len(parts[index]):
                index, offset = index + 1, 0
                if index >= len(parts):
                    raise SurveyFileError("a string runs past the shared strings")
            piece = parts[index][offset : offset + count]
            out += piece
            offset += len(piece)
            count -= len(piece)
        return out

    count = int.from_bytes(take(length_bytes), "little")
    flags = take(1)[0]
    runs = int.from_bytes(take(2), "little") if flags & 0x08 else 0
    extra = int.from_bytes(take(4), "little") if flags & 0x04 else 0
    wide = bool(flags & 0x01)
    chars: list[str] = []
    left = count
    while left > 0:
        if offset >= len(parts[index]):
            index, offset = index + 1, 0
            if index >= len(parts):
                raise SurveyFileError("a string runs past the shared strings")
            wide = bool(parts[index][0] & 0x01)
            offset = 1
        room = len(parts[index]) - offset
        size = 2 if wide else 1
        n = min(left, room // size)
        if n == 0:
            raise SurveyFileError("a character split between records")
        piece = parts[index][offset : offset + n * size]
        chars.append(piece.decode("utf-16-le" if wide else "latin-1"))
        offset += n * size
        left -= n
    take(4 * runs + extra)
    return "".join(chars), index, offset


def read_xls(data: bytes) -> list[list[list[str]]]:
    """[sheet][row][column] text of an Excel 97-2003 workbook; a number as the
    table prints it, a blank as ``""``.  BIFF8 (and BIFF5 labels in the
    workbook's code page)."""

    import olefile

    try:
        ole = olefile.OleFileIO(io.BytesIO(data))
    except Exception as exc:  # a damaged file of the source, never a crash
        raise SurveyFileError(f"not an OLE file: {exc}") from exc
    try:
        stream = next(
            (name for name in ("Workbook", "Book") if ole.exists(name)), None
        )
        if stream is None:
            raise SurveyFileError("the OLE file has no workbook stream")
        if ole.get_size(stream) > MAX_PART_BYTES:
            raise SurveyFileError("the workbook stream is too large")
        book = ole.openstream(stream).read()
    finally:
        ole.close()
    records = _Biff(book).records
    if not records or records[0][0] not in (0x0809, 0x0409, 0x0209):
        raise SurveyFileError("the workbook stream does not start with BOF")
    biff8 = struct.unpack_from("<H", records[0][1], 0)[0] == 0x0600
    codepage = "cp950"
    shared: list[str] = []
    sheets: list[list[list[str]]] = []
    cells: dict[tuple[int, int], str] | None = None
    # The substream kinds open (BOF … EOF): globals, then each sheet; a chart in
    # a sheet nests inside it.
    stack: list[int] = []
    position = 0
    while position < len(records):
        kind, body = records[position]
        position += 1
        if kind in (0x0809, 0x0409, 0x0209):
            sheet_kind = struct.unpack_from("<H", body, 2)[0] if len(body) >= 4 else 0
            stack.append(sheet_kind)
            if len(stack) == 1 and sheet_kind == 0x0010:
                cells = {}
            continue
        if kind == 0x000A:  # EOF
            if stack and len(stack) == 1 and stack[0] == 0x0010 and cells is not None:
                sheets.append(_grid(cells))
                cells = None
            if stack:
                stack.pop()
            continue
        if len(stack) != 1:
            continue  # a chart's records are not the sheet's cells
        if kind == 0x0042 and len(body) >= 2:  # CODEPAGE
            page = struct.unpack_from("<H", body)[0]
            codepage = {1200: "utf-16-le", 950: "cp950", 1252: "cp1252"}.get(
                page, "cp950"
            )
        elif kind == 0x00FC and stack == [0x0005]:  # SST and its CONTINUEs
            parts = [body]
            while position < len(records) and records[position][0] == 0x003C:
                parts.append(records[position][1])
                position += 1
            unique = struct.unpack_from("<I", body, 4)[0]
            index, offset = 0, 8
            for _ in range(unique):
                text, index, offset = _unicode_string(parts, index, offset)
                shared.append(text)
        if cells is None:
            continue
        if kind == 0x00FD:  # LABELSST
            row, column, _xf, which = struct.unpack_from("<HHHI", body)
            if which >= len(shared):
                raise SurveyFileError("a label points past the shared strings")
            cells[(row, column)] = shared[which]
        elif kind in (0x0204, 0x00D6):  # LABEL, RSTRING
            row, column = struct.unpack_from("<HH", body)
            if biff8:
                cells[(row, column)] = _unicode_string([body], 0, 6)[0]
            else:
                count = struct.unpack_from("<H", body, 6)[0]
                cells[(row, column)] = body[8 : 8 + count].decode(codepage, "replace")
        elif kind == 0x0203:  # NUMBER
            row, column, _xf, value = struct.unpack_from("<HHHd", body)
            cells[(row, column)] = _number_text(value)
        elif kind == 0x027E:  # RK
            row, column, _xf, value = struct.unpack_from("<HHHI", body)
            cells[(row, column)] = _number_text(_rk(value))
        elif kind == 0x00BD:  # MULRK
            row, first = struct.unpack_from("<HH", body)
            count = (len(body) - 6) // 6
            for n in range(count):
                _xf, value = struct.unpack_from("<HI", body, 4 + 6 * n)
                cells[(row, first + n)] = _number_text(_rk(value))
        elif kind == 0x0006:  # FORMULA: its cached result
            row, column = struct.unpack_from("<HH", body)
            result = body[6:14]
            if result[6:8] == b"\xff\xff":
                if result[0] == 0 and position < len(records):
                    if records[position][0] == 0x0207:  # STRING
                        string = records[position][1]
                        position += 1
                        if biff8:
                            text = _unicode_string([string], 0, 0)[0]
                        else:
                            count = struct.unpack_from("<H", string)[0]
                            text = string[2 : 2 + count].decode(codepage, "replace")
                        cells[(row, column)] = text
            else:
                cells[(row, column)] = _number_text(struct.unpack("<d", result)[0])
    return sheets


def _grid(cells: dict[tuple[int, int], str]) -> list[list[str]]:
    if not cells:
        return []
    rows = max(r for r, _ in cells) + 1
    grid: list[list[str]] = [[] for _ in range(rows)]
    for (row, column), text in sorted(cells.items()):
        line = grid[row]
        line.extend([""] * (column + 1 - len(line)))
        line[column] = text
    return grid


_NS_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_NS_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_NS_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")


def _column_index(letters: str) -> int:
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number - 1


def read_xlsx(data: bytes) -> list[list[list[str]]]:
    """[sheet][row][column] text of an Office Open XML workbook, in the
    workbook's sheet order."""

    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        for info in archive.infolist():
            if info.file_size > MAX_PART_BYTES:
                raise SurveyFileError(f"{info.filename} is {info.file_size} bytes")

        def xml(name: str) -> ElementTree.Element:
            return ElementTree.fromstring(archive.read(name))

        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            for item in xml("xl/sharedStrings.xml").iter(_NS_MAIN + "si"):
                shared.append("".join(t.text or "" for t in item.iter(_NS_MAIN + "t")))
        targets = {
            rel.get("Id"): rel.get("Target", "")
            for rel in xml("xl/_rels/workbook.xml.rels").iter(_NS_PKG + "Relationship")
        }
        names = []
        for sheet in xml("xl/workbook.xml").iter(_NS_MAIN + "sheet"):
            target = targets.get(sheet.get(_NS_REL + "id"), "")
            target = target.lstrip("/")
            names.append(target if target.startswith("xl/") else f"xl/{target}")
        sheets = []
        for name in names:
            cells: dict[tuple[int, int], str] = {}
            for cell in xml(name).iter(_NS_MAIN + "c"):
                match = _CELL_REF.match(cell.get("r") or "")
                if match is None:
                    raise SurveyFileError("a cell without a reference")
                kind = cell.get("t")
                if kind == "inlineStr":
                    text = "".join(t.text or "" for t in cell.iter(_NS_MAIN + "t"))
                else:
                    value = cell.findtext(_NS_MAIN + "v")
                    if value is None:
                        continue
                    if kind == "s":
                        text = shared[int(value)]
                    elif kind in ("str", "e", "b"):
                        text = value
                    else:
                        text = _number_text(float(value))
                position = (int(match.group(2)) - 1, _column_index(match.group(1)))
                cells[position] = text
            sheets.append(_grid(cells))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, ValueError) as exc:
        raise SurveyFileError(f"the file does not read as xlsx: {exc}") from exc
    return sheets


# --- the PDF: text by position ------------------------------------------------------


@dataclass(frozen=True)
class Fragment:
    x: float
    y: float
    text: str
    size: float = 0.0  # the font's height on the page

    def width(self) -> float:
        """About how wide the piece is: a CJK character an em, others half."""

        text = self.text.strip()
        return self.size * sum(1.0 if ord(c) > 0x2E80 else 0.55 for c in text)


# Fragments this close in height are on one line; a bold label is drawn twice a
# fraction of a point apart, the second copy is dropped.
LINE_TOLERANCE = 2.0
DOUBLE_STRIKE = 1.0
# A gap under this many ems between two pieces is not a space.
JOIN_GAP = 0.25


def _apply(matrix: list[float], x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


Box = tuple[float, float, float, float]  # left, bottom, right, top


def _intersect(one: Box, other: Box) -> Box:
    return (
        max(one[0], other[0]),
        max(one[1], other[1]),
        min(one[2], other[2]),
        min(one[3], other[3]),
    )


def _fragments(page) -> list[Fragment]:
    """The visible text pieces of a page, in page coordinates.  A piece outside
    the page's box or outside the clipping rectangles in force is not on the
    page: the 113～114 reports place each printed page twice, each copy clipped
    to a strip (``re W n``), and the clipped-away copy is still in the stream."""

    box = page.mediabox
    page_box: Box = (
        float(box.left) - 1,
        float(box.bottom) - 1,
        float(box.right) + 1,
        float(box.top) + 1,
    )
    found: list[Fragment] = []
    clip: list[Box] = [page_box]
    pending: list[Box] = []
    clipping = False

    def before(operator, operands, cm, _tm) -> None:
        nonlocal clipping
        if operator == b"q":
            clip.append(clip[-1])
        elif operator == b"Q":
            if len(clip) > 1:
                clip.pop()
        elif operator == b"re" and len(operands) == 4:
            x, y, w, h = (float(v) for v in operands)
            corners = [_apply(cm, x, y), _apply(cm, x + w, y + h)]
            xs, ys = [p[0] for p in corners], [p[1] for p in corners]
            pending.append((min(xs), min(ys), max(xs), max(ys)))
        elif operator in (b"W", b"W*"):
            clipping = True
        elif operator in (b"n", b"f", b"F", b"f*", b"S", b"s", b"B", b"B*", b"b"):
            if clipping and pending:
                area = pending[0]
                for other in pending[1:]:  # a union: its bounding box
                    area = (
                        min(area[0], other[0]),
                        min(area[1], other[1]),
                        max(area[2], other[2]),
                        max(area[3], other[3]),
                    )
                clip[-1] = _intersect(clip[-1], area)
            pending.clear()
            clipping = False

    def visit(text, cm, tm, _font, size) -> None:
        if not text or not text.strip():
            return
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        height = abs(float(size or 1) * (tm[3] * cm[3] + tm[2] * cm[1]))
        left, bottom, right, top = clip[-1]
        # The baseline may sit a little under a strip's lower edge.
        if left - 1 <= x <= right + 1 and bottom - 2 <= y <= top + 1:
            found.append(Fragment(x, y, text, height))

    page.extract_text(visitor_text=visit, visitor_operand_before=before)
    return found


def _lines(fragments: list[Fragment]) -> list[str]:
    """The page's lines top to bottom, each piece in x order.  A piece repeated
    at (almost) the same place is kept once (a bold label is drawn twice); a
    piece that starts where the one before it ends is joined to it with no
    space (the 113～114 reports draw some tables a character a piece)."""

    kept: list[Fragment] = []
    near: dict[tuple[str, int, int], list[Fragment]] = {}
    for piece in sorted(fragments, key=lambda f: (-f.y, f.x)):
        text = piece.text.strip()
        cell_x, cell_y = int(piece.x // DOUBLE_STRIKE), int(piece.y // DOUBLE_STRIKE)
        if any(
            abs(k.x - piece.x) <= DOUBLE_STRIKE and abs(k.y - piece.y) <= DOUBLE_STRIKE
            for dx in (-1, 0, 1)
            for dy in (-1, 0, 1)
            for k in near.get((text, cell_x + dx, cell_y + dy), ())
        ):
            continue
        near.setdefault((text, cell_x, cell_y), []).append(piece)
        kept.append(piece)
    lines: list[list[Fragment]] = []
    for piece in kept:
        if lines and abs(lines[-1][0].y - piece.y) <= LINE_TOLERANCE:
            lines[-1].append(piece)
        else:
            lines.append([piece])
    out = []
    for line in lines:
        text = ""
        end = None
        for piece in sorted(line, key=lambda f: f.x):
            chunk = re.sub(r"\s+", " ", piece.text.strip())
            touching = (
                end is not None
                and piece.size > 0
                and piece.x - end <= piece.size * JOIN_GAP
            )
            text += chunk if touching or not text else " " + chunk
            end = piece.x + piece.width()
        out.append(text)
    return out


def pdf_pages(data: bytes) -> list[list[str]]:
    """[page][line] of a PDF's visible text."""

    import pypdf

    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        return [_lines(_fragments(page)) for page in reader.pages]
    except SurveyFileError:
        raise
    except Exception as exc:  # a damaged file of the source, never a crash
        raise SurveyFileError(f"the file does not read as PDF: {exc}") from exc


# --- the years and their files ------------------------------------------------------

ROC_OFFSET = 1911
FIRST_YEAR = 99  # 民國; the first year with 中行業 × 職類 (#1483 2-1)
LAST_YEAR = 114
HOST = "statdb.mol.gov.tw"
BASE_URL = f"https://{HOST}/html/"
TABLE1 = 1
TABLES = tuple(range(4, 21))  # 表4～20: one 大行業 a table


@dataclass(frozen=True)
class YearFiles:
    """Where a year's tables are: one spreadsheet a table, or the report PDF."""

    year: int  # 民國
    kind: str  # xls, xlsx, pdf
    stem: str  # the path under BASE_URL before the table number, or the PDF's

    def urls(self) -> dict[str, str]:
        """{part: url}: ``t01``, ``t04``～``t20`` of a spreadsheet year, ``report``
        of a PDF one."""

        if self.kind == "pdf":
            return {"report": BASE_URL + self.stem}
        return {
            f"t{table:02d}": f"{BASE_URL}{self.stem}{table:03d}.{self.kind}"
            for table in (TABLE1, *TABLES)
        }


# Found in #1487 回報 7606368510 (and #1483 for 99～101): the table number of a
# spreadsheet is the last three digits; 99、100 are survey 50, 101 is 39, then 35.
YEAR_FILES: dict[int, YearFiles] = {
    year: YearFiles(year, kind, stem)
    for year, kind, stem in (
        (99, "xls", "svy99/9950"),
        (100, "xls", "svy00/0050"),
        (101, "xls", "svy01/0139"),
        (102, "xls", "svy02/0235"),
        (103, "xls", "svy03/0335"),
        (104, "xls", "svy04/0435"),
        (105, "xls", "svy05/0535"),
        (106, "xls", "svy06/0635"),
        (107, "xls", "svy07/0735"),
        (108, "xlsx", "svy08/0835"),
        (109, "pdf", "svy09/0935all.pdf"),
        (110, "xls", "svy10/1035"),
        (111, "pdf", "svy11/1135all.pdf"),
        (112, "pdf", "s3/svy12/1235all.pdf"),
        (113, "pdf", "s3/svy13/1335all.pdf"),
        (114, "pdf", "s3/svy14/1435all.pdf"),
    )
}


def industry_revision(year: int) -> int:
    """The 行業統計分類 revision of a year's tables (the reports' 調查概況; the
    files' names: the 第 10 次 names start in 107)."""

    return 8 if year <= 101 else 9 if year <= 106 else 10 if year <= 111 else 11


def occupation_revision(year: int) -> int:
    """The 職業標準分類 revision (#1483 2-1: 99 is the 5th, 100 on the 6th)."""

    return 5 if year <= 99 else 6


# The value columns of a group, in the tables' order.  99～110: employees and
# the average monthly 總薪資、經常性薪資、非經常性薪資 (元); 111: employees,
# 經常性薪資 (元) and the year to July's 總薪資 (萬元); 112 on: employees,
# 經常性薪資 (元) and the past calendar year's 薪資所得 (萬元).
WAGES_4 = ("employees", "total_wage", "regular_wage", "irregular_wage")
WAGES_3 = ("employees", "regular_wage", "annual_wage")


def metrics_of(year: int) -> tuple[str, ...]:
    return WAGES_4 if year <= 110 else WAGES_3


def annual_wage_period(year: int) -> str | None:
    """What ``annual_wage`` covers: 111's 總薪資 of 110-08～111-07, 112 on the
    薪資所得 of the calendar year before."""

    if year <= 110:
        return None
    if year == 111:
        return f"{year - 1 + ROC_OFFSET}-08..{year + ROC_OFFSET}-07"
    return str(year - 1 + ROC_OFFSET)


def full_time_only(year: int) -> bool:
    """111 on count full-time employees only (#1483 2-1)."""

    return year >= 111


def has_total_row(year: int) -> bool:
    """99～110's tables 4～20 open with a 總計 occupation row; 111 on start at
    the first major class (表1 still has the 總計)."""

    return year <= 110


def basis_note(year: int) -> str | None:
    if year >= 112:
        return "新基準校正（112 年起，報告：與歷年發布資料不宜比較）；全時受僱員工"
    if year == 111:
        return "只含全時受僱員工（111 年起）"
    return None


# --- industries ---------------------------------------------------------------------


def norm(text: str) -> str:
    """A name as compared: no white space of any width."""

    return re.sub(r"[\s　]+", "", text or "")


# The 大行業 of each table and of 表1, every name the years use (第 8～11 次).
LARGE_INDUSTRIES: dict[str, str] = {
    "礦業及土石採取業": "B",
    "製造業": "C",
    "電力及燃氣供應業": "D",
    "用水供應及污染整治業": "E",
    "營造業": "F",
    "營建工程業": "F",
    "批發及零售業": "G",
    "運輸及倉儲業": "H",
    "住宿及餐飲業": "I",
    "資訊及通訊傳播業": "J",
    "出版、影音製作、傳播及資通訊服務業": "J",
    "出版影音及資通訊業": "J",
    "金融及保險業": "K",
    "不動產業": "L",
    "專業、科學及技術服務業": "M",
    "支援服務業": "N",
    "教育服務業": "P",
    "教育業": "P",
    "醫療保健及社會工作服務業": "Q",
    "醫療保健業": "Q",
    "藝術、娛樂及休閒服務業": "R",
    "其他服務業": "S",
}
TABLE_LETTERS = dict(zip(TABLES, "BCDEFGHIJKLMNPQRS"))
AGGREGATES: dict[str, str] = {
    "工業及服務業": "B-S",
    "工業及服務業部門": "B-S",
    "工業": "B-F",
    "工業部門": "B-F",
    "服務業": "G-S",
    "服務業部門": "G-S",
}
# The groups under a 大行業: a whole 中類 its code (a range of several), a part
# of one the 中類 and a letter (the survey's own split, no code on the tables).
# 醫療保健業 is the 大行業 of 107～108 (the first row of its table) and a group
# of 110 on; a group is looked up only under its 大行業.
GROUP_CODES: dict[str, str] = {
    # B
    "石油及天然氣礦業": "05",
    "砂、石及黏土採取業": "06",
    "砂、石採取及其他礦業": "06",
    # C
    "食品製造業": "08",
    "食品及飼品製造業": "08",
    "飲料及菸草製造業": "09-10",
    "紡織業": "11",
    "成衣及服飾品製造業": "12",
    "皮革、毛皮及其製品製造業": "13",
    "木竹製品製造業": "14",
    "紙漿、紙及紙製品製造業": "15",
    "印刷及資料儲存媒體複製業": "16",
    "石油及煤製品製造業": "17",
    "化學材料製造業": "18",
    "化學原材料、肥料、氮化合物、塑橡膠原料及人造纖維製造業": "18",
    "化學材料及肥料製造業": "18",
    "化學製品製造業": "19",
    "其他化學製品製造業": "19",
    "藥品製造業": "20",
    "藥品及醫用化學製品製造業": "20",
    "橡膠製品製造業": "21",
    "塑膠製品製造業": "22",
    "非金屬礦物製品製造業": "23",
    "基本金屬製造業": "24",
    "金屬製品製造業": "25",
    "電子零組件製造業": "26",
    "電腦、電子產品及光學製品製造業": "27",
    "電力設備製造業": "28",
    "電力設備及配備製造業": "28",
    "機械設備製造業": "29",
    "汽車及其零件製造業": "30",
    "其他運輸工具製造業": "31",
    "其他運輸工具及其零件製造業": "31",
    "家具製造業": "32",
    "其他製造業": "33",
    "產業用機械設備維修及安裝業": "34",
    # D: one 中類 (35) in two parts
    "電力供應業": "35a",
    "氣體燃料供應業": "35b",
    # E
    "用水供應業": "36",
    "廢（污）水處理業": "37",
    "廢水及污水處理業": "37",
    "廢棄物清除業": "38a",
    "廢棄物處理業": "38b",
    "污染整治業": "39",
    "資源回收處理及污染整治業": "38c+39",
    "資源物回收處理及污染整治業": "38c+39",
    # F
    "建築工程業": "41",
    "土木工程業": "42",
    "機電、管道及其他建築設備安裝業": "43a",
    "其他專門營造業": "43b",
    # G (零售業 is 47-48 but 綜合商品零售業 while that is a group of its own)
    "批發業": "45-46",
    "零售業": "47-48",
    "綜合商品零售業": "47a",
    # H
    "鐵路、大眾捷運系統運輸業": "49a",
    "鐵路大眾捷運系統運輸業": "49a",
    "鐵路及捷運運輸業": "49a",
    "公共汽車客運業": "49b",
    "其他汽車客運業": "49c",
    "汽車貨運業": "49d",
    "海洋水運業": "50a",
    "航空運輸業": "51",
    "港埠業": "52a",
    "其他運輸輔助業": "52b",
    "倉儲業": "53",
    "郵政業": "54a",
    "快遞服務業": "54b",
    "快遞業": "54b",
    "遞送服務業": "54b",
    # I
    "住宿服務業": "55",
    "住宿業": "55",
    "餐館業": "56a",
    "餐館": "56a",
    "其他餐飲業": "56b",
    # J
    "出版業": "58",
    "影片服務、聲音錄製及音樂出版業": "59",
    "影片及電視節目業；聲音錄製及音樂發行業": "59",
    "傳播及節目播送業": "60",
    "廣播、電視節目編排及傳播業": "60",
    "電信業": "61",
    "電腦系統設計服務業": "62",
    "電腦程式設計、諮詢及相關服務業": "62",
    "資料處理及資訊供應服務業": "63",
    "資訊服務業": "63",
    # K
    "銀行業": "64a",
    "信用合作社業": "64b",
    "信用合作社": "64b",
    "農會、漁會信用部": "64c",
    "農會及漁會信用部": "64c",
    "其他金融中介業": "64d",
    "其他金融服務業": "64d",
    "人身保險業": "65a",
    "財產保險業": "65b",
    "其他保險及退休基金輔助業": "65c",
    "其他保險輔助業": "65c",
    "證券期貨及其他金融業": "66",
    "證券期貨及金融輔助業": "66",
    # L
    "不動產開發業": "67",
    "不動產經營及相關服務業": "68",
    # M (其他專業… takes 72 while 研究發展服務業 is no group of its own)
    "法律服務業": "69a",
    "會計服務業": "69b",
    "企業總管理機構及管理顧問業": "70",
    "建築、工程服務及技術檢測、分析服務業": "71",
    "研究發展服務業": "72",
    "廣告業及市場研究業": "73",
    "專門設計服務業": "74",
    "專門設計業": "74",
    "其他專業、科學及技術服務業": "72+75-76",
    # N
    "租賃業": "77",
    "就業服務業": "78",
    "人力仲介業": "78a",
    "人力供應業": "78b",
    "旅行業": "79",
    "旅行及相關代訂服務業": "79",
    "旅行及相關服務業": "79",
    "旅行及其他相關服務業": "79",
    "保全及私家偵探服務業": "80",
    "保全及偵探業": "80",
    "建築物及綠化服務業": "81",
    "業務及辦公室支援服務業": "82",
    "行政支援服務業": "82",
    # P
    "學前教育": "85a",
    "教育輔助及其他教育業": "85b",
    # Q
    "醫療保健服務業": "86",
    "醫療保健業": "86",
    "兒童及少年之社會工作服務業": "87-88a",
    "社會工作服務業": "87-88",
    # R
    "藝術表演業": "90",
    "創作及藝術表演業": "90",
    "運動、娛樂及休閒服務業": "93",
    # S
    "個人及家庭用品維修業": "95",
    "理髮及美容業": "96a",
    "美髮及美容美體業": "96a",
    "其他個人服務業": "96b",
}
# A code that depends on the other groups of its 大行業 that year:
# (name, a group that splits it out): the code while that group is listed.
SPLIT_CODES: dict[tuple[str, str], str] = {
    ("零售業", "綜合商品零售業"): "47-48ex47a",
    ("其他專業、科學及技術服務業", "研究發展服務業"): "75-76",
}


def group_code(name: str, siblings: set[str]) -> str:
    """The code of a group of a table (its normalized name) given the other
    groups of its 大行業 that year; SurveyFileError when it is not known."""

    for (split, by), code in SPLIT_CODES.items():
        if name == split and by in siblings:
            return code
    code = GROUP_CODES.get(name)
    if code is None:
        raise SurveyFileError(f"an industry group not in GROUP_CODES: {name}")
    return code


# --- occupations --------------------------------------------------------------------

TOTAL = "總計"
# The major classes as the tables name them (5th revision: 99; 6th: 100 on).
MAJORS = {
    5: (
        "主管及監督人員",
        "專業人員",
        "技術員及助理專業人員",
        "事務工作人員",
        "服務工作人員及售貨員",
        "技術工及設備操作工",
        "非技術工及體力工",
    ),
    6: (
        "主管及監督人員",
        "專業人員",
        "技術員及助理專業人員",
        "事務支援人員",
        "服務及銷售工作人員",
        "技藝、機械設備操作及組裝人員",
        "基層技術工及勞力工",
    ),
}

# 104～105 name the first one 主管及經理人員: the same class.
MAJOR_ALIASES = {"主管及經理人員": "主管及監督人員"}

UNKNOWN = "unknown"
NONE = "none"
VALUE = "value"
MISSING = "missing"
# 109～111 have one mark for both: their legend's 「-（—）表示無數值或數值無統計」
# and 111's note 「樣本過少者不陳示數值，以「-」表示」.
UNKNOWN_OR_NONE = "unknown_or_none"
STATUSES = (VALUE, UNKNOWN, NONE, UNKNOWN_OR_NONE)


def year_status(year: int, status: str) -> str:
    """A cell's status as the year's legend means it."""

    if status == NONE and 109 <= year <= 111:
        return UNKNOWN_OR_NONE
    return status


def _year_values(
    year: int, values: list[tuple[float | None, str] | None]
) -> list[tuple[float | None, str] | None]:
    return [None if v is None else (v[0], year_status(year, v[1])) for v in values]


def canonical_major(name: str) -> str:
    return MAJOR_ALIASES.get(name, name)


def _major_names(year: int, present: list[str]) -> list[str]:
    """The 7 major classes in 表1's column order (the year's revision);
    SurveyFileError when a table has one that is not of them."""

    names = list(MAJORS[occupation_revision(year)])
    unknown = [n for n in map(canonical_major, present) if n not in names]
    if unknown:
        raise SurveyFileError(f"major classes not of the revision: {unknown}")
    return names


def repair_majors(
    year: int, tables: dict[int, "ParsedTable"]
) -> dict[str, list[str]]:
    """A table missing a major-class row (not in the file's text: 113 has an
    image page and a row drawn as outlines) would put that class's detail rows
    under the class before it.  Each detail row of such a table takes its major
    from the year's other tables (name → major); a name only that table has
    takes the class of the known rows on both sides, or of the row before it
    when the next known row starts a class.  {"lacking": the classes each table
    lacks, "inferred": the rows placed by their neighbours}; SurveyFileError
    when a row cannot be placed, or was placed by its neighbours while a
    lacking class has no detail row (it may be that class's)."""

    complete = set(MAJORS[occupation_revision(year)])
    known: dict[str, str] = {}
    lacking: list[str] = []
    inferred: list[str] = []
    for table, parsed in sorted(tables.items()):
        majors = {
            canonical_major(r.name) for r in parsed.rows if r.level == "major"
        }
        if majors >= complete:
            for row in parsed.rows:
                if row.level == "detail":
                    if known.setdefault(row.name, row.major) != row.major:
                        known[row.name] = ""  # under two classes: not used
        else:
            lacking.append(f"表{table}: {','.join(sorted(complete - majors))}")
    for table, parsed in tables.items():
        majors = {canonical_major(r.name) for r in parsed.rows if r.level == "major"}
        if majors >= complete:
            continue
        missing = complete - majors
        ranks = {
            name: rank for rank, name in enumerate(MAJORS[occupation_revision(year)])
        }
        # One occupation list a table (the groups repeat it): the 總計 group's.
        order = [r for r in parsed.rows if r.group == parsed.groups[0]]
        majors_of: dict[str, str] = {}
        for index, row in enumerate(order):
            if row.level != "detail":
                continue
            major = known.get(row.name)
            if not major:
                # A name of this table only: the class of the known rows on both
                # sides when they agree.
                before = next(
                    (
                        known.get(r.name) or (r.name if r.level == "major" else "")
                        for r in reversed(order[:index])
                        if known.get(r.name) or r.level == "major"
                    ),
                    "",
                )
                after = next(
                    (
                        known.get(r.name) or (r.name if r.level == "major" else "")
                        for r in order[index + 1 :]
                        if known.get(r.name) or r.level == "major"
                    ),
                    "",
                )
                if not before or canonical_major(before) not in complete:
                    raise SurveyFileError(
                        f"表{table} {row.name}: its major class is not known"
                    )
                if before != after:
                    # The next known row starts a class: this one ends the block
                    # before it, unless a class the table lacks lies between
                    # the two (the row may be that one's).
                    low = ranks[canonical_major(before)]
                    high = ranks.get(canonical_major(after), len(ranks))
                    between = [m for m in missing if low < ranks[m] < high]
                    if not after.strip() or after not in complete or between:
                        raise SurveyFileError(
                            f"表{table} {row.name}: its major class is not known"
                        )
                major = before
                inferred.append(f"表{table} {row.name}: {major}")
            majors_of[row.name] = major
        for row in parsed.rows:
            if row.level == "detail":
                row.major = majors_of[row.name]
    return {"lacking": lacking, "inferred": inferred}


# ``…`` (and ``---``) 數字不詳 or too few samples to show; ``—`` (and ``-``) 無數字.
_UNKNOWN_MARKS = {"…", "...", "---", "－－－", "‥"}
_NONE_MARKS = {"—", "-", "－", "–", "―", "─"}
_NUMBER = re.compile(r"^-?[\d,]+(\.\d+)?$")


def cell_value(text: str) -> tuple[float | None, str] | None:
    """(number, status) of a value cell; None when the cell is blank or not a
    value (a label)."""

    text = norm(text)
    if not text:
        return None
    if text in _UNKNOWN_MARKS or set(text) <= {"…", "."} and "…" in text:
        return None, UNKNOWN
    if text in _NONE_MARKS:
        return None, NONE
    if _NUMBER.match(text):
        return float(text.replace(",", "")), VALUE
    return None


# --- the tables ---------------------------------------------------------------------


@dataclass
class OccupationRow:
    """One occupation of one group: its values by metric, (number, status)."""

    group: str  # the group's normalized name; TOTAL for the 大行業 itself
    name: str  # the occupation's normalized name; TOTAL for the 總計 row
    major: str  # the major class it is under (itself for a major, TOTAL for 總計)
    level: str  # total, major, detail
    position: int  # its order in the table, 1 on
    values: dict[str, tuple[float | None, str]]


@dataclass
class ParsedTable:
    table: int
    groups: list[str]  # TOTAL first, in the table's order
    rows: list[OccupationRow]


@dataclass
class Table1:
    """表1: the employees of each industry by major class (總計 first)."""

    # [(normalized name, [(number, status)] of 總計 and the 7 major classes)]
    rows: list[tuple[str, list[tuple[float | None, str]]]]


def _levels(year: int, names: list[str]) -> list[tuple[str, str]]:
    """(level, major) of each occupation row in order."""

    majors = set(MAJORS[occupation_revision(year)])
    majors |= {alias for alias, name in MAJOR_ALIASES.items() if name in majors}
    out = []
    current = None
    for name in names:
        if name == TOTAL:
            out.append(("total", TOTAL))
        elif name in majors:
            current = name
            out.append(("major", name))
        else:
            if current is None:
                raise SurveyFileError(f"the occupation {name} is under no major class")
            out.append(("detail", current))
    return out


def _finish(
    year: int, table: int, groups: list[str], labelled: list[tuple[str, list]]
) -> ParsedTable:
    """Rows of (label, [values of every group in order]) into a ParsedTable."""

    metrics = metrics_of(year)
    if not labelled:
        raise SurveyFileError(f"表{table} has no occupation row")
    if not groups or groups[0] != TOTAL:
        raise SurveyFileError(f"表{table}: the first group is not 總計: {groups[:1]}")
    if len(set(groups)) != len(groups):
        raise SurveyFileError(f"表{table}: a group twice")
    levels = _levels(year, [name for name, _ in labelled])
    rows: list[OccupationRow] = []
    seen: set[tuple[str, str, str]] = set()
    for position, ((name, values), (level, major)) in enumerate(
        zip(labelled, levels), start=1
    ):
        if len(values) != len(groups) * len(metrics):
            raise SurveyFileError(
                f"表{table} {name}: {len(values)} values, not "
                f"{len(groups)} groups × {len(metrics)}"
            )
        values = _year_values(year, values)
        for index, group in enumerate(groups):
            key = (group, major, name)
            if key in seen:
                raise SurveyFileError(f"表{table} {group} {name}: twice")
            seen.add(key)
            cells = values[index * len(metrics) : (index + 1) * len(metrics)]
            rows.append(
                OccupationRow(
                    group, name, major, level, position, dict(zip(metrics, cells))
                )
            )
    if levels[0][0] != ("total" if has_total_row(year) else "major"):
        raise SurveyFileError(f"表{table}: the first row is {labelled[0][0]}")
    return ParsedTable(table, groups, rows)


# Header words of a spreadsheet table's first column (not occupations).
_HEADER = re.compile(r"^(職類別|表\d+.*|.*\d+年.*|單位.*|[－—-]?\d+[－—-]?|說明.*|註.*)$")


def parse_grid_table(year: int, table: int, grid: list[list[str]]) -> ParsedTable:
    """A spreadsheet's table 4～20: the row naming the metrics (受僱員工…) tells
    each group's first column, the group's name is above it; a row is an
    occupation when its first column has a name and its group columns values.
    The header is repeated on every printed page and read once."""

    metrics = metrics_of(year)
    metric_row = next(
        (
            index
            for index, row in enumerate(grid[:12])
            if any(norm(cell).startswith("受僱員工") for cell in row)
        ),
        None,
    )
    if metric_row is None or metric_row == 0:
        raise SurveyFileError(f"表{table}: no row of 受僱員工 under a row of groups")
    names_row = grid[metric_row - 1]
    starts = [
        column
        for column, cell in enumerate(grid[metric_row])
        if norm(cell).startswith("受僱員工")
    ]
    groups = []
    for column in starts:
        name = norm(names_row[column]) if column < len(names_row) else ""
        if not name:
            raise SurveyFileError(f"表{table}: a group with no name at column {column}")
        groups.append(name)
    for column in starts:
        width = sum(
            1
            for c in range(column, column + len(metrics))
            if c < len(grid[metric_row]) and norm(grid[metric_row][c])
        )
        if width != len(metrics):
            raise SurveyFileError(
                f"表{table}: {width} metric columns at column {column}, "
                f"not {len(metrics)}"
            )
    labelled: list[tuple[str, list]] = []
    for row in grid[metric_row + 1 :]:
        name = norm(row[0]) if row else ""
        if not name or _HEADER.match(name):
            continue
        values = []
        for column in starts:
            for c in range(column, column + len(metrics)):
                parsed = cell_value(row[c]) if c < len(row) else None
                values.append(parsed)
        if all(v is None for v in values):
            continue  # a repeated header or a note
        if any(v is None for v in values):
            raise SurveyFileError(f"表{table} {name}: a blank value cell")
        labelled.append((name, values))
    return _finish(year, table, groups, labelled)


def parse_grid_table1(year: int, grid: list[list[str]]) -> Table1:
    """A spreadsheet's 表1: an industry a row, 總計 and 7 major classes."""

    rows = []
    for row in grid:
        name = norm(row[0]) if row else ""
        if not name or name not in INDUSTRY_NAMES:
            continue
        values = [cell_value(c) for c in row[1:9]]
        if len(values) != 8 or any(v is None for v in values):
            raise SurveyFileError(f"表1 {name}: not 8 value cells")
        rows.append((name, _year_values(year, values)))
    if not rows:
        raise SurveyFileError("表1 has no industry row")
    return Table1(rows)


INDUSTRY_NAMES = set(LARGE_INDUSTRIES) | set(AGGREGATES) | set(GROUP_CODES)


# --- the report PDF -----------------------------------------------------------------

_TITLE = re.compile(r"^表\s*(\d+)\s*(.*)$")
_PAGE_NUMBER = re.compile(r"^[－—–-]*\d+[－—–-]*$")
_TOKEN = re.compile(r"^(-?[\d,]+(\.\d+)?|…+|\.\.\.|-+|—|－+|–)$")


def _split_line(line: str) -> tuple[str, list[str]]:
    """(label, value tokens at the end) of a line."""

    tokens = line.split()
    values: list[str] = []
    while tokens and _TOKEN.match(tokens[-1]):
        values.insert(0, tokens.pop())
    return norm(" ".join(tokens)), values


def _find_groups(header: str, candidates: list[str]) -> list[str]:
    """The candidates the header names, in the header's order: the longest
    first, a place taken only once."""

    taken: list[tuple[int, int, str]] = []
    for name in sorted(candidates, key=len, reverse=True):
        start = 0
        while True:
            at = header.find(name, start)
            if at < 0:
                break
            end = at + len(name)
            if not any(at < e and s < end for s, e, _ in taken):
                taken.append((at, end, name))
                break
            start = at + 1
    return [name for _, _, name in sorted(taken)]


def _table_pages(pages: list[list[str]]) -> dict[int, list[list[str]]]:
    """{table: its pages} of the report's statistical tables: from the 統計表
    divider page on, a page belongs to the last ``表N`` title at its top or
    bottom (a right-hand page may have none).  The report's text before the
    divider has small tables of its own, also titled 表N."""

    start = next(
        (
            index
            for index, lines in enumerate(pages)
            if any(norm(line) == "統計表" for line in lines) and len(lines) <= 6
        ),
        None,
    )
    if start is None:
        raise SurveyFileError("the report has no 統計表 page")
    found: dict[int, list[list[str]]] = {}
    current = None
    for lines in pages[start + 1 :]:
        if not lines and current is not None:
            # A page with no text (an image) is counted under -table.
            found.setdefault(-current, []).append([])
            continue
        for line in lines[:3] + lines[-8:]:
            match = re.match(r"^表(\d+)", norm(line))
            if match:
                current = int(match.group(1))
                break
        if current is not None:
            found.setdefault(current, []).append(lines)
    return found


def parse_pdf_table(
    year: int, table: int, pages: list[list[str]], groups_of: list[str]
) -> ParsedTable:
    """A report table 4～20 from its pages' lines.  Each page names its groups
    in the header (found among ``groups_of``, the 大行業's groups from 表1, and
    總計); a line is a row when its end is as many values as the groups' value
    columns.  A page whose rows have no names (the right-hand page of a spread)
    takes the names of the page before it, row for row."""

    metrics = metrics_of(year)
    by_group: dict[str, list[tuple[str, list]]] = {}
    order: list[str] = []
    names_before: list[str] = []
    for lines in pages:
        header_text = ""
        rows: list[tuple[str, list[str]]] = []
        pending = ""
        for line in lines:
            if _PAGE_NUMBER.match(norm(line)):
                continue
            label, tokens = _split_line(line)
            if tokens and not label and not rows and len(tokens) < len(metrics):
                continue
            if tokens and len(tokens) % len(metrics) == 0 and (rows or label or True):
                if not rows and not label and not any(
                    re.match(r"^-?[\d,]+", t) or t in ("-", "---", "—") for t in tokens
                ):
                    continue
                rows.append(((pending + label) if label else "", tokens))
                pending = ""
            elif rows and label and not tokens and not _HEADER.match(label):
                pending = label  # a long name on two lines: the first part
            elif not rows:
                text = norm(line)
                # The title (表N … and its 按職類分 line) names the 大行業,
                # whose name may hold a group's (批發及零售業: 零售業).
                if not re.match(r"^表\d+", text) and "職類" not in text:
                    header_text += text
            else:
                pending = ""
        if not rows:
            continue
        # The tables keep 表1's order; the header's own order is not kept by
        # every report's text (114 puts 租賃業 before 總計).
        named = set(_find_groups(header_text, [TOTAL, *groups_of]))
        groups = [group for group in [TOTAL, *groups_of] if group in named]
        if not groups:
            raise SurveyFileError(f"表{table}: a page whose groups are not found")
        width = len(groups) * len(metrics)
        rows = [(label, tokens) for label, tokens in rows if len(tokens) == width]
        if any(label for label, _ in rows):
            if not all(label for label, _ in rows):
                raise SurveyFileError(f"表{table}: a page with rows without names")
            names_before = [label for label, _ in rows]
        else:
            if len(rows) != len(names_before):
                raise SurveyFileError(
                    f"表{table}: {len(rows)} unnamed rows after {len(names_before)}"
                )
            rows = list(zip(names_before, (t for _, t in rows)))
        for index, group in enumerate(groups):
            if group not in by_group:
                by_group[group] = []
                order.append(group)
            for label, tokens in rows:
                cells = tokens[index * len(metrics) : (index + 1) * len(metrics)]
                by_group[group].append((label, [cell_value(t) for t in cells]))
    if not order:
        raise SurveyFileError(f"表{table}: no row read")
    occupations = [label for label, _ in by_group[order[0]]]
    for group in order[1:]:
        if [label for label, _ in by_group[group]] != occupations:
            raise SurveyFileError(f"表{table} {group}: other occupations than 總計's")
    labelled = [
        (name, [v for group in order for v in by_group[group][i][1]])
        for i, name in enumerate(occupations)
    ]
    return _finish(year, table, order, labelled)


def parse_pdf_table1(year: int, pages: list[list[str]]) -> Table1:
    rows = []
    for lines in pages:
        for line in lines:
            label, tokens = _split_line(line)
            if label in INDUSTRY_NAMES and len(tokens) == 8:
                values = [cell_value(t) for t in tokens]
                if any(v is None for v in values):
                    raise SurveyFileError(f"表1 {label}: a value that does not read")
                rows.append((label, _year_values(year, values)))
    if not rows:
        raise SurveyFileError("表1 has no industry row")
    return Table1(rows)


# The 大行業 of each two-digit 中類 (行業統計分類 第 8～11 次).
_DIVISIONS = (
    ("B", 5, 7),
    ("C", 8, 34),
    ("D", 35, 35),
    ("E", 36, 39),
    ("F", 41, 43),
    ("G", 45, 48),
    ("H", 49, 54),
    ("I", 55, 56),
    ("J", 58, 63),
    ("K", 64, 66),
    ("L", 67, 68),
    ("M", 69, 76),
    ("N", 77, 82),
    ("P", 85, 85),
    ("Q", 86, 88),
    ("R", 90, 93),
    ("S", 94, 96),
)


def letter_of(code: str) -> str:
    """The 大行業 of a group code (its first two digits)."""

    match = re.match(r"^(\d\d)", code)
    if match is None:
        raise SurveyFileError(f"the group code {code} has no 中類")
    division = int(match.group(1))
    for letter, low, high in _DIVISIONS:
        if low <= division <= high:
            return letter
    raise SurveyFileError(f"the group code {code} is in no 大行業")


def hierarchy(table1: Table1) -> dict[str, tuple[str, list[str]]]:
    """{大行業 letter: (its name, its groups in order)} from 表1's order: a
    大行業 name starts its letter, the names after it are its groups.  A group
    name of another 大行業 is that 大行業's own row (101～106 name Q
    醫療保健服務業, 107～108 醫療保健業: the whole of Q they cover)."""

    out: dict[str, tuple[str, list[str]]] = {}
    letter = None
    for name, _values in table1.rows:
        if name in AGGREGATES:
            letter = None
            continue
        large = LARGE_INDUSTRIES.get(name)
        if large is None and name in GROUP_CODES:
            own = letter_of(GROUP_CODES[name])
            if own != letter:
                large = own
        if large is not None and large != letter:
            if large in out:
                raise SurveyFileError(f"表1: the 大行業 {large} twice")
            letter = large
            out[letter] = (name, [])
            continue
        if letter is None:
            raise SurveyFileError(f"表1: {name} is under no 大行業")
        out[letter][1].append(name)
    return out


# --- the check against 表1 ----------------------------------------------------------

MAX_LISTED = 200


def check_against_table1(
    year: int, table1: Table1, tables: dict[int, ParsedTable]
) -> dict[str, object]:
    """Each group's 總計 row (99～110) and major-class rows against 表1's cells
    of the same industry: the employees, number and status alike.  A
    difference is listed, never corrected.  111 on, the tables have no 總計
    row: the sum of the major classes against 表1's 總計 is listed apart
    (``total_vs_majors``; a class 表1 does not show is not in the sum)."""

    tree = hierarchy(table1)
    cells = {name: values for name, values in table1.rows}
    mismatches: list[dict[str, object]] = []
    missing_groups: list[str] = []
    total_vs_majors: list[dict[str, object]] = []
    checked = 0
    for table, parsed in sorted(tables.items()):
        letter = TABLE_LETTERS[table]
        if letter not in tree:
            raise SurveyFileError(f"表1 has no 大行業 {letter} for 表{table}")
        large, groups = tree[letter]
        if parsed.groups != [TOTAL, *groups]:
            missing_groups.append(
                f"表{table}: {','.join(parsed.groups)} vs 表1 {','.join(groups)}"
            )
        for group in parsed.groups:
            name = large if group == TOTAL else group
            expected = cells.get(name)
            if expected is None:
                missing_groups.append(f"表{table}: {name} not in 表1")
                continue
            rows = [r for r in parsed.rows if r.group == group]
            majors = [r for r in rows if r.level == "major"]
            names = _major_names(year, [m.name for m in majors])
            pairs = list(zip([TOTAL, *names], expected))
            found = {
                canonical_major(r.name): r.values["employees"]
                for r in rows
                if r.level != "detail"
            }
            for occupation, want in pairs:
                if occupation == TOTAL and not has_total_row(year):
                    continue
                checked += 1
                # A row the file does not have (113 表10's 事務支援人員 is not in
                # the PDF's text) is listed as missing.
                got = found.get(occupation, (None, MISSING))
                if got != want:
                    mismatches.append(
                        {
                            "table": table,
                            "industry": name,
                            "occupation": occupation,
                            "value": got[0],
                            "status": got[1],
                            "table1": want[0],
                            "table1_status": want[1],
                        }
                    )
            if not has_total_row(year) and expected[0][0] is not None:
                summed = sum(m.values["employees"][0] or 0 for m in majors)
                if summed != expected[0][0]:
                    total_vs_majors.append(
                        {"table": table, "industry": name, "sum": summed,
                         "table1": expected[0][0]}
                    )
    return {
        "checked": checked,
        "mismatches": len(mismatches),
        "listed": mismatches[:MAX_LISTED],
        "group_differences": missing_groups,
        "total_vs_majors": len(total_vs_majors),
        "total_vs_majors_listed": total_vs_majors[:MAX_LISTED],
    }


def cell_counts(tables: dict[int, ParsedTable]) -> dict[str, int]:
    """有值／不詳／無: the value cells of every row by status (AC-2)."""

    counts = dict.fromkeys(STATUSES, 0)
    for parsed in tables.values():
        for row in parsed.rows:
            for _number, status in row.values.values():
                counts[status] += 1
    return counts
