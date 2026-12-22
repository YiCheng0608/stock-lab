"""The quant plus AI review ``role=quant_review`` (#1686): its candidates are
#1608's frozen definition (one fixture through ``worker.quant_review`` and
``tools/research/same_pool_compare.py``), it reads after the champion and the
challenger with the champion's prompt and schema, and whatever it does leaves
the champion's rows, exit and 08:45 message (``app.ai_list.view``) as they were.

The DB is test_premarket_ai's ``world`` (D = Tuesday 2026-11-24, L = Monday
2026-11-23) and, for the short list, test_ai_short's ``short_world``.  No test
calls the real CLI.
"""

from __future__ import annotations

import io
import json
import sqlite3
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session
from test_ai_list import _args, _frozen, answer, good_pick, ok, replying
from test_ai_list import job as hold_job
from test_ai_list import run_env as list_run_env  # noqa: F401
from test_ai_short import job as short_job
from test_ai_short import run_env as short_run_env  # noqa: F401
from test_ai_short import short_world as ai_short_world  # noqa: F401
from test_premarket_ai import (
    BROKEN,
    D,
    L,
    RATE_LIMITED,
    TIMEOUT,
    FakeCli,
    linux_only,
    pool_run,
    tpe,
)

# test_premarket_ai's fixtures under other names (see test_ai_list).
from test_premarket_ai import db as premarket_db  # noqa: F401
from test_premarket_ai import no_network as premarket_no_network  # noqa: F401
from test_premarket_ai import world as premarket_world  # noqa: F401
from test_same_pool_compare import tool

from app import ai_list as view_module
from app.models import (
    AiListPick,
    AiListReading,
    Base,
    CandidatePoolItem,
    CandidatePoolRun,
    IngestionRun,
    Instrument,
)
from worker import (
    ai_list,
    ai_list_reading,
    ai_short_reading,
    quant_review,
)

ROLE = "quant_review"
HOLD_V1 = "ai_hold_v1"
SHORT_V1 = "ai_short_v1"
# Before D's 09:00 open (01:00 UTC): the clock the readings' finished_at is on.
BEFORE_OPEN = datetime(2026, 11, 24, 0, 30)
AFTER_OPEN = datetime(2026, 11, 24, 1, 0, 5)


@pytest.fixture(autouse=True)
def no_network(request):
    return request.getfixturevalue("premarket_no_network")


@pytest.fixture
def db(request):
    return request.getfixturevalue("premarket_db")


@pytest.fixture
def world(request):
    return request.getfixturevalue("premarket_world")


@pytest.fixture
def short_world(request):
    return request.getfixturevalue("ai_short_world")


@pytest.fixture
def hold_env(request):
    return request.getfixturevalue("list_run_env")


@pytest.fixture
def short_env(request):
    return request.getfixturevalue("short_run_env")


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """The readings' UTC clock, before D's open unless a test moves it."""

    now = [BEFORE_OPEN]
    monkeypatch.setattr(ai_list_reading, "utcnow", lambda: now[0])
    return now


@pytest.fixture
def alone(monkeypatch):
    """The champion and the review: no challenger."""

    monkeypatch.setattr(ai_list_reading, "CHALLENGER_VERSIONS", ())
    monkeypatch.setattr(ai_short_reading, "CHALLENGER_VERSIONS", ())


# --- AC-1: the candidates are #1608's ------------------------------------------------


def test_the_constants_are_the_frozen_tools():
    assert quant_review.ROLE == tool.QUANT_REVIEW
    assert quant_review.REVIEW_CANDIDATES == tool.REVIEW_CANDIDATES == 10
    assert quant_review.MARKET_TIER == tool.MARKET_TIER == 5
    assert quant_review.POOL_VERSIONS == {
        kind: spec.versions for kind, spec in tool.KINDS.items()
    }
    assert quant_review.OPEN_UTC.isoformat() == tool.OPEN_UTC
    assert quant_review.DONE_AFTER_OPEN == tool.DONE_AFTER_OPEN
    assert quant_review.NO_RANK == 10**9
    # The tool is not changed by #1686: its frozen definitions stand.
    assert tool.definitions_sha256() == (
        "9fbfbc77e5308bbce2fbb03a4cb063f040ec798cf6ecfd938ff4fbee4d34c510"
    )


T1, T2, T3, T4 = (date(2026, 12, d) for d in (28, 29, 30, 31))


