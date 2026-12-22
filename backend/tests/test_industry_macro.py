"""Monthly industry series and country ETFs of the research database (Issue #1776)."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    CountryEtfDaily,
    IndustryMacroMonthly,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import industry_macro as im
from worker import sources

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield maker
    engine.dispose()


def add_bars(db, days: list[date], *, exchange="TWSE", symbol="9901") -> None:
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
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
    db.commit()


def weekdays(first: date, last: date, *closed: date) -> list[date]:
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    return [d for d in days if d.weekday() < 5 and d not in closed]


# --- dates --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("source", "period", "day", "rule"),
    [
        (im.ORDERS, "2026-01", date(2026, 3, 10), im.MOEA_JANUARY_RULE),
        (im.ORDERS, "2026-02", date(2026, 3, 31), im.MOEA_RULE),
        (im.PRODUCTION, "2026-10", date(2026, 11, 30), im.MOEA_RULE),
        (im.ORDERS, "2026-11", date(2026, 12, 31), im.MOEA_RULE),
        (im.PRODUCTION, "2025-12", date(2026, 2, 10), im.MOEA_DECEMBER_RULE),
        (im.TRADE, "2024-01", date(2024, 2, 29), im.MOF_JANUARY_RULE),
        (im.TRADE, "2026-01", date(2026, 2, 28), im.MOF_JANUARY_RULE),
        (im.TRADE, "2025-12", date(2026, 1, 15), im.MOF_RULE),
        (im.TRADE, "2026-08", date(2026, 9, 15), im.MOF_RULE),
    ],
)
def test_the_rule_day_and_name_of_a_month(source, period, day, rule):
    assert im.rule_of(source, period) == (day, rule)


# 2026 by hand, a rule day that is a session and one that is not of each rule.
# 30 September is a Wednesday: Thursday the 1st.  31 October is a Saturday:
# Monday the 2nd.  10 March and 10 February are Tuesdays: the 11th; 10 February
# 2023 is a Friday: Monday the 13th.  15 September is a Tuesday: the 16th; 15
# August a Saturday: Monday the 17th.  28 February is a Saturday and Monday 2
# March closed here: Tuesday the 3rd; 29 February 2024 a Thursday: 1 March.
@pytest.mark.parametrize(
    ("source", "period", "available"),
    [
        (im.ORDERS, "2026-08", date(2026, 10, 1)),
        (im.PRODUCTION, "2026-09", date(2026, 11, 2)),
        (im.ORDERS, "2026-01", date(2026, 3, 11)),
        (im.PRODUCTION, "2025-12", date(2026, 2, 11)),
        (im.PRODUCTION, "2022-12", date(2023, 2, 13)),
        (im.TRADE, "2026-08", date(2026, 9, 16)),
        (im.TRADE, "2026-07", date(2026, 8, 17)),
        (im.TRADE, "2026-01", date(2026, 3, 3)),
        (im.TRADE, "2024-01", date(2024, 3, 1)),
    ],
)
def test_available_is_the_session_after_the_rule_day_never_the_day(
    factory, source, period, available
):
    with factory() as db:
        days = weekdays(date(2023, 1, 3), date(2023, 2, 28))
        days += weekdays(date(2024, 2, 1), date(2024, 3, 29))
        days += weekdays(date(2026, 1, 5), date(2026, 11, 30), date(2026, 3, 2))
        add_bars(db, days)
        sessions = im.Sessions(db)
        day, rule = im.rule_of(source, period)
        assert sessions.dated(day, rule) == (available, rule)


# The days the news gave (PR #1778 review 7968439827, 提問 7968522784): a study may
# not see the figure on the day it came out, only later.
@pytest.mark.parametrize(
    ("source", "period", "published"),
    [
        (im.ORDERS, "2010-01", date(2010, 2, 25)),
        (im.ORDERS, "2015-01", date(2015, 3, 3)),
        (im.ORDERS, "2016-12", date(2017, 1, 20)),
        (im.PRODUCTION, "2018-01", date(2018, 3, 5)),
        (im.ORDERS, "2019-12", date(2020, 1, 20)),
        (im.PRODUCTION, "2021-01", date(2021, 2, 25)),
        (im.PRODUCTION, "2022-12", date(2023, 2, 1)),
        (im.PRODUCTION, "2024-01", date(2024, 2, 29)),
        (im.PRODUCTION, "2025-11", date(2025, 12, 24)),
        (im.ORDERS, "2026-01", date(2026, 3, 4)),
        (im.TRADE, "2016-01", date(2016, 2, 15)),
    ],
)
def test_the_rule_day_is_not_before_the_day_a_figure_came_out(
    source, period, published
):
    assert im.rule_of(source, period)[0] >= published


def test_only_twse_bars_are_sessions(factory):
    with factory() as db:
        add_bars(db, [date(2026, 10, 22), date(2026, 10, 27)])
        # A US session (or a TPEx one) on the 26th makes no TWSE session.
        add_bars(db, [date(2026, 10, 26)], exchange="US", symbol="SPX")
        assert im.Sessions(db).after(date(2026, 10, 23)) == date(2026, 10, 27)


def test_a_month_public_before_the_first_session_is_dated_that_session(factory):
    with factory() as db:
        add_bars(db, weekdays(date(2004, 2, 11), date(2004, 3, 31)))
        sessions = im.Sessions(db)
        old = sessions.dated(*im.rule_of(im.ORDERS, "1984-01"))
        assert old == (date(2004, 2, 11), im.FIRST_RULE)
        # 2004-01's rule day, 10 March (a Wednesday): the 11th by the rule.
        new = sessions.dated(*im.rule_of(im.ORDERS, "2004-01"))
        assert new == (date(2004, 3, 11), im.MOEA_JANUARY_RULE)


def test_an_unknown_session_leaves_no_date(factory):
    with factory() as db:
        add_bars(db, weekdays(date(2026, 11, 2), date(2026, 11, 13)))
        assert im.Sessions(db).dated(date(2026, 12, 31), im.MOEA_RULE) == (
            None,
            im.MOEA_RULE,
        )


# --- the map ------------------------------------------------------------------------

# By hand from io_sector_map.json: the sectors of each code, all reached.
FULL = {
    "03": {"CJ": ("塑膠、橡膠及其製品", "化學品"), "CN": ("塑膠、橡膠及其製品",)},
    "05": {"CT": ("電機產品",), "CU": ("機械",)},
    "06": {"CT": ("電機產品",)},
    "10": {"CP": ("基本金屬及其製品",)},
    "11": {"CM": ("塑膠、橡膠及其製品",)},
    "12": {"CV": ("運輸工具及其設備",)},
    "21": {"CJ": ("塑膠、橡膠及其製品", "化學品"), "CK": ("化學品",)},
    "24": {"CR": ("電子產品",)},
    "25": {"CS": ("資訊與通信產品", "光學器材")},
    "26": {"CR": ("電子產品",), "CS": ("資訊與通信產品", "光學器材")},
    "27": {"CS": ("資訊與通信產品", "光學器材")},
    "28": {"CR": ("電子產品",)},
    "31": {"CR": ("電子產品",), "CS": ("資訊與通信產品", "光學器材")},
}
PARTIAL = {"04": 2 / 3, "22": 1 / 2, "23": 1 / 3}


@pytest.mark.parametrize("code", sorted(FULL))
def test_a_fully_reached_industry_names_its_goods(code):
    mapped = im.load_goods_map()[code]
    assert mapped.full and mapped.coverage == pytest.approx(1, abs=1e-5)
    assert mapped.goods == FULL[code]


def test_three_industries_are_partly_reached_and_the_others_not_at_all():
    mapped = im.load_goods_map()
    assert {c for c, m in mapped.items() if m.full} == set(FULL)
    partial = {c: m.coverage for c, m in mapped.items() if not m.full}
    assert partial == pytest.approx(PARTIAL, abs=1e-5)


def test_every_goods_of_the_orders_is_mapped():
    goods = json.loads(im.GOODS_MAP.read_text(encoding="utf-8"))["goods"]
    titles = {f.title for f in im.FILES if f.source == im.ORDERS}
    assert set(goods) == titles - {"total", "area", "overseas"}
    assert len(goods) == 11


def _drop_goods(data):
    del data["goods"]["運輸工具及其設備"]


def _claim_full(data):
    data["full"].append("04")


def _no_reason(data):
    data["goods"]["機械"]["reason"] = ""


def _unknown_sector(data):
    data["goods"]["機械"]["sectors"] = ["ZZ"]


def _wrong_coverage(data):
    data["partial"]["22"]["coverage"] = 0.9


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (_drop_goods, "fully reached"),
        (_claim_full, "fully reached"),
        (_no_reason, "no reason"),
        (_unknown_sector, "unknown"),
        (_wrong_coverage, "coverage"),
    ],
)
def test_a_goods_map_that_does_not_hold_together_raises(tmp_path, change, error):
    data = json.loads(im.GOODS_MAP.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "map.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match=error):
        im.load_goods_map(path)


# --- the files ----------------------------------------------------------------------


def spec_of(key: str) -> im.SourceFile:
    return next(f for f in im.FILES if f.key == key)


def text(*lines: str) -> bytes:
    return ("\ufeff" + "\r\n".join(lines) + "\r\n").encode("utf-8")


GOODS_HEAD = "統計項目,貨品別,資料期(民國年),統計值(金額),計量單位"
TOTAL_HEAD = (
    "統計項目,資料期(民國年),統計值(美元),計量單位(美元),"
    "統計值(新台幣),計量單位(新台幣)"
)
IP_HEAD = "統計項目,行業代碼,行業別,資料期(民國年),統計值(指數),計量單位"


def goods_csv(*cells: tuple[str, str], name="電子產品") -> bytes:
    rows = [f"外銷訂單金額_美元,{name},{m},{v},百萬美元" for m, v in cells]
    return text(GOODS_HEAD, *rows)


def triples(found):
    return [(o.series_code, o.period, o.value, o.value_status) for o in found]


def test_a_goods_file_keeps_a_zero_and_leaves_a_blank_blank():
    body = goods_csv(("07301", "300"), ("11510", "0"), ("11511", ""))
    found = im.parse_file(spec_of("orders_electronics"), body)
    assert triples(found) == [
        ("goods:電子產品", "1984-01", 300.0, "value"),
        ("goods:電子產品", "2026-10", 0.0, "value"),
        ("goods:電子產品", "2026-11", None, "blank"),
    ]
    assert found[0].unit == "百萬美元"


def test_the_total_file_makes_two_series():
    body = text(TOTAL_HEAD, "外銷訂單金額,07301,2627,百萬美元,1056,新臺幣億元")
    found = im.parse_file(spec_of("orders_total"), body)
    assert [(o.series_code, o.value, o.unit) for o in found] == [
        ("total:USD", 2627.0, "百萬美元"),
        ("total:TWD", 1056.0, "新臺幣億元"),
    ]


def test_areas_overseas_production_and_industries_have_their_codes():
    area = text(
        "統計項目,地區代碼,地區別,資料期(民國年),統計值(金額),計量單位",
        "外銷訂單金額_美元,01,美國,11511,40000,百萬美元",
    )
    overseas = text(
        "統計項目,貨品代碼,貨品別,資料期(民國年),統計值(比率),計量單位",
        "海外生產比,00,貨品類別總計,08801,10.62,％",
    )
    industry = text(IP_HEAD, "生產指數,Z   ,工業,08501,29.62,110年=100")
    assert triples(im.parse_file(spec_of("orders_area"), area)) == [
        ("area:美國", "2026-11", 40000.0, "value")
    ]
    assert triples(im.parse_file(spec_of("orders_overseas"), overseas)) == [
        ("overseas:貨品類別總計", "1999-01", 10.62, "value")
    ]
    found = im.parse_file(spec_of("production"), industry)
    assert triples(found) == [("ip:Z", "1996-01", 29.62, "value")]
    assert found[0].unit == "110年=100"


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (goods_csv(("11511", "n/a")), "not a number"),
        (goods_csv(("11511", "nan")), "not a number"),
        (goods_csv(("11513", "1")), "not a month"),
        (goods_csv(("11511", "1"), ("11511", "2")), "twice"),
        (goods_csv(("11511", "1"), name="機械"), "a row of"),
        (text(IP_HEAD, "生產指數,Z,工業,08501,29.62,110年=100"), "the head"),
        (text(GOODS_HEAD, "外銷訂單金額_美元,電子產品,11511"), "wide"),
        (b"<html>error</html>", "no rows"),
    ],
)
def test_a_goods_file_that_does_not_read_raises(body, error):
    with pytest.raises(im.MacroFileError, match=error):
        im.parse_file(spec_of("orders_electronics"), body)


@pytest.mark.parametrize(
    ("key", "code", "head", "item"),
    [
        ("orders_minerals", "goods:礦產品", GOODS_HEAD, "外銷訂單金額_美元,礦產品"),
        (
            "orders_overseas",
            "overseas:礦產品",
            "統計項目,貨品代碼,貨品別,資料期(民國年),統計值(比率),計量單位",
            "海外生產比,11,礦產品",
        ),
    ],
)
def test_minerals_not_given_apart_before_2014_04_are_blank_not_zero(
    key, code, head, item
):
    cells = (("10301", "0"), ("10302", "2.5"), ("10303", "0"), ("10304", "0"))
    body = text(head, *(f"{item},{month},{value},單位" for month, value in cells))
    # Only a 0, and only before April 2014: a figure given later on is kept.
    assert triples(im.parse_file(spec_of(key), body)) == [
        (code, "2014-01", None, "blank"),
        (code, "2014-02", 2.5, "value"),
        (code, "2014-03", None, "blank"),
        (code, "2014-04", 0.0, "value"),
    ]


def goods_table(columns: int, *rows: tuple[str, str, str]) -> bytes:
    """A 財政部 goods table: 總計, (1)電子零組件, then filler columns of 1."""

    names = ["總計", "(1)電子零組件", *(f"貨品{n}" for n in range(columns - 2))]
    rest = ["1"] * (columns - 2)
    return text(
        ",".join(["幣別", *(f"按美元計算(百萬美元)/ {name}" for name in names)]),
        *(",".join([*row, *rest]) for row in rows),
        "",
    )


@pytest.mark.parametrize(
    ("key", "columns"), [("trade_exports", 24), ("trade_imports", 20)]
)
def test_a_goods_table_with_a_column_less_or_more_raises(key, columns):
    row = ("90年 1月", "2", "3")
    assert len(im.parse_file(spec_of(key), goods_table(columns, row))) == columns
    for wrong in (columns - 1, columns + 1):
        with pytest.raises(im.MacroFileError, match=f"{wrong} columns, not {columns}"):
            im.parse_file(spec_of(key), goods_table(wrong, row))


def test_a_trade_table_leaves_out_the_year_s_own_row():
    body = goods_table(
        24,
        ("90年", "126608.592", "21070.237"),
        ("90年 1月", "10064.663", "2020.548"),
        ("115年 (1~11月)", "900000.5", "300000.5"),
        ("115年 11月", "92731.854", "－"),
    )
    found = im.parse_file(spec_of("trade_exports"), body)
    assert [t for t in triples(found) if "貨品" not in t[0]] == [
        ("exports:總計", "2001-01", 10064.663, "value"),
        ("exports:(1)電子零組件", "2001-01", 2020.548, "value"),
        ("exports:總計", "2026-11", 92731.854, "value"),
        ("exports:(1)電子零組件", "2026-11", None, "blank"),
    ]


HAN = (
    "一 二 三 四 五 六 七 八 九 十 十一 十二 十三 十四 十五 十六 十七 十八 十九"
    " 二十 二十一"
).split()


def hs_csv(sections=tuple(HAN)) -> bytes:
    columns = []
    for flow in ("出口", "進口"):
        columns += [f"{flow}/ 總計"]
        for name in sections:
            columns += [f"{flow}/ 第{name}類\u3000甲{name}", f"{flow}/ ０１、章"]
        columns += [f"{flow}/ 其他"]
    head = ["幣別", *(f"按美元計算(千美元)/ {c}" for c in columns)]
    return text(
        ",".join(head),
        ",".join(["90年 1月", *(str(n) for n in range(1, len(columns) + 1))]),
    )


def test_the_hs_table_keeps_the_totals_and_the_21_sections_of_both_flows():
    found = im.parse_file(spec_of("trade_hs"), hs_csv())
    values = {o.series_code: o.value for o in found}
    assert len(values) == 44  # the chapters and the rest are left in the raw
    # By hand: a flow is 1 + 21 x 2 + 1 = 44 columns, section n its column 2n.
    assert values["exports:hs:total"] == 1 and values["exports:hs:01"] == 2
    assert values["exports:hs:10"] == 20 and values["exports:hs:21"] == 42
    assert values["imports:hs:total"] == 45 and values["imports:hs:16"] == 76
    assert found[0].unit == "千美元"


def test_an_hs_table_without_a_section_raises():
    with pytest.raises(im.MacroFileError, match="42 columns, not 44"):
        im.parse_file(spec_of("trade_hs"), hs_csv(tuple(HAN[:-1])))


def etf_json(symbol="EWY", rows=None, status=200) -> bytes:
    rows = rows or [("2026-12-18", 59.5, 100), ("2026-12-21", 61.0, 0)]
    data = [
        {
            "date": day,
            "stock_id": symbol,
            "Open": 60,
            "High": 62.5,
            "Low": 58,
            "Close": 61,
            "Adj_Close": adjusted,
            "Volume": volume,
        }
        for day, adjusted, volume in rows
    ]
    return json.dumps({"status": status, "msg": "success", "data": data}).encode()


def test_an_etf_keeps_the_adjusted_close_and_no_volume_is_null():
    bars = im.parse_file(spec_of("etf_ewy"), etf_json())
    assert [(b.trading_date, b.close, b.adj_close, b.volume) for b in bars] == [
        (date(2026, 12, 18), 61.0, 59.5, 100),
        (date(2026, 12, 21), 61.0, 61.0, None),
    ]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (etf_json("FXI"), "a row of"),
        (etf_json(status=402), "not a success"),
        (etf_json(rows=[("2026-12-18", None, 1)]), "does not read"),
        (etf_json(rows=[("2026-12-18", 0, 1)]), "not one"),
        (etf_json(rows=[("2026-12-18", 1, 1), ("2026-12-18", 1, 1)]), "twice"),
        (b"<html>", "not JSON"),
    ],
)
def test_an_etf_answer_that_does_not_read_raises(body, error):
    with pytest.raises(im.MacroFileError, match=error):
        im.parse_file(spec_of("etf_ewy"), body)


# --- fetch --------------------------------------------------------------------------

NIGHT = datetime(2026, 12, 22, 20, 51)  # naive UTC: 04:51 of the 23rd in Taipei
DAY = date(2026, 12, 23)


class Served:
    def __init__(self, bodies: dict[str, bytes], status: int = 200) -> None:
        self.bodies = {spec_of(key).url: body for key, body in bodies.items()}
        self.status = status
        self.calls: list[str] = []

    def __call__(self, url: str) -> im.Answer:
        self.calls.append(url)
        return im.Answer(self.status, self.bodies[url], "text/csv")


def fetch(folder, bodies, at=NIGHT, served=None, **kwargs):
    served = served or Served(bodies)
    slept: list[float] = []
    clock = iter(range(10_000))
    result = im.fetch_files(
        folder,
        files=list(bodies),
        fetch=served,
        now=lambda: at + timedelta(seconds=sum(slept)),
        sleep=slept.append,
        monotonic=lambda: float(next(clock)),
        **kwargs,
    )
    return result, served, slept


TWO = {"orders_electronics": goods_csv(("11509", "5")), "etf_ewy": etf_json()}


def test_fetch_asks_each_file_once_spaced_and_keeps_its_provenance(tmp_path):
    result, served, slept = fetch(tmp_path, TWO)
    assert result["status"] == "success" and result["requests"] == 2
    assert slept == [pytest.approx(2.6)]  # a second passed of the 3.6
    entry = im.read_manifest(tmp_path)["orders_electronics"]
    assert entry["url"] == spec_of("orders_electronics").url
    assert entry["fetched_at"] == "2026-12-23T04:51:00+08:00"
    assert entry["bytes"] == len(TWO["orders_electronics"])
    again, served, _ = fetch(tmp_path, TWO)
    assert again["requests"] == 0 and served.calls == []
    assert fetch(tmp_path, TWO, again=True)[0]["requests"] == 2


@pytest.mark.parametrize(
    ("taipei_time", "waited"),
    [
        ("08:14", 0),
        ("08:15", 35 * 60),
        ("08:49", 60),
        ("08:50", 0),
        ("21:20", 130 * 60),
        ("05:55", 15 * 60),
    ],
)
def test_no_request_goes_in_the_quiet_times(tmp_path, taipei_time, waited):
    hour, minute = map(int, taipei_time.split(":"))
    at = datetime(2026, 12, 23, hour, minute) - timedelta(hours=8)
    one = {"etf_ewy": etf_json()}
    assert sum(fetch(tmp_path, one, at=at)[2]) == waited


def test_failed_answers_are_not_kept_nor_retried_and_three_in_a_row_stop(tmp_path):
    keys = ["orders_electronics", "orders_metals", "orders_area", "production"]
    bodies = dict.fromkeys(keys, b"busy")
    result, served, _ = fetch(tmp_path, bodies, served=Served(bodies, 503))
    assert len(served.calls) == 3 and "in a row" in result["aborted"]
    assert result["status"] == "partial" and im.read_manifest(tmp_path) == {}


def test_only_the_listed_urls_are_asked_with_a_generic_client_name():
    with pytest.raises(sources.OfficialDataError, match="not one of the files"):
        im.fetch_official("https://service.moea.gov.tw/EE520/opendata/other.csv")
    assert im.USER_AGENT == "python-httpx"
    assert len(im.FILES) == 23 and len(set(im.FILE_KEYS)) == 23


# --- apply --------------------------------------------------------------------------


def put(folder: Path, bodies: dict[str, bytes], day: date = DAY) -> Path:
    folder.mkdir(exist_ok=True)
    at = datetime(day.year, day.month, day.day) - timedelta(hours=3)
    assert fetch(folder, bodies, at=at, again=True)[0]["status"] == "success"
    return folder


def apply(factory, folder, bodies):
    with factory() as db:
        return im.apply_files(db, folder, files=list(bodies))


def macro_rows(factory):
    with factory() as db:
        return [
            (r.period, r.value, r.vintage, r.available_date, r.available_rule)
            for r in db.scalars(
                select(IndustryMacroMonthly).order_by(
                    IndustryMacroMonthly.period, IndustryMacroMonthly.vintage
                )
            )
        ]


def test_apply_writes_with_provenance_and_a_second_run_writes_nothing(
    factory, tmp_path
):
    with factory() as db:
        add_bars(db, weekdays(date(2026, 9, 1), date(2026, 12, 22)))
    folder = put(tmp_path / "f", TWO)
    first = apply(factory, folder, TWO)
    assert first["status"] == "success" and first["inserted"] == 3
    assert first["requests"] == 0
    # 2026-09: after Saturday 31 October, Monday the 2nd.
    assert macro_rows(factory) == [
        ("2026-09", 5.0, DAY, date(2026, 11, 2), im.MOEA_RULE)
    ]
    with factory() as db:
        row = db.scalar(select(IndustryMacroMonthly))
        raw = db.get(RawPayload, row.raw_payload_id)
        assert raw.endpoint == spec_of("orders_electronics").url
        assert (row.source, row.unit) == (im.ORDERS, "百萬美元")
        bars = db.scalars(select(CountryEtfDaily)).all()
        # Friday's US session: Monday; the 21st's: the 22nd.
        assert [b.available_date for b in bars] == [
            date(2026, 12, 21),
            date(2026, 12, 22),
        ]
        assert [b.adj_close for b in bars] == [59.5, 61.0]
        assert db.scalars(select(Instrument.symbol)).all() == ["9901"]
    second = apply(factory, folder, TWO)
    assert second["changed"] == 0 and second["unchanged"] == 3
    with factory() as db:
        assert len(db.scalars(select(RawPayload)).all()) == 2
        assert [r.records for r in db.scalars(select(IngestionRun))] == [1, 2]


def test_a_revision_is_a_new_row_a_study_sees_only_after_it_came(factory, tmp_path):
    with factory() as db:
        add_bars(db, weekdays(date(2026, 9, 1), date(2027, 1, 29)))
    key = "orders_electronics"
    first = {key: goods_csv(("11509", "5"), ("11510", "7"))}
    later = {key: goods_csv(("11509", "6"), ("11510", "7"), ("11511", "8"))}
    apply(factory, put(tmp_path / "a", first), first)
    result = apply(factory, put(tmp_path / "b", later, date(2027, 1, 5)), later)
    assert (result["revised"], result["inserted"], result["unchanged"]) == (1, 1, 1)
    # The new value and the new month: the session after 5 January, a Tuesday.
    came = date(2027, 1, 6)
    assert macro_rows(factory) == [
        ("2026-09", 5.0, DAY, date(2026, 11, 2), im.MOEA_RULE),
        ("2026-09", 6.0, date(2027, 1, 5), came, im.REVISION_RULE),
        ("2026-10", 7.0, DAY, date(2026, 12, 1), im.MOEA_RULE),
        ("2026-11", 8.0, date(2027, 1, 5), came, im.REVISION_RULE),
    ]
    with factory() as db:

        def seen(day):
            return [(r.period, r.value) for r in im.visible_macro(db, day)]

        # Friday, the last day of October and the Sunday after it: nothing yet.
        assert seen(date(2026, 10, 30)) == [] == seen(date(2026, 11, 1))
        assert seen(date(2026, 11, 2)) == [("2026-09", 5.0)]
        # 30 November, the rule day of 2026-10 and a session, does not count.
        assert seen(date(2026, 11, 30)) == [("2026-09", 5.0)]
        assert seen(date(2027, 1, 5)) == [("2026-09", 5.0), ("2026-10", 7.0)]
        assert seen(came) == [("2026-09", 6.0), ("2026-10", 7.0), ("2026-11", 8.0)]
        assert im.visible_macro(db, came, source=im.TRADE) == []
        assert im.visible_macro(db, came, series_codes=["goods:機械"]) == []


def test_a_value_changed_on_the_same_day_is_that_day_s_version(factory, tmp_path):
    with factory() as db:
        add_bars(db, weekdays(date(2026, 9, 1), date(2026, 12, 22)))
    key = "orders_electronics"
    first, again = ({key: goods_csv(("11509", v))} for v in ("5", "6"))
    apply(factory, put(tmp_path / "a", first), first)
    before = macro_rows(factory)
    result = apply(factory, put(tmp_path / "b", again), again)
    assert (result["same_day_changed"], result["inserted"], result["revised"]) == (
        1,
        0,
        0,
    )
    # One row still, its value the later read's, its dates as they were.
    assert macro_rows(factory) == [(before[0][0], 6.0, *before[0][2:])]
    with factory() as db:
        row = db.scalar(select(IndustryMacroMonthly))
        raws = db.scalars(select(RawPayload.id).order_by(RawPayload.id)).all()
        assert len(raws) == 2 and row.raw_payload_id == raws[-1]


def test_a_study_sees_an_etf_session_from_the_next_twse_session(factory, tmp_path):
    with factory() as db:
        add_bars(db, weekdays(date(2026, 12, 1), date(2026, 12, 22)))
    one = {"etf_ewy": etf_json()}
    apply(factory, put(tmp_path / "f", one), one)
    with factory() as db:

        def seen(day):
            return [b.trading_date.day for b in im.visible_etf(db, day, "EWY")]

        assert seen(date(2026, 12, 18)) == []
        assert seen(date(2026, 12, 21)) == [18]
        assert seen(date(2026, 12, 22)) == [18, 21]


def test_a_dividend_rewrites_the_adjusted_closes_in_place(factory, tmp_path):
    one = {"etf_ewy": etf_json()}
    apply(factory, put(tmp_path / "a", one), one)
    later = {"etf_ewy": etf_json(rows=[("2026-12-18", 58, 100), ("2026-12-21", 61, 0)])}
    result = apply(factory, put(tmp_path / "b", later, date(2027, 1, 5)), later)
    assert (result["revised"], result["unchanged"], result["inserted"]) == (1, 1, 0)
    older = apply(factory, tmp_path / "a", one)  # the older file changes nothing
    assert (older["older_than_stored"], older["changed"]) == (1, 0)
    with factory() as db:
        bars = db.scalars(select(CountryEtfDaily)).all()
        assert [b.adj_close for b in bars] == [58.0, 61.0]


def test_a_date_that_becomes_known_is_filled_without_a_new_row(factory, tmp_path):
    one = {"orders_electronics": goods_csv(("11511", "5"))}
    folder = put(tmp_path / "f", one)
    assert apply(factory, folder, one)["pending_available"] == 1
    with factory() as db:
        new_year = date(2027, 1, 1)
        add_bars(db, weekdays(date(2026, 12, 1), date(2027, 1, 5), new_year))
    result = apply(factory, folder, one)
    assert (result["dated"], result["inserted"]) == (1, 0)
    assert macro_rows(factory)[0][3] == date(2027, 1, 4)


def test_a_file_that_fails_leaves_nothing_and_the_others_go_on(factory, tmp_path):
    bodies = {
        "orders_electronics": goods_csv(("11509", "5"), ("11510", "x")),
        "orders_machinery": goods_csv(("11509", "9"), name="機械"),
        "orders_metals": goods_csv(("11509", "9"), name="基本金屬及其製品"),
    }
    folder = put(tmp_path / "f", bodies)
    (folder / "orders_metals").write_bytes(b"cut")
    result = apply(factory, folder, bodies)
    assert result["status"] == "partial" and result["inserted"] == 1
    assert [f["file"] for f in result["failed"]] == [
        "orders_electronics",
        "orders_metals",
    ]
    with factory() as db:
        assert len(db.scalars(select(IngestionRun)).all()) == 1


def test_apply_refuses_without_files_or_off_the_research_database(factory, tmp_path):
    with factory() as db, pytest.raises(im.Refused, match="run fetch first"):
        im.apply_files(db, tmp_path / "none")
    refused = im.run_macro_apply(str(tmp_path), db_path=tmp_path / "stock.db")
    assert refused["status"] == "refused"


def test_the_etf_summary_lists_what_one_lacks_and_another_has():
    monday = date(2026, 12, 7)
    days = [monday + timedelta(days=n) for n in range(5)]
    found = im.etf_summary({"A": {days[0], days[4]}, "B": {days[0], days[2], days[4]}})
    assert found["A"]["missing"] == ["2026-12-09"]
    assert found["A"]["weekdays_without_any"] == {2026: 2}
    assert found["B"]["missing"] == [] and found["B"]["rows"] == 3


# --- the command --------------------------------------------------------------------


def test_only_apply_needs_the_research_database_and_holds_maintenance(
    tmp_path, monkeypatch
):
    from argparse import Namespace

    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    fetching, applying = (
        Namespace(command="industry-macro", industry_macro_command=name)
        for name in ("fetch", "apply")
    )
    assert cli.research_command_refusal(fetching) is None
    assert cli.research_command_refusal(applying) is not None
    assert cli.maintenance_guarded(fetching) is None
    assert cli.maintenance_guarded(applying) == "industry-macro apply"


# --- nothing else reads the tables --------------------------------------------------


def test_no_page_briefing_list_or_job_names_the_tables():
    names = re.compile(
        r"country_etf_daily|CountryEtfDaily|industry_macro|IndustryMacroMonthly"
    )
    allowed = {
        "backend/app/models.py",
        "backend/app/migration_revisions.py",
        "backend/app/migrations.py",
        "backend/worker/industry_macro.py",
        "backend/worker/cli.py",
    }
    found = {
        path.relative_to(ROOT).as_posix()
        for folder in ("backend/app", "backend/worker")
        for path in (ROOT / folder).rglob("*.py")
        if names.search(path.read_text(encoding="utf-8"))
    }
    assert found == allowed


# --- the migration ------------------------------------------------------------------

REVISION = "0085_industry_macro"
TABLES = (IndustryMacroMonthly, CountryEtfDaily)


def _objects(engine) -> dict[tuple[str, str], str | None]:
    with engine.connect() as connection:
        return {
            (kind, name): sql
            for kind, name, sql in connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_schema"
                " WHERE tbl_name != 'alembic_version'"
            )
        }


def test_the_migration_adds_two_tables_like_the_models_and_goes_down_again(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.db import Base
    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    models = create_engine(f"sqlite:///{tmp_path / 'c.db'}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    tables = {t.__tablename__ for t in TABLES}
    try:
        # 0001 makes every model's table: go down first, so 0085 makes the two.
        command.upgrade(config, REVISION)
        command.downgrade(config, previous)
        before = _objects(engine)
        assert not tables & {name for _, name in before}
        command.upgrade(config, REVISION)
        after = _objects(engine)
        assert {k: v for k, v in after.items() if k in before} == before
        added = {name for _, name in set(after) - set(before)}
        assert {n for n in added if not n.startswith(("ix_", "sqlite_"))} == tables
        assert {n for n in added if n.startswith("ix_")} == {
            "ix_industry_macro_monthly_available_date",
            "ix_country_etf_daily_available_date",
        }
        Base.metadata.create_all(models, tables=[t.__table__ for t in TABLES])
        migrated, made = inspect(engine), inspect(models)
        for table in tables:
            for read in ("get_columns", "get_indexes", "get_unique_constraints"):
                left, right = (getattr(i, read)(table) for i in (migrated, made))
                assert repr(left) == repr(right), (table, read)
            assert [k["referred_table"] for k in migrated.get_foreign_keys(table)] == [
                "raw_payloads"
            ]
        command.downgrade(config, previous)
        assert _objects(engine) == before
    finally:
        engine.dispose()
        models.dispose()
