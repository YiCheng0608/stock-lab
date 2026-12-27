"""truncation_audit (#1930): a rebuilt list does not move when rows dated after
its list date are added, and the audit says so when one does.

The fixture has one database that ends on T and one that goes on for ``LATER``
sessions in six classes: bars (TAIEX with them), chips, a dividend, a capital
reduction, monthly revenues and material information."""

from __future__ import annotations

import copy
import csv
import importlib.util
import json
import sqlite3
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import candidate_pool as cp
from app.models import Base, ChipSnapshot, CorporateAction, Event, Instrument, MarketBar

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "truncation_audit", ROOT / "tools" / "research" / "truncation_audit.py"
)
tool = importlib.util.module_from_spec(_spec)
sys.modules["truncation_audit"] = tool
_spec.loader.exec_module(tool)
bb, lib = tool.bb, tool.lib

AT, LATER = 244, 8  # T's index; the sessions after it
CLASSES = (
    "market_bars",
    "chip_snapshots",
    "corporate_actions",
    "trading_halts",
    "monthly_revenues",
    "events",
)


def weekdays(count: int) -> list[date]:
    days, current = [], date(2014, 1, 2)
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


DAYS = weekdays(AT + 1 + LATER)
T = DAYS[AT]
# 1 a red 3x day, 2 foreign buying, 3 a revenue, 4 material information on a
# +4% day, 5 a new high; 6 and 7 quiet, a dividend and a reduction to come;
# 8 quiet to T, everything at once on T+1.
VOLUME, CHIPS, REVENUE, MOPS, HIGH, DIVIDEND, REDUCTION, LATE = range(1, 9)
TAIEX = 9


def bar(stock: int, at: int) -> tuple[float, float, float, int]:
    """(open, high, close, volume)."""

    if stock == TAIEX:
        return 9000.0 + at, 9001.0 + at, 9000.0 + at, 0
    price, volume = 40.0 + 10 * stock, 7_000_000 + 100_000 * stock
    opened, high, close = price, price * 1.01, price
    if at == 50:  # the 240-session high of the quiet ones is far above
        high = price * 1.3
    if at == AT:
        if stock == VOLUME:
            close, high, volume = price * 1.005, price * 1.01, volume * 3
        if stock == MOPS:
            close, high = price * 1.04, price * 1.04
        if stock == HIGH:
            close, high = price * 1.35, price * 1.35
    if stock == LATE and at > AT:
        close, high, volume = price * 1.5, price * 1.5, volume * 6
    return opened, high, close, volume


def write(path: Path, last: int, without: str | None = None) -> Path:
    """The database to session ``last``; with ``without`` that class ends at T."""

    def ends(table: str) -> date:
        return T if table == without else DAYS[last]

    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for stock in range(1, 10):
            db.add(
                Instrument(
                    id=stock,
                    exchange="TWSE",
                    symbol="TAIEX" if stock == TAIEX else f"110{stock}",
                    name=f"N{stock}",
                    instrument_type="index" if stock == TAIEX else "stock",
                )
            )
            for at, day in enumerate(DAYS):
                if day > ends("market_bars"):
                    break
                opened, high, close, volume = bar(stock, at)
                db.add(
                    MarketBar(
                        instrument_id=stock,
                        trading_date=day,
                        open=opened,
                        high=high,
                        low=min(opened, close) * 0.99,
                        close=close,
                        adj_close=close,
                        volume=volume,
                        source="test",
                    )
                )
        for stock, first in ((CHIPS, AT - 10), (LATE, AT + 1)):
            for day in DAYS[first:]:
                if day <= ends("chip_snapshots"):
                    db.add(
                        ChipSnapshot(
                            instrument_id=stock,
                            trading_date=day,
                            foreign_buy=900_000 if stock == CHIPS else 90_000_000,
                        )
                    )
        for stock, at in ((HIGH, 100), (DIVIDEND, AT + 2), (HIGH, AT + 3)):
            if DAYS[min(at, len(DAYS) - 1)] <= ends("corporate_actions"):
                db.add(
                    CorporateAction(
                        instrument_id=stock,
                        action_date=DAYS[at],
                        action_type="ex_dividend",
                        cash_dividend=20.0,
                        reference_price=100.0,
                    )
                )
        for stock, day in (
            (MOPS, T),
            (LATE, T),  # nothing moved that day: no hit
            (LATE, DAYS[AT - 30]),
            (LATE, DAYS[AT + 1]),
            (VOLUME, DAYS[AT + 1]),
            (CHIPS, DAYS[AT + 1]),
            (MOPS, DAYS[AT + 1]),
        ):
            if day <= ends("events"):
                db.add(
                    Event(
                        instrument_id=stock,
                        event_date=day,
                        event_type="material_information",
                        title="重大訊息",
                    )
                )
        db.commit()
    engine.dispose()
    con = sqlite3.connect(path)
    # Both need a raw payload id; the fixture has no raw files.
    for stock, month, yoy, day in (
        (REVENUE, "2014-10-01", 5.0, DAYS[AT - 22]),
        (REVENUE, "2014-11-01", 40.0, DAYS[AT - 1]),
        (LATE, "2014-11-01", 80.0, DAYS[AT + 1]),
    ):
        if day <= ends("monthly_revenues"):
            con.execute(
                "insert into monthly_revenues (instrument_id, revenue_month, yoy, "
                "announcement_date, source, raw_payload_id, data_json, data_as_of, "
                "collected_at) values (?, ?, ?, ?, 'test', 1, '{}', 'x', "
                "'2015-01-01 00:00:00')",
                (stock, month, yoy, day.isoformat()),
            )
    prices = json.dumps({"停止買賣前收盤價格": "10.00", "恢復買賣參考價": "8.00"})
    for stock, first, resumed in (
        (VOLUME, 120, 121),
        (REDUCTION, AT + 2, AT + 3),
        (VOLUME, AT + 3, AT + 4),
    ):
        if DAYS[resumed] <= ends("trading_halts"):
            con.execute(
                "insert into trading_halts (instrument_id, exchange, halt_start, "
                "resume_date, reason, source, endpoint, data_as_of, collected_at, "
                "raw_payload_id, details_json) values (?, 'TWSE', ?, ?, "
                "'capital_reduction', 'test', 'x', 'x', '2015-01-01 00:00:00', 1, ?)",
                (stock, DAYS[first].isoformat(), DAYS[resumed].isoformat(), prices),
            )
    con.commit()
    con.close()
    return path


