"""Scoring the AI short list (#1233): ai_short_score_v1 worked by hand.

List date L is Tuesday 2026-12-01 and D Wednesday 2026-12-02 (session 1), as
test_premarket_score.  Every expected number is the arithmetic of the spec
(docs/spec/ai_short.md 對答案): a D-open hold buys +5 bps and sells -5 bps,
30 bps round trip; a tracking_v2 hold sells at session 5's close without
slippage (``time_exit``), at the stop or the target with it.  Prices have two
decimals.

The stocks (volumes in shares; 5,000 lots = 5,000,000 shares):

* picks A (breakout, time exit), B (pullback, target), C (breakout, stop) and
  E (levels failed), and P, in the short pool only: 6,000,000 a day, the
  5,000-lot universe;
* Q: in the universe, not in the pool;
* S: 1,000,000 a day, the market population only.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

import test_ai_list_score as hold_fixtures
from test_premarket_score import (
    D,
    L,
    SESSIONS,
    bar,
    cli_main,
    drop_day,
    hold,
    instrument,
    tracked,
)

from app import ai_list_score as hold_score
from app import ai_short_score as score
from app.models import (
    AiListPick,
    AiListReading,
    AiListScore,
    IngestionRun,
    Instrument,
    MarketBar,
    ScheduleRun,
)
from app.tracking import TRACKING_RULES_V2, TrackBar, settle, track_path
from worker import ai_list_score_report, ai_short_score, pipeline, schedule_runs

SPEC = Path(__file__).resolve().parents[2] / "docs" / "spec" / "ai_short.md"
BIG = 6_000_000
SMALL = 1_000_000


def approx(value):
    return pytest.approx(value, abs=1e-8)


@pytest.fixture
def engine():
    yield from hold_fixtures.engine.__wrapped__()


@pytest.fixture
def db(engine):
    yield from hold_fixtures.db.__wrapped__(engine)


def before_l(count: int) -> list[date]:
    days, cursor = [], L - timedelta(days=1)
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return sorted(days)


HISTORY = before_l(19)  # with L: the 20 TAIEX sessions to L


def series(db, row, last_close, sessions, *, volume, rest):
    """19 days before L and L at ``last_close``; sessions 1.. as (o, h, l, c)
    tuples (``sessions``), then ``rest`` flat to session 20."""

    for day in HISTORY + [L]:
        bar(db, row, day, last_close, last_close, last_close, last_close, volume=volume)
    for at, day in enumerate(SESSIONS, start=1):
        prices = sessions[at - 1] if at <= len(sessions) else (rest,) * 4
        bar(db, row, day, *prices, volume=volume)


@pytest.fixture
def world(db):
    taiex = instrument(db, "TAIEX", "index")
    for day in HISTORY + [L] + SESSIONS:
        bar(db, taiex, day, 20000, 20000, 20000, 20000, source="twse_index_ohlcv")
    stocks = {name: instrument(db, name) for name in "ABCEPQS"}
    # A: breakout 100 (no chase 102) fills at D's open 101; no trigger by
    # session 5 (close 104); the target 110 is touched only on session 6.
    series(
        db,
        stocks["A"],
        99,
        [
            (101, 102, 100, 101),
            (101, 103, 100, 102),
            (102, 104, 101, 103),
            (103, 104, 102, 103.5),
            (103.5, 105, 103, 104),
            (104, 111, 104, 110),
        ],
        volume=BIG,
        rest=110,
    )
    # B: pullback 48-49 does not fill on D (low 49.5), fills on session 2 at 49
    # (open 49.5 over the zone), touches the target 53 on session 3.
    series(
        db,
        stocks["B"],
        50,
        [(50, 50.5, 49.5, 50), (49.5, 50, 48.5, 49), (49, 53.5, 49, 53)],
        volume=BIG,
        rest=53,
    )
    # C: breakout 20 fills at D's open 20, touches the stop 19 on session 2.
    series(
        db,
        stocks["C"],
        19.8,
        [(20, 20.2, 19.9, 20.1), (20, 20.1, 18.9, 19)],
        volume=BIG,
        rest=19,
    )
    # E: its levels failed the check: D-open holds only.
    series(db, stocks["E"], 30, [(30, 30.5, 29.5, 30.2)], volume=BIG, rest=31)
    series(db, stocks["P"], 60, [(60, 60, 60, 60)], volume=BIG, rest=63)
    series(db, stocks["Q"], 40, [(40, 40, 40, 40)], volume=BIG, rest=42)
    series(db, stocks["S"], 10, [(10, 10, 10, 10)], volume=SMALL, rest=11)
    db.flush()
    return stocks


def display(kind, low, high, stop, target):
    return {
        "entry": {"type": kind, "low": low, "high": high},
        "stop": stop,
        "target_1": target,
        "target_2": None,
        "risk_reward": 1.5,
        "valid_sessions": 3,
        "valid_until": SESSIONS[2].isoformat(),
    }


PICKS = (
    ("A", "breakout", ["technical"], "high", display("breakout", 100, 102, 95, 110)),
    ("B", "pullback_support", ["chips"], "medium", display("pullback", 48, 49, 46, 53)),
    ("C", "breakout", ["technical"], "low", display("breakout", 20, 20.5, 19, 23)),
    ("E", "news_catalyst", ["news"], "low", None),
)
POOL = ("A", "B", "C", "E", "P")


def reading(
    db,
    stocks,
    *,
    picks=PICKS,
    role="champion",
    version="ai_short_v1",
    status="done",
    list_kind="short",
    pool=POOL,
    session_date=D,
    theme_over_limit=None,
):
    now = datetime(2026, 12, 2, 0, 21)
    row = AiListReading(
        list_kind=list_kind,
        session_date=session_date,
        list_date=L,
        role=role,
        sequence=db.scalar(select(func.count(AiListReading.id))) + 1,
        trigger="scheduler",
        prompt_version=version,
        prompt_sha256="0" * 64,
        schema_sha256="0" * 64,
        model_alias="sonnet",
        llm_model="claude-sonnet-5-5",
        pool_phase="evening",
        cutoff_at=now,
        input_hash="0" * 64,
        input_json={
            "pool": {"phase": "evening"},
            "candidates": [
                {
                    "symbol": symbol,
                    "exchange": "TWSE",
                    "level_facts": {"corporate_action_on_session": False},
                }
                for symbol in pool
            ],
        },
        status=status,
        output_json={"market": {"stance": "bullish"}} if status == "done" else None,
        market_method_json=["us"] if status == "done" else None,
        checks_json={"theme_over_limit": theme_over_limit or []},
        attempts=1,
        attempts_json=[],
        duration_ms=1000,
        usage_json={},
        started_at=now,
        finished_at=now,
    )
    db.add(row)
    db.flush()
    if status != "done":
        return row
    for rank, (symbol, setup, basis, confidence, shown) in enumerate(picks, start=1):
        db.add(
            AiListPick(
                list_kind=list_kind,
                reading_id=row.id,
                session_date=session_date,
                prompt_version=version,
                role=role,
                rank=rank,
                instrument_id=stocks[symbol].id,
                symbol=symbol,
                pool_sources_json=[],
                on_rule_list=False,
                setup=setup,
                basis_json=basis,
                basis_primary=basis[0],
                confidence=confidence,
                levels_json={},
                levels_check_json={},
                display_levels_json=shown,
                risk_reward=1.5 if shown else None,
                valid_sessions=3,
                valid_until=SESSIONS[2],
                exit_conditions_json=[],
                reasons_json=[],
                rule_levels_json=None,
            )
        )
    db.flush()
    return row


def written(db, reading_id=None, version=score.SCORE_VERSION):
    query = select(AiListScore).where(AiListScore.score_version == version)
    if reading_id is not None:
        query = query.where(AiListScore.reading_id == reading_id)
    return {
        (row.reading_id, row.scope, row.subject, row.horizon): row.outcome_json
        for row in db.scalars(query)
    }


def run(db, target):
    rows = ai_short_score.score_readings(db, target)
    db.add_all(rows)
    db.commit()
    return rows


# The D-open holds by hand: (entry, exit) at T+1, T+3, T+5.
HOLDS = {
    "A": {"t1": (101, 101), "t3": (101, 103), "t5": (101, 104)},
    "B": {"t1": (50, 50), "t3": (50, 53), "t5": (50, 53)},
    "C": {"t1": (20, 20.1), "t3": (20, 19), "t5": (20, 19)},
    "E": {"t1": (30, 30.2), "t3": (30, 31), "t5": (30, 31)},
    "P": {"t1": (60, 60), "t3": (60, 63), "t5": (60, 63)},
    "Q": {"t1": (40, 40), "t3": (40, 42), "t5": (40, 42)},
    "S": {"t1": (10, 10), "t3": (10, 11), "t5": (10, 11)},
}


def one_hold(symbol, horizon):
    """A stored D-open hold: rounded to 8 decimals (app.premarket_score._round)."""

    return round(hold(*HOLDS[symbol][horizon]), 8)


def mean_hold(symbols, horizon):
    """A stored mean: of the rounded holds, rounded again."""

    return round(statistics.fmean(one_hold(symbol, horizon) for symbol in symbols), 8)


def less(left, right):
    """A stored difference of two stored values (rounded first, then compared)."""

    return round(left - right, 8)


# --- AC-1: the rules are pinned ------------------------------------------------------

# score_version -> (sha256 of RULES as JSON, sha256 of the spec section).  A
# change to either fails here: give it a new SCORE_VERSION and pin that one.
PINNED = {
    "ai_short_score_v1": (
        "ee1756c7bbd64e26771cb2f8965c4094eafdf501e27d6ea5fa65cbf7af2fcb09",
        "4367f902d9d07ca43d69c4eb8980cdd86a4c80c39552edf01585fbba9a97bf89",
    ),
}


def spec_section() -> str:
    text = SPEC.read_text(encoding="utf-8")
    match = re.search(r"^## 對答案\n(.*?)(?=^## )", text, re.S | re.M)
    assert match, "docs/spec/ai_short.md has no 對答案 section"
    return match.group(1)


def test_the_scoring_rules_and_their_spec_are_pinned_to_the_score_version():
    rules = hashlib.sha256(
        json.dumps(score.RULES, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    section = spec_section()
    spec = hashlib.sha256(section.encode()).hexdigest()
    assert score.RULES["score_version"] == score.SCORE_VERSION
    assert f"`{score.SCORE_VERSION}`" in section
    assert PINNED.get(score.SCORE_VERSION) == (rules, spec), (
        "ai_short_score rules or the spec's 對答案 section changed: "
        "new SCORE_VERSION, then pin it here",
        rules,
        spec,
    )


def test_the_constants_the_decision_fixed():
    # #1223 決定 7386772231 Q10 A.
    assert score.STOCK_HORIZONS == {"t1": 1, "t3": 3, "t5": 5}
    assert score.LEVELS_SESSIONS == 5 and score.LEVELS_HORIZON == "t5"
    assert score.MIN_GROUP_COMPARABLE == 20
    assert score.UNIVERSE_MIN_AVERAGE_LOTS == 5000.0
    assert score.UNIVERSE_SESSIONS == 20
    assert score.RULES["levels_rules"] == "tracking_v2"
    assert score.TRIGGERS == ("target_1_hit", "invalidated", "time_exit")
    # The short pool's own universe constants are the same numbers.
    from app.short_pool import DEFAULT_SHORT_CONFIG

    assert DEFAULT_SHORT_CONFIG.min_average_lots == score.UNIVERSE_MIN_AVERAGE_LOTS
    assert DEFAULT_SHORT_CONFIG.liquidity_days == score.UNIVERSE_SESSIONS


# --- AC-2: worked by hand ------------------------------------------------------------


def test_open_hold_at_t1_t3_t5(db, world):
    row = reading(db, world)
    run(db, SESSIONS[4])
    scores = written(db, row.id)
    for symbol in ("A", "B", "C", "E"):
        for horizon in ("t1", "t3", "t5"):
            got = scores[(row.id, "stock", symbol, horizon)]["open_hold"]
            assert got["status"] == "comparable", (symbol, horizon)
            assert got["return"] == approx(hold(*HOLDS[symbol][horizon])), (
                symbol,
                horizon,
            )
    a1 = scores[(row.id, "stock", "A", "t1")]["open_hold"]
    assert (a1["entry_date"], a1["exit_date"]) == (D.isoformat(), D.isoformat())
    a3 = scores[(row.id, "stock", "A", "t3")]["open_hold"]
    assert a3["exit_date"] == SESSIONS[2].isoformat()
    # The levels are read at T+5 only.
    assert "ai_levels" not in scores[(row.id, "stock", "A", "t1")]
    assert "ai_levels" not in scores[(row.id, "stock", "A", "t3")]


def test_horizons_are_written_as_their_session_arrives(db, world):
    row = reading(db, world)
    run(db, SESSIONS[0])
    assert {key[3] for key in written(db, row.id)} == {"t1"}
    run(db, SESSIONS[2])
    assert {key[3] for key in written(db, row.id)} == {"t1", "t3"}
    run(db, SESSIONS[4])
    count = len(written(db, row.id))
    # Four picks and the overall row at each of three horizons.
    assert count == 15
    assert run(db, SESSIONS[9]) == []
    assert len(written(db, row.id)) == count


def test_ai_levels_over_five_sessions_with_time_exit(db, world):
    row = reading(db, world)
    run(db, SESSIONS[9])
    scores = written(db, row.id)
    a = scores[(row.id, "stock", "A", "t5")]["ai_levels"]
    # No trigger by session 5: sold at its close 104; session 6's 111 is not read.
    assert a["status"] == "comparable"
    assert a["first_trigger"] == "time_exit"
    assert a["execution_date"] == D.isoformat()
    assert a["settlement_date"] == SESSIONS[4].isoformat()
    assert a["return"] == approx(tracked(101, 104))
    b = scores[(row.id, "stock", "B", "t5")]["ai_levels"]
    assert b["first_trigger"] == "target_1_hit"
    assert b["execution_date"] == SESSIONS[1].isoformat()
    assert b["return"] == approx(tracked(49, 53, sell=True))
    c = scores[(row.id, "stock", "C", "t5")]["ai_levels"]
    assert c["first_trigger"] == "invalidated"
    assert c["return"] == approx(tracked(20, 19, sell=True))
    e = scores[(row.id, "stock", "E", "t5")]
    assert (e["ai_levels"], e["ai_levels_reason"]) == (None, "levels_check_failed")
    assert e["open_check"] is None
    assert scores[(row.id, "stock", "A", "t5")]["open_check"]["applicable"] is True
    overall = scores[(row.id, "overall", "overall", "t5")]["ai_list"]["ai_levels"]
    assert (overall["n"], overall["comparable"], overall["filled"]) == (3, 3, 3)
    assert overall["first_trigger"] == {
        "target_1_hit": 1,
        "invalidated": 1,
        "time_exit": 1,
    }
    assert overall["mean"] == approx(
        statistics.fmean(
            [tracked(101, 104), tracked(49, 53, sell=True), tracked(20, 19, sell=True)]
        )
    )


def test_the_tracking_cap_is_five_sessions():
    """AC-3: ``app.tracking`` is unchanged; five sessions are the bars given
    and the horizon settled.  A sixth bar touching the target would make the
    unsliced path report ``target_1_hit`` at T+5 though it sells at
    session 5's close; the short scorer never passes it."""

    def track_bar(day, o, h, low, c):
        return TrackBar(
            trading_date=day,
            open=o,
            high=h,
            low=low,
            close=c,
            adj_close=c,
            volume=1000,
            is_suspended=False,
            source="fixture",
            data_time=None,
            factor=1.0,
            action_applied=False,
            suspension_gap=False,
        )

    bars = [
        track_bar(SESSIONS[0], 101, 102, 100, 101),
        track_bar(SESSIONS[1], 101, 103, 100, 102),
        track_bar(SESSIONS[2], 102, 104, 101, 103),
        track_bar(SESSIONS[3], 103, 104, 102, 103.5),
        track_bar(SESSIONS[4], 103.5, 105, 103, 104),
        track_bar(SESSIONS[5], 104, 111, 104, 110),
    ]
    shown = display("breakout", 100, 102, 95, 110)
    result = ai_short_score.ai_levels(shown, bars)
    assert result["first_trigger"] == "time_exit"
    assert result["settlement_date"] == SESSIONS[4].isoformat()
    assert result["return"] == approx(tracked(101, 104))
    # The same five bars through app.tracking directly.
    levels = hold_score.ai_track_levels(shown)
    five = settle(track_path(levels, bars[:5], rules=TRACKING_RULES_V2), 5)
    assert five["first_trigger"] is None and five["comparable"] is True
    assert five["return_or_risk"] == approx(tracked(101, 104))
    # Settled at 6 instead, the sixth bar's target is the exit: the cap is
    # the bars given and the horizon, not a change in app.tracking.
    six = settle(track_path(levels, bars, rules=TRACKING_RULES_V2), 6)
    assert six["first_trigger"] == "target_1_hit"
    assert six["return_or_risk"] == approx(tracked(101, 110, sell=True))


