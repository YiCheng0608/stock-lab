"""Monthly revenue of delisted and transferred companies in the research database (Issue #782).

The single-company page fixtures are the #781 AC-2 probe's answers
(requests 1 and 2: 2384 勝華, still 公開發行; 2475 華映, not), trimmed of
their trailing script and blank space.  The tests compare the parsed values
with the page's own cells instead of spelling the amounts out.

The #854 fixtures are answers of run 8795 in the research DB (2026-11-20),
trimmed the same way: 1258 其祥-KY 112/05 「外國發行人免申報本項資訊」, 3682
亞太電 112/12 「該 3682 上市公司已下市！」, 5371 中光電 115/08
「資料庫中查無需求資料。」 and 1592 英瑞-KY 110/06, the KY table with a NT$
and a functional currency column.
"""

from __future__ import annotations

import json
import socket
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import IngestionRun, Instrument, MarketBar, MonthlyRevenue, RawPayload
from app.raw_paths import payload_file, read_raw_bytes
from worker import monthly_revenue_company as mc
from worker import sources
from worker.monthly_revenue import Month

PAGES = Path(__file__).resolve().parent / "fixtures" / "mops_t05st10"
FOUND_HTML = (PAGES / "2384_103_06.html").read_text(encoding="utf-8")
NOT_PUBLIC_HTML = (PAGES / "2475_103_06_not_public.html").read_text(encoding="utf-8")
FOREIGN_EXEMPT_HTML = (PAGES / "1258_112_05_foreign_exempt.html").read_text(
    encoding="utf-8"
)
DELISTED_HTML = (PAGES / "3682_112_12_delisted.html").read_text(encoding="utf-8")
NO_DATA_HTML = (PAGES / "5371_115_08_no_data.html").read_text(encoding="utf-8")
DUAL_HTML = (PAGES / "1592_110_06_dual_currency.html").read_text(encoding="utf-8")
JUNE_2021 = Month(2021, 6)
JUNE_2014 = Month(2014, 6)
# 2026-11-06 12:00 Taipei: outside the quiet hours.
NOW = datetime(2026, 11, 6, 4, 0)


def found_page(code: str, month: Month) -> str:
    """The 2384 page as the answer for ``code`` and ``month``."""

    roc = f"{month.year - 1911}{month.month:02d}"
    return (
        FOUND_HTML.replace("value='2384'", f"value='{code}'")
        .replace("value='10306'", f"value='{roc}'")
        .replace("民國103年06月", f"民國{month.year - 1911}年{month.month:02d}月")
    )


def not_public_page(code: str) -> str:
    return NOT_PUBLIC_HTML.replace("該 2475 公開", f"該 {code} 公開")


def delisted_page(code: str) -> str:
    return DELISTED_HTML.replace("該 3682 上市", f"該 {code} 上市")


# The fixed pages of #854 by the Fetcher answer that gives them.
FIXED_PAGES = {
    "foreign_exempt": lambda _code: FOREIGN_EXEMPT_HTML,
    "delisted_notice": delisted_page,
    "no_data": lambda _code: NO_DATA_HTML,
}


class Fetcher:
    """Answers each form by its code: ``found``, ``not_public``, a fixed page
    (``FIXED_PAGES``), a whole page or an error."""

    def __init__(self, answers: dict[str, str]):
        self.answers = answers
        self.forms: list[dict[str, str]] = []

    def __call__(self, form):
        self.forms.append(form)
        code = form["co_id"]
        month = Month(int(form["year"]) + 1911, int(form["month"]))
        answer = self.answers[code]
        if answer == "found":
            return found_page(code, month).encode("utf-8")
        if answer == "not_public":
            return not_public_page(code).encode("utf-8")
        if answer in FIXED_PAGES:
            return FIXED_PAGES[answer](code).encode("utf-8")
        if answer.startswith("<html>"):
            return answer.encode("utf-8")
        if answer == "empty":
            return b""
        raise sources.OfficialDataError(answer)

    @property
    def asked(self) -> list[tuple[str, str]]:
        return [
            (form["co_id"], f"{form['year']}/{form['month']}") for form in self.forms
        ]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, frozen_utcnow):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in company revenue tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    frozen_utcnow.at = NOW
    return frozen_utcnow


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def instrument(db, exchange, symbol, name, status, first=None, last=None):
    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=name,
        instrument_type="stock",
        status=status,
    )
    db.add(item)
    db.flush()
    for day in sorted({first, last} - {None}):
        db.add(
            MarketBar(
                instrument_id=item.id, trading_date=day, close=10.0, adj_close=10.0
            )
        )
    db.flush()
    return item


