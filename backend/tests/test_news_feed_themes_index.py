"""0089 adds the partial index of the news without an event that name a theme (#1869).

The models, the migration and the fallback step make the same index, on a new
database and on one that already has news.  That the theme filter uses it is
checked in ``test_news_theme_filter.py``.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import migrations
from app.db import Base, enable_sqlite_foreign_keys
from app.models import NewsItem

REVISION = "0089_news_feed_themes_index"
PREVIOUS = "0088_group_rank_snapshots"
INDEX = "ix_news_feed_themes"


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "news.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    yield path, engine
    engine.dispose()


def _config(engine):
    from alembic.config import Config

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _sql(path: Path) -> str | None:
    with sqlite3.connect(path) as connection:
        row = connection.execute(
            "SELECT sql FROM sqlite_schema WHERE type = 'index' AND name = ?", (INDEX,)
        ).fetchone()
    return row and row[0]


def _titles(path: Path) -> list[tuple[str, str]]:
    with sqlite3.connect(path) as connection:
        return connection.execute(
            "SELECT title, theme_ids_json FROM news_items ORDER BY id"
        ).fetchall()


def _add_news(engine) -> None:
    with Session(engine) as db:
        for title, themes in (("named", ["ai"]), ("unnamed", [])):
            db.add(
                NewsItem(
                    canonical_key=title,
                    source_name="feed",
                    title=title,
                    theme_ids_json=themes,
                    content_hash=title,
                )
            )
        db.commit()


@pytest.fixture
def models_sql(tmp_path):
    path = tmp_path / "models.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    sql = _sql(path)
    assert sql is not None
    return sql


def test_the_migration_adds_and_drops_the_index_and_keeps_the_news(
    database, models_sql
):
    pytest.importorskip("alembic")
    from alembic import command

    path, engine = database
    config = _config(engine)
    command.upgrade(config, "head")
    _add_news(engine)
    before = _titles(path)
    # The chain's 0001 makes a new news_items from the models, index included:
    # only after the downgrade is this the table of a stored 0088 database.
    command.downgrade(config, PREVIOUS)
    assert _sql(path) is None
    command.upgrade(config, REVISION)
    assert _sql(path) == models_sql
    assert _titles(path) == before == [("named", '["ai"]'), ("unnamed", "[]")]


def test_the_fallback_upgrade_adds_it_to_an_existing_table(
    database, models_sql, tmp_path, monkeypatch
):
    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    path, engine = database
    migrations.upgrade_database(engine)
    _add_news(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"DROP INDEX {INDEX}")
    migrations.upgrade_database(engine)
    assert _sql(path) == models_sql
    assert len(_titles(path)) == 2
    with sqlite3.connect(path) as connection:
        assert connection.execute(
            "SELECT count(*) FROM schema_migrations WHERE version = ?", (REVISION,)
        ).fetchone() == (1,)
