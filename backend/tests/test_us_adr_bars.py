"""The Taiwan stocks' ADR bars from FinMind (#1792): what is asked, stored, corrected
and first seen, the us job's part and the command.

Fixtures only: FinMind answers are small dicts, the database is in memory and sockets
are forbidden.
"""

from __future__ import annotations

import socket
from argparse import Namespace
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import db as app_db
from app.db import Base, enable_sqlite_foreign_keys
from app.models import IngestionRun, Instrument, MarketBar, RawPayload, UsAdrDaily
from worker import sources
from worker import us_adr_bars as adr
from worker import us_index_bars as us

SYMBOLS = ["TSM", "UMC", "ASX", "CHT", "IMOS"]
# Taipei Wednesday 2026-12-23 waits for the US session of Tuesday 12-22.
SESSION = date(2026, 12, 23)
EXPECTED = date(2026, 12, 22)
MORNING = datetime(2026, 12, 22, 23, 31)  # 07:31 Taipei, UTC-naive


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in ADR tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")


@pytest.fixture
def engine():
    made = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    enable_sqlite_foreign_keys(made)
    Base.metadata.create_all(made)
    yield made
    made.dispose()


@pytest.fixture
def db(engine):
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        yield session


@pytest.fixture
def clock(monkeypatch):
    """The capture time and the runs' clock, set by the test (UTC-naive)."""

    moment = Namespace(now=MORNING)
    monkeypatch.setattr(sources, "utcnow", lambda: moment.now)
    monkeypatch.setattr(adr, "utcnow", lambda: moment.now)
    return moment


def row(symbol: str, day: date, close: float = 100.0, **change) -> dict:
    return {
        "date": day.isoformat(),
        "stock_id": symbol,
        "Open": close - 1,
        "High": close + 2,
        "Low": close - 3,
        "Close": close,
        "Adj_Close": close,
        "Volume": 1_234_567,
        **change,
    }


def answer(rows: list[dict]) -> dict:
    return {"msg": "success", "status": 200, "data": rows}


def days_to(last: date, count: int = 25) -> list[date]:
    out, day = [], last
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day)
        day -= timedelta(days=1)
    return out[::-1]


class FinMind:
    """Each ADR answers the weekdays to LATEST (or its own in LATEST_OF) inside the
    request; OVERRIDES maps an ADR to an answer, an exception or a callable."""

    def __init__(self, latest=EXPECTED, latest_of=None, overrides=None):
        self.latest = latest
        self.latest_of = latest_of or {}
        self.overrides = overrides or {}
        self.asked: list[str] = []
        self.windows: set[tuple[str, str]] = set()

    def __call__(self, url):
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["dataset"] == "USStockPrice"
        symbol = query["data_id"]
        self.asked.append(symbol)
        self.windows.add((query["start_date"], query["end_date"]))
        override = self.overrides.get(symbol)
        if isinstance(override, Exception):
            raise override
        if override is not None:
            return override
        start = date.fromisoformat(query["start_date"])
        last = self.latest_of.get(symbol, self.latest)
        return answer([row(symbol, day) for day in days_to(last) if day >= start])


def collect(db, fetch, session=SESSION, **kwargs):
    return adr.collect_us_adrs(db, session=session, fetch=fetch, **kwargs)


def stored(db, symbol, day=EXPECTED):
    db.expire_all()
    return db.scalar(
        select(UsAdrDaily).where(
            UsAdrDaily.symbol == symbol, UsAdrDaily.trading_date == day
        )
    )


def statuses(result):
    return {symbol: entry["status"] for symbol, entry in result["adrs"].items()}


# --- what arrives --------------------------------------------------------------------


