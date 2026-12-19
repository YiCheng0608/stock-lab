"""GET /api/stocks reads a page's decision data in one batch (#1664).

The directory used to build each row's decision summary on its own, so every
row repeated the bar, chip, signal, group, quality, position, event and halt
reads.  These tests count the SQL statements of 1, 10 and 30 rows on an
in-memory database and compare the page with the per-row path kept behind
``STOCK_STOCKS_BATCH=off``.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, desc, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import api, config, decision
from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.models import (
    ChipSnapshot,
    DataQuality,
    Event,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    PortfolioPosition,
    Signal,
    StrategyVersion,
    ThemeGroup,
)
from app.signal_versions import readable_signal
from app.strategies import registry_key
from test_plan_tracking import signal as add_signal
from worker import pipeline

END = date(2026, 10, 30)  # a Friday
SESSIONS = 70
STOCKS = 30
# Statements a page may add to a one-row page: the per-session and
# per-exchange caches (_exchange_has_bar, _exchange_has_chips,
# no_close_status) are asked once per distinct day, not once per row.
FLAT_ALLOWANCE = 10


def _sessions(end: date, count: int) -> list[date]:
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return sorted(days)


def _bar(db, instrument, day, close):
    db.add(
        MarketBar(
            instrument_id=instrument.id,
            trading_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            adj_close=close,
            volume=1000,
            turnover=close * 1000,
            source="fixture-bars",
        )
    )


def _seed(db: Session) -> None:
    days = _sessions(END, SESSIONS)
    taiex = Instrument(
        exchange="TWSE",
        symbol="TAIEX",
        name="加權指數",
        instrument_type="index",
        status="active",
    )
    db.add(taiex)
    db.add(ThemeGroup(id="G1", name="族群一"))
    db.flush()
    for day in days:
        _bar(db, taiex, day, 20000.0)
    db.add(
        GroupDailyScore(
            group_id="G1",
            trading_date=days[-1],
            score=1.0,
            rank=1,
            eligible_members=STOCKS,
            data_quality="complete",
            details_json={"benchmark": "TAIEX"},
        )
    )
    for index in range(STOCKS):
        symbol = f"{9100 + index}"
        stock = Instrument(
            exchange="TWSE",
            symbol=symbol,
            name=f"名{symbol}",
            instrument_type="etf" if index % 7 == 6 else "stock",
            status="active",
            is_watchlisted=index % 4 == 0,
        )
        db.add(stock)
        db.flush()
        # Every third stock misses the newest five sessions: a coverage gap.
        stock_days = days[:-5] if index % 3 == 2 else days
        for offset, day in enumerate(stock_days):
            _bar(db, stock, day, 90.0 + index + (offset % 5) * 0.5)
        # Every third stock has no chips: chip blockers and gap reasons.
        if index % 3 != 1:
            for day in stock_days:
                db.add(
                    ChipSnapshot(
                        instrument_id=stock.id,
                        trading_date=day,
                        foreign_buy=1.0,
                        trust_buy=1.0,
                        dealer_buy=1.0,
                        margin_balance=10.0,
                        margin_change=1.0,
                        source="fixture-chips",
                    )
                )
        if index % 2 == 0:
            add_signal(db, stock, day=stock_days[-1])
        db.add(
            GroupMembership(group_id="G1", instrument_id=stock.id, valid_from=days[0])
        )
        db.add(
            DataQuality(
                entity_type="instrument",
                entity_key=f"TWSE:{symbol}",
                as_of_date=days[-1],
                status="partial" if index % 5 == 0 else "complete",
                missing_fields_json=["eps"] if index % 5 == 0 else [],
            )
        )
        if index % 6 == 0:
            db.add(
                Event(
                    instrument_id=stock.id,
                    event_date=days[-3],
                    event_type="announcement",
                    title="公告",
                    source="mops",
                )
            )
        if index in (0, 4):
            # Held: under its stop (reduce_exit) and above it (hold_observe).
            db.add(
                PortfolioPosition(
                    instrument_id=stock.id,
                    shares=1000,
                    stop_price=200.0 if index == 0 else 50.0,
                )
            )
    db.add(
        IngestionRun(
            run_type="collect",
            source="official",
            run_date=days[-1],
            status="success",
            records=1,
            data_as_of=days[-1].isoformat(),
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
        session.info["strategies"] = pipeline._ensure_strategies(session)
        session.commit()
        _seed(session)
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine):
    # A new session per request, as in production: the decision caches live
    # in Session.info and must not carry one request's reads into the next.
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


def _page(client, engine, size, **params):
    with statements(engine) as sent:
        response = client.get(
            "/api/stocks", params={"page_size": size, "sort": "symbol", **params}
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["items"]) == size
    return body, len(sent)


def test_the_statements_do_not_grow_with_the_page(client, engine):
    counts = {size: _page(client, engine, size)[1] for size in (1, 10, 30)}
    print(f"batch statements by page size: {counts}")
    assert counts[30] - counts[1] <= FLAT_ALLOWANCE, counts
    assert counts[10] - counts[1] <= FLAT_ALLOWANCE, counts


def test_the_per_row_switch_reads_each_row_again(client, engine, monkeypatch):
    monkeypatch.setattr(api, "STOCKS_BATCH", False)
    counts = {size: _page(client, engine, size)[1] for size in (1, 10, 30)}
    print(f"per-row statements by page size: {counts}")
    # The old path: every row repeats its reads (about 10 statements a row).
    assert counts[30] - counts[1] >= 5 * 29, counts


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "type"},
        {"sort": "symbol"},
        {"sort": "name"},
        {"sort": "close_desc"},
        {"sort": "close_asc"},
        {"sort": "symbol", "watchlist_only": "true"},
        {"sort": "symbol", "theme_id": "G1", "page": 2, "page_size": 7},
        {"sort": "symbol", "instrument_type": "etf"},
    ],
)
def test_the_batch_page_equals_the_per_row_page(client, monkeypatch, params):
    query = {"page_size": STOCKS, **params}
    batch = client.get("/api/stocks", params=query).json()
    monkeypatch.setattr(api, "STOCKS_BATCH", False)
    per_row = client.get("/api/stocks", params=query).json()
    assert batch["items"], params
    assert batch == per_row
    # The fixture reaches the states the directory shows.
    if params == {"sort": "symbol"}:
        states = {item["action_state"] for item in batch["items"]}
        assert {
            "data_insufficient",
            "conditional_entry",
            "no_condition",
            "hold_observe",
            "reduce_exit",
        } <= states, states
        assert any(item["missing_data_priority"] for item in batch["items"])


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, True),
        ("", True),
        ("on", True),
        ("1", True),
        ("off", False),
        ("0", False),
        ("FALSE", False),
        (" no ", False),
    ],
)
def test_the_batch_setting(raw, expected):
    environ = {} if raw is None else {config.STOCKS_BATCH_ENV: raw}
    assert config.stocks_batch_enabled(environ) is expected


def test_an_unknown_batch_setting_stops_the_api():
    with pytest.raises(ValueError, match=config.STOCKS_BATCH_ENV):
        config.stocks_batch_enabled({config.STOCKS_BATCH_ENV: "maybe"})


# ---- the context's signals: each strategy's newest readable one ----


def _reference_signals(db, ids, as_of):
    """The context's signal read before #1664: every signal, newest kept."""

    query = (
        select(Signal, StrategyVersion)
        .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
        .where(Signal.instrument_id.in_(ids), readable_signal())
    )
    if as_of:
        query = query.where(Signal.signal_date <= as_of)
    result: dict[int, dict[str, int]] = {}
    for signal, version in db.execute(
        query.order_by(desc(Signal.signal_date), desc(Signal.id))
    ).all():
        key = registry_key(version.name)
        if key is not None:
            result.setdefault(signal.instrument_id, {}).setdefault(key, signal.id)
    return result