def revenue_row(db, item, month: Month, revenue=100.0, raw_id=None):
    if raw_id is None:
        raw = RawPayload(source="mops", endpoint="t21sc03", sha256="s")
        db.add(raw)
        db.flush()
        raw_id = raw.id
    row = MonthlyRevenue(
        instrument_id=item.id,
        revenue_month=month.first_day,
        revenue=revenue,
        prior_year_revenue=90.0,
        yoy=11.11,
        cumulative_revenue=revenue,
        announcement_date=month.next().first_day + timedelta(days=9),
        source="mops_t21sc03",
        raw_payload_id=raw_id,
        data_json={"TYPEK": "sii", "announcement_basis": "statutory_deadline"},
        data_as_of=month.last_day.isoformat(),
    )
    db.add(row)
    db.flush()
    return row


def months_of(db, item) -> dict[str, MonthlyRevenue]:
    return {
        row.revenue_month.strftime("%Y-%m"): row
        for row in db.scalars(
            select(MonthlyRevenue).where(MonthlyRevenue.instrument_id == item.id)
        )
    }


# --- months -------------------------------------------------------------------


SEPTEMBER_2026 = Month(2026, 9)


def test_the_months_run_from_13_months_before_the_first_bar_to_the_last():
    months = mc.revenue_months(date(2017, 5, 2), date(2019, 3, 14), SEPTEMBER_2026)
    # revenue_high_12's 12 months known on 2017-05-02, before 04's deadline:
    # 2016-04～2017-03.
    assert mc.LOOKBACK_MONTHS == 13
    assert months[0] == Month(2016, 4)
    assert months[-1] == Month(2019, 3)  # the last bar's month
    assert len(months) == 13 + 23


def test_the_months_start_no_earlier_than_2013_01():
    months = mc.revenue_months(date(2013, 6, 3), date(2014, 1, 6), SEPTEMBER_2026)
    assert months[0] == mc.FIRST_MONTH == Month(2013, 1)
    assert months[-1] == Month(2014, 1)


def test_the_months_stop_at_the_last_askable_month():
    months = mc.revenue_months(date(2026, 1, 5), date(2026, 11, 5), SEPTEMBER_2026)
    assert months[-1] == SEPTEMBER_2026


@pytest.mark.parametrize(
    "today, last",
    [
        # 10/10 is a Saturday, 10/12 the deadline; 11/10 is October's.
        (date(2026, 11, 6), Month(2026, 9)),
        (date(2026, 11, 10), Month(2026, 9)),  # on the deadline: not yet
        (date(2026, 11, 11), Month(2026, 10)),
        (date(2026, 10, 12), Month(2026, 8)),
        (date(2026, 10, 13), Month(2026, 9)),
    ],
)
def test_the_last_askable_month_is_past_its_deadline(factory, today, last):
    with factory() as db:
        assert mc.last_askable_month(db, today) == last


# --- the single-company page --------------------------------------------------


def test_the_2384_page_is_found_and_its_values_are_the_tables():
    page = mc.parse_company_page(FOUND_HTML, "2384", JUNE_2014)
    assert page.kind == mc.FOUND
    assert page.name == "勝華科技"
    assert page.company_kind == "公開發行公司"
    cells = page.cells
    assert set(cells) == {key for _label, key in mc.ROWS} | {"備註"}
    assert page.revenue == sources.parse_number(cells["本月"])
    assert page.prior_year_revenue == sources.parse_number(cells["去年同期"])
    assert page.cumulative_revenue == sources.parse_number(cells["本年累計"])
    assert page.yoy == sources.parse_number(cells["本月增減百分比"])
    # The table is consistent with itself: the change is this year less last.
    change = sources.parse_number(cells["本月增減金額"])
    assert page.revenue - page.prior_year_revenue == pytest.approx(change)
    total_change = sources.parse_number(cells["累計增減金額"])
    assert page.cumulative_revenue - sources.parse_number(
        cells["去年累計"]
    ) == pytest.approx(total_change)


def test_a_company_no_longer_public_is_told_apart():
    page = mc.parse_company_page(NOT_PUBLIC_HTML, "2475", JUNE_2014)
    assert page.kind == mc.NOT_PUBLIC
    assert page.revenue is None


def test_a_not_public_answer_for_another_code_is_not_this_ones():
    with pytest.raises(sources.OfficialDataError, match="no revenue table"):
        mc.parse_company_page(NOT_PUBLIC_HTML, "2888", JUNE_2014)


