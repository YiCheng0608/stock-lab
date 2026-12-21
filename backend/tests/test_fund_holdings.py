"""投信基金持股 of SITCA's 基金投資明細 (Issue #1312).

Every page here is made up (``page``): the shape of the site's answers as
#1308 report 7445893982 and #1312 question 7451575092 found them (hidden fields,
the 年月／類型 dropdowns, the rdo1 radio, a fund's cell spanning its rows, a
合計 row a fund, 名次 in the monthly table), with invented funds and amounts.
``FakeSite`` answers as the ASP.NET form does: a POST whose 年月 is not the
page's is a change of 年月 and answers the default company by company
(``rbComid``, type AA1); a type the page's dropdown does not list is a 404.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    FundHolding,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    TradingCalendarDay,
)
from app.raw_paths import raw_file_exists, read_raw_bytes
from worker import fund_holdings as fh
from worker import schedule_runs, sources

MONTHLY = fh.DISCLOSURES["monthly"]
QUARTERLY = fh.DISCLOSURES["quarterly"]
# 12:30 Taipei: outside the daily's hours and the even hours.
NOON = datetime(2026, 12, 6, 4, 30)

Funds = list[tuple[str, list[tuple[str, str, str, str, str]]]]


# --- made-up pages -------------------------------------------------------------------


def page(
    disclosure: fh.Disclosure,
    *,
    periods: list[str],
    period: str,
    radio: str,
    fund_type: str,
    types: list[str],
    funds: Funds | None,
    total_shift: float = 0.0,
) -> str:
    """A page of the site: the form, and the table when FUNDS is given."""

    options = "".join(
        f"<option{' selected="selected"' if p == period else ''} "
        f'value="{p.replace("-", "")}">{p}</option>'
        for p in periods
    )
    classes = "".join(
        f"<option{' selected="selected"' if t == fund_type else ''} "
        f'value="{t}">{t}.類型</option>'
        for t in types
    )
    radios = "".join(
        f'<input id="r{value}" type="radio" name="ctl00$ContentPlaceHolder1$rdo1" '
        f'value="{value}"{' checked="checked"' if value == radio else ""} />'
        for value in ("rbComid", "rbClass", "rbComCL")
    )
    form = (
        f'<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="VS|{period}" />'
        '<input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="EV" />'
        f'<select name="ctl00$ContentPlaceHolder1$ddlQ_YM" id="ym">{options}</select>'
        '<select name="ctl00$ContentPlaceHolder1$ddlQ_Comid" id="c">'
        '<option selected="selected" value="A0001">A0001 甲投信</option></select>'
        f'<select name="ctl00$ContentPlaceHolder1$ddlQ_Class" id="t">{classes}</select>'
        f"{radios}"
    )
    if funds is None:
        return f"<html><body><form>{form}</form></body></html>"
    head = ["基金名稱", *(["名次"] if disclosure.ranked else [])]
    head += ["標的種類", "標的代號 或<br>Bloomberg<br>Isin Code", "標的名稱", "金額"]
    head += [
        "擔保機構**",
        "次順位債券**",
        "受益權單位數***",
        "占基金淨資產價值<br>之比例(%)",
    ]
    width = len(head)
    rows = [
        "<tr>"
        + "".join(f"<td class=DTHeader nowrap align=center>{h}</th>" for h in head)
        + "</tr>"
    ]
    for name, holdings in funds:
        total = 0.0
        for index, (kind, code, security, amount, pct) in enumerate(holdings):
            cells = []
            if index == 0:
                span = f" rowspan='{len(holdings)}'" if len(holdings) > 1 else ""
                cells.append(f"<td class='DTeven' align='left'{span}>{name}</td>")
            if disclosure.ranked:
                cells.append(f"<td class='DTeven' align='right'>{index + 1}</td>")
            for value in (kind, code, security, amount, "", "", "0", pct):
                cells.append(f"<td class='DTeven' align='left'>{value}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
            total += float(pct)
        rows.append(
            f"<tr><td class='DTsubtotal' align='center' colspan='{width - 1}'>合計</td>"
            f"<td class='DTsubtotal' align='right'>{total + total_shift:.2f}</td></tr>"
        )
    table = "<table>" + "".join(rows) + "</table>"
    return f"<html><body><form>{form}</form>{table}</body></html>"


def holdings(
    *codes: str, kind: str = "國內上市"
) -> list[tuple[str, str, str, str, str]]:
    return [(kind, code, f"名{code}", "1,000,000", "5.00") for code in codes]


COMPANY_FUNDS: Funds = [
    ("甲投信甲基金", holdings("1101")),
    ("甲投信乙基金", holdings("1102")),
]


class FakeSite:
    """The site's two pages, answering as the ASP.NET form does."""

    def __init__(
        self,
        tables: dict[tuple[str, str, str], Funds],
        offered: dict[str, list[str]],
        *,
        echo_class: bool = True,
    ) -> None:
        self.tables = tables
        self.offered = offered
        self.echo_class = echo_class
        self.calls: list[tuple[str, str, str | None, str | None]] = []

    def periods(self, disclosure: fh.Disclosure) -> list[str]:
        return sorted({p for d, p, _ in self.tables if d == disclosure.key})

    def __call__(self, method, url, fields=None):
        disclosure = MONTHLY if "IN2629" in url else QUARTERLY
        periods = self.periods(disclosure)
        if method == "GET":
            self.calls.append(("GET", disclosure.key, None, None))
            latest = periods[-1]
            return 200, page(
                disclosure,
                periods=periods,
                period=latest,
                radio="rbComid",
                fund_type="AA1",
                types=self.offered[latest],
                funds=None,
            )
        state = fields["__VIEWSTATE"].split("|")[1]
        asked = fields["ctl00$ContentPlaceHolder1$ddlQ_YM"]
        period = f"{asked[:4]}-{asked[4:]}"
        fund_type = fields["ctl00$ContentPlaceHolder1$ddlQ_Class"]
        self.calls.append(("POST", disclosure.key, period, fund_type))
        if fund_type not in self.offered[state]:
            return 404, "not found"
        if period != state or not self.echo_class:
            # A change of 年月: the default company, every type.
            return 200, page(
                disclosure,
                periods=periods,
                period=period,
                radio="rbComid",
                fund_type="AA1",
                types=self.offered[period],
                funds=COMPANY_FUNDS,
            )
        return 200, page(
            disclosure,
            periods=periods,
            period=period,
            radio="rbClass",
            fund_type=fund_type,
            types=self.offered[period],
            funds=self.tables.get((disclosure.key, period, fund_type), []),
        )

    def posts(self):
        return [call for call in self.calls if call[0] == "POST"]


