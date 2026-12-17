"""The morning briefing's reliability (Issue #1603).

- the day's state of each AI list (``app.ai_list.briefing``): 今日新單, 今日無推薦,
  補跑, 今日失敗 and 今日未產出, and a list of another day 「舊單，非今日訊號」;
- 08:45's message with that state, its 缺漏 line and the replay of a morning
  (``--now``: only the lists finished by then);
- 08:20's check of the model and the sources' dates (``worker.preopen``);
- the send record ``notify_sends``: one row a message, append only.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import ai_list
from app.db import Base, enable_sqlite_foreign_keys
from app.models import AiListReading, ChipSnapshot, MarketBar, NotifySend
from test_ai_list_view import FRIDAY, MONDAY, THURSDAY, _reading
from test_notify import (  # noqa: F401  (the fixtures by their names)
    FAKE_PNG,
    TITLE,
    _log,
    _send,
    linux_only,
    run_env,
    two_lists,
)
from worker import notify, pipeline, preopen


@pytest.fixture
def db():
    """As test_ai_list_view's (test_notify's run_env reads it by its name)."""

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        session.info["strategies"] = pipeline._ensure_strategies(session)
        session.commit()
        yield session
    engine.dispose()


def _view(db, kind="hold", day=MONDAY, as_of=None):
    return ai_list.view(db, session_date=day, today=day, kind=kind, as_of=as_of)


# --- the state (AC-3) --------------------------------------------------------------------


def test_todays_list_by_the_scheduler_before_0845_is_new(db):
    _reading(db)
    state = _view(db)["briefing"]
    assert state["state"] == "new" and state["state_text"] == "今日新單"
    assert state["generated_text"] == "08:22" and state["list_date"] == "2026-09-04"
    assert state["pick_count"] == 3 and state["stale"] is None
    assert state["trigger"] == "scheduler"


def test_a_done_list_with_no_pick_is_empty(db):
    _reading(db, picks=[], empty_reason="大盤偏空")
    view = _view(db)
    assert view["briefing"]["state"] == "empty"
    assert view["briefing"]["text"] == "今日無推薦"
    assert view["briefing"]["pick_count"] == 0


def test_the_rerun_cutoff_is_the_send_time():
    """A list done after the message is 補跑: the cutoff is notify's 08:45 itself."""

    assert ai_list.SEND_CUTOFF == notify.SEND_TIME


@pytest.mark.parametrize(
    "trigger, minute", [("manual", 30), ("simulation", 22), ("scheduler", 46)]
)
def test_a_list_by_hand_or_after_0845_is_a_rerun(db, trigger, minute):
    """12/15, 12/16: the scheduler's run failed at 08:21, a manual one was done at
    08:50, after the message."""

    _reading(db, status="failed", reason="cli_error")
    _reading(db, sequence=2, trigger=trigger, minute=minute)
    state = _view(db)["briefing"]
    assert state["state"] == "rerun" and state["text"] == "補跑"
    assert state["stale"] is None


def test_a_rerun_made_on_a_later_day_says_that_day(db):
    """12/15's list was rerun at 12/16 08:50: 「生成 12/16 08:50」, not 「08:50」."""

    _reading(db, status="failed", reason="cli_error")
    rerun = _reading(db, sequence=2, trigger="manual", minute=50)
    rerun.finished_at = datetime(2026, 9, 8, 0, 50)
    db.commit()
    state = _view(db)["briefing"]
    assert state["state"] == "rerun"
    assert state["generated_text"] == "09/08 08:50"
    assert _view(db, as_of=datetime(2026, 9, 8, 0, 45))["briefing"]["state"] == "failed"


