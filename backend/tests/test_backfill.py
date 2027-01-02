from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

import app.api as api_module
import app.main as main_module
import worker.backfill as backfill
import worker.pipeline as pipeline
import worker.sources as sources
from app import news_list
from app.db import enable_sqlite_foreign_keys
from app.main import app
from app.raw_paths import compressed_file, read_raw_bytes
from app.migrations import upgrade_database
from app.models import (
    ChipSnapshot,
    CorporateAction,
    Event,
    GroupMembership,
    IngestionRun,
    Instrument,
    MarketBar,
    PortfolioPosition,
    RawPayload,
    ScheduleRun,
    Signal,
    ThemeGroup,
)


@pytest.fixture
def backfill_env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'backfill.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    monkeypatch.setattr(sources, "RAW_DIR", raw_dir)
    yield factory
    engine.dispose()


def _batch_for(trading_date: date, close: float = 100.0) -> sources.OfficialBatch:
    payload = sources.capture_payload(
        "twse",
        sources.TWSE_LISTED_ENDPOINT,
        {"date": trading_date.isoformat(), "fixture": "backfill"},
        trading_date.isoformat(),
    )
    instruments = [
        sources.InstrumentRecord(
            "TAIEX",
            "TAIEX",
            exchange="TWSE",
            instrument_type="index",
            industry="Index",
            payload_sha256=payload.sha256,
        ),
        sources.InstrumentRecord(
            "AAA",
            "Alpha",
            exchange="TWSE",
            instrument_type="stock",
            industry="24",
            payload_sha256=payload.sha256,
        ),
    ]
    bars = [
        sources.BarRecord(
            symbol=symbol,
            trading_date=trading_date,
            open=close,
            high=close + 2,
            low=close - 2,
            close=close,
            volume=1000,
            turnover=100000,
            turnover_status="available",
            exchange="TWSE",
            source="twse_fixture" if symbol != "TAIEX" else "twse_index_fixture",
            data_as_of=trading_date.isoformat(),
            payload_sha256=payload.sha256,
        )
        for symbol in ("TAIEX", "AAA")
    ]
    return sources.OfficialBatch(
        instruments=instruments,
        bars=bars,
        payloads=[payload],
        data_as_of=trading_date.isoformat(),
    )


def _no_data_batch_for(trading_date: date) -> sources.OfficialBatch:
    batch = _batch_for(trading_date)
    return sources.OfficialBatch(
        instruments=batch.instruments,
        bars=[],
        payloads=batch.payloads,
        data_as_of=trading_date.isoformat(),
        no_data_dates=[trading_date],
    )


def test_backfill_plan_is_bounded_for_phase3_targets():
    start = date(2026, 6, 10)
    end = date(2026, 9, 8)
    requested = backfill.calendar_weekday_dates(start, end)
    metadata = backfill._initial_metadata(
        {
            "scope": "market",
            "target_instruments": ["TWSE:AAA", "TPEx:BBB"],
            "target_count": 2,
            "target_type_counts": {"stock": 1, "etf": 1},
            "target_etf_categories": ["bond"],
            "all_market_count": 2,
        },
        start,
        end,
        requested,
    )
    assert len(requested) == 65
    assert metadata["coverage_targets"] == {
        "ohlcv_taiex_sessions": 65,
        "chips_events_sessions": 20,
        "max_calendar_days": 93,
    }
    assert all(item["batch_size"] <= 5 for item in metadata["batch_plan"])
    assert all(len(item["requested_dates"]) <= 5 for item in metadata["batch_plan"])
    assert metadata["retry_policy"] == {
        "immediate_attempts": 3,
        "targeted_retry_attempts": 2,
        "total_attempts_per_date": 5,
        "backoff": "delegated to official adapter; no unbounded retry",
    }
    assert {item["exchange"] for item in metadata["batch_plan"]} == {"TWSE", "TPEx"}
    assert {item["domain"] for item in metadata["batch_plan"]} == set(
        backfill.BACKFILL_DOMAINS
    )


def test_the_news_lists_are_updated_once_for_all_the_days(backfill_env, monkeypatch):
    """Not in each day's collect: one update reads all the news stored (#1978)."""

    made, inside, rebuild = [], [], news_list._rebuild
    monkeypatch.setattr(news_list, "_rebuild", lambda db: made.append(1) or rebuild(db))

    class Adapter:
        def fetch(self, day: date, _end: date) -> sources.OfficialBatch:
            inside.append(len(made))
            return _batch_for(day)

    # Two windows of 93 days at most, the second one of three days.
    monkeypatch.setattr(
        backfill,
        "backfill_windows",
        lambda *_: [
            (date(2026, 9, 1), date(2026, 9, 2)),
            (date(2026, 9, 3), date(2026, 9, 7)),
        ],
    )
    result = backfill.chunked_backfill(
        date(2026, 9, 1), date(2026, 9, 7), adapter=Adapter()
    )
    assert result["completed_dates"] == 5
    assert inside == [0] * 5 and made == [1]
    with pipeline.SessionLocal() as db:
        assert news_list.news_list_is_current(db)


def test_full_target_extends_before_range_for_two_no_data_weekdays(backfill_env):
    start = date(2026, 6, 10)
    end = date(2026, 9, 8)
    holidays = {date(2026, 6, 19), date(2026, 7, 10)}

    class HolidayAdapter:
        calls: list[date] = []

        def fetch(
            self, requested_start: date, requested_end: date
        ) -> sources.OfficialBatch:
            assert requested_start == requested_end
            self.calls.append(requested_start)
            return (
                _no_data_batch_for(requested_start)
                if requested_start in holidays
                else _batch_for(requested_start)
            )

    adapter = HolidayAdapter()
    result = backfill.targeted_backfill(start, end, adapter=adapter)
    metadata = result["metadata"]
    # Two confirmed closures and nothing missing: the run is complete (#772).
    assert result["status"] == "success"
    assert metadata["coverage_manifest_summary"]["status"] == "success"
    assert len(metadata["requested_calendar_dates"]) == 65
    assert len(metadata["verified_trading_sessions"]) == 65
    assert metadata["target_met"] is True
    assert metadata["skipped_non_trading"] == sorted(
        day.isoformat() for day in holidays
    )
    assert {"2026-06-08", "2026-06-09"}.issubset(set(metadata["extension_dates"]))
    assert all(item["batch_size"] <= 5 for item in metadata["batch_plan"])
    assert set(adapter.calls) == set(backfill.calendar_weekday_dates(start, end)) | {
        date(2026, 6, 8),
        date(2026, 6, 9),
    }

    with backfill_env() as db:
        before = {
            name: db.query(model).count()
            for name, model in (
                ("bars", MarketBar),
                ("chips", ChipSnapshot),
                ("raw", RawPayload),
            )
        }

    class MustNotRefetch:
        def fetch(
            self, requested_start: date, requested_end: date
        ) -> sources.OfficialBatch:  # pragma: no cover
            raise AssertionError(
                f"verified/skipped date was fetched again: {requested_start}"
            )

    resumed = backfill.targeted_backfill(start, end, adapter=MustNotRefetch())
    assert resumed["id"] == result["id"]
    assert resumed["metadata"]["target_met"] is True
    assert (
        resumed["metadata"]["verified_trading_sessions"]
        == metadata["verified_trading_sessions"]
    )
    with backfill_env() as db:
        after = {
            name: db.query(model).count()
            for name, model in (
                ("bars", MarketBar),
                ("chips", ChipSnapshot),
                ("raw", RawPayload),
            )
        }
    assert after == before