REAL_FUND_HOLDINGS_STEP = schedule_runs._fund_holdings_step

# --- the database ----------------------------------------------------------------


@pytest.fixture
def raw_dir(tmp_path, monkeypatch):
    root = tmp_path / "raw"
    monkeypatch.setattr(sources, "RAW_DIR", root)
    return root


def make_factory(path: Path):
    engine = create_engine(f"sqlite:///{path}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def factory(tmp_path, raw_dir, monkeypatch):
    monkeypatch.setattr(fh, "MIN_FUNDS", {"AA1": 2})
    engine, made = make_factory(tmp_path / "stock.db")
    yield made
    engine.dispose()


def add_instrument(db, exchange, symbol, first, last, kind="stock"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type=kind,
    )
    db.add(instrument)
    db.flush()
    for day in (first, last):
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
                source=exchange.lower(),
            )
        )
    db.flush()
    return instrument.id


class Clock:
    def __init__(self, start: datetime = NOON) -> None:
        self.moment = start
        self.ticks = 0.0
        self.slept: list[float] = []

    def now(self):
        return self.moment

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.ticks += seconds
        self.moment += timedelta(seconds=seconds)

    def monotonic(self):
        return self.ticks


def run_backfill(db, site, start, end, clock=None, **kwargs):
    clock = clock or Clock()
    return fh.backfill(
        db,
        start,
        end,
        fetch=site,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        **kwargs,
    )


def run_collect(db, site, clock=None, quiet=True, **kwargs):
    clock = clock or Clock()
    return fh.collect(
        db,
        fetch=site,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        quiet=quiet,
        disclosures=["quarterly"],
        **kwargs,
    )


def rows(db, **where):
    query = select(FundHolding).order_by(
        FundHolding.period,
        FundHolding.disclosure,
        FundHolding.fund_type,
        FundHolding.fund_name,
        FundHolding.line_no,
    )
    for name, value in where.items():
        query = query.where(getattr(FundHolding, name) == value)
    return db.scalars(query).all()


def status(db, key):
    return db.scalar(select(IngestionRun.status).where(IngestionRun.request_key == key))


# --- the form and the table ---------------------------------------------------------


def test_the_form_gives_the_hidden_fields_dropdowns_and_radio():
    text = page(
        QUARTERLY,
        periods=["2021-12", "2022-03"],
        period="2022-03",
        radio="rbClass",
        fund_type="AI1",
        types=["AA1", "AI1"],
        funds=None,
    )
    form = fh.parse_form(text)
    assert form.hidden == {"__VIEWSTATE": "VS|2022-03", "__EVENTVALIDATION": "EV"}
    assert form.periods == ("2021-12", "2022-03")
    assert (form.period, form.radio, form.fund_type) == ("2022-03", "rbClass", "AI1")
    assert form.fund_types == ("AA1", "AI1")
    fields = fh.query_fields(form, "2021-12", "AA1")
    assert fields["ctl00$ContentPlaceHolder1$ddlQ_YM"] == "202112"
    assert fields["ctl00$ContentPlaceHolder1$rdo1"] == "rbClass"
    assert fields["ctl00$ContentPlaceHolder1$ddlQ_Class"] == "AA1"
    assert fields["__VIEWSTATE"] == "VS|2022-03"
    with pytest.raises(fh.FundHoldingsError, match="no query form"):
        fh.parse_form("<html>維護中</html>")