def _pool(db, day, version, phase, items):
    """A stored run of DAY: ITEMS are (instrument id, rank, tier, selected)."""

    run = CandidatePoolRun(
        trading_date=day,
        version=version,
        phase=phase,
        status="computed",
        cap=40,
        computed_at=datetime(day.year, day.month, day.day, 13, 40),
    )
    db.add(run)
    db.flush()
    for iid, rank, tier, selected in items:
        db.add(
            CandidatePoolItem(
                run_id=run.id,
                trading_date=day,
                version=version,
                phase=phase,
                instrument_id=iid,
                rank=rank,
                tier=tier,
                selected=selected,
                source_count=1,
            )
        )
    db.flush()
    return run


@pytest.fixture
def pools(tmp_path):
    """One file both sides read: T1 two hold versions (the later id wins) with
    13 selected tier-5 names (one without a rank) among others, a morning run
    and a short pool; T2 no tier-5 name; T3 a morning run only; T4 nothing."""

    path = tmp_path / "pools.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for iid in range(1, 31):
            db.add(
                Instrument(
                    id=iid,
                    exchange="TWSE",
                    symbol=f"{1000 + iid}",
                    name=f"N{iid}",
                    instrument_type="stock",
                    status="active",
                )
            )
        db.flush()
        # The earlier version of T1: every name tier 5, not the one read.
        _pool(db, T1, "candidate_pool_v1", "evening",
              [(iid, iid, 5, True) for iid in range(1, 16)])  # fmt: skip
        hold = (
            [(1, 1, 1, True), (2, 2, 4, True), (3, 3, 3, True)]
            # tier 5 out of rank order in the table, rank 20 last of them
            + [(30 - k, 4 + k, 5, True) for k in range(11)]
            + [(5, None, 5, True), (6, 25, 5, False), (7, 26, 2, True)]
        )  # fmt: skip
        _pool(db, T1, "candidate_pool_v2", "evening", hold)
        _pool(db, T1, "candidate_pool_v2", "morning", [(8, 1, 5, True)])
        _pool(db, T1, "short_pool_v1", "evening",
              [(9, 1, 5, True), (10, 2, 2, True), (11, 3, 5, True),
               (12, None, 5, True), (13, 4, 5, False)])  # fmt: skip
        _pool(db, T2, "candidate_pool_v2", "evening",
              [(1, 1, 1, True), (2, 2, 4, True)])  # fmt: skip
        _pool(db, T3, "candidate_pool_v2", "morning", [(8, 1, 5, True)])
        db.commit()
    engine.dispose()
    return path


def test_one_fixture_gives_the_tool_and_the_job_the_same_candidates(pools):
    """AC-1: the tool's stored pool and quant order, first REVIEW_CANDIDATES, and
    the job's selection on the same database: equal on every day and kind."""

    con = sqlite3.connect(pools)
    engine = create_engine(f"sqlite:///{pools}")
    try:
        with Session(engine) as db:
            for kind in ("hold", "short"):
                stored = tool.stored_pools(con, kind)
                for day in (T1, T2, T3, T4):
                    pool = stored.get(day)
                    expected = (
                        None
                        if pool is None
                        else tool.quant_names(pool, tool.REVIEW_CANDIDATES)
                    )
                    chosen = quant_review.selection(db, kind, day)
                    got = None if chosen is None else chosen.instrument_ids
                    assert got == expected, (kind, day)
                    if chosen is not None:
                        assert chosen.run_id == pool.run_id
                        # The pure quant group is the first TOP of the same list.
                        assert got[: tool.TOP] == tool.quant_names(pool)
            # By hand: v2 (the later id), tier 5 by rank, the first ten.
            assert quant_review.selection(db, "hold", T1).instrument_ids == [
                30, 29, 28, 27, 26, 25, 24, 23, 22, 21,
            ]  # fmt: skip
            assert quant_review.selection(db, "short", T1).instrument_ids == [
                9, 11, 12,
            ]  # fmt: skip
            assert quant_review.selection(db, "hold", T2).instrument_ids == []
            assert quant_review.selection(db, "hold", T3) is None
            assert quant_review.selection(db, "short", T2) is None
    finally:
        con.close()
        engine.dispose()


def _tiers(db, run, tiers):
    """Set RUN's items' tiers: {instrument id: tier}."""

    for item in db.scalars(
        select(CandidatePoolItem).where(CandidatePoolItem.run_id == run.id)
    ):
        item.tier = tiers.get(item.instrument_id, item.tier)
    db.commit()