def test_a_page_with_no_filing_is_no_data():
    html = "<html><body><div id='div01'><center><h3>查無資料！</h3></div></body></html>"
    assert mc.parse_company_page(html, "2384", JUNE_2014).kind == mc.NO_DATA


@pytest.mark.parametrize(
    "html, code, month, kind",
    [
        # The page does not name the code: every foreign issuer gets it.
        (FOREIGN_EXEMPT_HTML, "1258", Month(2023, 5), "foreign_exempt"),
        (FOREIGN_EXEMPT_HTML, "3697", Month(2014, 1), "foreign_exempt"),
        (DELISTED_HTML, "3682", Month(2023, 12), "delisted_notice"),
        (delisted_page("3598"), "3598", Month(2016, 5), "delisted_notice"),
        # 「資料庫中查無需求資料。」 is 「查無資料」: no filing for the month.
        (NO_DATA_HTML, "5371", Month(2026, 8), mc.NO_DATA),
    ],
    ids=["1258", "3697", "3682", "3598", "5371"],
)
def test_the_fixed_pages_of_run_8795_are_answers(html, code, month, kind):
    page = mc.parse_company_page(html, code, month)
    assert page.kind == kind
    assert page.revenue is None and page.name is None


def test_a_delisted_notice_for_another_code_is_not_this_ones():
    with pytest.raises(sources.OfficialDataError, match="no revenue table"):
        mc.parse_company_page(DELISTED_HTML, "3598", Month(2016, 5))


def test_the_ky_table_is_read_from_its_nt_column():
    page = mc.parse_company_page(DUAL_HTML, "1592", JUNE_2021)
    assert page.kind == mc.FOUND
    assert page.name == "英瑞-KY"
    assert page.company_kind == "公開發行公司"
    cells = page.cells
    assert cells["幣別"] == "新台幣" and cells["功能性貨幣"] == "功能性貨幣(美元)"
    assert cells["備註"] == "因購料資金不足，影響生產及出貨"
    assert {"本月換算匯率", "本年累計換算匯率"} <= set(cells)
    assert page.revenue == sources.parse_number(cells["本月"])
    assert page.prior_year_revenue == sources.parse_number(cells["去年同期"])
    assert page.cumulative_revenue == sources.parse_number(cells["本年累計"])
    assert page.yoy == sources.parse_number(cells["本月增減百分比"])
    # The NT$ column, not the US$ one: the table's own arithmetic in NT$ and
    # 註1 (NT$ = US$ × the month's rate, rounded to the thousand).
    change = sources.parse_number(cells["本月增減金額"])
    assert page.revenue - page.prior_year_revenue == pytest.approx(change)
    usd = 2884.0
    rate = sources.parse_number(cells["本月換算匯率"])
    assert page.revenue == pytest.approx(usd * rate, abs=1)
    total_change = sources.parse_number(cells["累計增減金額"])
    assert page.cumulative_revenue - sources.parse_number(
        cells["去年累計"]
    ) == pytest.approx(total_change)


@pytest.mark.parametrize(
    "html, code, month, message",
    [
        # No NT$ column: still a failure, the other column is not guessed.
        (
            DUAL_HTML.replace(">新台幣</TD>", ">人民幣</TD>"),
            "1592",
            JUNE_2021,
            "has no 新台幣 column",
        ),
        (DUAL_HTML, "1592", Month(2021, 7), "does not print"),
        (
            DUAL_HTML.replace("<td class='tblHead'>去年同期</td>", "<td>上月</td>"),
            "1592",
            JUNE_2021,
            "columns changed",
        ),
        (
            DUAL_HTML.replace("<td class='tblHead'>備註</td>", "<td>其他</td>"),
            "1592",
            JUNE_2021,
            "columns changed",
        ),
        # Hidden inputs of another code are not this one's, in this layout too.
        (
            DUAL_HTML.replace(
                "<table class='hasBorder'>",
                "<input type='hidden' name='Q1V' value='2330'>"
                "<input type='hidden' name='Q2V' value='11006'><table class='hasBorder'>",
            ),
            "1592",
            JUNE_2021,
            "answered",
        ),
    ],
    ids=["no-nt-column", "month", "rows", "note", "hidden-code"],
)
def test_a_ky_table_that_cannot_be_trusted_is_rejected(html, code, month, message):
    assert html != DUAL_HTML or month != JUNE_2021  # the replacement took
    with pytest.raises(sources.OfficialDataError, match=message):
        mc.parse_company_page(html, code, month)


