"""TAIFEX 大額交易人 positions of the research DB (Issue #1336).

The answers have the shape of the files #1315 captured (evidence 1315/raw
``ltf_*``/``lto_*``, 2026-12-06): a cp950 CSV with the feed's exact header,
padded codes and months, and three note rows at the end; 2016 lists one weekly
contract (``201606W2``) or a ``-`` row, 2023 the weekly total ``666666``.  The
products, names and numbers are made up.  The answers are stored the way
``taifex-daily backfill`` stores them (``store_answer`` and a ``success`` unit).
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, delete, inspect, select, update
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    LargeTraderPosition,
    MarketBar,
    TaifexContract,
)
from worker import large_traders as lt
from worker import sources
from worker import taifex_daily as td

LTF_FIELDS = list(td.LARGE_TRADER_FUTURES_FIELDS)
LTO_FIELDS = list(td.LARGE_TRADER_OPTIONS_FIELDS)
NOTES = [
    "月份類別格式: 666666為所有週到期契約合計，yyyymm為近月契約，999999 為所有契約合計。",
    "交易人類別格式： 0 為前五大或前十大交易人，1 為其中屬於特定法人者",
    '-表當日收盤後無週到期期貨契約；"0"表該契約於當日收盤後無未沖銷部位。',
]
D0103, D0320 = date(2023, 1, 3), date(2023, 3, 20)
# Taipei 2024-02-10 11:00: yesterday is 2024-02-09.
MORNING = datetime(2024, 2, 10, 3, 0, tzinfo=timezone.utc)


def ltf(day, code, name, month, trader, numbers=("1", "2", "3", "4", "5")):
    return [f"{day:%Y/%m/%d}", f"{code:<7}", name, f"{month:<8}", trader, *numbers]


def lto(day, code, name, side, month, trader, numbers=("1", "2", "3", "4", "5")):
    return [
        f"{day:%Y/%m/%d}",
        f"{code:<7}",
        name,
        side,
        f"{month:<8}",
        trader,
        *numbers,
    ]


def csv_bytes(header, rows, notes=NOTES):
    lines = [",".join(header)] + [",".join(row) for row in rows]
    lines += ["", *notes]
    return ("\r\n".join(lines) + "\r\n").encode("cp950")


TX = "臺股期貨(TX+MTX/4+TMF/20)           "
LTF_2023Q1 = [
    ltf(D0103, "TX", TX, "202301", "0"),  # near month: stays in the raw
    ltf(D0103, "TX", TX, "202301", "1"),
    ltf(D0103, "TX", TX, "666666", "0", ("10", "11", "12", "13", "14")),
    ltf(D0103, "TX", TX, "666666", "1", ("0", "1", "0", "1", "14")),
    ltf(D0103, "TX", TX, "999999", "0", ("100", "90", "120", "110", "150")),
    ltf(D0103, "TX", TX, "999999", "1", ("5", "60", "6", "70", "150")),
    ltf(D0103, "CD", "台積電期貨                    ", "999999", "0"),
    ltf(D0103, "CD", "台積電期貨                    ", "999999", "1",
        ("0", "-", "0", "-", "9")),
    ltf(D0103, "DM", "寶來證期貨                    -已下市", "999999", "0"),
    ltf(D0103, "QQ", "冷門期貨", "999999", "0"),
    ltf(D0103, "ZZ", "無契約期貨", "999999", "0"),
    ltf(D0103, "XIF", "非金電期貨", "999999", "0"),
    ltf(D0320, "CD", "台積電期貨                    ", "999999", "0"),
]  # fmt: skip
LTO_2023Q1 = [
    lto(D0103, "TXO", "臺指", "買權", "202301", "0"),
    lto(D0103, "TXO", "臺指", "買權", "999999", "0", ("7", "8", "9", "10", "11")),
    lto(D0103, "TXO", "臺指", "賣權", "999999", "0"),
    lto(D0103, "TXO", "臺指", "賣權", "666666", "1", ("-", "-", "-", "-", "-")),
    lto(D0103, "CD", "台積電", "買權", "999999", "0"),
    lto(D0103, "CD", "台積電", "賣權", "999999", "1"),
]


def unit(feed, label, start, end):
    return td.Unit(feed, label, start, end, end)


F_Q1 = unit("large-trader-futures", "2023Q1", date(2023, 1, 1), date(2023, 3, 31))
F_Q2 = unit("large-trader-futures", "2023Q2", date(2023, 4, 1), date(2023, 6, 30))
O_Q1 = unit("large-trader-options", "2023Q1", date(2023, 1, 1), date(2023, 3, 31))
O_Q2 = unit("large-trader-options", "2023Q2", date(2023, 4, 1), date(2023, 6, 30))


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    # 0 requests: anything that would ask TAIFEX fails the test.
    monkeypatch.setattr(td, "post_form", lambda *a, **k: pytest.fail("sent a request"))
    monkeypatch.setattr(
        sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_instrument(db, "2330", "台積電", [date(2022, 12, 1), date(2024, 2, 8)])
        # Delisted after January 2023; matched by its 大額交易人 name in #1333.
        add_instrument(
            db, "2854", "寶來證", [date(2022, 12, 1), date(2023, 1, 31)], "delisted"
        )
        add_contract(db, "futures", "CDF", "2330", "ssf_list")
        add_contract(db, "options", "CDO", "2330", "sso_list")
        add_contract(db, "futures", "DMF", "2854", "large_trader_name")
        add_contract(db, "futures", "QQF", None, "unmatched")
        db.commit()
    yield maker
    engine.dispose()


def add_instrument(db, code, name, days, status="active"):
    instrument = Instrument(
        market="TW",
        exchange="TWSE",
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
                source="twse",
            )
        )
    db.flush()


def add_contract(db, kind, code, symbol, basis):
    db.add(
        TaifexContract(
            kind=kind,
            contract=code,
            category="stock",
            underlying_code=code[:2],
            symbol=symbol,
            name=None,
            instrument_id=None,
            basis=basis,
            first_date=date(2022, 12, 1),
            last_date=date(2023, 3, 31),
            source="taifex_web",
            data_as_of=date(2023, 3, 31),
            raw_payload_id=None,
            collected_at=datetime(2024, 2, 9),
        )
    )


def store(factory, unit_, data, *, status="success"):
    """A unit as ``taifex-daily backfill`` leaves it: the raw and its manifest."""

    with factory() as db:
        run = db.scalar(
            select(IngestionRun).where(IngestionRun.request_key == unit_.key)
        )
        if run is None:
            run = IngestionRun(
                run_type=td.RUN_TYPE,
                source=unit_.feed,
                run_date=unit_.start,
                status="running",
                request_key=unit_.key,
                data_as_of=unit_.label,
                metadata_json={},
            )
            db.add(run)
            db.flush()
        raw = td.store_answer(db, run, unit_, data)
        run.status = status
        run.metadata_json = {
            "start": unit_.start.isoformat(),
            "end": unit_.end.isoformat(),
            "raw_payload_ids": [raw.id],
        }
        db.commit()
        return raw.id


def store_q1(factory):
    store(factory, F_Q1, csv_bytes(LTF_FIELDS, LTF_2023Q1))
    store(factory, O_Q1, csv_bytes(LTO_FIELDS, LTO_2023Q1))


def run(factory, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("reuse", ())
    kwargs.setdefault("first_month", date(2023, 1, 1))
    kwargs.setdefault("last_month", date(2023, 3, 1))
    with factory() as db:
        return lt.backfill(db, **kwargs)


def rows(factory):
    with factory() as db:
        return {
            (r.kind, r.trade_date, r.product, r.call_put, r.expiry, r.trader_type): r
            for r in db.scalars(select(LargeTraderPosition))
        }


def instrument_id(factory, code):
    with factory() as db:
        return db.scalar(select(Instrument.id).where(Instrument.symbol == code))


# --- parsing --------------------------------------------------------------------------


def test_a_futures_quarter_keeps_the_all_months_and_weekly_rows_of_both_types():
    parsed = lt.parse(csv_bytes(LTF_FIELDS, LTF_2023Q1), F_Q1)
    tx = {key: value for key, value in parsed.rows.items() if key[1] == "TX"}
    assert sorted(tx) == [
        (D0103, "TX", "", "666666", 0),
        (D0103, "TX", "", "666666", 1),
        (D0103, "TX", "", "999999", 0),
        (D0103, "TX", "", "999999", 1),
    ]
    assert tx[(D0103, "TX", "", "999999", 1)] == {
        "name": "臺股期貨(TX+MTX/4+TMF/20)",
        "expiry_kind": "all",
        "top5_buy": 5,
        "top5_sell": 60,
        "top10_buy": 6,
        "top10_sell": 70,
        "market_open_interest": 150,
    }
    assert tx[(D0103, "TX", "", "666666", 0)]["expiry_kind"] == "week"
    # ``-`` is NULL, never 0; the published name is kept, 已下市 too.
    cd = parsed.rows[(D0103, "CD", "", "999999", 1)]
    assert (cd["top5_buy"], cd["top5_sell"], cd["top10_sell"]) == (0, None, None)
    dm = parsed.rows[(D0103, "DM", "", "999999", 0)]
    assert dm["name"] == "寶來證期貨                    -已下市"
    assert parsed.counts == {"rows": 13, "near_month_rows": 2}
    assert parsed.members == [{"name": "csv", "columns": 10, "rows": 13, "notes": 3}]


def test_an_options_quarter_keeps_calls_and_puts_apart():
    parsed = lt.parse(csv_bytes(LTO_FIELDS, LTO_2023Q1), O_Q1)
    assert sorted(parsed.rows) == [
        (D0103, "CD", "call", "999999", 0),
        (D0103, "CD", "put", "999999", 1),
        (D0103, "TXO", "call", "999999", 0),
        (D0103, "TXO", "put", "666666", 1),
        (D0103, "TXO", "put", "999999", 0),
    ]
    assert parsed.rows[(D0103, "TXO", "call", "999999", 0)]["top10_sell"] == 10
    weekly = parsed.rows[(D0103, "TXO", "put", "666666", 1)]
    assert [weekly[c] for _cell, c in lt.NUMBERS] == [None] * 5
    assert parsed.counts["near_month_rows"] == 1


def test_before_2022_11_09_the_weekly_row_is_one_week_or_a_dash_row():
    q2 = unit("large-trader-futures", "2016Q2", date(2016, 4, 1), date(2016, 6, 30))
    day, other = date(2016, 6, 1), date(2016, 6, 8)
    data = csv_bytes(
        LTF_FIELDS,
        [
            ltf(day, "TX", TX, "201606W2", "0"),
            ltf(day, "TX", TX, "201606W2", "1"),
            ltf(day, "TX", TX, "999999", "0"),
            ltf(other, "TX", "臺股期貨(TX+MTX/4+TMF/20)", "-", "-", ["-"] * 5),
            ltf(other, "TX", "臺股期貨(TX+MTX/4+TMF/20)", "-", "-", ["-"] * 5),
            ltf(other, "TX", TX, "999999", "0"),
        ],
    )
    parsed = lt.parse(data, q2)
    assert sorted(parsed.rows) == [
        (day, "TX", "", "201606W2", 0),
        (day, "TX", "", "201606W2", 1),
        (day, "TX", "", "999999", 0),
        (other, "TX", "", "999999", 0),
    ]
    assert parsed.rows[(day, "TX", "", "201606W2", 0)]["expiry_kind"] == "week"
    assert parsed.counts["no_weekly_rows"] == 2
    assert parsed.no_weekly == ["2016-06-08 TX"]


def test_two_weekly_rows_of_a_day_are_both_kept():
    # Not in the evidence files (2016-06～08 lists one week a day); the key has
    # expiry, so two weeks trading on one day are two rows, never merged.
    q2 = unit("large-trader-futures", "2016Q2", date(2016, 4, 1), date(2016, 6, 30))
    day = date(2016, 6, 1)
    data = csv_bytes(
        LTF_FIELDS,
        [
            ltf(day, "TX", TX, "201606W2", "0", ("1", "1", "1", "1", "1")),
            ltf(day, "TX", TX, "201606W4", "0", ("2", "2", "2", "2", "2")),
        ],
    )
    parsed = lt.parse(data, q2)
    assert {key[3]: value["top5_buy"] for key, value in parsed.rows.items()} == {
        "201606W2": 1,
        "201606W4": 2,
    }


@pytest.mark.parametrize(
    "header, rows, message",
    [
        pytest.param(
            LTF_FIELDS[:-1], [ltf(D0103, "TX", TX, "999999", "0")[:-1]],
            "unknown columns", id="a-column-missing",
        ),
        pytest.param(
            LTF_FIELDS + ["備註"], [ltf(D0103, "TX", TX, "999999", "0") + [""]],
            "unknown columns", id="an-unknown-column",
        ),
        pytest.param(
            ["商品(契約)", "日期"] + LTF_FIELDS[2:],
            [ltf(D0103, "TX", TX, "999999", "0")],
            "unknown columns", id="columns-in-another-order",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "999999", "0") + ["9"]],
            "a row of 11 cells", id="a-row-too-long",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(date(2023, 4, 3), "TX", TX, "999999", "0")],
            "outside", id="a-date-outside-the-quarter",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "888888", "0")],
            "unknown 到期月份", id="an-unknown-month",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "202313W1", "0")],
            "unknown 到期月份", id="an-unknown-week",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "999999", "2")],
            "unknown 交易人類別", id="an-unknown-trader-type",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "999999", "0", ("1", "x", "3", "4", "5"))],
            "unreadable count", id="a-count-that-does-not-read",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "-", "-", ("1", "-", "-", "-", "-"))],
            "a 到期月份 - row with numbers", id="a-dash-row-with-a-number",
        ),
        pytest.param(
            LTF_FIELDS, [ltf(D0103, "TX", TX, "999999", "0")] * 2,
            "twice", id="a-row-twice",
        ),
        pytest.param(LTF_FIELDS, [], "no rows", id="no-rows"),
    ],
)  # fmt: skip
def test_a_quarter_that_does_not_read_fails_whole(header, rows, message):
    with pytest.raises(td.LayoutError, match=message):
        lt.parse(csv_bytes(header, rows), F_Q1)


def test_an_options_dash_row_may_have_its_side_dash_or_named():
    # No 2012-11～2022-11 option file was seen; both shapes are read the same.
    day = date(2023, 1, 4)
    dash = ["-"] * 5
    data = csv_bytes(
        LTO_FIELDS,
        [
            lto(day, "TXO", "臺指", "-", "-", "-", dash),
            lto(day, "TXO", "臺指", "買權", "-", "-", dash),
            lto(day, "TXO", "臺指", "賣權", "999999", "0"),
        ],
    )
    parsed = lt.parse(data, O_Q1)
    assert list(parsed.rows) == [(day, "TXO", "put", "999999", 0)]
    assert parsed.counts["no_weekly_rows"] == 2
    assert parsed.no_weekly == ["2023-01-04 TXO", "2023-01-04 TXO call"]
    # Another side fails the quarter, on a ``-`` row too.
    bad = lto(day, "TXO", "臺指", "期權", "-", "-", dash)
    with pytest.raises(td.LayoutError, match="unknown 買賣權"):
        lt.parse(csv_bytes(LTO_FIELDS, [bad]), O_Q1)


def test_an_options_row_of_an_unknown_side_or_an_html_page_fails():
    bad = lto(D0103, "TXO", "臺指", "期權", "999999", "0")
    with pytest.raises(td.LayoutError, match="unknown 買賣權"):
        lt.parse(csv_bytes(LTO_FIELDS, [bad]), O_Q1)
    with pytest.raises(td.LayoutError, match="HTML"):
        lt.parse("<!DOCTYPE HTML><html>查無資料</html>".encode("cp950"), O_Q1)


# --- the run --------------------------------------------------------------------------


def test_the_run_writes_both_feeds_and_matches_the_stock_products(factory):
    store_q1(factory)
    result = run(factory)
    assert result["status"] == "success" and result["requests"] == 0
    futures, options = (
        result["feeds"]["large-trader-futures"],
        result["feeds"]["large-trader-options"],
    )
    assert (futures["read"], futures["inserted"], futures["near_month_rows"]) == (
        1,
        11,
        2,
    )
    assert (options["read"], options["inserted"]) == (1, 5)
    stored = rows(factory)
    assert len(stored) == 16
    tsmc, baolai = instrument_id(factory, "2330"), instrument_id(factory, "2854")
    tx = stored[("futures", D0103, "TX", "", "999999", 0)]
    assert (tx.instrument_id, tx.expiry_kind, tx.top10_sell) == (None, "all", 110)
    assert (tx.source, tx.data_as_of) == ("taifex_web", D0103)
    assert tx.raw_payload_id is not None and tx.collected_at is not None
    assert stored[("futures", D0103, "CD", "", "999999", 1)].instrument_id == tsmc
    assert stored[("futures", D0320, "CD", "", "999999", 0)].instrument_id == tsmc
    assert stored[("options", D0103, "CD", "put", "999999", 1)].instrument_id == tsmc
    # The delisted product of a delisted stock.
    dm = stored[("futures", D0103, "DM", "", "999999", 0)]
    assert (dm.instrument_id, dm.name) == (
        baolai,
        "寶來證期貨                    -已下市",
    )
    # A contract with no symbol and letters with no contract: NULL, listed.
    assert stored[("futures", D0103, "QQ", "", "999999", 0)].instrument_id is None
    assert stored[("futures", D0103, "ZZ", "", "999999", 0)].instrument_id is None
    assert stored[("futures", D0103, "XIF", "", "999999", 0)].instrument_id is None
    assert [
        (item["product"], item["how"], item["names"])
        for item in result["unmatched_products"]
    ] == [
        ("QQ", {"unmatched_contract": 1}, ["冷門期貨"]),
        ("ZZ", {"no_contract": 1}, ["無契約期貨"]),
    ]
    assert result["instruments"] == {
        "futures:index": 5,
        "futures:matched": 4,
        "futures:no_contract": 1,
        "futures:unmatched_contract": 1,
        "options:index": 3,
        "options:matched": 2,
    }


def test_a_rerun_writes_nothing(factory):
    store_q1(factory)
    run(factory)
    again = run(factory)
    assert again["status"] == "success" and again["changed"] == 0
    assert again["feeds"]["large-trader-futures"]["unchanged"] == 11
    assert again["feeds"]["large-trader-options"]["unchanged"] == 5


def test_a_rerun_follows_a_changed_contract_map(factory):
    store_q1(factory)
    run(factory)
    with factory() as db:
        add_instrument(db, "9999", "冷門", [date(2022, 12, 1), date(2023, 3, 31)])
        db.execute(
            update(TaifexContract)
            .where(TaifexContract.contract == "QQF")
            .values(symbol="9999", basis="large_trader_name")
        )
        db.commit()
    again = run(factory)
    assert again["changed"] == 1
    assert again["feeds"]["large-trader-futures"]["updated"] == 1
    qq = rows(factory)[("futures", D0103, "QQ", "", "999999", 0)]
    assert qq.instrument_id == instrument_id(factory, "9999")


def test_two_weekly_rows_of_a_day_are_both_written(factory):
    store(
        factory,
        F_Q1,
        csv_bytes(
            LTF_FIELDS,
            [
                ltf(D0103, "TX", TX, "202301W2", "0", ("1", "1", "1", "1", "1")),
                ltf(D0103, "TX", TX, "202301W4", "0", ("2", "2", "2", "2", "2")),
                ltf(D0103, "TX", TX, "999999", "0"),
            ],
        ),
    )
    result = run(factory, feeds=["large-trader-futures"])
    assert result["feeds"]["large-trader-futures"]["inserted"] == 3
    stored = rows(factory)
    weeks = {key[4]: row for key, row in stored.items() if row.expiry_kind == "week"}
    assert {name: row.top5_buy for name, row in weeks.items()} == {
        "202301W2": 1,
        "202301W4": 2,
    }


def test_the_no_weekly_day_list_says_when_it_is_cut(factory, monkeypatch):
    monkeypatch.setattr(lt, "MAX_LISTED", 2)
    dash = ["-"] * 5
    days = [date(2023, 1, d) for d in (4, 5, 6)]
    store(
        factory,
        F_Q1,
        csv_bytes(
            LTF_FIELDS,
            [ltf(day, "TX", TX, "-", "-", dash) for day in days]
            + [ltf(D0103, "TX", TX, "999999", "0")],
        ),
    )
    counts = run(factory, feeds=["large-trader-futures"])["feeds"][
        "large-trader-futures"
    ]
    assert counts["no_weekly_days"] == ["2023-01-04 TX", "2023-01-05 TX"]
    assert counts["no_weekly_day_count"] == 3
    assert counts["no_weekly_days_truncated"] is True


def test_a_quarter_with_no_stored_raw_is_listed_and_not_written(factory):
    store_q1(factory)
    # Q2 of the futures failed in #1333 (an HTML page); Q2 of the options never ran.
    store(factory, F_Q2, b"<html>error</html>", status="failed")
    result = run(factory, last_month=date(2023, 6, 1))
    assert result["status"] == "partial" and result["requests"] == 0
    for feed in lt.FEEDS:
        counts = result["feeds"][feed]
        assert (counts["units"], counts["read"], counts["missing"]) == (
            2,
            1,
            ["2023Q2"],
        )
        assert "taifex-daily backfill --feed " + feed in counts["hint"]
    assert {key[1] for key in rows(factory)} == {D0103, D0320}


def test_a_quarter_that_does_not_read_writes_nothing_of_it(factory):
    store_q1(factory)
    bad = csv_bytes(LTF_FIELDS, [ltf(date(2023, 4, 3), "TX", TX, "999999", "7")])
    store(factory, F_Q2, bad)
    good = csv_bytes(
        LTO_FIELDS, [lto(date(2023, 4, 3), "CD", "台積電", "買權", "999999", "0")]
    )
    store(factory, O_Q2, good)
    result = run(factory, last_month=date(2023, 6, 1))
    assert result["status"] == "partial"
    futures = result["feeds"]["large-trader-futures"]
    assert futures["failed"] == 1 and futures["read"] == 1
    assert futures["failed_units"][0]["unit"] == "2023Q2"
    assert "交易人類別" in futures["failed_units"][0]["error"]
    stored = rows(factory)
    assert not [key for key in stored if key[0] == "futures" and key[1].month == 4]
    assert ("options", date(2023, 4, 3), "CD", "call", "999999", 0) in stored


def test_a_reread_quarter_drops_rows_its_answer_no_longer_has(factory, monkeypatch):
    # Deleted in batches (a real quarter may drop more than SQLite's parameters).
    monkeypatch.setattr(lt, "DELETE_BATCH", 3)
    store_q1(factory)
    run(factory)
    # #1333 asked the quarter again (it was the current one) and got fewer rows.
    store(factory, F_Q1, csv_bytes(LTF_FIELDS, LTF_2023Q1[:6]))
    result = run(factory, feeds=["large-trader-futures"])
    assert result["feeds"]["large-trader-futures"]["removed"] == 7
    # The kept rows now name the new raw.
    assert result["feeds"]["large-trader-futures"]["updated"] == 4
    assert {key[2] for key in rows(factory) if key[0] == "futures"} == {"TX"}


def test_the_rows_after_the_last_bar_are_left_unmatched_and_not_listed(factory):
    store_q1(factory)
    with factory() as db:
        db.execute(delete(MarketBar).where(MarketBar.trading_date > date(2023, 1, 5)))
        db.execute(
            update(MarketBar)
            .where(MarketBar.trading_date == date(2022, 12, 1))
            .values(trading_date=date(2023, 1, 5))
        )
        db.commit()
    result = run(factory)
    assert (
        rows(factory)[("futures", D0320, "CD", "", "999999", 0)].instrument_id is None
    )
    assert result["instruments"]["futures:after_last_bar"] == 1
    assert [item["product"] for item in result["unmatched_products"]] == ["QQ", "ZZ"]


def test_unknown_feeds_and_a_reversed_range_are_refused(factory):
    with pytest.raises(td.Refused, match="unknown feeds"):
        run(factory, feeds=["futures"])
    with pytest.raises(td.Refused, match="before"):
        run(factory, first_month=date(2023, 6, 1))


def test_the_default_range_is_2004_07_to_yesterday(factory):
    result = run(factory, first_month=None, last_month=None)
    assert (result["from"], result["to"]) == ("2004-07", "2024-02")
    missing = result["feeds"]["large-trader-futures"]["missing"]
    assert missing[0] == "2004Q3" and missing[-1] == "2024Q1"


# --- the command ----------------------------------------------------------------------


def test_the_runner_refuses_the_production_database(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = lt.run_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused" and "research-db.json" in result["error"]


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "taifex-daily", "large-traders"])
    monkeypatch.setattr(
        cli,
        "run_large_traders_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_command_holds_maintenance_and_sends_no_request():
    from worker import cli

    args = argparse.Namespace(
        command="taifex-daily", taifex_daily_command="large-traders"
    )
    assert cli.maintenance_guarded(args) == "taifex-daily large-traders"
    assert cli.backfill_command(args) is None


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_large_traders_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "taifex-daily",
            "large-traders",
            "--from",
            "2010-01",
            "--to",
            "2026-11",
            "--feed",
            "large-trader-options",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert (seen["first"], seen["last"]) == ("2010-01", "2026-11")
    assert seen["feeds"] == ["large-trader-options"]


# --- the migration --------------------------------------------------------------------

TABLE = "large_trader_positions"
REVISION = "0064_large_trader_positions"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_the_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    assert previous == "0063_taifex_daily"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, REVISION)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}")
            assert count.scalar() == 0
        unique = inspect(engine).get_unique_constraints(TABLE)
        assert [item["column_names"] for item in unique] == [
            [
                "trade_date",
                "kind",
                "product",
                "call_put",
                "expiry",
                "trader_type",
                "source",
            ]
        ]
        referred = {
            item["referred_table"] for item in inspect(engine).get_foreign_keys(TABLE)
        }
        assert referred == {"instruments", "raw_payloads"}
        nullable = {
            item["name"]: item["nullable"]
            for item in inspect(engine).get_columns(TABLE)
        }
        assert nullable["instrument_id"] is True and nullable["top5_buy"] is True
        assert nullable["call_put"] is False and nullable["source"] is False
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        assert "taifex_contracts" in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
        assert TABLE in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    config = _alembic(engine)
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(config, REVISION)
        from app.db import Base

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
