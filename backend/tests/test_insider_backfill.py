"""Insider holdings, pledges and transfer declarations of the research DB (Issue #1133).

The fixtures under ``fixtures/insider`` are answers of the #1129 probe
(2026-11-28, evidence/1129/raw), cut to a few rows; company names of the siis
files and every person's name are fakes, and the links of the t56sb21 cells
(which carry the filer's id) are cut to their text:

- ``irb110_sii_9707`` / ``irb130_sii_9707``: Big5, 1101, 2384, 2475 of 2008-07.
- ``irb110_otc_10207``: UTF-16LE with its BOM, 3105, 5483, 8299 of 2013-07.
- ``t56sb21_sii_107``: 2018, five rows: two 信託, a 鉅額逐筆交易 changed by a later
  declaration (both rows), and 一般交易 盤後定價交易 with two share counts.
- ``t56sb21_sii_92``: 2003, ten rows of 01, 04 and 05: the placeholder zeros of
  01..04 and a real April row (2451, 80,000).
- ``t56sb21_otc_90``: 2001, 無持股轉讓之情形.

The ``t56sb21`` ones are whole years (#1133 asked a year at once); the tests
cut them to a month's answer (``month_of``), as a unit is asked since #1176.

The four layouts of #1176 (#1133 report 7273538199), OTC answers of the research
volume's raw (captured 2026-11-30), cut to three rows with fake names:

- ``irb110_otc_9801_cut_cell``: A, 4107's cut name ends in ``?/TD>``.
- ``irb110_otc_9811_word``: B, Word's layout (its ``<head>`` cut short).
- ``irb110_otc_10010_refs``: C, every Chinese character a character reference.
- ``irb110_otc_10609_quoted``: D, ``<table border="" align="center">``, ``<tbody>``.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    InsiderHoldingsMonthly,
    InsiderPledgesMonthly,
    InsiderTransferDeclaration,
    Instrument,
    MarketBar,
)
from worker import insider_backfill as ib
from worker import sources

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "insider"


def load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


IRB110_SII = load("irb110_sii_9707.htm")
IRB130_SII = load("irb130_sii_9707.htm")
IRB110_OTC_UTF16 = load("irb110_otc_10207.htm")
T56_2018 = load("t56sb21_sii_107.htm")
T56_2003 = load("t56sb21_sii_92.htm")
T56_2001 = load("t56sb21_otc_90.htm")
CUT_CELL = load("irb110_otc_9801_cut_cell.htm")
WORD = load("irb110_otc_9811_word.htm")
REFS = load("irb110_otc_10010_refs.htm")
QUOTED = load("irb110_otc_10609_quoted.htm")
JULY_2008 = date(2008, 7, 1)
JULY_2013 = date(2013, 7, 1)
# 2026-11-06 12:20 Taipei: outside the quiet hours and the even-hour margins.
NOON = datetime(2026, 11, 6, 4, 20)


# --- parsers ----------------------------------------------------------------------


def test_irb110_reads_a_big5_file():
    parsed = ib.parse_irb("irb110", IRB110_SII, JULY_2008)
    assert parsed["encoding"] == "cp950"
    assert parsed["data_as_of"] == date(2008, 8, 21)
    assert list(parsed["rows"]) == ["1101", "2384", "2475"]
    assert parsed["rows"]["1101"] == {
        "shares_issued": 3_248_637_197,
        "director_increase": 4_800_000,
        "director_decrease": 198_000,
        "director_held": 338_408_887,
        "director_held_pct": 10.41,
        "manager_held": 40_579_991,
        "major_holder_held": 0,
    }
    # The delisted company is in the report of its time (#1129).
    assert parsed["rows"]["2384"]["shares_issued"] == 1_148_405_155
    assert parsed["rows"]["2384"]["director_held"] == 147_176_455


def test_irb110_reads_a_utf16_file_by_its_bom():
    assert IRB110_OTC_UTF16[:2] == b"\xff\xfe"
    parsed = ib.parse_irb("irb110", IRB110_OTC_UTF16, JULY_2013)
    assert parsed["encoding"] == "utf-16"
    assert parsed["data_as_of"] == date(2013, 8, 22)
    assert list(parsed["rows"]) == ["3105", "5483", "8299"]
    assert all(
        isinstance(v, (int, float))
        for row in parsed["rows"].values()
        for v in row.values()
    )


def test_irb130_reads_its_nine_columns():
    parsed = ib.parse_irb("irb130", IRB130_SII, JULY_2008)
    assert parsed["rows"]["1101"] == {
        "director_held": 338_408_887,
        "director_pledge_set": 2_000_000,
        "director_pledge_released": 0,
        "director_pledged": 84_532_000,
        "director_pledged_pct": 24.97,
        "manager_held": 40_579_991,
        "major_holder_held": 0,
        "manager_major_pledged": 11_000_000,
        "manager_major_pledged_pct": 27.10,
    }
    holdings = ib.parse_irb("irb110", IRB110_SII, JULY_2008)["rows"]
    assert all(
        row["director_held"] == holdings[code]["director_held"]
        for code, row in parsed["rows"].items()
    )


def test_a_month_other_than_the_one_asked_fails_the_file():
    with pytest.raises(ib.LayoutError, match="資料年月 9707 is not 2008-08"):
        ib.parse_irb("irb110", IRB110_SII, date(2008, 8, 1))


def test_the_other_report_fails_the_file():
    with pytest.raises(ib.LayoutError, match="not an IRB130 file"):
        ib.parse_irb("irb130", IRB110_SII, JULY_2008)


def test_an_unreadable_number_fails_the_file():
    broken = IRB110_SII.replace(b"4,800,000", b"4,800,00x", 1)
    with pytest.raises(ib.LayoutError, match="unreadable share count"):
        ib.parse_irb("irb110", broken, JULY_2008)


def test_a_blank_cell_is_null_and_a_zero_stays_zero():
    text = IRB110_SII.decode("cp950")
    blank = re.sub(
        r"(<TD ALIGN=RIGHT>)\s*40,579,991(</TD>)", r"\1 \2", text, count=1
    ).encode("cp950")
    row = ib.parse_irb("irb110", blank, JULY_2008)["rows"]["1101"]
    assert row["manager_held"] is None and row["major_holder_held"] == 0


def test_unknown_columns_fail_the_file():
    text = IRB110_SII.decode("cp950").replace("減  少  股  數", "其  他  股  數")
    with pytest.raises(ib.LayoutError, match="unknown columns"):
        ib.parse_irb("irb110", text.encode("cp950"), JULY_2008)


# --- the four broken layouts (#1176) ---------------------------------------------------

JAN_2009, NOV_2009, OCT_2011, SEP_2017 = (
    date(2009, 1, 1),
    date(2009, 11, 1),
    date(2011, 10, 1),
    date(2017, 9, 1),
)


def test_a_cut_name_ending_in_question_mark_slash_td_is_its_cell_end():
    parsed = ib.parse_irb("irb110", CUT_CELL, JAN_2009)
    assert list(parsed["rows"]) == ["1107", "4107", "9962"]
    assert parsed["repaired_rows"] == 1
    assert parsed["rows"]["4107"] == {
        "shares_issued": 75_997_025,
        "director_increase": 0,
        "director_decrease": 0,
        "director_held": 13_329_484,
        "director_held_pct": 17.53,
        "manager_held": 231_576,
        "major_holder_held": 0,
    }
    # The other rows read as they would without it.
    plain = CUT_CELL.replace(
        "乙川(丙?/TD>".encode("cp950"), "乙川(丙</TD>".encode("cp950")
    )
    unrepaired = ib.parse_irb("irb110", plain, JAN_2009)
    assert unrepaired["repaired_rows"] == 0
    assert unrepaired["rows"] == parsed["rows"]


def test_question_mark_slash_td_outside_a_name_cell_is_left_alone():
    # After a cell's end, after a tag within the cell, in a later cell or
    # outside a row: not A, not rewritten.
    for table in (
        "<TR><TD>1107</TD>?/TD></TR>",
        "<TR><TD>4107<BR>x?/TD><TD>1</TD></TR>",
        "<TR><TD>1107</TD><TD>231,576?/TD></TR>",
        "<PRE>?/TD></PRE>",
    ):
        assert ib._repair_cut_names(table) == (table, 0)
    assert ib._repair_cut_names("<TR><TD>4107ab?/TD><TD>1</TD></TR>") == (
        "<TR><TD>4107ab</td><TD>1</TD></TR>",
        1,
    )
    # So a cut name with a tag in its cell still fails the file.
    tagged = CUT_CELL.replace(b"4107", b"4107<BR>", 1)
    with pytest.raises(ib.LayoutError, match="a row of 7 cells"):
        ib.parse_irb("irb110", tagged, JAN_2009)


def test_word_layout_reads_with_its_spans_gone():
    assert b"MsoNormalTable" in WORD and b"<span" in WORD
    parsed = ib.parse_irb("irb110", WORD, NOV_2009)
    assert parsed["data_as_of"] == date(2009, 12, 18)
    assert list(parsed["rows"]) == ["1107", "1333", "9962"]
    assert parsed["rows"]["1333"] == {
        "shares_issued": 102_525_625,
        "director_increase": 0,
        "director_decrease": 0,
        "director_held": 36_821_551,
        "director_held_pct": 35.91,
        "manager_held": 0,
        "major_holder_held": 27_060_869,
    }


def test_character_references_read_as_their_characters():
    assert "資".encode("cp950") not in REFS and b"&#36039;" in REFS
    parsed = ib.parse_irb("irb110", REFS, OCT_2011)
    assert parsed["data_as_of"] == date(2011, 11, 17)
    assert list(parsed["rows"]) == ["1107", "1333", "9962"]
    assert parsed["rows"]["9962"]["director_increase"] == 13_000
    assert parsed["rows"]["9962"]["director_held_pct"] == 19.20


def test_quoted_table_attributes_and_tbody_read():
    assert b'<table border="" align="center">' in QUOTED and b"<tbody>" in QUOTED
    parsed = ib.parse_irb("irb110", QUOTED, SEP_2017)
    assert parsed["data_as_of"] == date(2017, 10, 18)
    assert list(parsed["rows"]) == ["1258", "1259", "9962"]
    assert parsed["rows"]["1259"]["manager_held"] == 81_030


@pytest.mark.parametrize(
    ("content", "month", "header", "other"),
    [
        (WORD, NOV_2009, "減 少 股 數", "其 他 股 數"),
        (REFS, OCT_2011, "&#28187; &#23569;", "&#20854; &#20182;"),
        (QUOTED, SEP_2017, "減  少  股  數", "其  他  股  數"),
    ],
    ids=["word", "refs", "quoted"],
)
def test_the_new_layouts_still_fail_on_unknown_columns_or_cells(
    content, month, header, other
):
    encoded = header.encode("cp950")
    assert encoded in content
    with pytest.raises(ib.LayoutError, match="unknown columns"):
        ib.parse_irb("irb110", content.replace(encoded, other.encode("cp950")), month)
    # A row losing a cell fails the file too.
    one_less = re.sub(
        rb"(<tr\b[^>]*>\s*<td\b[^>]*>(?:(?!</tr>).)*?9962.*?</td>)\s*<td\b.*?</td>",
        rb"\1",
        content,
        count=1,
        flags=re.S | re.I,
    )
    assert one_less != content
    with pytest.raises(ib.LayoutError, match="a row of 7 cells"):
        ib.parse_irb("irb110", one_less, month)
    with pytest.raises(ib.LayoutError, match="is not"):
        ib.parse_irb("irb110", content, date(2008, 1, 1))


def test_question_mark_slash_td_in_a_number_cell_fails_the_file():
    # Only a cut name is A; a number's cell so broken is not guessed at.
    broken = CUT_CELL.replace(b"231,576</TD>", b"231,576?/TD>", 1)
    assert broken != CUT_CELL
    with pytest.raises(ib.LayoutError, match="a row of 7 cells"):
        ib.parse_irb("irb110", broken, JAN_2009)
    both = CUT_CELL.replace(b"1,833,428</TD>", b"1,833,428?/TD>", 1)
    assert both != CUT_CELL
    with pytest.raises(ib.LayoutError, match="a row of 7 cells"):
        ib.parse_irb("irb110", both, JAN_2009)


def test_a_data_table_inside_another_table_is_found():
    text = CUT_CELL.decode("cp950")
    nested = text.replace(
        "<TABLE BORDER align=center>",
        "<table width=100%><tr><td><TABLE BORDER align=center>",
        1,
    ).replace("</TABLE>", "</TABLE></td></tr></table>", 1)
    assert nested != text
    parsed = ib.parse_irb("irb110", nested.encode("cp950"), JAN_2009)
    assert list(parsed["rows"]) == ["1107", "4107", "9962"]


def test_a_table_of_another_style_is_still_not_the_data_table():
    other = QUOTED.replace(b'<table border="" align="center">', b'<table border="1">')
    with pytest.raises(ib.LayoutError, match="0 data tables"):
        ib.parse_irb("irb110", other, SEP_2017)


# --- t56sb21 ---------------------------------------------------------------------------

_T56_ROW = re.compile(rb"<tr class='(?:odd|even)'>.*?</tr>\s*", re.S)
_T56_CELL = re.compile(rb"<td\b[^>]*>(.*?)</td>", re.S)


def month_of(answer: bytes, month: date) -> bytes:
    """A whole year's answer cut to the rows filed in ``month``: a month's answer."""

    roc = f"{month.year - 1911}/{month.month:02d}/".encode()
    kept = 0

    def keep(match: re.Match[bytes]) -> bytes:
        nonlocal kept
        if roc not in _T56_CELL.findall(match.group(0))[1]:
            return b""
        kept += 1
        return match.group(0)

    cut = _T56_ROW.sub(keep, answer)
    return re.sub("總計：\\d+筆".encode(), f"總計：{kept}筆".encode(), cut)


OCT_2018, JUNE_2018 = date(2018, 10, 1), date(2018, 6, 1)


def test_t56sb21_reads_methods_side_by_side_and_change_rows():
    rows = ib.parse_t56sb21(month_of(T56_2018, JUNE_2018), JUNE_2018)["rows"]
    assert [row["row_no"] for row in rows] == [1]
    both = rows[0]
    assert both["code"] == "6452"
    assert both["method_raw"] == "一般交易 盤後定價交易"
    assert both["method_shares_raw"] == "200,000 2,000,000"
    assert both["intraday_max_shares"] == 108_000
    assert both["planned_own"] == 2_200_000
    assert both["period_start"] == date(2018, 6, 18)
    assert both["period_end"] == date(2018, 7, 17)
    assert both["unfinished_declared"] == 1
    rows = ib.parse_t56sb21(month_of(T56_2018, OCT_2018), OCT_2018)["rows"]
    assert [row["row_no"] for row in rows] == [1, 2, 3, 4]
    changed, change = rows[2], rows[3]
    assert changed["change_note"] == "已於107/10/30 申報變更"
    assert change["change_note"] == "本單為變更 107/10/26之申報"
    assert change["filed_date"] == date(2018, 10, 30)
    assert (changed["method_raw"], change["method_raw"]) == ("鉅額逐筆交易", "一般交易")
    assert changed["insider_type"] == "director" and changed["relation"] == "nominee"
    trust = rows[0]
    assert trust["method_raw"] == "信託" and trust["method_shares_raw"] is None
    assert trust["intraday_max_shares"] is None and trust["held_trust"] == 0
    assert trust["unfinished_declared"] is None and trust["change_note"] is None


def test_t56sb21_rows_other_than_the_total_fail_the_month():
    month = month_of(T56_2018, OCT_2018)
    broken = month.replace("總計：4筆".encode(), "總計：5筆".encode())
    with pytest.raises(ib.LayoutError, match="總計 5 筆 but 4 rows"):
        ib.parse_t56sb21(broken, OCT_2018)


def test_t56sb21_half_an_answer_fails_the_month():
    # #1133 report 7273538199 F: the table begun, no 總計 at its end.
    month = month_of(T56_2018, OCT_2018)
    half = month[: month.index("<tr class='odd'>".encode(), 2 * len(month) // 5)]
    assert "總計".encode() not in half and b"<td" in half
    with pytest.raises(ib.LayoutError, match="no 總計"):
        ib.parse_t56sb21(half, OCT_2018)


def test_t56sb21_a_row_of_another_month_fails():
    with pytest.raises(ib.LayoutError, match="is not in 2018-10"):
        ib.parse_t56sb21(T56_2018, OCT_2018)
    with pytest.raises(ib.LayoutError, match="is not in 2018-11"):
        ib.parse_t56sb21(month_of(T56_2018, OCT_2018), date(2018, 11, 1))


def test_t56sb21_placeholder_zeros_before_2003_05_are_null():
    parsed = {
        m: ib.parse_t56sb21(month_of(T56_2003, date(2003, m, 1)), date(2003, m, 1))
        for m in (1, 4, 5)
    }
    rows = [row for answer in parsed.values() for row in answer["rows"]]
    assert len(rows) == 10
    by_day = {(row["code"], row["filed_date"]): row for row in rows}
    zero = by_day[("1314", date(2003, 1, 9))]
    assert zero["method_shares_raw"] is None
    assert all(zero[name] is None for name in ib.SHARE_FIELDS)
    april = by_day[("2451", date(2003, 4, 30))]
    assert april["method_shares_raw"] == "80,000" and april["held_own"] > 0
    assert april["held_trust"] == 0
    may = by_day[("1101", date(2003, 5, 6))]
    assert may["method_shares_raw"] == "500,000" and may["held_trust"] == 0
    placeholders = sum(answer["placeholder_rows"] for answer in parsed.values())
    assert placeholders == sum(
        row["filed_date"] < ib.PLACEHOLDER_BEFORE and row["held_own"] is None
        for row in rows
    )
    # 1101 (01, 04), 1108, 1216, 1314, 2462; 1711's 贈與 of 04-29 has real counts.
    assert placeholders == 6 and parsed[5]["placeholder_rows"] == 0
    assert by_day[("1711", date(2003, 4, 29))]["held_own"] == 239_470


def test_t56sb21_a_month_without_transfers_is_no_rows():
    assert ib.parse_t56sb21(T56_2001, date(2001, 3, 1)) == {
        "rows": [],
        "no_transfer": True,
        "placeholder_rows": 0,
    }


def test_t56sb21_the_block_page_stops():
    page = "<html><body>查詢過於頻繁，請稍後再試</body></html>".encode()
    with pytest.raises(ib.Blocked):
        ib.parse_t56sb21(page, OCT_2018)


@pytest.mark.parametrize(
    ("role", "split"),
    [
        ("董事本人", ("director", "self", 0)),
        ("法人董事代表人配偶", ("director", "representative_spouse", 0)),
        ("法人監察人代表人本人", ("supervisor", "representative", 0)),
        ("董事本人 及由受託人持有者", ("director", "self", 1)),
        ("子公司經理人配偶 及由受託人持有者", ("subsidiary_manager", "spouse", 1)),
        (
            "子公司法人董事代表人未成年子女",
            ("subsidiary_director", "representative_minor_child", 0),
        ),
        ("大股東利用他人名義持有者", ("major_holder", "nominee", 0)),
        ("特定人本人", ("specific_person", "self", 0)),
        ("法人經理人代表人本人", (None, None, 0)),
        ("董事長", (None, None, 0)),
    ],
)
def test_roles_split_or_stay_null(role, split):
    assert ib.split_role(role) == split


def test_the_waits_before_a_request():
    taipei = lambda h, m: datetime(2026, 11, 6, h, m) - (  # noqa: E731
        datetime(2026, 11, 6, 8) - datetime(2026, 11, 6, 0)
    )
    assert ib.seconds_to_wait(taipei(12, 20)) == 0
    assert ib.seconds_to_wait(taipei(13, 30)) == 0
    assert ib.seconds_to_wait(taipei(13, 55)) == 15 * 60
    assert ib.seconds_to_wait(taipei(14, 5)) == 5 * 60
    assert ib.seconds_to_wait(taipei(14, 10)) == 0
    assert ib.seconds_to_wait(taipei(21, 20)) == (2 * 60 + 10) * 60


# --- the backfill -------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, exchange, symbol, days, name=None):
    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=name or symbol,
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
                source=exchange.lower(),
            )
        )
    db.flush()
    return item


class Fetcher:
    """Answers each url with its bytes (404 when not given), or an error."""

    def __init__(self, answers):
        self.answers = answers
        self.calls: list[tuple[str, str, dict | None]] = []

    def __call__(self, method, url, form, *, sleep):
        self.calls.append((method, url, form))
        form = form or {}
        key = (url, form.get("TYPEK"), form.get("year"), form.get("smonth"))
        answer = self.answers.get(key, self.answers.get(url))
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            return ib.Answer(404, b"<html>404</html>"), 0
        return ib.Answer(200, answer), 0


def url(feed, market, month):
    return ib.request_of(feed, market, month)[1]


def run(factory, fetch, start, end, **kwargs):
    with factory() as db:
        return ib.backfill(
            db,
            start,
            end,
            fetch=fetch,
            now=lambda: NOON,
            sleep=lambda _s: None,
            monotonic=lambda: 1000.0,
            **kwargs,
        )


def test_monthly_rows_are_written_and_a_rerun_asks_nothing(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "1101", [date(2008, 7, 1), date(2008, 7, 31)])
        add_instrument(db, "TWSE", "2384", [date(2008, 7, 15)])
        db.commit()
    answers = {
        url("irb110", "sii", JULY_2008): IRB110_SII,
        url("irb130", "sii", JULY_2008): IRB130_SII,
    }
    fetch = Fetcher(answers)
    result = run(
        factory,
        fetch,
        JULY_2008,
        JULY_2008,
        feeds=["irb110", "irb130"],
        markets=["sii"],
    )
    assert result["status"] == "success" and result["requests"] == 2
    holdings = result["feeds"]["irb110"]
    assert (holdings["written"], holdings["unmatched"]) == (2, 1)
    with factory() as db:
        rows = db.scalars(select(InsiderHoldingsMonthly)).all()
        assert {r.period_month for r in rows} == {JULY_2008}
        assert {r.data_as_of for r in rows} == {date(2008, 8, 21)}
        assert {r.source for r in rows} == {"siis_irb110"}
        assert {r.market for r in rows} == {"sii"}
        assert (
            db.scalar(
                select(InsiderPledgesMonthly.director_pledged).where(
                    InsiderPledgesMonthly.director_pledge_set == 2_000_000
                )
            )
            == 84_532_000
        )
        run_row = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "insider_backfill:irb110:sii:2008-07"
            )
        )
        assert run_row.status == "success"
        assert run_row.metadata_json["unmatched_codes"] == ["2475"]
    again = run(
        factory,
        fetch,
        JULY_2008,
        JULY_2008,
        feeds=["irb110", "irb130"],
        markets=["sii"],
    )
    assert again["requests"] == 0 and again["feeds"]["irb110"]["done_before"] == 1
    reapplied = run(
        factory,
        Fetcher({}),
        JULY_2008,
        JULY_2008,
        feeds=["irb110", "irb130"],
        markets=["sii"],
        reapply=True,
    )
    assert reapplied["requests"] == 0 and reapplied["changed"] == 0
    assert reapplied["feeds"]["irb110"]["unchanged"] == 2


def test_a_404_is_not_published_and_asked_again(factory):
    fetch = Fetcher({})
    month = date(2026, 11, 1)
    result = run(factory, fetch, month, month, feeds=["irb110"], markets=["sii"])
    counts = result["feeds"]["irb110"]
    assert (counts["not_published"], counts["failed"]) == (1, 0)
    assert result["status"] == "success"
    again = run(factory, fetch, month, month, feeds=["irb110"], markets=["sii"])
    assert again["requests"] == 1


def test_no_request_before_the_first_month(factory):
    fetch = Fetcher({})
    result = run(
        factory,
        fetch,
        date(2003, 6, 1),
        date(2003, 7, 1),
        feeds=["irb110"],
        markets=["sii"],
    )
    assert result["requests"] == 0 and result["feeds"]["irb110"]["not_published"] == 2


def test_a_wrong_month_fails_and_writes_nothing(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "1101", [date(2008, 8, 1)])
        db.commit()
    august = date(2008, 8, 1)
    fetch = Fetcher({url("irb110", "sii", august): IRB110_SII})
    result = run(factory, fetch, august, august, feeds=["irb110"], markets=["sii"])
    assert result["status"] == "partial"
    assert "資料年月" in result["feeds"]["irb110"]["failed_units"][0]["error"]
    with factory() as db:
        assert db.scalars(select(InsiderHoldingsMonthly)).all() == []
        run_row = db.scalar(select(IngestionRun))
        assert run_row.status == "failed"
        assert run_row.metadata_json["raw_payload_id"] is not None


def test_a_company_moved_board_that_month_is_found_on_the_other_one(factory):
    # The 2013-07 OTC report's 3105 has bars on TWSE only that month (as 6177,
    # in the TWSE report of the month it moved, #1129).
    with factory() as db:
        moved = add_instrument(db, "TWSE", "3105", [date(2013, 7, 30)])
        add_instrument(db, "TPEx", "5483", [date(2013, 7, 1)])
        add_instrument(db, "TPEx", "8299", [date(2013, 6, 28)])
        db.commit()
        moved_id = moved.id
    fetch = Fetcher({url("irb110", "otc", JULY_2013): IRB110_OTC_UTF16})
    result = run(
        factory, fetch, JULY_2013, JULY_2013, feeds=["irb110"], markets=["otc"]
    )
    counts = result["feeds"]["irb110"]
    assert (counts["written"], counts["cross_market"], counts["unmatched"]) == (2, 1, 1)
    with factory() as db:
        row = db.scalar(
            select(InsiderHoldingsMonthly).where(
                InsiderHoldingsMonthly.instrument_id == moved_id
            )
        )
        assert row.market == "otc"


def test_the_report_board_wins_when_both_have_bars(factory):
    with factory() as db:
        add_instrument(db, "TPEx", "1101", [date(2008, 7, 1)])
        listed = add_instrument(db, "TWSE", "1101", [date(2008, 7, 20)])
        db.commit()
        listed_id = listed.id
    fetch = Fetcher({url("irb110", "sii", JULY_2008): IRB110_SII})
    run(factory, fetch, JULY_2008, JULY_2008, feeds=["irb110"], markets=["sii"])
    with factory() as db:
        assert db.scalar(select(InsiderHoldingsMonthly.instrument_id)) == listed_id


def t56_key(market: str, month: date) -> tuple:
    return (ib.T56SB21_ENDPOINT, market, str(month.year - 1911), f"{month.month:02d}")


def backfill_at(factory, fetch, start, end, moment, **kwargs):
    with factory() as db:
        return ib.backfill(
            db,
            start,
            end,
            fetch=fetch,
            now=lambda: moment,
            sleep=lambda _s: None,
            monotonic=lambda: 1.0,
            **kwargs,
        )


def test_transfer_declarations_are_one_unit_a_month(factory):
    with factory() as db:
        for code in ("1101", "4414", "6452"):
            add_instrument(db, "TWSE", code, [date(2018, 6, 1), date(2018, 10, 1)])
        db.commit()
    fetch = Fetcher(
        {
            t56_key("sii", JUNE_2018): month_of(T56_2018, JUNE_2018),
            t56_key("sii", OCT_2018): month_of(T56_2018, OCT_2018),
            ib.T56SB21_ENDPOINT: T56_2001,  # the other months: no transfers
        }
    )
    result = run(
        factory,
        fetch,
        date(2018, 1, 1),
        date(2018, 12, 1),
        feeds=["t56sb21"],
        markets=["sii"],
    )
    counts = result["feeds"]["t56sb21"]
    assert result["requests"] == 12 and counts["success"] == 12
    assert [(form["smonth"], form["emonth"]) for _m, _u, form in fetch.calls] == [
        (f"{m:02d}", f"{m:02d}") for m in range(1, 13)
    ]
    assert (counts["written"], counts["no_transfer"]) == (5, 10)
    with factory() as db:
        keys = db.scalars(
            select(IngestionRun.request_key).order_by(IngestionRun.request_key)
        ).all()
        assert keys == [
            f"insider_backfill:t56sb21:sii:2018-{m:02d}" for m in range(1, 13)
        ]
        june = db.scalars(
            select(InsiderTransferDeclaration).where(
                InsiderTransferDeclaration.filed_date < OCT_2018
            )
        ).all()
        assert [(r.row_no, r.data_as_of) for r in june] == [(1, date(2018, 6, 15))]


def test_transfer_declarations_replace_the_month_asked_again(factory):
    with factory() as db:
        for code in ("1101", "4414"):
            add_instrument(db, "TWSE", code, [date(2018, 10, 1)])
        db.commit()
    key = t56_key("sii", OCT_2018)
    fetch = Fetcher({key: month_of(T56_2018, OCT_2018)})
    # 2018-10-31 12:20 Taipei: the month not over yet.
    in_october = datetime(2018, 10, 31, 4, 20)
    result = backfill_at(
        factory,
        fetch,
        OCT_2018,
        OCT_2018,
        in_october,
        feeds=["t56sb21"],
        markets=["sii"],
    )
    assert result["feeds"]["t56sb21"]["written"] == 4
    with factory() as db:
        rows = db.scalars(
            select(InsiderTransferDeclaration).order_by(
                InsiderTransferDeclaration.row_no
            )
        ).all()
        assert [r.row_no for r in rows] == [1, 2, 3, 4]
        assert all(r.data_as_of == r.filed_date for r in rows)
        assert {r.source for r in rows} == {"mops_t56sb21"}
        first_raw = rows[0].raw_payload_id
    # Asked before the month ended: asked again, the rows replaced.
    shorter = month_of(T56_2018, OCT_2018).replace(
        "總計：4筆".encode(), "總計：3筆".encode()
    )
    shorter = re.sub(
        rb"<tr class='(?:odd|even)'>(?:(?!</tr>).)*107/10/30&nbsp;(?:(?!</tr>).)*</tr>",
        b"",
        shorter,
        flags=re.S,
    )
    fetch.answers[key] = shorter
    november = datetime(2018, 11, 1, 4, 20)
    result = backfill_at(
        factory, fetch, OCT_2018, OCT_2018, november, feeds=["t56sb21"], markets=["sii"]
    )
    counts = result["feeds"]["t56sb21"]
    assert result["requests"] == 1
    assert (counts["inserted"], counts["removed"]) == (3, 4)
    with factory() as db:
        rows = db.scalars(select(InsiderTransferDeclaration)).all()
        assert len(rows) == 3 and first_raw not in {r.raw_payload_id for r in rows}
    # Asked after the month ended: done.
    again = run(factory, fetch, OCT_2018, OCT_2018, feeds=["t56sb21"], markets=["sii"])
    assert again["requests"] == 0 and again["feeds"]["t56sb21"]["done_before"] == 1


def test_half_an_answer_fails_the_month_and_writes_nothing(factory):
    with factory() as db:
        for code in ("1101", "4414"):
            add_instrument(db, "TWSE", code, [date(2018, 10, 1)])
        db.commit()
    month = month_of(T56_2018, OCT_2018)
    half = month[: month.index("<tr class='odd'>".encode(), 2 * len(month) // 5)]
    fetch = Fetcher({t56_key("sii", OCT_2018): half})
    result = run(factory, fetch, OCT_2018, OCT_2018, feeds=["t56sb21"], markets=["sii"])
    counts = result["feeds"]["t56sb21"]
    assert (counts["failed"], counts["written"]) == (1, 0)
    assert "no 總計" in counts["failed_units"][0]["error"]
    assert counts["failed_units"][0]["period"] == "2018-10"
    with factory() as db:
        assert db.scalars(select(InsiderTransferDeclaration)).all() == []
        run_row = db.scalar(select(IngestionRun))
        assert run_row.status == "failed"
        assert run_row.metadata_json["raw_payload_id"] is not None
    # A failed month is asked again.
    fetch.answers[t56_key("sii", OCT_2018)] = month
    again = run(factory, fetch, OCT_2018, OCT_2018, feeds=["t56sb21"], markets=["sii"])
    assert again["requests"] == 1 and again["feeds"]["t56sb21"]["written"] == 4


def test_repaired_rows_go_to_the_manifest(factory):
    with factory() as db:
        add_instrument(db, "TPEx", "4107", [date(2009, 1, 5)])
        db.commit()
    fetch = Fetcher({url("irb110", "otc", JAN_2009): CUT_CELL})
    result = run(factory, fetch, JAN_2009, JAN_2009, feeds=["irb110"], markets=["otc"])
    counts = result["feeds"]["irb110"]
    assert (counts["success"], counts["written"], counts["repaired_rows"]) == (1, 1, 1)
    with factory() as db:
        run_row = db.scalar(select(IngestionRun))
        assert run_row.metadata_json["repaired_rows"] == 1


# #1191: 2475's fake name made to start with digits, "91丙公司", so its cell
# reads "247591丙公司" (as the OTC 6741's did from 2021-05).
DIGIT_NAME = IRB110_SII.replace(b"<TD>2475", b"<TD>247591")


def test_a_name_starting_with_digits_keeps_its_six_digit_rest():
    parsed = ib.parse_irb("irb110", DIGIT_NAME, JULY_2008)
    assert set(parsed["rows"]) == {"1101", "2384", "247591"}
    assert parsed["six_digit_rests"] == {"247591": "丙公司"}


def split_run(factory, answer=DIGIT_NAME, feeds=("irb110",)):
    fetch = Fetcher({url(feed, "sii", JULY_2008): answer for feed in feeds})
    return run(factory, fetch, JULY_2008, JULY_2008, feeds=list(feeds), markets=["sii"])


def holdings_codes(factory):
    with factory() as db:
        return set(
            db.scalars(
                select(Instrument.symbol).join(
                    InsiderHoldingsMonthly,
                    InsiderHoldingsMonthly.instrument_id == Instrument.id,
                )
            )
        )


def test_a_six_digit_code_of_a_digit_name_is_read_as_its_first_four(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 7, 1)], name="91丙公司")
        db.commit()
    result = split_run(factory)
    counts = result["feeds"]["irb110"]
    assert (counts["written"], counts["code_split_rows"]) == (1, 1)
    assert counts["unmatched"] == 2
    assert holdings_codes(factory) == {"2475"}
    with factory() as db:
        meta = db.scalar(select(IngestionRun)).metadata_json
        assert (meta["code_split_rows"], meta["code_split_codes"]) == (1, ["2475"])
        assert "247591" not in meta["unmatched_codes"]
    reapplied = run(
        factory,
        Fetcher({}),
        JULY_2008,
        JULY_2008,
        feeds=["irb110"],
        markets=["sii"],
        reapply=True,
    )
    assert reapplied["changed"] == 0
    assert reapplied["feeds"]["irb110"]["code_split_rows"] == 1


def test_a_full_width_name_start_and_the_other_board_still_split(factory):
    # The report on TWSE, the 4-digit company's bars on TPEx that month.
    answer = IRB110_SII.replace(
        b"<TD>2475", b"<TD>247591".replace(b"91", "９１".encode("big5"))
    )
    with factory() as db:
        add_instrument(db, "TPEx", "2475", [date(2008, 7, 1)], name="91 丙公司")
        db.commit()
    counts = split_run(factory, answer)["feeds"]["irb110"]
    assert (counts["code_split_rows"], counts["cross_market"]) == (1, 1)


@pytest.mark.parametrize("barred", [True, False])
def test_a_six_digit_code_that_is_an_instrument_is_not_split(factory, barred):
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 7, 1)], name="91丙公司")
        add_instrument(
            db,
            "TWSE",
            "247591",
            [date(2008, 7, 1)] if barred else [date(2008, 6, 30)],
            name="91丙公司",
        )
        db.commit()
    counts = split_run(factory)["feeds"]["irb110"]
    assert counts["code_split_rows"] == 0
    assert holdings_codes(factory) == ({"247591"} if barred else set())


def test_no_split_without_a_bar_of_the_four_digit_code_that_month(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 8, 1)], name="91丙公司")
        db.commit()
    counts = split_run(factory)["feeds"]["irb110"]
    assert (counts["code_split_rows"], counts["written"]) == (0, 0)
    assert counts["unmatched"] == 3


def test_no_split_when_the_report_already_has_the_four_digit_code(factory):
    # 2384's cell made "247591乙公司": the report still has its 2475 row.
    answer = IRB110_SII.replace(b"<TD>2384", b"<TD>247591")
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 7, 1)], name="91乙公司")
        db.commit()
    counts = split_run(factory, answer)["feeds"]["irb110"]
    assert (counts["code_split_rows"], counts["written"]) == (0, 1)
    with factory() as db:
        meta = db.scalar(select(IngestionRun)).metadata_json
        assert "247591" in meta["unmatched_codes"]


@pytest.mark.parametrize("name", ["丙公司", "92丙公司", "9", "91乙公司"])
def test_no_split_when_the_names_do_not_begin_alike(factory, name):
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 7, 1)], name=name)
        db.commit()
    counts = split_run(factory)["feeds"]["irb110"]
    assert (counts["code_split_rows"], counts["written"]) == (0, 0)
    with factory() as db:
        meta = db.scalar(select(IngestionRun)).metadata_json
        assert "247591" in meta["unmatched_codes"]


def test_irb130_splits_the_same_way(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "2475", [date(2008, 7, 1)], name="91丙公司")
        db.commit()
    answers = {
        "irb110": DIGIT_NAME,
        "irb130": IRB130_SII.replace(b"<TD>2475", b"<TD>247591"),
    }
    fetch = Fetcher(
        {url(feed, "sii", JULY_2008): body for feed, body in answers.items()}
    )
    result = run(
        factory, fetch, JULY_2008, JULY_2008, feeds=list(answers), markets=["sii"]
    )
    assert [result["feeds"][f]["code_split_rows"] for f in answers] == [1, 1]


def add_year_unit(db, year_answer_rows, market="sii"):
    """A #1133 year unit of 2018 and its rows, as that run left them."""

    run = ib.IngestionRun(
        run_type=ib.RUN_TYPE,
        source="t56sb21",
        run_date=date(2018, 1, 1),
        status="success",
        request_key=f"insider_backfill:t56sb21:{market}:2018",
        data_as_of="2018",
        metadata_json={"market": market, "asked_on": "2019-01-05"},
    )
    db.add(run)
    db.flush()
    raw = ib.RawPayload(
        ingestion_run_id=run.id,
        source="mops",
        endpoint=ib.T56SB21_ENDPOINT,
        collected_at=datetime(2019, 1, 5),
    )
    db.add(raw)
    db.flush()
    run.metadata_json = {**run.metadata_json, "raw_payload_id": raw.id}
    symbols = {i.symbol: i.id for i in db.scalars(select(Instrument)).all()}
    for row_no, values in enumerate(year_answer_rows, start=1):
        values = dict(values, row_no=row_no)
        code = values.pop("code")
        db.add(
            InsiderTransferDeclaration(
                **values,
                instrument_id=symbols[code],
                market=market,
                source="mops_t56sb21",
                data_as_of=values["filed_date"],
                raw_payload_id=raw.id,
                collected_at=raw.collected_at,
            )
        )
    db.commit()
    return raw.id