def test_the_context_keeps_each_strategys_newest_readable_signal(engine):
    days = _sessions(END, SESSIONS)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        stocks = db.scalars(
            select(Instrument)
            .where(Instrument.instrument_type != "index")
            .order_by(Instrument.symbol)
            .limit(3)
        ).all()
        current = db.scalars(
            select(StrategyVersion).where(StrategyVersion.name == "breakout_v3")
        ).all()
        older = StrategyVersion(
            name="breakout_v1", version="1", formula_version="f1", kind="breakout"
        )
        # A second row of the registered strategy (another formula version).
        other_formula = StrategyVersion(
            name="breakout_v3",
            version=current[0].version,
            formula_version="f-other",
            kind="breakout",
        )
        db.add_all([older, other_formula])
        db.flush()
        rows = [
            # stock 0: the superseded version is newest on a day without v3.
            (stocks[0], current[0], days[-10]),
            (stocks[0], older, days[-4]),
            # stock 1: same day, v3 hides v1; an older other-formula row.
            (stocks[1], older, days[-2]),
            (stocks[1], current[0], days[-2]),
            (stocks[1], other_formula, days[-8]),
            # stock 2: a newer other-formula row, and one after the cutoff.
            (stocks[2], current[0], days[-9]),
            (stocks[2], other_formula, days[-6]),
            (stocks[2], current[0], days[-1]),
        ]
        for number, (stock, version, day) in enumerate(rows):
            db.add(
                Signal(
                    signal_key=f"analysis-test-{number}",
                    signal_date=day,
                    instrument_id=stock.id,
                    strategy_version_id=version.id,
                    status="observation",
                    entry_type="breakout",
                    source_report="fixture-bars",
                )
            )
        db.flush()
        ids = [stock.id for stock in stocks]
        as_of = days[-2]
        context = decision._prepare_decision_context(db, as_of, ids)
        got = {
            item_id: {key: signal.id for key, signal in by_key.items()}
            for item_id, by_key in context["signals_by_instrument"].items()
            if by_key
        }
        assert got == _reference_signals(db, ids, as_of)
        versions = {
            item_id: {key: version.id for key, version in by_key.items()}
            for item_id, by_key in context["strategy_versions_by_instrument"].items()
            if by_key
        }
        assert versions == {
            item_id: {
                key: db.get(Signal, signal_id).strategy_version_id
                for key, signal_id in by_key.items()
            }
            for item_id, by_key in got.items()
        }
        db.rollback()


