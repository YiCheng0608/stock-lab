"""The intraday alerts (backend/worker/intraday.py, backend/worker/fugle.py, #801).

The fixture is four stocks of the 2026-11-16 today list as #756 measured them (AC-2,
comment 6906081956), rewritten in the shape of Fugle's intraday quote: 2618 a breakout,
3374 under its stop before any entry, 8099 opening locked at the limit up above target
one, 3162 a pullback opening in its zone and then under its stop. No test asks the real
API: the HTTP is a fake opener, the clock a fake one. The runs take fcntl locks: Linux
only, like worker.job.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import re
import socket
import sys
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, enable_sqlite_foreign_keys
from app.domain import CANDIDATE_SCORE_READ_VERSIONS
from app.models import (
    AiListPick,
    AiListReading,
    CandidateRun,
    CorporateAction,
    DailyCandidate,
    Instrument,
    RawPayload,
    Signal,
    TrackingPlan,
    TradingCalendarDay,
)
from worker import fugle, intraday, job
from worker.ai_list_reading import PROMPT_VERSION
from worker.sources import ANNOUNCED_ACTION_FEEDS

ON_LINUX = sys.platform.startswith("linux")
linux_only = pytest.mark.skipif(not ON_LINUX, reason="fcntl lock: Linux only (#333)")
TAIPEI = job.TAIPEI
FIXTURE = Path(__file__).parent / "fixtures" / "fugle_intraday" / "20261116.json"
DAY = json.loads(FIXTURE.read_text(encoding="utf-8"))
MONDAY = date(2026, 11, 16)
FRIDAY = date(2026, 11, 13)
ORDER_WORDS = ("買進", "賣出", "出場")


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _poll(index: int) -> tuple[datetime, dict[str, dict]]:
    poll = DAY["polls"][index]
    return _at(poll["at"]), poll["quotes"]


def _quote(index: int, symbol: str) -> fugle.Quote:
    quote, reason = fugle.parse(symbol, _poll(index)[1][symbol])
    assert quote is not None, reason
    return quote


def _track(symbol: str, sources=(intraday.LIST,), *, entered=False, **levels):
    values = {**DAY["levels"][symbol], **levels}
    made = intraday.track(
        f"signal:{symbol}",
        symbol,
        values["name"],
        sources,
        SimpleNamespace(**values),
        entered=entered,
    )
    assert made is not None
    return made


def _day(symbol: str, polls=(0, 1, 2), state=None, **levels) -> list[list[str]]:
    """The events of SYMBOL at each of POLLS of the fixture, in order."""

    watched = _track(symbol, **levels)
    state = state or intraday.State(entered=watched.entered)
    out = []
    for index in polls:
        events, state = intraday.judge(watched, state, _quote(index, symbol))
        out.append(events)
    return out


# --- AC-1: the Fugle adapter ----------------------------------------------------------


def test_the_quote_fields_are_read_as_the_alerts_need_them():
    quote = _quote(1, "2618")
    assert (quote.high, quote.low, quote.open) == (47.8, 47.8, 47.8)
    assert quote.last_price == 47.8
    assert quote.last_time.astimezone(TAIPEI).strftime("%H:%M:%S") == "09:00:30"
    assert quote.last_updated.astimezone(TAIPEI).strftime("%H:%M:%S") == "09:00:55"
    assert (quote.bid, quote.ask) == (47.75, 47.8)
    assert not quote.is_trial and not quote.locked_up and not quote.locked_down


def test_the_limit_flags_make_a_locked_quote():
    up = _quote(1, "8099")
    assert up.locked_up and not up.locked_down
    assert (up.bid, up.ask) == (200.0, None)
    down = _quote(2, "3374")
    assert down.locked_down and not down.locked_up
    assert (down.bid, down.ask) == (None, 467.5)
    # At the limit price without the bid there: not locked.
    body = dict(_poll(1)[1]["8099"], isLimitUpBid=False)
    assert not fugle.parse("8099", body)[0].locked_up


def test_a_trial_quote_is_parsed_and_never_judged():
    """isTrial: no lastTrade, high or low needed, and nothing judged (8099's trial has
    a high and a low at its limit up)."""

    for symbol in DAY["levels"]:
        quote, reason = fugle.parse(symbol, _poll(0)[1][symbol])
        assert quote is not None and quote.is_trial and reason == ""
        watched = _track(symbol)
        state = intraday.State()
        assert intraday.judge(watched, state, quote) == ([], state)


@pytest.mark.parametrize(
    "drop, reason",
    [
        (("highPrice",), "malformed:highPrice"),
        (("lowPrice",), "malformed:lowPrice"),
        (("lastTrade",), "malformed:lastTrade"),
        (("highPrice", "lowPrice"), "malformed:highPrice,lowPrice"),
    ],
)
def test_a_quote_without_its_fields_is_malformed(drop, reason):
    body = {k: v for k, v in _poll(2)[1]["2618"].items() if k not in drop}
    assert fugle.parse("2618", body) == (None, reason)
    fetched = fugle.Fetched("2618", "200", 5, reason=reason)
    assert fetched.outcome == fugle.DROP


def test_a_stock_not_traded_yet_is_asked_again():
    body = {"symbol": "6140", "isTrial": False, "total": {"tradeVolume": 0}}
    assert fugle.parse("6140", body) == (None, fugle.NO_TRADE)
    assert (
        fugle.Fetched("6140", "200", 5, reason=fugle.NO_TRADE).outcome == fugle.NO_TRADE
    )


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def _opener(answer):
    """A fake urlopen: ANSWER is a body (dict or bytes), or an exception to raise."""

    seen = []

    def opener(request, timeout):
        seen.append((request, timeout))
        if isinstance(answer, BaseException):
            raise answer
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return _Response(data)

    opener.seen = seen
    return opener


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://example.invalid", code, "x", {}, io.BytesIO(b"{}")
    )


@pytest.mark.parametrize(
    "answer, code, outcome, reason",
    [
        (_poll(1)[1]["2618"], "200", fugle.OK, ""),
        (_http_error(401), "401", fugle.STOP_DAY, "key_invalid"),
        (_http_error(403), "403", fugle.STOP_DAY, "plan_not_allowed"),
        (_http_error(429), "429", fugle.STOP_DAY, "rate_limited"),
        (_http_error(404), "404", fugle.DROP, ""),
        (_http_error(502), "502", fugle.SKIP, ""),
        (_http_error(500), "500", fugle.SKIP, ""),
        (
            urllib.error.URLError(socket.timeout("timed out")),
            "timeout",
            fugle.SKIP,
            "timeout",
        ),
        (TimeoutError("read timed out"), "timeout", fugle.SKIP, "timeout"),
        (
            urllib.error.URLError(ConnectionRefusedError()),
            "network",
            fugle.SKIP,
            "network:ConnectionRefusedError",
        ),
        (b"<html>", "200", fugle.DROP, "malformed:json"),
        (
            {"symbol": "2618", "isTrial": False, "openPrice": 47.8},
            "200",
            fugle.DROP,
            "malformed:highPrice,lowPrice,lastTrade",
        ),
    ],
)
def test_each_answer_has_one_outcome(answer, code, outcome, reason):
    opener = _opener(answer)
    fetched = fugle.fetch("2618", "the-key", opener=opener)
    assert (fetched.code, fetched.outcome, fetched.reason) == (code, outcome, reason)
    request, timeout = opener.seen[0]
    assert request.full_url == f"{fugle.API_BASE}/2618"
    assert request.get_header("X-api-key") == "the-key"
    assert timeout == fugle.TIMEOUT_SECONDS == 10.0


def test_at_most_fifty_stocks_a_minute_in_their_order():
    symbols = [f"{n:04d}" for n in range(1000, 1055)]
    kept, skipped = fugle.cap(symbols)
    assert kept == symbols[:50] and skipped == symbols[50:]
    assert fugle.cap(symbols[:50]) == (symbols[:50], [])


# --- AC-2: the rules ------------------------------------------------------------------


def test_2618_breaks_out_at_the_open_and_nothing_more_by_10_03():
    assert _day("2618") == [[], [intraday.ENTRY], []]


def test_3374_falls_under_its_stop_before_any_entry():
    """High 493.5 never reached 519; low 467.5 under 480.18: the entry no longer stands,
    and the stock ends for the day."""

    assert _day("3374") == [[], [], [intraday.STOP_BEFORE_ENTRY]]
    watched = _track("3374")
    state = intraday.State()
    for index in (1, 2):
        _, state = intraday.judge(watched, state, _quote(index, "3374"))
    assert state.done
    assert intraday.judge(watched, state, _quote(2, "3374"))[0] == []


def test_8099_opens_locked_above_target_one_and_is_no_entry():
    """Open 200 at the limit up, over the entry 182 and target one 198.63: gap_above_target,
    not an entry nor a target, and the stock ends for the day."""

    assert _day("8099") == [[], [intraday.GAP_ABOVE_TARGET], []]


def test_3162_enters_its_zone_and_then_falls_under_its_stop():
    assert _day("3162") == [[], [intraday.ENTRY], [intraday.STOP]]
    # A run that starts at 10:03 (its first round): the open, 74.1, was in the zone, so
    # the entry came before the stop within that round.
    assert _day("3162", polls=(2,)) == [[intraday.ENTRY, intraday.STOP]]


def test_a_breakout_whose_entry_and_stop_meet_in_one_round_has_no_known_order():
    """2618 with its entry lifted to 48.5: open 47.8 under it, high 48.95 over it and low
    47.7 under a stop of 47.75 in the same round."""

    events = _day("2618", polls=(2,), breakout_price=48.5, invalid_price=47.75)
    assert events == [[intraday.ENTRY_AND_STOP]]


def test_a_gap_under_the_stop_is_no_entry():
    """3162's open 74.1 in a wider zone is an entry; with its stop moved to 74.5 the open
    is under it: gap_below_invalid."""

    events = _day("3162", polls=(1,), pullback_low=60.0, invalid_price=59.0)
    assert events == [[intraday.ENTRY]]
    events = _day(
        "3162", polls=(1,), pullback_low=73.0, pullback_high=75.0, invalid_price=74.5
    )
    assert events == [[intraday.GAP_BELOW_INVALID]]


def _custom(high, low, *, open_=None, last=None, trial=False) -> fugle.Quote:
    return fugle.Quote(
        symbol="9999",
        high=high,
        low=low,
        open=open_ if open_ is not None else low,
        last_price=last or high,
        last_time=datetime(2026, 11, 16, 2, 0, tzinfo=timezone.utc),
        is_trial=trial,
    )


BREAKOUT = dict(
    entry_type="breakout",
    breakout_price=100.0,
    pullback_low=None,
    pullback_high=None,
    invalid_price=95.0,
    target_1=110.0,
    target_2=120.0,
)


def _watched(entered=False, **levels):
    return intraday.track(
        "plan:1",
        "9999",
        "測試",
        (intraday.TRACKING,),
        SimpleNamespace(**{**BREAKOUT, **levels}),
        entered=entered,
    )


def _rounds(watched, quotes) -> list[list[str]]:
    state = intraday.State(entered=watched.entered)
    out = []
    for quote in quotes:
        events, state = intraday.judge(watched, state, quote)
        out.append(events)
    return out


def test_a_level_counts_once_when_the_new_high_reaches_it():
    quotes = [
        _custom(99.0, 98.0),
        _custom(100.5, 98.0),  # the entry
        _custom(101.0, 98.0),  # still over it: no second entry
        _custom(110.0, 98.0),  # target one
        _custom(112.0, 98.0),
        _custom(120.0, 98.0),  # target two, then the stock ends
        _custom(121.0, 90.0),
    ]
    assert _rounds(_watched(), quotes) == [
        [],
        [intraday.ENTRY],
        [],
        [intraday.TARGET_1],
        [],
        [intraday.TARGET_2],
        [],
    ]


def test_the_stop_and_target_one_new_in_one_round_have_no_known_order():
    quotes = [_custom(101.0, 99.0), _custom(111.0, 94.0)]
    assert _rounds(_watched(), quotes) == [
        [intraday.ENTRY],
        [intraday.STOP_AND_TARGET],
    ]


def test_a_triggered_plan_counts_its_stop_and_target_from_the_start():
    """A triggered plan has entered: a low under the stop is the stop, not
    stop_before_entry, and no entry is told."""

    assert _rounds(_watched(entered=True), [_custom(99.0, 94.0)]) == [[intraday.STOP]]
    assert _rounds(_watched(entered=True), [_custom(110.0, 99.0)]) == [
        [intraday.TARGET_1]
    ]


def test_a_pending_plan_needs_its_entry_first():
    assert _rounds(_watched(), [_custom(99.0, 94.0)]) == [[intraday.STOP_BEFORE_ENTRY]]
    assert _rounds(_watched(), [_custom(99.0, 96.0), _custom(99.5, 96.0)]) == [[], []]


def test_after_target_one_only_target_two_is_watched():
    quotes = [_custom(110.0, 99.0, open_=99.0), _custom(111.0, 90.0)]
    assert _rounds(_watched(entered=True), quotes) == [[intraday.TARGET_1], []]
    # Without a target two the stock ends at target one.
    quotes = [_custom(110.0, 99.0), _custom(121.0, 90.0)]
    assert _rounds(_watched(entered=True, target_2=None), quotes) == [
        [intraday.TARGET_1],
        [],
    ]


def test_a_restarted_run_goes_on_from_the_events_sent():
    watched = _watched()
    state = intraday.resumed(watched, [intraday.ENTRY])
    assert state.entered and not state.done
    assert intraday.judge(watched, state, _custom(101.0, 94.0))[0] == [intraday.STOP]
    assert intraday.resumed(watched, [intraday.STOP_BEFORE_ENTRY]).done
    after_target = intraday.resumed(watched, [intraday.ENTRY, intraday.TARGET_1])
    assert intraday.judge(watched, after_target, _custom(121.0, 90.0))[0] == [
        intraday.TARGET_2
    ]


def test_incomplete_levels_are_no_track():
    assert _watched(invalid_price=None) is None
    assert _watched(breakout_price=111.0) is None  # over target one
    assert _watched(entry_type="conditional") is None
    assert (
        _watched(entry_type="pullback", pullback_low=101.0, pullback_high=99.0) is None
    )


# --- AC-3: the messages ---------------------------------------------------------------


def test_the_issue_example_reads_as_written():
    watched = intraday.track(
        "signal:1",
        "1802",
        "台玻",
        (intraday.LIST,),
        SimpleNamespace(
            **{
                **BREAKOUT,
                "breakout_price": 81.7,
                "invalid_price": 78.0,
                "target_1": 88.0,
            }
        ),
    )
    quote = fugle.Quote(
        symbol="1802",
        high=81.9,
        low=80.5,
        open=80.6,
        last_price=81.8,
        last_time=datetime(2026, 11, 16, 10, 12, 5, tzinfo=TAIPEI),
        is_trial=False,
    )
    polled = datetime(2026, 11, 16, 10, 12, 40, tzinfo=TAIPEI)
    assert intraday.message(watched, intraday.ENTRY, quote, polled) == (
        "1802 台玻 觸及規則進場價 81.70（10:12 前後；10:12:05 成交 81.80）\n來源：今日名單"
    )


def _fixture_message(symbol, index, event, **track):
    polled = _poll(index)[0]
    return intraday.message(
        _track(symbol, **track), event, _quote(index, symbol), polled
    )


def test_the_fixture_days_messages():
    assert _fixture_message("2618", 1, intraday.ENTRY) == (
        "2618 長榮航 觸及規則進場價 47.75（09:01 前後；09:00:30 成交 47.80）\n來源：今日名單"
    )
    assert _fixture_message("3162", 1, intraday.ENTRY).startswith(
        "3162 精確 觸及規則進場區 72.89～76.94（09:01 前後；09:00:30 成交 74.10）"
    )
    assert _fixture_message("3162", 2, intraday.STOP).startswith(
        "3162 精確 觸及停損 70.86（10:03 前後；10:02:54 成交 67.60）"
    )
    both = _fixture_message(
        "2618", 1, intraday.ENTRY, sources=(intraday.LIST, intraday.TRACKING)
    )
    assert both.endswith("\n來源：今日名單、我的追蹤")


def test_a_locked_limit_says_so_and_what_side_is_missing():
    gap = _fixture_message("8099", 1, intraday.GAP_ABOVE_TARGET)
    assert gap.splitlines() == [
        "8099 大世科 觸及規則進場價 182.00，但開盤 200.00 已在目標一 198.63 以上，"
        "依規則不算進場，今天這檔不再通知（09:01 前後；09:00:30 成交 200.00）",
        "漲停鎖住（委買 200.00，委賣取不到）",
        "來源：今日名單",
    ]
    stop = _fixture_message("3374", 2, intraday.STOP_BEFORE_ENTRY)
    assert stop.splitlines()[:2] == [
        "3374 精材 跌破停損 480.18，進場條件不再成立（10:03 前後；10:02:55 成交 467.50）",
        "跌停鎖住（委買取不到，委賣 467.50）",
    ]
    # Not locked: no such line.
    assert "鎖住" not in _fixture_message("2618", 1, intraday.ENTRY)


def test_a_quote_without_a_trade_price_says_so():
    quote = fugle.Quote("9999", 101.0, 99.0, 99.0, None, None, False)
    text = intraday.message(_watched(), intraday.ENTRY, quote, _poll(1)[0])
    assert "（09:01 前後；成交價取不到）" in text


def test_no_template_and_no_message_gives_an_order():
    for name, template in intraday.TEMPLATES.items():
        for word in ORDER_WORDS:
            assert word not in template, (name, word)
    events = [
        intraday.ENTRY,
        intraday.STOP,
        intraday.TARGET_1,
        intraday.TARGET_2,
        intraday.STOP_BEFORE_ENTRY,
        intraday.GAP_ABOVE_TARGET,
        intraday.GAP_BELOW_INVALID,
        intraday.STOP_AND_TARGET,
        intraday.ENTRY_AND_STOP,
    ]
    for symbol in DAY["levels"]:
        for event in events:
            text = _fixture_message(symbol, 2, event)
            assert not any(word in text for word in ORDER_WORDS), text
    polled = _poll(2)[0]
    notices = [
        intraday.notice(intraday.PAUSED, polled),
        intraday.notice(intraday.RESUMED, polled),
        intraday.notice(intraday.STOPPED_DAY, polled, code="401", why="API key 無效"),
        intraday.notice(
            intraday.CAPPED, polled, total=55, limit=50, skipped_count=5, skipped="a"
        ),
    ]
    assert notices[0] == "盤中報價暫停（來源回應失敗），10:03 起；改為每 5 分鐘讀一次"
    assert notices[1] == "盤中報價恢復，10:03 起"
    for text in notices:
        assert not any(word in text for word in ORDER_WORDS), text


def test_names_are_escaped_for_telegrams_html():
    watched = intraday.track(
        "plan:1", "9999", "A&B<C>", (intraday.TRACKING,), SimpleNamespace(**BREAKOUT)
    )
    text = intraday.message(watched, intraday.ENTRY, _custom(101.0, 99.0), _poll(1)[0])
    assert text.startswith("9999 A&amp;B&lt;C&gt; 觸及")


# --- the stocks of the day ------------------------------------------------------------


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _utc(day: date, hour: int, minute: int) -> datetime:
    """A Taipei time as the models store it (UTC, naive)."""

    moment = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TAIPEI)
    return moment.astimezone(timezone.utc).replace(tzinfo=None)


def _display(levels: dict, valid_until: date) -> dict:
    """The fixture's levels as an AI pick's checked levels; a breakout's no-chase
    price 1% over its entry (over the 09:01 opens, so all four are applicable but
    8099, which opens above target one)."""

    breakout = levels["entry_type"] == "breakout"
    low = levels["breakout_price"] if breakout else levels["pullback_low"]
    high = round(low * 1.01, 2) if breakout else levels["pullback_high"]
    return {
        "entry": {"type": levels["entry_type"], "low": low, "high": high},
        "stop": levels["invalid_price"],
        "target_1": levels["target_1"],
        "target_2": levels["target_2"],
        "risk_reward": 1.5,
        "valid_sessions": 3,
        "valid_until": valid_until.isoformat(),
    }


def _instrument(db, symbol: str, name: str) -> Instrument:
    row = db.query(Instrument).filter_by(symbol=symbol).one_or_none()
    if row is None:
        row = Instrument(
            exchange="TPEx" if symbol != "2618" else "TWSE",
            symbol=symbol,
            name=name,
            status="active",
        )
        db.add(row)
        db.flush()
    return row


def _listed(
    db,
    symbols=tuple(DAY["levels"]),
    execution=MONDAY,
    *,
    status="done",
    list_date=FRIDAY,
    valid_until=None,
    displays=None,
    kind="hold",
    horizon_end=None,
):
    """The AI list (KIND, #1234) of EXECUTION (its list date Friday 11/13): one pick per
    symbol in rank order with the fixture's levels (#1148: the today list intraday
    watches); a short list's last session HORIZON_END (``checks_json``)."""

    at = _utc(execution, 8, 22)
    reading = AiListReading(
        list_kind=kind,
        session_date=execution,
        list_date=list_date,
        role="champion",
        sequence=1 + db.query(AiListReading).filter_by(session_date=execution).count(),
        trigger="scheduler",
        prompt_version=PROMPT_VERSION,
        prompt_sha256="0" * 64,
        schema_sha256="0" * 64,
        model_alias="sonnet",
        llm_model="claude-sonnet-5-5",
        pool_phase="morning",
        cutoff_at=at,
        input_hash="0" * 64,
        input_json={"candidates": []},
        status=status,
        output_json={} if status == "done" else None,
        checks_json={"horizon_end": horizon_end.isoformat()} if horizon_end else {},
        attempts=1,
        attempts_json=[],
        duration_ms=1000,
        usage_json={},
        started_at=at,
        finished_at=at,
    )
    db.add(reading)
    db.flush()
    picks = {}
    if status != "done":
        db.commit()
        return picks
    until = valid_until or execution + timedelta(days=2)
    for rank, symbol in enumerate(symbols, start=1):
        levels = DAY["levels"][symbol]
        stock = _instrument(db, symbol, levels["name"])
        shown = (displays or {}).get(symbol, _display(levels, until))
        pick = AiListPick(
            list_kind=kind,
            reading_id=reading.id,
            session_date=execution,
            prompt_version=PROMPT_VERSION,
            role="champion",
            rank=rank,
            instrument_id=stock.id,
            symbol=symbol,
            pool_sources_json=[],
            on_rule_list=False,
            setup="breakout"
            if levels["entry_type"] == "breakout"
            else "pullback_support",
            basis_json=["technical"],
            basis_primary="technical",
            confidence="medium",
            levels_json={},
            levels_check_json={},
            display_levels_json=shown,
            risk_reward=1.5 if shown else None,
            valid_sessions=3,
            valid_until=until,
            exit_conditions_json=[],
            reasons_json=[],
            rule_levels_json=None,
        )
        db.add(pick)
        db.flush()
        picks[symbol] = pick
    db.commit()
    return picks