def test_the_two_populations_and_the_short_pool(db, world):
    row = reading(db, world)
    run(db, SESSIONS[4])
    scores = written(db, row.id)
    for horizon in ("t1", "t3", "t5"):
        overall = scores[(row.id, "overall", "overall", horizon)]
        market = mean_hold("ABCEPQS", horizon)
        universe = mean_hold("ABCEPQ", horizon)
        pool = mean_hold("ABCEP", horizon)
        picks = mean_hold("ABCE", horizon)
        assert overall["population"]["members"] == 7
        assert overall["population"]["mean"] == approx(market)
        assert overall["universe"]["members"] == 6
        assert overall["universe"]["mean"] == approx(universe)
        assert overall["short_pool"]["members"] == 5
        assert overall["short_pool"]["mean"] == approx(pool)
        assert overall["ai_list"]["open_hold"]["mean"] == approx(picks)
        assert overall["excess"]["population"]["value"] == less(picks, market)
        assert overall["excess"]["universe"]["value"] == less(picks, universe)
        assert overall["excess"]["short_pool"]["value"] == less(picks, pool)
        assert overall["end_date"] == SESSIONS[int(horizon[1:]) - 1].isoformat()
        a = scores[(row.id, "stock", "A", horizon)]["open_hold"]
        assert a["excess"] == less(one_hold("A", horizon), market)
        assert a["excess_universe"] == less(one_hold("A", horizon), universe)
    assert "ai_levels" not in scores[(row.id, "overall", "overall", "t1")]["ai_list"]


