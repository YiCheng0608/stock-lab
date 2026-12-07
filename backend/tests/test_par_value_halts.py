"""Par value change stops of trading are recorded beside the capital
reduction ones (Issue #1349).

A change of the par value (10 元 to 1 元 and the like) stops the old shares
for about a week, as a capital reduction does: the quote tables have no row
on those sessions, and the price falls by the exchange ratio on the
resumption.  TWSE ``TWTB8U`` and TPEx ``pvChgRslt`` list each stop by its
resumption day; collect and ``worker.cli trading-halts`` now store them in
``trading_halts`` with ``reason='par_value_change'`` and their own
``source``, so the stock page and coverage name the days and the research
tools can adjust for them (``test_reduction_adjust``).

``fixtures/par_value_halts`` holds the official answers #1346 fetched on
2026-12-07 (AC-1, unchanged bytes): 2019-01-01..2026-12-31 of both tables,
TWSE 2010..2018 and TPEx 2010-01-01..2019-09-08 (no row).
"""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

import test_trading_halts as th
import test_unmatched_backfill as harness
import worker.cli as cli
import worker.pipeline as pipeline
import worker.sources as sources
import worker.trading_halts as trading_halts
from app.api import _stock_trading_halt
from app.models import (
    CorporateAction,
    IngestionRun,
    Instrument,
    RawPayload,
    TradingHalt,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "par_value_halts"
FIRST, LAST = date(2019, 1, 1), date(2026, 12, 31)
PAR = "par_value_change"


def official(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


TWSE_ANSWER = official("twse_TWTB8U_2019_2026.json")
TPEX_ANSWER = official("tpex_pvChgRslt_all.json")

# #1346 AC-2 (7477472555): the 24 stops, (exchange, code, 停止買賣日, 恢復日).
STOPS_1346 = [
    ("TPEx", "6548", date(2019, 8, 29), date(2019, 9, 9)),
    ("TWSE", "8070", date(2020, 8, 6), date(2020, 8, 17)),
    ("TWSE", "6531", date(2021, 10, 7), date(2021, 10, 18)),
    ("TWSE", "6415", date(2022, 7, 6), date(2022, 7, 13)),
    ("TPEx", "6613", date(2022, 8, 18), date(2022, 8, 29)),
    ("TPEx", "6548", date(2022, 8, 25), date(2022, 9, 5)),
    ("TPEx", "5536", date(2022, 9, 7), date(2022, 9, 19)),
    ("TPEx", "3093", date(2022, 12, 1), date(2022, 12, 12)),
    ("TPEx", "6763", date(2024, 8, 29), date(2024, 9, 9)),
    ("TPEx", "8932", date(2024, 8, 29), date(2024, 9, 9)),
    ("TWSE", "8476", date(2024, 10, 31), date(2024, 11, 11)),
    ("TPEx", "5278", date(2024, 11, 28), date(2024, 12, 9)),
    ("TPEx", "5314", date(2025, 3, 20), date(2025, 3, 31)),
    ("TWSE", "4763", date(2025, 6, 19), date(2025, 6, 30)),
    ("TWSE", "6919", date(2025, 7, 14), date(2025, 7, 21)),
    ("TWSE", "2327", date(2025, 8, 14), date(2025, 8, 25)),
    ("TWSE", "8422", date(2025, 11, 6), date(2025, 11, 17)),
    ("TWSE", "7780", date(2026, 1, 9), date(2026, 1, 19)),
    ("TPEx", "8932", date(2026, 2, 25), date(2026, 3, 9)),
    ("TPEx", "8937", date(2026, 4, 1), date(2026, 4, 13)),
    ("TPEx", "3086", date(2026, 4, 9), date(2026, 4, 20)),
    ("TPEx", "5904", date(2026, 7, 30), date(2026, 8, 10)),
    ("TPEx", "4747", date(2026, 8, 20), date(2026, 8, 31)),
    ("TWSE", "6949", date(2026, 8, 27), date(2026, 9, 7)),
]


def twse_answer(start, end, *rows):
    """TWTB8U's answer for ``start``..``end`` with ``rows`` (its shape)."""

    return {
        **TWSE_ANSWER,
        "params": {
            **TWSE_ANSWER["params"],
            "startDate": start.strftime("%Y%m%d"),
            "endDate": end.strftime("%Y%m%d"),
        },
        "data": [list(row) for row in rows],
    }


def tpex_answer(start, end, *rows):
    (table,) = TPEX_ANSWER["tables"]
    return {
        **TPEX_ANSWER,
        "date": f"{start:%Y%m%d}~{end:%Y%m%d}",
        "tables": [{**table, "totalCount": len(rows), "data": [list(r) for r in rows]}],
    }


def official_row(answer_rows, code):
    (row,) = [row for row in answer_rows if row[1] == code]
    return row


TWSE_8070 = official_row(TWSE_ANSWER["data"], "8070")
TPEX_3093 = official_row(TPEX_ANSWER["tables"][0]["data"], "3093")


# ---- AC-1: the two parsers on the official answers ----


def test_twse_8070_stops_on_the_stated_day_with_no_last_trading_day():
    records, rejected, clashing = sources.parse_twse_par_value_payload(
        twse_answer(FIRST, LAST, TWSE_8070), start=FIRST, end=LAST, endpoint="q"
    )

    assert (rejected, clashing) == ([], [])
    (record,) = records
    assert (record.symbol, record.exchange) == ("8070", "TWSE")
    # 詳細資料 8070,20200806,20200817: the first stopped day, then the resumption.
    assert (record.halt_start, record.resume_date) == (
        date(2020, 8, 6),
        date(2020, 8, 17),
    )
    assert record.last_trade_date is None and record.last_trade_from_bars
    assert (record.reason, record.source, record.endpoint) == (
        "par_value_change",
        "twse_twtb8u",
        "q",
    )
    # TWTB8U gives no face values (TWTB7UDetail does, not collected).
    assert record.reason_detail == "變更面額"
    assert record.details == dict(zip(TWSE_ANSWER["fields"], TWSE_8070))
    assert record.details["停止買賣前收盤價格"] == "190.00"
    assert record.details["恢復買賣參考價"] == "19.00"


def test_tpex_3093_keeps_its_ratio_face_values_and_rounded_reference():
    records, rejected, clashing = sources.parse_tpex_par_value_payload(
        tpex_answer(FIRST, LAST, TPEX_3093), start=FIRST, end=LAST
    )

    assert (rejected, clashing) == ([], [])
    (record,) = records
    assert (record.symbol, record.exchange) == ("3093", "TPEx")
    assert (record.halt_start, record.resume_date) == (
        date(2022, 12, 1),
        date(2022, 12, 12),
    )
    assert record.last_trade_date is None and not record.last_trade_from_bars
    assert (record.reason, record.source) == ("par_value_change", "tpex_pvchgrslt")
    assert record.endpoint == sources.TPEX_PAR_VALUE_ENDPOINT
    assert record.reason_detail == "變更面額 10→2.5 元"
    details = record.details
    # The official row as published, the reference rounded to 27.38 (109.50 ÷ 4
    # is 27.375), and the values the 詳細資料 HTML gives.
    fields = TPEX_ANSWER["tables"][0]["fields"]
    assert {name: details[name] for name in fields} == dict(zip(fields, TPEX_3093))
    assert details["最後交易日之收盤價格"] == "109.50"
    assert details["恢復買賣開始參考價"] == "27.38"
    assert (
        details["change_ratio"],
        details["par_value_before"],
        details["par_value_after"],
    ) == (4.0, 10.0, 2.5)


def test_the_official_answers_give_the_24_stops_of_1346():
    twse, twse_rejected, _ = sources.parse_twse_par_value_payload(
        TWSE_ANSWER, start=FIRST, end=LAST
    )
    tpex, tpex_rejected, _ = sources.parse_tpex_par_value_payload(
        TPEX_ANSWER, start=FIRST, end=LAST
    )

    assert twse_rejected == [] and tpex_rejected == []
    found = sorted(
        ((r.exchange, r.symbol, r.halt_start, r.resume_date) for r in twse + tpex),
        key=lambda item: (item[3], item[0], item[1]),
    )
    assert found == sorted(STOPS_1346, key=lambda item: (item[3], item[0], item[1]))
    assert (len(twse), len(tpex)) == (10, 14)
    # Every TPEx row gives its face values; 6548's second change is 1 → 0.4.
    assert all(r.reason_detail.endswith(" 元") for r in tpex)
    assert {r.reason_detail for r in tpex if r.symbol == "6548"} == {
        "變更面額 10→1 元",
        "變更面額 1→0.4 元",
    }


def test_a_range_without_a_stop_is_empty():
    # OK and no row before the first stop (#1346 AC-1).
    assert sources.parse_twse_par_value_payload(
        official("twse_TWTB8U_2018.json"),
        start=date(2010, 1, 1),
        end=date(2018, 12, 31),
    ) == ([], [], [])
    assert sources.parse_tpex_par_value_payload(
        official("tpex_pvChgRslt_pre2019.json"),
        start=date(2010, 1, 1),
        end=date(2019, 9, 8),
    ) == ([], [], [])


def _without(row_fields, name):
    return [item for item in row_fields if item != name]


@pytest.mark.parametrize(
    "exchange, payload",
    [
        # stat other than OK.
        ("TWSE", {**twse_answer(FIRST, LAST, TWSE_8070), "stat": "很抱歉，沒有符合條件的資料!"}),
        ("TPEx", {**tpex_answer(FIRST, LAST, TPEX_3093), "stat": "error"}),
        # An empty table: no data list, no table.
        ("TWSE", {k: v for k, v in twse_answer(FIRST, LAST).items() if k != "data"}),
        ("TPEx", {**tpex_answer(FIRST, LAST), "tables": []}),
        # Other columns.
        ("TWSE", {**twse_answer(FIRST, LAST, TWSE_8070),
                  "fields": _without(TWSE_ANSWER["fields"], "恢復買賣參考價")}),
        ("TPEx", {**tpex_answer(FIRST, LAST, TPEX_3093),
                  "tables": [{**TPEX_ANSWER["tables"][0], "totalCount": 1,
                              "data": [TPEX_3093],
                              "fields": _without(TPEX_ANSWER["tables"][0]["fields"],
                                                 "恢復買賣開始參考價")}]}),
        # Another range than asked for.
        ("TWSE", twse_answer(FIRST, LAST - timedelta(days=1), TWSE_8070)),
        ("TPEx", tpex_answer(FIRST + timedelta(days=1), LAST, TPEX_3093)),
        # A truncated answer.
        ("TPEx", {**tpex_answer(FIRST, LAST, TPEX_3093),
                  "tables": [{**TPEX_ANSWER["tables"][0], "data": [TPEX_3093]}]}),
        # A resumption outside the range.
        ("TWSE", twse_answer(FIRST, date(2020, 8, 16), TWSE_8070)),
    ],
)  # fmt: skip
def test_an_answer_that_cannot_be_trusted_is_rejected_whole(exchange, payload):
    end = LAST
    if exchange == "TWSE" and payload.get("params", {}).get("endDate") == "20200816":
        end = date(2020, 8, 16)
    with pytest.raises(sources.OfficialDataError):
        sources.parse_reduction_payload(
            exchange, payload, start=FIRST, end=end, endpoint="q", reason=PAR
        )


def test_collect_warns_on_a_rejected_answer_and_writes_nothing_of_it():
    """The par value change table's failure is its own non-core warning; the
    capital reduction table of the same exchange is still read (and the other
    way round)."""

    day = date(2026, 11, 9)
    warnings: list[str] = []

    def fetch(endpoint, data_as_of):
        if endpoint.startswith(sources.TWSE_PAR_VALUE_ENDPOINT):
            payload = {"stat": "很抱歉，沒有符合條件的資料!"}
        else:
            start = day - timedelta(days=sources.TRADING_HALT_DAYS_BEFORE)
            end = day + timedelta(days=sources.TRADING_HALT_DAYS_AFTER)
            payload = th.twse_payload(start, end, th.TWSE_3714)
        return sources.capture_payload("twse", endpoint, payload, data_as_of)

    records, windows, payloads = sources.collect_reduction_window(
        fetch, "TWSE", day, warnings
    )

    assert warnings == [
        "TWSE trading halts (par value change) unavailable: OfficialDataError: "
        "TWSE par value change stat '很抱歉，沒有符合條件的資料!'"
    ]
    assert pipeline.NONCORE_WARNING_PATTERN.match(warnings[0])
    assert [w.source for w in windows] == ["twse_twtauu"]
    assert {r.source for r in records} == {"twse_twtauu"} and len(payloads) == 1


def test_a_historical_collect_before_2019_does_not_ask_the_par_value_tables():
    asked: list[str] = []

    def fetch(endpoint, data_as_of):
        asked.append(endpoint)
        raise sources.OfficialDataError("fixture")

    warnings: list[str] = []
    sources.collect_reduction_window(fetch, "TPEx", date(2019, 7, 1), warnings)

    # 2019-06-21..2019-08-30 ends before pvChgRslt's 2019-09-09.
    assert [url.split("?")[0] for url in asked] == [sources.TPEX_REDUCTION_ENDPOINT]
    assert len(warnings) == 1


def test_a_row_whose_own_dates_disagree_is_left_out_and_named():
    other_code = [*TWSE_8070[:-1], "8071,20200806,20200817"]
    late_stop = [*TWSE_8070[:-1], "8070,20200817,20200817"]
    html = TPEX_3093[-1].replace("111/12/01", "111/12/12")
    tpex_late = [*TPEX_3093[:-1], html]

    twse, twse_rejected, _ = sources.parse_twse_par_value_payload(
        twse_answer(FIRST, LAST, other_code, late_stop), start=FIRST, end=LAST
    )
    tpex, tpex_rejected, _ = sources.parse_tpex_par_value_payload(
        tpex_answer(FIRST, LAST, tpex_late), start=FIRST, end=LAST
    )

    assert twse == [] and tpex == []
    assert len(twse_rejected) == 2 and all("8070" in t for t in twse_rejected)
    (text,) = tpex_rejected
    assert "3093" in text and "停止買賣日期 2022-12-12" in text


# ---- AC-2: written by source, neither table's rebuild removes the other's ----

env = harness.env
DAY = date(2026, 11, 9)
# A par value change of 2330: stopped from 11/26, resuming 12/07, after its
# last session (the collect day's bar, 1,000.00).
TWSE_2330 = ["115/12/07", "2330", "台積電", "1,000.00", "500.00", "550.00", "450.00"]
TWSE_2330 += ["500.00", "2330,20261126,20261207"]
TWSE_OTHER = ["115/12/14", "9991", "他股", "100.00", "10.00", "11.00", "9.00"]
TWSE_OTHER += ["10.00", "9991,20261203,20261214"]


def _capture(exchange, reason, rows, day):
    start = day - timedelta(days=sources.TRADING_HALT_DAYS_BEFORE)
    end = day + timedelta(days=sources.TRADING_HALT_DAYS_AFTER)
    endpoint = sources.reduction_query(exchange, start, end, reason)
    if reason == PAR:
        build = twse_answer if exchange == "TWSE" else tpex_answer
    else:
        build = th.twse_payload if exchange == "TWSE" else th.tpex_payload
    captured = sources.capture_payload(
        exchange.lower(),
        endpoint,
        build(start, end, *rows),
        day.isoformat(),
        collected_at=datetime(day.year, day.month, day.day, 13, 30),
    )
    records, rejected, clashing = sources.parse_reduction_payload(
        exchange,
        captured.payload,
        start=start,
        end=end,
        endpoint=endpoint,
        payload_sha256=captured.sha256,
        reason=reason,
    )
    window = sources.TradingHaltWindow(
        exchange=exchange,
        source=sources.HALT_SOURCES[reason][exchange],
        endpoint=endpoint,
        start=start,
        end=end,
        payload_sha256=captured.sha256,
        rejected=tuple(rejected),
        clashing=tuple(clashing),
        reason=reason,
    )
    return captured, records, window


def _collect(reduction_rows, par_rows, *, day=DAY, quotes=None):
    quotes_payloads, bars = harness._session(
        day, quotes or [harness._twse_row("2330", "1000.00")], []
    )
    reduction = _capture("TWSE", "capital_reduction", reduction_rows, day)
    par = _capture("TWSE", PAR, par_rows, day)
    batch = sources.OfficialBatch(
        instruments=[harness.INDEX, harness.TSMC, th.FUCHI],
        bars=bars,
        chips=[],
        payloads=quotes_payloads + [reduction[0], par[0]],
        data_as_of=day.isoformat(),
        snapshot_feeds=False,
        trading_halts=reduction[1] + par[1],
        trading_halt_windows=[reduction[2], par[2]],
    )
    return pipeline.collect(day, months_back=0, adapter=harness.FakeAdapter(batch))


def _stored(db):
    return {
        (row.source, symbol): row
        for row, symbol in db.execute(
            select(TradingHalt, Instrument.symbol).join(
                Instrument, Instrument.id == TradingHalt.instrument_id
            )
        )
    }


def test_each_table_rebuilds_only_its_own_rows(env):
    first = _collect([th.TWSE_3714], [TWSE_2330])

    assert first["status"] == "success", first
    with env() as db:
        stored = _stored(db)
        run = db.get(IngestionRun, first["run_id"])
        raws = {raw.sha256: raw.id for raw in db.scalars(select(RawPayload))}
    assert set(stored) == {("twse_twtauu", "3714"), ("twse_twtb8u", "2330")}
    tsmc = stored[("twse_twtb8u", "2330")]
    assert (tsmc.reason, tsmc.reason_detail) == ("par_value_change", "變更面額")
    assert (tsmc.halt_start, tsmc.resume_date) == (
        date(2026, 11, 26),
        date(2026, 12, 7),
    )
    # The last trading day from the bars: the collect day closed at 1,000.00.
    assert tsmc.last_trade_date == DAY
    assert tsmc.details_json["last_trade_date_basis"] == "last_bar_before_halt"
    assert tsmc.endpoint.startswith(sources.TWSE_PAR_VALUE_ENDPOINT)
    assert tsmc.raw_payload_id in raws.values()
    meta = run.metadata_json["trading_halts"]
    assert meta["TWSE"]["inserted"] == 1
    assert meta["twse_twtb8u"]["inserted"] == 1
    assert meta["twse_twtb8u"]["last_trade_from_bars"] == 1

    # The next day the capital reduction table lists another stop only: its
    # rebuild removes 3714, not the par value change row.
    second = _collect([th.TWSE_1808], [TWSE_2330], day=date(2026, 11, 10))
    with env() as db:
        stored = _stored(db)
        meta = db.get(IngestionRun, second["run_id"]).metadata_json["trading_halts"]
    assert set(stored) == {("twse_twtb8u", "2330")}
    assert meta["TWSE"]["removed"] == 1 and meta["twse_twtb8u"]["removed"] == 0

    # And the other way round: the par value change table lists another stop.
    third = _collect([th.TWSE_3714], [TWSE_OTHER], day=date(2026, 11, 11))
    with env() as db:
        stored = _stored(db)
        meta = db.get(IngestionRun, third["run_id"]).metadata_json["trading_halts"]
    assert set(stored) == {("twse_twtauu", "3714")}
    assert meta["twse_twtb8u"]["removed"] == 1 and meta["TWSE"]["removed"] == 0
    assert meta["twse_twtb8u"]["outside_universe"] == 1


def test_a_bar_inside_a_par_value_stop_rejects_the_row(env):
    # TWTB8U states the first stopped day: a bar on it is the evidence, the
    # row is not moved past it as a TWTAUU row would be.
    inside = [*TWSE_2330[:-1], "2330,20261109,20261207"]
    result = _collect([], [inside])

    rejected = [w for w in result["noncore_warnings"] if "rejected" in w]
    assert rejected == [
        "TWSE trading halts (par value change) rejected: 2330 has a bar on "
        "2026-11-09 inside its stop 2026-11-09..2026-12-07"
    ]
    with env() as db:
        assert _stored(db) == {}


def test_the_cli_writes_both_tables_and_a_rerun_writes_nothing(env):
    start, end = date(2019, 1, 1), date(2026, 12, 31)
    calls = []

    def fetcher(url, **_kwargs):
        calls.append(url)
        if url.startswith(sources.TWSE_REDUCTION_ENDPOINT):
            return th.twse_payload(start, end, th.TWSE_3714)
        if url.startswith(sources.TPEX_REDUCTION_ENDPOINT):
            return th.tpex_payload(start, end)
        if url.startswith(sources.TWSE_PAR_VALUE_ENDPOINT):
            return TWSE_ANSWER
        return {**TPEX_ANSWER, "date": "20190909~20261231"}

    with env() as db:
        for code, exchange in (("3714", "TWSE"), ("8070", "TWSE"), ("3093", "TPEx")):
            db.add(
                Instrument(
                    market="TW",
                    exchange=exchange,
                    symbol=code,
                    name=code,
                    instrument_type="stock",
                    status="active",
                )
            )
        db.commit()

    result = trading_halts.run_trading_halts(start, end, fetcher=fetcher)

    assert calls == [
        sources.reduction_query("TWSE", start, end),
        sources.reduction_query("TPEx", start, end),
        sources.reduction_query("TWSE", start, end, PAR),
        sources.reduction_query("TPEx", date(2019, 9, 9), end, PAR),
    ]
    assert result["not_published_before"] == {"tpex_pvchgrslt": "2019-09-09"}
    assert result["reasons"] == ["capital_reduction", "par_value_change"]
    exchanges = result["exchanges"]
    assert exchanges["TWSE"]["inserted"] == 1
    assert exchanges["twse_twtb8u"]["inserted"] == 1
    assert exchanges["tpex_pvchgrslt"]["inserted"] == 1
    assert exchanges["twse_twtb8u"]["outside_universe"] == 9
    assert exchanges["tpex_pvchgrslt"]["outside_universe"] == 13
    # 8070 has no stored bar: written as stated, without a last trading day.
    assert result["status"] == "partial"
    assert result["warnings"] == [
        "TWSE trading halts (par value change) written 8070 resuming 2020-08-17 "
        "without a last trading day, no bar before 2020-08-06"
    ]
    with env() as db:
        stored = _stored(db)
    assert set(stored) == {
        ("twse_twtauu", "3714"),
        ("twse_twtb8u", "8070"),
        ("tpex_pvchgrslt", "3093"),
    }
    assert stored[("twse_twtb8u", "8070")].last_trade_date is None
    assert stored[("tpex_pvchgrslt", "3093")].halt_start == date(2022, 12, 1)

    again = trading_halts.run_trading_halts(start, end, fetcher=fetcher)
    assert again["records"] == 0
    assert {key: value["unchanged"] for key, value in again["exchanges"].items()} == {
        "TWSE": 1,
        "TPEx": 0,
        "twse_twtb8u": 1,
        "tpex_pvchgrslt": 1,
    }

    # --reason par_value_change: the two par value change tables only.
    calls.clear()
    only = trading_halts.run_trading_halts(start, end, fetcher=fetcher, reasons=[PAR])
    assert [url.split("?")[0] for url in calls] == [
        sources.TWSE_PAR_VALUE_ENDPOINT,
        sources.TPEX_PAR_VALUE_ENDPOINT,
    ]
    assert set(only["exchanges"]) == {"twse_twtb8u", "tpex_pvchgrslt"}
    assert only["records"] == 0
    with env() as db:
        assert ("twse_twtauu", "3714") in _stored(db)


# ---- AC-2: the stock page and coverage name the stop ----

db = th.db


def test_one_stock_resuming_the_same_day_in_both_tables_keeps_both_rows(env):
    # uq_trading_halt holds the source: a capital reduction stop and a par
    # value change stop of 3714 resuming 2026-11-16 are two rows, and each
    # table's rebuild leaves the other's.
    par_3714 = ["115/11/16", "3714", "富采", "100.00", "10.00", "11.00", "9.00"]
    par_3714 += ["10.00", "3714,20261105,20261116"]

    result = _collect([th.TWSE_3714], [par_3714])

    with env() as db:
        stored = _stored(db)
    assert {key for key in stored if key[1] == "3714"} == {
        ("twse_twtauu", "3714"),
        ("twse_twtb8u", "3714"),
    }
    assert {stored[key].resume_date for key in stored if key[1] == "3714"} == {
        date(2026, 11, 16)
    }
    assert stored[("twse_twtauu", "3714")].reason == "capital_reduction"
    assert stored[("twse_twtb8u", "3714")].reason == PAR
    # No bar of 3714: the par value change row is written without a last day.
    # The factor step writes the capital reduction only and warns (#1357).
    assert result["noncore_warnings"] == [
        "TWSE trading halts (par value change) written 3714 resuming 2026-11-16 "
        "without a last trading day, no bar before 2026-11-05",
        "capital reduction factors overlap: TWSE 3714 resumes 2026-11-16 from a "
        "capital reduction and a par value change (trading_halts 1, 2); only the "
        "capital reduction is written; the factors differ: 1.695767 and 0.100000",
    ]
    assert all(
        pipeline.NONCORE_WARNING_PATTERN.match(item)
        for item in result["noncore_warnings"]
    )
    with env() as db:
        assert db.scalars(select(CorporateAction.action_type)).all() == [
            "capital_reduction"
        ]

    # The capital reduction table lists another stop the next day: its row of
    # 3714 goes, the par value change row stays.
    _collect([th.TWSE_1808], [par_3714], day=date(2026, 11, 10))
    with env() as db:
        assert {key for key in _stored(db) if key[1] == "3714"} == {
            ("twse_twtb8u", "3714")
        }


@pytest.mark.parametrize("reasons", [None, [PAR]])
def test_the_cli_run_fails_only_when_every_table_asked_failed(env, reasons):
    def fetcher(url, **_kwargs):
        raise sources.OfficialDataError("fixture outage")

    start, end = date(2026, 11, 1), date(2026, 11, 30)
    result = trading_halts.run_trading_halts(
        start, end, fetcher=fetcher, reasons=reasons
    )

    asked = (
        {"TWSE", "TPEx", "twse_twtb8u", "tpex_pvchgrslt"}
        if reasons is None
        else {"twse_twtb8u", "tpex_pvchgrslt"}
    )
    assert result["status"] == "failed"
    assert set(result["exchanges"]) == asked
    assert all("failed" in outcome for outcome in result["exchanges"].values())
    assert len(result["warnings"]) == len(asked)


def test_the_cli_run_is_partial_when_one_table_answers(env):
    start, end = date(2026, 11, 1), date(2026, 11, 30)

    def fetcher(url, **_kwargs):
        if url.startswith(sources.TWSE_PAR_VALUE_ENDPOINT):
            return twse_answer(start, end)
        raise sources.OfficialDataError("fixture outage")

    result = trading_halts.run_trading_halts(start, end, fetcher=fetcher)

    assert result["status"] == "partial"
    assert "failed" not in result["exchanges"]["twse_twtb8u"]
    assert len(result["warnings"]) == 3


@pytest.mark.parametrize(
    "argv, reasons",
    [
        ([], None),
        (["--reason", "par_value_change"], [PAR]),
        (
            ["--reason", "capital_reduction", "--reason", "par_value_change"],
            ["capital_reduction", PAR],
        ),
    ],
)
def test_the_reason_flag_reaches_the_run(monkeypatch, capsys, argv, reasons):
    seen = {}

    def fake(start, end, **kwargs):
        seen.update(start=start, end=end, **kwargs)
        return {"status": "success"}

    monkeypatch.setattr(cli, "run_trading_halts", fake)
    monkeypatch.setattr(
        sys,
        "argv",
        ["worker.cli", "trading-halts", "--start", "2019-01-01", "--end",
         "2026-12-07", *argv],
    )  # fmt: skip
    cli.main()

    assert seen == {
        "start": date(2019, 1, 1),
        "end": date(2026, 12, 7),
        "reasons": reasons,
    }


def test_an_unknown_reason_flag_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(cli, "run_trading_halts", lambda *a, **k: pytest.fail("ran"))
    monkeypatch.setattr(
        sys,
        "argv",
        ["worker.cli", "trading-halts", "--start", "2019-01-01", "--reason", "merger"],
    )
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "invalid choice: 'merger'" in capsys.readouterr().err


def _par_halt(db, instrument, start, resume):
    raw = RawPayload(
        source="twse",
        endpoint=sources.TWSE_PAR_VALUE_ENDPOINT,
        payload_path="fixture-par-value.json",
        sha256="1" * 64,
        data_as_of=start.isoformat(),
        collected_at=datetime(2026, 11, 4, 13, 30),
    )
    db.add(raw)
    db.flush()
    db.add(
        TradingHalt(
            instrument_id=instrument.id,
            exchange=instrument.exchange,
            halt_start=start,
            resume_date=resume,
            last_trade_date=None,
            reason=PAR,
            reason_detail="變更面額",
            source="twse_twtb8u",
            endpoint=sources.TWSE_PAR_VALUE_ENDPOINT,
            data_as_of=start.isoformat(),
            collected_at=raw.collected_at,
            raw_payload_id=raw.id,
            details_json={},
        )
    )


def test_the_stock_page_and_coverage_name_a_par_value_change(db):
    th._market(db, th.SESSIONS + th.AFTER)
    stock = th._instrument(db, "6949")
    stopped = th.STOPPED
    th._bars(db, stock, [day for day in th.SESSIONS if day not in stopped])
    _par_halt(db, stock, date(2026, 11, 5), date(2026, 11, 16))

    summary = th._summary(db, stock, th.SESSIONS[-1])

    coverage = summary["coverage"]
    assert th._bar_reasons(coverage) == ["capital_reduction_halt"]
    assert coverage["halted_dates_to_60"] == [day.isoformat() for day in stopped]
    # Not 「官方行情表未列此股」 any more.
    assert coverage["quote_not_listed_dates_to_60"] == []
    label = "近 60 個交易日有 3 天變更面額換發新股停止買賣（2026/11/05 起，2026/11/16 恢復）"
    assert summary["gap_reasons"][0] == {
        "code": "capital_reduction_halt",
        "label": label,
    }
    halt = _stock_trading_halt(db, stock, date(2026, 11, 9))
    assert (halt["reason"], halt["reason_label"]) == (PAR, "變更面額換發新股")
    assert halt["reason_detail"] == "變更面額"
    assert (halt["halt_start"], halt["resume_date"]) == ("2026-11-05", "2026-11-16")