def test_the_monthly_table_has_ranks_and_the_quarterly_not_and_totals_are_skipped():
    funds: Funds = [
        ("乙基金<br>((配息說明))", holdings("2330", "6510")),
        ("丙基金", [("國外股票", "US0000000001", "FOREIGN", "2,500", "1.25")]),
    ]
    for disclosure, ranks in ((MONTHLY, [1, 2, 1]), (QUARTERLY, [None, None, None])):
        text = page(
            disclosure,
            periods=["2026-09"],
            period="2026-09",
            radio="rbClass",
            fund_type="AA1",
            types=["AA1"],
            funds=funds,
        )
        parsed = fh.parse_holdings(text, disclosure)
        assert [fund.name for fund in parsed] == ["乙基金((配息說明))", "丙基金"]
        items = [item for fund in parsed for item in fund.holdings]
        assert [item.rank for item in items] == ranks
        assert [item.line_no for item in items] == [1, 2, 1]
        assert [item.security_code for item in items] == [
            "2330",
            "6510",
            "US0000000001",
        ]
        assert items[0].amount == 1_000_000 and items[2].amount == 2_500
        assert items[2].nav_pct == 1.25 and items[2].asset_kind == "國外股票"
        assert [fund.total_pct for fund in parsed] == [10.0, 1.25]
        # No row is a 合計 row.
        assert all(item.asset_kind != "合計" for item in items)


def test_an_empty_type_reads_as_no_funds():
    text = page(
        QUARTERLY,
        periods=["2026-09"],
        period="2026-09",
        radio="rbClass",
        fund_type="AH13",
        types=["AH13"],
        funds=[],
    )
    assert fh.parse_holdings(text, QUARTERLY) == []


@pytest.mark.parametrize(
    "change, error",
    [
        (lambda t: t.replace("rowspan='2'", "rowspan='3'"), "合計 row out of place"),
        (lambda t: t.replace(">合計<", ">小計<", 1), "a fund's first row|合計"),
        (lambda t: t.replace(">標的名稱<", ">名稱<"), "columns changed"),
        (lambda t: t.replace(">1,000,000<", ">一百萬<", 1), "not a number"),
    ],
)
def test_a_table_that_does_not_read_fails(change, error):
    text = page(
        QUARTERLY,
        periods=["2026-09"],
        period="2026-09",
        radio="rbClass",
        fund_type="AA1",
        types=["AA1"],
        funds=[("乙基金", holdings("2330", "6510")), ("丙基金", holdings("2317"))],
    )
    with pytest.raises(fh.FundHoldingsError, match=error):
        fh.parse_holdings(change(text), QUARTERLY)


def test_rows_that_do_not_add_to_the_total_or_a_fund_twice_fail():
    common = dict(
        periods=["2026-09"],
        period="2026-09",
        radio="rbClass",
        fund_type="AA1",
        types=["AA1"],
    )
    off = page(
        QUARTERLY, funds=[("乙基金", holdings("2330"))], total_shift=0.5, **common
    )
    with pytest.raises(fh.FundHoldingsError, match="add to"):
        fh.parse_holdings(off, QUARTERLY)
    twice = page(
        QUARTERLY,
        funds=[("乙基金", holdings("2330")), ("乙基金", holdings("2317"))],
        **common,
    )
    with pytest.raises(fh.FundHoldingsError, match="listed twice"):
        fh.parse_holdings(twice, QUARTERLY)


def test_the_answer_to_a_change_of_month_fails_the_echo_check(monkeypatch):
    # The first POST after a change of 年月: rbComid and the default type.
    answer = page(
        QUARTERLY,
        periods=["2021-12", "2026-09"],
        period="2021-12",
        radio="rbComid",
        fund_type="AA1",
        types=["AA1", "AI1"],
        funds=COMPANY_FUNDS,
    )
    with pytest.raises(fh.FundHoldingsError, match="radio 'rbComid', type 'AA1'"):
        fh.check_answer(answer, QUARTERLY, "2021-12", "AI1")
    other_month = answer.replace('selected="selected" value="202112"', 'value="202112"')
    other_month = other_month.replace(
        'value="202609"', 'selected="selected" value="202609"'
    )
    with pytest.raises(fh.FundHoldingsError, match="年月 '2026-09'"):
        fh.check_answer(other_month, QUARTERLY, "2021-12", "AA1")


def test_too_few_funds_of_a_type_fail(monkeypatch):
    monkeypatch.setattr(fh, "MIN_FUNDS", {"AA1": 3})
    common = dict(
        periods=["2026-09"], period="2026-09", radio="rbClass", types=["AA1", "AI1"]
    )
    few = page(QUARTERLY, fund_type="AA1", funds=COMPANY_FUNDS, **common)
    with pytest.raises(fh.FundHoldingsError, match="2 funds, fewer than 3"):
        fh.check_answer(few, QUARTERLY, "2026-09", "AA1")
    # Other types have no floor.
    other = page(QUARTERLY, fund_type="AI1", funds=COMPANY_FUNDS[:1], **common)
    form, funds = fh.check_answer(other, QUARTERLY, "2026-09", "AI1")
    assert len(funds) == 1 and form.fund_type == "AI1"


# --- instruments and dates ---------------------------------------------------------


def test_codes_go_to_the_instrument_of_the_date_and_others_stay_empty(factory):
    with factory() as db:
        listed = add_instrument(
            db, "TWSE", "2330", date(2010, 1, 4), date(2026, 11, 30)
        )
        # Moved from TPEx to TWSE in 2023: 2021 holdings are the TPEx one's.
        old = add_instrument(db, "TPEX", "6510", date(2015, 1, 5), date(2023, 6, 30))
        new = add_instrument(db, "TWSE", "6510", date(2023, 7, 3), date(2026, 11, 30))
        etf = add_instrument(
            db, "TWSE", "0050", date(2010, 1, 4), date(2026, 11, 30), "etf"
        )
        db.commit()
        matcher = fh.Matcher(db, [])
        assert matcher.match("2330", date(2021, 12, 31)) == (listed, "matched")
        assert matcher.match("6510", date(2021, 12, 31)) == (old, "matched")
        assert matcher.match("6510", date(2026, 9, 30)) == (new, "matched")
        assert matcher.match("0050", date(2026, 9, 30)) == (etf, "matched")
        assert matcher.match("2881B", date(2026, 9, 30)) == (None, "unmatched")


