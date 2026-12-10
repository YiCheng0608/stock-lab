"""Listed block trades of the research DB (Issue #1436).

The answers have the shape of the ``BFIAUU`` answers #1428 captured (evidence
1428/req, 2026-12-10): ``stat`` OK, ``date``, the title with the ROC date, one of
three column lists (2005-04-04 without 交易別, 2010-01 with 交易別 and 交割期別,
2016-01 on with 交易別 only), the rows and a last 總計 row; a holiday is ``stat``
OK with no rows.  The codes and numbers are made up.
"""

from __future__ import annotations

import argparse
import copy
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import BlockTrade, IngestionRun, Instrument, MarketBar, RawPayload
from worker import block_trades as bt
from worker import sources

OLD = ["證券代號", "證券名稱", "成交價", "成交股數", "成交金額"]
MID = ["證券代號", "證券名稱", "交易別", "交割期別", "成交價", "成交股數", "成交金額"]
NEW = ["證券代號", "證券名稱", "交易別", "成交價", "成交股數", "成交金額"]

D2005_EMPTY = date(2005, 4, 4)
D2005 = date(2005, 4, 6)
D2010 = date(2010, 1, 15)
D2016 = date(2016, 1, 15)
D2023 = date(2023, 1, 13)
HOLIDAY = date(2023, 1, 18)
SESSIONS = [D2005_EMPTY, D2005, D2010, D2016, D2023]
# Taipei 2023-01-14 11:00.
MORNING = datetime(2023, 1, 14, 3, 0, tzinfo=timezone.utc)


def roc(day: date) -> str:
    return f"{day.year - 1911:03d}年{day.month:02d}月{day.day:02d}日"


def fmt(value) -> str:
    return f"{value:,}"


def answer(day, fields, rows, *, total=True, shares_off=0, amount_off=0):
    data = [list(row) for row in rows]
    if rows and total:
        shares = sum(
            int(row[fields.index("成交股數")].replace(",", "")) for row in rows
        )
        amount = sum(
            int(row[fields.index("成交金額")].replace(",", "")) for row in rows
        )
        last = ["總計"] + [""] * (len(fields) - 3)
        data.append(last + [fmt(shares + shares_off), fmt(amount + amount_off)])
    payload = {
        "stat": "OK",
        "date": day.strftime("%Y%m%d"),
        "title": f"{roc(day)} 鉅額交易日成交資訊-單一證券",
        "fields": list(fields),
        "data": data,
        "selectType": "S",
        "notes": [],
    }
    return payload


ROWS_2005 = [["1101", "甲水泥", "21.50", "500,000", "10,750,000"]]
ROWS_2010 = [
    ["1101", "甲水泥", "配對交易", "T+2日交割", "30.10", "1,000,000", "30,100,000"],
    # Two trades can read the same: both are kept.
    ["5555", "乙電子", "配對交易", "T日交割", "12.00", "250,000", "3,000,000"],
    ["5555", "乙電子", "配對交易", "T日交割", "12.00", "250,000", "3,000,000"],
]
ROWS_2016 = [["5555", "乙電子", "逐筆交易", "9.95", "123,456", "1,228,387"]]
ROWS_2023 = [
    # A 受益證券 no instrument has: kept with its code, instrument NULL.
    ["01003T", "丙新光R1", "逐筆交易", "20.10", "7,500,000", "150,750,000"],
    ["1101", "甲水泥", "配對交易", "40.00", "0", "0"],
]


def answers():
    return {
        bt.endpoint_of(D2005_EMPTY): answer(D2005_EMPTY, OLD, []),
        bt.endpoint_of(D2005): answer(D2005, OLD, ROWS_2005),
        bt.endpoint_of(D2010): answer(D2010, MID, ROWS_2010),
        bt.endpoint_of(D2016): answer(D2016, NEW, ROWS_2016, amount_off=1),
        bt.endpoint_of(D2023): answer(D2023, NEW, ROWS_2023),
    }