def _rule_listed(db, symbols=tuple(DAY["levels"]), execution=MONDAY):
    """The background rule list of Friday 11/13 (#1148: no longer watched)."""

    run = CandidateRun(
        trading_date=FRIDAY,
        score_version=CANDIDATE_SCORE_READ_VERSIONS[0],
        computed_at=_utc(FRIDAY, 21, 40),
    )
    db.add(run)
    db.flush()
    signals = {}
    for rank, symbol in enumerate(symbols, start=1):
        levels = DAY["levels"][symbol]
        instrument = _instrument(db, symbol, levels["name"])
        signal = Signal(
            signal_key=f"analysis-{symbol}-2026-11-13",
            signal_date=FRIDAY,
            instrument_id=instrument.id,
            status="conditional",
            entry_type=levels["entry_type"],
            breakout_price=levels["breakout_price"],
            pullback_low=levels["pullback_low"],
            pullback_high=levels["pullback_high"],
            invalid_price=levels["invalid_price"],
            target_1=levels["target_1"],
            target_2=levels["target_2"],
            earliest_execution_date=execution,
        )
        db.add(signal)
        db.flush()
        db.add(
            DailyCandidate(
                candidate_run_id=run.id,
                trading_date=FRIDAY,
                instrument_id=instrument.id,
                signal_id=signal.id,
                strategy="breakout_v3",
                score_version=run.score_version,
                total_score=1.0,
                weight_coverage=1.0,
                rank=rank,
                data_as_of=FRIDAY,
            )
        )
        signals[symbol] = signal
    db.commit()
    return signals


