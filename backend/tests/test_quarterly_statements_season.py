"""The quarterly statements job: cash flows and late filers (Issue #1643, B).

The answers are the new MOPS site's of 2026-12-18 (``fixtures/quarterly_statements/
mops``): 1240's three pages of 2026Q3 stand for every company asked here, and
2330's 2026Q4 balance sheet (``406`` 查無相符資料) for a quarter not filed yet.
"""

from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import IngestionRun, Instrument, QuarterlyStatement, RawPayload
from worker import quarterly_statements_season as season
from worker import sources
from worker.quarterly_fundamentals import Quarter
from worker.quarterly_statements_pages import read_page

FIXTURES = (
    Path(__file__).resolve().parent / "fixtures" / "quarterly_statements" / "mops"
)
Q3 = Quarter(2026, 3)
DAY = date(2026, 12, 1)
PAGE_FILES = {"balance": "sb03", "income": "sb04", "cash_flow": "sb05"}


def load(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


NO_DATA = load("sb03-2330-115q4")


class Clock:
    """Taipei wall clock and monotonic clock that only sleeping moves."""

    def __init__(self, start: datetime) -> None:
        self.at = start
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.at

    def monotonic(self) -> float:
        return (self.at - datetime(2026, 1, 1, tzinfo=season.TAIPEI)).total_seconds()

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.at += timedelta(seconds=seconds)


class Site:
    """The pages, 1240's answer as every company's; ``silent`` ones answer 406."""

    def __init__(self, clock: Clock, silent=(), failing=(), unreadable=()) -> None:
        self.clock = clock
        self.silent = set(silent)
        self.failing = set(failing)
        self.unreadable = set(unreadable)
        self.asked: list[tuple[str, str, datetime]] = []

    def __call__(self, page: str, symbol: str, quarter: Quarter):
        self.asked.append((page, symbol, self.clock.now()))
        if symbol in self.failing:
            raise sources.OfficialDataError("HTTP 500")
        if symbol in self.silent:
            return copy.deepcopy(NO_DATA)
        payload = copy.deepcopy(load(f"{PAGE_FILES[page]}-1240-115q3"))
        if symbol in self.unreadable:
            # Another quarter's answer: read_page refuses it every day.
            payload["result"]["year"] = "114"
        return payload


@pytest.fixture(autouse=True)
def raw_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    with sessionmaker(
        bind=engine, autoflush=False, expire_on_commit=False
    )() as session:
        yield session
    engine.dispose()


def seed(db, total: int, with_rows: int, *, cash_flow=()) -> list[str]:
    """TOTAL companies, the first WITH_ROWS having A's 2026Q3 row; their symbols."""

    symbols = [str(1100 + index) for index in range(total)]
    raw = RawPayload(source="twse", endpoint="t187ap07_L_ci", data_as_of="2026-09-30")
    db.add(raw)
    db.flush()
    for index, symbol in enumerate(symbols):
        item = Instrument(
            market="TW",
            exchange="TWSE" if index % 2 else "TPEx",
            symbol=symbol,
            name=symbol,
            instrument_type="stock",
            status="active",
        )
        db.add(item)
        db.flush()
        if index < with_rows:
            db.add(
                QuarterlyStatement(
                    instrument_id=item.id,
                    period_end=Q3.period_end,
                    fiscal_period="Q3",
                    announcement_date=date(2026, 11, 12),
                    total_assets=1.0,
                    equity_total=1.0,
                    net_income_ytd=1.0,
                    source="twse_t187ap06_07",
                    raw_payload_id=raw.id,
                    data_as_of=Q3.period_end,
                    collected_at=datetime(2026, 11, 12, 1, 0),
                    cfo_ytd=5.0 if symbol in cash_flow else None,
                    data_json={
                        "source": "twse_t187ap06_07",
                        "kept": "yes",
                        **(
                            {"cash_flow": {"source": "x"}}
                            if symbol in cash_flow
                            else {}
                        ),
                    },
                )
            )
    # Neither an ETF nor a delisted company is asked.
    db.add_all(
        [
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="0050",
                name="ETF",
                instrument_type="etf",
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TPEx",
                symbol="9999",
                name="gone",
                instrument_type="stock",
                status="delisted",
            ),
        ]
    )
    db.commit()
    return symbols