def test_coverage_uses_effective_sessions_for_stock_ipo_and_etf_boundaries(
    backfill_env,
):
    sessions: list[date] = []
    cursor = date(2026, 6, 1)
    while len(sessions) < 63:
        if cursor.weekday() < 5:
            sessions.append(cursor)
        cursor += timedelta(days=1)

    with backfill_env() as db:
        instruments = [
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="STOCK",
                name="Stock",
                instrument_type="stock",
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="BOND",
                name="Bond ETF",
                instrument_type="etf",
                etf_category="bond",
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="IPO19",
                name="IPO 19",
                instrument_type="ipo",
                listing_date=sessions[-19],
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="IPO20",
                name="IPO 20",
                instrument_type="ipo",
                listing_date=sessions[-20],
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="IPO59",
                name="IPO 59",
                instrument_type="ipo",
                listing_date=sessions[-59],
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="IPO60",
                name="IPO 60",
                instrument_type="ipo",
                listing_date=sessions[-60],
                status="active",
            ),
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="TAIEX",
                name="TAIEX",
                instrument_type="index",
                status="active",
            ),
        ]
        db.add_all(instruments)
        db.flush()
        for trading_date in sessions:
            for instrument in instruments:
                if (
                    instrument.instrument_type != "index"
                    and instrument.listing_date
                    and trading_date < instrument.listing_date
                ):
                    continue
                db.add(
                    MarketBar(
                        instrument_id=instrument.id,
                        trading_date=trading_date,
                        open=100,
                        high=101,
                        low=99,
                        close=100,
                        adj_close=100,
                        volume=100,
                        turnover=10000,
                        source="fixture",
                    )
                )
                if instrument.instrument_type != "index":
                    db.add(
                        ChipSnapshot(
                            instrument_id=instrument.id,
                            trading_date=trading_date,
                            foreign_buy=1,
                            trust_buy=1,
                            dealer_buy=1,
                            margin_balance=10,
                            margin_change=1,
                            source="fixture",
                        )
                    )
        db.commit()
        report = backfill.coverage_report(
            db,
            sessions[0],
            sessions[-1],
            target_keys={
                ("TWSE", item.symbol)
                for item in instruments
                if item.instrument_type != "index"
            },
        )

    rows = {row["symbol"]: row for row in report["instrument_coverage"]}
    assert rows["STOCK"]["missing_bars_to_60"] == 0
    assert rows["STOCK"]["effective_bar_sessions"] == 63
    assert rows["IPO19"]["missing_bars_to_20"] == 1
    assert rows["IPO19"]["ipo_stage"] == "not_observable"
    assert rows["IPO20"]["missing_bars_to_20"] == 0
    assert rows["IPO20"]["missing_bars_to_60"] == 40
    assert rows["IPO20"]["ipo_stage"] == "observation_only"
    assert rows["IPO59"]["missing_bars_to_60"] == 1
    assert rows["IPO59"]["ipo_stage"] == "observation_only"
    assert rows["IPO60"]["missing_bars_to_60"] == 0
    assert rows["IPO60"]["ipo_stage"] == "actionable_eligible"
    assert rows["BOND"]["missing_bars_to_60"] == 0
    assert "etf_not_general_action_eligible" in rows["BOND"]["coverage_reasons"]
    assert report["summary"]["incomplete_to_60"] == 3
    assert report["summary"]["coverage_reason_counts"]["listed_under_threshold"] >= 3


def test_event_coverage_counts_verified_empty_not_event_date_rows(backfill_env):
    first = date(2026, 9, 3)
    second = date(2026, 9, 4)
    third = date(2026, 9, 7)
    with backfill_env() as db:
        taiex = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="TAIEX",
            name="TAIEX",
            instrument_type="index",
            status="active",
        )
        stock = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="AAA",
            name="Alpha",
            instrument_type="stock",
            status="active",
        )
        db.add_all([taiex, stock])
        db.flush()
        for trading_date in (first, second):
            db.add_all(
                [
                    MarketBar(
                        instrument_id=taiex.id,
                        trading_date=trading_date,
                        open=100,
                        high=101,
                        low=99,
                        close=100,
                        adj_close=100,
                        volume=1,
                        turnover=1,
                        source="fixture",
                    ),
                    MarketBar(
                        instrument_id=stock.id,
                        trading_date=trading_date,
                        open=100,
                        high=101,
                        low=99,
                        close=100,
                        adj_close=100,
                        volume=1,
                        turnover=1,
                        source="fixture",
                    ),
                ]
            )
        db.add_all(
            [
                Event(
                    instrument_id=stock.id,
                    event_date=second,
                    event_type="official",
                    title="Observed event",
                    source="official",
                ),
                Event(
                    instrument_id=stock.id,
                    event_date=third,
                    event_type="official",
                    title="Observed event",
                    source="official",
                ),
            ]
        )
        db.commit()
        report = backfill.coverage_report(
            db,
            first,
            third,
            target_keys={("TWSE", "AAA")},
            event_coverage_by_date={
                first.isoformat(): {
                    "status": "verified_empty",
                    "empty_dates": [first.isoformat()],
                },
                second.isoformat(): {
                    "status": "unsupported",
                    "unsupported_dates": [second.isoformat()],
                },
            },
        )

    event_coverage = report["summary"]["event_coverage"]
    assert event_coverage["verified_sessions"] == 1
    assert event_coverage["verified_empty_sessions"] == 1
    assert event_coverage["unsupported_sessions"] == 1
    assert event_coverage["observed_event_dates"] == 2
    assert event_coverage["observed_event_dates"] != event_coverage["verified_sessions"]
    assert report["date_coverage"][0]["event_coverage_status"] == "verified_empty"
    assert report["date_coverage"][1]["event_coverage_status"] == "unsupported"


def test_backfill_partial_retry_and_idempotent_resume(backfill_env):
    first = date(2026, 9, 3)
    second = date(2026, 9, 4)

    class FirstAttempt:
        calls: list[date] = []

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls.append(start)
            if start == second:
                raise sources.OfficialDataError("fixture transient failure")
            return _batch_for(start)

    initial_adapter = FirstAttempt()
    initial = backfill.targeted_backfill(first, second, adapter=initial_adapter)
    assert initial["status"] == "partial"
    assert initial["metadata"]["completed_dates"] == [first.isoformat()]
    assert initial["metadata"]["failed_dates"] == [second.isoformat()]
    assert initial["metadata"]["coverage_manifest"][first.isoformat()][
        "raw_payload_ids"
    ]
    assert initial["metadata"]["next_retry"] == {
        "start_date": second.isoformat(),
        "end_date": second.isoformat(),
        "dates": [second.isoformat()],
    }

    class RetryAttempt:
        calls: list[date] = []

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls.append(start)
            assert start == second
            return _batch_for(start, close=101.0)

    retry_adapter = RetryAttempt()
    resumed = backfill.targeted_backfill(first, second, adapter=retry_adapter)
    assert resumed["status"] == "success"
    assert resumed["metadata"]["completed_dates"] == [
        first.isoformat(),
        second.isoformat(),
    ]
    assert resumed["metadata"]["failed_dates"] == []
    assert retry_adapter.calls == [second]
    assert resumed["metadata"]["coverage_manifest"][second.isoformat()][
        "raw_payload_ids"
    ]

    reused = backfill.targeted_backfill(first, second, adapter=RetryAttempt())
    assert reused["status"] == "success"
    assert reused["id"] == resumed["id"]

    with backfill_env() as db:
        assert (
            db.scalar(
                select(func.count(IngestionRun.id)).where(
                    IngestionRun.run_type == "backfill"
                )
            )
            == 1
        )
        assert (
            db.scalar(
                select(func.count(IngestionRun.id)).where(
                    IngestionRun.run_type == "collect"
                )
            )
            == 2
        )
        assert db.scalar(select(func.count(MarketBar.id))) == 4
        assert db.scalar(select(func.count(RawPayload.id))) == 2
        assert (
            db.scalar(
                select(func.count(RawPayload.id)).where(
                    RawPayload.ingestion_run_id.is_(None)
                )
            )
            == 0
        )
        coverage = backfill.coverage_report(db, first, second)
        assert coverage["session_basis"] == "taiex_observed"
        assert coverage["session_count"] == 2
        aaa = next(
            row for row in coverage["instrument_coverage"] if row["symbol"] == "AAA"
        )
        assert aaa["missing_bars_to_20"] == 18
        assert coverage["date_coverage"][0]["taiex_rows"] == 1


