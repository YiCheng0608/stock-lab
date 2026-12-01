"""臺灣50 and 中型100 changes from TIP technical notices (Issues #1149, #1177).

TIP's files are not in the repository (#1 decision 7235997024): every ``.doc``,
``.docx``, PDF and list page here is built by the test from short text written for
it, laid out as the notices are (#1149 decision 7236130467).  ``make_doc`` writes a
minimal OLE compound file with a Word 97 FIB, a compressed and a Unicode piece;
``make_pdf`` a PDF with a Type0 font, Identity-H and a ``ToUnicode`` CMap, cells
placed in columns; ``make_docx`` a zip with ``word/document.xml``.  They go through
the real ``olefile``, ``pypdf`` and ``zipfile``.
"""

from __future__ import annotations

import argparse
import html
import io
import struct
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IndexConstituentChange,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import sources
from worker import tip_notices as tn
from worker import valuation_backfill as vb

# 2026-11-06 11:00 Taipei: outside the quiet and the even hours.
NOON = datetime(2026, 11, 6, 3, 0)

# --- file builders (standard library only) ------------------------------------------

SECTOR = 512
END, FREE, FATSECT, NOSTREAM = 0xFFFFFFFE, 0xFFFFFFFF, 0xFFFFFFFD, 0xFFFFFFFF


def _dir_entry(
    name: str,
    kind: int,
    *,
    left=NOSTREAM,
    right=NOSTREAM,
    child=NOSTREAM,
    start=END,
    size=0,
) -> bytes:
    encoded = (name + "\0").encode("utf-16-le") if name else b""
    entry = bytearray(128)
    entry[: len(encoded)] = encoded
    struct.pack_into("<HBB", entry, 64, len(encoded), kind, 1)
    struct.pack_into("<III", entry, 68, left, right, child)
    struct.pack_into("<IQ", entry, 116, start, size)
    return bytes(entry)


