"""The third challengers ``ai_hold_v4`` and ``ai_short_v4`` (#1792): v3's input with the
US-listed ADR's move since the last US close before the list date, read last in the
run, and only when a candidate has an ADR with data.

The DB is test_ai_challenger's (D = Tuesday 2026-11-24, L = Monday 2026-11-23, the
cutoff D 08:15; 2330, 2412 and 3711 are candidates with an ADR), so the expected US
session is L and the base the Friday before.  No test calls the real CLI.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from test_ai_challenger import (
    HOLD_HASH,
    SHORT_HASH,
    _frozen,
    _item,
    _log,
    _raw,
    _readings,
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
from test_ai_challenger_v3 import HOLD_V2_HASH, SHORT_V2_HASH, two_quarters, with_both
from test_ai_list import job as hold_job
from test_ai_list import ok
from test_ai_short import job as short_job
from test_premarket_ai import job as premarket_job
from test_premarket_ai import (
    BROKEN,
    RATE_LIMITED,
    TIMEOUT,
    D,
    FakeCli,
    L,
    linux_only,
    tpe,
    valid,
)
from test_quant_review import BEFORE_OPEN, _hold_pool, _tiers

from app.models import (
    AiListPick,
    DataQuality,
    IngestionRun,
    Instrument,
    MarketBar,
    UsAdrDaily,
)
from worker import (
    ai_list,
    ai_list_input,
    ai_list_reading,
    ai_short_input,
    ai_short_reading,
    premarket_ai,
)
from worker import quant_review

HOLD_V4 = "ai_hold_v4"
SHORT_V4 = "ai_short_v4"
FRIDAY = date(2026, 11, 20)
SEEN = tpe(D, 8, 11)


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


def bar(db, symbol, day, close, *, adj=None, seen=SEEN, collected=None):
    db.add(
        UsAdrDaily(
            symbol=symbol,
            trading_date=day,
            open=close,
            high=close,
            low=close,
            close=close,
            adj_close=close if adj is None else adj,
            volume=987_654_321,
            currency="USD",
            source="finmind",
            raw_payload_id=_raw(db).id,
            collected_at=collected or seen,
            first_seen_at=seen,
        )
    )
    db.commit()


def usual(db, symbol="TSM", **latest):
    """Friday's close 200, Monday's 206: +3%."""

    bar(db, symbol, FRIDAY, 200.0, seen=tpe(L, 7, 31))
    bar(db, symbol, L, 206.0, **latest)


def with_all(db, base=None):
    return ai_list_input.with_adr(db, with_both(db, base or hold_base(db)))


def adr_gaps(shot):
    return {
        gap["reason"]: gap["symbols"]
        for gap in shot.payload["input_gaps"]
        if gap["item"] == "adr"
    }


# --- the input ------------------------------------------------------------------------


def test_the_move_since_the_us_close_before_the_list_date(db, world):
    usual(db)
    shot = with_all(db)
    item = _item(shot, "2330")
    assert item["adr"] == {
        "symbol": "TSM",
        "expected_us_date": "2026-11-23",
        "us_date": "2026-11-23",
        "close_usd": 206.0,
        "base_us_date": "2026-11-20",
        "us_sessions": 1,
        "change_pct": 3.0,
        "change_basis": "raw_close",
        "tw_date": "2026-11-23",
        # The stock's own move, a ratio in ``price``, in percent here.
        "tw_change_pct": round(item["price"]["change_pct_1d"] * 100, 2),
        "tw_change_basis": "list_date_raw",
        "source": "finmind",
    }
    # The volume is provisional: nowhere in the input.
    assert "987654321" not in str(shot.payload)


def test_only_some_arrived(db, world):
    """TSM is there; CHT stops on Friday; ASX has nothing: the rest is named, the
    champion's not-collected item is gone, a stock without an ADR has no field."""

    usual(db)
    bar(db, "CHT", FRIDAY, 50.0, seen=tpe(L, 7, 31))
    shot = with_all(db)
    head = {"expected_us_date": "2026-11-23", "status": "missing"}
    assert _item(shot, "2412")["adr"] == {"symbol": "CHT", **head}
    assert _item(shot, "3711")["adr"] == {"symbol": "ASX", **head}
    assert "adr" not in _item(shot, "1101")
    assert {key: sorted(value) for key, value in adr_gaps_or_all(shot).items()} == {
        "missing": ["2412", "3711"]
    }
    assert "未收集" not in str(
        [gap for gap in shot.payload["input_gaps"] if gap["item"] == "adr"]
    )
    assert ai_list_input.adr_no_call(shot) is None