def test_the_available_date_is_the_last_session_of_the_next_month(factory):
    with factory() as db:
        # October 2026 has bars and a later one: its last bar date.
        add_instrument(db, "TWSE", "2330", date(2026, 10, 30), date(2026, 11, 2))
        db.commit()
        assert fh.available_date(db, "2026-09") == date(2026, 10, 30)
        # November: no later bar; the year is not published.
        assert fh.available_date(db, "2026-10") is None
        db.add(
            TradingCalendarDay(
                exchange="TWSE",
                calendar_date=date(2026, 11, 30),
                year=2026,
                kind="closed",
                name="假日",
                source="test",
                collected_at=NOON,
                raw_payload_id=_raw(db).id,
            )
        )
        db.commit()
        # 11-30 is closed: the Friday before.
        assert fh.available_date(db, "2026-10") == date(2026, 11, 27)


def _raw(db):
    raw = RawPayload(source="t", endpoint="t", collected_at=NOON)
    db.add(raw)
    db.flush()
    return raw


# --- backfill ---------------------------------------------------------------------


def two_periods() -> FakeSite:
    return FakeSite(
        {
            ("quarterly", "2021-12", "AA1"): [
                ("乙基金", holdings("2330", "2881B")),
                ("丙基金", holdings("2330")),
            ],
            ("quarterly", "2021-12", "AH11"): [
                ("丁ETF", [("國外股票", "US1", "X", "100", "1.00")])
            ],
            ("quarterly", "2026-09", "AA1"): [
                ("乙基金", holdings("2330")),
                ("戊基金", holdings("6510")),
            ],
            ("quarterly", "2026-09", "AL11"): [("己ETF", holdings("2330"))],
        },
        {"2021-12": ["AA1", "AH11"], "2026-09": ["AA1", "AH11", "AL11"]},
    )


def test_a_backfill_switches_the_month_first_and_skips_types_not_offered(factory):
    site = two_periods()
    with factory() as db:
        add_instrument(db, "TWSE", "2330", date(2010, 1, 4), date(2026, 11, 30))
        db.commit()
        result = run_backfill(db, site, "2021-12", "2026-09", disclosures=["quarterly"])
        assert result["status"] == "success", result
        # The page opens on 2026-09: 2021-12 starts with a switch, then the
        # types its dropdown lists (no AL11 in 2021-12); 2026-09 the same.
        assert site.posts() == [
            ("POST", "quarterly", "2021-12", "AA1"),
            ("POST", "quarterly", "2021-12", "AA1"),
            ("POST", "quarterly", "2021-12", "AH11"),
            ("POST", "quarterly", "2026-09", "AA1"),
            ("POST", "quarterly", "2026-09", "AA1"),
            ("POST", "quarterly", "2026-09", "AH11"),
            ("POST", "quarterly", "2026-09", "AL11"),
        ]
        assert result["requests"] == 8 and result["switches"] == 2
        assert result["not_offered"] == 7 + 6
        old = rows(db, period="2021-12")
        assert [
            (r.fund_type, r.fund_name, r.line_no, r.security_code) for r in old
        ] == [
            ("AA1", "丙基金", 1, "2330"),
            ("AA1", "乙基金", 1, "2330"),
            ("AA1", "乙基金", 2, "2881B"),
            ("AH11", "丁ETF", 1, "US1"),
        ]
        assert [r.rank for r in old] == [None] * 4
        assert [r.instrument_id is not None for r in old] == [True, True, False, False]
        assert {r.disclosure for r in old} == {"over1pct_quarterly"}
        assert {r.first_seen_at for r in old} == {NOON}
        assert all(r.available_rule == fh.AVAILABLE_RULE for r in old)
        assert result["unmatched"] == 2  # 2881B, 6510
        assert (
            status(db, "fund_holdings:over1pct_quarterly:2021-12:AL11") == "not_offered"
        )
        assert status(db, "fund_holdings:over1pct_quarterly:2021-12") == "success"
        # Every answer is stored, the switch too.
        kinds = [
            json.loads(read_raw_bytes(raw.payload_path).decode("utf-8"))["kind"]
            for raw in db.scalars(select(RawPayload).order_by(RawPayload.id))
        ]
        assert kinds == [
            "switch",
            "query",
            "query",
            "switch",
            "query",
            "query",
            "query",
        ]
        # A second run asks nothing but the page.
        site.calls.clear()
        again = run_backfill(db, site, "2021-12", "2026-09", disclosures=["quarterly"])
        assert site.posts() == [] and again["done_before"] == 2
        assert again["changed"] == 0