def _ole(streams: list[tuple[str, bytes]]) -> bytes:
    """A version 3 compound file: FAT at sector 0, directory at 1, the streams after.

    Each stream is padded to at least 4096 bytes, so none is in the mini stream.
    """

    padded = [
        (n, d + b"\0" * (max(4096, -(-len(d) // SECTOR) * SECTOR) - len(d)))
        for n, d in streams
    ]
    fat = [FATSECT, END]
    starts = []
    for _name, data in padded:
        count = len(data) // SECTOR
        first = len(fat)
        starts.append(first)
        fat.extend(range(first + 1, first + count))
        fat.append(END)
    assert len(fat) <= SECTOR // 4
    fat += [FREE] * (SECTOR // 4 - len(fat))
    header = bytearray(SECTOR)
    header[:8] = tn.OLE_MAGIC
    struct.pack_into("<HHHHH", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", header, 40, 0, 1, 1, 0, 4096, END, 0, END, 0)
    difat = [0] + [FREE] * 108
    struct.pack_into("<109I", header, 76, *difat)
    # Root -> entry 1 (WordDocument); entry 2 (the table, a shorter name) is its left.
    directory = _dir_entry("Root Entry", 5, child=1)
    # The padded sizes: at least the 4096-byte cutoff, so not in the mini stream.
    directory += _dir_entry(
        padded[0][0], 2, left=2, start=starts[0], size=len(padded[0][1])
    )
    directory += _dir_entry(padded[1][0], 2, start=starts[1], size=len(padded[1][1]))
    directory += _dir_entry("", 0)
    body = struct.pack(f"<{SECTOR // 4}I", *fat) + directory
    return bytes(header) + body + b"".join(d for _n, d in padded)


def make_doc(
    pieces: list[tuple[str, bool]],
    *,
    table="1Table",
    prc=True,
    clx: bytes | None = None,
    encrypted=False,
) -> bytes:
    """A Word 97 ``.doc`` whose main text is the pieces: (text, compressed)."""

    text_at = 1024
    word = bytearray(text_at)
    flags = (0x0200 if table == "1Table" else 0) | (0x0100 if encrypted else 0)
    struct.pack_into("<HHH", word, 0, tn.WORD_IDENT, 0x00C1, 0)
    struct.pack_into("<H", word, 0x0A, flags)
    struct.pack_into("<H", word, 32, 14)  # csw, then 28 bytes of fibRgW
    struct.pack_into("<H", word, 62, 22)  # cslw, then 88 bytes of fibRgLw
    struct.pack_into("<H", word, 152, 93)  # cbRgFcLcb, then 93 pairs
    cps, pcds, total = [0], [], 0
    content = bytearray()
    for text, compressed in pieces:
        offset = text_at + len(content)
        if compressed:
            content += text.encode("cp1252")
            fc = (offset * 2) | 0x40000000
        else:
            content += text.encode("utf-16-le")
            fc = offset
        total += len(text)
        cps.append(total)
        pcds.append(struct.pack("<HIH", 0, fc, 0))
    struct.pack_into("<i", word, 64 + 3 * 4, total)  # ccpText
    plc = struct.pack(f"<{len(cps)}I", *cps) + b"".join(pcds)
    if clx is None:
        clx = (
            (b"\x01\x02\x00\x00\x00" if prc else b"")
            + b"\x02"
            + struct.pack("<I", len(plc))
            + plc
        )
    table_stream = b"\0" * 16 + clx
    struct.pack_into("<II", word, 154 + tn.FC_CLX_PAIR * 8, 16, len(clx))
    word += content
    return _ole([("WordDocument", bytes(word)), (table, table_stream)])


def make_pdf(rows: list[list[tuple[float, str]]]) -> bytes:
    """A one-page PDF: each row a line of (x, text) cells, from the top down."""

    chars = sorted({c for row in rows for _x, t in row for c in t})
    cid = {c: i + 1 for i, c in enumerate(chars)}
    lines = []
    y = 800
    for row in rows:
        for x, text in row:
            hexed = "".join(f"{cid[c]:04X}" for c in text)
            lines.append(f"BT /F1 10 Tf 1 0 0 1 {x} {y} Tm <{hexed}> Tj ET")
        y -= 14
    stream = "\n".join(lines).encode("ascii")
    bfchar = "\n".join(f"<{cid[c]:04X}> <{ord(c):04X}>" for c in chars)
    cmap = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def /CMapType 2 def\n"
        "1 begincodespacerange <0000> <FFFF> endcodespacerange\n"
        f"{len(chars)} beginbfchar\n{bfchar}\nendbfchar\n"
        "endcmap CMapName currentdict /CMap defineresource pop end end"
    ).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Test-Ming /Encoding /Identity-H "
        b"/DescendantFonts [6 0 R] /ToUnicode 7 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Test-Ming "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
        b"/FontDescriptor 8 0 R /DW 1000 >>",
        b"<< /Length %d >>\nstream\n" % len(cmap) + cmap + b"\nendstream",
        b"<< /Type /FontDescriptor /FontName /Test-Ming /Flags 4 "
        b"/FontBBox [0 0 1000 1000] /ItalicAngle 0 /Ascent 880 /Descent -120 "
        b"/CapHeight 700 /StemV 80 >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(body: str) -> bytes:
    """A ``.docx``: ``body`` is the XML inside ``<w:body>``."""

    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'
    )
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", document)
    return out.getvalue()


def docx_paragraphs(text: str) -> str:
    """A ``<w:p>`` a line, its text in two runs."""

    out = []
    for line in text.split("\n"):
        half = len(line) // 2
        runs = "".join(
            f'<w:r><w:t xml:space="preserve">{html.escape(part)}</w:t></w:r>'
            for part in (line[:half], line[half:])
        )
        out.append(f"<w:p>{runs}</w:p>")
    return "".join(out)


def make_list(rows: list[tuple[str, str, str, str | None]]) -> bytes:
    """A list page: the desktop table and a mobile one, as the site's."""

    cells = ""
    for day, title, category, doc_id in rows:
        link = (
            ""
            if doc_id is None
            else f'<a href="{tn.FILE_URL.format(id=doc_id)}" data-v-1><img></a>'
        )
        cells += (
            f"<tr data-v-1><td data-v-1>{day}</td> <td data-v-1>{title}</td> "
            f"<td data-v-1>{category}</td> <td data-v-1>{link}</td></tr>"
        )
    page = (
        '<!doctype html><html><body><div><table class="d-none d-lg-table" data-v-1>'
        '<thead data-v-1><tr data-v-1><th width="180" data-v-1>檔案日期</th> '
        "<th data-v-1>檔案名稱</th> <th data-v-1>檔案類別</th> <th data-v-1>連結</th>"
        f"</tr></thead> <tbody data-v-1>{cells}</tbody></table>"
        '<table class="d-lg-none border-top-black table-mobile"><tbody><tr>'
        "<th>檔案日期</th> <td>2018/01/01</td></tr></tbody></table></div>"
        "<script>window.__NUXT__=(function(a){return {}})(1)</script></body></html>"
    )
    return page.encode("utf-8")


# --- notice texts written for the tests -------------------------------------------------

# ROC dates, code first, 係數 free floats, 無, a third index after the two.
ROC_REVIEW = """技術通知
臺灣指數系列成分股審核

97 年 7月 10 日公布臺灣50指數、臺灣中型100指數及臺灣高股息指數審核結果。相關變動將自97年7月18日（星期五）交易結束後生效（亦即自97年7月21日（星期一）起生效）。
臺灣50指數
成分股納入：
        無
成分股刪除：
        無
成分股候補名單：
        1101 甲泥    ，公眾流通量係數為75%
2603 乙運    ，公眾流通量係數為50%
臺灣中型100指數
成分股納入：
        2201 丙車，公眾流通量係數為100%
\t9940 丁屋，公眾流通量係數為50%
成分股刪除：
        2301 戊電
        3019 己光
臺灣高股息指數
成分股納入：
        9999 庚股，公眾流通量係數為30%
成分股刪除：
        2395 辛華
"""

# Western dates, name first, long free floats, numbered headings, a holiday.
WESTERN_REVIEW = """技術通知
臺灣指數系列及臺灣高股息指數成分股審核
 2018年6月1日
公布下列有關臺灣50指數、臺灣中型100指數、臺灣資訊科
技指數審核結果。相關變動將自2018年6月15日（星期五）交易結束後生效（亦即自2018年6月18日（星期一）起生效）。
註：2018年6月18日休市一日。

一、 臺灣50指數
 (一) 成分股納入：
 壬科 2492 公眾流通量為100.000000000000%
 (二) 成分股刪除：
 癸電 2324
 (三) 成分股候補名單：
 子銀-KY  6541 公眾流通量為33.449629575852%
二、 臺灣中型100指數
 （一） 成分股納入：
 癸電 2324 公眾流通量為93.230000000000%
 丑鋼 2027 公眾流通量為91.000000000000%
 （二） 成分股刪除：
 壬科 2492
 寅伸 4915
三、 臺灣資訊科技指數
 （一） 成分股納入：
 無
六、 公眾流通量調整
 無
"""


def entries(parsed, index, action):
    return [
        (e.symbol, e.name, e.free_float_pct) for e in parsed.sections[index][action]
    ]


# --- parsing ------------------------------------------------------------------------------


def test_a_roc_review_with_code_first_and_none():
    parsed = tn.parse_notice(ROC_REVIEW, "periodic", date(2008, 7, 10))
    assert parsed.announced == date(2008, 7, 10)
    assert parsed.effective == date(2008, 7, 21)
    assert set(parsed.sections) == {"TW50", "TWMC100"}
    assert entries(parsed, "TW50", "add") == [] == entries(parsed, "TW50", "delete")
    assert entries(parsed, "TW50", "reserve") == [
        ("1101", "甲泥", 75.0),
        ("2603", "乙運", 50.0),
    ]
    assert entries(parsed, "TWMC100", "add") == [
        ("2201", "丙車", 100.0),
        ("9940", "丁屋", 50.0),
    ]
    assert entries(parsed, "TWMC100", "delete") == [
        ("2301", "戊電", None),
        ("3019", "己光", None),
    ]


def test_a_western_review_with_name_first_and_a_holiday_effective_date():
    parsed = tn.parse_notice(WESTERN_REVIEW, "periodic", date(2018, 6, 1))
    assert parsed.announced == date(2018, 6, 1)
    # 2018-06-18 is a holiday: kept as written.
    assert parsed.effective == date(2018, 6, 18)
    assert entries(parsed, "TW50", "add") == [("2492", "壬科", 100.0)]
    assert entries(parsed, "TW50", "delete") == [("2324", "癸電", None)]
    assert entries(parsed, "TW50", "reserve") == [("6541", "子銀-KY", 33.449629575852)]
    assert [e[0] for e in entries(parsed, "TWMC100", "add")] == ["2324", "2027"]


def test_a_review_with_one_more_addition_than_deletion_fails_whole():
    text = WESTERN_REVIEW.replace(" 寅伸 4915\n", "")
    with pytest.raises(tn.NoticeError, match="TWMC100: 2 additions but 1 deletions"):
        tn.parse_notice(text, "periodic", date(2018, 6, 1))


def test_a_review_missing_a_named_section_fails():
    text = WESTERN_REVIEW.replace("二、 臺灣中型100指數", "二、 臺灣其他指數")
    with pytest.raises(tn.NoticeError, match="no section of"):
        tn.parse_notice(text, "periodic", date(2018, 6, 1))


def test_a_tw50_only_review_needs_only_that_section():
    text = ROC_REVIEW.replace("臺灣中型100指數及", "").replace(
        "臺灣中型100指數\n", "臺灣發達指數\n"
    )
    parsed = tn.parse_notice(text, "periodic", date(2008, 7, 10))
    assert set(parsed.sections) == {"TW50"}


@pytest.mark.parametrize(
    "old, new, error",
    [
        (" 癸電 2324\n (三)", " 癸電 2324 甲\n (三)", "unreadable line"),
        (" 癸電 2324\n (三)", " 癸電\n (三)", "unreadable line"),
        (" 寅伸 4915\n", " 壬科 2492\n", "a code twice"),
        ("亦即自2018年6月18日", "亦即自2018年6月31日", "unreadable date"),
        ("亦即自2018年6月18日（星期一）起生效", "生效", "without an effective date"),
        (" 無\n六、", " 無\n 卯股 1234\n六、", None),
        ("(一) 成分股納入：", "(一) 成分股納入：\n 無", "after"),
    ],
)
def test_lines_and_dates_that_do_not_read_fail_the_notice(old, new, error):
    text = WESTERN_REVIEW.replace(old, new)
    assert text != WESTERN_REVIEW
    if error is None:
        # Under 臺灣資訊科技指數: not read, not checked.
        tn.parse_notice(text, "periodic", date(2018, 6, 1))
        return
    with pytest.raises(tn.NoticeError, match=error):
        tn.parse_notice(text, "periodic", date(2018, 6, 1))


def test_an_announcement_far_from_the_site_date_fails():
    with pytest.raises(tn.NoticeError, match="but listed"):
        tn.parse_notice(WESTERN_REVIEW, "periodic", date(2018, 6, 20))
    # A day later on the site, as 3 of the 7 #1130 samples.
    assert tn.parse_notice(WESTERN_REVIEW, "periodic", date(2018, 6, 2)).announced == (
        date(2018, 6, 1)
    )


SHARES_NOTICE = """技術通知
臺灣指數系列成分股甲公司股數變動
2019年3月4日
甲公司發行股數自 1,000 股變更為 1,200 股，自2019年3月11日起生效。
"""
PROSE_NOTICE = """技術通知
2019年3月4日
乙公司終止上市，將自臺灣中型100指數中刪除，由候補名單第一順位遞補。
"""
DEFERRED_NOTICE = """技術通知
臺灣指數系列成分股變動：丙公司納入成分股延期
2024年5月2日
因停止買賣，丙公司納入延期，另行公告。
臺灣中型100指數
成分股納入：
 丙公司 6789
成分股刪除：
 無
"""


def test_an_ad_hoc_notice_without_the_indexes_is_read_without_rows():
    parsed = tn.parse_notice(SHARES_NOTICE, "ad_hoc", date(2019, 3, 4))
    assert parsed.sections == {} and parsed.effective == date(2019, 3, 11)


def test_an_ad_hoc_change_in_prose_is_left_for_manual_reading():
    with pytest.raises(tn.NoticeError, match="manual reading"):
        tn.parse_notice(PROSE_NOTICE, "ad_hoc", date(2019, 3, 4))


def test_a_deferral_has_no_effective_date_and_no_count_check():
    parsed = tn.parse_notice(DEFERRED_NOTICE, "ad_hoc", date(2024, 5, 2))
    assert parsed.deferred and parsed.effective is None
    assert entries(parsed, "TWMC100", "add") == [("6789", "丙公司", None)]
    assert entries(parsed, "TWMC100", "delete") == []


def test_an_ad_hoc_change_must_balance_unless_deferred():
    text = DEFERRED_NOTICE.replace("延期", "").replace("納入成分股", "納入")
    with pytest.raises(tn.NoticeError, match="1 additions but 0 deletions"):
        tn.parse_notice(text, "ad_hoc", date(2024, 5, 2))


def test_full_width_digits_and_percent_read_as_ascii():
    text = WESTERN_REVIEW.replace(
        "壬科 2492 公眾流通量為100.000000000000%", "壬科 ２４９２ 公眾流通量為１００％"
    )
    parsed = tn.parse_notice(text, "periodic", date(2018, 6, 1))
    assert entries(parsed, "TW50", "add") == [("2492", "壬科", 100.0)]


@pytest.mark.parametrize(
    "written", ["公眾流通量係數：75%", "流通量為75%", "公眾流通量為 七成"]
)
def test_a_free_float_written_another_way_fails_instead_of_null(written):
    text = WESTERN_REVIEW.replace("公眾流通量為100.000000000000%", written)
    with pytest.raises(tn.NoticeError, match="unreadable"):
        tn.parse_notice(text, "periodic", date(2018, 6, 1))


def test_a_part_heading_without_a_colon_keeps_the_code_on_its_line():
    text = ROC_REVIEW.replace(
        "成分股候補名單：\n        1101 甲泥", "成分股候補名單 1101 甲泥"
    )
    parsed = tn.parse_notice(text, "periodic", date(2008, 7, 10))
    assert [e[0] for e in entries(parsed, "TW50", "reserve")] == ["1101", "2603"]


def test_an_ad_hoc_section_without_any_part_is_left_for_manual_reading():
    text = """技術通知
2019年3月4日
甲公司股數變動，自2019年3月11日起生效。
一、臺灣中型100指數
二、臺灣高股息指數
"""
    with pytest.raises(tn.NoticeError, match="no part: left for manual reading"):
        tn.parse_notice(text, "ad_hoc", date(2019, 3, 4))


def test_a_letter_after_the_code_belongs_to_the_name_when_letters_follow():
    text = WESTERN_REVIEW.replace("子銀-KY  6541", "6541TPK-KY")
    parsed = tn.parse_notice(text, "periodic", date(2018, 6, 1))
    assert entries(parsed, "TW50", "reserve") == [("6541", "TPK-KY", 33.449629575852)]
    text = WESTERN_REVIEW.replace("子銀-KY  6541", "2881A 甲金特")
    parsed = tn.parse_notice(text, "periodic", date(2018, 6, 1))
    assert entries(parsed, "TW50", "reserve")[0][:2] == ("2881A", "甲金特")


# --- layouts of #1177 ----------------------------------------------------------------------

# 2003-2004: 臺灣50 only, its parts without a heading, the 排名 field, the reasons
# of a part, the sentence before the reserve list, then the free float changes.
OLD_TW50_REVIEW = """2003.01.09 臺灣50指數成分股審核
臺灣50指數成分股審核
92年 1 月 9 日
臺灣50指數委員會公布下列有關臺灣50指數成分股季度審核後之變動。變動將自92年1月17日（星期五）交易結束後生效（亦即自92年1月20日（星期一）起生效）。

成分股納入
1111甲運，排名34，公眾流通量係數為30﹪

成分股刪除
2222乙電，排名135-136間（流動性檢驗不符），公眾流通量係數為75﹪
納入及刪除理由：依91年12月31日資料，甲運排名上升因而納入。

臺灣證券交易所臺灣50指數成分股候補名單：

若有指數成分股在下次季度審核前之期間被刪除，將以下列候補名單遞補，候補名單自即日起生效。

3333丙泥，公眾流通量係數為50﹪
4444丁塑，公眾流通量係數為100﹪

公眾流通量係數變動：
5555戊鋼，公眾流通量係數由50﹪調升為75﹪。
"""

# 2005-2007: the first paragraph names only the whole series; a section of one
# line that nothing changed.
SERIES_REVIEW = """臺灣指數系列成分股審核
94年01月13日
臺灣指數系列（以下簡稱「臺灣指數系列」）諮詢委員會公布下列有關臺灣指數系列季度審核後之變動。變動將自94年1月21日（星期五）交易結束後生效（亦即自94年1月24日（星期一）起生效）。

一、 臺灣50指數
（一） 成分股納入：
　　　1111甲運，排名38，公眾流通量係數為75%
（二） 成分股刪除：
　　　2222乙電，排名59，公眾流通量係數為40%
二、 臺灣中型100指數
（一） 成分股納入：
　　　2222乙電，排名59，公眾流通量係數為40%
（二） 成分股刪除：
　　　1111甲運，排名38，公眾流通量係數為75%
臺灣資訊科技指數：指數成分股並無變動。
"""


def test_an_old_tw50_review_reads_its_parts_without_a_heading():
    parsed = tn.parse_notice(OLD_TW50_REVIEW, "periodic", date(2003, 1, 9))
    assert (parsed.announced, parsed.effective) == (date(2003, 1, 9), date(2003, 1, 20))
    assert set(parsed.sections) == {"TW50"}
    assert entries(parsed, "TW50", "add") == [("1111", "甲運", 30.0)]
    assert entries(parsed, "TW50", "delete") == [("2222", "乙電", 75.0)]
    assert entries(parsed, "TW50", "reserve") == [
        ("3333", "丙泥", 50.0),
        ("4444", "丁塑", 100.0),
    ]
    none = OLD_TW50_REVIEW.replace(
        "1111甲運，排名34，公眾流通量係數為30﹪", "無。"
    ).replace("2222乙電，排名135-136間（流動性檢驗不符），公眾流通量係數為75﹪", "無。")
    parsed = tn.parse_notice(none, "periodic", date(2003, 1, 9))
    assert entries(parsed, "TW50", "add") == [] == entries(parsed, "TW50", "delete")


@pytest.mark.parametrize(
    "old, new, error",
    [
        # 中型100 named: not the old layout, its parts are under no heading.
        (
            "臺灣50指數成分股候補名單：",
            "臺灣中型100指數成分股候補名單：",
            "no section of",
        ),
        # A rank written another way is never left in the name.
        ("排名34", "排名第34名", "unreadable line"),
        # Any other line of a part still fails.
        ("納入及刪除理由：", "理由：", "unreadable line"),
    ],
)
def test_an_old_tw50_review_fails_on_what_it_does_not_know(old, new, error):
    text = OLD_TW50_REVIEW.replace(old, new)
    assert text != OLD_TW50_REVIEW
    with pytest.raises(tn.NoticeError, match=error):
        tn.parse_notice(text, "periodic", date(2003, 1, 9))


def test_a_part_naming_the_other_index_fails():
    text = ROC_REVIEW.replace("成分股候補名單：", "臺灣中型100指數成分股候補名單：", 1)
    with pytest.raises(tn.NoticeError, match="候補名單 under TW50"):
        tn.parse_notice(text, "periodic", date(2008, 7, 10))


def test_a_review_of_the_whole_series_needs_both_sections():
    parsed = tn.parse_notice(SERIES_REVIEW, "periodic", date(2005, 1, 13))
    assert parsed.effective == date(2005, 1, 24)
    assert entries(parsed, "TW50", "add") == [("1111", "甲運", 75.0)]
    assert entries(parsed, "TWMC100", "delete") == [("1111", "甲運", 75.0)]
    text = SERIES_REVIEW.replace("二、 臺灣中型100指數", "二、 臺灣其他指數")
    with pytest.raises(tn.NoticeError, match=r"no section of \['TWMC100'\]"):
        tn.parse_notice(text, "periodic", date(2005, 1, 13))


def test_a_section_of_one_line_has_no_addition_and_no_deletion():
    text = SERIES_REVIEW.replace(
        "一、 臺灣50指數\n（一） 成分股納入：\n　　　1111甲運，排名38，公眾流通量係數為75%\n"
        "（二） 成分股刪除：\n　　　2222乙電，排名59，公眾流通量係數為40%\n",
        "臺灣50指數：指數成分股並無變動。\n",
    )
    parsed = tn.parse_notice(text, "periodic", date(2005, 1, 13))
    assert entries(parsed, "TW50", "add") == [] == entries(parsed, "TW50", "delete")
    after = text.replace(
        "指數成分股並無變動。\n", "指數成分股並無變動。\n1234甲運\n", 1
    )
    with pytest.raises(tn.NoticeError, match="a line before any part"):
        tn.parse_notice(after, "periodic", date(2005, 1, 13))


def test_a_list_of_names_and_codes_in_a_part_is_left_for_manual_reading():
    # 80: the reserve list written again as 名稱（代號）、… inside the deletions.
    text = ROC_REVIEW.replace(
        "        3019 己光\n", "        3019 己光\n甲泥（1101）、乙運（2603）\n"
    )
    with pytest.raises(tn.NoticeError, match="unreadable line"):
        tn.parse_notice(text, "periodic", date(2008, 7, 10))


def test_a_review_that_takes_effect_without_yiji():
    text = WESTERN_REVIEW.replace(
        "將自2018年6月15日（星期五）交易結束後生效（亦即自2018年6月18日（星期一）起生效）",
        "將自2018年6月18日（星期一）起生效。候補名單自6月4日起生效",
    )
    assert text != WESTERN_REVIEW
    assert tn.parse_notice(text, "periodic", date(2018, 6, 1)).effective == date(
        2018, 6, 18
    )
    # Only the reserve list's date: still no effective date.
    only = WESTERN_REVIEW.replace(
        "相關變動將自2018年6月15日（星期五）交易結束後生效（亦即自2018年6月18日（星期一）起生效）",
        "候補名單自2018年6月4日起生效",
    )
    with pytest.raises(tn.NoticeError, match="without an effective date"):
        tn.parse_notice(only, "periodic", date(2018, 6, 1))


# A PDF whose reserve list has a page number in it and whose tables are split in
# columns: names, then codes, then free floats, each on a line of its own.
PDF_COLUMN_ROWS = [
    [(72, "技術通知")],
    [(72, "2017年3月3日")],
    [(72, "公布臺灣50指數、臺灣中型100指數審核結果，亦即自2017年3月20日起生效。")],
    [(72, "臺灣50指數")],
    [(80, "成分股納入：")],
    [(80, "無")],
    [(80, "成分股刪除：")],
    [(80, "無")],
    [(80, "成分股候補名單：")],
    [(80, "甲鐵")],
    [(80, "1111")],
    [(80, "公眾流通量為37%")],
    [(300, "1")],
    [(80, "乙豐")],
    [(80, "2222")],
    [(80, "公眾流通量為47%")],
    [(72, "臺灣中型100指數")],
    [(80, "成分股納入：")],
    [(80, "丙科")],
    [(80, "丁成")],
    [(80, "3333")],
    [(80, "4444")],
    [(80, "公眾流通量為6%")],
    [(80, "公眾流通量為77%")],
    [(80, "成分股刪除：")],
    [(80, "戊銀")],
    [(80, "5555")],
    [(80, "己華")],
    [(80, "6666")],
]


def test_a_pdf_with_a_page_number_and_columns_of_names_codes_and_floats():
    fmt, text = tn.file_text(make_pdf(PDF_COLUMN_ROWS))
    assert fmt == "pdf"
    parsed = tn.parse_notice(text, "periodic", date(2017, 3, 3))
    assert entries(parsed, "TW50", "reserve") == [
        ("1111", "甲鐵", 37.0),
        ("2222", "乙豐", 47.0),
    ]
    assert entries(parsed, "TWMC100", "add") == [
        ("3333", "丙科", 6.0),
        ("4444", "丁成", 77.0),
    ]
    assert entries(parsed, "TWMC100", "delete") == [
        ("5555", "戊銀", None),
        ("6666", "己華", None),
    ]


@pytest.mark.parametrize(
    "drop",
    [
        [(80, "6666")],  # two names, one code
        [(80, "公眾流通量為77%")],  # two codes, one free float
        [(300, "1")],  # a page number that is not the next page's
    ],
)
def test_columns_that_do_not_line_up_fail(drop):
    rows = [row for row in PDF_COLUMN_ROWS if row != drop]
    if drop == [(300, "1")]:
        rows.insert(rows.index([(80, "乙豐")]), [(300, "2")])
    with pytest.raises(tn.NoticeError, match="unreadable line"):
        tn.parse_notice(tn.file_text(make_pdf(rows))[1], "periodic", date(2017, 3, 3))


# An ad hoc notice of a .doc: 指數, 變動, 生效日 each a line, a row a line each for its
# index, its sentences and its date.
TABLE_NOTICE = """技術通知
臺灣指數系列成分股變動-甲公司被收購
99年 6 月 10 日
茲因甲公司被收購，FTSE和臺灣證券交易所公布以下有關臺灣指數系列成分股之變動：
指數
變動
生效日
臺灣50指數
乙公司（股票代號：2222）仍維持指數
成分股，總發行股數增為1,000股，
公眾流通量係數維持不變為49%。
99年6月15日
臺灣中型100指數
甲公司（股票代號：1111）將自指數成分股中刪除。
丙公司（股票代號：3333）將被納入指數成分股，總發行股數為2,000股，公眾流通量係數為75%。
99年6月15日
臺灣資訊科技指數
甲公司將自指數成分股中刪除。
99年6月15日
註：甲公司之最後交易日期為99年6月14日。
"""


def test_an_ad_hoc_table_reads_the_sentences_of_its_rows():
    parsed = tn.parse_notice(TABLE_NOTICE, "ad_hoc", date(2010, 6, 10))
    assert parsed.effective == date(2010, 6, 15) and not parsed.deferred
    assert entries(parsed, "TWMC100", "add") == [("3333", "丙公司", 75.0)]
    assert entries(parsed, "TWMC100", "delete") == [("1111", "甲公司", None)]
    # 仍維持: no row.
    assert entries(parsed, "TW50", "add") == [] == entries(parsed, "TW50", "delete")


def test_an_ad_hoc_table_of_share_counts_only_has_no_rows():
    # The same index in two rows, a company each (169).
    text = """技術通知
臺灣指數系列成分股股數變動
94年6月16日
因成分股甲公司和乙公司完成現金增資，FTSE和臺灣證券交易所公布以下變動：
指數
變動
生效日
臺灣中型100指數
甲公司（股票代號1111）仍維持為指數成分股，總發行股數增加為2,000股。
94年6月24日
臺灣中型100指數
乙公司（股票代號2222）仍維持為指數成分股，公眾流通量係數調高為75﹪。
94年6月24日
"""
    parsed = tn.parse_notice(text, "ad_hoc", date(2005, 6, 16))
    assert parsed.sections == {}


@pytest.mark.parametrize(
    "old, new, error",
    [
        # A name with no code anywhere in the table.
        ("甲公司（股票代號：1111）將自", "丁公司將自", "without a code"),
        (
            "甲公司（股票代號：1111）將自指數成分股中刪除",
            "甲公司（股票代號：1111）刪除該指數成分股",
            "unreadable change",
        ),
        (
            "丙公司（股票代號：3333）將被納入",
            "丙公司（股票代號：3333）研議納入",
            "unreadable change",
        ),
        # A deletion without its addition (541): the count check stays.
        (
            "丙公司（股票代號：3333）將被納入指數成分股",
            "丙公司（股票代號：3333）仍維持指數成分股",
            "0 additions but 1",
        ),
        (
            "臺灣中型100指數\n甲公司",
            "臺灣中型100指數\n甲公司（股票代號：1111）將自指數成分股中刪除。\n甲公司",
            "a code twice",
        ),
        ("公眾流通量係數為75%", "公眾流通量七成", "unreadable free float"),
        ("99年6月15日\n註", "99年6月16日\n註", None),
        ("99年6月15日\n臺灣中型", "99年6月16日\n臺灣中型", "take effect on"),
        ("被收購，FTSE", "被收購，自99年6月16日起生效，FTSE", "in the text but"),
        ("臺灣資訊科技指數\n甲公司將自指數成分股中刪除。\n99年6月15日\n", "", None),
        # #1177 review 7319900485: a row of the two indexes is never dropped nor
        # read as another's.
        (
            "生效日\n臺灣50指數",
            "生效日\n臺灣指數系列\n臺灣50指數",
            "a table without rows",
        ),
        ("臺灣50指數\n乙公司", "臺灣50指數及臺灣中型100指數\n乙公司", "table row name"),
        # Not a row's name: the table ends, and its change is outside a row.
        ("臺灣中型100指數\n甲公司", "臺灣中型100指數(註)\n甲公司", "outside its table"),
        # A date that does not read: the next row's name is not its sentence.
        ("99年6月15日\n臺灣中型", "99年6月15日起\n臺灣中型", "no date before"),
        ("甲公司（股票代號：1111）將自", "99年甲公司（股票代號：1111）將自", "name"),
        # A change outside the rows of the two indexes.
        ("註：甲公司之最後", "註：臺灣50指數另將刪除丁公司。甲公司之最後", "outside"),
        ("甲公司被收購，FTSE", "甲公司被收購並自臺灣50指數刪除，FTSE", "outside"),
        ("甲公司將自指數成分股中刪除。\n99", "臺灣50指數另刪除丁公司。\n99", "outside"),
        # A sentence of the two indexes' rows that is neither a change nor kept.
        (
            "仍維持指數\n成分股，總發行股數增為1,000股，\n公眾流通量係數維持不變為49%",
            "將自指數成分股移除",
            "unreadable sentence",
        ),
        ("公眾流通量係數為75%", "公眾流通量係數為7.5.%", "unreadable free float"),
        ("將被納入指數成分股", "仍將納入指數成分股", "unreadable change"),
        ("公眾流通量係數為75%", "並將刪除丁公司", "unreadable change"),
    ],
)
def test_an_ad_hoc_table_fails_on_a_sentence_it_does_not_know(old, new, error):
    text = TABLE_NOTICE.replace(old, new)
    assert text != TABLE_NOTICE
    if error is None:
        # Another index's date is not checked; the table may end at its last row.
        tn.parse_notice(text, "ad_hoc", date(2010, 6, 10))
        return
    with pytest.raises(tn.NoticeError, match=error):
        tn.parse_notice(text, "ad_hoc", date(2010, 6, 10))


# An ad hoc notice of a PDF: one header line, each row's index, first line and date
# on a line, the sentences going on below; a name written with its code in
# another row (240); another index's row whose date does not read (1280).
PDF_TABLE_ROWS = [
    [(72, "技術通知")],
    [(72, "2018年4月13日")],
    [(72, "公布以下有關臺灣指數系列受影響指數及生效日期：")],
    [(80, "指數"), (250, "變動"), (400, "生效日")],
    [(72, "臺灣50指數"), (150, "甲公司(股票代"), (400, "2018年4月18日")],
    [(150, "號：1111)將自指數成分股中刪除。")],
    [(150, "乙公司(股票代號：2222)將納入")],
    [(150, "指數成分股，公眾流通量係數為92.33%。")],
    [
        (72, "臺灣中型100指數"),
        (150, "乙公司將自指數成分股中刪除。"),
        (400, "2018年4月18日"),
    ],
    [(150, "丙公司(股票代號：3333)將納入指數成分股，")],
    [(150, "公眾流通量係數為78%。")],
    [(72, "臺灣高股息指數"), (150, "甲公司權重調整"), (400, "2018年4月18、19日")],
    [(72, "附註：甲公司最後交易日為2018年4月17日。")],
]


def test_an_ad_hoc_pdf_table_reads_rows_over_lines():
    parsed = tn.parse_notice(
        tn.file_text(make_pdf(PDF_TABLE_ROWS))[1], "ad_hoc", date(2018, 4, 13)
    )
    assert parsed.effective == date(2018, 4, 18)
    assert entries(parsed, "TW50", "add") == [("2222", "乙公司", 92.33)]
    assert entries(parsed, "TW50", "delete") == [("1111", "甲公司", None)]
    assert entries(parsed, "TWMC100", "add") == [("3333", "丙公司", 78.0)]
    assert entries(parsed, "TWMC100", "delete") == [("2222", "乙公司", None)]


@pytest.mark.parametrize(
    "old, new, error",
    [
        # A name the table writes without any code (1173).
        (
            (150, "乙公司將自指數成分股中刪除。"),
            (150, "丁公司刪除該指數成分股。"),
            "without a code",
        ),
        # A row of 臺灣50 or 中型100 whose date does not read.
        ((400, "2018年4月18日"), (400, "2018年4月18、19日"), "has no date"),
        # The index broken over two lines (review 7319900485).
        ((72, "臺灣中型100指數"), (72, "臺灣中型100"), "unreadable table row"),
    ],
)
def test_an_ad_hoc_pdf_table_fails_on_what_it_does_not_know(old, new, error):
    rows = [[new if cell == old else cell for cell in row] for row in PDF_TABLE_ROWS]
    assert rows != PDF_TABLE_ROWS
    with pytest.raises(tn.NoticeError, match=error):
        tn.parse_notice(tn.file_text(make_pdf(rows))[1], "ad_hoc", date(2018, 4, 13))


def test_a_pdf_row_of_an_unknown_index_is_a_row_of_its_own():
    # 就業99 is no index read here; its date does not read: still not 中型100's.
    rows = PDF_TABLE_ROWS[:-1] + [
        [
            (72, "臺灣就業99指數"),
            (150, "丁公司(股票代號：4444)將自指數成分股中刪除。"),
            (400, "2018年4月18、19日"),
        ],
        PDF_TABLE_ROWS[-1],
    ]
    parsed = tn.parse_notice(
        tn.file_text(make_pdf(rows))[1], "ad_hoc", date(2018, 4, 13)
    )
    assert entries(parsed, "TWMC100", "delete") == [("2222", "乙公司", None)]


def test_same_as_above_is_no_proof_that_nothing_changed():
    # Review 7320660412: 「同上」 after a row with an addition is the same addition.
    text = """技術通知
臺灣指數系列成分股變動-丙公司納入
99年 6 月 10 日
公布以下有關臺灣指數系列成分股之變動：
指數
變動
生效日
臺灣資訊科技指數
丙公司（股票代號：3333）將納入指數成分股，公眾流通量係數為75%。
99年6月15日
臺灣50指數
丙公司（股票代號：3333）同上。
99年6月15日
"""
    with pytest.raises(tn.NoticeError, match="unreadable sentence"):
        tn.parse_notice(text, "ad_hoc", date(2010, 6, 10))
    for kept in ("如上", "詳細內容如上"):
        with pytest.raises(tn.NoticeError, match="unreadable sentence"):
            tn.parse_notice(text.replace("同上", kept), "ad_hoc", date(2010, 6, 10))
    kept = text.replace("同上", "仍維持為指數成分股，詳細內容同上")
    assert tn.parse_notice(kept, "ad_hoc", date(2010, 6, 10)).sections == {}


MERGER_NOTICE = """技術通知
臺灣指數系列成分股變動-甲公司合併乙公司
2025年7月9日
甲公司合併乙公司，公布以下有關臺灣指數系列之受影響指數及生效日期：
指數 生效日
臺灣50指數 2025年7月14日
臺灣中型100指數 2025年7月14日
"""


def test_a_merger_of_the_two_indexes_without_a_change_read_fails():
    # 1085, 1113: no 變動 column, the companies only named; no row would be
    # written for what may be a deletion.
    with pytest.raises(tn.NoticeError, match="merger"):
        tn.parse_notice(MERGER_NOTICE, "ad_hoc", date(2025, 7, 9))
    other = MERGER_NOTICE.replace("臺灣50指數", "臺灣發達指數").replace(
        "臺灣中型100指數", "臺灣高股息指數"
    )
    assert tn.parse_notice(other, "ad_hoc", date(2025, 7, 9)).sections == {}


def test_tw50_written_in_latin_letters_counts_as_the_index():
    # 90: 「…將被納入TW50指數中」 in prose: left for manual reading.
    text = SHARES_NOTICE.replace(
        "甲公司發行股數", "丙公司將被納入TW50指數中，甲公司發行股數"
    )
    with pytest.raises(tn.NoticeError, match="not in a known layout"):
        tn.parse_notice(text, "ad_hoc", date(2019, 3, 4))


# --- titles and the list ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "title, category, kind",
    [
        (
            "臺灣證券交易所與富時國際有限公司合編之臺灣指數系列成分股審核",
            "定審結果",
            "periodic",
        ),
        # Filed as 其他 (2017-12-02, 2018-03-02): still a review.
        (
            "臺灣證券交易所與富時國際有限公司合編之臺灣指數系列成分股審核",
            "其他",
            "periodic",
        ),
        ("臺灣50指數成分股審核", "定審結果", "periodic"),
        ("臺灣指數系列及臺灣高股息指數定期審核", "定審結果", "periodic"),
        ("臺灣指數系列基本規則改變-成分股定期審核時間變更", "定審結果", None),
        ("臺灣指數系列成分股變動：成分股刪除甲公司", "其他", "ad_hoc"),
        ("臺灣50指數成分股候補名單", "其他", "ad_hoc"),
        ("臺灣指數系列基本規則修正", "其他", None),
        ("「臺灣指數公司特選高股息低波動指數」成分股審核結果", "定審結果", None),
        ("臺灣指數公司編製規則修訂", "其他", None),
    ],
)
def test_notices_are_picked_by_title_not_by_category(title, category, kind):
    assert tn.notice_kind(title, category) == kind


def test_the_list_page_reads_the_desktop_table():
    page = make_list(
        [
            ("2018/06/01", "臺灣指數系列成分股審核", "定審結果", "247"),
            ("2018/05/02", "某指數 &amp; 規則", "其他", None),
        ]
    ).decode()
    rows = tn.parse_list(page, 2018)
    assert rows[0] == tn.ListedNotice(
        "247",
        date(2018, 6, 1),
        "臺灣指數系列成分股審核",
        "定審結果",
        tn.FILE_URL.format(id=247),
    )
    assert rows[1].doc_id == "" and rows[1].title == "某指數 & 規則"
    with pytest.raises(tn.NoticeError, match="has a row of"):
        tn.parse_list(page, 2017)
    with pytest.raises(tn.NoticeError, match="list tables"):
        tn.parse_list(page.replace("d-lg-table", "x"), 2018)
    with pytest.raises(tn.NoticeError, match="unknown list columns"):
        tn.parse_list(page.replace("檔案類別", "類別"), 2018)


# --- text of the files ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", ["1Table", "0Table"])
def test_a_doc_reads_its_compressed_and_unicode_pieces(table):
    data = make_doc(
        [("Technical notice\r", True), (ROC_REVIEW.replace("\n", "\r"), False)],
        table=table,
    )
    fmt, text = tn.file_text(data)
    assert fmt == "doc"
    assert text.startswith("Technical notice\n技術通知\n")
    parsed = tn.parse_notice(text, "periodic", date(2008, 7, 10))
    assert entries(parsed, "TWMC100", "add")[0] == ("2201", "丙車", 100.0)


def test_a_doc_drops_field_codes_and_cell_marks():
    data = make_doc([("\x13 HYPERLINK x \x14link\x15 a\x07b\x0bc\r", True)], prc=False)
    assert tn.file_text(data)[1] == "link a\nb\nc\n"


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"clx": b"\x05\x00\x00\x00"}, "no piece table"),
        ({"clx": b"\x02\x40\x00\x00\x00" + b"\x00" * 8}, "piece table does not read"),
        ({"encrypted": True}, "encrypted"),
    ],
)
def test_a_doc_whose_clx_does_not_read_fails(kwargs, error):
    data = make_doc([("abc", True)], **kwargs)
    with pytest.raises(tn.NoticeError, match=error):
        tn.file_text(data)