@pytest.mark.parametrize(
    "status, reason, text",
    [
        ("failed", "timeout", "今日失敗：呼叫逾時"),
        ("rejected", "not_in_pool", "今日失敗：名單含候選池以外的股票"),
    ],
)
def test_a_failed_day_shows_the_list_before_as_stale(db, status, reason, text):
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status=status, reason=reason)
    view = _view(db)
    state = view["briefing"]
    assert state["state"] == "failed" and state["text"] == text
    assert state["status"] == status and state["generated_text"] is None
    # The list shown is Friday's: stale, with its own date.
    assert view["session_date"] == "2026-09-04"
    assert state["stale"] == {
        "session_date": "2026-09-04",
        "text": "舊單，非今日訊號（09/04）",
    }


def test_a_day_without_a_row_is_missing_and_the_list_before_is_stale(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    state = _view(db)["briefing"]
    assert state["state"] == "missing" and state["text"] == "今日未產出：沒有產出紀錄"
    assert state["stale"]["session_date"] == "2026-09-04"


def test_the_page_before_todays_list_is_made_shows_yesterdays_as_stale(db):
    """No date asked for (the page): the latest list is Friday's, today is Monday."""

    _reading(db, day=FRIDAY, list_date=THURSDAY)
    view = ai_list.view(db, today=MONDAY)
    assert view["session_date"] == "2026-09-04" and view["is_today"] is False
    assert view["briefing"]["day"] == "2026-09-07"
    assert view["briefing"]["state"] == "missing"
    assert view["briefing"]["stale"]["text"] == "舊單，非今日訊號（09/04）"


def test_a_replay_reads_only_the_lists_finished_by_then(db):
    """The message of 08:45 again (``as_of``): the manual run of 08:50 was not there."""

    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="cli_error", minute=21)
    _reading(db, sequence=2, trigger="manual", minute=50)
    at_0845 = datetime(2026, 9, 7, 0, 45)
    then = _view(db, as_of=at_0845)
    assert then["briefing"]["state"] == "failed"
    assert then["session_date"] == "2026-09-04"
    now = _view(db)
    assert now["briefing"]["state"] == "rerun"
    assert now["session_date"] == "2026-09-07"


# --- the message (AC-3) ------------------------------------------------------------------


def _card(db, day=MONDAY, gaps=(), as_of=None):
    reading = ai_list.view(db, session_date=day, today=day, as_of=as_of)
    return notify.content(day, reading, [], None, gaps=gaps)


def test_the_message_of_a_failed_day_keeps_the_old_list_out_of_todays_section(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="cli_error")
    card = _card(db)
    lines = notify.text(card).splitlines()
    # First the day's failure and that what follows is not today's signal.
    assert lines[0] == "AI 持有名單 今日失敗：呼叫出錯；以下是舊單，非今日訊號（09/04）"
    assert lines[1].startswith("📋 <b>AI 持有名單 2026/09/04（五）開盤前</b>")
    caption = notify.caption(card)
    assert caption.startswith("<b>AI 持有名單 09/07（一）</b>・今日失敗・")
    assert "舊單，非今日訊號（09/04）" in caption
    assert card.ai.record["briefing_state"] == "failed"
    assert card.ai.record["stale_date"] == "2026-09-04"


def test_the_message_of_a_rerun_says_so_with_its_time(db):
    _reading(db, status="failed", reason="cli_error", minute=21)
    _reading(db, sequence=2, trigger="manual", minute=50)
    card = _card(db)
    lines = notify.text(card).splitlines()
    assert lines[:2] == [TITLE, "AI 持有名單 補跑・生成 08:50・基準日 09/04"]
    assert "・補跑・3 檔・" in notify.caption(card)


def test_the_message_of_an_empty_day(db):
    _reading(db, picks=[], empty_reason="大盤偏空")
    lines = notify.text(_card(db)).splitlines()
    assert lines[1] == "AI 持有名單 今日無推薦・生成 08:22・基準日 09/04"
    assert "今天 AI 沒有列股票：大盤偏空" in lines


