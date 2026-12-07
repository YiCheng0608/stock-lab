"""The capital reduction stops as price factors of the product (Issue #1347).

``worker.reduction_factors`` writes each ``trading_halts`` row with readable
official prices as a ``corporate_actions`` row (``capital_reduction``, dated
the resumption, ``price_factor`` = the reference ÷ the close before), so every
price path restores it as an ex-rights day.  Worked by hand on the two cases
of #1344 AC-2 (comment 7474481054):

- 1808 潤隆 (TWSE, 退還股款): last traded 2026-11-11 at 31.00, resumed
  2026-11-23 at the reference 36.25, f = 36.25 / 31.00 = 1.169355;
- 5355 佳總 (TPEx, 彌補虧損): 6.79 → 14.55 on 2026-11-09, f = 2.142857;
- 6108 競國: published before its prices (``-``), no factor until they come;
- 4207 環泰 (TPEx, 現金減資, 2026-11-09): 19.25 → 19.74 with 950 new shares a
  thousand, so its EPS factor is 1000 / 950, not the price factor.

AC-1 is the step (written rows, the missing reference, a rerun writing
nothing, the research database refused, the same factor as the research
tools' ``capital_reduction``).  AC-2 is one test per price path: the bars of
1808 are 31.00 flat before the stop and 34.85～36.25 after it, so without the
factor every window over the stop jumps +12～17%.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

import worker.pipeline as pipeline
import worker.reduction_factors as rf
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
from app.tracking import TRACKING_RULES, TrackLevels, track_path
from app.trading_halts import reduction_factor, reduction_prices
from worker import corporate_action_sync, premarket_input
from worker.indicator_batch import load_indicator_bars

ROOT = Path(__file__).resolve().parents[2]


def _research(name: str):
    """A tools/research module, the one already loaded when there is one."""

    if name in sys.modules:
        return sys.modules[name]
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


F_1808 = 36.25 / 31.00
F_5355 = 14.55 / 6.79

TWSE_1808 = {
    "恢復買賣日期": "115/11/23",
    "股票代號": "1808",
    "名稱": "潤隆",
    "停止買賣前收盤價格": "31.00",
    "恢復買賣參考價": "36.25",
    "減資原因": "退還股款",
    "詳細資料": "1808  ,20261111",
}
TPEX_5355 = {
    "恢復買賣日期": "1151109",
    "股票代號": "5355",
    "名稱": "佳總",
    "最後交易日之收盤價格": "6.79",
    "減資恢復買賣開始日參考價格": "14.55",
    "減資原因": "彌補虧損",
}
TWSE_6108 = {
    "恢復買賣日期": "115/12/18",
    "股票代號": "6108",
    "名稱": "競國",
    "停止買賣前收盤價格": "-",
    "恢復買賣參考價": "-",
    "減資原因": "退還股款",
    "詳細資料": "6108  ,20261204",
}
# The production row of 4207 (#1344 cols.out): its 詳細資料 gives the shares.
TPEX_4207 = {
    "恢復買賣日期": "1151109",
    "股票代號": "4207",
    "名稱": "環泰",
    "最後交易日之收盤價格": "19.25",
    "減資恢復買賣開始日參考價格": "19.74",
    "減資原因": "現金減資",
    "詳細資料": "<table><tr><th>股票代號/股票名稱:</th><td>4207&nbsp/&nbsp環泰</td></tr>"
    "<tr><th>停止買賣日期:</th><td>115/10/29</td></tr>"
    "<tr><th>恢復買賣日期:</th><td>115/11/09</td></tr>"
    "<tr><th>每壹仟股換發新股票:</th><td>950.00000000&nbsp股</td></tr>"
    "<tr><th>每股退還股款:</th><td>0.50000000&nbsp元/股</td></tr>"
    "<tr><th>現金增資總股數:</th><td>NA</td></tr></table>",
}

RESUME_1808 = date(2026, 11, 23)
LAST_1808 = date(2026, 11, 11)


def weekdays_between(first: date, last: date) -> list[date]:
    out, day = [], first
    while day <= last:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


# 1808's bars: 31.00 flat to the last trading day, none while stopped, then
# these closes from the resumption (#1344 ex1: 34.85 on 11-23).
BEFORE_1808 = weekdays_between(date(2026, 9, 1), LAST_1808)
AFTER_1808 = weekdays_between(RESUME_1808, date(2026, 12, 4))
AFTER_CLOSES = [34.85, 35.20, 35.50, 36.00, 36.25, 36.10, 35.90, 36.00, 36.20, 36.25]


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _raw(db: Session) -> RawPayload:
    raw = RawPayload(source="twse", endpoint="TWTAUU", data_as_of="2026-11-20")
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


def _halt(db, instrument, details, start, resume, raw, *, source=None) -> TradingHalt:
    row = TradingHalt(
        instrument_id=instrument.id,
        exchange=instrument.exchange,
        halt_start=start,
        resume_date=resume,
        last_trade_date=None,
        reason="capital_reduction",
        reason_detail=details.get("減資原因"),
        source=source
        or ("twse_twtauu" if instrument.exchange == "TWSE" else "tpex_revivt"),
        endpoint="reduction",
        data_as_of="2026-11-20",
        collected_at=datetime(2026, 11, 20, 10),
        raw_payload_id=raw.id,
        details_json=details,
    )
    db.add(row)
    db.flush()
    return row


def _bar(
    db, instrument, day, close, *, high=None, low=None, open_=None, volume=2_000_000
):
    db.add(
        MarketBar(
            instrument_id=instrument.id,
            trading_date=day,
            open=open_ if open_ is not None else close,
            high=high if high is not None else close,
            low=low if low is not None else close,
            close=close,
            adj_close=close,
            volume=volume,
            turnover=close * volume,
            source="twse",
        )
    )


@pytest.fixture
def stops(db):
    """1808, 5355, 6108 and 4207 with their stops (no bars)."""

    raw = _raw(db)
    stocks = {
        "1808": _instrument(db, "TWSE", "1808"),
        "5355": _instrument(db, "TPEx", "5355"),
        "6108": _instrument(db, "TWSE", "6108"),
        "4207": _instrument(db, "TPEx", "4207"),
    }
    halts = {
        "1808": _halt(
            db, stocks["1808"], TWSE_1808, date(2026, 11, 12), RESUME_1808, raw
        ),
        "5355": _halt(
            db, stocks["5355"], TPEX_5355, date(2026, 10, 29), date(2026, 11, 9), raw
        ),
        "6108": _halt(
            db, stocks["6108"], TWSE_6108, date(2026, 12, 5), date(2026, 12, 18), raw
        ),
        "4207": _halt(
            db, stocks["4207"], TPEX_4207, date(2026, 10, 29), date(2026, 11, 9), raw
        ),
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


def test_1808_and_5355_each_get_a_capital_reduction_row(db, stops):
    stocks, halts = stops
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert result["status"] == "success"
    assert (result["inserted"], result["updated"], result["removed"]) == (3, 0, 0)
    rows = _rows(db)
    assert set(rows) == {"1808", "5355", "4207"}
    row = rows["1808"]
    assert row.action_type == "capital_reduction"
    assert row.action_date == RESUME_1808
    assert row.details_json["price_factor"] == pytest.approx(1.169355, abs=1e-6)
    assert row.details_json["close_before_halt"] == 31.0
    assert row.details_json["reference_price"] == row.reference_price == 36.25
    assert row.details_json["trading_halt_id"] == halts["1808"].id
    assert row.source == "derived:trading_halts"
    assert row.raw_payload_id == halts["1808"].raw_payload_id
    assert row.cash_dividend is None and row.split_ratio is None
    assert rows["5355"].action_date == date(2026, 11, 9)
    assert rows["5355"].details_json["price_factor"] == pytest.approx(
        2.142857, abs=1e-6
    )
    # The explicit factor is what every path reads (step 1 of 還原因子).
    assert pipeline._corporate_action_factor([row])[0] == pytest.approx(F_1808)
    # The run for corporate-actions rebuild: the earliest changed date a stock.
    run = db.get(IngestionRun, result["run_id"])
    assert run.run_type == "capital_reduction_factors"
    assert run.metadata_json["affected"] == {
        str(stocks["1808"].id): "2026-11-23",
        str(stocks["5355"].id): "2026-11-09",
        str(stocks["4207"].id): "2026-11-09",
    }


def test_the_eps_factor_is_the_share_ratio_when_the_terms_give_it(db, stops):
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    rows = _rows(db)
    cash = rows["4207"].details_json
    assert cash["price_factor"] == pytest.approx(19.74 / 19.25)
    assert cash["eps_factor"] == pytest.approx(1000 / 950)
    assert cash["eps_factor_basis"] == "new_shares_per_thousand"
    # Without the terms (TWSE, a TPEx row without the HTML) it is the price factor.
    assert rows["1808"].details_json["eps_factor"] == pytest.approx(F_1808)
    assert rows["1808"].details_json["eps_factor_basis"] == "price_factor"
    assert rows["5355"].details_json["eps_factor"] == pytest.approx(F_5355)


def test_a_stop_without_its_prices_is_not_written_until_they_come(db, stops):
    stocks, halts = stops
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert "6108" not in _rows(db)
    assert [
        (item["symbol"], item["resumed"]) for item in result["without_reference"]
    ] == [("6108", False)]
    assert result["resumed_without_reference"] == []
    # On its resumption it still has none: listed, and the collect warns.
    late = rf.sync_reduction_factors(db, as_of=date(2026, 12, 18))
    assert [item["symbol"] for item in late["resumed_without_reference"]] == ["6108"]
    assert rf.resumed_warnings(late, date(2026, 12, 18)) == [
        "capital reduction factors missing: TWSE 6108 resumed 2026-12-18 without both "
        f"official prices (trading_halts {halts['6108'].id}); no factor"
    ]
    assert pipeline.NONCORE_WARNING_PATTERN.match(
        rf.resumed_warnings(late, date(2026, 12, 18))[0]
    )
    # Past the collect window nothing re-reads it: no more warnings.
    assert rf.resumed_warnings(late, date(2026, 12, 29)) == []
    # The prices come: the next run writes it.
    halts["6108"].details_json = {
        **TWSE_6108,
        "停止買賣前收盤價格": "37.50",
        "恢復買賣參考價": "40.00",
    }
    db.flush()
    filled = rf.sync_reduction_factors(db, as_of=date(2026, 12, 18))
    assert (filled["inserted"], filled["updated"], filled["unchanged"]) == (1, 0, 3)
    assert _rows(db)["6108"].details_json["price_factor"] == pytest.approx(40 / 37.5)


def test_a_par_value_change_is_written_as_its_own_action_type(db, stops):
    """A par value change (#1349) uses TWTAUU's price names on TWSE but is no
    capital reduction (決定 7477657507): since #1357 it is written, as
    ``par_value_change`` (test_par_value_factors); a stop of any other
    reason is not read."""

    stocks, halts = stops
    par = _instrument(db, "TWSE", "5904")
    halt = _halt(
        db,
        par,
        {**TWSE_1808, "股票代號": "5904"},
        date(2026, 8, 13),
        date(2026, 8, 25),
        db.get(RawPayload, halts["1808"].raw_payload_id),
    )
    halt.reason = "par_value_change"
    db.flush()
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert _rows(db)["5904"].action_type == "par_value_change"
    assert result["stops"] == 5 and result["inserted"] == 4
    assert result["rows_by_action_type"] == {
        "capital_reduction": 3,
        "par_value_change": 1,
    }
    assert {
        row.action_type for symbol, row in _rows(db).items() if symbol != "5904"
    } == {"capital_reduction"}
    halt.reason = "merger"
    db.flush()
    again = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert "5904" not in _rows(db)
    assert again["stops"] == 4 and again["removed"] == 1
    assert all(item["symbol"] != "5904" for item in again["without_reference"])


def test_a_rerun_writes_nothing(db, stops):
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    db.commit()
    runs = db.query(IngestionRun).count()
    again = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert (again["inserted"], again["updated"], again["removed"]) == (0, 0, 0)
    assert again["unchanged"] == 3
    assert again["affected"] == {} and "run_id" not in again
    assert db.query(IngestionRun).count() == runs
    assert not db.dirty and not db.new and not db.deleted


def test_a_changed_or_removed_stop_changes_its_row(db, stops):
    stocks, halts = stops
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    halts["1808"].details_json = {**TWSE_1808, "恢復買賣參考價": "36.30"}
    db.delete(halts["5355"])
    db.flush()
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    assert (result["inserted"], result["updated"], result["removed"]) == (0, 1, 1)
    rows = _rows(db)
    assert "5355" not in rows
    assert rows["1808"].details_json["price_factor"] == pytest.approx(36.30 / 31.0)


def test_a_dry_run_writes_nothing(db, stops):
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7), apply=False)
    assert result["status"] == "dry_run" and result["inserted"] == 3
    assert _rows(db) == {} and db.query(IngestionRun).count() == 0


def test_the_research_database_is_refused(tmp_path):
    path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    (tmp_path / "research-db.json").write_text(
        json.dumps({"purpose": "research_history"}), encoding="utf-8"
    )
    with Session(engine) as session:
        raw = _raw(session)
        _halt(
            session,
            _instrument(session, "TWSE", "1808"),
            TWSE_1808,
            date(2026, 11, 12),
            RESUME_1808,
            raw,
        )
        session.commit()
        result = rf.sync_reduction_factors(session, as_of=date(2026, 12, 7))
        assert result["status"] == "refused"
        assert "research database" in result["reason"]
        assert session.query(CorporateAction).count() == 0
    # Another marker (or none) is the production database.
    (tmp_path / "research-db.json").write_text(
        json.dumps({"purpose": "something_else"}), encoding="utf-8"
    )
    with Session(engine) as session:
        assert (
            rf.sync_reduction_factors(session, as_of=date(2026, 12, 7))["inserted"] == 1
        )
    engine.dispose()


def test_the_factor_is_the_research_tools_capital_reduction():
    """Same row, same factor: app.trading_halts and portfolio_research (#1343)."""

    pr = _research("portfolio_research")
    rows = [
        ("TWSE", TWSE_1808),
        ("TPEx", TPEX_5355),
        ("TWSE", TWSE_6108),
        ("TPEx", TPEX_4207),
        (
            "TWSE",
            {**TWSE_1808, "恢復買賣參考價": "1,036.25", "停止買賣前收盤價格": " 31 "},
        ),
        ("TWSE", {**TWSE_1808, "恢復買賣參考價": "0"}),
        ("TPEx", {**TPEX_5355, "最後交易日之收盤價格": "--"}),
    ]
    for exchange, details in rows:
        research = pr.Reduction(
            1,
            1,
            exchange,
            date(2026, 11, 12),
            RESUME_1808,
            None,
            *pr.reduction_prices(json.dumps(details, ensure_ascii=False)),
        )
        assert reduction_prices(exchange, details) == (research.pre, research.reference)
        assert reduction_factor(exchange, details) == research.factor
    assert reduction_factor("TWSE", TWSE_1808) == F_1808
    assert reduction_factor("TPEx", TPEX_5355) == F_5355


def test_collect_s_step_keeps_the_counts_and_warns(db, stops):
    """pipeline.store_reduction_factors on the 6108 resumption: the counts
    without the long lists, the missing prices as a non-core warning."""

    warnings: list[str] = []
    result = pipeline.store_reduction_factors(db, date(2026, 12, 18), warnings)
    assert result["status"] == "success" and result["inserted"] == 3
    assert "affected" not in result and "without_reference" not in result
    assert [item["symbol"] for item in result["resumed_without_reference"]] == ["6108"]
    assert len(warnings) == 1 and warnings[0].startswith(
        "capital reduction factors missing: TWSE 6108"
    )
    assert all(pipeline.NONCORE_WARNING_PATTERN.match(item) for item in warnings)


def test_collect_s_step_failing_rolls_back_only_itself(db, stops, monkeypatch):
    stocks, _halts = stops
    db.add(_instrument(db, "TWSE", "2330"))  # the collect's own write before it
    real = rf.sync_reduction_factors

    def broken(session, **kwargs):
        real(session, **kwargs)  # writes, then fails
        raise RuntimeError("boom")

    monkeypatch.setattr(rf, "sync_reduction_factors", broken)
    warnings: list[str] = []
    result = pipeline.store_reduction_factors(db, date(2026, 12, 7), warnings)
    assert result == {"status": "failed", "error": "RuntimeError: boom"}
    assert warnings == ["capital reduction factors unavailable: RuntimeError: boom"]
    assert pipeline.NONCORE_WARNING_PATTERN.match(warnings[0])
    assert _rows(db) == {}
    assert db.scalar(select(Instrument).where(Instrument.symbol == "2330"))


def test_the_cli_plans_and_with_apply_writes(tmp_path, monkeypatch, capsys):
    from sqlalchemy.orm import sessionmaker

    import app.db
    from worker import cli

    engine = create_engine(f"sqlite:///{tmp_path / 'stock.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        _halt(
            session,
            _instrument(session, "TWSE", "1808"),
            TWSE_1808,
            date(2026, 11, 12),
            RESUME_1808,
            _raw(session),
        )
        session.commit()
    monkeypatch.setattr(app.db, "SessionLocal", sessionmaker(bind=engine))

    def run(*extra: str) -> dict:
        monkeypatch.setattr(
            "sys.argv",
            ["worker.cli", "corporate-actions", "reductions", "--as-of", "2026-12-07",
             *extra],
        )  # fmt: skip
        try:
            cli.main()
        except SystemExit as stopped:
            assert stopped.code in (None, 0)
        return json.loads(capsys.readouterr().out)

    def written() -> int:
        with Session(engine) as session:
            return session.query(CorporateAction).count()

    planned = run()
    assert (planned["status"], planned["inserted"], written()) == ("dry_run", 1, 0)
    applied = run("--apply")
    assert (applied["inserted"], written()) == (1, 1)
    assert run("--apply")["unchanged"] == 1
    engine.dispose()


def test_corporate_actions_rebuild_takes_the_run(db, stops, monkeypatch):
    calls = {}
    monkeypatch.setattr(
        "worker.indicator_batch.compute_market_indicators",
        lambda db, **kwargs: calls.setdefault("indicators", kwargs) and {"rows": 0},
    )
    monkeypatch.setattr(
        corporate_action_sync, "_rebuild_features", lambda db, ids, step: 0
    )
    monkeypatch.setattr(
        "worker.industry_repair.rescore_dates", lambda db, days, **kwargs: None
    )
    result = rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    out = corporate_action_sync.rebuild_after_sync(db, result["run_id"])
    assert out["status"] == "success" and out["instruments"] == 3
    assert sorted(calls["indicators"]["instrument_ids"]) == sorted(
        int(key) for key in result["affected"]
    )
    assert out["group_score_dates"]["since"] == "2026-11-09"


# --- AC-2: the price paths ----------------------------------------------------


@pytest.fixture
def stock_1808(db):
    """1808 with its bars and its stop (no capital_reduction row yet)."""

    raw = _raw(db)
    stock = _instrument(db, "TWSE", "1808")
    for day in BEFORE_1808:
        _bar(db, stock, day, 31.0)
    for day, close in zip(AFTER_1808, AFTER_CLOSES):
        _bar(db, stock, day, close, high=close + 0.2, low=close - 0.3)
    _halt(db, stock, TWSE_1808, date(2026, 11, 12), RESUME_1808, raw)
    db.commit()
    return stock


def _factor_on(db):
    rf.sync_reduction_factors(db, as_of=date(2026, 12, 7))
    db.commit()


def test_the_indicators_ma20_has_no_jump_on_the_resumption(db, stock_1808):
    def ma20_on(day):
        bars = load_indicator_bars(db, stock_1808.id, day)
        return compute_indicators(bars)[-1].values["ma20"]

    # Before #1347: 19 bars of 31.00 and 34.85, a fake drop under the close.
    assert ma20_on(RESUME_1808) == pytest.approx((19 * 31.0 + 34.85) / 20)
    _factor_on(db)
    assert ma20_on(RESUME_1808) == pytest.approx((19 * 36.25 + 34.85) / 20)
    # The last bar before the stop keeps its own basis.
    assert ma20_on(LAST_1808) == pytest.approx(31.0)


def test_the_breakout_prior_20_high_is_on_the_new_basis(db, stock_1808):
    day = AFTER_1808[5]  # 11-30: close 36.10, the fake breakout of #1344
    assert max(pipeline._prior_20_window(db, stock_1808.id, day)["highs"]) == 36.45
    _factor_on(db)
    highs = pipeline._prior_20_window(db, stock_1808.id, day)["highs"]
    # 15 bars before the stop at 31.00 × f = 36.25, the 5 after up to 36.45.
    assert highs[:15] == [pytest.approx(36.25)] * 15
    assert max(highs) == pytest.approx(36.45)
    # The breakout of 11-30 (close 36.10 > the old high 31.00 of 11-02..11-11
    # and the 35.70 since) is no breakout on the new basis.
    assert 36.10 < max(highs)


def test_tracking_does_not_take_the_jump_for_the_target(db, stock_1808):
    """A plan made on 11-06 on 31.00: target 33.00, invalid 29.00."""

    start = date(2026, 11, 6)
    levels = TrackLevels("pullback", None, 30.5, 31.5, 29.0, 33.0)

    def path():
        _bars, tracked = pipeline._tracking_inputs(db, stock_1808.id, start)
        return tracked, track_path(levels, tracked, rules=TRACKING_RULES)

    tracked, before = path()
    assert before.executed and before.first_outcome == "target_1_hit"  # the fake one
    _factor_on(db)
    tracked, after = path()
    assert after.executed and after.first_outcome is None
    resumed = next(bar for bar in tracked if bar.trading_date == RESUME_1808)
    assert resumed.factor == pytest.approx(F_1808) and resumed.action_applied
    # The target on the new basis: 33.00 × f = 38.59, over every close since.
    assert 33.0 * F_1808 > max(AFTER_CLOSES) + 0.2


def test_intraday_does_not_watch_a_pick_over_the_reduction(db, stock_1808):
    list_date = date(2026, 11, 20)
    assert not ai_list.corporate_action_after(db, stock_1808.id, list_date, RESUME_1808)
    _factor_on(db)
    # The pick of 11-20 on the morning of the resumption: notice only, not watched.
    assert ai_list.corporate_action_after(db, stock_1808.id, list_date, RESUME_1808)
    # A pick listed on or after the resumption is on the new basis already.
    assert not ai_list.corporate_action_after(
        db, stock_1808.id, RESUME_1808, AFTER_1808[-1]
    )


def test_the_llm_prices_are_on_the_list_date_basis(db, stock_1808):
    day = AFTER_1808[4]  # 11-27: close 36.25; 5 bars back 31.00 (11-11)

    def price():
        return premarket_input.price_of(db, stock_1808.id, day)

    old = price()
    assert old["ret_5d"] == round(36.25 / 31.0 - 1, 4) == 0.1694
    _factor_on(db)
    new = price()
    assert new["basis"] == "list_date_raw"
    assert new["close"] == 36.25 and new["volume_lots"] == 2000
    assert new["ret_5d"] == 0.0
    assert new["ret_20d"] == 0.0
    assert new["change_pct_1d"] == old["change_pct_1d"]
    # The 240-bar high is the old 31.00 × f = 36.25 or the 36.45 since.
    assert new["high_240_gap"] == round(36.25 / 36.45 - 1, 4)
    assert old["high_240_gap"] == new["high_240_gap"]
    later = premarket_input.price_of(db, stock_1808.id, AFTER_1808[7])  # 12-02
    assert later["high_240_gap"] == round(36.00 / 36.45 - 1, 4)
    assert later["ret_20d"] == round(36.00 / 36.25 - 1, 4)


def test_the_llm_240_bar_high_before_a_reduction_is_on_the_new_basis(db):
    """5355: a high of 7.50 before the stop is 7.50 × f = 16.07 on the new
    basis, above every high since the resumption (14.60); before #1347 the
    raw 7.50 was below them and the gap came out 0 (a fake 240-bar high)."""

    stock = _instrument(db, "TPEx", "5355")
    raw = _raw(db)
    before = weekdays_between(date(2026, 9, 1), date(2026, 10, 28))
    after = weekdays_between(RESUME_5355, date(2026, 11, 27))
    for k, day in enumerate(before):
        _bar(db, stock, day, 6.79, high=7.50 if k == 10 else 6.85)
    for day in after:
        _bar(db, stock, day, 14.55, high=14.60)
    _halt(db, stock, TPEX_5355, HALT_5355, RESUME_5355, raw)
    db.commit()
    day = after[-1]
    old = premarket_input.price_of(db, stock.id, day)
    assert old["high_240_gap"] == round(14.55 / 14.60 - 1, 4)
    _factor_on(db)
    new = premarket_input.price_of(db, stock.id, day)
    assert new["high_240_gap"] == round(14.55 / (7.50 * F_5355) - 1, 4)
    assert new["high_240_gap"] < old["high_240_gap"]


def test_the_llm_prices_restore_a_dividend_too(db):
    stock = _instrument(db, "TWSE", "2330")
    days = weekdays_between(date(2026, 10, 1), date(2026, 11, 30))
    for k, day in enumerate(days):
        _bar(db, stock, day, 100.0 if k < 30 else 95.0)
    db.add(
        CorporateAction(
            instrument_id=stock.id,
            action_date=days[30],
            action_type="ex_dividend",
            cash_dividend=5.0,
            reference_price=100.0,
            source="twse",
        )
    )
    db.commit()
    price = premarket_input.price_of(db, stock.id, days[-1])
    # 100 × (100 − 5) / 100 = 95: no move over the ex-dividend day.
    assert price["ret_20d"] == 0.0 and price["high_240_gap"] == 0.0
    # No action at all: the moves are the raw ones, as before.
    assert premarket_input.price_object(
        list(
            reversed(
                db.scalars(select(MarketBar).order_by(MarketBar.trading_date)).all()
            )
        ),
        days[-1],
    )["ret_20d"] == round(95 / 100 - 1, 4)


def test_the_theme_clusters_20_day_return_has_no_jump(db, stock_1808):
    sessions = weekdays_between(date(2026, 10, 26), AFTER_1808[-1])
    series = {
        item.instrument_id: item for item in theme_clusters.load_series(db, sessions)
    }
    before = series[stock_1808.id].prices
    _factor_on(db)
    after = {
        item.instrument_id: item for item in theme_clusters.load_series(db, sessions)
    }[stock_1808.id].prices
    first = sessions.index(LAST_1808)
    assert before[first] == 31.0 and after[first] == pytest.approx(36.25)
    assert after[-1] == before[-1] == 36.25
    # The stopped sessions have no price, as before: such a stock is out of
    # the clusters' universe until its window has no stop in it.
    assert after[sessions.index(date(2026, 11, 13))] is None
    # The 20-session return across the stop: 36.25 / (31.00 × f) − 1 = 0.
    assert after[-1] / after[-21] - 1 == pytest.approx(0.0)
    assert before[-1] / before[-21] - 1 == pytest.approx(36.25 / 31.0 - 1)


def test_x4_puts_the_quarter_before_the_reduction_on_the_new_shares(db, stock_1808):
    """Q3 (09-30) announced 11-10, own EPS 3.00 − 1.00 = 2.00; T 11-30, close 36.10."""

    for end, eps in ((date(2026, 6, 30), 1.0), (date(2026, 9, 30), 3.0)):
        db.add(
            FundamentalSnapshot(
                instrument_id=stock_1808.id,
                period_end=end,
                fiscal_period="quarter",
                announcement_date=date(2026, 11, 10),
                eps=eps,
                source="test",
            )
        )
    db.commit()
    day = AFTER_1808[5]

    def member():
        return {m.instrument_id: m for m in x4_list.universe(db, day)}[stock_1808.id]

    old = member()
    assert old.eps_factors == (1.0, None) and old.eps_on_shares is None
    assert old.eps_yield_raw == pytest.approx(2.0 * 4 / 36.10)
    _factor_on(db)
    new = member()
    # 退還股款: both reports end before the resumption, on the old shares.
    assert new.eps_factors == pytest.approx((F_1808, F_1808))
    assert new.eps_yield_raw == pytest.approx(2.0 * F_1808 * 4 / 36.10)
    values = x4_list.values_of(new)
    assert values["quarter_eps_factor"] == pytest.approx(F_1808)
    assert values["quarter_before_eps_factor"] == pytest.approx(F_1808)
    # The EPS of the year before and the growth filter are the research's.
    assert new.eps_growth_yield == old.eps_growth_yield


# 5355's timing (#1352 review 必修 3): stopped 10-29, resumed 11-09; Q2
# (cumulative 1.00) announced 08-10, Q3 (cumulative 3.00) announced 11-13.
HALT_5355, RESUME_5355 = date(2026, 10, 29), date(2026, 11, 9)
ROWS_5355 = [
    (date(2026, 8, 10), date(2026, 6, 30), 1.0),
    (date(2026, 11, 13), date(2026, 9, 30), 3.0),
]


def _on_shares(reason_detail: str, rows=ROWS_5355, day=date(2026, 11, 30)):
    quarter = x4_list.latest_quarter(rows, day)
    action = x4_list.ShareAction(
        RESUME_5355, HALT_5355, reason_detail == "彌補虧損", F_5355
    )
    return x4_list.quarter_on_shares(rows, day, quarter, [action])


def test_x4_a_loss_reduction_before_the_report_is_in_its_eps_already():
    """IAS 33 第 64 段: Q3, announced after the 彌補虧損, is on the new shares
    (factor 1); Q2, announced before it, is put on them (× f)."""

    eps, factors = _on_shares("彌補虧損")
    assert factors == pytest.approx((1.0, F_5355))
    assert eps == pytest.approx(3.0 - 1.0 * F_5355)


def test_x4_a_cash_refund_of_the_same_timing_is_multiplied():
    """IAS 33 第 29 段: 退還股款 changes the shares from its date; both
    periods end before it, so both reports are × f."""

    eps, factors = _on_shares("退還股款")
    assert factors == pytest.approx((F_5355, F_5355))
    assert eps == pytest.approx((3.0 - 1.0) * F_5355)


def test_x4_a_loss_reduction_after_both_reports_is_multiplied():
    # Both reports announced before the stop: both on the old shares.
    rows = [(date(2026, 8, 10), date(2026, 6, 30), 1.0),
            (date(2026, 10, 20), date(2026, 9, 30), 3.0)]  # fmt: skip
    eps, factors = _on_shares("彌補虧損", rows)
    assert factors == pytest.approx((F_5355, F_5355))
    assert eps == pytest.approx(2.0 * F_5355)


def test_x4_a_quarter_ending_after_the_reduction_is_on_the_new_shares():
    rows = [*ROWS_5355,
            (date(2027, 3, 20), date(2026, 12, 31), 4.0)]  # fmt: skip
    for reason in ("彌補虧損", "退還股款"):
        eps, factors = _on_shares(reason, rows, date(2027, 3, 31))
        assert factors[0] == 1.0
    # Q4 less Q3: Q3's report is the new shares' for 彌補虧損, the old for
    # 退還股款.
    assert _on_shares("彌補虧損", rows, date(2027, 3, 31))[0] == pytest.approx(1.0)
    assert _on_shares("退還股款", rows, date(2027, 3, 31))[0] == pytest.approx(
        4.0 - 3.0 * F_5355
    )