def adr_gaps_or_all(shot):
    """``adr_gaps``, failing on an ADR gap without a reason (the champion's)."""

    items = [gap for gap in shot.payload["input_gaps"] if gap["item"] == "adr"]
    assert all("reason" in gap for gap in items)
    return adr_gaps(shot)


def test_no_gap_when_every_adr_is_there(db, world):
    for symbol in ("TSM", "CHT", "ASX"):
        usual(db, symbol)
    assert adr_gaps_or_all(with_all(db)) == {}


@pytest.mark.parametrize("seen, there", [(tpe(D, 8, 15), True), (tpe(D, 8, 16), False)])
def test_a_row_first_seen_after_the_cutoff_is_not_read(db, world, seen, there):
    usual(db, seen=seen)
    found = _item(with_all(db), "2330")["adr"]
    assert ("status" not in found) is there
    # Friday's close is not given as the latest.
    assert found.get("us_date") == (L.isoformat() if there else None)


@pytest.mark.parametrize("which", ["latest", "base"])
def test_a_value_corrected_after_the_cutoff_is_not_read(db, world, which):
    late = tpe(D, 8, 31)
    bar(
        db,
        "TSM",
        FRIDAY,
        200.0,
        seen=tpe(L, 7, 31),
        collected=late if which == "base" else None,
    )
    bar(db, "TSM", L, 206.0, collected=late if which == "latest" else None)
    shot = with_all(db)
    assert _item(shot, "2330")["adr"]["status"] == "not_by_cutoff"
    assert adr_gaps_or_all(shot)["not_by_cutoff"] == ["2330"]


def test_no_close_before_the_list_date_gives_no_move(db, world):
    bar(db, "TSM", L, 206.0)
    assert _item(with_all(db), "2330")["adr"]["status"] == "no_base"


@pytest.mark.parametrize(
    "adj, given",
    [
        # CHT 2026-07-09's shape: raw −4%, adjusted −1%.
        ((190.0, 188.1), -1.0),
        # Under half a point apart: rounding of the adjusted closes.
        ((200.0, 192.9), None),
        ((200.0, 193.0), -3.5),
    ],
)
def test_an_ex_dividend_day_gives_both_moves(db, world, adj, given):
    bar(db, "TSM", FRIDAY, 200.0, adj=adj[0])
    bar(db, "TSM", L, 192.0, adj=adj[1])
    found = _item(with_all(db), "2330")["adr"]
    assert found["change_pct"] == -4.0
    assert found.get("adjusted_change_pct") == given


def test_after_the_lunar_new_year_the_move_is_the_whole_closure(db):
    """List date 2027-02-01, session 02-11: eight US sessions from 02-01 to 02-10, one
    of them the list date's own evening, from the close of 01-29."""

    t, d = date(2027, 2, 1), date(2027, 2, 11)
    day, close = date(2027, 1, 28), 100.0
    while day < d:
        if day.weekday() < 5:
            bar(db, "TSM", day, close, seen=tpe(day + timedelta(days=1), 8, 11))
            close += 1.0
        day += timedelta(days=1)
    facts = ai_list_input.adr_object(
        db,
        ai_list_input.ADR_BY_STOCK[("TWSE", "2330")],
        {"change_pct_1d": -0.0123},
        t,
        d,
        tpe(d, 8, 15),
    )
    assert (facts["base_us_date"], facts["us_date"]) == ("2027-01-29", "2027-02-10")
    assert facts["us_sessions"] == 8
    assert facts["change_pct"] == round((109 / 101 - 1) * 100, 2)
    assert (facts["tw_date"], facts["tw_change_pct"]) == ("2027-02-01", -1.23)


