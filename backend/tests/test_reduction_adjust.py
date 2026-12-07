"""The capital reduction stops in the research tools' adjusted prices (#1343).

``portfolio_research.load_market(capital_reduction=True)`` gives every
``trading_halts`` row a factor, the official reference price on the
resumption ÷ the close before the stop, on the bars before ``halt_start``
(the last bar before the stop included), as a ``corporate_actions`` row with
official prices; a row without a readable reference gets none and is listed.
Off by default, and then the panel is the same, bit for bit.  Worked by hand
on a small copy: 1456's 彌補虧損 (3.40 → 8.50), 2359's 退還股款 (17.35 →
17.81), two reductions of one instrument, an unreadable reference, a
dividend on the resumption day and around it.  ``forward_watch``'s listing of
the positions held through a stop is checked on hand-made positions.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session

from app.models import Base, IngestionRun, Instrument, MarketBar, RawPayload
import worker.sources as sources

ROOT = Path(__file__).resolve().parents[2]


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
pr = _tool("portfolio_research")

APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")
LOSS, CASH, TPEX_CASH = "彌補虧損", "退還股款", "現金減資"


def weekdays(first: date, count: int) -> list[date]:
    out, day = [], first
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


DAYS = weekdays(date(2015, 1, 5), 30)
FILLER, INDEX = 9, 90
# instrument: (exchange, symbol, close before the stop's sessions, close after)
LISTING = {
    1: ("TWSE", "1456", 3.40, 8.50),  # 彌補虧損
    2: ("TPEx", "2359", 17.35, 17.81),  # 退還股款 (TPEx names its fields apart)
    3: ("TWSE", "3001", 5.00, 12.00),  # two reductions: 5 → 10, 8 → 12
    4: ("TWSE", "6108", 10.00, 10.00),  # the reference unreadable ("-")
    5: ("TWSE", "5005", 10.00, 18.00),  # a dividend on the resumption day
    6: ("TWSE", "5006", 10.00, 18.00),  # a dividend the session after it
    7: ("TWSE", "5007", 10.00, 18.00),  # a dividend on the last bar before it
}
STOP = (10, 15)  # halt_start and resume_date as session indexes (no bar between)
TWSE_FIELDS = ("停止買賣前收盤價格", "恢復買賣參考價")
TPEX_FIELDS = ("最後交易日之收盤價格", "減資恢復買賣開始日參考價格")


def close_of(iid: int, t: int) -> float:
    """1, 2, 4..7: the 'before' close to the stop, the 'after' close from
    the resumption; 3: 5.00 to session 9, 8.00 from 15 to 19 (stopped again
    20..24), 12.00 from 25."""

    _exchange, _symbol, before, after = LISTING[iid]
    if iid == 3:
        return 5.0 if t < 10 else (8.0 if t < 20 else 12.0)
    return before if t < STOP[0] else after


def has_bar(iid: int, t: int) -> bool:
    if iid == 3:
        return not (10 <= t < 15 or 20 <= t < 25)
    return not STOP[0] <= t < STOP[1]


def halts() -> list[tuple]:
    """(id, instrument, exchange, halt_start, resume, reason, details)."""

    def details(exchange: str, pre: str, reference: str) -> str:
        names = TWSE_FIELDS if exchange == "TWSE" else TPEX_FIELDS
        return json.dumps(dict(zip(names, (pre, reference))), ensure_ascii=False)

    start, resume = DAYS[STOP[0]], DAYS[STOP[1]]
    return [
        (1, 1, "TWSE", start, resume, LOSS, details("TWSE", "3.40", "8.50")),
        (2, 2, "TPEx", start, resume, TPEX_CASH, details("TPEx", "17.35", "17.81")),
        (3, 3, "TWSE", start, resume, CASH, details("TWSE", "5.00", "10.00")),
        (4, 3, "TWSE", DAYS[20], DAYS[25], LOSS, details("TWSE", "8.00", "12.00")),
        (5, 4, "TWSE", start, resume, LOSS, details("TWSE", "10.00", "-")),
        (6, 5, "TWSE", start, resume, CASH, details("TWSE", "10.00", "20.00")),
        (7, 6, "TWSE", start, resume, CASH, details("TWSE", "10.00", "20.00")),
        (8, 7, "TWSE", start, resume, CASH, details("TWSE", "10.00", "20.00")),
    ]


# a corporate action with an explicit price factor 0.9: (instrument, session)
DIVIDENDS = {5: STOP[1], 6: STOP[1] + 1, 7: STOP[0] - 1}


def build(path: Path, with_halts: bool = True) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=DAYS[-1])
        db.add(run)
        db.flush()
        db.add(RawPayload(ingestion_run_id=run.id, source="test", endpoint="test"))
        db.flush()
        rows = [
            {"id": iid, "exchange": exchange, "symbol": symbol, "name": symbol,
             "instrument_type": "stock", "status": "active"}
            for iid, (exchange, symbol, _b, _a) in LISTING.items()
        ] + [
            {"id": FILLER, "exchange": "TWSE", "symbol": "9999", "name": "f",
             "instrument_type": "stock", "status": "active"},
            {"id": INDEX, "exchange": "TWSE", "symbol": "TAIEX", "name": "加權指數",
             "instrument_type": "index", "status": "active"},
        ]  # fmt: skip
        db.execute(insert(Instrument), rows)
        bars = []
        for t, day in enumerate(DAYS):
            for iid in (*LISTING, FILLER, INDEX):
                if iid in LISTING and not has_bar(iid, t):
                    continue
                price = close_of(iid, t) if iid in LISTING else 100.0
                bars.append(
                    {"instrument_id": iid, "trading_date": day, "open": price,
                     "high": price, "low": price, "close": price, "adj_close": price,
                     "volume": 1_000_000 + iid, "source": "test", "is_suspended": False}
                )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        for iid, t in DIVIDENDS.items():
            db.execute(
                text(
                    "insert into corporate_actions (instrument_id, action_date, "
                    "action_type, details_json, source, collected_at) values "
                    "(:iid, :day, 'dividend', :details, 'test', '2026-12-07 00:00:00')"
                ),
                {"iid": iid, "day": DAYS[t].isoformat(),
                 "details": json.dumps({"price_factor": 0.9})},
            )  # fmt: skip
        if with_halts:
            for hid, iid, exchange, start, resume, reason, details in halts():
                db.execute(
                    text(
                        "insert into trading_halts (id, instrument_id, exchange, "
                        "halt_start, resume_date, reason, reason_detail, source, "
                        "endpoint, data_as_of, collected_at, raw_payload_id, "
                        "details_json) values (:id, :iid, :exchange, :start, :resume, "
                        "'capital_reduction', :reason, 'test', 'test', 'x', "
                        "'2026-12-07 00:00:00', 1, :details)"
                    ),
                    {"id": hid, "iid": iid, "exchange": exchange,
                     "start": start.isoformat(), "resume": resume.isoformat(),
                     "reason": reason, "details": details},
                )  # fmt: skip
        db.commit()
    engine.dispose()
    return path


@pytest.fixture(scope="module")
def copy_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("reduction") / "stock.db")


@pytest.fixture
def market(copy_db, tmp_path, monkeypatch):
    """``load_market`` from the first session; ``load_actions`` sets the app's
    paths in the environment, put back after the test."""

    for key in APP_PATHS:
        monkeypatch.setenv(key, os.environ.get(key, ""))

    def load(db: Path = copy_db, **options):
        return pr.load_market(db, DAYS[0], tmp_path / "raw", **options)

    return load


def closes(item: lib.Series) -> list[float]:
    return list(item.close)


def scales(item: lib.Series) -> dict[date, float]:
    return dict(zip(item.dates, item.scale))


# --- AC-2: the factor by hand -------------------------------------------------------


def test_1456_a_loss_reduction_is_put_on_the_reference(market):
    """3.40 before the stop, 8.50 the reference: × 2.5 on the bars before
    halt_start, the last bar before the stop included; none from R."""

    item = market(capital_reduction=True).panel.series[1]
    last = item.position[DAYS[STOP[0] - 1]]
    assert item.close[last] == pytest.approx(8.50)
    assert item.close[0] == pytest.approx(3.40 * 2.5)
    assert item.scale[last] == pytest.approx(8.50 / 3.40)
    first = item.position[DAYS[STOP[1]]]
    assert (item.close[first], item.scale[first]) == (8.50, 1.0)
    # the jump the panel saw is gone: 8.50 ÷ 8.50
    assert item.open[first] / item.close[last] - 1.0 == pytest.approx(0.0, abs=1e-12)


def test_2359_a_cash_refund_with_the_tpex_names(market):
    item = market(capital_reduction=True).panel.series[2]
    last = item.position[DAYS[STOP[0] - 1]]
    assert item.scale[last] == pytest.approx(17.81 / 17.35)
    assert item.close[last] == pytest.approx(17.81)
    assert item.close[item.position[DAYS[STOP[1]]]] == 17.81


def test_two_reductions_of_one_instrument_multiply(market):
    """5 → 10 (× 2) resumed on session 15, 8 → 12 (× 1.5) on 25: × 3 before
    the first, × 1.5 between, 1 after."""

    item = market(capital_reduction=True).panel.series[3]
    by_day = scales(item)
    assert by_day[DAYS[0]] == pytest.approx(3.0)
    assert by_day[DAYS[9]] == pytest.approx(3.0)
    assert by_day[DAYS[15]] == pytest.approx(1.5)
    assert by_day[DAYS[19]] == pytest.approx(1.5)
    assert by_day[DAYS[25]] == 1.0
    assert item.close[item.position[DAYS[9]]] == pytest.approx(15.0)
    assert item.close[item.position[DAYS[19]]] == pytest.approx(12.0)


def test_an_unreadable_reference_gets_no_factor_and_is_listed(market):
    loaded = market(capital_reduction=True)
    assert set(scales(loaded.panel.series[4]).values()) == {1.0}
    skipped = [row for row in loaded.reductions if row.factor is None]
    assert [(row.halt_id, row.instrument_id) for row in skipped] == [(5, 4)]
    assert skipped[0].reference is None and skipped[0].pre == 10.0
    assert sorted(row.halt_id for row in loaded.reductions) == list(range(1, 9))


def test_with_a_dividend_on_the_day_and_around_it(market):
    """The dividend (× 0.9) on its own bars (before its action date), the
    reduction (× 2) on the bars before halt_start: on R both before R; the
    session after R only the dividend on R's bar; on the last bar before the
    stop the dividend only before it."""

    series = market(capital_reduction=True).panel.series
    same, after, before = (scales(series[i]) for i in (5, 6, 7))
    last, r = DAYS[STOP[0] - 1], DAYS[STOP[1]]
    assert same[DAYS[0]] == pytest.approx(1.8) and same[last] == pytest.approx(1.8)
    assert same[r] == 1.0
    assert after[last] == pytest.approx(1.8)
    assert after[r] == pytest.approx(0.9) and after[DAYS[STOP[1] + 1]] == 1.0
    assert before[DAYS[0]] == pytest.approx(1.8)
    assert before[last] == pytest.approx(2.0) and before[r] == 1.0


def test_only_a_resumption_on_or_before_the_end_counts(market):
    """T sees the factor of a stop resumed on or before T only: read to the
    session before R, the bars keep their prices."""

    early = market(capital_reduction=True, end=DAYS[STOP[1] - 1]).panel.series[1]
    assert set(early.scale) == {1.0} and early.close[-1] == 3.40
    on = market(capital_reduction=True, end=DAYS[STOP[1]]).panel.series[1]
    assert on.scale[0] == pytest.approx(2.5)


def test_off_is_the_panel_of_today_bit_for_bit(market, copy_db, tmp_path):
    """Off (the default) reads no trading_halts: the panel of a copy without
    the table, every array the same, and no listing."""

    plain = market()
    off = market(capital_reduction=False)
    bare = market(build(tmp_path / "bare.db", with_halts=False))
    assert plain.reductions is None and off.reductions is None
    for other in (off, bare):
        assert plain.panel.sessions == other.panel.sessions
        assert plain.raw == other.raw
        for iid, item in plain.panel.series.items():
            twin = other.panel.series[iid]
            for name in ("open", "high", "low", "close", "volume", "scale"):
                assert getattr(item, name).tobytes() == getattr(twin, name).tobytes()
    # the dividends still apply when off
    assert scales(plain.panel.series[5])[DAYS[0]] == pytest.approx(0.9)


def test_the_volumes_and_the_raw_prices_stay_raw(market):
    """As the corporate actions: the volume is not divided, raw stays raw."""

    off, on = market(), market(capital_reduction=True)
    assert on.panel.series[1].volume.tobytes() == off.panel.series[1].volume.tobytes()
    assert on.raw == off.raw


def test_a_copy_without_trading_halts_reads_none(market, tmp_path):
    loaded = market(
        build(tmp_path / "bare.db", with_halts=False), capital_reduction=True
    )
    assert loaded.reductions == []
    assert set(scales(loaded.panel.series[1]).values()) == {1.0}


def test_the_prices_from_details_json():
    twse = json.dumps({"停止買賣前收盤價格": "3.40", "恢復買賣參考價": "8.50"})
    tpex = json.dumps({"最後交易日之收盤價格": "1,019.80", TPEX_FIELDS[1]: "27.72"})
    assert pr.reduction_prices(twse) == (3.4, 8.5)
    assert pr.reduction_prices(tpex) == (1019.8, 27.72)
    assert pr.reduction_prices(
        json.dumps({TWSE_FIELDS[0]: "3.40", TWSE_FIELDS[1]: "-"})
    ) == (
        3.4,
        None,
    )
    assert pr.reduction_prices(
        json.dumps({TWSE_FIELDS[0]: "0", TWSE_FIELDS[1]: "1"})
    ) == (
        None,
        1.0,
    )
    assert pr.reduction_prices(None) == (None, None)
    assert pr.reduction_prices("[1]") == (None, None)


def test_the_table_read_is_read_only(copy_db):
    """The factor's rows are read on the read-only connection."""

    con = lib.connect_read_only(copy_db)
    try:
        rows = pr.load_reductions(con, DAYS[0], DAYS[-1])
    finally:
        con.close()
    assert [row.halt_id for row in rows] == [1, 2, 3, 5, 6, 7, 8, 4]
    with pytest.raises(sqlite3.OperationalError):
        con = lib.connect_read_only(copy_db)
        try:
            con.execute("delete from trading_halts")
        finally:
            con.close()