@pytest.mark.parametrize(
    "html, code, month, message",
    [
        (FOUND_HTML, "2384", Month(2014, 7), "answered"),
        (FOUND_HTML, "2330", JUNE_2014, "answered"),
        (
            FOUND_HTML.replace("民國103年06月", "民國103年07月"),
            "2384",
            JUNE_2014,
            "does not print",
        ),
        (
            FOUND_HTML.replace("<TH class='tblHead'>去年同期</TH>", "<TH>上月</TH>"),
            "2384",
            JUNE_2014,
            "columns changed",
        ),
        (FOUND_HTML.replace("公司提供", ""), "2384", JUNE_2014, "does not name"),
        (FOUND_HTML.replace("新台幣仟元", "新台幣元"), "2384", JUNE_2014, "is not in"),
        ("<html>查詢過於頻繁</html>", "2384", JUNE_2014, "refused"),
        ("<html><body>系統忙碌</body></html>", "2384", JUNE_2014, "no revenue table"),
    ],
)
def test_a_page_that_cannot_be_trusted_is_rejected(html, code, month, message):
    with pytest.raises(sources.OfficialDataError, match=message):
        mc.parse_company_page(html, code, month)


@pytest.mark.parametrize(
    "one, other, same",
    [
        ("勝華", "勝華科技", True),
        ("台境*", "台境", True),
        ("華映", "勝華科技", False),
        ("", "勝華科技", False),
        # NFKC, whitespace, -KY and F- (review 6895006123 suggestion 3).
        ("ＡＢＣ電子", "ABC 電子", True),
        ("F-美食", "美食-KY", True),
        ("勝　華", "勝華科技", True),
    ],
)
def test_same_company(one, other, same):
    assert mc.same_company(one, other) is same


def test_the_form_and_the_resume_key():
    form = mc.roc_form("2384", Month(2013, 1))
    assert (form["co_id"], form["year"], form["month"], form["TYPEK"]) == (
        "2384",
        "102",
        "01",
        "all",
    )
    assert mc.company_endpoint("2384", Month(2013, 1)).endswith(
        "?co_id=2384&year=102&month=01"
    )


@pytest.mark.parametrize(
    "moment, quiet",
    [
        (datetime(2026, 11, 6, 12, 29), False),  # 20:29 Taipei
        (datetime(2026, 11, 6, 12, 30), True),  # 20:30
        (datetime(2026, 11, 6, 15, 29), True),  # 23:29
        (datetime(2026, 11, 6, 15, 30), False),  # 23:30
        (datetime(2026, 11, 6, 0, 0), True),  # 08:00
        (datetime(2026, 11, 6, 1, 0), False),  # 09:00
    ],
)
def test_quiet_hours(moment, quiet):
    assert mc.quiet_hour(moment) is quiet


# --- transfers ----------------------------------------------------------------


def transfer_db(factory, otc_name="直得", listed_name="直得", listed_first=None):
    """1597: TPEx bars 2017-05-02～2018-12-21, TWSE from 2018-12-24."""

    with factory() as db:
        old = instrument(
            db,
            "TPEx",
            "1597",
            otc_name,
            "transferred",
            date(2017, 5, 2),
            date(2018, 12, 21),
        )
        new = instrument(
            db,
            "TWSE",
            "1597",
            listed_name,
            "active",
            listed_first or date(2018, 12, 24),
            date(2026, 11, 5),
        )
        month = Month(2015, 1)
        while month <= Month(2026, 10):
            revenue_row(db, new, month)
            month = month.next()
        db.commit()
        return old.id, new.id


