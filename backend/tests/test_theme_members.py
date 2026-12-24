"""Theme member table columns and sorts (#280, UI_COPY_SPEC §8.5)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import candidate_view
from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.domain import CANDIDATE_SCORE_VERSION
from app.models import (
    CandidateRun,
    DailyCandidate,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    Signal,
    ThemeGroup,
)
from worker import pipeline


def _weekdays(end: date, count: int) -> list[date]:
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


T = date(2026, 9, 4)
DAYS = _weekdays(T, 3)
PREVIOUS = DAYS[-2]
GROUP = "ind-cement"
NEW_KEYS = {
    "change",
    "change_pct",
    "change_status",
    "turnover",
    "turnover_status",
    "excess_return_5d",
    "excess_return_20d",
    "candidate_rank",
    "conditional",
    # The action list's tier 3 rule (#277-B).
    "near",
}
# The fields every member row carried before #280.
OLD_KEYS = {
    "id",
    "market",
    "exchange",
    "symbol",
    "name",
    "industry",
    "instrument_type",
    "etf_category",
    "listing_date",
    "is_watchlisted",
    "status",
    "role",
    "confidence",
    "valid_from",
    "valid_to",
    "theme_evidence",
    "latest_bar",
}


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        session.info["strategies"] = pipeline._ensure_strategies(session)
        session.commit()
        yield session
    engine.dispose()


@pytest.fixture
def client(db):
    app = FastAPI()
    app.include_router(router)

    def override():
        yield db

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


def _instrument(db, symbol, *, exchange="TWSE", instrument_type="stock"):
    instrument = Instrument(
        exchange=exchange,
        symbol=symbol,
        name=f"名{symbol}",
        instrument_type=instrument_type,
        status="active",
    )
    db.add(instrument)
    db.flush()
    return instrument


def _bar(
    db,
    instrument,
    day,
    close,
    *,
    turnover=None,
    status="available",
    source="fixture-bars",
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
            volume=1000,
            turnover=0 if turnover is None else turnover,
            turnover_status=status,
            source=source,
        )
    )


def _signal(db, instrument, *, status="conditional", quality="complete"):
    version = db.info["strategies"]["breakout_v3"]
    row = Signal(
        signal_key=f"analysis-{instrument.symbol}-{T.isoformat()}-breakout",
        signal_date=T,
        instrument_id=instrument.id,
        strategy_version_id=version.id,
        status=status,
        data_quality=quality,
        entry_type="breakout",
        breakout_price=100.0,
        invalid_price=95.0,
        target_1=110.0,
        source_report="fixture-bars",
        rule_evidence_json={"inputs": {}, "actionable": status == "conditional"},
    )
    db.add(row)
    db.flush()
    return row


def _member_return(instrument, five, twenty):
    return {
        "instrument_id": instrument.id,
        "exchange": instrument.exchange,
        "symbol": instrument.symbol,
        "excess_return_5d": five,
        "excess_return_20d": twenty,
    }


def _seed(db, *, score_date=T):
    """Five cement members, each exercising one blank rule.

    1100 E: change known (-1%), turnover 10 億 (ties D), conditional, not a candidate.
    1101 A: change known (+2%), turnover 50 億, candidate #1.
    1102 B: previous bar from another source (unverified), turnover unavailable.
    1103 C: no bar on T (latest is the previous session): stale.
    1104 D: no bar on the previous session while its source has bars that day
    (no_previous_close), not in member_returns.
    """

    # TAIEX sessions; a ``twse_fixture`` source counts as verified.
    index = _instrument(db, "TAIEX", instrument_type="index")
    for day in DAYS:
        db.add(
            MarketBar(
                instrument_id=index.id,
                trading_date=day,
                open=20000.0,
                high=20000.0,
                low=20000.0,
                close=20000.0,
                adj_close=20000.0,
                source="twse_fixture",
            )
        )
    db.add(
        IngestionRun(
            run_type="collect",
            source="official",
            run_date=T,
            status="success",
            data_as_of=T.isoformat(),
        )
    )
    e, a, b, c, d = (
        _instrument(db, symbol) for symbol in ("1100", "1101", "1102", "1103", "1104")
    )
    _bar(db, e, PREVIOUS, 100.0, turnover=8e8)
    _bar(db, e, T, 99.0, turnover=1e9)
    _bar(db, a, PREVIOUS, 100.0, turnover=4e9)
    _bar(db, a, T, 102.0, turnover=5e9)
    _bar(db, b, PREVIOUS, 50.0, turnover=1e8, source="tpex")
    _bar(db, b, T, 50.0, turnover=0, status="unavailable")
    _bar(db, c, DAYS[0], 81.0, turnover=3e8)
    _bar(db, c, PREVIOUS, 80.0, turnover=2e8)
    _bar(db, d, DAYS[0], 72.0, turnover=6e8)
    _bar(db, d, T, 70.0, turnover=1e9)
    db.add(
        ThemeGroup(
            id=GROUP, name=GROUP, display_name_zh="水泥", group_type="official_industry"
        )
    )
    db.flush()
    for instrument in (e, a, b, c, d):
        db.add(
            GroupMembership(
                group_id=GROUP, instrument_id=instrument.id, valid_from=DAYS[0]
            )
        )
    db.add(
        GroupDailyScore(
            group_id=GROUP,
            trading_date=score_date,
            score=70.0,
            rank=1,
            data_quality="complete",
            eligible_members=4,
            details_json={
                "board": "industry",
                "member_return_identity_version": "instrument-id-v1",
                "member_returns": [
                    _member_return(e, 0.0, 0.05),
                    _member_return(a, 0.03, 0.1),
                    _member_return(b, -0.01, None),
                    _member_return(c, 0.01, 0.2),
                ],
            },
        )
    )
    _signal(db, e)
    candidate_signal = _signal(db, a)
    _signal(db, d, status="observation")
    run = CandidateRun(
        trading_date=T, score_version=CANDIDATE_SCORE_VERSION, candidate_count=1
    )
    db.add(run)
    db.flush()
    db.add(
        DailyCandidate(
            candidate_run_id=run.id,
            trading_date=T,
            instrument_id=a.id,
            signal_id=candidate_signal.id,
            strategy="breakout_v3",
            score_version=CANDIDATE_SCORE_VERSION,
            total_score=0.8,
            weight_coverage=1.0,
            rank=1,
            data_as_of=T,
        )
    )
    db.commit()


def _members(client, **params):
    response = client.get(
        f"/api/themes/{GROUP}/members", params={"page_size": 30, **params}
    )
    assert response.status_code == 200
    return response.json()


def _by_symbol(body):
    return {item["symbol"]: item for item in body["items"]}


@pytest.mark.parametrize(
    ("sort", "order"),
    [
        # null last, equal values by symbol (E and D both have 10 億).
        ("turnover", ["1101", "1100", "1104", "1102", "1103"]),
        ("change_pct", ["1101", "1100", "1102", "1103", "1104"]),
        ("return_5d", ["1101", "1103", "1100", "1102", "1104"]),
        ("return_20d", ["1103", "1101", "1100", "1102", "1104"]),
        ("price", ["1101", "1100", "1103", "1104", "1102"]),
        ("name", ["1100", "1101", "1102", "1103", "1104"]),
        ("symbol", ["1100", "1101", "1102", "1103", "1104"]),
    ],
)
def test_every_sort_puts_null_last_and_breaks_ties_by_symbol(db, client, sort, order):
    _seed(db)
    body = _members(client, sort=sort)
    assert [item["symbol"] for item in body["items"]] == order
    assert body["meta"]["sort"] == sort


def test_price_puts_a_member_without_a_close_last(db, client):
    _seed(db)
    # market_bars.close is NOT NULL: a member without a close has no bar at all.
    lonely = _instrument(db, "1000")
    db.add(GroupMembership(group_id=GROUP, instrument_id=lonely.id, valid_from=DAYS[0]))
    db.commit()
    items = _members(client, sort="price")["items"]
    assert [item["symbol"] for item in items] == [
        "1101",
        "1100",
        "1103",
        "1104",
        "1102",
        "1000",
    ]
    assert items[-1]["latest_bar"] is None


def test_a_sorted_page_continues_the_same_order(db, client):
    _seed(db)
    second = _members(client, sort="turnover", page=2, page_size=2)
    assert [item["symbol"] for item in second["items"]] == ["1104", "1102"]
    assert second["meta"]["total"] == 5


def test_change_turnover_and_relative_returns_of_each_member(db, client):
    _seed(db)
    body = _members(client, sort="symbol")
    rows = _by_symbol(body)
    assert body["members_as_of"] == T.isoformat()
    a = rows["1101"]
    assert a["change"] == pytest.approx(2.0)
    assert a["change_pct"] == pytest.approx(0.02)
    assert a["change_status"] == "known"
    assert (a["turnover"], a["turnover_status"]) == (5e9, "available")
    assert (a["excess_return_5d"], a["excess_return_20d"]) == (0.03, 0.1)
    assert (a["candidate_rank"], a["conditional"]) == (1, True)
    e = rows["1100"]
    assert e["change_pct"] == pytest.approx(-0.01)
    assert (e["candidate_rank"], e["conditional"]) == (None, True)
    assert rows["1104"]["conditional"] is False  # an observation is not a condition


def test_previous_bar_from_another_source_is_unverified(db, client):
    _seed(db)
    row = _by_symbol(_members(client))["1102"]
    assert row["latest_bar"]["date"] == T.isoformat()
    assert (row["change"], row["change_pct"], row["change_status"]) == (
        None,
        None,
        "unverified",
    )


def test_no_close_on_a_previous_session_its_source_has_bars_for(db, client):
    # #465: the exchange published the previous session (other fixture-bars stocks
    # have bars) but gave this stock no close (no trade or suspended): the change is
    # not computed and says why, instead of 待核實. No earlier close stands in.
    _seed(db)
    row = _by_symbol(_members(client))["1104"]
    assert row["latest_bar"]["date"] == T.isoformat()
    assert (row["change"], row["change_pct"], row["change_status"]) == (
        None,
        None,
        "no_previous_close",
    )


@pytest.mark.parametrize(
    ("listing_date", "status"),
    [
        # #475: listed on T, so the previous session is before its first day.
        (T, "first_trading_day"),
        # Listed between the two sessions (a non-trading listing day).
        (PREVIOUS + timedelta(days=1), "first_trading_day"),
        # Listed by the previous session: it could have traded and did not.
        (PREVIOUS, "no_previous_close"),
        (None, "no_previous_close"),
    ],
)
def test_a_new_listing_is_not_a_stock_without_a_previous_close(
    db, client, listing_date, status
):
    _seed(db)
    d = db.scalar(select(Instrument).where(Instrument.symbol == "1104"))
    d.listing_date = listing_date
    db.commit()
    row = _by_symbol(_members(client))["1104"]
    assert (row["change"], row["change_pct"], row["change_status"]) == (
        None,
        None,
        status,
    )
    # The stock page header reads the same status from the bars API (#475).
    bars = client.get("/api/stocks/TWSE/1104/bars").json()
    assert bars["latest_change"]["trading_date"] == T.isoformat()
    assert bars["latest_change"]["change_status"] == status
    assert bars["latest_change"]["change"] is None


def test_the_bars_api_reports_the_latest_change_like_the_member_table(db, client):
    _seed(db)
    rows = _by_symbol(_members(client))
    for symbol in ("1100", "1101", "1102", "1104"):
        latest = client.get(f"/api/stocks/TWSE/{symbol}/bars").json()["latest_change"]
        assert latest["trading_date"] == T.isoformat()
        assert latest["change_status"] == rows[symbol]["change_status"]
        assert latest["change"] == rows[symbol]["change"]
    # The weekly payload has no header change.
    week = client.get("/api/stocks/TWSE/1101/bars", params={"interval": "week"})
    assert week.json()["latest_change"] is None


def test_a_previous_session_missing_for_the_whole_source_stays_unverified(db, client):
    # Nothing of 1104's source on the previous session is a collection gap, not a
    # stock without a close.
    _seed(db)
    lone = _instrument(db, "1105")
    _bar(db, lone, DAYS[0], 30.0, source="tpex-gap")
    _bar(db, lone, T, 31.0, source="tpex-gap")
    db.add(GroupMembership(group_id=GROUP, instrument_id=lone.id, valid_from=DAYS[0]))
    db.commit()
    row = _by_symbol(_members(client))["1105"]
    assert (row["change"], row["change_status"]) == (None, "unverified")


def test_unavailable_turnover_is_null_even_when_stored_as_zero(db, client):
    _seed(db)
    b = _by_symbol(_members(client))["1102"]
    assert b["latest_bar"]["turnover"] == 0
    assert (b["turnover"], b["turnover_status"]) == (None, "unavailable")


def test_a_member_whose_latest_bar_is_older_than_members_as_of(db, client):
    _seed(db)
    c = _by_symbol(_members(client))["1103"]
    assert c["latest_bar"]["date"] == PREVIOUS.isoformat()  # the bar's own date
    assert c["latest_bar"]["close"] == 80.0
    assert (c["change"], c["change_pct"], c["change_status"]) == (None, None, "missing")
    assert (c["turnover"], c["turnover_status"]) == (None, "missing")
    # Relative returns come from the day's group score, not the bar.
    assert (c["excess_return_5d"], c["excess_return_20d"]) == (0.01, 0.2)


def test_a_bar_after_members_as_of_is_not_the_latest_bar(db, client):
    """``latest_bars`` stops at the day the page is of (#1869)."""

    _seed(db)
    member = db.scalar(select(Instrument).where(Instrument.symbol == "1101"))
    _bar(db, member, T + timedelta(days=3), 120.0, turnover=9e9)
    db.commit()
    row = _by_symbol(_members(client))["1101"]
    assert (row["latest_bar"]["date"], row["latest_bar"]["close"]) == (
        T.isoformat(),
        102.0,
    )
    assert (row["change_pct"], row["turnover"]) == (0.02, 5e9)


def test_a_member_outside_member_returns_has_no_relative_return(db, client):
    _seed(db)
    rows = _by_symbol(_members(client))
    assert (rows["1104"]["excess_return_5d"], rows["1104"]["excess_return_20d"]) == (
        None,
        None,
    )
    assert rows["1102"]["excess_return_20d"] is None


def test_relative_returns_only_come_from_the_score_of_members_as_of(db, client):
    _seed(db, score_date=PREVIOUS)
    rows = _by_symbol(_members(client))
    assert {
        (row["excess_return_5d"], row["excess_return_20d"]) for row in rows.values()
    } == {(None, None)}


def test_existing_member_fields_are_kept(db, client):
    _seed(db)
    items = _members(client)["items"]
    assert all(set(item) == OLD_KEYS | NEW_KEYS for item in items)


def test_candidates_and_members_share_one_adjacent_change_rule(db, client):
    _seed(db)
    member = _by_symbol(_members(client))["1101"]
    market = client.get("/api/candidates").json()["items"][0]["market"]
    assert {key: market[key] for key in ("change", "change_pct", "change_status")} == {
        key: member[key] for key in ("change", "change_pct", "change_status")
    }
    from app import market_change

    assert candidate_view.adjacent_change is market_change.adjacent_change


PRODUCTION_SIGNAL_INDEXES = (
    ("ix_signals_status", "status"),
    ("ix_signals_signal_key", "signal_key"),
    ("ix_signals_signal_date", "signal_date"),
    ("ix_signals_instrument_date", "instrument_id, signal_date"),
)


def _sqlite_steps(db, call):
    """SQLite's own instruction count while CALL runs, in tens: work, not time."""

    connection = db.connection().connection.driver_connection
    ticks = [0]

    def tick():
        ticks[0] += 1
        return 0

    connection.set_progress_handler(tick, 10)
    try:
        call()
    finally:
        connection.set_progress_handler(None, 0)
    return ticks[0]


def test_the_work_does_not_grow_with_the_signals_of_other_days(db, client):
    """The page needs one day's signals; it used to read those of every day (#1866).

    SQLite took the status index and read 316 MB of stored observations a
    request, 14 seconds on the production site once they had left the memory.
    Its two choices cost about the same, so the order the indexes were made in
    decides; a new database has another order than the production one, copied here.
    """

    _seed(db)
    for name, columns in PRODUCTION_SIGNAL_INDEXES:
        db.execute(text(f"DROP INDEX {name}"))
    for name, columns in PRODUCTION_SIGNAL_INDEXES:
        db.execute(text(f"CREATE INDEX {name} ON signals ({columns})"))
    others = [_instrument(db, f"{5000 + n}") for n in range(200)]
    db.add_all(
        GroupMembership(group_id=GROUP, instrument_id=item.id, valid_from=DAYS[0])
        for item in others
    )
    db.commit()
    before_body = _members(client)
    before = _sqlite_steps(db, lambda: _members(client))
    version = db.info["strategies"]["breakout_v3"]
    db.add_all(
        Signal(
            signal_key=f"analysis-{item.symbol}-{T - timedelta(days=back)}-breakout",
            signal_date=T - timedelta(days=back),
            instrument_id=item.id,
            strategy_version_id=version.id,
            status=status,
            data_quality="complete",
            entry_type="breakout",
            source_report="fixture-bars",
            rule_evidence_json={},
        )
        for item, status in zip(others, ["observation", "conditional"] * 100)
        for back in range(1, 11)
    )
    db.commit()
    after = _sqlite_steps(db, lambda: _members(client))
    assert _members(client) == before_body
    # 2,000 rows more; a few steps of index depth at most, not one per row.
    assert after - before < 100, (before, after)


def test_the_statement_count_does_not_grow_with_the_members(db, client):
    """Two reads per member were 418 of the largest theme's 432 statements (#1866)."""

    _seed(db)
    _members(client)  # what a session reads once (the TAIEX sessions) is not counted
    sent = []

    def before(_conn, _cursor, statement, _parameters, _context, _many):
        sent.append(statement)

    event.listen(db.get_bind(), "before_cursor_execute", before)
    try:
        _members(client)
        few, sent[:] = len(sent), []
        for n in range(20):
            item = _instrument(db, f"{5000 + n}")
            _bar(db, item, PREVIOUS, 100.0)
            _bar(db, item, T, 101.0)
            db.add(
                GroupMembership(
                    group_id=GROUP, instrument_id=item.id, valid_from=DAYS[0]
                )
            )
        db.commit()
        sent.clear()
        body = _members(client)
    finally:
        event.remove(db.get_bind(), "before_cursor_execute", before)
    assert body["meta"]["total"] == 25
    assert _by_symbol(body)["5000"]["change_pct"] == pytest.approx(0.01)
    assert len(sent) == few, (few, len(sent))
