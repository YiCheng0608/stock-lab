"""The par value change stops as price factors of the product (Issue #1357).

``worker.reduction_factors`` also writes each ``trading_halts`` row with
``reason='par_value_change'`` (#1349) and readable official prices as a
``corporate_actions`` row of its own ``action_type`` (``par_value_change``,
never ``capital_reduction``), dated the resumption, ``price_factor`` = the
reference ÷ the close before.  Worked by hand on the two stops of #1346 AC-2
(comment 7477472555), read from the official answers of
``fixtures/par_value_halts`` by the #1349 parsers:

- 8070 長華 (TWSE TWTB8U): 190.00 → 19.00, resumed 2020-08-17, f = 0.1; the
  table names no exchange ratio, so the EPS factor is the price factor;
- 3093 港建 (TPEx pvChgRslt, its reference named 恢復買賣開始參考價): 109.50 →
  27.38 (109.50 ÷ 4 = 27.375, rounded), resumed 2022-12-12, f = 0.250046;
  the 詳細資料 gives the ratio 4, so the EPS factor is 1 ÷ 4.

AC-1 is the step (both rows, the capital reduction rows unchanged, a rerun
writing nothing, the research database refused).  AC-2 is the price paths
over 8070's stop (190.00 flat before, 19.00～19.60 after: without the factor
every window over it falls 90%) and X4 (a par value change is IAS 33 第 64
段 whatever its ``reason_detail``).  ``data_check`` and the research tools
are in ``test_data_check`` and ``test_reduction_adjust``.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import worker.pipeline as pipeline
import worker.reduction_factors as rf
import worker.sources as sources
from app import ai_list, theme_clusters, x4_list
from app.indicators import compute_indicators
from app.models import (
    Base,
    CorporateAction,
    FundamentalSnapshot,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    TradingHalt,
)
from worker import premarket_input
from worker.indicator_batch import load_indicator_bars

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "par_value_halts"
FIRST, LAST = date(2019, 1, 1), date(2026, 12, 31)


def _official(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _records():
    """8070 and 3093 as the #1349 parsers read them from the official answers."""

    twse, tpex = (
        _official("twse_TWTB8U_2019_2026.json"),
        _official("tpex_pvChgRslt_all.json"),
    )
    twse["data"] = [row for row in twse["data"] if row[1] == "8070"]
    table = tpex["tables"][0]
    tpex["tables"] = [
        {
            **table,
            "data": [row for row in table["data"] if row[1] == "3093"],
            "totalCount": 1,
        }
    ]
    (twse_record,), _, _ = sources.parse_twse_par_value_payload(
        twse, start=FIRST, end=LAST
    )
    (tpex_record,), _, _ = sources.parse_tpex_par_value_payload(
        tpex, start=FIRST, end=LAST
    )
    return {"8070": twse_record, "3093": tpex_record}


RECORDS = _records()
RESUME_8070, HALT_8070 = date(2020, 8, 17), date(2020, 8, 6)
RESUME_3093 = date(2022, 12, 12)
F_8070 = 19.00 / 190.00
F_3093 = 27.38 / 109.50

# The capital reduction row of test_reduction_factors (1808 退還股款).
TWSE_1808 = {
    "恢復買賣日期": "115/11/23",
    "股票代號": "1808",
    "停止買賣前收盤價格": "31.00",
    "恢復買賣參考價": "36.25",
    "減資原因": "退還股款",
}


def weekdays_between(first: date, last: date) -> list[date]:
    out, day = [], first
    while day <= last:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _raw(db: Session) -> RawPayload:
    raw = RawPayload(source="twse", endpoint="TWTB8U", data_as_of="2026-12-08")
    db.add(raw)
    db.flush()
    return raw


def _instrument(db: Session, exchange: str, symbol: str) -> Instrument:
    row = Instrument(
        exchange=exchange, symbol=symbol, name=symbol, instrument_type="stock"
    )
    db.add(row)
    db.flush()
    return row