def test_a_doc_whose_table_stream_is_the_other_one_fails():
    data = make_doc([("abc", True)], table="1Table")
    # The FIB names 0Table, the file has 1Table.
    flags_at = 3 * SECTOR + 0x0A
    data = data[:flags_at] + b"\0\0" + data[flags_at + 2 :]
    with pytest.raises(tn.NoticeError, match="no 0Table stream"):
        tn.file_text(data)


def test_damaged_files_fail_instead_of_crashing():
    with pytest.raises(tn.NoticeError, match="not an OLE file"):
        tn.file_text(tn.OLE_MAGIC + b"\0" * 100)
    with pytest.raises(tn.NoticeError, match="unreadable PDF"):
        tn.file_text(b"%PDF-1.4\n garbage")
    with pytest.raises(tn.NoticeError, match="not a .doc, .docx or PDF"):
        tn.file_text(b"<!doctype html>")


PDF_ROWS = [
    [(72, "技術通知")],
    [(72, "2018年6月1日")],
    [(72, "公布臺灣50指數、臺灣中型100指數審核結果，亦即自2018年6月18日起生效。")],
    [(72, "一、"), (100, "臺灣50指數")],
    [(80, "(一) 成分股納入：")],
    [(80, "壬科"), (160, "2492"), (220, "公眾流通量為100.000000000000%")],
    [(80, "(二) 成分股刪除：")],
    [(80, "癸電"), (160, "2324")],
    [(72, "二、"), (100, "臺灣中型100指數")],
    [(80, "(一) 成分股納入：")],
    [(80, "癸電"), (160, "2324"), (220, "公眾流通量為93.230000000000%")],
    [(80, "(二) 成分股刪除：")],
    [(80, "壬科"), (160, "2492")],
]


