"""The second challengers ``ai_hold_v3`` and ``ai_short_v3`` (#1741): v2's input
with the latest quarterly statement's single-quarter ROE and year-to-date cash flow,
the champion's and v2's inputs left as they were, and the run of both challengers.

The DB is test_ai_challenger's (D = Tuesday 2026-11-24, L = Monday 2026-11-23, the
cutoff D 08:15).  No test calls the real CLI.
"""

from __future__ import annotations

import io
import json
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from test_ai_challenger import (
    HOLD_HASH,
    HOLD_V2,
    SHORT_HASH,
    SHORT_V2,
    _gap_items,
    _item,
    _log,
    _raw,
    _readings,
    _seen,
    _without_challengers,
    all_three,
    hold_base,
)

# test_ai_challenger's fixtures: the autouse ones, and those the ones below read.
from test_ai_challenger import (  # noqa: F401
    ai_short_world,
    list_run_env,
    no_network,
    no_quant_review,
    premarket_db,
    premarket_no_network,
    premarket_world,
    short_run_env,
)
from test_ai_list import _args, _frozen, ok
from test_ai_list import job as hold_job
from test_ai_short import job as short_job
from test_premarket_ai import (
    BROKEN,
    D,
    L,
    RATE_LIMITED,
    TIMEOUT,
    FakeCli,
    linux_only,
    tpe,
)

from app import ai_list as view_module
from app.models import IngestionRun, QuarterlyStatement
from worker import ai_list, ai_list_input, ai_list_reading
from worker import ai_short_input, ai_short_reading, quant_review

HOLD_V3 = "ai_hold_v3"
SHORT_V3 = "ai_short_v3"
# v2's input hashes on this file's fixture (``all_three`` of 2330 and 2412), made by
# master b94b990c (before #1741).
HOLD_V2_HASH = "8720cb0900028a2466b71452457c05a3ca150578157c109b359dfb6e0a310a10"
SHORT_V2_HASH = "96c5e22aa0a7b87d9ff786a0f6abb0e7cfd335d1871a9a691d5c5efb4ddcaf4a"
ENDS = {"Q1": (3, 31), "Q2": (6, 30), "Q3": (9, 30), "Q4": (12, 31)}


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


def statement(
    db,
    row,
    quarter,
    *,
    income=None,
    equity=None,
    cash=None,
    released=date(2026, 11, 16),
    collected=None,
    cash_collected=None,
):
    """A stored row as the collect writes it (thousand NTD); CASH is (cfo, capex) as
    the statements job adds it: its own capture, the row's ``collected_at`` kept."""

    collected = collected or tpe(released, 21, 40)
    details = {"source": "twse_t187ap06_07"}
    if cash is not None:
        capture = _raw(db)
        capture.collected_at = cash_collected or collected
        db.flush()
        details["cash_flow"] = {
            "source": "mops_t164sb05",
            "raw_payload_id": capture.id,
        }
    stored = QuarterlyStatement(
        instrument_id=row.id,
        period_end=date(int(quarter[:4]), *ENDS[quarter[4:]]),
        fiscal_period=quarter[4:],
        announcement_date=released,
        net_income_parent_ytd=income,
        equity_parent=equity,
        cfo_ytd=cash[0] if cash else None,
        capex_ytd=cash[1] if cash else None,
        source="twse_t187ap06_07",
        raw_payload_id=_raw(db).id,
        data_as_of=date(int(quarter[:4]), *ENDS[quarter[4:]]),
        collected_at=collected,
        data_json=details,
    )
    db.add(stored)
    db.commit()
    return stored


def two_quarters(db, row, **latest):
    """2026Q2 and Q3: (90 − 40) ÷ mean(900, 1,100) = 5%."""

    statement(db, row, "2026Q2", income=40.0, equity=900.0, released=date(2026, 8, 14))
    values = {"income": 90.0, "equity": 1100.0, "cash": (120.0, -70.0), **latest}
    return statement(db, row, "2026Q3", **values)


def with_both(db, base):
    return ai_list_input.with_statements(db, ai_list_input.with_activity(db, base))


def facts(db, world):
    return _item(with_both(db, hold_base(db)), "2330")["quarterly_statement"]


def _statement_gaps(shot):
    return {
        (gap["item"], gap["reason"]): gap["symbols"]
        for gap in shot.payload["input_gaps"]
        if "reason" in gap
    }