def run(db, site: Site, clock: Clock, today: date = DAY, **options):
    return season.run_season(
        db,
        today,
        fetch=site,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        **options,
    )


def rows(db) -> dict[str, QuarterlyStatement]:
    db.expire_all()
    return {
        symbol: row
        for symbol, row in db.execute(
            select(Instrument.symbol, QuarterlyStatement).join(
                Instrument, Instrument.id == QuarterlyStatement.instrument_id
            )
        )
    }


def morning() -> Clock:
    return Clock(datetime(2026, 12, 1, 9, 10, tzinfo=season.TAIPEI))


# Which quarter and when -----------------------------------------------------------------


@pytest.mark.parametrize(
    "today, expected",
    [
        (date(2026, 6, 1), (Quarter(2026, 1), date(2026, 6, 1))),
        (date(2026, 9, 30), (Quarter(2026, 2), date(2026, 9, 1))),
        (date(2026, 12, 1), (Quarter(2026, 3), date(2026, 12, 1))),
        (date(2026, 12, 30), (Quarter(2026, 3), date(2026, 12, 1))),
        (date(2027, 4, 1), (Quarter(2026, 4), date(2027, 4, 1))),
        (date(2026, 4, 30), (Quarter(2025, 4), date(2026, 4, 1))),
        (date(2026, 5, 1), None),
        (date(2026, 12, 31), None),
        (date(2026, 11, 30), None),
    ],
)
def test_the_window_opens_the_day_after_the_last_deadline(today, expected):
    assert season.season_of(today) == expected


def test_outside_the_window_nothing_is_asked(db):
    seed(db, 3, 3)
    clock = morning()
    site = Site(clock)
    result = run(db, site, clock, today=date(2026, 11, 30))
    assert result["status"] == "skipped" and result["reason"] == "outside_window"
    assert site.asked == []
    assert db.scalar(select(func.count()).select_from(IngestionRun)) == 0


@pytest.mark.parametrize(
    "clock_time, until",
    [
        ((20, 30), (23, 30)),
        ((23, 29), (23, 30)),
        ((8, 0), (9, 0)),
        ((8, 59), (9, 0)),
        ((10, 0), (10, 10)),
        ((12, 9), (12, 10)),
        ((11, 58), (12, 10)),
        ((23, 30), None),
        ((9, 0), None),
        ((9, 10), None),
        ((11, 57), None),
        ((13, 58), (14, 10)),
        ((13, 5), None),
    ],
)
def test_the_quiet_windows(clock_time, until):
    moment = datetime(2026, 12, 1, *clock_time, tzinfo=season.TAIPEI)
    end = season.quiet_until(moment)
    assert (None if end is None else (end.hour, end.minute)) == until


# The 90% rule ---------------------------------------------------------------------------


def test_below_90_percent_only_the_cash_flows_are_asked_and_the_rest_deferred(db):
    """#1643 decision 7839459258: below 90% nobody without a row gets a request."""

    symbols = seed(db, 10, 8)
    clock = morning()
    site = Site(clock)
    result = run(db, site, clock)

    assert result["status"] == "success"
    assert (result["with_rows"], result["deferred"], result["late_planned"]) == (
        8,
        2,
        0,
    )
    assert {(page, symbol) for page, symbol, _ in site.asked} == {
        ("cash_flow", symbol) for symbol in symbols[:8]
    }
    assert result["requests"] == 8
    stored = rows(db)
    assert set(stored) == set(symbols[:8])
    flow = read_page(load("sb05-1240-115q3"), "cash_flow", Q3, "1240").values
    row = stored[symbols[0]]
    assert (row.cfo_ytd, row.capex_ytd, row.depreciation_ytd, row.amortisation_ytd) == (
        flow["cfo_ytd"],
        flow["capex_ytd"],
        flow["depreciation_ytd"],
        flow["amortisation_ytd"],
    )
    # A's row as it was, its data_json keys too.
    assert (row.total_assets, row.source, row.data_json["kept"]) == (
        1.0,
        "twse_t187ap06_07",
        "yes",
    )
    details = row.data_json["cash_flow"]
    assert details["source"] == "mops_t164sb05" and details["report_type"] == "合併"
    raw = db.get(RawPayload, details["raw_payload_id"])
    assert raw.source == "mops" and "t164sb05?companyId=" in raw.endpoint
    record = db.get(IngestionRun, result["run_id"])
    assert (record.run_type, record.status, record.records) == (
        "quarterly_statements_season",
        "success",
        8,
    )
    assert record.metadata_json["deferred"] == 2