def _hold_pool(env):
    """L's evening candidate pool: 2412, 2330 (tier 5, in that order) and 3711
    (tier 2), all selected; read by the champion at 08:21."""

    world = env.world
    run = pool_run(
        env.db,
        "evening",
        [
            (world.listed[1], True, ["rule_signal"]),
            (world.listed[0], True, ["rule_signal", "hot_theme"]),
            (world.busy, True, ["volume_up"]),
        ],
        computed=tpe(L, 21, 50),
    )
    _tiers(env.db, run, {world.listed[0].id: 5, world.listed[1].id: 5})
    return run


def _log(env, prefix="ai-list") -> str:
    return (env.logs / f"{prefix}-20261124.log").read_text(encoding="utf-8")


def _readings(db, role=None):
    query = select(AiListReading).order_by(AiListReading.id)
    if role:
        query = query.where(AiListReading.role == role)
    return db.scalars(query).all()


def _payload(prompt):
    return json.loads(prompt.split("<input>\n", 1)[1].rsplit("\n</input>", 1)[0])


def _two(payload):
    """Both review candidates, 2330 first."""

    return replying(lambda p: answer(p, [good_pick(), good_pick("2412", 2)]))(payload)


@linux_only
def test_the_review_follows_the_champion_and_the_challengers(hold_env):
    run = _hold_pool(hold_env)
    cli = FakeCli(ok, ok, ok, _two)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out
    champion, second, third, review = _readings(hold_env.db)
    assert [row.role for row in (champion, second, third, review)] == [
        "champion",
        "challenger",
        "challenger",
        ROLE,
    ]
    # The champion read the whole pool; the review only the tier-5 names.
    assert [item["symbol"] for item in champion.input_json["candidates"]] == [
        "2412",
        "2330",
        "3711",
    ]
    sent = _payload(cli.prompts[3])
    assert [item["symbol"] for item in sent["candidates"]] == ["2412", "2330"]
    # Each candidate is the champion's item as it was (facts not made apart).
    by_symbol = {item["symbol"]: item for item in champion.input_json["candidates"]}
    assert sent["candidates"] == [by_symbol["2412"], by_symbol["2330"]]
    assert {k: v for k, v in sent.items() if k != "candidates"} == {
        k: v for k, v in champion.input_json.items() if k != "candidates"
    }
    # The champion's prompt, schema and model; its own role and rows.
    assert (review.prompt_version, review.list_kind, review.status) == (
        HOLD_V1,
        "hold",
        "done",
    )
    assert review.prompt_sha256 == champion.prompt_sha256
    assert review.prompt_sha256 == ai_list_reading.PROMPTS[HOLD_V1]
    assert review.schema_sha256 == champion.schema_sha256
    assert review.model_alias == champion.model_alias == "sonnet"
    assert review.llm_model == champion.llm_model
    assert cli.argv[3] == cli.argv[0]
    assert review.input_json == sent and review.input_hash != champion.input_hash
    assert review.checks_json[ROLE] == {
        "pool_run_id": run.id,
        "pool_version": "candidate_pool_v1",
        "pool_status": "computed",
        "market_tier": 5,
        "candidates": [
            {"instrument_id": hold_env.world.listed[1].id, "symbol": "2412"},
            {"instrument_id": hold_env.world.listed[0].id, "symbol": "2330"},
        ],
    }
    picks = hold_env.db.scalars(
        select(AiListPick).where(AiListPick.reading_id == review.id)
    ).all()
    assert [(p.rank, p.symbol, p.role) for p in picks] == [
        (1, "2330", ROLE),
        (2, "2412", ROLE),
    ]
    ingestion = hold_env.db.get(IngestionRun, review.ingestion_run_id)
    assert ingestion.metadata_json["reading"]["role"] == ROLE
    lines = _log(hold_env).splitlines()
    order = [
        next(i for i, line in enumerate(lines) if line.startswith(prefix))
        for prefix in (
            "--- champion status=done",
            "--- challenger status=done",
            f"--- {ROLE} input session_date=2026-11-24 list_date=2026-11-23"
            f" pool_run_id={run.id} pool_version=candidate_pool_v1 stocks=2"
            " symbols=2412,2330",
            f"--- {ROLE} status=done",
            f"--- {ROLE} stored reading_id={review.id}",
            "--- result status=done",
        )
    ]
    assert order == sorted(order)
    result = next(line for line in lines if line.startswith("--- result"))
    assert "prompt_version=ai_hold_v1" in result and "picks=1" in result


