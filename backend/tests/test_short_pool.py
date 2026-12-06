"""短線池 short_pool_v1 (Issue #1229): the universe, the five sources, the caps,
the morning run, the daily step and the CLI; and the candidate pool's readers,
which read the same tables and must not see it (AC-2, #1223 decision 7386772231).

The fixture is test_candidate_pool's: 30 calendar days standing in for
sessions, T the last.  A small ``ShortPoolConfig`` (5-session universe of ≥ 50
lots, 5-session breakout, chips over 3 sessions, top 2) stands in for the
defaults (20 sessions, 5,000 lots, 20, 5, 20).  Every stock is flat at 100
(high 101, low 99) except where a test needs a source.
"""

from __future__ import annotations

import sys
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

import app.candidate_pool as candidate_pool
import app.short_pool as short_pool
import worker.pipeline as pipeline
import worker.schedule_runs as schedule_runs
from app.candidate_pool import (
    CAP,
    EVENING,
    MORNING,
    THEME_CAP,
    compute_evening,
    compute_morning,
    liquid_ids,
    stored_run,
)
from app.main import app
from app.models import CandidatePoolItem, CandidatePoolRun, ChipSnapshot, MarketBar
from app.short_pool import (
    DEFAULT_SHORT_CONFIG,
    SHORT_POOL_VERSION,
    ShortPoolConfig,
    compute_short_morning,
)
from test_candidate_pool import (  # noqa: F401 - factory is a fixture
    CHECKED,
    CONFIG,
    DAYS,
    EVENING_AT,
    PRIOR,
    T,
    World,
    _heat,
    _utc,
    build,
    factory,
)
from test_daily_schedule import Steps, runs

SHORT = ShortPoolConfig(
    liquidity_days=5,
    min_average_lots=50.0,
    near_high_sessions=20,
    near_high_min_sessions=10,
    chips_sessions=3,
    chips_top=2,
    hot_theme_top=1,
    hot_theme_members=2,
    theme_rising_members=2,
    breakout_sessions=5,
    theme_cap=2,
    morning_cap=2,
)
REAL_STEP = schedule_runs._short_pool_step


@pytest.fixture
def short(factory, monkeypatch):  # noqa: F811 - the imported fixture
    monkeypatch.setattr(short_pool, "DEFAULT_SHORT_CONFIG", SHORT)
    monkeypatch.setattr(short_pool, "utcnow", lambda: EVENING_AT)
    return factory


RED = (100.0, 101.0, 99.5, 100.5)  # closes up, below the prior high 101
BREAK = (100.0, 103.5, 100.0, 103.0)  # closes above the prior high 101


