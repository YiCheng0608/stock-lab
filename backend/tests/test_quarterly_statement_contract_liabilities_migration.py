"""0071 (#1456): three nullable amounts on ``quarterly_statements``.

AC-5: the upgrade adds them to a stored row as NULL and keeps every other value and
every other table; the downgrade drops only them; the fallback (no Alembic) adds them
the same way; a new database has them by either path.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app.db import enable_sqlite_foreign_keys
from app.migration_revisions import REVISIONS
from app.migrations import upgrade_database

REVISION = "0071_quarterly_statement_contract_liabilities"
PREVIOUS = "0070_governance_evaluations"
NEW_COLUMNS = [
    "contract_liabilities_current",
    "contract_liabilities_noncurrent",
    "advance_receipts",
]


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _insert_old_row(engine) -> None:
    """One instrument, raw payload and 0070 row with a few of the 43 amounts."""

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO instruments (id, market, exchange, symbol, name, "
            "instrument_type, is_watchlisted, status, created_at) VALUES "
            "(1, 'TW', 'TWSE', '2330', '台積電', 'stock', 0, 'active', "
            "'2026-11-11 10:00:00')"
        )
        connection.exec_driver_sql(
            "INSERT INTO raw_payloads (id, source, endpoint, payload_path, sha256, "
            "data_as_of, collected_at) VALUES (1, 'mops_tifrs_zip', 'u', 'p', 'x', "
            "'2024Q2', '2026-11-16 03:00:00')"
        )
        connection.exec_driver_sql(
            "INSERT INTO quarterly_statements (id, instrument_id, period_end, "
            "fiscal_period, announcement_date, total_assets, equity_total, "
            "net_income_ytd, depreciation_ytd, accounts_payable, source, raw_payload_id, "
            "data_as_of, "
            "collected_at, data_json) VALUES (1, 1, '2024-06-30', 'Q2', '2024-08-14', "
            "10000, 6000, 700, 55, 321, 'mops_tifrs_zip', 1, '2024-06-30', "
            "'2026-12-04 03:00:00', '{}')"
        )


def _statement_table(path: Path):
    with sqlite3.connect(path) as connection:
        columns = {
            row[1]: row
            for row in connection.execute("PRAGMA table_info(quarterly_statements)")
        }
        old = [name for name in columns if name not in NEW_COLUMNS]
        rows = connection.execute(
            f"SELECT {', '.join(old)} FROM quarterly_statements ORDER BY id"
        ).fetchall()
        new = [name for name in NEW_COLUMNS if name in columns]
        values = (
            connection.execute(
                f"SELECT {', '.join(new)} FROM quarterly_statements ORDER BY id"
            ).fetchall()
            if new
            else None
        )
        checks = (
            connection.execute("PRAGMA integrity_check").fetchall(),
            connection.execute("PRAGMA foreign_key_check").fetchall(),
        )
    return columns, rows, values, checks


def _other_schema(path: Path):
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE tbl_name NOT IN ('quarterly_statements', 'alembic_version') "
            "ORDER BY type, name"
        ).fetchall()


def _assert_new_columns(columns) -> None:
    for name in NEW_COLUMNS:
        assert columns[name][2] == "FLOAT", name
        assert columns[name][3] == 0, name  # nullable
        assert columns[name][4] is None, name  # no default: NULL, never 0


def _old_table(engine, config) -> None:
    """A 0070 database as it was: at 0071, then down to 0070 (0001 builds the tables
    from today's models, so an upgrade straight to 0070 already has the columns)."""

    from alembic import command

    command.upgrade(config, REVISION)
    command.downgrade(config, PREVIOUS)
    _insert_old_row(engine)


def test_the_migration_adds_the_columns_goes_down_and_up_keeping_every_row(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    assert REVISIONS[REVISIONS.index(REVISION) - 1] == PREVIOUS
    path = tmp_path / "contract_liabilities.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        _old_table(engine, config)
        before_columns, before_rows, before_values, _checks = _statement_table(path)
        assert before_values is None and not set(NEW_COLUMNS) & set(before_columns)
        assert len(before_rows) == 1
        schema = _other_schema(path)
        command.upgrade(config, REVISION)
        columns, rows, values, checks = _statement_table(path)
        # AC-5: only the three columns; every other table and index as it was.
        assert _other_schema(path) == schema
        _assert_new_columns(columns)
        # The new ones last, in their order; every old value as it was.
        assert list(columns)[-len(NEW_COLUMNS) :] == NEW_COLUMNS
        assert rows == before_rows
        assert values == [(None,) * len(NEW_COLUMNS)]
        assert checks == ([("ok",)], [])
        # Down drops only the new columns and keeps the row.
        command.downgrade(config, PREVIOUS)
        down_columns, down_rows, down_values, down_checks = _statement_table(path)
        assert list(down_columns) == list(before_columns)
        assert down_rows == before_rows and down_values is None
        assert down_checks == ([("ok",)], [])
        command.upgrade(config, "head")
        up_columns, up_rows, up_values, up_checks = _statement_table(path)
        _assert_new_columns(up_columns)
        assert up_rows == before_rows and up_values == values
        assert up_checks == ([("ok",)], [])
    finally:
        engine.dispose()
    from app.database_readiness import check_database_readiness

    check_database_readiness(path)


def test_the_fallback_adds_the_columns_to_an_old_table(tmp_path, monkeypatch):
    """Without Alembic, ``init-db`` from a 0070 database adds them (app.migrations)."""

    pytest.importorskip("alembic")
    from app import migrations

    path = tmp_path / "fallback.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        _old_table(engine, _alembic(engine))
        before, before_rows, _values, _checks = _statement_table(path)
        assert not set(NEW_COLUMNS) & set(before) and len(before_rows) == 1
        monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
        upgrade_database(engine)
    finally:
        engine.dispose()
    columns, rows, values, checks = _statement_table(path)
    _assert_new_columns(columns)
    assert rows == before_rows and values == [(None,) * len(NEW_COLUMNS)]
    assert checks == ([("ok",)], [])
    with sqlite3.connect(path) as connection:
        assert (REVISION,) in connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()


def test_a_new_database_has_the_columns_by_either_path(tmp_path, monkeypatch):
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
        columns, rows, _values, checks = _statement_table(path)
        _assert_new_columns(columns)
        assert rows == [] and checks == ([("ok",)], [])
