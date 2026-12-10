"""Securities lending trades and fee changes of the research DB (Issue #1328).

The answers have the shape of the ``t13sa710`` and ``TWTBCU`` answers #1326
captured (evidence 1326/probe/raw, 2026-12-06; ``TWTBCU`` with ``paging=-1``,
2026-12-07): ``stat`` OK, the title with the asked ROC dates, the nine (five)
columns, ``notes`` with 成交總筆數 (``total``).  The codes and numbers are made up.
"""

from __future__ import annotations

import argparse
import copy
import json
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
    RawPayload,
    SecuritiesLendingFeeChange,
    SecuritiesLendingTrade,
)
from app.raw_paths import raw_file_exists
from worker import securities_lending_trades as slt
from worker import sources

TRADE_FIELDS = list(slt.TRADE_FIELDS)
FEE_FIELDS = list(slt.FEE_CHANGE_FIELDS)
TYPE_NAMES = {"F": "定價", "C": "競價", "N": "議借"}


def roc(day: date) -> str:
    return f"{day.year - 1911:03d}年{day.month:02d}月{day.day:02d}日"


def trade(day, code, kind, quantity="1,000", rate="1.50", **override):
    row = {
        "date": roc(day),
        "security": f"{code} 甲公司",
        "kind": kind,
        "quantity": quantity,
        "rate": rate,
        "close": "33.50",
        "return": roc(date(day.year, 7, 3)),
        "days": 181,
        "mark": "",
    }
    row.update(override)
    return list(row.values())


def t13(start, end, rows, *, stated="same", trade_type=""):
    count = len(rows) if stated == "same" else stated
    notes = [] if count is None else [f"成交總筆數：{count:,}筆", "成交總張數：1張"]
    return {
        "stat": "OK",
        "params": {"startDate": start.strftime("%Y%m%d"), "tradeType": trade_type},
        "title": f"{roc(start)}～{roc(end)} 歷史借券成交明細",
        "fields": TRADE_FIELDS,
        "data": rows,
        "notes": notes,
    }


def change(trade_day, change_day, code, after="0.30%", before="0.29%"):
    return [roc(trade_day), roc(change_day), f"{code}  甲公司", after, before]


def tbcu(start, end, rows, *, total="same"):
    return {
        "stat": "OK",
        "title": f"{roc(start)} ～ {roc(end)} 證交所借券系統議借交易費率異動申報明細表",
        "fields": FEE_FIELDS,
        "data": rows,
        "total": len(rows) if total == "same" else total,
    }


JAN, JAN_END = date(2023, 1, 1), date(2023, 1, 31)
FEB, FEB_TO = date(2023, 2, 1), date(2023, 2, 9)
# Taipei 2023-02-10 11:00: February asks to the 9th.
MORNING = datetime(2023, 2, 10, 3, 0, tzinfo=timezone.utc)

JAN_TRADES = [
    trade(date(2023, 1, 3), "1101", "議借", rate="16.00", mark="**"),
    # Two trades can read the same: both are kept.
    trade(date(2023, 1, 3), "1101", "議借", quantity="100"),
    trade(date(2023, 1, 3), "1101", "議借", quantity="100"),
    trade(date(2023, 1, 5), "5555", "競價", quantity="12"),
    trade(date(2023, 1, 9), "9999", "定價", rate=""),
]
FEB_TRADES = [trade(date(2023, 2, 8), "1101", "競價", quantity="3")]
JAN_CHANGES = [
    change(date(2023, 1, 3), date(2023, 1, 5), "1101"),
    change(date(2023, 1, 3), date(2023, 3, 1), "1101", "0.28%", "0.30%"),
    change(date(2023, 1, 9), date(2023, 1, 10), "9999"),
]


def answers():
    return {
        slt.endpoint_of("trades", JAN, JAN_END): t13(JAN, JAN_END, JAN_TRADES),
        slt.endpoint_of("trades", FEB, FEB_TO): t13(FEB, FEB_TO, FEB_TRADES),
        slt.endpoint_of("fee-changes", JAN, JAN_END): tbcu(JAN, JAN_END, JAN_CHANGES),
        slt.endpoint_of("fee-changes", FEB, FEB_TO): tbcu(FEB, FEB_TO, []),
    }