def test_the_gaps_line_is_under_the_state_line_in_the_text_and_the_card(db):
    from worker import notify_card

    _reading(db)
    card = _card(db, gaps=("模型 claude 找不到 CLI", "日 K 09/03（應為 09/04）"))
    lines = notify.text(card).splitlines()
    assert lines[2] == "⚠️ 缺漏：模型 claude 找不到 CLI；日 K 09/03（應為 09/04）"
    html = notify_card.card_html(card)
    assert "缺漏：模型 claude 找不到 CLI；日 K 09/03（應為 09/04）" in html
    without = _card(db)
    assert notify_card.head_height(card) > notify_card.head_height(without)


def test_a_replayed_morning_is_the_message_as_it_was(db):
    _reading(db, day=FRIDAY, list_date=THURSDAY)
    _reading(db, status="failed", reason="cli_error", minute=21)
    _reading(db, sequence=2, trigger="manual", minute=50)
    then = _card(db, as_of=datetime(2026, 9, 7, 0, 45))
    assert then.ai.state == "今日失敗" and then.ai.stale == "舊單，非今日訊號（09/04）"
    now = _card(db)
    assert now.ai.state == "補跑" and now.ai.stale is None


# --- 08:20's check (AC-2) ----------------------------------------------------------------


def test_the_model_check_is_the_jobs_preflight():
    assert preopen.model_check(lambda: (["claude"], None))[0] is True
    ok, provider, reason = preopen.model_check(lambda: (None, "not_logged_in"))
    assert (ok, reason) == (False, "not_logged_in")
    assert preopen.model_gap(provider, reason) == f"模型 {provider} 未登入"
    assert (
        preopen.model_gap("claude", "cli_not_found: claude") == "模型 claude 找不到 CLI"
    )

    def broken():
        raise OSError("disk")

    assert preopen.model_check(broken) == (False, "unknown", "error:OSError")


def _source_rows(db, *, bars=FRIDAY, chips=THURSDAY):
    from test_ai_list_view import _instrument

    instrument = _instrument(db, "1477", "聚陽")
    for day in (bars, MONDAY):
        # MONDAY's: a row after the day asked for (a replay) is not read.
        db.add(
            MarketBar(
                instrument_id=instrument.id,
                trading_date=day,
                close=1,
                adj_close=1,
                source="twse",
            )
        )
    db.add(ChipSnapshot(instrument_id=instrument.id, trading_date=chips, source="twse"))
    db.commit()


def test_the_sources_dates_against_the_list_date_and_the_day(db):
    _source_rows(db)
    checks = {
        check["name"]: check for check in preopen.source_checks(db, FRIDAY, THURSDAY)
    }
    assert checks["market_bars"]["status"] == "ok"
    assert checks["market_bars"]["latest"] == FRIDAY
    checks = {
        check["name"]: check for check in preopen.source_checks(db, MONDAY, FRIDAY)
    }
    assert checks["market_bars"]["status"] == "ok"
    assert checks["chip_snapshots"]["status"] == "stale"
    assert checks["theme_heat"]["status"] == "missing"
    # The night session is D's own.
    assert checks["futures_night"]["expected"] == MONDAY
    assert (
        preopen.source_gap(checks["chip_snapshots"]) == "法人籌碼 09/03（應為 09/04）"
    )
    assert preopen.source_gap(checks["theme_heat"]) == "題材熱度 無資料"
    assert preopen.source_gap(checks["market_bars"]) is None
    assert preopen.source_gap(checks["futures_night"]) == "台指期夜盤 無資料"


def test_the_gaps_line_is_read_back_and_none_is_said(tmp_path):
    day = MONDAY
    assert preopen.day_gaps(tmp_path, day) == (preopen.NO_CHECK,)
    path = preopen.log_path(tmp_path, day)
    path.write_text("===== start\n--- result status=checked\n", encoding="utf-8")
    assert preopen.day_gaps(tmp_path, day) == (preopen.NO_CHECK,)
    path.write_text(
        '--- gaps ["模型 claude 未登入"]\n--- gaps ["日 K 無資料"]\n', encoding="utf-8"
    )
    # The day's last check.
    assert preopen.day_gaps(tmp_path, day) == ("日 K 無資料",)
    path.write_text("--- gaps []\n", encoding="utf-8")
    assert preopen.day_gaps(tmp_path, day) == ()