@linux_only
def test_the_tool_reads_the_jobs_row_as_the_reviews_decision(hold_env, alone):
    """The same database through #1608's readers: the stored pool's quant order
    is what was sent, and the row is that morning's review with its ranks."""

    _hold_pool(hold_env)
    hold_job(hold_env, FakeCli(ok, _two))
    con = hold_env.db.connection().connection.driver_connection
    pool = tool.stored_pools(con, "hold")[L]
    review = _readings(hold_env.db, ROLE)[0]
    ids = [c["instrument_id"] for c in review.checks_json[ROLE]["candidates"]]
    assert ids == tool.quant_names(pool, tool.REVIEW_CANDIDATES)
    found = tool.review_days(con)[("hold", L.isoformat())]
    assert found["statuses"] == ["done"] and found["reading"]["id"] == review.id
    names, _levels = tool.reading_picks(con, review.id)
    assert names == [hold_env.world.listed[0].id, hold_env.world.listed[1].id]


@linux_only
def test_no_evening_pool_is_no_decision_without_a_call(hold_env, alone):
    """The champion reads the stand-in pool; the review has no stored pool."""

    cli = FakeCli(ok)
    code, _ = hold_job(hold_env, cli)
    assert code == 0 and len(cli.prompts) == 1
    champion, review = _readings(hold_env.db)
    assert champion.pool_phase == "interim"
    assert (review.role, review.status, review.reason, review.attempts) == (
        ROLE,
        "failed",
        "no_evening_pool",
        0,
    )
    assert review.input_json["candidates"] == []
    assert review.prompt_version == HOLD_V1
    assert review.checks_json[ROLE]["pool_run_id"] is None
    log = _log(hold_env)
    assert f"--- {ROLE} input" in log and "pool_run_id=none" in log
    assert f"--- {ROLE} status=failed reason=no_evening_pool" in log


@linux_only
def test_no_tier_five_name_is_no_call(hold_env, alone):
    run = _hold_pool(hold_env)
    _tiers(hold_env.db, run, {row.id: 3 for row in hold_env.world.listed})
    cli = FakeCli(ok)
    code, _ = hold_job(hold_env, cli)
    assert code == 0 and len(cli.prompts) == 1
    review = _readings(hold_env.db, ROLE)[0]
    assert (review.status, review.reason) == ("failed", "no_candidates")


@linux_only
def test_a_name_the_champion_did_not_read_is_no_call(hold_env, alone):
    """Another evening run of L stored later under a version the champion does
    not read (``stored_run``): the review's definition (the latest id of
    ``candidate_pool_%``) names a stock outside the champion's input."""

    _hold_pool(hold_env)
    world = hold_env.world
    late = pool_run(
        hold_env.db,
        "evening",
        [(world.signalled, True, ["rule_signal"])],
        computed=tpe(L, 21, 55),
        version="candidate_pool_x",
    )
    _tiers(hold_env.db, late, {world.signalled.id: 5})
    cli = FakeCli(ok)
    code, _ = hold_job(hold_env, cli)
    assert code == 0 and len(cli.prompts) == 1
    review = _readings(hold_env.db, ROLE)[0]
    assert (review.status, review.reason) == ("failed", "candidate_not_in_input")
    assert review.checks_json[ROLE]["pool_run_id"] == late.id


@linux_only
def test_the_short_review_reads_the_short_pool(short_env, alone):
    world = short_env.world
    _tiers(short_env.db, world.short_run, {world.listed[1].id: 5, world.watched.id: 5})
    cli = FakeCli(ok, ok)
    code, _ = short_job(short_env, cli)
    assert code == 0
    champion, review = _readings(short_env.db)
    assert (review.role, review.list_kind, review.prompt_version) == (
        ROLE,
        "short",
        SHORT_V1,
    )
    assert [item["symbol"] for item in _payload(cli.prompts[1])["candidates"]] == [
        "2412",
        "2603",
    ]
    assert review.prompt_sha256 == champion.prompt_sha256
    assert review.schema_sha256 == champion.schema_sha256
    # The answer picked 2330, not handed to the review: rejected, no picks.
    assert (review.status, review.reason) == ("rejected", "not_in_pool")
    assert "free_mb=" in next(
        line
        for line in _log(short_env, "ai-short").splitlines()
        if line.startswith(f"--- {ROLE} status=")
    )
    assert champion.status == "done"


