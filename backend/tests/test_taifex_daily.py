"""TAIFEX daily futures and options of the research DB (Issue #1333).

The answers have the shape of the files #1315 captured (evidence 1315/raw,
2026-12-06): the ``futDataDown``/``optDataDown`` year files (a zip of cp950
CSVs; 16 columns to 2015, 17 in 2016 with its spread rows one cell short, 19
and 20 later with a trailing empty cell), a ``down_type=1`` month, the
大額交易人 CSVs with their note rows, and the OpenAPI ``SSFLists``/``SSOLists``.
The contracts, names and numbers are made up.
"""

from __future__ import annotations

import argparse
import io
import json
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    OptionDailySummary,
    RawPayload,
    StockFuturesDaily,
    TaifexContract,
)
from app.raw_paths import read_raw_bytes
from worker import futures_history, sources
from worker import taifex_daily as td

FUT_FIELDS = list(futures_history.FIELDS)  # 19
OPT_FIELDS = [
    "交易日期",
    "契約",
    "到期月份(週別)",
    "履約價",
    "買賣權",
    "開盤價",
    "最高價",
    "最低價",
    "收盤價",
    "成交量",
    "結算價",
    "未沖銷契約數",
    "最後最佳買價",
    "最後最佳賣價",
    "歷史最高價",
    "歷史最低價",
    "是否因訊息面暫停交易",
    "交易時段",
    "漲跌價",
    "漲跌%",
]  # 20 (2023); the first 16 to 2010, 17 in 2016
LTF_NOTES = [
    "月份類別格式: 666666為所有週到期契約合計，999999 為所有契約合計。",
    "交易人類別格式： 0 為前五大或前十大交易人，1 為其中屬於特定法人者",
]

D0103, D0118, D0119, D0201 = (
    date(2023, 1, 3),
    date(2023, 1, 18),  # the third Wednesday: 202301's last trading day
    date(2023, 1, 19),
    date(2023, 2, 1),
)
# Taipei 2024-02-10 11:00: yesterday is 2024-02-09, 2024 is the current year.
MORNING = datetime(2024, 2, 10, 3, 0, tzinfo=timezone.utc)


def padded(day: date) -> str:
    return f"{day:%Y/%m/%d}"


def bare(day: date) -> str:
    return f"{day.year}/{day.month}/{day.day}"


def fut(day, contract, month, *, close="-", vol="0", oi="0", session="一般", **more):
    cells = dict.fromkeys(FUT_FIELDS, "-")
    cells.update(
        {
            "交易日期": padded(day) if isinstance(day, date) else day,
            "契約": contract,
            "到期月份(週別)": f"{month}  ",
            "開盤價": more.get("open", close),
            "最高價": more.get("high", close),
            "最低價": more.get("low", close),
            "收盤價": close,
            "成交量": vol,
            "結算價": more.get("settle", close),
            "未沖銷契約數": oi,
            "是否因訊息面暫停交易": "",
            "交易時段": session,
            "價差對單式委託成交量": "",
        }
    )
    return cells


def opt(day, product, month, side, *, vol="0", oi="0", strike="15000", **more):
    cells = dict.fromkeys(OPT_FIELDS, "-")
    cells.update(
        {
            "交易日期": padded(day) if isinstance(day, date) else day,
            "契約": product,
            "到期月份(週別)": f"{month}  ",
            "履約價": strike,
            "買賣權": side,
            "成交量": vol,
            "未沖銷契約數": oi,
            "是否因訊息面暫停交易": "",
            "交易時段": more.get("session", "一般"),
        }
    )
    return cells


def csv_bytes(header, rows, *, trailing=True, eof=False, notes=()):
    lines = [",".join(header)]
    for row in rows:
        cells = [row[name] for name in header] if isinstance(row, dict) else row
        lines.append(",".join(cells) + ("," if trailing else ""))
    if notes:
        lines.append("")
        lines.extend(notes)
    text = "\r\n".join(lines) + "\r\n" + ("\x1a" if eof else "")
    return text.encode("cp950")