def test_the_short_pool_is_matched_by_exchange_and_symbol(db, world):
    """The same code on another exchange (a listing that moved, or two
    markets) is another instrument: only the candidate's one is in the pool."""

    other = Instrument(
        exchange="TPEx",
        symbol="P",
        name="名P（櫃）",
        instrument_type="stock",
        status="active",
    )
    db.add(other)
    db.flush()
    series(db, other, 80, [(80, 80, 80, 80)], volume=SMALL, rest=88)
    db.flush()
    row = reading(db, world)
    run(db, SESSIONS[0])
    overall = written(db, row.id)[(row.id, "overall", "overall", "t1")]
    assert overall["short_pool"]["members"] == 5
    assert overall["short_pool"]["mean"] == approx(mean_hold("ABCEP", "t1"))
    # The market population has both P (eight stocks).
    assert overall["population"]["members"] == 8


def test_without_a_pool_or_a_universe_the_sides_are_empty(db, world):
    row = reading(db, world, pool=())
    # Drop one pre-L TAIEX day: fewer than 20 sessions to L, no universe.
    taiex = db.scalar(select(Instrument.id).where(Instrument.symbol == "TAIEX"))
    db.execute(
        MarketBar.__table__.delete().where(
            MarketBar.instrument_id == taiex, MarketBar.trading_date == HISTORY[0]
        )
    )
    db.commit()
    run(db, SESSIONS[0])
    overall = written(db, row.id)[(row.id, "overall", "overall", "t1")]
    assert overall["short_pool"]["reason"] == "no_pool"
    assert overall["universe"]["reason"] == "no_universe"
    assert overall["excess"]["short_pool"] == {"value": None, "reason": "empty_side"}
    assert overall["excess"]["universe"] == {"value": None, "reason": "empty_side"}
    assert overall["excess"]["population"]["value"] is not None