def test_all_five_are_stored_with_their_source_raw_and_first_sight(db, clock):
    fetch = FinMind()
    result = collect(db, fetch)
    assert (result["status"], result["requests"]) == ("success", 5)
    assert fetch.asked == SYMBOLS
    assert fetch.windows == {("2026-11-23", "2026-12-22")}
    for symbol in SYMBOLS:
        bar = stored(db, symbol)
        assert (bar.open, bar.high, bar.low, bar.close, bar.adj_close) == (
            99.0,
            102.0,
            97.0,
            100.0,
            100.0,
        )
        assert (bar.volume, bar.currency, bar.source) == (1_234_567, "USD", "finmind")
        assert bar.first_seen_at == bar.collected_at == MORNING
        raw = db.get(RawPayload, bar.raw_payload_id)
        assert raw.source == "finmind" and f"data_id={symbol}" in raw.endpoint
    # Nothing a page, a strategy or the pre-market reading looks at.
    assert db.scalars(select(Instrument)).all() == []
    assert db.scalars(select(MarketBar)).all() == []
    run = db.scalar(select(IngestionRun))
    assert (run.run_type, run.source, run.run_date) == (
        "us_adr_collect",
        "finmind",
        SESSION,
    )
    assert run.metadata_json["adrs"]["TSM"]["expected"] == EXPECTED.isoformat()


def test_the_later_round_asks_only_what_is_missing_and_keeps_the_first_sight(db, clock):
    """12-23: TSM and UMC at 07:31, the others at 08:11."""

    late = {symbol: date(2026, 12, 21) for symbol in ("ASX", "CHT", "IMOS")}
    first = collect(db, FinMind(latest_of=late))
    assert first["status"] == "partial"
    assert statuses(first) == {
        "TSM": "complete",
        "UMC": "complete",
        "ASX": "not_there",
        "CHT": "not_there",
        "IMOS": "not_there",
    }
    assert stored(db, "ASX") is None
    clock.now = MORNING + timedelta(minutes=40)
    fetch = FinMind()
    second = collect(db, fetch)
    assert second["status"] == "success" and fetch.asked == ["ASX", "CHT", "IMOS"]
    assert statuses(second)["TSM"] == "already_complete"
    assert stored(db, "TSM").first_seen_at == MORNING
    assert stored(db, "ASX").first_seen_at == clock.now
    # A row of the first round is not first seen again.
    assert stored(db, "ASX", date(2026, 12, 21)).first_seen_at == MORNING


def test_a_complete_morning_is_not_asked_again(db, clock):
    collect(db, FinMind())
    fetch = FinMind()
    result = collect(db, fetch)
    assert (result["status"], result["requests"], fetch.asked) == (
        "already_complete",
        0,
        [],
    )
    assert collect(db, FinMind(), force=True)["requests"] == 5


@pytest.mark.parametrize("why", ["none arrived", "a US holiday"])
def test_nothing_new_is_partial_and_no_row_is_made_up(db, clock, why):
    """The two look the same that morning: no row of the expected session."""

    result = collect(db, FinMind(latest=date(2026, 12, 21)))
    assert result["status"] == "partial"
    assert set(statuses(result).values()) == {"not_there"}
    assert all(stored(db, symbol) is None for symbol in SYMBOLS)


def test_monday_waits_for_friday(db, clock):
    friday = date(2026, 12, 18)
    result = collect(db, FinMind(latest=friday), session=date(2026, 12, 21))
    assert result["status"] == "success" and result["expected"] == friday.isoformat()


# --- corrections -----------------------------------------------------------------------


def test_a_correction_moves_the_values_and_never_the_first_sight(db, clock):
    collect(db, FinMind())
    clock.now = MORNING + timedelta(days=1)
    rows = [row("TSM", day) for day in days_to(date(2026, 12, 23), 5)]
    rows[-2].update(Close=101.0, Adj_Close=99.5, Volume=2_000_000)
    result = collect(
        db,
        FinMind(latest=date(2026, 12, 23), overrides={"TSM": answer(rows)}),
        session=date(2026, 12, 24),
    )
    entry = result["adrs"]["TSM"]
    assert entry["counts"] == {"inserted": 1, "revised": 1, "unchanged": 3}
    (revision,) = entry["revisions"]
    assert (revision["old"]["close"], revision["new"]["close"]) == (100.0, 101.0)
    bar = stored(db, "TSM")
    assert (bar.close, bar.adj_close, bar.volume) == (101.0, 99.5, 2_000_000)
    assert (bar.first_seen_at, bar.collected_at) == (MORNING, clock.now)
    # A row the answer repeats keeps its capture.
    assert stored(db, "TSM", date(2026, 12, 21)).collected_at == MORNING


