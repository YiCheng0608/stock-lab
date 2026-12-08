"""``events backfill --only-missing`` and ``--dry-run`` (#1365).

Only dates without a date-scoped answer (``partial`` or ``unqueried``) are
queried; ``verified``／``empty`` dates send no request.  Without the option every
calendar date is queried, as before.
"""

import json
import socket
import sys
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import IngestionRun
import worker.mops_events as mops_events
import worker.pipeline as pipeline
import worker.sources as sources
from test_mops_event_list import NOW, ListFetcher, _instruments, row

# Monday 2026-08-03 .. Sunday 2026-08-16: two weeks before NOW (2026-09-12).
START = date(2026, 8, 3)
END = date(2026, 8, 16)


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'events.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    yield factory
    engine.dispose()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in events backfill tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(mops_events, "utcnow", lambda: NOW.replace(tzinfo=None))


def _queried(fetcher):
    return [
        date(int(b["year"]) + 1911, int(b["month"]), int(b["day"]))
        for b in fetcher.bodies
    ]


def _weekdays_answered(db, fail=()):
    """A first backfill over START..END answering weekdays only.

    Weekend dates stay ``unqueried`` (never asked, as in the research DB from
    2012-04); ``fail`` dates become ``partial``.
    """

    weekdays = [
        START + timedelta(days=n)
        for n in range((END - START).days + 1)
        if (START + timedelta(days=n)).weekday() < 5
    ]
    monday = weekdays[0]
    by_date = {monday: [row(monday, "09:00:00", "1101", "news")]}
    for day in weekdays:
        mops_events.backfill_events(
            db,
            start=day,
            end=day,
            fetcher=ListFetcher(by_date, fail=fail),
            sleep=lambda _s: None,
        )
    db.commit()
    return weekdays


def test_only_missing_queries_partial_and_unqueried_dates_but_not_answered_ones(
    database,
):
    wednesday = date(2026, 8, 5)
    with database() as db:
        _instruments(db)
        _weekdays_answered(db, fail={wednesday})
        states = mops_events.event_coverage_states(
            db, [START, date(2026, 8, 4), wednesday, date(2026, 8, 8)]
        )
        assert states == {
            START: "verified",
            date(2026, 8, 4): "empty",
            wednesday: "partial",
            date(2026, 8, 8): "unqueried",
        }
        saturday, sunday = date(2026, 8, 8), date(2026, 8, 9)
        fetcher = ListFetcher({saturday: [row(saturday, "10:00:00", "1101", "sat")]})
        sleeps = []
        result = mops_events.backfill_events(
            db,
            start=START,
            end=END,
            fetcher=fetcher,
            sleep=sleeps.append,
            interval_seconds=3.0,
            only_missing=True,
        )
        db.commit()
        expected = [
            wednesday,
            saturday,
            sunday,
            date(2026, 8, 15),
            date(2026, 8, 16),
        ]
        assert _queried(fetcher) == expected
        # One interval between two requests, none before the first.
        assert sleeps == [3.0] * (len(expected) - 1)
        assert result["status"] == "success"
        assert result["only_missing"] is True
        assert (result["queried_dates"], result["skipped_dates"]) == (5, 9)
        assert (result["verified_dates"], result["empty_dates"]) == (1, 4)
        assert result["events_written"] == 1
        run = db.get(IngestionRun, result["run_id"])
        assert run.metadata_json["only_missing"] is True
        assert sorted(run.metadata_json["coverage_manifest"]) == [
            day.isoformat() for day in expected
        ]
        after = mops_events.event_coverage_states(
            db, [START + timedelta(days=n) for n in range(14)]
        )
        assert set(after.values()) <= mops_events.ANSWERED_STATES
        # Nothing left: a second run sends no request.
        again = ListFetcher()
        second = mops_events.backfill_events(
            db,
            start=START,
            end=END,
            fetcher=again,
            sleep=lambda _s: None,
            only_missing=True,
        )
        assert again.bodies == []
        assert (second["queried_dates"], second["skipped_dates"]) == (0, 14)


def test_without_the_option_every_calendar_date_is_queried(database):
    with database() as db:
        _instruments(db)
        _weekdays_answered(db)
        fetcher = ListFetcher()
        result = mops_events.backfill_events(
            db, start=START, end=END, fetcher=fetcher, sleep=lambda _s: None
        )
    assert _queried(fetcher) == [START + timedelta(days=n) for n in range(14)]
    assert result["only_missing"] is False and result["skipped_dates"] == 0


