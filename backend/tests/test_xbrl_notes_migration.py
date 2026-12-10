"""0074 (#1466): the three XBRL note tables.

AC-1: the upgrade adds only them (with their indexes) and keeps every other table,
index and row; the downgrade drops only them; the fallback (no Alembic) and a new
database have them by either path, with the columns of the models.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app.db import Base, enable_sqlite_foreign_keys
from app.migration_revisions import REVISIONS
from app.migrations import upgrade_database

REVISION = "0074_xbrl_notes"
PREVIOUS = "0073_quarterly_statement_contract_liabilities"
TABLES = ("xbrl_investees", "xbrl_mainland_investees", "xbrl_text_blocks")


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _insert_old_rows(engine) -> None:
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO instruments (id, market, exchange, symbol, name, "
            "instrument_type, is_watchlisted, status, created_at) VALUES "
            "(1, 'TW', 'TWSE', '2330', '台積電', 'stock', 0, 'active', "
            "'2026-11-11 10:00:00')"
        )
        connection.exec_driver_sql(
            "INSERT INTO raw_payloads (id, source, endpoint, payload_path, sha256, "
            "data_as_of, collected_at) VALUES (1, 'mops_tifrs', 'u', 'p', 'x', "
            "'2013-12-31', '2026-11-16 03:00:00')"
        )


def _schema(path: Path, *, new: bool):
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE tbl_name != 'alembic_version' ORDER BY type, name"
        ).fetchall()
        data = (
            connection.execute("SELECT * FROM instruments").fetchall(),
            connection.execute("SELECT * FROM raw_payloads").fetchall(),
        )
        checks = (
            connection.execute("PRAGMA integrity_check").fetchall(),
            connection.execute("PRAGMA foreign_key_check").fetchall(),
        )
    return [row for row in rows if (row[2] in TABLES) == new], data, checks


def _columns(path: Path, table: str) -> dict[str, tuple]:
    with sqlite3.connect(path) as connection:
        return {
            row[1]: (row[2], row[3])
            for row in connection.execute(f"PRAGMA table_info({table})")
        }


def _assert_tables(path: Path) -> None:
    for table in TABLES:
        columns = _columns(path, table)
        model = Base.metadata.tables[table]
        assert set(columns) == {column.name for column in model.columns}, table
        for column in model.columns:
            # NOT NULL exactly where the model says (amounts and names nullable).
            assert columns[column.name][1] == (0 if column.nullable else 1), (
                table,
                column.name,
            )
    with sqlite3.connect(path) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name IN "
                f"({', '.join(repr(t) for t in TABLES)}) AND name NOT LIKE 'sqlite_%'"
            )
        }
        for table in TABLES:
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (
                0,
            )
    assert indexes == {
        f"ix_{table}_{column}"
        for table in TABLES
        for column in ("period_end", "raw_payload_id")
    }


def test_the_migration_adds_the_tables_goes_down_and_up_keeping_every_row(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    assert REVISIONS[REVISIONS.index(REVISION) - 1] == PREVIOUS
    path = tmp_path / "notes.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        # A 0073 database: at 0074 and down (0001 builds every table of today's models).
        command.upgrade(config, REVISION)
        command.downgrade(config, PREVIOUS)
        _insert_old_rows(engine)
        old, data, _checks = _schema(path, new=False)
        assert _schema(path, new=True)[0] == []
        command.upgrade(config, REVISION)
        # AC-1: every other table, index and row as it was.
        after_old, after_data, checks = _schema(path, new=False)
        assert after_old == old and after_data == data
        assert checks == ([("ok",)], [])
        _assert_tables(path)
        command.downgrade(config, PREVIOUS)
        down_old, down_data, down_checks = _schema(path, new=False)
        assert down_old == old and down_data == data
        assert _schema(path, new=True)[0] == []
        assert down_checks == ([("ok",)], [])
        command.upgrade(config, "head")
        _assert_tables(path)
    finally:
        engine.dispose()
    from app.database_readiness import check_database_readiness

    check_database_readiness(path)


def test_the_fallback_adds_the_tables_and_records_the_revision(tmp_path, monkeypatch):
    pytest.importorskip("alembic")
    from alembic import command

    from app import migrations

    path = tmp_path / "fallback.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        config = _alembic(engine)
        command.upgrade(config, REVISION)
        command.downgrade(config, PREVIOUS)
        _insert_old_rows(engine)
        old, data, _checks = _schema(path, new=False)
        monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
        upgrade_database(engine)
    finally:
        engine.dispose()
    _assert_tables(path)
    assert _schema(path, new=False)[1] == data
    with sqlite3.connect(path) as connection:
        assert (REVISION,) in connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()


def test_a_new_database_has_the_tables_by_either_path(tmp_path, monkeypatch):
    from app import migrations

    for name, absent in (("alembic.db", False), ("fallback.db", True)):
        if absent:
            monkeypatch.setattr(
                migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini"
            )
        path = tmp_path / name
        engine = create_engine(f"sqlite:///{path.as_posix()}")
        enable_sqlite_foreign_keys(engine)
        try:
            upgrade_database(engine)
        finally:
            engine.dispose()
        _assert_tables(path)
