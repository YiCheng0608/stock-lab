"""#1609 perf_panel: the performance panel's definitions (docs/spec/perf_panel.md).

In memory: a duplicate hold is traded but counted once, a list date not
matured is counted and never in a statistic, the source kinds stay apart
(真實推送, 歷史模擬, 新模型重跑 and the review never in one average), the
push states, the miss reasons and the group coverage.  On a small copy: the
command reads it without writing it and refuses the production database.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    AiListPick,
    AiListReading,
    AiListScore,
    Base,
    CandidatePoolItem,
    CandidatePoolRun,
    GroupMembership,
    Instrument,
    MarketBar,
    NotifySend,
    ThemeGroup,
)

ROOT = Path(__file__).resolve().parents[2]


def _tool(name: str):
    if name in sys.modules:
        return sys.modules[name]
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
portfolio = _tool("portfolio_research")
bb = _tool("backtest_baseline")
sp = _tool("same_pool_compare")
tool = _tool("perf_panel")

BUY = 1.0005 * 1.001425  # slippage and fee on the cash paid
SELL = 0.9995 * (1 - 0.001425 - 0.003)  # slippage, fee and tax off the sale


# --- in memory: one column on a hand-made market --------------------------------------


def small_market(days, table):
    panel = SimpleNamespace(
        sessions=days,
        index_close={d: 100.0 + k for k, d in enumerate(days)},
        listed={},
        series={},
        symbols={},
    )
    return SimpleNamespace(panel=panel, quote=lambda iid, s: table.get((iid, s)))


def flat_table(names, sessions, price=100.0):
    q = portfolio.Quote
    return {(iid, s): q(price, price, True) for iid in names for s in sessions}


def one_column(market, list_days, group, hold, end, kind="short"):
    cache = {(item.day, kind): set() for item in list_days}
    trades, misses = [], []
    out = tool.column(
        market, market.quote, {}, list_days, group, hold, end, {}, kind, [],
        cache, trades, misses,
    )  # fmt: skip
    return out, trades, misses


def test_a_buy_without_cash_is_no_buy_no_first_buy_and_no_miss():
    """#1934: ten names locked in leave a positive residue, which the engine
    spends on the account's next turn."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(12)]
    names = list(range(1, 11))
    table = flat_table([*names, 99], range(12))
    for name in names:  # bought on 1, due on 3: locked at limit down to the end
        for s in range(3, 12):
            table[(name, s)] = portfolio.Quote(100.0, 100.0, True, False, True)
    market = small_market(days, table)
    list_days = [
        sp.ListDay(days[0], names, {"ai": names}, {"ai": "done"}),
        # account 0 again, without cash; then account 1, with its own
        sp.ListDay(days[3], [99], {"ai": [99]}, {"ai": "done"}),
        sp.ListDay(days[4], [99], {"ai": [99]}, {"ai": "done"}),
    ]
    old_top, sp.TOP = sp.TOP, 10
    try:
        curve = sp.curves(
            market, market.quote, {}, list_days, 3, 11, {}, ("ai",), ("ai",), "short"
        )
        out, trades, misses = one_column(market, list_days, "ai", 3, 11)
    finally:
        sp.TOP = old_top
    (left,) = [p for p in curve.positions["ai"] if p.bought == 4]
    assert 0 < left.cost < 1e-12  # it was a trade of the statistics
    counts = out["counts"]
    assert counts["bought"] == 11
    assert (counts["no_cash"], counts["no_cash_days"]) == (1, 1)
    # the buy on 5 is 99's first: the one without cash does not make it a repeat
    assert counts["duplicate_holds"] == 0
    assert out["block"]["trades"] == 1 and out["pool"]["trades"] == 1
    assert len(trades) == 11
    assert "子帳戶沒有現金 1 筆不算買進" in tool._samples(out)
    # listed and not a miss of the engine's: never told ``not_tradable``
    assert not [m for m in misses if m.get("reason") == "not_tradable"]


