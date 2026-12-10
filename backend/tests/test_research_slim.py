"""``worker.cli research-slim``: the one-time research DB deletes (#1442)."""

from __future__ import annotations

import json
import sqlite3
from datetime import date

import pytest
from sqlalchemy import create_engine, desc, event, func, select
from sqlalchemy.orm import sessionmaker

from app.db import Base, enable_sqlite_foreign_keys
from app.models import (
    CandidateRun,
    DailyCandidate,
    DataQuality,
    Instrument,
    MarketBar,
    Signal,
    SignalEvaluation,
    SignalSettlement,
    StrategyLevel,
    TechnicalFeature,
    TechnicalIndicator,
)
from worker import research_slim
from worker.quarterly_xbrl import MARKER_NAME, MARKER_PURPOSE

DAYS = [date(2026, 11, day) for day in (16, 17, 18, 19, 20)]
TEMPORARY_PREFIX = research_slim.TEMPORARY_INDEX_PREFIX
# No index of the models starts with daily_candidates.signal_id (#1442 review).
TEMPORARY = [f"{TEMPORARY_PREFIX}daily_candidates_signal_id"]


def _index_names(path, prefix: str) -> list[str]:
    with sqlite3.connect(path) as connection:
        return [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'index' AND name LIKE ?",
                (prefix + "%",),
            )
        ]


# (key, status per day): 1101 never changes; 2330 goes missing and back.
STATES = {
    "TWSE:1101": ["complete"] * 5,
    "TWSE:2330": ["complete", "complete", "missing", "missing", "complete"],
}


@pytest.fixture
def research_db(tmp_path):
    path = tmp_path / "stock.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        instrument = Instrument(
            market="TW",
            exchange="TWSE",
            symbol="1101",
            name="fixture",
            instrument_type="stock",
            status="active",
        )
        db.add(instrument)
        db.flush()
        db.add(
            MarketBar(
                instrument_id=instrument.id,
                trading_date=DAYS[0],
                open=1,
                high=1,
                low=1,
                close=1,
                adj_close=1,
                volume=1,
                turnover=1,
                source="twse",
            )
        )
        signals = {}
        for key in ("backtest-7-a", "backtest-7-b", "daily-a", "daily-b", "daily-c"):
            signal = Signal(
                signal_key=key,
                signal_date=DAYS[0],
                instrument_id=instrument.id,
            )
            db.add(signal)
            db.flush()
            signals[key] = signal
            db.add(SignalEvaluation(signal_id=signal.id, session_date=DAYS[1]))
            db.add(SignalSettlement(signal_id=signal.id, settlement_date=DAYS[2]))
            db.add(
                StrategyLevel(
                    signal_id=signal.id,
                    levels_version="v1",
                    availability="available",
                    price_basis="raw",
                )
            )
        run = CandidateRun(trading_date=DAYS[0], score_version="v")
        db.add(run)
        db.flush()
        # daily-c is a candidate: it stays, with its settlement and levels.
        db.add(
            DailyCandidate(
                candidate_run_id=run.id,
                trading_date=DAYS[0],
                instrument_id=instrument.id,
                signal_id=signals["daily-c"].id,
                strategy="fixture",
                score_version="v",
                total_score=1,
                weight_coverage=1,
                rank=1,
                data_as_of=DAYS[0],
            )
        )
        for day in DAYS:
            db.add(TechnicalFeature(instrument_id=instrument.id, trading_date=day))
            db.add(
                TechnicalIndicator(
                    instrument_id=instrument.id,
                    trading_date=day,
                    formula_version="f",
                    price_basis="raw",
                    bar_count=1,
                )
            )
        for key, statuses in STATES.items():
            for day, status in zip(DAYS, statuses):
                db.add(
                    DataQuality(
                        entity_type="instrument",
                        entity_key=key,
                        as_of_date=day,
                        status=status,
                        missing_fields_json=[] if status == "complete" else ["ohlcv"],
                        checks_json={"backfill_start": day.isoformat()},
                        source="twse",
                    )
                )
                # Another entity type keeps every day.
                db.add(
                    DataQuality(
                        entity_type="instrument_status",
                        entity_key=key,
                        as_of_date=day,
                        status="active",
                        missing_fields_json=[],
                        checks_json={},
                    )
                )
        db.commit()
    (tmp_path / MARKER_NAME).write_text(
        json.dumps({"purpose": MARKER_PURPOSE}), encoding="utf-8"
    )
    yield engine, path
    engine.dispose()