def test_a_pdf_keeps_the_columns_of_a_line_in_layout_mode():
    fmt, text = tn.file_text(make_pdf(PDF_ROWS))
    assert fmt == "pdf"
    parsed = tn.parse_notice(text, "periodic", date(2018, 6, 1))
    assert parsed.announced == date(2018, 6, 1)
    assert entries(parsed, "TW50", "add") == [("2492", "壬科", 100.0)]
    assert entries(parsed, "TWMC100", "add") == [("2324", "癸電", 93.23)]
    assert entries(parsed, "TWMC100", "delete") == [("2492", "壬科", None)]


def test_a_docx_reads_a_line_a_paragraph():
    fmt, text = tn.file_text(make_docx(docx_paragraphs(ROC_REVIEW)))
    assert fmt == "docx"
    parsed = tn.parse_notice(text, "periodic", date(2008, 7, 10))
    assert parsed.effective == date(2008, 7, 21)
    assert entries(parsed, "TW50", "reserve")[0] == ("1101", "甲泥", 75.0)
    assert entries(parsed, "TWMC100", "add")[1] == ("9940", "丁屋", 50.0)


def test_a_docx_table_cell_is_a_line_and_a_text_box_is_read_once():
    body = (
        "<w:p><w:r><w:t>甲</w:t><w:tab/><w:t>乙</w:t><w:br/><w:t>丙</w:t></w:r></w:p>"
        "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>臺灣50指數</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>丁</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>戊</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
        "<w:p><w:r><w:t>己</w:t><w:pict><w:txbxContent><w:p><w:r><w:t>框</w:t>"
        "</w:r></w:p></w:txbxContent></w:pict></w:r>"
        "<w:r><w:delText>刪</w:delText><w:instrText>HYPERLINK</w:instrText></w:r></w:p>"
    )
    assert tn.file_text(make_docx(body))[1] == "甲\t乙\n丙\n臺灣50指數\n丁\n戊\n己\n框"