def zipped(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            # A fixed time: the bytes (and the test ids made of them) are the
            # same on every pytest-xdist worker.
            archive.writestr(zipfile.ZipInfo(name, (2023, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


FUT_2023 = [
    fut(D0103, "CDF", "202301", open="500", high="510", low="495", close="505",
        vol="100", settle="505", oi="1000"),
    fut(D0103, "CDF", "202302", vol="10", oi="50"),
    fut(D0103, "CDF", "202301W1", close="504", vol="7", oi="3"),
    fut(D0103, "CDF", "202301/202302", close="-1", vol="5"),
    fut(D0103, "CDF", "202301", close="507", vol="999", oi="-", session="盤後"),
    fut(D0103, "CD1", "202301", close="250", vol="1", oi="2"),
    fut(D0103, "DMF", "202301", close="30", vol="2", oi="3"),
    fut(D0103, "DTF", "202301", close="40", vol="1", oi="1"),
    fut(D0103, "TX", "202301", close="14200", vol="90000", oi="80000"),
    fut(D0103, "MTX", "202301", close="14200", vol="9000", oi="8000"),
    fut(D0103, "XIF", "202301", close="9000", vol="9", oi="8"),
    fut(D0118, "CDF", "202301", close="520", vol="300", oi="0"),
    fut(D0118, "CDF", "202302", close="521", vol="20", oi="60"),
    fut(D0119, "CDF", "202302", close="522", vol="30", oi="80"),
    fut(D0119, "CDF", "202303", vol="0", oi="5"),
]  # fmt: skip
OPT_2023_01 = [
    opt(D0103, "TXO", "202301", "買權", vol="100", oi="1000"),
    opt(D0103, "TXO", "202301", "賣權", vol="200", oi="2000"),
    opt(D0103, "TXO", "202301W1", "買權", vol="50", oi="10", strike="15100"),
    opt(D0103, "TXO", "202301", "買權", vol="999", oi="-", session="盤後"),
    opt(D0103, "CDO", "202301", "買權", vol="3", oi="4", strike="500.0000"),
    opt(D0103, "CDO", "202301", "賣權", vol="0", oi="0", strike="500.0000"),
]
OPT_2023_02 = [
    opt(D0201, "TXO", "202302", "買權", vol="11", oi="12"),
    opt(D0201, "TXO", "202302", "賣權", vol="-", oi="13"),
]
LTF_FIELDS = list(td.LARGE_TRADER_FUTURES_FIELDS)
LTO_FIELDS = list(td.LARGE_TRADER_OPTIONS_FIELDS)


def ltf(day, code, name):
    return [padded(day), f"{code}    ", f"{name}      ", "999999  "] + ["1"] * 6


def lto(day, code, name):
    return [padded(day), f"{code}    ", name, "買權", "999999  "] + ["1"] * 6


SSF = [
    {
        "Contract": "CDF",
        "UnderlyingStock": "台灣積體電路製造股份有限公司",
        "StockCode": "2330",
        "StockName": "台積電",
        "Type": "上市普通股標的證券",
    }
]
SSO = [{**SSF[0], "Contract": "CDO"}]


def unit(feed, label, start, end, natural_end=None):
    return td.Unit(feed, label, start, end, natural_end or end)


Y2023 = unit("futures", "2023", date(2023, 1, 1), date(2023, 12, 31))
O2023 = unit("options", "2023", date(2023, 1, 1), date(2023, 12, 31))
LTF_Q1 = unit("large-trader-futures", "2023Q1", date(2023, 1, 1), date(2023, 3, 31))
LTO_Q1 = unit("large-trader-options", "2023Q1", date(2023, 1, 1), date(2023, 3, 31))


def answers():
    return {
        Y2023.endpoint: zipped({"2023_fut.csv": csv_bytes(FUT_FIELDS, FUT_2023)}),
        O2023.endpoint: zipped(
            {
                "2023_opt_01.csv": csv_bytes(OPT_FIELDS, OPT_2023_01),
                "2023_opt_02.csv": csv_bytes(OPT_FIELDS, OPT_2023_02),
            }
        ),
        LTF_Q1.endpoint: csv_bytes(
            LTF_FIELDS,
            [
                ltf(D0103, "TX", "臺股期貨(TX+MTX/4+TMF/20)"),
                ltf(D0103, "CD", "台積電期貨"),
                ltf(D0103, "DM", "寶來證期貨                    -已下市"),
                ltf(D0103, "XIF", "非金電期貨"),
            ],
            trailing=False,
            notes=LTF_NOTES,
        ),
        LTO_Q1.endpoint: csv_bytes(
            LTO_FIELDS,
            [lto(D0103, "TXO", "臺指"), lto(D0103, "CD", "台積電")],
            trailing=False,
            notes=LTF_NOTES,
        ),
        td.SSF_LIST: SSF,
        td.SSO_LIST: SSO,
    }


class Fetcher:
    def __init__(self, given=None):
        self.answers = answers() if given is None else given
        self.calls: list[str] = []

    def endpoint(self, url, form):
        return url + "?" + "&".join(f"{k}={v}" for k, v in form.items())

    def post(self, url, form):
        key = self.endpoint(url, form)
        self.calls.append(key)
        return self._answer(key)

    def json(self, url):
        self.calls.append(url)
        return self._answer(url)

    def _answer(self, key):
        answer = self.answers.get(key)
        if answer is None:
            raise RuntimeError(f"no answer for {key}")
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_instrument(
            db, "TWSE", "2330", "台積電", [date(2022, 12, 1), date(2024, 2, 8)]
        )
        # Delisted after January 2023; its name is the 大額交易人 one.
        add_instrument(
            db,
            "TWSE",
            "2854",
            "寶來證",
            [date(2022, 12, 1), date(2023, 1, 31)],
            status="delisted",
        )
        db.commit()
    yield maker
    engine.dispose()


def add_instrument(db, exchange, code, name, days, *, status="active"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=code,
        name=name,
        instrument_type="stock",
        status=status,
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
                source=exchange.lower(),
            )
        )
    db.flush()
    return instrument.id


def run(factory, fetcher, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("reuse", ())
    kwargs.setdefault("first_month", date(2023, 1, 1))
    kwargs.setdefault("last_month", date(2023, 3, 1))
    with factory() as db:
        return td.backfill(db, post=fetcher.post, fetch_json=fetcher.json, **kwargs)


def futures_rows(factory):
    with factory() as db:
        return {
            (row.trade_date, row.contract): row
            for row in db.scalars(select(StockFuturesDaily))
        }


def option_rows(factory):
    with factory() as db:
        return {
            (row.trade_date, row.product): row
            for row in db.scalars(select(OptionDailySummary))
        }


def contracts(factory):
    with factory() as db:
        return {
            (row.kind, row.contract): row for row in db.scalars(select(TaifexContract))
        }


def instrument_id(factory, code):
    with factory() as db:
        return db.scalar(select(Instrument.id).where(Instrument.symbol == code))


# --- parsing --------------------------------------------------------------------------


def test_a_2023_year_file_gives_one_row_a_stock_contract_and_session():
    data = zipped({"2023_fut.csv": csv_bytes(FUT_FIELDS, FUT_2023, eof=True)})
    parsed = td.parse_futures(data, Y2023)
    assert set(parsed.rows) == {
        (D0103, "CDF"),
        (D0103, "CD1"),
        (D0103, "DMF"),
        (D0103, "DTF"),
        (D0118, "CDF"),
        (D0119, "CDF"),
    }
    first = parsed.rows[(D0103, "CDF")]
    # The near month's prices; every single-month and weekly row's volume and
    # open interest, never the spread's or the after-hours one's.
    assert first == {
        "near_month": "202301",
        "open": 500.0,
        "high": 510.0,
        "low": 495.0,
        "close": 505.0,
        "settlement_price": 505.0,
        "volume": 117,
        "open_interest": 1053,
    }
    assert parsed.counts == {"spread_rows": 1, "after_hours_rows": 1}
    assert parsed.other_codes == {"TX": 1, "MTX": 1, "XIF": 1}
    assert parsed.members == [{"name": "2023_fut.csv", "columns": 19, "rows": 15}]


def test_the_expiring_month_is_the_near_month_on_its_last_day_then_the_next():
    parsed = td.parse_futures(
        zipped({"2023_fut.csv": csv_bytes(FUT_FIELDS, FUT_2023)}), Y2023
    )
    expiry, after = parsed.rows[(D0118, "CDF")], parsed.rows[(D0119, "CDF")]
    assert (expiry["near_month"], expiry["close"], expiry["volume"]) == (
        "202301",
        520.0,
        320,
    )
    assert (after["near_month"], after["close"], after["volume"]) == (
        "202302",
        522.0,
        30,
    )


def test_a_day_with_only_weekly_contracts_has_no_near_month():
    rows = [fut(D0103, "CDF", "202301W1", close="1", vol="1", oi="1")]
    parsed = td.parse_futures(zipped({"f.csv": csv_bytes(FUT_FIELDS, rows)}), Y2023)
    assert parsed.rows == {}
    assert parsed.no_near_month == ["2023-01-03 CDF"]


def test_an_old_16_column_year_file_reads_unpadded_dates_and_dashes():
    header = FUT_FIELDS[:16]
    rows = [
        {**fut(date(2010, 1, 25), "CDF", "201002", close="61.5", vol="146", oi="35"),
         "交易日期": "2010/1/25"},
        {**fut(date(2010, 1, 25), "CDF", "201003", vol="-", oi="0"),
         "交易日期": "2010/1/25"},
        {**fut(date(2010, 1, 27), "CJF", "201002", close="-", vol="-", oi="4",
               settle="18.45"), "交易日期": "2010/1/27"},
        {**fut(date(2010, 1, 27), "CJF", "201002/201003", close="0", vol="0"),
         "交易日期": "2010/1/27"},
    ]  # fmt: skip
    year = unit("futures", "2010", date(2010, 1, 1), date(2010, 12, 31))
    parsed = td.parse_futures(
        zipped({"2010_fut.csv": csv_bytes(header, rows, trailing=False)}), year
    )
    assert parsed.rows[(date(2010, 1, 25), "CDF")]["volume"] == 146
    quiet = parsed.rows[(date(2010, 1, 27), "CJF")]
    # ``-`` is NULL, never 0; the settlement price stays.
    assert quiet["close"] is None and quiet["volume"] is None
    assert quiet["settlement_price"] == 18.45 and quiet["open_interest"] == 4
    assert parsed.members[0]["columns"] == 16


def test_the_2016_layout_keeps_its_short_spread_rows_out():
    header = FUT_FIELDS[:17]
    rows = [
        [bare(date(2016, 1, 4)), "CKF", "201601"]
        + ["20", "21", "19", "20", "-", "-", "50", "20", "70", "-", "-", "-", "-"]
        + [""],
        # A spread row one cell short, as the 2016 file has them.
        [bare(date(2016, 1, 4)), "CKF", "201601/201602"]
        + ["0", "0", "0", "0", "-", "-", "50", "-", "-", "-0.03", "0.05", "0", "0"],
    ]
    year = unit("futures", "2016", date(2016, 1, 1), date(2016, 12, 31))
    parsed = td.parse_futures(
        zipped({"2016_fut.csv": csv_bytes(header, rows, trailing=False)}), year
    )
    assert parsed.rows[(date(2016, 1, 4), "CKF")]["volume"] == 50
    assert parsed.counts["spread_rows"] == 1


Y2017 = unit("futures", "2017", date(2017, 1, 1), date(2017, 12, 31))
D2017 = date(2017, 6, 1)


def short(cells, names=FUT_FIELDS[:-1]):
    """The row without its last cell, as the 2017 file has its single months."""

    return [cells[name] for name in names]


def test_the_2017_layout_reads_its_single_months_one_cell_short():
    rows = [
        short(fut(D2017, "CKF", "201706", close="117.05", vol="12", oi="30")),
        short(fut(D2017, "CKF", "201707", close="118", vol="3", oi="4")),
        short(fut(D2017, "CKF", "201706", close="117.5", vol="9", session="盤後")),
        # The spread rows fill 價差對單式委託成交量, the 19th cell.
        {**fut(D2017, "CKF", "201706/201707", close="0.95", vol="2"),
         "價差對單式委託成交量": "6"},
        short(fut(D2017, "XJF", "201706", close="117.05", vol="5", oi="5")),
    ]  # fmt: skip
    data = zipped({"2017_fut.csv": csv_bytes(FUT_FIELDS, rows, trailing=False)})
    parsed = td.parse_futures(data, Y2017)
    assert parsed.rows == {
        (D2017, "CKF"): {
            "near_month": "201706",
            "open": 117.05,
            "high": 117.05,
            "low": 117.05,
            "close": 117.05,
            "settlement_price": 117.05,
            "volume": 15,
            "open_interest": 34,
        }
    }
    assert parsed.counts == {"spread_rows": 1, "after_hours_rows": 1}
    assert parsed.other_codes == {"XJF": 1}
    assert parsed.members == [{"name": "2017_fut.csv", "columns": 19, "rows": 5}]


OPT_2025 = [
    opt(date(2025, 3, 3), "TXO", "202503", "買權", vol="40", oi="400"),
    opt(date(2025, 3, 3), "TXO", "202503W1", "賣權", vol="60", oi="600"),
    opt(date(2025, 3, 3), "TXO", "202503", "賣權", vol="7", oi="-", session="盤後"),
]


def test_the_2025_option_layout_drops_its_trailing_empty_column():
    # 21 names, the last one empty; every row 21 cells, the last one blank.
    rows = [[row[name] for name in OPT_FIELDS] for row in OPT_2025]
    year = unit("options", "2025", date(2025, 1, 1), date(2025, 12, 31))
    data = zipped({"2025_opt_03.csv": csv_bytes(OPT_FIELDS + [""], rows)})
    parsed = td.parse_options(data, year)
    assert parsed.rows == {
        (date(2025, 3, 3), "TXO"): {
            "call_volume": 40,
            "put_volume": 60,
            "call_open_interest": 400,
            "put_open_interest": 600,
        }
    }
    assert parsed.counts == {"after_hours_rows": 1}
    assert parsed.members == [{"name": "2025_opt_03.csv", "columns": 20, "rows": 3}]


def test_the_2026_option_month_reads_past_its_contract_expiry_column():
    # 22 names: 契約到期日 and a trailing empty one; rows of 21 cells.
    rows = [
        [row[name] for name in OPT_FIELDS] + ["20260121"]
        for row in [
            opt(date(2026, 1, 2), "CDO", "202601", "買權", vol="5", oi="8"),
            opt(date(2026, 1, 2), "CDO", "202601", "賣權", vol="1", oi="2"),
            opt(date(2026, 1, 2), "CDO", "202601", "買權", vol="9", session="盤後"),
        ]
    ]
    month = unit("options", "2026-01", date(2026, 1, 1), date(2026, 1, 31))
    header = OPT_FIELDS + ["契約到期日", ""]
    parsed = td.parse_options(csv_bytes(header, rows, trailing=False), month)
    assert parsed.rows == {
        (date(2026, 1, 2), "CDO"): {
            "call_volume": 5,
            "put_volume": 1,
            "call_open_interest": 8,
            "put_open_interest": 2,
        }
    }
    assert parsed.counts == {"after_hours_rows": 1}
    assert parsed.members == [{"name": "csv", "columns": 21, "rows": 3}]


def test_friday_weekly_options_sum_like_the_wednesday_ones():
    # From 2025 the Friday weeklies are YYYYMMFn, beside YYYYMMWn.
    day = date(2025, 7, 7)
    rows = [
        opt(day, "TXO", "202507", "買權", vol="10", oi="100"),
        opt(day, "TXO", "202507W2", "買權", vol="20", oi="200"),
        opt(day, "TXO", "202507F2", "買權", vol="30", oi="300"),
        opt(day, "TXO", "202507F2", "賣權", vol="4", oi="40"),
    ]
    year = unit("options", "2025", date(2025, 1, 1), date(2025, 12, 31))
    parsed = td.parse_options(zipped({"o.csv": csv_bytes(OPT_FIELDS, rows)}), year)
    assert parsed.rows == {
        (day, "TXO"): {
            "call_volume": 60,
            "put_volume": 4,
            "call_open_interest": 600,
            "put_open_interest": 40,
        }
    }


@pytest.mark.parametrize("month", ["202507X2", "202507F", "202507FF", "2025F2"])
def test_another_weekly_letter_still_fails(month):
    rows = [opt(date(2025, 7, 7), "TXO", month, "買權")]
    year = unit("options", "2025", date(2025, 1, 1), date(2025, 12, 31))
    with pytest.raises(td.LayoutError, match="到期月份"):
        td.parse_options(zipped({"o.csv": csv_bytes(OPT_FIELDS, rows)}), year)


@pytest.mark.parametrize(
    ("header", "row", "error"),
    [
        # Two cells short under the 2017 header.
        (FUT_FIELDS, short(fut(D2017, "CKF", "201706"))[:-1], "a row of 17 cells"),
        # One cell short, but the header does not end in 價差對單式委託成交量.
        (FUT_FIELDS[:-1], short(fut(D2017, "CKF", "201706"))[:-1], "a row of 17"),
        # The 2017 header with an empty name at its end: not an options file.
        (FUT_FIELDS + [""], short(fut(D2017, "CKF", "201706")), "unknown columns"),
    ],
    ids=["two-short", "not-the-spread-volume-header", "futures-trailing-empty"],
)
def test_a_2017_like_futures_file_that_does_not_read_raises(header, row, error):
    data = zipped({"f.csv": csv_bytes(header, [row], trailing=False)})
    with pytest.raises(td.LayoutError, match=error):
        td.parse_futures(data, Y2017)


@pytest.mark.parametrize(
    "header",
    [
        OPT_FIELDS[:5] + [""] + OPT_FIELDS[5:],  # an empty name in the middle
        OPT_FIELDS + ["", ""],  # still one empty after dropping the last
        OPT_FIELDS + ["新欄位", ""],  # a name it does not know
        OPT_FIELDS + ["新欄位"],
    ],
    ids=[
        "empty-in-the-middle",
        "two-empty-at-the-end",
        "unknown-then-empty",
        "unknown",
    ],
)
def test_an_option_header_that_does_not_read_raises(header):
    year = unit("options", "2025", date(2025, 1, 1), date(2025, 12, 31))
    data = zipped({"o.csv": csv_bytes(header, [], trailing=False)})
    with pytest.raises(td.LayoutError, match="unknown columns"):
        td.parse_options(data, year)


def test_a_month_download_reads_like_the_year_file():
    month = unit("futures", "2024-01", date(2024, 1, 1), date(2024, 1, 31))
    rows = [fut(date(2024, 1, 2), "CDF", "202401", close="590", vol="9", oi="8")]
    parsed = td.parse_futures(csv_bytes(FUT_FIELDS, rows), month)
    assert parsed.rows[(date(2024, 1, 2), "CDF")]["close"] == 590.0


def test_options_sum_calls_and_puts_of_the_regular_session():
    data = zipped(
        {
            "2023_opt_01.csv": csv_bytes(OPT_FIELDS, OPT_2023_01),
            "2023_opt_02.csv": csv_bytes(OPT_FIELDS, OPT_2023_02),
        }
    )
    parsed = td.parse_options(data, O2023)
    assert parsed.rows[(D0103, "TXO")] == {
        "call_volume": 150,
        "put_volume": 200,
        "call_open_interest": 1010,
        "put_open_interest": 2000,
    }
    assert parsed.rows[(D0103, "CDO")]["put_volume"] == 0
    assert parsed.rows[(D0201, "TXO")]["put_volume"] is None
    assert parsed.counts["after_hours_rows"] == 1
    assert [m["columns"] for m in parsed.members] == [20, 20]


def test_an_old_16_column_option_year_file_reads():
    header = OPT_FIELDS[:16]
    rows = [
        {**opt(date(2003, 1, 2), "AAO", "200301", "買權", vol="5", oi="6"),
         "交易日期": "2003/1/2"},
        {**opt(date(2003, 1, 2), "AAO", "200301", "賣權", vol="0", oi="1"),
         "交易日期": "2003/1/2"},
    ]  # fmt: skip
    year = unit("options", "2003", date(2003, 1, 1), date(2003, 12, 31))
    parsed = td.parse_options(zipped({"2003_opt.csv": csv_bytes(header, rows)}), year)
    assert parsed.rows[(date(2003, 1, 2), "AAO")] == {
        "call_volume": 5,
        "put_volume": 0,
        "call_open_interest": 6,
        "put_open_interest": 1,
    }


def _futures_with(header=None, rows=None):
    return zipped(
        {"f.csv": csv_bytes(header or FUT_FIELDS, rows if rows is not None else [])}
    )


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (_futures_with(FUT_FIELDS[:-1] + ["新欄位"]), "unknown columns"),
        (_futures_with([n for n in FUT_FIELDS if n != "結算價"]), "missing"),
        (_futures_with(FUT_FIELDS + ["交易時段"]), "unknown columns"),
        (
            zipped(
                {
                    "f.csv": csv_bytes(
                        FUT_FIELDS,
                        [[padded(D0103), "CDF", "202301", "1", "1"]],
                    )
                }
            ),
            "a row of 6 cells",
        ),
        (_futures_with(rows=[fut("2023/13/01", "CDF", "202301")]), "unreadable date"),
        (_futures_with(rows=[fut(date(2022, 12, 30), "CDF", "202301")]), "outside"),
        (_futures_with(rows=[fut(D0103, "CDF", "202301", session="夜")]), "session"),
        (_futures_with(rows=[fut(D0103, "CDF", "2023-01")]), "到期月份"),
        (_futures_with(rows=[fut(D0103, "CDF", "202301", vol="1.5")]), "count"),
        (_futures_with(rows=[fut(D0103, "CDF", "202301", close="abc")]), "price"),
        (b"<html><body>error</body></html>", "HTML"),
        (csv_bytes(FUT_FIELDS, []), "not a zip"),
        (zipped({"readme.txt": b"x"}), "not CSV"),
        (zipped({"f.csv": "交易日期".encode("utf-8") + b"\xff\xfe"}), "does not read"),
    ],
    ids=lambda value: value if isinstance(value, str) else "data",
)
def test_a_futures_file_that_does_not_read_raises(data, error):
    with pytest.raises(td.LayoutError, match=error):
        td.parse_futures(data, Y2023)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"買賣權": "權"}, "買賣權"),
        ({"到期月份(週別)": "202301/202302"}, "spread"),
        ({"契約": ""}, "product"),
    ],
)
def test_an_option_row_that_does_not_read_raises(change, error):
    rows = [{**opt(D0103, "TXO", "202301", "買權"), **change}]
    with pytest.raises(td.LayoutError, match=error):
        td.parse_options(zipped({"o.csv": csv_bytes(OPT_FIELDS, rows)}), O2023)