def _plan(db, source, *, status="pending", created=None, cancelled=None, **levels):
    """A plan of a rule SOURCE signal, or (an AiListPick) of an AI list pick."""

    if isinstance(source, AiListPick):
        values = dict(intraday.pick_levels(source.display_levels_json)._asdict())
        extra = {
            "signal_id": None,
            "ai_list_pick_id": source.id,
            "source_kind": "ai_list",
            "strategy": "ai_list_v1",
            "plan_date": FRIDAY,
            "earliest_execution_date": source.session_date,
        }
        instrument_id = source.instrument_id
    else:
        values = {
            "entry_type": source.entry_type,
            "breakout_price": source.breakout_price,
            "pullback_low": source.pullback_low,
            "pullback_high": source.pullback_high,
            "invalid_price": source.invalid_price,
            "target_1": source.target_1,
            "target_2": source.target_2,
        }
        extra = {
            "signal_id": source.id,
            "source_kind": "candidate",
            "strategy": "breakout_v3",
            "plan_date": source.signal_date,
            "earliest_execution_date": source.earliest_execution_date,
        }
        instrument_id = source.instrument_id
    values.update(levels)
    plan = TrackingPlan(
        instrument_id=instrument_id,
        tracking_version="plan_tracking_v2",
        status=status,
        created_at=created or _utc(FRIDAY, 22, 0),
        cancelled_at=cancelled,
        **extra,
        **values,
    )
    db.add(plan)
    db.commit()
    return plan


def _other_signal(db, symbol, name, day=date(2026, 11, 3)):
    instrument = Instrument(exchange="TWSE", symbol=symbol, name=name, status="active")
    db.add(instrument)
    db.flush()
    signal = Signal(
        signal_key=f"analysis-{symbol}-{day}",
        signal_date=day,
        instrument_id=instrument.id,
        status="conditional",
        **BREAKOUT,
        earliest_execution_date=day + timedelta(days=1),
    )
    db.add(signal)
    db.commit()
    return signal


NINE = datetime(2026, 11, 16, 9, 0, tzinfo=TAIPEI)


def test_the_today_list_is_the_ai_list_in_rank_order_with_its_levels(db):
    _listed(db)
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [t.symbol for t in tracks] == ["2618", "3374", "8099", "3162"]
    assert all(t.sources == (intraday.LIST,) and t.ai for t in tracks)
    pullback = tracks[3]
    assert (pullback.zone_low, pullback.zone_high, pullback.invalid) == (
        72.89,
        76.94,
        70.86,
    )
    assert (tracks[0].breakout, tracks[0].target_1, tracks[0].target_2) == (
        47.75,
        50.05,
        52.06,
    )
    assert tracks[0].no_chase == 48.23 and pullback.no_chase is None
    assert not any(t.corporate for t in tracks)


def test_the_background_rule_list_is_not_watched(db):
    """#1142 3/4 Q3-6 A: the rule list's levels send nothing; only the AI list's."""

    _rule_listed(db)
    assert intraday.read_tracks(db, MONDAY, NINE) == []
    _listed(db, symbols=("2618",))
    assert [t.key[:5] for t in intraday.read_tracks(db, MONDAY, NINE)] == ["pick:"]


def test_a_list_of_a_later_day_is_not_watched(db):
    _listed(db, execution=date(2026, 11, 17))
    assert intraday.read_tracks(db, MONDAY, NINE) == []


def test_picks_failing_their_check_or_past_their_validity_are_not_watched(db):
    """AC-2: a pick whose levels failed the check, or past ``valid_until``, sends nothing."""

    _listed(db, displays={"3374": None}, valid_until=MONDAY)
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [t.symbol for t in tracks] == ["2618", "8099", "3162"]
    assert intraday.read_tracks(db, date(2026, 11, 17), NINE) == []


def test_a_failed_day_watches_the_list_the_page_shows(db):
    """Today failed: the page shows Friday's list, valid through Monday, and so does this."""

    _listed(db, execution=FRIDAY, list_date=date(2026, 11, 12), valid_until=MONDAY)
    _listed(db, status="failed")
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [t.symbol for t in tracks] == ["2618", "3374", "8099", "3162"]


def test_a_corporate_action_since_the_list_date_is_not_watched(db):
    """#1148 Q2 A: an action stored after the list date (and up to today) puts the
    levels on another basis: the track is marked and only told once."""

    _listed(db, execution=FRIDAY, list_date=date(2026, 11, 12), valid_until=MONDAY)
    stock = db.query(Instrument).filter_by(symbol="3162").one()
    db.add(
        CorporateAction(
            instrument_id=stock.id,
            action_date=FRIDAY,
            action_type="dividend",
            details_json={},
            source="fixture",
        )
    )
    db.commit()
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [(t.symbol, t.corporate) for t in tracks] == [
        ("2618", False),
        ("3374", False),
        ("8099", False),
        ("3162", True),
    ]


def _announce(db, folder, *rows):
    """Friday evening's capture of each exchange's announced ex-rights table (#1942)
    with the (code, day) ROWS of its stocks."""

    for exchange, feed in ANNOUNCED_ACTION_FEEDS.items():
        source, endpoint, code_key, date_key = feed
        listed = {
            row.symbol for row in db.query(Instrument).filter_by(exchange=exchange)
        }
        path = folder / f"announced-{source}.json"
        path.write_text(
            json.dumps(
                [
                    {code_key: code, date_key: f"{day.year - 1911}{day:%m%d}"}
                    for code, day in rows
                    if code in listed
                ]
            ),
            encoding="utf-8",
        )
        db.add(
            RawPayload(
                source=source,
                endpoint=endpoint,
                payload_path=str(path),
                collected_at=_utc(FRIDAY, 21, 30),
            )
        )
    db.commit()


def test_an_ex_rights_day_only_announced_is_not_watched(db, tmp_path):
    """#1942: on the morning of the day corporate_actions has no row yet; the pick and
    the ai_list plan (left with levels of its own) are marked, a rule plan is not."""

    picks = _listed(db)
    ai_plan = _plan(db, picks["3162"], target_1=82.0)
    rule_plan = _plan(db, _other_signal(db, "2330", "台積電"))
    _announce(
        db,
        tmp_path,
        ("3162", MONDAY),
        ("2330", MONDAY),
        ("2618", date(2026, 11, 17)),
        ("8099", FRIDAY),
    )
    assert db.query(CorporateAction).count() == 0
    corporate = {t.key: t.corporate for t in intraday.read_tracks(db, MONDAY, NINE)}
    assert corporate == {
        **{f"pick:{pick.id}": code == "3162" for code, pick in picks.items()},
        f"plan:{ai_plan.id}": True,
        f"plan:{rule_plan.id}": False,
    }


def test_a_listed_stock_also_tracked_is_one_track_with_both_sources(db):
    picks = _listed(db)
    _plan(db, picks["2618"])
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [t.symbol for t in tracks] == ["2618", "3374", "8099", "3162"]
    assert tracks[0].sources == (intraday.LIST, intraday.TRACKING)
    assert tracks[0].key == f"pick:{picks['2618'].id}"


def test_the_open_plans_after_the_list_by_creation(db):
    _listed(db, symbols=("2618",))
    older = _other_signal(db, "2330", "台積電")
    newer = _other_signal(db, "1101", "台泥")
    triggered = _plan(
        db, newer, status="triggered", created=_utc(date(2026, 11, 5), 20, 0)
    )
    pending = _plan(db, older, created=_utc(date(2026, 11, 4), 20, 0))
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [(t.symbol, t.key, t.entered) for t in tracks] == [
        ("2618", tracks[0].key, False),
        ("2330", f"plan:{pending.id}", False),
        ("1101", f"plan:{triggered.id}", True),
    ]
    assert tracks[1].sources == (intraday.TRACKING,)
    # A rule signal's plan keeps the rule templates.
    assert not tracks[1].ai


def test_an_ai_list_plan_is_watched_with_the_ai_wording_and_its_basis(db):
    """A plan from the AI list (no signal) is a track marked AI; a corporate action
    after its plan date leaves it unwatched (#1148 Q2 A)."""

    picks = _listed(
        db, execution=FRIDAY, list_date=date(2026, 11, 12), valid_until=FRIDAY
    )
    plan = _plan(db, picks["2618"])
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [(t.key, t.sources, t.ai, t.corporate) for t in tracks] == [
        (f"plan:{plan.id}", (intraday.TRACKING,), True, False)
    ]
    db.add(
        CorporateAction(
            instrument_id=picks["2618"].instrument_id,
            action_date=MONDAY,
            action_type="dividend",
            details_json={},
            source="fixture",
        )
    )
    db.commit()
    assert [t.corporate for t in intraday.read_tracks(db, MONDAY, NINE)] == [True]


def test_closed_cancelled_and_intraday_plans_are_left_out(db):
    signal = _other_signal(db, "2330", "台積電")
    _plan(db, signal, status="target_hit")
    other = _other_signal(db, "1101", "台泥")
    _plan(db, other, cancelled=_utc(MONDAY, 8, 0))
    late = _other_signal(db, "2454", "聯發科")
    # Added during the session: not watched that day.
    _plan(db, late, created=_utc(MONDAY, 9, 30))
    assert intraday.read_tracks(db, MONDAY, NINE) == []