# --- AC-1: the input ---------------------------------------------------------------


def test_the_latest_quarter_with_its_cash_flow(db, world):
    two_quarters(db, world.listed[0])
    assert facts(db, world) == {
        "quarter": "2026Q3",
        "period_end": "2026-09-30",
        "available_date": "2026-11-16",
        "roe_quarter_pct": 5.0,
        "roe_status": "available",
        "cash_flow": {
            "ytd_months": 9,
            "cfo_ytd_thousand_ntd": 120.0,
            "capex_ytd_thousand_ntd": -70.0,
            "source": "mops_t164sb05",
        },
        "source": "twse_t187ap06_07",
    }


@pytest.mark.parametrize(
    "prior, latest, roe",
    [
        # Q1 is its own year to date, over last year's Q4 equity: 30 ÷ 1,000.
        (("2025Q4", 500.0, 900.0), ("2026Q1", 30.0, 1100.0), 3.0),
        # Q2 to Q4 less the quarter before of the same year.
        (("2026Q1", 30.0, 900.0), ("2026Q2", 50.0, 1100.0), 2.0),
        (("2026Q2", 50.0, 900.0), ("2026Q3", 40.0, 1100.0), -1.0),
        (("2025Q3", 60.0, 900.0), ("2025Q4", 100.0, 1100.0), 4.0),
    ],
)
def test_the_single_quarter_roe(db, world, prior, latest, roe):
    for quarter, income, equity in (prior, latest):
        statement(db, world.listed[0], quarter, income=income, equity=equity)
    found = facts(db, world)
    assert (found["quarter"], found["roe_quarter_pct"], found["roe_status"]) == (
        latest[0],
        roe,
        "available",
    )


@pytest.mark.parametrize(
    "prior, latest, status",
    [
        (None, (90.0, 1100.0), "no_prior_quarter"),
        # A gap in the quarters is not the quarter before.
        (("2026Q1", 10.0, 900.0), (90.0, 1100.0), "no_prior_quarter"),
        (("2026Q2", 40.0, None), (90.0, 1100.0), "missing_value"),
        (("2026Q2", 40.0, 900.0), (90.0, None), "missing_value"),
        (("2026Q2", None, 900.0), (90.0, 1100.0), "missing_value"),
        (("2026Q2", 40.0, 900.0), (None, 1100.0), "missing_value"),
        (("2026Q2", 40.0, 0.0), (90.0, 1100.0), "equity_not_positive"),
        (("2026Q2", 40.0, 900.0), (90.0, -5.0), "equity_not_positive"),
    ],
)
def test_no_roe_is_filled_in(db, world, prior, latest, status):
    if prior:
        statement(db, world.listed[0], prior[0], income=prior[1], equity=prior[2])
    statement(db, world.listed[0], "2026Q3", income=latest[0], equity=latest[1])
    found = facts(db, world)
    assert (found["roe_quarter_pct"], found["roe_status"]) == (None, status)
    gaps = _statement_gaps(with_both(db, hold_base(db)))
    assert "2330" in gaps[("roe", status)]


def test_a_quarter_released_after_the_list_date_is_not_read(db, world):
    """Q3 first seen on D: Q2 is what T knew, whatever Q3's row says."""

    statement(db, world.listed[0], "2026Q1", income=10.0, equity=1000.0)
    statement(db, world.listed[0], "2026Q2", income=40.0, equity=1000.0)
    statement(
        db,
        world.listed[0],
        "2026Q3",
        income=90.0,
        equity=1000.0,
        released=D,
        collected=tpe(D, 1, 0),
    )
    found = facts(db, world)
    assert (found["quarter"], found["roe_quarter_pct"]) == ("2026Q2", 3.0)


@pytest.mark.parametrize("collected", [tpe(L, 21, 40), tpe(D, 8, 15)])
def test_a_quarter_first_seen_on_the_list_date_is_read(db, world, collected):
    """The usual day of a new quarter: T's daily sees it first, the 08:21 run of D
    reads it; captured at the cutoff itself is still by the cutoff."""

    two_quarters(db, world.listed[0], released=L, collected=collected)
    found = facts(db, world)
    assert (found["quarter"], found["available_date"]) == ("2026Q3", L.isoformat())
    assert found["roe_quarter_pct"] == 5.0
    assert found["cash_flow"]["cfo_ytd_thousand_ntd"] == 120.0