def test_an_overlapping_hold_is_traded_but_counted_once():
    """AC-1: the same name picked again while still held is one sample."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(8)]
    table = flat_table([1, 2], range(8))
    # stock 1 gains 10% from session 1's open to session 3's close
    table[(1, 3)] = portfolio.Quote(100.0, 110.0, True)
    market = small_market(days, table)
    list_days = [
        sp.ListDay(days[0], [1, 2], {"ai": [1]}, {"ai": "done"}),
        sp.ListDay(days[1], [1, 2], {"ai": [1]}, {"ai": "done"}),  # 1 still held
    ]
    out, trades, _ = one_column(market, list_days, "ai", 3, 7)
    assert out["counts"]["bought"] == 2
    assert out["counts"]["duplicate_holds"] == 1
    # the engine bought both, the panel counts the first only
    assert out["block"]["trades"] == 1
    assert out["block"]["expectancy"] == pytest.approx(1.10 * SELL / BUY - 1)
    assert [row["duplicate_hold"] for row in trades] == [False, True]
    # the flags are same_pool_compare's count, name by name
    curve = sp.curves(
        market, market.quote, {}, list_days, 3, 7, {}, ("ai",), ("ai",), "short"
    )
    positions = curve.positions["ai"]
    assert sum(tool.duplicate_flags(positions)) == sp.duplicate_holds(positions)
    # the portfolio's daily returns stay as traded: both positions in them
    kept = tool.first_only(curve.variants["ai"], positions)
    assert kept.returns == curve.variants["ai"].returns
    assert len(kept.trades) == 1 and len(curve.variants["ai"].trades) == 2
    # independent samples: matured list dates // K
    assert out["samples"]["independent"] == 0


def test_a_name_sold_before_it_is_picked_again_is_a_new_sample():
    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(8)]
    market = small_market(days, flat_table([1], range(8)))
    list_days = [
        sp.ListDay(days[0], [1], {"ai": [1]}, {"ai": "done"}),
        sp.ListDay(days[2], [1], {"ai": [1]}, {"ai": "done"}),  # sold at 2's close?
    ]
    out, _, _ = one_column(market, list_days, "ai", 1, 7)
    # K = 1: bought at session 1, sold at its close; bought again at session 3
    assert out["counts"]["duplicate_holds"] == 0
    assert out["block"]["trades"] == 2


def test_a_list_date_not_matured_is_counted_and_never_in_a_statistic():
    """AC-1: the K-th session after the copy's last is 未成熟."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(8)]
    table = flat_table([1, 2], range(8))
    table[(2, 7)] = portfolio.Quote(100.0, 50.0, True)  # would be a big loss
    market = small_market(days, table)
    list_days = [
        sp.ListDay(days[0], [1], {"ai": [1]}, {"ai": "done"}),
        sp.ListDay(days[5], [2], {"ai": [2]}, {"ai": "done"}),  # 5 + 3 > 7
    ]
    out, trades, _ = one_column(market, list_days, "ai", 3, 7)
    samples = out["samples"]
    assert samples["decided"] == 2 and samples["matured"] == 1
    assert samples["immature"] == 1 and samples["immature_picks"] == 1
    assert samples["first_immature_list_date"] == days[5].isoformat()
    assert samples["sessions_to_mature"] == 1
    assert samples["first_matured_date"] == days[3].isoformat()
    # stock 2 is in no trade and no average
    assert out["block"]["trades"] == 1
    assert out["block"]["worst"] == pytest.approx(SELL / BUY - 1)
    assert {row["symbol"] for row in trades} == {""} and len(trades) == 1


def test_nothing_matured_is_counted_only():
    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(4)]
    market = small_market(days, flat_table([1], range(4)))
    list_days = [sp.ListDay(days[2], [1], {"ai": [1]}, {"ai": "done"})]
    out, trades, _ = one_column(market, list_days, "ai", 3, 3)
    assert out["matured"] is False and "block" not in out
    assert out["samples"]["immature"] == 1 and trades == []