def test_the_newest_session_missing_after_a_closure_is_given_and_named(db, world):
    """List date Friday 11-20 for this check: Friday's own session is there, Monday's
    is not."""

    base = hold_base(db)
    shot = with_both(db, base)
    earlier = ai_list_input.replace(shot, list_date=FRIDAY)
    bar(db, "TSM", date(2026, 11, 19), 100.0)
    bar(db, "TSM", FRIDAY, 102.0)
    out = ai_list_input.with_adr(db, earlier)
    found = _item(out, "2330")["adr"]
    assert (found["us_date"], found["expected_us_date"]) == ("2026-11-20", "2026-11-23")
    assert found["change_pct"] == 2.0
    assert adr_gaps_or_all(out)["expected_missing"] == ["2330"]
    assert ai_list_input.adr_no_call(out) is None


def test_the_other_versions_inputs_are_not_changed(db, world, short_world):
    """The champions, v2 and v3 (and the review, which reads the champion's) with and
    without ADR rows."""

    all_three(db, [world.listed[0], world.listed[1]])
    two_quarters(db, world.listed[0])

    def hashes():
        hold, short = hold_base(db), ai_short_input.build(db, D, L, tpe(D, 8, 21))
        second = [ai_list_input.with_activity(db, shot) for shot in (hold, short)]
        third = [ai_list_input.with_statements(db, shot) for shot in second]
        return [shot.hash for shot in (hold, short, *second, *third)]

    before = hashes()
    assert before[:4] == [HOLD_HASH, SHORT_HASH, HOLD_V2_HASH, SHORT_V2_HASH]
    usual(db)
    assert hashes() == before
    # with_adr works on its own copy.
    third = with_both(db, hold_base(db))
    assert ai_list_input.with_adr(db, third).hash != third.hash == before[4]


def test_v4_is_v3s_checks_on_a_new_prompt():
    for kind, v4 in (("hold", HOLD_V4), ("short", SHORT_V4)):
        old = ai_list_reading.PROFILES[f"ai_{kind}_v3"]
        new = ai_list_reading.PROFILES[v4]
        assert new == ai_list_reading.replace(old, version=v4, adr_inputs=True)
        assert not old.adr_inputs
        text = ai_list_reading.prompt_text(v4)
        assert ai_list_reading._sha256(text) == ai_list_reading.PROMPTS[v4]
        for name in (
            "stock:2330:adr",
            "`change_pct`",
            "`tw_change_pct`",
            "`adjusted_change_pct`",
            "`us_sessions`",
            "`expected_us_date`",
            "口徑不同",
        ):
            assert name in text, (v4, name)
    assert ai_list_reading.LATE_CHALLENGER_VERSIONS == (HOLD_V4,)
    assert ai_short_reading.LATE_CHALLENGER_VERSIONS == (SHORT_V4,)


# --- the run --------------------------------------------------------------------------


def _versions(db):
    return [(row.role, row.prompt_version, row.status) for row in _readings(db)]


@linux_only
def test_v4_is_read_last_after_the_review(hold_env, monkeypatch):
    monkeypatch.setattr(quant_review, "ENABLED", True)
    monkeypatch.setattr(ai_list_reading, "utcnow", lambda: BEFORE_OPEN)
    _hold_pool(hold_env)
    usual(hold_env.db)
    cli = FakeCli(ok, ok, ok, ok, ok)
    code, _ = hold_job(hold_env, cli)
    assert code == 0 and len(cli.prompts) == 5
    assert _versions(hold_env.db)[-2:] == [
        ("quant_review", "ai_hold_v1", "done"),
        ("challenger", HOLD_V4, "done"),
    ]
    log = _log(hold_env)
    assert log.index("--- quant_review ") < log.index(
        f"--- challenger input prompt_version={HOLD_V4} "
    )
    adrs = log.split(" adr=", 1)[1].split(" ", 1)[0].split(",")
    assert "TSM:2026-11-23" in adrs
    assert log.count("--- result ") == 1
    reading = _readings(hold_env.db)[-1]
    facts = _item(_Shot(reading.input_json), "2330")["adr"]
    assert facts["change_pct"] == 3.0 and "`tw_change_pct`" in cli.prompts[-1]