def test_a_month_replaces_only_its_rows_of_a_1133_year_unit(factory):
    with factory() as db:
        for code in ("1101", "4414", "6452"):
            add_instrument(db, "TWSE", code, [date(2018, 6, 1), date(2018, 10, 1)])
        db.commit()
        year_rows = [
            *ib.parse_t56sb21(month_of(T56_2018, JUNE_2018), JUNE_2018)["rows"],
            *ib.parse_t56sb21(month_of(T56_2018, OCT_2018), OCT_2018)["rows"],
        ]
        year_raw = add_year_unit(db, year_rows)
        assert len(db.scalars(select(InsiderTransferDeclaration)).all()) == 5
    shorter = re.sub(
        rb"<tr class='(?:odd|even)'>(?:(?!</tr>).)*107/10/30&nbsp;(?:(?!</tr>).)*</tr>",
        b"",
        month_of(T56_2018, OCT_2018).replace(
            "總計：4筆".encode(), "總計：3筆".encode()
        ),
        flags=re.S,
    )
    fetch = Fetcher({t56_key("sii", OCT_2018): shorter})
    result = run(factory, fetch, OCT_2018, OCT_2018, feeds=["t56sb21"], markets=["sii"])
    counts = result["feeds"]["t56sb21"]
    assert result["requests"] == 1
    assert (counts["inserted"], counts["removed"]) == (3, 4)
    with factory() as db:
        rows = db.scalars(select(InsiderTransferDeclaration)).all()
        june = [r for r in rows if r.filed_date < OCT_2018]
        october = [r for r in rows if r.filed_date >= OCT_2018]
        assert [(r.raw_payload_id, r.filed_date) for r in june] == [
            (year_raw, date(2018, 6, 15))
        ]
        assert len(october) == 3 and year_raw not in {r.raw_payload_id for r in october}
        year_unit = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "insider_backfill:t56sb21:sii:2018"
            )
        )
        assert year_unit.status == "success"
        assert year_unit.metadata_json["raw_payload_id"] == year_raw
    # --reapply reads month units only: June has none, so nothing is asked or
    # changed, and the year unit is not read.
    reapplied = run(
        factory,
        Fetcher({ib.T56SB21_ENDPOINT: AssertionError("asked")}),
        JUNE_2018,
        OCT_2018,
        feeds=["t56sb21"],
        markets=["sii"],
        reapply=True,
    )
    counts = reapplied["feeds"]["t56sb21"]
    assert reapplied["requests"] == 0 and reapplied["changed"] == 0
    assert (counts["not_answered"], counts["reapplied"]) == (4, 1)
    with factory() as db:
        assert len(db.scalars(select(InsiderTransferDeclaration)).all()) == 4