def test_backfill_retries_existing_collect_without_verified_taiex(backfill_env):
    """A security-only successful collect must not satisfy the session target."""

    trading_date = date(2026, 9, 8)
    request_key = (
        f"official-ohlcv:{trading_date.isoformat()}:{trading_date.isoformat()}"
    )
    with backfill_env() as db:
        db.add(
            IngestionRun(
                run_type="collect",
                source="official",
                run_date=trading_date,
                status="success",
                records=1,
                data_as_of=trading_date.isoformat(),
                request_key=request_key,
                metadata_json={"records": 1, "taiex_records": 0},
            )
        )
        db.commit()

    class RecoveryAdapter:
        calls: list[date] = []

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls.append(start)
            return _batch_for(start)

    adapter = RecoveryAdapter()
    recovered = backfill.targeted_backfill(
        trading_date,
        trading_date,
        adapter=adapter,
    )

    assert recovered["metadata"]["verified_trading_sessions"] == [
        trading_date.isoformat()
    ]
    assert recovered["metadata"]["completed_dates"] == [trading_date.isoformat()]
    assert recovered["metadata"]["partial_dates"] == []
    assert adapter.calls == [trading_date]

    class MustNotRefetch:
        def fetch(
            self, start: date, end: date
        ) -> sources.OfficialBatch:  # pragma: no cover
            raise AssertionError("verified date was fetched again")

    resumed = backfill.targeted_backfill(
        trading_date,
        trading_date,
        adapter=MustNotRefetch(),
    )
    assert resumed["id"] == recovered["id"]
    assert resumed["status"] == "success"
    assert resumed["metadata"]["target_met"] is True


def test_backfill_does_not_complete_security_bars_without_taiex(backfill_env):
    trading_date = date(2026, 9, 8)
    full_batch = _batch_for(trading_date)
    security_only = sources.OfficialBatch(
        instruments=full_batch.instruments,
        bars=[bar for bar in full_batch.bars if bar.symbol != "TAIEX"],
        payloads=full_batch.payloads,
        data_as_of=full_batch.data_as_of,
    )

    class PartialAdapter:
        calls = 0

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls += 1
            return security_only

    partial_adapter = PartialAdapter()
    partial = backfill.targeted_backfill(
        trading_date,
        trading_date,
        adapter=partial_adapter,
    )
    assert partial["metadata"]["completed_dates"] == []
    assert partial["metadata"]["partial_dates"] == [trading_date.isoformat()]
    assert partial["metadata"]["verified_trading_sessions"] == []
    assert partial_adapter.calls == 3


def test_backfill_explicit_no_data_is_skipped_and_not_retried(backfill_env):
    trading_date = date(2026, 9, 4)

    class NoDataAdapter:
        calls: list[date] = []

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls.append(start)
            return _no_data_batch_for(start)

    adapter = NoDataAdapter()
    initial = backfill.targeted_backfill(trading_date, trading_date, adapter=adapter)
    assert initial["status"] == "success"
    assert initial["error"] is None
    assert initial["metadata"]["skipped_dates"] == [trading_date.isoformat()]
    assert initial["metadata"]["coverage"]["skipped_non_trading_dates"] == [
        trading_date.isoformat()
    ]
    assert (
        initial["metadata"]["coverage_manifest"][trading_date.isoformat()]["no_data"]
        is True
    )
    assert (
        initial["metadata"]["coverage_manifest"][trading_date.isoformat()]["status"]
        == "skipped_non_trading"
    )
    assert adapter.calls == [trading_date]

    class MustNotRetry:
        def fetch(
            self, start: date, end: date
        ) -> sources.OfficialBatch:  # pragma: no cover
            raise AssertionError(
                "explicit no-data dates must be resumable without a refetch"
            )

    resumed = backfill.targeted_backfill(
        trading_date, trading_date, adapter=MustNotRetry()
    )
    assert resumed["id"] == initial["id"]
    # A closure alone is a success since #772, and a successful run that met its
    # target is returned as it is.
    assert resumed["status"] == "success"
    assert resumed["metadata"]["skipped_dates"] == [trading_date.isoformat()]


def test_a_forced_refetch_restores_the_empty_file_an_existing_row_cites(
    backfill_env, monkeypatch, capsys
):
    # #772 decision A: the first capture is stored under 2026-11-14, the host stops
    # and leaves it 0 bytes; a forced refetch on 2026-11-15 gets the same content.
    day = date(2026, 9, 8)

    class Adapter:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            return _batch_for(start)

    monkeypatch.setattr(sources, "utcnow", lambda: datetime(2026, 11, 14, 11, 20))
    first = backfill.targeted_backfill(day, day, adapter=Adapter())
    assert first["status"] == "success"
    with backfill_env() as db:
        rows = db.execute(
            select(RawPayload.id, RawPayload.payload_path, RawPayload.sha256)
        ).all()
        cited = db.execute(
            select(MarketBar.id, MarketBar.raw_payload_id).order_by(MarketBar.id)
        ).all()
    assert rows and cited
    old_files = {}
    for raw_id, path, sha in rows:
        stored = Path(path)
        assert "2026/11/14" in stored.as_posix()
        old_files[raw_id] = (stored, read_raw_bytes(stored), sha)
        compressed_file(stored).write_bytes(b"")  # kept as .json.gz (#1439)
        stored.with_suffix(".meta.json").write_bytes(b"")

    monkeypatch.setattr(sources, "utcnow", lambda: datetime(2026, 11, 15, 10, 0))
    capsys.readouterr()
    again = backfill.targeted_backfill(day, day, adapter=Adapter(), force=True)
    assert again["status"] == "success"
    warned = capsys.readouterr().err
    for raw_id, (stored, content, sha) in old_files.items():
        assert read_raw_bytes(stored) == content
        assert hashlib.sha256(read_raw_bytes(stored)).hexdigest() == sha
        meta = json.loads(stored.with_suffix(".meta.json").read_text("utf-8"))
        assert meta["sha256"] == sha
        assert f"raw payload {raw_id} file {stored} was empty" in warned
    with backfill_env() as db:
        assert (
            db.execute(
                select(RawPayload.id, RawPayload.payload_path, RawPayload.sha256)
            ).all()
            == rows
        )
        assert (
            db.execute(
                select(MarketBar.id, MarketBar.raw_payload_id).order_by(MarketBar.id)
            ).all()
            == cited
        )


