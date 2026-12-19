"""#1648: a transfer's two stocks joined into one series when a tool asks.

docs/ops/RESEARCH_DB.md 轉板標的的銜接 (#1645 AC-2, decision 7839936901):
``research_report.transfer_pairs`` pairs a ``transferred`` stock with the
stock of its symbol on the other exchange when the two are adjacent (no market
session between), the first open is within the day's price limit of the last
close, and the names are one or the pair is in ``transfer_links.json``.  With
``join_transfers`` the loaders read the pair under the new id; off (the
default) nothing changes.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import (
    Base,
    ChipSnapshot,
    CorporateAction,
    FundamentalSnapshot,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    SharesOutstandingDaily,
)

ROOT = Path(__file__).resolve().parents[2]
LINKS = ROOT / "tools" / "research" / "transfer_links.json"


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
report = lib.research_report()


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = weekdays(date(2016, 1, 4), 30)  # after 2015-06-01: a 10 % limit
EARLY = weekdays(date(2014, 3, 3), 10)  # before: 7 %
JUNCTION = 10  # the new stocks' first session (DAYS[10])
INDEX = 900
# (id, exchange, symbol, name, status, days, first open over the last close)
# 1→2 joined; 3→4 two sessions apart; 5→6 names in the links; 7→8 names not
# in them; 9→10 a 15 % gap; 11→12 an 8 % gap in 2014 (over 7 %); 13→14 the
# same 8 % in 2016 (within 10 %); 21→16 joined, the old id after the new one
# with 17 between (the read's order); 15 and 17 stocks of their own.
PAIRS = (
    (1, "TPEx", "1111", "甲", 2, "甲*", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.05),
    (3, "TPEx", "2222", "乙", 4, "乙", DAYS[:JUNCTION], DAYS[JUNCTION + 2 :], 1.0),
    (5, "TPEx", "3333", "丙", 6, "丙控股", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.0),
    (7, "TPEx", "4444", "丁", 8, "戊", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.0),
    (9, "TPEx", "5555", "己", 10, "己", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.15),
    (11, "TPEx", "6666", "庚", 12, "庚", EARLY[:5], EARLY[5:], 1.08),
    (13, "TPEx", "7777", "辛", 14, "辛", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.08),
    (21, "TPEx", "9191", "癸", 16, "癸", DAYS[:JUNCTION], DAYS[JUNCTION:], 1.0),
)
SOLO, SOLO_BETWEEN = 15, 17
LINKED = {("TPEx", "3333"): ("丙", "丙控股", DAYS[JUNCTION])}
OLD_CLOSE = 10.0
ADJUST_OLD_AT, ADJUST_NEW_AT = 5, 20  # the factor 0.8 of 1's, 0.5 of 2's


def add_bars(session: Session, instrument_id: int, days, first_open=None) -> None:
    for index, day in enumerate(days):
        price = OLD_CLOSE * (first_open or 1.0)
        session.add(
            MarketBar(
                instrument_id=instrument_id,
                trading_date=day,
                open=price,
                high=price,
                low=price,
                close=price,
                adj_close=price,
                volume=2_000_000 + index,
                source="test",
            )
        )


def build(path: Path, conflict: bool = False) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            Instrument(
                id=INDEX,
                exchange="TWSE",
                symbol="TAIEX",
                name="加權指數",
                instrument_type="index",
                status="active",
            )
        )
        add_bars(session, INDEX, EARLY + DAYS)
        for (
            old,
            exchange,
            symbol,
            old_name,
            new,
            new_name,
            old_days,
            new_days,
            ratio,
        ) in PAIRS:
            other = "TWSE" if exchange == "TPEx" else "TPEx"
            for instrument_id, where, name, status in (
                (old, exchange, old_name, "transferred"),
                (new, other, new_name, "active"),
            ):
                session.add(
                    Instrument(
                        id=instrument_id,
                        exchange=where,
                        symbol=symbol,
                        name=name,
                        instrument_type="stock",
                        status=status,
                    )
                )
            add_bars(session, old, old_days)
            add_bars(session, new, new_days, ratio)
        for instrument_id, symbol in ((SOLO, "8888"), (SOLO_BETWEEN, "8889")):
            session.add(
                Instrument(
                    id=instrument_id,
                    exchange="TWSE",
                    symbol=symbol,
                    name=f"壬{symbol}",
                    instrument_type="stock",
                    status="active",
                )
            )
            add_bars(session, instrument_id, DAYS)
        # 1's own action before the junction, 2's after it, and 1's copy of
        # 2's (after 1's last bar: the new stock's row is the one applied).
        for instrument_id, at, factor in (
            (1, ADJUST_OLD_AT, 0.8),
            (2, ADJUST_NEW_AT, 0.5),
            (1, ADJUST_NEW_AT, 0.5),
        ):
            session.add(
                CorporateAction(
                    instrument_id=instrument_id,
                    action_date=DAYS[at],
                    action_type="ex_dividend",
                    details_json={"price_factor": factor},
                    source="test",
                )
            )
        # chips: each stock's own rows, and 2's row the day before its first bar
        for instrument_id, days, base in (
            (1, DAYS[:JUNCTION], 100.0),
            (2, DAYS[JUNCTION:], 200.0),
        ):
            for index, day in enumerate(days):
                session.add(
                    ChipSnapshot(
                        instrument_id=instrument_id,
                        trading_date=day,
                        margin_balance=base + index,
                        source="test",
                    )
                )
        session.add(
            ChipSnapshot(
                instrument_id=2,
                trading_date=DAYS[JUNCTION - 1],
                margin_balance=999.0,
                source="test",
            )
        )
        # revenues: 2015-12 on both (the #782 copy), 2015-11 only on 1, 2016-01 only on 2
        for instrument_id, month, announced, revenue in (
            (1, date(2015, 11, 1), date(2015, 12, 10), 50.0),
            (1, date(2015, 12, 1), date(2016, 1, 8), 60.0),
            (2, date(2015, 12, 1), date(2016, 1, 8), 61.0 if conflict else 60.0),
            (2, date(2016, 1, 1), date(2016, 2, 10), 70.0),
        ):
            session.add(
                MonthlyRevenue(
                    instrument_id=instrument_id,
                    revenue_month=month,
                    revenue=revenue,
                    prior_year_revenue=40.0,
                    announcement_date=announced,
                    source="test",
                    raw_payload_id=1,
                    data_as_of="x",
                )
            )
        # a quarter on both, its announcement days apart: the new stock's kept;
        # 2 holds a second row of that period end (another fiscal_period): kept too
        for instrument_id, announced, fiscal in (
            (1, date(2015, 11, 14), "Q3"),
            (2, date(2015, 11, 10), "Q3"),
            (2, date(2015, 11, 20), "Q3R"),
        ):
            session.add(
                FundamentalSnapshot(
                    instrument_id=instrument_id,
                    period_end=date(2015, 9, 30),
                    fiscal_period=fiscal,
                    announcement_date=announced,
                    eps=1.5,
                    source="test",
                )
            )
        # shares: each exchange's source; 2's TWSE row before its first bar is not 2's
        for instrument_id, days, source, shares in (
            (1, DAYS[:JUNCTION], "tpex_daily_quotes", 1000),
            (2, DAYS[JUNCTION:], "twse_mi_qfiis", 2000),
            (2, DAYS[JUNCTION - 1 : JUNCTION], "twse_mi_qfiis", 9999),
        ):
            for day in days:
                session.add(
                    SharesOutstandingDaily(
                        instrument_id=instrument_id,
                        trading_date=day,
                        shares_issued=shares,
                        source=source,
                        data_as_of=day,
                        raw_payload_id=1,
                        collected_at=datetime(2016, 3, 1),
                    )
                )
        session.commit()
    engine.dispose()
    return path


@pytest.fixture
def links(monkeypatch, tmp_path):
    path = tmp_path / "links.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "entries": [
                    {
                        "old_exchange": "TPEx",
                        "symbol": "3333",
                        "old_name": "丙",
                        "new_name": "丙控股",
                        "new_first": DAYS[JUNCTION].isoformat(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    # other test files load their own research_report: the tools read the one
    # in sys.modules when they run, so both get the list
    for module in {id(m): m for m in (report, sys.modules["research_report"])}.values():
        monkeypatch.setattr(module, "TRANSFER_LINKS_PATH", path)
    return path


@pytest.fixture
def db(tmp_path, links) -> Path:
    return build(tmp_path / "stock.db")


def pairs_of(db: Path):
    con = report.connect_read_only(db)
    try:
        return report.transfers(con)
    finally:
        con.close()


def test_the_links_are_the_eight_pairs_of_1645():
    links = report.load_transfer_links(LINKS)
    assert sorted(links) == sorted(
        [
            ("TPEx", "4104"),
            ("TPEx", "6230"),
            ("TPEx", "9946"),
            ("TPEx", "4912"),
            ("TPEx", "4927"),
            ("TPEx", "1256"),
            ("TPEx", "2636"),
            ("TWSE", "6423"),
        ]
    )
    data = json.loads(LINKS.read_text(encoding="utf-8"))
    assert data["judged"].endswith("#issuecomment-7839843653")
    assert all(entry["note"] for entry in data["entries"])


@pytest.mark.parametrize(
    "entries",
    [
        [
            {
                "old_exchange": "TPEx",
                "symbol": "1",
                "old_name": "甲",
                "new_name": "甲*",
                "new_first": "2016-01-04",
            }
        ],
        [
            {
                "old_exchange": "TPEx",
                "symbol": "1",
                "old_name": "甲",
                "new_name": "乙",
                "new_first": "2016-01-04",
            },
            {
                "old_exchange": "TPEx",
                "symbol": "1",
                "old_name": "甲",
                "new_name": "丙",
                "new_first": "2016-01-04",
            },
        ],
    ],
)
def test_a_malformed_link_list_is_refused(tmp_path, entries):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": 1, "entries": entries}), encoding="utf-8")
    with pytest.raises(ValueError):
        report.load_transfer_links(path)


def test_the_pairs_joined_and_why_the_others_are_not(db):
    joins = pairs_of(db)
    assert [(item.old_id, item.new_id) for item in joins.joined] == [
        (1, 2),  # adjacent, 5 %, one name after NFKC and the trailing *
        (5, 6),  # names differ, in the links
        (13, 14),  # 8 % in 2016: within 10 %
        (21, 16),  # the old id after the new one
    ]
    first = joins.joined[0]
    assert (first.old_exchange, first.new_exchange, first.symbol) == (
        "TPEx",
        "TWSE",
        "1111",
    )
    assert (first.old_last, first.new_first) == (DAYS[JUNCTION - 1], DAYS[JUNCTION])
    assert {item["old_id"]: item["reason"] for item in joins.skipped} == {
        3: "not_adjacent",
        7: "names_differ",
        9: "price_gap",
        11: "price_gap",  # 8 % in 2014: over 7 %
    }
    summary = joins.summary()
    assert summary["joined"] == 4
    assert summary["pairs"][0]["new_first"] == DAYS[JUNCTION].isoformat()


def test_a_link_of_another_day_or_name_does_not_join(db, links):
    data = json.loads(links.read_text(encoding="utf-8"))
    data["entries"][0]["new_first"] = DAYS[JUNCTION + 1].isoformat()
    links.write_text(json.dumps(data), encoding="utf-8")
    assert [item.old_id for item in pairs_of(db).joined] == [1, 13, 21]


def test_benchmark_reads_are_unchanged_off_and_joined_on(db):
    con = report.connect_read_only(db)
    try:
        off, listed_off = report.benchmark_universe(con, DAYS[0])
        joins = report.transfers(con)
        on, listed_on = report.benchmark_universe(con, DAYS[0], None, joins)
        streamed = {
            instrument_id: [bar.trading_date for bar in bars]
            for instrument_id, bars in report.benchmark_bars(
                con, DAYS[0], None, None, joins
            )
        }
    finally:
        con.close()
    assert 1 in off and 2 in off and listed_off[DAYS[0]][0] == 1
    assert 1 not in on and 5 not in on and 13 not in on
    assert [bar.trading_date for bar in on[2].bars] == DAYS
    assert on[2].bars[JUNCTION - 1].close == OLD_CLOSE
    assert on[2].bars[JUNCTION].open == pytest.approx(OLD_CLOSE * 1.05)
    assert 2 in listed_on[DAYS[0]] and 1 not in listed_on[DAYS[0]]
    # not joined: each its own
    assert 3 in on and 4 in on and 7 in on and 8 in on
    assert streamed == {
        key: [bar.trading_date for bar in item.bars] for key, item in on.items()
    }
    # one order (review 7841646310): 16 is given when 21, read after 17, is
    assert list(streamed) == list(on)
    assert list(on).index(SOLO_BETWEEN) < list(on).index(16)
    with_stream = report.connect_read_only(db)
    try:
        by_day: dict = {}
        for instrument_id, bars in report.benchmark_bars(
            with_stream, DAYS[0], None, None, joins
        ):
            for item in bars:
                by_day.setdefault(item.trading_date, []).append(instrument_id)
    finally:
        with_stream.close()
    assert by_day == dict(listed_on)


def test_load_panel_and_load_market_read_one_joined_panel(db, tmp_path):
    """Joined, the two loaders give the same panel, its orders included (as
    test_research_load_identical for the unjoined one)."""

    pr = _tool("portfolio_research")
    a = lib.load_panel(db, DAYS[0], tmp_path / "a", join_transfers=True)
    b = pr.load_market(
        db, DAYS[0], tmp_path / "b", fundamentals=True, join_transfers=True
    ).panel
    assert list(a.series) == list(b.series)
    assert {day: list(ids) for day, ids in a.listed.items()} == {
        day: list(ids) for day, ids in b.listed.items()
    }
    for key, item in a.series.items():
        other = b.series[key]
        assert item.dates == other.dates
        for name in ("open", "close", "volume", "scale"):
            assert list(getattr(item, name)) == list(getattr(other, name)), (key, name)
        # NaN where no chip row: compared as text
        assert [repr(v) for v in item.chips["margin_balance"]] == [
            repr(v) for v in other.chips["margin_balance"]
        ]
        assert item.revenues == other.revenues and item.quarters == other.quarters
    assert a.transfers.summary() == b.transfers.summary()


@pytest.fixture
def panels(db, tmp_path):
    return (
        lib.load_panel(db, DAYS[0], tmp_path / "raw"),
        lib.load_panel(db, DAYS[0], tmp_path / "raw", join_transfers=True),
    )


def test_the_factors_cross_the_junction(panels):
    off, on = panels
    item = on.series[2]
    # before 1's action: 0.8 × 2's 0.5; to 2's action: 0.5 (1's copy left out)
    assert list(item.scale[:ADJUST_OLD_AT]) == pytest.approx([0.4] * ADJUST_OLD_AT)
    assert list(item.scale[ADJUST_OLD_AT:ADJUST_NEW_AT]) == pytest.approx(
        [0.5] * (ADJUST_NEW_AT - ADJUST_OLD_AT)
    )
    assert list(item.scale[ADJUST_NEW_AT:]) == pytest.approx([1.0] * 10)
    # off: 1 takes its own action and its copy of 2's, as before
    assert off.series[1].scale[0] == pytest.approx(0.8 * 0.5)
    assert off.transfers is None and on.transfers.summary()["joined"] == 4


def test_the_new_stock_is_in_the_universe_from_its_first_day(panels):
    off, on = panels
    # the 20-session mean volume: the joined series has 20 bars on the new
    # stock's 10th day, the new stock alone its 10th bar
    day = DAYS[JUNCTION + 9]
    assert 2 not in [item.instrument_id for item, _at in lib.universe(off, day, 1000.0)]
    assert 2 in [item.instrument_id for item, _at in lib.universe(on, day, 1000.0)]


def test_dated_sources_change_at_the_junction(panels, db):
    off, on = panels
    margin = list(on.series[2].chips["margin_balance"])
    assert margin == [100.0 + k for k in range(JUNCTION)] + [
        200.0 + k for k in range(20)
    ]
    assert off.series[2].chips["margin_balance"][0] == 200.0
    mf = _tool("model_features")
    shares = mf.load_shares_joined(db, on, DAYS[-1])
    assert list(shares[2]) == [1000.0] * JUNCTION + [2000.0] * 20
    # off, load_shares_joined is load_shares; round 57 hashes load_shares' source
    assert (
        mf.load_shares_joined(db, off, DAYS[-1]).keys()
        == mf.load_shares(db, off, DAYS[-1]).keys()
    )
    assert on.exchange_on(2, DAYS[JUNCTION - 1]) == "TPEx"
    assert on.exchange_on(2, DAYS[JUNCTION]) == "TWSE"
    assert off.exchange_on(2, DAYS[JUNCTION - 1]) == "TWSE"
    assert list(mf.load_shares(db, off, DAYS[-1])[2]) == [2000.0] * 20


def test_revenues_and_quarters_keep_one_row_a_period_the_new_stocks(panels):
    off, on = panels
    assert [
        (month.isoformat(), revenue) for _a, month, revenue, _p in on.series[2].revenues
    ] == [
        ("2015-11-01", 50.0),
        ("2015-12-01", 60.0),
        ("2016-01-01", 70.0),
    ]
    # both of the new stock's rows of 2015-09-30, the old stock's copy left out
    assert on.series[2].quarters == [
        (date(2015, 11, 10), date(2015, 9, 30), 1.5),
        (date(2015, 11, 20), date(2015, 9, 30), 1.5),
    ]
    assert on.series[2].quarters == off.series[2].quarters
    assert len(off.series[1].revenues) == 2 and len(off.series[2].revenues) == 2
    assert off.series[1].quarters == [(date(2015, 11, 14), date(2015, 9, 30), 1.5)]


def test_two_values_of_one_period_stop_the_read(tmp_path, links):
    db = build(tmp_path / "conflict.db", conflict=True)
    with pytest.raises(lib.TransferConflict, match="1111 2015-12-01"):
        lib.load_panel(db, DAYS[0], tmp_path / "raw", join_transfers=True)
    lib.load_panel(db, DAYS[0], tmp_path / "raw")  # off: each its own, no stop


def test_trade_research_ends_only_the_transfers_not_joined(db, tmp_path):
    tool = _tool("trade_research")
    start = DAYS[15]
    off = tool.load(db, start, DAYS[-1], tmp_path / "raw")
    on = tool.load(db, start, DAYS[-1], tmp_path / "raw", join_transfers=True)
    assert off.bars_before[1] == JUNCTION and off.bars_before[2] == 5
    assert 1 not in on.bars_before and on.bars_before[2] == JUNCTION + 5
    # 1 (joined) never ends with 「轉板」; 3 (not adjacent) still does
    assert 1 in off.last_bar and 1 not in on.last_bar
    assert on.last_bar[3] == DAYS[JUNCTION - 1]
    header = tool._header(db, tool.EXPLORATION, "", DAYS[-1], on)
    assert header["transfers"]["joined"] == 4
    assert "transfers" not in tool._header(db, tool.EXPLORATION, "", DAYS[-1], off)
    assert tool.JOIN_TRANSFERS is False


def test_explore_context_maps_turnover_to_the_new_id(db, tmp_path):
    ex = _tool("explore_research")
    on = ex.load_context(db, DAYS[0], DAYS[-1], tmp_path / "raw", join_transfers=True)
    off = ex.load_context(db, DAYS[0], DAYS[-1], tmp_path / "raw")
    assert len(on.turnover[2]) == 30 and 1 not in on.turnover
    assert len(off.turnover[2]) == 20 and len(off.turnover[1]) == JUNCTION