def test_a_month_without_transfers_is_a_success_with_no_rows(factory):
    month = date(2001, 12, 1)
    result = run(factory, Fetcher({}), month, month, feeds=["t56sb21"])
    assert result["requests"] == 0  # before 2002
    month = date(2002, 1, 1)
    fetch = Fetcher({ib.T56SB21_ENDPOINT: T56_2001})
    result = run(factory, fetch, month, month, feeds=["t56sb21"], markets=["otc"])
    counts = result["feeds"]["t56sb21"]
    assert (counts["success"], counts["no_transfer"], counts["written"]) == (1, 1, 0)


def test_the_block_page_stops_the_feed(factory):
    page = "<html>FOR SECURITY REASONS, THIS PAGE CAN NOT BE ACCESSED!</html>".encode()
    fetch = Fetcher({ib.T56SB21_ENDPOINT: page})
    result = run(factory, fetch, date(2010, 1, 1), date(2012, 12, 1), feeds=["t56sb21"])
    counts = result["feeds"]["t56sb21"]
    assert result["requests"] == 1 and counts["blocked"]
    assert result["status"] == "partial"


def test_the_block_page_stops_only_t56sb21(factory):
    page = "<html>查詢過於頻繁</html>".encode()
    july = date(2008, 7, 1)
    fetch = Fetcher({ib.T56SB21_ENDPOINT: page, url("irb110", "sii", july): IRB110_SII})
    result = run(
        factory, fetch, date(2008, 1, 1), date(2008, 12, 1), feeds=["t56sb21", "irb110"]
    )
    assert result["feeds"]["t56sb21"]["requested"] == 1
    assert result["feeds"]["t56sb21"]["blocked"]
    # siis is another host: its 24 units are all asked.
    assert result["feeds"]["irb110"]["requested"] == 24
    assert result["feeds"]["irb110"]["success"] == 1
    assert result["aborted"] is None