def test_a_confirmed_closed_d_is_no_session_once_and_a_missing_d_waits(db, world):
    kept = drop_day(db, D)
    reading(db, world)
    # D's collect failed and nothing confirms a closure: write nothing.
    assert run(db, SESSIONS[4]) == []
    db.add(
        ScheduleRun(
            job="daily", target_date=D, trigger="scheduler", status="non_trading_day"
        )
    )
    db.add(
        IngestionRun(
            run_type="collect",
            source="fixture",
            run_date=D,
            status="skipped",
            started_at=datetime(2026, 12, 2, 13, 40),
            finished_at=datetime(2026, 12, 2, 13, 41),
        )
    )
    db.flush()
    first = run(db, SESSIONS[1])
    assert {(item.scope, item.horizon) for item in first} == {
        ("overall", "t1"),
        ("overall", "t3"),
        ("overall", "t5"),
    }
    assert all(
        item.outcome_json == {"status": "no_data", "reason": "no_session"}
        for item in first
    )
    # Finished: later days read nothing for it.
    stats = {}
    assert ai_short_score.score_readings(db, SESSIONS[9], stats=stats) == []
    assert stats == {"readings_checked": 1, "readings_finished": 1}
    assert kept


def test_only_done_short_readings_are_scored_and_hold_rows_stay(db, world):
    hold_reading = reading(db, world, list_kind="hold", version="ai_hold_v1")
    failed = reading(db, world, status="failed")
    short = reading(db, world)
    run(db, SESSIONS[4])
    assert {key[0] for key in written(db)} == {short.id}
    assert written(db, hold_reading.id) == {}
    assert written(db, failed.id) == {}
    # The hold scorer does not read the short reading.
    from worker import ai_list_score

    rows = ai_list_score.score_readings(db, SESSIONS[4])
    assert {row.reading_id for row in rows} == {hold_reading.id}
    assert all(row.score_version == "ai_list_score_v1" for row in rows)


