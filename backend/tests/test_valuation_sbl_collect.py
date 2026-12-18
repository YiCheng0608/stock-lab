"""collect's valuation, securities lending and day trade step (Issue #1616).

The answers are the backfills' fixtures (``fixtures/valuation``,
``fixtures/sbl_daytrade``: BWIBBU_d 2018-07-02, peQryDate, TWT93U, margin/sbl,
TWTB4U and intraday/stat of 2026-11-26), their reported dates rewritten to the
session asked.  AC-1: TWSE and TPEx rows of all three tables, no row on a day
without data, ``-`` and blank NULL, a day trade refetch updating in place.
"""

from __future__ import annotations

import copy
import json
import socket
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    DayTradeDaily,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    SecuritiesLendingDaily,
    ValuationDaily,
)
from test_daily_schedule import CodedFetcher
from worker import pipeline, sources
from worker import valuation_sbl_collect as vc
from worker.sources import OfficialDataError

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


ANSWERS = {
    "twse-pb": load("valuation/bwibbu_d_20180702.json"),
    "tpex-pb": load("valuation/pe_qry_date_20261126.json"),
    "twse-sbl": load("sbl_daytrade/twt93u_20261126.json"),
    "tpex-sbl": load("sbl_daytrade/tpex_sbl_20261126.json"),
    "twse-daytrade": load("sbl_daytrade/twtb4u_20261126.json"),
    "tpex-daytrade": load("sbl_daytrade/tpex_intraday_stat_20261126.json"),
}
D1, D2, T = date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26)
TWSE_NO_DATA = {"stat": "很抱歉，沒有符合條件的資料!"}


def roc(day: date, sep: str = "/") -> str:
    return f"{day.year - 1911}{sep}{day:%m}{sep}{day:%d}"


def redate(payload, day: date):
    """The answer as if for ``day``: every reported date rewritten."""

    result = copy.deepcopy(payload)
    result["date"] = day.strftime("%Y%m%d")
    title_day = f"{day.year - 1911}年{day:%m}月{day:%d}日"
    for holder in [result, *result.get("tables", [])]:
        if "date" in holder and holder is not result:
            holder["date"] = roc(day)
        title = holder.get("title") or ""
        if "年" in title:
            holder["title"] = title_day + title.split("日", 1)[1]
    return result


class Fetch:
    """The official answers by feed; ``override`` replaces one (feed, day)."""

    def __init__(self, override=None) -> None:
        self.asked: list[tuple[str, date]] = []
        self.override = override or {}

    def __call__(self, name: str, day: date):
        self.asked.append((name, day))
        answer = self.override.get((name, day), self.override.get(name))
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return copy.deepcopy(answer)
        return redate(ANSWERS[name], day)


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in these tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'stock.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, exchange, symbol, days, *, kind="stock"):
    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type=kind,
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
                volume=1000,
                source=exchange.lower(),
            )
        )
    db.flush()
    return item


@pytest.fixture
def seeded(factory):
    """1101, 2330 (TWSE) and 1240, 8069 (TPEx) with bars on D1, D2 and T."""

    with factory() as db:
        for exchange, symbol in (
            ("TWSE", "1101"),
            ("TWSE", "2330"),
            ("TPEx", "1240"),
            ("TPEx", "8069"),
        ):
            add_instrument(db, exchange, symbol, [D1, D2, T])
        db.commit()
    return factory


def run_step(factory, day=T, fetch=None):
    sleeps: list[float] = []
    fetch = fetch or Fetch()
    with factory() as db:
        result = vc.collect_valuation_sbl(db, day, fetch=fetch, sleep=sleeps.append)
    return result, fetch, sleeps


def rows(db, model, day=T):
    return {
        (db.get(Instrument, row.instrument_id).symbol, row.source): row
        for row in db.scalars(select(model).where(model.trading_date == day))
    }


def run_of(db, name, day=T) -> IngestionRun:
    return db.scalar(
        select(IngestionRun).where(
            IngestionRun.request_key == f"valuation_sbl_collect:{name}:{day}"
        )
    )