def build_short(db) -> World:
    """The universe's edges and one stock per source edge.

    - theme-a (heat rank 1, hot_theme): A1 the leader (300 lots), A2 the
      strongest other, A3 weaker, A_THIN stronger but 40 lots; VU is in it too.
    - theme-r (rank 10 → 3 over 5 sessions, theme_rising): R1, R2.
    - theme-q (rank 6 → 4, up 2): Q1, not rising.
    - volume_up: VU 1.6× on a red bar; VU_BLACK 1.6× closing down; VU_LOW
      1.4×; VU_THIN 3.3× but 44 lots on average.
    - breakout20: BO above the prior 5 highs; BO_EQ at it; BO_HOLE has no bar
      6 sessions back (in the universe, no value).
    - chips_top20: K1 > K2 > K3 bought, K4 sold, K_THIN bought most at 40 lots.
    - outside the universe though they break out: GAP (no bar 3 sessions
      back; 80 lots if read as 0), NULLV (a null volume), ETF (an ETF).
    """

    w = World(db)
    w.stock("A1", lots=300.0, hump=False)
    w.stock("A2", hump=False, lots=100.0, last=(100.0, 101.0, 99.5, 100.8))
    w.stock("A3", hump=False, lots=100.0, last=(100.0, 101.0, 99.5, 100.4))
    w.stock("A_THIN", hump=False, lots=40.0, last=(100.0, 101.0, 99.5, 100.9))
    w.stock("R1", lots=200.0, hump=False)
    w.stock("R2", lots=100.0, hump=False)
    w.stock("Q1", lots=100.0, hump=False)
    w.stock("VU", lots=100.0, hump=False, last=RED, last_volume=160_000)
    w.stock(
        "VU_BLACK",
        lots=100.0,
        hump=False,
        last=(101.0, 101.0, 99.5, 100.5),
        last_volume=160_000,
    )
    w.stock("VU_LOW", lots=100.0, hump=False, last=RED, last_volume=140_000)
    w.stock("VU_THIN", lots=30.0, hump=False, last=RED, last_volume=100_000)
    w.stock("BO", lots=100.0, hump=False, last=BREAK)
    w.stock("BO_EQ", lots=100.0, hump=False, last=(100.0, 101.5, 99.5, 101.0))
    w.stock("BO_HOLE", lots=100.0, hump=False, last=BREAK)
    for name in ("K1", "K2", "K3", "K4"):
        w.stock(name, lots=100.0, hump=False)
    w.stock("K_THIN", lots=40.0, hump=False)
    w.stock("GAP", lots=100.0, hump=False, last=BREAK)
    w.stock("NULLV", lots=100.0, hump=False, last=BREAK)
    w.stock("ETF", kind="etf", lots=100.0, hump=False, last=BREAK)
    db.flush()
    for name, day in (("BO_HOLE", DAYS[-6]), ("GAP", DAYS[-3])):
        db.execute(
            delete(MarketBar).where(
                MarketBar.instrument_id == w.ids[name], MarketBar.trading_date == day
            )
        )
    db.query(MarketBar).filter(
        MarketBar.instrument_id == w.ids["NULLV"], MarketBar.trading_date == DAYS[-2]
    ).update({"volume": None})
    w.theme("theme-a", ["A1", "A2", "A3", "A_THIN", "VU"])
    w.theme("theme-r", ["R1", "R2"])
    w.theme("theme-q", ["Q1"])
    _heat(db, T, [("theme-a", 1, 0.9), ("theme-r", 3, 0.6), ("theme-q", 4, 0.5)])
    _heat(db, PRIOR, [("theme-a", 2, 0.8), ("theme-r", 10, 0.2), ("theme-q", 6, 0.3)])
    for name, buy in (
        ("K1", 3000.0),
        ("K2", 2000.0),
        ("K3", 1000.0),
        ("K4", -3000.0),
        ("K_THIN", 9000.0),
    ):
        for day in DAYS[-3:]:
            db.add(
                ChipSnapshot(
                    instrument_id=w.ids[name],
                    trading_date=day,
                    foreign_buy=buy,
                    trust_buy=0.0,
                    dealer_buy=0.0,
                )
            )
    db.commit()
    return w


def _short_items(db, phase=EVENING) -> dict[str, CandidatePoolItem]:
    from app.models import Instrument

    names = {row.id: row.name[1:] for row in db.scalars(select(Instrument))}
    return {
        names[row.instrument_id]: row
        for row in db.scalars(
            select(CandidatePoolItem).where(
                CandidatePoolItem.version == SHORT_POOL_VERSION,
                CandidatePoolItem.phase == phase,
            )
        )
    }


def _sources(item) -> dict[str, dict]:
    return {entry["source"]: entry for entry in item.sources_json}


UNIVERSE = {
    "A1",
    "A2",
    "A3",
    "R1",
    "R2",
    "Q1",
    "VU",
    "VU_BLACK",
    "VU_LOW",
    "BO",
    "BO_EQ",
    "BO_HOLE",
    "K1",
    "K2",
    "K3",
    "K4",
}


# --- AC-1: the universe -------------------------------------------------------