# --- the method groups and the report -----------------------------------------------


def outcome(setup="breakout", *, trigger="time_exit", ret=0.01, excess=0.002):
    levels = {
        "status": "comparable",
        "return": ret,
        "first_trigger": trigger,
        "execution_date": "2026-12-02",
    }
    base = {
        "setup": setup,
        "basis": ["technical"],
        "basis_primary": "technical",
        "confidence": "high",
        "levels_passed": True,
        "open_check": {"status": "checked", "applicable": True},
    }
    return {
        horizon: {
            **base,
            "open_hold": {"excess": excess, "excess_universe": excess / 2},
            **(
                {"ai_levels": levels, "ai_levels_reason": None}
                if horizon == "t5"
                else {}
            ),
        }
        for horizon in ("t1", "t3", "t5")
    }


def test_a_group_under_twenty_lists_counts_only_and_twenty_shows_the_rates():
    few = score.group_stats([outcome() for _ in range(19)])
    assert few["status"] == "insufficient_sample"
    assert (few["n"], few["comparable"], few["filled"]) == (19, 19, 19)
    assert few["mean"] is None and few["fill_rate"] is None
    assert few["time_exit_rate"] is None
    assert few["first_trigger"] == {
        "target_1_hit": None,
        "invalidated": None,
        "time_exit": None,
    }
    assert few["open_hold_t1_excess"] is None
    assert few["open_hold_t1_universe_excess"] is None
    rows = [outcome() for _ in range(15)] + [
        outcome(trigger="target_1_hit", ret=0.05) for _ in range(5)
    ]
    enough = score.group_stats(rows)
    assert enough["status"] == "sufficient"
    assert enough["first_trigger"] == {
        "target_1_hit": 5,
        "invalidated": 0,
        "time_exit": 15,
    }
    assert enough["time_exit_rate"] == 0.75
    assert enough["mean"] == approx((15 * 0.01 + 5 * 0.05) / 20)
    assert enough["open_hold_t3_excess"] == approx(0.002)
    assert enough["open_hold_t5_universe_excess"] == approx(0.001)
    assert set(score.grouped(rows)) == set(hold_score.RULES["groups"])