# --- AC-3: forward_watch lists the positions held through a stop --------------------


def test_forward_watch_lists_the_positions_held_through_a_stop(copy_db, tmp_path):
    """1 held 5..24 meets halt 1 (+150%); 2 bought after halt_start meets
    none; 4 unsold from 8 meets halt 5 (no reference: counted); 3 held 0..29
    meets both of its stops (+100%, +50%).  Listed only, in ``listed/``."""

    fw = _tool("forward_watch")
    panel = lib.Panel(
        DAYS, {}, {}, {}, {iid: (e, s, s) for iid, (e, s, _b, _a) in LISTING.items()}
    )

    def held(iid, bought, sold, how):
        return pr.Position(0, iid, 1.0, bought, bought + 19, 1.0, 1.0, sold, None, how)

    positions = [held(1, 5, 24, "close"), held(2, 16, 20, "close"),
                 held(4, 8, None, "unsold"), held(3, 0, 29, "delayed")]  # fmt: skip
    listing = fw.held_reductions(copy_db, panel, positions, len(DAYS) - 1)
    assert (listing["positions"], listing["held"], listing["count"]) == (4, 3, 4)
    assert listing["priced"] == 3
    assert listing["fake_sum"] == pytest.approx(1.5 + 1.0 + 0.5)
    first = listing["rows"][0]
    assert (first["symbol"], first["halt_start"], first["resume_date"]) == (
        "1456", DAYS[10].isoformat(), DAYS[15].isoformat(),
    )  # fmt: skip
    assert first["fake"] == pytest.approx(8.5 / 3.4 - 1)
    unsold = next(row for row in listing["rows"] if row["symbol"] == "6108")
    assert unsold["fake"] is None and unsold["sold"] == ""
    # cut off on session 14, before every R (15 and 25): no stop has resumed,
    # so none is listed though halt_start (10) is in the holdings
    early = fw.held_reductions(copy_db, panel, positions, 14)
    assert (early["held"], early["count"]) == (0, 0)
    out = tmp_path / "out"
    fw.write_reductions(out, {"X4": listing})
    assert sorted(p.name for p in out.iterdir()) == [fw.LISTED_DIR]
    md = (out / fw.LISTED_DIR / "reductions.md").read_text(encoding="utf-8")
    assert "持有中碰上減資停止買賣 3 筆" in md and "期末未賣" in md
    saved = json.loads((out / fw.LISTED_DIR / "reductions.json").read_text("utf-8"))
    assert saved["X4"]["count"] == 4


