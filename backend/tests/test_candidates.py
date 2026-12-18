"""Daily candidate list (candidate_score_v1) on an in-memory SQLite database."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import date, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api import get_db, router
from app.db import Base, enable_sqlite_foreign_keys
from app.domain import (
    CANDIDATE_SCORE,
    CANDIDATE_SCORE_V1,
    CANDIDATE_SCORE_V2,
    CANDIDATE_SCORE_V3,
    CANDIDATE_SCORE_V4,
    CANDIDATE_SCORE_V5,
    CANDIDATE_SCORE_V6,
    CANDIDATE_SCORE_V7,
    CANDIDATE_SCORE_VERSION,
    weighted_available_mean,
)
from app.liquidity import LIQUIDITY_WINDOW_SESSIONS, SHARES_PER_LOT
from app.strategies import REGISTRY
from app.models import (
    CandidateRun,
    ChipSnapshot,
    DailyCandidate,
    GroupDailyScore,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    NewsItem,
    NewsLlmResult,
    NoTradeDay,
    RawPayload,
    Signal,
    ThemeGroup,
)
from worker import news_llm, pipeline
from worker.candidates import _chip_inputs, _news_inputs, compute_daily_candidates


def _weekdays(end: date, count: int) -> list[date]:
    days, cursor = [], end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


T = date(2026, 9, 4)
DAYS = _weekdays(T, 25)
CLOSE = 100.0
# Daily volume in shares: 1,500 lots, above candidate_score_v6's 1,000-lot
# liquidity floor (#490).
VOLUME = 1_500_000
# ``stock``'s flows are per 1,000 shares of daily volume, so the flow ratios
# the tests assert read as they did when the fixture volume was 1,000 shares.
FLOW_SCALE = VOLUME / 1000
NEWS_PROMPT_VERSION = CANDIDATE_SCORE["components"]["news_sentiment"][
    "llm_prompt_version"
]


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


def stock(
    db,
    symbol,
    *,
    exchange="TWSE",
    instrument_type="stock",
    volume=VOLUME,
    flow=(10.0, 10.0, 0.0),
    margin=(1000.0, 1000.0),
    chips=True,
):
    # The liquidity floor walks the verified TAIEX sessions.
    taiex(db)
    instrument = Instrument(
        exchange=exchange,
        symbol=symbol,
        name=f"名{symbol}",
        instrument_type=instrument_type,
        status="active",
    )
    db.add(instrument)
    db.flush()
    for day in DAYS:
        db.add(
            MarketBar(
                instrument_id=instrument.id,
                trading_date=day,
                open=CLOSE,
                high=CLOSE + 1,
                low=CLOSE - 1,
                close=CLOSE,
                adj_close=CLOSE,
                volume=volume,
                turnover=CLOSE * volume,
                source="fixture-bars",
            )
        )
        if chips:
            db.add(
                ChipSnapshot(
                    instrument_id=instrument.id,
                    trading_date=day,
                    foreign_buy=flow[0] * FLOW_SCALE,
                    trust_buy=flow[1] * FLOW_SCALE,
                    dealer_buy=flow[2] * FLOW_SCALE,
                    margin_balance=margin[1] if day == T else margin[0],
                    source="fixture-chips",
                )
            )
    db.flush()
    return instrument


def signal(
    db,
    instrument,
    strategy="breakout_v3",
    *,
    status="conditional",
    volume_ratio=1.5,
    distance=0.01,
    invalid=98.0,
    target_1=103.2,
    day=T,
    evidence=True,
    actionable_flag=True,
):
    breakout = strategy == "breakout_v3"
    prior_volume = VOLUME / volume_ratio
    inputs = (
        {
            "prior_20_volumes": [prior_volume] * 20,
            "prior_20_highs": [CLOSE / (1 + distance)] * 20,
            "ma20": CLOSE / (1 + distance),
        }
        if evidence
        else {}
    )
    version = db.info["strategies"][strategy]
    row = Signal(
        signal_key=f"analysis-{instrument.exchange}-{instrument.symbol}-{day.isoformat()}-{strategy}-{version.version}",
        signal_date=day,
        instrument_id=instrument.id,
        strategy_version_id=version.id,
        status=status,
        entry_type="breakout" if breakout else "pullback",
        breakout_price=CLOSE if breakout else None,
        reference_entry=None if breakout else CLOSE,
        pullback_low=None if breakout else 99.0,
        pullback_high=None if breakout else 101.0,
        invalid_price=invalid,
        target_1=target_1,
        target_2=106.0,
        source_report="fixture-bars",
        # analyze sets the flag on T; evaluate later moves only the status.
        rule_evidence_json={"inputs": inputs, "actionable": status == "conditional"}
        if actionable_flag
        else {"inputs": inputs},
    )
    db.add(row)
    db.flush()
    return row


def group(
    db, group_id, members, *, rank, board="industry", quality="complete", eligible=3
):
    group_type = "official_industry" if board == "industry" else "theme"
    db.add(
        ThemeGroup(
            id=group_id,
            name=group_id,
            display_name_zh=f"群{group_id}",
            group_type=group_type,
        )
    )
    db.flush()
    for instrument in members:
        db.add(
            GroupMembership(
                group_id=group_id, instrument_id=instrument.id, valid_from=DAYS[0]
            )
        )
    db.add(
        GroupDailyScore(
            group_id=group_id,
            trading_date=T,
            score=80.0 - rank,
            rank=rank,
            data_quality=quality,
            eligible_members=eligible,
            details_json={
                "benchmark": "TAIEX",
                "leaderboard": "equity",
                "board": board,
            },
        )
    )
    db.flush()


def news_run(db, day=T, status="success"):
    db.add(
        IngestionRun(
            run_type="news", source="fixture-news", run_date=day, status=status
        )
    )
    db.flush()


def news(
    db,
    symbols,
    direction,
    *,
    published=None,
    event_date=None,
    key=None,
    prompt_version=NEWS_PROMPT_VERSION,
):
    published = published or datetime(2026, 9, 4, 2, 0)  # 10:00 Taipei on T
    item = NewsItem(
        canonical_key=key or f"news-{len(db.scalars(select(NewsItem)).all())}",
        source_name="fixture",
        title="標題",
        published_at=None if event_date else published,
        event_date=event_date,
        display_time=datetime.combine(event_date, datetime.min.time())
        if event_date
        else published,
        time_basis="event_date" if event_date else "published",
        time_precision="date" if event_date else "datetime",
        time_consistency="verified",
        symbols_json=symbols,
    )
    db.add(item)
    db.flush()
    if direction is not None:
        db.add(
            NewsLlmResult(
                news_item_id=item.id,
                prompt_version=prompt_version,
                llm_input_hash="x" * 64,
                llm_status="done",
                ai_impact_direction=direction,
            )
        )
        db.flush()
    return item


def rows(db):
    return db.scalars(select(DailyCandidate).order_by(DailyCandidate.rank)).all()


V3_SHA256 = "2995cb22b87ff998ace16c66174aaf6b4cc4850a8d1764898eb252a688cc244e"
V4_SHA256 = "3a9eaf719381644a8cd465b23933007df73226cfb2f03ca4371d78a3727496f1"
V5_SHA256 = "8ca355cd2eb7a93a0051b7c3e5ca7ac9683e8267e151eb58e623d44c9d5104b0"
V6_SHA256 = "e67b016648af677ed44f5ccd79f738046c83fe44f48ebe409af9101dcfd9b725"
V7_SHA256 = "4feff2bf7ca87ab689ce9125da9bb6b728757808e3113ebb86b88423680823f5"


def _snapshot_sha256(config):
    snapshot = json.dumps(config, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()


def test_config_snapshot_is_pinned_and_weights_sum_to_one():
    """Changing candidate_score_v1 without a new version must fail here."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V1) == (
        "bf477ab5a61bb4aa8c1d6962ebe19d21b4c608083fe3593b718dbbc429a262c8"
    )
    assert CANDIDATE_SCORE_V1["name"] == "candidate_score_v1"
    assert sum(CANDIDATE_SCORE_V1["weights"].values()) == pytest.approx(1.0)
    assert CANDIDATE_SCORE_V1["weights"] == {
        "technical": 0.35,
        "chips": 0.30,
        "group": 0.20,
        "news_sentiment": 0.15,
    }
    for name in ("technical", "chips"):
        items = CANDIDATE_SCORE_V1["components"][name]["items"]
        assert sum(item["weight"] for item in items.values()) == pytest.approx(1.0)
    assert (
        CANDIDATE_SCORE_V1["components"]["technical"]["items"]["risk_reward"]["weight"]
        == 0.0
    )


