"""基金規模、申購買回與基金事件 of SITCA's IN2201 and IN2104 (Issue #1422).

Every page here is made up (``flow_page``, ``event_page``): the shape of the
site's answers as #1387 question 7511352443 found them (hidden fields, the
年月／欄位／類型 dropdowns, the rdo1 radio, a row a share class, a 小計 row a
company and a 總計 row spanning the leading columns; the 13, 17 and 18 column
layouts; IN2104's six columns), with invented funds and values.  ``FakeSite``
answers as the ASP.NET form does: a POST whose 年月 is not the page's is a
change of 年月 and answers every type (``rbComid``, type ``0``).
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    FundEvent,
    FundFlowMonthly,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from app.raw_paths import read_raw_bytes
from worker import fund_flows as ff
from worker import sources

# 12:30 Taipei: outside the daily's hours and the even hours.
NOON = datetime(2026, 12, 6, 4, 30)
F = "ctl00$ContentPlaceHolder1$"
REAL_MIN_CLASSES = dict(ff.MIN_CLASSES)


@pytest.fixture(autouse=True)
def few_classes(monkeypatch):
    """The made-up answers list four classes."""

    monkeypatch.setattr(ff, "MIN_CLASSES", {"AA1": 3})


# --- made-up IN2201 pages -------------------------------------------------------------

HEAD_13 = [
    "類型<br>代號",
    "計價<BR>幣別",
    "基金統編",
    "基金名稱",
    "基金規模<br>(台幣)",
    "基金規模<br>市場<BR>占有率",
    "單位淨值<br>(台幣)",
    "受益權單位數",
    "自然人<BR>受益人數",
    "法人<BR>受益人數",
    "總<BR>受益人數",
    "本月申購總金額<br>(台幣)",
    "本月買回總金額<br>(台幣)",
]
HEAD_17 = [
    "類型<br>代號",
    "基金統編",
    "基金名稱",
    "計價<BR>幣別",
    "基金規模<br>(台幣)",
    "基金規模<br>(原幣)",
    "基金規模<br>市場<BR>占有率",
    "單位淨值<br>(台幣)",
    "單位淨值<br>(原幣)",
    "受益權單位數",
    "自然人<BR>受益人數",
    "法人<BR>受益人數",
    "總<BR>受益人數",
    "本月申購總金額<br>(台幣)",
    "本月申購總金額<br>(原幣)",
    "本月買回總金額<br>(台幣)",
    "本月買回總金額<br>(原幣)",
]
HEAD_18 = HEAD_17[:3] + ["類型"] + HEAD_17[3:]
HEADS = {13: HEAD_13, 17: HEAD_17, 18: HEAD_18}
LABEL_SPAN = {13: 4, 17: 4, 18: 5}
KEY = {
    "類型代號": "type",
    "計價幣別": "cur",
    "基金統編": "id",
    "基金名稱": "name",
    "類型": "note",
    "基金規模(台幣)": "aum",
    "基金規模(原幣)": "aum_o",
    "基金規模市場占有率": "share",
    "單位淨值(台幣)": "nav",
    "單位淨值(原幣)": "nav_o",
    "受益權單位數": "units",
    "自然人受益人數": "hn",
    "法人受益人數": "hl",
    "總受益人數": "ht",
    "本月申購總金額(台幣)": "sub",
    "本月申購總金額(原幣)": "sub_o",
    "本月買回總金額(台幣)": "red",
    "本月買回總金額(原幣)": "red_o",
}
SUMMED = ("aum", "units", "hn", "hl", "ht", "sub", "red")


def share_class(
    fund_id: str,
    name: str,
    aum: int,
    units: float,
    sub: int,
    red: int,
    *,
    fund_type: str = "AA1",
    cur: str = "TWD",
    note: str = "不配息",
    holders: tuple[int, int] = (10, 1),
    **overrides: str,
) -> dict[str, str]:
    """One class row's cells as the site writes them."""

    nav = aum / units if units else 0.0
    row = {
        "type": fund_type,
        "cur": cur,
        "id": fund_id,
        "name": name,
        "note": note,
        "aum": f"{aum:,}",
        "aum_o": "0",
        "share": "0.01%",
        "nav": f"{nav:.4f}",
        "nav_o": "0.0000",
        "units": f"{units:,.2f}",
        "hn": f"{holders[0]:,}",
        "hl": f"{holders[1]:,}",
        "ht": f"{sum(holders):,}",
        "sub": f"{sub:,}",
        "sub_o": "0",
        "red": f"{red:,}",
        "red_o": "0",
    }
    row.update(overrides)
    return row


def _number(text: str) -> float:
    text = text.replace(",", "").strip()
    return float(text) if text else 0.0


def _sum_row(css: str, label: str, rows: list[dict[str, str]], layout: int, shift):
    head = [KEY[h.replace("<br>", "").replace("<BR>", "")] for h in HEADS[layout]]
    span = LABEL_SPAN[layout]
    cells = [f"<td class='{css}' align=center colspan={span}>{label}</td>"]
    for key in head[span:]:
        if key in SUMMED:
            value = sum(_number(row[key]) for row in rows) + shift.get(key, 0)
            text = f"{value:,.2f}" if key == "units" else f"{value:,.0f}"
        elif key == "share":
            text = "1.00%"
        elif key in ("nav", "nav_o"):
            text = "　"
        else:
            text = ""
        cells.append(f"<td class='{css}' align=right>{text}</td>")
    return "<tr>" + "".join(cells) + "</tr>"