def _par_halt(db, instrument, record, raw) -> TradingHalt:
    """The ``trading_halts`` row ``worker.trading_halts`` stores for a record."""

    row = TradingHalt(
        instrument_id=instrument.id,
        exchange=record.exchange,
        halt_start=record.halt_start,
        resume_date=record.resume_date,
        last_trade_date=None,
        reason=record.reason,
        reason_detail=record.reason_detail,
        source=record.source,
        endpoint=record.endpoint,
        data_as_of="2026-12-08",
        collected_at=datetime(2026, 12, 8, 21, 30),
        raw_payload_id=raw.id,
        details_json=record.details,
    )
    db.add(row)
    db.flush()
    return row


def _reduction_halt(db, instrument, raw) -> TradingHalt:
    row = TradingHalt(
        instrument_id=instrument.id,
        exchange="TWSE",
        halt_start=date(2026, 11, 12),
        resume_date=date(2026, 11, 23),
        last_trade_date=None,
        reason="capital_reduction",
        reason_detail="退還股款",
        source="twse_twtauu",
        endpoint="reduction",
        data_as_of="2026-11-20",
        collected_at=datetime(2026, 11, 20, 10),
        raw_payload_id=raw.id,
        details_json=TWSE_1808,
    )
    db.add(row)
    db.flush()
    return row


def _bar(db, instrument, day, close, *, high=None, volume=2_000_000):
    db.add(
        MarketBar(
            instrument_id=instrument.id,
            trading_date=day,
            open=close,
            high=high if high is not None else close,
            low=close,
            close=close,
            adj_close=close,
            volume=volume,
            turnover=close * volume,
            source="twse",
        )
    )


@pytest.fixture
def stops(db):
    """8070 and 3093 with their par value change stops, 1808 with its capital
    reduction stop (no bars)."""

    raw = _raw(db)
    stocks = {
        "8070": _instrument(db, "TWSE", "8070"),
        "3093": _instrument(db, "TPEx", "3093"),
        "1808": _instrument(db, "TWSE", "1808"),
    }
    halts = {
        "8070": _par_halt(db, stocks["8070"], RECORDS["8070"], raw),
        "3093": _par_halt(db, stocks["3093"], RECORDS["3093"], raw),
        "1808": _reduction_halt(db, stocks["1808"], raw),
    }
    db.commit()
    return stocks, halts


def _rows(db) -> dict[str, CorporateAction]:
    return {
        instrument.symbol: action
        for action, instrument in db.execute(
            select(CorporateAction, Instrument).join(
                Instrument, Instrument.id == CorporateAction.instrument_id
            )
        )
    }


# --- AC-1: the step ---------------------------------------------------------


def test_8070_and_3093_each_get_a_par_value_change_row(db, stops):
    stocks, halts = stops
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    assert result["status"] == "success"
    assert (result["inserted"], result["updated"], result["removed"]) == (3, 0, 0)
    assert result["rows_by_action_type"] == {
        "capital_reduction": 1,
        "par_value_change": 2,
    }
    rows = _rows(db)
    twse, tpex = rows["8070"], rows["3093"]
    assert twse.action_type == tpex.action_type == "par_value_change"
    assert rf.PAR_VALUE_ACTION_TYPE == "par_value_change" != rf.ACTION_TYPE
    assert (twse.action_date, tpex.action_date) == (RESUME_8070, RESUME_3093)
    # #1346 AC-2: 19.00 ÷ 190.00 and 27.38 ÷ 109.50 (the reference as published).
    assert round(twse.details_json["price_factor"], 6) == 0.1
    assert round(tpex.details_json["price_factor"], 6) == 0.250046
    assert tpex.details_json["price_factor"] == pytest.approx(F_3093, abs=1e-15)
    assert twse.details_json["close_before_halt"] == 190.0
    assert twse.reference_price == twse.details_json["reference_price"] == 19.0
    assert tpex.details_json["close_before_halt"] == 109.5
    assert tpex.reference_price == 27.38
    # The EPS factor: 1 ÷ the ratio TPEx gives (4), else the price factor.
    assert tpex.details_json["eps_factor"] == 0.25
    assert tpex.details_json["eps_factor_basis"] == "change_ratio"
    assert twse.details_json["eps_factor"] == pytest.approx(F_8070)
    assert twse.details_json["eps_factor_basis"] == "price_factor"
    for symbol, row in (("8070", twse), ("3093", tpex)):
        assert row.details_json["version"] == "par_value_change_factors_v1"
        assert row.details_json["trading_halt_id"] == halts[symbol].id
        assert row.details_json["halt_start"] == halts[symbol].halt_start.isoformat()
        assert row.details_json["trading_halt_source"] == halts[symbol].source
        assert row.source == "derived:trading_halts"
        assert row.raw_payload_id == halts[symbol].raw_payload_id
        assert row.cash_dividend is None and row.split_ratio is None
    assert tpex.details_json["reason_detail"] == "變更面額 10→2.5 元"
    # The explicit factor is what every path reads (step 1 of 還原因子).
    assert pipeline._corporate_action_factor([twse])[0] == pytest.approx(F_8070)
    run = db.get(IngestionRun, result["run_id"])
    assert run.run_type == "capital_reduction_factors"
    assert run.metadata_json["affected"] == {
        str(stocks["8070"].id): "2020-08-17",
        str(stocks["3093"].id): "2022-12-12",
        str(stocks["1808"].id): "2026-11-23",
    }