@pytest.fixture
def check_env(tmp_path, monkeypatch, db):
    import argparse
    import contextlib

    from test_preopen import _list

    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    monkeypatch.setenv("STOCK_DATA_DIR", str(data))

    @contextlib.contextmanager
    def session():
        yield db

    monkeypatch.setattr(preopen, "_session", session)
    _list(db)
    db.commit()
    return argparse.Namespace(data=data, logs=data / "logs", db=db)


def _preopen(env, preflight, *extra):
    parser = __import__("argparse").ArgumentParser()
    preopen.add_arguments(parser)
    args = parser.parse_args(
        [
            "--now",
            f"{MONDAY.isoformat()}T08:20",
            "--trigger",
            "scheduler",
            "--log-dir",
            str(env.logs),
            *extra,
        ]
    )
    return preopen._Run(
        args, wait=lambda _path: (False, 0.0), preflight=preflight
    ).run()


@linux_only
def test_the_check_logs_the_model_and_the_sources_and_notify_reads_the_gaps(check_env):
    """A fake CLI that is not logged in and sources a day behind: the gaps line, read
    by 08:45 into the message."""

    assert _preopen(check_env, lambda: (None, "not_logged_in")) == 0
    log = preopen.log_path(check_env.logs, MONDAY).read_text(encoding="utf-8")
    assert "--- model status=failed provider=claude reason=not_logged_in" in log
    assert (
        "--- source name=theme_heat latest=none expected=2026-09-04 status=missing"
        in log
    )
    gaps = preopen.day_gaps(check_env.logs, MONDAY)
    assert gaps[0] == "模型 claude 未登入"
    assert "題材熱度 無資料" in gaps
    # The check itself went on.
    assert "--- result status=checked" in log


@linux_only
def test_the_health_lines_come_even_when_the_check_is_skipped(check_env):
    assert _preopen(check_env, lambda: (["claude"], None)) == 0
    assert _preopen(check_env, lambda: (["claude"], None)) == 0
    log = preopen.log_path(check_env.logs, MONDAY).read_text(encoding="utf-8")
    assert log.count("--- model status=ok provider=claude") == 2
    assert "reason=already_checked" in log
    assert log.count("--- gaps ") == 2


def test_in_maintenance_a_database_that_cannot_be_read_is_still_a_skip(
    check_env, monkeypatch
):
    """#1603 review 7817539723: mid deploy or init-db, ``_decide`` raising is
    ``skipped reason=maintenance`` as before, not ``failed`` (no preopen_failed)."""

    def broken(_self):
        raise RuntimeError("no such table")

    monkeypatch.setattr(preopen._Run, "_decide", broken)
    monkeypatch.setattr(preopen.job, "maintenance_state", lambda _dir: {"on": True})
    assert _preopen(check_env, lambda: (["claude"], None)) == 0
    log = preopen.log_path(check_env.logs, MONDAY).read_text(encoding="utf-8")
    assert "--- health skipped reason=maintenance error=RuntimeError" in log
    assert "status=skipped reason=maintenance" in log
    monkeypatch.setattr(preopen.job, "maintenance_state", lambda _dir: None)
    assert _preopen(check_env, lambda: (["claude"], None)) == 1
    log = preopen.log_path(check_env.logs, MONDAY).read_text(encoding="utf-8")
    assert "status=failed reason=error:RuntimeError" in log


# --- the send record (AC-4) --------------------------------------------------------------


def _records(db):
    return db.scalars(select(NotifySend).order_by(NotifySend.id)).all()


