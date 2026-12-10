"""``instrument`` quality rows are written only when the state changes (#1442).

Every collect used to add one ``data_quality`` row per instrument and session,
about 2,400 a day, though readers take only the newest row on or before a date
(``app.decision``, the stock detail of ``app.api``).  The same collects are run
with the old writer (one row a day) and the new one; every reader gives the
same answer on every date, and the new database keeps only the days a state
began.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import worker.pipeline as pipeline
import worker.sources as sources
from app import api, decision
from app.db import Base, enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import DataQuality, Instrument

TODAY = date(2026, 11, 20)  # a Friday
# Which symbols have a quote on each session; the others are "missing".
QUOTES = {
    date(2026, 11, 16): {"1101", "2330"},
    date(2026, 11, 17): {"1101", "2330"},
    date(2026, 11, 18): {"1101"},
    date(2026, 11, 19): {"1101"},
    date(2026, 11, 20): {"1101", "2330"},
}
SYMBOLS = ("1101", "2330")
# TAIEX is an instrument of the batch too, with a bar every session.
KEYS = ("TWSE:1101", "TWSE:2330", "TWSE:TAIEX")


class _Adapter:
    def __init__(self, batch):
        self.batch = batch

    def fetch(self, start, end):
        return self.batch


def _batch(day: date, quotes: frozenset[str] | set[str]) -> sources.OfficialBatch:
    capture = sources.capture_payload(
        "twse",
        sources.TWSE_LISTED_ENDPOINT,
        {"fixture": day.isoformat()},
        day.isoformat(),
        collected_at=datetime(day.year, day.month, day.day, 10, 0),
    )

    def bar(symbol: str) -> sources.BarRecord:
        return sources.BarRecord(
            symbol=symbol,
            trading_date=day,
            open=10,
            high=11,
            low=9,
            close=10.5,
            volume=1000,
            turnover=10500,
            exchange="TWSE",
            source="twse_index" if symbol == "TAIEX" else "twse",
            data_as_of=day.isoformat(),
            payload_sha256=capture.sha256,
            turnover_status="available",
        )

    return sources.OfficialBatch(
        instruments=[
            sources.InstrumentRecord(
                "TAIEX", "TAIEX", exchange="TWSE", instrument_type="index"
            ),
            *(
                sources.InstrumentRecord(
                    symbol,
                    f"{symbol} official",
                    exchange="TWSE",
                    instrument_type="stock",
                    industry="01",
                    payload_sha256=capture.sha256,
                )
                for symbol in SYMBOLS
            ),
        ],
        bars=[bar("TAIEX"), *(bar(symbol) for symbol in sorted(quotes))],
        payloads=[capture],
        data_as_of=day.isoformat(),
        snapshot_feeds=False,
    )


def _old_writer(db, entity_key, as_of_date, status, missing, checks, source, **_):
    """The writer before #1442: one row per instrument and session."""

    pipeline._upsert_quality(
        db, "instrument", entity_key, as_of_date, status, missing, checks, source
    )
    return True