# --- #1234: the short and hold lists ---------------------------------------------------


def test_both_lists_are_watched_short_first_each_marked(db):
    """#1234 AC-1: the short list by rank, then the hold list by rank; each track knows
    its list, and a stock on both is a track of each (one quote asked for it)."""

    hold = _listed(db, symbols=("2618", "3162"))
    short = _listed(
        db, symbols=("3374", "2618"), kind="short", horizon_end=date(2026, 11, 20)
    )
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [(t.key, t.list_kind) for t in tracks] == [
        (f"pick:{short['3374'].id}", "short"),
        (f"pick:{short['2618'].id}", "short"),
        (f"pick:{hold['2618'].id}", "hold"),
        (f"pick:{hold['3162'].id}", "hold"),
    ]
    assert intraday.symbols_of(tracks) == ["3374", "2618", "3162"]


def test_a_short_list_past_its_horizon_is_not_watched(db):
    """#1234 AC-1: a short list is not watched after its last session (horizon_end),
    even when the page still shows it; its last session is."""

    _listed(
        db,
        symbols=("2618",),
        kind="short",
        execution=FRIDAY,
        valid_until=date(2026, 11, 20),
        horizon_end=FRIDAY,
    )
    _listed(db, symbols=("3162",))
    assert [t.symbol for t in intraday.read_tracks(db, MONDAY, NINE)] == ["3162"]
    assert [t.symbol for t in intraday.read_tracks(db, FRIDAY, NINE)] == ["2618"]


def test_a_plan_from_either_list_is_marked_with_its_list(db):
    """#1234: a plan from a short pick no longer listed today keeps 【短線】; a plan of a
    listed pick with the same levels joins that list's track."""

    short = _listed(
        db,
        symbols=("2618",),
        kind="short",
        execution=FRIDAY,
        list_date=date(2026, 11, 12),
        valid_until=FRIDAY,
    )
    hold = _listed(db, symbols=("3162",))
    plan = _plan(db, short["2618"])
    _plan(db, hold["3162"])
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    assert [(t.key, t.sources, t.list_kind) for t in tracks] == [
        (
            f"pick:{hold['3162'].id}",
            (intraday.LIST, intraday.TRACKING),
            "hold",
        ),
        (f"plan:{plan.id}", (intraday.TRACKING,), "short"),
    ]


@pytest.mark.parametrize(("plans", "asked"), [(0, 15), (35, 50), (60, 50)])
def test_short_5_hold_10_and_my_plans_stay_in_fugles_minute_limit(plans, asked):
    """#1234 AC-2: one request a stock a minute (docs/DATA_SOURCES.md 盤中報價: the free
    plan's 60 a minute). The worst case has no stock on two lists: short 5 + hold 10 +
    the plans' stocks, capped at fugle.MAX_SYMBOLS = 60 - 10; the lists are never the
    ones left out. A stock on both lists or also tracked is asked once."""

    from worker.ai_list_reading import MAX_PICKS, SHORT_MAX_PICKS

    assert (SHORT_MAX_PICKS, MAX_PICKS, fugle.MAX_SYMBOLS) == (5, 10, 50)

    def make(key, symbol, kind=None):
        return dataclasses.replace(_ai_track(), key=key, symbol=symbol, list_kind=kind)

    short = [make(f"pick:{n}", f"S{n}", "short") for n in range(SHORT_MAX_PICKS)]
    hold = [make(f"pick:{10 + n}", f"H{n}", "hold") for n in range(MAX_PICKS)]
    # Each plan's own stock, and one plan more of a listed stock (no request more).
    tracked = [make(f"plan:{n}", f"P{n}") for n in range(plans)]
    tracked.append(make("plan:999", "S0"))
    kept, skipped = fugle.cap(intraday.symbols_of(short + hold + tracked))
    assert len(kept) == asked <= fugle.MAX_SYMBOLS < 60
    assert kept[:15] == [t.symbol for t in short + hold]
    assert len(skipped) == max(0, 15 + plans - fugle.MAX_SYMBOLS)


def _short_list_breaks(monkeypatch):
    """The short list raises when read; the hold list as before."""

    from app import ai_list

    shown = ai_list.shown_reading

    def broken(session, day, kind=ai_list.HOLD):
        if kind == ai_list.SHORT:
            raise RuntimeError("fixture short list")
        return shown(session, day, kind)

    monkeypatch.setattr(ai_list, "shown_reading", broken)


def test_a_list_that_cannot_be_read_leaves_the_other_and_the_plans(db, monkeypatch):
    """#1234 review 7397880695 必修 1: the short list raising is left out and told;
    the hold list and my tracking are read as before."""

    hold = _listed(db, symbols=("3162",))
    _listed(db, symbols=("2618",), kind="short", horizon_end=date(2026, 11, 20))
    signal = _other_signal(db, "2330", "台積電")
    plan = _plan(db, signal, created=_utc(date(2026, 11, 4), 20, 0))
    _short_list_breaks(monkeypatch)
    unreadable = []
    tracks = intraday.read_tracks(db, MONDAY, NINE, unreadable)
    assert [t.key for t in tracks] == [f"pick:{hold['3162'].id}", f"plan:{plan.id}"]
    assert unreadable == [("short", "RuntimeError")]


@linux_only
def test_a_run_goes_on_without_a_list_that_cannot_be_read(env, monkeypatch):
    """The run logs the list it could not read and sends the other's messages."""

    _listed(env.db)
    _listed(env.db, symbols=("2618",), kind="short", horizon_end=date(2026, 11, 20))
    _short_list_breaks(monkeypatch)
    result = _run(env)
    assert result.sent == SENT
    log = _log(env)
    assert "--- list kind=short unreadable error=RuntimeError" in log
    assert "--- result status=finished" in log


def test_the_list_names_are_the_pages():
    from app import ai_list

    assert intraday.LIST_KIND_TEXT == ai_list.KIND_TEXT


@pytest.mark.parametrize(
    ("kind", "label"), [("short", "【短線】"), ("hold", "【持有】")]
)
def test_each_lists_messages_begin_with_its_name_and_give_no_order(kind, label):
    """#1234 AC-1: entry, stop and targets of either list: the first line begins with the
    list's name and says 「AI 推論，未經驗證」; no order words."""

    quote = _custom(101, 100, open_=100.5)
    polled = datetime(2026, 11, 16, 2, 0, tzinfo=timezone.utc)
    watched = dataclasses.replace(_ai_track(), list_kind=kind)
    for event in (
        intraday.ENTRY,
        intraday.STOP,
        intraday.TARGET_1,
        intraday.TARGET_2,
        intraday.STOP_BEFORE_ENTRY,
        intraday.GAP_ABOVE_TARGET,
        intraday.GAP_BELOW_INVALID,
        intraday.STOP_AND_TARGET,
        intraday.ENTRY_AND_STOP,
    ):
        first = intraday.message(watched, event, quote, polled).split("\n")[0]
        assert first.startswith(f"{label}9999 測試 "), event
        assert "AI 推論，未經驗證" in first, event
        assert not any(word in first for word in ORDER_WORDS), event
    for event, reason in (
        (intraday.NOT_APPLICABLE, "gap_above_entry_high"),
        (intraday.CORPORATE_ACTION, None),
    ):
        text = intraday.pick_notice(watched, event, reason)
        assert text.startswith(f"{label}開盤後檢查：9999 測試 "), event
        assert "AI 推論，未經驗證" in text, event
        assert not any(word in text for word in ORDER_WORDS), event


@linux_only
def test_a_stock_on_both_lists_is_told_by_each(env):
    """#1234 AC-1: 3162 on both lists with other levels: each list's entry and stop are
    sent on its own, marked with its list; 2618 on the short list only."""

    zone = DAY["levels"]["3162"]
    lower = {
        **_display(zone, MONDAY + timedelta(days=2)),
        "entry": {"type": "pullback", "low": 72.0, "high": 74.0},
        "stop": 70.0,
    }
    _listed(env.db, symbols=("3162",))
    _listed(
        env.db,
        symbols=("2618", "3162"),
        kind="short",
        horizon_end=date(2026, 11, 20),
        displays={"3162": lower},
    )
    result = _run(env)
    heads = [text.split("（")[0] for text in result.sent]
    assert heads == [
        "【短線】2618 長榮航 觸及 AI 進場價 47.75",
        # The hold zone is met at 09:01, the short one's lower zone later.
        "【持有】3162 精確 觸及 AI 進場區 72.89～76.94",
        "【短線】3162 精確 觸及 AI 進場區 72.00～74.00",
        "【短線】3162 精確 觸及 AI 停損 70.00",
        "【持有】3162 精確 觸及 AI 停損 70.86",
    ]
    # One quote a minute of 3162 for both its tracks.
    assert "--- poll at=09:00:00 symbols=2 " in _log(env)


# --- AC-4: the run --------------------------------------------------------------------


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start
        self.slept = 0.0

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.now += timedelta(seconds=seconds)


def _fixture_fetch(clock):
    """The fixture's quote of the latest poll at or before the clock, 120 ms each."""

    def fetch(symbol):
        latest = max(
            (
                index
                for index, poll in enumerate(DAY["polls"])
                if _at(poll["at"]) <= clock.now
            ),
            default=0,
        )
        body = DAY["polls"][latest]["quotes"][symbol]
        quote, reason = fugle.parse(symbol, body)
        return fugle.Fetched(symbol, "200", 120, quote=quote, reason=reason)

    return fetch


def _closed(db, day: date) -> None:
    raw = RawPayload(
        source="twse",
        endpoint="fixture-holiday-schedule",
        sha256=f"{day:%Y%m%d}".ljust(64, "0"),
        data_as_of=day.isoformat(),
    )
    db.add(raw)
    db.flush()
    db.add(
        TradingCalendarDay(
            exchange="TWSE",
            calendar_date=day,
            year=day.year,
            kind="closed",
            name="放假",
            description="",
            source="twse_holiday_schedule",
            collected_at=datetime(2026, 1, 1),
            raw_payload_id=raw.id,
        )
    )
    db.commit()


ENV = {
    fugle.KEY_ENV: "fugle-secret-key",
    "TELEGRAM_BOT_TOKEN": "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "TELEGRAM_CHAT_ID": "42",
}


@pytest.fixture
def env(tmp_path, monkeypatch, db):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    monkeypatch.setenv("STOCK_DATA_DIR", str(data))
    monkeypatch.setattr(intraday, "_session", lambda: contextlib.nullcontext(db))
    return SimpleNamespace(data=data, logs=data / "logs", db=db)


def _args(*argv):
    parser = argparse.ArgumentParser()
    intraday.add_arguments(parser)
    args = parser.parse_args(list(argv))
    assert intraday.argument_problem(args) is None
    return args


def _run(env, start="08:59:00", *, environ=ENV, fetch=None, mode="--send", extra=()):
    clock = Clock(_at(f"2026-11-16T{start}+08:00"))
    sent: list[str] = []

    def send(text):
        sent.append(text)
        return {"status": "sent", "attempts": 1, "message_id": str(len(sent))}

    out = io.StringIO()
    runner = intraday.Run(
        _args(mode, "--trigger", "scheduler", "--log-dir", str(env.logs), *extra),
        clock=clock,
        sleep=clock.sleep,
        fetch=fetch(clock) if fetch else _fixture_fetch(clock),
        send=send,
        environ=environ,
        out=out,
        workers=1,
    )
    code = runner.run()
    return SimpleNamespace(code=code, sent=sent, out=out.getvalue(), clock=clock)