def _holiday_week_adapter(holiday: date, *, failing=None, security_only=None):
    """2026-09-07..11 with HOLIDAY closed; FAILING raises, SECURITY_ONLY lacks TAIEX."""

    class Adapter:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            if start == holiday:
                return _no_data_batch_for(start)
            if start == failing:
                raise sources.OfficialDataError("fixture source down")
            batch = _batch_for(start)
            if start == security_only:
                return sources.OfficialBatch(
                    instruments=batch.instruments,
                    bars=[bar for bar in batch.bars if bar.symbol != "TAIEX"],
                    payloads=batch.payloads,
                    data_as_of=batch.data_as_of,
                )
            return batch

    return Adapter()


def _stored_run_status(run_id: int) -> str:
    from app.models import IngestionRun

    with backfill.pipeline.SessionLocal() as db:
        return db.get(IngestionRun, run_id).status


def test_confirmed_closure_alone_leaves_the_run_success(backfill_env):
    # #772: a month whose only gap is a confirmed closure is complete; the CLI
    # summary (chunked_backfill, what history-backfill.jsonl logs), the run and
    # its manifest summary say the same.
    start, end, holiday = date(2026, 9, 7), date(2026, 9, 11), date(2026, 9, 9)
    result = backfill.chunked_backfill(
        start, end, adapter=_holiday_week_adapter(holiday)
    )
    assert result["status"] == "success"
    assert result["skipped_non_trading_dates"] == [holiday.isoformat()]
    (window,) = result["windows"]
    assert window["status"] == "success"
    assert _stored_run_status(window["run_id"]) == "success"
    run = backfill.targeted_backfill(start, end, adapter=_holiday_week_adapter(holiday))
    assert run["metadata"]["coverage_manifest_summary"]["status"] == "success"
    assert (
        run["metadata"]["coverage_manifest_summary"]["skipped_non_trading_dates"] == 1
    )


@pytest.mark.parametrize("kind", ["failed", "partial"])
def test_a_missing_date_next_to_a_closure_keeps_the_run_partial(backfill_env, kind):
    start, end, holiday = date(2026, 9, 7), date(2026, 9, 11), date(2026, 9, 9)
    missing = date(2026, 9, 10)
    adapter = _holiday_week_adapter(
        holiday,
        failing=missing if kind == "failed" else None,
        security_only=missing if kind == "partial" else None,
    )
    result = backfill.chunked_backfill(start, end, adapter=adapter)
    (window,) = result["windows"]
    assert result["status"] == "partial"
    assert window["status"] == "partial"
    assert _stored_run_status(window["run_id"]) == "partial"
    assert window[f"{kind}_dates"] == [missing.isoformat()]
    run = backfill.targeted_backfill(start, end, adapter=adapter)
    assert run["status"] == "partial"
    assert run["metadata"]["coverage_manifest_summary"]["status"] == "partial"


@pytest.mark.parametrize("with_closure", [False, True])
def test_a_window_with_nothing_received_is_failed_in_run_and_summary(
    backfill_env, with_closure
):
    # #772 review 6893593170: a closure does not save a window whose every
    # trading day failed, and the manifest summary says what the run says.
    holiday, missing = date(2026, 9, 9), date(2026, 9, 10)
    start = holiday if with_closure else missing
    adapter = _holiday_week_adapter(holiday, failing=missing)
    run = backfill.targeted_backfill(start, missing, adapter=adapter)
    assert run["status"] == "failed"
    assert run["metadata"]["coverage_manifest_summary"]["status"] == "failed"
    assert _stored_run_status(run["id"]) == "failed"
    assert run["metadata"]["failed_dates"] == [missing.isoformat()]
    assert run["metadata"]["skipped_dates"] == (
        [holiday.isoformat()] if with_closure else []
    )


def test_backfill_retry_budget_is_three_immediate_plus_two_targeted(backfill_env):
    trading_date = date(2026, 9, 4)

    class AlwaysFail:
        calls = 0

        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            self.calls += 1
            raise sources.OfficialDataError("fixture retry exhausted")

    first_adapter = AlwaysFail()
    first = backfill.targeted_backfill(
        trading_date, trading_date, adapter=first_adapter
    )
    assert first["status"] == "failed"
    assert first_adapter.calls == 3
    assert first["metadata"]["attempts"] == {trading_date.isoformat(): 3}
    assert first["metadata"]["next_retry"]["dates"] == [trading_date.isoformat()]

    second_adapter = AlwaysFail()
    second = backfill.targeted_backfill(
        trading_date, trading_date, adapter=second_adapter
    )
    assert second["status"] == "failed"
    assert second_adapter.calls == 2
    assert second["metadata"]["attempts"] == {trading_date.isoformat(): 5}
    assert second["metadata"]["retry_exhausted_dates"] == [trading_date.isoformat()]
    assert second["metadata"]["next_retry"] is None

    third_adapter = AlwaysFail()
    third = backfill.targeted_backfill(
        trading_date, trading_date, adapter=third_adapter
    )
    assert third["id"] == second["id"]
    assert third_adapter.calls == 0


def test_failed_force_retry_does_not_overwrite_verified_row(backfill_env):
    trading_date = date(2026, 9, 4)
    good = _batch_for(trading_date, close=123.0)

    class GoodAdapter:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            return good

    first = pipeline.collect(trading_date, adapter=GoodAdapter())
    assert first["status"] == "success"

    class BadAdapter:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            raise sources.OfficialDataError("fixture retry exhausted")

    failed = pipeline.collect(trading_date, adapter=BadAdapter(), force=True)
    assert failed["status"] == "failed"
    with backfill_env() as db:
        instrument_id = db.scalar(
            select(Instrument.id).where(Instrument.symbol == "AAA")
        )
        row = db.scalar(
            select(MarketBar).where(
                MarketBar.instrument_id == instrument_id,
                MarketBar.trading_date == trading_date,
            )
        )
        assert row and row.close == 123.0


def test_scope_resolution_prioritizes_portfolio_watchlist_events_and_candidates(
    backfill_env,
):
    start = date(2026, 9, 1)
    end = date(2026, 9, 4)
    with backfill_env() as db:
        held = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="HLD",
            name="Held",
            instrument_type="stock",
            status="active",
        )
        watched = Instrument(
            market="TW",
            exchange="TPEx",
            symbol="WAT",
            name="Watched",
            instrument_type="stock",
            is_watchlisted=True,
            status="active",
        )
        evented = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="EVT",
            name="Event",
            instrument_type="stock",
            status="active",
        )
        candidate = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="CAN",
            name="Candidate",
            instrument_type="stock",
            status="active",
        )
        etf = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="ETF1",
            name="ETF",
            instrument_type="etf",
            etf_category="bond",
            status="active",
        )
        ipo = Instrument(
            market="TW",
            exchange="TPEx",
            symbol="IPO1",
            name="IPO",
            instrument_type="ipo",
            status="active",
        )
        db.add_all([held, watched, evented, candidate, etf, ipo])
        db.flush()
        db.add(PortfolioPosition(instrument_id=held.id, shares=10))
        db.add(
            Event(
                instrument_id=evented.id,
                event_date=end,
                event_type="official",
                title="Event",
            )
        )
        db.add(
            Signal(
                signal_key="candidate-signal",
                signal_date=end,
                instrument_id=candidate.id,
                status="observation",
            )
        )
        db.commit()

        info = backfill.resolve_backfill_scope(db, "priority", start, end)
        keys = set(info["target_keys"])
        assert ("TWSE", "HLD") in keys
        assert ("TPEx", "WAT") in keys
        assert ("TWSE", "EVT") in keys
        assert ("TWSE", "CAN") in keys
        assert info["target_type_counts"] == {"stock": 4}

        market_info = backfill.resolve_backfill_scope(db, "market", start, end)
        assert market_info["target_type_counts"] == {"etf": 1, "ipo": 1, "stock": 4}
        assert market_info["target_etf_categories"] == ["bond"]