def test_the_source_kinds_are_apart():
    """AC-1: a group is traded on its own decisions only; the review's names
    never reach the pushed column, and each column says its source kind."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(8)]
    table = flat_table([1, 2, 3], range(8))
    table[(3, 1)] = portfolio.Quote(100.0, 130.0, True)
    market = small_market(days, table)
    list_days = [
        sp.ListDay(days[0], [1, 2, 3], {"ai": [1], "quant": [2], "review": [3]}, {}),
        sp.ListDay(days[1], [1, 2, 3], {"ai": None, "quant": [2], "review": [3]}, {}),
    ]
    columns = {
        group: one_column(market, list_days, group, 1, 7)
        for group in ("ai", "quant", "review")
    }
    ai, ai_trades, _ = columns["ai"]
    review, review_trades, _ = columns["review"]
    assert ai["source_kind"] == "live_push"
    assert columns["quant"][0]["source_kind"] == "historical_sim"
    assert review["source_kind"] == "live_push"
    assert ai["samples"]["decided"] == 1 and ai["block"]["trades"] == 1
    assert review["block"]["trades"] == 2
    assert {row["group"] for row in ai_trades} == {"ai"}
    assert {row["group"] for row in review_trades} == {"review"}
    # stock 3's 30% is the review's, never the pushed list's
    assert ai["block"]["expectancy"] == pytest.approx(SELL / BUY - 1)
    assert review["block"]["expectancy"] > 0.1
    assert set(tool.COLUMNS) == {"ai", "quant", "model_rerun", "review"}


# --- push states, miss reasons, coverage -------------------------------------------


def test_a_group_starts_on_its_first_decision():
    """PR #1696 review 必修 1: a group that decided from the third list date
    on (the review after #1686) is not cash on the days before it."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(10)]
    market = small_market(days, flat_table([1], range(10)))
    list_days = [
        sp.ListDay(days[k], [1], {"review": names}, {})
        for k, names in enumerate([None, None, [1], None, [1]])
    ]
    out, _, _ = one_column(market, list_days, "review", 1, 9)
    assert out["first_decided_list_date"] == days[2].isoformat()
    assert out["first_session"] == days[3].isoformat()
    # sessions 3..5: the list date between (no decision) is cash, as it happened
    assert out["block"]["vs_taiex"]["days"] == 3
    assert out["samples"]["decided"] == 2
    nothing, _, _ = one_column(market, list_days[:2], "review", 1, 9)
    assert nothing["first_decided_list_date"] is None
    assert nothing["matured"] is False


def test_a_list_date_matured_on_the_copys_last_session_counts():
    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(8)]
    market = small_market(days, flat_table([1, 2], range(8)))
    list_days = [sp.ListDay(days[k], [1, 2], {"ai": [1 + k % 2]}, {}) for k in range(5)]
    out, _, _ = one_column(market, list_days, "ai", 3, 7)
    # list date 4: its 3rd session is 7, the copy's last: matured
    assert out["samples"]["matured"] == 5 and out["samples"]["immature"] == 0
    assert out["samples"]["last_matured_date"] == days[7].isoformat()
    assert out["samples"]["independent"] == 1
    assert out["last_session"] == days[7].isoformat()


def test_the_duplicate_flags_are_same_pool_compares_count():
    P = portfolio.Position
    hows = ("close", "delayed", None)
    for first in range(1, 4):
        for gap in range(0, 4):
            for length in range(0, 3):
                for how in hows:
                    sold = None if how is None else first + length
                    a = P(0, 7, 1.0, first, first + length, 0.2, 100,
                          sold=sold, how=how)  # fmt: skip
                    b = P(1, 7, 1.0, first + gap, first + gap + 1, 0.2, 100,
                          sold=first + gap + 1, how="close")  # fmt: skip
                    c = P(2, 8, 1.0, first + gap, first + gap, 0.2, 100,
                          sold=first + gap, how="close")  # fmt: skip
                    positions = [a, b, c]
                    assert sum(tool.duplicate_flags(positions)) == (
                        sp.duplicate_holds(positions)
                    ), (first, gap, length, how)