def test_a_t56sb21_404_is_a_failure_not_unpublished(factory):
    result = run(
        factory,
        Fetcher({}),
        date(2010, 1, 1),
        date(2010, 1, 1),
        feeds=["t56sb21"],
        markets=["sii"],
    )
    counts = result["feeds"]["t56sb21"]
    assert (counts["not_published"], counts["failed"]) == (0, 1)
    assert "404" in counts["failed_units"][0]["error"]
    assert result["status"] == "partial"


def test_t56sb21_reapply_reads_the_stored_month_and_asks_nothing(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "6452", [date(2018, 6, 1)])
        db.commit()
    first = run(
        factory,
        Fetcher({ib.T56SB21_ENDPOINT: month_of(T56_2018, JUNE_2018)}),
        JUNE_2018,
        JUNE_2018,
        feeds=["t56sb21"],
        markets=["sii"],
    )
    assert first["feeds"]["t56sb21"]["written"] == 1
    with factory() as db:
        row = db.scalar(select(InsiderTransferDeclaration))
        row.method_shares_raw = "edited"
        db.commit()
    again = run(
        factory,
        Fetcher({ib.T56SB21_ENDPOINT: AssertionError("asked")}),
        JUNE_2018,
        JUNE_2018,
        feeds=["t56sb21"],
        markets=["sii"],
        reapply=True,
    )
    counts = again["feeds"]["t56sb21"]
    assert again["requests"] == 0 and counts["reapplied"] == 1
    assert (counts["updated"], counts["unchanged"], counts["inserted"]) == (1, 0, 0)
    with factory() as db:
        assert (
            db.scalar(select(InsiderTransferDeclaration.method_shares_raw))
            == "200,000 2,000,000"
        )