def test_what_was_written_after_the_cutoff_is_not_read(db, world):
    """A row revised in place on D evening has lost its 08:15 values: no older
    quarter stands in.  The cash flow has its own capture time."""

    late = tpe(D, 21, 40)
    two_quarters(db, world.listed[0], collected=late)
    two_quarters(db, world.listed[1], cash_collected=tpe(D, 9, 30))
    shot = with_both(db, hold_base(db))
    assert _item(shot, "2330")["quarterly_statement"] == {
        "status": "not_by_cutoff",
        "quarter": "2026Q3",
    }
    second = _item(shot, "2412")["quarterly_statement"]
    assert second["roe_quarter_pct"] == 5.0
    assert second["cash_flow"] == {"status": "not_by_cutoff"}
    gaps = _statement_gaps(shot)
    assert gaps[("quarterly_statements", "not_by_cutoff")] == ["2330"]
    assert set(gaps[("cash_flow", "not_by_cutoff")]) == {"2330", "2412"}


def test_a_quarter_before_revised_after_the_cutoff_gives_no_roe(db, world):
    two_quarters(db, world.listed[0])
    prior = db.scalar(
        select(QuarterlyStatement).where(QuarterlyStatement.fiscal_period == "Q2")
    )
    prior.collected_at = tpe(D, 21, 40)
    db.commit()
    found = facts(db, world)
    assert (found["roe_quarter_pct"], found["roe_status"]) == (None, "not_by_cutoff")
    assert found["cash_flow"]["cfo_ytd_thousand_ntd"] == 120.0


def test_the_gaps_name_who_lacks_what(db, world):
    """2330 has all, 2412 no cash flow yet, the others no quarter at all."""

    two_quarters(db, world.listed[0])
    two_quarters(db, world.listed[1], cash=None)
    base = hold_base(db)
    assert {"quarterly_statements", "roe"} <= {
        gap["item"] for gap in base.payload["input_gaps"]
    }
    shot = with_both(db, base)
    others = [
        item["symbol"]
        for item in shot.payload["candidates"]
        if item["symbol"] not in ("2330", "2412")
    ]
    assert others
    assert _item(shot, "2412")["quarterly_statement"]["cash_flow"] == {
        "status": "missing"
    }
    assert _item(shot, others[0])["quarterly_statement"] == {"status": "missing"}
    gaps = _statement_gaps(shot)
    assert gaps.keys() == {
        ("quarterly_statements", "missing"),
        ("roe", "missing"),
        ("cash_flow", "missing"),
    }
    assert gaps[("quarterly_statements", "missing")] == others
    assert gaps[("roe", "missing")] == others
    assert sorted(gaps[("cash_flow", "missing")]) == sorted(["2412", *others])
    # The champion's not-given items are gone, the others stay.
    texts = [gap["text"] for gap in shot.payload["input_gaps"]]
    assert not any("正式資料庫無資料" in text for text in texts)
    assert ("adr", None) in _gap_items(shot)
    assert shot.payload["statement_quarters"] == {"2026Q3": 2}


def test_no_gap_when_every_stock_has_all(db, world):
    base = hold_base(db)
    for meta in base.stocks:
        two_quarters(db, type("Row", (), {"id": meta.instrument_id}))
    assert _statement_gaps(with_both(db, hold_base(db))) == {}


def test_no_statement_at_all(db, world):
    shot = with_both(db, hold_base(db))
    symbols = [item["symbol"] for item in shot.payload["candidates"]]
    assert _statement_gaps(shot) == {
        (name, "missing"): symbols
        for name in ("quarterly_statements", "roe", "cash_flow")
    }
    assert "季報：名單日 2026-11-23 候選池各檔都無資料" in [
        gap["text"] for gap in shot.payload["input_gaps"]
    ]
    assert shot.payload["statement_quarters"] == {}