def test_the_capital_reduction_row_is_unchanged(db, stops):
    """1808's row is the one #1347 writes; written before the par value
    stops are read, it is left alone."""

    stocks, halts = stops
    par = db.query(TradingHalt).filter(TradingHalt.reason == "par_value_change").all()
    for row in par:
        row.reason = "something_else"
    db.commit()
    first = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()
    assert first["inserted"] == 1
    before = _rows(db)["1808"]
    snapshot = (before.id, dict(before.details_json), before.collected_at)
    assert before.action_type == "capital_reduction"
    assert before.details_json["version"] == "capital_reduction_factors_v1"
    assert before.details_json["price_factor"] == pytest.approx(36.25 / 31.0)
    assert before.details_json["eps_factor_basis"] == "price_factor"
    for row in par:
        row.reason = "par_value_change"
    db.commit()
    second = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()
    assert (second["inserted"], second["updated"], second["unchanged"]) == (2, 0, 1)
    after = _rows(db)["1808"]
    assert (after.id, after.details_json, after.collected_at) == snapshot


def test_a_rerun_writes_nothing(db, stops):
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()
    runs = db.query(IngestionRun).count()
    again = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    assert (again["inserted"], again["updated"], again["removed"]) == (0, 0, 0)
    assert again["unchanged"] == 3
    assert "run_id" not in again
    assert db.query(IngestionRun).count() == runs


def test_a_removed_or_unreadable_par_value_stop_removes_only_its_row(db, stops):
    stocks, halts = stops
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()
    halts["3093"].details_json = {
        **halts["3093"].details_json,
        "恢復買賣開始參考價": "-",
    }
    db.delete(halts["8070"])
    db.commit()
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()
    assert (result["removed"], result["unchanged"]) == (2, 1)
    assert set(_rows(db)) == {"1808"}
    (missing,) = result["resumed_without_reference"]
    assert (missing["symbol"], missing["reason"]) == ("3093", "par_value_change")
    # Out of the collect's window (2022), no warning; inside it, named.
    assert rf.resumed_warnings(result, date(2026, 12, 8)) == []
    (warning,) = rf.resumed_warnings(result, date(2022, 12, 15))
    assert warning.startswith("capital reduction factors missing: TPEx 3093")
    assert "par value change" in warning


def test_the_capital_reduction_names_are_not_read_for_a_par_value_change(db):
    """pvChgRslt calls its reference 恢復買賣開始參考價; a TPEx par value row
    with revivt's 減資恢復買賣開始日參考價格 only is not readable."""

    raw = _raw(db)
    stock = _instrument(db, "TPEx", "3093")
    record = RECORDS["3093"]
    halt = _par_halt(db, stock, record, raw)
    details = dict(record.details)
    details["減資恢復買賣開始日參考價格"] = details.pop("恢復買賣開始參考價")
    halt.details_json = details
    db.commit()
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    assert result["rows"] == 0 and _rows(db) == {}
    assert rf.official_prices("par_value_change", "TPEx", record.details) == (
        109.5,
        27.38,
    )
    assert rf.official_prices("capital_reduction", "TPEx", record.details) == (
        109.5,
        None,
    )