@linux_only
def test_a_done_short_review_keeps_its_horizon(short_env, alone):
    world = short_env.world
    _tiers(short_env.db, world.short_run, {world.listed[0].id: 5})
    code, _ = short_job(short_env, FakeCli(ok, ok))
    assert code == 0
    champion, review = _readings(short_env.db)
    assert review.status == "done"
    assert review.checks_json["horizon_end"] == champion.checks_json["horizon_end"]
    assert "theme_over_limit" in review.checks_json
    assert f"--- {ROLE} stored reading_id=" in _log(short_env, "ai-short")


@linux_only
def test_off_is_the_run_before_1686(hold_env, alone, monkeypatch):
    """The old program: no review row, call or line."""

    _hold_pool(hold_env)
    monkeypatch.setattr(quant_review, "ENABLED", False)
    cli = FakeCli(ok)
    hold_job(hold_env, cli)
    assert len(cli.prompts) == 1
    assert [row.role for row in _readings(hold_env.db)] == ["champion"]
    assert ROLE not in _log(hold_env)


# --- AC-2: the champion left as it was -------------------------------------------------


def _seen(db, kind="hold"):
    """What the page and 08:45 message read: ``app.ai_list.view``."""

    shown = view_module.view(db, D, today=D, kind=kind)
    shown.pop("generated_at", None)
    return shown


def _without_reviews(db):
    ids = [row.id for row in _readings(db, ROLE)]
    db.execute(delete(AiListPick).where(AiListPick.reading_id.in_(ids)))
    db.execute(delete(AiListReading).where(AiListReading.id.in_(ids)))
    db.commit()


@linux_only
@pytest.mark.parametrize(
    "second, status, reason",
    [
        (RATE_LIMITED, "failed", "rate_limited"),
        (TIMEOUT, "failed", "timeout"),
        (BROKEN, "failed", "invalid_json"),
        (replying(lambda p: answer(p, [good_pick(rank=2)])), "rejected", None),
    ],
)
def test_a_failed_review_leaves_the_champion_and_the_message(
    hold_env, alone, second, status, reason
):
    _hold_pool(hold_env)
    code, out = hold_job(hold_env, FakeCli(ok, second, second))
    assert code == 0 and "ai-list status=done" in out
    champion = _readings(hold_env.db, "champion")[0]
    (review,) = _readings(hold_env.db, ROLE)
    assert review.status == status
    if reason:
        assert review.reason == reason
    log = _log(hold_env)
    assert f"--- {ROLE} status={status}" in log
    assert "--- result status=done" in log and "end exit=0" in log
    seen = _seen(hold_env.db)
    before = _frozen(champion)
    _without_reviews(hold_env.db)
    hold_env.db.refresh(champion)
    assert _frozen(champion) == before
    assert _seen(hold_env.db) == seen


@linux_only
def test_a_failed_champion_keeps_its_exit_with_a_done_review(hold_env, alone):
    """Exit 1 is the champion's; the page has no list of D though the review is
    done (view and notify never read it)."""

    _hold_pool(hold_env)
    code, out = hold_job(hold_env, FakeCli(RATE_LIMITED, ok))
    assert code == 1 and "ai-list status=failed" in out
    roles = {row.role: row.status for row in _readings(hold_env.db)}
    assert roles == {"champion": "failed", ROLE: "done"}
    assert _seen(hold_env.db)["status"] == "missing"
    assert view_module.shown_reading(hold_env.db, D) is None
    assert view_module.day_reading(hold_env.db, D, "hold").role == "champion"
    result = next(
        line for line in _log(hold_env).splitlines() if line.startswith("--- result")
    )
    assert "status=failed reason=rate_limited" in result


@linux_only
def test_an_error_in_the_review_is_caught(hold_env, alone, monkeypatch):
    _hold_pool(hold_env)

    def broken(db, kind, day):
        raise RuntimeError("no table")

    monkeypatch.setattr(quant_review, "selection", broken)
    cli = FakeCli(ok)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out and len(cli.prompts) == 1
    assert [row.role for row in _readings(hold_env.db)] == ["champion"]
    log = _log(hold_env)
    assert (
        f'--- {ROLE} status=failed reason=error:RuntimeError detail="no table"' in log
    )
    assert "--- result status=done" in log