def test_an_answer_that_is_not_the_query_is_kept_but_not_written(factory):
    site = two_periods()
    site.echo_class = False  # every answer is the change-of-month one
    with factory() as db:
        result = run_backfill(db, site, "2026-09", "2026-09", disclosures=["quarterly"])
        assert result["status"] == "partial"
        assert rows(db) == []
        assert [unit["fund_type"] for unit in result["failed_units"]] == [
            "AA1",
            "AH11",
            "AL11",
        ]
        assert "radio 'rbComid'" in result["failed_units"][0]["error"]
        run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key
                == "fund_holdings:over1pct_quarterly:2026-09:AA1"
            )
        )
        assert run.status == "failed" and run.metadata_json["raw_payload_id"]
        assert status(db, "fund_holdings:over1pct_quarterly:2026-09") == "partial"
        # Fixed site: only the failed types are asked again.
        site.echo_class = True
        site.calls.clear()
        again = run_backfill(db, site, "2026-09", "2026-09", disclosures=["quarterly"])
        assert again["status"] == "success"
        assert [c[3] for c in site.posts()] == ["AA1", "AH11", "AL11"]


def test_three_failed_requests_in_a_row_stop_the_run(factory):
    calls = []

    def down(method, url, fields=None):
        calls.append(method)
        raise OSError("connection reset")

    with factory() as db:
        result = run_backfill(db, down, "2026-09", "2026-09")
        assert result["status"] == "partial"
        assert result["aborted"]
        assert len(calls) == 1  # the page did not come: nothing else to ask


def test_three_failed_posts_in_a_row_stop_the_run(factory):
    site = two_periods()

    def posts_fail(method, url, fields=None):
        if method == "POST":
            site.calls.append(
                ("POST", None, None, fields["ctl00$ContentPlaceHolder1$ddlQ_Class"])
            )
            raise OSError("connection reset")
        return site(method, url, fields)

    with factory() as db:
        result = run_backfill(
            db, posts_fail, "2026-09", "2026-09", disclosures=["quarterly"]
        )
        assert result["status"] == "partial"
        assert result["aborted"] == "3 failed requests in a row"
        # The page, then three types: two recorded failed, the third stops it.
        assert [c[3] for c in site.posts()] == ["AA1", "AH11", "AL11"]
        assert [u["fund_type"] for u in result["failed_units"]] == ["AA1", "AH11"]
        assert rows(db) == []


def test_requests_are_paced_and_wait_out_the_quiet_hours(factory):
    site = two_periods()
    # 21:20 Taipei: the daily's hours until 23:30.
    clock = Clock(datetime(2026, 12, 6, 13, 20))
    with factory() as db:
        run_backfill(
            db, site, "2026-09", "2026-09", clock=clock, disclosures=["quarterly"]
        )
    assert clock.slept[0] == pytest.approx(130 * 60)
    assert all(s == pytest.approx(fh.REQUEST_INTERVAL_SECONDS) for s in clock.slept[1:])
    # The daily's step does not wait for its own hours.
    clock = Clock(datetime(2026, 12, 6, 13, 20))
    with factory() as db:
        run_collect(db, two_periods(), clock=clock, quiet=False)
    assert not any(s > fh.REQUEST_INTERVAL_SECONDS for s in clock.slept)


# --- collect and the daily step -----------------------------------------------------


def test_collect_on_an_empty_database_asks_only_the_newest_period(factory):
    site = two_periods()
    with factory() as db:
        result = run_collect(db, site)
        assert result["status"] == "success"
        assert {c[2] for c in site.posts()} == {"2026-09"}
        assert result["new_periods"] == ["over1pct_quarterly:2026-09"]
        assert rows(db, period="2021-12") == []


def test_collect_asks_only_a_new_period_and_records_when_it_was_first_seen(factory):
    site = two_periods()
    with factory() as db:
        run_collect(db, site)
        # The next day: nothing new, only the page.
        site.calls.clear()
        quiet_day = run_collect(db, site, Clock(datetime(2026, 12, 7, 4, 30)))
        assert site.posts() == [] and len(site.calls) == 1
        assert quiet_day["status"] == "no_data" and quiet_day["requests"] == 1
        # A new quarter is listed.
        site.tables[("quarterly", "2026-12", "AA1")] = [
            ("乙基金", holdings("2330")),
            ("戊基金", holdings("2330")),
        ]
        site.offered["2026-12"] = ["AA1"]
        site.calls.clear()
        later = datetime(2027, 1, 12, 4, 30)
        result = run_collect(db, site, Clock(later))
        assert result["new_periods"] == ["over1pct_quarterly:2026-12"]
        assert {c[2] for c in site.posts()} == {"2026-12"}
        new = rows(db, period="2026-12")
        assert {r.first_seen_at for r in new} == {later}
        assert {r.first_seen_at for r in rows(db, period="2026-09")} == {NOON}


def test_a_failed_period_is_asked_again_by_the_next_collect(factory):
    site = two_periods()
    site.echo_class = False
    with factory() as db:
        assert run_collect(db, site)["status"] == "partial"
        site.echo_class = True
        site.calls.clear()
        later = datetime(2026, 12, 7, 4, 30)
        result = run_collect(db, site, Clock(later))
        assert result["status"] == "success"
        assert {c[2] for c in site.posts()} == {"2026-09"}
        # first_seen_at stays the first day it was listed.
        assert {r.first_seen_at for r in rows(db)} == {NOON}