def test_large_trader_names_skip_the_notes_and_keep_their_dates():
    parsed = td.parse_large_trader(answers()[LTF_Q1.endpoint], LTF_Q1)
    assert parsed.names["DM"] == {"寶來證期貨 -已下市": ["2023-01-03", "2023-01-03"]}
    assert parsed.members[0]["notes"] == 2
    rows = [ltf(D0103, "CD", "台積電期貨")]
    late = csv_bytes(LTF_FIELDS, rows + [["注意"]] + rows, trailing=False)
    with pytest.raises(td.LayoutError, match="after the notes"):
        td.parse_large_trader(late, LTF_Q1)
    with pytest.raises(td.LayoutError, match="unknown columns"):
        td.parse_large_trader(csv_bytes(LTO_FIELDS, []), LTF_Q1)


def test_names_normalize_to_the_instrument_name():
    assert td.normalized_name("寶來證期貨                    -已下市") == "寶來證"
    assert td.normalized_name("小型國巨期貨") == "國巨"
    assert td.normalized_name("國巨*") == "國巨"
    # The 2004 大額交易人 option file writes 臺積電; the instrument is 台積電.
    assert td.normalized_name("臺積電") == td.normalized_name("台積電") == "台積電"


def test_which_codes_are_stock_contracts():
    for code in ("CDF", "CD1", "QEF"):
        assert td.is_stock_futures(code)
    for code in ("TX", "MTX", "XIF", "SXF", "I5F", "ZEF", "T5F"):
        assert not td.is_stock_futures(code)
    assert td.is_stock_option("CDO") and td.is_stock_option("CDA")
    assert not td.is_stock_option("TXO") and not td.is_stock_option("TEO")