class Fetcher:
    def __init__(self, given=None):
        self.answers = answers() if given is None else given
        self.calls: list[str] = []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        answer = self.answers.get(endpoint)
        if answer is None:
            raise RuntimeError(f"no answer for {endpoint}")
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_instrument(db, "TWSE", "1101", [date(2023, 1, 3), date(2023, 2, 8)])
        # Delisted after January: its trades still go to it.
        add_instrument(
            db,
            "TPEx",
            "5555",
            [date(2022, 12, 1), date(2023, 1, 10)],
            status="delisted",
        )
        db.commit()
    yield maker
    engine.dispose()


def add_instrument(db, exchange, code, days, *, status="active"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=code,
        name=code,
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


def run(factory, fetch, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("reuse", ())
    kwargs.setdefault("first_month", JAN)
    with factory() as db:
        return slt.backfill(db, fetch=fetch, **kwargs)


def trades(factory):
    with factory() as db:
        return db.scalars(
            select(SecuritiesLendingTrade).order_by(
                SecuritiesLendingTrade.trade_date, SecuritiesLendingTrade.id
            )
        ).all()


def changes(factory):
    with factory() as db:
        return db.scalars(
            select(SecuritiesLendingFeeChange).order_by(SecuritiesLendingFeeChange.id)
        ).all()


def instrument_id(factory, code):
    with factory() as db:
        return db.scalar(select(Instrument.id).where(Instrument.symbol == code))


# --- cells and the two parsers --------------------------------------------------------


@pytest.mark.parametrize(
    "text, value",
    [("1,200", 1200.0), ("6.20", 6.2), ("15.00%", 15.0), ("0", 0.0), (0, 0.0)],
)
def test_numbers_read_with_commas_and_percent(text, value):
    assert slt.number(text) == value


@pytest.mark.parametrize("text", ["", " ", "-", "--", None])
def test_a_blank_cell_is_null_not_zero(text):
    assert slt.number(text) is None


@pytest.mark.parametrize("text", ["約 3", "1.2.3", "-1", True])
def test_a_value_that_is_not_a_number_raises(text):
    with pytest.raises(slt.LayoutError):
        slt.number(text)


def test_codes_and_names_split_on_one_or_two_spaces():
    assert slt.security("2881 富邦金") == ("2881", "富邦金")
    assert slt.security("1560  中砂") == ("1560", "中砂")
    assert slt.security("00632R 元大台灣50反1") == ("00632R", "元大台灣50反1")
    with pytest.raises(slt.LayoutError):
        slt.security("")


def test_the_three_trade_types_and_the_mark_read():
    answer = slt.parse_trades(t13(JAN, JAN_END, JAN_TRADES), JAN, JAN_END)
    assert answer.stated == 5
    first, _, _, auction, fixed = answer.rows
    assert first == {
        "trade_date": date(2023, 1, 3),
        "symbol": "1101",
        "name": "甲公司",
        "trade_type": "negotiated",
        "quantity": 1000,
        "fee_rate": 16.0,
        "close_price": 33.5,
        "return_date": date(2023, 7, 3),
        "days": 181,
        "fee_changed": True,
        "data_as_of": date(2023, 1, 3),
    }
    assert auction["trade_type"] == "auction" and not auction["fee_changed"]
    assert fixed["trade_type"] == "fixed" and fixed["fee_rate"] is None


def test_the_first_trades_keep_a_blank_return_date_and_zero_days():
    start, end = date(2004, 11, 22), date(2004, 11, 30)
    rows = [trade(date(2004, 11, 22), "2881", "競價", **{"return": "", "days": 0})]
    (row,) = slt.parse_trades(t13(start, end, rows), start, end).rows
    assert row["return_date"] is None
    assert row["days"] == 0


@pytest.mark.parametrize(
    "change_answer, error",
    [
        (lambda a: a.update(stat="很抱歉，沒有符合條件的資料!"), "stat"),
        (lambda a: a.update(fields=TRADE_FIELDS[:-1]), "columns"),
        (
            lambda a: a.update(title="112年01月02日～112年01月31日 歷史借券成交明細"),
            "title",
        ),
        (lambda a: a["data"].append(["x"]), "columns"),
        (lambda a: a["data"][0].__setitem__(0, roc(date(2023, 2, 1))), "outside"),
        (lambda a: a["data"][0].__setitem__(2, "標借"), "trade type"),
        (lambda a: a["data"][0].__setitem__(8, "*"), "mark"),
        (lambda a: a["data"][0].__setitem__(3, "1,2x0"), "unreadable"),
    ],
)
def test_an_answer_that_does_not_read_raises(change_answer, error):
    answer = t13(JAN, JAN_END, copy.deepcopy(JAN_TRADES))
    change_answer(answer)
    with pytest.raises(slt.LayoutError, match=error):
        slt.parse_trades(answer, JAN, JAN_END)


def test_a_fee_change_reads_its_dates_and_rates():
    answer = slt.parse_fee_changes(tbcu(JAN, JAN_END, JAN_CHANGES), JAN, JAN_END)
    assert answer.stated == 3
    assert answer.rows[1] == {
        "trade_date": date(2023, 1, 3),
        "change_date": date(2023, 3, 1),
        "symbol": "1101",
        "name": "甲公司",
        "rate_after": 0.28,
        "rate_before": 0.30,
        "data_as_of": date(2023, 3, 1),
    }


def test_cap_signs():
    rows = [{"trade_type": "auction"}] * 3
    assert slt.cap_signs(slt.Answer(rows, 3)) == []
    assert slt.cap_signs(slt.Answer(rows, 4)) == ["成交總筆數 4, 3 rows came"]
    assert slt.cap_signs(slt.Answer(rows, None)) == ["no 成交總筆數"]
    assert slt.cap_signs(slt.Answer([], 0)) == []
    many = [{}] * 2000
    assert slt.cap_signs(slt.Answer(many, 2000)) == ["2000 rows, a multiple of 1000"]
    some = [{}] * 1234
    assert slt.cap_signs(slt.Answer(some, 1234), [1234]) == [
        "1234 rows, as many as another month"
    ]
    # Small months often share a count; that alone is no sign.
    assert slt.cap_signs(slt.Answer(rows, 3), [3]) == []


# --- the run --------------------------------------------------------------------------


def test_a_month_of_trades_and_changes_is_written_with_its_provenance(factory):
    fetch = Fetcher()
    result = run(factory, fetch, last_month=FEB)
    assert result["status"] == "success", result
    assert result["requests"] == 4 == len(fetch.calls)
    feed = result["feeds"]["trades"]
    assert feed["rows"] == 6 and feed["inserted"] == 6
    assert feed["trade_types"] == {"auction": 2, "fixed": 1, "negotiated": 3}
    assert feed["fee_changed"] == 1
    # 9999 has no instrument: kept with its code, instrument_id NULL.
    assert feed["unmatched"] == 1
    rows = trades(factory)
    assert [(row.symbol, row.row_number) for row in rows] == [
        ("1101", 1),
        ("1101", 2),
        ("1101", 3),
        ("5555", 4),
        ("9999", 5),
        ("1101", 1),
    ]
    assert rows[0].instrument_id == instrument_id(factory, "1101")
    assert rows[3].instrument_id == instrument_id(factory, "5555")
    assert rows[4].instrument_id is None and rows[4].name == "甲公司"
    for row in rows:
        assert row.source == "twse_t13sa710"
        assert row.data_as_of == row.trade_date
        assert row.raw_payload_id is not None and row.collected_at is not None
    with factory() as db:
        raw = db.get(RawPayload, rows[0].raw_payload_id)
        assert raw.endpoint == slt.endpoint_of("trades", JAN, JAN_END)
        assert raw.source == "twse" and raw.data_as_of == "2023-01-31"
        assert raw_file_exists(raw.payload_path)
    fee = changes(factory)
    assert [(row.symbol, row.change_date, row.rate_after) for row in fee] == [
        ("1101", date(2023, 1, 5), 0.30),
        ("1101", date(2023, 3, 1), 0.28),
        ("9999", date(2023, 1, 10), 0.30),
    ]
    assert fee[2].instrument_id is None
    assert all(row.source == "twse_twtbcu" for row in fee)
    assert all(row.data_as_of == row.change_date for row in fee)
    assert result["feeds"]["fee-changes"]["unmatched"] == 1


def test_the_fee_change_endpoint_asks_every_page():
    endpoint = slt.endpoint_of("fee-changes", JAN, JAN_END)
    assert endpoint.endswith("&paging=-1")
    assert endpoint.startswith("https://www.twse.com.tw/rwd/zh/lending/TWTBCU?")
    assert slt.endpoint_of("trades", JAN, JAN_END, "N") == (
        "https://www.twse.com.tw/rwd/zh/lending/t13sa710?startDate=20230101"
        "&endDate=20230131&tradeType=N&stockNo=&response=json"
    )


def test_a_second_run_asks_nothing_and_writes_nothing(factory):
    run(factory, Fetcher(), last_month=JAN)
    before = [(row.id, row.raw_payload_id) for row in trades(factory)]
    again = Fetcher()
    result = run(factory, again, last_month=JAN)
    assert result["status"] == "success"
    assert result["requests"] == 0 and again.calls == []
    assert result["changed"] == 0
    assert result["feeds"]["trades"]["done_before"] == 1
    assert result["feeds"]["fee-changes"]["done_before"] == 1
    assert [(row.id, row.raw_payload_id) for row in trades(factory)] == before


def test_the_current_month_is_asked_again_until_its_end(factory):
    run(factory, Fetcher(), last_month=FEB)
    again = Fetcher()
    result = run(factory, again, last_month=FEB)
    # January is whole; February was asked to the 9th, so it is asked again.
    assert again.calls == [
        slt.endpoint_of("trades", FEB, FEB_TO),
        slt.endpoint_of("fee-changes", FEB, FEB_TO),
    ]
    assert result["changed"] == 0
    assert result["feeds"]["trades"]["unchanged"] == 1


def test_force_asks_a_whole_month_again_and_takes_new_changes(factory):
    run(factory, Fetcher(), last_month=JAN)
    given = answers()
    later = change(date(2023, 1, 31), date(2023, 4, 3), "1101")
    given[slt.endpoint_of("fee-changes", JAN, JAN_END)] = tbcu(
        JAN, JAN_END, [*JAN_CHANGES, later]
    )
    fetch = Fetcher(given)
    result = run(factory, fetch, last_month=JAN, force=True)
    assert result["requests"] == 2
    # The trades answer is the same capture: nothing changes there.
    assert result["feeds"]["trades"]["changed"] == 0
    # The new TWTBCU capture replaces the month's rows.
    feed = result["feeds"]["fee-changes"]
    assert feed["inserted"] == 4 and feed["removed"] == 3
    assert len(changes(factory)) == 4


def test_reapply_rereads_the_stored_raw_with_no_request(factory):
    run(factory, Fetcher(), last_month=JAN)
    with factory() as db:
        row = db.scalars(select(SecuritiesLendingTrade)).first()
        row.instrument_id = None
        db.commit()
    result = run(
        factory,
        lambda _e: pytest.fail("sent a request"),
        last_month=JAN,
        reapply=True,
    )
    assert result["status"] == "success"
    assert result["requests"] == 0
    assert result["feeds"]["trades"]["reapplied"] == 1
    assert result["feeds"]["trades"]["updated"] == 1
    assert result["changed"] == 1
    again = run(
        factory, lambda _e: pytest.fail("sent a request"), last_month=JAN, reapply=True
    )
    assert again["changed"] == 0


def test_force_and_reapply_together_are_refused(factory):
    with pytest.raises(slt.Refused):
        run(factory, Fetcher(), last_month=JAN, force=True, reapply=True)


def test_a_capped_answer_is_asked_again_by_trade_type(factory):
    given = answers()
    # 成交總筆數 says 5 but 4 rows came: the answer was cut.
    given[slt.endpoint_of("trades", JAN, JAN_END)] = t13(
        JAN, JAN_END, JAN_TRADES[:4], stated=5
    )
    for code, name in TYPE_NAMES.items():
        rows = [row for row in JAN_TRADES if row[2] == name]
        given[slt.endpoint_of("trades", JAN, JAN_END, code)] = t13(
            JAN, JAN_END, rows, trade_type=code
        )
    fetch = Fetcher(given)
    result = run(factory, fetch, last_month=JAN, feeds=["trades"])
    assert result["status"] == "success", result
    assert result["requests"] == 4
    assert fetch.calls[1:] == [
        slt.endpoint_of("trades", JAN, JAN_END, code) for code in "FCN"
    ]
    (split,) = result["feeds"]["trades"]["split_months"]
    assert split == {"month": "2023-01", "signs": ["成交總筆數 5, 4 rows came"]}
    rows = trades(factory)
    assert sorted(row.trade_type for row in rows) == [
        "auction",
        "fixed",
        "negotiated",
        "negotiated",
        "negotiated",
    ]
    assert len({row.raw_payload_id for row in rows}) == 3
    with factory() as db:
        run_row = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "securities_lending:trades:2023-01"
            )
        )
        assert run_row.metadata_json["split"] is True
        assert len(run_row.metadata_json["raw_payload_ids"]) == 3
    # The split month rereads its three answers.
    again = run(
        factory,
        lambda _e: pytest.fail("sent a request"),
        last_month=JAN,
        feeds=["trades"],
        reapply=True,
    )
    assert again["changed"] == 0 and again["requests"] == 0