def test_an_answer_older_than_the_stored_rows_changes_nothing(db, clock):
    collect(db, FinMind())
    clock.now = MORNING - timedelta(minutes=5)
    rows = [row("TSM", day, 50.0) for day in days_to(EXPECTED, 5)]
    result = collect(db, FinMind(overrides={"TSM": answer(rows)}), force=True)
    assert result["adrs"]["TSM"]["skipped"] == "older_capture"
    assert stored(db, "TSM").close == 100.0


def test_a_correction_and_a_new_row_are_written_together_or_not_at_all(
    db, clock, monkeypatch
):
    collect(db, FinMind())
    clock.now = MORNING + timedelta(days=1)
    real = adr.store_bars

    def broken(session, item, *args):
        out = real(session, item, *args)
        if item.symbol == "TSM":
            raise RuntimeError("disk full")
        return out

    monkeypatch.setattr(adr, "store_bars", broken)
    latest = date(2026, 12, 23)
    rows = [row("TSM", day, 90.0) for day in days_to(latest, 5)]
    result = collect(
        db,
        FinMind(latest=latest, overrides={"TSM": answer(rows)}),
        session=date(2026, 12, 24),
    )
    assert result["status"] == "partial"
    assert statuses(result)["TSM"] == "failed"
    assert stored(db, "TSM").close == 100.0 and stored(db, "TSM", latest) is None
    assert stored(db, "UMC", latest) is not None


# --- what is refused --------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload, message",
    [
        (answer([row("AAPL", EXPECTED)]), "a row of 'AAPL'"),
        (answer([row("TSM", SESSION)]), "outside"),
        (answer([row("TSM", EXPECTED, date="2026-02-30")]), "invalid date"),
        (answer([row("TSM", EXPECTED, Close=0)]), "unreadable price"),
        (answer([row("TSM", EXPECTED, Adj_Close=None)]), "unreadable Adj_Close"),
        (answer([]), "no row"),
        ("<html>blocked</html>", "not a JSON object"),
    ],
)
def test_a_wrong_answer_is_kept_as_raw_and_writes_no_bar(db, clock, payload, message):
    result = collect(db, FinMind(overrides={"TSM": payload}))
    assert result["status"] == "partial"
    entry = result["adrs"]["TSM"]
    assert entry["status"] == "failed" and message in entry["error"]
    assert stored(db, "TSM") is None and stored(db, "UMC") is not None
    assert db.get(RawPayload, entry["raw_payload_id"]) is not None


@pytest.mark.parametrize(
    "refusal",
    [
        us.FinMindRefused("FinMind answered 402"),
        {"status": 402, "msg": "Requests reach the upper limit", "data": []},
    ],
)
def test_a_402_stops_the_run(db, clock, refusal):
    fetch = FinMind(overrides={"UMC": refusal})
    result = collect(db, fetch)
    assert fetch.asked == ["TSM", "UMC"] and result["requests"] == 2
    assert result["status"] == "partial" and statuses(result)["TSM"] == "complete"
    assert "not asked" in result["adrs"]["IMOS"]["error"]


def test_every_adr_failing_is_a_failed_run(db, clock):
    broken = {symbol: RuntimeError("timeout") for symbol in SYMBOLS}
    assert collect(db, FinMind(overrides=broken))["status"] == "failed"
    assert "timeout" in db.scalar(select(IngestionRun.error))