def test_the_daily_step_is_before_the_bar_count_does_not_block_and_runs_the_collect(
    monkeypatch,
):
    # Only the bar count of the home header (#1665) and the workbench's stored flow
    # (#1717) come after it.
    assert schedule_runs.DAILY_STEPS[-3:-1] == ("fund_holdings", "market_counts")
    assert schedule_runs.DAILY_STEPS[-1] == "workbench_flow"
    assert "fund_holdings" in schedule_runs.NON_BLOCKING_STEPS
    assert schedule_runs.STEP_REQUIRES["fund_holdings"] == ()
    seen = {}

    def collect(db, **kwargs):
        seen.update(kwargs)
        return {"status": "no_data"}

    monkeypatch.setattr(fh, "_with_session", lambda work: work(None))
    monkeypatch.setattr(fh, "collect", collect)
    assert schedule_runs._fund_holdings_step(date(2026, 12, 7)) == {"status": "no_data"}
    assert seen == {
        "quiet": False,
        "attempt_seconds": fh.ATTEMPT_SECONDS,
        "step_seconds": fh.STEP_SECONDS,
    }


def test_the_step_sends_nothing_after_its_time_and_the_next_run_goes_on(factory):
    site = two_periods()
    with factory() as db:
        # Requests 3.5 s apart: the page at 0 s, AA1 at 3.5 s; AH11 would be at 7 s.
        result = run_collect(db, site, quiet=False, step_seconds=5.0)
        assert result["status"] == "partial" and result["out_of_time"] is True
        assert result["aborted"].startswith("out of time: ")
        assert result["failed"] == 0  # not a failed request
        assert [c[3] for c in site.posts()] == ["AA1"]
        assert {r.fund_type for r in rows(db)} == {"AA1"}
        site.calls.clear()
        again = run_collect(db, site, Clock(datetime(2026, 12, 7, 4, 30)))
        assert again["status"] == "success" and again["out_of_time"] is False
        assert [c[3] for c in site.posts()] == ["AH11", "AL11"]
        assert {r.first_seen_at for r in rows(db)} == {NOON}


def test_the_real_step_out_of_time_leaves_the_daily_run_a_success(
    tmp_path, monkeypatch
):
    from test_daily_schedule import DAY, Steps, runs

    from app import db as app_db
    from worker import pipeline

    engine, factory = make_factory(tmp_path / "daily.db")
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    Steps(monkeypatch)
    monkeypatch.setattr(schedule_runs, "_fund_holdings_step", REAL_FUND_HOLDINGS_STEP)
    site = two_periods()
    site.close = lambda: None
    made = []

    def client(attempt_seconds, deadline):
        made.append((attempt_seconds, deadline is not None))
        return site

    monkeypatch.setattr(fh, "Client", client)
    monkeypatch.setattr(fh, "STEP_SECONDS", 0.0)
    result = pipeline.run_daily(DAY)
    assert result["status"] == "success"
    assert made == [(fh.ATTEMPT_SECONDS, True)]
    assert site.calls == []  # its time was up before the first request
    rows_, by_run = runs(factory)
    step = by_run[rows_[0].id]["fund_holdings"]
    assert rows_[0].status == "success"
    assert step.status == "partial" and step.sequence == 23
    assert result["fund_holdings"]["out_of_time"] is True
    engine.dispose()


class Slow(BaseHTTPRequestHandler):
    """One byte every 0.05 s, for 10 s; sets a cookie and records the ones sent."""

    stop = threading.Event()
    cookies: list[str | None] = []

    def _answer(self, length: int) -> None:
        body = int(self.headers.get("Content-Length") or 0)
        if body:
            self.rfile.read(body)
        Slow.cookies.append(self.headers.get("Cookie"))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(length))
        self.send_header("Set-Cookie", "ASP.NET_SessionId=abc; path=/")
        self.end_headers()
        try:
            for _ in range(length):
                if self.stop.is_set():
                    return
                self.wfile.write(b"x")
                self.wfile.flush()
                if length > 1:
                    time.sleep(0.05)
        except OSError:  # the client gave up
            return

    def do_GET(self):
        self._answer(1 if self.path == "/fast" else 200)

    def do_POST(self):
        self._answer(1 if self.path == "/fast" else 200)

    def log_message(self, *_args) -> None:
        pass


@pytest.fixture
def slow_site():
    Slow.stop = threading.Event()
    Slow.cookies = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        Slow.stop.set()
        server.shutdown()
        server.server_close()


def test_a_slow_answer_is_cut_at_the_attempt_limit_and_counts_as_failed(
    factory, slow_site
):
    clock = Clock()
    client = fh.Client(attempt_seconds=0.4)
    with factory() as db:
        ctx = fh._context(
            db, client, clock.now, clock.sleep, clock.monotonic, quiet=False
        )
        started = time.monotonic()
        for _ in range(2):
            with pytest.raises(fh.FundHoldingsError, match="over 0.4 s"):
                ctx.request("GET", f"{slow_site}/slow")
        with pytest.raises(fh.Aborted, match="3 failed requests in a row"):
            ctx.request("GET", f"{slow_site}/slow")
        # Three attempts of 0.4 s, each closed at once (10 s without the limit).
        assert time.monotonic() - started < 3 * (0.4 + 1.0)
    client.close()