def flow_page(
    *,
    periods: list[str],
    period: str,
    radio: str,
    fund_type: str,
    types: list[str],
    companies: list[tuple[str, list[dict[str, str]]]] | None,
    layout: int = 18,
    columns: str = "1",
    total_shift: dict[str, float] | None = None,
    subtotal_shift: dict[str, float] | None = None,
) -> str:
    """An IN2201 page: the form, and the table when COMPANIES is given."""

    def options(values, chosen, label=lambda v: v):
        return "".join(
            f"<option{' selected="selected"' if v == chosen else ''} "
            f'value="{v}">{label(v)}</option>'
            for v in values
        )

    radios = "".join(
        f'<input id="r{value}" type="radio" name="{F}rdo1" value="{value}"'
        f"{' checked="checked"' if value == radio else ''} />"
        for value in ("rbComid", "rbType", "rbCurrency")
    )
    form = (
        '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" '
        f'value="VS|{period}" />'
        '<input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="EV" />'
        f'<select name="{F}ddlQ_YM" id="ym">'
        f"{options([p.replace('-', '') for p in periods], period.replace('-', ''))}"
        "</select>"
        f'<select name="{F}ddlQ_COLUMN" id="col">{options(["1", "2"], columns)}</select>'
        f'<select name="{F}ddlQ_CLASS" id="t">'
        f"{options(['0', *types], fund_type, lambda v: f'{v}.類型')}</select>"
        f"{radios}"
    )
    if companies is None:
        return f"<html><body><form>{form}</form></body></html>"
    head = HEADS[layout]
    keys = [KEY[h.replace("<br>", "").replace("<BR>", "")] for h in head]
    rows = [
        "<tr>"
        + "".join(f"<td class=DTHeader nowrap align=center>{h}</th>" for h in head)
        + "</tr>"
    ]
    every = []
    for index, (company, classes) in enumerate(companies):
        for number, row in enumerate(classes):
            css = "DTodd" if number % 2 == 0 else "DTeven"
            cells = []
            for key in keys:
                value = row[key]
                if key == "name":
                    value = value.replace("|", "<br>") + "<br>"
                cells.append(f"<td class='{css}' align=left>{value}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        every += classes
        shift = subtotal_shift if index == 0 and subtotal_shift else {}
        rows.append(_sum_row("DTsubtotal", company, classes, layout, shift))
    rows.append(_sum_row("DTtotal", "總計", every, layout, total_shift or {}))
    table = "<table>" + "".join(rows) + "</table>"
    note = "<table><tr><td><small>* 註記</small></td></tr></table>"
    return f"<html><body><form>{form}</form><table><tr><td>{table}</td></tr></table>{note}</body></html>"


def aa1_companies(period: str, extra: int = 0) -> list[tuple[str, list[dict]]]:
    """Two companies: three classes of two funds, then one fund (and EXTRA more)."""

    first = [
        share_class(
            "11111111", f"甲成長基金{period}", 1_000_000, 100_000.0, 50_000, 20_000
        ),
        share_class(
            "22222222A",
            "乙收益基金-A類型|(配息說明)",
            2_000_000,
            200_000.5,
            0,
            10_000,
            note="其他級別/月配",
        ),
        share_class(
            "22222222B",
            "乙收益基金-B類型",
            0,
            0.0,
            0,
            0,
            cur="USD",
            note="法人級別/不配息",
            holders=(0, 0),
            nav_o="3.2000",
        ),
    ]
    second = [
        share_class("33333333", "丙科技基金", 3_000_000, 150_000.25, 70_000, 0),
        *(
            share_class(f"4{n:07d}", f"丁基金{n}", 1_000, 100.0, 0, 0)
            for n in range(extra)
        ),
    ]
    return [("甲投信", first), ("丙投信", second)]


class FakeSite:
    """IN2201 and IN2104, answering as the ASP.NET forms do."""

    def __init__(
        self,
        periods: dict[str, list[tuple[str, list[dict]]]],
        *,
        layout: int = 18,
        events: dict[int, list[tuple[str, ...]]] | None = None,
        echo_type: bool = True,
        fail: set[str] = frozenset(),
        types: tuple[str, ...] = ("AA1", "AA2"),
        **page_options,
    ) -> None:
        self.types = list(types)
        self.tables = periods
        self.layout = layout
        self.events = events or {}
        self.echo_type = echo_type
        self.fail = set(fail)
        self.page_options = page_options
        self.calls: list[tuple[str, str, str | None]] = []

    def periods(self) -> list[str]:
        return sorted(self.tables)

    def __call__(self, method, url, fields=None):
        if "IN2104" in url:
            return self.in2104(method, fields)
        periods = self.periods()
        if method == "GET":
            self.calls.append(("GET", "IN2201", None))
            if "GET" in self.fail:
                return 500, "down"
            return 200, flow_page(
                periods=periods,
                period=periods[-1],
                radio="rbComid",
                fund_type="0",
                types=self.types,
                companies=None,
            )
        state = fields["__VIEWSTATE"].split("|")[1]
        asked = fields[f"{F}ddlQ_YM"]
        period = f"{asked[:4]}-{asked[4:]}"
        self.calls.append(("POST", "IN2201", period))
        if period in self.fail:
            return 503, "busy"
        if period != state or not self.echo_type:
            # A change of 年月: every type of every company.
            mixed = [
                (
                    "甲投信",
                    [
                        share_class(
                            "99999999", "戊債券基金", 5, 1.0, 0, 0, fund_type="AC12"
                        )
                    ],
                )
            ]
            return 200, flow_page(
                periods=periods,
                period=period,
                radio="rbComid",
                fund_type="0",
                types=self.types,
                companies=mixed,
                layout=self.layout,
            )
        return 200, flow_page(
            periods=periods,
            period=period,
            radio="rbType",
            fund_type=fields[f"{F}ddlQ_CLASS"],
            types=self.types,
            companies=self.tables[period],
            layout=self.layout,
            **self.page_options,
        )

    def in2104(self, method, fields):
        if method == "GET":
            self.calls.append(("GET", "IN2104", None))
            return 200, event_page(None, "", "")
        first, last = fields[f"{F}txtQ_SDate"], fields[f"{F}txtQ_EDate"]
        self.calls.append(("POST", "IN2104", first))
        year = int(first[:4])
        if year not in self.events:
            # A query that finds nothing: no table, a message.
            return 200, event_page(None, first, last, message="查無資料")
        return 200, event_page(self.events[year], first, last)

    def posts(self, page="IN2201"):
        return [call for call in self.calls if call[0] == "POST" and call[1] == page]


# --- made-up IN2104 pages -------------------------------------------------------------


def event_page(
    events: list[tuple[str, ...]] | None,
    first: str,
    last: str,
    *,
    type_selected: str = "",
    header: list[str] | None = None,
    message: str = "",
) -> str:
    types = ["", "1", "2", "5", "10"]
    form = (
        '<input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="VS" />'
        f'<select name="{F}ddlQ_Comid" id="c"><option selected="selected" value="">所有公司</option>'
        '<option value="A0001">A0001 甲投信</option></select>'
        f'<select name="{F}ddlQ_FundNo" id="n"><option value="">所有基金</option></select>'
        f'<input name="{F}txtQ_SDate" type="text" maxlength="8" id="s"'
        f"{f' value={chr(34)}{first}{chr(34)}' if first else ''} />"
        f'<input name="{F}txtQ_EDate" type="text" maxlength="8" id="e"'
        f"{f' value={chr(34)}{last}{chr(34)}' if last else ''} />"
        f'<select name="{F}ddlQ_Type" id="t">'
        + "".join(
            f'<option{' selected="selected"' if t == type_selected else ""} value="{t}">{t or "全部"}</option>'
            for t in types
        )
        + "</select>"
        f'<input name="{F}txtQ_Keyword" type="text" id="k" />'
    )
    if events is None:
        return f"<html><body><form>{form}</form><span>{message}</span></body></html>"
    head = header or ["基金統編", "公司名稱", "基金目前名稱", "基準日", "事件", "說明"]
    rows = ['<tr class="DTHeader">' + "".join(f"<td>{h}</td>" for h in head) + "</tr>"]
    for fund_id, company, name, day, event, text in events:
        cells = [
            fund_id,
            company,
            name,
            day,
            event.replace("基金", "基金<br>", 1),
            text,
        ]
        rows.append(
            '<tr class="DTeven">'
            + "".join(f'<td style="text-align:Left;">{c}</td>' for c in cells)
            + "</tr>"
        )
    table = '<table id="Table1" border="0">' + "".join(rows) + "</table>"
    return f"<html><body><form>{form}</form>{table}</body></html>"


EVENTS_2026 = [
    (
        "22222222D",
        "甲投信",
        "乙收益基金-D類型",
        "20260105",
        "基金成立",
        "『乙收益基金-D類型』成立",
    ),
]
EVENTS_2025 = [
    (
        "22222222C",
        "甲投信",
        "乙收益基金-C類型",
        "20250310",
        "基金成立",
        "『乙收益基金-C類型』成立",
    ),
    (
        "33333333",
        "丙投信",
        "丙科技基金",
        "20250601",
        "基金更名",
        "『丙基金』更名為『丙科技基金』",
    ),
    (
        "55555555",
        "丙投信",
        "己基金",
        "20250901",
        "基金被併",
        "『己基金』被併入『丙科技基金』",
    ),
    (
        "33333333",
        "丙投信",
        "丙科技基金",
        "20250901",
        "基金合併",
        "『丙科技基金』合併『己基金』",
    ),
    ("66666666A", "甲投信", "庚基金-A", "20251130", "基金清算", "『庚基金-A』清算"),
]

# --- the database ---------------------------------------------------------------------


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
def factory(tmp_path, raw_dir):
    engine, made = make_factory(tmp_path / "stock.db")
    yield made
    engine.dispose()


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
    return ff.backfill(
        db,
        start,
        end,
        fetch=site,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        **kwargs,
    )


def flows(db, period=None):
    query = select(FundFlowMonthly).order_by(
        FundFlowMonthly.period, FundFlowMonthly.fund_id
    )
    if period:
        query = query.where(FundFlowMonthly.period == period)
    return db.scalars(query).all()


def run_of(db, key):
    return db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))


