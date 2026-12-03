"""0054 (#1148): tracking plans that copy an AI list pick, and the open checks table.

The rebuild of ``tracking_plans`` keeps every row as it was (AC-3): the rows
written on 0052 read the same after the upgrade, ``integrity_check`` and
``foreign_key_check`` pass, and the partial unique indexes keep their ``WHERE``.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import enable_sqlite_foreign_keys
from app.migration_revisions import REVISIONS

REVISION = "0054_ai_list_plans"
PREVIOUS = "0052_index_constituent_changes"


def _config(engine):
    from test_premarket_ai import _alembic_config

    return _alembic_config(engine)


def _filler(kind: str):
    kind = kind.upper()
    if "INT" in kind or "BOOL" in kind:
        return 0
    if "FLOAT" in kind or "REAL" in kind or "NUMERIC" in kind:
        return 1.0
    if kind == "DATE":
        return "2026-11-27"
    if "DATETIME" in kind:
        return "2026-11-27 13:00:00.000000"
    if "JSON" in kind:
        return "{}"
    return "x"


def _insert(connection, table: str, **values) -> int:
    """A row of TABLE with VALUES, its other NOT NULL columns filled."""

    for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")'):
        name, kind, notnull, default, primary = row[1], row[2], row[3], row[4], row[5]
        if name in values or primary or not notnull or default is not None:
            continue
        values[name] = _filler(kind)
    names = ", ".join(f'"{name}"' for name in values)
    marks = ", ".join(f":{name}" for name in values)
    result = connection.execute(
        text(f'INSERT INTO "{table}" ({names}) VALUES ({marks})'), values
    )
    return int(result.lastrowid)


def _rows(connection, table: str) -> list[tuple]:
    return connection.exec_driver_sql(f'SELECT * FROM "{table}" ORDER BY id').all()


def _index_sql(connection, name: str) -> str | None:
    return connection.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = ?", (name,)
    ).scalar()


def _old_plans(engine) -> None:
    """``tracking_plans`` as 0017 made it and a database before 0054 has it.

    Revision 0001 makes every table from the current models, so a database
    made from scratch has the new definition already; the production one has
    the old: ``signal_id`` NOT NULL, no ``ai_list_pick_id`` (the model's DDL
    with those two lines changed back).
    """

    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateTable

    from app.models import TrackingPlan

    ddl = str(CreateTable(TrackingPlan.__table__).compile(dialect=sqlite.dialect()))
    lines = [
        line
        for line in ddl.splitlines()
        if "ai_list_pick_id" not in line and line.strip()
    ]
    lines = [
        line.replace("signal_id INTEGER,", "signal_id INTEGER NOT NULL,")
        for line in lines
    ]
    old = re.sub(r",\s*\)\s*$", "\n)", "\n".join(lines))
    assert "signal_id INTEGER NOT NULL," in old and "ai_list" not in old
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
        connection.exec_driver_sql('DROP TABLE "tracking_plans"')
        connection.exec_driver_sql(old)
        for name in ("instrument_id", "signal_id", "plan_date", "status"):
            connection.exec_driver_sql(
                f"CREATE INDEX ix_tracking_plans_{name} ON tracking_plans ({name})"
            )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX uq_tracking_plan_open_signal ON tracking_plans"
            " (signal_id) WHERE cancelled_at IS NULL"
        )
        connection.commit()
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        fks = connection.exec_driver_sql(
            'PRAGMA foreign_key_list("tracking_plans")'
        ).all()
        assert (
            len(fks) == 4
        )  # instruments, signals, daily_candidates, strategy_versions


def _seed(engine) -> None:
    """Two plans of one signal (one cancelled) and one of another, with sessions."""

    _old_plans(engine)
    with engine.begin() as connection:
        instrument = _insert(
            connection, "instruments", symbol="2330", name="台積電", exchange="TWSE"
        )
        first = _insert(
            connection,
            "signals",
            instrument_id=instrument,
            signal_date="2026-11-26",
            signal_key="breakout:2330:2026-11-26",
        )
        second = _insert(
            connection,
            "signals",
            instrument_id=instrument,
            signal_date="2026-11-27",
            signal_key="pullback:2330:2026-11-27",
        )
        for signal, cancelled, status in (
            (first, "2026-11-27 01:00:00.000000", "cancelled"),
            (first, None, "pending"),
            (second, None, "triggered"),
        ):
            plan = _insert(
                connection,
                "tracking_plans",
                instrument_id=instrument,
                signal_id=signal,
                source_kind="candidate",
                strategy="breakout_v1",
                tracking_version="plan_tracking_v2",
                plan_date="2026-11-26",
                earliest_execution_date="2026-11-27",
                entry_type="breakout",
                breakout_price=101.5,
                invalid_price=95.25,
                target_1=110.0,
                target_2=None,
                window_sessions=20,
                status=status,
                sessions_observed=1,
                data_quality="complete",
                cancelled_at=cancelled,
            )
            _insert(
                connection,
                "tracking_plan_sessions",
                plan_id=plan,
                session_date="2026-11-27",
                session_no=1,
                status=status,
                ohlc_json='{"open": 100.0}',
            )


def test_the_upgrade_keeps_every_plan_row_and_lets_a_plan_have_no_signal(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    assert REVISIONS[REVISIONS.index(REVISION) - 1] == PREVIOUS
    assert REVISION in REVISIONS
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _config(engine)
    try:
        command.upgrade(config, PREVIOUS)
        _seed(engine)
        with engine.connect() as connection:
            plans = _rows(connection, "tracking_plans")
            sessions = _rows(connection, "tracking_plan_sessions")
            old_columns = [
                row[1]
                for row in connection.exec_driver_sql(
                    'PRAGMA table_info("tracking_plans")'
                )
            ]
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            info = connection.exec_driver_sql(
                'PRAGMA table_info("tracking_plans")'
            ).all()
            columns = [row[1] for row in info]
            # The old columns in their order, the new one last; each row as it was.
            assert columns == [*old_columns, "ai_list_pick_id"]
            assert [row[:-1] for row in _rows(connection, "tracking_plans")] == plans
            assert all(row[-1] is None for row in _rows(connection, "tracking_plans"))
            assert _rows(connection, "tracking_plan_sessions") == sessions
            signal = next(row for row in info if row[1] == "signal_id")
            assert signal[3] == 0  # nullable now
            assert connection.exec_driver_sql("PRAGMA integrity_check").all() == [
                ("ok",)
            ]
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            for name, column in (
                ("uq_tracking_plan_open_signal", "signal_id"),
                ("uq_tracking_plan_open_ai_pick", "ai_list_pick_id"),
            ):
                ddl = _index_sql(connection, name)
                assert ddl is not None and f"({column})" in ddl.replace('"', "")
                assert ddl.endswith("WHERE cancelled_at IS NULL")
            fks = {
                (row[3], row[2])
                for row in connection.exec_driver_sql(
                    'PRAGMA foreign_key_list("tracking_plans")'
                )
            }
            assert ("ai_list_pick_id", "ai_list_picks") in fks
            assert ("signal_id", "signals") in fks
            assert "ai_list_open_checks" in inspect(connection).get_table_names()
            version = connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).all()
            assert version == [(REVISION,)]
        # The startup check reads the head (0055 on, #1230): up to it first.
        command.upgrade(config, "head")
    finally:
        engine.dispose()
    # The API's startup check passes on the rebuilt table (PR 1170 review 建議 4).
    from app.database_readiness import check_database_readiness

    check_database_readiness(tmp_path / "m.db")


def test_one_open_plan_per_signal_still_holds_after_the_rebuild(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from sqlalchemy.exc import IntegrityError

    engine = create_engine(f"sqlite:///{(tmp_path / 'u.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        command.upgrade(_config(engine), PREVIOUS)
        _seed(engine)
        command.upgrade(_config(engine), REVISION)
        with engine.connect() as connection:
            signal = connection.exec_driver_sql(
                "SELECT signal_id FROM tracking_plans WHERE status = 'pending'"
            ).scalar()
            instrument = connection.exec_driver_sql(
                "SELECT id FROM instruments"
            ).scalar()
        with pytest.raises(IntegrityError):
            with engine.begin() as connection:
                _insert(
                    connection,
                    "tracking_plans",
                    instrument_id=instrument,
                    signal_id=signal,
                    source_kind="candidate",
                )
        # Plans without a signal are not one signal's: two can be open.
        with engine.begin() as connection:
            for _ in range(2):
                _insert(
                    connection,
                    "tracking_plans",
                    instrument_id=instrument,
                    signal_id=None,
                    source_kind="ai_list",
                )
    finally:
        engine.dispose()


def test_the_downgrade_refuses_while_an_ai_list_plan_is_kept(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    engine = create_engine(f"sqlite:///{(tmp_path / 'd.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _config(engine)
    try:
        command.upgrade(config, PREVIOUS)
        _seed(engine)
        with engine.connect() as connection:
            plans = _rows(connection, "tracking_plans")
        command.upgrade(config, REVISION)
        # Down again without AI list plans: the old definition, every row as it was.
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert _rows(connection, "tracking_plans") == plans
            info = connection.exec_driver_sql(
                'PRAGMA table_info("tracking_plans")'
            ).all()
            assert next(row for row in info if row[1] == "signal_id")[3] == 1
            assert "ai_list_open_checks" not in inspect(connection).get_table_names()
            assert _index_sql(connection, "uq_tracking_plan_open_signal").endswith(
                "WHERE cancelled_at IS NULL"
            )
        command.upgrade(config, REVISION)
        with engine.begin() as connection:
            instrument = connection.exec_driver_sql(
                "SELECT id FROM instruments"
            ).scalar()
            _insert(
                connection,
                "tracking_plans",
                instrument_id=instrument,
                signal_id=None,
                source_kind="ai_list",
            )
        with pytest.raises(RuntimeError, match="AI list plans"):
            command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).all() == [(REVISION,)]
    finally:
        engine.dispose()


def test_the_fallback_upgrade_rebuilds_the_plans_the_same_way(tmp_path):
    """Without Alembic (``migrations._fallback_upgrade``): the same definition."""

    pytest.importorskip("alembic")
    from alembic import command

    from app import migrations

    engine = create_engine(f"sqlite:///{(tmp_path / 'f.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        command.upgrade(_config(engine), PREVIOUS)
        _seed(engine)
        with engine.connect() as connection:
            plans = _rows(connection, "tracking_plans")
        migrations._fallback_upgrade(engine)
        with engine.connect() as connection:
            info = connection.exec_driver_sql(
                'PRAGMA table_info("tracking_plans")'
            ).all()
            assert next(row for row in info if row[1] == "signal_id")[3] == 0
            assert [row[:-1] for row in _rows(connection, "tracking_plans")] == plans
            assert _index_sql(connection, "uq_tracking_plan_open_ai_pick").endswith(
                "WHERE cancelled_at IS NULL"
            )
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations"
                    " WHERE version = '0054_ai_list_plans'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()


def test_the_models_need_no_signal_for_an_ai_list_plan():
    from app.models import AiListOpenCheck, TrackingPlan

    assert TrackingPlan.__table__.c.signal_id.nullable
    assert TrackingPlan.__table__.c.ai_list_pick_id.nullable
    assert AiListOpenCheck.__tablename__ == "ai_list_open_checks"