def test_the_hold_groups_are_unchanged_by_the_keywords():
    pick = {
        "setup": "breakout",
        "basis": ["news"],
        "basis_primary": "news",
        "confidence": "low",
        "levels_passed": False,
        "open_hold": {"excess": 0.01},
        "ai_levels": None,
        "ai_levels_reason": "levels_check_failed",
    }
    rows = [{"t5": pick, "t20": pick}]
    stats = hold_score.group_stats(rows)
    assert set(stats["first_trigger"]) == {"target_1_hit", "invalidated", "None"}
    assert {"open_hold_t5_n", "open_hold_t20_n"} <= set(stats)
    assert stats["incomparable"] == {"levels_check_failed": 1}


def overlap_row(ret, levels=None):
    return {
        "t5": {
            "open_hold": {"status": "comparable", "return": ret},
            "ai_levels": levels,
        },
        "t20": {"ai_levels": levels},
    }


def test_the_overlap_counts_and_masks_a_short_sample():
    comparable = {"status": "comparable", "return": 0.02}
    short_picks = {
        (D, "champion", f"S{k}"): overlap_row(0.01, comparable) for k in range(25)
    }
    hold_picks = {
        (D, "champion", f"S{k}"): overlap_row(0.01, comparable) for k in range(20)
    }
    hold_picks[(D, "champion", "H")] = overlap_row(0.03)
    found = score.overlap(short_picks, hold_picks)
    assert (found["n"], found["short_n"], found["hold_n"]) == (20, 25, 21)
    assert found["open_hold_t5"] == {
        "comparable": 20,
        "status": "sufficient",
        "mean": approx(0.01),
    }
    assert found["short_levels"]["mean"] == approx(0.02)
    assert found["hold_levels"]["mean"] == approx(0.02)
    # Five short-only and one hold-only pick: counts only.
    assert found["short_only_open_hold_t5"] == {
        "comparable": 5,
        "status": "insufficient_sample",
        "mean": None,
    }
    assert found["hold_only_open_hold_t5"]["comparable"] == 1
    assert found["hold_only_open_hold_t5"]["mean"] is None