def test_a_month_with_as_many_rows_as_another_is_split(factory, monkeypatch):
    monkeypatch.setattr(slt, "SAME_COUNT_FROM", 1)
    given = answers()
    same = [trade(date(2023, 2, 8), "1101", "競價")] * 5
    given[slt.endpoint_of("trades", FEB, FEB_TO)] = t13(FEB, FEB_TO, same)
    given[slt.endpoint_of("trades", FEB, FEB_TO, "F")] = t13(FEB, FEB_TO, [])
    given[slt.endpoint_of("trades", FEB, FEB_TO, "C")] = t13(FEB, FEB_TO, same)
    given[slt.endpoint_of("trades", FEB, FEB_TO, "N")] = t13(FEB, FEB_TO, [])
    result = run(factory, Fetcher(given), last_month=FEB, feeds=["trades"])
    assert result["status"] == "success", result
    assert result["requests"] == 5
    (split,) = result["feeds"]["trades"]["split_months"]
    assert split["month"] == "2023-02"


def test_a_part_that_still_looks_capped_fails_the_month(factory):
    given = answers()
    given[slt.endpoint_of("trades", JAN, JAN_END)] = t13(
        JAN, JAN_END, JAN_TRADES, stated=None
    )
    given[slt.endpoint_of("trades", JAN, JAN_END, "F")] = t13(JAN, JAN_END, [])
    given[slt.endpoint_of("trades", JAN, JAN_END, "C")] = t13(
        JAN, JAN_END, [JAN_TRADES[3]], stated=7
    )
    result = run(factory, Fetcher(given), last_month=JAN, feeds=["trades"])
    assert result["status"] == "partial"
    (failed,) = result["feeds"]["trades"]["failed_months"]
    assert "tradeType C still looks capped" in failed["error"]
    assert trades(factory) == []
    with factory() as db:
        run_row = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "securities_lending:trades:2023-01"
            )
        )
        assert run_row.status == "failed"
        # The three answers that came (the month, F, C) are kept.
        assert len(run_row.metadata_json["failed_raw_payload_ids"]) == 3


