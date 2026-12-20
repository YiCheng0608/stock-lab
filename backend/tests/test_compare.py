"""GET /api/compare: 2～5 stocks on one base date (#1670, docs/spec/compare.md).

On an in-memory database: the statements of 2 and 5 stocks (the #1664 counting), one
base date for every value, and each missing value's reason, never 0.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import compare
from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.models import (
    ChipSnapshot,
    CorporateAction,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    RawPayload,
    ThemeGroup,
    TradingHalt,
    ValuationDaily,
)
from worker.pipeline import _action_factor_by_bar

END = date(2026, 10, 30)  # a Friday
SESSIONS = 100  # about 140 days: the first bars are not a new listing
# Statements 5 stocks may add to 2: none is read per stock.
FLAT_ALLOWANCE = 0


def _sessions(end: date, count: int) -> list[date]:
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return sorted(days)


DAYS = _sessions(END, SESSIONS)
BASE = DAYS[-1]
EX_DATE = DAYS[-10]


def _bar(
    db, instrument, day, close, volume=1_000_000, suspended=False, source="fixture-bars"
):
    db.add(
        MarketBar(
            instrument_id=instrument.id,
            trading_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            adj_close=close,
            volume=volume,
            turnover=close * volume,
            source=source,
            is_suspended=suspended,
        )
    )


def _chip(db, instrument, day, foreign=1000.0):
    db.add(
        ChipSnapshot(
            instrument_id=instrument.id,
            trading_date=day,
            foreign_buy=foreign,
            trust_buy=200.0,
            dealer_buy=-100.0,
            source="twse_t86+twse_margin",
            institutional_source="twse_t86",
        )
    )


def _stock(db, symbol, name, instrument_type="stock", exchange="TWSE"):
    row = Instrument(
        exchange=exchange,
        symbol=symbol,
        name=name,
        instrument_type=instrument_type,
        status="active",
    )
    db.add(row)
    db.flush()
    return row


def _seed(db: Session) -> None:
    raw = RawPayload(source="fixture", endpoint="fixture")
    db.add(raw)
    taiex = _stock(db, "TAIEX", "加權指數", "index")
    for offset, day in enumerate(DAYS):
        _bar(db, taiex, day, 20000.0 + offset * 10, source="fixture-taiex")
    industry = ThemeGroup(id="IND24", name="半導體業", group_type="official_industry")
    db.add(industry)
    db.add(ThemeGroup(id="IND99", name="其他業", group_type="official_industry"))
    db.flush()
    db.add(
        GroupDailyScore(
            group_id="IND24",
            trading_date=BASE,
            relative_return_20d=0.01,
            eligible_members=10,
            data_quality="complete",
        )
    )

    # Eight ordinary stocks with every value (the 2 and 5 stock pages read these).
    for index in range(8):
        stock = _stock(db, f"{2300 + index}", f"股{index}")
        for offset, day in enumerate(DAYS):
            _bar(db, stock, day, 100.0 + index + (offset % 7))
        for day in DAYS[-5:]:
            _chip(db, stock, day)
        db.add(
            GroupMembership(
                group_id="IND24", instrument_id=stock.id, valid_from=DAYS[0]
            )
        )
        db.add(
            MonthlyRevenue(
                instrument_id=stock.id,
                revenue_month=date(2026, 9, 1),
                revenue=1000.0,
                yoy=12.5,
                announcement_date=date(2026, 10, 9),
                source="mops_t187ap05",
                raw_payload_id=raw.id,
                data_as_of="2026-09-30",
            )
        )
        # A month announced after the base date is not read.
        db.add(
            MonthlyRevenue(
                instrument_id=stock.id,
                revenue_month=date(2026, 10, 1),
                revenue=1000.0,
                yoy=99.0,
                announcement_date=date(2026, 11, 10),
                source="mops_t187ap05",
                raw_payload_id=raw.id,
                data_as_of="2026-10-31",
            )
        )
        db.add(
            ValuationDaily(
                instrument_id=stock.id,
                trading_date=BASE,
                pe_ratio=15.2,
                pb_ratio=2.1,
                dividend_yield=3.4,
                report_period="2026Q2",
                source="twse_bwibbu",
                data_as_of=BASE,
                raw_payload_id=raw.id,
                collected_at=datetime(2026, 10, 30, 18),
            )
        )
    # 2300 goes ex-dividend inside the window.
    first = db.scalar(select(Instrument).where(Instrument.symbol == "2300"))
    db.add(
        CorporateAction(
            instrument_id=first.id,
            action_date=EX_DATE,
            action_type="ex_dividend",
            cash_dividend=5.0,
            source="fixture",
        )
    )

    # An ETF: no industry, revenue or valuation.
    etf = _stock(db, "0050", "元大台灣50", "etf")
    for offset, day in enumerate(DAYS):
        _bar(db, etf, day, 150.0 + offset % 3)
    for day in DAYS[-5:]:
        _chip(db, etf, day)

    # Halted on the base date: an official stop and no bar.
    halted = _stock(db, "2400", "停牌股")
    for offset, day in enumerate(DAYS[:-3]):
        _bar(db, halted, day, 50.0)
    db.add(
        TradingHalt(
            instrument_id=halted.id,
            exchange="TWSE",
            halt_start=DAYS[-3],
            resume_date=END + timedelta(days=10),
            reason="capital_reduction",
            source="twse_twtauu",
            endpoint="fixture",
            data_as_of="2026-10-20",
            collected_at=datetime(2026, 10, 20),
            raw_payload_id=raw.id,
        )
    )

    # A margin-only chip row on the stop's day: the stop explains it.
    db.add(
        ChipSnapshot(
            instrument_id=halted.id,
            trading_date=BASE,
            margin_balance=10.0,
            source="twse_margin",
            margin_source="twse_margin",
        )
    )

    # Listed 4 sessions before the base date: no 20-session window, no revenue yet.
    new = _stock(db, "6999", "新上市", exchange="TPEx")
    for offset, day in enumerate(DAYS[-4:]):
        _bar(db, new, day, 30.0 + offset)
    for day in DAYS[-3:]:
        _chip(db, new, day)
    db.add(GroupMembership(group_id="IND99", instrument_id=new.id, valid_from=DAYS[-4]))

    # Traded on the base date with no chips, no valuation row; a blank P/E elsewhere.
    sparse = _stock(db, "2500", "缺值股")
    for offset, day in enumerate(DAYS):
        _bar(db, sparse, day, 40.0 + offset % 4)
    # The institutional file names the stock but leaves its values blank.
    db.add(
        ChipSnapshot(
            instrument_id=sparse.id,
            trading_date=BASE,
            source="twse_t86",
            institutional_source="twse_t86",
        )
    )
    loss = _stock(db, "2600", "虧損股")
    for offset, day in enumerate(DAYS):
        _bar(db, loss, day, 20.0)
    db.add(
        ValuationDaily(
            instrument_id=loss.id,
            trading_date=BASE,
            pe_ratio=None,
            pb_ratio=0.8,
            dividend_yield=None,
            source="twse_bwibbu",
            data_as_of=BASE,
            raw_payload_id=raw.id,
            collected_at=datetime(2026, 10, 30, 18),
        )
    )

    # Stopped for 4 sessions mid-window and trading again: a gap, not a new listing.
    resumed = _stock(db, "2700", "復牌股")
    for offset, day in enumerate(DAYS):
        if day not in DAYS[-12:-8]:
            _bar(db, resumed, day, 60.0 + offset % 5)

    # Listed long ago (the directory's listing date) but with bars only from 10
    # sessions back: short history, not a new listing, though the first bar is recent.
    late = _stock(db, "2800", "日線晚收")
    late.listing_date = date(2001, 1, 2)
    for offset, day in enumerate(DAYS[-10:]):
        _bar(db, late, day, 70.0 + offset)

    db.add(
        IngestionRun(
            run_type="collect",
            source="official",
            run_date=BASE,
            status="success",
            records=1,
            data_as_of=BASE.isoformat(),
        )
    )
    db.commit()


@pytest.fixture(scope="module")
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        _seed(session)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine):
    make = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router)

    def override():
        with make() as session:
            yield session

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


@contextmanager
def statements(engine):
    sent: list[str] = []

    def before(_conn, _cursor, statement, _params, _context, _many):
        sent.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", before)


def _compare(client, *keys, **params):
    response = client.get("/api/compare", params={"stocks": ",".join(keys), **params})
    assert response.status_code == 200, response.text
    return response.json()


def _metrics(body, key):
    return next(item for item in body["items"] if item["key"] == key)["metrics"]


ALL = [f"TWSE:{2300 + index}" for index in range(8)]


def test_five_stocks_read_as_many_statements_as_two(client, engine):
    counts = {}
    for size in (2, 5):
        with statements(engine) as sent:
            body = _compare(client, *ALL[:size])
        assert len(body["items"]) == size
        counts[size] = len(sent)
    print(f"compare statements by stocks: {counts}")
    assert counts[5] - counts[2] <= FLAT_ALLOWANCE, counts
    # A mixed page (ETF, halted, new, sparse) reads no more either.
    with statements(engine) as sent:
        _compare(
            client, "TWSE:0050", "TWSE:2400", "TPEx:6999", "TWSE:2500", "TWSE:2600"
        )
    assert len(sent) - counts[2] <= FLAT_ALLOWANCE, (len(sent), counts)


def test_every_value_is_of_one_base_date(client):
    body = _compare(client, *ALL[:5])
    assert body["as_of"] == BASE.isoformat()
    assert body["latest_as_of"] == BASE.isoformat()
    assert [section["id"] for section in body["sections"]] == [
        "relative_strength",
        "price_volume",
        "chips",
        "revenue",
        "valuation",
        "risk",
    ]
    for item in body["items"]:
        assert set(item["metrics"]) == set(compare.METRICS)
        for name, metric in item["metrics"].items():
            assert metric["value"] is not None, (item["key"], name, metric)
            assert metric["reason"] is None
            assert metric["source"], (item["key"], name)
            if name == "revenue_yoy":
                # The month announced on or before the base date, not the later one.
                assert metric["as_of"] == "2026-09-01"
                assert metric["value"] == pytest.approx(0.125)
                assert metric["detail"]["announcement_date"] <= BASE.isoformat()
            else:
                assert metric["as_of"] == BASE.isoformat(), (name, metric)
    first = _metrics(body, "TWSE:2300")
    assert first["institutional_net_1d"]["value"] == 1100.0
    assert first["institutional_net_5d"]["value"] == 5500.0
    assert first["institutional_net_1d"]["source"] == "twse_t86"
    assert first["dividend_yield"]["value"] == pytest.approx(0.034)
    assert first["pe_ratio"]["value"] == pytest.approx(15.2)
    assert first["rs_group_20d"]["detail"]["group_name"] == "半導體業"
    assert first["rs_group_20d"]["value"] == pytest.approx(
        first["rs_market_20d"]["value"] - 0.01
    )


def test_an_earlier_base_date_moves_every_window(client):
    requested = DAYS[-6] + timedelta(
        days=1
    )  # a weekday session or a weekend day after it
    body = _compare(client, "TWSE:2301", "TWSE:2302", as_of=requested.isoformat())
    expected = max(day for day in DAYS if day <= requested)
    assert body["as_of"] == expected.isoformat()
    assert body["requested_as_of"] == requested.isoformat()
    for item in body["items"]:
        metrics = item["metrics"]
        assert metrics["change_1d"]["as_of"] == expected.isoformat()
        # No chips or valuation were stored for that day, and no group score.
        assert metrics["pe_ratio"]["reason"] == "not_published"
        assert metrics["rs_group_20d"]["reason"] == "group_not_scored"
    # The picker lists the sessions up to the latest, newest first.
    assert body["sessions"][0] == BASE.isoformat()
    assert len(body["sessions"]) == compare.PICKER_SESSIONS
    # A day after the latest is the latest.
    later = _compare(client, "TWSE:2301", as_of=(BASE + timedelta(days=30)).isoformat())
    assert later["as_of"] == BASE.isoformat()


def test_the_return_is_on_the_base_dates_price_basis(client, engine):
    body = _compare(client, "TWSE:2300", "TWSE:2301")
    with Session(engine) as db:
        stock = db.scalar(select(Instrument).where(Instrument.symbol == "2300"))
        bars = db.scalars(
            select(MarketBar)
            .where(MarketBar.instrument_id == stock.id)
            .order_by(MarketBar.trading_date)
        ).all()
        factors = _action_factor_by_bar(db, stock.id, bars)
    by_day = {
        bar.trading_date: bar.close * factors[-1] / f for bar, f in zip(bars, factors)
    }
    start = DAYS[-21]
    assert factors[0] != factors[-1]  # the dividend is inside the window
    assert _metrics(body, "TWSE:2300")["return_20d"]["value"] == pytest.approx(
        by_day[BASE] / by_day[start] - 1
    )


def test_the_factors_equal_the_pipelines(engine):
    with Session(engine) as db:
        stock = db.scalar(select(Instrument).where(Instrument.symbol == "2300"))
        rows = db.scalars(
            select(MarketBar)
            .where(
                MarketBar.instrument_id == stock.id, MarketBar.trading_date >= DAYS[-61]
            )
            .order_by(MarketBar.trading_date)
        ).all()
        actions = db.scalars(
            select(CorporateAction).where(CorporateAction.instrument_id == stock.id)
        ).all()
        bars = [
            compare._Bar(row.trading_date, row.close, row.volume, False, row.source)
            for row in rows
        ]
        assert compare._action_factors(actions, bars) == _action_factor_by_bar(
            db, stock.id, rows
        )


def test_missing_values_say_why_and_are_never_zero(client):
    body = _compare(
        client, "TWSE:0050", "TWSE:2400", "TPEx:6999", "TWSE:2500", "TWSE:2600"
    )
    etf = _metrics(body, "TWSE:0050")
    for name in (
        "rs_group_20d",
        "revenue_yoy",
        "pe_ratio",
        "pb_ratio",
        "dividend_yield",
    ):
        assert etf[name]["reason"] == "not_applicable", name
    assert etf["return_20d"]["value"] is not None

    halted = _metrics(body, "TWSE:2400")
    for name in (
        "change_1d",
        "return_20d",
        "rs_market_20d",
        "volume_ratio_20d",
        "volatility_20d",
        "max_drawdown_60d",
        "institutional_net_1d",
        "pe_ratio",
    ):
        assert halted[name]["reason"] == "halted", name
    assert halted["rs_group_20d"]["reason"] == "no_group"
    assert halted["institutional_net_5d"]["reason"] == "halted"

    new = _metrics(body, "TPEx:6999")
    assert new["change_1d"]["value"] is not None
    for name in ("return_20d", "rs_market_20d", "volume_ratio_20d", "volatility_20d"):
        assert new[name]["reason"] == "new_listing", name
        assert new[name]["detail"]["have"] == 4, name
    assert new["institutional_net_1d"]["value"] is not None
    assert new["institutional_net_5d"]["reason"] == "new_listing"
    assert new["revenue_yoy"]["reason"] == "new_listing"
    assert new["rs_group_20d"]["reason"] == "group_not_scored"
    assert new["rs_group_20d"]["detail"]["group_name"] == "其他業"

    sparse = _metrics(body, "TWSE:2500")
    assert sparse["institutional_net_1d"]["reason"] == "source_blank"
    assert sparse["institutional_net_1d"]["source"] == "twse_t86"
    assert sparse["institutional_net_5d"]["reason"] == "not_published"
    assert sparse["pe_ratio"]["reason"] == "not_published"
    assert sparse["revenue_yoy"]["reason"] == "not_published"
    assert sparse["rs_group_20d"]["reason"] == "no_group"

    loss = _metrics(body, "TWSE:2600")
    assert loss["pe_ratio"]["reason"] == "source_blank"
    assert loss["dividend_yield"]["reason"] == "source_blank"
    assert loss["pb_ratio"]["value"] == pytest.approx(0.8)
    # A flat price: a real 0 return, kept as 0.
    assert loss["return_20d"]["value"] == 0

    for item in body["items"]:
        for name, metric in item["metrics"].items():
            if metric["value"] is None:
                assert metric["reason"] in compare.REASONS, (item["key"], name)
                # A blank in a source's row names the row; any other gap names nothing.
                if metric["reason"] == "source_blank":
                    assert metric["as_of"] and metric["source"], (item["key"], name)
                else:
                    assert metric["as_of"] is None and metric["source"] is None


def test_an_unknown_stock_is_named_not_found(client):
    body = _compare(client, "TWSE:2301", "TWSE:0000")
    unknown = next(item for item in body["items"] if item["key"] == "TWSE:0000")
    assert unknown["instrument"] is None
    assert {metric["reason"] for metric in unknown["metrics"].values()} == {"not_found"}
    # The order of the request is kept; repeats are dropped.
    body = _compare(client, "TWSE:2302", "TWSE:2301", "TWSE:2302")
    assert [item["key"] for item in body["items"]] == ["TWSE:2302", "TWSE:2301"]


@pytest.mark.parametrize(
    "stocks",
    ["", "2330", "TWSE:", ",".join(f"TWSE:{2300 + i}" for i in range(6))],
)
def test_a_bad_request_is_a_422(client, stocks):
    response = client.get("/api/compare", params={"stocks": stocks})
    assert response.status_code == 422, response.text


def test_a_repeated_parameter_is_a_422(client):
    # The shared cache key sorts the query: a repeated ``stocks`` would come back in
    # another request's order, so only the one comma-joined parameter is taken.
    response = client.get(
        "/api/compare", params=[("stocks", "TWSE:2302"), ("stocks", "TWSE:2301")]
    )
    assert response.status_code == 422, response.text
    assert client.get("/api/compare").status_code == 422


def test_a_stop_mid_window_is_a_gap_and_an_old_listing_is_short_history(client):
    body = _compare(client, "TWSE:2700", "TWSE:2800")
    resumed = _metrics(body, "TWSE:2700")
    assert resumed["change_1d"]["value"] is not None
    for name in ("return_20d", "volatility_20d", "max_drawdown_60d", "rs_market_20d"):
        assert resumed[name]["value"] is None, name
        assert resumed[name]["reason"] == "window_gap", name
    assert resumed["return_20d"]["detail"] == {"missing": 4, "sessions": 21}
    assert resumed["volume_ratio_20d"]["reason"] == "window_gap"

    late = _metrics(body, "TWSE:2800")
    assert late["change_1d"]["value"] is not None
    for name in ("return_20d", "volume_ratio_20d", "max_drawdown_60d"):
        assert late[name]["reason"] == "short_history", name
    assert late["return_20d"]["detail"] == {"need": 21, "have": 10}


def test_a_base_date_before_every_bar_has_no_base_date(client):
    body = _compare(client, "TWSE:2300", "TWSE:2301", as_of="2020-01-06")
    assert body["as_of"] is None
    for item in body["items"]:
        assert {m["reason"] for m in item["metrics"].values()} == {"no_base_date"}
        assert all(m["value"] is None for m in item["metrics"].values())