def test_transfers_copy_the_old_listings_months_and_keep_the_new_ones(factory):
    old_id, new_id = transfer_db(factory)
    with factory() as db:
        planned = mc.transfer_revenues(db)
        assert planned["inserted"] == 13 + 20  # 2016-04～2018-12
        assert not db.scalars(
            select(MonthlyRevenue).where(MonthlyRevenue.instrument_id == old_id)
        ).all()
        assert db.scalar(select(IngestionRun.id)) is None
    with factory() as db:
        result = mc.transfer_revenues(db, apply=True)
        assert result["inserted"] == 33 and not result["skipped"]
        old, new = db.get(Instrument, old_id), db.get(Instrument, new_id)
        copied, kept = months_of(db, old), months_of(db, new)
        assert min(copied) == "2016-04" and max(copied) == "2018-12"
        assert len(kept) == 142  # the TWSE rows stay
        row, origin = copied["2017-03"], kept["2017-03"]
        assert row.source == mc.SOURCE_TRANSFER
        assert (row.revenue, row.announcement_date, row.raw_payload_id) == (
            origin.revenue,
            origin.announcement_date,
            origin.raw_payload_id,
        )
        assert row.data_json["copied_from"] == {
            "instrument_id": new_id,
            "exchange": "TWSE",
            "source": "mops_t21sc03",
        }
        assert row.data_json["TYPEK"] == "sii"
        run = db.scalar(
            select(IngestionRun).where(IngestionRun.run_type == mc.RUN_TRANSFER)
        )
        assert run.status == "success" and run.records == 33
    with factory() as db:
        again = mc.transfer_revenues(db, apply=True)
        assert (again["inserted"], again["updated"], again["unchanged"]) == (0, 0, 33)
        # A later correction of the TWSE month reaches the copy on the next run.
        months_of(db, db.get(Instrument, new_id))["2017-03"].revenue = 123.0
        db.commit()
    with factory() as db:
        assert mc.transfer_revenues(db, apply=True)["updated"] == 1
        assert months_of(db, db.get(Instrument, old_id))["2017-03"].revenue == 123.0


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"listed_name": "直得科技"}, "the names differ"),
        ({"listed_first": date(2019, 3, 1)}, "do not meet"),
    ],
)
def test_a_transfer_that_is_not_one_company_is_skipped(factory, kwargs, reason):
    old_id, _new_id = transfer_db(factory, **kwargs)
    with factory() as db:
        result = mc.transfer_revenues(db, apply=True)
        assert result["inserted"] == 0
        assert [item["symbol"] for item in result["skipped"]] == ["1597"]
        assert reason in result["skipped"][0]["skipped"]
        assert not months_of(db, db.get(Instrument, old_id))


# --- classification and backfill ----------------------------------------------


def delisted_db(factory):
    """2384 勝華 (found), 2475 華映 (not public), 9999 named 別家 (its page names 勝華科技)."""

    with factory() as db:
        ids = {
            symbol: instrument(db, exchange, symbol, name, "delisted", first, last).id
            for exchange, symbol, name, first, last in (
                ("TWSE", "2384", "勝華", date(2017, 5, 2), date(2018, 2, 26)),
                ("TWSE", "2475", "華映", date(2017, 8, 1), date(2019, 5, 10)),
                ("TPEx", "9999", "別家", date(2017, 5, 2), date(2017, 12, 29)),
            )
        }
        # Before 2013 and without bars: not asked.
        instrument(
            db,
            "TWSE",
            "1111",
            "老公司",
            "delisted",
            date(2010, 1, 4),
            date(2012, 6, 29),
        )
        instrument(db, "TWSE", "2222", "無日線", "delisted")
        db.commit()
        return ids


ANSWERS = {"2384": "found", "2475": "not_public", "9999": "found"}


def classify(factory, fetcher, **kwargs):
    with factory() as db:
        return mc.classify_companies(
            db, fetcher=fetcher, sleep=lambda _s: None, **kwargs
        )


def backfill(factory, fetcher, **kwargs):
    with factory() as db:
        return mc.backfill_companies(
            db, fetcher=fetcher, sleep=lambda _s: None, **kwargs
        )


def test_classify_asks_once_per_company_and_writes_the_found_month(factory):
    ids = delisted_db(factory)
    with factory() as db:
        planned = mc.classify_companies(db, plan=True)
        assert (planned["companies"], planned["requests"]) == (3, 3)
        assert planned["skipped"] == {"no_bars": 1, "before_first_month": 1}
    fetcher = Fetcher(ANSWERS)
    result = classify(factory, fetcher)
    assert result["status"] == "success"
    assert sorted(fetcher.asked) == [
        ("2384", "107/02"),
        ("2475", "108/05"),
        ("9999", "106/12"),
    ]
    assert result["classes"] == {"found": 1, "name_mismatch": 1, "not_public": 1}
    assert result["listed"] == {
        "name_mismatch": ["TPEx:9999"],
        "not_public": ["TWSE:2475"],
    }
    with factory() as db:
        found = months_of(db, db.get(Instrument, ids["2384"]))
        assert list(found) == ["2018-02"]  # written with the classifying request
        row = found["2018-02"]
        assert row.source == mc.SOURCE_COMPANY
        assert row.data_json["公司名稱"] == "勝華科技"
        assert row.data_json["announcement_basis"] == "statutory_deadline"
        assert row.announcement_date == date(2018, 3, 12)  # 03-10 is a Saturday
        raw = db.get(RawPayload, row.raw_payload_id)
        assert raw.endpoint == mc.company_endpoint("2384", Month(2018, 2))
        kept = json.loads(read_raw_bytes(raw.payload_path).decode("utf-8"))
        assert kept["method"] == "POST" and kept["form"]["co_id"] == "2384"
        # A page naming another company writes nothing (decision 6894566253 3).
        assert not months_of(db, db.get(Instrument, ids["9999"]))
        assert not months_of(db, db.get(Instrument, ids["2475"]))
    # The kept answers are read again, not asked again.
    again = Fetcher(ANSWERS)
    assert classify(factory, again)["requests"] == 0 and again.forms == []
    with factory() as db:
        assert mc.classify_companies(db, plan=True)["requests"] == 0