def test_a_job_stopped_at_its_limit_keeps_the_adrs_it_has(engine, db, clock):
    """Each ADR is committed before the next is asked (#1804 review)."""

    def fetch(url):
        if "data_id=ASX" in url:
            raise KeyboardInterrupt
        return finmind(url)

    finmind = FinMind()
    with pytest.raises(KeyboardInterrupt):
        collect(db, fetch)
    db.close()
    with Session(engine) as other:
        kept = set(other.scalars(select(UsAdrDaily.symbol)))
    assert finmind.asked == ["TSM", "UMC"] and kept == {"TSM", "UMC"}


# --- one row that cannot be right (#1888) ------------------------------------------------


def spoiled(symbol, day, last=EXPECTED, count=22, **change):
    """An answer to LAST whose row of DAY has an open above its high."""

    rows = [row(symbol, item) for item in days_to(last, count)]
    for item in rows:
        if item["date"] == day.isoformat():
            item.update(change or {"Open": 102.04})
    return answer(rows)


@pytest.mark.parametrize(
    "position, status",
    [(0, "complete"), (10, "complete"), (-1, "row_rejected")],
)
def test_one_bad_row_leaves_out_its_day_only(db, clock, position, status):
    days = days_to(EXPECTED, 22)
    day = days[position]
    result = collect(db, FinMind(overrides={"CHT": spoiled("CHT", day)}))
    entry = result["adrs"]["CHT"]
    assert entry["status"] == status
    assert result["status"] == ("success" if status == "complete" else "partial")
    kept = db.scalars(
        select(UsAdrDaily.trading_date)
        .where(UsAdrDaily.symbol == "CHT")
        .order_by(UsAdrDaily.trading_date)
    ).all()
    assert kept == [item for item in days if item != day]
    assert entry["rejected_rows"] == [
        {
            "trading_date": day.isoformat(),
            "reason": "high_low_outside",
            "open": 102.04,
            "high": 102.0,
            "low": 97.0,
            "close": 100.0,
            "stored": False,
        }
    ]
    assert entry["last_row_date"] == EXPECTED.isoformat()
    run = db.get(IngestionRun, result["run_id"])
    assert run.metadata_json["adrs"]["CHT"]["rejected_rows"] == entry["rejected_rows"]
    (warning,) = run.metadata_json["warnings"]
    assert "CHT" in warning and f"{day.isoformat()} high_low_outside" in warning
    assert "rejected_rows" not in run.metadata_json["adrs"]["TSM"]


def test_a_run_without_a_bad_row_records_nothing_new(db, clock):
    result = collect(db, FinMind())
    assert "warnings" not in result
    for entry in result["adrs"].values():
        assert not {"rejected_rows", "last_row_date"} & set(entry)


def test_an_unreadable_adjusted_close_leaves_out_its_day_only(db, clock):
    day = days_to(EXPECTED, 3)[0]
    payload = spoiled("TSM", day, Adj_Close=None)
    result = collect(db, FinMind(overrides={"TSM": payload}))
    (left_out,) = result["adrs"]["TSM"]["rejected_rows"]
    assert (left_out["reason"], left_out["adj_close"]) == ("unreadable_adj_close", None)
    assert stored(db, "TSM", day) is None and stored(db, "TSM") is not None


def test_a_row_left_out_is_asked_again_and_filled_in_once_corrected(db, clock):
    collect(db, FinMind(overrides={"CHT": spoiled("CHT", EXPECTED)}))
    clock.now = MORNING + timedelta(hours=1)
    fetch = FinMind()
    result = collect(db, fetch)
    assert fetch.asked == ["CHT"] and result["status"] == "success"
    assert stored(db, "CHT").first_seen_at == clock.now


