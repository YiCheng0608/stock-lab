"""The challengers ``ai_hold_v2`` and ``ai_short_v2`` (#1619): their input (the
champion's with valuation, securities lending and day trading of the latest
session by the cutoff), the champion left as it was, and the run after it.

The DB is test_premarket_ai's ``world`` (D = Tuesday 2026-11-24, L = Monday
2026-11-23; every stock is TWSE, 25 bars, volume as ``bars`` gives it) and, for the
short list, test_ai_short's ``short_world``.  No test calls the real CLI.
"""

from __future__ import annotations

import io
from datetime import timedelta

import pytest
from sqlalchemy import delete, select
from test_ai_list import _args, _frozen, answer, good_pick, ok, replying
from test_ai_list import job as hold_job
from test_ai_list import run_env as list_run_env  # noqa: F401
from test_ai_short import job as short_job
from test_ai_short import run_env as short_run_env  # noqa: F401
from test_ai_short import short_world as ai_short_world  # noqa: F401
from test_premarket_ai import (
    BROKEN,
    D,
    DAYS,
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

from app import ai_list as view_module
from app.models import (
    AiListPick,
    AiListReading,
    DayTradeDaily,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    SecuritiesLendingDaily,
    ValuationDaily,
)
from worker import (
    ai_list,
    ai_list_input,
    ai_list_reading,
    ai_short_input,
    ai_short_reading,
    quant_review,
)
from worker import sbl_daytrade_backfill, valuation_backfill

HOLD_V2 = "ai_hold_v2"
SHORT_V2 = "ai_short_v2"
# The champions' input hashes of this file's fixture, made by master 787a3b17
# (before #1619) and kept by its code: the tables do not touch them (AC-1).
HOLD_HASH = "b9c04733f575c60bfba4b780a9f82d01e762ff39a16d6602347c6bda9e6a333e"
SHORT_HASH = "eecf58050e811b199317135552ad78093d1104d6e33cb74cb0b55b3a1f7c4856"


@pytest.fixture(autouse=True)
def no_network(request):
    return request.getfixturevalue("premarket_no_network")


@pytest.fixture(autouse=True)
def no_quant_review(monkeypatch):
    """The champion and the challenger: the review (#1686) is test_quant_review's."""

    monkeypatch.setattr(quant_review, "ENABLED", False)


@pytest.fixture(autouse=True)
def only_v2(monkeypatch):
    """The first challengers: the second (#1741) are test_ai_challenger_v3's."""

    monkeypatch.setattr(ai_list_reading, "CHALLENGER_VERSIONS", (HOLD_V2,))
    monkeypatch.setattr(ai_short_reading, "CHALLENGER_VERSIONS", (SHORT_V2,))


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


def _raw(db):
    raw = RawPayload(source="fixture", endpoint="fixture")
    db.add(raw)
    db.flush()
    return raw


def valuation(db, row, day, collected, **values):
    db.add(
        ValuationDaily(
            instrument_id=row.id,
            trading_date=day,
            pe_ratio=values.get("pe", 15.2),
            pb_ratio=values.get("pb", 2.1),
            dividend_yield=values.get("dy", 3.4),
            report_period="2026Q3",
            source="twse_bwibbu_d",
            data_as_of=day,
            raw_payload_id=_raw(db).id,
            collected_at=collected,
        )
    )


def lending(db, row, day, collected, sell=50_000):
    db.add(
        SecuritiesLendingDaily(
            instrument_id=row.id,
            trading_date=day,
            sbl_sell_shares=sell,
            sbl_return_shares=10_000,
            sbl_balance_shares=900_000,
            note=None,
            source="twse_twt93u",
            data_as_of=day,
            raw_payload_id=_raw(db).id,
            collected_at=collected,
        )
    )


def day_trade(db, row, day, collected, shares=200_000):
    db.add(
        DayTradeDaily(
            instrument_id=row.id,
            trading_date=day,
            day_trade_shares=shares,
            day_trade_buy_value=1.0e7,
            day_trade_sell_value=1.1e7,
            sell_first_suspended=None,
            source="twse_twtb4u",
            data_as_of=day,
            raw_payload_id=_raw(db).id,
            collected_at=collected,
        )
    )


def all_three(db, rows, day=L, collected=None):
    collected = collected or tpe(day, 21, 40)
    for row in rows:
        valuation(db, row, day, collected)
        lending(db, row, day, collected)
        day_trade(db, row, day, collected)
    db.commit()


def hold_base(db):
    profile = ai_list_reading.PROFILES[ai_list_reading.PROMPT_VERSION]
    return ai_list_input.build(
        db,
        D,
        L,
        tpe(D, 8, 21),
        fact_version=profile.fact_version,
        hold_inputs=profile.hold_inputs,
    )


def _item(shot, symbol):
    return next(item for item in shot.payload["candidates"] if item["symbol"] == symbol)


def _gap_items(shot):
    return [(gap["item"], gap.get("exchange")) for gap in shot.payload["input_gaps"]]


# --- AC-1: the input ---------------------------------------------------------------


def test_the_sources_are_the_collects():
    feeds = sbl_daytrade_backfill.FEEDS
    assert ai_list_input.ACTIVITY_SOURCES == {
        "valuation": {
            "TWSE": valuation_backfill.SOURCES["twse-pb"],
            "TPEx": valuation_backfill.SOURCES["tpex-pb"],
        },
        "securities_lending": {
            "TWSE": feeds["twse-sbl"].source,
            "TPEx": feeds["tpex-sbl"].source,
        },
        "day_trade": {
            "TWSE": feeds["twse-daytrade"].source,
            "TPEx": feeds["tpex-daytrade"].source,
        },
    }


def test_all_three_tables_of_the_list_date(db, world):
    all_three(db, [world.listed[0], world.listed[1]])
    base = hold_base(db)
    shot = ai_list_input.with_activity(db, base)
    item = _item(shot, "2330")
    volume = db.scalar(
        select(MarketBar.volume).where(
            MarketBar.instrument_id == world.listed[0].id, MarketBar.trading_date == L
        )
    )
    assert item["valuation"] == {
        "date": "2026-11-23",
        "pe_ratio": 15.2,
        "pb_ratio": 2.1,
        "dividend_yield_pct": 3.4,
        "report_period": "2026Q3",
        "source": "twse_bwibbu_d",
    }
    assert item["securities_lending"]["sbl_sell_shares"] == 50_000
    assert item["securities_lending"]["sbl_balance_shares"] == 900_000
    assert item["securities_lending"]["sbl_sell_pct_of_volume"] == round(
        50_000 / volume * 100, 1
    )
    assert item["day_trade"]["day_trade_shares"] == 200_000
    assert item["day_trade"]["day_trade_pct_of_volume"] == round(
        200_000 / volume * 100, 1
    )
    lists = shot.payload["activity_lists"]
    assert {table: entry["TWSE"]["date"] for table, entry in lists.items()} == {
        "valuation": "2026-11-23",
        "securities_lending": "2026-11-23",
        "day_trade": "2026-11-23",
    }
    # The champion's "not given" items are answered; only TPEx (no rows) is a gap.
    gaps = _gap_items(shot)
    assert ("valuation", None) not in gaps
    assert ("securities_lending", None) not in gaps
    assert sorted(gap for gap in gaps if gap[1]) == [
        ("day_trade", "TPEx"),
        ("securities_lending", "TPEx"),
        ("valuation", "TPEx"),
    ]
    assert ("quarterly_statements", None) in gaps and ("adr", None) in gaps
    # A stock its exchange's session does not list has no value (no 0).
    assert _item(shot, "2603")["day_trade"] == {
        "status": "not_listed",
        "date": "2026-11-23",
    }


def test_a_tpex_stock_reads_the_tpex_rows(db, world):
    """Review 7838271775 suggestion 3: an OTC stock reads its exchange's sources
    and session, apart from the listed ones."""

    otc = world.listed[1]
    otc.exchange = "TPEx"
    before = DAYS[DAYS.index(L) - 1]
    collected = tpe(before, 21, 40)
    db.add(
        ValuationDaily(
            instrument_id=otc.id,
            trading_date=before,
            pe_ratio=30.0,
            pb_ratio=4.0,
            dividend_yield=1.0,
            report_period="2026Q3",
            source="tpex_pe_qry_date",
            data_as_of=before,
            raw_payload_id=_raw(db).id,
            collected_at=collected,
        )
    )
    db.add(
        SecuritiesLendingDaily(
            instrument_id=otc.id,
            trading_date=L,
            sbl_sell_shares=1_000,
            sbl_return_shares=0,
            sbl_balance_shares=5_000,
            note="X",
            source="tpex_sbl",
            data_as_of=L,
            raw_payload_id=_raw(db).id,
            collected_at=tpe(L, 21, 40),
        )
    )
    db.add(
        DayTradeDaily(
            instrument_id=otc.id,
            trading_date=L,
            day_trade_shares=3_000,
            day_trade_buy_value=1.0e5,
            day_trade_sell_value=1.0e5,
            sell_first_suspended="Y",
            source="tpex_intraday_stat",
            data_as_of=L,
            raw_payload_id=_raw(db).id,
            collected_at=tpe(L, 21, 40),
        )
    )
    all_three(db, [world.listed[0]])
    shot = ai_list_input.with_activity(db, hold_base(db))
    item = _item(shot, "2412")
    assert item["valuation"]["date"] == before.isoformat()
    assert item["valuation"]["source"] == "tpex_pe_qry_date"
    assert (
        item["securities_lending"]["note"],
        item["securities_lending"]["source"],
    ) == (
        "X",
        "tpex_sbl",
    )
    assert item["day_trade"]["sell_first_suspended"] == "Y"
    # The listed stock reads only the TWSE rows, of L.
    assert _item(shot, "2330")["valuation"]["source"] == "twse_bwibbu_d"
    lists = shot.payload["activity_lists"]
    assert lists["valuation"]["TPEx"]["date"] == before.isoformat()
    assert lists["day_trade"]["TPEx"]["date"] == "2026-11-23"
    gaps = [gap for gap in _gap_items(shot) if gap[1]]
    assert gaps == [("valuation", "TPEx")]


def test_only_what_was_there_by_0815(db, world):
    """Partly there: valuation only of the session before L; securities lending of
    L for 2330 alone; day trading of L captured after D 08:15 is not read, nor a
    row a later refetch rewrote."""

    before = DAYS[DAYS.index(L) - 1]
    valuation(db, world.listed[0], before, tpe(before, 21, 40))
    lending(db, world.listed[0], L, tpe(L, 21, 40))
    lending(db, world.listed[1], L, tpe(D, 21, 40))  # rewritten on D evening
    day_trade(db, world.listed[0], L, tpe(D, 8, 16))
    # The session after L is never read, whenever captured.
    day_trade(db, world.listed[0], D, tpe(D, 0, 0))
    db.commit()
    shot = ai_list_input.with_activity(db, hold_base(db))
    first, second = _item(shot, "2330"), _item(shot, "2412")
    assert first["valuation"]["date"] == before.isoformat()
    assert first["securities_lending"]["date"] == "2026-11-23"
    assert second["securities_lending"] == {
        "status": "not_by_cutoff",
        "date": "2026-11-23",
    }
    assert first["day_trade"] == {"status": "missing"}
    texts = {
        (gap["item"], gap.get("exchange")): gap["text"]
        for gap in shot.payload["input_gaps"]
    }
    assert texts[("valuation", "TWSE")] == (
        f"本益比、淨值比、殖利率（上市）：名單日 2026-11-23 無資料，最新是 {before.isoformat()}"
    )
    assert texts[("day_trade", "TWSE")] == "當沖（上市）：名單日 2026-11-23 以前無資料"
    assert ("securities_lending", "TWSE") not in texts


def test_nothing_in_the_tables(db, world):
    shot = ai_list_input.with_activity(db, hold_base(db))
    for item in shot.payload["candidates"]:
        for table in ("valuation", "securities_lending", "day_trade"):
            assert item[table] == {"status": "missing"}
    assert sorted(gap for gap in _gap_items(shot) if gap[1]) == sorted(
        (table, exchange)
        for table in ("valuation", "securities_lending", "day_trade")
        for exchange in ("TWSE", "TPEx")
    )
    assert all(
        entry["status"] == "missing"
        for lists in shot.payload["activity_lists"].values()
        for entry in lists.values()
    )


def test_the_champions_inputs_are_not_changed(db, world, short_world):
    hold, short = hold_base(db), ai_short_input.build(db, D, L, tpe(D, 8, 21))
    hold_hash, short_hash = hold.hash, short.hash
    all_three(db, [world.listed[0], world.listed[1], world.watched])
    assert hold_base(db).hash == hold_hash
    assert ai_short_input.build(db, D, L, tpe(D, 8, 21)).hash == short_hash
    challenger = ai_list_input.with_activity(db, hold)
    assert hold.hash == hold_hash and challenger.hash != hold_hash
    assert ai_list_input.with_activity(db, short).hash != short_hash
    assert short.hash == short_hash
    assert (hold_hash, short_hash) == (HOLD_HASH, SHORT_HASH)


def test_the_challengers_are_their_champions_checks_on_new_prompts():
    for v1, v2 in (("ai_hold_v1", HOLD_V2), ("ai_short_v1", SHORT_V2)):
        old, new = ai_list_reading.PROFILES[v1], ai_list_reading.PROFILES[v2]
        assert (new.list_kind, new.fact_version, new.schema_sha256) == (
            old.list_kind,
            old.fact_version,
            old.schema_sha256,
        )
        assert (new.atr_multiples, new.targets_in_limits, new.hold_inputs) == (
            old.atr_multiples,
            old.targets_in_limits,
            old.hold_inputs,
        )
        assert new.activity_inputs and not old.activity_inputs
        text = ai_list_reading.prompt_text(v2)
        assert ai_list_reading._sha256(text) == ai_list_reading.PROMPTS[v2]
        assert "securities_lending" in text and "day_trade" in text


# --- AC-2: the run ------------------------------------------------------------------


def _log(env, prefix="ai-list") -> str:
    return (env.logs / f"{prefix}-20261124.log").read_text(encoding="utf-8")


def _readings(db, role=None):
    query = select(AiListReading).order_by(AiListReading.id)
    if role:
        query = query.where(AiListReading.role == role)
    return db.scalars(query).all()


def _prompt_version(prompt):
    return HOLD_V2 if "估值、借券賣出與當沖" in prompt else "ai_hold_v1"


def _seen(db, kind="hold"):
    """What the page and 08:45 message read: ``app.ai_list.view``."""

    shown = view_module.view(db, D, today=D, kind=kind)
    shown.pop("generated_at", None)
    return shown


def _without_challengers(db):
    ids = [row.id for row in _readings(db, "challenger")]
    db.execute(delete(AiListPick).where(AiListPick.reading_id.in_(ids)))
    db.execute(delete(AiListReading).where(AiListReading.id.in_(ids)))
    db.commit()


@linux_only
def test_the_challenger_follows_the_champion(hold_env):
    all_three(hold_env.db, [hold_env.world.listed[0]])
    cli = FakeCli(ok, ok)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out
    assert [_prompt_version(prompt) for prompt in cli.prompts] == [
        "ai_hold_v1",
        HOLD_V2,
    ]
    champion, challenger = _readings(hold_env.db)
    assert (champion.role, champion.prompt_version, champion.status) == (
        "champion",
        "ai_hold_v1",
        "done",
    )
    assert (challenger.role, challenger.prompt_version, challenger.status) == (
        "challenger",
        HOLD_V2,
        "done",
    )
    assert challenger.list_kind == "hold" and challenger.model_alias == "sonnet"
    assert "valuation" not in champion.input_json["candidates"][0]
    assert challenger.input_json["candidates"][0]["valuation"]["pe_ratio"] == 15.2
    assert challenger.input_hash != champion.input_hash
    # The champion's input and prompt are what the champion alone gets.
    assert champion.input_hash == hold_base(hold_env.db).hash
    assert champion.prompt_sha256 == ai_list_reading.PROMPTS["ai_hold_v1"]
    runs = [
        hold_env.db.get(IngestionRun, row.ingestion_run_id)
        for row in (champion, challenger)
    ]
    assert [run.metadata_json["reading"]["role"] for run in runs] == [
        "champion",
        "challenger",
    ]
    assert len({run.id for run in runs}) == 2
    log = _log(hold_env)
    lines = log.splitlines()
    order = [
        next(i for i, line in enumerate(lines) if line.startswith(prefix))
        for prefix in (
            "--- champion status=done",
            "--- stored reading_id=",
            "--- challenger input prompt_version=ai_hold_v2 session_date=2026-11-24",
            "--- challenger status=done",
            "--- challenger stored reading_id=",
            "--- result status=done",
        )
    ]
    assert order == sorted(order)
    assert "valuation=TPEx:none,TWSE:2026-11-23" in log
    assert f"base_input_hash={champion.input_hash}" in log
    assert sum(1 for line in lines if line.startswith("--- result")) == 1
    assert "prompt_version=ai_hold_v1" in next(
        line for line in lines if line.startswith("--- result")
    )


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
def test_a_failed_challenger_leaves_the_champion_and_the_message(
    hold_env, second, status, reason
):
    """AC-2: the champion's row, exit, result line and what view gives stay."""

    cli = FakeCli(ok, second, second)
    code, _ = hold_job(hold_env, cli)
    assert code == 0
    champion = _readings(hold_env.db, "champion")[0]
    assert champion.status == "done"
    (challenger,) = _readings(hold_env.db, "challenger")
    assert challenger.status == status
    if reason:
        assert challenger.reason == reason
    log = _log(hold_env)
    assert "--- result status=done" in log and "end exit=0" in log
    assert f"--- challenger status={status}" in log
    seen = _seen(hold_env.db)
    before = _frozen(champion)
    _without_challengers(hold_env.db)
    hold_env.db.refresh(champion)
    assert _frozen(champion) == before
    assert _seen(hold_env.db) == seen


@linux_only
def test_an_error_in_the_challenger_is_caught(hold_env, monkeypatch):
    def broken(db, snapshot):
        raise RuntimeError("no table")

    monkeypatch.setattr(ai_list_input, "with_activity", broken)
    cli = FakeCli(ok)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out
    assert len(cli.prompts) == 1
    assert [row.role for row in _readings(hold_env.db)] == ["champion"]
    log = _log(hold_env)
    assert (
        "--- challenger status=failed reason=error:RuntimeError"
        ' prompt_version=ai_hold_v2 detail="no table"' in log
    )
    assert "--- result status=done" in log


@linux_only
def test_no_time_left_after_the_champion(hold_env):
    """The champion and its retry used the time: the challenger makes no call."""

    now = [0.0]

    def slow(payload):
        now[0] += 500
        return ok(payload)

    cli = FakeCli(slow)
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
    assert code == 0 and len(cli.prompts) == 1
    (challenger,) = _readings(hold_env.db, "challenger")
    assert (challenger.status, challenger.reason, challenger.attempts) == (
        "failed",
        "no_time",
        0,
    )
    assert "--- result status=done" in _log(hold_env)


@linux_only
def test_a_rerun_after_the_champion_is_done_reads_only_the_challenger(hold_env):
    code, _ = hold_job(hold_env, FakeCli(ok, RATE_LIMITED))
    assert code == 0
    champion = _readings(hold_env.db, "champion")[0]
    before = _frozen(champion)
    cli = FakeCli(ok)
    code, _ = hold_job(hold_env, cli, at="08:30")
    assert code == 0
    assert [_prompt_version(prompt) for prompt in cli.prompts] == [HOLD_V2]
    log = _log(hold_env)
    assert "--- result status=skipped reason=already_done" in log
    # The rerun adds no champion row (decision 7837074020 point 2).
    assert len(_readings(hold_env.db, "champion")) == 1
    challengers = _readings(hold_env.db, "challenger")
    assert [(row.sequence, row.status) for row in challengers] == [
        (1, "failed"),
        (2, "done"),
    ]
    # Made again from the same data: the same input as the first run's.
    assert challengers[0].input_hash == challengers[1].input_hash
    hold_env.db.refresh(champion)
    assert _frozen(champion) == before
    cli = FakeCli()
    hold_job(hold_env, cli, at="08:40")
    assert cli.prompts == []
    assert "--- challenger status=skipped reason=already_done" in _log(hold_env)


@linux_only
def test_a_rerun_on_another_pool_round_makes_no_challenger_call(hold_env):
    """Review 7838271775 point 3: the champion read 08:21's pool; at 08:30 an
    evening candidate pool run computed at 08:25 is read instead, so the input made
    again is not the champion's: the challenger is skipped, no call, no row."""

    code, _ = hold_job(hold_env, FakeCli(ok, RATE_LIMITED))
    assert code == 0
    world = hold_env.world
    pool_run(
        hold_env.db,
        "evening",
        [(world.listed[0], True, ["volume_up"]), (world.busy, True, ["volume_up"])],
        computed=tpe(D, 8, 25),
    )
    hold_env.db.commit()
    champion = _readings(hold_env.db, "champion")[0]
    before = [_frozen(row) for row in _readings(hold_env.db)]
    cli = FakeCli()
    code, _ = hold_job(hold_env, cli, at="08:30")
    assert code == 0 and cli.prompts == []
    log = _log(hold_env)
    assert (
        "--- challenger status=skipped reason=input_changed prompt_version=ai_hold_v2"
        f" champion_input_hash={champion.input_hash[:12]}" in log
    )
    assert [_frozen(row) for row in _readings(hold_env.db)] == before


@linux_only
def test_view_and_api_never_read_the_challenger(hold_env):
    """A failed champion with a done challenger: the page has no list of D."""

    hold_job(hold_env, FakeCli(RATE_LIMITED, ok))
    roles = {row.role: row.status for row in _readings(hold_env.db)}
    assert roles == {"champion": "failed", "challenger": "done"}
    shown = view_module.view(hold_env.db, D, today=D)
    assert shown["status"] == "missing"
    assert view_module.shown_reading(hold_env.db, D) is None
    assert view_module.day_reading(hold_env.db, D, "hold").role == "champion"


@linux_only
def test_the_short_challenger_follows_its_champion(short_env):
    all_three(short_env.db, [short_env.world.listed[0]])
    cli = FakeCli(ok, ok)
    code, _ = short_job(short_env, cli)
    assert code == 0
    champion, challenger = _readings(short_env.db)
    assert (champion.prompt_version, champion.role, champion.list_kind) == (
        "ai_short_v1",
        "champion",
        "short",
    )
    assert (challenger.prompt_version, challenger.role, challenger.list_kind) == (
        SHORT_V2,
        "challenger",
        "short",
    )
    assert challenger.status == "done"
    assert challenger.checks_json["horizon_end"] == champion.checks_json["horizon_end"]
    assert (
        champion.input_hash
        == ai_short_input.build(short_env.db, D, L, tpe(D, 8, 21)).hash
    )
    items = challenger.input_json["candidates"]
    assert items[0]["securities_lending"]["sbl_sell_shares"] == 50_000
    gaps = [gap["item"] for gap in challenger.input_json["input_gaps"]]
    assert "day_trading" not in gaps and "adr" in gaps
    log = _log(short_env, "ai-short")
    assert "--- challenger stored reading_id=" in log and "list_kind=short" in log
    assert "--- challenger status=done" in log and "free_mb=" in log
    assert view_module.view(short_env.db, D, today=D, kind="short")["session_date"]


@linux_only
def test_a_failed_short_challenger_leaves_the_champion(short_env):
    code, _ = short_job(short_env, FakeCli(ok, TIMEOUT, TIMEOUT))
    assert code == 0
    assert {row.role: row.status for row in _readings(short_env.db)} == {
        "champion": "done",
        "challenger": "failed",
    }
    seen = _seen(short_env.db, "short")
    _without_challengers(short_env.db)
    assert _seen(short_env.db, "short") == seen
    assert "--- result status=done" in _log(short_env, "ai-short")


@linux_only
def test_a_short_rerun_reads_only_the_challenger(short_env):
    code, _ = short_job(short_env, FakeCli(ok, RATE_LIMITED))
    assert code == 0
    cli = FakeCli(ok)
    code, _ = short_job(short_env, cli, at="08:30")
    assert code == 0 and len(cli.prompts) == 1
    assert len(_readings(short_env.db, "champion")) == 1
    assert [(row.sequence, row.status) for row in _readings(short_env.db)] == [
        (1, "done"),
        (1, "failed"),
        (2, "done"),
    ]
    assert "--- result status=skipped reason=already_done" in _log(
        short_env, "ai-short"
    )


@linux_only
def test_a_short_rerun_on_the_morning_pool_makes_no_challenger_call(short_env):
    """At 08:21 only the evening short pool; the morning one computed at 08:25 is
    read at 08:30: another pool, so the challenger is skipped."""

    code, _ = short_job(short_env, FakeCli(ok, RATE_LIMITED))
    assert code == 0
    world = short_env.world
    pool_run(
        short_env.db,
        "morning",
        [(world.busy, True, ["news"])],
        computed=tpe(D, 8, 25),
        base=world.short_run,
        version="short_pool_v1",
    )
    short_env.db.commit()
    before = [_frozen(row) for row in _readings(short_env.db)]
    cli = FakeCli()
    code, _ = short_job(short_env, cli, at="08:30")
    assert code == 0 and cli.prompts == []
    assert "--- challenger status=skipped reason=input_changed" in _log(
        short_env, "ai-short"
    )
    assert [_frozen(row) for row in _readings(short_env.db)] == before


@linux_only
def test_no_short_pool_fails_both_without_a_call(short_env):
    # Computed after 08:21 (a late daily): not read.
    short_env.world.short_run.computed_at = tpe(D, 9, 0)
    short_env.db.commit()
    cli = FakeCli()
    code, _ = short_job(short_env, cli)
    assert code == 1 and cli.prompts == []
    champion, challenger = _readings(short_env.db)
    assert [(row.role, row.reason) for row in (champion, challenger)] == [
        ("champion", "no_short_pool"),
        ("challenger", "no_short_pool"),
    ]
    assert challenger.error == champion.error


def test_the_day_after_is_not_used(db, world):
    """A row of D (after the list date) never counts, captured before the cutoff."""

    all_three(db, [world.listed[0]], day=D, collected=tpe(D, 0, 30))
    shot = ai_list_input.with_activity(db, hold_base(db))
    assert _item(shot, "2330")["valuation"] == {"status": "missing"}
    assert db.get(Instrument, world.listed[0].id).exchange == "TWSE"
    assert L + timedelta(days=1) == D