# --- #1349: the par value change stops by the same parameter ------------------------

# instrument: (exchange, symbol, close before, close after, reason, (pre, reference))
PAR_LISTING = {
    11: ("TPEx", "3093", 109.50, 27.40, "par_value_change", ("109.50", "27.38")),
    12: ("TPEx", "8937", 145.50, 36.40, "par_value_change", ("145.50", "36.38")),
    13: ("TWSE", "8070", 190.00, 19.00, "par_value_change", ("190.00", "19.00")),
    # a reason the tools do not read (none is stored so far)
    14: ("TWSE", "1301", 50.00, 25.00, "merger", ("50.00", "25.00")),
}
# The official names of the par value change tables (#1346 AC-1): TWTB8U
# shares TWTAUU's, pvChgRslt names its reference apart.
PAR_FIELDS = {
    "TWSE": ("停止買賣前收盤價格", "恢復買賣參考價"),
    "TPEx": ("最後交易日之收盤價格", "恢復買賣開始參考價"),
}


def build_par(path: Path) -> Path:
    """The copy of ``build`` with the par value change stops (and a row of
    another reason) of ``PAR_LISTING`` on sessions 10..14, resuming on 15."""

    build(path)
    engine = create_engine(f"sqlite:///{path}")
    start, resume = DAYS[STOP[0]], DAYS[STOP[1]]
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [
                {"id": iid, "exchange": exchange, "symbol": symbol, "name": symbol,
                 "instrument_type": "stock", "status": "active"}
                for iid, (exchange, symbol, *_rest) in PAR_LISTING.items()
            ],
        )  # fmt: skip
        bars = []
        for t, day in enumerate(DAYS):
            for iid, (_e, _s, before, after, _r, _p) in PAR_LISTING.items():
                if STOP[0] <= t < STOP[1]:
                    continue
                price = before if t < STOP[0] else after
                bars.append(
                    {"instrument_id": iid, "trading_date": day, "open": price,
                     "high": price, "low": price, "close": price, "adj_close": price,
                     "volume": 1_000_000 + iid, "source": "test", "is_suspended": False}
                )  # fmt: skip
        db.execute(insert(MarketBar), bars)
        for iid, (exchange, _s, _b, _a, reason, prices) in PAR_LISTING.items():
            details = json.dumps(
                dict(zip(PAR_FIELDS[exchange], prices)), ensure_ascii=False
            )
            db.execute(
                text(
                    "insert into trading_halts (id, instrument_id, exchange, "
                    "halt_start, resume_date, reason, reason_detail, source, "
                    "endpoint, data_as_of, collected_at, raw_payload_id, "
                    "details_json) values (:id, :iid, :exchange, :start, :resume, "
                    ":reason, '變更面額', 'test', 'test', 'x', "
                    "'2026-12-07 00:00:00', 1, :details)"
                ),
                {"id": 100 + iid, "iid": iid, "exchange": exchange,
                 "start": start.isoformat(), "resume": resume.isoformat(),
                 "reason": reason, "details": details},
            )  # fmt: skip
        db.commit()
    engine.dispose()
    return path