def test_the_days_after_a_bad_row_still_come_in(db, clock):
    collect(db, FinMind(overrides={"CHT": spoiled("CHT", EXPECTED)}))
    clock.now = MORNING + timedelta(days=1)
    after = date(2026, 12, 23)
    result = collect(
        db,
        FinMind(latest=after, overrides={"CHT": spoiled("CHT", EXPECTED, after)}),
        session=date(2026, 12, 24),
    )
    assert result["status"] == "success"
    assert stored(db, "CHT", after) is not None and stored(db, "CHT") is None


def test_a_bad_row_never_replaces_a_stored_value(db, clock):
    collect(db, FinMind())
    clock.now = MORNING + timedelta(hours=1)
    payload = spoiled("CHT", EXPECTED, Close=1.0)
    result = collect(db, FinMind(overrides={"CHT": payload}), force=True)
    entry = result["adrs"]["CHT"]
    assert entry["status"] == "complete" and entry["rejected_rows"][0]["stored"]
    assert "stored value kept" in result["warnings"][0]
    bar = stored(db, "CHT")
    assert (bar.close, bar.collected_at) == (100.0, MORNING)


# --- the 08:11 job -----------------------------------------------------------------------


def _taipei(hour, minute, second=0, day=SESSION):
    return datetime(day.year, day.month, day.day, hour, minute, second) - timedelta(
        hours=8
    )


@pytest.mark.parametrize(
    "now, late",
    [
        (_taipei(8, 13, 59), False),
        (_taipei(8, 14), True),
        (_taipei(9, 0), True),
        # Another day than the real one (--now, --date): no such time.
        (_taipei(9, 0, day=date(2026, 12, 24)), False),
    ],
)
def test_no_request_starts_from_0814_on(clock, now, late):
    clock.now = now
    assert adr._is_late(SESSION) is late


def test_a_run_that_gets_late_asks_no_more_and_keeps_what_it_has(db, clock):
    answers = iter([False, False, False, True])
    fetch = FinMind()
    result = collect(db, fetch, late=lambda: next(answers))
    assert fetch.asked == ["TSM", "UMC"] and result["status"] == "partial"
    assert stored(db, "UMC") is not None
    assert result["adrs"]["ASX"]["error"] == "not asked: past 08:14"


def test_a_run_that_starts_late_or_is_skipped_asks_nothing(db, clock):
    fetch = FinMind()
    late = collect(db, fetch, late=lambda: True)
    skipped = collect(db, fetch, skip_reason="low_memory")
    assert [r["skip_reason"] for r in (late, skipped)] == ["too_late", "low_memory"]
    assert {r["status"] for r in (late, skipped)} == {"skipped"} and not fetch.asked


# --- the us job and the command ----------------------------------------------------------


@pytest.fixture
def sessions(engine, monkeypatch):
    made = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(app_db, "SessionLocal", made)
    return made


def _us_job(monkeypatch, indexes, **adrs):
    calls = []

    def collect_adrs(db, **kwargs):
        calls.append(kwargs)
        if "error" in adrs:
            raise adrs["error"]
        return {"status": "partial"}

    monkeypatch.setattr(us, "collect_us_indexes", lambda db, **kwargs: dict(indexes))
    monkeypatch.setattr(adr, "collect_us_adrs", collect_adrs)
    return us.run_us_collect(session=SESSION, trigger="scheduler"), calls


@pytest.mark.parametrize("status", ["success", "already_complete", "partial"])
def test_the_us_job_reads_the_adrs_after_the_indexes(sessions, monkeypatch, status):
    result, calls = _us_job(monkeypatch, {"status": status, "series": {}})
    assert result["status"] == status and result["adr"] == {"status": "partial"}
    assert calls == [{"session": SESSION, "trigger": "scheduler"}]


def test_an_adr_error_does_not_reach_the_us_job(sessions, monkeypatch):
    result, _ = _us_job(monkeypatch, {"status": "success"}, error=RuntimeError("no db"))
    assert result["status"] == "success"
    assert result["adr"] == {"status": "failed", "error": "RuntimeError: no db"}