def test_coverage_manifest_reports_events_memberships_and_stale_status(backfill_env):
    trading_date = date(2026, 9, 4)
    later_date = date(2026, 9, 7)
    with backfill_env() as db:
        taiex = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="TAIEX",
            name="TAIEX",
            instrument_type="index",
            status="active",
        )
        aaa = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="AAA",
            name="Alpha",
            instrument_type="stock",
            status="active",
        )
        group = ThemeGroup(
            id="official-industry-test",
            name="Industry: test",
            group_type="official_industry",
            active=True,
            name_status="verified",
        )
        db.add_all([taiex, aaa, group])
        db.flush()
        db.add(
            GroupMembership(
                group_id=group.id,
                instrument_id=aaa.id,
                valid_from=trading_date,
                source="official fixture",
            )
        )
        db.add_all(
            [
                MarketBar(
                    instrument_id=taiex.id,
                    trading_date=trading_date,
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    adj_close=100,
                    volume=0,
                    turnover=0,
                    source="fixture",
                ),
                MarketBar(
                    instrument_id=aaa.id,
                    trading_date=trading_date,
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    adj_close=100,
                    volume=100,
                    turnover=10000,
                    source="fixture",
                ),
                ChipSnapshot(
                    instrument_id=aaa.id,
                    trading_date=trading_date,
                    foreign_buy=1,
                    trust_buy=1,
                    dealer_buy=1,
                    margin_balance=10,
                    margin_change=1,
                    source="fixture",
                ),
                Event(
                    instrument_id=aaa.id,
                    event_date=trading_date,
                    event_type="official",
                    title="Fixture event",
                    source="official",
                ),
                CorporateAction(
                    instrument_id=aaa.id,
                    action_date=trading_date,
                    action_type="cash_dividend",
                    source="official",
                ),
            ]
        )
        db.commit()
        report = backfill.coverage_report(
            db,
            trading_date,
            later_date,
            target_keys={("TWSE", "AAA")},
        )

    assert report["date_coverage"][0]["status"] == "success"
    assert report["date_coverage"][0]["event_rows"] == 1
    assert report["date_coverage"][0]["corporate_action_rows"] == 1
    assert report["date_coverage"][0]["membership_instruments"] == 1
    assert report["date_coverage"][1]["status"] == "stale"
    row = report["instrument_coverage"][0]
    assert row["event_rows"] == 1
    assert row["corporate_action_rows"] == 1
    assert row["membership_days"] == 1
    assert report["summary"]["stale_dates"] == [later_date.isoformat()]


def test_backfill_status_and_coverage_api(backfill_env, monkeypatch):
    trading_date = date(2026, 9, 4)

    class GoodAdapter:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            return _batch_for(start)

    result = backfill.targeted_backfill(
        trading_date, trading_date, adapter=GoodAdapter()
    )
    with backfill_env() as db:
        factory = backfill_env
        # The API dependency is replaced below with the same isolated factory
        # used by the backfill worker; this avoids any production DB access.
        _ = factory

    with backfill_env() as db:

        def override_get_db():
            yield db

        monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
        app.dependency_overrides[api_module.get_db] = override_get_db
        try:
            with TestClient(app) as client:
                runs = client.get("/api/backfill-runs?page=1&page_size=10")
                coverage = client.get(
                    "/api/coverage?start_date=2026-09-04&end_date=2026-09-04&symbol=AAA"
                    "&include=instrument_coverage"
                )
        finally:
            app.dependency_overrides.pop(api_module.get_db, None)

    assert result["status"] == "success"
    assert runs.status_code == 200
    assert runs.json()["items"][0]["run_type"] == "backfill"
    assert coverage.status_code == 200
    assert coverage.json()["scope"] == "instrument_filter"
    assert coverage.json()["instrument_coverage"][0]["symbol"] == "AAA"


def test_official_snapshot_coverage_fallback_uses_raw_taiex_and_effective_gaps(
    backfill_env,
    monkeypatch,
):
    """An official one-day DB without a backfill manifest remains measurable."""

    as_of = date(2026, 9, 8)
    with backfill_env() as db:
        run = IngestionRun(
            run_type="collect",
            source="official",
            run_date=as_of,
            status="success",
            records=2,
            data_as_of=as_of.isoformat(),
            request_key="official-snapshot-only",
        )
        db.add(run)
        db.flush()
        payload = sources.capture_payload(
            "twse",
            "https://www.twse.com.tw/exchangeReport/MI_INDEX?date=20260908&type=ALLBUT0999",
            {
                "date": "20260908",
                "stat": "OK",
                "tables": [
                    {
                        "title": "115年09月08日 價格指數(臺灣證券交易所)",
                        "fields": ["指數", "收盤指數"],
                        "data": [
                            [
                                "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                                "47326.27",
                            ]
                        ],
                    }
                ],
            },
            as_of.isoformat(),
        )
        raw = RawPayload(
            ingestion_run_id=run.id,
            source=payload.source,
            endpoint=payload.endpoint,
            payload_path=str(payload.payload_path),
            sha256=payload.sha256,
            data_as_of=payload.data_as_of,
        )
        taiex = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="TAIEX",
            name="TAIEX",
            instrument_type="index",
            status="active",
        )
        stock = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="2330",
            name="Fixture stock",
            instrument_type="stock",
            status="active",
        )
        db.add_all([raw, taiex, stock])
        db.flush()
        db.add_all(
            [
                MarketBar(
                    instrument_id=stock.id,
                    trading_date=as_of,
                    open=100,
                    high=101,
                    low=99,
                    close=100,
                    adj_close=100,
                    volume=1000,
                    turnover=100000,
                    source="twse",
                    raw_payload_id=raw.id,
                ),
                ChipSnapshot(
                    instrument_id=stock.id,
                    trading_date=as_of,
                    foreign_buy=1,
                    trust_buy=2,
                    dealer_buy=3,
                    margin_balance=10,
                    margin_change=1,
                    source="twse",
                    raw_payload_id=raw.id,
                ),
            ]
        )
        db.commit()

    def override_get_db():
        with backfill_env() as db:
            yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    try:
        with TestClient(app) as client:
            coverage = client.get("/api/coverage")
            stock_detail = client.get("/api/stocks/TWSE/2330")
    finally:
        app.dependency_overrides.pop(api_module.get_db, None)

    assert coverage.status_code == 200
    report = coverage.json()
    assert report["session_basis"] == "official_snapshot"
    assert report["summary"]["coverage_status"] == "snapshot"
    assert report["summary"]["verified_taiex_sessions"] == 1
    assert report["summary"]["target_ohlcv_taiex_sessions"] == 65
    assert report["summary"]["target_met"] is False
    assert report["expected_dates"] == [as_of.isoformat()]
    assert len(report["date_coverage"]) == 1
    assert report["date_coverage"][0]["taiex_rows"] == 1

    assert stock_detail.status_code == 200
    stock_coverage = stock_detail.json()["coverage"]
    assert stock_coverage["verified_taiex_sessions"] == 1
    assert stock_coverage["effective_bar_sessions"] == 1
    assert stock_coverage["effective_chip_sessions"] == 1
    assert stock_coverage["missing_bars_to_20"] == 19
    assert stock_coverage["missing_bars_to_60"] == 59
    assert stock_coverage["missing_chips_to_20"] == 19