def push_world(path: Path, build, drop_sends: bool = False) -> dict:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        build(db)
        db.commit()
    engine.dispose()
    if drop_sends:  # a copy from before alembic 0080_notify_sends
        raw = sqlite3.connect(path)
        raw.execute("drop table notify_sends")
        raw.commit()
        raw.close()
    con = lib.connect_read_only(path)
    try:
        found = bb.live_push_days(con)
    finally:
        con.close()
    return tool.push_states(path, found)


def test_the_push_states_are_1671s(tmp_path):
    """The live_push lists by app.ai_list_trace.push_of: the messages of the
    list's own session date and kind only."""

    days = [date(2026, 12, 14), date(2026, 12, 16), date(2026, 12, 17)]

    def build(db):
        early, _ = reading(db, days[0], "champion", "short", [1])
        assert early.session_date < next_session(days[1])  # before the record
        short, _ = reading(db, days[1], "champion", "short", [1])
        send(db, short, "short", "sent")
        hold, _ = reading(db, days[1], "champion", "hold", [1])
        send(db, hold, "hold", "failed")
        later, _ = reading(db, days[2], "champion", "hold", [1])
        db.add(NotifySend(
            run_id="s" * 32, session_date=next_session(later.session_date),
            kind="hold", trigger="scheduler", outcome="sent", mode="photo",
            detail="", sent_at=utc(later.session_date, "23:45"), message_text="",
            text_sha256="x", caption="", card_pages=0, reading_id=later.id,
            stale_date=later.session_date,
        ))  # a later day's 舊單: not its push  # fmt: skip
        other, _ = reading(db, days[2], "champion", "short", [1])
        send(db, other, "hold", "sent")  # the other kind's message

    found = push_world(tmp_path / "push.db", build)
    assert found[("short", days[1].isoformat())] == tool.PUSHED
    assert found[("hold", days[1].isoformat())] == tool.NOT_PUSHED  # 送出失敗
    assert found[("hold", days[2].isoformat())] == tool.NOT_PUSHED
    assert found[("short", days[2].isoformat())] == tool.NOT_PUSHED
    assert found[("short", days[0].isoformat())] == tool.NO_RECORD
    assert tool.PUSH_TEXT == {
        "pushed": "實際推送", "not_pushed": "未推送", "no_record": "無發送紀錄",
    }  # fmt: skip


def test_a_failed_send_on_the_records_first_day_is_not_pushed(tmp_path):
    day = date(2026, 12, 16)

    def build(db):
        row, _ = reading(db, day, "champion", "short", [1])
        send(db, row, "short", "failed")

    assert push_world(tmp_path / "failed.db", build) == {
        ("short", day.isoformat()): tool.NOT_PUSHED
    }


def test_a_copy_without_notify_sends_has_no_record(tmp_path):
    """PR #1696 review 必修 3: 無資料, not an error."""

    def build(db):
        reading(db, date(2026, 12, 16), "champion", "short", [1])

    assert push_world(tmp_path / "old.db", build, drop_sends=True) == {
        ("short", "2026-12-16"): tool.NO_RECORD
    }


def test_without_any_send_every_list_is_no_record(tmp_path):
    def build(db):
        reading(db, date(2026, 12, 16), "champion", "short", [1])

    assert push_world(tmp_path / "none.db", build) == {
        ("short", "2026-12-16"): tool.NO_RECORD
    }


def test_the_push_counts_leave_the_reruns_out():
    days = [
        sp.ListDay(date(2026, 12, 15), [1], {"ai": [1]}, {}),
        sp.ListDay(date(2026, 12, 16), [1], {"ai": None}, {}),
        sp.ListDay(date(2026, 12, 17), [1], {"ai": None}, {}),
    ]
    found = {
        ("short", "2026-12-15"): {"statuses": ["done"]},
        ("short", "2026-12-16"): {"statuses": ["failed", "done_after_push"]},
        ("short", "2026-12-17"): {"statuses": ["rejected"]},
    }
    counts = tool.push_counts(
        days, "short", found, {("short", "2026-12-15"): tool.PUSHED}
    )
    assert counts == {
        "pushed": 1,
        "not_pushed": 0,
        "no_record": 0,
        "rerun_not_traded": 1,
    }
    # a state beyond the three is kept: the states add up to the decided dates
    days[1].names["ai"] = [1]
    counts = tool.push_counts(
        days, "short", found,
        {("short", "2026-12-15"): tool.PUSHED, ("short", "2026-12-16"): "rerun"},
    )  # fmt: skip
    assert counts["rerun"] == 1
    decided = sum(1 for item in days if item.names["ai"] is not None)
    assert sum(v for k, v in counts.items() if k != "rerun_not_traded") == decided