@linux_only
def test_no_time_left_after_the_champion_and_a_challenger(hold_env):
    """The champion and the first challenger used the time: no call for the second
    (#1741) nor the review."""

    _hold_pool(hold_env)
    now = [0.0]

    def slow(payload):
        now[0] += 330
        return ok(payload)

    cli = FakeCli(slow, slow)
    args = _args(
        ai_list,
        "--now",
        f"{D.isoformat()}T08:21",
        "--trigger",
        "scheduler",
        "--log-dir",
        str(hold_env.logs),
        "--min-free-memory-gb",
        "0",
    )
    code = ai_list._Run(args, runner=cli, out=io.StringIO(), clock=lambda: now[0]).run()
    assert code == 0 and len(cli.prompts) == 2
    assert [(row.role, row.status) for row in _readings(hold_env.db)] == [
        ("champion", "done"),
        ("challenger", "done"),
        ("challenger", "failed"),
        (ROLE, "failed"),
    ]
    review = _readings(hold_env.db, ROLE)[0]
    assert (review.reason, review.attempts) == ("no_time", 0)
    assert "--- result status=done" in _log(hold_env)


@linux_only
def test_done_after_the_open_is_not_that_mornings_decision(hold_env, alone, clock):
    """AC-2: finished at 09:00:05 Taipei: ``done_after_open``, no pick rows; the
    champion, its exit and the message as they were; #1608's reader agrees."""

    _hold_pool(hold_env)

    def late(payload):
        clock[0] = AFTER_OPEN
        return ok(payload)

    code, out = hold_job(hold_env, FakeCli(ok, late))
    assert code == 0 and "ai-list status=done" in out
    champion = _readings(hold_env.db, "champion")[0]
    review = _readings(hold_env.db, ROLE)[0]
    assert champion.status == "done" and champion.finished_at == BEFORE_OPEN
    assert (review.status, review.finished_at) == ("done_after_open", AFTER_OPEN)
    assert review.output_json["picks"][0]["symbol"] == "2330"
    assert (
        hold_env.db.scalars(
            select(AiListPick).where(AiListPick.reading_id == review.id)
        ).all()
        == []
    )
    run = hold_env.db.get(IngestionRun, review.ingestion_run_id)
    assert run.metadata_json["reading"]["status"] == "done_after_open"
    assert f"--- {ROLE} status=done_after_open" in _log(hold_env)
    con = hold_env.db.connection().connection.driver_connection
    found = tool.review_days(con)[("hold", L.isoformat())]
    assert found == {
        "list_kind": "hold",
        "list_date": L.isoformat(),
        "statuses": ["done_after_open"],
        "reading": None,
    }
    # Once a day: a later run makes no call.
    cli = FakeCli()
    hold_job(hold_env, cli, at="08:40")
    assert cli.prompts == []
    seen = _seen(hold_env.db)
    _without_reviews(hold_env.db)
    assert _seen(hold_env.db) == seen


def test_the_open_is_0100_utc_of_d():
    outcome = ai_list_reading.Outcome(
        role=ROLE,
        prompt_version=HOLD_V1,
        prompt_sha256="x",
        status="done",
        reason=None,
        error=None,
        output={},
        checks={},
        finished_at=datetime(2026, 11, 24, 0, 59, 59),
    )
    quant_review.settle(outcome, D)
    assert outcome.status == "done"
    outcome.finished_at = datetime(2026, 11, 24, 1, 0)
    quant_review.settle(outcome, D)
    assert outcome.status == "done_after_open"
    failed = ai_list_reading.Outcome(
        role=ROLE,
        prompt_version=HOLD_V1,
        prompt_sha256="x",
        status="failed",
        reason="timeout",
        error=None,
        output=None,
        checks={},
        finished_at=AFTER_OPEN,
    )
    quant_review.settle(failed, D)
    assert failed.status == "failed"