class Fetcher:
    def __init__(self, given=None):
        self.answers = answers() if given is None else given
        self.calls: list[str] = []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        answer_ = self.answers.get(endpoint)
        if answer_ is None:
            raise RuntimeError(f"no answer for {endpoint}")
        if isinstance(answer_, Exception):
            raise answer_
        return copy.deepcopy(answer_)


def add_instrument(db, exchange, code, days, *, status="active", kind="stock"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=code,
        name=code,
        instrument_type=kind,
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


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_instrument(db, "TWSE", "1101", SESSIONS)
        # Delisted after 2016: its trades still go to it.
        add_instrument(db, "TWSE", "5555", [D2010, D2016], status="delisted")
        # An OTC code with a bar on the holiday: not a TWSE session.
        add_instrument(db, "TPEx", "6666", [HOLIDAY, D2023])
        db.commit()
    yield maker
    engine.dispose()


def run(factory, fetch, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    with factory() as db:
        return bt.backfill(db, fetch=fetch, **kwargs)


def stored(factory):
    with factory() as db:
        return db.scalars(
            select(BlockTrade).order_by(BlockTrade.trade_date, BlockTrade.row_number)
        ).all()


def day_runs(factory):
    with factory() as db:
        return {
            run_.run_date: run_
            for run_ in db.scalars(
                select(IngestionRun).where(IngestionRun.run_type == bt.RUN_TYPE)
            )
        }


def instrument_id(factory, code):
    with factory() as db:
        return db.scalar(select(Instrument.id).where(Instrument.symbol == code))


# --- the parser -----------------------------------------------------------------------


def test_the_2005_layout_has_no_trade_kind_nor_settlement():
    parsed = bt.parse(answer(D2005, OLD, ROWS_2005), D2005)
    assert parsed["layout"] == "no_kind"
    assert parsed["total"] == {"shares": 500000, "amount": 10750000.0}
    assert parsed["rows"] == [
        {
            "trade_date": D2005,
            "symbol": "1101",
            "name": "甲水泥",
            "trade_kind": None,
            "settlement": None,
            "price": 21.5,
            "shares": 500000,
            "amount": 10750000.0,
            "data_as_of": D2005,
        }
    ]


def test_the_2010_layout_reads_trade_kind_and_settlement_by_name():
    parsed = bt.parse(answer(D2010, MID, ROWS_2010), D2010)
    assert parsed["layout"] == "kind_settlement"
    first, second, third = parsed["rows"]
    assert (first["trade_kind"], first["settlement"]) == ("配對交易", "T+2日交割")
    assert (first["price"], first["shares"], first["amount"]) == (
        30.1,
        1000000,
        30100000.0,
    )
    assert second == third and second["settlement"] == "T日交割"


def test_the_2016_layout_has_no_settlement():
    parsed = bt.parse(answer(D2016, NEW, ROWS_2016), D2016)
    assert parsed["layout"] == "kind"
    (row,) = parsed["rows"]
    assert row["trade_kind"] == "逐筆交易" and row["settlement"] is None
    assert row["shares"] == 123456


def test_columns_are_read_by_name_not_position():
    # The same columns in another order are another layout: refused, not misread.
    swapped = answer(D2016, NEW, ROWS_2016)
    swapped["fields"] = [
        "證券代號",
        "證券名稱",
        "交易別",
        "成交股數",
        "成交價",
        "成交金額",
    ]
    with pytest.raises(bt.LayoutError, match="unknown columns"):
        bt.parse(swapped, D2016)


def test_a_day_with_no_rows_reads_as_zero_rows():
    parsed = bt.parse(answer(D2005_EMPTY, OLD, []), D2005_EMPTY)
    assert parsed == {"layout": "no_kind", "rows": [], "total": None}


def test_the_total_amount_may_differ_by_the_rounding_of_its_rows():
    parsed = bt.parse(answer(D2016, NEW, ROWS_2016, amount_off=1), D2016)
    assert parsed["total"]["amount"] == 1228388.0
    with pytest.raises(bt.LayoutError, match="總計 amount"):
        bt.parse(answer(D2016, NEW, ROWS_2016, amount_off=2), D2016)
    with pytest.raises(bt.LayoutError, match="總計 shares"):
        bt.parse(answer(D2016, NEW, ROWS_2016, shares_off=1), D2016)


def test_an_answer_without_a_total_row_still_reads():
    parsed = bt.parse(answer(D2016, NEW, ROWS_2016, total=False), D2016)
    assert parsed["total"] is None and len(parsed["rows"]) == 1


@pytest.mark.parametrize(
    "override, error",
    [
        ({"stat": "查詢日期小於094年04月04日，請重新查詢!"}, "stat"),
        ({"stat": "很抱歉，沒有符合條件的資料!"}, "stat"),
        ({"fields": NEW + ["備註"]}, "unknown columns"),
        ({"date": "20160114"}, "date"),
        ({"title": f"{roc(date(2016, 1, 14))} 鉅額交易日成交資訊-單一證券"}, "title"),
        ({"data": "none"}, "no data"),
        ({"data": [["5555", "乙電子", "逐筆交易", "9.95", "1"]]}, "columns"),
        ({"data": [["5555", "乙電子", "逐筆交易", "約 9", "1", "9"]]}, "unreadable"),
        ({"data": [["5555", "乙電子", "逐筆交易", "-9.95", "1", "9"]]}, "unreadable"),
        ({"data": [["5555", "乙電子", "逐筆交易", "9.95", "1.5", "9"]]}, "whole"),
        ({"data": [["", "乙電子", "逐筆交易", "9.95", "1", "9"]]}, "code"),
        (
            {
                "data": [
                    ["總計", "", "", "", "1", "9"],
                    ["5555", "乙電子", "逐筆交易", "9.95", "1", "9"],
                ]
            },
            "before the last",
        ),
    ],
)
def test_an_answer_that_does_not_read_raises(override, error):
    with pytest.raises(bt.LayoutError, match=error):
        bt.parse({**answer(D2016, NEW, ROWS_2016), **override}, D2016)


def test_a_blank_cell_is_null_and_zero_stays_zero():
    assert bt.number("") is None and bt.number("--") is None
    assert bt.number("0") == 0.0 and bt.whole("1,000") == 1000


# --- the run --------------------------------------------------------------------------


def test_every_twse_session_is_asked_once_and_written_with_its_provenance(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["status"] == "success"
    assert fetch.calls == [bt.endpoint_of(day) for day in SESSIONS]
    assert bt.endpoint_of(D2010) == (
        "https://www.twse.com.tw/rwd/zh/block/BFIAUU?date=20100115"
        "&selectType=S&response=json"
    )
    assert result["sessions"] == 5 and result["success"] == 5
    assert result["requests"] == 5 and result["rows"] == 7
    assert result["empty_days"] == 1 and result["failed"] == 0
    assert result["unmatched"] == 1 and result["unmatched_codes"] == {"01003T": 1}
    assert result["layouts"] == {
        "no_kind": {"days": 2, "first": "2005-04-04", "last": "2005-04-06"},
        "kind_settlement": {"days": 1, "first": "2010-01-15", "last": "2010-01-15"},
        "kind": {"days": 2, "first": "2016-01-15", "last": "2023-01-13"},
    }
    rows = stored(factory)
    assert len(rows) == 7
    first_id, delisted_id = (
        instrument_id(factory, "1101"),
        instrument_id(factory, "5555"),
    )
    by_day = {}
    for row in rows:
        by_day.setdefault(row.trade_date, []).append(row)
        assert row.source == "twse_bfiauu"
        assert row.data_as_of == row.trade_date
        assert row.raw_payload_id is not None and row.collected_at is not None
    assert D2005_EMPTY not in by_day
    assert [row.instrument_id for row in by_day[D2010]] == [
        first_id,
        delisted_id,
        delisted_id,
    ]
    assert [row.row_number for row in by_day[D2010]] == [1, 2, 3]
    assert by_day[D2016][0].instrument_id == delisted_id
    unmatched, zero = by_day[D2023]
    assert unmatched.instrument_id is None and unmatched.symbol == "01003T"
    assert unmatched.name == "丙新光R1"
    assert (zero.shares, zero.amount) == (0, 0.0)
    with factory() as db:
        raw = db.get(RawPayload, by_day[D2010][0].raw_payload_id)
        assert raw.endpoint == bt.endpoint_of(D2010)
    runs = day_runs(factory)
    assert set(runs) == set(SESSIONS)
    empty = runs[D2005_EMPTY]
    assert empty.status == "success" and empty.records == 0
    assert empty.metadata_json["rows"] == 0
    assert empty.metadata_json["raw_payload_id"] is not None
    assert runs[D2010].request_key == "block_trades:2010-01-15"
    assert runs[D2010].metadata_json["layout"] == "kind_settlement"
    assert runs[D2010].metadata_json["total"] == {
        "shares": 1500000,
        "amount": 36100000.0,
    }


def test_a_second_run_asks_nothing_and_writes_nothing(factory):
    run(factory, Fetcher())
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [] and again["requests"] == 0
    assert again["done_before"] == 5 and again["changed"] == 0
    assert again["inserted"] == 0 and again["status"] == "success"
    assert len(stored(factory)) == 7


def test_reapply_rereads_the_stored_raw_with_no_request(factory):
    run(factory, Fetcher())
    before = [(row.id, row.instrument_id) for row in stored(factory)]
    fetch = Fetcher({})
    again = run(factory, fetch, reapply=True)
    assert fetch.calls == [] and again["reapplied"] == 5
    assert again["changed"] == 0 and again["unchanged"] == 7
    assert [(row.id, row.instrument_id) for row in stored(factory)] == before


def test_reapply_over_a_wider_range_leaves_the_never_asked_days_without_a_run(
    factory,
):
    # The never-asked days come before the asked ones, whose commits would keep
    # any run made for them.
    run(factory, Fetcher(), start=D2010)
    assert set(day_runs(factory)) == {D2010, D2016, D2023}
    fetch = Fetcher({})
    again = run(factory, fetch, reapply=True)
    assert fetch.calls == [] and again["requests"] == 0
    assert again["reapplied"] == 3 and again["not_reapplied"] == 2
    assert again["status"] == "success"
    # Only the asked days have a run: the never-asked ones stay unasked, so a
    # later plain run still asks them.
    assert set(day_runs(factory)) == {D2010, D2016, D2023}
    rest = Fetcher()
    later = run(factory, rest)
    assert rest.calls == [bt.endpoint_of(day) for day in (D2005_EMPTY, D2005)]
    assert later["done_before"] == 3 and later["success"] == 2


def test_reapply_leaves_a_failed_day_failed_and_the_next_run_rereads_it_first(
    factory, monkeypatch
):
    given = answers()
    given[bt.endpoint_of(D2010)] = {"stat": "很抱歉，沒有符合條件的資料!"}
    assert run(factory, Fetcher(given))["failed"] == 1
    fetch = Fetcher({})
    again = run(factory, fetch, reapply=True)
    assert fetch.calls == [] and again["requests"] == 0
    assert again["reapplied"] == 4 and again["not_reapplied"] == 1
    assert day_runs(factory)[D2010].status == "failed"
    assert D2010 not in {row.trade_date for row in stored(factory)}
    # A plain run then rereads the kept answer first, and asks only because it
    # still does not read.
    kept = day_runs(factory)[D2010].metadata_json["raw_payload_id"]
    tried = []
    real_read = bt.read_raw
    monkeypatch.setattr(
        bt, "read_raw", lambda raw: tried.append(raw.id) or real_read(raw)
    )
    rest = Fetcher()
    later = run(factory, rest)
    assert tried == [kept]
    assert rest.calls == [bt.endpoint_of(D2010)]
    assert later["success"] == 1 and later["done_before"] == 4
    assert day_runs(factory)[D2010].status == "success"


def test_a_failed_answer_writes_nothing_and_the_next_run_asks_again(factory):
    given = answers()
    given[bt.endpoint_of(D2010)] = {"stat": "很抱歉，沒有符合條件的資料!"}
    given[bt.endpoint_of(D2016)] = answer(D2016, NEW, ROWS_2016, shares_off=5)
    first = run(factory, Fetcher(given))
    assert first["status"] == "partial" and first["failed"] == 2
    assert [item["date"] for item in first["failed_days"]] == [
        "2010-01-15",
        "2016-01-15",
    ]
    assert {row.trade_date for row in stored(factory)} == {D2005, D2023}
    runs = day_runs(factory)
    assert runs[D2010].status == "failed" and "stat" in runs[D2010].error
    # The answer that came is kept to read again.
    assert runs[D2010].metadata_json["raw_payload_id"] is not None
    fetch = Fetcher()
    second = run(factory, fetch)
    # The kept answers still do not read: both days are asked again.
    assert fetch.calls == [bt.endpoint_of(D2010), bt.endpoint_of(D2016)]
    assert second["status"] == "success" and second["done_before"] == 3
    assert len(stored(factory)) == 7


def test_a_failed_day_whose_kept_answer_now_reads_is_not_asked_again(
    factory, monkeypatch
):
    real = bt.parse

    def old_parser(payload, day):
        if day == D2010:
            raise bt.LayoutError("old parser")
        return real(payload, day)

    monkeypatch.setattr(bt, "parse", old_parser)
    assert run(factory, Fetcher())["failed"] == 1
    monkeypatch.setattr(bt, "parse", real)
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [] and again["reread"] == 1
    assert again["status"] == "success" and len(stored(factory)) == 7


def test_a_holiday_and_days_without_a_twse_bar_are_not_asked(factory):
    fetch = Fetcher()
    run(factory, fetch, start=D2023, end=HOLIDAY)
    assert fetch.calls == [bt.endpoint_of(D2023)]


def test_days_before_the_first_date_are_not_asked(factory):
    with factory() as db:
        add_instrument(db, "TWSE", "2222", [date(2005, 4, 1)])
        db.commit()
    fetch = Fetcher()
    result = run(factory, fetch, start=date(2005, 3, 1), end=D2005)
    assert result["before_first_date"] == 1
    assert fetch.calls == [bt.endpoint_of(D2005_EMPTY), bt.endpoint_of(D2005)]


def test_today_is_not_asked(factory):
    fetch = Fetcher()
    evening = datetime(2023, 1, 13, 11, 0, tzinfo=timezone.utc)  # Taipei 19:00
    result = run(factory, fetch, start=D2016, now=lambda: evening)
    assert fetch.calls == [bt.endpoint_of(D2016)] and result["end"] == "2016-01-15"


def test_max_requests_stops_and_the_next_run_resumes(factory):
    fetch = Fetcher()
    first = run(factory, fetch, max_requests=2)
    assert first["status"] == "partial" and "max-requests" in first["aborted"]
    assert len(fetch.calls) == 2
    assert set(day_runs(factory)) == {D2005_EMPTY, D2005}
    fetch = Fetcher()
    second = run(factory, fetch)
    assert fetch.calls == [bt.endpoint_of(day) for day in SESSIONS[2:]]
    assert second["status"] == "success" and len(stored(factory)) == 7


@pytest.mark.parametrize("bad", [0, -1])
def test_max_requests_below_one_is_refused(factory, bad):
    with pytest.raises(bt.Refused):
        run(factory, Fetcher(), max_requests=bad)


def test_failed_requests_in_a_row_stop_the_run(factory, monkeypatch):
    monkeypatch.setattr(bt, "ABORT_AFTER_FAILURES", 2)
    given = {endpoint: RuntimeError("timeout") for endpoint in answers()}
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert len(fetch.calls) == 2 and "2 failed requests" in result["aborted"]
    assert result["status"] == "partial"


def test_sessions_that_do_not_read_in_a_row_stop_the_run(factory, monkeypatch):
    monkeypatch.setattr(bt, "LAYOUT_STOP_AFTER", 2)
    given = answers()
    for day in (D2005_EMPTY, D2005):
        given[bt.endpoint_of(day)]["fields"] = ["代號"]
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert len(fetch.calls) == 2
    assert result["stopped"]["first_date"] == "2005-04-04"
    assert result["not_asked_after_stop"] == 3 and result["status"] == "partial"


def test_quiet_hours_wait(factory):
    # Taipei 22:00: wait to 23:30.
    night = datetime(2023, 1, 14, 14, 0, tzinfo=timezone.utc)
    waited = []
    run(factory, Fetcher(), start=D2023, now=lambda: night, sleep=waited.append)
    assert waited == [90 * 60]


def test_the_end_defaults_to_the_last_twse_bar(factory):
    result = run(factory, Fetcher(), start=D2016)
    assert result["end"] == "2023-01-13"


def test_without_the_table_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    try:
        with sessionmaker(bind=engine)() as db, pytest.raises(bt.Refused):
            bt.backfill(db, fetch=Fetcher())
    finally:
        engine.dispose()


def test_rows_have_source_data_date_and_raw(factory):
    run(factory, Fetcher())
    with factory() as db:
        missing = db.scalar(
            select(func.count())
            .select_from(BlockTrade)
            .where(
                (BlockTrade.source.is_(None))
                | (BlockTrade.data_as_of.is_(None))
                | (BlockTrade.raw_payload_id.is_(None))
            )
        )
    assert missing == 0


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "block-trades", "backfill"])
    monkeypatch.setattr(
        cli,
        "run_block_trades_backfill",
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
        bt.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    result = bt.run_block_trades_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_runner_holds_the_host_floor_and_restores_it(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append((first, last, kwargs, sources._minimum_host_interval))
        return {"status": "success"}

    monkeypatch.setattr(bt, "backfill", backfill)
    previous = sources.set_minimum_host_interval(1.0)
    try:
        result = bt.run_block_trades_backfill(
            "2005-04-04", "2026-11-13", max_requests=9, db_path=tmp_path / "stock.db"
        )
        assert result == {"status": "success"}
        assert seen == [
            (
                date(2005, 4, 4),
                date(2026, 11, 13),
                {"reapply": False, "max_requests": 9},
                3.5,
            )
        ]
        assert sources._minimum_host_interval == 1.0
        bad = bt.run_block_trades_backfill("2005-4-4", db_path=tmp_path / "stock.db")
        assert bad["status"] == "refused"
    finally:
        sources.set_minimum_host_interval(previous)


def test_the_command_holds_maintenance_and_the_host_floor():
    from worker import cli

    args = argparse.Namespace(command="block-trades", block_trades_command="backfill")
    assert cli.maintenance_guarded(args) == "block-trades backfill"
    assert cli.backfill_command(args) == "block-trades backfill"


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(start, end, **kwargs):
        seen.update(start=start, end=end, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_block_trades_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "block-trades",
            "backfill",
            "--start",
            "2010-01-01",
            "--end",
            "2010-01-31",
            "--reapply",
            "--max-requests",
            "30",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["start"] == "2010-01-01" and seen["end"] == "2010-01-31"
    assert seen["reapply"] is True and seen["max_requests"] == 30


# --- the migration --------------------------------------------------------------------

TABLE = "block_trades"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    revision = "0068_block_trades"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0067_fund_flows"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}").scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(TABLE)
        assert [item["column_names"] for item in unique] == [
            ["raw_payload_id", "row_number"]
        ]
        referred = {
            item["referred_table"] for item in inspect(engine).get_foreign_keys(TABLE)
        }
        assert referred == {"instruments", "raw_payloads"}
        nullable = {
            item["name"]: item["nullable"]
            for item in inspect(engine).get_columns(TABLE)
        }
        assert nullable["instrument_id"] is True and nullable["settlement"] is True
        assert nullable["symbol"] is False and nullable["source"] is False
        assert nullable["data_as_of"] is False and nullable["raw_payload_id"] is False
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert TABLE in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    """The Alembic table has the model's columns, types and indexes."""

    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(_alembic(engine), "0068_block_trades")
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
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0068_block_trades'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