def test_backfill_asks_the_rest_of_the_found_companys_months(factory):
    ids = delisted_db(factory)
    classify(factory, Fetcher(ANSWERS))
    with factory() as db:
        planned = mc.backfill_companies(db, plan=True)
    # 2016-04～2018-02 is 23 months; 2018-02 came with the classification.
    assert planned["classes"] == {"found": 1, "name_mismatch": 1, "not_public": 1}
    assert (planned["companies"], planned["months"], planned["requests"]) == (1, 22, 22)
    fetcher = Fetcher(ANSWERS)
    result = backfill(factory, fetcher)
    assert result["status"] == "success" and result["inserted"] == 22
    assert {code for code, _month in fetcher.asked} == {"2384"}
    assert ("2384", "107/02") not in fetcher.asked  # not asked a second time
    with factory() as db:
        found = months_of(db, db.get(Instrument, ids["2384"]))
        assert min(found) == "2016-04" and max(found) == "2018-02" and len(found) == 23
    again = Fetcher(ANSWERS)
    assert backfill(factory, again)["requests"] == 0 and again.forms == []


def test_backfill_waits_for_a_company_not_classified(factory):
    delisted_db(factory)
    with factory() as db:
        planned = mc.backfill_companies(db, plan=True)
    assert planned["classes"] == {"unclassified": 3}
    assert planned["requests"] == 0


def test_a_page_naming_another_company_in_backfill_is_skipped(factory):
    ids = delisted_db(factory)
    classify(factory, Fetcher(ANSWERS))
    with factory() as db:
        db.get(Instrument, ids["2384"]).name = "勝華"
        db.commit()

    class Renamed(Fetcher):
        def __call__(self, form):
            return (
                super().__call__(form).replace("勝華科技".encode(), "別的公司".encode())
            )

    result = backfill(factory, Renamed(ANSWERS))
    assert result["name_mismatch"] == 22 and "inserted" not in result
    with factory() as db:
        assert list(months_of(db, db.get(Instrument, ids["2384"]))) == ["2018-02"]


@pytest.mark.parametrize("failure", ["empty", "official endpoint answered 503"])
def test_three_failures_in_a_row_stop_the_run(factory, failure):
    delisted_db(factory)
    fetcher = Fetcher({"2384": failure, "2475": failure, "9999": failure})
    result = classify(factory, fetcher)
    assert result["status"] == "partial"
    assert result["failed"] == 3 and len(fetcher.forms) == 3
    assert result["aborted"].startswith("stopped after 3 failures")
    with factory() as db:
        run = db.scalar(
            select(IngestionRun).where(IngestionRun.run_type == mc.RUN_CLASSIFY)
        )
        assert run.status == "partial" and run.error == result["aborted"]


def test_a_failure_is_asked_again_on_the_next_run(factory):
    delisted_db(factory)
    first = classify(factory, Fetcher({**ANSWERS, "2475": "empty"}))
    assert first["status"] == "partial" and first["failed"] == 1
    fetcher = Fetcher(ANSWERS)
    assert classify(factory, fetcher)["status"] == "success"
    assert fetcher.asked == [("2475", "108/05")]


FIXED_ANSWERS = {"9999": "foreign_exempt", "2384": "delisted_notice", "2475": "no_data"}