def test_theme_days_after_twenty_days_only():
    days = [D + timedelta(days=k) for k in range(20)]
    theme = [
        {"group_id": 7, "name": "AI 伺服器", "count": 3, "symbols": ["A", "B", "C"]}
    ]
    under = score.theme_days({day: [] for day in days[:19]})
    assert score.theme_days({days[0]: theme}, gated=False)["over"] == 1
    assert under == {
        "days": 19,
        "status": "insufficient_sample",
        "over": None,
        "themes": None,
    }
    checks = {day: (theme if k % 4 == 0 else []) for k, day in enumerate(days)}
    found = score.theme_days(checks)
    assert (found["days"], found["status"], found["over"]) == (20, "sufficient", 5)
    assert found["themes"] == {"AI 伺服器": 5}


def test_the_month_report_has_both_segments_and_the_overlap(db, world):
    reading(db, world, theme_over_limit=[{"name": "x"}])
    reading(db, world, status="failed")
    held = reading(db, world, list_kind="hold", version="ai_hold_v1", picks=PICKS[:2])
    run(db, SESSIONS[4])
    from worker import ai_list_score

    db.add_all(ai_list_score.score_readings(db, SESSIONS[4]))
    db.commit()
    assert written(db, held.id, "ai_list_score_v1")
    text = ai_list_score_report.render(db, "2026-12")
    short_at, hold_at, both_at = (
        text.index("\n## 短線\n"),
        text.index("\n## 持有\n"),
        text.index("\n## 兩份重疊\n"),
    )
    assert short_at < hold_at < both_at
    short_part, hold_part = text[short_at:hold_at], text[hold_at:both_at]
    assert "### `ai_short_v1`／`champion`" in short_part
    assert "判讀日 1 天：`done` 1、`failed` 0、`rejected` 0" in short_part
    assert "口徑 `ai_short_score_v1`" in short_part
    assert "| T+1 | 1 |" in short_part and "| T+5 | 1 |" in short_part
    assert "##### AI 價位（T+5，最多 5 根）" in short_part
    assert "**型態 `setup`**" in short_part and "樣本不足" in short_part
    assert "T+5 已對答案的每檔 4 筆：價位核對不過 1" in short_part
    # Under 20 short days: the theme days are not listed yet.
    assert "短線 `done` 判讀日 1 天，未滿 20 天，先不列" in short_part
    assert "`ai_list_v1`" not in short_part and "ai_hold_v1" not in short_part
    assert "### `ai_hold_v1`／`champion`" in hold_part
    assert "口徑 `ai_list_score_v1`" in hold_part
    assert "#### 累積（結果在 2026-12-31 以前）" in hold_part
    assert "ai_short_v1" not in hold_part
    # A and B are on both lists on D.
    assert "| 累積 | 2 | 4 | 2 | 樣本不足（2）" in text[both_at:]


def test_the_theme_days_line_after_twenty_days(db, world):
    """Twenty done champion short days (two in January): the cumulative line
    with the themes and the month's line ungated."""

    theme = [
        {"group_id": 7, "name": "AI 伺服器", "count": 3, "symbols": ["A", "B", "C"]}
    ]
    days = SESSIONS[:18] + [date(2027, 1, 4), date(2027, 1, 5)]
    for k, day in enumerate(days):
        reading(
            db,
            world,
            session_date=day,
            picks=(),
            theme_over_limit=theme if k % 4 == 0 or day.year == 2027 else None,
        )
    db.commit()
    text = ai_list_score_report.render(db, "2027-01")
    assert (
        "- 累積：短線 `done` 判讀日 20 天，同一題材超過 2 檔的 7 天（題材：AI 伺服器 7）"
        in text
    )
    assert "- 當月：判讀日 2 天，超過的 2 天" in text
    under = ai_list_score_report.render(db, "2026-12")
    assert "短線 `done` 判讀日 18 天，未滿 20 天，先不列" in under


def test_the_month_without_readings(db, world):
    text = ai_list_score_report.render(db, "2026-11")
    assert text.count("尚無判讀紀錄") == 2
    assert "| 累積 | 0 | 0 | 0 |" in text


# --- the daily step and the CLI -----------------------------------------------------

REAL_STEP = schedule_runs._ai_short_score_step


@pytest.fixture
def daily_db(tmp_path, monkeypatch):
    yield from hold_fixtures.daily_db.__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize("broken", [False, True])