def test_the_champions_and_v2s_inputs_are_not_changed(db, world, short_world):
    def hashes():
        hold, short = hold_base(db), ai_short_input.build(db, D, L, tpe(D, 8, 21))
        return (
            hold.hash,
            short.hash,
            ai_list_input.with_activity(db, hold).hash,
            ai_list_input.with_activity(db, short).hash,
        )

    assert hashes()[:2] == (HOLD_HASH, SHORT_HASH)
    all_three(db, [world.listed[0], world.listed[1]])
    pinned = (HOLD_HASH, SHORT_HASH, HOLD_V2_HASH, SHORT_V2_HASH)
    assert hashes() == pinned
    two_quarters(db, world.listed[0])
    assert hashes() == pinned
    # with_statements works on its own copy.
    second = ai_list_input.with_activity(db, hold_base(db))
    third = ai_list_input.with_statements(db, second)
    assert second.hash == HOLD_V2_HASH and third.hash != HOLD_V2_HASH


def test_v3_is_v2s_checks_on_a_new_prompt():
    for v2, v3 in ((HOLD_V2, HOLD_V3), (SHORT_V2, SHORT_V3)):
        old, new = ai_list_reading.PROFILES[v2], ai_list_reading.PROFILES[v3]
        for name in (
            "list_kind",
            "fact_version",
            "schema_sha256",
            "atr_multiples",
            "targets_in_limits",
            "hold_inputs",
            "activity_inputs",
        ):
            assert getattr(new, name) == getattr(old, name), name
        assert new.version == v3
        assert new.statement_inputs and not old.statement_inputs
        text = ai_list_reading.prompt_text(v3)
        assert ai_list_reading._sha256(text) == ai_list_reading.PROMPTS[v3]
        for name in (
            "quarterly_statement",
            "roe_quarter_pct",
            "cfo_ytd_thousand_ntd",
            "capex_ytd_thousand_ntd",
            "年初至今",
        ):
            assert name in text, (v3, name)
    assert ai_list_reading.CHALLENGER_VERSIONS == (HOLD_V2, HOLD_V3)
    assert ai_short_reading.CHALLENGER_VERSIONS == (SHORT_V2, SHORT_V3)


# --- AC-2: the run -----------------------------------------------------------------


def _versions(db):
    return [(row.role, row.prompt_version, row.status) for row in _readings(db)]


def _version_of(prompt):
    if "quarterly_statement`" in prompt:
        return "v3"
    return "v2" if "估值、借券賣出與當沖" in prompt or "`day_trade`" in prompt else "v1"


@linux_only
def test_the_champion_then_v2_then_v3(hold_env):
    all_three(hold_env.db, [hold_env.world.listed[0]])
    two_quarters(hold_env.db, hold_env.world.listed[0])
    cli = FakeCli(ok, ok, ok)
    code, out = hold_job(hold_env, cli)
    assert code == 0 and "ai-list status=done" in out
    assert [_version_of(prompt) for prompt in cli.prompts] == ["v1", "v2", "v3"]
    assert _versions(hold_env.db) == [
        ("champion", "ai_hold_v1", "done"),
        ("challenger", HOLD_V2, "done"),
        ("challenger", HOLD_V3, "done"),
    ]
    first, second, third = _readings(hold_env.db)
    assert "quarterly_statement" not in second.input_json["candidates"][0]
    item = third.input_json["candidates"][0]
    assert item["quarterly_statement"]["roe_quarter_pct"] == 5.0
    assert item["valuation"] == second.input_json["candidates"][0]["valuation"]
    assert (second.sequence, third.sequence) == (1, 1)
    assert len({row.ingestion_run_id for row in (first, second, third)}) == 3
    run = hold_env.db.get(IngestionRun, third.ingestion_run_id)
    assert run.metadata_json["reading"]["prompt_version"] == HOLD_V3
    log = _log(hold_env)
    assert f"--- challenger input prompt_version={HOLD_V3} " in log
    assert " statements=2026Q3:1 statement_gaps=quarterly_statements:" in log
    v2_line = next(
        line
        for line in log.splitlines()
        if line.startswith(f"--- challenger input prompt_version={HOLD_V2} ")
    )
    assert "statements=" not in v2_line
    for row in (second, third):
        assert (
            f"--- challenger stored reading_id={row.id} sequence=1"
            f" input_hash={row.input_hash} prompt_version={row.prompt_version}" in log
        )
    assert log.count("--- result ") == 1