# --- the first collect ------------------------------------------------------------


def test_all_three_tables_get_both_markets_with_their_source_and_date(seeded):
    result, fetch, _ = run_step(seeded)

    assert result["status"] == "success", result
    with seeded() as db:
        valuation = rows(db, ValuationDaily)
        assert set(valuation) == {
            ("1101", "twse_bwibbu_d"),
            ("2330", "twse_bwibbu_d"),
            ("1240", "tpex_pe_qry_date"),
        }
        tsmc = valuation[("2330", "twse_bwibbu_d")]
        assert (tsmc.pb_ratio, tsmc.pe_ratio, tsmc.dividend_yield) == (
            3.46,
            16.08,
            3.74,
        )
        assert (tsmc.report_period, tsmc.data_as_of) == ("2018Q1", T)
        lending = rows(db, SecuritiesLendingDaily)
        assert set(lending) == {
            ("1101", "twse_twt93u"),
            ("2330", "twse_twt93u"),
            ("1240", "tpex_sbl"),
            ("8069", "tpex_sbl"),
        }
        assert lending[("2330", "twse_twt93u")].sbl_sell_shares == 136_000
        assert lending[("8069", "tpex_sbl")].sbl_balance_shares == 75_426_022
        trades = rows(db, DayTradeDaily)
        assert set(trades) == {
            ("1101", "twse_twtb4u"),
            ("2330", "twse_twtb4u"),
            ("1240", "tpex_intraday_stat"),
            ("8069", "tpex_intraday_stat"),
        }
        # 1240 is listed with 0: 0 stays 0.
        assert trades[("1240", "tpex_intraday_stat")].day_trade_shares == 0
        assert trades[("2330", "twse_twtb4u")].day_trade_shares == 13_666_000
        # Every row cites the capture of this step's run of its feed and day.
        row = trades[("2330", "twse_twtb4u")]
        raw = db.get(RawPayload, row.raw_payload_id)
        run = db.get(IngestionRun, raw.ingestion_run_id)
        assert (run.run_type, run.source, run.status) == (
            "valuation_sbl_collect",
            "twse-daytrade",
            "success",
        )
        assert raw.endpoint.startswith(
            "https://www.twse.com.tw/rwd/zh/dayTrading/TWTB4U?date=20261126"
        )
        assert run.metadata_json["attempts"][0]["url"] == raw.endpoint


def test_the_sessions_asked_and_the_hosts_spaced(seeded):
    result, fetch, sleeps = run_step(seeded)

    # T for all six, then T-1 (lending, day trades, and the valuation it has not
    # had yet), then T-2 for the day trades; TWSE and TPEx alternate.
    assert fetch.asked == [
        ("twse-pb", T),
        ("tpex-pb", T),
        ("twse-sbl", T),
        ("tpex-sbl", T),
        ("twse-daytrade", T),
        ("tpex-daytrade", T),
        ("twse-pb", D2),
        ("tpex-pb", D2),
        ("twse-sbl", D2),
        ("tpex-sbl", D2),
        ("twse-daytrade", D2),
        ("tpex-daytrade", D2),
        ("twse-daytrade", D1),
        ("tpex-daytrade", D1),
    ]
    assert result["requests"] == 14
    # Each host waits for its own last request only.
    assert sleeps and all(0 < wait <= vc.REQUEST_INTERVAL_SECONDS for wait in sleeps)
    # The next day: T-1's valuation is a success, so 12.
    with seeded() as db:
        add_instrument(db, "TWSE", "9998", [date(2026, 11, 27)])
        add_instrument(db, "TPEx", "9997", [date(2026, 11, 27)])
        db.commit()
    _, again, _ = run_step(seeded, day=date(2026, 11, 27))
    assert len(again.asked) == 12
    assert ("twse-pb", T) not in again.asked


def test_an_exchange_without_a_bar_on_the_day_is_not_asked(seeded):
    with seeded() as db:
        add_instrument(db, "TWSE", "9998", [date(2026, 11, 27)])
        db.commit()

    result, fetch, _ = run_step(seeded, day=date(2026, 11, 27))

    assert {name for name, _ in fetch.asked} == {
        "twse-pb",
        "twse-sbl",
        "twse-daytrade",
    }
    assert result["status"] == "success"