def _collect_all(tmp_path, monkeypatch, name: str, *, old: bool, runs=None):
    """Collect each ``(day, quotes, force)`` of ``runs`` in order (default: the
    sessions of ``QUOTES`` in date order)."""

    if runs is None:
        runs = [(day, QUOTES[day], False) for day in sorted(QUOTES)]
    engine = create_engine(f"sqlite:///{tmp_path / name}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "SessionLocal", factory)
        patch.setattr(pipeline, "init_db", lambda: None)
        patch.setattr(pipeline, "taipei_today", lambda: TODAY)
        patch.setattr(sources, "RAW_DIR", tmp_path / f"raw-{name}")
        if old:
            patch.setattr(pipeline, "_record_instrument_quality", _old_writer)
        for day, quotes, force in runs:
            result = pipeline.collect(
                day, adapter=_Adapter(_batch(day, quotes)), force=force
            )
            assert result["status"] == "success", result
            assert not result.get("idempotent_reuse"), result
    return engine, factory


def _rows(factory) -> list[tuple[str, date, str, list[str]]]:
    with factory() as db:
        return [
            (row.entity_key, row.as_of_date, row.status, row.missing_fields_json)
            for row in db.scalars(
                select(DataQuality)
                .where(DataQuality.entity_type == "instrument")
                .order_by(DataQuality.entity_key, DataQuality.as_of_date)
            )
        ]


def _strip_times(value: Any) -> Any:
    """Drop the clock fields a request stamps; they differ between two runs."""

    if isinstance(value, dict):
        return {
            key: _strip_times(item)
            for key, item in value.items()
            if key
            not in {
                "generated_at",
                "response_generated_at",
                "checked_at",
                "product_time",
            }
        }
    if isinstance(value, list):
        return [_strip_times(item) for item in value]
    return value


def _differences(left: Any, right: Any, path: str = "") -> list[str]:
    """The paths where two readings differ, with both values."""

    if isinstance(left, dict) and isinstance(right, dict):
        found = []
        for key in sorted(set(left) | set(right), key=str):
            found += _differences(
                left.get(key, "<absent>"), right.get(key, "<absent>"), f"{path}.{key}"
            )
        return found
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        found = []
        for index, (a, b) in enumerate(zip(left, right)):
            found += _differences(a, b, f"{path}[{index}]")
        return found
    return [] if left == right else [f"{path}: {left!r} != {right!r}"]


def _readings(factory, day: date) -> dict[str, Any]:
    """What decision and the stock detail say about each symbol on ``day``."""

    found = {}
    with factory() as db:
        for symbol in SYMBOLS:
            instrument = db.scalar(
                select(Instrument).where(Instrument.symbol == symbol)
            )
            summary = decision.build_decision_summary(db, instrument, day)
            db.info.pop("_decision_contexts", None)
            blockers = decision._quality_blockers(db, instrument, day)
            payload = api._instrument_payload(
                db,
                instrument,
                day,
                decision=summary,
                include=frozenset(),
                rows=20,
            )
            newest = payload["data_quality"][0]
            found[symbol] = {
                "decision": _strip_times(summary),
                "quality_blockers": blockers,
                "quality_summary": _strip_times(payload["quality_summary"]),
                "newest_quality": (newest["status"], newest["missing_fields"]),
            }
    return found


def test_only_state_changes_are_written_and_readers_answer_as_before(
    tmp_path, monkeypatch
):
    old_engine, old = _collect_all(tmp_path, monkeypatch, "old.db", old=True)
    new_engine, new = _collect_all(tmp_path, monkeypatch, "new.db", old=False)
    try:
        days = sorted(QUOTES)
        # The old writer: every session of every symbol.
        assert len(_rows(old)) == len(days) * len(KEYS)
        # The new one: the first session, then only the days the state changed.
        assert [(key, day, status) for key, day, status, _ in _rows(new)] == [
            ("TWSE:1101", days[0], "complete"),
            ("TWSE:2330", days[0], "complete"),
            ("TWSE:2330", date(2026, 11, 18), "missing"),
            ("TWSE:2330", date(2026, 11, 20), "complete"),
            ("TWSE:TAIEX", days[0], "complete"),
        ]
        for day in days:
            assert _differences(_readings(new, day), _readings(old, day)) == [], day
    finally:
        old_engine.dispose()
        new_engine.dispose()


BOTH = {"1101", "2330"}
ONLY_1101 = {"1101"}
D16, D17, D18, D19, D20 = sorted(QUOTES)


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param(
            # A failed 11-17 collect caught up on 11-19, after 11-18 and 11-19;
            # 2330 has no bar on 11-17 (#1442 review 7582922298, 必修 1).
            [
                (D16, BOTH, False),
                (D18, BOTH, False),
                (D19, BOTH, False),
                (D17, ONLY_1101, False),
                (D20, BOTH, False),
            ],
            id="catch_up_of_an_older_date",
        ),
        pytest.param(
            # 2330 missing 11-16..11-19, then 11-16 re-run with its bar.
            [
                (D16, ONLY_1101, False),
                (D17, ONLY_1101, False),
                (D18, ONLY_1101, False),
                (D19, ONLY_1101, False),
                (D20, BOTH, False),
                (D16, BOTH, True),
            ],
            id="re_run_of_a_date",
        ),
        pytest.param(
            # A catch-up between two stored rows, and one right before a row.
            [
                (D16, BOTH, False),
                (D18, ONLY_1101, False),
                (D20, BOTH, False),
                (D19, BOTH, False),
                (D17, ONLY_1101, False),
            ],
            id="catch_ups_next_to_rows",
        ),
    ],
)
def test_out_of_order_writes_leave_every_later_date_reading_as_before(
    tmp_path, monkeypatch, runs
):
    old_engine, old = _collect_all(tmp_path, monkeypatch, "old.db", old=True, runs=runs)
    new_engine, new = _collect_all(
        tmp_path, monkeypatch, "new.db", old=False, runs=runs
    )
    try:
        assert len(_rows(new)) < len(_rows(old))
        for day in sorted(QUOTES):
            assert _differences(_readings(new, day), _readings(old, day)) == [], day
    finally:
        old_engine.dispose()
        new_engine.dispose()


def test_a_rerun_of_a_date_updates_its_row_and_an_old_date_inserts_a_change():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    key = "TWSE:1101"
    write = pipeline._record_instrument_quality
    try:
        with sessionmaker(bind=engine, autoflush=False)() as db:
            assert write(db, key, date(2026, 11, 16), "complete", [], {"a": 1}, "twse")
            db.flush()
            # Same state later: nothing written.
            assert not write(db, key, date(2026, 11, 17), "complete", [], {}, "twse")
            # A different source is a different state.
            assert write(db, key, date(2026, 11, 18), "complete", [], {}, "tpex")
            db.flush()
            # A re-run of a stored date updates that row in place.
            assert write(
                db, key, date(2026, 11, 18), "missing", ["ohlcv"], {"b": 2}, "twse"
            )
            db.flush()
            # A backfill of an older date with another state inserts its row.
            assert write(db, key, date(2026, 11, 10), "missing", ["ohlcv"], {}, "twse")
            db.flush()
            rows = db.execute(
                select(
                    DataQuality.as_of_date,
                    DataQuality.status,
                    DataQuality.missing_fields_json,
                    DataQuality.source,
                    DataQuality.checks_json,
                ).order_by(DataQuality.as_of_date)
            ).all()
            assert [tuple(row) for row in rows] == [
                (date(2026, 11, 10), "missing", ["ohlcv"], "twse", {}),
                (date(2026, 11, 16), "complete", [], "twse", {"a": 1}),
                (date(2026, 11, 18), "missing", ["ohlcv"], "twse", {"b": 2}),
            ]
            assert db.scalar(select(func.count(DataQuality.id))) == 3
    finally:
        engine.dispose()


@pytest.mark.parametrize("status", ["missing", "partial"])
def test_other_entity_types_still_write_every_day(status):
    """Only ``instrument`` rows changed; ``_upsert_quality`` keeps a row a day."""

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with sessionmaker(bind=engine, autoflush=False)() as db:
            for day in (date(2026, 11, 16), date(2026, 11, 17)):
                pipeline._upsert_quality(
                    db, "chip_snapshots", "TWSE", day, status, ["x"], {}, "twse"
                )
                db.flush()
            assert db.scalar(select(func.count(DataQuality.id))) == 2
    finally:
        engine.dispose()
