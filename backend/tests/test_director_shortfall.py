"""Directors' and supervisors' shareholding shortfall reports of the research DB (#1330).

The fixtures under ``fixtures/shortfall`` are written for these tests: the
layouts of the siis files of the #1326 and #1330 probes (2026-12-06/07), with
made-up company names and numbers:

- ``irb100_sii_9208``: Big5, 2003-08; 1101 (supervisors not short: a blank
  cell), 2384 (short on both, 未通知, a red row), 2475; header 全體監察.
- ``irb100_sii_9906``: 2010-06; header 全體監察人 (不包含獨立監察人); one row
  ``674191測試科`` (a name starting with digits, #1191).
- ``irb100_sii_11510_none``: 2026-10, the header and no company.
- ``irb100_otc_10506_word``: 2016-06, OTC, Word's layout (header 全體監察人).
- ``irb210_sii_10506``: 2016-06; 1101 three months, 2384 seven, 2475 and 9999
  over a year.
- ``irb210_otc_9710_word``: 2008-10, OTC, Word's layout; ``無`` in the empty
  columns and a note under the table.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import DirectorShortfallMonthly, IngestionRun, Instrument, MarketBar
from worker import insider_backfill as ib
from worker import sources

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "shortfall"


def load(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


IRB100_9208 = load("irb100_sii_9208.htm")
IRB100_9906 = load("irb100_sii_9906.htm")
IRB100_NONE = load("irb100_sii_11510_none.htm")
IRB100_WORD = load("irb100_otc_10506_word.htm")
IRB210_10506 = load("irb210_sii_10506.htm")
IRB210_WORD = load("irb210_otc_9710_word.htm")
AUG_2003 = date(2003, 8, 1)
JUNE_2010 = date(2010, 6, 1)
JUNE_2016 = date(2016, 6, 1)
OCT_2008 = date(2008, 10, 1)
OCT_2026 = date(2026, 10, 1)
# 2026-11-06 12:20 Taipei: outside the quiet hours and the even-hour margins.
NOON = datetime(2026, 11, 6, 4, 20)
FEEDS = ["irb100", "irb210"]


def big5(text: str) -> bytes:
    return text.encode("cp950")


def edited(content: bytes, old: str, new: str) -> bytes:
    text = content.decode("cp950")
    assert old in text
    return big5(text.replace(old, new, 1))


def cut(content: bytes, before: str) -> bytes:
    """The answer cut short just before the last ``before``."""

    text = content.decode("cp950")
    assert before in text
    return big5(text[: text.rindex(before)])


# --- parsers ----------------------------------------------------------------------


def test_irb100_reads_a_big5_file():
    parsed = ib.parse_irb100(IRB100_9208, AUG_2003)
    assert parsed["encoding"] == "cp950"
    assert parsed["data_as_of"] == date(2003, 9, 26)
    assert list(parsed["rows"]) == ["1101", "2384", "2475"]
    assert parsed["rows"]["2384"] == {
        "name": "測試電腦",
        "shares_issued": 175_000_000,
        "director_required": 13_125_000,
        "director_held": 220_500,
        "director_representative_custody": 100_000,
        "director_trust": 4_500,
        "director_shortfall": 12_800_000,
        "supervisor_required": 1_312_500,
        "supervisor_held": 220_500,
        "supervisor_representative_custody": 0,
        "supervisor_trust": 0,
        "supervisor_shortfall": 1_092_000,
        "notified": "未通知",
    }
    # A blank cell is NULL, a 0 stays 0.
    first = parsed["rows"]["1101"]
    assert first["supervisor_shortfall"] is None
    assert first["director_trust"] == 0
    assert first["notified"] == "O.K"


def test_irb100_reads_words_layout():
    parsed = ib.parse_irb100(IRB100_WORD, JUNE_2016)
    assert parsed["data_as_of"] == date(2016, 7, 19)
    assert list(parsed["rows"]) == ["3086", "3207"]
    assert parsed["rows"]["3086"]["director_shortfall"] == 4_428_918
    assert parsed["rows"]["3086"]["supervisor_shortfall"] == 22_522
    assert parsed["rows"]["3207"]["supervisor_shortfall"] is None


def test_irb100_reads_the_other_supervisor_header_and_keeps_a_six_digit_rest():
    parsed = ib.parse_irb100(IRB100_9906, JUNE_2010)
    assert list(parsed["rows"]) == ["674191"]
    assert parsed["six_digit_rests"] == {"674191": "測試科"}
    assert parsed["rows"]["674191"]["director_shortfall"] is None


def test_irb100_header_without_companies_is_a_month_of_none():
    parsed = ib.parse_irb100(IRB100_NONE, OCT_2026)
    assert parsed["rows"] == {}
    assert parsed["data_as_of"] == date(2026, 11, 19)


def test_irb210_reads_its_columns():
    parsed = ib.parse_irb210(IRB210_10506, JUNE_2016)
    assert parsed["data_as_of"] == date(2016, 7, 21)
    assert parsed["rows"] == {
        "1101": {
            "name": "測試水泥",
            "consecutive_months": 3,
            "consecutive_over_year": False,
        },
        "2384": {
            "name": "測試電腦",
            "consecutive_months": 7,
            "consecutive_over_year": False,
        },
        "2475": {
            "name": "測試光電",
            "consecutive_months": None,
            "consecutive_over_year": True,
        },
        "9999": {
            "name": "測試未上市",
            "consecutive_months": None,
            "consecutive_over_year": True,
        },
    }


def test_irb210_reads_words_layout_with_none_in_the_empty_columns():
    parsed = ib.parse_irb210(IRB210_WORD, OCT_2008)
    assert parsed["data_as_of"] == date(2008, 11, 18)
    assert {code: v["consecutive_months"] for code, v in parsed["rows"].items()} == {
        "1111": 3,
        "2222": 3,
        "3333": 4,
    }


def test_irb210_companies_split_by_words_paragraphs_too():
    split = edited(IRB210_WORD, "1111 測試甲<br>", "1111 測試甲</p><p class=MsoNormal>")
    parsed = ib.parse_irb210(split, OCT_2008)
    assert set(parsed["rows"]) == {"1111", "2222", "3333"}
    assert parsed["rows"]["1111"]["name"] == "測試甲"


def test_irb210_spans_cross_the_year():
    assert ib.irb210_period(JUNE_2016, 3) == "105/04-06"
    assert ib.irb210_period(JUNE_2016, 7) == "104/12-105/06"
    assert ib.irb210_period(date(2009, 1, 1), 3) == "97/11-98/01"


# --- the official files' broken layouts (#1364) ----------------------------------

# 1101's row without its </TR>, the next <tr> right after it (the listed board's
# 2007-04, 2008-04, 2018-05 and the OTC 2025-04).
UNCLOSED = edited(
    IRB100_9208,
    "<TD>O.K</TD>\n</TR>\n<tr style='color:red;'>",
    "<TD>O.K</TD>\n<tr style='color:red;'>",
)
# The data table without its </TABLE>, the notes' table right after the last
# company (the OTC 2007-06): its <TH> rows are read into the data table.
NOTES = (
    "<TR><TH align=left>註：１．本表係依各公司網路申報資料彙總編製,僅供參考.</TH></TR>"
    "<TR><TH align=left>　　２．本表未包含獨立董事、監察人實際持有股數資料.</TH></TR>"
)
UNENDED = edited(
    IRB100_9208,
    "</TABLE>\n<TABLE BORDER=0>\n"
    "<TR><TD>註：１．本表係依各公司網路申報資料彙總編製,僅供參考.</TD></TR>",
    f"<TABLE BORDER=0>{NOTES}",
)
# Word's smart tag around 資料日期's day (the OTC 2013-06 of both reports).
IRB100_TAGGED = edited(
    IRB100_9208,
    "資 料 日 期 :92/09/26",
    '資 料 日 期<span lang=EN-US> :<st1:chsdate Year="92" Month="9"\n'
    'Day="26" IsLunarDate="False" IsROCDate="False" w:st="on">92/09/26'
    "</st1:chsdate><o:p></o:p></span>",
)
IRB210_TAGGED = edited(
    IRB210_10506,
    "資料日期 :105/07/21",
    '資料日期<span lang=EN-US> :<st1:chsdate IsROCDate="False"\n'
    'IsLunarDate="False" Day="21" Month="7" Year="105" w:st="on">105/07/21'
    "</st1:chsdate><span style='mso-spacerun:yes'>&nbsp; </span></span>",
)


def test_irb100_a_row_without_its_end_ends_where_the_next_row_starts():
    whole = ib.parse_irb100(IRB100_9208, AUG_2003)
    assert whole["unclosed_rows"] == 0
    parsed = ib.parse_irb100(UNCLOSED, AUG_2003)
    assert parsed["rows"] == whole["rows"]
    assert parsed["rows"]["1101"]["notified"] == "O.K"
    assert parsed["rows"]["2384"]["director_shortfall"] == 12_800_000
    assert parsed["unclosed_rows"] == 1
    # A bare <tr> right before a company's is no row (the listed board's 2013-05).
    bare = edited(IRB100_9208, "<tr><TD nowrap>2475", "<tr>\n<tr><TD nowrap>2475")
    parsed = ib.parse_irb100(bare, AUG_2003)
    assert parsed["rows"] == whole["rows"]
    assert parsed["unclosed_rows"] == 1


def test_irb100_reads_the_notes_after_the_last_company_as_no_rows():
    parsed = ib.parse_irb100(UNENDED, AUG_2003)
    assert parsed["rows"] == ib.parse_irb100(IRB100_9208, AUG_2003)["rows"]
    assert (parsed["note_rows"], parsed["unclosed_rows"]) == (2, 0)
    assert ib.parse_irb100(IRB100_9208, AUG_2003)["note_rows"] == 0


def test_irb100_and_irb210_read_a_data_day_in_words_smart_tag():
    parsed = ib.parse_irb100(IRB100_TAGGED, AUG_2003)
    assert parsed["data_as_of"] == date(2003, 9, 26)
    assert parsed["tagged_data_day"] is True
    assert parsed["rows"] == ib.parse_irb100(IRB100_9208, AUG_2003)["rows"]
    parsed = ib.parse_irb210(IRB210_TAGGED, JUNE_2016)
    assert parsed["data_as_of"] == date(2016, 7, 21)
    assert parsed["tagged_data_day"] is True
    assert parsed["rows"] == ib.parse_irb210(IRB210_10506, JUNE_2016)["rows"]
    assert ib.parse_irb210(IRB210_10506, JUNE_2016)["tagged_data_day"] is False


@pytest.mark.parametrize(
    "feed, content, month, error",
    [
        # Two companies in one <tr> with no <tr> between them: a row of 26.
        (
            "irb100",
            edited(
                IRB100_9208,
                "<TD>O.K</TD>\n</TR>\n<tr style='color:red;'>",
                "<TD>O.K</TD>\n",
            ),
            AUG_2003,
            "a row of 26 cells",
        ),
        # An empty row closed by its </tr> is still a row of none.
        (
            "irb100",
            edited(
                IRB100_9208, "<tr><TD nowrap>2475", "<tr></tr>\n<tr><TD nowrap>2475"
            ),
            AUG_2003,
            "a row of 0 cells",
        ),
        # The notes' rows among the companies are no notes under the table.
        (
            "irb100",
            edited(IRB100_9208, "<tr><TD nowrap>2475", f"{NOTES}\n<tr><TD nowrap>2475"),
            AUG_2003,
            "a row of 0 cells",
        ),
        # <TH> rows after the last company not starting with 註 are not notes.
        (
            "irb100",
            edited(UNENDED, "註：１．", "合計："),
            AUG_2003,
            "a row of 0 cells",
        ),
        # A company after the notes: they are not under the table.
        (
            "irb100",
            edited(
                UNENDED,
                NOTES,
                NOTES + "<tr><TD nowrap>9999測試</TD>" + "<TD>1</TD>" * 12 + "</tr>",
            ),
            AUG_2003,
            "a row of 0 cells",
        ),
        # 資料日期 in a smart tag is still to be after the month.
        (
            "irb100",
            edited(IRB100_TAGGED, "92/09/26</st1", "92/08/29</st1"),
            AUG_2003,
            "is not after 2003-08",
        ),
        (
            "irb210",
            edited(IRB210_TAGGED, "105/07/21</st1", "105/06/30</st1"),
            JUNE_2016,
            "is not after 2016-06",
        ),
        # A smart tag around something else than a date is still no 資料日期.
        (
            "irb210",
            edited(IRB210_TAGGED, "105/07/21</st1", "105年7月21日</st1"),
            JUNE_2016,
            "no 資料日期",
        ),
    ],
)
def test_a_broken_layout_beyond_the_three_fails_whole(feed, content, month, error):
    with pytest.raises(ib.LayoutError, match=error):
        ib.parse_shortfall(feed, content, month)


def test_the_irb110_feeds_do_not_read_words_smart_tag():
    # The smart tags are read through for IRB100 and IRB210 only (#1364).
    with pytest.raises(ib.LayoutError, match="no 資料日期"):
        ib._siis_text("irb100", IRB100_TAGGED, AUG_2003)


@pytest.mark.parametrize(
    "feed, content, month, error",
    [
        ("irb100", IRB100_9208, date(2003, 9, 1), "資料年月"),
        ("irb210", IRB210_10506, date(2016, 7, 1), "資料年月"),
        ("irb210", IRB100_9208, AUG_2003, "not an IRB210 file"),
        ("irb100", IRB210_10506, JUNE_2016, "not an IRB100 file"),
        (
            "irb100",
            edited(IRB100_9208, "資 料 日 期 :92/09/26", ""),
            AUG_2003,
            "no 資料日期",
        ),
        (
            "irb100",
            edited(IRB100_9208, "<TD>本人實際持有股數</TD>", "<TD>本人持有股數</TD>"),
            AUG_2003,
            "unknown columns",
        ),
        (
            "irb100",
            edited(IRB100_9208, "(不包含獨立董事)", "(含獨立董事)"),
            AUG_2003,
            "unknown columns",
        ),
        (
            "irb100",
            edited(IRB100_9208, "13,438,992", "13.438.992"),
            AUG_2003,
            "unreadable share count",
        ),
        (
            "irb100",
            edited(IRB100_9208, "<TD>O.K</TD>", ""),
            AUG_2003,
            "a row of 12 cells",
        ),
        (
            "irb100",
            edited(IRB100_9208, "2475測試光電", "1101測試光電"),
            AUG_2003,
            "listed twice",
        ),
        (
            "irb210",
            edited(IRB210_10506, "105/04-06", "105/03-05"),
            JUNE_2016,
            "unknown columns",
        ),
        (
            "irb210",
            edited(IRB210_10506, "逾1年以上", "逾2年以上"),
            JUNE_2016,
            "unknown columns",
        ),
        (
            "irb210",
            edited(IRB210_10506, "9999 測試未上市", "2384 測試電腦"),
            JUNE_2016,
            "listed twice",
        ),
        (
            "irb210",
            edited(IRB210_10506, "9999 測試未上市", "測試未上市"),
            JUNE_2016,
            "unreadable company",
        ),
        (
            "irb210",
            edited(IRB210_10506, "<TH NOWRAP>連續不足<br>逾1年以上<br></TH>", ""),
            JUNE_2016,
            "expected 2 x 12",
        ),
        # Two companies without the break between them (review of #1331).
        (
            "irb210",
            edited(IRB210_10506, "2475 測試光電<br>", "2475 測試光電"),
            JUNE_2016,
            "two companies on one line",
        ),
        (
            "irb210",
            edited(IRB210_WORD, "1111 測試甲<br>", "1111 測試甲"),
            OCT_2008,
            "two companies on one line",
        ),
        # An answer cut short: no </table> after the data table.
        (
            "irb100",
            cut(IRB100_9208, "<TD nowrap>2384"),
            AUG_2003,
            "cut short",
        ),
        (
            "irb100",
            cut(IRB100_NONE, "</TABLE>\n<TABLE BORDER=0>"),
            OCT_2026,
            "cut short",
        ),
        (
            "irb210",
            cut(IRB210_10506, "</TABLE>"),
            JUNE_2016,
            "cut short",
        ),
        # 資料日期 inside the month would look ahead.
        (
            "irb100",
            edited(IRB100_9208, "資 料 日 期 :92/09/26", "資 料 日 期 :92/08/29"),
            AUG_2003,
            "is not after 2003-08",
        ),
        (
            "irb210",
            edited(IRB210_10506, "資料日期 :105/07/21", "資料日期 :105/06/30"),
            JUNE_2016,
            "is not after 2016-06",
        ),
    ],
)
def test_a_file_off_the_layout_fails_whole(feed, content, month, error):
    with pytest.raises(ib.LayoutError, match=error):
        ib.parse_shortfall(feed, content, month)


def test_the_urls_are_the_irb110_ones_with_their_report():
    assert ib.request_of("irb100", "otc", JUNE_2016) == (
        "GET",
        "https://siis.twse.com.tw/publish/otc/105IRB100_06.HTM",
        None,
    )
    assert ib.request_of("irb210", "sii", AUG_2003)[1] == (
        "https://siis.twse.com.tw/publish/sii/92IRB210_08.HTM"
    )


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
    """Answers each url with its bytes (404 when not given)."""

    def __init__(self, answers):
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, method, url, form, *, sleep):
        self.calls.append(url)
        answer = self.answers.get(url)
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


def rows_of(db, source):
    return {
        row.symbol: row
        for row in db.scalars(
            select(DirectorShortfallMonthly).where(
                DirectorShortfallMonthly.source == source
            )
        )
    }


def unit(db, feed, market, month):
    key = f"insider_backfill:{feed}:{market}:{month:%Y-%m}"
    return db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))


def test_both_reports_are_written_and_a_rerun_asks_and_writes_nothing(factory):
    june = [date(2016, 6, 1), date(2016, 6, 30)]
    with factory() as db:
        add_instrument(db, "TWSE", "1101", june)
        add_instrument(db, "TWSE", "2384", june)
        # 2475 has no bar in June 2016 (delisted before): kept, instrument NULL.
        add_instrument(db, "TWSE", "2475", [date(2015, 1, 5)])
        db.commit()
    fetch = Fetcher(
        {
            url("irb100", "sii", JUNE_2016): edited(
                edited(IRB100_9208, "資 料 年 月 : 9208", "資 料 年 月 : 10506"),
                "資 料 日 期 :92/09/26",
                "資 料 日 期 :105/07/21",
            ),
            url("irb210", "sii", JUNE_2016): IRB210_10506,
        }
    )
    result = run(factory, fetch, JUNE_2016, JUNE_2016, feeds=FEEDS, markets=["sii"])
    assert result["status"] == "success" and result["requests"] == 2
    assert result["feeds"]["irb100"]["written"] == 3
    assert result["feeds"]["irb100"]["unmatched"] == 1
    assert result["feeds"]["irb210"]["written"] == 4
    assert result["feeds"]["irb210"]["unmatched"] == 2
    with factory() as db:
        irb100 = rows_of(db, "siis_irb100")
        assert set(irb100) == {"1101", "2384", "2475"}
        assert irb100["2475"].instrument_id is None
        assert irb100["2475"].name == "測試光電"
        assert irb100["2384"].instrument_id is not None
        assert irb100["2384"].director_shortfall == 12_800_000
        assert irb100["2384"].notified == "未通知"
        assert irb100["1101"].supervisor_shortfall is None
        assert irb100["1101"].consecutive_3m is None
        assert {r.period_month for r in irb100.values()} == {JUNE_2016}
        assert {r.data_as_of for r in irb100.values()} == {date(2016, 7, 21)}
        assert {r.market for r in irb100.values()} == {"sii"}
        assert all(r.raw_payload_id for r in irb100.values())
        irb210 = rows_of(db, "siis_irb210")
        assert set(irb210) == {"1101", "2384", "2475", "9999"}
        assert irb210["2384"].consecutive_months == 7
        assert irb210["9999"].consecutive_over_year is True
        assert irb210["9999"].instrument_id is None
        assert {r.consecutive_3m for r in irb210.values()} == {True}
        assert {r.shares_issued for r in irb210.values()} == {None}
        assert {r.data_as_of for r in irb210.values()} == {date(2016, 7, 21)}
        manifest = unit(db, "irb210", "sii", JUNE_2016)
        assert manifest.status == "success" and manifest.records == 4
        assert manifest.metadata_json["unmatched_codes"] == ["2475", "9999"]
        assert manifest.metadata_json["empty"] is False
    again = run(factory, fetch, JUNE_2016, JUNE_2016, feeds=FEEDS, markets=["sii"])
    assert again["requests"] == 0 and again["changed"] == 0
    assert again["feeds"]["irb100"]["done_before"] == 1
    reapplied = run(
        factory,
        Fetcher({}),
        JUNE_2016,
        JUNE_2016,
        feeds=FEEDS,
        markets=["sii"],
        reapply=True,
    )
    assert reapplied["requests"] == 0 and reapplied["changed"] == 0
    assert reapplied["feeds"]["irb210"]["unchanged"] == 4
    assert len(fetch.calls) == 2


def test_words_otc_file_is_written(factory):
    with factory() as db:
        add_instrument(db, "TPEx", "3086", [date(2016, 6, 15)])
        db.commit()
    fetch = Fetcher({url("irb100", "otc", JUNE_2016): IRB100_WORD})
    result = run(
        factory, fetch, JUNE_2016, JUNE_2016, feeds=["irb100"], markets=["otc"]
    )
    assert result["feeds"]["irb100"]["written"] == 2
    with factory() as db:
        rows = rows_of(db, "siis_irb100")
        assert rows["3086"].market == "otc" and rows["3086"].instrument_id
        assert rows["3207"].instrument_id is None


def test_a_month_of_no_company_is_a_success_of_none(factory):
    fetch = Fetcher({url("irb100", "sii", OCT_2026): IRB100_NONE})
    result = run(factory, fetch, OCT_2026, OCT_2026, feeds=["irb100"], markets=["sii"])
    counts = result["feeds"]["irb100"]
    assert (counts["success"], counts["empty"], counts["written"]) == (1, 1, 0)
    with factory() as db:
        manifest = unit(db, "irb100", "sii", OCT_2026)
        assert manifest.status == "success" and manifest.records == 0
        assert manifest.metadata_json["empty"] is True
    again = run(factory, fetch, OCT_2026, OCT_2026, feeds=["irb100"], markets=["sii"])
    assert again["requests"] == 0


def test_a_404_is_not_published_and_asked_again(factory):
    fetch = Fetcher({})
    result = run(factory, fetch, AUG_2003, AUG_2003, feeds=FEEDS, markets=["sii"])
    for feed in FEEDS:
        counts = result["feeds"][feed]
        assert (counts["not_published"], counts["failed"], counts["empty"]) == (
            1,
            0,
            0,
        )
    assert result["status"] == "success"
    with factory() as db:
        manifest = unit(db, "irb210", "sii", AUG_2003)
        assert manifest.status == "not_published"
        assert manifest.metadata_json["status_code"] == 404
    again = run(factory, fetch, AUG_2003, AUG_2003, feeds=FEEDS, markets=["sii"])
    assert again["requests"] == 2


def test_no_request_before_2003_08(factory):
    fetch = Fetcher({})
    result = run(
        factory, fetch, date(2003, 6, 1), date(2003, 7, 1), feeds=FEEDS, markets=["sii"]
    )
    assert result["requests"] == 0


def test_a_file_off_the_layout_fails_and_writes_nothing(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "1101", [date(2016, 6, 1)])
        db.commit()
    fetch = Fetcher(
        {
            url("irb210", "sii", JUNE_2016): edited(
                IRB210_10506, "105/04-06", "105/03-05"
            )
        }
    )
    result = run(
        factory, fetch, JUNE_2016, JUNE_2016, feeds=["irb210"], markets=["sii"]
    )
    assert result["status"] == "partial"
    assert result["feeds"]["irb210"]["failed_units"][0]["period"] == "2016-06"
    with factory() as db:
        assert db.scalars(select(DirectorShortfallMonthly)).all() == []
        manifest = unit(db, "irb210", "sii", JUNE_2016)
        assert manifest.status == "failed"
        assert manifest.metadata_json["raw_payload_id"] is not None
    # A failed month is asked again.
    again = run(factory, fetch, JUNE_2016, JUNE_2016, feeds=["irb210"], markets=["sii"])
    assert again["requests"] == 1


def test_the_broken_layouts_failed_before_are_reapplied_with_their_counts(
    factory, monkeypatch
):
    # The three of #1364 as the reader before it took them: failed, raw kept.
    fetch = Fetcher(
        {
            url("irb100", "sii", AUG_2003): UNCLOSED,
            url("irb100", "otc", AUG_2003): UNENDED,
            url("irb210", "sii", JUNE_2016): IRB210_TAGGED,
        }
    )
    reader = ib.parse_shortfall

    def before_1364(feed, content, month):
        raise ib.LayoutError("a row of 26 cells")

    monkeypatch.setattr(ib, "parse_shortfall", before_1364)
    first = run(
        factory, fetch, AUG_2003, JUNE_2016, feeds=FEEDS, markets=["sii", "otc"]
    )
    assert first["status"] == "partial"
    assert sum(first["feeds"][feed]["failed"] for feed in FEEDS) == 3
    monkeypatch.setattr(ib, "parse_shortfall", reader)
    asked = len(fetch.calls)
    result = run(
        factory,
        Fetcher({}),
        AUG_2003,
        JUNE_2016,
        feeds=FEEDS,
        markets=["sii", "otc"],
        reapply=True,
    )
    assert result["status"] == "success" and result["requests"] == 0
    assert len(fetch.calls) == asked
    irb100, irb210 = result["feeds"]["irb100"], result["feeds"]["irb210"]
    assert (irb100["success"], irb100["inserted"]) == (2, 6)
    assert (irb100["unclosed_rows"], irb100["note_rows"]) == (1, 2)
    assert (irb210["success"], irb210["inserted"], irb210["tagged_data_day"]) == (
        1,
        4,
        1,
    )
    with factory() as db:
        manifest = unit(db, "irb100", "otc", AUG_2003)
        assert manifest.status == "success" and manifest.records == 3
        assert manifest.metadata_json["note_rows"] == 2
        assert unit(db, "irb100", "sii", AUG_2003).metadata_json["unclosed_rows"] == 1
        assert unit(db, "irb210", "sii", JUNE_2016).metadata_json["tagged_data_day"]
    again = run(
        factory,
        Fetcher({}),
        AUG_2003,
        JUNE_2016,
        feeds=FEEDS,
        markets=["sii", "otc"],
        reapply=True,
    )
    assert again["changed"] == 0 and again["requests"] == 0


def test_a_six_digit_code_of_a_digit_name_is_read_as_its_first_four(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "6741", [date(2010, 6, 1)], name="91測試科技")
        db.commit()
    fetch = Fetcher({url("irb100", "sii", JUNE_2010): IRB100_9906})
    result = run(
        factory, fetch, JUNE_2010, JUNE_2010, feeds=["irb100"], markets=["sii"]
    )
    assert result["feeds"]["irb100"]["code_split_rows"] == 1
    with factory() as db:
        rows = rows_of(db, "siis_irb100")
        assert list(rows) == ["6741"]
        assert rows["6741"].instrument_id is not None
        assert rows["6741"].name == "91測試科"


def test_a_company_in_both_boards_reports_keeps_both_rows(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "1101", [date(2016, 6, 1)])
        db.commit()
    answer = IRB210_10506
    fetch = Fetcher(
        {
            url("irb210", "sii", JUNE_2016): answer,
            url("irb210", "otc", JUNE_2016): answer,
        }
    )
    result = run(factory, fetch, JUNE_2016, JUNE_2016, feeds=["irb210"])
    assert result["feeds"]["irb210"]["cross_market"] == 1
    with factory() as db:
        markets = db.scalars(
            select(DirectorShortfallMonthly.market).where(
                DirectorShortfallMonthly.symbol == "1101"
            )
        ).all()
        assert sorted(markets) == ["otc", "sii"]


def test_the_irb110_feeds_still_skip_the_new_ones(factory):
    # The default runs all five feeds; IRB110 rows and keys are as before.
    fetch = Fetcher({})
    result = run(factory, fetch, AUG_2003, AUG_2003, markets=["sii"])
    assert set(result["feeds"]) == {"irb110", "irb130", "t56sb21", "irb100", "irb210"}
    assert any(call.endswith("92IRB110_08.HTM") for call in fetch.calls)
    assert any(call.endswith("92IRB100_08.HTM") for call in fetch.calls)


# --- the command ----------------------------------------------------------------------


def test_the_command_takes_the_new_feeds_and_refuses_without_the_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "insider",
            "backfill",
            "--start",
            "2003-08",
            "--end",
            "2003-08",
            "--feed",
            "irb100",
            "--feed",
            "irb210",
        ],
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


def test_the_command_passes_the_feeds_on(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "success"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_insider_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        ["worker.cli", "insider", "backfill", "--start", "2003-08", "--end", "2026-11"]
        + ["--feed", "irb100", "--feed", "irb210", "--reapply"],
    )
    cli.main()
    assert (seen["first"], seen["last"]) == ("2003-08", "2026-11")
    assert seen["feeds"] == ["irb100", "irb210"] and seen["reapply"] is True
    args = argparse.Namespace(command="insider", insider_command="backfill")
    monkeypatch.undo()
    assert cli.maintenance_guarded(args) == "insider backfill"


def test_the_tables_must_exist(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db, pytest.raises(ValueError, match="init-db"):
        ib.backfill(
            db,
            AUG_2003,
            AUG_2003,
            feeds=["irb100"],
            fetch=Fetcher({}),
            now=lambda: NOON,
        )
    engine.dispose()


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_the_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations

    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    table = "director_shortfall_monthly"
    try:
        command.upgrade(config, "0062_director_shortfall")
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
        indexes = {index["name"] for index in inspect(engine).get_indexes(table)}
        assert {
            "ix_director_shortfall_monthly_instrument_id",
            "ix_director_shortfall_monthly_raw_payload_id",
        } <= indexes
        command.downgrade(config, "0061_securities_lending_trades")
        assert table not in inspect(engine).get_table_names()
        command.upgrade(config, "0062_director_shortfall")
        assert table in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_and_the_model_have_one_schema(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    upgrade_database(engine)
    table = DirectorShortfallMonthly.__table__
    try:
        inspector = inspect(engine)
        columns = {
            column["name"]: (str(column["type"]), column["nullable"])
            for column in inspector.get_columns(table.name)
        }
        model = {
            column.name: (str(column.type), column.nullable) for column in table.columns
        }
        assert columns == model
        indexes = {
            index["name"]: (tuple(index["column_names"]), bool(index["unique"]))
            for index in inspector.get_indexes(table.name)
        }
        assert indexes == {
            index.name: (tuple(c.name for c in index.columns), bool(index.unique))
            for index in table.indexes
        }
        uniques = {
            constraint["name"]: tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints(table.name)
        }
        assert uniques == {
            "uq_director_shortfall_monthly": (
                "period_month",
                "source",
                "market",
                "symbol",
            )
        }
        foreign = {
            (tuple(key["constrained_columns"]), key["referred_table"])
            for key in inspector.get_foreign_keys(table.name)
        }
        assert foreign == {
            (("instrument_id",), "instruments"),
            (("raw_payload_id",), "raw_payloads"),
        }
    finally:
        engine.dispose()
