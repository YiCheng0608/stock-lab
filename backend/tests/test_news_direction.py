"""#1871 news_direction: the AI's direction against the returns after the call.

In memory: the entry is never before ``llm_run_at``, both directions of one
stock and entry are left out, a window past the last session and a missing
price are no return (never a zero).  On a small copy: the published plan is
asked for before a return is read, and a rerun writes the same bytes.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models import Base, Instrument, MarketBar, NewsItem, NewsLlmResult

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_perf_panel as tpp  # noqa: E402

tool = tpp._tool("news_direction")
lib = tool.lib

HOLIDAY = date(2026, 12, 10)
SESSIONS = [day for day in tpp.weekdays(date(2026, 10, 1), date(2026, 12, 18))
            if day != HOLIDAY]  # fmt: skip
AT = {day: k for k, day in enumerate(SESSIONS)}
STOCKS = range(1, 11)
MON, TUE = date(2026, 11, 30), date(2026, 12, 1)


def taipei(day: date, hhmm: str) -> datetime:
    """The UTC-naive time of a Taipei clock time, as ``llm_run_at`` is stored."""

    return datetime.fromisoformat(f"{day} {hhmm}") - timedelta(hours=8)


# --- in memory ------------------------------------------------------------------------


def make_panel(edit=None) -> lib.Panel:
    """Ten liquid stocks at 100, every session."""

    panel = lib.Panel(SESSIONS, {}, {day: list(STOCKS) for day in SESSIONS}, {}, {})
    for iid in STOCKS:
        item = lib.Series(iid)
        item.suspended.append(0)
        for k, day in enumerate(SESSIONS):
            if edit and edit(iid, day) == "no bar":
                continue
            item.position[day] = len(item.dates)
            item.dates.append(day)
            item.session.append(k)
            price = lib.NAN if edit and edit(iid, day) == "no price" else 100.0
            for name in ("open", "high", "low", "close"):
                getattr(item, name).append(price)
            item.volume.append(5_000_000.0)
            item.suspended.append(
                item.suspended[-1] + bool(edit and edit(iid, day) == "suspended")
            )
        panel.series[iid] = item
        exchange = "TPEx" if iid == 10 else "TWSE"
        panel.symbols[iid] = (exchange, f"{2000 + iid}", f"N{iid}")
    return panel


def prices_of(panel: lib.Panel) -> tool.Prices:
    return tool.Prices(type("Market", (), {"panel": panel})())


def call(news_id=1, run_at=None, direction="positive", rule=("TWSE:2001",), ai=(),
         version="news_v4", official=False):  # fmt: skip
    return tool.Call(news_id, version, run_at or taipei(MON, "12:00"), direction,
                     official, frozenset(rule), frozenset(ai))  # fmt: skip


def events_of(panel, *calls):
    return tool.build_events(calls, panel, tool.token_ids(panel))


@pytest.mark.parametrize(
    ("run_at", "entry"),
    [
        (taipei(MON, "08:59"), MON),
        (taipei(MON, "09:00"), TUE),  # the open itself is not after the call
        (taipei(MON, "13:00"), TUE),
        (taipei(MON, "23:50"), TUE),
        (taipei(TUE, "00:10"), TUE),  # still MON in UTC
        (taipei(date(2026, 12, 5), "12:00"), date(2026, 12, 7)),  # a Saturday
        (taipei(HOLIDAY, "08:00"), date(2026, 12, 11)),
    ],
)
def test_the_entry_is_the_first_open_after_the_call(run_at, entry):
    assert SESSIONS[tool.entry_index(run_at, SESSIONS)] == entry
    assert taipei(entry, "09:00") > run_at


def test_a_call_after_the_last_open_has_no_entry_yet():
    late = taipei(SESSIONS[-1], "09:00")
    assert tool.entry_index(late, SESSIONS) == len(SESSIONS)


def test_both_directions_of_one_stock_and_entry_are_left_out():
    panel = make_panel()
    events, counts = events_of(
        panel,
        call(1, direction="positive", rule=("TWSE:2001", "TWSE:2002")),
        call(2, direction="negative", rule=("TWSE:2001",)),
        call(3, direction="positive", rule=("TWSE:2002",)),
        call(4, direction="negative", rule=("TWSE:2001",), run_at=taipei(TUE, "12:00")),
    )
    assert [(e.instrument_id, SESSIONS[e.entry], e.direction, e.items) for e in events] == [
        (2, TUE, "positive", 2),  # two items of a stock and entry are one event
        (1, date(2026, 12, 2), "negative", 1),  # another entry is another event
    ]  # fmt: skip
    assert counts["conflict"] == 1


def test_the_stocks_are_the_scores_and_the_ais():
    panel = make_panel()
    events, counts = events_of(
        panel,
        # 2010 trades on TPEx: the AI's exchange is wrong, the symbol is not
        call(1, rule=("TWSE:2001",), ai=("TWSE:2001", "TWSE:2010", "TWSE:0050")),
    )
    assert [e.instrument_id for e in events] == [1, 10]
    assert counts["other_exchange"] == 1 and counts["not_a_stock"] == 1


def test_an_item_judged_again_counts_once_at_its_first_call():
    first = call(1, run_at=taipei(MON, "12:00"), version="news_v3")
    again = call(1, run_at=taipei(TUE, "12:00"), version="news_v4")
    assert tool.first_calls([again, first]) == [first]


def test_a_window_past_the_last_session_is_pending_not_zero():
    panel = make_panel()
    prices = prices_of(panel)
    last = len(SESSIONS) - 1
    events = [
        tool.Event(1, last, "positive", 1),
        tool.Event(1, last + 1, "positive", 1),
        tool.Event(2, last - 4, "positive", 1),
    ]
    one = tool.measure_events(events, prices, 1)
    five = tool.measure_events(events, prices, 5)
    assert [row.status for row in one] == ["measured", "pending", "measured"]
    assert [row.status for row in five] == ["pending", "pending", "measured"]
    assert one[1].value is None and five[0].value is None
    assert list(tool.by_day(five)) == [last - 4]  # a pending event makes no day


@pytest.mark.parametrize("missing", ["no price", "no bar", "suspended"])
def test_a_missing_price_is_left_out_not_zero(missing):
    entry = AT[TUE]

    def edit(iid, day):
        return missing if iid == 1 and day == TUE else None

    panel = make_panel(edit)
    for iid in (2, 3):  # +10 % by the entry's close
        panel.series[iid].close[entry] = 110.0
    prices = prices_of(panel)
    events = [tool.Event(i, entry, "positive", 1) for i in (1, 2)]
    rows = tool.measure_events(events, prices, 1)
    assert [row.status for row in rows] == ["no_price", "measured"]
    assert rows[0].value is None
    # the universe's mean leaves the missing stock out as well: 2 of 9 rose
    gain = 0.10 / (1 + lib.BUY_SLIPPAGE)
    assert rows[1].value == pytest.approx(gain * (1 - 2 / 9))
    assert tool.by_day(rows)[entry]["positive"] == [rows[1].value]


def test_the_sample_is_the_entry_day_not_the_item():
    up, down = tool.POSITIVE, tool.NEGATIVE
    days = {3: {up: [0.02, 0.04], down: [0.01]}, 4: {up: [0.05], down: []}}
    assert tool.spreads(days) == {3: pytest.approx(0.02)}
    block = tool.series_block([0.01, 0.02, 0.03, 0.02, 0.01, 0.03] * 2, 5)
    assert (block["days"], block["windows"]) == (12, 2)
    assert "t" not in tool.series_block([0.01, 0.02] * 13, 20)  # one window


def test_the_t_quantile():
    assert tool.t_quantile(0.975, 7) == pytest.approx(2.3646, abs=1e-3)
    assert tool.t_quantile(0.9875, 44) == pytest.approx(2.3207, abs=2e-3)


def test_the_conclusion_needs_enough_windows_and_a_tight_interval():
    def block(t, high, windows=8):
        return {"t": t, "critical": 2.5, "high": high, "windows": windows}

    small = tool.MEANINGFUL / 2
    assert tool.conclude({1: block(3.0, 0.02), 5: block(0, 0.05)}) == tool.CAN
    assert tool.conclude({1: block(0.1, small), 5: block(0, small)}) == tool.CANNOT
    assert tool.conclude({1: block(0.1, small), 5: block(0, 0.05)}) == tool.UNCLEAR
    # 20 sessions never decide, nor a horizon with too few windows
    assert tool.conclude({20: block(9.0, 0.5)}) == tool.UNCLEAR
    assert tool.conclude({1: block(9.0, 0.5, windows=4)}) == tool.UNCLEAR


# --- the command on a small copy ----------------------------------------------------------


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("news") / "stock.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for iid in STOCKS:
            db.add(Instrument(id=iid, exchange="TWSE", symbol=f"{2000 + iid}",
                              name=f"N{iid}", instrument_type="stock",
                              status="active"))  # fmt: skip
        db.add(Instrument(id=99, exchange="TWSE", symbol="TAIEX", name="加權",
                          instrument_type="index", status="active"))  # fmt: skip
        for k, day in enumerate(SESSIONS):
            for iid in (*STOCKS, 99):
                price = 100.0 + iid + (k * iid) % 7
                db.add(MarketBar(instrument_id=iid, trading_date=day, open=price,
                                 high=price + 2, low=price - 2, close=price + iid % 3,
                                 adj_close=price, volume=5_000_000, source="test",
                                 is_suspended=False))  # fmt: skip
        for k, day in enumerate(SESSIONS[-14:]):
            for iid, direction in ((1 + k % 4, "positive"), (6 + k % 4, "negative")):
                item = NewsItem(canonical_key=f"{day}-{iid}", source_name="測試",
                                title="t", source_kind="media", status="active",
                                time_consistency="verified",
                                symbols_json=[f"TWSE:{2000 + iid}"])  # fmt: skip
                db.add(item)
                db.flush()
                db.add(NewsLlmResult(news_item_id=item.id, prompt_version="news_v4",
                                     llm_input_hash="x", llm_status="done",
                                     llm_run_at=taipei(day, "20:00"),
                                     ai_impact_direction=direction,
                                     ai_symbol_candidates_json=[]))  # fmt: skip
        db.commit()
    engine.dispose()
    return path


def command(db: Path, out: Path, *extra: str) -> int:
    return tool.main(["--db", str(db), "--out", str(out), "--min-free-gb", "0", *extra])


@pytest.fixture
def allowed(monkeypatch):
    """The refusals of the pools' tables and the clock have their own tests."""

    monkeypatch.setattr(tool.sp, "refusals", lambda db, free: [])