def test_coverage_without_verified_baseline_is_unknown_and_compact(
    backfill_env, monkeypatch
):
    with backfill_env() as db:
        run = IngestionRun(
            run_type="collect",
            source="official",
            run_date=date(2026, 9, 8),
            status="success",
            records=1,
            data_as_of="2026-09-08",
            request_key="official-no-index-fixture",
        )
        stock = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="NOBASE",
            name="No baseline",
            instrument_type="stock",
            status="active",
        )
        db.add_all([run, stock])
        db.flush()
        db.add(
            MarketBar(
                instrument_id=stock.id,
                trading_date=date(2026, 9, 8),
                open=10,
                high=11,
                low=9,
                close=10,
                adj_close=10,
                volume=1,
                turnover=10,
                source="official",
            )
        )
        db.commit()
        report = backfill.coverage_report(
            db,
            date(2026, 9, 8),
            date(2026, 9, 8),
            require_provenance=True,
            include_calendar_dates=False,
        )

    def override_get_db():
        with backfill_env() as db:
            yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/coverage")
    finally:
        app.dependency_overrides.pop(api_module.get_db, None)

    assert report["summary"]["coverage_status"] == "unknown"
    assert report["summary"]["instrument_count"] == 0
    assert report["summary"]["coverage_reason_counts"] == {}
    assert report["date_coverage"] == []
    assert response.status_code == 200
    assert response.json()["summary"]["coverage_status"] == "unknown"
    assert "instrument_coverage" not in response.json()
    assert response.json()["date_coverage"] == []


def test_snapshot_fallback_rejects_raw_payload_with_wrong_reported_date(backfill_env):
    as_of = date(2026, 9, 8)
    with backfill_env() as db:
        run = IngestionRun(
            run_type="collect",
            source="official",
            run_date=as_of,
            status="success",
            records=1,
            data_as_of=as_of.isoformat(),
            request_key="official-wrong-date-fixture",
        )
        db.add(run)
        db.flush()
        payload = sources.capture_payload(
            "twse",
            "https://www.twse.com.tw/exchangeReport/MI_INDEX?date=20260908&type=ALLBUT0999",
            {
                "date": "20260907",
                "stat": "OK",
                "tables": [
                    {
                        "fields": ["指數", "收盤指數"],
                        "data": [
                            [
                                "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                                "47326.27",
                            ]
                        ],
                    }
                ],
            },
            as_of.isoformat(),
        )
        db.add(
            RawPayload(
                ingestion_run_id=run.id,
                source=payload.source,
                endpoint=payload.endpoint,
                payload_path=str(payload.payload_path),
                sha256=payload.sha256,
                data_as_of=payload.data_as_of,
            )
        )
        db.commit()
        report = backfill.coverage_report(
            db,
            as_of,
            as_of,
            require_provenance=True,
            include_calendar_dates=False,
        )

    assert report["session_count"] == 0
    assert report["summary"]["coverage_status"] == "unknown"
    assert report["summary"]["instrument_count"] == 0


def test_a_backfill_run_is_stamped_with_the_clock(backfill_env, frozen_utcnow):
    """Timestamps the backfill run row takes (#376); see conftest `frozen_utcnow`."""

    trading_date = date(2026, 9, 4)
    first = frozen_utcnow.at
    inserted = []

    def note_insert(mapper, connection, run):
        if run.run_type == "backfill":
            inserted.append(run.started_at)

    class AlwaysFail:
        def fetch(self, start: date, end: date) -> sources.OfficialBatch:
            raise sources.OfficialDataError("fixture retry exhausted")

    def stamps() -> tuple:
        with backfill_env() as db:
            run = db.scalar(
                select(IngestionRun).where(IngestionRun.run_type == "backfill")
            )
            return run.started_at, run.finished_at

    event.listen(IngestionRun, "before_insert", note_insert)
    try:
        backfill.targeted_backfill(trading_date, trading_date, adapter=AlwaysFail())
    finally:
        event.remove(IngestionRun, "before_insert", note_insert)
    # The row is inserted with one reading of the clock and given a second before the
    # commit, so the insert is the only place the first reading shows.
    assert inserted == [first]
    assert stamps() == (first, first)

    later = first + timedelta(hours=3)
    frozen_utcnow.at = later
    backfill.targeted_backfill(trading_date, trading_date, adapter=AlwaysFail())
    assert stamps() == (later, later)


# Issue #479: run 2266's window (08/03~11/03) holds 67 weekdays and five
# official no-data weekdays; inside the 93-day cap it can never verify 65
# sessions.  The run metadata and /api/coverage must judge such a window by
# one rule (DATA_SOURCES, backfill target).  The fixture DB has no holiday
# schedule rows, so every holiday here is like 10/23 in production: not in
# the schedule, closed only by the official no-data answer.
_RUN_2266_START = date(2026, 8, 3)
_RUN_2266_END = date(2026, 11, 3)
_RUN_2266_HOLIDAYS = frozenset(
    {
        date(2026, 9, 25),
        date(2026, 9, 28),
        date(2026, 10, 9),
        date(2026, 10, 23),
        date(2026, 10, 26),
    }
)


class _WindowAdapter:
    """No-data for ``holidays``, a failure for ``failing``, else a session."""

    def __init__(self, holidays=frozenset(), failing=frozenset()):
        self.holidays = set(holidays)
        self.failing = set(failing)
        self.calls: list[date] = []

    def fetch(
        self, requested_start: date, requested_end: date
    ) -> sources.OfficialBatch:
        assert requested_start == requested_end
        self.calls.append(requested_start)
        if requested_start in self.failing:
            raise sources.OfficialDataError("fixture date unavailable")
        if requested_start in self.holidays:
            return _no_data_batch_for(requested_start)
        return _batch_for(requested_start)


def _coverage_via_api(backfill_env, monkeypatch) -> dict:
    """The coverage page's request: GET /api/coverage with no parameters."""

    def override_get_db():
        with backfill_env() as db:
            yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/coverage")
    finally:
        app.dependency_overrides.pop(api_module.get_db, None)
    assert response.status_code == 200
    return response.json()


def _coverage_summary_via_api(backfill_env, monkeypatch) -> dict:
    return _coverage_via_api(backfill_env, monkeypatch)["summary"]


def _run_target_flags(result: dict) -> dict:
    metadata = result["metadata"]
    return {
        "metadata": metadata["target_met"],
        "manifest": metadata["coverage_manifest_summary"]["target_met"],
        "coverage": metadata["coverage"]["target_met"],
    }