def test_the_universe_needs_a_volume_every_session_and_the_mean_floor(short):
    with short() as db:
        w = build_short(db)
        sessions = DAYS
        universe = liquid_ids(db, sessions, SHORT)
    names = {v: k for k, v in w.ids.items()}
    # GAP (no bar), NULLV (null volume): no mean, not 0; ETF is no stock;
    # A_THIN 40, VU_THIN (4×30+100)/5 = 44, K_THIN 40 lots: under 50.
    assert {names[i] for i in universe} == UNIVERSE
    assert universe[w.ids["A1"]] == 300.0
    assert universe[w.ids["VU"]] == pytest.approx((4 * 100 + 160) / 5)


# --- AC-1: the five sources ---------------------------------------------------


def test_each_source_names_its_universe_stocks(short):
    with short() as db:
        build_short(db)
        run, written = short_pool.compute_evening(db, T)
        items = _short_items(db)
    assert written and run.version == SHORT_POOL_VERSION and run.phase == EVENING
    by_source: dict[str, set[str]] = {}
    for name, item in items.items():
        for source in _sources(item):
            by_source.setdefault(source, set()).add(name)
    assert by_source == {
        # Leader A1 (most amount) and A2 (best 5-day excess among the
        # universe's members; A_THIN is not one).
        "hot_theme": {"A1", "A2"},
        "theme_rising": {"R1", "R2"},
        "volume_up": {"VU"},
        "breakout20": {"BO"},
        # K1, K2 the top 2 (> 0); K_THIN bought most but is out of the universe.
        "chips_top20": {"K1", "K2"},
    }
    assert run.union_count == 8 and run.summary_json["universe"] == len(UNIVERSE)
    assert run.source_counts_json == {
        "hot_theme": 2,
        "theme_rising": 2,
        "volume_up": 1,
        "breakout20": 1,
        "chips_top20": 2,
    }
    vu = _sources(items["VU"])["volume_up"]
    assert vu["value"] == {"volume_ratio": 1.6} and vu["data_date"] == T.isoformat()
    assert vu["source_ids"][0].startswith("market_bar:")
    bo = _sources(items["BO"])["breakout20"]["value"]
    assert bo == {"close": 103.0, "prior_high": 101.0}
    rising = _sources(items["R1"])["theme_rising"]["value"]
    assert (rising["prior_rank"], rising["theme_rank"], rising["role"]) == (
        10,
        3,
        "leader",
    )
    chips = _sources(items["K1"])["chips_top20"]["value"]
    assert chips["rank"] == 1 and chips["institutional_ratio_5d"] == pytest.approx(
        9000 / 500_000
    )
    assert run.summary_json["inputs"] == {
        "hot_theme": "available",
        "theme_rising": "available",
    }


def test_the_tiers_order_and_the_theme_cap(short):
    """Tier 3 first by theme rank (A1, A2, R1, R2), then tier 5 by the 5-day
    move (BO 3%, VU 0.5%, K1 and K2 flat by id); VU is the third of theme-a
    with a theme cap of 2."""

    with short() as db:
        build_short(db)
        run, _ = short_pool.compute_evening(db, T)
        items = _short_items(db)
    ranked = sorted((item.rank, name) for name, item in items.items() if item.selected)
    assert [name for _rank, name in ranked] == [
        "A1",
        "A2",
        "R1",
        "R2",
        "BO",
        "K1",
        "K2",
    ]
    assert {name: items[name].tier for name in ("A1", "R2", "BO")} == {
        "A1": 3,
        "R2": 3,
        "BO": 5,
    }
    assert (items["VU"].selected, items["VU"].reject_reason) == (False, THEME_CAP)
    assert run.selected_count == 7 and run.summary_json["rejected"] == {THEME_CAP: 1}