def test_parts_that_do_not_add_up_to_the_stated_count_fail_the_month(factory):
    given = answers()
    given[slt.endpoint_of("trades", JAN, JAN_END)] = t13(
        JAN, JAN_END, JAN_TRADES, stated=6
    )
    # The three trade types give 5 rows: a sixth is of no type asked.
    for code, name in TYPE_NAMES.items():
        rows = [row for row in JAN_TRADES if row[2] == name]
        given[slt.endpoint_of("trades", JAN, JAN_END, code)] = t13(
            JAN, JAN_END, rows, trade_type=code
        )
    result = run(factory, Fetcher(given), last_month=JAN, feeds=["trades"])
    assert result["status"] == "partial"
    assert (
        "the three trade types gave 5 rows, 成交總筆數 6"
        in (result["feeds"]["trades"]["failed_months"][0]["error"])
    )
    assert trades(factory) == []


def test_trades_after_the_last_bar_are_not_counted_unmatched(factory):
    # The last bar is 2023-02-08; February is asked to the 9th, March to the
    # end.  Trades past 2023-02-15 (last bar + 7 days) are after_last_bar.
    march, march_end = date(2023, 3, 1), date(2023, 3, 31)
    given = answers()
    given[slt.endpoint_of("trades", FEB, date(2023, 2, 28))] = t13(
        FEB,
        date(2023, 2, 28),
        [
            trade(date(2023, 2, 15), "1101", "競價"),
            trade(date(2023, 2, 16), "1101", "競價"),
            trade(date(2023, 2, 16), "9999", "競價"),
        ],
    )
    given[slt.endpoint_of("trades", march, march_end)] = t13(
        march, march_end, [trade(date(2023, 3, 1), "1101", "議借")]
    )
    late = datetime(2023, 4, 10, 3, 0, tzinfo=timezone.utc)
    result = run(
        factory,
        Fetcher(given),
        first_month=FEB,
        last_month=march,
        feeds=["trades"],
        now=lambda: late,
    )
    assert result["status"] == "success", result
    feed = result["feeds"]["trades"]
    assert feed["after_last_bar"] == 3
    assert feed["unmatched"] == 0
    rows = trades(factory)
    assert [row.instrument_id is None for row in rows] == [False, True, True, True]
    with factory() as db:
        meta = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "securities_lending:trades:2023-02"
            )
        ).metadata_json
        assert meta["unmatched_codes"] == {} and meta["after_last_bar"] == 2
        # The bars reach March: --reapply matches the rows, no request.
        instrument = db.scalar(select(Instrument).where(Instrument.symbol == "1101"))
        db.add(
            MarketBar(
                instrument_id=instrument.id,
                trading_date=date(2023, 3, 31),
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
    again = run(
        factory,
        lambda _e: pytest.fail("sent a request"),
        first_month=FEB,
        last_month=march,
        feeds=["trades"],
        now=lambda: late,
        reapply=True,
    )
    assert again["feeds"]["trades"]["after_last_bar"] == 0
    assert again["feeds"]["trades"]["unmatched"] == 1
    assert [row.instrument_id is None for row in trades(factory)] == [
        False,
        False,
        True,
        False,
    ]


def test_ambiguous_and_code_reuse_rows_are_listed_by_code(factory):
    from worker import t05st02_raw

    with factory() as db:
        # 1101 on TPEx too: both have bars on 2023-01-03, so it is ambiguous.
        add_instrument(db, "TPEx", "1101", [date(2023, 1, 3), date(2023, 2, 8)])
        db.commit()
    # 5555's code is reused in January: no instrument there.
    reuse = (
        t05st02_raw.Reuse(
            exchange="TPEx",
            symbol="5555",
            first=date(2023, 1, 1),
            last=date(2023, 1, 31),
            old_company_last=date(2023, 1, 10),
        ),
    )
    result = run(factory, Fetcher(), last_month=JAN, feeds=["trades"], reuse=reuse)
    assert result["status"] == "success", result
    feed = result["feeds"]["trades"]
    assert feed["ambiguous"] == 3 and feed["code_reuse"] == 1
    assert feed["unmatched"] == 1
    with factory() as db:
        meta = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "securities_lending:trades:2023-01"
            )
        ).metadata_json
    assert meta["unmatched_codes"] == {"1101": 3, "5555": 1, "9999": 1}