def test_target_met_when_window_holidays_leave_fewer_than_65_sessions(
    backfill_env, monkeypatch
):
    adapter = _WindowAdapter(holidays=_RUN_2266_HOLIDAYS)
    result = backfill.targeted_backfill(_RUN_2266_START, _RUN_2266_END, adapter=adapter)
    metadata = result["metadata"]
    assert len(metadata["requested_calendar_dates"]) == 67
    assert metadata["skipped_non_trading"] == sorted(
        day.isoformat() for day in _RUN_2266_HOLIDAYS
    )
    # Every weekday of the window is either a verified session or an explicit
    # official no-data day: nothing is missing, so the target is met.
    assert _run_target_flags(result) == {
        "metadata": True,
        "manifest": True,
        "coverage": True,
    }
    holidays = sorted(day.isoformat() for day in _RUN_2266_HOLIDAYS)
    assert metadata["target_sessions"] == 62
    assert metadata["confirmed_non_trading_dates"] == holidays
    assert metadata["coverage_manifest_summary"]["target_sessions"] == 62
    assert metadata["coverage_targets"]["ohlcv_taiex_sessions"] == 65
    assert metadata["extension_dates"] == []

    report = _coverage_via_api(backfill_env, monkeypatch)
    summary = report["summary"]
    # 08/02 (end - 93 days) is a Saturday: the same 67 weekdays.
    assert summary["requested_calendar_sessions"] == 67
    assert summary["target_ohlcv_taiex_cap"] == 65
    assert summary["target_ohlcv_taiex_sessions"] == 62
    assert summary["confirmed_non_trading_dates"] == holidays
    assert summary["target_met"] is True
    statuses = {item["date"]: item["status"] for item in report["date_coverage"]}
    assert {day: statuses[day] for day in holidays} == {
        day: "skipped_non_trading" for day in holidays
    }
    assert summary["skipped_non_trading_dates"] == holidays


def test_unconfirmed_same_day_no_data_is_not_a_closure(backfill_env, monkeypatch):
    """One same-day no-data answer stays missing until confirmed (catch-up rule)."""

    adapter = _WindowAdapter(holidays=_RUN_2266_HOLIDAYS)
    backfill.targeted_backfill(_RUN_2266_START, _RUN_2266_END, adapter=adapter)
    typhoon = date(2026, 10, 23)
    with backfill_env() as db:
        run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.run_type == "collect", IngestionRun.run_date == typhoon
            )
        )
        assert run.status == "skipped"
        # Answered at 18:00 Taipei of that day, and nothing asked again.
        run.started_at = run.finished_at = datetime(2026, 10, 23, 10, 0)
        db.commit()

    report = _coverage_via_api(backfill_env, monkeypatch)
    summary = report["summary"]
    assert typhoon.isoformat() not in summary["confirmed_non_trading_dates"]
    assert summary["target_ohlcv_taiex_sessions"] == 63
    assert summary["target_met"] is False
    statuses = {item["date"]: item["status"] for item in report["date_coverage"]}
    assert statuses[typhoon.isoformat()] != "skipped_non_trading"

    # The daily's confirmation (23:00 asked again: non_trading_day) closes it.
    with backfill_env() as db:
        db.add(
            ScheduleRun(
                job="daily",
                target_date=typhoon,
                status="non_trading_day",
                started_at=datetime(2026, 10, 23, 15, 0),
                finished_at=datetime(2026, 10, 23, 15, 1),
            )
        )
        db.commit()
    summary = _coverage_summary_via_api(backfill_env, monkeypatch)
    assert typhoon.isoformat() in summary["confirmed_non_trading_dates"]
    assert summary["target_ohlcv_taiex_sessions"] == 62
    assert summary["target_met"] is True


def test_target_met_when_window_has_no_holidays(backfill_env, monkeypatch):
    start, end = date(2026, 6, 8), date(2026, 9, 8)
    result = backfill.targeted_backfill(start, end, adapter=_WindowAdapter())
    metadata = result["metadata"]
    assert len(metadata["verified_trading_sessions"]) == 67
    assert metadata["extension_dates"] == []
    assert _run_target_flags(result) == {
        "metadata": True,
        "manifest": True,
        "coverage": True,
    }
    assert _coverage_summary_via_api(backfill_env, monkeypatch)["target_met"] is True


def test_target_not_met_when_a_trading_day_is_unverified(backfill_env, monkeypatch):
    missing = date(2026, 10, 14)
    adapter = _WindowAdapter(holidays=_RUN_2266_HOLIDAYS, failing={missing})
    result = backfill.targeted_backfill(_RUN_2266_START, _RUN_2266_END, adapter=adapter)
    metadata = result["metadata"]
    assert metadata["failed_dates"] == [missing.isoformat()]
    # A failed weekday is not a holiday: it stays missing and the target
    # stays unmet, in the run and on the coverage page.
    assert _run_target_flags(result) == {
        "metadata": False,
        "manifest": False,
        "coverage": False,
    }
    assert _coverage_summary_via_api(backfill_env, monkeypatch)["target_met"] is False


def test_collect_states_reads_the_catchup_rule_without_whole_metadata(backfill_env):
    """``app.coverage.collect_states`` per weekday, NaN metadata included (#479)."""

    from app.coverage import collect_states

    monday = date(2026, 10, 19)
    days = [monday + timedelta(days=offset) for offset in range(5)]
    after_day = datetime(2026, 10, 31, 12, 0)
    same_day = datetime(2026, 10, 23, 10, 0)  # 18:00 Taipei of 10/23
    with backfill_env() as db:
        db.add_all(
            [
                # json.dumps writes NaN; SQLite 3.40 json_extract refuses it.
                IngestionRun(
                    run_type="collect",
                    source="official",
                    run_date=days[0],
                    status="success",
                    records=2,
                    metadata_json={"taiex_records": 1, "ratio": float("nan")},
                ),
                IngestionRun(
                    run_type="collect",
                    source="official",
                    run_date=days[1],
                    status="success",
                    records=2,
                    metadata_json={"taiex_records": 0},
                ),
                IngestionRun(
                    run_type="collect",
                    source="official",
                    run_date=days[2],
                    status="skipped",
                    records=0,
                    started_at=after_day,
                    finished_at=after_day,
                ),
                IngestionRun(
                    run_type="collect",
                    source="official",
                    run_date=days[4],
                    status="skipped",
                    records=0,
                    started_at=same_day,
                    finished_at=same_day,
                ),
            ]
        )
        db.commit()
        states = collect_states(db, monday, monday + timedelta(days=6))
    assert states == {
        days[0]: "complete",
        days[1]: "missing",  # a success without a TAIEX row
        days[2]: "non_trading",  # no-data answered after the day ended
        days[3]: "missing",  # never collected
        days[4]: "missing",  # one same-day no-data, unconfirmed
    }


def test_targeted_backfill_defaults_to_the_historical_adapter(
    backfill_env, monkeypatch
):
    """Issue #579: a backfill range that contains today reads the website reports.

    The snapshot adapter would read today's TPEx OpenAPI tables (and the other
    current-only feeds); backfill uses the historical one, like chunked_backfill
    and catch-up.
    """

    built: list[dict] = []

    class Recorder:
        def __init__(self, **kwargs):
            built.append(kwargs)
            self.tpex = sources.TpexAdapter(
                snapshot_feeds=kwargs.get("snapshot_feeds", True),
                today=lambda: date(2026, 9, 8),
            )

        def fetch(self, start, end):
            assert self.tpex.current_session(start, end) is None
            return _batch_for(start)

    monkeypatch.setattr(backfill, "OfficialMarketDataAdapter", Recorder)
    day = date(2026, 9, 8)
    result = backfill.targeted_backfill(day, day)
    assert built == [{"snapshot_feeds": False}]
    assert result["status"] in {"success", "partial"}