def test_at_90_percent_a_late_filer_gets_its_three_pages_and_a_row(db):
    symbols = seed(db, 10, 9)
    clock = morning()
    site = Site(clock)
    result = run(db, site, clock)

    assert (result["deferred"], result["late_planned"]) == (0, 1)
    late = symbols[9]
    assert [page for page, symbol, _ in site.asked if symbol == late] == [
        "balance",
        "income",
        "cash_flow",
    ]
    row = rows(db)[late]
    assert (row.source, row.announcement_date) == ("mops_t164sb03_04", DAY)
    assert row.total_assets == 2241513.0 and row.net_income_parent_ytd == 168680.0
    assert row.cfo_ytd is not None and row.data_json["cash_flow"]["source"] == (
        "mops_t164sb05"
    )
    assert row.data_json["announcement_basis"] == "first_seen_fetch_date"
    assert (
        db.get(RawPayload, row.raw_payload_id)
        .endpoint.split("?")[0]
        .endswith("t164sb03")
    )
    assert result["outcomes"] == {"cash_flow_written": 9, "late_written": 1}
    assert result["late_written"] == [f"TWSE {late}"]


def test_a_late_filer_not_filed_yet_costs_one_request_and_is_asked_again(db):
    symbols = seed(db, 10, 9)
    late = symbols[9]
    clock = morning()
    site = Site(clock, silent={late})
    result = run(db, site, clock)

    assert [page for page, symbol, _ in site.asked if symbol == late] == ["balance"]
    assert result["outcomes"]["no_data"] == 1 and result["no_data"] == [f"TWSE {late}"]
    assert late not in rows(db)
    # The next day asks only it: the cash flows are stored.
    site.silent.clear()
    site.asked.clear()
    again = run(db, site, clock, today=DAY + timedelta(days=1))
    assert [(page, symbol) for page, symbol, _ in site.asked] == [
        ("balance", late),
        ("income", late),
        ("cash_flow", late),
    ]
    assert again["status"] == "success"


def test_every_cash_flow_stored_is_already_complete(db):
    symbols = seed(db, 3, 3, cash_flow={"1100", "1101", "1102"})
    clock = morning()
    site = Site(clock)
    result = run(db, site, clock)
    assert result["status"] == "already_complete" and site.asked == []
    assert len(symbols) == 3


# Spacing, quiet windows, time and failures -----------------------------------------------


def test_requests_are_spaced_and_wait_out_a_news_hour(db):
    seed(db, 4, 4)
    clock = Clock(datetime(2026, 12, 1, 9, 59, 55, tzinfo=season.TAIPEI))
    site = Site(clock)
    run(db, site, clock)

    times = [moment for _, _, moment in site.asked]
    assert times[0] == datetime(2026, 12, 1, 10, 10, tzinfo=season.TAIPEI)
    assert all(
        (later - earlier).total_seconds() >= season.REQUEST_INTERVAL_SECONDS
        for earlier, later in zip(times, times[1:])
    )


def test_out_of_time_stops_and_the_next_morning_goes_on(db):
    symbols = seed(db, 6, 6)
    clock = morning()
    site = Site(clock)
    # Three requests fit in 10 seconds: 0, 3.6, 7.2.
    first = run(db, site, clock, budget_minutes=10 / 60)
    assert first["status"] == "partial" and first["stopped"].startswith("out of time")
    assert first["requests"] == 3
    site.asked.clear()
    clock.at = datetime(2026, 12, 2, 9, 10, tzinfo=season.TAIPEI)
    second = run(db, site, clock, today=date(2026, 12, 2))
    assert [symbol for _, symbol, _ in site.asked] == symbols[3:]
    assert second["status"] == "success"


