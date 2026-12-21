"""族群資金流的存表（workbench_flows、daily 的 workbench_flow 步驟、worker.cli
workbench-flow，#1717）.

GET /api/workbench/flow reads the day's stored answer (``source=stored``) and computes
a day the table lacks (``source=computed``, not written); the two are the same bytes
but for ``source``.  The step and the backfill replace a day's row, so a rerun writes
the same payload.  The fixture market is test_group_flow's.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from app import group_flow as gf
from app import response_cache
from app.api import get_db, router
from app.db import enable_sqlite_foreign_keys
from app.models import WorkbenchFlow
from test_group_flow import SESSIONS, T, _engine, _seed
from worker import cli, pipeline, schedule_runs
from worker import workbench_flow as wf

ROUTE = "/api/workbench/flow"


@pytest.fixture
def engine(monkeypatch):
    response_cache.install_write_listeners()
    engine = _engine()
    _seed(engine)
    monkeypatch.setattr(
        pipeline,
        "SessionLocal",
        sessionmaker(bind=engine, autoflush=False, expire_on_commit=False),
    )
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setenv(response_cache.ENABLED_ENV, "0")
    app = FastAPI()
    app.include_router(router)

    def override():
        session = Session(engine, autoflush=False, expire_on_commit=False)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client


def _rows(engine) -> list[WorkbenchFlow]:
    with Session(engine) as db:
        return list(
            db.scalars(select(WorkbenchFlow).order_by(WorkbenchFlow.trading_date))
        )


def _store(day: date) -> dict:
    result = wf.run_workbench_flow(day)
    assert result["status"] == "success", result
    return result


def _keys(value, path=""):
    """Every key path of a JSON value (list items merged)."""

    if isinstance(value, dict):
        out = set()
        for key, item in value.items():
            out.add(f"{path}.{key}")
            out |= _keys(item, f"{path}.{key}")
        return out
    if isinstance(value, list):
        return set().union(*(_keys(item, f"{path}[]") for item in value))
    return set()


# --- AC-2: stored and computed are the same bytes but for source --------------------


@pytest.mark.parametrize(
    "params",
    [
        {},  # the navbar's data date
        {"date": T.isoformat()},
        {"date": SESSIONS[-2].isoformat()},
        {"date": (T + timedelta(days=1)).isoformat()},  # after T: T's answer
    ],
)
def test_the_stored_answer_is_the_computed_one_but_for_source(client, params):
    computed = client.get(ROUTE, params=params)
    assert computed.status_code == 200, computed.text
    assert computed.json()["source"] == "computed"
    _store(date.fromisoformat(computed.json()["data_date"]))
    stored = client.get(ROUTE, params=params)
    assert stored.json()["source"] == "stored"
    assert stored.content == computed.content.replace(
        b'"source":"computed"', b'"source":"stored"'
    )
    assert list(stored.json()) == list(computed.json())  # the same key order
    assert stored.json()["requested_date"] == computed.json()["requested_date"]


def test_the_stored_keys_are_the_computed_keys(engine):
    _store(T)
    with Session(engine) as db:
        stored = gf.stored_flow(db, T)
        computed = gf.workbench_flow(db, T)
    assert stored is not None
    assert _keys(stored) == _keys(computed)
    assert stored == {**computed, "requested_date": T.isoformat()}


# The key paths of workbench_flow_v2, the same as v1's (#1734 changed a value, the
# share of a group whose members have no turnover, not a field). ``[]`` is a list's
# items, ``<board>`` either board; the fixture has rows in every list but the theme
# board's outflow, which the industry board's covers. Frozen with the version: a stored day keeps the shape it was written
# with, so changing a field without a new WORKBENCH_VERSION would serve two shapes.
KEY_PATHS = frozenset(
    {
        ".version",
        ".spec",
        ".requested_date",
        ".data_date",
        ".sessions",
        ".windows",
        ".total_turnover",
        ".empty_reason",
        ".boards",
        ".boards.<board>",
        *(
            ".boards.<board>." + key
            for key in (
                "board",
                "label",
                "rank_source",
                "rank_date",
                "prior_rank_date",
                "empty_reason",
                "groups",
                "inflow",
                "outflow",
            )
        ),
        *(
            ".boards.<board>.groups[]." + key
            for key in (
                "group_id",
                "name",
                "rank",
                "prior_rank",
                "members",
                "with_return",
                "share",
                "share_change_pp_5",
                "share_change_pp_10",
                "share_change_pp_20",
                "rs_1d",
                "rs_5d",
                "rs_10d",
                "rs_20d",
                "breadth",
                "breadth.up",
                "breadth.down",
                "breadth.flat",
                "trend_5",
                "trend_10",
                "trend_20",
                "turnover_missing",
                "representatives",
            )
        ),
        *(
            ".boards.<board>.groups[].representatives[]." + key
            for key in (
                "instrument_id",
                "exchange",
                "symbol",
                "name",
                "turnover",
                "return_1d",
            )
        ),
        *(
            f".boards.<board>.{side}[].{key}"
            for side in ("inflow", "outflow")
            for key in ("group_id", "name", "share_change_pp_5")
        ),
    }
)


def _shape(payload) -> frozenset[str]:
    """``_keys`` with each board's name as ``<board>``."""

    assert set(payload["boards"]) == set(gf.BOARDS)
    out = set()
    for path in _keys(payload):
        for board in gf.BOARDS:
            prefix = f".boards.{board}"
            if path == prefix or path.startswith(prefix + "."):
                path = ".boards.<board>" + path[len(prefix) :]
                break
        out.add(path)
    return frozenset(out)