@pytest.mark.parametrize("bad", [0, -1])
def test_max_requests_below_one_is_refused(factory, bad):
    with pytest.raises(slt.Refused, match="--max-requests"):
        run(factory, Fetcher(), last_month=JAN, max_requests=bad)


def test_a_part_with_another_trade_type_fails_the_month(factory):
    given = answers()
    given[slt.endpoint_of("trades", JAN, JAN_END)] = t13(
        JAN, JAN_END, JAN_TRADES, stated=8
    )
    given[slt.endpoint_of("trades", JAN, JAN_END, "F")] = t13(
        JAN, JAN_END, [JAN_TRADES[3]]
    )
    result = run(factory, Fetcher(given), last_month=JAN, feeds=["trades"])
    assert result["status"] == "partial"
    assert (
        "tradeType F gave ['auction']"
        in (result["feeds"]["trades"]["failed_months"][0]["error"])
    )
    assert trades(factory) == []


def test_a_fee_change_answer_short_of_its_total_fails(factory):
    given = answers()
    # Without paging=-1 the page answers its first 10 rows of 1,640.
    given[slt.endpoint_of("fee-changes", JAN, JAN_END)] = tbcu(
        JAN, JAN_END, JAN_CHANGES, total=1640
    )
    result = run(factory, Fetcher(given), last_month=JAN, feeds=["fee-changes"])
    assert result["status"] == "partial"
    assert (
        "total 1640, 3 rows came"
        in (result["feeds"]["fee-changes"]["failed_months"][0]["error"])
    )
    assert changes(factory) == []