def test_three_fixed_pages_in_a_row_do_not_stop_the_run(factory):
    """Run 8795 stopped on them (#854): they are answers, not failures."""

    delisted_db(factory)
    fetcher = Fetcher(FIXED_ANSWERS)
    result = classify(factory, fetcher)
    assert result["status"] == "success" and result["aborted"] is None
    assert result["failed"] == 0 and len(fetcher.forms) == 3
    assert result["classes"] == {
        "delisted_notice": 1,
        "foreign_exempt": 1,
        "no_data": 1,
    }
    assert result["listed"] == {
        "delisted_notice": ["TWSE:2384"],
        "foreign_exempt": ["TPEx:9999"],
        "no_data": ["TWSE:2475"],
    }
    with factory() as db:
        assert not db.scalars(select(MonthlyRevenue)).all()
        run = db.get(IngestionRun, result["run_id"])
        manifest = run.metadata_json["manifest"]
        assert {entry["class"] for entry in manifest.values()} == set(result["classes"])
        # Backfill asks none of them.
        planned = mc.backfill_companies(db, plan=True)
    assert planned["classes"] == result["classes"]
    assert (planned["companies"], planned["requests"]) == (0, 0)


def test_a_failure_between_fixed_pages_does_not_count_three(factory):
    """A fixed page ends a run of failures as any answer does."""

    delisted_db(factory)
    fetcher = Fetcher({**FIXED_ANSWERS, "9999": "empty", "2475": "empty"})
    result = classify(factory, fetcher)
    assert result["status"] == "partial" and result["aborted"] is None
    assert result["failed"] == 2 and len(fetcher.forms) == 3


def test_a_rerun_reads_back_the_classified_and_asks_only_the_failed(factory):
    """#854 scope 3: the plan counts the kept answers by class."""

    delisted_db(factory)
    first = classify(factory, Fetcher({**FIXED_ANSWERS, "2475": "empty"}))
    assert first["failed"] == 1
    with factory() as db:
        planned = mc.classify_companies(db, plan=True)
    assert planned["requests"] == 1
    assert planned["answered"] == {"delisted_notice": 1, "foreign_exempt": 1}
    assert planned["by_exchange"] == {"TWSE stock": 1}
    fetcher = Fetcher(ANSWERS)
    second = classify(factory, fetcher)
    assert fetcher.asked == [("2475", "108/05")]
    assert second["classes"] == {
        "delisted_notice": 1,
        "foreign_exempt": 1,
        "not_public": 1,
    }
    with factory() as db:
        planned = mc.classify_companies(db, plan=True)
    assert planned["requests"] == 0
    assert planned["answered"] == second["classes"]


def test_classify_writes_the_ky_tables_nt_column(factory):
    with factory() as db:
        item = instrument(
            db,
            "TWSE",
            "1592",
            "英瑞-KY",
            "delisted",
            date(2014, 10, 16),
            date(2021, 6, 15),
        )
        db.commit()
    page = mc.parse_company_page(DUAL_HTML, "1592", JUNE_2021)
    result = classify(factory, Fetcher({"1592": DUAL_HTML}))
    assert result["classes"] == {"found": 1} and result["inserted"] == 1
    with factory() as db:
        row = months_of(db, db.get(Instrument, item.id))["2021-06"]
        assert (row.revenue, row.prior_year_revenue, row.yoy) == (
            page.revenue,
            page.prior_year_revenue,
            page.yoy,
        )
        assert row.cumulative_revenue == page.cumulative_revenue
        assert row.data_json["幣別"] == "新台幣"
        assert row.data_json["公司名稱"] == "英瑞-KY"


def test_requests_keep_the_interval(factory):
    delisted_db(factory)
    waits: list[float] = []
    with factory() as db:
        mc.classify_companies(db, fetcher=Fetcher(ANSWERS), sleep=waits.append)
    assert waits == [mc.INTERVAL_SECONDS] * 2 and mc.INTERVAL_SECONDS >= 5


def test_max_requests_stops_and_the_rerun_goes_on(factory):
    delisted_db(factory)
    first = classify(factory, Fetcher(ANSWERS), max_requests=2)
    assert first["status"] == "partial" and first["requests"] == 2
    assert "--max-requests 2" in first["aborted"]
    rest = Fetcher(ANSWERS)
    assert classify(factory, rest)["requests"] == 1


def test_quiet_hours_stop_before_any_request(factory, isolated):
    delisted_db(factory)
    isolated.at = datetime(2026, 11, 6, 13, 0)  # 21:00 Taipei
    fetcher = Fetcher(ANSWERS)
    result = classify(factory, fetcher)
    assert result["status"] == "partial" and fetcher.forms == []
    assert result["aborted"].startswith("quiet hours")