@contextmanager
def _whole_database_checks(engine) -> Iterator[list[str]]:
    """Every ``PRAGMA integrity_check`` the engine sends inside the block."""

    seen: list[str] = []

    def _trace(_conn, _cursor, statement, *_args) -> None:
        if "integrity_check" in statement.lower():
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", _trace)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", _trace)


def test_backfill_at_the_code_head_skips_the_whole_database_check(
    backfill_env, monkeypatch
):
    """Issue #722: each month's backfill ran init_db's integrity_check twice.

    ``PRAGMA integrity_check`` walks every page, so on the research database
    the startup grew with the history (80 to 147 s, then 360 to 470 s at
    4.8 GB).  At the code head the backfill skips it: what is left of the
    startup does not read the whole database.  A database behind the head
    still migrates with the checks.
    """

    import app.db as db_module

    engine = backfill_env.kw["bind"]
    migrated: list[str] = []

    def migrate() -> None:
        migrated.append("init_db")
        upgrade_database(engine)

    monkeypatch.setattr(pipeline, "init_db", migrate)
    saturday, sunday = date(2026, 11, 14), date(2026, 11, 15)
    with _whole_database_checks(engine) as checks:
        assert backfill.targeted_backfill(saturday, sunday)["status"] == "skipped"
    assert checks == [] and migrated == []

    # One revision ahead in the code: the database is behind and migrates.
    monkeypatch.setattr(
        db_module, "REVISIONS", (*db_module.REVISIONS, "9999_not_applied")
    )
    with _whole_database_checks(engine) as checks:
        backfill.targeted_backfill(saturday, sunday, force=True)
    assert migrated == ["init_db"] and len(checks) >= 1


# Weekend sessions (Issue #790): 2012-12-22 is a Saturday the FMTQIK table
# lists; 2012-12-23 (Sunday) and 2012-12-29 (Saturday) are not sessions.
LISTED_SATURDAY = date(2012, 12, 22)


class _RecordingAdapter:
    def __init__(self) -> None:
        self.calls: list[tuple[date, date]] = []

    def fetch(self, start: date, end: date) -> sources.OfficialBatch:
        self.calls.append((start, end))
        return _batch_for(end)


def test_calendar_dates_add_only_listed_weekend_sessions():
    # Before #790 the list skipped 2012-12-22.
    assert backfill.calendar_weekday_dates(date(2012, 12, 21), date(2012, 12, 30)) == [
        date(2012, 12, 21),
        LISTED_SATURDAY,
        date(2012, 12, 24),
        date(2012, 12, 25),
        date(2012, 12, 26),
        date(2012, 12, 27),
        date(2012, 12, 28),
    ]
    assert backfill.calendar_weekday_dates(LISTED_SATURDAY, LISTED_SATURDAY) == [
        LISTED_SATURDAY
    ]
    assert backfill.calendar_weekday_dates(date(2012, 12, 29), date(2012, 12, 30)) == []
    assert LISTED_SATURDAY in backfill._extension_candidate_dates(
        date(2012, 12, 24), date(2013, 3, 22)
    )
    extension = backfill._extension_candidate_dates(date(2013, 1, 2), date(2013, 3, 29))
    assert date(2012, 12, 29) not in extension and date(2012, 12, 30) not in extension


def test_weekday_ranges_request_the_same_dates_as_before():
    for start, end in (
        (date(2026, 6, 10), date(2026, 9, 8)),
        (date(2013, 10, 1), date(2013, 12, 31)),
    ):
        expected = [
            start + timedelta(days=offset)
            for offset in range((end - start).days + 1)
            if (start + timedelta(days=offset)).weekday() < 5
        ]
        assert backfill.calendar_weekday_dates(start, end) == expected
        lower = end - timedelta(days=backfill.OFFICIAL_MAX_BACKFILL_DAYS)
        assert backfill._extension_candidate_dates(start, end) == [
            start - timedelta(days=offset)
            for offset in range(1, (start - lower).days + 1)
            if (start - timedelta(days=offset)).weekday() < 5
        ]


def test_backfill_sends_the_listed_saturday_and_not_other_weekends(backfill_env):
    adapter = _RecordingAdapter()
    result = backfill.targeted_backfill(
        date(2012, 12, 21), date(2012, 12, 30), adapter=adapter
    )
    # Old code: (2012-12-22, 2012-12-22) was never sent.
    assert [call[1] for call in adapter.calls] == [
        date(2012, 12, 21),
        LISTED_SATURDAY,
        date(2012, 12, 24),
        date(2012, 12, 25),
        date(2012, 12, 26),
        date(2012, 12, 27),
        date(2012, 12, 28),
    ]
    assert all(start == end for start, end in adapter.calls)
    assert result["request_key"] == "official-backfill:v1:market:2012-12-21:2012-12-30"
    assert "2012-12-22" in result["metadata"]["verified_trading_sessions"]
    with backfill_env() as db:
        keys = set(
            db.scalars(
                select(IngestionRun.request_key).where(
                    IngestionRun.run_type == "collect"
                )
            )
        )
    assert "official-ohlcv:2012-12-22:2012-12-22" in keys
    assert not any("2012-12-23" in key or "2012-12-29" in key for key in keys)


def test_weekday_backfill_collect_keys_are_unchanged(backfill_env):
    adapter = _RecordingAdapter()
    backfill.targeted_backfill(date(2026, 9, 3), date(2026, 9, 8), adapter=adapter)
    assert adapter.calls == [
        (day, day)
        for day in (
            date(2026, 9, 3),
            date(2026, 9, 4),
            date(2026, 9, 7),
            date(2026, 9, 8),
        )
    ]
    with backfill_env() as db:
        keys = sorted(
            db.scalars(
                select(IngestionRun.request_key).where(
                    IngestionRun.run_type == "collect"
                )
            )
        )
    assert keys == [
        "official-ohlcv:2026-09-03:2026-09-03",
        "official-ohlcv:2026-09-04:2026-09-04",
        "official-ohlcv:2026-09-07:2026-09-07",
        "official-ohlcv:2026-09-08:2026-09-08",
    ]


@pytest.mark.parametrize(
    ("requested", "score_date"),
    [
        # Old code collected 2012-12-21 here (red before #790).
        (LISTED_SATURDAY, LISTED_SATURDAY),
        (date(2012, 12, 23), date(2012, 12, 21)),
        (date(2012, 12, 29), date(2012, 12, 28)),
        (date(2012, 12, 30), date(2012, 12, 28)),
        (date(2012, 12, 26), date(2012, 12, 26)),
    ],
)
def test_collect_keeps_a_listed_weekend_session(backfill_env, requested, score_date):
    adapter = _RecordingAdapter()
    result = pipeline.collect(requested, adapter=adapter)
    assert adapter.calls == [(score_date, score_date)]
    assert result["date"] == score_date.isoformat()
    with backfill_env() as db:
        assert (
            db.scalar(
                select(IngestionRun.request_key).where(
                    IngestionRun.run_type == "collect"
                )
            )
            == f"official-ohlcv:{score_date.isoformat()}:{score_date.isoformat()}"
        )