@linux_only
def test_the_quant_review_is_last(hold_env, monkeypatch):
    monkeypatch.setattr(quant_review, "ENABLED", True)
    hold_job(hold_env, FakeCli(ok, ok, ok, ok))
    lines = _log(hold_env).splitlines()
    places = [
        next(i for i, line in enumerate(lines) if line.startswith(prefix))
        for prefix in (
            "--- champion status=",
            f"--- challenger input prompt_version={HOLD_V2} ",
            f"--- challenger input prompt_version={HOLD_V3} ",
            "--- quant_review ",
            "--- result ",
        )
    ]
    assert places == sorted(places)


@linux_only
@pytest.mark.parametrize("kind", ["hold", "short"])
@pytest.mark.parametrize("failure", [RATE_LIMITED, TIMEOUT, BROKEN])
@pytest.mark.parametrize("failing", ["v2", "v3", "both"])
def test_a_failed_challenger_stops_nothing(request, kind, failure, failing):
    """Whichever fails: the other is still read; the champion's row, exit, result
    line and what the page and the 08:45 message read stay."""

    env = request.getfixturevalue(f"{kind}_env")
    run, prefix = (hold_job, "ai-list") if kind == "hold" else (short_job, "ai-short")
    broken = {"v2", "v3"} if failing == "both" else {failing}

    def reply(prompt, argv):
        cli.prompts.append(prompt)
        if _version_of(prompt) in broken:
            return failure
        return ok(
            json.loads(prompt.split("<input>\n", 1)[1].rsplit("\n</input>", 1)[0])
        )

    cli = FakeCli()
    code, _ = run(env, reply)
    assert code == 0
    assert {_version_of(prompt) for prompt in cli.prompts} == {"v1", "v2", "v3"}
    status = {
        row.prompt_version[-2:]: row.status for row in _readings(env.db, "challenger")
    }
    assert status == {
        version: "failed" if version in broken else "done" for version in ("v2", "v3")
    }
    log = _log(env, prefix)
    (result,) = [line for line in log.splitlines() if line.startswith("--- result")]
    assert "status=done" in result and f"prompt_version=ai_{kind}_v1" in result
    assert "end exit=0" in log
    (champion,) = _readings(env.db, "champion")
    before, seen = _frozen(champion), _seen(env.db, kind)
    _without_challengers(env.db)
    env.db.refresh(champion)
    assert _frozen(champion) == before and _seen(env.db, kind) == seen


@linux_only
def test_an_error_in_v2_leaves_v3(hold_env, monkeypatch):
    real = ai_list_input.with_activity
    calls = []

    def once_broken(db, snapshot):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no table")
        return real(db, snapshot)

    monkeypatch.setattr(ai_list_input, "with_activity", once_broken)
    code, _ = hold_job(hold_env, FakeCli(ok, ok))
    assert code == 0
    assert _versions(hold_env.db) == [
        ("champion", "ai_hold_v1", "done"),
        ("challenger", HOLD_V3, "done"),
    ]
    assert f"reason=error:RuntimeError prompt_version={HOLD_V2}" in _log(hold_env)


@linux_only
@pytest.mark.parametrize(
    "seconds, calls, v2, v3",
    [
        # 12 minutes: 200 s each leave 520, then 320 for v3.
        (200, 3, "done", "done"),
        # 250 s each leave 470 for v2, then 220 for v3: under the CLI's 300.
        (250, 2, "done", "no_time"),
        (500, 1, "no_time", "no_time"),
    ],
)
def test_each_challenger_looks_at_the_time_left(hold_env, seconds, calls, v2, v3):
    now = [0.0]

    def slow(payload):
        now[0] += seconds
        return ok(payload)

    cli = FakeCli(slow, slow, slow)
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
    assert code == 0 and len(cli.prompts) == calls
    found = {
        row.prompt_version: row.reason or row.status
        for row in _readings(hold_env.db, "challenger")
    }
    assert found == {HOLD_V2: v2, HOLD_V3: v3}
    assert "--- result status=done" in _log(hold_env)