def test_a_damaged_docx_fails_instead_of_crashing():
    with pytest.raises(tn.NoticeError, match="unreadable .docx"):
        tn.file_text(tn.ZIP_MAGIC + b"\0" * 100)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("xl/workbook.xml", "<x/>")
    with pytest.raises(tn.NoticeError, match="without word/document.xml"):
        tn.file_text(out.getvalue())
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<!DOCTYPE d [<!ENTITY a "aaaa">]><w:document xmlns:w="x">&a;</w:document>',
        )
    with pytest.raises(tn.NoticeError, match="DOCTYPE"):
        tn.file_text(out.getvalue())
    with pytest.raises(tn.NoticeError, match="unreadable word/document.xml"):
        tn.file_text(make_docx("<w:p>"))


def test_a_docx_is_read_up_to_its_cap_whatever_the_zip_says(monkeypatch):
    data = make_docx(docx_paragraphs("甲" * 400))
    monkeypatch.setattr(tn, "MAX_DOCX_XML", 300)
    with pytest.raises(tn.NoticeError, match="over 300 bytes"):
        tn.file_text(data)


def test_a_docx_not_in_utf8_fails_before_its_doctype_is_looked_for():
    # A DOCTYPE in UTF-16 is not seen as bytes: the file is refused first.
    xml = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE d [<!ENTITY a "x">]><d>&a;</d>'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", xml.encode("utf-16"))
    with pytest.raises(tn.NoticeError, match="not UTF-8"):
        tn.file_text(out.getvalue())