def _newest_on_or_before(db, key: str, day: date) -> tuple[str, list[str]]:
    row = db.scalar(
        select(DataQuality)
        .where(
            DataQuality.entity_type == "instrument",
            DataQuality.entity_key == key,
            DataQuality.as_of_date <= day,
        )
        .order_by(desc(DataQuality.as_of_date), desc(DataQuality.id))
        .limit(1)
    )
    return row.status, row.missing_fields_json


def _readings(engine) -> dict:
    with sessionmaker(bind=engine)() as db:
        return {
            (key, day): _newest_on_or_before(db, key, day)
            for key in STATES
            for day in DAYS
        }


def _count(engine, model, *where) -> int:
    with sessionmaker(bind=engine)() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


def test_the_dry_run_counts_and_changes_nothing(research_db):
    engine, path = research_db
    before = path.read_bytes()
    result = research_slim.slim(engine, dry_run=True)
    assert result["status"] == "dry_run"
    assert result["before"] == {
        "data_quality_instrument_rows": 10,
        "data_quality_instrument_keys": 2,
        # 1101: four repeats; 2330: 11-17 and 11-19.
        "data_quality_repeated_rows": 6,
        "rows": {
            "signal_evaluations": 5,
            "technical_features": 5,
            "technical_indicators": 5,
        },
        "signals": 5,
        "signals_to_delete": 2,
        "signals_kept_referenced": {"daily_candidates": 1, "tracking_plans": 0},
        "referring_rows": {"daily_candidates": 1, "tracking_plans": 0},
        "temporary_indexes": TEMPORARY,
    }
    assert result["existing_foreign_key_violations"] == {"count": 0, "first": []}
    engine.dispose()
    assert path.read_bytes() == before


def test_the_slim_deletes_in_batches_and_readers_answer_as_before(research_db):
    engine, path = research_db
    readings = _readings(engine)
    progress = []

    result = research_slim.slim(engine, batch=2, progress=progress.append)

    assert result["status"] == "success", result
    assert result["foreign_key_violations"] == {"count": 0, "first": []}
    assert result["temporary_indexes"] == TEMPORARY
    # Made for the signal deletes, gone after them.
    created = [item["temporary_index"] for item in progress if item.get("created")]
    dropped = [item["temporary_index"] for item in progress if item.get("dropped")]
    assert created == dropped == TEMPORARY
    assert _index_names(path, TEMPORARY_PREFIX) == []
    assert result["deleted"] == {
        "signal_evaluations": 5,
        "signals": {
            "signal_evaluations": 0,
            "signal_settlements": 2,
            "strategy_levels": 2,
            "signals": 2,
        },
        "technical_features": 5,
        "technical_indicators": 5,
        "data_quality": {"keys": 2, "deleted": 6},
    }
    # Batches of two: more than one commit for five rows.
    assert sum(item.get("table") == "technical_features" for item in progress) == 3
    assert _readings(engine) == readings
    with sessionmaker(bind=engine)() as db:
        kept = db.execute(
            select(DataQuality.entity_key, DataQuality.as_of_date)
            .where(DataQuality.entity_type == "instrument")
            .order_by(DataQuality.entity_key, DataQuality.as_of_date)
        ).all()
        assert [tuple(row) for row in kept] == [
            ("TWSE:1101", DAYS[0]),
            ("TWSE:2330", DAYS[0]),
            ("TWSE:2330", DAYS[2]),
            ("TWSE:2330", DAYS[4]),
        ]
        assert sorted(db.scalars(select(Signal.signal_key))) == [
            "backtest-7-a",
            "backtest-7-b",
            "daily-c",
        ]
    for model in (SignalEvaluation, TechnicalFeature, TechnicalIndicator):
        assert _count(engine, model) == 0
    # The backtest signals and the candidate keep their settlements and levels.
    assert _count(engine, SignalSettlement) == 3
    assert _count(engine, StrategyLevel) == 3
    # Rows outside the scope are untouched.
    assert _count(engine, MarketBar) == 1
    assert _count(engine, DataQuality, DataQuality.entity_type != "instrument") == 10
    with sqlite3.connect(path) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    again = research_slim.slim(engine, batch=2)
    assert again["status"] == "success"
    assert again["deleted"]["data_quality"]["deleted"] == 0
    assert again["deleted"]["signals"]["signals"] == 0
    assert again["after"] == result["after"]