class _Shot:
    def __init__(self, payload):
        self.payload = payload


@linux_only
@pytest.mark.parametrize("kind", ["hold", "short"])
def test_without_adr_data_there_is_no_call_and_no_row(request, kind):
    env = request.getfixturevalue(f"{kind}_env")
    run, prefix = (hold_job, "ai-list") if kind == "hold" else (short_job, "ai-short")
    cli = FakeCli(ok, ok, ok)
    code, _ = run(env, cli)
    assert code == 0 and len(cli.prompts) == 3
    assert f"ai_{kind}_v4" not in {version for _, version, _ in _versions(env.db)}
    assert (
        f"--- challenger status=skipped reason=no_adr_data prompt_version=ai_{kind}_v4"
        in _log(env, prefix)
    )


@linux_only
def test_without_an_adr_candidate_there_is_no_call_and_no_row(hold_env, monkeypatch):
    monkeypatch.setattr(ai_list_input, "ADR_BY_STOCK", {})
    usual(hold_env.db)
    cli = FakeCli(ok, ok, ok)
    code, _ = hold_job(hold_env, cli)
    assert code == 0 and len(cli.prompts) == 3
    assert HOLD_V4 not in {version for _, version, _ in _versions(hold_env.db)}
    assert "status=skipped reason=no_adr_candidate" in _log(hold_env)


@linux_only
def test_the_short_list_reads_its_v4_too(short_env):
    usual(short_env.db)
    code, _ = short_job(short_env, FakeCli(ok, ok, ok, ok))
    assert code == 0
    reading = _readings(short_env.db)[-1]
    assert (reading.prompt_version, reading.list_kind, reading.role) == (
        SHORT_V4,
        "short",
        "challenger",
    )
    assert reading.checks_json["horizon_end"]


@linux_only
def test_a_failed_v4_leaves_the_run_and_a_rerun_reads_only_it(hold_env):
    usual(hold_env.db)
    code, out = hold_job(hold_env, FakeCli(ok, ok, ok, RATE_LIMITED))
    assert code == 0 and "ai-list status=done" in out
    assert _versions(hold_env.db)[-1] == ("challenger", HOLD_V4, "failed")
    cli = FakeCli(ok)
    hold_job(hold_env, cli, at="08:30")
    assert len(cli.prompts) == 1
    assert _versions(hold_env.db)[-1] == ("challenger", HOLD_V4, "done")


class ByPrompt(FakeCli):
    """OK to every prompt but v4's, which gets V4."""

    def __init__(self, v4):
        super().__init__()
        self.v4 = v4
        self.v4_calls = 0

    def __call__(self, prompt, argv):
        if "`tw_change_pct`" in prompt:
            self.v4_calls += 1
            self.answers = [self.v4]
        else:
            self.answers = [ok]
        return super().__call__(prompt, argv)