def test_a_field_change_needs_a_new_version(db_flow):
    """Red when workbench_flow gains, loses or renames a field and WORKBENCH_VERSION
    stays: change the version and this set together (docs/spec/workbench.md 存表)."""

    assert (gf.WORKBENCH_VERSION, _shape(db_flow)) == (
        "workbench_flow_v2",
        KEY_PATHS,
    ), "欄位改了要升 WORKBENCH_VERSION 並換這份集合"


@pytest.fixture
def db_flow(engine):
    with Session(engine) as db:
        return gf.workbench_flow(db, T)


# --- AC-2: a rerun of the same day writes the same payload ----------------------------


def test_a_rerun_of_the_same_day_replaces_the_row_with_the_same_payload(
    engine, monkeypatch
):
    monkeypatch.setenv("STOCK_GIT_HEAD", "abc123")
    first = _store(T)
    assert first["date"] == T.isoformat() and first["records"] == 1
    assert first["groups"] == {"industry": 3, "theme": 1}
    (row,) = _rows(engine)
    payload = row.payload_json
    assert (row.trading_date, row.version, row.code_head) == (
        T,
        gf.WORKBENCH_VERSION,
        "abc123",
    )
    assert payload["requested_date"] == T.isoformat()
    _store(T)
    _store(T + timedelta(days=2))  # a later weekend day is T again
    (again,) = _rows(engine)
    assert again.payload_json == payload
    assert json.dumps(again.payload_json) == json.dumps(payload)


# --- AC-2: a day the table lacks is computed ------------------------------------------


def test_a_day_without_a_row_or_with_an_older_version_is_computed(engine, client):
    _store(SESSIONS[-2])
    assert client.get(ROUTE).json()["source"] == "computed"  # T has no row
    earlier = client.get(ROUTE, params={"date": SESSIONS[-2].isoformat()}).json()
    assert earlier["source"] == "stored"
    with Session(engine) as db:
        row = db.scalars(select(WorkbenchFlow)).one()
        row.version = "workbench_flow_v1"  # the version before #1734: not read
        db.commit()
    again = client.get(ROUTE, params={"date": SESSIONS[-2].isoformat()}).json()
    assert again["source"] == "computed"
    assert {k: v for k, v in again.items() if k != "source"} == {
        k: v for k, v in earlier.items() if k != "source"
    }


def test_no_taiex_session_is_computed_and_nothing_is_stored(engine, client):
    before = SESSIONS[0] - timedelta(days=1)
    body = client.get(ROUTE, params={"date": before.isoformat()}).json()
    assert (body["empty_reason"], body["source"]) == ("no_taiex_session", "computed")
    result = wf.run_workbench_flow(before)
    assert (result["status"], result["records"]) == ("no_data", 0)
    assert _rows(engine) == []


# --- AC-2: a GET writes nothing ----------------------------------------------------------


@pytest.mark.parametrize("stored", [False, True])
def test_the_get_writes_nothing(engine, client, stored):
    if stored:
        _store(T)
    statements: list[str] = []

    def seen(_conn, _cursor, statement, *_args):
        statements.append(statement)

    stamp = response_cache.write_stamp(engine)
    event.listen(engine, "after_cursor_execute", seen)
    try:
        body = client.get(ROUTE).json()
    finally:
        event.remove(engine, "after_cursor_execute", seen)
    assert body["source"] == ("stored" if stored else "computed")
    assert statements, "the listener saw no statement"
    writes = [
        s
        for s in statements
        if s.lstrip().upper().startswith(response_cache.WRITE_VERBS)
    ]
    assert writes == []
    assert response_cache.write_stamp(engine) == stamp
    assert len(_rows(engine)) == (1 if stored else 0)


# --- the daily step ------------------------------------------------------------------------


def test_the_step_is_the_daily_last_and_does_not_block():
    assert schedule_runs.DAILY_STEPS[-1] == "workbench_flow"
    assert "workbench_flow" in schedule_runs.NON_BLOCKING_STEPS
    assert schedule_runs.STEP_REQUIRES["workbench_flow"] == ()


def test_the_daily_step_stores_the_target(engine):
    result = schedule_runs._workbench_flow_step(T)
    assert (result["status"], result["date"], result["records"]) == (
        "success",
        T.isoformat(),
        1,
    )
    assert [row.trading_date for row in _rows(engine)] == [T]


