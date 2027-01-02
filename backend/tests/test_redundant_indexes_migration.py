"""0071 drops the indexes another index of the same table covers (#1442).

AC-1: each dropped index is listed with the index that stays and starts with
the same columns; no UNIQUE index is dropped; a database whose covering index
is missing keeps all of them.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from app import migrations
from app.db import Base, enable_sqlite_foreign_keys
from app.migration_revisions import REVISIONS
from app.migrations import REDUNDANT_INDEXES, drop_plan

REVISION = "0071_drop_redundant_indexes"
PREVIOUS = "0070_governance_evaluations"
FRESH_CHAIN_ONLY = [
    "ix_news_items_display_time",
    "ix_news_items_event_date",
    # Same column as ix_news_items_time_consistency; the later name is listed.
    "ix_news_time_consistency",
]
# (index, the one that covers it).  0090 (#1956) had leave to add one index and to drop
# none; ix_news_category takes 1 MB.  Only this pair is let through, not the name.
KEPT_PAIR = ("ix_news_category", "ix_news_list")


def _alembic(engine):
    from alembic.config import Config

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _indexes(path: Path) -> dict[str, tuple[str, bool, tuple[str, ...], bool]]:
    """Index name -> (table, unique, columns, partial) of every index of the file."""

    found = {}
    with sqlite3.connect(path) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        ]
        for table in tables:
            for row in connection.execute(f'PRAGMA index_list("{table}")'):
                columns = tuple(
                    info[2]
                    for info in connection.execute(f'PRAGMA index_info("{row[1]}")')
                )
                found[row[1]] = (table, bool(row[2]), columns, bool(row[4]))
    return found


def _redundant(indexes) -> list[str]:
    """Ordinary indexes whose columns start another index of their table.

    A partial index lacks rows, so it covers none (as in ``drop_plan``).
    ``KEPT_PAIR`` is let through, and has to be there.
    """

    pairs = set()
    for name, (table, unique, columns, partial) in indexes.items():
        if unique or partial:
            continue
        for other, (other_table, _, other_columns, other_partial) in indexes.items():
            if (
                other != name
                and not other_partial
                and other_table == table
                and other_columns[: len(columns)] == columns
                and (len(other_columns) > len(columns) or other < name)
            ):
                pairs.add((name, other))
    assert KEPT_PAIR in pairs, f"{KEPT_PAIR} is no longer redundant: take KEPT_PAIR out"
    return sorted({name for name, _ in pairs - {KEPT_PAIR}})


def _news_index(*columns):
    return ("news_items", False, columns, False)


KEPT = {
    "ix_news_category": _news_index("category"),
    "ix_news_list": _news_index("category", "source_kind", "status"),
}


@pytest.mark.parametrize(
    "more, found",
    [
        ({}, []),
        ({"ix_other": _news_index("category", "id")}, ["ix_news_category"]),
        (
            {"ix_a": _news_index("event_id"), "ix_b": _news_index("event_id", "id")},
            ["ix_a"],
        ),
    ],
    ids=["the pair", "covered by another", "another is covered"],
)
def test_only_the_kept_pair_is_let_through(more, found):
    assert _redundant({**KEPT, **more}) == found


@pytest.mark.parametrize(
    "change",
    [
        {"ix_news_category": None},
        {"ix_news_list": None},
        {"ix_news_list": _news_index("source_kind", "category")},
    ],
    ids=["the old one dropped", "the new one dropped", "no longer covered"],
)
def test_a_kept_pair_that_is_gone_has_to_be_taken_out(change):
    indexes = {name: at for name, at in {**KEPT, **change}.items() if at}
    with pytest.raises(AssertionError, match="take KEPT_PAIR out"):
        _redundant(indexes)


def test_the_list_has_53_distinct_indexes_and_the_revision_follows_0070():
    names = [name for _, name, _ in REDUNDANT_INDEXES]
    assert len(names) == len(set(names)) == 53
    assert all(not name.startswith("sqlite_autoindex") for name in names)
    # 0072_io_tables (#1453) follows it.
    assert REVISIONS[REVISIONS.index(REVISION) - 1] == PREVIOUS


def test_the_upgrade_drops_exactly_the_listed_indexes_and_keeps_a_covering_one(
    tmp_path,
):
    pytest.importorskip("alembic")
    from alembic import command

    path = tmp_path / "m.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, "head")
        listed = {name for _, name, _ in REDUNDANT_INDEXES}
        assert not listed & set(_indexes(path))
        # The downgrade makes all 53 again: the shape of a 0070 database.
        command.downgrade(config, PREVIOUS)
        before = _indexes(path)
        assert listed <= set(before)
        with engine.begin() as connection:
            plan = drop_plan(connection)
        command.upgrade(config, REVISION)
        after = _indexes(path)
    finally:
        engine.dispose()

    dropped = set(before) - set(after)
    assert dropped == listed
    assert {name: before[name] for name in after} == after
    # No UNIQUE index or constraint is dropped.
    assert not [name for name in dropped if before[name][1]]
    assert {name for _, name, _ in plan} == dropped
    report = []
    for table, name, cover in plan:
        cover_table, _, cover_columns, _ = after[cover]
        columns = before[name][2]
        assert cover_table == table
        assert len(cover_columns) >= len(columns)
        assert cover_columns[: len(columns)] == columns
        report.append(f"{table}.{name}{columns} -> {cover}{cover_columns}")
    # The AC-1 list: each dropped index and the one that stays.
    print("\n".join(sorted(report)))
    assert len(report) == 53


def test_the_head_schema_and_the_models_keep_no_redundant_index(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    migrated = tmp_path / "a.db"
    engine = create_engine(f"sqlite:///{migrated.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    created = tmp_path / "c.db"
    model_engine = create_engine(f"sqlite:///{created.as_posix()}")
    try:
        command.upgrade(_alembic(engine), "head")
        Base.metadata.create_all(model_engine)
    finally:
        engine.dispose()
        model_engine.dispose()
    # Only a database the chain creates from nothing has these: 0001 makes
    # news_items from the models (ix_news_items_*), then 0005 adds the same
    # columns as ix_news_* .  The research and production schemas have only
    # the 0005 ones, so they are not in the #1442 list.
    assert _redundant(_indexes(migrated)) == FRESH_CHAIN_ONLY
    # The models' display_time index=True next to ix_news_display_id; the
    # production schema (12-10) has neither ix_news_items_* index.
    assert _redundant(_indexes(created)) == ["ix_news_items_display_time"]


def _refusing_db(path: Path, *, unique: bool = False) -> None:
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE market_bars (id INTEGER PRIMARY KEY, instrument_id INTEGER, "
            "trading_date DATE)"
        )
        connection.execute(
            "CREATE INDEX ix_market_bars_instrument_id ON market_bars (instrument_id)"
        )
        # The (instrument_id, trading_date) index is listed too, so it cannot
        # count as the cover; the unique identity is missing.
        connection.execute(
            f"CREATE {'UNIQUE ' if unique else ''}INDEX ix_market_bar_instrument_date "
            "ON market_bars (instrument_id, trading_date)"
        )
        connection.execute(
            "CREATE TABLE signals (id INTEGER PRIMARY KEY, instrument_id INTEGER, "
            "signal_date DATE)"
        )
        connection.execute(
            "CREATE INDEX ix_signals_instrument_id ON signals (instrument_id)"
        )
        connection.execute(
            "CREATE INDEX ix_signals_instrument_date ON signals "
            "(instrument_id, signal_date)"
        )


@pytest.mark.parametrize("unique", [False, True])
def test_a_missing_cover_or_a_unique_listed_index_refuses_before_any_drop(
    tmp_path, unique
):
    path = tmp_path / "r.db"
    _refusing_db(path, unique=unique)
    before = _indexes(path)
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    try:
        with pytest.raises(RuntimeError, match="cannot drop redundant indexes"):
            with engine.begin() as connection:
                migrations.drop_redundant_indexes(connection)
    finally:
        engine.dispose()
    # signals could have lost its index, but nothing is dropped.
    assert _indexes(path) == before


def test_the_fallback_upgrade_drops_them_and_records_the_revision(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    path = tmp_path / "f.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        with engine.begin() as connection:
            migrations.create_redundant_indexes(connection)
        assert {name for _, name, _ in REDUNDANT_INDEXES} <= set(_indexes(path))
        migrations.upgrade_database(engine)
    finally:
        engine.dispose()
    assert not {name for _, name, _ in REDUNDANT_INDEXES} & set(_indexes(path))
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT count(*) FROM schema_migrations WHERE version = ?", (REVISION,)
        ).fetchone() == (1,)