@linux_only
def test_a_rerun_reads_only_the_review_once(hold_env, alone):
    """The champion done at 08:21, the review failed: 08:30 reads the review
    again (input made again, the same), then nothing."""

    _hold_pool(hold_env)
    code, _ = hold_job(hold_env, FakeCli(ok, RATE_LIMITED))
    assert code == 0
    champion = _readings(hold_env.db, "champion")[0]
    before = _frozen(champion)
    cli = FakeCli(ok)
    code, _ = hold_job(hold_env, cli, at="08:30")
    assert code == 0 and len(cli.prompts) == 1
    assert "--- result status=skipped reason=already_done" in _log(hold_env)
    reviews = _readings(hold_env.db, ROLE)
    assert [(row.sequence, row.status) for row in reviews] == [
        (1, "failed"),
        (2, "done"),
    ]
    assert reviews[0].input_hash == reviews[1].input_hash
    hold_env.db.refresh(champion)
    assert _frozen(champion) == before
    cli = FakeCli()
    hold_job(hold_env, cli, at="08:40")
    assert cli.prompts == []
    assert (
        f"--- {ROLE} status=skipped reason=already_done prompt_version={HOLD_V1}"
        in _log(hold_env)
    )


@linux_only
def test_a_failed_short_review_leaves_the_champion(short_env, alone):
    world = short_env.world
    _tiers(short_env.db, world.short_run, {world.listed[0].id: 5})
    code, _ = short_job(short_env, FakeCli(ok, TIMEOUT, TIMEOUT))
    assert code == 0
    assert {row.role: row.status for row in _readings(short_env.db)} == {
        "champion": "done",
        ROLE: "failed",
    }
    seen = _seen(short_env.db, "short")
    _without_reviews(short_env.db)
    assert _seen(short_env.db, "short") == seen
    assert "--- result status=done" in _log(short_env, "ai-short")


def test_a_tie_in_rank_goes_by_instrument_id(tmp_path):
    """Same rank: the lower instrument id first, as the tool's (rank, id) sort,
    whatever order the rows were stored in."""

    path = tmp_path / "ties.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for iid in range(1, 6):
            db.add(
                Instrument(
                    id=iid,
                    exchange="TWSE",
                    symbol=f"{1000 + iid}",
                    name=f"N{iid}",
                    instrument_type="stock",
                    status="active",
                )
            )
        db.flush()
        _pool(db, T1, "candidate_pool_v2", "evening",
              [(4, 2, 5, True), (3, 2, 5, True), (5, 1, 5, True),
               (2, None, 5, True), (1, None, 5, True)])  # fmt: skip
        db.commit()
        con = sqlite3.connect(path)
        try:
            pool = tool.stored_pools(con, "hold")[T1]
            expected = tool.quant_names(pool, tool.REVIEW_CANDIDATES)
        finally:
            con.close()
        got = quant_review.selection(db, "hold", T1).instrument_ids
    engine.dispose()
    assert got == expected == [5, 3, 4, 1, 2]


@linux_only
def test_maintenance_during_the_review_stores_no_review(hold_env, alone):
    """Maintenance turned on during the review's call: the champion is stored and
    done, the review is logged ``not_stored`` and leaves no row."""

    from worker import job as worker_job

    _hold_pool(hold_env)

    def deploy_starts(payload):
        worker_job.maintenance_on(hold_env.data, "deploy")
        return _two(payload)

    try:
        code, _ = hold_job(hold_env, FakeCli(ok, deploy_starts))
    finally:
        worker_job.maintenance_off(hold_env.data, "deploy")
    assert code == 0
    log = _log(hold_env)
    assert f"--- {ROLE} not_stored reason=maintenance" in log
    assert "--- result status=done" in log
    hold_env.db.rollback()
    assert [row.role for row in _readings(hold_env.db)] == ["champion"]
    assert not [
        run
        for run in hold_env.db.scalars(select(IngestionRun))
        if ((run.metadata_json or {}).get("reading") or {}).get("role") == ROLE
    ]


@linux_only
def test_an_error_before_the_review_starts_is_caught(hold_env, alone, monkeypatch):
    """The review's own setup (its profile) failing is the review's failure: the
    champion's result and exit stand."""

    _hold_pool(hold_env)

    def no_profiles_after_the_champion(self, *args):
        # The challenger's slot: the champion's outcome is final by now.
        monkeypatch.setattr(ai_list_reading, "PROFILES", {})

    monkeypatch.setattr(ai_list._Run, "_challengers", no_profiles_after_the_champion)
    cli = FakeCli(ok)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out and len(cli.prompts) == 1
    assert [row.role for row in _readings(hold_env.db)] == ["champion"]
    log = _log(hold_env)
    assert f"--- {ROLE} status=failed reason=error:KeyError" in log
    assert "--- result status=done" in log