def test_the_miss_reasons_take_the_first_that_holds():
    q = portfolio.Quote
    locked = q(110.0, 110.0, True, locked_up=True)
    reason = tool.miss_reason
    assert reason(1, None, [1], {1}, locked) == "no_decision"
    assert reason(1, [1], [1], {1}, locked) == "limit_up_at_buy"
    assert reason(1, [1], [1], {1}, None) == "not_tradable"
    assert reason(1, [2], [1, 2], set(), None) == "not_liquid"
    assert reason(1, [2], [2], {1}, None) == "not_in_pool"
    assert reason(1, [2], None, {1}, None) == "not_in_pool"
    assert reason(1, [2], [1, 2], {1}, None) == "cut_by_rank"
    assert list(tool.MISS_REASONS)[0] == "no_decision"


def test_the_top_groups_need_enough_members():
    returns = {1: 0.30, 2: 0.10, 3: 0.10, 4: 0.05, 5: 0.05, 6: 0.05, 7: 0.9}
    groups = {
        1: {"A"}, 2: {"A"}, 3: {"A"},
        4: {"B"}, 5: {"B"}, 6: {"B"},
        7: {"C"},  # one member: never a top group
    }  # fmt: skip
    assert tool.top_groups(returns, groups) == ["A", "B"]


def test_the_memberships_are_read_on_the_list_date():
    members = [(1, "A", "2026-01-01", None), (1, "B", "2026-01-01", "2026-06-30")]
    assert tool.groups_on(members, date(2026, 12, 1)) == {1: {"A"}}
    assert tool.groups_on(members, date(2026, 6, 30)) == {1: {"A", "B"}}


# --- the command on a copy ------------------------------------------------------------


def weekdays(first: date, last: date) -> list[date]:
    out, current = [], first
    while current <= last:
        if current.weekday() < 5:
            out.append(current)
        current += timedelta(days=1)
    return out


SESSIONS = weekdays(date(2026, 9, 1), date(2027, 1, 20))
LIST_DATES = [d for d in SESSIONS if date(2026, 12, 14) <= d <= date(2027, 1, 15)]
RERUN_DAY = LIST_DATES[1]
RECORDS_FROM = LIST_DATES[2]
STOCKS = range(1, 9)
ILLIQUID, OUTSIDE = 9, 10  # big winners: not liquid, liquid but not in the pool
INDUSTRIES = {"ind_a": (1, 2, 3), "ind_b": (4, 5, 6), "ind_c": (7, 8, OUTSIDE)}


def utc(day: date, hhmm: str) -> datetime:
    hours, minutes = (int(part) for part in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes)


def next_session(day: date) -> date:
    return SESSIONS[SESSIONS.index(day) + 1]