def test_three_failures_in_a_row_stop_the_run(db):
    symbols = seed(db, 6, 6)
    clock = morning()
    site = Site(clock, failing=set(symbols[1:]))
    result = run(db, site, clock)

    assert result["requests"] == 4
    assert result["status"] == "partial"
    assert result["stopped"].startswith("3 failed requests in a row")
    # The third failure stops the run before its company is listed; errors has all.
    assert result["failed"] == [f"TWSE {symbols[1]}", f"TPEx {symbols[2]}"]
    record = db.get(IngestionRun, result["run_id"])
    assert len(record.metadata_json["errors"]) == 3


def test_a_run_left_running_does_not_block_the_next_one(db):
    """#1643 decision 7839459258: a host asleep or a rebuilt container leaves ``running``."""

    symbols = seed(db, 4, 4)
    left = IngestionRun(
        run_type=season.RUN_TYPE,
        source="mops",
        run_date=DAY,
        status="running",
        records=0,
        metadata_json={"quarter": "2026Q3"},
    )
    db.add(left)
    db.commit()
    clock = Clock(datetime(2026, 12, 2, 9, 10, tzinfo=season.TAIPEI))
    site = Site(clock)
    result = run(db, site, clock, today=date(2026, 12, 2))

    assert result["status"] == "success"
    assert [symbol for _, symbol, _ in site.asked] == symbols
    db.refresh(left)
    assert left.status == "abandoned" and left.finished_at is not None


def test_the_same_cash_flow_twice_changes_nothing(db):
    symbols = seed(db, 1, 1)
    clock = morning()
    run(db, Site(clock), clock)
    row = rows(db)[symbols[0]]
    before = dict(row.data_json)
    page = read_page(load("sb05-1240-115q3"), "cash_flow", Q3, "1240")
    page.raw_payload_id = 12345
    assert season._cash_flow(db, row, page, "elsewhere") == "unchanged"
    assert row.data_json == before
    page.values["cfo_ytd"] += 1
    assert season._cash_flow(db, row, page, "elsewhere") == "written"
    assert row.data_json["cash_flow"]["raw_payload_id"] == 12345


# The 2026Q2 backfill (#1643 第 4 項) ------------------------------------------------------