def test_a_deeply_nested_docx_does_not_crash():
    depth = 5000
    body = "<w:p>" + "<w:r>" * depth + "<w:t>深</w:t>" + "</w:r>" * depth + "</w:p>"
    assert tn.file_text(make_docx(body))[1] == "深"


# --- the run -------------------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, symbol, days, exchange="TWSE"):
    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status="active",
    )
    db.add(item)
    db.flush()
    for day in days:
        db.add(
            MarketBar(
                instrument_id=item.id,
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
    return item


LIST_2018 = [
    # A review filed as 其他, as 2018-03-02; a day later on the site.
    (
        "2018/06/02",
        "臺灣證券交易所與富時國際有限公司合編之臺灣指數系列成分股審核",
        "其他",
        "247",
    ),
    ("2018/05/10", "臺灣指數系列成分股甲公司股數變動", "其他", "240"),
    ("2018/05/01", "臺灣指數系列成分股審核", "定審結果", "238"),
    ("2018/04/01", "「臺灣指數公司某指數」成分股審核結果", "定審結果", "230"),
    ("2018/03/01", "臺灣指數系列基本規則修正", "其他", "229"),
]
UNBALANCED = WESTERN_REVIEW.replace("2018年6月1日", "2018年5月1日").replace(
    " 寅伸 4915\n", ""
)


class Site:
    def __init__(self, files=None):
        self.files = {
            tn.LIST_URL.format(year=2018): make_list(LIST_2018),
            tn.FILE_URL.format(id=247): make_pdf(PDF_ROWS),
            tn.FILE_URL.format(id=240): make_doc(
                [
                    (
                        SHARES_NOTICE.replace("2019", "2018")
                        .replace("3月4日", "5月10日")
                        .replace("3月11日", "5月17日"),
                        False,
                    )
                ]
            ),
            tn.FILE_URL.format(id=238): make_doc([(UNBALANCED, False)]),
            **(files or {}),
        }
        self.calls: list[str] = []

    def __call__(self, url):
        self.calls.append(url)
        answer = self.files[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def run(factory, site, *, reapply=False, now=lambda: NOON, sleep=None, monotonic=None):
    with factory() as db:
        return tn.backfill(
            db,
            date(2018, 1, 1),
            date(2018, 12, 31),
            reapply=reapply,
            fetch=site,
            now=now,
            sleep=sleep or (lambda _s: None),
            monotonic=monotonic or (lambda: 1000.0),
        )


def seed(db):
    # A bar on 2018-06-01 (announced) and none on 06-18 (the holiday it takes effect).
    add_instrument(db, "2492", [date(2018, 6, 1)])
    add_instrument(db, "2324", [date(2018, 5, 31), date(2018, 6, 1)])
    add_instrument(db, "2324", [date(2018, 6, 1)], exchange="TPEx")
    db.commit()


def test_a_backfill_writes_the_notices_and_a_rerun_asks_nothing(factory):
    with factory() as db:
        seed(db)
    site = Site()
    result = run(factory, site)
    counts = result["feeds"]["tip-notices"]
    assert result["status"] == "partial" and result["requests"] == 4
    assert site.calls[0] == tn.LIST_URL.format(year=2018)
    assert (counts["picked"], counts["periodic"], counts["ad_hoc"]) == (3, 2, 1)
    assert (counts["success"], counts["without_rows"], counts["failed"]) == (2, 1, 1)
    assert counts["failed_notices"][0]["id"] == "238"
    assert "1 deletions" in counts["failed_notices"][0]["error"]
    assert counts["formats"] == {"doc": 2, "pdf": 1}
    assert (counts["rows"], counts["inserted"], counts["unmatched"]) == (4, 4, 0)
    with factory() as db:
        rows = db.scalars(
            select(IndexConstituentChange).order_by(
                IndexConstituentChange.index_code, IndexConstituentChange.action
            )
        ).all()
        tw = {
            i.symbol: i.id
            for i in db.scalars(select(Instrument).where(Instrument.exchange == "TWSE"))
        }
        assert [(r.index_code, r.action, r.symbol) for r in rows] == [
            ("TW50", "add", "2492"),
            ("TW50", "delete", "2324"),
            ("TWMC100", "add", "2324"),
            ("TWMC100", "delete", "2492"),
        ]
        first = rows[0]
        assert first.instrument_id == tw["2492"]
        assert rows[1].instrument_id == tw["2324"]  # the TWSE one, not TPEx
        assert first.announced_date == date(2018, 6, 1)
        assert first.site_file_date == date(2018, 6, 2)
        assert first.effective_date == date(2018, 6, 18)
        assert first.announced_time is None
        assert (first.review_kind, first.source, first.source_doc_id) == (
            "periodic",
            "tip_technical_notice",
            "247",
        )
        assert first.free_float_pct == 100.0 and rows[1].free_float_pct is None
        assert first.data_as_of == date(2018, 6, 1)
        raw = db.get(RawPayload, first.raw_payload_id)
        assert raw.source == "tip" and raw.endpoint == tn.FILE_URL.format(id=247)
        assert tn.unwrap_body(vb.read_raw(raw)) == site.files[raw.endpoint]
        # The failed notice wrote nothing and kept its file.
        failed = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "valuation_backfill:tip-notices:238"
            )
        )
        assert failed.status == "failed" and failed.metadata_json["raw_payload_id"]
        assert not db.scalars(
            select(IndexConstituentChange).where(
                IndexConstituentChange.source_doc_id == "238"
            )
        ).all()
    # The list of 2018 was taken in 2026: final.  The failed notice is read from its
    # raw again, without a request.
    again = Site()
    second = run(factory, again)
    assert again.calls == [] and second["requests"] == 0
    counts = second["feeds"]["tip-notices"]
    assert (counts["list_done_before"], counts["done_before"], counts["reapplied"]) == (
        1,
        2,
        1,
    )
    assert counts["failed"] == 1 and second["changed"] == 0


def test_reapply_asks_nothing_and_changes_nothing(factory):
    with factory() as db:
        seed(db)
    run(factory, Site())
    site = Site()
    result = run(factory, site, reapply=True)
    counts = result["feeds"]["tip-notices"]
    assert site.calls == [] and result["requests"] == 0
    assert (counts["list_reapplied"], counts["reapplied"], counts["changed"]) == (
        1,
        3,
        0,
    )
    assert counts["unchanged"] == 4


def test_reapply_writes_no_manifest_row_for_what_was_never_asked(factory):
    site = Site()
    result = run(factory, site, reapply=True)
    assert site.calls == [] and result["feeds"]["tip-notices"]["list_not_answered"] == 1
    with factory() as db:
        assert db.scalars(select(IngestionRun)).all() == []


def test_a_code_without_a_twse_bar_is_unmatched_not_created(factory):
    result = run(factory, Site())
    counts = result["feeds"]["tip-notices"]
    assert counts["unmatched"] == 4 and counts["unmatched_codes"] == ["2324", "2492"]
    with factory() as db:
        assert db.scalars(select(Instrument)).all() == []
        assert {
            r.instrument_id for r in db.scalars(select(IndexConstituentChange))
        } == {None}


def test_the_current_years_list_is_asked_again():
    assert not tn._list_is_final(datetime(2018, 12, 31, 15, 59), 2018)  # 23:59 Taipei
    assert tn._list_is_final(datetime(2018, 12, 31, 16, 0), 2018)


def test_a_list_is_final_by_when_it_was_fetched_not_by_its_raw(factory):
    # The same answer fetched again after the year: the raw row keeps the first
    # capture's time (pipeline._upsert_raw_payload), the manifest this fetch's.
    run(factory, Site())
    with factory() as db:
        list_run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "valuation_backfill:tip-notices:list:2018"
            )
        )
        assert list_run.metadata_json["fetched_at"] == NOON.isoformat()
        raw = db.get(RawPayload, list_run.metadata_json["raw_payload_id"])
        raw.collected_at = datetime(2018, 12, 1, 3, 0)
        db.commit()
        assert tn._fetched_at(list_run, raw) == NOON
    again = Site()
    assert run(factory, again)["feeds"]["tip-notices"]["list_done_before"] == 1
    assert tn.LIST_URL.format(year=2018) not in again.calls