def test_a_failed_step_warns_and_commits_nothing(engine, monkeypatch, capsys):
    _store(T)
    (kept,) = _rows(engine)

    def crash(*_args, **_kwargs):
        raise RuntimeError("fixture flow crash")

    monkeypatch.setattr(wf, "workbench_flow", crash)
    result = wf.run_workbench_flow(T)
    assert result["status"] == "failed"
    assert "fixture flow crash" in result["error"]
    assert capsys.readouterr().err.startswith(
        f"warning: {gf.WORKBENCH_VERSION} {T.isoformat()} failed: RuntimeError"
    )
    (row,) = _rows(engine)
    assert (row.id, row.payload_json) == (kept.id, kept.payload_json)


# --- the backfill -------------------------------------------------------------------------


def test_the_backfill_stores_each_session_and_goes_on_after_a_failure(
    engine, monkeypatch, capsys
):
    real = wf.workbench_flow

    def flaky(db, day):
        if day == SESSIONS[-2]:
            raise RuntimeError("fixture day crash")
        return real(db, day)

    monkeypatch.setattr(wf, "workbench_flow", flaky)
    result = wf.run_workbench_flow_range(SESSIONS[-4])
    assert result["status"] == "failed"
    assert result["days"] == 3
    assert [day["date"] for day in result["stored"]] == [
        SESSIONS[-4].isoformat(),
        SESSIONS[-3].isoformat(),
        T.isoformat(),
    ]
    assert [f["date"] for f in result["failed"]] == [SESSIONS[-2].isoformat()]
    assert "fixture day crash" in capsys.readouterr().err
    assert [row.trading_date for row in _rows(engine)] == [
        SESSIONS[-4],
        SESSIONS[-3],
        T,
    ]
    monkeypatch.setattr(wf, "workbench_flow", real)
    bounded = wf.run_workbench_flow_range(SESSIONS[-3], SESSIONS[-2])
    assert (bounded["status"], bounded["days"]) == ("success", 2)
    assert len(_rows(engine)) == 4
    empty = wf.run_workbench_flow_range(T + timedelta(days=1))
    assert (empty["status"], empty["days"]) == ("no_data", 0)


def test_the_cli(engine, monkeypatch, capsys):
    monkeypatch.setattr(
        sys,
        "argv",
        ["worker.cli", "workbench-flow", "--since", SESSIONS[-2].isoformat()],
    )
    cli.main()
    out = json.loads(capsys.readouterr().out)
    assert (out["status"], out["days"]) == ("success", 2)
    monkeypatch.setattr(
        sys, "argv", ["worker.cli", "workbench-flow", "--date", SESSIONS[0].isoformat()]
    )
    cli.main()
    assert json.loads(capsys.readouterr().out)["date"] == SESSIONS[0].isoformat()
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(WorkbenchFlow)) == 3
    # --until alone, --date with --since and no date at all are usage errors (exit 2).
    for argv in (
        ["--until", T.isoformat()],
        ["--date", T.isoformat(), "--since", T.isoformat()],
        [],
    ):
        monkeypatch.setattr(sys, "argv", ["worker.cli", "workbench-flow", *argv])
        with pytest.raises(SystemExit) as exited:
            cli.main()
        assert exited.value.code == 2
    capsys.readouterr()

    def crash(*_args, **_kwargs):
        raise RuntimeError("fixture flow crash")

    monkeypatch.setattr(wf, "workbench_flow", crash)
    monkeypatch.setattr(
        sys, "argv", ["worker.cli", "workbench-flow", "--date", T.isoformat()]
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


# --- the migration ------------------------------------------------------------------------


def test_the_migration_adds_the_table_and_goes_down_and_up_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = next(name for name in REVISIONS if name.endswith("_workbench_flows"))
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    path = tmp_path / "flow.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine

    def table(connection):
        return [
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(workbench_flows)")
        ]

    try:
        command.upgrade(config, revision)
        with engine.begin() as connection:
            assert table(connection) == [
                "id",
                "trading_date",
                "version",
                "payload_json",
                "computed_at",
                "code_head",
            ]
            connection.exec_driver_sql(
                "INSERT INTO workbench_flows (trading_date, version, payload_json, "
                "computed_at) VALUES ('2026-12-14', 'v', '{}', '2026-12-14 12:00:00')"
            )
            with pytest.raises(Exception, match="UNIQUE"):
                connection.exec_driver_sql(
                    "INSERT INTO workbench_flows (trading_date, version, "
                    "payload_json, computed_at) VALUES ('2026-12-14', 'v', '{}', "
                    "'2026-12-14 12:00:00')"
                )
        command.downgrade(config, previous)
        with engine.begin() as connection:
            assert table(connection) == []
        command.upgrade(config, revision)
        with engine.begin() as connection:
            assert len(table(connection)) == 6
    finally:
        engine.dispose()
