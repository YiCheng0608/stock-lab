"""每筆風險額度 (#1508, docs/spec/ai_list.md 顯示): the ``user_settings`` table and
its migration, ``POST``／``DELETE /api/settings/risk`` and ``GET /api/ai-list``
reading it back as ``sizing``; the browser gate in front of both writes.

The view is ``app.ai_list.view`` on an in-memory database with the list fixture
of ``test_ai_list_view``; the migration runs on an isolated temporary file.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select

import app.api as api_module
import app.main as main_module
from app import ai_list
from app.db import enable_sqlite_foreign_keys
from app.main import app
from app.models import UserSetting
from test_ai_list_view import (  # noqa: F401 - the db fixture
    MONDAY,
    _reading,
    _short,
    db,
)

LOCAL_API = "http://127.0.0.1:8000"
PATH = "/api/settings/risk"
TABLE = "user_settings"
REVISION = "0077_user_settings"
REVISION_BEFORE = "0076_occupation_employment"


@pytest.fixture
def client(db, monkeypatch):  # noqa: F811 - the db fixture
    def override_get_db():
        yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    monkeypatch.setattr(ai_list, "taipei_today", lambda now=None: MONDAY)
    app.dependency_overrides[api_module.get_db] = override_get_db
    with TestClient(app, base_url=LOCAL_API) as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


def _rows(db):  # noqa: F811
    db.expire_all()
    return [(row.key, row.value_json) for row in db.scalars(select(UserSetting))]


def _sizing(client, kind):
    data = client.get("/api/ai-list", params={"kind": kind}).json()
    return data["sizing"], [pick["sizing"] for pick in data["picks"]]


# --- the API ---------------------------------------------------------------------------


def test_save_overwrite_and_clear_are_read_back_by_both_lists(client, db):  # noqa: F811
    """AC-2: each step is what ``/api/ai-list`` reads, for the short and hold lists."""

    _reading(db)
    _short(db)
    for kind in ("short", "hold"):
        head, picks = _sizing(client, kind)
        assert head["per_trade_risk"] is None
        assert head["text"] == "每筆風險額度：未設定（設定後依 AI 價位換算張數）"
        assert picks == [None, None, None]

    saved = client.post(PATH, json={"per_trade_risk": 20000})
    assert saved.status_code == 200 and saved.json() == {"per_trade_risk": 20000}
    assert _rows(db) == [("per_trade_risk", 20000)]
    for kind in ("short", "hold"):
        head, picks = _sizing(client, kind)
        assert head["per_trade_risk"] == 20000
        assert head["text"] == "每筆風險額度 20,000 元，依 AI 價位換算張數"
        # 236.50 − 226.00 → 10,500 a lot; 46.05 − 42.00 → 4,050 a lot; no levels.
        assert [p and (p["lots"], p["risk_per_lot"]) for p in picks] == [
            (1, 10500),
            (4, 4050),
            None,
        ]

    assert client.post(PATH, json={"per_trade_risk": 5000}).status_code == 200
    assert _rows(db) == [("per_trade_risk", 5000)]
    head, picks = _sizing(client, "hold")
    assert head["per_trade_risk"] == 5000
    assert picks[0]["status"] == "below_one_lot"
    assert picks[0]["text"] == "每筆風險額度不足 1 張（每張風險 10,500 元）"
    assert picks[1]["text"] == "依每筆風險額度換算 1 張（每張風險 4,050 元）"

    cleared = client.delete(PATH)
    assert cleared.status_code == 200 and cleared.json() == {"per_trade_risk": None}
    assert _rows(db) == []
    assert client.delete(PATH).status_code == 200
    head, picks = _sizing(client, "short")
    assert head["per_trade_risk"] is None and picks == [None, None, None]


@pytest.mark.parametrize(
    "body",
    [
        b'{"per_trade_risk": 0}',
        b'{"per_trade_risk": -1}',
        b'{"per_trade_risk": 1.5}',
        b'{"per_trade_risk": 20000.0}',
        b'{"per_trade_risk": "20000"}',
        b'{"per_trade_risk": true}',
        b'{"per_trade_risk": null}',
        b'{"per_trade_risk": NaN}',
        b'{"per_trade_risk": Infinity}',
        b'{"per_trade_risk": -Infinity}',
        b'{"per_trade_risk": 100000001}',
        b'{"per_trade_risk": 1e400}',
        b"{}",
        b"[]",
        b'{"per_trade_risk": 20000, "theme": "dark"}',
        b'{"risk_budget": 20000}',
    ],
)
def test_an_invalid_amount_or_another_key_is_422_and_changes_nothing(
    client,
    db,  # noqa: F811
    body,
):
    """AC-2: 0, negative, fraction, string, NaN, over the limit, another key."""

    assert client.post(PATH, json={"per_trade_risk": 30000}).status_code == 200
    response = client.post(
        PATH, content=body, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert "NaN" not in response.text and "Infinity" not in response.text
    assert _rows(db) == [("per_trade_risk", 30000)]


def test_the_limit_itself_is_stored(client, db):  # noqa: F811
    assert api_module.MAX_PER_TRADE_RISK == 100_000_000
    response = client.post(PATH, json={"per_trade_risk": 100_000_000})
    assert response.status_code == 200
    assert _rows(db) == [("per_trade_risk", 100_000_000)]


@pytest.mark.parametrize("stored", [0, -5, 1.5, "20000", True, None, {"a": 1}])
def test_a_stored_value_out_of_range_reads_as_unset(client, db, stored):  # noqa: F811
    _reading(db)
    db.add(UserSetting(key="per_trade_risk", value_json=stored))
    db.commit()
    head, picks = _sizing(client, "hold")
    assert head["per_trade_risk"] is None and picks == [None, None, None]


@pytest.mark.parametrize(
    "method,headers",
    [
        ("POST", {"Host": "evil.example:8000"}),
        ("POST", {"Origin": "https://evil.example"}),
        ("POST", {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}),
        ("DELETE", {"Host": "evil.example:8000"}),
        ("DELETE", {"Origin": "https://evil.example"}),
    ],
)
def test_a_foreign_host_or_origin_is_refused_by_the_gate(
    client,
    db,  # noqa: F811
    method,
    headers,
):
    """AC-2: both writes are behind ``browser_gate``; nothing is written or cleared."""

    assert client.post(PATH, json={"per_trade_risk": 30000}).status_code == 200
    response = client.request(
        method,
        PATH,
        content=b'{"per_trade_risk": 1000}' if method == "POST" else None,
        headers={"Content-Type": "application/json", **headers}
        if method == "POST"
        else headers,
    )
    assert response.status_code == 403
    assert _rows(db) == [("per_trade_risk", 30000)]


# --- the migration ---------------------------------------------------------------------


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    """AC-2: from the head before, an empty ``user_settings``."""

    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    assert previous == "0076_occupation_employment"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, previous)
        # 0001 builds today's models with create_all: a database of the head
        # before has no user_settings, so take it out as one would not have it.
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP TABLE {TABLE}")
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
        present = inspect(engine)
        assert TABLE in present.get_table_names()
        assert present.get_pk_constraint(TABLE)["constrained_columns"] == ["key"]
        with engine.connect() as connection:
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}")
            assert count.scalar() == 0
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
        assert TABLE in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        config = _alembic(engine)
        command.upgrade(config, REVISION_BEFORE)
        # 0001's create_all already made the table: take it out so 0077's own DDL
        # is what is compared (PR #1510 review).
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP TABLE {TABLE}")
        command.upgrade(config, REVISION)
        Base.metadata.create_all(created, tables=[Base.metadata.tables[TABLE]])

        def shape(bind):
            return sorted(
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(TABLE)
            )

        assert shape(engine) == shape(created)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM schema_migrations WHERE version='{REVISION}'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