@pytest.mark.parametrize(
    "indexes, reason",
    [
        ({"status": "skipped"}, "indexes_skipped"),
        (
            {
                "status": "failed",
                "series": {"SPX": {"error": "FinMindRefused: FinMind answered 402"}},
            },
            "finmind_refused",
        ),
    ],
)
def test_the_us_job_asks_no_adr_after_a_skip_or_a_refusal(
    sessions, monkeypatch, indexes, reason
):
    result, calls = _us_job(monkeypatch, indexes)
    assert calls == [] and result["adr"]["skip_reason"] == reason


def test_adr_collect_runs_without_maintenance_mode():
    from worker.cli import maintenance_guarded

    args = Namespace(command="index-bars", index_bars_command="adr-collect")
    assert maintenance_guarded(args) is None


def test_the_five_adrs_and_their_stocks():
    assert {item.symbol: item.tw_symbol for item in adr.ADRS} == {
        "TSM": "2330",
        "UMC": "2303",
        "ASX": "3711",
        "CHT": "2412",
        "IMOS": "8150",
    }
    assert {item.tw_exchange for item in adr.ADRS} == {"TWSE"}


# --- the migration ------------------------------------------------------------------

REVISION = "0087_us_adr_daily"


def _objects(engine) -> dict[tuple[str, str], str | None]:
    with engine.connect() as connection:
        return {
            (kind, name): sql
            for kind, name, sql in connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_schema"
                " WHERE tbl_name != 'alembic_version'"
            )
        }


def test_the_migration_adds_one_table_like_the_model_and_goes_down_again(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    migrated = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    models = create_engine("sqlite://", poolclass=StaticPool)
    enable_sqlite_foreign_keys(migrated)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(migrations.ALEMBIC_CONFIG_PATH.parent / "alembic")
    )
    config.attributes["connection"] = migrated
    table = UsAdrDaily.__tablename__
    try:
        # 0001 makes every model's table: go down first, so 0087 makes this one.
        command.upgrade(config, REVISION)
        command.downgrade(config, previous)
        before = _objects(migrated)
        assert table not in {name for _, name in before}
        command.upgrade(config, REVISION)
        after = _objects(migrated)
        assert {k: v for k, v in after.items() if k in before} == before
        added = {name for _, name in set(after) - set(before)}
        assert {n for n in added if not n.startswith("sqlite_")} == {table}
        Base.metadata.create_all(models, tables=[UsAdrDaily.__table__])
        left, right = inspect(migrated), inspect(models)
        for read in ("get_columns", "get_indexes", "get_unique_constraints"):
            assert repr(getattr(left, read)(table)) == repr(
                getattr(right, read)(table)
            ), read
        assert [k["referred_table"] for k in left.get_foreign_keys(table)] == [
            "raw_payloads"
        ]
        command.downgrade(config, previous)
        assert _objects(migrated) == before
    finally:
        migrated.dispose()
        models.dispose()


# --- which days are left out, for the reader (#1888) --------------------------------


def test_the_newest_answer_by_the_cutoff_says_which_days_are_left_out(db, clock):
    chunghwa = next(item for item in adr.ADRS if item.symbol == "CHT")

    def left_out(cutoff):
        return adr.rejected_days(db, chunghwa, cutoff, date(2026, 12, 1), EXPECTED)

    collect(db, FinMind(overrides={"CHT": spoiled("CHT", EXPECTED)}))
    assert left_out(MORNING - timedelta(minutes=1)) == set()
    assert left_out(MORNING) == {EXPECTED}
    # A failed attempt says nothing; the corrected answer does, from its capture on.
    clock.now = MORNING + timedelta(minutes=30)
    collect(db, FinMind(overrides={"CHT": RuntimeError("503")}))
    assert left_out(clock.now) == {EXPECTED}
    clock.now = MORNING + timedelta(hours=1)
    collect(db, FinMind())
    assert left_out(clock.now) == set()
    assert left_out(MORNING) == {EXPECTED}