def test_a_200_answer_that_is_not_a_file_is_not_stored_and_asked_again(factory):
    page = b"<!doctype html><title>error</title>"
    site = Site({tn.FILE_URL.format(id=247): page})
    counts = run(factory, site)["feeds"]["tip-notices"]
    failed = {f["id"]: f["error"] for f in counts["failed_notices"]}
    assert "not a .doc, .docx or PDF" in failed["247"]
    with factory() as db:
        notice_run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "valuation_backfill:tip-notices:247"
            )
        )
        assert "raw_payload_id" not in notice_run.metadata_json
    again = Site()
    run(factory, again)
    assert again.calls == [tn.FILE_URL.format(id=247)]


def test_a_docx_answer_is_stored_and_read(factory):
    review = ROC_REVIEW.replace("97 年 7月 10 日", "2018年6月1日").replace(
        "亦即自97年7月21日", "亦即自2018年6月18日"
    )
    site = Site({tn.FILE_URL.format(id=247): make_docx(docx_paragraphs(review))})
    counts = run(factory, site)["feeds"]["tip-notices"]
    assert counts["formats"] == {"doc": 2, "docx": 1}
    assert "247" not in {f["id"] for f in counts["failed_notices"]}
    with factory() as db:
        rows = db.scalars(
            select(IndexConstituentChange).where(
                IndexConstituentChange.source_doc_id == "247"
            )
        ).all()
        assert len(rows) == 6
        raw = db.get(RawPayload, rows[0].raw_payload_id)
        assert tn.unwrap_body(vb.read_raw(raw)) == site.files[raw.endpoint]