def test_a_leftover_temporary_index_is_dropped_and_old_violations_do_not_fail(
    research_db,
):
    engine, path = research_db
    with sqlite3.connect(path) as connection:
        # An interrupted run's index, and a candidate whose signal is gone.
        connection.execute(
            f'CREATE INDEX "{TEMPORARY[0]}" ON daily_candidates(signal_id)'
        )
        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("UPDATE daily_candidates SET signal_id = 999")
        connection.commit()
    dry = research_slim.slim(engine, dry_run=True)
    assert dry["before"]["temporary_indexes"] == TEMPORARY
    assert dry["existing_foreign_key_violations"]["count"] == 1

    result = research_slim.slim(engine, batch=2)

    assert result["status"] == "success", result
    assert result["existing_foreign_key_violations"]["count"] == 1
    assert result["foreign_key_violations"] == {"count": 0, "first": []}
    assert _index_names(path, TEMPORARY_PREFIX) == []


def test_the_signal_deletes_split_their_id_lists(research_db, monkeypatch):
    engine, _path = research_db
    monkeypatch.setattr(research_slim, "IDS_PER_STATEMENT", 1)
    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("DELETE FROM signals WHERE id IN"):
            statements.append(len(parameters))

    result = research_slim.slim(engine, batch=50)
    assert result["deleted"]["signals"]["signals"] == 2
    # One batch of two ids, one statement per id.
    assert statements == [1, 1]


def test_off_the_research_database_it_is_refused(tmp_path):
    path = tmp_path / "stock.db"
    sqlite3.connect(path).close()
    result = research_slim.run_research_slim(db_path=path)
    assert result["status"] == "refused"
    assert "research marker" in result["error"]


def test_the_cli_refuses_without_the_marker_before_maintenance(
    tmp_path, monkeypatch, capsys
):
    import sys

    import worker.cli as cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    monkeypatch.setattr(sys, "argv", ["worker.cli", "research-slim"])
    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "refused"
    assert not (tmp_path / "locks").exists()


def test_the_cli_holds_maintenance_only_when_it_writes():
    import argparse

    import worker.cli as cli

    write = argparse.Namespace(command="research-slim", dry_run=False)
    count = argparse.Namespace(command="research-slim", dry_run=True)
    assert cli.maintenance_guarded(write) == "research-slim"
    assert cli.maintenance_guarded(count) is None
    assert "research-slim" in cli.DAILY_WINDOW_REFUSED


def test_a_table_something_refers_to_is_not_cleared(research_db):
    """A table that something refers to is not cleared; nothing is deleted."""

    engine, _ = research_db
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE feature_notes (id INTEGER PRIMARY KEY, feature_id INTEGER "
            "REFERENCES technical_features(id))"
        )
    result = research_slim.slim(engine)
    assert result["status"] == "refused"
    assert _count(engine, TechnicalFeature) == 5
    assert _count(engine, SignalEvaluation) == 5