def reading(db, day, role, kind, names, *, trigger="scheduler", done_at="00:30",
            status="done", sequence=1):  # fmt: skip
    session_day = next_session(day)
    row = AiListReading(
        session_date=session_day, list_date=day, role=role, list_kind=kind,
        sequence=sequence, trigger=trigger, prompt_version=f"ai_{kind}_v1",
        prompt_sha256="x", schema_sha256="x", model_alias="sonnet",
        pool_phase="evening", cutoff_at=utc(session_day, "00:15"), input_hash="x",
        input_json={"candidates": [
            {"exchange": "TWSE", "symbol": f"20{i:02d}"} for i in STOCKS]},
        status=status, checks_json={}, attempts=1, attempts_json=[],
        duration_ms=1, usage_json={}, started_at=utc(session_day, "00:21"),
        finished_at=utc(session_day, done_at),
    )  # fmt: skip
    db.add(row)
    db.flush()
    if status != "done":
        return row, []
    picks = []
    for rank, iid in enumerate(names, start=1):
        pick = AiListPick(
            reading_id=row.id, session_date=session_day,
            prompt_version=row.prompt_version, role=role, list_kind=kind,
            rank=rank, instrument_id=iid, symbol=f"20{iid:02d}",
            on_rule_list=False, setup="breakout", basis_primary="technical",
            confidence="medium", levels_json={}, display_levels_json=None,
            valid_sessions=5,
        )  # fmt: skip
        db.add(pick)
        picks.append(pick)
    db.flush()
    return row, picks


def send(db, row, kind, outcome):
    db.add(NotifySend(
        run_id="r" * 32, session_date=row.session_date, kind=kind,
        trigger="scheduler", outcome=outcome, mode="photo", detail="",
        sent_at=utc(row.session_date, "00:45"), message_text="", text_sha256="x",
        caption="", card_pages=0, reading_id=row.id, day_reading_id=row.id,
    ))  # fmt: skip


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    """Ten stocks and TAIEX; both pools stored on every list date; the
    champion every list date (one a rerun after the push), the review on
    half of them; sends recorded from the third list date."""

    path = tmp_path_factory.mktemp("copy") / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for iid in (*STOCKS, ILLIQUID, OUTSIDE):
            db.add(Instrument(id=iid, exchange="TWSE", symbol=f"20{iid:02d}",
                              name=f"N{iid}", instrument_type="stock",
                              status="active"))  # fmt: skip
        db.add(Instrument(id=99, exchange="TWSE", symbol="TAIEX", name="加權",
                          instrument_type="index", status="active"))  # fmt: skip
        for group, names in INDUSTRIES.items():
            db.add(ThemeGroup(id=group, name=group, group_type="official_industry"))
            for iid in names:
                db.add(GroupMembership(group_id=group, instrument_id=iid,
                                       valid_from=date(2026, 1, 1)))  # fmt: skip
        for at, day in enumerate(SESSIONS):
            for iid in (*STOCKS, ILLIQUID, OUTSIDE):
                if iid in (ILLIQUID, OUTSIDE):
                    close = 50.0 * 1.01**at  # up every day: the window's best
                else:
                    close = 100.0 + iid + (at % 5) * 0.3 * (1 if iid % 2 else -1)
                volume = 100_000 if iid == ILLIQUID else 6_000_000
                db.add(MarketBar(instrument_id=iid, trading_date=day, open=close,
                                 high=close * 1.02, low=close * 0.98, close=close,
                                 adj_close=close, volume=volume, source="test",
                                 is_suspended=False))  # fmt: skip
            db.add(MarketBar(instrument_id=99, trading_date=day, open=18000 + at,
                             high=18000 + at, low=18000 + at, close=18000 + at,
                             adj_close=18000 + at, volume=0, source="test",
                             is_suspended=False))  # fmt: skip
        db.flush()
        for day in LIST_DATES:
            for version in ("short_pool_v1", "candidate_pool_v2"):
                run = CandidatePoolRun(trading_date=day, version=version,
                                       phase="evening", status="computed", cap=40,
                                       computed_at=utc(day, "13:30"))  # fmt: skip
                db.add(run)
                db.flush()
                for rank, iid in enumerate(STOCKS, start=1):
                    db.add(CandidatePoolItem(run_id=run.id, trading_date=day,
                                             version=version, phase="evening",
                                             instrument_id=iid, rank=rank,
                                             tier=3 if iid == 1 else 5,
                                             selected=True, source_count=1))  # fmt: skip
        for k, day in enumerate(LIST_DATES):
            for kind in ("short", "hold"):
                if day == RERUN_DAY:
                    reading(db, day, "champion", kind, [], status="failed")
                    reading(db, day, "champion", kind, [1, 2, 3, 7, 8],
                            trigger="manual", done_at="00:52", sequence=2)  # fmt: skip
                    continue
                row, picks = reading(db, day, "champion", kind, [1, 2, 3, 7, 8])
                if day >= RECORDS_FROM:
                    send(db, row, kind, "sent" if kind == "short" else "failed")
                if k % 2 == 0:
                    reading(db, day, "quant_review", kind, [4, 5, 6])
                if k == 0 and kind == "short":
                    for pick in picks:
                        db.add(AiListScore(
                            reading_id=row.id, pick_id=pick.id,
                            session_date=row.session_date,
                            prompt_version=row.prompt_version, role="champion",
                            scope="stock", subject=pick.symbol, horizon="t5",
                            score_version="ai_short_score_v1",
                            outcome_json={"open_hold": {
                                "status": "comparable", "return": 0.01}},
                            computed_at=utc(day, "13:00"),
                        ))  # fmt: skip
        db.commit()
    engine.dispose()
    con = sqlite3.connect(path)
    assert con.execute("pragma journal_mode").fetchone()[0] == "delete"
    con.close()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_tool(db: Path, out: Path, monkeypatch, *extra) -> dict:
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(out.parent / "production"))
    argv = ["--db", str(db), "--out", str(out), "--min-free-gb", "0", *extra]
    assert tool.main(argv) == 0
    return json.loads((out / "tables.json").read_text(encoding="utf-8"))