def test_a_failed_request_fails_the_month_and_the_next_run_asks_again(factory):
    given = answers()
    given[slt.endpoint_of("trades", JAN, JAN_END)] = RuntimeError("TLS reset")
    result = run(factory, Fetcher(given), last_month=JAN)
    assert result["status"] == "partial"
    assert result["feeds"]["fee-changes"]["success"] == 1
    fetch = Fetcher()
    again = run(factory, fetch, last_month=JAN)
    assert again["status"] == "success"
    assert fetch.calls == [slt.endpoint_of("trades", JAN, JAN_END)]


def test_failed_requests_in_a_row_stop_the_run(factory, monkeypatch):
    monkeypatch.setattr(slt, "ABORT_AFTER_FAILURES", 2)
    result = run(
        factory,
        Fetcher({}),
        first_month=date(2022, 1, 1),
        last_month=JAN,
        feeds=["trades"],
    )
    assert result["aborted"] == "2 failed requests in a row"
    assert result["requests"] == 2


def test_months_that_do_not_read_in_a_row_stop_the_feed(factory, monkeypatch):
    monkeypatch.setattr(slt, "LAYOUT_STOP_AFTER", 2)
    bad = {"stat": "OK", "fields": ["x"], "data": []}
    given = {
        slt.endpoint_of(
            "trades", date(2022, m, 1), slt.month_end(date(2022, m, 1))
        ): bad
        for m in range(1, 13)
    }
    result = run(
        factory,
        Fetcher(given),
        first_month=date(2022, 1, 1),
        last_month=date(2022, 12, 1),
        feeds=["trades"],
    )
    feed = result["feeds"]["trades"]
    assert feed["stopped"]["first_month"] == "2022-01"
    assert result["requests"] == 2 and feed["not_asked_after_stop"] == 10