class _Response:
    def __init__(self, status, content=b"ok"):
        self.status_code, self.content = status, content


def _replay(monkeypatch, answers):
    calls = []

    def answer(*args, **kwargs):
        calls.append(args[0])
        item = answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Response(item)

    monkeypatch.setattr(ib.httpx, "get", answer)
    monkeypatch.setattr(ib.httpx, "post", answer)
    return calls


def test_fetch_retries_429_5xx_and_transport_errors_after_5_10_20_seconds(monkeypatch):
    import httpx

    slept = []
    calls = _replay(monkeypatch, [429, 502, httpx.ConnectError("reset"), 200])
    answer, retries = ib.fetch_official(
        "POST", ib.T56SB21_ENDPOINT, {"TYPEK": "sii"}, sleep=slept.append
    )
    assert (answer.status, retries) == (200, 3)
    assert slept == [5.0, 10.0, 20.0] and len(calls) == 4


def test_fetch_gives_up_after_the_retries_and_fails_other_statuses(monkeypatch):
    slept = []
    _replay(monkeypatch, [503, 503, 503, 503])
    with pytest.raises(sources.OfficialDataError, match="retry exhausted"):
        ib.fetch_official(
            "GET", "https://siis.twse.com.tw/x.HTM", None, sleep=slept.append
        )
    assert slept == [5.0, 10.0, 20.0]
    _replay(monkeypatch, [403])
    with pytest.raises(sources.OfficialDataError, match="answered 403"):
        ib.fetch_official(
            "GET", "https://siis.twse.com.tw/x.HTM", None, sleep=slept.append
        )
    _replay(monkeypatch, [404])
    answer, retries = ib.fetch_official(
        "GET", "https://siis.twse.com.tw/x.HTM", None, sleep=slept.append
    )
    assert (answer.status, retries) == (404, 0)