def test_quiet_hours_count_the_interval_before_the_request(factory, isolated):
    delisted_db(factory)
    isolated.at = datetime(2026, 11, 6, 12, 29, 57)  # 20:29:57 Taipei
    fetcher = Fetcher(ANSWERS)
    result = classify(factory, fetcher)
    # The first goes now; the second would go at 20:30:02.
    assert len(fetcher.forms) == 1 and result["aborted"].startswith("quiet hours")


@pytest.mark.parametrize(
    "last_bar",
    [
        date(2026, 11, 5),  # in this month
        date(2026, 10, 20),  # October: its deadline (11/10) is ahead on 11/06
    ],
)
def test_classify_never_asks_a_month_before_its_deadline(factory, last_bar):
    with factory() as db:
        instrument(db, "TWSE", "2384", "勝華", "delisted", date(2025, 1, 6), last_bar)
        db.commit()
    fetcher = Fetcher(ANSWERS)
    assert classify(factory, fetcher)["classes"] == {"found": 1}
    assert fetcher.asked == [("2384", "115/09")]
    with factory() as db:
        planned = mc.backfill_companies(db, plan=True)
    assert planned["classes"] == {"found": 1}  # read back with the same month
    # 2023-12～2026-09, less 2026-09 from the classification.
    assert planned["months"] == 33


def test_a_damaged_kept_answer_is_asked_again(factory):
    ids = delisted_db(factory)
    classify(factory, Fetcher(ANSWERS))
    with factory() as db:
        row = months_of(db, db.get(Instrument, ids["2384"]))["2018-02"]
        path = payload_file(db.get(RawPayload, row.raw_payload_id).payload_path)
    path.write_text(
        read_raw_bytes(path).decode("utf-8").replace("勝華科技", "勝華科枝"), "utf-8"
    )
    with factory() as db:
        assert mc.classify_companies(db, plan=True)["requests"] == 1


def test_the_manifest_is_in_the_database_while_the_run_goes_on(factory):
    delisted_db(factory)
    seen: list[dict] = []

    class Peeking(Fetcher):
        def __call__(self, form):
            with factory() as other:
                run = other.scalar(
                    select(IngestionRun).where(IngestionRun.run_type == mc.RUN_CLASSIFY)
                )
                seen.append(dict((run.metadata_json or {}).get("manifest") or {}))
            return super().__call__(form)

    classify(factory, Peeking(ANSWERS))
    assert [len(manifest) for manifest in seen] == [0, 1, 2]


def test_an_error_midway_marks_the_run_failed(factory, monkeypatch):
    delisted_db(factory)
    calls = []
    real = mc._classification

    def broken(page, item):
        calls.append(item.symbol)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return real(page, item)

    monkeypatch.setattr(mc, "_classification", broken)
    with pytest.raises(RuntimeError, match="boom"):
        classify(factory, Fetcher(ANSWERS))
    with factory() as db:
        run = db.scalar(
            select(IngestionRun).where(IngestionRun.run_type == mc.RUN_CLASSIFY)
        )
        assert run.status == "failed" and "boom" in run.error
        assert run.finished_at is not None
        assert len(run.metadata_json["manifest"]) == 1


def test_a_transfer_twin_that_was_delisted_is_listed(factory):
    transfer_db(factory)
    with factory() as db:
        db.scalar(
            select(Instrument).where(Instrument.exchange == "TWSE")
        ).status = "delisted"
        db.commit()
        assert mc.transfer_revenues(db)["twin_delisted"] == ["TPEx:1597"]


def test_the_commands_refuse_a_database_without_the_research_marker(tmp_path):
    db_path = tmp_path / "stock.db"
    for run in (
        lambda: mc.run_revenue_transfers(True, db_path),
        lambda: mc.run_revenue_company_classify(False, None, db_path),
        lambda: mc.run_revenue_company_backfill(False, None, db_path),
    ):
        result = run()
        assert result["status"] == "refused" and "research-db.json" in result["error"]
    (tmp_path / "research-db.json").write_text('{"purpose": "production"}\n')
    assert mc.refusal(db_path) is not None
    (tmp_path / "research-db.json").write_text('{"purpose": "research_history"}\n')
    assert mc.refusal(db_path) is None


def test_the_cli_exits_2_when_refused(tmp_path, monkeypatch, capsys):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    # Without --apply: no maintenance hold, the refusal alone decides.
    monkeypatch.setattr("sys.argv", ["worker.cli", "revenue", "transfers"])
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert '"refused"' in capsys.readouterr().out