def test_the_cap_holds_the_rest_in_order(short):
    config = ShortPoolConfig(**{**SHORT.__dict__, "evening_cap": 5})
    with short() as db:
        build_short(db)
        run, _ = short_pool.compute_evening(db, T, config)
        items = _short_items(db)
    assert sorted(n for n, i in items.items() if i.selected) == sorted(
        ["A1", "A2", "R1", "R2", "BO"]
    )
    # Past the cap the walk records cap before it looks at the theme.
    assert {n: items[n].reject_reason for n in ("VU", "K1", "K2")} == {
        "VU": CAP,
        "K1": CAP,
        "K2": CAP,
    }
    assert run.cap == 5


def test_the_defaults_and_the_stored_config():
    config = DEFAULT_SHORT_CONFIG
    assert (config.evening_cap, config.theme_cap, config.morning_cap) == (60, 4, 10)
    assert (config.liquidity_days, config.min_average_lots) == (20, 5000.0)
    assert (config.volume_ratio, config.breakout_sessions, config.chips_top) == (
        1.5,
        20,
        20,
    )
    assert (config.market_reserve, config.tier4_reserve) == (0, 0)
    # theme_rising and hot_theme read the candidate pool's defaults.
    assert (config.hot_theme_top, config.theme_rising_top) == (5, 12)
    stored = config.as_json()
    assert stored["version"] == SHORT_POOL_VERSION
    assert stored["spec"] == "docs/spec/short_pool.md"
    assert stored["tiers"] == short_pool.SHORT_SOURCE_TIERS
    assert set(stored) == {"version", "spec", "tiers", *short_pool.CONFIG_KEYS}


def test_the_run_stores_its_config_and_is_written_once(short):
    with short() as db:
        build_short(db)
        run, written = short_pool.compute_evening(db, T)
        again, rewritten = short_pool.compute_evening(db, T)
        count = db.scalar(select(func.count()).select_from(CandidatePoolRun))
    assert written and not rewritten and again.id == run.id and count == 1
    assert run.config_json["min_average_lots"] == 50.0
    assert run.config_json["evening_cap"] == 60
    assert "cluster_count" not in run.config_json


def test_the_dry_run_writes_nothing(short):
    with short() as db:
        build_short(db)
        run, written = short_pool.compute_evening(db, T, write=False)
        count = db.scalar(select(func.count()).select_from(CandidatePoolRun))
    assert not written and run.id is None and count == 0
    assert sum(1 for e in run.unsaved_entries if e.selected) == 7


# --- AC-1: the morning ----------------------------------------------------------


def test_the_morning_adds_the_universes_stocks_named_after_the_evening(short):
    with short() as db:
        w = build_short(db)
        # The candidate pool's evening of T, which the short morning must not read.
        compute_evening(db, T, CONFIG)
        assert compute_short_morning(db, T, CHECKED) == (None, False)
        evening, _ = short_pool.compute_evening(db, T)
        w.news(["Q1"], collected=_utc(T, 22), title="一")
        w.news(["Q1"], collected=_utc(T, 23), title="二")
        w.news(["K3"], collected=_utc(T, 22, 30), title="三")
        w.news(["K4"], collected=_utc(T, 22, 40), title="四")
        w.news(["VU_THIN"], collected=_utc(T, 22), title="五")  # not in the universe
        w.news(["A1"], collected=_utc(T, 22), title="六")  # selected in the evening
        db.commit()
        run, written = compute_short_morning(db, T, CHECKED)
        items = _short_items(db, MORNING)
    assert written and run.version == SHORT_POOL_VERSION
    assert run.base_run_id == evening.id and run.cap == 2
    assert set(items) == {"Q1", "K3", "K4"}
    # morning_cap 2: Q1 (2 news) first, then K3 before K4 (1 news each, by id).
    assert [n for n in ("Q1", "K3", "K4") if items[n].selected] == ["Q1", "K3"]
    assert items["K4"].reject_reason == CAP
    assert _sources(items["Q1"])["morning_news"]["value"]["news_count"] == 2
    assert run.config_json["version"] == SHORT_POOL_VERSION