# --- units ----------------------------------------------------------------------------


def test_years_before_this_one_use_the_year_file_and_this_year_its_months(factory):
    yesterday = date(2024, 2, 9)
    with factory() as db:
        units = td.plan_units(
            db, "futures", date(2023, 11, 1), date(2024, 2, 1), yesterday
        )
        assert [(u.label, u.start, u.end) for u in units] == [
            ("2023", date(2023, 1, 1), date(2023, 12, 31)),
            ("2024-01", date(2024, 1, 1), date(2024, 1, 31)),
            ("2024-02", date(2024, 2, 1), date(2024, 2, 9)),
        ]
        assert units[1].form == {
            "down_type": "1",
            "commodity_id": "all",
            "commodity_id2": "",
            "queryStartDate": "2024/01/01",
            "queryEndDate": "2024/01/31",
        }
        assert units[0].form == {"down_type": "2", "his_year": "2023"}
        # Before 1998 nothing; options from 2001.
        assert (
            td.plan_units(db, "futures", date(1990, 1, 1), date(1997, 12, 1), yesterday)
            == []
        )
        assert (
            td.plan_units(db, "options", date(1998, 1, 1), date(2001, 1, 1), yesterday)[
                0
            ].label
            == "2001"
        )
        # A year once stored month by month keeps its months.
        db.add(
            IngestionRun(
                run_type=td.RUN_TYPE,
                source="futures",
                run_date=date(2023, 12, 1),
                status="success",
                request_key="taifex_daily:futures:2023-12",
                metadata_json={},
            )
        )
        db.flush()
        labels = [
            u.label
            for u in td.plan_units(
                db, "futures", date(2023, 11, 1), date(2023, 12, 1), yesterday
            )
        ]
        assert labels == ["2023-11", "2023-12"]
    # fmt: skip


