"""The AI short list ``ai_short_v1`` (#1231): its input from the short pool, the
checks (ai_list_v1's, at most 5 picks, only short pool stocks), the same-theme
record, the horizon, the rows (``list_kind=short``) and the job.

The DB is test_premarket_ai's ``world`` (D = Tuesday 2026-11-24, L = Monday
2026-11-23; every stock closes 100..124, so on L: close 124, high_20 125, ma5 122,
atr14 2, tick 0.5, D's limits 112..136), plus a short pool run of L whose
evening round selects 2330, 2412 and 2603 and leaves 3711 out (``cap``).  The
candidate pool has no run: the hold list reads its stand-in pool (1101 is in it,
not in the short pool).  No test calls the real CLI.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select
from test_ai_list import _args, _frozen, _price, _with, answer, good_pick, replying
from test_premarket_ai import (
    BROKEN,
    D,
    DAYS,
    L,
    MODEL,
    RATE_LIMITED,
    FakeCli,
    envelope,
    linux_only,
    pool_run,
    tpe,
)

# test_premarket_ai's fixtures under other names (see test_ai_list).
from test_premarket_ai import db as premarket_db  # noqa: F401
from test_premarket_ai import no_network as premarket_no_network  # noqa: F401
from test_premarket_ai import world as premarket_world  # noqa: F401

from app.models import (
    AiListPick,
    AiListReading,
    ChipSnapshot,
    GroupMembership,
    IngestionRun,
    RawPayload,
    ThemeHeatRun,
    ThemeHeatScore,
    TradingCalendarDay,
)
from worker import (
    ai_list,
    ai_list_input,
    ai_list_reading,
    ai_short,
    ai_short_input,
    ai_short_reading,
    premarket_ai,
    quant_review,
)
from worker import job as worker_job
from worker.news_llm import LlmBatchError

SHORT = "ai_short_v1"
PROFILE = ai_list_reading.PROFILES[SHORT]


@pytest.fixture(autouse=True)
def no_network(request):
    return request.getfixturevalue("premarket_no_network")


@pytest.fixture(autouse=True)
def no_challenger(monkeypatch):
    """The champion alone: the challengers (#1619) are test_ai_challenger's."""

    monkeypatch.setattr(ai_list_reading, "CHALLENGER_VERSION", None)
    monkeypatch.setattr(ai_short_reading, "CHALLENGER_VERSION", None)
    # Nor the quant plus AI review (#1686): test_quant_review's.
    monkeypatch.setattr(quant_review, "ENABLED", False)


@pytest.fixture
def db(request):
    return request.getfixturevalue("premarket_db")


@pytest.fixture
def world(request):
    return request.getfixturevalue("premarket_world")


@pytest.fixture
def short_world(db, world):
    """The short pool run of L (evening) and the theme heat of L and 5 sessions back."""

    run = pool_run(
        db,
        "evening",
        [
            (world.listed[0], True, ["hot_theme", "volume_up"]),
            (world.listed[1], True, ["breakout20"]),
            (world.watched, True, ["chips_top20"]),
            (world.busy, False, ["volume_up"]),
        ],
        computed=tpe(L, 21, 55),
        version="short_pool_v1",
    )
    for day, rank, heat in ((L, 2, 0.81234), (DAYS[-6], 9, 0.4)):
        heat_run = ThemeHeatRun(
            trading_date=day,
            version="theme_heat_v1",
            status="computed",
            news_status="available",
        )
        db.add(heat_run)
        db.flush()
        db.add(
            ThemeHeatScore(
                run_id=heat_run.id,
                trading_date=day,
                group_id="theme:cowos",
                version="theme_heat_v1",
                rank=rank,
                heat=heat,
                quality="ok",
            )
        )
    chip = db.scalar(
        select(ChipSnapshot).where(
            ChipSnapshot.instrument_id == world.listed[0].id,
            ChipSnapshot.trading_date == L,
        )
    )
    chip.margin_balance = 12_345
    chip.short_balance = 678
    db.commit()
    world.short_run = run
    return world


def snapshot(db, assembled=None):
    return ai_short_input.build(db, D, L, assembled or tpe(D, 8, 21))


def ok(payload):
    return envelope(answer(payload))


def read(db, cli, **kwargs):
    shot = snapshot(db)
    return shot, ai_short_reading.read(shot, ["claude"], cli, **kwargs)


def same_theme(db, world, *rows):
    for row in rows:
        db.add(
            GroupMembership(
                group_id="theme:cowos",
                instrument_id=row.id,
                role="member",
                valid_from=DAYS[0],
            )
        )
    db.commit()


# --- the input ----------------------------------------------------------------------


def test_the_input_is_the_short_pools_selected_stocks(db, short_world):
    shot = snapshot(db)
    payload = shot.payload
    assert [item["symbol"] for item in payload["candidates"]] == [
        "2330",
        "2412",
        "2603",
    ]
    assert shot.pool_phase == "evening"
    assert payload["pool"]["version"] == "short_pool_v1"
    assert payload["pool"]["evening_run_id"] == short_world.short_run.id
    first = payload["candidates"][0]
    assert [source["source"] for source in first["pool_sources"]] == [
        "hot_theme",
        "volume_up",
    ]
    assert first["on_today_list"] is True and "strategy_levels" not in first
    assert [meta.pool_item_id is not None for meta in shot.stocks] == [True] * 3


def test_each_stock_has_the_short_inputs(db, short_world):
    payload = snapshot(db).payload
    first = payload["candidates"][0]
    # Prices with the volume ratio, five days of chips, the balances of L.
    assert first["price"]["close"] == 124.0
    assert first["price"]["volume_ratio_20d"] == 1.0
    assert first["chips"]["foreign_net_lots_5d"] == 50
    assert first["chips"]["margin_change_5d"] == 25
    assert (first["chips"]["margin_balance"], first["chips"]["short_balance"]) == (
        12_345,
        678,
    )
    assert first["chips"]["balance_as_of"] == L.isoformat()
    # ai_list_v1's facts: no 240-bar extremes.
    facts = first["level_facts"]
    assert facts["version"] == "ai_list_facts_v1" and "high_240" not in facts
    assert (facts["ma5"], facts["high_20"]["price"], facts["atr14"]) == (
        122.0,
        125.0,
        2.0,
    )
    assert payload["level_facts_version"] == "ai_list_facts_v1"
    # The theme's heat on L and its rank 5 sessions back.
    assert first["theme_heat"] == [
        {
            "group_id": "theme:cowos",
            "rank": 2,
            "heat": 0.8123,
            "prior_rank": 9,
            "rank_gain": 7,
        }
    ]
    assert payload["heat_lists"]["theme_heat_prior"]["date"] == DAYS[-6].isoformat()
    assert payload["candidates"][1]["theme_heat"] == []
    # Overnight news of the stock, and the market part of premarket_v1's snapshot.
    assert [news["title"] for news in first["news"]]
    assert set(payload) >= {"taiex", "us_indices", "tx_futures", "market_news"}
    assert payload["tx_futures"]["night"]["close"] == 27350.0


def test_the_input_gaps_and_the_horizon(db, short_world):
    payload = snapshot(db).payload
    assert [gap["item"] for gap in payload["input_gaps"]] == [
        "adr",
        "securities_lending",
        "day_trading",
    ]
    # D (Tue) is the first session: Tue..Mon.
    assert payload["horizon"] == {"sessions": 5, "end": "2026-11-30"}


def test_a_heat_run_missing_is_an_input_gap(db, world):
    pool_run(
        db,
        "evening",
        [(world.listed[0], True, ["volume_up"])],
        computed=tpe(L, 21, 55),
        version="short_pool_v1",
    )
    payload = snapshot(db).payload
    assert payload["heat_lists"]["theme_heat"]["status"] == "no_heat_run"
    assert payload["input_gaps"][-1]["item"] == "theme_heat"
    assert payload["candidates"][0]["theme_heat"] == []


def test_the_horizon_skips_a_closed_day(db, short_world):
    raw = RawPayload(source="fixture", endpoint="fixture")
    db.add(raw)
    db.flush()
    db.add(
        TradingCalendarDay(
            exchange="TWSE",
            calendar_date=D + timedelta(days=1),
            year=D.year,
            kind="closed",
            name="休市",
            source="fixture",
            collected_at=tpe(D, 0, 0),
            raw_payload_id=raw.id,
        )
    )
    db.commit()
    assert snapshot(db).payload["horizon"]["end"] == "2026-12-01"


def test_the_morning_round_joins_once_it_is_written(db, short_world):
    pool_run(
        db,
        "morning",
        [(short_world.busy, True, ["morning_news"])],
        computed=tpe(D, 8, 20, 30),
        base=short_world.short_run,
        version="short_pool_v1",
    )
    shot = snapshot(db)
    assert shot.pool_phase == "morning"
    assert [item["symbol"] for item in shot.payload["candidates"]][-1] == "3711"
    # Written after the snapshot: not read.
    early = snapshot(db, tpe(D, 8, 20))
    assert early.pool_phase == "evening" and len(early.payload["candidates"]) == 3


def test_another_pool_of_the_day_leaves_the_input_unchanged(db, short_world):
    """docs/spec/short_pool.md 共用表的讀取規則: the candidate pool's run of the
    same day is not read."""

    before = snapshot(db).payload
    pool_run(
        db,
        "evening",
        [(short_world.signalled, True, ["rule_signal"])],
        computed=tpe(L, 21, 50),
    )
    assert snapshot(db).payload == before
    # And the hold list's input does not see the short pool.
    hold = ai_list_input.build(db, D, L, tpe(D, 8, 21))
    assert [item["symbol"] for item in hold.payload["candidates"]] == ["1101"]


def test_without_a_short_pool_there_is_no_stock(db, world):
    pool_run(
        db,
        "evening",
        [(world.listed[0], True, ["rule_signal"])],
        computed=tpe(L, 21, 50),
    )
    shot = snapshot(db)
    assert shot.pool_phase == "none" and shot.payload["candidates"] == []
    assert shot.payload["pool"]["status"] == "no_run"


# --- the checks (AC-1) ---------------------------------------------------------------


def test_the_short_profile_is_ai_list_v1s_checks_with_five_picks():
    v1 = ai_list_reading.PROFILES["ai_list_v1"]
    assert PROFILE.list_kind == "short"
    assert PROFILE.fact_version == v1.fact_version == "ai_list_facts_v1"
    assert PROFILE.atr_multiples == v1.atr_multiples
    assert PROFILE.targets_in_limits is True and PROFILE.hold_inputs is False
    picks = PROFILE.schema["properties"]["picks"]
    assert picks["maxItems"] == 5
    assert picks["items"] == v1.schema["properties"]["picks"]["items"]


def test_the_short_prompt_and_schema_are_pinned():
    text = ai_list_reading.prompt_text(SHORT)
    assert ai_list_reading._sha256(text) == ai_list_reading.PROMPTS[SHORT]
    assert ai_list_reading.PROMPTS[SHORT] == (
        "9fccd758e5388a5c82c0f619bfaa030c3e9cadb9e05af6f0af6e72d957048dc7"
    )
    # Changing the schema needs a new version too.
    assert PROFILE.schema_sha256 == (
        "f73444834c62ea6bf0436cfe687c164fb65cba94b529afb3c705c68913836c82"
    )
    assert "最多 5 檔" in text and "horizon.end" in text


def test_the_other_versions_pins_are_unchanged():
    assert ai_list_reading.SCHEMA_SHA256 == (
        "5cbc238882cbdab744e21c55c27706b2e6901ce0ec169d661457955cf522a494"
    )
    assert (
        ai_list_reading.PROFILES["ai_list_v1"].schema["properties"]["picks"]["maxItems"]
        == 10
    )


def test_six_picks_are_a_schema_failure(db, short_world):
    payload = snapshot(db).payload
    picks = [good_pick(rank=rank) for rank in range(1, 7)]
    with pytest.raises(LlmBatchError, match="6 items"):
        ai_list_reading.validate_schema(answer(payload, picks), PROFILE.schema)
    ai_list_reading.validate_schema(answer(payload, picks[:5]), PROFILE.schema)


def test_six_picks_are_retried_once_then_rejected(db, short_world):
    six = replying(lambda p: answer(p, [good_pick(rank=r) for r in range(1, 7)]))
    cli = FakeCli(six, six)
    _shot, outcome = read(db, cli)
    assert (outcome.status, outcome.reason) == ("rejected", "schema")
    assert len(cli.prompts) == 2


def test_a_schema_failure_then_a_good_answer_is_done(db, short_world):
    six = replying(lambda p: answer(p, [good_pick(rank=r) for r in range(1, 7)]))
    _shot, outcome = read(db, FakeCli(six, ok))
    assert outcome.status == "done" and len(outcome.attempts) == 2


@pytest.mark.parametrize(
    "build, reason",
    [
        # 1101 is in the hold list's pool, not in the short pool; 3711 was not selected.
        (lambda p: answer(p, [good_pick(), good_pick("1101", 2)]), "not_in_pool"),
        (lambda p: answer(p, [good_pick("3711")]), "not_in_pool"),
        (lambda p: answer(p, [good_pick(), good_pick(rank=2)]), "duplicate_pick"),
        (lambda p: answer(p, [good_pick(rank=2)]), "rank_not_contiguous"),
        (lambda p: answer(p, []), "empty_without_reason"),
        (lambda p: answer(p, [], empty_reason=" "), "empty_without_reason"),
    ],
)
def test_a_wrong_list_is_rejected_without_a_retry(db, short_world, build, reason):
    cli = FakeCli(replying(build), ok)
    _shot, outcome = read(db, cli)
    assert (outcome.status, outcome.reason) == ("rejected", reason)
    assert len(cli.prompts) == 1


def test_an_empty_list_with_its_reason_is_done(db, short_world):
    build = replying(lambda p: answer(p, [], empty_reason="大盤偏空，推論不宜列股。"))
    _shot, outcome = read(db, FakeCli(build))
    assert outcome.status == "done" and outcome.checks["picks"] == {}
    assert outcome.checks["theme_over_limit"] == []


def _unknown_news(payload):
    out = answer(payload)
    out["picks"][0]["reasons"][0]["refs"].append("news:999999")
    return out


def test_an_unknown_news_ref_is_retried_once_then_rejected(db, short_world):
    cli = FakeCli(replying(_unknown_news), replying(_unknown_news))
    _shot, outcome = read(db, cli)
    assert (outcome.status, outcome.reason) == ("rejected", "unknown_news_ref")
    assert len(cli.prompts) == 2


def test_an_unknown_news_ref_then_a_good_answer_is_done(db, short_world):
    _shot, outcome = read(db, FakeCli(replying(_unknown_news), ok))
    assert outcome.status == "done" and len(outcome.attempts) == 2


def test_order_wording_is_rejected(db, short_world):
    def build(payload):
        out = answer(payload)
        out["picks"][0]["levels"]["entry"]["condition"] = "建議買進。"
        return out

    cli = FakeCli(replying(build), ok)
    _shot, outcome = read(db, cli)
    assert (outcome.status, outcome.reason) == ("rejected", "directive_words")
    assert len(cli.prompts) == 1


def test_a_code_off_the_short_table_is_a_schema_failure(db, short_world):
    def build(payload):
        out = answer(payload)
        out["picks"][0]["method"]["setup"] = "trend_follow"
        return out

    _shot, outcome = read(db, FakeCli(replying(build), replying(build)))
    assert (outcome.status, outcome.reason) == ("rejected", "schema")


@pytest.mark.parametrize("first", [BROKEN, RATE_LIMITED])
def test_the_call_layer_is_ai_lists(db, short_world, first):
    cli = FakeCli(first, ok)
    _shot, outcome = read(db, cli)
    if first is RATE_LIMITED:
        assert (outcome.status, outcome.reason) == ("failed", "rate_limited")
        assert len(cli.prompts) == 1
    else:
        assert outcome.status == "done" and len(cli.prompts) == 2


def test_an_edited_prompt_without_a_new_version_is_not_called(
    db, short_world, monkeypatch
):
    monkeypatch.setitem(ai_list_reading.PROMPTS, SHORT, "0" * 64)
    cli = FakeCli(ok)
    _shot, outcome = read(db, cli)
    assert (outcome.status, outcome.reason) == ("failed", "prompt_hash_mismatch")
    assert cli.prompts == []


@pytest.fixture
def item(db, short_world):
    return copy.deepcopy(snapshot(db).payload["candidates"][0])


def problems(result):
    return [problem["check"] for problem in result["problems"]]


def check(pick, item):
    return ai_list_reading.check_levels(pick, item, D, PROFILE)


def test_a_good_pick_passes(item):
    result = check(good_pick(), item)
    assert result["status"] == "pass" and result["risk_reward"] == 1.2


@pytest.mark.parametrize(
    "change, code",
    [
        (lambda p: _with(p, "stop", _price(120, "ret_5d")), "ref_not_price_field"),
        # ai_list_facts_v1 has no 240-bar extremes.
        (lambda p: _with(p, "stop", _price(120, "low_240")), "ref_not_price_field"),
        (
            lambda p: _with(p, "entry.low", _price(125.08, "high_20", 0.04)),
            "atr_multiple_not_allowed",
        ),
        # ±4 is the hold list's, not ai_list_v1's.
        (
            lambda p: _with(p, "target_1", _price(133, "high_20", 4)),
            "atr_multiple_not_allowed",
        ),
        (
            lambda p: _with(p, "target_1", _price(133, "high_20", 3) | {"price": 128}),
            "ref_mismatch",
        ),
        # Targets are judged against D's limits too (ai_list_v1's rule).
        (
            lambda p: _with(p, "target_2", _price(137, "limit_up", 0.5)),
            "outside_limits",
        ),
        (lambda p: _with(p, "stop", _price(126, "high_20", 0.5)), "order"),
        (
            lambda p: _with(p, "target_1", _price(126.5, "high_20", 0.5)),
            "risk_reward_below_min",
        ),
    ],
)
def test_each_failing_level_check(item, change, code):
    result = check(change(good_pick()), item)
    assert result["status"] == "fail" and result["display"] is None
    assert code in problems(result)


def test_no_atr_and_no_level_facts(item):
    without = copy.deepcopy(item)
    without["level_facts"]["atr14"] = None
    assert "no_atr" in problems(check(good_pick(), without))
    without["level_facts"] = {"status": "missing"}
    assert problems(check(good_pick(), without)) == ["no_level_facts"]


def test_a_failed_level_check_keeps_the_reading_done(db, short_world):
    def build(payload):
        bad = good_pick(
            "2412", 2, target_1=_price(126.5, "high_20", 0.5, symbol="2412")
        )
        return answer(payload, [good_pick(), bad])

    _shot, outcome = read(db, FakeCli(replying(build)))
    assert outcome.status == "done" and outcome.checks["picks_passed"] == 1


# --- the same theme (AC-2) -----------------------------------------------------------


def _three(payload):
    return answer(
        payload,
        [good_pick("2330", 1), good_pick("2412", 2), good_pick("2603", 3)],
    )


def test_three_picks_of_one_theme_are_done_and_recorded(db, short_world):
    same_theme(db, short_world, short_world.listed[1], short_world.watched)
    _shot, outcome = read(db, FakeCli(replying(_three)))
    assert outcome.status == "done" and outcome.reason is None
    assert outcome.checks["picks_passed"] == 3
    assert outcome.checks["theme_over_limit"] == [
        {
            "group_id": "theme:cowos",
            "name": "CoWoS",
            "count": 3,
            "symbols": ["2330", "2412", "2603"],
        }
    ]


def test_two_picks_of_one_theme_are_not_recorded(db, short_world):
    same_theme(db, short_world, short_world.listed[1])
    _shot, outcome = read(db, FakeCli(replying(_three)))
    assert outcome.status == "done" and outcome.checks["theme_over_limit"] == []


def test_an_industry_is_not_a_theme():
    payload = {
        "candidates": [
            {
                "symbol": symbol,
                "groups": [
                    {
                        "group_id": "industry:24",
                        "name": "半導體",
                        "type": "official_industry",
                    }
                ],
            }
            for symbol in ("A", "B", "C")
        ]
    }
    output = {"picks": [{"symbol": s, "rank": r} for r, s in enumerate("ABC", 1)]}
    assert ai_short_reading.theme_over_limit(output, payload) == []


# --- the job and its rows (AC-3) -------------------------------------------------------


@pytest.fixture
def run_env(tmp_path, monkeypatch, db, short_world):
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    monkeypatch.setenv("STOCK_DATA_DIR", str(data))
    cli_path = tmp_path / "claude"
    cli_path.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("STOCK_CLAUDE_CLI", str(cli_path))
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    @contextlib.contextmanager
    def session():
        yield db

    monkeypatch.setattr(ai_list, "_session", session)
    monkeypatch.setattr(premarket_ai, "_session", session)
    return argparse.Namespace(data=data, logs=data / "logs", db=db, world=short_world)


def job(env, cli, *extra, at="08:21", trigger="scheduler", module=ai_short):
    args = _args(
        module,
        "--now",
        f"{D.isoformat()}T{at}",
        "--trigger",
        trigger,
        "--log-dir",
        str(env.logs),
        "--min-free-memory-gb",
        "0",
        *extra,
    )
    out = io.StringIO()
    code = module._Run(args, runner=cli, out=out).run()
    return code, out.getvalue()


def _log(env, prefix="ai-short") -> str:
    return (env.logs / f"{prefix}-20261124.log").read_text(encoding="utf-8")


def _rows(db, model=AiListReading):
    return db.scalars(select(model).order_by(model.id)).all()


@linux_only
def test_the_scheduled_run_stores_a_short_reading_and_its_picks(run_env):
    same_theme(
        run_env.db, run_env.world, run_env.world.listed[1], run_env.world.watched
    )
    code, out = job(run_env, FakeCli(replying(_three)))
    assert code == 0 and "ai-short status=done" in out
    log = _log(run_env)
    assert "start job=ai-short trigger=scheduler" in log
    assert "--- input session_date=2026-11-24 list_date=2026-11-23" in log
    assert "pool_phase=evening stocks=3" in log and "horizon_end=2026-11-30" in log
    assert "prompt_version=ai_short_v1 model=claude-sonnet-5-5 attempts=1" in log
    assert "picks=3 levels_passed=3 theme_over_limit=1" in log
    assert "list_kind=short" in log
    (reading,) = _rows(run_env.db)
    assert (reading.list_kind, reading.prompt_version, reading.status) == (
        "short",
        SHORT,
        "done",
    )
    assert reading.schema_sha256 == PROFILE.schema_sha256
    assert reading.model_alias == "sonnet" and reading.llm_model == MODEL
    assert reading.checks_json["horizon_end"] == "2026-11-30"
    assert reading.checks_json["theme_over_limit"][0]["count"] == 3
    assert reading.input_json["pool"]["version"] == "short_pool_v1"
    run = run_env.db.get(IngestionRun, reading.ingestion_run_id)
    assert run.run_type == "ai_short" and run.status == "success"
    assert run.metadata_json["reading"]["list_kind"] == "short"
    raw_id = reading.attempts_json[0]["raw_payload_id"]
    assert run_env.db.get(RawPayload, raw_id).source == "ai_short"
    picks = _rows(run_env.db, AiListPick)
    assert [(pick.rank, pick.symbol, pick.list_kind) for pick in picks] == [
        (1, "2330", "short"),
        (2, "2412", "short"),
        (3, "2603", "short"),
    ]
    assert picks[0].pool_item_id is not None and picks[0].rule_levels_json is None
    assert picks[0].on_rule_list is True and picks[2].on_rule_list is False
    assert picks[0].display_levels_json["valid_until"] == "2026-11-26"
    assert ai_short.day_done(run_env.logs, D)
    assert not ai_list.day_done(run_env.logs, D)


@linux_only
def test_a_day_without_a_short_pool_fails_without_a_call(run_env):
    # Computed after 08:21 (a late daily): not read.
    run_env.world.short_run.computed_at = tpe(D, 9, 0)
    run_env.db.commit()
    cli = FakeCli(ok)
    code, _ = job(run_env, cli)
    assert code == 1 and cli.prompts == []
    assert "--- result status=failed reason=no_short_pool" in _log(run_env)
    (reading,) = _rows(run_env.db)
    assert (reading.status, reading.reason, reading.list_kind) == (
        "failed",
        "no_short_pool",
        "short",
    )
    assert reading.checks_json == {"horizon_end": "2026-11-30"}


@linux_only
def test_a_rerun_after_done_is_already_done(run_env):
    job(run_env, FakeCli(ok))
    (first,) = _rows(run_env.db)
    before = _frozen(first)
    cli = FakeCli(ok)
    code, _ = job(run_env, cli, trigger="manual")
    assert code == 0 and cli.prompts == []
    assert "--- result status=skipped reason=already_done" in _log(run_env)
    run_env.db.refresh(first)
    assert _frozen(first) == before


@linux_only
def test_a_rerun_after_rejected_adds_the_next_sequence(run_env):
    code, _ = job(run_env, FakeCli(replying(lambda p: answer(p, [good_pick(rank=2)]))))
    assert code == 1
    code, _ = job(run_env, FakeCli(ok), at="08:35")
    assert code == 0
    first, second = _rows(run_env.db)
    assert (first.status, second.sequence, second.status) == ("rejected", 2, "done")


@linux_only
def test_the_hold_lists_done_reading_does_not_end_the_short_day(run_env):
    code, _ = job(run_env, FakeCli(ok), module=ai_list)
    assert code == 0
    code, _ = job(run_env, FakeCli(ok))
    assert code == 0
    hold, short = _rows(run_env.db)
    assert (hold.list_kind, short.list_kind) == ("hold", "short")
    assert hold.prompt_version == "ai_hold_v1" and short.sequence == 1


@linux_only
def test_the_three_jobs_have_their_own_locks_and_logs(run_env):
    """AC-3: premarket-ai and ai-list holding their locks do not hold ai-short back."""

    held = [
        worker_job.FileLock(worker_job.lock_path(run_env.data, name))
        for name in (premarket_ai.LOCK, ai_list.LOCK)
    ]
    assert all(lock.acquire() for lock in held)
    try:
        code, _ = job(run_env, FakeCli(ok))
        assert code == 0 and "--- result status=done" in _log(run_env)
        assert worker_job.running_jobs(run_env.data) == ["premarket_ai", "ai_list"]
    finally:
        for lock in held:
            lock.release()
    own = worker_job.FileLock(worker_job.lock_path(run_env.data, ai_short.LOCK))
    assert own.acquire()
    try:
        assert worker_job.running_jobs(run_env.data) == ["ai_short"]
        job(run_env, FakeCli(ok), trigger="manual")
        assert "--- result status=skipped reason=already_running" in _log(run_env)
        # ai-list is not held back by ai-short's lock either.
        code, _ = job(run_env, FakeCli(ok), module=ai_list)
        assert code == 0 and "--- result status=done" in _log(run_env, "ai-list")
    finally:
        own.release()
    assert not (run_env.logs / "premarket-ai-20261124.log").exists()


@linux_only
def test_maintenance_started_during_the_call_writes_nothing(run_env):
    counts = lambda: [  # noqa: E731
        run_env.db.scalar(select(func.count(model.id)))
        for model in (AiListReading, AiListPick, IngestionRun, RawPayload)
    ]
    before = counts()

    def deploy_starts(payload):
        worker_job.maintenance_on(run_env.data, "deploy")
        return ok(payload)

    try:
        code, _ = job(run_env, FakeCli(deploy_starts))
    finally:
        worker_job.maintenance_off(run_env.data, "deploy")
    assert code == 0
    assert "reason=maintenance after_calls=yes" in _log(run_env)
    run_env.db.rollback()
    assert counts() == before


@linux_only
def test_maintenance_at_the_start_is_skipped(run_env):
    worker_job.maintenance_on(run_env.data, "deploy")
    try:
        cli = FakeCli(ok)
        code, _ = job(run_env, cli)
    finally:
        worker_job.maintenance_off(run_env.data, "deploy")
    assert code == 0 and cli.prompts == []
    assert "--- result status=skipped reason=maintenance" in _log(run_env)


@linux_only
@pytest.mark.parametrize("at", ["08:45", "08:20"])
def test_a_scheduled_run_outside_0821_to_0845_is_too_late(run_env, at):
    cli = FakeCli(ok)
    code, _ = job(run_env, cli, at=at)
    assert code == 0 and cli.prompts == []
    assert f"--- result status=skipped reason=too_late at={at}" in _log(run_env)
    assert _rows(run_env.db) == []


@linux_only
def test_a_dry_run_calls_once_and_writes_nothing(run_env, tmp_path):
    dump = tmp_path / "dump"
    cli = FakeCli(ok)
    code, out = job(run_env, cli, "--dry-run", "--dump", str(dump), trigger="manual")
    assert code == 0 and len(cli.prompts) == 1
    assert "--- result status=done" in out and "input_chars=" in out
    assert not run_env.logs.exists()
    assert _rows(run_env.db) == []
    assert run_env.db.scalar(select(func.count(IngestionRun.id))) == 0
    stored = json.loads(
        (dump / "champion-ai_short_v1.json").read_text(encoding="utf-8")
    )
    assert stored["status"] == "done" and stored["checks"]["picks_passed"] == 1
    sent = json.loads((dump / "input.json").read_text(encoding="utf-8"))
    assert sent["horizon"]["end"] == "2026-11-30"


@linux_only
def test_the_prompt_is_sent_with_the_short_schema(run_env):
    cli = FakeCli(ok)
    job(run_env, cli)
    argv = cli.argv[0]
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert schema["properties"]["picks"]["maxItems"] == 5
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert cli.prompts[0].startswith("你是台股研究工具的「AI 短線名單」判讀助手")


def test_day_done_reads_the_ai_short_log(tmp_path):
    path = ai_short.log_path(tmp_path, D)
    path.write_text("--- result status=failed reason=no_short_pool\n", encoding="utf-8")
    assert not ai_short.day_done(tmp_path, D)
    with open(path, "a", encoding="utf-8") as log:
        log.write("--- result status=done session_date=x\n")
    assert ai_short.day_done(tmp_path, D)
    assert not ai_list.day_done(tmp_path, D)


def test_the_lock_is_a_writer_lock():
    assert ai_short.LOCK == "ai_short" and "ai_short" in worker_job.WRITER_LOCKS


def _free(monkeypatch, *values):
    """worker.job.free_memory_mb gives VALUES in turn (the last one after)."""

    left = list(values)
    monkeypatch.setattr(
        worker_job, "free_memory_mb", lambda: left.pop(0) if len(left) > 1 else left[0]
    )


def _line(log, prefix):
    return next(line for line in log.splitlines() if line.startswith(prefix))


@linux_only
def test_the_log_has_the_free_memory_before_and_after_the_call(run_env, monkeypatch):
    """AC-4 (#1223 Q8): the container's MemAvailable around the 08:21 call."""

    _free(monkeypatch, 5000, 4200)
    code, _ = job(run_env, FakeCli(ok))
    assert code == 0
    log = _log(run_env)
    assert " free_mb=5000 " in _line(log, "--- input ")
    assert _line(log, "--- champion ").endswith(" free_mb=4200")


@linux_only
def test_a_failed_call_and_an_unknown_memory_are_logged_too(run_env, monkeypatch):
    _free(monkeypatch, None)
    code, _ = job(run_env, FakeCli(RATE_LIMITED))
    assert code == 1
    log = _log(run_env)
    assert " free_mb=unknown " in _line(log, "--- input ")
    champion = _line(log, "--- champion ")
    assert "status=failed reason=rate_limited" in champion
    assert champion.endswith(" free_mb=unknown")


@linux_only
def test_a_day_without_a_short_pool_logs_the_free_memory(run_env, monkeypatch):
    run_env.world.short_run.computed_at = tpe(D, 9, 0)
    run_env.db.commit()
    _free(monkeypatch, 3000, 2900)
    job(run_env, FakeCli(ok))
    log = _log(run_env)
    assert " free_mb=3000 " in _line(log, "--- input ")
    assert _line(log, "--- champion ").endswith(" free_mb=2900")


def test_the_prompt_names_where_the_prior_heat_date_is(db, short_world):
    """PR #1244 review, 2: the prompt cites only fields the input has."""

    text = ai_list_reading.prompt_text(SHORT)
    assert "prior_date" not in text
    assert "`heat_lists.theme_heat_prior.date`" in text
    payload = snapshot(db).payload
    assert payload["heat_lists"]["theme_heat_prior"]["date"] == DAYS[-6].isoformat()
    heat = payload["candidates"][0]["theme_heat"][0]
    assert set(heat) == {"group_id", "rank", "heat", "prior_rank", "rank_gain"}