# ---- a bar older than the cutoff: its change from the cutoff's sessions ----


def test_an_older_bar_reads_its_change_without_reading_the_sessions_again(
    engine, monkeypatch
):
    calls = []
    original = decision.verified_taiex_sessions

    def counted(*args, **kwargs):
        calls.append(kwargs.get("end_date"))
        return original(*args, **kwargs)

    monkeypatch.setattr(decision, "verified_taiex_sessions", counted)
    days = _sessions(END, SESSIONS)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        stale = db.scalar(select(Instrument).where(Instrument.symbol == "9102"))
        summary = decision.build_decision_summary(db, stale)
    # 9102 misses the newest five sessions (the fixture's every third stock).
    assert summary["price_as_of"] == days[-6].isoformat()
    assert summary["price_change_status"] == "known"
    assert summary["previous_close"] is not None
    assert calls == [days[-1]]

    # The same change as the sessions read up to the bar's own day.
    monkeypatch.setattr(decision, "verified_taiex_sessions", original)
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        db.info["_decision_taiex_dates"] = {
            days[-6].isoformat(): original(
                db, end_date=days[-6], require_provenance=True, limit=120
            )
        }
        stale = db.scalar(select(Instrument).where(Instrument.symbol == "9102"))
        bar = decision._latest_bar(db, stale.id, days[-1])
        bars = decision._bars(db, stale.id, days[-1])
        alone = decision._verified_adjacent_change(db, stale, bar, bars, days[-1])
    assert alone == (
        summary["previous_close"],
        summary["price_change"],
        summary["price_change_pct"],
        summary["price_change_status"],
    )