def test_the_bounded_client_keeps_the_session_cookie(slow_site):
    client = fh.Client(attempt_seconds=5.0)
    assert client("GET", f"{slow_site}/fast") == (200, "x")
    assert client("POST", f"{slow_site}/fast", {"a": "1"}) == (200, "x")
    assert Slow.cookies == [None, "ASP.NET_SessionId=abc"]
    client.close()


def test_no_request_goes_past_the_clients_deadline(slow_site):
    client = fh.Client(attempt_seconds=5.0, deadline=time.monotonic() + 0.5)
    with pytest.raises(fh.bounded_http.DeadlineReached):
        client("GET", f"{slow_site}/fast")
    client.close()


# --- the write rules ---------------------------------------------------------------


def test_a_changed_answer_replaces_the_units_rows_and_keeps_first_seen(factory):
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2026-09", "2026-09", disclosures=["quarterly"])
        before = {(r.fund_name, r.line_no): r.id for r in rows(db, fund_type="AA1")}
        site.tables[("quarterly", "2026-09", "AA1")] = [
            ("乙基金", holdings("2330", "2317")),
            ("庚基金", holdings("2330")),
        ]
        # Asked again (a fix of the site), a day later.
        unit = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key
                == "fund_holdings:over1pct_quarterly:2026-09:AA1"
            )
        )
        unit.status = "failed"
        db.commit()
        result = run_backfill(
            db,
            site,
            "2026-09",
            "2026-09",
            Clock(datetime(2026, 12, 8, 4, 30)),
            disclosures=["quarterly"],
        )
        assert (result["inserted"], result["updated"], result["removed"]) == (2, 1, 1)
        after = rows(db, fund_type="AA1")
        assert [(r.fund_name, r.line_no, r.security_code) for r in after] == [
            ("乙基金", 1, "2330"),
            ("乙基金", 2, "2317"),
            ("庚基金", 1, "2330"),
        ]
        assert after[0].id == before[("乙基金", 1)]
        assert {r.first_seen_at for r in after} == {NOON}
        # The other types are as they were.
        assert len(rows(db, fund_type="AL11")) == 1


def test_the_monthly_table_writes_ranks(factory):
    site = FakeSite(
        {
            ("monthly", "2026-10", "AA1"): [
                ("乙基金", holdings("2330", "2317")),
                ("丙基金", holdings("2330")),
            ]
        },
        {"2026-10": ["AA1"]},
    )
    with factory() as db:
        result = run_backfill(db, site, "2026-10", "2026-10", disclosures=["monthly"])
        assert result["status"] == "success"
        written = rows(db, disclosure="top10_monthly")
        assert [(r.fund_name, r.rank) for r in written] == [
            ("丙基金", 1),
            ("乙基金", 1),
            ("乙基金", 2),
        ]
        # The page opens on 2026-10: no switch.
        assert result["switches"] == 0


# --- reread ------------------------------------------------------------------------


def test_reread_writes_another_database_from_the_raw_without_a_request(
    tmp_path, factory, monkeypatch
):
    site = two_periods()
    research_raw = Path(sources.RAW_DIR)
    with factory() as db:
        add_instrument(db, "TWSE", "2330", date(2010, 1, 4), date(2026, 11, 30))
        db.commit()
        run_backfill(db, site, "2021-12", "2026-09", disclosures=["quarterly"])
        research = [
            (
                r.period,
                r.fund_type,
                r.fund_name,
                r.line_no,
                r.security_code,
                r.first_seen_at,
            )
            for r in rows(db)
        ]
    # The production database: its own volume and raw directory.
    production_raw = tmp_path / "prod" / "raw"
    monkeypatch.setattr(sources, "RAW_DIR", production_raw)
    engine, production = make_factory(tmp_path / "prod.db")

    def no_request(*_args, **_kwargs):
        raise AssertionError("reread sent a request")

    monkeypatch.setattr(fh, "Client", no_request)
    with production() as db:
        add_instrument(db, "TWSE", "2330", date(2010, 1, 4), date(2026, 11, 30))
        db.commit()
        result = fh.reread(db, fallback_raw_dir=str(research_raw))
        assert result["status"] == "success", result
        assert result["requests"] == 0
        assert result["units"] == 5 and result["copied"] == 5
        assert result["switch_captures"] == 2
        assert result["incomplete_periods"] == []
        copied = [
            (
                r.period,
                r.fund_type,
                r.fund_name,
                r.line_no,
                r.security_code,
                r.first_seen_at,
            )
            for r in rows(db)
        ]
        assert copied == research
        assert all(
            r.instrument_id is not None for r in rows(db) if r.security_code == "2330"
        )
        # The answers are in this volume now, with their raw rows.
        for raw in db.scalars(select(RawPayload)):
            assert raw_file_exists(raw.payload_path)
            assert str(production_raw) in raw.payload_path
            assert Path(raw.payload_path).with_suffix(".meta.json").is_file()
        assert (
            status(db, "fund_holdings:over1pct_quarterly:2021-12:AL11") == "not_offered"
        )
        assert status(db, "fund_holdings:over1pct_quarterly:2021-12") == "success"
        # Again: nothing changes; a collect then asks nothing old.
        again = fh.reread(db, fallback_raw_dir=str(research_raw))
        assert again["changed"] == 0 and again["copied"] == 0
        site.calls.clear()
        collected = run_collect(db, site)
        assert collected["status"] == "no_data" and site.posts() == []
        assert db.scalar(select(func.count()).select_from(FundHolding)) == len(research)
    engine.dispose()