# --- the cells ----------------------------------------------------------------------


def test_dash_and_blank_are_null_never_zero(seeded):
    pb = redate(ANSWERS["twse-pb"], T)
    pb["data"][2][5] = "-"  # 2330 本益比
    pb["data"][2][3] = ""  # 2330 殖利率
    sbl = redate(ANSWERS["tpex-sbl"], T)
    fields = sbl["tables"][0]["fields"]
    at = next(i for i, name in enumerate(fields) if "當日賣出" in name)
    sbl["tables"][0]["data"][-1][at] = "-"  # 8069

    run_step(seeded, fetch=Fetch({("twse-pb", T): pb, ("tpex-sbl", T): sbl}))

    with seeded() as db:
        tsmc = rows(db, ValuationDaily)[("2330", "twse_bwibbu_d")]
        assert (tsmc.pe_ratio, tsmc.dividend_yield, tsmc.pb_ratio) == (
            None,
            None,
            3.46,
        )
        lending = rows(db, SecuritiesLendingDaily)[("8069", "tpex_sbl")]
        assert lending.sbl_sell_shares is None
        assert lending.sbl_balance_shares == 75_426_022


# --- no data and failures -----------------------------------------------------------


def test_a_day_without_data_creates_no_row_and_is_recorded(seeded):
    tpex_empty = redate(ANSWERS["tpex-daytrade"], T)
    for table in tpex_empty["tables"]:
        table["data"], table["totalCount"] = [], 0

    result, _, _ = run_step(
        seeded,
        fetch=Fetch(
            {("twse-daytrade", T): TWSE_NO_DATA, ("tpex-daytrade", T): tpex_empty}
        ),
    )

    assert result["status"] == "partial"
    with seeded() as db:
        assert rows(db, DayTradeDaily) == {}
        for name in ("twse-daytrade", "tpex-daytrade"):
            run = run_of(db, name)
            assert (run.status, run.records) == ("no_data", 0)
            # The answer is kept.
            assert db.get(
                RawPayload, run.metadata_json["attempts"][0]["raw_payload_id"]
            )
        # The others are written.
        assert rows(db, SecuritiesLendingDaily)


def test_a_failed_request_is_recorded_and_the_others_still_run(seeded):
    # The last TWSE request of the run, so no other TWSE feed is held back.
    result, fetch, _ = run_step(
        seeded,
        fetch=Fetch({("twse-daytrade", D1): OfficialDataError("HTTP 503")}),
    )

    assert result["status"] == "partial"
    assert result["requests"] == 14
    line = result["feeds"]["twse-daytrade"][-1]
    assert (line["date"], line["status"]) == (D1.isoformat(), "failed")
    assert "HTTP 503" in line["error"]
    with seeded() as db:
        run = run_of(db, "twse-daytrade", D1)
        assert run.status == "failed" and "HTTP 503" in run.error
        assert len(rows(db, ValuationDaily)) == 3
        assert len(rows(db, DayTradeDaily)) == 4
        # D1: TPEx only.
        assert {key[1] for key in rows(db, DayTradeDaily, D1)} == {"tpex_intraday_stat"}


def test_an_answer_that_does_not_read_writes_nothing_of_the_day(seeded):
    bad = redate(ANSWERS["twse-sbl"], T)
    bad["fields"][9] = "借券賣出"

    result, _, _ = run_step(seeded, fetch=Fetch({("twse-sbl", T): bad}))

    assert result["feeds"]["twse-sbl"][0]["status"] == "failed"
    assert "unknown columns" in result["feeds"]["twse-sbl"][0]["error"]
    with seeded() as db:
        assert not any(
            source == "twse_twt93u" for _, source in rows(db, SecuritiesLendingDaily)
        )
        run = run_of(db, "twse-sbl")
        assert run.status == "failed"
        # The answer that did not read is kept for a look.
        raw = db.get(RawPayload, run.metadata_json["attempts"][0]["raw_payload_id"])
        assert raw.ingestion_run_id == run.id