@linux_only
def test_a_send_writes_one_record_a_message(run_env):  # noqa: F811
    server = run_env.telegram()
    assert _send(run_env) == 0
    assert len(server.requests) == 1
    with notify._session() as db:
        rows = _records(db)
        assert len(rows) == 1
        row = rows[0]
        reading = db.scalars(select(AiListReading)).one()
    assert row.session_date == MONDAY and row.kind == "hold"
    assert row.trigger == "scheduler" and row.outcome == "sent"
    assert row.mode == "photo" and "message_id=1" in row.detail
    assert row.briefing_state == "new" and row.stale_date is None
    assert row.reading_id == reading.id == row.day_reading_id
    assert row.prompt_version == "ai_hold_v1" and row.input_hash == "0" * 64
    assert row.input_location == f"ai_list_readings:{reading.id}.input_json"
    assert row.message_text.startswith(TITLE)
    assert row.text_sha256 == notify.digest(row.message_text.encode("utf-8"))
    assert row.card_pages == 1
    assert row.card_sha256 == notify.card_digest([FAKE_PNG])
    assert [pick["symbol"] for pick in row.picks_json] == ["1477", "2618", "9999"]
    assert row.picks_json[0]["reasons"]
    assert row.gaps_json == [preopen.NO_CHECK]
    log = _log(run_env)
    assert f"--- record kind=hold id={row.id}" in log
    assert "--- state kind=hold state=new" in log


@linux_only
def test_a_second_send_of_the_day_adds_rows_and_never_changes_one(two_lists):  # noqa: F811
    """The short message refused, the hold one sent; the catch-up sends the short one:
    three rows, the first kept as it was."""

    refused = (400, {"ok": False, "description": "Bad Request: chat not found"})
    two_lists.telegram(refused, refused)
    assert _send(two_lists) == 1
    with notify._session() as db:
        first = [(row.id, row.kind, row.outcome, row.run_id) for row in _records(db)]
    assert [(kind, outcome) for _id, kind, outcome, _run in first] == [
        ("short", "failed"),
        ("hold", "sent"),
    ]
    assert first[0][3] == first[1][3]
    assert _send(two_lists, trigger="manual") == 0
    with notify._session() as db:
        rows = _records(db)
    assert [(row.id, row.kind, row.outcome, row.run_id) for row in rows[:2]] == first
    assert (rows[2].kind, rows[2].outcome, rows[2].trigger) == (
        "short",
        "sent",
        "manual",
    )
    assert rows[2].run_id != first[0][3]


@linux_only
@pytest.mark.parametrize("broken", ["send_row", "maintenance_state"])
def test_a_record_that_cannot_be_made_never_stops_the_next_message(
    two_lists,  # noqa: F811
    monkeypatch,
    broken,
):
    """#1603 review: shaping the row or reading the maintenance mark raising is one
    ``--- record failed`` line; both messages go all the same."""

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    target = notify.job if broken == "maintenance_state" else notify
    monkeypatch.setattr(target, broken, boom)
    server = two_lists.telegram()
    assert _send(two_lists) == 0
    assert len(server.requests) == 2
    log = _log(two_lists)
    assert "--- record failed kind=short error=RuntimeError" in log
    assert "--- record failed kind=hold error=RuntimeError" in log
    with notify._session() as db:
        assert _records(db) == []