def test_the_research_database_is_refused(tmp_path):
    path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    (tmp_path / "research-db.json").write_text(
        json.dumps({"purpose": "research_history"}), encoding="utf-8"
    )
    with Session(engine) as session:
        raw = _raw(session)
        _par_halt(session, _instrument(session, "TWSE", "8070"), RECORDS["8070"], raw)
        session.commit()
        result = rf.sync_reduction_factors(session, as_of=date(2026, 12, 8))
        assert result["status"] == "refused"
        assert "research database" in result["reason"]
        assert session.query(CorporateAction).count() == 0
    engine.dispose()


# --- AC-2: the price paths over 8070's stop ----------------------------------

BEFORE_8070 = weekdays_between(date(2019, 9, 2), date(2020, 8, 5))
AFTER_8070 = weekdays_between(RESUME_8070, date(2020, 8, 28))
AFTER_CLOSES = [19.00, 19.20, 19.40, 19.30, 19.50, 19.60, 19.40, 19.50, 19.55, 19.60]
# One high before the stop, 230.00, is 23.00 on the new basis: above every
# high since (≤ 19.80), so the 240-bar high is it, not a fake one after.
HIGH_DAY = BEFORE_8070[-30]


@pytest.fixture
def stock_8070(db):
    raw = _raw(db)
    stock = _instrument(db, "TWSE", "8070")
    for day in BEFORE_8070:
        _bar(db, stock, day, 190.0, high=230.0 if day == HIGH_DAY else 190.0)
    for day, close in zip(AFTER_8070, AFTER_CLOSES):
        _bar(db, stock, day, close, high=close + 0.2)
    _par_halt(db, stock, RECORDS["8070"], raw)
    db.commit()
    return stock


def _factor_on(db):
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 8))
    db.commit()


def test_the_indicators_ma20_has_no_drop_on_the_resumption(db, stock_8070):
    def ma20_on(day):
        bars = load_indicator_bars(db, stock_8070.id, day)
        return compute_indicators(bars)[-1].values["ma20"]

    # Before #1357: 19 bars of 190.00 and 19.00, a fake rise far over the close.
    assert ma20_on(RESUME_8070) == pytest.approx((19 * 190.0 + 19.0) / 20)
    _factor_on(db)
    assert ma20_on(RESUME_8070) == pytest.approx(19.0)
    assert ma20_on(BEFORE_8070[-1]) == pytest.approx(190.0)


def test_the_llm_prices_have_no_drop_and_the_240_bar_high_is_restored(db, stock_8070):
    day = AFTER_8070[4]  # 08-21: close 19.50; 5 bars back 190.00 (08-05)

    def price():
        return premarket_input.price_of(db, stock_8070.id, day)

    old = price()
    assert old["ret_5d"] == round(19.50 / 190.0 - 1, 4)
    # Without the factor the 240-bar high is the raw 230.00.
    assert old["high_240_gap"] == round(19.50 / 230.0 - 1, 4) == -0.9152
    _factor_on(db)
    new = price()
    assert new["basis"] == "list_date_raw"
    assert new["ret_5d"] == round(19.50 / 19.0 - 1, 4)
    assert new["ret_20d"] == round(19.50 / 19.0 - 1, 4)
    # 230.00 × 0.1 = 23.00, above the 19.70 since: the gap is to it.
    assert new["high_240_gap"] == round(19.50 / 23.0 - 1, 4) == -0.1522
    assert new["high_240_gap"] != old["high_240_gap"]


def test_the_theme_clusters_20_day_return_has_no_drop(db, stock_8070):
    sessions = weekdays_between(date(2020, 7, 13), AFTER_8070[-1])
    before = {
        item.instrument_id: item for item in theme_clusters.load_series(db, sessions)
    }[stock_8070.id].prices
    _factor_on(db)
    after = {
        item.instrument_id: item for item in theme_clusters.load_series(db, sessions)
    }[stock_8070.id].prices
    last = sessions.index(BEFORE_8070[-1])
    assert before[last] == 190.0 and after[last] == pytest.approx(19.0)
    assert before[-1] / before[-21] - 1 == pytest.approx(19.60 / 190.0 - 1)
    assert after[-1] / after[-21] - 1 == pytest.approx(19.60 / 19.0 - 1)