def test_a_par_value_change_is_put_on_the_official_reference(market, tmp_path):
    """3093 and 8937: the factor is the official reference ÷ the close
    before, rounded to 0.01 by the exchange (27.38 ÷ 109.50 = 0.250046,
    36.38 ÷ 145.50 = 0.250034), not 1 ÷ the exchange ratio 4; 8070 is a
    TWSE row with TWTAUU's names (19.00 ÷ 190.00)."""

    loaded = market(build_par(tmp_path / "par.db"), capital_reduction=True)
    series = loaded.panel.series
    last = DAYS[STOP[0] - 1]
    assert round(scales(series[11])[last], 6) == 0.250046
    assert scales(series[11])[last] == pytest.approx(27.38 / 109.50, abs=1e-15)
    assert round(scales(series[12])[last], 6) == 0.250034
    assert scales(series[13])[last] == pytest.approx(0.1)
    assert series[11].close[series[11].position[last]] == pytest.approx(27.38)
    assert scales(series[11])[DAYS[STOP[1]]] == 1.0
    by_id = {row.halt_id: row for row in loaded.reductions}
    assert {111, 112, 113} <= set(by_id)
    assert by_id[111].factor == pytest.approx(27.38 / 109.50)


def test_a_reason_not_in_the_list_is_not_read(market, tmp_path):
    path = build_par(tmp_path / "par.db")
    loaded = market(path, capital_reduction=True)
    assert pr.REDUCTION_REASONS == ("capital_reduction", "par_value_change")
    assert 114 not in {row.halt_id for row in loaded.reductions}
    assert set(scales(loaded.panel.series[14]).values()) == {1.0}
    con = lib.connect_read_only(path)
    try:
        read = {row.halt_id for row in pr.load_reductions(con)}
    finally:
        con.close()
    assert read == set(range(1, 9)) | {111, 112, 113}