def test_the_morning_counts_the_evening_toward_the_theme_cap(short):
    """Theme A has 2 selected in the short evening (A1, A2; theme cap 2): A3,
    in the universe and left out in the evening, is named by the morning's
    news and held by the theme cap (decision 7388548195 point 1)."""

    with short() as db:
        w = build_short(db)
        short_pool.compute_evening(db, T)
        w.news(["A3"], collected=_utc(T, 22), title="七")
        db.commit()
        run, written = compute_short_morning(db, T, CHECKED)
        items = _short_items(db, MORNING)
    assert written and set(items) == {"A3"}
    assert (items["A3"].selected, items["A3"].reject_reason) == (False, THEME_CAP)
    assert run.selected_count == 0 and run.summary_json["rejected"] == {THEME_CAP: 1}


# --- the daily step, preopen's runner and the CLI ----------------------------------


def test_the_daily_writes_the_short_pool_after_the_candidate_pool(short, monkeypatch):
    with short() as db:
        build_short(db)
    steps = Steps(monkeypatch)
    monkeypatch.setattr(schedule_runs, "_short_pool_step", REAL_STEP)
    result = pipeline.run_daily(T)
    assert result["status"] == "success"
    assert result["short_pool"]["status"] == "success"
    assert result["short_pool"]["version"] == SHORT_POOL_VERSION
    assert result["short_pool"]["records"] == 7
    # The real step is not a recorded fake: between candidate_pool and
    # premarket_score.
    assert steps.calls[-6:] == [
        "candidate_pool",
        "premarket_score",
        "ai_list_score",
        "ai_list_open_check",
        "ai_short_score",
        "fund_holdings",
    ]
    rows, by_run = runs(short)
    step = by_run[rows[0].id]["short_pool"]
    assert (step.status, step.sequence) == ("success", 18)
    assert by_run[rows[0].id]["candidate_pool"].sequence == 17
    assert "short_pool" in schedule_runs.NON_BLOCKING_STEPS


def test_a_failed_short_pool_is_a_warning(short, monkeypatch, capsys):
    from worker.candidate_pool import run_short_pool

    def broken(*_args, **_kwargs):
        raise RuntimeError("short crash")

    monkeypatch.setattr(short_pool, "evening_entries", broken)
    result = run_short_pool(T)
    assert result["status"] == "failed" and result["version"] == SHORT_POOL_VERSION
    assert "warning: short_pool_v1 evening" in capsys.readouterr().err


def test_the_morning_runner_skips_without_the_short_evening(short):
    from worker.candidate_pool import run_short_morning_pool

    with short() as db:
        build_short(db)
        compute_evening(db, T, CONFIG)
    result = run_short_morning_pool(T, CHECKED)
    assert (result["status"], result["reason"], result["version"]) == (
        "skipped",
        "no_evening_run",
        SHORT_POOL_VERSION,
    )


def test_the_cli_dispatches_both_phases(short, monkeypatch, capsys):
    import worker.cli as cli

    calls = []
    monkeypatch.setattr(
        cli,
        "run_short_pool",
        lambda day, dry_run: calls.append(("evening", day, dry_run))
        or {"status": "success"},
    )
    monkeypatch.setattr(
        cli,
        "run_short_morning_pool",
        lambda day, at, dry_run: calls.append(("morning", day, at, dry_run))
        or {"status": "skipped", "reason": "no_evening_run"},
    )
    monkeypatch.setattr(
        sys, "argv", ["worker.cli", "short-pool", "--date", T.isoformat(), "--dry-run"]
    )
    cli.main()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "worker.cli",
            "short-pool",
            "--date",
            T.isoformat(),
            "--phase",
            "morning",
            "--now",
            f"{(T + timedelta(days=1)).isoformat()}T08:20",
        ],
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 1
    assert calls == [("evening", T, True), ("morning", T, CHECKED, False)]
    monkeypatch.setattr(
        sys,
        "argv",
        ["worker.cli", "short-pool", "--date", T.isoformat(), "--now", "08:20"],
    )
    with pytest.raises(SystemExit) as exited:
        cli.main()
    assert exited.value.code == 2