def _log(env) -> str:
    return intraday.log_path(env.logs, MONDAY).read_text(encoding="utf-8")


def _lines(env) -> list[dict]:
    path = intraday.events_path(env.logs, MONDAY)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _jsonl(env) -> list[dict]:
    """The jsonl's events (the ``levels`` lines of #808 AC-3 left out)."""

    return [record for record in _lines(env) if intraday.LEVELS not in record]


@linux_only
def test_a_trading_day_polls_every_minute_from_0900_to_1330_and_ends(env):
    _listed(env.db)
    result = _run(env)
    assert result.code == 0
    log = _log(env)
    lines = log.splitlines()
    assert lines[0].startswith("===== 2026-11-16T08:59:00+08:00 start job=intraday")
    assert "trigger=scheduler date=2026-11-16 configured=yes dry_run=no" in lines[0]
    assert lines[1] == "--- targets tracks=4 list=4 tracking=0 both=0 symbols=4"
    polls = [line for line in lines if line.startswith("--- poll ")]
    assert len(polls) == intraday.POLLS_PER_DAY == 271
    assert polls[0].startswith("--- poll at=09:00:00 symbols=4 ok=4 codes=200:4")
    assert polls[-1].startswith("--- poll at=13:30:00 ")
    # The milliseconds and the lag of lastUpdated (09:01: 09:00:55, 5 seconds).
    assert polls[1] == (
        "--- poll at=09:01:00 symbols=4 ok=4 codes=200:4 ms_median=120 ms_max=120"
        " lag_median=5 lag_max=5"
    )
    assert lines[-2] == (
        "--- result status=finished polls=271 ok_polls=271 events=5 symbols=4"
    )
    assert lines[-1].startswith("===== 2026-11-16T13:30:00+08:00 end exit=0")
    events = [(r["symbol"], r["event"]) for r in _jsonl(env)]
    assert events == [
        ("2618", "entry"),
        ("8099", "not_applicable"),
        ("3162", "entry"),
        ("3374", "stop_before_entry"),
        ("3162", "stop"),
    ]
    assert all(r["status"] == "sent" for r in _jsonl(env))
    assert len(result.sent) == 5
    assert "--- event key=" in log and "event=not_applicable status=sent" in log
    assert "--- open_check key=" in log and "reason=open_at_or_above_target" in log
    # The key and the token never reach the record.
    for text in (
        log,
        intraday.events_path(env.logs, MONDAY).read_text("utf-8"),
        result.out,
    ):
        assert ENV[fugle.KEY_ENV] not in text
        assert ENV["TELEGRAM_BOT_TOKEN"] not in text


@linux_only
def test_a_restarted_run_reads_the_days_events_and_sends_nothing_twice(env):
    _listed(env.db)
    first = _run(env)
    assert len(first.sent) == 5
    # Recreated at 11:00: the same day, the same stocks, nothing new.
    again = _run(env, start="11:00:10")
    assert again.sent == []
    assert intraday.day_results(env.logs, MONDAY) == [intraday.FINISHED] * 2
    assert len(_jsonl(env)) == 5
    # Of the tracks still watched (2618; 3374, 8099 and 3162 ended), all go on from
    # their last round: restored + missing is the tracks asked and not done.
    assert "--- levels_restored restored=1 missing=-" in _log(env)


@linux_only
def test_a_run_killed_midway_goes_on_without_resending(env):
    _listed(env.db)
    # Killed after the 09:01 round: three events sent, the jsonl has them.
    _run(env, extra=())  # a full day first, to fill the jsonl
    records = _jsonl(env)
    path = intraday.events_path(env.logs, MONDAY)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records[:3]),
        encoding="utf-8",
    )
    again = _run(env, start="10:30:00")
    assert len(again.sent) == 2
    assert again.sent[0].startswith("【持有】3374 精材 跌破 AI 停損 480.18")
    assert again.sent[1].startswith("【持有】3162 精確 觸及 AI 停損 70.86")
    assert len(_jsonl(env)) == 5
    # The cut jsonl had no levels line: the tracks still watched are logged.
    assert "--- levels_restored restored=0 missing=" in _log(env)


def _pullback_after_its_high(clock):
    """3162 (zone 72.89～76.94, stop 70.86, target one 81.37): it opens at 79, reaches 82
    (over target one) by 13:25 before any entry, then from 13:26 falls into the zone (the
    entry); its high since the open stays 82, no new high."""

    def fetch(symbol):
        before = clock.now < _at("2026-11-16T13:26:00+08:00")
        low, last = (78.0, 78.5) if before else (75.0, 76.0)
        body = dict(
            DAY["polls"][2]["quotes"][symbol],
            openPrice=79.0,
            highPrice=82.0,
            lowPrice=low,
            lastPrice=last,
            lastTrade={"price": last, "size": 1, "time": 1794806700000000},
        )
        quote, reason = fugle.parse(symbol, body)
        return fugle.Fetched(symbol, "200", 10, quote=quote, reason=reason)

    return fetch


@linux_only
def test_a_restarted_run_goes_on_from_the_last_rounds_high_and_low(env):
    """#808 AC-3: a pullback entered after its high of the day over target one. Restarted,
    its first round compares with the last round's high (82, over target one already),
    not the open's (none): no 觸及目標一."""

    _listed(env.db, symbols=("3162",))
    first = _run(env, start="13:25:00", fetch=_pullback_after_its_high)
    assert [r["event"] for r in _jsonl(env)] == [intraday.ENTRY]
    assert len(first.sent) == 1
    key = _jsonl(env)[0]["key"]
    levels = [r for r in _lines(env) if intraday.LEVELS in r]
    assert len(levels) == 6  # 13:25 to 13:30, one line a round
    rules = ["pullback", None, 72.89, 76.94, 70.86, 81.37, 87.03]
    assert levels[-1][intraday.LEVELS] == {
        key: {"high": 82.0, "low": 75.0, "last": 76.0, "levels": rules}
    }
    assert intraday.day_levels(intraday.events_path(env.logs, MONDAY)) == {
        key: intraday.Saved(82.0, 75.0, 76.0, tuple(rules))
    }
    # The levels lines are no event (sent_events) and no result (day_results).
    assert intraday.sent_events(intraday.events_path(env.logs, MONDAY)) == {
        key: [intraday.ENTRY]
    }
    assert intraday.day_results(env.logs, MONDAY) == [intraday.FINISHED]

    again = _run(env, start="13:28:10", fetch=_pullback_after_its_high)
    assert again.sent == []
    assert [r["event"] for r in _jsonl(env)] == [intraday.ENTRY]
    assert "--- levels_restored restored=1 missing=-" in _log(env)


@linux_only
def test_without_the_last_rounds_levels_the_first_round_takes_the_open(env):
    """A jsonl of the events only (a run of before #808): the restarted run goes on as it
    did, from the high and low since the open, and says which tracks had no levels."""

    _listed(env.db, symbols=("3162",))
    _run(env, start="13:25:00", fetch=_pullback_after_its_high)
    path = intraday.events_path(env.logs, MONDAY)
    events = _jsonl(env)
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in events),
        encoding="utf-8",
    )
    again = _run(env, start="13:28:10", fetch=_pullback_after_its_high)
    assert [text.split("（")[0] for text in again.sent] == [
        "【持有】3162 精確 觸及 AI 目標一 81.37"
    ]
    assert f"--- levels_restored restored=0 missing={events[0]['key']}" in _log(env)


@linux_only
def test_a_plan_whose_levels_changed_takes_the_open_after_a_restart(env):
    """#808 review 6912722520 item 1: the user lowers a plan's target one from 85 to 81
    after its last round (high 82). The restarted run does not compare with the 82 of
    the old levels (that would never tell 觸及目標一): its first round takes the high
    since the open, 82 ≥ 81."""

    signal = _listed(env.db, symbols=("3162",), execution=FRIDAY)["3162"]
    plan = _plan(env.db, signal, target_1=85.0)
    _run(env, start="13:25:00", fetch=_pullback_after_its_high)
    assert [r["event"] for r in _jsonl(env)] == [intraday.ENTRY]
    assert _jsonl(env)[0]["key"] == f"plan:{plan.id}"
    plan.target_1 = 81.0
    env.db.commit()
    again = _run(env, start="13:28:10", fetch=_pullback_after_its_high)
    assert [text.split("（")[0] for text in again.sent] == [
        "【持有】3162 精確 觸及 AI 目標一 81.00"
    ]
    assert f"--- levels_restored restored=0 missing=plan:{plan.id}" in _log(env)