def raw_count(db):
    return db.scalar(select(func.count()).select_from(RawPayload))


def add_bars(db, *days):
    instrument = Instrument(
        market="TW", exchange="TWSE", symbol="1101", name="x", instrument_type="stock"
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
    db.commit()


def answer(period="2026-10", layout=18, **options):
    return flow_page(
        periods=[period],
        period=period,
        radio="rbType",
        fund_type="AA1",
        types=["AA1"],
        companies=aa1_companies(period),
        layout=layout,
        **options,
    )


# --- the IN2201 table -----------------------------------------------------------------


def test_the_18_column_answer_reads_with_its_note_and_zeros_kept():
    form, table = ff.check_flow_answer(answer(), "2026-10", "AA1")
    assert (form.period, form.radio, form.fund_type, form.columns) == (
        "2026-10",
        "rbType",
        "AA1",
        "1",
    )
    assert table.columns == 18
    by_id = {item.fund_id: item for item in table.classes}
    assert list(by_id) == ["11111111", "22222222A", "22222222B", "33333333"]
    assert {item.fund_base_id for item in table.classes} == {
        "11111111",
        "22222222",
        "33333333",
    }
    income = by_id["22222222A"]
    # The note after the <br> is kept, without the break, as fund_holdings does.
    assert income.fund_name == "乙收益基金-A類型(配息說明)"
    assert income.share_class_note == "其他級別/月配"
    assert income.values["units"] == 200_000.5
    assert income.values["subscription_twd"] == 0.0  # a 0 is a 0
    assert income.values["aum_orig"] == 0.0
    empty = by_id["22222222B"]
    assert (empty.currency, empty.values["aum_twd"], empty.values["nav_orig"]) == (
        "USD",
        0.0,
        3.2,
    )
    assert empty.values["holders_total"] == 0
    assert table.total["aum_twd"] == 6_000_000.0


def test_the_17_column_answer_has_no_note_and_the_13_column_one_no_original_values():
    _, table = ff.check_flow_answer(answer(layout=17), "2026-10", "AA1")
    assert table.columns == 17
    assert {item.share_class_note for item in table.classes} == {None}
    assert table.classes[0].values["aum_orig"] == 0.0
    _, old = ff.check_flow_answer(answer("2010-06", layout=13), "2010-06", "AA1")
    assert old.columns == 13
    first = old.classes[0]
    assert first.share_class_note is None
    for key in ("aum_orig", "nav_orig", "subscription_orig", "redemption_orig"):
        assert first.values.get(key) is None
    assert first.values["aum_twd"] == 1_000_000.0
    assert first.values["nav_twd"] == 10.0


def test_a_blank_cell_is_none_not_zero():
    companies = aa1_companies("2026-10")
    companies[1][1][0]["sub_o"] = ""
    page = flow_page(
        periods=["2026-10"],
        period="2026-10",
        radio="rbType",
        fund_type="AA1",
        types=["AA1"],
        companies=companies,
    )
    _, table = ff.check_flow_answer(page, "2026-10", "AA1")
    tech = next(item for item in table.classes if item.fund_id == "33333333")
    assert tech.values["subscription_orig"] is None
    assert tech.values["subscription_twd"] == 70_000.0


def test_fund_base_id_drops_only_the_trailing_letters():
    assert ff.base_id("22222222A") == "22222222"
    assert ff.base_id("44444444TR") == "44444444"
    assert ff.base_id("55555555") == "55555555"


@pytest.mark.parametrize(
    "options, error",
    [
        ({"total_shift": {"aum": 1}}, "總計 aum_twd"),
        ({"total_shift": {"ht": -1}}, "總計 holders_total"),
        ({"total_shift": {"units": 1}}, "總計 units"),
        ({"subtotal_shift": {"red": 5}}, "小計 甲投信 redemption_twd"),
        ({"columns": "2"}, "columns '2'"),
    ],
)
def test_an_answer_that_does_not_add_up_or_echo_fails(options, error):
    with pytest.raises(ff.FundFlowsError, match=error):
        ff.check_flow_answer(answer(**options), "2026-10", "AA1")


def test_the_answer_to_a_change_of_month_fails_the_echo():
    page = flow_page(
        periods=["2026-10"],
        period="2026-10",
        radio="rbComid",
        fund_type="0",
        types=["AA1"],
        companies=aa1_companies("2026-10"),
    )
    with pytest.raises(ff.FundFlowsError, match="not 2026-10 AA1 by type"):
        ff.check_flow_answer(page, "2026-10", "AA1")
    with pytest.raises(ff.FundFlowsError, match="not 2026-09 AA1"):
        ff.check_flow_answer(answer(), "2026-09", "AA1")


def test_a_class_twice_another_type_or_too_few_classes_fail(monkeypatch):
    companies = aa1_companies("2026-10")
    companies[1][1].append(dict(companies[0][1][0]))
    page = flow_page(
        periods=["2026-10"],
        period="2026-10",
        radio="rbType",
        fund_type="AA1",
        types=["AA1"],
        companies=companies,
    )
    with pytest.raises(ff.FundFlowsError, match="listed twice"):
        ff.check_flow_answer(page, "2026-10", "AA1")
    companies = aa1_companies("2026-10")
    companies[1][1][0]["type"] = "AA2"
    page = flow_page(
        periods=["2026-10"],
        period="2026-10",
        radio="rbType",
        fund_type="AA1",
        types=["AA1"],
        companies=companies,
    )
    with pytest.raises(ff.FundFlowsError, match="type 'AA2', not AA1"):
        ff.check_flow_answer(page, "2026-10", "AA1")
    monkeypatch.setattr(ff, "MIN_CLASSES", {"AA1": 5})
    with pytest.raises(ff.FundFlowsError, match="4 classes, fewer than 5"):
        ff.check_flow_answer(answer(), "2026-10", "AA1")


def test_the_real_minimum_is_100_aa1_classes():
    assert REAL_MIN_CLASSES == {"AA1": 100}


@pytest.mark.parametrize(
    "change, error",
    [
        (lambda p: p.replace("受益權單位數", "受益權單位"), "the columns changed"),
        (lambda p: p.replace("DTtotal", "DTother"), "a row of class"),
        (lambda p: p.replace(">總計<", ">合計<"), "the total row is '合計'"),
        (lambda p: p.replace("11111111", "1111-111"), "統編"),
        (lambda p: p.replace(">1,000,000<", ">一百萬<", 1), "is not a number"),
        (lambda p: p.replace("DTHeader", "X"), "no IN2201 table"),
    ],
)
def test_a_table_that_does_not_read_fails(change, error):
    with pytest.raises(ff.FundFlowsError, match=error):
        ff.check_flow_answer(change(answer()), "2026-10", "AA1")


# --- the IN2104 table -----------------------------------------------------------------


def test_events_read_with_their_kind_and_date():
    page = event_page(EVENTS_2025, "20250101", "20251231")
    events = ff.parse_events(page, date(2025, 1, 1), date(2025, 12, 31))
    assert [item.event for item in events] == [
        "基金成立",
        "基金更名",
        "基金被併",
        "基金合併",
        "基金清算",
    ]
    assert events[0].fund_id == "22222222C"
    assert events[0].event_date == date(2025, 3, 10)
    assert events[1].description == "『丙基金』更名為『丙科技基金』"
    assert len({item.entry_key for item in events}) == 5


@pytest.mark.parametrize(
    "page, error",
    [
        (event_page(EVENTS_2025, "20240101", "20251231"), "not"),
        (event_page(EVENTS_2025, "20250101", "20251231", type_selected="5"), "not"),
        (
            event_page(
                EVENTS_2025,
                "20250101",
                "20251231",
                header=["基金統編", "公司名稱", "基金名稱", "基準日", "事件", "說明"],
            ),
            "columns changed",
        ),
        (
            event_page(
                [("1", "甲", "乙", "20240105", "基金成立", "x")], "20250101", "20251231"
            ),
            "outside",
        ),
        (
            event_page(
                [("1", "甲", "乙", "2025-01-05", "基金成立", "x")],
                "20250101",
                "20251231",
            ),
            "基準日",
        ),
        (event_page(None, "20250101", "20251231"), "no IN2104 table"),
    ],
)
def test_an_event_answer_that_is_not_the_query_or_does_not_read_fails(page, error):
    with pytest.raises(ff.FundFlowsError, match=error):
        ff.parse_events(page, date(2025, 1, 1), date(2025, 12, 31))


# --- backfill -------------------------------------------------------------------------


def two_periods(**options) -> FakeSite:
    return FakeSite(
        {p: aa1_companies(p) for p in ("2026-08", "2026-09", "2026-10")},
        events={2025: EVENTS_2025, 2026: list(EVENTS_2026)},
        **options,
    )


def test_a_backfill_switches_the_month_then_asks_aa1_and_stores_only_that(factory):
    site = two_periods()
    with factory() as db:
        add_bars(db, date(2026, 10, 30), date(2026, 11, 27), date(2026, 12, 1))
        result = run_backfill(db, site, "2026-09", "2026-10", feeds=["flows"])
        assert result["status"] == "success", result
        # GET, then 2026-09: switch + AA1, then 2026-10: switch + AA1.
        assert site.posts() == [
            ("POST", "IN2201", "2026-09"),
            ("POST", "IN2201", "2026-09"),
            ("POST", "IN2201", "2026-10"),
            ("POST", "IN2201", "2026-10"),
        ]
        assert (result["requests"], result["switches"]) == (5, 2)
        assert raw_count(db) == 2  # the switches' answers are not stored
        rows = flows(db, "2026-10")
        assert [row.fund_id for row in rows] == [
            "11111111",
            "22222222A",
            "22222222B",
            "33333333",
        ]
        row = rows[1]
        assert (row.fund_base_id, row.fund_type, row.currency) == (
            "22222222",
            "AA1",
            "TWD",
        )
        assert row.source == "sitca_in2201"
        assert row.available_rule == "next_month_last_session_v1"
        assert row.available_date == date(2026, 11, 27)  # 2026-11's last bar
        assert flows(db, "2026-09")[0].available_date == date(2026, 10, 30)
        assert row.first_seen_at == NOON
        assert rows[2].aum_twd == 0.0 and rows[2].units == 0.0
        summary = result["by_period"][1]
        assert summary["classes"] == 4 and summary["funds"] == 3
        assert summary["aum_twd_rows"] == summary["aum_twd_total_row"] == 6_000_000.0
        raw = db.get(RawPayload, row.raw_payload_id)
        assert summary["raw_sha256"] == raw.sha256
        wrapper = json.loads(read_raw_bytes(raw.payload_path).decode("utf-8"))
        assert (wrapper["format"], wrapper["period"], wrapper["fund_type"]) == (
            "sitca_in2201_v1",
            "2026-10",
            "AA1",
        )
        assert "__VIEWSTATE" not in wrapper["form"]
        run = run_of(db, "fund_flows:in2201:AA1:2026-10")
        assert run.status == "success" and run.records == 4
        again = run_backfill(db, site, "2026-09", "2026-10", feeds=["flows"])
        assert (again["requests"], again["done_before"], again["changed"]) == (1, 2, 0)


def test_an_answer_that_does_not_check_is_kept_but_not_written(factory):
    site = two_periods(total_shift={"aum": 7})
    with factory() as db:
        result = run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        assert result["status"] == "partial"
        assert result["failed"] == 1
        assert "總計 aum_twd" in result["failed_units"][0]["error"]
        assert flows(db) == []
        assert raw_count(db) == 1  # the answer is kept
        run = run_of(db, "fund_flows:in2201:AA1:2026-10")
        assert run.status == "failed"
        assert run.metadata_json["raw_payload_id"] is not None
        site.page_options = {}
        fixed = run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        assert fixed["status"] == "success" and len(flows(db)) == 4


def test_the_switch_answer_echo_is_checked(factory):
    site = two_periods(echo_type=False)
    with factory() as db:
        result = run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        assert result["failed"] == 1
        assert "by type" in result["failed_units"][0]["error"]
        assert flows(db) == []


def test_three_failed_requests_in_a_row_stop_the_run(factory):
    site = two_periods(fail={"2026-08", "2026-09", "2026-10"})
    with factory() as db:
        result = run_backfill(db, site, "2026-08", "2026-10", feeds=["flows"])
        assert result["status"] == "partial"
        assert result["aborted"] == "3 failed requests in a row"
        assert result["requests"] == 4  # GET and three failed switches


def test_requests_are_paced_and_wait_out_the_quiet_hours(factory):
    # 21:20 Taipei: in the daily's hours, so the first request waits to 23:30.
    clock = Clock(datetime(2026, 12, 6, 13, 20))
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2026-10", "2026-10", clock=clock, feeds=["flows"])
    assert clock.slept[0] >= 2 * 3600
    assert all(gap == pytest.approx(3.5) for gap in clock.slept[1:])


def test_a_changed_answer_replaces_the_period_and_keeps_first_seen(factory):
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        site.tables["2026-10"][0][1].pop(2)
        site.tables["2026-10"][0][1][0]["red"] = "30,000"
        later = Clock(NOON + timedelta(days=1))
        # A period done is not asked again: make it failed so it is.
        run = run_of(db, "fund_flows:in2201:AA1:2026-10")
        run.status = "failed"
        db.commit()
        result = run_backfill(
            db, site, "2026-10", "2026-10", clock=later, feeds=["flows"]
        )
        # Every row now cites the new answer's raw.
        assert (result["updated"], result["removed"]) == (3, 1)
        rows = flows(db, "2026-10")
        assert [row.fund_id for row in rows] == ["11111111", "22222222A", "33333333"]
        assert rows[0].redemption_twd == 30_000.0
        assert {row.first_seen_at for row in rows} == {NOON}


# --- IN2104 backfill ------------------------------------------------------------------


def test_a_year_is_complete_only_when_asked_after_the_first_of_february(factory):
    site = two_periods()

    def ask(moment):
        before = len(site.posts("IN2104"))
        result = run_backfill(
            db, site, "2026-01", "2026-12", clock=Clock(moment), feeds=["events"]
        )
        return len(site.posts("IN2104")) - before, result

    with factory() as db:
        # 2027-01-03 Taipei: after the year's end, before 2027-02-01.
        assert ask(datetime(2027, 1, 3, 4, 30))[0] == 1
        assert ask(datetime(2027, 1, 31, 4, 30))[0] == 1  # still asked again
        assert ask(datetime(2027, 2, 1, 4, 30))[0] == 1  # 2027-02-01 12:30 Taipei
        posts, result = ask(datetime(2027, 2, 2, 4, 30))
        assert (posts, result["years_done_before"]) == (0, 1)


def test_a_year_with_no_event_is_zero_events_not_a_failure(factory):
    site = two_periods()
    with factory() as db:
        result = run_backfill(db, site, "2027-01", "2027-01", feeds=["events"])
        assert result["status"] == "success", result
        assert result["by_year"][0]["events"] == 0
    # A page with neither a table nor that message still fails.
    with pytest.raises(ff.FundFlowsError, match="no IN2104 table"):
        ff.parse_events(
            event_page(None, "20270101", "20271231"),
            date(2027, 1, 1),
            date(2027, 12, 31),
        )


def test_a_period_whose_dropdown_lacks_aa1_is_not_offered(factory):
    site = two_periods(types=("AA2",))
    with factory() as db:
        result = run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        assert result["status"] == "success", result
        assert (result["not_offered"], result["requests"]) == (1, 1)  # the GET only
        assert site.posts() == [] and flows(db) == []
        assert run_of(db, "fund_flows:in2201:AA1:2026-10").status == "not_offered"
        again = run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        assert again["done_before"] == 1


def test_a_blank_total_cell_over_rows_that_do_not_add_to_zero_fails():
    page = answer().replace(
        "<td class='DTtotal' align=right>6,000,000</td>",
        "<td class='DTtotal' align=right></td>",
    )
    with pytest.raises(ff.FundFlowsError, match="總計 aum_twd is blank"):
        ff.check_flow_answer(page, "2026-10", "AA1")


def test_events_are_asked_a_year_a_post_and_a_year_not_over_again(factory):
    site = two_periods()
    with factory() as db:
        result = run_backfill(db, site, "2025-01", "2026-10", feeds=["events"])
        assert result["status"] == "success", result
        assert site.posts("IN2104") == [
            ("POST", "IN2104", "20250101"),
            ("POST", "IN2104", "20260101"),
        ]
        assert result["requests"] == 3  # GET and two POSTs
        assert result["by_year"][0]["by_event"] == {
            "基金合併": 1,
            "基金成立": 1,
            "基金更名": 1,
            "基金清算": 1,
            "基金被併": 1,
        }
        events = db.scalars(select(FundEvent).order_by(FundEvent.event_date)).all()
        assert len(events) == 6
        gone = next(item for item in events if item.event == "基金清算")
        assert (gone.fund_id, gone.fund_base_id, gone.event_date) == (
            "66666666A",
            "66666666",
            date(2025, 11, 30),
        )
        assert gone.source == "sitca_in2104"
        # 2025 was asked after its end (NOON is 2026-12-06); 2026 is not over.
        again = run_backfill(db, site, "2025-01", "2026-10", feeds=["events"])
        assert again["years_done_before"] == 1
        assert site.posts("IN2104")[-1] == ("POST", "IN2104", "20260101")
        assert again["by_year"][0]["updated"] == 1  # the new answer's raw


def test_a_year_answered_again_is_replaced_and_duplicates_kept_once(factory):
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2026-01", "2026-10", feeds=["events"])
        renamed = ("33333333", "丙投信", "丙科技基金", "20260601", "基金更名", "x")
        site.events[2026] = [renamed, renamed]
        result = run_backfill(db, site, "2026-01", "2026-10", feeds=["events"])
        year = result["by_year"][0]
        assert (year["events"], year["duplicates"]) == (1, 1)
        assert (year["inserted"], year["removed"]) == (1, 1)
        assert db.scalar(select(func.count()).select_from(FundEvent)) == 1


def test_an_unknown_event_is_kept_and_listed(factory):
    site = two_periods()
    site.events[2026] = [
        ("77777777", "甲投信", "辛基金", "20260105", "基金新事件", "x")
    ]
    with factory() as db:
        result = run_backfill(db, site, "2026-01", "2026-10", feeds=["events"])
        assert result["status"] == "success"
        assert result["by_year"][0]["unknown_events"] == ["基金新事件"]
        assert db.scalar(select(FundEvent.event)) == "基金新事件"


def test_the_end_of_a_class_is_known_as_the_source_writes_it(factory):
    """#1744: IN2104 writes 基金級別消滅; the short form was never seen there."""

    site = two_periods()
    site.events[2026] = [
        ("77777777A", "甲投信", "辛基金", "20260105", "基金級別消滅", "x"),
        ("88888888A", "甲投信", "壬基金", "20260106", "級別消滅", "x"),
    ]
    with factory() as db:
        result = run_backfill(db, site, "2026-01", "2026-10", feeds=["events"])
        year = result["by_year"][0]
        assert year["by_event"] == {"基金級別消滅": 1, "級別消滅": 1}
        assert year["unknown_events"] == ["級別消滅"]


# --- reread ---------------------------------------------------------------------------


def test_reread_writes_another_database_from_the_raw_without_a_request(
    tmp_path, raw_dir, monkeypatch
):
    first_engine, first = make_factory(tmp_path / "first.db")
    site = two_periods()
    with first() as db:
        run_backfill(db, site, "2025-01", "2026-10")
        expected = [
            (row.period, row.fund_id, row.aum_twd, row.share_class_note)
            for row in flows(db)
        ]
        events = db.scalar(select(func.count()).select_from(FundEvent))
    first_engine.dispose()

    other_raw = tmp_path / "other-raw"
    monkeypatch.setattr(sources, "RAW_DIR", other_raw)

    def no_request(*args, **kwargs):
        raise AssertionError("reread sent a request")

    monkeypatch.setattr(ff, "Client", no_request)
    second_engine, second = make_factory(tmp_path / "second.db")
    try:
        with second() as db:
            result = ff.reread(db, fallback_raw_dir=str(raw_dir))
            assert result["status"] == "success", result
            assert result["requests"] == 0
            assert (result["periods"], result["years"]) == (3, 2)
            assert result["copied"] == result["raw_rows_added"] == 5
            assert [
                (row.period, row.fund_id, row.aum_twd, row.share_class_note)
                for row in flows(db)
            ] == expected
            assert db.scalar(select(func.count()).select_from(FundEvent)) == events
            assert flows(db)[0].first_seen_at == NOON
            again = ff.reread(db)
            assert (again["changed"], again["copied"]) == (0, 0)
            only = ff.reread(db, start="2026-10", end="2026-10")
            assert (only["periods"], only["years"]) == (1, 1)
    finally:
        second_engine.dispose()


def test_reread_counts_an_answer_that_does_not_check(factory, raw_dir):
    site = two_periods(total_shift={"aum": 7})
    with factory() as db:
        run_backfill(db, site, "2026-10", "2026-10", feeds=["flows"])
        result = ff.reread(db)
        assert result["status"] == "partial"
        assert (result["not_checked"], result["periods"]) == (1, 0)
        assert "總計" in result["problems"][0]["error"]
        assert flows(db) == []


# --- schema and command ---------------------------------------------------------------


def test_the_migration_adds_the_empty_tables_and_its_downgrade_drops_them(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0067_fund_flows"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0066_quarterly_statement_working_capital"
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
        found = inspect(engine)
        assert [
            item["column_names"]
            for item in found.get_unique_constraints("fund_flows_monthly")
        ] == [["period", "fund_id"]]
        assert [
            item["column_names"] for item in found.get_unique_constraints("fund_events")
        ] == [["source", "entry_key"]]
        assert {item["name"] for item in found.get_indexes("fund_flows_monthly")} == {
            "ix_fund_flows_monthly_period",
            "ix_fund_flows_monthly_fund_base_id",
            "ix_fund_flows_monthly_raw_payload_id",
        }
        assert {item["name"] for item in found.get_indexes("fund_events")} == {
            "ix_fund_events_fund_base_id",
            "ix_fund_events_event_date",
            "ix_fund_events_raw_payload_id",
        }
        model = {column.name for column in FundFlowMonthly.__table__.columns}
        assert {c["name"] for c in found.get_columns("fund_flows_monthly")} == model
        model = {column.name for column in FundEvent.__table__.columns}
        assert {c["name"] for c in found.get_columns("fund_events")} == model
        command.downgrade(config, previous)
        names = inspect(engine).get_table_names()
        assert "fund_flows_monthly" not in names and "fund_events" not in names
        command.upgrade(config, revision)
        assert "fund_events" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_commands_run_only_on_the_research_database(tmp_path, monkeypatch, capsys):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    for argv in (
        ["fund-flows", "backfill", "--from", "2021-09", "--to", "2026-10"],
        ["fund-flows", "reread"],
        ["fund-flows", "coverage"],
    ):
        monkeypatch.setattr("sys.argv", ["worker.cli", *argv])
        monkeypatch.setattr(ff, "backfill", lambda *a, **k: pytest.fail("ran"))
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == 2
        assert json.loads(capsys.readouterr().out)["status"] == "refused"
    # The module refuses on its own too.
    assert (
        ff.run_backfill("2021-09", "2026-10", db_path=tmp_path / "stock.db")["status"]
        == "refused"
    )


def parsed(monkeypatch, argv):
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


def test_backfill_and_reread_hold_maintenance_mode_and_coverage_does_not(monkeypatch):
    from worker import cli

    backfill = parsed(
        monkeypatch,
        [
            "fund-flows",
            "backfill",
            "--from",
            "2021-09",
            "--to",
            "2026-10",
            "--feed",
            "events",
        ],
    )
    reread = parsed(
        monkeypatch, ["fund-flows", "reread", "--fallback-raw-dir", "/prod/raw"]
    )
    coverage = parsed(monkeypatch, ["fund-flows", "coverage"])
    assert (backfill.start, backfill.end, backfill.feed) == (
        "2021-09",
        "2026-10",
        ["events"],
    )
    assert cli.maintenance_guarded(backfill) == "fund-flows backfill"
    assert cli.maintenance_guarded(reread) == "fund-flows reread"
    assert reread.fallback_raw_dir == "/prod/raw"
    assert cli.maintenance_guarded(coverage) is None
    assert cli.backfill_command(backfill) is None  # paced by the module itself


def test_coverage_counts_what_the_tables_hold(factory):
    site = two_periods()
    with factory() as db:
        run_backfill(db, site, "2025-01", "2026-10")
        result = ff.coverage(db)
    assert result["periods"][-1] == {
        "period": "2026-10",
        "classes": 4,
        "funds": 3,
        "aum_twd": 6_000_000.0,
    }
    assert result["events"]["基金清算"] == 1