@linux_only
def test_a_rerun_reads_only_the_version_not_done(hold_env):
    code, _ = hold_job(hold_env, FakeCli(ok, ok, RATE_LIMITED))
    assert code == 0
    done = [_frozen(row) for row in _readings(hold_env.db)[:2]]
    cli = FakeCli(ok)
    hold_job(hold_env, cli, at="08:30")
    assert [_version_of(prompt) for prompt in cli.prompts] == ["v3"]
    assert [_frozen(row) for row in _readings(hold_env.db)[:2]] == done
    assert [
        (row.prompt_version, row.sequence, row.status)
        for row in _readings(hold_env.db, "challenger")
    ] == [(HOLD_V2, 1, "done"), (HOLD_V3, 1, "failed"), (HOLD_V3, 2, "done")]
    log = _log(hold_env)
    assert "--- result status=skipped reason=already_done" in log
    skipped = (
        f"--- challenger status=skipped reason=already_done prompt_version={HOLD_V2}"
    )
    assert skipped in log
    cli = FakeCli()
    hold_job(hold_env, cli, at="08:40")
    assert cli.prompts == []


@linux_only
def test_the_page_never_reads_either_challenger(hold_env):
    hold_job(hold_env, FakeCli(RATE_LIMITED, ok, ok))
    assert [status for _, _, status in _versions(hold_env.db)] == [
        "failed",
        "done",
        "done",
    ]
    assert view_module.view(hold_env.db, D, today=D)["status"] == "missing"
    assert view_module.shown_reading(hold_env.db, D) is None
    assert view_module.day_reading(hold_env.db, D, "hold").role == "champion"


@linux_only
def test_the_short_list_runs_both_too(short_env):
    all_three(short_env.db, [short_env.world.listed[0]])
    two_quarters(short_env.db, short_env.world.listed[0])
    code, _ = short_job(short_env, FakeCli(ok, ok, ok))
    assert code == 0
    assert _versions(short_env.db) == [
        ("champion", "ai_short_v1", "done"),
        ("challenger", SHORT_V2, "done"),
        ("challenger", SHORT_V3, "done"),
    ]
    first, second, third = _readings(short_env.db)
    assert third.list_kind == "short"
    assert third.checks_json["horizon_end"] == first.checks_json["horizon_end"]
    item = third.input_json["candidates"][0]
    assert item["quarterly_statement"]["cash_flow"]["cfo_ytd_thousand_ntd"] == 120.0
    assert "quarterly_statement" not in second.input_json["candidates"][0]


@linux_only
def test_the_short_gaps_name_the_short_pool(short_env):
    short_job(short_env, FakeCli(ok, ok, ok))
    texts = [gap["text"] for gap in _readings(short_env.db)[2].input_json["input_gaps"]]
    assert "季報：名單日 2026-11-23 短線池各檔都無資料" in texts
    assert not any("候選池" in text for text in texts)


@linux_only
def test_a_rerun_makes_the_champions_input_once(hold_env, monkeypatch):
    """Both challengers and the review share the input made again."""

    monkeypatch.setattr(quant_review, "ENABLED", True)
    hold_job(hold_env, FakeCli(ok, RATE_LIMITED, RATE_LIMITED, RATE_LIMITED))
    real, made = ai_list._Run._build, []

    def counted(self, *args):
        made.append(1)
        return real(self, *args)

    monkeypatch.setattr(ai_list._Run, "_build", counted)
    cli = FakeCli(ok, ok, ok)
    hold_job(hold_env, cli, at="08:30")
    assert [_version_of(prompt) for prompt in cli.prompts[:2]] == ["v2", "v3"]
    assert made == [1]


@linux_only
def test_a_dry_run_dumps_each_challengers_input(hold_env, tmp_path):
    folder = tmp_path / "dump"
    code, _ = hold_job(
        hold_env, FakeCli(ok, ok, ok), "--dry-run", "--dump", str(folder)
    )
    assert code == 0
    assert {path.name for path in folder.iterdir()} == {
        "input.json",
        "champion-ai_hold_v1.json",
        f"input-challenger-{HOLD_V2}.json",
        f"challenger-{HOLD_V2}.json",
        f"input-challenger-{HOLD_V3}.json",
        f"challenger-{HOLD_V3}.json",
    }
    assert _readings(hold_env.db) == []


def test_the_quarter_before():
    for end, before in (
        (date(2026, 3, 31), date(2025, 12, 31)),
        (date(2026, 6, 30), date(2026, 3, 31)),
        (date(2026, 9, 30), date(2026, 6, 30)),
        (date(2025, 12, 31), date(2025, 9, 30)),
    ):
        assert ai_list_input._prior_quarter(end) == before
    assert L + timedelta(days=1) == D