def test_failed_requests_in_a_row_stop_the_run(factory):
    fetch = Fetcher(
        {
            ib.request_of("irb110", m, d)[1]: OSError("down")
            for m in ("sii", "otc")
            for d in ib.periods(date(2010, 1, 1), date(2010, 12, 1))
        }
    )
    result = run(factory, fetch, date(2010, 1, 1), date(2010, 12, 1), feeds=["irb110"])
    assert result["requests"] == ib.ABORT_AFTER_FAILURES
    assert result["aborted"].startswith(
        "5 failed requests in a row to siis.twse.com.tw"
    )


def test_t56sb21_404s_in_a_row_stop_the_run(factory):
    result = run(
        factory,
        Fetcher({}),
        date(2010, 1, 1),
        date(2016, 12, 1),
        feeds=["t56sb21"],
        markets=["sii"],
    )
    assert result["requests"] == ib.ABORT_AFTER_FAILURES
    assert result["feeds"]["t56sb21"]["failed"] == ib.ABORT_AFTER_FAILURES
    assert result["aborted"].startswith(
        "5 failed requests in a row to mopsov.twse.com.tw"
    )


def test_requests_to_a_host_keep_the_interval_and_wait_out_the_quiet_hours(factory):
    clock = {"t": 0.0}
    moments = iter(
        [datetime(2026, 11, 6, 13, 20)]  # 21:20 Taipei: wait to 23:30
        + [datetime(2026, 11, 6, 15, 40)] * 10
    )
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        clock["t"] += seconds

    with factory() as db:
        ib.backfill(
            db,
            date(2010, 1, 1),
            date(2010, 2, 1),
            feeds=["irb110"],
            markets=["sii"],
            fetch=Fetcher({}),
            now=lambda: next(moments),
            sleep=sleep,
            monotonic=lambda: clock["t"],
        )
    assert slept[0] == (2 * 60 + 10) * 60
    assert slept[1:] == [ib.REQUEST_INTERVAL_SECONDS]