# --- AC-2: the candidate pool's readers do not see a short_pool_v1 run -------------


def add_short_runs(db, day, instrument_ids, *, morning=True) -> None:
    """A short_pool_v1 evening (and morning) of ``day`` naming ``instrument_ids``,
    computed before the candidate pool's (so a reader by time alone takes it)."""

    phases = [EVENING, MORNING] if morning else [EVENING]
    base = None
    for phase in phases:
        run = CandidatePoolRun(
            trading_date=day,
            version=SHORT_POOL_VERSION,
            phase=phase,
            status="computed",
            cap=60,
            union_count=len(instrument_ids),
            selected_count=len(instrument_ids),
            source_counts_json={"volume_up": len(instrument_ids)},
            summary_json={},
            config_json={"version": SHORT_POOL_VERSION, "min_average_lots": 1.0},
            base_run_id=base,
            computed_at=EVENING_AT - timedelta(hours=1),
        )
        db.add(run)
        db.flush()
        base = run.id
        for rank, instrument_id in enumerate(instrument_ids, start=1):
            db.add(
                CandidatePoolItem(
                    run_id=run.id,
                    trading_date=day,
                    version=SHORT_POOL_VERSION,
                    phase=phase,
                    instrument_id=instrument_id,
                    rank=rank,
                    tier=5,
                    selected=True,
                    source_count=1,
                    sources_json=[
                        {
                            "source": "volume_up",
                            "value": {},
                            "data_date": day.isoformat(),
                            "source_ids": [],
                        }
                    ],
                    themes_json=[{"theme_id": "theme-a", "name": "題材A"}],
                    features_json={},
                )
            )
    db.commit()


def _all_ids(w) -> list[int]:
    return sorted(w.ids.values())


def test_stored_run_reads_only_the_candidate_pool(factory):  # noqa: F811
    with factory() as db:
        w = build(db)
        evening, _ = compute_evening(db, T, CONFIG)
        morning, _ = compute_morning(db, T, CHECKED, CONFIG)
        before = [stored_run(db, T, phase).id for phase in (EVENING, MORNING)]
        add_short_runs(db, T, _all_ids(w))
        after = [stored_run(db, T, phase).id for phase in (EVENING, MORNING)]
        # A day with only a short run has no candidate pool run.
        add_short_runs(db, DAYS[-2], _all_ids(w))
        assert stored_run(db, DAYS[-2], EVENING) is None
    assert before == after == [evening.id, morning.id]


def test_the_api_function_and_the_endpoint_are_unchanged(factory):  # noqa: F811
    client = TestClient(app)
    urls = [
        "/api/candidate-pool",
        f"/api/candidate-pool?date={T.isoformat()}",
        f"/api/candidate-pool?date={T.isoformat()}&include_rejected=true",
        f"/api/candidate-pool?date={DAYS[-2].isoformat()}",
    ]
    with factory() as db:
        w = build(db)
        compute_evening(db, T, CONFIG)
        compute_morning(db, T, CHECKED, CONFIG)
        function_before = candidate_pool.candidate_pool(db, None, include_rejected=True)
    before = [client.get(url).json() for url in urls]
    with factory() as db:
        add_short_runs(db, T, _all_ids(w))
        # A later day with only a short run: not the latest candidate pool day.
        add_short_runs(db, T + timedelta(days=1), _all_ids(w))
        add_short_runs(db, DAYS[-2], _all_ids(w))
        function_after = candidate_pool.candidate_pool(db, None, include_rejected=True)
    after = [client.get(url).json() for url in urls]
    assert function_after == function_before
    assert after == before
    assert before[0]["meta"]["trading_date"] == T.isoformat()