def test_max_requests_stops_and_the_next_run_resumes(factory):
    first = run(factory, Fetcher(), last_month=FEB, max_requests=1)
    assert first["requests"] == 1
    assert first["aborted"] == "--max-requests 1 reached"
    fetch = Fetcher()
    rest = run(factory, fetch, last_month=FEB)
    assert len(fetch.calls) == 3 and rest["status"] == "success"


def test_months_before_a_feeds_first_day_are_not_asked(factory):
    given = {
        slt.endpoint_of("trades", date(2004, 11, 22), date(2004, 11, 30)): t13(
            date(2004, 11, 22), date(2004, 11, 30), []
        ),
    }
    fetch = Fetcher(given)
    result = run(
        factory,
        fetch,
        first_month=date(2004, 10, 1),
        last_month=date(2004, 11, 1),
    )
    assert result["status"] == "success", result
    assert fetch.calls == [
        slt.endpoint_of("trades", date(2004, 11, 22), date(2004, 11, 30))
    ]
    assert result["feeds"]["trades"]["not_published"] == 1
    assert result["feeds"]["fee-changes"]["not_published"] == 2


def test_the_fee_changes_start_on_2014_06_30():
    assert slt.FEEDS["fee-changes"].first_date == date(2014, 6, 30)
    assert slt.FEEDS["trades"].first_date == date(2004, 11, 22)