def test_large_trader_quarters_start_on_2004_07_01(factory):
    with factory() as db:
        units = td.plan_units(
            db, "large-trader-futures", date(2004, 1, 1), date(2005, 1, 1), date(2024, 2, 9)
        )  # fmt: skip
    assert [(u.label, u.start, u.end) for u in units] == [
        ("2004Q3", date(2004, 7, 1), date(2004, 9, 30)),
        ("2004Q4", date(2004, 10, 1), date(2004, 12, 31)),
        ("2005Q1", date(2005, 1, 1), date(2005, 3, 31)),
    ]
    assert units[0].form == {
        "queryStartDate": "2004/07/01",
        "queryEndDate": "2004/09/30",
    }


# --- the run --------------------------------------------------------------------------


def test_a_run_writes_the_rows_the_raw_and_the_contract_map(factory):
    fetcher = Fetcher()
    result = run(factory, fetcher)
    assert result["status"] == "success", result
    assert result["requests"] == 6
    tsmc, polaris = instrument_id(factory, "2330"), instrument_id(factory, "2854")
    futures = futures_rows(factory)
    assert len(futures) == 6
    first = futures[(D0103, "CDF")]
    assert (first.instrument_id, first.close, first.volume) == (tsmc, 505.0, 117)
    assert first.source == "taifex_web" and first.data_as_of == D0103
    assert futures[(D0103, "CD1")].instrument_id == tsmc
    assert futures[(D0103, "DMF")].instrument_id == polaris
    assert futures[(D0103, "DTF")].instrument_id is None
    with factory() as db:
        raw = db.get(RawPayload, first.raw_payload_id)
        assert raw.source == "taifex_web" and raw.endpoint == Y2023.endpoint
        assert raw.payload_path.endswith(".zip")
        assert read_raw_bytes(raw.payload_path) == fetcher.answers[Y2023.endpoint]
        lists = db.scalars(
            select(RawPayload).where(RawPayload.source == "taifex")
        ).all()
        assert sorted(r.endpoint for r in lists) == [td.SSF_LIST, td.SSO_LIST]
    options = option_rows(factory)
    assert options[(D0103, "CDO")].instrument_id == tsmc
    assert options[(D0103, "TXO")].instrument_id is None
    assert options[(D0103, "TXO")].call_volume == 150
    found = contracts(factory)
    assert {
        key: (row.category, row.symbol, row.basis) for key, row in found.items()
    } == {
        ("futures", "CDF"): ("stock", "2330", "ssf_list"),
        ("futures", "CD1"): ("stock", "2330", "ssf_list"),
        ("futures", "DMF"): ("stock", "2854", "large_trader_name"),
        ("futures", "DTF"): ("stock", None, "unmatched"),
        ("options", "CDO"): ("stock", "2330", "ssf_list"),
        ("options", "TXO"): ("index", None, "index"),
    }
    dmf = found[("futures", "DMF")]
    assert dmf.name == "寶來證期貨 -已下市" and dmf.instrument_id == polaris
    assert dmf.raw_payload_id is not None
    cdf = found[("futures", "CDF")]
    assert (cdf.first_date, cdf.last_date, cdf.underlying_code) == (
        D0103,
        D0119,
        "CD",
    )
    unmatched = result["contracts"]["unmatched_contracts"]
    assert [(u["contract"], u["rows"]) for u in unmatched] == [("DTF", 1)]
    assert result["feeds"]["futures"]["columns"] == {"19": 1}
    assert result["feeds"]["options"]["after_hours_rows"] == 1