def test_the_par_value_reference_names_of_details_json():
    tpex = json.dumps({"最後交易日之收盤價格": "109.50", "恢復買賣開始參考價": "27.38"})
    twse = json.dumps({"停止買賣前收盤價格": "190.00", "恢復買賣參考價": "19.00"})
    assert pr.reduction_prices(tpex) == (109.5, 27.38)
    assert pr.reduction_prices(twse) == (190.0, 19.0)


# #1346 AC-2 (7477472555, 逐筆): the factor 參考價 ÷ 收盤 of the 24 stops,
# by (exchange, code, 恢復日).
FACTORS_1346 = {
    ("TPEx", "6548", date(2019, 9, 9)): 0.100000,
    ("TWSE", "8070", date(2020, 8, 17)): 0.100000,
    ("TWSE", "6531", date(2021, 10, 18)): 0.500000,
    ("TWSE", "6415", date(2022, 7, 13)): 0.250000,
    ("TPEx", "6613", date(2022, 8, 29)): 0.500000,
    ("TPEx", "6548", date(2022, 9, 5)): 0.400000,
    ("TPEx", "5536", date(2022, 9, 19)): 0.500000,
    ("TPEx", "3093", date(2022, 12, 12)): 0.250046,
    ("TPEx", "6763", date(2024, 9, 9)): 0.100000,
    ("TPEx", "8932", date(2024, 9, 9)): 0.500000,
    ("TWSE", "8476", date(2024, 11, 11)): 0.500000,
    ("TPEx", "5278", date(2024, 12, 9)): 0.100000,
    ("TPEx", "5314", date(2025, 3, 31)): 0.050000,
    ("TWSE", "4763", date(2025, 6, 30)): 0.100000,
    ("TWSE", "6919", date(2025, 7, 21)): 0.100000,
    ("TWSE", "2327", date(2025, 8, 25)): 0.250000,
    ("TWSE", "8422", date(2025, 11, 17)): 0.100000,
    ("TWSE", "7780", date(2026, 1, 19)): 0.100000,
    ("TPEx", "8932", date(2026, 3, 9)): 0.500000,
    ("TPEx", "8937", date(2026, 4, 13)): 0.250034,
    ("TPEx", "3086", date(2026, 4, 20)): 0.100000,
    ("TPEx", "5904", date(2026, 8, 10)): 0.100000,
    ("TPEx", "4747", date(2026, 8, 31)): 0.500000,
    ("TWSE", "6949", date(2026, 9, 7)): 0.050000,
}