@linux_only
def test_a_write_that_fails_logs_its_own_error_and_puts_the_timeout_back(
    two_lists,  # noqa: F811
    monkeypatch,
):
    """#1603 review 7818849106: a write refused by the database (here a NOT NULL
    column left empty) is logged as that error, not the rollback the session wanted
    after it, and the connection waits the engine's 30 s again."""

    from app.db import SQLITE_BUSY_TIMEOUT_MS

    assert notify.RECORD_BUSY_TIMEOUT_MS <= 5000 < SQLITE_BUSY_TIMEOUT_MS
    real = notify.send_row

    def broken(*args, **kwargs):
        return {**real(*args, **kwargs), "kind": None}

    monkeypatch.setattr(notify, "send_row", broken)
    server = two_lists.telegram()
    assert _send(two_lists) == 0
    assert len(server.requests) == 2
    log = _log(two_lists)
    assert "--- record failed kind=short error=IntegrityError" in log
    assert "--- record failed kind=hold error=IntegrityError" in log
    with notify._session() as db:
        assert _records(db) == []
        waits = db.execute(text("PRAGMA busy_timeout")).scalar()
    assert waits == SQLITE_BUSY_TIMEOUT_MS


def test_the_record_is_append_only(db):
    row = NotifySend(
        **notify.send_row(
            "a" * 32,
            notify.content(MONDAY, None, [], None),
            "manual",
            datetime(2026, 9, 7, 0, 45),
            ok=True,
            summary="mode=text attempts=1 message_id=1",
            body="x",
            line="y",
            pages=[],
        )
    )
    db.add(row)
    db.commit()
    assert row.mode == "text" and row.card_sha256 is None
    with pytest.raises(DatabaseError, match="append-only"):
        db.execute(text("UPDATE notify_sends SET outcome = 'failed'"))
    db.rollback()
    with pytest.raises(DatabaseError, match="append-only"):
        db.execute(text("DELETE FROM notify_sends"))
    db.rollback()
    assert db.scalar(select(func.count()).select_from(NotifySend)) == 1


def _guards(engine) -> set[str]:
    with engine.connect() as connection:
        return {
            name
            for (name,) in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE tbl_name = 'notify_sends'"
            )
        }


def test_the_migration_makes_the_table_and_its_guards_and_goes_down(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from sqlalchemy import create_engine

    from app.migration_revisions import REVISIONS
    from test_commodity_prices import _alembic

    revision = "0080_notify_sends"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        assert {
            "notify_sends",
            "notify_sends_no_update",
            "notify_sends_no_delete",
        } <= _guards(engine)
        command.downgrade(config, previous)
        assert _guards(engine) == set()
    finally:
        engine.dispose()


def _shape(bind) -> tuple:
    from sqlalchemy import inspect as sa_inspect

    present = sa_inspect(bind)
    columns = sorted(
        (c["name"], str(c["type"]), c["nullable"])
        for c in present.get_columns("notify_sends")
    )
    indexes = sorted(
        (i["name"], tuple(i["column_names"]))
        for i in present.get_indexes("notify_sends")
    )
    keys = sorted(
        (tuple(k["constrained_columns"]), k["referred_table"])
        for k in present.get_foreign_keys("notify_sends")
    )
    return columns, indexes, keys


def test_the_migration_creates_the_table_again_after_going_down_as_the_model_does(
    tmp_path,
):
    """#1603 review: from scratch the first migration already makes every model table,
    so 0080's own ``op.create_table`` runs only after a downgrade.  Up again, its table
    and guards are the model's (``create_all`` with ``NOTIFY_SEND_GUARDS``)."""

    pytest.importorskip("alembic")
    from alembic import command
    from sqlalchemy import create_engine

    from app.migration_revisions import REVISIONS
    from test_commodity_prices import _alembic

    revision = "0080_notify_sends"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        command.downgrade(config, previous)
        assert _guards(engine) == set()
        command.upgrade(config, revision)
        assert {
            "notify_sends",
            "notify_sends_no_update",
            "notify_sends_no_delete",
        } <= _guards(engine)
        Base.metadata.create_all(
            created,
            tables=[
                Base.metadata.tables["notify_sends"],
                Base.metadata.tables["ai_list_readings"],
            ],
        )
        assert _shape(engine) == _shape(created)
        assert _guards(engine) == _guards(created)
    finally:
        engine.dispose()
        created.dispose()