def test_the_levels_read_back_are_the_last_rounds(tmp_path):
    rules = '"levels": ["breakout", 100.0, null, null, 95.0, 110.0, 120.0]'
    path = tmp_path / "intraday.jsonl"
    path.write_text(
        "\n".join(
            [
                '{"at": "09:00", "levels": {"plan:1": {"high": 10, "low": 9, "last": 9.5, '
                + rules
                + "}}}",
                '{"at": "09:00", "key": "plan:1", "symbol": "9999", "event": "entry"}',
                "not json",
                '{"at": "09:01", "levels": {"plan:1": {"high": 11, "low": 9, "last": null, '
                + rules
                + '}, "plan:2": {"high": null, "low": 5, "last": 5, '
                + rules
                + '}, "plan:3": {"high": 6, "low": 5, "last": 5}}}',
                '{"at": "09:02", "levels": "broken"}',
                # plan:1 not judged on 09:03 (a timeout): its 09:01 line stands.
                '{"at": "09:03", "levels": {"plan:4": {"high": 7, "low": 6, "last": 6, '
                + rules
                + "}}}",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    breakout = ("breakout", 100.0, None, None, 95.0, 110.0, 120.0)
    assert intraday.day_levels(path) == {
        "plan:1": intraday.Saved(11, 9, None, breakout),
        "plan:4": intraday.Saved(7, 6, 6, breakout),
    }
    assert intraday.sent_events(path) == {"plan:1": [intraday.ENTRY]}
    assert intraday.day_levels(tmp_path / "missing.jsonl") == {}
    watched = _watched()
    assert intraday.rule_levels(watched) == breakout
    saved = intraday.Saved(111.0, 99.0, 100.0, breakout)
    state = intraday.resumed(watched, [intraday.ENTRY], saved)
    assert (state.entered, state.high, state.low, state.last) == (
        True,
        111.0,
        99.0,
        100.0,
    )
    # Over target one already on the last round: no 觸及目標一 again.
    assert intraday.judge(watched, state, _custom(112.0, 99.0))[0] == []
    # Recorded by other levels: as without them.
    other = intraday.Saved(111.0, 99.0, 100.0, (*breakout[:5], 115.0, 120.0))
    assert intraday.resumed(watched, [intraday.ENTRY], other).high is None


def test_a_line_cut_off_is_ended_before_the_next_is_added(tmp_path):
    path = tmp_path / "intraday.jsonl"
    path.write_text('{"at": "09:00", "key": "plan:1", "event": "entry"}\n{"at": "09:0')
    intraday._append(path, '{"at": "09:01", "key": "plan:1", "event": "target_1"}')
    intraday._append(path, '{"at": "09:02", "key": "plan:1", "event": "target_2"}')
    assert path.read_text().splitlines()[1:] == [
        '{"at": "09:0',
        '{"at": "09:01", "key": "plan:1", "event": "target_1"}',
        '{"at": "09:02", "key": "plan:1", "event": "target_2"}',
    ]
    assert intraday.sent_events(path) == {
        "plan:1": [intraday.ENTRY, intraday.TARGET_1, intraday.TARGET_2]
    }
    fresh = tmp_path / "fresh.jsonl"
    intraday._append(fresh, "{}")
    assert fresh.read_bytes() == b"{}\n"


@linux_only
def test_a_closed_day_logs_one_line_and_ends(env):
    _listed(env.db)
    _closed(env.db, MONDAY)
    result = _run(env)
    assert result.code == 0 and result.sent == []
    results = [line for line in _log(env).splitlines() if line.startswith("--- ")]
    assert results == ["--- result status=skipped reason=non_trading_day"]
    assert result.clock.slept == 0
    assert intraday.day_done(env.logs, MONDAY)


@linux_only
def test_without_a_key_the_run_records_not_configured_and_ends(env):
    _listed(env.db)
    environ = {k: v for k, v in ENV.items() if k != fugle.KEY_ENV}
    result = _run(env, environ=environ)
    assert result.code == 0 and result.sent == []
    assert intraday.day_results(env.logs, MONDAY) == [intraday.NOT_CONFIGURED]
    assert "--- result status=not_configured missing=FUGLE_API_KEY" in _log(env)
    # Not done: a key set later the same morning is caught up by serve.
    assert not intraday.day_done(env.logs, MONDAY)
    environ = {k: v for k, v in ENV.items() if k != "TELEGRAM_CHAT_ID"}
    _run(env, environ=environ)
    assert "missing=TELEGRAM_CHAT_ID" in _log(env)


@linux_only
def test_maintenance_mode_does_not_stop_it(env):
    _listed(env.db)
    marker = job.maintenance_path(env.data)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps({"since_epoch": 0, "reason": "回補"}), encoding="utf-8"
    )
    result = _run(env, start="13:28:00")
    assert len(result.sent) == 5
    assert intraday.day_results(env.logs, MONDAY) == [intraday.FINISHED]


@linux_only
def test_a_busy_lock_and_a_late_start_skip(env):
    _listed(env.db)
    holder = job.FileLock(job.lock_path(env.data, intraday.LOCK))
    assert holder.acquire()
    try:
        _run(env)
    finally:
        holder.release()
    _run(env, start="13:30:00")
    assert intraday.day_results(env.logs, MONDAY) == [
        "skipped reason=already_running",
        "skipped reason=too_late",
    ]


@linux_only
def test_a_day_without_stocks_ends_at_once(env):
    result = _run(env)
    assert intraday.day_results(env.logs, MONDAY) == ["skipped reason=no_targets"]
    assert result.clock.slept == 0


def _failing(answers):
    """A fetch that answers with ANSWERS[i] (a code) on the i-th round, the last after."""

    def make(clock):
        rounds: list[datetime] = []

        def fetch(symbol):
            if not rounds or rounds[-1] != clock.now:
                rounds.append(clock.now)
            code = answers[min(len(rounds), len(answers)) - 1]
            if code == "200":
                return _fixture_fetch(clock)(symbol)
            reason = fugle.STOP_DAY_CODES.get(int(code), "") if code.isdigit() else code
            return fugle.Fetched(symbol, code, 10000, reason=reason)

        return fetch

    return make


@linux_only
@pytest.mark.parametrize(
    "code, why",
    [("401", "API key 無效"), ("403", "方案不支援"), ("429", "超過呼叫上限")],
)
def test_a_refused_key_stops_the_days_reading_with_one_message(env, code, why):
    _listed(env.db)
    result = _run(env, fetch=_failing(["200", "200", code]))
    assert (
        result.sent[-1] == f"盤中報價今天停止讀取（富果回應 {code}：{why}），09:02 起"
    )
    log = _log(env)
    assert len([line for line in log.splitlines() if line.startswith("--- poll ")]) == 3
    assert (
        f"--- result status=stopped reason={fugle.STOP_DAY_CODES[int(code)]} code={code}"
        in log
    )
    assert intraday.day_done(env.logs, MONDAY)


@linux_only
def test_five_failed_rounds_slow_down_and_tell_once_each_way(env):
    _listed(env.db)
    answers = ["200"] + ["timeout"] * 7 + ["200"] * 3 + ["502"] * 6 + ["200"]
    result = _run(env, fetch=_failing(answers), mode="--send")
    ops = [text for text in result.sent if text.startswith("盤中報價")]
    assert ops == [
        "盤中報價暫停（來源回應失敗），09:05 起；改為每 5 分鐘讀一次",
        "盤中報價恢復，09:20 起",
    ]
    log = _log(env)
    polls = [
        line.split()[2] for line in log.splitlines() if line.startswith("--- poll ")
    ]
    # 09:00 ok, 09:01-09:05 failed (slow from then), 09:10, 09:15 failed, 09:20 back.
    assert polls[:10] == [
        "at=09:00:00",
        "at=09:01:00",
        "at=09:02:00",
        "at=09:03:00",
        "at=09:04:00",
        "at=09:05:00",
        "at=09:10:00",
        "at=09:15:00",
        "at=09:20:00",
        "at=09:21:00",
    ]
    assert "--- paused at=09:05:00 failed_rounds=5" in log
    assert "--- resumed at=09:20:00" in log
    # The second outage slows down again, without a second pair of messages.
    assert log.count("--- paused ") == 2


@linux_only
def test_a_404_or_a_malformed_quote_drops_only_that_stock(env):
    _listed(env.db)

    def make(clock):
        good = _fixture_fetch(clock)

        def fetch(symbol):
            if symbol == "3374":
                return fugle.Fetched(symbol, "404", 50)
            if symbol == "8099":
                return fugle.Fetched(symbol, "200", 50, reason="malformed:lastTrade")
            return good(symbol)

        return fetch

    result = _run(env, fetch=make)
    log = _log(env)
    assert "--- dropped symbol=3374 reason=http_404" in log
    assert "--- dropped symbol=8099 reason=malformed:lastTrade" in log
    polls = [line for line in log.splitlines() if line.startswith("--- poll ")]
    assert polls[0].split()[3:5] == ["symbols=4", "ok=2"]
    assert polls[1].split()[3:5] == ["symbols=2", "ok=2"]
    assert [text.split()[0] for text in result.sent] == [
        "【持有】2618",
        "【持有】3162",
        "【持有】3162",
    ]


@linux_only
def test_over_fifty_stocks_keep_the_first_fifty_and_tell_once(env):
    symbols = [f"{n}" for n in range(1100, 1155)]
    base = DAY["levels"]["2618"]
    DAY["levels"].update({s: dict(base, name=f"名{s}") for s in symbols})
    try:
        # 55 plans of rule signals (the AI list has at most 10 picks).
        signals = _rule_listed(env.db, symbols=symbols)

        def make(clock):
            def fetch(symbol):
                body = dict(DAY["polls"][2]["quotes"]["2618"], symbol=symbol)
                return fugle.Fetched(
                    symbol, "200", 10, quote=fugle.parse(symbol, body)[0]
                )

            return fetch

        assert intraday.read_tracks(env.db, MONDAY, NINE) == []
        for symbol in symbols:
            _plan(env.db, signals[symbol])
        result = _run(env, start="13:29:00", fetch=make)
        again = _run(env, start="13:29:30", fetch=make)
    finally:
        for s in symbols:
            DAY["levels"].pop(s)
    capped = [text for text in result.sent if text.startswith("盤中通知")]
    assert capped == [
        "盤中通知今天有 55 檔，超過每分鐘 50 檔的上限，略過 5 檔："
        + "、".join(symbols[50:])
    ]
    assert not any(text.startswith("盤中通知") for text in again.sent)
    log = _log(env)
    assert f"--- capped kept=50 skipped={','.join(symbols[50:])}" in log
    assert "--- poll at=13:29:00 symbols=50 ok=50" in log
    # The restarted run counts the 50 asked, not the 5 never asked (#808 AC-3).
    assert "--- levels_restored restored=50 missing=-" in log


def test_a_dry_run_sends_nothing_and_writes_no_file(env, monkeypatch):
    _listed(env.db)
    result = _run(env, start="10:02:30", mode="--dry-run", extra=("--minutes", "2"))
    assert result.sent == []
    assert not env.logs.exists()
    polls = [line for line in result.out.splitlines() if line.startswith("--- poll ")]
    assert [line.split()[2] for line in polls] == ["at=10:03:00", "at=10:04:00"]
    messages = [
        line for line in result.out.splitlines() if line.startswith("--- message ")
    ]
    # 10:03, each stock's first round: 2618 entry, 3374 stop before entry, 8099 gap,
    # 3162 entry and stop.
    assert len(messages) == 5
    assert all('"status": "dry_run"' in line for line in messages)


# --- #833: the terminal and the log show none of Fugle's values -----------------------

# The Telegram texts of the fixture's day (#833 AC-3: the masking is of what is shown,
# never of what is sent), on the AI list's levels since #1148: 8099 opens over target
# one, 今日不適用 (its reason only, no value of Fugle).
SENT = [
    "【持有】2618 長榮航 觸及 AI 進場價 47.75（AI 推論，未經驗證；09:01 前後；09:00:30 成交 47.80）"
    "\n來源：今日名單",
    "【持有】開盤後檢查：8099 大世科 今日不適用（開盤在目標一以上）（AI 推論，未經驗證）",
    "【持有】3162 精確 觸及 AI 進場區 72.89～76.94（AI 推論，未經驗證；09:01 前後；09:00:30 成交 74.10）"
    "\n來源：今日名單",
    "【持有】3374 精材 跌破 AI 停損 480.18，進場條件不再成立（AI 推論，未經驗證；10:03 前後；"
    "10:02:55 成交 467.50）\n跌停鎖住（委買取不到，委賣 467.50）\n來源：今日名單",
    "【持有】3162 精確 觸及 AI 停損 70.86（AI 推論，未經驗證；10:03 前後；10:02:54 成交 67.60）"
    "\n來源：今日名單",
]


def _fixture_values() -> tuple[set[str], set[str]]:
    """The fixture's quote prices (as notify.price and as Python prints them) and trade
    times (HH:MM:SS Taipei): what fugle.parse reads and a message or a levels line can
    carry. A price that is also a rule level (2618's high at the open is its breakout
    price) is left out: the level is ours and is shown; so is a time of a whole minute."""

    prices: set[float] = set()
    times: set[str] = set()
    for poll in DAY["polls"]:
        for body in poll["quotes"].values():
            for name in ("openPrice", "highPrice", "lowPrice", "lastPrice"):
                if body.get(name) is not None:
                    prices.add(body[name])
            for name in ("lastTrade", "lastTrial"):
                trade = body.get(name) or {}
                for part in ("price", "bid", "ask"):
                    if trade.get(part) is not None:
                        prices.add(trade[part])
                if trade.get("time"):
                    moment = datetime.fromtimestamp(trade["time"] / 1e6, TAIPEI)
                    times.add(f"{moment:%H:%M:%S}")
            for side in ("bids", "asks"):
                prices.update(level["price"] for level in body.get(side) or [])
    rules = {
        value
        for levels in DAY["levels"].values()
        for value in levels.values()
        if isinstance(value, float)
    }
    prices -= rules
    # A trade at a whole minute reads as a round of ours (--- poll at=10:02:00).
    times = {value for value in times if not value.endswith(":00")}
    assert len(prices) >= 10 and len(times) >= 4
    shown = {intraday.notify.price(value) for value in prices} | {
        str(value) for value in prices
    }
    return shown, times


def _shown_values(text: str) -> list[str]:
    """The fixture's quote values in TEXT, each as a whole number (47.8 is not 47.80's
    start, and a value is not a piece of another)."""

    prices, times = _fixture_values()
    found = []
    for value in sorted(prices | times):
        if re.search(rf"(?<![0-9.,:]){re.escape(value)}(?![0-9:]|\.[0-9])", text):
            found.append(value)
    return found


@linux_only
def test_a_dry_run_shows_no_quote_of_fugle(env):
    """#833 AC-1: a dry run through the fixture's three rounds prints all five messages
    with <價> and <時間> and none of the values; the poll and event lines and the rule
    levels stay."""

    _listed(env.db)
    dry = _run(env, mode="--dry-run", extra=("--minutes", "70"))
    assert not env.logs.exists()
    assert _shown_values(dry.out) == []
    lines = dry.out.splitlines()
    messages = [
        json.loads(line.removeprefix("--- message "))
        for line in lines
        if line.startswith("--- message ")
    ]
    assert [m["text"] for m in messages] == [
        "【持有】2618 長榮航 觸及 AI 進場價 47.75（AI 推論，未經驗證；09:01 前後；<時間> 成交 <價>）"
        "\n來源：今日名單",
        "【持有】開盤後檢查：8099 大世科 今日不適用（開盤在目標一以上）（AI 推論，未經驗證）",
        "【持有】3162 精確 觸及 AI 進場區 72.89～76.94（AI 推論，未經驗證；09:01 前後；<時間> 成交 <價>）"
        "\n來源：今日名單",
        "【持有】3374 精材 跌破 AI 停損 480.18，進場條件不再成立（AI 推論，未經驗證；10:03 前後；"
        "<時間> 成交 <價>）\n跌停鎖住（委買取不到，委賣 <價>）\n來源：今日名單",
        "【持有】3162 精確 觸及 AI 停損 70.86（AI 推論，未經驗證；10:03 前後；<時間> 成交 <價>）"
        "\n來源：今日名單",
    ]
    # Where a Fugle value goes, a placeholder is, whatever the value (_shown_values
    # leaves out a quote equal to a rule level and a trade at a whole minute); the open
    # check's notice has none to place.
    for message in messages:
        text = message["text"]
        if text.startswith("【持有】開盤後檢查："):
            assert not re.search(r"[0-9]+\.[0-9]", text), text
            continue
        assert re.search(
            r"（AI 推論，未經驗證；[0-9]{2}:[0-9]{2} 前後；<時間> 成交 <價>）", text
        ), text
        assert not re.search(r"(?:開盤|委買|委賣|成交) (?!<價>)[0-9]", text), text
    assert sum(line.startswith("--- poll at=") for line in lines) == 70
    assert sum(line.startswith("--- event key=") for line in lines) == 5
    assert "--- target key=pick:" in dry.out and "stop=46.31" in dry.out


@linux_only
def test_the_log_shows_no_quote_of_fugle(env):
    """#833 AC-1: the full day's log (sending, and a run restarted at 11:00 that reads
    the levels lines back) and the terminal have none of the values; the poll, event
    and levels_restored lines and the rule levels stay."""

    _listed(env.db)
    sent = _run(env)
    again = _run(env, start="11:00:10")
    log = _log(env)
    assert _shown_values(log) == []
    assert _shown_values(sent.out) == [] and _shown_values(again.out) == []
    assert log.count("--- event key=") == 5
    assert log.count("--- poll at=") == 271 + 150
    assert "--- levels_restored restored=1 missing=-" in log
    assert "stop=480.18" in log
    # The values are in the day's jsonl (and the Telegram texts): the check sees them.
    assert _shown_values(intraday.events_path(env.logs, MONDAY).read_text("utf-8"))


@linux_only
def test_the_telegram_texts_are_as_before_and_the_jsonl_keeps_them(env):
    """#833 AC-2, AC-3: what is sent is word for word the text before #833; the jsonl
    keeps it and the levels lines keep the high, low and last (a restart reads them)."""

    _listed(env.db)
    result = _run(env)
    assert result.sent == SENT
    assert [r["text"] for r in _jsonl(env)] == SENT
    levels = [r[intraday.LEVELS] for r in _lines(env) if intraday.LEVELS in r]
    assert levels and all(
        isinstance(values["high"], float) for line in levels for values in line.values()
    )


@linux_only
def test_a_raw_file_has_the_values_and_the_terminal_does_not(env, tmp_path):
    """#833 AC-2: --raw-file gets the jsonl's lines (the messages as sent, the levels),
    the terminal the masked ones; without it a dry run writes no file."""

    _listed(env.db)
    raw = tmp_path / "raw" / "dry-raw.jsonl"
    dry = _run(env, mode="--dry-run", extra=("--minutes", "70", "--raw-file", str(raw)))
    assert _shown_values(dry.out) == []
    assert f"raw={raw}" in dry.out.splitlines()[-1]
    assert not env.logs.exists()
    records = [json.loads(line) for line in raw.read_text("utf-8").splitlines()]
    texts = [r["text"] for r in records if intraday.LEVELS not in r]
    assert texts == SENT
    assert all(r["status"] == "dry_run" for r in records if "text" in r)
    # 70 rounds, of which 09:00 is a trial (nothing judged): 69 levels lines.
    assert sum(intraday.LEVELS in r for r in records) == 69
    assert ENV[fugle.KEY_ENV] not in raw.read_text("utf-8")


def test_a_raw_file_goes_with_a_dry_run_outside_a_checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "data"))
    parser = argparse.ArgumentParser()
    intraday.add_arguments(parser)
    outside = str(tmp_path / "raw.jsonl")
    args = parser.parse_args(["--send", "--raw-file", outside])
    assert intraday.argument_problem(args).startswith("--raw-file goes with --dry-run")
    assert intraday.argument_problem(parser.parse_args(["--dry-run"])) is None
    args = parser.parse_args(["--dry-run", "--raw-file", outside])
    assert intraday.argument_problem(args) is None
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    inside = str(tmp_path / "repo" / "logs" / "raw.jsonl")
    args = parser.parse_args(["--dry-run", "--raw-file", inside])
    assert (
        intraday.argument_problem(args) == "--raw-file must be outside a git checkout"
    )
    # Empty (an unset shell variable): it would write nothing and say nothing.
    for empty in ("", " "):
        args = parser.parse_args(["--dry-run", "--raw-file", empty])
        assert intraday.argument_problem(args) == "--raw-file must not be empty"