def test_pages_writes_the_quarters_missing_companies_without_cash_flow(db):
    symbols = seed(db, 3, 0)
    clock = morning()
    site = Site(clock)
    plan = season.run_pages(
        db, Q3, ("balance", "income"), DAY, fetch=site, plan_only=True
    )
    assert (plan["status"], plan["companies"], plan["planned_requests"]) == (
        "plan",
        3,
        6,
    )
    assert site.asked == []
    result = season.run_pages(
        db,
        Q3,
        ("balance", "income"),
        DAY,
        fetch=site,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    assert result["status"] == "success" and result["requests"] == 6
    assert {page for page, _, _ in site.asked} == {"balance", "income"}
    stored = rows(db)
    assert set(stored) == set(symbols)
    assert all(row.cfo_ytd is None for row in stored.values())
    assert season.row_counts(db, Q3) == {
        "TPEx mops_t164sb03_04": 2,
        "TWSE mops_t164sb03_04": 1,
    }
    again = season.run_pages(db, Q3, ("balance", "income"), DAY, fetch=site)
    assert again["status"] == "already_complete"


def test_a_pages_run_by_hand_waits_for_no_statements_job(tmp_path, monkeypatch):
    """Both commands hold the job's lock: never two askers of the MOPS site at once."""

    import argparse

    from worker import cli, job

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    monkeypatch.delenv(job.JOB_LOCK_ENV, raising=False)
    held = job.FileLock(tmp_path / "locks" / "statements.lock")
    assert held.acquire()
    try:
        for command, extra in (
            ("pages", {"quarter": "2026Q2", "pages": "balance,income", "plan": False}),
            ("season", {"date": "2026-12-01"}),
        ):
            args = argparse.Namespace(
                quarterly_statements_command=command, max_requests=None, **extra
            )
            result = cli.run_quarterly_statements(args, argparse.ArgumentParser())
            assert result == {
                "status": "already_running",
                "lock": str(tmp_path / "locks" / "statements.lock"),
            }
        assert not (tmp_path / "stock.db").exists()
    finally:
        held.release()


@pytest.mark.parametrize("at_head", [True, False])
def test_the_command_migrates_only_a_database_not_at_the_head(
    tmp_path, monkeypatch, at_head
):
    """Decision 7858305177: init_db's two whole-database integrity checks took
    minutes before the first request on the production copy; at the head, none."""

    import argparse

    import app.db
    from worker import cli, job

    engine = create_engine(f"sqlite:///{tmp_path / 'stock.db'}")
    if at_head:
        upgrade_database(engine)
    monkeypatch.setattr(app.db, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    monkeypatch.delenv(job.JOB_LOCK_ENV, raising=False)
    migrated: list[bool] = []
    monkeypatch.setattr(cli, "init_db", lambda: migrated.append(True))
    monkeypatch.setattr(
        season, "run_season", lambda db, today, **kw: {"status": "success"}
    )
    args = argparse.Namespace(
        quarterly_statements_command="season", date="2026-12-19", max_requests=None
    )
    try:
        assert cli.run_quarterly_statements(args, argparse.ArgumentParser()) == {
            "status": "success"
        }
    finally:
        engine.dispose()
    assert migrated == ([] if at_head else [True])


def test_companies_read_wrong_every_day_do_not_stop_the_next_morning(db):
    """#1643 review 7841115041 必修 1: three pages read wrong every day, first in the
    list on the second day, would stop it before the rest and the late filers."""

    symbols = seed(db, 10, 9)
    wrong = {symbols[0], symbols[2], symbols[4]}
    late = symbols[9]
    clock = morning()
    site = Site(clock, unreadable=wrong, silent={late})
    first = run(db, site, clock)
    assert first["stopped"] is None and first["outcomes"]["failed"] == 3
    # Day 2: the late filer has filed; the three still read wrong, now side by side.
    site.silent.clear()
    site.asked.clear()
    clock.at = datetime(2026, 12, 2, 9, 10, tzinfo=season.TAIPEI)
    second = run(db, site, clock, today=date(2026, 12, 2))
    asked = [(page, symbol) for page, symbol, _ in site.asked]
    assert asked[:3] == [("balance", late), ("income", late), ("cash_flow", late)]
    assert {symbol for _, symbol in asked[3:]} == wrong
    assert second["retried_last"] == 3
    assert second["stopped"].startswith("3 failed requests in a row")
    assert late in rows(db)


def test_a_pages_run_asks_the_companies_failed_before_last(db):
    symbols = seed(db, 4, 0)
    clock = morning()
    site = Site(clock, unreadable={symbols[0]})
    pages = ("balance", "income")
    options = dict(
        fetch=site, now=clock.now, sleep=clock.sleep, monotonic=clock.monotonic
    )
    season.run_pages(db, Q3, pages, DAY, **options)
    site.asked.clear()
    site.unreadable.clear()
    db.execute(QuarterlyStatement.__table__.delete())
    db.commit()
    again = season.run_pages(db, Q3, pages, DAY, **options)
    assert [symbol for _, symbol, _ in site.asked][-2:] == [symbols[0]] * 2
    assert again["retried_last"] == 1


def test_only_deferred_companies_still_make_a_run(db):
    """Decision 7839459258: the run records the deferred count, with no request."""

    symbols = seed(db, 10, 8, cash_flow={str(1100 + index) for index in range(8)})
    clock = morning()
    site = Site(clock)
    result = run(db, site, clock)
    assert site.asked == []
    assert (result["status"], result["deferred"], result["requests"]) == (
        "deferred",
        2,
        0,
    )
    record = db.get(IngestionRun, result["run_id"])
    assert (record.status, record.metadata_json["deferred"]) == ("deferred", 2)
    assert record.finished_at is not None and len(symbols) == 10