def test_tracking_and_intraday_see_the_par_value_change(db, stock_8070):
    start = BEFORE_8070[-3]
    _factor_on(db)
    _bars, tracked = pipeline._tracking_inputs(db, stock_8070.id, start)
    resumed = next(bar for bar in tracked if bar.trading_date == RESUME_8070)
    assert resumed.factor == pytest.approx(F_8070) and resumed.action_applied
    # A pick listed before the stop is only noticed on the resumption morning.
    assert ai_list.corporate_action_after(
        db, stock_8070.id, BEFORE_8070[-1], RESUME_8070
    )
    assert not ai_list.corporate_action_after(
        db, stock_8070.id, RESUME_8070, AFTER_8070[-1]
    )


# --- AC-2: X4 (IAS 33 第 64 段) -------------------------------------------------


def _quarters(db, stock, q2_announced: date, q3_announced: date) -> None:
    for end, announced, eps in (
        (date(2020, 3, 31), date(2020, 5, 10), 2.0),
        (date(2020, 6, 30), q2_announced, 5.0),
        (date(2020, 9, 30), q3_announced, 9.0),
    ):
        db.add(
            FundamentalSnapshot(
                instrument_id=stock.id,
                period_end=end,
                fiscal_period="quarter",
                announcement_date=announced,
                eps=eps,
                source="test",
            )
        )
    db.commit()


def _member(db, stock, day):
    return {m.instrument_id: m for m in x4_list.universe(db, day)}[stock.id]


def test_x4_a_report_announced_before_the_stop_is_put_on_the_new_shares(db, stock_8070):
    """Q2 (06-30, cumulative 5.00) announced 08-05, before the stop (08-06):
    on the old shares, × 0.1; Q1 too.  T 08-28, close 19.60."""

    _quarters(db, stock_8070, date(2020, 8, 5), date(2020, 11, 10))
    day = AFTER_8070[-1]
    old = _member(db, stock_8070, day)
    assert old.eps_factors == (1.0, None)
    assert old.eps_yield_raw == pytest.approx((5.0 - 2.0) * 4 / 19.60)
    _factor_on(db)
    new = _member(db, stock_8070, day)
    assert new.eps_factors == pytest.approx((F_8070, F_8070))
    assert new.eps_yield_raw == pytest.approx((5.0 - 2.0) * F_8070 * 4 / 19.60)


def test_x4_a_report_announced_after_the_stop_is_on_the_new_shares_already(
    db, stock_8070
):
    """IAS 33 第 64 段 (a split after the period end, before the report is
    issued): Q2 announced 08-26, after the stop, already states the new
    shares (factor 1); Q1, announced before, is × 0.1.  The ``reason_detail``
    is 變更面額, no 彌補虧損: the action type alone makes it retrospective."""

    _quarters(db, stock_8070, date(2020, 8, 26), date(2020, 11, 10))
    _factor_on(db)
    assert _rows(db)["8070"].details_json["reason_detail"] == "變更面額"
    new = _member(db, stock_8070, AFTER_8070[-1])
    assert new.eps_factors == pytest.approx((1.0, F_8070))
    assert new.eps_yield_raw == pytest.approx((5.0 - 2.0 * F_8070) * 4 / 19.60)
    (action,) = x4_list._share_actions(db, [stock_8070.id], AFTER_8070[-1])[
        stock_8070.id
    ]
    assert action.retrospective and action.halt_start == HALT_8070


# --- a capital reduction and a par value change of the same resumption ------


def _same_day_reduction(db, stock, reference: str) -> TradingHalt:
    """A TWTAUU row of 8070 resuming with its par value change (2020-08-17)."""

    halt = _reduction_halt(db, stock, _raw(db))
    halt.halt_start, halt.resume_date = HALT_8070, RESUME_8070
    halt.reason_detail = "彌補虧損"
    halt.details_json = {
        "恢復買賣日期": "109/08/17",
        "股票代號": "8070",
        "停止買賣前收盤價格": "190.00",
        "恢復買賣參考價": reference,
        "減資原因": "彌補虧損",
    }
    db.commit()
    return halt