def test_reread_counts_answers_that_do_not_check_and_keeps_to_its_months(factory):
    site = two_periods()
    site.echo_class = False
    with factory() as db:
        run_backfill(db, site, "2026-09", "2026-09", disclosures=["quarterly"])
        result = fh.reread(db)
        assert result["not_checked"] == 3 and result["units"] == 0
        assert rows(db) == []
        site.echo_class = True
        run_backfill(db, site, "2021-12", "2026-09", disclosures=["quarterly"])
        ranged = fh.reread(db, start="2026-09", end="2026-09")
        assert ranged["units"] == 3 and ranged["out_of_range"] == 2
        with pytest.raises(ValueError, match="not a YYYY-MM month"):
            fh.reread(db, start="2021/10")
        with pytest.raises(ValueError, match="not a YYYY-MM month"):
            run_backfill(db, site, "202110", "2026-09")


def test_reread_skips_a_damaged_file_and_an_answer_that_does_not_check(factory):
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2026-09", "2026-09", disclosures=["quarterly"])
        # Captures are kept as <sha256>.json.gz (#1439); a plain file of the same
        # name is read first, so writing one damages the capture.
        stored = sorted(
            p.with_name(p.name[: -len(".gz")])
            for p in Path(sources.RAW_DIR).rglob("*.json.gz")
        )
        query = [
            p
            for p in stored
            if json.loads(read_raw_bytes(p).decode("utf-8"))["kind"] == "query"
        ]
        query[0].write_bytes(b"{}")
        result = fh.reread(db)
        assert result["status"] == "partial"
        assert result["unreadable"] == 1
        assert "SHA-256" in result["problems"][0]["error"]
        # The rows of the other answers are as they were.
        assert result["units"] == 2 and result["changed"] == 0


def test_the_table_and_the_head_revision():
    assert fh.FUND_TYPES == (
        "AA1",
        "AA2",
        "AB1",
        "AB2",
        "AH11",
        "AH13",
        "AI1",
        "AJ1",
        "AL11",
    )
    from app.migration_revisions import REVISIONS

    # 0059 (#1322) comes after it.
    assert "0058_fund_holdings" in REVISIONS


def test_the_migration_adds_the_empty_table_and_its_downgrade_drops_it(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0058_fund_holdings"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0057_corporate_decisions"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    try:
        command.upgrade(config, revision)
        # #1442: the fresh chain makes this table from the models (0001), which
        # no longer declare 0071's indexes; a database that reached this revision
        # before 0071 has them, and this revision's downgrade drops them.
        with engine.begin() as connection:
            migrations.create_redundant_indexes(connection)
        unique = inspect(engine).get_unique_constraints("fund_holdings")
        assert [item["column_names"] for item in unique] == [
            ["period", "disclosure", "fund_type", "fund_name", "line_no"]
        ]
        indexes = {
            item["name"] for item in inspect(engine).get_indexes("fund_holdings")
        }
        assert indexes == {
            "ix_fund_holdings_period",
            "ix_fund_holdings_security_code",
            "ix_fund_holdings_instrument_id",
            "ix_fund_holdings_raw_payload_id",
        }
        with engine.connect() as connection:
            count = connection.exec_driver_sql("SELECT count(*) FROM fund_holdings")
            assert count.scalar() == 0
        command.downgrade(config, previous)
        assert "fund_holdings" not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert "fund_holdings" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


# --- the command ----------------------------------------------------------------------


def test_backfill_runs_only_on_the_research_database(tmp_path, monkeypatch, capsys):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "fund-holdings",
            "backfill",
            "--from",
            "2021-10",
            "--to",
            "2021-12",
        ],
    )
    monkeypatch.setattr(
        cli,
        "run_fund_holdings_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "refused"


def parsed(monkeypatch, argv):
    """The namespace ``worker.cli`` parses from ARGV (nothing runs)."""

    from worker import cli

    captured = {}
    monkeypatch.setattr("sys.argv", ["worker.cli", *argv])
    monkeypatch.setattr(cli, "research_command_refusal", lambda args: None)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda args: None)
    monkeypatch.setattr(
        cli, "run_command", lambda args, parser: captured.update(a=args)
    )
    cli.main()
    monkeypatch.undo()
    return captured["a"]


def test_backfill_and_reread_hold_maintenance_mode_and_collect_does_not(monkeypatch):
    from worker import cli

    backfill = parsed(
        monkeypatch,
        [
            "fund-holdings",
            "backfill",
            "--from",
            "2021-10",
            "--to",
            "2021-12",
            "--disclosure",
            "monthly",
        ],
    )
    reread = parsed(
        monkeypatch, ["fund-holdings", "reread", "--fallback-raw-dir", "/research/raw"]
    )
    collect = parsed(monkeypatch, ["fund-holdings", "collect"])
    assert (backfill.start, backfill.end, backfill.disclosure) == (
        "2021-10",
        "2021-12",
        ["monthly"],
    )
    assert cli.maintenance_guarded(backfill) == "fund-holdings backfill"
    assert cli.maintenance_guarded(reread) == "fund-holdings reread"
    assert cli.research_command_refusal(reread) is None
    assert reread.fallback_raw_dir == "/research/raw"
    assert cli.maintenance_guarded(collect) is None
    assert cli.research_command_refusal(collect) is None