@linux_only
@pytest.mark.parametrize("kind", ["hold", "short"])
@pytest.mark.parametrize(
    "answer, reason, calls",
    [(TIMEOUT, "timeout", 2), (BROKEN, None, 2), (None, "no_time", 0)],
    ids=["timeout", "broken", "no-time"],
)
def test_v4_failing_leaves_every_row_before_it(
    request, monkeypatch, kind, answer, reason, calls
):
    """Decision 7975855573: the champion, v2, v3 and the review are committed before v4
    starts, and their rows and picks are the same after it failed."""

    monkeypatch.setattr(quant_review, "ENABLED", True)
    monkeypatch.setattr(ai_list_reading, "utcnow", lambda: BEFORE_OPEN)
    env = request.getfixturevalue(f"{kind}_env")
    run, prefix = (hold_job, "ai-list") if kind == "hold" else (short_job, "ai-short")
    # The evening pool the review reads, with 2330 (the one ``ok`` picks) in tier 5.
    if kind == "hold":
        _hold_pool(env)
    else:
        _tiers(env.db, env.world.short_run, {env.world.listed[0].id: 5})
    usual(env.db)

    def rows(roles_before=None):
        env.db.expire_all()
        picks = env.db.scalars(select(AiListPick).order_by(AiListPick.id)).all()
        readings = [row for row in _readings(env.db)]
        if roles_before is not None:
            readings = readings[:roles_before]
            kept = {row.id for row in readings}
            assert all(pick.reading_id in kept for pick in picks)
        return [_frozen(row) for row in (*readings, *picks)], len(readings)

    seen = {}
    late = ai_list._Run._late_challengers

    def watched(self, db, *args):
        db.rollback()  # only what was committed is left
        seen["before"], seen["count"] = rows()
        seen["versions"] = _versions(db)
        if reason == "no_time":
            started = self.clock()
            monkeypatch.setattr(self, "clock", lambda: started + 700)
        return late(self, db, *args)

    monkeypatch.setattr(ai_list._Run, "_late_challengers", watched)
    cli = ByPrompt(answer)
    code, out = run(env, cli)
    assert code == 0 and f"{prefix} status=done" in out
    assert [(role, version) for role, version, _ in seen["versions"]] == [
        ("champion", f"ai_{kind}_v1"),
        ("challenger", f"ai_{kind}_v2"),
        ("challenger", f"ai_{kind}_v3"),
        ("quant_review", f"ai_{kind}_v1"),
    ]
    assert {status for _, _, status in seen["versions"]} == {"done"}
    assert cli.v4_calls == calls
    failed = _readings(env.db)[-1]
    assert (failed.prompt_version, failed.status) == (f"ai_{kind}_v4", "failed")
    if reason:
        assert failed.reason == reason
    assert rows(seen["count"]) == (seen["before"], seen["count"])
    log = _log(env, prefix)
    assert "--- result status=done" in log and "end exit=0" in log


# --- a US session left out (#1888) ----------------------------------------------------

THURSDAY = date(2026, 11, 19)


def left_out(db, *days, symbol="TSM", stored=False, captured=SEEN):
    """The run of D whose answer had bad rows on DAYS."""

    entry = {
        "status": "complete",
        "latest": THURSDAY.isoformat(),
        "last_row_date": L.isoformat(),
        "captured_at": captured.isoformat(),
        "rejected_rows": [
            {
                "trading_date": day.isoformat(),
                "reason": "high_low_outside",
                "stored": stored,
            }
            for day in days
        ],
    }
    db.add(
        IngestionRun(
            run_type="us_adr_collect",
            source="finmind",
            run_date=D,
            status="partial",
            metadata_json={"adrs": {symbol: entry}},
        )
    )
    db.commit()


def gap_text(shot, reason):
    return next(
        gap["text"] for gap in shot.payload["input_gaps"] if gap.get("reason") == reason
    )


def test_a_base_left_out_gives_no_move_over_two_sessions(db, world):
    bar(db, "TSM", THURSDAY, 190.0, seen=tpe(L, 7, 31))
    bar(db, "TSM", L, 206.0)
    left_out(db, FRIDAY)
    shot = with_all(db)
    assert _item(shot, "2330")["adr"] == {
        "symbol": "TSM",
        "expected_us_date": "2026-11-23",
        "status": "base_rejected",
        "rejected_us_dates": ["2026-11-20"],
    }
    assert adr_gaps(shot)["base_rejected"] == ["2330"]
    text = gap_text(shot, "base_rejected")
    assert "2026-11-20" in text and "休市" not in text
    assert ai_list_input.adr_no_call(shot) == "no_adr_data"


def test_the_only_session_since_the_list_date_left_out_is_not_called_missing(db, world):
    bar(db, "TSM", FRIDAY, 200.0, seen=tpe(L, 7, 31))
    left_out(db, L)
    shot = with_all(db)
    facts = _item(shot, "2330")["adr"]
    assert facts["status"] == "latest_rejected"
    assert facts["rejected_us_dates"] == ["2026-11-23"]
    assert "2330" not in adr_gaps(shot)["missing"]
    assert "2026-11-23" in gap_text(shot, "latest_rejected")