def test_a_second_run_asks_nothing_and_writes_nothing(factory):
    run(factory, Fetcher())
    again = Fetcher()
    second = run(factory, again)
    assert again.calls == []
    assert second["requests"] == 0 and second["changed"] == 0
    assert second["feeds"]["futures"]["done_before"] == 1
    assert second["feeds"]["lists"]["done_before"] == 1
    assert second["contracts"]["contracts_unchanged"] == 6


def test_reapply_rereads_the_stored_raw_with_no_request(factory):
    run(factory, Fetcher())
    with factory() as db:
        row = db.scalar(
            select(StockFuturesDaily).where(StockFuturesDaily.contract == "DTF")
        )
        row.close = 1.0
        db.commit()
    again = Fetcher()
    result = run(factory, again, reapply=True)
    assert again.calls == [] and result["requests"] == 0
    assert result["feeds"]["futures"]["reapplied"] == 1
    assert result["feeds"]["futures"]["updated"] == 1
    assert futures_rows(factory)[(D0103, "DTF")].close == 40.0
    assert run(factory, Fetcher(), reapply=True)["changed"] == 0


def test_a_zip_member_broken_midway_fails_its_unit_and_the_rest_run(factory):
    given = answers()
    whole = given[Y2023.endpoint]
    # One digit of a data row changed in the stored (uncompressed) member: the
    # zip opens, but reading the member ends in a CRC error.
    at = whole.index(b"2023/01/03")
    given[Y2023.endpoint] = whole[:at] + b"2024" + whole[at + 4 :]
    with pytest.raises(td.LayoutError, match="does not read"):
        td.parse_futures(given[Y2023.endpoint], Y2023)
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial"
    assert [u["unit"] for u in result["feeds"]["futures"]["failed_units"]] == ["2023"]
    assert futures_rows(factory) == {}
    assert result["feeds"]["options"]["success"] == 1 and option_rows(factory)