def test_a_reduction_and_a_par_value_change_of_one_resumption_are_one_row(
    db, stock_8070
):
    """Both tables publish the same reference: each factor is the combined
    one, so two rows would put the bars before the stop at × 0.1² (#1358
    review 必修 1).  Only the capital reduction row is written."""

    reduction = _same_day_reduction(db, stock_8070, "19.00")
    result = rf.sync_reduction_factors(db, as_of=date(2020, 8, 20))
    db.commit()
    rows = db.scalars(
        select(CorporateAction).where(CorporateAction.instrument_id == stock_8070.id)
    ).all()
    assert [row.action_type for row in rows] == ["capital_reduction"]
    assert rows[0].details_json["trading_halt_id"] == reduction.id
    assert result["rows_by_action_type"] == {
        "capital_reduction": 1,
        "par_value_change": 0,
    }
    assert result["stops"] == 2
    (overlap,) = result["overlapping_stops"]
    assert overlap["symbol"] == "8070" and overlap["resume_date"] == "2020-08-17"
    assert overlap["capital_reduction_factor"] == pytest.approx(F_8070)
    assert overlap["par_value_change_factor"] == pytest.approx(F_8070)
    (warning,) = rf.resumed_warnings(result, date(2020, 8, 20))
    assert warning.startswith("capital reduction factors overlap: TWSE 8070")
    assert "differ" not in warning
    # Out of the collect's window it is listed, not warned again.
    assert rf.resumed_warnings(result, date(2026, 12, 8)) == []
    # The price is put on the new basis once: MA20 on the resumption is 19.00.
    bars = load_indicator_bars(db, stock_8070.id, RESUME_8070)
    assert compute_indicators(bars)[-1].values["ma20"] == pytest.approx(19.0)
    assert pipeline._corporate_action_factor(rows)[0] == pytest.approx(F_8070)
    again = rf.sync_reduction_factors(db, as_of=date(2020, 8, 20))
    assert (again["inserted"], again["updated"], again["removed"]) == (0, 0, 0)


def test_an_overlap_with_other_factors_names_them(db, stock_8070):
    _same_day_reduction(db, stock_8070, "20.00")
    result = rf.sync_reduction_factors(db, as_of=date(2020, 8, 20))
    (warning,) = rf.resumed_warnings(result, date(2020, 8, 20))
    assert warning.endswith("the factors differ: 0.105263 and 0.100000")


def test_an_overlap_keeps_the_reduction_before_its_prices_come(db, stock_8070):
    """The reduction's reference not published yet (``-``): no row at all,
    not the par value change one, until it is."""

    _same_day_reduction(db, stock_8070, "-")
    result = rf.sync_reduction_factors(db, as_of=date(2020, 8, 20))
    assert result["rows"] == 0
    (overlap,) = result["overlapping_stops"]
    assert overlap["capital_reduction_factor"] is None
    assert overlap["par_value_change_factor"] == pytest.approx(F_8070)
    assert len(result["resumed_without_reference"]) == 1


@pytest.mark.parametrize(
    ("ratio", "eps", "basis"),
    [
        (4.0, 0.25, "change_ratio"),
        (0.5, 2.0, "change_ratio"),  # a reverse split: 2 old shares to 1
        (None, F_3093, "price_factor"),
        (0, F_3093, "price_factor"),
        (-4.0, F_3093, "price_factor"),
        (True, F_3093, "price_factor"),
        (float("inf"), F_3093, "price_factor"),
        (float("nan"), F_3093, "price_factor"),
        ("4", F_3093, "price_factor"),
    ],
)
def test_the_eps_factor_of_a_tpex_ratio(db, ratio, eps, basis):
    raw = _raw(db)
    halt = _par_halt(db, _instrument(db, "TPEx", "3093"), RECORDS["3093"], raw)
    halt.details_json = {**RECORDS["3093"].details, "change_ratio": ratio}
    details = rf.planned_details(db, halt)
    assert details["eps_factor"] == pytest.approx(eps)
    assert details["eps_factor_basis"] == basis