def test_the_candidate_pools_evening_is_computed_beside_a_short_run(factory):  # noqa: F811
    from worker.candidate_pool import run_candidate_pool

    with factory() as db:
        w = build(db)
    before = run_candidate_pool(T, dry_run=True)
    with factory() as db:
        add_short_runs(db, T, _all_ids(w))
    after = run_candidate_pool(T, dry_run=True)
    with factory() as db:
        run, written = compute_evening(db, T, CONFIG)
    assert after == before and before["version"] == "candidate_pool_v2"
    assert written and run.version == "candidate_pool_v2"


def test_the_candidate_pools_morning_reads_its_own_evening(factory):  # noqa: F811
    from worker.candidate_pool import run_morning_pool

    with factory() as db:
        w = build(db)
        w.news(["Z1"], collected=_utc(T, 22), title="一")
        w.news(["A4"], collected=_utc(T, 22), title="二")
        db.commit()
    # Only a short evening: the candidate pool's morning has no evening.
    with factory() as db:
        add_short_runs(db, DAYS[-2], _all_ids(w), morning=False)
    assert run_morning_pool(DAYS[-2], CHECKED)["reason"] == "no_evening_run"
    with factory() as db:
        evening, _ = compute_evening(db, T, CONFIG)
    before = run_morning_pool(T, CHECKED, dry_run=True)
    with factory() as db:
        # The short evening selected every stock, all in theme A: read by
        # mistake, it would leave the morning nothing to add.
        add_short_runs(db, T, _all_ids(w))
    after = run_morning_pool(T, CHECKED, dry_run=True)
    with factory() as db:
        run, written = compute_morning(db, T, CHECKED, CONFIG)
    assert after == before and before["union"] > 0
    assert written and run.base_run_id == evening.id
    assert run.version == "candidate_pool_v2"


def test_the_short_pools_readers_read_only_the_short_pool(short):
    with short() as db:
        w = build_short(db)
        compute_evening(db, T, CONFIG)
        compute_morning(db, T, CHECKED, CONFIG)
        assert stored_run(db, T, EVENING, short_pool.SHORT_POOL_VERSIONS) is None
        run, written = short_pool.compute_evening(db, T)
        assert written and run.version == SHORT_POOL_VERSION
        w.news(["Q1"], collected=_utc(T, 22))
        db.commit()
        morning, _ = compute_short_morning(db, T, CHECKED)
    assert morning.base_run_id == run.id


def test_a_v2_day_is_unchanged_by_the_pool_parameters(factory):  # noqa: F811
    """The tiers, source order and versions the short pool passes default to
    the candidate pool's: a v2 evening is the same as before #1229."""

    with factory() as db:
        build(db)
        run, _ = compute_evening(db, T, CONFIG)
    assert list(run.source_counts_json) == [
        source for source in candidate_pool.SOURCES if source in run.source_counts_json
    ]
    assert run.config_json["tiers"] == candidate_pool.SOURCE_TIERS


def test_the_morning_checks_after_the_evening(short):
    with short() as db:
        build_short(db)
        short_pool.compute_evening(db, T)
        with pytest.raises(candidate_pool.CandidatePoolDataError):
            compute_short_morning(db, T, EVENING_AT)


def test_compute_at_is_before_reading(short, monkeypatch):
    stamps = []

    def stamp():
        stamps.append("now")
        return EVENING_AT

    monkeypatch.setattr(short_pool, "utcnow", stamp)
    original = short_pool.evening_entries

    def entries(*args, **kwargs):
        stamps.append("read")
        return original(*args, **kwargs)

    monkeypatch.setattr(short_pool, "evening_entries", entries)
    with short() as db:
        build_short(db)
        run, _ = short_pool.compute_evening(db, T)
    assert stamps == ["now", "read"] and run.computed_at == EVENING_AT