def test_v2_differs_from_v1_only_in_its_name_and_news_prompt():
    """Changing candidate_score_v2 without a new version must fail here (#262)."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V2) == (
        "461c472b405da8aa2609ec7c850fa3890faa89f838a8a08a2d99ff8fc3f964d3"
    )
    expected = copy.deepcopy(CANDIDATE_SCORE_V1)
    expected["name"] = "candidate_score_v2"
    expected["components"]["news_sentiment"]["llm_prompt_version"] = "news_v2"
    assert CANDIDATE_SCORE_V2 == expected


def test_v3_differs_from_v2_only_in_its_name_and_strategy_names():
    """Changing candidate_score_v3 without a new version must fail here (#392)."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V3) == V3_SHA256
    expected = copy.deepcopy(CANDIDATE_SCORE_V2)
    expected["name"] = "candidate_score_v3"
    expected["pool"]["strategies"] = ["breakout_v2", "pullback_v2"]
    technical = expected["components"]["technical"]["items"]
    technical["volume_ratio"]["better"] = {
        "breakout_v2": "higher",
        "pullback_v2": "lower",
    }
    technical["distance"]["formula"] = {
        "breakout_v2": "close[T]/max(high[T-20:T-1])-1",
        "pullback_v2": "abs(close[T]/MA20[T]-1)",
    }
    assert CANDIDATE_SCORE_V3 == expected


def test_v4_differs_from_v3_only_in_its_name_and_news_prompt():
    """Changing candidate_score_v4 without a new version must fail here (#413)."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V4) == V4_SHA256
    expected = copy.deepcopy(CANDIDATE_SCORE_V3)
    expected["name"] = "candidate_score_v4"
    expected["components"]["news_sentiment"]["llm_prompt_version"] = "news_v3"
    assert CANDIDATE_SCORE_V4 == expected


def test_v5_differs_from_v4_only_in_its_name_and_strategy_names():
    """Changing candidate_score_v5 without a new version must fail here (#404)."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V5) == V5_SHA256
    expected = copy.deepcopy(CANDIDATE_SCORE_V4)
    expected["name"] = "candidate_score_v5"
    expected["pool"]["strategies"] = ["breakout_v3", "pullback_v3"]
    technical = expected["components"]["technical"]["items"]
    technical["volume_ratio"]["better"] = {
        "breakout_v3": "higher",
        "pullback_v3": "lower",
    }
    technical["distance"]["formula"] = {
        "breakout_v3": "close[T]/max(high[T-20:T-1])-1",
        "pullback_v3": "abs(close[T]/MA20[T]-1)",
    }
    assert CANDIDATE_SCORE_V5 == expected


def test_v6_differs_from_v5_only_in_its_name_and_liquidity_floor():
    """Changing candidate_score_v6 without a new version must fail here (#490)."""

    assert _snapshot_sha256(CANDIDATE_SCORE_V6) == V6_SHA256
    expected = copy.deepcopy(CANDIDATE_SCORE_V5)
    expected["name"] = "candidate_score_v6"
    expected["pool"]["liquidity"] = {
        "metric": "average_volume_lots_20d",
        "minimum_lots": 1000,
        "shares_per_lot": 1000,
        "window_sessions": 20,
        "sessions": "verified_taiex_sessions_to_T_inclusive",
        "suspended_session": "skipped_not_counted",
        "no_trade_day": "zero_lots_from_official_no_trade_row",
        "missing_session_or_volume": "excluded_liquidity_data_missing",
        "below_minimum": "excluded_low_volume",
    }
    assert CANDIDATE_SCORE_V6 == expected
    # The pool was the registry of its day (#404, #580 replaced pullback_v3).
    assert CANDIDATE_SCORE_V6["pool"]["strategies"] == ["breakout_v3", "pullback_v3"]
    # The rule's constants are the configuration's.
    floor = CANDIDATE_SCORE_V6["pool"]["liquidity"]
    assert floor["shares_per_lot"] == SHARES_PER_LOT
    assert floor["window_sessions"] == LIQUIDITY_WINDOW_SESSIONS


def test_v7_differs_from_v6_only_in_its_name_and_pullback_strategy():
    """Changing candidate_score_v7 without a new version must fail here (#580)."""

    assert CANDIDATE_SCORE is CANDIDATE_SCORE_V7
    assert CANDIDATE_SCORE["name"] == CANDIDATE_SCORE_VERSION == "candidate_score_v7"
    assert _snapshot_sha256(CANDIDATE_SCORE_V7) == V7_SHA256
    expected = copy.deepcopy(CANDIDATE_SCORE_V6)
    expected["name"] = "candidate_score_v7"
    expected["pool"]["strategies"] = ["breakout_v3", "pullback_v4"]
    technical = expected["components"]["technical"]["items"]
    technical["volume_ratio"]["better"] = {
        "breakout_v3": "higher",
        "pullback_v4": "lower",
    }
    technical["distance"]["formula"] = {
        "breakout_v3": "close[T]/max(high[T-20:T-1])-1",
        "pullback_v4": "abs(close[T]/MA20[T]-1)",
    }
    # The RR item still carries no weight (#580 decision 6745091777).
    assert technical["risk_reward"]["weight"] == 0.0
    assert CANDIDATE_SCORE_V7 == expected
    # The pool is the registry: every registered strategy, nothing else.
    assert CANDIDATE_SCORE_V7["pool"]["strategies"] == list(REGISTRY)


def test_score_reads_the_news_prompt_version_the_news_llm_writes():
    """A news prompt upgrade without a score version would leave news unscored.

    The config may name an equivalent version: candidate_score_v7 names
    news_v3 and reads news_v4, which only drops the theme candidates (#676).
    """

    configured = CANDIDATE_SCORE["components"]["news_sentiment"]["llm_prompt_version"]
    assert news_llm.PROMPT_VERSION in news_llm.read_versions(configured)


def test_news_v4_directions_count_under_the_news_v3_config(db):
    # #676: after the switch the news LLM writes news_v4 only.
    assert NEWS_PROMPT_VERSION == "news_v3"
    instrument = stock(db, "1101")
    news_run(db)
    news(db, ["1101"], "positive")
    news(db, ["1101"], "negative", prompt_version="news_v4")
    news(db, ["1101"], "positive", prompt_version="news_v2")

    stats, summary = _news_inputs(db, T, [instrument], CANDIDATE_SCORE)

    counts = stats[instrument.id]
    assert (counts["linked"], counts["positive"], counts["negative"]) == (3, 1, 1)
    assert counts["unscored"] == 1  # news_v2 is not read
    assert summary["llm_scored_items"] == 2
    assert summary["llm_prompt_version"] == "news_v3"


def test_weighted_mean_renormalizes_without_filling_zero():
    weights = {"a": 0.5, "b": 0.3, "c": 0.2}
    assert weighted_available_mean({"a": 1.0, "b": None, "c": 0.0}, weights) == (
        pytest.approx(0.5 / 0.7),
        pytest.approx(0.7),
    )
    assert weighted_available_mean({"a": None, "b": None, "c": None}, weights) == (
        None,
        0.0,
    )
    # A zero-weight item never contributes or counts as coverage.
    assert weighted_available_mean({"a": 0.2, "z": 1.0}, {"a": 1.0, "z": 0.0}) == (
        0.2,
        1.0,
    )


def test_components_percentiles_nulls_and_total(db):
    a = stock(db, "1101", flow=(30.0, 20.0, 0.0), margin=(1000.0, 900.0))
    b = stock(db, "1102", flow=(5.0, -1.0, 0.0), margin=(1000.0, 1100.0))
    c = stock(db, "1103", flow=(-5.0, 0.0, 0.0), margin=(1000.0, 1000.0))
    stock(db, "1104", chips=False)  # in the market population with null chips
    signal(db, a, volume_ratio=2.0, distance=0.01)
    signal(db, b, volume_ratio=1.5, distance=0.03)
    signal(db, c, volume_ratio=1.2, distance=0.02)
    group(db, "ind-1", [a], rank=1)
    group(db, "ind-2", [b], rank=2)
    group(db, "ind-3", [], rank=3)
    news_run(db)
    news(db, ["TWSE:1101"], "positive")
    news(db, ["1101"], "positive", event_date=T - timedelta(days=2))
    news(db, ["1102"], "negative")
    news(db, ["1102"], "unknown")
    news(db, ["1103"], None)  # not yet judged by the LLM
    news(
        db, ["1101"], "positive", published=datetime(2026, 9, 1, 15, 0)
    )  # 23:00 Taipei on T-3: outside
    db.commit()

    result = compute_daily_candidates(db, T)
    assert result["status"] == "success" and result["candidate_count"] == 3
    first, second, third = rows(db)
    assert [first.instrument_id, second.instrument_id, third.instrument_id] == [
        a.id,
        b.id,
        c.id,
    ]

    tech = first.components_json["technical"]
    assert (
        tech["items"]["volume_ratio"]["percentile"] == 1.0
    )  # highest of three breakouts
    assert (
        tech["items"]["distance"]["percentile"] == 1.0
    )  # closest above the prior high
    assert tech["items"]["risk_reward"]["value"] == pytest.approx(1.6)
    assert (
        tech["score"] == 1.0 and tech["inference"] is False and tech["population"] == 3
    )

    chips = first.components_json["chips"]
    assert chips["items"]["institutional_flow_5d"]["value"] == pytest.approx(
        5 * 50 / 1000
    )
    assert chips["items"]["institutional_flow_20d"]["value"] == pytest.approx(
        20 * 50 / 1000
    )
    assert chips["items"]["margin_change_5d"]["value"] == pytest.approx(-0.1)
    assert chips["items"]["institutional_flow_5d"]["percentile"] == 1.0
    assert (
        chips["population"]["institutional_flow_5d"] == 3
    )  # 1104 has no chips: null, not zero
    assert chips["score"] == 1.0

    sentiment = first.components_json["news_sentiment"]
    assert sentiment["inference"] is True
    assert sentiment["items"]["net_direction"]["value"] == 2.0
    assert sentiment["counts"] == {
        "linked": 2,
        "positive": 2,
        "negative": 0,
        "mixed": 0,
        "unscored": 0,
    }
    assert sentiment["instruments_with_news"] == 3
    second_news = second.components_json["news_sentiment"]
    assert (
        second_news["counts"]["negative"] == 1
        and second_news["counts"]["unscored"] == 1
    )
    assert second_news["items"]["net_direction"]["value"] == -1.0
    # No linked news is a valid zero once collection succeeded; mid-rank for ties.
    assert (
        third.components_json["news_sentiment"]["items"]["net_direction"]["value"]
        == 0.0
    )

    assert first.components_json["group"]["score"] == 1.0
    assert first.components_json["group"]["source"] == {
        "group_id": "ind-1",
        "name": "群ind-1",
        "board": "industry",
        "rank": 1,
        "board_size": 3,
    }
    assert second.components_json["group"]["score"] == 0.5
    assert third.components_json["group"]["score"] is None
    assert third.components_json["group"]["null_reason"] == "no_qualified_group"
    # group is null for the third, so its total renormalizes over 0.80.
    assert third.weight_coverage == pytest.approx(0.80)
    expected = (
        sum(
            third.components_json[key]["score"] * CANDIDATE_SCORE_V1["weights"][key]
            for key in ("technical", "chips", "news_sentiment")
        )
        / 0.80
    )
    assert third.total_score == pytest.approx(expected, abs=1e-6)
    assert first.weight_coverage == 1.0 and first.total_score == pytest.approx(
        (0.35 * 1 + 0.30 * 1 + 0.20 * 1 + 0.15 * 1.0), abs=1e-6
    )

    texts = [reason["text"] for reason in first.reasons_json]
    assert texts[:2] == ["突破 20 日高點，量比 2.0", "外資＋投信 5 日淨買超"]
    assert "所屬產業「群ind-1」熱度第 1" in texts
    assert len(first.reasons_json) == CANDIDATE_SCORE_V1["max_reasons"]
    news_reason = [
        reason for reason in first.reasons_json if reason["code"] == "news_positive_3d"
    ]
    assert all(reason["inference"] for reason in news_reason)
    assert not [
        reason for reason in second.reasons_json if reason["code"] == "news_positive_3d"
    ]
    # Trust sold, so only the three-institution total qualifies; ratios read as multiples.
    assert "三大法人 5 日淨買超，約 20 日均量的 0.02 倍" in [
        reason["text"] for reason in second.reasons_json
    ]


def test_chip_inputs_match_the_strategy_functions(db):
    instrument = stock(db, "2330", flow=(12.0, -3.0, 4.0), margin=(800.0, 840.0))
    db.commit()
    raw = _chip_inputs(db, instrument.id, T)
    assert raw["institutional_flow_5d"] == pytest.approx(
        pipeline._strategy_institutional_flow_to_average_volume_ratio(
            db, instrument.id, T
        )
    )
    assert raw["margin_change_5d"] == pytest.approx(
        pipeline._margin_change_ratio(db, instrument.id, T)
    )
    # An older session never stands in for the trading date.
    assert (
        _chip_inputs(db, instrument.id, T + timedelta(days=3))["institutional_flow_5d"]
        is None
    )


def test_news_component_is_null_without_a_news_collection_run(db):
    a = stock(db, "1101")
    signal(db, a)
    group(db, "ind-1", [a], rank=1)
    news(db, ["1101"], "positive")
    db.commit()
    compute_daily_candidates(db, T)
    (row,) = rows(db)
    sentiment = row.components_json["news_sentiment"]
    assert (
        sentiment["score"] is None
        and sentiment["null_reason"] == "news_collection_missing"
    )
    assert row.weight_coverage == pytest.approx(0.85)
    run = db.scalar(select(CandidateRun))
    assert run.summary_json["news"]["null_reason"] == "news_collection_missing"


def test_ranking_ties_use_the_fixed_key(db):
    instruments = [
        stock(db, symbol, exchange=exchange)
        for exchange, symbol in (("TPEx", "6488"), ("TWSE", "2454"), ("TWSE", "1101"))
    ]
    for instrument in instruments:
        signal(db, instrument)
    db.commit()
    compute_daily_candidates(db, T)
    ordered = [
        (
            db.get(Instrument, row.instrument_id).exchange,
            db.get(Instrument, row.instrument_id).symbol,
        )
        for row in rows(db)
    ]
    assert ordered == [("TPEx", "6488"), ("TWSE", "1101"), ("TWSE", "2454")]
    assert len({row.total_score for row in rows(db)}) == 1


def test_etf_invalid_levels_and_status_are_excluded(db):
    good = stock(db, "1101")
    etf = stock(db, "0050", instrument_type="etf")
    bad = stock(db, "1102")
    rr_low = stock(db, "1103")
    observation = stock(db, "1104")
    signal(db, good)
    signal(db, etf)
    signal(db, bad, invalid=101.0)  # invalid above entry
    signal(db, rr_low, target_1=101.0)  # RR 0.5 < 1.5
    signal(db, observation, status="observation")
    db.commit()
    result = compute_daily_candidates(db, T)
    assert [row.instrument_id for row in rows(db)] == [good.id]
    assert result["exclusions"] == {
        "instrument_type_excluded:etf": 1,
        "invalid_levels": 2,
    }
    run = db.scalar(select(CandidateRun))
    assert run.evaluated_signals == 5 and run.pool_count == 1
    assert run.summary_json["signal_status_counts"] == {
        "conditional": 4,
        "observation": 1,
    }


@pytest.mark.parametrize("status", ["delisted", "transferred"])
def test_delisted_and_transferred_instruments_are_not_candidates(db, status):
    # Issue #212: the collector's status sync marks instruments that left the
    # official lists; their stored signals never enter the pool.
    good = stock(db, "1101")
    gone = stock(db, "8908", exchange="TPEx")
    signal(db, good)
    signal(db, gone)
    gone.status = status
    db.commit()
    result = compute_daily_candidates(db, T)
    assert [row.instrument_id for row in rows(db)] == [good.id]
    assert result["exclusions"] == {"instrument_inactive": 1}


def test_missing_technical_inputs_fail_the_coverage_floor(db):
    a = stock(db, "1101")
    b = stock(db, "1102")
    signal(db, a)
    signal(db, b, evidence=False)
    db.commit()
    result = compute_daily_candidates(db, T)
    assert [row.instrument_id for row in rows(db)] == [a.id]
    assert result["exclusions"] == {"insufficient_score_coverage": 1}


def test_one_row_per_stock_keeps_the_higher_scored_strategy(db):
    a = stock(db, "1101")
    b = stock(db, "1102")
    signal(db, a, "breakout_v3", volume_ratio=1.3, distance=0.05)
    signal(db, b, "breakout_v3", volume_ratio=2.0, distance=0.01)
    pullback = signal(db, a, "pullback_v4", volume_ratio=0.8, distance=0.01)
    db.commit()
    result = compute_daily_candidates(db, T)
    by_instrument = {row.instrument_id: row for row in rows(db)}
    assert len(by_instrument) == 2 and result["exclusions"] == {
        "same_instrument_lower_scored_strategy": 1
    }
    kept = by_instrument[a.id]
    assert kept.strategy == "pullback_v4" and kept.signal_id == pullback.id
    assert [item["strategy"] for item in kept.components_json["alternatives"]] == [
        "breakout_v3"
    ]
    assert kept.reasons_json[0]["text"] == "回測 20 日均線，距均線 1.0%，量比 0.8"


def test_list_is_capped_at_twenty(db):
    for index in range(22):
        signal(db, stock(db, f"{1200 + index}"), volume_ratio=1.2 + index * 0.05)
    db.commit()
    result = compute_daily_candidates(db, T)
    assert result["candidate_count"] == 20 and result["pool_count"] == 22
    assert result["exclusions"] == {"below_list_cutoff": 2}
    assert [row.rank for row in rows(db)] == list(range(1, 21))


def test_zero_candidates_are_stored_with_a_reason(db):
    observation = stock(db, "1101")
    signal(db, observation, status="observation")
    db.commit()
    result = compute_daily_candidates(db, T)
    assert (
        result["candidate_count"] == 0
        and result["zero_reason"] == "no_actionable_signals"
    )
    assert db.scalar(select(CandidateRun)).zero_reason == "no_actionable_signals"


def test_zero_candidates_when_every_conditional_is_excluded(db):
    signal(db, stock(db, "0050", instrument_type="etf"))
    db.commit()
    result = compute_daily_candidates(db, T)
    assert result["zero_reason"] == "all_excluded" and rows(db) == []


def test_a_date_without_signals_is_no_data_and_not_stored(db):
    db.commit()
    result = compute_daily_candidates(db, T)
    assert result == {
        "status": "no_data",
        "reason": "no_signals_for_date",
        "trading_date": T.isoformat(),
        "score_version": CANDIDATE_SCORE_VERSION,
        "records": 0,
    }
    assert db.scalar(select(func.count(CandidateRun.id))) == 0


def test_rerun_is_idempotent_and_a_new_version_keeps_old_rows(db):
    a = stock(db, "1101")
    b = stock(db, "1102")
    signal(db, a, volume_ratio=2.0)
    signal(db, b)
    db.commit()
    first = compute_daily_candidates(db, T)
    before = [
        (row.id, row.total_score, row.rank, row.components_json, row.reasons_json)
        for row in rows(db)
    ]

    # New inputs after the first run must not rewrite the stored list.
    news_run(db)
    news(db, ["1102"], "positive")
    db.commit()
    again = compute_daily_candidates(db, T)
    db.expire_all()
    assert (
        again["already_complete"] is True
        and again["candidate_run_id"] == first["candidate_run_id"]
    )
    assert [
        (row.id, row.total_score, row.rank, row.components_json, row.reasons_json)
        for row in rows(db)
    ] == before
    assert db.scalar(select(func.count(CandidateRun.id))) == 1

    # The current version's pool (v1's lists breakout_v1／pullback_v1, #392).
    upgraded = copy.deepcopy(CANDIDATE_SCORE)
    upgraded["name"] = "candidate_score_v4_fixture"
    upgraded["weights"] = {
        "technical": 0.25,
        "chips": 0.25,
        "group": 0.25,
        "news_sentiment": 0.25,
    }
    second = compute_daily_candidates(db, T, config=upgraded)
    db.expire_all()
    assert second["candidate_run_id"] != first["candidate_run_id"]
    assert db.scalar(select(func.count(CandidateRun.id))) == 2
    old = db.scalars(
        select(DailyCandidate).where(
            DailyCandidate.score_version == CANDIDATE_SCORE_VERSION
        )
    ).all()
    assert [
        (row.id, row.total_score, row.rank, row.components_json, row.reasons_json)
        for row in old
    ] == before
    assert db.scalar(select(func.count(DailyCandidate.id))) == 4


def test_api_returns_ranked_fields_inference_and_null_explanations(db, client):
    a = stock(db, "1101", flow=(30.0, 20.0, 0.0))
    b = stock(db, "1102")
    signal(db, a, volume_ratio=2.0)
    signal(db, b, "pullback_v4", volume_ratio=0.8)
    group(db, "ind-1", [a], rank=1)
    db.commit()
    compute_daily_candidates(db, T)

    body = client.get("/api/candidates").json()
    assert (
        body["trading_date"] == T.isoformat()
        and body["score_version"] == CANDIDATE_SCORE_VERSION
    )
    assert body["candidate_count"] == 2 and body["zero_reason"] is None
    assert (
        body["methodology"]["purpose"]
        == "評分只用於排序，不代表勝率或預期報酬，不改變策略判定"
    )
    assert body["methodology"]["components"]["news_sentiment"]["inference"] is True
    assert body["methodology"]["components"]["technical"]["inference"] is False
    top = body["items"][0]
    assert (
        top["rank"] == 1
        and top["instrument"]["symbol"] == "1101"
        and top["strategy"] == "breakout_v3"
    )
    assert top["levels"] == {
        "entry_type": "breakout",
        "entry": 100.0,
        "entry_zone": {"low": 100.0, "high": 100.0},
        "invalid_price": 98.0,
        "target_1": 103.2,
        "target_2": 106.0,
        "risk_reward": 1.6,
        "risk_reward_basis": "entry_price",
        "earliest_execution_date": None,
    }
    assert set(top["components"]) == {"technical", "chips", "group", "news_sentiment"}
    assert top["components"]["news_sentiment"]["inference"] is True
    assert top["components"]["news_sentiment"]["score"] is None
    assert (
        top["components"]["news_sentiment"]["null_explanation"]
        == "近 3 日沒有成功的新聞收集，新聞分項無資料"
    )
    assert (
        top["weight_coverage"] == pytest.approx(0.85)
        and top["partial_components"] is True
    )
    assert top["data_as_of"] == T.isoformat()
    assert (
        top["sources"]["market_bar"] == "fixture-bars"
        and top["sources"]["chips"] == "fixture-chips"
    )
    assert top["groups"][0]["group_id"] == "ind-1" and top["groups"][0]["rank"] == 1
    assert {reason["code"] for reason in top["reasons"]} >= {
        "breakout_20d_high",
        "hot_group_rank",
    }
    pullback = body["items"][1]
    assert pullback["levels"]["entry_zone"] == {"low": 99.0, "high": 101.0}
    assert (
        pullback["components"]["group"]["null_explanation"]
        == "當日沒有已排名且資料完整的所屬產業或題材"
    )

    assert len(client.get("/api/candidates", params={"limit": 1}).json()["items"]) == 1
    assert client.get("/api/candidates", params={"limit": 21}).status_code == 422
    missing = client.get("/api/candidates", params={"date": "2026-09-03"}).json()
    assert missing["status"] == "not_computed" and missing["items"] == []

    detail = client.get("/api/stocks/TWSE/1101").json()
    assert (
        detail["candidate"]["rank"] == 1
        and detail["candidate"]["trading_date"] == T.isoformat()
    )
    other = stock(db, "9999")
    db.commit()
    assert client.get(f"/api/stocks/TWSE/{other.symbol}").json()["candidate"] is None


def test_api_reports_the_zero_reason(db, client):
    signal(db, stock(db, "1101"), status="observation")
    db.commit()
    compute_daily_candidates(db, T)
    body = client.get("/api/candidates").json()
    assert body["candidate_count"] == 0 and body["items"] == []
    assert body["zero_reason"] == "no_actionable_signals"
    assert body["zero_reason_text"] == "當日沒有成立（條件成立）的策略訊號"


# ---- item market: latest close and its change (#276) ----

ITEM_KEYS = {
    "rank",
    "trading_date",
    "score_version",
    "instrument",
    "strategy",
    "signal_id",
    "signal_status",
    "levels",
    "total_score",
    "weight_coverage",
    "partial_components",
    "components",
    "alternatives",
    "reasons",
    "groups",
    "data_as_of",
    "llm_note",
    "sources",
    # User tracking plans (#253).
    "candidate_id",
    "open_plan_id",
    # The 20-session average volume the liquidity floor read (#490).
    "liquidity",
    # The plain-language entry plan from strategy_levels (#491).
    "entry_plan",
}


def taiex(db, days=DAYS):
    """TAIEX sessions; a ``fixture`` source counts as a verified session.

    Idempotent: ``stock`` calls it, so the first stock adds the index.
    """

    existing = db.scalar(
        select(Instrument).where(
            Instrument.instrument_type == "index", Instrument.symbol == "TAIEX"
        )
    )
    if existing is not None:
        return existing
    index = Instrument(
        exchange="TWSE",
        symbol="TAIEX",
        name="加權指數",
        instrument_type="index",
        status="active",
    )
    db.add(index)
    db.flush()
    for day in days:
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
    db.flush()
    return index


def bar(db, instrument, day):
    return db.scalar(
        select(MarketBar).where(
            MarketBar.instrument_id == instrument.id, MarketBar.trading_date == day
        )
    )


def listed_market(db, client, change=None):
    """Compute the list on T, apply ``change`` to the stored bars, read the API."""

    a = stock(db, "1101")
    signal(db, a)
    taiex(db)
    db.commit()
    compute_daily_candidates(db, T)
    if change:
        change(a)
    db.commit()
    return client.get("/api/candidates").json()["items"][0]["market"]


def test_candidate_market_has_the_close_and_its_change(db, client):
    def rise(a):
        current = bar(db, a, T)
        current.close = current.adj_close = 102.0

    assert listed_market(db, client, rise) == {
        "trading_date": T.isoformat(),
        "close": 102.0,
        "change": 2.0,
        "change_pct": pytest.approx(0.02),
        "change_status": "known",
        "source": "fixture-bars",
    }


def test_candidate_market_change_needs_the_same_source_previous_session(db, client):
    def other_source(a):
        bar(db, a, DAYS[-2]).source = "tpex"

    market = listed_market(db, client, other_source)
    assert market["close"] == CLOSE and market["source"] == "fixture-bars"
    assert market["change"] is None and market["change_pct"] is None
    assert market["change_status"] == "unverified"


def test_candidate_market_change_needs_the_adjacent_session(db, client):
    # No bar on the previous TAIEX session: the bar before it is two sessions
    # back, so its close is not the previous close.
    def gap(a):
        db.delete(bar(db, a, DAYS[-2]))

    market = listed_market(db, client, gap)
    assert market["close"] == CLOSE
    assert market["change"] is None and market["change_status"] == "unverified"


def test_candidate_market_without_a_bar_on_the_day(db, client):
    def missing(a):
        db.delete(bar(db, a, T))

    assert listed_market(db, client, missing) == {
        "trading_date": T.isoformat(),
        "close": None,
        "change": None,
        "change_pct": None,
        "change_status": "missing",
        "source": None,
    }


def test_candidate_market_keeps_every_existing_field(db, client):
    a = stock(db, "1101")
    signal(db, a)
    db.commit()
    compute_daily_candidates(db, T)
    # Without verified TAIEX sessions the change cannot be checked (the list
    # was computed with them: the liquidity floor reads them, #490).
    db.execute(
        delete(MarketBar).where(
            MarketBar.instrument_id == taiex(db).id,
        )
    )
    db.commit()
    db.info.pop("_decision_taiex_dates", None)
    item = client.get("/api/candidates").json()["items"][0]
    # The list's items also carry the sparkline's closes (#653); without
    # verified sessions there are none.
    # And the US indexes linked to its groups (#681), none here.
    assert set(item) == ITEM_KEYS | {
        "market",
        "recent_closes",
        "overnight_us_links",
        "preopen_news",
    }
    assert item["recent_closes"] == {"dates": [], "closes": []}
    assert item["overnight_us_links"] == []
    # Not checked yet (#755): no pre-open result stands in.
    assert item["preopen_news"] is None
    assert item["market"]["close"] == CLOSE
    assert item["market"]["change_status"] == "unverified"
    detail = client.get("/api/stocks/TWSE/1101").json()["candidate"]
    assert set(detail) == ITEM_KEYS | {"market"}


def test_the_list_carries_overnight_us_and_the_sox_link_of_semiconductor_rows(
    db, client
):
    """#681: the 隔夜美股 line and 費半 on the rows of the semiconductor groups;
    the score, rank and list are those without them."""

    a = stock(db, "1101")
    signal(db, a)
    b = stock(db, "2330")
    signal(db, b)
    db.commit()
    compute_daily_candidates(db, T)
    before = client.get("/api/candidates").json()
    rows = {row.instrument_id: row for row in db.scalars(select(DailyCandidate)).all()}
    rows[a.id].groups_json = [{"group_id": "theme-cowos", "name": "CoWoS 先進封裝"}]
    rows[b.id].groups_json = [{"group_id": "theme-silicon-photonics", "name": "矽光子"}]
    db.commit()

    body = client.get("/api/candidates").json()
    links = {
        item["instrument"]["symbol"]: item["overnight_us_links"]
        for item in body["items"]
    }
    assert links == {"1101": ["SOX"], "2330": []}
    assert [(i["rank"], i["total_score"]) for i in body["items"]] == [
        (i["rank"], i["total_score"]) for i in before["items"]
    ]
    us = body["overnight_us"]
    assert [item["symbol"] for item in us["indexes"]] == ["SPX", "IXIC", "DJI", "SOX"]
    assert {item["reason"] for item in us["indexes"]} == {"not_collected"}
    # An asked list is read on the weekday after it: Friday 09/04 → Monday 09/07.
    asked = client.get("/api/candidates", params={"date": T.isoformat()}).json()
    assert asked["overnight_us"]["reference_date"] == "2026-09-07"
    assert asked["overnight_us"]["expected_date"] == T.isoformat()
    # A day without a list still has the line.
    missing = client.get("/api/candidates", params={"date": "2026-09-03"}).json()
    assert missing["status"] == "not_computed"
    assert missing["overnight_us"]["expected_date"] == "2026-09-03"


def _spx_closes(db, closes):
    index = Instrument(
        exchange="US",
        symbol="SPX",
        name="S&P 500",
        instrument_type="index",
        status="active",
    )
    db.add(index)
    db.flush()
    for day, close in closes:
        db.add(
            MarketBar(
                instrument_id=index.id,
                trading_date=day,
                open=close,
                high=close,
                low=close,
                close=close,
                adj_close=close,
                source="finmind_us_index",
            )
        )
    db.commit()


def test_an_asked_list_never_shows_a_later_us_close(db, client, frozen_utcnow):
    """#1626: the 隔夜美股 of a past list is its expected session's, not a close
    stored after it; the latest list (no date) still reads the newest close."""

    signal(db, stock(db, "1101"))
    db.commit()
    compute_daily_candidates(db, T)
    _spx_closes(
        db,
        ((date(2026, 9, 3), 100.0), (T, 103.0), (date(2026, 9, 8), 110.0)),
    )
    # Taipei Wednesday 09/09 06:00: the latest list expects Tuesday 09-08.
    frozen_utcnow.at = datetime(2026, 9, 8, 22, 0)

    asked = client.get("/api/candidates", params={"date": T.isoformat()}).json()
    latest = client.get("/api/candidates").json()

    spx = asked["overnight_us"]["indexes"][0]
    assert (spx["symbol"], spx["trading_date"], spx["freshness"]) == (
        "SPX",
        T.isoformat(),
        "latest",
    )
    assert (spx["close"], spx["previous_trading_date"]) == (103.0, "2026-09-03")
    assert spx["change_pct"] == pytest.approx(0.03)
    assert latest["overnight_us"]["expected_date"] == "2026-09-08"
    newest = latest["overnight_us"]["indexes"][0]
    assert (newest["trading_date"], newest["freshness"], newest["close"]) == (
        "2026-09-08",
        "latest",
        110.0,
    )
    assert newest["previous_trading_date"] == T.isoformat()
    assert newest["change_pct"] == pytest.approx(7.0 / 103.0, abs=1e-6)


def _weekdays_before(day: date, count: int) -> list[date]:
    return _weekdays(day - timedelta(days=1), count)


def test_list_items_carry_the_closes_of_the_last_30_sessions(db, client):
    """#653: old to new, the stored close the K-line draws, a gap left empty."""

    earlier = _weekdays_before(DAYS[0], 10)
    a = stock(db, "1101")
    signal(db, a)
    index = taiex(db)
    for day in earlier:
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
    db.commit()
    compute_daily_candidates(db, T)
    for offset, day in enumerate(DAYS):
        current = bar(db, a, day)
        # The adjusted close differs: the list reads the stored close.
        current.close, current.adj_close = CLOSE + offset, CLOSE
    # No traded bar on three sessions: none stored, suspended, a zero close.
    db.delete(bar(db, a, DAYS[3]))
    bar(db, a, DAYS[4]).is_suspended = True
    bar(db, a, DAYS[5]).close = 0.0
    # A weekday the TAIEX has no session is not a day of the line, though the
    # stock has a bar on it.
    db.delete(bar(db, index, DAYS[6]))
    # A bar after the list's date is not read.
    db.add(
        MarketBar(
            instrument_id=a.id,
            trading_date=T + timedelta(days=3),
            open=1.0,
            high=1.0,
            low=1.0,
            close=1.0,
            adj_close=1.0,
            source="fixture-bars",
        )
    )
    db.commit()

    item = client.get("/api/candidates").json()["items"][0]
    sessions = [day for day in [*earlier, *DAYS] if day != DAYS[6]][-30:]
    expected = []
    for day in sessions:
        if day in (DAYS[3], DAYS[4], DAYS[5]) or day not in DAYS:
            expected.append(None)
        else:
            expected.append(CLOSE + DAYS.index(day))
    assert item["recent_closes"] == {
        "dates": [day.isoformat() for day in sessions],
        "closes": expected,
    }
    assert len(sessions) == 30 and sessions[-1] == T
    # The earliest sessions of the line are before the stock's first bar.
    assert expected[:4] == [None] * 4 and expected[-1] == CLOSE + len(DAYS) - 1
    # The change still reads the previous session of the same calendar.
    assert item["market"]["change_status"] == "known"
    assert item["market"]["change"] == 1.0


def _snapshot(db):
    db.expire_all()
    return [
        (
            row.instrument_id,
            row.signal_id,
            row.rank,
            row.total_score,
            row.weight_coverage,
            row.components_json,
            row.reasons_json,
            row.groups_json,
        )
        for row in rows(db)
    ]


def test_recomputing_a_tracked_date_sees_the_same_pool(db):
    """evaluate moves T's conditional signals on; a recompute of T must not lose them."""

    a = stock(db, "1101", flow=(30.0, 20.0, 0.0))
    b = stock(db, "1102")
    c = stock(db, "1103")
    first = signal(db, a, volume_ratio=2.0)
    second = signal(db, b, "pullback_v4", volume_ratio=0.8)
    third = signal(db, c)
    db.commit()
    on_the_day = compute_daily_candidates(db, T)
    expected = _snapshot(db)
    assert on_the_day["candidate_count"] == 3

    first.status, second.status, third.status = "active", "target_1_hit", "invalidated"
    db.execute(delete(DailyCandidate))
    db.execute(delete(CandidateRun))
    db.commit()
    again = compute_daily_candidates(db, T)
    assert again["already_complete"] is False and again["candidate_count"] == 3
    assert _snapshot(db) == expected
    run = db.scalar(select(CandidateRun))
    assert run.summary_json["actionable_signals"] == 3
    assert run.summary_json["signal_status_counts"] == {
        "active": 1,
        "invalidated": 1,
        "target_1_hit": 1,
    }


def test_rows_without_the_flag_fall_back_to_post_conditional_statuses(db):
    legacy = stock(db, "1101")
    expired = stock(db, "1102")
    unflagged_observation = stock(db, "1103")
    signal(db, legacy, status="active", actionable_flag=False)
    signal(
        db, expired, status="expired", actionable_flag=False
    )  # reachable from observation too
    signal(db, unflagged_observation, status="observation", actionable_flag=False)
    flagged_off = signal(db, stock(db, "1104"), status="active")
    assert (
        flagged_off.rule_evidence_json["actionable"] is False
    )  # the flag wins over the status
    db.commit()
    compute_daily_candidates(db, T)
    assert [row.instrument_id for row in rows(db)] == [legacy.id]


def test_equal_totals_for_both_strategies_keep_breakout(db):
    a = stock(db, "1101")
    breakout = signal(db, a, "breakout_v3")
    pullback = signal(db, a, "pullback_v4")
    db.commit()
    result = compute_daily_candidates(db, T)
    (row,) = rows(db)
    alternative = row.components_json["alternatives"][0]
    # Each strategy pool has one signal, so every percentile is 0.5 and the totals tie.
    assert alternative["total_score"] == row.total_score
    assert row.strategy == "breakout_v3" and row.signal_id == breakout.id
    assert (
        alternative["strategy"] == "pullback_v4"
        and alternative["signal_id"] == pullback.id
    )
    assert result["exclusions"] == {"same_instrument_lower_scored_strategy": 1}


# Timestamps written below (#376). `frozen_utcnow` (conftest) makes app.clock answer one
# instant to every caller, so a stamp taken from local time or the real clock stores a
# value other than the one asserted here.


def test_a_candidate_run_is_computed_at_the_clock(db, frozen_utcnow):
    signal(db, stock(db, "0050", instrument_type="etf"))
    db.commit()
    compute_daily_candidates(db, T)
    assert db.scalar(select(CandidateRun.computed_at)) == frozen_utcnow.at


def test_the_read_versions_fall_back_from_v7_to_v6_to_v5_to_v4_to_v3_to_v2():
    from app.domain import CANDIDATE_SCORE_READ_VERSIONS

    assert CANDIDATE_SCORE_READ_VERSIONS == (
        "candidate_score_v7",
        "candidate_score_v6",
        "candidate_score_v5",
        "candidate_score_v4",
        "candidate_score_v3",
        "candidate_score_v2",
    )


@pytest.mark.parametrize(
    ("previous", "newer"),
    [
        ("candidate_score_v6", "candidate_score_v7"),
        ("candidate_score_v5", "candidate_score_v7"),
        # #580: a date with v6 and v5 runs and no v7 reads v6.
        ("candidate_score_v5", "candidate_score_v6"),
        ("candidate_score_v4", "candidate_score_v6"),
        # #490: a date with v5 and v4 runs and no v6 reads v5.
        ("candidate_score_v4", "candidate_score_v5"),
        ("candidate_score_v3", "candidate_score_v5"),
        ("candidate_score_v2", "candidate_score_v5"),
        # #404: a date with v4 and v3 runs and no v5 reads v4.
        ("candidate_score_v3", "candidate_score_v4"),
        # #423 review: a date with v3 and v2 runs and no v4 reads v3.
        ("candidate_score_v2", "candidate_score_v3"),
    ],
)
def test_a_date_with_only_a_previous_version_run_still_shows_its_candidates(
    db, previous, newer
):
    """#392／#407 review M3, #413, #404, #490, #580: past dates keep their earlier lists.

    Runs are not recomputed when the score version changes, so a date without
    a current-version run (candidate_score_v7) shows its candidate_score_v6
    run, or the version before it, in /api/candidates, the
    action list's tier 1 and the theme member table; a date with two versions
    shows only the one earlier in CANDIDATE_SCORE_READ_VERSIONS.
    """

    from app.candidate_view import candidate_list
    from app.decision import action_tier_rows
    from app.domain import CANDIDATE_SCORE_READ_VERSIONS
    from app.theme_member_view import member_context

    assert CANDIDATE_SCORE_READ_VERSIONS.index(
        newer
    ) < CANDIDATE_SCORE_READ_VERSIONS.index(previous)
    a = stock(db, "1101")
    signal(db, a, volume_ratio=2.0)
    db.commit()
    result = compute_daily_candidates(db, T)
    run = db.get(CandidateRun, result["candidate_run_id"])
    run.score_version = previous  # as written before the switch
    for row in rows(db):
        row.score_version = previous
    db.commit()

    listed = candidate_list(db, T)
    assert (listed["status"], listed["score_version"]) == ("success", previous)
    assert [item["instrument"]["symbol"] for item in listed["items"]] == ["1101"]
    assert listed["methodology"]["score_version"] == previous
    tier = {row.instrument_id: row for row in action_tier_rows(db, T)}
    assert (tier[a.id].tier, tier[a.id].candidate_rank) == (1, 1)
    assert member_context(db, T, None, [a.id])["ranks"] == {a.id: 1}

    # The same date's newer run wins; the two never mix.
    db.add(
        CandidateRun(
            trading_date=T,
            score_version=newer,
            status="success",
            candidate_count=0,
            evaluated_signals=1,
            pool_count=0,
            config_json={},
            exclusions_json={},
            summary_json={},
            zero_reason="no_actionable_signals",
        )
    )
    db.commit()
    listed = candidate_list(db, T)
    assert (listed["score_version"], listed["items"]) == (newer, [])
    assert action_tier_rows(db, T)[0].tier != 1
    assert member_context(db, T, None, [a.id])["ranks"] == {}


# --- liquidity floor (candidate_score_v6, #490) ------------------------------


def _no_trade_day(db, instrument, day):
    """An official no-trade day: the stored quote table lists it without trades."""

    raw = RawPayload(
        source="twse",
        endpoint="fixture-no-trade",
        sha256="0" * 64,
        data_as_of=day.isoformat(),
    )
    db.add(raw)
    db.flush()
    db.add(
        NoTradeDay(
            instrument_id=instrument.id,
            trading_date=day,
            source="twse",
            endpoint="fixture-no-trade",
            data_as_of=day.isoformat(),
            collected_at=datetime(day.year, day.month, day.day, 10, 30),
            raw_payload_id=raw.id,
        )
    )
    db.flush()


def _lots(lots):
    return int(lots * SHARES_PER_LOT)


def _floor_run(db):
    db.commit()
    result = compute_daily_candidates(db, T)
    return result, db.get(CandidateRun, result["candidate_run_id"])


def test_a_stock_below_1000_lots_is_excluded_as_low_volume(db):
    thin = stock(db, "1101", volume=_lots(999))
    exact = stock(db, "1102", volume=_lots(1000))
    signal(db, thin)
    signal(db, exact)
    result, run = _floor_run(db)

    assert [row.instrument_id for row in rows(db)] == [exact.id]
    assert result["exclusions"]["low_volume"] == 1
    assert "liquidity_data_missing" not in result["exclusions"]
    assert result["pool_count"] == 1
    liquidity = run.summary_json["liquidity"]
    assert liquidity["minimum_lots"] == 1000
    assert liquidity["data_as_of"] == T.isoformat()
    assert [
        (row["symbol"], row["average_volume_lots_20d"], row["strategies"])
        for row in liquidity["low_volume"]
    ] == [("1101", 999.0, ["breakout_v3"])]
    assert liquidity["liquidity_data_missing"] == []
    # Exactly 1,000 lots enters, and the row keeps the value it read.
    stored = rows(db)[0].components_json["liquidity"]
    assert stored["average_volume_lots_20d"] == 1000.0
    assert stored["minimum_lots"] == 1000 and stored["state"] == "ok"
    assert (stored["window_start"], stored["window_end"]) == (
        DAYS[-20].isoformat(),
        T.isoformat(),
    )


def test_a_high_priced_stock_with_few_lots_is_excluded_whatever_its_turnover(db):
    """The floor is lots, not turnover: 500 lots at 5,000 is 2.5 billion a day."""

    dear = stock(db, "1101", volume=_lots(500))
    for row in db.scalars(select(MarketBar).where(MarketBar.instrument_id == dear.id)):
        row.open = row.close = row.adj_close = 5000.0
        row.high, row.low = 5001.0, 4999.0
        row.turnover = 5000.0 * row.volume
    cheap = stock(db, "1102", volume=_lots(1200))
    signal(db, dear)
    signal(db, cheap)
    result, run = _floor_run(db)

    assert bar(db, dear, T).turnover > 20 * bar(db, cheap, T).turnover
    assert [row.instrument_id for row in rows(db)] == [cheap.id]
    assert result["exclusions"]["low_volume"] == 1
    assert run.summary_json["liquidity"]["low_volume"][0]["symbol"] == "1101"


def test_the_average_is_of_20_sessions_and_the_last_is_the_trading_date(db):
    a = stock(db, "1101", volume=_lots(1000))
    # Older than the 20 sessions: never read.
    bar(db, a, DAYS[-21]).volume = 0
    # Inside the window: one heavy day lifts a thin stock to the floor.
    b = stock(db, "1102", volume=_lots(960))
    bar(db, b, T).volume = _lots(960 + 20 * 40)
    signal(db, a)
    signal(db, b)
    _floor_run(db)

    stored = {
        row.instrument_id: row.components_json["liquidity"]["average_volume_lots_20d"]
        for row in rows(db)
    }
    assert stored == {a.id: 1000.0, b.id: 1000.0}


def test_a_suspended_session_is_not_counted(db):
    """A suspended day is skipped and the window reaches one session further back."""

    a = stock(db, "1101", volume=_lots(1000))
    suspended = bar(db, a, DAYS[-3])
    suspended.is_suspended, suspended.volume = True, 0
    signal(db, a)
    _floor_run(db)

    [row] = rows(db)
    stored = row.components_json["liquidity"]
    assert stored["average_volume_lots_20d"] == 1000.0
    assert stored["suspended_sessions"] == [DAYS[-3].isoformat()]
    assert stored["counted_sessions"] == 20
    assert stored["window_start"] == DAYS[-21].isoformat()


def test_an_official_no_trade_day_counts_zero_lots(db):
    """A session without a bar but with a no-trade row is 0 lots, not missing (#454)."""

    a = stock(db, "1101", volume=_lots(1050))
    db.delete(bar(db, a, DAYS[-2]))
    db.flush()
    _no_trade_day(db, a, DAYS[-2])
    signal(db, a)
    result, run = _floor_run(db)

    # 19 sessions of 1,050 lots and one of 0: 997.5 lots, below the floor.
    assert rows(db) == []
    assert result["exclusions"]["low_volume"] == 1
    [row] = run.summary_json["liquidity"]["low_volume"]
    assert row["average_volume_lots_20d"] == 997.5
    assert row["state"] == "ok"


def test_a_session_without_a_bar_is_missing_data_never_zero(db):
    """A gap is liquidity_data_missing: read as 0 the stock would be low_volume."""

    a = stock(db, "1101", volume=_lots(1050))
    db.delete(bar(db, a, DAYS[-2]))
    db.flush()
    signal(db, a)
    result, run = _floor_run(db)

    assert rows(db) == []
    assert result["exclusions"] == {"liquidity_data_missing": 1}
    assert result["zero_reason"] == "all_excluded"
    [row] = run.summary_json["liquidity"]["liquidity_data_missing"]
    assert row["state"] == "missing_bars"
    assert row["average_volume_lots_20d"] is None
    assert row["missing_sessions"] == [DAYS[-2].isoformat()]
    assert run.summary_json["liquidity"]["low_volume"] == []


def test_a_stock_listed_under_20_sessions_has_no_average(db):
    a = stock(db, "1101", volume=_lots(5000))
    a.listing_date = DAYS[-10]
    signal(db, a)
    result, run = _floor_run(db)

    assert rows(db) == []
    assert result["exclusions"] == {"liquidity_data_missing": 1}
    [row] = run.summary_json["liquidity"]["liquidity_data_missing"]
    assert row["state"] == "insufficient_sessions"


def test_a_date_that_is_not_a_verified_session_has_no_average(db):
    a = stock(db, "1101")
    db.execute(
        delete(MarketBar).where(
            MarketBar.instrument_id == taiex(db).id, MarketBar.trading_date == T
        )
    )
    signal(db, a)
    result, run = _floor_run(db)

    assert result["exclusions"] == {"liquidity_data_missing": 1}
    [row] = run.summary_json["liquidity"]["liquidity_data_missing"]
    assert row["state"] == "session_baseline_missing"


def test_the_pool_percentiles_rank_the_liquid_signals_only(db):
    """The floor runs before scoring: an excluded signal is not in any population."""

    liquid = stock(db, "1101")
    thin = stock(db, "1102", volume=_lots(10))
    signal(db, liquid, volume_ratio=1.3)
    signal(db, thin, volume_ratio=3.0)
    _floor_run(db)

    [row] = rows(db)
    technical = row.components_json["technical"]
    assert technical["population"] == 1
    assert technical["items"]["volume_ratio"]["percentile"] == 0.5


def test_a_stock_with_two_low_volume_signals_is_listed_once(db):
    a = stock(db, "1101", volume=_lots(10))
    signal(db, a, "breakout_v3")
    signal(db, a, "pullback_v4")
    result, run = _floor_run(db)

    assert result["exclusions"]["low_volume"] == 2  # one per signal
    [row] = run.summary_json["liquidity"]["low_volume"]
    assert row["strategies"] == ["breakout_v3", "pullback_v4"]


def test_v5_has_no_floor(db):
    """An earlier version keeps its own pool rule: a v5 recompute is unchanged."""

    thin = stock(db, "1101", volume=_lots(10))
    signal(db, thin)
    db.commit()
    result = compute_daily_candidates(db, T, config=CANDIDATE_SCORE_V5)

    assert result["candidate_count"] == 1
    run = db.get(CandidateRun, result["candidate_run_id"])
    assert "liquidity" not in run.summary_json
    assert "liquidity" not in rows(db)[0].components_json


def test_pages_show_the_average_volume_and_the_floor_note(db, client):
    """Candidates, stock and action pages: the 20-session lots and the floor note."""

    listed = stock(db, "1101", volume=_lots(1500))
    thin = stock(db, "1102", volume=_lots(32))
    signal(db, listed)
    signal(db, thin)
    _floor_run(db)

    [item] = client.get("/api/candidates").json()["items"]
    assert item["liquidity"] == {
        "average_volume_lots_20d": 1500.0,
        "minimum_lots": 1000,
        "state": "ok",
        "below_minimum": False,
        "data_as_of": T.isoformat(),
        "window_start": DAYS[-20].isoformat(),
        "window_end": T.isoformat(),
        "unit": "lots",
    }

    board = client.get("/api/stocks/TWSE/1102").json()["strategy_board"]
    assert board["candidate"] is None
    assert board["liquidity"] == {
        "average_volume_lots_20d": 32.0,
        "state": "ok",
        "unit": "lots",
        "data_as_of": T.isoformat(),
        "minimum_lots": 1000,
        "below_minimum": True,
        "candidate_exclusion": "low_volume",
        "score_version": "candidate_score_v7",
    }
    board = client.get("/api/stocks/TWSE/1101").json()["strategy_board"]
    assert board["liquidity"]["average_volume_lots_20d"] == 1500.0
    assert board["liquidity"]["below_minimum"] is False
    assert board["liquidity"]["candidate_exclusion"] is None


def test_the_action_row_of_an_excluded_stock_carries_the_floor_note(db, client):
    from app.candidate_view import liquidity_exclusions

    listed = stock(db, "1101", volume=_lots(1500))
    thin = stock(db, "1102", volume=_lots(32))
    signal(db, listed)
    signal(db, thin)
    _, run = _floor_run(db)

    exclusions = liquidity_exclusions(run)
    assert set(exclusions) == {thin.id}
    assert exclusions[thin.id] == {
        "average_volume_lots_20d": 32.0,
        "minimum_lots": 1000,
        "state": "ok",
        "below_minimum": True,
        "exclusion": "low_volume",
        "data_as_of": T.isoformat(),
        "score_version": "candidate_score_v7",
        "unit": "lots",
    }
    # A run of a version without the floor has no note.
    run.summary_json = {}
    assert liquidity_exclusions(run) == {}


def test_an_average_just_under_the_floor_is_stored_rounded_down(db):
    """999.99995 lots is low_volume and stored as 999.999, never 1000.0 (#496 review)."""

    a = stock(db, "1101", volume=_lots(1000))
    bar(db, a, DAYS[-5]).volume = _lots(1000) - 1
    signal(db, a)
    result, run = _floor_run(db)

    assert rows(db) == []
    assert result["exclusions"]["low_volume"] == 1
    [row] = run.summary_json["liquidity"]["low_volume"]
    assert row["average_volume_lots_20d"] == 999.999