# --- refetches ----------------------------------------------------------------------


def test_a_day_trade_refetch_updates_in_place_and_lists_the_change(seeded):
    run_step(seeded, day=D2)
    with seeded() as db:
        before = {
            key: (row.id, row.raw_payload_id, row.collected_at)
            for key, row in rows(db, DayTradeDaily, D2).items()
        }
    revised = redate(ANSWERS["twse-daytrade"], D2)
    table = revised["tables"][1]
    row_2330 = next(row for row in table["data"] if row[0] == "2330")
    row_2330[3] = "13,700,000"

    result, _, _ = run_step(seeded, fetch=Fetch({("twse-daytrade", D2): revised}))

    assert result["status"] == "success"
    with seeded() as db:
        after = rows(db, DayTradeDaily, D2)
        # Same rows (no second one), 2330's value revised.
        assert set(after) == set(before)
        assert db.scalar(select(func.count(DayTradeDaily.id))) == 8 + 4
        tsmc = after[("2330", "twse_twtb4u")]
        assert tsmc.id == before[("2330", "twse_twtb4u")][0]
        assert tsmc.day_trade_shares == 13_700_000
        run = run_of(db, "twse-daytrade", D2)
        # Row by row: 2330 points to the new capture, 1101 (same values) keeps
        # its capture and the time it was first seen.
        assert tsmc.raw_payload_id != before[("2330", "twse_twtb4u")][1]
        assert (
            tsmc.raw_payload_id == run.metadata_json["attempts"][-1]["raw_payload_id"]
        )
        cement = after[("1101", "twse_twtb4u")]
        assert (cement.raw_payload_id, cement.collected_at) == before[
            ("1101", "twse_twtb4u")
        ][1:]
        last = run.metadata_json["attempts"][-1]
        assert (last["updated"], last["unchanged"], last["inserted"]) == (1, 1, 0)
        assert run.metadata_json["value_revisions"] == 1
        assert run.metadata_json["value_revision_rows"] == [
            {
                "symbol": "2330",
                "change": "revised",
                "day_trade_shares": [13_666_000, 13_700_000],
            }
        ]
        assert [a["revised"] for a in run.metadata_json["attempts"]] == [0, 1]
        # TPEx answered the same: its rows keep their first capture.
        for key in (("1240", "tpex_intraday_stat"), ("8069", "tpex_intraday_stat")):
            assert after[key].raw_payload_id == before[key][1]
        tpex = run_of(db, "tpex-daytrade", D2)
        assert tpex.metadata_json["value_revisions"] == 0
        assert len(tpex.metadata_json["attempts"]) == 2


def test_a_host_that_failed_is_not_asked_again_in_the_run(seeded):
    def twse_down(name, day):
        if name.startswith("twse-"):
            raise OfficialDataError("HTTP 503")
        return Fetch()(name, day)

    result, fetch, _ = run_step(seeded, fetch=twse_down)

    # One TWSE request; the other TWSE feeds and sessions are failed, not sent.
    twse = [
        line
        for name, lines in result["feeds"].items()
        if name.startswith("twse-")
        for line in lines
    ]
    assert len(twse) == 7 and all(line["status"] == "failed" for line in twse)
    assert "HTTP 503" in result["feeds"]["twse-pb"][0]["error"]
    assert all(
        "not sent" in line["error"] for line in twse if "HTTP 503" not in line["error"]
    )
    assert result["requests"] == 1 + 7  # the TPEx ones all go
    with seeded() as db:
        assert len(rows(db, DayTradeDaily)) == 2  # TPEx only


def test_a_failed_refetch_keeps_the_rows_it_had(seeded):
    run_step(seeded, day=D2)

    result, _, _ = run_step(
        seeded,
        fetch=Fetch({("tpex-sbl", D2): OfficialDataError("timeout")}),
    )

    assert result["status"] == "partial"
    with seeded() as db:
        run = run_of(db, "tpex-sbl", D2)
        assert run.status == "partial" and "timeout" in run.error
        assert {
            key for key in rows(db, SecuritiesLendingDaily, D2) if key[1] == "tpex_sbl"
        } == {("1240", "tpex_sbl"), ("8069", "tpex_sbl")}