@pytest.fixture(scope="module")
def ends_on_t(tmp_path_factory) -> Path:
    return write(tmp_path_factory.mktemp("ends") / "stock.db", AT)


@pytest.fixture(scope="module")
def goes_on(tmp_path_factory) -> Path:
    return write(tmp_path_factory.mktemp("goes") / "stock.db", AT + LATER)


@pytest.fixture(scope="module")
def as_of_t(ends_on_t) -> dict:
    return lists(ends_on_t)


def lists(db: Path) -> dict:
    """The two pools of T as the research tools rebuild them: all of ``db``."""

    found, _ = tool.whole_side(db, db.parent / "raw", [T], T, set())
    return found[T]


def compared(side: dict) -> dict:
    return {p: {layer: side[p][layer] for layer in tool.LAYERS} for p in side}


# --- the rebuild itself ----------------------------------------------------------------


def test_the_later_rows_are_there(ends_on_t, goes_on):
    assert tuple(tool.CUTS) == CLASSES
    for path, later in ((ends_on_t, False), (goes_on, True)):
        con = sqlite3.connect(path)
        for table, (column, _) in tool.CUTS.items():
            rows = con.execute(
                f"select count(*) from {table} where {column} > ?", (T.isoformat(),)
            ).fetchone()[0]
            assert (rows > 0) is later, table
        con.close()


def test_every_source_names_its_stock_on_t(as_of_t):
    side = as_of_t
    key = "TWSE:110{}".format
    assert side["short_pool"]["sources"] == {
        key(VOLUME): ["volume_up"],
        key(CHIPS): ["chips_top20"],
        key(MOPS): ["breakout20"],
        key(HIGH): ["breakout20"],
    }
    assert side["candidate_pool"]["sources"] == {
        # The reduction before T is in its prices: 1.3 × 0.8 is no far high.
        key(VOLUME): ["near_high_240", "volume"],
        key(CHIPS): ["chips"],
        key(REVENUE): ["revenue"],
        key(MOPS): ["mops_event"],
        key(HIGH): ["limit", "near_high_240"],
    }
    assert side["candidate_pool"]["top"][0] == key(HIGH)
    assert len(side["short_pool"]["universe"]) == 8


def test_rows_dated_after_t_do_not_move_the_rebuilt_lists(as_of_t, goes_on):
    whole, cut = lists(goes_on), as_of_t
    assert compared(whole) == compared(cut)
    # The later dividend and reduction did reach the prices of the whole side.
    values = [side["short_pool"]["values"] for side in (whole, cut)]
    for stock in (VOLUME, HIGH):
        a, b = (side[f"TWSE:110{stock}"]["close"] for side in values)
        assert a == pytest.approx(b * 0.8)