def test_an_answer_after_the_cutoff_is_not_read(db, world):
    bar(db, "TSM", FRIDAY, 200.0, seen=tpe(L, 7, 31))
    left_out(db, L, captured=tpe(D, 8, 31))
    assert _item(with_all(db), "2330")["adr"]["status"] == "missing"


@pytest.mark.parametrize("which", ["middle", "expected"])
def test_a_session_left_out_of_a_long_closure_is_counted_and_named(db, world, which):
    """The list date is Friday's: Friday, Monday and Tuesday have closed since."""

    adr = ai_list_input.ADR_BY_STOCK[("TWSE", "2330")]
    bar(db, "TSM", THURSDAY, 200.0)
    bar(db, "TSM", FRIDAY, 204.0)
    bad = L
    if which == "middle":
        bar(db, "TSM", D, 210.0)
    left_out(db, bad)
    wednesday = D + timedelta(days=1 if which == "middle" else 0)
    facts = ai_list_input.adr_object(
        db, adr, {}, FRIDAY, wednesday, tpe(wednesday, 8, 15)
    )
    assert facts["rejected_us_dates"] == [L.isoformat()]
    if which == "middle":
        assert (facts["us_date"], facts["us_sessions"]) == (D.isoformat(), 3)
        assert facts["change_pct"] == 5.0
    else:
        assert (facts["us_date"], facts["us_sessions"]) == (FRIDAY.isoformat(), 1)
        assert facts["change_pct"] == 2.0


def test_a_kept_value_is_not_compared_by_its_adjusted_close(db, world):
    usual(db, adj=100.0)
    left_out(db, FRIDAY, stored=True)
    facts = _item(with_all(db), "2330")["adr"]
    assert facts["change_pct"] == 3.0
    assert facts["adjusted_change_status"] == "not_comparable"
    assert "adjusted_change_pct" not in facts and "rejected_us_dates" not in facts


def _us_base_left_out(db, symbols=("SPX", "IXIC", "DJI", "SOX")):
    """Each index's Friday is gone and named by D's run."""

    for symbol in symbols:
        index = db.scalar(select(Instrument).where(Instrument.symbol == symbol))
        db.delete(
            db.scalar(
                select(MarketBar).where(
                    MarketBar.instrument_id == index.id,
                    MarketBar.trading_date == FRIDAY,
                )
            )
        )
        db.add(
            DataQuality(
                entity_type="us_index_series",
                entity_key=f"US:{symbol}",
                as_of_date=D,
                status="complete",
                checks_json={
                    "requested": ["2026-11-10", L.isoformat()],
                    "latest_observation": L.isoformat(),
                    "last_row_date": L.isoformat(),
                    "closed_dates": [],
                    "rejected_rows": [
                        {
                            "trading_date": FRIDAY.isoformat(),
                            "reason": "high_low_outside",
                        }
                    ],
                },
            )
        )
    db.commit()


def test_the_us_input_has_no_change_over_a_base_left_out(db, world):
    before = hold_base(db).payload["us_indices"]
    _us_base_left_out(db, ("SPX",))
    after = hold_base(db).payload["us_indices"]
    assert after["SPX"] == {
        **before["SPX"],
        "change_pct": None,
        "change_reason": "base_rejected",
        "rejected_dates": ["2026-11-20"],
    }
    assert {**after, "SPX": None} == {**before, "SPX": None}


@linux_only
@pytest.mark.parametrize("kind", ["hold", "short"])
def test_every_reading_of_the_morning_passes_without_a_us_change(
    request, monkeypatch, kind
):
    """#1888: ``change_pct`` null in the US input stops no run (fake answers)."""

    env = request.getfixturevalue(f"{kind}_env")
    usual(env.db)
    _us_base_left_out(env.db)
    code, out = {"hold": hold_job, "short": short_job}[kind](env, FakeCli(*[ok] * 4))
    assert code == 0, out
    versions = _versions(env.db)
    assert {status for *_, status in versions} == {"done"} and len(versions) == 4
    for reading in _readings(env.db):
        assert reading.input_json["us_indices"]["SPX"]["change_pct"] is None

    monkeypatch.setattr(premarket_ai, "_session", ai_list._session)
    code, out = premarket_job(env, FakeCli(valid))
    assert code == 0, out