def test_the_parsed_official_answers_give_the_24_factors_of_1346():
    """The parsers' ``details`` as stored read back as #1346's factors: the
    two official answers → ``details_json`` → ``load_reductions`` → the
    official reference ÷ the close before the stop (#1349 AC-3)."""

    fixtures = Path(__file__).resolve().parent / "fixtures" / "par_value_halts"

    def official(name):
        return json.loads((fixtures / name).read_text(encoding="utf-8"))

    first, last = date(2019, 1, 1), date(2026, 12, 31)
    twse, _, _ = sources.parse_twse_par_value_payload(
        official("twse_TWTB8U_2019_2026.json"), start=first, end=last
    )
    tpex, _, _ = sources.parse_tpex_par_value_payload(
        official("tpex_pvChgRslt_all.json"), start=first, end=last
    )
    records = twse + tpex
    con = sqlite3.connect(":memory:")
    con.execute(
        "create table trading_halts (id integer primary key, instrument_id integer, "
        "exchange text, halt_start text, resume_date text, reason text, "
        "reason_detail text, details_json text)"
    )
    for n, record in enumerate(records, start=1):
        con.execute(
            "insert into trading_halts values (?, ?, ?, ?, ?, ?, ?, ?)",
            (n, n, record.exchange, record.halt_start.isoformat(),
             record.resume_date.isoformat(), record.reason, record.reason_detail,
             json.dumps(record.details)),
        )  # fmt: skip
    symbols = {n: (r.exchange, r.symbol) for n, r in enumerate(records, start=1)}

    found = {
        (*symbols[row.halt_id], row.resume): round(row.factor, 6)
        for row in pr.load_reductions(con)
    }

    assert found == FACTORS_1346
    assert found[("TPEx", "3093", date(2022, 12, 12))] == 0.250046
    assert found[("TPEx", "8937", date(2026, 4, 13))] == 0.250034