def last_close(panel_item, sessions, own=bb.bars_of):
    out = own(panel_item, sessions)
    out.close[-1] = panel_item.close[-1]
    return out


def unadjusted_close(panel_item, sessions, own=bb.bars_of):
    """T's raw close beside adjusted ones, the kind of mix #1636 was."""

    out = own(panel_item, sessions)
    out.close[-1] /= panel_item.scale[panel_item.position[sessions[-1]]]
    return out


def chips_to_the_end(panel, ids, sessions, bars, config, own=bb.ratios_of):
    return own(panel, ids, panel.sessions[-len(sessions) :], bars, config)


def and_the_next_day(own):
    def hits(db, ctx):
        found = own(db, ctx)
        named = {stock for stock, _ in found}
        later = own(db, replace(ctx, day=DAYS[AT + 1]))
        return found + [pair for pair in later if pair[0] not in named]

    return hits


LEAKS = {
    "market_bars": (bb, "bars_of", last_close),
    "chip_snapshots": (bb, "ratios_of", chips_to_the_end),
    "corporate_actions": (bb, "bars_of", unadjusted_close),
    "trading_halts": (bb, "bars_of", unadjusted_close),
    "monthly_revenues": (cp, "revenue_hits", and_the_next_day(cp.revenue_hits)),
    "events": (cp, "mops_hits", and_the_next_day(cp.mops_hits)),
}
# The two adjustments share a leak: the other one's later rows are left out.
OTHER = {"corporate_actions": "trading_halts", "trading_halts": "corporate_actions"}


@pytest.mark.parametrize("table", CLASSES)
def test_a_rebuild_that_reads_later_rows_is_caught(
    table, as_of_t, ends_on_t, goes_on, tmp_path, monkeypatch
):
    db = goes_on
    if table in OTHER:
        db = write(tmp_path / "stock.db", AT + LATER, without=OTHER[table])
    if db is not goes_on:  # the whole of it has its own test
        assert compared(lists(db)) == compared(as_of_t)
    where, name, leak = LEAKS[table]
    monkeypatch.setattr(where, name, leak)
    leaked = compared(lists(ends_on_t))
    assert compared(lists(db)) != leaked
    if table in ("monthly_revenues", "events"):
        # It is this class: the same leak without its later rows changes nothing.
        without = write(tmp_path / "without.db", AT + LATER, without=table)
        assert compared(lists(without)) == leaked


# --- the audit ---------------------------------------------------------------------------


def test_the_cut_side_reads_nothing_after_t(as_of_t, goes_on, tmp_path):
    found, seen, tables, _ = tool.cut_side(goes_on, tmp_path / "raw", T)
    assert set(CLASSES) <= tables
    assert compared(found) == compared(as_of_t)
    # To the last bit: the prices are on T's basis, not the latest.
    for pool in tool.POOLS:
        assert found[pool]["values"] == as_of_t[pool]["values"]
    assert all(value <= T.isoformat() for value in seen.values())
    assert seen["market_bars"] == seen["chip_snapshots"] == T.isoformat()
    con = sqlite3.connect(goes_on)
    assert all(tool.latest(con)[table] > T.isoformat() for table in CLASSES)
    con.close()


def test_a_read_past_the_cut_or_of_an_unknown_table_is_refused(goes_on):
    with tool.reading(T, set()) as connect:
        con = connect(goes_on)
        assert con.execute("select max(trading_date) from market_bars").fetchone()[
            0
        ] == (T.isoformat())
        for sql in (
            "select max(trading_date) from main.market_bars",
            "select count(id) from fundamental_snapshots",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="prohibited"):
                con.execute(sql)
        con.close()
    assert lib.research_report().connect_read_only.__module__ == "research_report"


def stored(path: Path, side: dict, before: dict | None = None) -> Path:
    """``side`` as picks.csv's rows of T, ``before`` as the session before's."""

    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["list_date", "pool", "rank", "exchange", "symbol", "sources"])
        for day, pools in ((T, side), (DAYS[AT - 1], before or {})):
            for pool, found in pools.items():
                for key, rank in found["ranks"].items():
                    sources = "+".join(found["sources"][key])
                    writer.writerow([day, pool, rank, *key.split(":"), sources])
        # Another day's row is not looked at.
        writer.writerow([DAYS[AT - 2], "short_pool", 1, "TWSE", "9999", "volume_up"])
    return path