def test_the_no_data_answers():
    assert vc.no_data(TWSE_NO_DATA)
    assert vc.no_data({"stat": "ok", "date": "20261126", "tables": [{"data": []}]})
    assert not vc.no_data(redate(ANSWERS["tpex-sbl"], T))
    assert not vc.no_data(redate(ANSWERS["twse-sbl"], T))
    # Another refusal is a failure, not "no data".
    assert not vc.no_data({"stat": "查詢日期大於今日，請重新查詢!"})


# --- in collect -----------------------------------------------------------------


@pytest.fixture
def collect_db(factory, monkeypatch):
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    return factory


COLLECT_DAY = date(2026, 9, 4)  # FixtureFetcher's session: 1101, 0050, 9999 (TWSE)


def adapter(fetch, *, snapshot=True):
    fetcher = CodedFetcher()
    return sources.OfficialMarketDataAdapter(
        sources.TwseAdapter(fetcher, snapshot_feeds=snapshot),
        sources.TpexAdapter(fetcher, snapshot_feeds=snapshot),
        futures_history_get=lambda *args, **kwargs: [],
        valuation_sbl_fetch=fetch,
    )


def test_a_snapshot_collect_writes_the_three_tables(collect_db, monkeypatch):
    monkeypatch.setattr(vc, "REQUEST_INTERVAL_SECONDS", 0)
    fetch = Fetch()

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(fetch))

    assert result["status"] == "success", result
    step = result["valuation_sbl"]
    assert step["status"] == "success", step
    assert step["requests"] == 6  # the only session stored
    with collect_db() as db:
        assert set(rows(db, ValuationDaily, COLLECT_DAY)) == {("1101", "twse_bwibbu_d")}
        assert set(rows(db, SecuritiesLendingDaily, COLLECT_DAY)) == {
            ("0050", "twse_twt93u"),
            ("1101", "twse_twt93u"),
        }
        assert set(rows(db, DayTradeDaily, COLLECT_DAY)) == {
            ("0050", "twse_twtb4u"),
            ("1101", "twse_twtb4u"),
        }
        collect_run = db.get(IngestionRun, result["run_id"])
        assert collect_run.metadata_json["valuation_sbl"]["status"] == "success"


def test_a_failing_step_never_changes_the_collect(collect_db, monkeypatch):
    monkeypatch.setattr(vc, "REQUEST_INTERVAL_SECONDS", 0)

    def down(name, day):
        raise OfficialDataError("fixture outage")

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(down))

    assert result["status"] == "success", result
    assert result["valuation_sbl"]["status"] == "failed"
    assert "fixture outage" not in " ".join(result["warnings"])
    with collect_db() as db:
        assert db.scalar(select(func.count(ValuationDaily.id))) == 0


def test_an_exception_of_the_step_is_kept_in_the_collect_run(collect_db, monkeypatch):
    def broken(db, score_date, *, fetch):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(vc, "collect_valuation_sbl", broken)

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(Fetch()))

    assert result["status"] == "success", result
    assert result["valuation_sbl"] == {
        "status": "failed",
        "error": "RuntimeError: database is locked",
    }
    with collect_db() as db:
        stored = db.get(IngestionRun, result["run_id"]).metadata_json
        assert stored["valuation_sbl"] == result["valuation_sbl"]


def test_only_a_snapshot_collect_asks(collect_db):
    fetch = Fetch()

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(fetch, snapshot=False))

    assert result["status"] in ("success", "partial"), result
    assert fetch.asked == [] and result["valuation_sbl"] == {}
    # The default adapter asks the exchanges; a historical one never does.
    assert sources.OfficialMarketDataAdapter().valuation_sbl_fetch is vc.fetch_official
    assert (
        sources.OfficialMarketDataAdapter(snapshot_feeds=False).valuation_sbl_fetch
        is None
    )