def test_the_real_daily_step_runs_after_the_open_check_and_never_fails_the_run(
    daily_db, monkeypatch, capsys, broken
):
    from test_daily_schedule import DAY, Steps, runs

    steps = Steps(monkeypatch)
    monkeypatch.setattr(schedule_runs, "_ai_short_score_step", REAL_STEP)
    assert "ai_short_score" in schedule_runs.NON_BLOCKING_STEPS
    # Only the fund holdings (#1312), the bar count (#1665) and the workbench's
    # stored flow (#1717) come after it.
    assert schedule_runs.DAILY_STEPS[-1] == "workbench_flow"
    assert schedule_runs.DAILY_STEPS[-4:-1] == (
        "ai_short_score",
        "fund_holdings",
        "market_counts",
    )
    if broken:

        def crash(*_args, **_kwargs):
            raise RuntimeError("fixture short score crash")

        monkeypatch.setattr(ai_short_score, "score_readings", crash)
    result = pipeline.run_daily(DAY)
    assert result["status"] == "success"
    assert steps.calls[-3:] == ["ai_list_score", "ai_list_open_check", "fund_holdings"]
    rows, by_run = runs(daily_db)
    step = by_run[rows[0].id]["ai_short_score"]
    assert by_run[rows[0].id]["ai_list_open_check"].sequence < step.sequence
    assert rows[0].status == "success" and rows[0].error is None
    err = capsys.readouterr().err
    if broken:
        assert step.status == "failed" and "fixture short score crash" in step.error
        assert "warning: ai_short_score_v1 2026-09-04 failed: RuntimeError" in err
    else:
        assert (step.status, step.records, step.sequence) == ("success", 0, 22)


def test_the_cli_scores_and_a_dry_run_writes_nothing(
    engine, db, world, monkeypatch, capsys
):
    reading(db, world)
    db.commit()
    monkeypatch.setattr(
        pipeline, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False)
    )
    day = SESSIONS[4].isoformat()
    assert cli_main(monkeypatch, "ai-short-score", "--date", day, "--dry-run") == 0
    dry = json.loads(capsys.readouterr().out)
    assert (dry["status"], dry["records"], dry["dry_run"]) == ("success", 0, True)
    assert dry["score_version"] == "ai_short_score_v1"
    assert db.scalar(select(func.count(AiListScore.id))) == 0
    assert cli_main(monkeypatch, "ai-short-score", "--date", day) == 0
    assert json.loads(capsys.readouterr().out)["records"] == 15

    def crash(*_args, **_kwargs):
        raise RuntimeError("fixture short score crash")

    monkeypatch.setattr(ai_short_score, "score_readings", crash)
    assert cli_main(monkeypatch, "ai-short-score", "--date", day) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


def _overlap_of(db, world, readings):
    """The report and its cumulative overlap line for READINGS (kind, version, role,
    picks) of D, scored to T+5."""

    from worker import ai_list_score

    for kind, version, role, picks in readings:
        reading(db, world, list_kind=kind, version=version, role=role, picks=picks)
    run(db, SESSIONS[4])
    db.add_all(ai_list_score.score_readings(db, SESSIONS[4]))
    db.commit()
    text = ai_list_score_report.render(db, "2026-12")
    return text, next(
        line
        for line in text[text.index("\n## 兩份重疊\n") :].splitlines()
        if line.startswith("| 累積 |")
    )


def test_two_challengers_of_a_day_are_compared_each_with_its_own(db, world):
    """#1741: v2 and v3 share the role.  Both pick A on both lists (two overlaps,
    neither replaces the other); v2's short B and v3's hold B are none."""

    text, line = _overlap_of(
        db,
        world,
        [
            ("short", "ai_short_v2", "challenger", PICKS[:2]),
            ("short", "ai_short_v3", "challenger", PICKS[:1]),
            ("hold", "ai_hold_v2", "challenger", PICKS[:1]),
            ("hold", "ai_hold_v3", "challenger", PICKS[:2]),
        ],
    )
    assert line.startswith("| 累積 | 2 | 3 | 3 | 樣本不足（2）")
    for version in ("ai_short_v2", "ai_short_v3", "ai_hold_v2", "ai_hold_v3"):
        assert f"### `{version}`／`challenger`" in text


def test_the_overlap_of_one_challenger_is_as_before(db, world):
    """The line master b94b990c gives for a champion and v2 alone."""

    _, line = _overlap_of(
        db,
        world,
        [
            ("short", "ai_short_v1", "champion", PICKS[:2]),
            ("short", "ai_short_v2", "challenger", PICKS[:2]),
            ("hold", "ai_hold_v1", "champion", PICKS[:2]),
            ("hold", "ai_hold_v2", "challenger", PICKS[:1]),
        ],
    )
    assert line.startswith("| 累積 | 3 | 4 | 3 | 樣本不足（3）")