def test_the_last_month_defaults_to_the_last_bar(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["to"] == "2023-02"
    assert len(fetch.calls) == 4


def test_quiet_hours_wait(factory):
    # Taipei 22:00: wait to 23:30.
    night = datetime(2023, 2, 10, 14, 0, tzinfo=timezone.utc)
    waited = []
    run(
        factory,
        Fetcher(),
        last_month=JAN,
        feeds=["trades"],
        now=lambda: night,
        sleep=waited.append,
    )
    assert waited == [90 * 60]


def test_a_month_is_parsed_with_its_bounds():
    with pytest.raises(slt.Refused):
        slt.parse_month("2023-13")
    assert slt.parse_month("2023-02") == FEB
    assert slt.months(date(2022, 12, 1), FEB) == [date(2022, 12, 1), JAN, FEB]


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        ["worker.cli", "securities-lending", "trades-backfill", "--to", "2023-01"],
    )
    monkeypatch.setattr(
        cli,
        "run_lending_trades_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        slt.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    result = slt.run_trades_backfill(db_path=tmp_path / "stock.db")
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

    monkeypatch.setattr(slt, "backfill", backfill)
    previous = sources.set_minimum_host_interval(1.0)
    try:
        result = slt.run_trades_backfill(
            "2004-11", "2026-11", db_path=tmp_path / "stock.db"
        )
        assert result == {"status": "success"}
        assert seen == [(date(2004, 11, 1), date(2026, 11, 1), 3.5)]
        assert sources._minimum_host_interval == 1.0
        bad = slt.run_trades_backfill("2004-1", db_path=tmp_path / "stock.db")
        assert bad["status"] == "refused"
    finally:
        sources.set_minimum_host_interval(previous)


def test_the_command_holds_maintenance_and_the_host_floor():
    from worker import cli

    args = argparse.Namespace(
        command="securities-lending", securities_lending_command="trades-backfill"
    )
    assert cli.maintenance_guarded(args) == "securities-lending trades-backfill"
    assert cli.backfill_command(args) == "securities-lending trades-backfill"


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_lending_trades_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "securities-lending",
            "trades-backfill",
            "--from",
            "2004-11",
            "--to",
            "2026-11",
            "--feed",
            "fee-changes",
            "--force",
            "--max-requests",
            "30",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["first"] == "2004-11" and seen["last"] == "2026-11"
    assert seen["feeds"] == ["fee-changes"]
    assert seen["force"] is True and seen["reapply"] is False
    assert seen["max_requests"] == 30


# --- the migration --------------------------------------------------------------------

TABLES = ("securities_lending_trades", "securities_lending_fee_changes")


def test_the_migration_adds_two_empty_tables_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0061_securities_lending_trades"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0060_management_changes"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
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
            assert [item["column_names"] for item in unique] == [
                ["raw_payload_id", "row_number"]
            ]
            referred = {
                item["referred_table"]
                for item in inspect(engine).get_foreign_keys(table)
            }
            assert referred == {"instruments", "raw_payloads"}
            nullable = {
                item["name"]: item["nullable"]
                for item in inspect(engine).get_columns(table)
            }
            assert nullable["instrument_id"] is True
            assert nullable["symbol"] is False and nullable["source"] is False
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
    from alembic.config import Config

    from app import migrations

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(config, "0061_securities_lending_trades")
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
                    "WHERE version='0061_securities_lending_trades'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