def test_a_failed_request_is_asked_again_and_five_in_a_row_stop_the_run(factory):
    down = sources.OfficialDataError("official endpoint rejected request (503)")
    site = Site({tn.FILE_URL.format(id=247): down})
    result = run(factory, site)
    assert result["feeds"]["tip-notices"]["failed"] == 2
    with factory() as db:
        run_247 = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "valuation_backfill:tip-notices:247"
            )
        )
        assert (
            run_247.status == "failed" and "raw_payload_id" not in run_247.metadata_json
        )
    again = Site()
    run(factory, again)
    assert again.calls == [tn.FILE_URL.format(id=247)]
    blocked = Site()  # no list of 2013 to 2017: each request fails
    with factory() as db:
        result = tn.backfill(
            db,
            date(2013, 1, 1),
            date(2017, 12, 31),
            fetch=blocked,
            now=lambda: NOON,
            sleep=lambda _s: None,
            monotonic=lambda: 0.0,
        )
    assert result["aborted"] == "5 failed requests in a row to taiwanindex.com.tw"
    assert len(blocked.calls) == 5


def test_requests_to_a_host_keep_three_and_a_half_seconds(factory):
    clock = [100.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds

    run(factory, Site(), sleep=sleep, monotonic=lambda: clock[0])
    # The list (taiwanindex.com.tw), then three files on backend.taiwanindex.com.tw.
    assert slept == [tn.REQUEST_INTERVAL_SECONDS] * 2


@pytest.mark.parametrize(
    "taipei, wait",
    [
        ((21, 20), 2 * 3600 + 10 * 60),  # the quiet hours, to 23:30
        ((13, 55), 15 * 60),  # before an even hour, to 14:10
        ((14, 5), 5 * 60),
        ((14, 10), 0),
        ((14, 55), 0),  # before an odd hour
        ((23, 55), 15 * 60),  # to 00:10
    ],
)
def test_requests_wait_out_the_quiet_and_the_even_hours(taipei, wait):
    hour, minute = taipei
    moment = datetime(2026, 11, 6, hour, minute, tzinfo=tn.TAIPEI)
    assert tn.seconds_to_window_end(moment) == wait


def test_a_request_in_the_even_hour_waits(factory):
    moments = [datetime(2026, 11, 6, 5, 55), NOON]  # 13:55 Taipei, then 11:00
    slept = []

    def now():
        return moments[0] if not slept else moments[1]

    run(factory, Site(), now=now, sleep=slept.append)
    assert slept[0] == 15 * 60


def test_a_retry_inside_fetch_json_keeps_three_and_a_half_seconds(monkeypatch):
    import httpx

    clock = [500.0]
    sent: list[float] = []
    url = tn.FILE_URL.format(id=247)

    def sleep(seconds):
        clock[0] += seconds

    def get(target, **_kwargs):
        sent.append(clock[0])
        request = httpx.Request("GET", target)
        if len(sent) == 1:
            return httpx.Response(503, request=request)
        return httpx.Response(200, content=b"%PDF-1.4 x", request=request)

    monkeypatch.setattr(sources.time, "sleep", sleep)
    monkeypatch.setattr(sources.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(sources.httpx, "get", get)
    monkeypatch.setattr(sources, "_host_last_request", {})
    assert tn.fetch_file(url) == b"%PDF-1.4 x"
    assert len(sent) == 2 and sent[1] - sent[0] >= tn.REQUEST_INTERVAL_SECONDS
    assert sources.OFFICIAL_HOST_MIN_INTERVAL_SECONDS["taiwanindex.com.tw"] == 3.5


def test_a_missing_table_fails_before_the_session_feeds_write(monkeypatch):
    def missing(_db):
        raise ValueError("index_constituent_changes is missing: run init-db first")

    monkeypatch.setattr(tn, "require_table", missing)
    monkeypatch.setattr(
        vb, "backfill", lambda *a, **k: pytest.fail("a session feed ran first")
    )
    result = vb.run_valuation_backfill(
        "2018-01-01", "2018-12-31", feeds=["twse-pb", "tip-notices"]
    )
    assert result == {
        "status": "failed",
        "error": "index_constituent_changes is missing: run init-db first",
    }


def test_the_table_must_exist(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db, pytest.raises(ValueError, match="init-db"):
        tn.backfill(db, date(2018, 1, 1), date(2018, 12, 31), fetch=Site())
    engine.dispose()


# --- the command -----------------------------------------------------------------------------


def test_tip_notices_is_a_feed_of_valuation_backfill_run_only_when_named(monkeypatch):
    from worker import cli

    calls = []
    monkeypatch.setattr(
        vb,
        "backfill",
        lambda *a, **k: calls.append(("sessions", k["feeds"]))
        or {
            "status": "success",
            "start": "s",
            "end": "e",
            "requests": 1,
            "aborted": None,
            "changed": 2,
            "feeds": {"twse-pb": {}},
            "duration_seconds": 1.0,
        },
    )
    monkeypatch.setattr(
        tn,
        "backfill",
        lambda *a, **k: calls.append(("tip", k["reapply"]))
        or {
            "status": "partial",
            "start": "s",
            "end": "e",
            "requests": 3,
            "aborted": None,
            "changed": 4,
            "feeds": {"tip-notices": {}},
            "duration_seconds": 2.0,
        },
    )
    monkeypatch.setattr(tn, "require_table", lambda _db: None)
    vb.run_valuation_backfill("2018-01-01", "2018-12-31")
    assert calls == [("sessions", list(vb.FEEDS))]
    calls.clear()
    only = vb.run_valuation_backfill("2018-01-01", "2018-12-31", feeds=["tip-notices"])
    assert calls == [("tip", False)] and only["requests"] == 3
    calls.clear()
    both = vb.run_valuation_backfill(
        "2018-01-01", "2018-12-31", feeds=["twse-pb", "tip-notices"], reapply=True
    )
    assert calls == [("sessions", ["twse-pb"]), ("tip", True)]
    assert (both["status"], both["requests"], both["changed"]) == ("partial", 4, 6)
    assert set(both["feeds"]) == {"twse-pb", "tip-notices"}
    parser = argparse.ArgumentParser()
    action = parser.add_argument("--feed", choices=sorted(vb.FEED_CHOICES))
    assert "tip-notices" in action.choices and cli.VALUATION_FEEDS == vb.FEED_CHOICES


# --- the migration -----------------------------------------------------------------------------


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0052_index_constituent_changes"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    table = "index_constituent_changes"
    try:
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
            indexes = {
                row[0]
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'index'"
                )
            }
        assert {
            "ix_index_constituent_changes_announced_date",
            "ix_index_constituent_changes_instrument_id",
            "ix_index_constituent_changes_source_doc_id",
            "ix_index_constituent_changes_raw_payload_id",
        } <= indexes
        unique = inspect(engine).get_unique_constraints(table)
        assert [u["column_names"] for u in unique] == [
            ["index_code", "symbol", "action", "announced_date", "source_doc_id"]
        ]
        command.downgrade(config, previous)
        assert table not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
    finally:
        engine.dispose()