def test_the_tables_must_exist(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db, pytest.raises(ValueError, match="init-db"):
        ib.backfill(db, JULY_2008, JULY_2008, fetch=Fetcher({}), now=lambda: NOON)
    engine.dispose()


def test_the_post_form_asks_one_month():
    method, endpoint, form = ib.request_of("t56sb21", "otc", date(2008, 3, 1))
    assert (method, endpoint) == ("POST", ib.T56SB21_ENDPOINT)
    assert form == {
        "step": "1",
        "TYPEK": "otc",
        "year": "97",
        "smonth": "03",
        "emonth": "03",
        "sstep": "1",
        "firstin": "true",
    }
    assert ib.request_of("irb130", "sii", date(2013, 7, 1))[1] == (
        "https://siis.twse.com.tw/publish/sii/102IRB130_07.HTM"
    )


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        ["worker.cli", "insider", "backfill", "--start", "2008-07", "--end", "2008-07"],
    )
    monkeypatch.setattr(
        cli,
        "run_insider_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_command_holds_maintenance_and_the_backfill_floor():
    from worker import cli

    args = argparse.Namespace(command="insider", insider_command="backfill")
    assert cli.maintenance_guarded(args) == "insider backfill"
    assert cli.backfill_command(args) == "insider backfill"


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_three_empty_tables_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = next(name for name in REVISIONS if name.endswith("_insider_filings"))
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    tables = {
        "insider_holdings_monthly",
        "insider_pledges_monthly",
        "insider_transfer_declarations",
    }
    try:
        command.upgrade(config, revision)
        assert tables <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            for table in tables:
                assert (
                    connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                    == 0
                )
        command.downgrade(config, previous)
        assert not tables & set(inspect(engine).get_table_names())
        command.upgrade(config, revision)
        assert tables <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