def test_a_file_that_does_not_read_fails_its_unit_and_writes_nothing(factory):
    given = answers()
    given[Y2023.endpoint] = zipped(
        {
            "2023_fut.csv": csv_bytes(
                FUT_FIELDS[:-1] + ["新欄位"],
                [[row[name] for name in FUT_FIELDS] for row in FUT_2023],
            )
        }
    )
    fetcher = Fetcher(given)
    result = run(factory, fetcher)
    assert result["status"] == "partial"
    failed = result["feeds"]["futures"]["failed_units"]
    assert failed[0]["unit"] == "2023" and "unknown columns" in failed[0]["error"]
    assert futures_rows(factory) == {}
    with factory() as db:
        unit_run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "taifex_daily:futures:2023"
            )
        )
        assert unit_run.status == "failed"
        # The answer is kept for reading what came.
        assert unit_run.metadata_json["failed_raw_payload_ids"]
    # The next run asks the failed unit again, and only it.
    retry = Fetcher()
    assert run(factory, retry)["status"] == "success"
    assert retry.calls == [Y2023.endpoint]
    assert len(futures_rows(factory)) == 6


def test_the_current_month_is_asked_again_until_its_end(factory):
    jan = unit("futures", "2024-01", date(2024, 1, 1), date(2024, 1, 31))
    feb = unit(
        "futures", "2024-02", date(2024, 2, 1), date(2024, 2, 9), date(2024, 2, 29)
    )
    given = {
        jan.endpoint: csv_bytes(FUT_FIELDS, [fut(date(2024, 1, 2), "CDF", "202401", close="1", vol="1", oi="1")]),
        feb.endpoint: csv_bytes(FUT_FIELDS, [fut(date(2024, 2, 1), "CDF", "202402", close="2", vol="1", oi="1")]),
    }  # fmt: skip
    kwargs = dict(
        feeds=["futures"], first_month=date(2024, 1, 1), last_month=date(2024, 2, 1)
    )
    assert run(factory, Fetcher(given), **kwargs)["status"] == "success"
    again = Fetcher(given)
    result = run(factory, again, **kwargs)
    assert again.calls == [feb.endpoint]
    assert result["changed"] == 0
    # No list and no 大額交易人 name: unmatched.
    assert futures_rows(factory)[(date(2024, 2, 1), "CDF")].instrument_id is None


def test_rows_after_the_last_bar_wait_for_the_bars(factory):
    month = unit("futures", "2024-02", date(2024, 2, 1), date(2024, 2, 29))
    late = datetime(2024, 3, 10, 3, 0, tzinfo=timezone.utc)
    given = {
        month.endpoint: csv_bytes(
            FUT_FIELDS,
            [fut(date(2024, 2, 29), "CDF", "202403", close="2", vol="1", oi="1")],
        ),
        td.SSF_LIST: SSF,
        td.SSO_LIST: SSO,
    }
    result = run(
        factory,
        Fetcher(given),
        feeds=["lists", "futures"],
        first_month=date(2024, 2, 1),
        last_month=date(2024, 2, 1),
        now=lambda: late,
    )
    # 2330's bars end 2024-02-08: a row past the slack waits.
    assert futures_rows(factory)[(date(2024, 2, 29), "CDF")].instrument_id is None
    assert result["contracts"]["rows"]["futures:after_last_bar"] == 1


def test_a_failed_request_fails_the_unit_and_the_next_run_asks_again(factory):
    given = answers()
    given[O2023.endpoint] = RuntimeError("connection reset")
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial"
    assert "request failed" in result["feeds"]["options"]["failed_units"][0]["error"]
    retry = Fetcher()
    assert run(factory, retry)["status"] == "success"
    assert retry.calls == [O2023.endpoint]


def test_failed_requests_in_a_row_stop_the_run(factory, monkeypatch):
    monkeypatch.setattr(td, "ABORT_AFTER_FAILURES", 2)
    given = {key: RuntimeError("down") for key in answers()}
    fetcher = Fetcher(given)
    result = run(factory, fetcher)
    assert result["aborted"] == "2 failed requests in a row"
    assert len(fetcher.calls) == 2


def test_units_that_do_not_read_in_a_row_stop_the_feed(factory, monkeypatch):
    monkeypatch.setattr(td, "LAYOUT_STOP_AFTER", 2)
    html = b"<html>error</html>"
    years = [
        unit("options", str(y), date(y, 1, 1), date(y, 12, 31))
        for y in (2001, 2002, 2003)
    ]
    fetcher = Fetcher({u.endpoint: html for u in years})
    result = run(
        factory, fetcher, feeds=["options"], first_month=date(2001, 1, 1), last_month=date(2003, 12, 1)
    )  # fmt: skip
    options = result["feeds"]["options"]
    assert options["stopped"]["first_unit"] == "2001"
    assert options["not_asked_after_stop"] == 1
    assert len(fetcher.calls) == 2


def test_max_requests_stops_and_the_next_run_resumes(factory):
    first = Fetcher()
    result = run(factory, first, max_requests=1)
    # Checked before each unit: the lists unit's two requests go together.
    assert result["aborted"] == "--max-requests 1 reached"
    assert first.calls == [td.SSF_LIST, td.SSO_LIST]
    rest = Fetcher()
    assert run(factory, rest)["status"] == "success"
    assert len(rest.calls) == 4


def test_quiet_hours_wait(factory):
    waited = []
    # 21:40 Taipei: wait to 23:30.
    night = datetime(2024, 2, 9, 13, 40, tzinfo=timezone.utc)
    run(
        factory,
        Fetcher(),
        feeds=["lists"],
        now=lambda: night,
        sleep=waited.append,
    )
    assert waited and waited[0] == pytest.approx(110 * 60)