def rows_of(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_the_command_writes_the_panel_and_not_the_copy(copy_db, tmp_path, monkeypatch):
    before = digest(copy_db)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({
        "design": "1604", "copy": {"latest": "2026-11-13"},
        "segments": {"explore": {"name": "探索段", "variants": {
            "short_pool:K5:top5": {"list_dates": 1242, "all": {"win_rate": 0.29}},
            "short_pool:K5:pool": {"list_dates": 1242, "all": {"win_rate": 0.4}},
        }}},
    }), encoding="utf-8")  # fmt: skip
    out = tmp_path / "out"
    windows = []
    real_windows = tool.window_returns

    def counted(quote, universe, buy, sell):
        windows.append((buy, sell))
        return real_windows(quote, universe, buy, sell)

    monkeypatch.setattr(tool, "window_returns", counted)
    tables = run_tool(copy_db, out, monkeypatch, "--baseline", str(baseline))
    # the whole market's window once a list date and K, not once a group
    assert windows and len(windows) == len(set(windows))
    assert digest(copy_db) == before
    assert tables["costs"]["total_bps"] == 68.5
    short = tables["kinds"]["short"]
    # every session from the first stored pool to the one before the last:
    # the two after the last pool have no decision of any group
    assert short["list_dates"] == len(
        [d for d in SESSIONS if LIST_DATES[0] <= d < SESSIONS[-1]]
    )
    assert short["decisions"]["quant"]["no_decision"] == {"no_pool": 2}
    # the rerun after the push is counted, never traded; sends from the third
    push = short["push"]
    assert (
        sum(v for k, v in push.items() if k != "rerun_not_traded")
        == (short["decisions"]["ai"]["decided"])
    )
    assert push["rerun_not_traded"] == 1
    assert push["no_record"] == 1  # the first list date, before the record
    assert push["pushed"] == len(LIST_DATES) - 2
    assert tables["kinds"]["hold"]["push"]["not_pushed"] == len(LIST_DATES) - 2
    main = short["holds"]["5"]
    assert main["model_rerun"]["status"] == "not_run"
    ai, quant, review = main["ai"], main["quant"], main["review"]
    assert ai["samples"]["decided"] == len(LIST_DATES) - 1
    assert review["samples"]["decided"] == (len(LIST_DATES) + 1) // 2
    # the copy ends 2027-01-20: the last list dates are not matured
    assert ai["samples"]["immature"] > 0
    trades = rows_of(out / "trades.csv")
    for group, data in (("ai", ai), ("quant", quant), ("review", review)):
        mine = [
            row for row in trades
            if row["kind"] == "short" and row["hold"] == "5" and row["group"] == group
        ]  # fmt: skip
        assert {row["source_kind"] for row in mine} == {data["source_kind"]}
        counted = [
            row for row in mine if row["duplicate_hold"] == "False" and row["return"]
        ]  # fmt: skip
        assert data["block"]["trades"] == len(counted)
        assert data["counts"]["duplicate_holds"] == sum(
            1 for row in mine if row["duplicate_hold"] == "True"
        )
        last_matured = ai["samples"]["last_matured_date"]
        assert all(row["sell_date"] <= last_matured for row in mine)
    assert ai["counts"]["duplicate_holds"] > 0  # the same five every day
    # the review's 4, 5, 6 never in the pushed column
    assert not {row["symbol"] for row in trades if row["group"] == "ai"} & {
        "2004",
        "2005",
        "2006",
    }
    # the scoring's open_hold beside the AI column, its own costs
    ref = ai["score_reference"]
    assert ref["comparable"] == 5 and ref["mean"] == pytest.approx(0.01)
    assert "30 bps" in ref["costs"]
    # coverage: the three industries are the top three; the AI's names are in
    # ind_a and ind_c, the quant's in ind_a and ind_b: two of three each day
    assert ai["coverage"]["mean_share"] == pytest.approx(2 / 3)
    assert ai["coverage"]["any_share"] == 1.0
    assert quant["coverage"]["mean_share"] == pytest.approx(2 / 3)
    assert ai["coverage"]["list_dates"] == ai["samples"]["matured"]
    misses = rows_of(out / "misses.csv")
    reasons = {
        row["symbol"]: row["reason"]
        for row in misses
        if row["group"] == "ai" and row["kind"] == "short" and row["hold"] == "5"
        and row["list_date"] == LIST_DATES[0].isoformat()
    }  # fmt: skip
    assert reasons["2009"] == "not_liquid"
    assert reasons["2010"] == "not_in_pool"
    assert reasons["2004"] == "cut_by_rank"
    rerun = [
        row for row in misses
        if row["group"] == "ai" and row["list_date"] == RERUN_DAY.isoformat()
    ]  # fmt: skip
    assert rerun and {row["reason"] for row in rerun} == {"no_decision"}
    base = tables["baseline_1604"]
    assert base["sha256"] == digest(baseline)
    assert base["segments"]["explore"]["variants"]["short:K5"]["block"] == {
        "win_rate": 0.29
    }
    summary = (out / "summary.md").read_text(encoding="utf-8")
    for text in (
        "真實推送",
        "歷史模擬",
        "新模型重跑",
        "量化加 AI 複核",
        "未成熟",
        "68.5",
    ):
        assert text in summary