@pytest.mark.parametrize(
    "where",
    [
        "elsewhere/intraday-20261116.jsonl",  # named as the day's jsonl
        "elsewhere/intraday-20261116.log",
        "data/logs/raw.jsonl",  # under the scheduled run's logs
        "data/logs/sub/raw.jsonl",
        "mine/raw.jsonl",  # under this run's --log-dir
    ],
)
def test_a_raw_file_is_never_a_file_the_scheduled_run_reads(
    tmp_path, monkeypatch, where
):
    # #842 review: the scheduled run would read a dry run's lines as its own (its
    # dry_run events as sent, its high and low as the last round).
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "data"))
    parser = argparse.ArgumentParser()
    intraday.add_arguments(parser)
    argv = ["--dry-run", "--log-dir", str(tmp_path / "mine")]
    args = parser.parse_args([*argv, "--raw-file", str(tmp_path / where)])
    assert intraday.argument_problem(args) == (
        "--raw-file must not be a log or jsonl of intraday, nor in the logs"
    )
    args = parser.parse_args([*argv, "--raw-file", str(tmp_path / "other/raw.jsonl")])
    assert intraday.argument_problem(args) is None


@linux_only
def test_a_raw_file_that_cannot_be_made_ends_with_a_result_line(env, tmp_path):
    _listed(env.db)
    (tmp_path / "a_file").write_text("", encoding="utf-8")
    raw = tmp_path / "a_file" / "raw.jsonl"
    dry = _run(env, mode="--dry-run", extra=("--minutes", "2", "--raw-file", str(raw)))
    assert dry.code == 1
    assert "--- result status=failed reason=error:" in dry.out


def test_the_arguments():
    parser = argparse.ArgumentParser()
    intraday.add_arguments(parser)
    args = parser.parse_args(["--send", "--minutes", "5"])
    assert intraday.argument_problem(args) == "--minutes goes with --dry-run only"
    args = parser.parse_args(["--dry-run", "--now", "not a time"])
    assert intraday.argument_problem(args).startswith("--now must be")
    with pytest.raises(SystemExit):
        parser.parse_args([])


# --- serve's catch-up reads the day's log ---------------------------------------------


@pytest.mark.parametrize(
    "results, done",
    [
        ((), False),
        (("status=finished polls=271 ok_polls=271 events=0 symbols=4",), True),
        (("status=stopped reason=key_invalid code=401",), True),
        (("status=skipped reason=non_trading_day",), True),
        (("status=skipped reason=no_targets",), True),
        (("status=not_configured missing=FUGLE_API_KEY",), False),
        (("status=skipped reason=already_running",), False),
        (("status=failed reason=error:OperationalError",), False),
    ],
)
def test_the_days_that_need_no_run_any_more(tmp_path, results, done):
    tmp_path.joinpath(f"intraday-{MONDAY:%Y%m%d}.log").write_text(
        "".join(f"===== start\n--- result {r}\n===== end exit=0\n" for r in results),
        encoding="utf-8",
    )
    assert intraday.day_done(tmp_path, MONDAY) is done


# --- #802 review 6910820856 -----------------------------------------------------------


def _counting(clock, *, seconds=0.0, jump=None):
    """The fixture's fetch that records (symbol, minute) per request; each request takes
    SECONDS on the clock, and JUMP=(at, seconds) moves the clock once when it passes AT
    (a host asleep)."""

    good = _fixture_fetch(clock)
    asked: list[tuple[str, str]] = []

    def fetch(symbol):
        asked.append((symbol, f"{clock.now:%H:%M}"))
        answer = good(symbol)
        clock.now += timedelta(seconds=seconds)
        if jump and clock.now >= jump[0] and not jump[2:]:
            clock.now += timedelta(seconds=jump[1])
            jump.append("done")
        return answer

    fetch.asked = asked
    return fetch