def test_a_snapshot_only_date_is_queried(database):
    """``unsupported`` (snapshot feed, no dated query) is not an answer."""

    with database() as db:
        db.add(
            IngestionRun(
                run_type="collect",
                source="official",
                run_date=START,
                status="success",
                data_as_of=START.isoformat(),
                metadata_json={
                    "event_coverage": {
                        "status": "unsupported",
                        "unsupported_dates": [START.isoformat()],
                    }
                },
            )
        )
        db.commit()
        fetcher = ListFetcher()
        mops_events.backfill_events(
            db,
            start=START,
            end=START,
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    assert _queried(fetcher) == [START]


def test_only_missing_limits_the_dates_to_query_not_the_calendar_range(database):
    limit = mops_events.BACKFILL_MAX_DAYS
    start = date(2026, 1, 1)
    end = start + timedelta(days=limit + 9)  # limit + 10 calendar dates
    with database() as db:
        # Without the option the calendar range is refused.
        with pytest.raises(ValueError, match="calendar dates exceed"):
            mops_events.backfill_events(
                db, start=start, end=end, fetcher=ListFetcher(), sleep=lambda _s: None
            )
        # With it, limit + 10 unanswered dates are refused before any request.
        refused = ListFetcher()
        with pytest.raises(ValueError, match="dates to query exceed"):
            mops_events.backfill_events(
                db,
                start=start,
                end=end,
                fetcher=refused,
                sleep=lambda _s: None,
                only_missing=True,
            )
        assert refused.bodies == []
        db.rollback()
        assert db.scalar(select(func.count()).select_from(IngestionRun)) == 0
        # Once 10 are answered, the same range is one run of `limit` requests.
        mops_events.backfill_events(
            db,
            start=start,
            end=start + timedelta(days=9),
            fetcher=ListFetcher(),
            sleep=lambda _s: None,
        )
        db.commit()
        fetcher = ListFetcher()
        result = mops_events.backfill_events(
            db,
            start=start,
            end=end,
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    assert len(fetcher.bodies) == limit
    assert (result["queried_dates"], result["skipped_dates"]) == (limit, 10)


def test_dry_run_counts_the_dates_to_query_without_a_request_or_a_write(database):
    wednesday = date(2026, 8, 5)
    with database() as db:
        _instruments(db)
        _weekdays_answered(db, fail={wednesday})
        runs = db.scalar(select(func.count()).select_from(IngestionRun))
        plan = mops_events.plan_event_backfill(
            db, start=START, end=END, only_missing=True
        )
        assert db.scalar(select(func.count()).select_from(IngestionRun)) == runs
        everything = mops_events.plan_event_backfill(db, start=START, end=END)
    assert plan["status"] == "dry_run"
    assert (plan["calendar_dates"], plan["dates_to_query"], plan["skipped_dates"]) == (
        14,
        5,
        9,
    )
    assert plan["by_year"] == {"2026": {"total": 5, "Wed": 1, "Sat": 2, "Sun": 2}}
    assert plan["by_weekday"] == {
        "Mon": 0,
        "Tue": 0,
        "Wed": 1,
        "Thu": 0,
        "Fri": 0,
        "Sat": 2,
        "Sun": 2,
    }
    assert plan["by_state"] == {
        "empty": 8,
        "partial": 1,
        "unqueried": 4,
        "verified": 1,
    }
    assert plan["weekday_dates"] == [
        {"date": "2026-08-05", "weekday": "Wed", "state": "partial"}
    ]
    assert plan["batches"] == [{"start": "2026-08-05", "end": "2026-08-16", "dates": 5}]
    assert everything["dates_to_query"] == 14 and everything["skipped_dates"] == 0
    assert "weekday_dates" not in everything


def test_dry_run_splits_a_long_history_into_batches_within_the_limit(database):
    limit = mops_events.BACKFILL_MAX_DAYS
    start = date(2025, 1, 1)
    end = start + timedelta(days=2 * limit + 4)
    with database() as db:
        plan = mops_events.plan_event_backfill(
            db, start=start, end=end, only_missing=True
        )
        with pytest.raises(ValueError, match="after today"):
            mops_events.plan_event_backfill(
                db, start=start, end=date(2026, 9, 13), only_missing=True
            )
    assert plan["dates_to_query"] == 2 * limit + 5
    assert [b["dates"] for b in plan["batches"]] == [limit, limit, 5]
    assert plan["batches"][0]["start"] == start.isoformat()
    assert plan["batches"][-1]["end"] == end.isoformat()
    assert plan["by_year"]["2025"]["total"] == 2 * limit + 5
    # 2025-01-01 is a Wednesday.
    assert plan["weekday_dates"][0] == {
        "date": "2025-01-01",
        "weekday": "Wed",
        "state": "unqueried",
    }


def test_cli_dry_run_holds_no_maintenance_and_passes_the_options(monkeypatch, capsys):
    import worker.cli as cli

    seen = {}

    def fake(start, end, **kwargs):
        seen.update(start=start, end=end, **kwargs)
        return {"status": "dry_run"}

    monkeypatch.setattr(cli, "run_event_backfill", fake)
    monkeypatch.setattr(
        cli.scheduled_job,
        "MaintenanceHold",
        lambda *a, **k: pytest.fail("a dry run holds no maintenance mode"),
    )
    argv = ["events", "backfill", "--start-date", "2012-04-01"]
    argv += ["--end-date", "2026-12-07", "--only-missing", "--dry-run"]
    monkeypatch.setattr(sys, "argv", ["worker.cli", *argv])
    cli.main()
    assert seen == {
        "start": date(2012, 4, 1),
        "end": date(2026, 12, 7),
        "only_missing": True,
        "dry_run": True,
    }
    assert json.loads(capsys.readouterr().out)["status"] == "dry_run"


def test_cli_without_dry_run_is_still_guarded():
    from worker.cli import maintenance_guarded

    class Args:
        command, events_command, dry_run = "events", "backfill", False

    assert maintenance_guarded(Args) == "events backfill"
    Args.dry_run = True
    assert maintenance_guarded(Args) is None


NO_DATA = {"code": 406, "message": "查無相符資料"}


def test_only_missing_does_not_stop_on_406_no_data_weekends(database):
    """Weekends MOPS answers with 406 「查無相符資料」 stay partial, no abort."""

    start, end = date(2026, 7, 6), date(2026, 8, 2)  # four weeks, Mon..Sun
    weekends = [
        start + timedelta(days=n)
        for n in range((end - start).days + 1)
        if (start + timedelta(days=n)).weekday() >= 5
    ]
    with database() as db:
        for day in (start + timedelta(days=n) for n in range(28)):
            if day.weekday() < 5:
                mops_events.backfill_events(
                    db, start=day, end=day, fetcher=ListFetcher(), sleep=lambda _s: None
                )
        db.commit()
        fetcher = ListFetcher(dict.fromkeys(weekends, NO_DATA))
        result = mops_events.backfill_events(
            db,
            start=start,
            end=end,
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
        db.commit()
        assert _queried(fetcher) == weekends
        assert result["aborted"] is None and result["status"] == "partial"
        assert result["no_data_dates"] == [d.isoformat() for d in weekends]
        assert result["partial_dates"] == result["no_data_dates"]
        run = db.get(IngestionRun, result["run_id"])
        assert run.metadata_json["no_data_dates"] == result["no_data_dates"]
        assert result["no_data_counts"] == {"weekend": 8, "weekday": 0}
        assert run.metadata_json["no_data_counts"] == result["no_data_counts"]
        assert set(mops_events.event_coverage_states(db, weekends).values()) == {
            "partial"
        }


def test_only_missing_still_stops_on_other_failures(database):
    start = date(2026, 8, 1)
    days = [start + timedelta(days=n) for n in range(10)]
    fetcher = ListFetcher({d: NO_DATA for d in days[:3]}, fail=set(days[3:]))
    with database() as db:
        result = mops_events.backfill_events(
            db,
            start=start,
            end=days[-1],
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    # Three 406 answers, then five transport failures in a row.
    assert len(fetcher.bodies) == 3 + mops_events.ABORT_AFTER_FAILURES
    assert "stopped after 5" in result["aborted"]


def test_without_the_option_406_answers_still_count_as_failures(database):
    start = date(2026, 8, 1)
    days = [start + timedelta(days=n) for n in range(10)]
    fetcher = ListFetcher(dict.fromkeys(days, NO_DATA))
    with database() as db:
        result = mops_events.backfill_events(
            db, start=start, end=days[-1], fetcher=fetcher, sleep=lambda _s: None
        )
    assert len(fetcher.bodies) == mops_events.ABORT_AFTER_FAILURES
    assert "stopped after 5" in result["aborted"]
    assert len(result["no_data_dates"]) == mops_events.ABORT_AFTER_FAILURES


@pytest.mark.parametrize(
    "answered, stop_at",
    [
        # Wed..Tue: weekend 406 answers do not break the row of weekdays.
        ((), date(2026, 8, 11)),
        # An answered Saturday does: four more weekdays after it.
        ((date(2026, 8, 8),), date(2026, 8, 14)),
    ],
)
def test_only_missing_stops_after_five_weekdays_in_a_row_answered_406(
    database, answered, stop_at
):
    start = date(2026, 8, 5)  # a Wednesday
    days = [start + timedelta(days=n) for n in range(21)]
    by_date = {d: ([] if d in answered else NO_DATA) for d in days}
    fetcher = ListFetcher(by_date)
    with database() as db:
        result = mops_events.backfill_events(
            db,
            start=start,
            end=days[-1],
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    assert _queried(fetcher)[-1] == stop_at
    assert result["aborted"] == (
        f"stopped after 5 weekdays in a row answered 406 查無相符資料 at {stop_at}"
    )
    queried = _queried(fetcher)
    no_data = [d for d in queried if d not in answered]
    assert result["no_data_dates"] == [d.isoformat() for d in no_data]
    weekend = sum(d.weekday() >= 5 for d in no_data)
    assert result["no_data_counts"] == {
        "weekend": weekend,
        "weekday": len(no_data) - weekend,
    }


@pytest.mark.parametrize(
    "answer",
    [
        {"code": 406, "message": "查無相符資料，請稍後再試"},
        {"code": 4060, "message": "查無相符資料"},
        {"code": 406, "message": "其他錯誤"},
    ],
)
def test_only_missing_counts_other_406_messages_as_failures(database, answer):
    start = date(2026, 8, 1)
    days = [start + timedelta(days=n) for n in range(10)]
    fetcher = ListFetcher(dict.fromkeys(days, answer))
    with database() as db:
        result = mops_events.backfill_events(
            db,
            start=start,
            end=days[-1],
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    assert len(fetcher.bodies) == mops_events.ABORT_AFTER_FAILURES
    assert "stopped after 5 failed dates" in result["aborted"]
    assert result["no_data_dates"] == []
    assert result["no_data_counts"] == {"weekend": 0, "weekday": 0}


def test_only_missing_406_does_not_clear_the_row_of_failed_dates(database):
    """Saturdays fail to connect, Sundays answer 406: the failures still add up."""

    start = date(2026, 6, 6)  # a Saturday
    weekends = [
        start + timedelta(days=n)
        for n in range(91)
        if (start + timedelta(days=n)).weekday() >= 5
    ]
    with database() as db:
        for day in (start + timedelta(days=n) for n in range(91)):
            if day.weekday() < 5:
                mops_events.backfill_events(
                    db, start=day, end=day, fetcher=ListFetcher(), sleep=lambda _s: None
                )
        db.commit()
        saturdays = {d for d in weekends if d.weekday() == 5}
        fetcher = ListFetcher(
            {d: NO_DATA for d in weekends if d.weekday() == 6}, fail=saturdays
        )
        result = mops_events.backfill_events(
            db,
            start=start,
            end=start + timedelta(days=90),
            fetcher=fetcher,
            sleep=lambda _s: None,
            only_missing=True,
        )
    # Sat fail, Sun 406, … : the fifth Saturday stops the run.
    queried = _queried(fetcher)
    assert queried[-1] == sorted(saturdays)[mops_events.ABORT_AFTER_FAILURES - 1]
    assert len(queried) == 2 * mops_events.ABORT_AFTER_FAILURES - 1
    assert "stopped after 5 failed dates" in result["aborted"]
    assert result["no_data_counts"] == {"weekend": 4, "weekday": 0}