def test_the_command_refuses_production(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(copy_db.parent))
    code = tool.main(
        ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0"]
    )
    assert code == 2
    assert "STOCK_DATA_DIR" in json.loads(capsys.readouterr().out)["refused"][0]


def test_a_missing_baseline_is_refused(copy_db, tmp_path, monkeypatch, capsys):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    code = tool.main(
        ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0",
         "--baseline", str(tmp_path / "none.json")]
    )  # fmt: skip
    assert code == 2
    assert "none.json" in json.loads(capsys.readouterr().out)["refused"][0]


def test_a_baseline_that_is_not_1604s_is_refused(
    copy_db, tmp_path, monkeypatch, capsys
):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)
    monkeypatch.setenv("STOCK_DATA_DIR", str(tmp_path / "production"))
    for text in ("{not json", "[]", '{"segments": []}'):
        bad = tmp_path / "bad.json"
        bad.write_text(text, encoding="utf-8")
        code = tool.main(
            ["--db", str(copy_db), "--out", str(tmp_path / "o"), "--min-free-gb", "0",
             "--baseline", str(bad)]
        )  # fmt: skip
        assert code == 2, text
        assert (
            "not #1604's tables.json"
            in json.loads(capsys.readouterr().out)["refused"][0]
        )
    assert not (tmp_path / "o").exists()