def test_the_product_reduction_rows_are_not_read(market, copy_db, tmp_path):
    """#1347: a copy of the production DB also has the product's
    ``capital_reduction`` rows (``worker.reduction_factors``).  The research
    tools leave them out (``research_report.PRODUCT_REDUCTION_ACTION``): off
    (the frozen tools and the forward checks) and on (round 37 on, which takes
    the stops from trading_halts) give the panel without them, bit for bit."""

    from worker.reduction_factors import sync_reduction_factors

    product = build(tmp_path / "product.db")
    engine = create_engine(f"sqlite:///{product}")
    with Session(engine) as db:
        result = sync_reduction_factors(db, as_of=DAYS[-1])
        db.commit()
        written = db.scalar(
            text(
                "select count(*) from corporate_actions "
                "where action_type = 'capital_reduction'"
            )
        )
    engine.dispose()
    assert result["status"] == "success" and written == result["inserted"] > 0
    for options in ({}, {"capital_reduction": True}):
        plain, twin = market(**options), market(product, **options)
        assert plain.panel.sessions == twin.panel.sessions
        assert plain.raw == twin.raw
        for iid, item in plain.panel.series.items():
            other = twin.panel.series[iid]
            for name in ("open", "high", "low", "close", "volume", "scale"):
                assert getattr(item, name).tobytes() == getattr(other, name).tobytes()


def test_the_product_par_value_rows_are_not_read(market, tmp_path):
    """#1357: the product now also writes ``par_value_change`` rows
    (``worker.reduction_factors``).  The research tools leave them out too
    (``research_report.PRODUCT_FACTOR_ACTIONS``): off and on, the panel of a
    copy with them is the one without them, bit for bit (on, round 37 takes
    the stops from trading_halts, so reading both would apply them twice)."""

    from worker.reduction_factors import sync_reduction_factors

    plain_db = build_par(tmp_path / "plain.db")
    product = build_par(tmp_path / "product.db")
    engine = create_engine(f"sqlite:///{product}")
    with Session(engine) as db:
        result = sync_reduction_factors(db, as_of=DAYS[-1])
        db.commit()
        written = dict(
            db.execute(
                text(
                    "select action_type, count(*) from corporate_actions "
                    "where source = 'derived:trading_halts' group by action_type"
                )
            ).all()
        )
    engine.dispose()
    assert result["status"] == "success"
    # 3093, 8937, 8070 (the merger row is not read) and build's reductions.
    assert written["par_value_change"] == 3
    assert written["capital_reduction"] > 0
    for options in ({}, {"capital_reduction": True}):
        plain, twin = market(plain_db, **options), market(product, **options)
        assert plain.panel.sessions == twin.panel.sessions
        assert plain.raw == twin.raw
        for iid, item in plain.panel.series.items():
            other = twin.panel.series[iid]
            for name in ("open", "high", "low", "close", "volume", "scale"):
                assert getattr(item, name).tobytes() == getattr(other, name).tobytes()