def test_the_run_reports_the_same_lists_and_repeats(as_of_t, goes_on, tmp_path):
    picks = stored(tmp_path / "picks.csv", as_of_t)
    result = tool.run(goes_on, tmp_path / "a", picks, [T], T)
    # Two dates on two processes: T's part is the same.
    before = DAYS[AT - 1]
    both, _ = tool.whole_side(goes_on, tmp_path / "raw", [before, T], T, set())
    more = stored(tmp_path / "more.csv", both[T], both[before])
    two = tool.run(goes_on, tmp_path / "c", more, [before, T], T, jobs=2)
    assert [d for d in two["days"] if d["list_date"] == T.isoformat()] == result["days"]
    assert two["cuts"][0]["market_bars"] == before.isoformat()
    tool.run(goes_on, tmp_path / "b", picks, [T], T)
    for name in ("result.json", "summary.md"):
        one, two = (tmp_path / side / name for side in "ab")
        assert one.read_bytes() == two.read_bytes()
    assert result["differences"] == []
    for pool in tool.POOLS:
        assert result["pools"][pool]["outcome"] == "same"
        assert set(result["pools"][pool]["same_dates"].values()) == {1}
    assert result["pools"]["short_pool"]["features"]["rebased"] == 2
    assert set(result["tables_read"]["cut"]) <= {*tool.CUTS, *tool.UNDATED}
    assert T.isoformat() in (tmp_path / "a" / "summary.md").read_text(encoding="utf-8")


def test_a_leak_suspends_the_pool_with_both_values(goes_on, tmp_path, monkeypatch):
    where, name, leak = LEAKS["monthly_revenues"]
    monkeypatch.setattr(where, name, leak)
    picks = stored(tmp_path / "picks.csv", lists(goes_on))
    result = tool.run(goes_on, tmp_path / "out", picks, [T], T)
    assert result["pools"]["short_pool"]["outcome"] == "same"
    assert result["pools"]["candidate_pool"]["outcome"] == "suspend"
    (row,) = [d for d in result["differences"] if d["layer"] == "members"]
    late = f"TWSE:110{LATE}"
    assert (row["key"], row["whole"], row["cut"]) == (late, True, False)
    assert row["values"][late][0]["hits"]["revenue"]["yoy"] == 80.0
    assert row["values"][late][1] is None


def test_lists_that_are_not_the_stored_ones_stop_before_the_cut_side(
    as_of_t, goes_on, tmp_path, monkeypatch
):
    side = copy.deepcopy(as_of_t)
    side["candidate_pool"]["sources"][f"TWSE:110{REVENUE}"] = ["volume"]
    picks = stored(tmp_path / "picks.csv", side)
    monkeypatch.setattr(tool, "cut_side", lambda *a: pytest.fail("read"))
    with pytest.raises(tool.AuditError, match="not picks.csv"):
        tool.run(goes_on, tmp_path / "out", picks, [T], T)
    (row,) = json.loads((tmp_path / "out" / "not_stored.json").read_text("utf-8"))
    assert row["pool"] == "candidate_pool"
    assert row["only_rebuilt"][0][2] == "revenue"


def test_the_budget_and_an_old_output_stop_the_run(goes_on, as_of_t, tmp_path):
    picks = stored(tmp_path / "picks.csv", as_of_t)
    with pytest.raises(tool.AuditError, match="over 0 seconds"):
        tool.run(goes_on, tmp_path / "out", picks, [T], T, budget=0)
    with pytest.raises(tool.AuditError, match="not empty"):
        tool.run(goes_on, tmp_path, picks, [T], T)


def test_the_outcome_is_the_decisions_table():
    none = dict.fromkeys(tool.LAYERS, 0)
    assert tool.outcome(none) == "same"
    assert tool.outcome({**none, "members": 1}) == "suspend"
    assert tool.outcome({**none, "top": 1}) == "suspend"
    for layer in ("universe", "candidates", "sources", "ranks"):
        assert tool.outcome({**none, layer: 1}) == "ask"
    assert tool.differences("top", ["a", "b"], ["b"]) == [
        ("第 1 名", "a", "b"),
        ("第 2 名", "b", None),
    ]


def test_the_dates_are_two_a_quarter():
    assert len(tool.DATES) == len(set(tool.DATES)) == 40
    for k, day in enumerate(tool.DATES):
        year, half = divmod(k, 8)
        quarter, second = divmod(half, 2)
        assert (day.year, day.month) == (2015 + year, quarter * 3 + 1 + second)
        assert 12 <= day.day <= 15 if second else day.day <= 5
