"""0055 (#1230): ``list_kind`` on ``ai_list_readings`` and ``ai_list_picks``.

AC-1: the upgrade and the downgrade are tested; every stored ``ai_list_v1`` row
becomes ``hold`` and each pick has its reading's kind; ``integrity_check`` and
``foreign_key_check`` pass.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from test_ai_list_plan_migration import _insert, _rows

from app.db import enable_sqlite_foreign_keys
from app.migration_revisions import REVISIONS

REVISION = "0055_ai_list_kind"
PREVIOUS = "0054_ai_list_plans"
TABLES = ("ai_list_readings", "ai_list_picks")


def _config(engine):
    from test_premarket_ai import _alembic_config

    return _alembic_config(engine)


def _columns(connection, table: str) -> list[str]:
    return [
        row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")')
    ]


def _old_tables(engine) -> None:
    """The two tables as 0051 made them and the production database has them on
    0054: revision 0001 makes every table from the current models, so a database
    made from scratch has ``list_kind`` already; drop it to get the old ones."""

    with engine.begin() as connection:
        for table in TABLES:
            connection.exec_driver_sql(f'ALTER TABLE "{table}" DROP COLUMN list_kind')
        for table in TABLES:
            assert "list_kind" not in _columns(connection, table)


def _seed(engine) -> list[int]:
    """Two ai_list_v1 readings (one done with two picks, one rejected)."""

    _old_tables(engine)
    with engine.begin() as connection:
        instrument = _insert(
            connection, "instruments", symbol="2330", name="台積電", exchange="TWSE"
        )
        other = _insert(
            connection, "instruments", symbol="2317", name="鴻海", exchange="TWSE"
        )
        readings = []
        for sequence, status in ((1, "rejected"), (2, "done")):
            readings.append(
                _insert(
                    connection,
                    "ai_list_readings",
                    session_date="2026-12-02",
                    list_date="2026-12-01",
                    role="champion",
                    sequence=sequence,
                    prompt_version="ai_list_v1",
                    status=status,
                )
            )
        for rank, stock in ((1, instrument), (2, other)):
            _insert(
                connection,
                "ai_list_picks",
                reading_id=readings[1],
                session_date="2026-12-02",
                prompt_version="ai_list_v1",
                role="champion",
                rank=rank,
                instrument_id=stock,
                symbol="2330" if stock == instrument else "2317",
            )
    return readings


def test_the_upgrade_makes_every_stored_row_hold(tmp_path):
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
            before = {table: _rows(connection, table) for table in TABLES}
            old = {table: _columns(connection, table) for table in TABLES}
        command.upgrade(config, REVISION)
        with engine.connect() as connection:
            for table in TABLES:
                info = connection.exec_driver_sql(f'PRAGMA table_info("{table}")').all()
                assert [row[1] for row in info] == [*old[table], "list_kind"]
                kind = next(row for row in info if row[1] == "list_kind")
                assert kind[3] == 1  # NOT NULL
                rows = _rows(connection, table)
                # Every other value as it was; the new column hold on every row.
                assert [row[:-1] for row in rows] == before[table]
                assert {row[-1] for row in rows} == {"hold"}
            # A pick has its reading's kind.
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM ai_list_picks p JOIN ai_list_readings r"
                    " ON r.id = p.reading_id WHERE p.list_kind <> r.list_kind"
                ).scalar()
                == 0
            )
            assert connection.exec_driver_sql("PRAGMA integrity_check").all() == [
                ("ok",)
            ]
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).all() == [(REVISION,)]
        # The startup check reads the head (0056 on, #1257): up to it first.
        command.upgrade(config, "head")
    finally:
        engine.dispose()
    from app.database_readiness import check_database_readiness

    check_database_readiness(tmp_path / "m.db")


def test_the_downgrade_drops_the_column_and_refuses_with_a_short_row(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    engine = create_engine(f"sqlite:///{(tmp_path / 'd.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _config(engine)
    try:
        command.upgrade(config, PREVIOUS)
        readings = _seed(engine)
        with engine.connect() as connection:
            before = {table: _rows(connection, table) for table in TABLES}
        command.upgrade(config, REVISION)
        command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            for table in TABLES:
                assert "list_kind" not in _columns(connection, table)
                assert _rows(connection, table) == before[table]
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        # Up again, then a short reading: the old tables cannot hold it.
        command.upgrade(config, REVISION)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE ai_list_readings SET list_kind = 'short' WHERE id = ?",
                (readings[0],),
            )
        with pytest.raises(RuntimeError, match="not hold lists"):
            command.downgrade(config, PREVIOUS)
        with engine.connect() as connection:
            assert connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version"
            ).all() == [(REVISION,)]
            assert "list_kind" in _columns(connection, "ai_list_readings")
    finally:
        engine.dispose()


def test_a_database_made_from_the_models_is_upgraded_as_it_is(tmp_path):
    """create_all already made the column (revision 0001): 0055 leaves it."""

    pytest.importorskip("alembic")
    from alembic import command

    engine = create_engine(f"sqlite:///{(tmp_path / 'n.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        command.upgrade(_config(engine), "head")
        with engine.connect() as connection:
            for table in TABLES:
                assert _columns(connection, table).count("list_kind") == 1
    finally:
        engine.dispose()


def test_the_fallback_upgrade_adds_the_column_the_same_way(tmp_path):
    """Without Alembic (``migrations._fallback_upgrade``): hold on the old rows."""

    pytest.importorskip("alembic")
    from alembic import command

    from app import migrations

    engine = create_engine(f"sqlite:///{(tmp_path / 'f.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        command.upgrade(_config(engine), PREVIOUS)
        _seed(engine)
        migrations._fallback_upgrade(engine)
        with engine.connect() as connection:
            for table in TABLES:
                assert {row[-1] for row in _rows(connection, table)} == {"hold"}
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations"
                    " WHERE version = '0055_ai_list_kind'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