@pytest.mark.parametrize("bad", [0, -1])
def test_max_requests_below_one_is_refused(factory, bad):
    with pytest.raises(td.Refused):
        run(factory, Fetcher(), max_requests=bad)


def test_unknown_feeds_and_a_reversed_range_are_refused(factory):
    with pytest.raises(td.Refused, match="unknown feeds"):
        run(factory, Fetcher(), feeds=["prices"])
    with pytest.raises(td.Refused, match="before"):
        run(
            factory,
            Fetcher(),
            first_month=date(2023, 3, 1),
            last_month=date(2023, 1, 1),
        )
    with pytest.raises(td.Refused):
        td.parse_month("2023-13")


def test_an_adjusted_contract_takes_its_letters_underlying(factory):
    # DM1 trades only weeks after the one day the 大額交易人 file names DM:
    # the two letters are resolved over every DM contract's sessions.
    given = answers()
    adjusted = fut(date(2023, 3, 1), "DM1", "202303", close="15", vol="1", oi="1")
    given[Y2023.endpoint] = zipped(
        {"2023_fut.csv": csv_bytes(FUT_FIELDS, FUT_2023 + [adjusted])}
    )
    with factory() as db:
        polaris = db.scalar(select(Instrument).where(Instrument.symbol == "2854"))
        db.add(
            MarketBar(
                instrument_id=polaris.id,
                trading_date=date(2023, 3, 1),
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
    run(factory, Fetcher(given))
    dm1 = contracts(factory)[("futures", "DM1")]
    assert (dm1.symbol, dm1.basis) == ("2854", "large_trader_name")
    assert futures_rows(factory)[(date(2023, 3, 1), "DM1")].instrument_id == (
        instrument_id(factory, "2854")
    )


def test_an_ambiguous_name_is_not_guessed(factory):
    with factory() as db:
        # A second 寶來證 with bars in the same days.
        add_instrument(
            db, "TPEx", "6854", "寶來證", [date(2022, 12, 1), date(2023, 1, 31)]
        )
        db.commit()
    run(factory, Fetcher())
    dmf = contracts(factory)[("futures", "DMF")]
    assert (dmf.symbol, dmf.basis, dmf.instrument_id) == (None, "ambiguous", None)
    assert futures_rows(factory)[(D0103, "DMF")].instrument_id is None


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "taifex-daily", "backfill"])
    monkeypatch.setattr(
        cli,
        "run_taifex_daily_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_the_production_database_with_no_request(
    tmp_path, monkeypatch
):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(td, "post_form", lambda *a, **k: pytest.fail("sent a request"))
    monkeypatch.setattr(
        td.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    result = td.run_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_runner_holds_the_host_floor_and_restores_it(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append((first, last, sources._minimum_host_interval))
        return {"status": "success"}

    monkeypatch.setattr(td, "backfill", backfill)
    previous = sources.set_minimum_host_interval(1.0)
    try:
        result = td.run_backfill("2010-01", "2026-11", db_path=tmp_path / "stock.db")
        assert result == {"status": "success"}
        assert seen == [(date(2010, 1, 1), date(2026, 11, 1), 3.5)]
        assert sources._minimum_host_interval == 1.0
        bad = td.run_backfill("2010-1", db_path=tmp_path / "stock.db")
        assert bad["status"] == "refused"
    finally:
        sources.set_minimum_host_interval(previous)


def test_the_command_holds_maintenance_and_the_host_floor():
    from worker import cli

    args = argparse.Namespace(command="taifex-daily", taifex_daily_command="backfill")
    assert cli.maintenance_guarded(args) == "taifex-daily backfill"
    assert cli.backfill_command(args) == "taifex-daily backfill"


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_taifex_daily_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "taifex-daily",
            "backfill",
            "--from",
            "2010-01",
            "--to",
            "2026-11",
            "--feed",
            "futures",
            "--feed",
            "lists",
            "--reapply",
            "--max-requests",
            "30",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["first"] == "2010-01" and seen["last"] == "2026-11"
    assert seen["feeds"] == ["futures", "lists"]
    assert seen["reapply"] is True and seen["max_requests"] == 30


# --- the migration --------------------------------------------------------------------

TABLES = ("stock_futures_daily", "option_daily_summary", "taifex_contracts")
UNIQUE = {
    "stock_futures_daily": ["trade_date", "contract", "source"],
    "option_daily_summary": ["trade_date", "product", "source"],
    "taifex_contracts": ["kind", "contract"],
}


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_three_empty_tables_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    revision = "0063_taifex_daily"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0062_director_shortfall"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        for table in TABLES:
            assert table in inspect(engine).get_table_names()
            with engine.connect() as connection:
                assert (
                    connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                    == 0
                )
            unique = inspect(engine).get_unique_constraints(table)
            assert [item["column_names"] for item in unique] == [UNIQUE[table]]
            referred = {
                item["referred_table"]
                for item in inspect(engine).get_foreign_keys(table)
            }
            assert referred == {"instruments", "raw_payloads"}
            nullable = {
                item["name"]: item["nullable"]
                for item in inspect(engine).get_columns(table)
            }
            assert nullable["instrument_id"] is True and nullable["source"] is False
        command.downgrade(config, previous)
        for table in TABLES:
            assert table not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert set(TABLES) <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_the_migration_matches_the_models(tmp_path):
    """The Alembic tables have the models' columns, types and indexes."""

    pytest.importorskip("alembic")
    from alembic import command

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    config = _alembic(engine)
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(config, "0063_taifex_daily")
        from app.db import Base

        Base.metadata.create_all(
            created, tables=[Base.metadata.tables[name] for name in TABLES]
        )
        for table in TABLES:

            def shape(bind):
                columns = [
                    (c["name"], str(c["type"]), c["nullable"])
                    for c in inspect(bind).get_columns(table)
                ]
                indexes = sorted(
                    tuple(i["column_names"]) for i in inspect(bind).get_indexes(table)
                )
                return sorted(columns), indexes

            assert shape(engine) == shape(created)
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
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0063_taifex_daily'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