def test_measure_asks_for_the_published_plan(copy_db, tmp_path, allowed, capsys):
    plan = tmp_path / "plan.md"
    plan.write_text("計畫\n", encoding="utf-8")
    out = tmp_path / "out"
    assert command(copy_db, out, "--stage", "measure") == 2
    wrong = ("--stage", "measure", "--plan", str(plan), "--plan-sha256", "0" * 64)
    assert command(copy_db, out, *wrong) == 2
    assert not out.exists()
    assert "not the published" in capsys.readouterr().out


def test_the_power_stage_reads_no_return_of_the_events(copy_db, tmp_path, allowed):
    assert command(copy_db, tmp_path, "--stage", "power") == 0
    tables = json.loads((tmp_path / "tables.json").read_text(encoding="utf-8"))
    assert "power" in tables
    assert not {"groups", "conclusion", "before_entry"} & set(tables)
    assert not (tmp_path / "events.csv").exists()


def test_a_shifted_window_ends_before_the_first_entry(copy_db, tmp_path, monkeypatch):
    """What the noise reads is over before the first event is bought."""

    panel = make_panel()
    prices = prices_of(panel)
    events = [
        tool.Event(iid, entry, side, 1)
        for entry in range(50, 53)
        for iid, side in ((1, "positive"), (2, "negative"))
    ]
    read = []
    real = tool.Prices.excess
    monkeypatch.setattr(
        tool.Prices,
        "excess",
        lambda self, i, t, hold: read.append(t + hold) or real(self, i, t, hold),
    )
    found = tool.power(events, prices)
    assert found["shifts"] > 0 and read
    assert max(read) < 50


def test_a_rerun_writes_the_same_bytes(copy_db, tmp_path, allowed):
    plan = tmp_path / "plan.md"
    plan.write_text("計畫\n", encoding="utf-8")
    sha256 = hashlib.sha256(plan.read_bytes()).hexdigest()
    before = tpp.digest(copy_db)
    options = ("--stage", "measure", "--plan", str(plan), "--plan-sha256", sha256)
    for name in ("a", "b"):
        assert command(copy_db, tmp_path / name, *options) == 0
    for name in ("tables.json", "summary.md", "events.csv"):
        first = (tmp_path / "a" / name).read_bytes()
        assert first == (tmp_path / "b" / name).read_bytes()
    assert tpp.digest(copy_db) == before
    tables = json.loads((tmp_path / "a" / "tables.json").read_text(encoding="utf-8"))
    assert tables["plan_sha256"] == sha256
    status = tables["groups"]["main"]["5"]["status"]
    # 14 evenings, two events each: the last evening has no entry, and the four
    # before it hold past the last session
    assert status == {"measured": 18, "pending": 10}
    with (tmp_path / "a" / "events.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert {row["excess_5"] for row in rows if row["status_5"] == "pending"} == {""}