@linux_only
def test_a_slow_round_skips_the_minutes_it_took_and_asks_once_a_minute(env):
    """Each request takes 40 s: a round of 4 stocks takes 160 s, so the next starts at the
    next whole minute still ahead, never in a minute already asked."""

    _listed(env.db)
    made = {}

    def make(clock):
        made["fetch"] = _counting(clock, seconds=40)
        return made["fetch"]

    _run(env, start="13:20:00", fetch=make)
    asked = made["fetch"].asked
    starts = [minute for symbol, minute in asked if symbol == "2618"]
    assert len(starts) == len(set(starts))  # one request per stock per minute
    for symbol in DAY["levels"]:
        minutes = [minute for s, minute in asked if s == symbol]
        assert len(minutes) == len(set(minutes)), symbol
    log = _log(env)
    polls = [
        line.split()[2] for line in log.splitlines() if line.startswith("--- poll ")
    ]
    assert polls[:3] == ["at=13:20:00", "at=13:23:00", "at=13:26:00"]
    assert "--- skipped_rounds from=13:21 to=13:22 minutes=2" in log
    assert f"polls={len(polls)} ok_polls={len(polls)}" in log


@linux_only
def test_a_host_asleep_for_an_hour_does_not_catch_up_the_hour(env):
    _listed(env.db)
    made = {}

    def make(clock):
        jump = [_at("2026-11-16T10:00:00+08:00"), 3600]
        made["fetch"] = _counting(clock, jump=jump)
        return made["fetch"]

    _run(env, start="09:58:00", fetch=make)
    asked = made["fetch"].asked
    per_minute: dict[str, int] = {}
    for _symbol, minute in asked:
        per_minute[minute] = per_minute.get(minute, 0) + 1
    assert max(per_minute.values()) == 4  # the 4 stocks once each
    log = _log(env)
    assert "--- skipped_rounds from=10:01 to=11:00 minutes=60" in log
    polls = [line for line in log.splitlines() if line.startswith("--- poll ")]
    # 09:58 to 10:00, then 11:01 to 13:30: the hour is no poll of the day.
    assert len(polls) == 3 + 150
    assert "--- poll at=11:01:00 " in log


@linux_only
def test_a_quote_of_another_day_is_not_judged(env):
    """A session called off (a typhoon the stored calendar does not have): Fugle answers
    with the last session's quote, whose high and low are not today's."""

    _listed(env.db)

    def make(clock):
        def fetch(symbol):
            body = dict(DAY["polls"][2]["quotes"][symbol], date="2026-11-13")
            return fugle.Fetched(symbol, "200", 10, quote=fugle.parse(symbol, body)[0])

        return fetch

    result = _run(env, start="13:28:00", fetch=make)
    assert result.sent == []
    log = _log(env)
    assert log.count("--- stale_quote symbol=2618 date=2026-11-13") == 1
    assert "--- result status=finished polls=3 ok_polls=3 events=0" in log
    assert fugle.parse("2618", DAY["polls"][2]["quotes"]["2618"])[0].day == "2026-11-16"


def test_a_plan_with_other_levels_than_its_signal_is_a_track_of_its_own(db):
    """The plan keeps its own copy (#801 scope 3): the signal rewritten after the plan was
    made gives two tracks of the stock, each with its own levels and source."""

    picks = _listed(db)
    plan = _plan(db, picks["2618"], invalid_price=46.0, target_1=51.0)
    tracks = intraday.read_tracks(db, MONDAY, NINE)
    mine = [t for t in tracks if t.symbol == "2618"]
    assert [(t.key, t.sources, t.invalid, t.target_1) for t in mine] == [
        (f"pick:{picks['2618'].id}", (intraday.LIST,), 46.31, 50.05),
        (f"plan:{plan.id}", (intraday.TRACKING,), 46.0, 51.0),
    ]
    assert intraday.symbols_of(tracks) == ["2618", "3374", "8099", "3162"]


def test_the_read_only_session_reads_and_refuses_to_write(tmp_path, monkeypatch):
    import sqlite3

    import app.config

    path = tmp_path / "stock.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE t (x INTEGER)")
        conn.execute("INSERT INTO t VALUES (7)")
    conn.close()
    monkeypatch.setattr(app.config, "DB_PATH", path)
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    with intraday._read_only_session() as session:
        assert session.execute(text("SELECT x FROM t")).scalar() == 7
        with pytest.raises(OperationalError, match="readonly"):
            session.execute(text("INSERT INTO t VALUES (8)"))


# --- #1148: the AI list's levels, the open check and the corporate actions ------------


def _ai_track(kind="breakout", *, no_chase=102.0, sources=(intraday.LIST,), **levels):
    values = {**BREAKOUT, **levels}
    if kind == "pullback":
        values.update(
            entry_type="pullback",
            breakout_price=None,
            pullback_low=100.0,
            pullback_high=102.0,
        )
    return intraday.track(
        "pick:1",
        "9999",
        "測試",
        sources,
        SimpleNamespace(**values),
        ai=True,
        no_chase=no_chase,
    )


@pytest.mark.parametrize(
    ("kind", "opened", "reason"),
    [
        ("breakout", 101.0, None),
        ("breakout", 102.0, None),
        # Over the no-chase price, at or under the stop, at or over target one.
        ("breakout", 102.5, "gap_above_entry_high"),
        ("breakout", 95.0, "open_at_or_below_stop"),
        ("breakout", 110.0, "open_at_or_above_target"),
        # A pullback opening over its zone may come back to it: applicable.
        ("pullback", 105.0, None),
        ("pullback", 94.0, "open_at_or_below_stop"),
        ("pullback", 111.0, "open_at_or_above_target"),
    ],
)
def test_the_open_check_has_the_three_rules_of_the_page(kind, opened, reason):
    """AC-1/AC-2: the rules are app.ai_list_score.open_check's, on Fugle's open."""

    watched = _ai_track(kind)
    assert intraday.open_check(watched, _custom(opened, opened, open_=opened)) == reason


def test_an_entered_pick_is_not_open_checked():
    """A triggered plan from the shown pick (one track, entered) is judged by its levels:
    an open under the stop is 觸及 AI 停損, not 今日不適用 (PR 1170 review 建議 1)."""

    listed = _ai_track()
    assert intraday.needs_open_check(listed, intraday.State())
    assert not intraday.needs_open_check(listed, intraday.State(checked=True))
    merged = _ai_track(sources=(intraday.LIST, intraday.TRACKING))
    merged = dataclasses.replace(merged, entered=True)
    assert not intraday.needs_open_check(merged, intraday.State(entered=True))
    plan_only = _ai_track(sources=(intraday.TRACKING,))
    assert not intraday.needs_open_check(plan_only, intraday.State())
    quote = _custom(95.0, 94.0, open_=95.0)
    events, _ = intraday.judge(merged, intraday.State(entered=True), quote)
    assert events == [intraday.STOP]


def test_a_trial_quote_or_one_without_an_open_is_not_checked():
    watched = _ai_track()
    assert intraday.open_check(watched, _custom(120, 120, trial=True)) is None
    no_open = dataclasses.replace(_custom(101, 101), open=None)
    assert intraday.open_check(watched, no_open) is None


def test_the_ai_messages_say_ai_and_inference_and_give_no_order():
    """AC-2: 「AI 進場區…（AI 推論，未經驗證）」; a rule signal's plan as before."""

    quote = _custom(101, 100, open_=100.5)
    polled = datetime(2026, 11, 16, 2, 0, tzinfo=timezone.utc)
    pullback = intraday.message(_ai_track("pullback"), intraday.ENTRY, quote, polled)
    assert pullback.startswith(
        "9999 測試 觸及 AI 進場區 100.00～102.00（AI 推論，未經驗證；"
    )
    breakout = intraday.message(_ai_track(), intraday.ENTRY, quote, polled)
    assert breakout.startswith("9999 測試 觸及 AI 進場價 100.00（AI 推論，未經驗證；")
    for event in (
        intraday.STOP,
        intraday.TARGET_1,
        intraday.TARGET_2,
        intraday.STOP_BEFORE_ENTRY,
        intraday.GAP_ABOVE_TARGET,
        intraday.GAP_BELOW_INVALID,
        intraday.STOP_AND_TARGET,
        intraday.ENTRY_AND_STOP,
    ):
        text = intraday.message(_ai_track(), event, quote, polled)
        assert "AI 推論，未經驗證" in text and " AI " in text, event
        assert not any(word in text for word in ORDER_WORDS), event
    rule = intraday.message(_watched(), intraday.ENTRY, quote, polled)
    assert rule.startswith("9999 測試 觸及規則進場價 100.00（")
    for event, reason in (
        (intraday.NOT_APPLICABLE, "gap_above_entry_high"),
        (intraday.CORPORATE_ACTION, None),
    ):
        text = intraday.pick_notice(_ai_track(), event, reason)
        assert text.startswith("開盤後檢查：9999 測試 ")
        assert not any(word in text for word in ORDER_WORDS)
    assert intraday.pick_notice(
        _ai_track(), intraday.NOT_APPLICABLE, "gap_above_entry_high"
    ) == ("開盤後檢查：9999 測試 今日不適用（開盤高於不追價上限）（AI 推論，未經驗證）")


def test_the_open_check_reasons_are_the_pages():
    from app import ai_list

    assert intraday.OPEN_CHECK_WHY == ai_list.OPEN_CHECK_TEXT


@linux_only
def test_a_pick_not_applicable_today_is_told_once_and_nothing_more(env):
    """8099 opens 200 over its target one 198.63: one notice and no event after it,
    also after a restart (AC-2)."""

    _listed(env.db, symbols=("8099",))
    first = _run(env)
    assert first.sent == [
        "【持有】開盤後檢查：8099 大世科 今日不適用（開盤在目標一以上）（AI 推論，未經驗證）"
    ]
    assert [r["event"] for r in _jsonl(env)] == [intraday.NOT_APPLICABLE]
    again = _run(env, start="11:00:10")
    assert again.sent == []


@linux_only
def test_a_corporate_action_since_the_list_date_is_told_once_and_not_watched(env):
    """#1148 Q2 A: 3162 has a stored action after the list date: one notice at the
    start, it is never asked of Fugle, the others go on as before."""

    _listed(env.db, execution=FRIDAY, list_date=date(2026, 11, 12), valid_until=MONDAY)
    stock = env.db.query(Instrument).filter_by(symbol="3162").one()
    env.db.add(
        CorporateAction(
            instrument_id=stock.id,
            action_date=FRIDAY,
            action_type="dividend",
            details_json={},
            source="fixture",
        )
    )
    env.db.commit()
    result = _run(env)
    assert result.sent[0] == (
        "【持有】開盤後檢查：3162 精確 名單日後有除權息，價位基準不同，今天不通知"
        "（AI 推論，未經驗證）"
    )
    assert not any(text.startswith("【持有】3162") for text in result.sent)
    log = _log(env)
    assert "reason=corporate_action" in log
    assert "--- poll at=09:00:00 symbols=3 " in log
    again = _run(env, start="11:00:10")
    assert not any("3162" in text for text in again.sent)


@linux_only
def test_an_ex_rights_day_only_announced_is_told_once_and_not_watched(env, tmp_path):
    """#1942: the same one notice at the start as for a stored action."""

    _listed(env.db)
    _announce(env.db, tmp_path, ("3162", MONDAY))
    result = _run(env)
    assert result.sent[0] == (
        "【持有】開盤後檢查：3162 精確 名單日後有除權息，價位基準不同，今天不通知"
        "（AI 推論，未經驗證）"
    )
    assert not any(text.startswith("【持有】3162") for text in result.sent)
    assert "--- poll at=09:00:00 symbols=3 " in _log(env)
    again = _run(env, start="11:00:10")
    assert not any("3162" in text for text in again.sent)
