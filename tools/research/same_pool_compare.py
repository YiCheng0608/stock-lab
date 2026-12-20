"""Same pool, same slots, same costs: the original AI, pure quant and quant
plus an AI review, selection and entry／exit apart (#1608, #1602 第二批 F).

docs/spec/evidence.md「同池比較：原 AI、純量化、量化加 AI 複核」 registers the
definitions (#1608 決定 7876371620, 7876374732) before anything was run;
nothing here is a command-line option, a change of a definition is a new
``VERSION`` (``definitions_sha256``, pinned by the tests).

The pool of a list date T is the one the AI read: the evening run stored in
``candidate_pool_runs`` (``short_pool_v1`` for the short list, the candidate
pool for the hold list), written once and never changed.  Three groups pick
from it, at most ``TOP`` names a day:

- ``ai`` 原 AI (``live_push``): the champion reading pushed at 08:45
  (``backtest_baseline.live_push_days``／``ai_decision``), ranks 1..5.
- ``quant`` 純量化 (``historical_sim``): the pool's selected tier-5 names (the
  market signals, #1604's rule) in the pool's order, the first five.
- ``review`` 量化加 AI 複核 (``live_push``): the ``quant_review`` reading
  (#1686) that picked from the first ``REVIEW_CANDIDATES`` of those, done
  by the scheduler before D's 09:00 open; none before #1686 runs.

``model_rerun`` is never produced (#1608 Q3): the column stays empty.

A, selection: every group is traded by ``portfolio_research.simulate`` (T+1
open, the K-th session's close, K accounts, #1604's costs, limits, delayed
and delisting exits), against the same pool all of it and TAIEX.  Each
candidate (quant, review) is compared with the original AI on the list dates
both made a decision (paired, the judged view) and as they happened (a day
without a decision holds cash).  B, entry／exit: the same checked AI picks
traded on their levels (``app.tracking.track_path``, ``tracking_v2``, the
scoring's) and at the open／K-th close, both at A's costs; an entry never
reached within K sessions returns 0 (cash).  B is listed, never judged.

Only list dates from ``FORWARD_FIRST`` (the first session after the freeze)
are judged, and only once ``MIN_SESSIONS`` sessions of the curve and
``MIN_MATURED`` matured list dates are there; before is listed.  Read only
(``mode=ro`` + ``query_only``) on a ``tools/ops/copy_db.py`` copy: the
production database (a WAL file, the data directory) is refused, as are
Taipei 21:30–23:30 and less free memory than ``--min-free-gb``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import portfolio_research as pr  # noqa: E402

VERSION = 1
DESIGN = "1608"
TOOL = "same_pool_compare"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1608#issuecomment-7876371620"
)
LIVE_PUSH, HISTORICAL_SIM, MODEL_RERUN = bb.LIVE_PUSH, bb.HISTORICAL_SIM, bb.MODEL_RERUN

# evidence.md 分段: everything here is in the reserve segment.
RESERVE_FIRST = next(s.first for s in bb.SEGMENTS if s.key == "reserve")
# The freeze is this tool's PR merge commit; the forward test starts on the
# first list date on or after this day (the PR merges before it: if not, the
# date moves before the merge, never after).
FORWARD_FIRST = date(2026, 12, 28)
PERIODS = {"before": "凍結前（只列出）", "forward": "向前測試期"}

TOP = bb.TOP  # 5 names a day, every group
REVIEW_CANDIDATES = 10  # the quant list handed to the review (#1686)
MARKET_TIER = 5  # the pool's market signals: #1604's rule
CHAMPION = "champion"
QUANT_REVIEW = "quant_review"
# D's 09:00 Taipei open in the UTC-naive finished_at: the review must be done
# by then to be that morning's decision (#1608 草案 2).
OPEN_UTC = "01:00:00"
DONE_AFTER_OPEN = "done_after_open"

GROUPS = {"ai": "原 AI", "quant": "純量化", "review": "量化加 AI 複核"}
GROUP_SOURCE = {"ai": LIVE_PUSH, "quant": HISTORICAL_SIM, "review": LIVE_PUSH}
LEVEL_GROUPS = ("ai", "review")  # the groups with levels (B)


@dataclass(frozen=True)
class Kind:
    pool: str  # backtest_baseline's pool key
    versions: str  # candidate_pool_runs.version pattern
    holds: tuple[int, ...]
    main: int


KINDS = {
    "short": Kind("short_pool", "short_pool_%", (1, 3, 5), 5),
    "hold": Kind("candidate_pool", "candidate_pool_%", (5, 10, 20), 20),
}
KIND_NAMES = {"short": "短線", "hold": "持有"}

# Judged pairs (candidate, current practice); the third is listed only.
PAIRS = (("quant", "ai"), ("review", "ai"))
LISTED_PAIRS = (("review", "quant"),)
ALL_THREE = "all3"

COMPARISONS = 4  # 2 candidates × 2 lists
T_MIN = 2.50  # Bonferroni: 1 − Φ(z) = 0.025 ÷ 4, z = 2.498 → 2.50
DRAWDOWN_MARGIN = 0.05  # not more than 5 points deeper than the AI's
MIN_SESSIONS = 60  # evidence.md 前瞻監測與下架: 60 sessions
MIN_MATURED = 60
INSUFFICIENT = "樣本不足、繼續累積"
REPLACE = "替換"
SIDE_BY_SIDE = "並列觀察"
KEEP = "不換"
VERDICTS = (INSUFFICIENT, REPLACE, SIDE_BY_SIDE, KEEP)

UNFILLED_REASONS = ("not_filled_by_horizon", "gap_above_target", "gap_below_invalid")

# The panel: the bars from LOAD_DAYS before the first stored pool (the rebuilt
# pool's 241 sessions), adjusted with the capital reduction stops (#1604's).
LOAD_DAYS = bb.LOAD_DAYS
CAPITAL_REDUCTION = True

# The stored pool, word for word (PR #1688 review 必修 1): the evening run of
# the list kind's versions, the latest id when two were stored on one day,
# its selected items in the pool's order.
RUNS_SQL = (
    "select id, trading_date, version, status from candidate_pool_runs "
    "where version like ? and phase = 'evening' order by trading_date, id"
)
ITEMS_SQL = (
    "select instrument_id, rank, tier from candidate_pool_items "
    "where run_id = ? and selected = 1 order by rank, instrument_id"
)
POOL_RULES = {
    "same_day": "the latest run id of the day wins",
    "benchmark": "the champion reading's input candidates by (exchange, symbol); "
    "on a day without one, the stored evening run's selected items",
    "quant": "the selected items of MARKET_TIER, by rank (no rank last), first TOP",
    "review_candidates": "the same order, first REVIEW_CANDIDATES",
    "ai_picks": "ai_list_picks of the reading, rank 1..TOP",
}


def _source_sha256(function: Callable) -> str:
    return hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _module_name(function: Callable) -> str:
    """The function's module, ``TOOL`` for this file's own: run as a
    command it is ``__main__``, imported (the tests) ``same_pool_compare``,
    and the hash must be the same both ways (#1608 實跑)."""

    module = function.__module__
    return TOOL if module == "__main__" else module


def imported_functions() -> list[Callable]:
    """The code the groups, the engine, the level trades and the verdicts
    run, by source: the imported tools' versions do not step with their
    edits (as ``round59_research``, PR #1629 review 必修 2; PR #1688 review
    必修 1).  This tool's own functions are in too."""

    from app import ai_list_score as score
    from app import candidate_pool as cp
    from app import tracking
    from worker import pipeline

    er = lib._load("exit_research")
    report = lib.research_report()
    return [
        bb._tables, bb.reading_status, bb.live_push_days, bb.variant_span,
        bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.trade_return,
        bb.evaluate_block, bb.excess_block, bb.trade_block, bb.by_regime,
        bb.regimes_by_day, bb.regime_of, bb.rebuild_day, bb.slim,
        bb.selected_ids, bb.short_entries, bb.pool_context, bb.liquid_of,
        bb.ratios_of, bb.bars_of, bb._merge, bb._with_themes,
        cp.select_entries, cp.stock_features,
        pr.simulate, pr.daily_returns, pr.max_drawdown, pr.buy_units,
        pr.sale_proceeds, pr._sell, pr.load_market, pr.load_reductions,
        pr.Market,
        er.daily_limit, er.price_limits,
        report.benchmark_bars, report.load_actions, report.load_exclusions,
        lib._series, lib._load_chips, lib.t_stat,
        tracking.track_path, tracking.settle, tracking.buy_fill_with_slippage,
        tracking.sell_fill_with_slippage, tracking._gap_skip,
        score.ai_track_levels, score.levels_passed,
        pipeline._tracking_inputs, pipeline._corporate_action_factor,
        pipeline._suspension_events, pipeline._suspension_gap_in,
        pipeline._track_bar,
        stored_pools, quant_names, review_status, review_days, _instrument_ids,
        reading_picks, reading_pool, list_days, decided, curves, block_of,
        verdict, duplicate_holds, levels_return, level_trade, entry_exit,
        effect_block, day_counts, _hold_part, run,
    ]  # fmt: skip


def definitions() -> dict[str, Any]:
    """Everything the comparison is defined by (``definitions_sha256``)."""

    from app import tracking

    er = lib._load("exit_research")
    return {
        "version": VERSION,
        "design": DESIGN,
        "groups": {
            key: {"name": GROUPS[key], "source_kind": GROUP_SOURCE[key]}
            for key in GROUPS
        },
        "roles": {"ai": CHAMPION, "review": QUANT_REVIEW},
        "deadlines_utc": {"ai": bb.PUSH_UTC, "review": OPEN_UTC},
        "top": TOP,
        "review_candidates": REVIEW_CANDIDATES,
        "market_tier": MARKET_TIER,
        "kinds": {
            key: {
                "pool": kind.pool,
                "versions": kind.versions,
                "holds": list(kind.holds),
                "main": kind.main,
            }
            for key, kind in KINDS.items()
        },
        "reserve_first": RESERVE_FIRST.isoformat(),
        "forward_first": FORWARD_FIRST.isoformat(),
        "pairs": [list(pair) for pair in PAIRS],
        "listed_pairs": [list(pair) for pair in LISTED_PAIRS],
        "comparisons": COMPARISONS,
        "t_min": T_MIN,
        "drawdown_margin": DRAWDOWN_MARGIN,
        "min_sessions": MIN_SESSIONS,
        "min_matured": MIN_MATURED,
        "verdicts": list(VERDICTS),
        "slippage": pr.SLIPPAGE,
        "fee": pr.FEE,
        "tax": pr.TAX,
        "tracking_rules": "tracking_v2",
        "unfilled_reasons": list(UNFILLED_REASONS),
        "tracking": {
            "rules": tracking.TRACKING_RULES_V2,
            "window_sessions": tracking.TRACKING_WINDOW_SESSIONS,
            "slippage_bps": tracking.EXECUTION_SLIPPAGE_BPS,
        },
        "load": {"days": LOAD_DAYS, "capital_reduction": CAPITAL_REDUCTION},
        # evidence.md 開頭「還原」
        "adjust": {
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],  # exit_research.daily_limit by the bar's date (#922)
        "bar_exclusions": _exclusions_sha256(),
        "regimes": bb.REGIMES,
        "tools": {"backtest_baseline": bb.VERSION, "portfolio_research": pr.VERSION},
        "pool": {"runs": RUNS_SQL, "items": ITEMS_SQL, "rules": POOL_RULES},
        "code": {
            f"{_module_name(function)}.{function.__qualname__}": _source_sha256(
                function
            )
            for function in imported_functions()
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def round_trip_bps() -> dict[str, float]:
    """The engine's costs: fee twice and tax (58.5 bps) plus 5 bps a side."""

    fees = (2 * pr.FEE + pr.TAX) * 10_000
    slips = 2 * pr.SLIPPAGE * 10_000
    return {
        "fee_and_tax_bps": round(fees, 4),
        "slippage_bps": round(slips, 4),
        "total_bps": round(fees + slips, 4),
    }


# --- refusals --------------------------------------------------------------------


def copy_problem(db: Path) -> str | None:
    """Why ``db`` is not a ``copy_db.py`` copy, or None.

    ``copy_db.py`` switches its copy to a rollback journal; the production
    database is in WAL mode (SQLite header bytes 18 and 19 are 2).  The
    paths of the production data are refused by ``exit_research.refusals``.
    """

    try:
        with db.open("rb") as handle:
            header = handle.read(20)
    except OSError as error:
        return f"{db} cannot be read: {error}"
    if len(header) < 20 or not header.startswith(b"SQLite format 3\x00"):
        return f"{db} is not a SQLite database"
    if header[18] == 2 or header[19] == 2:
        return (
            f"{db} is in WAL mode: not a copy_db.py copy (the production database is)"
        )
    return None


def table_problem(db: Path) -> str | None:
    con = lib.connect_read_only(db)
    try:
        tables = bb._tables(con)
    finally:
        con.close()
    missing = sorted(
        {"ai_list_readings", "ai_list_picks", "candidate_pool_runs"} - tables
    )
    if missing:
        return f"{db} has no {', '.join(missing)}: read a production copy"
    return None


def refusals(db: Path, min_free_gb: float) -> list[str]:
    problems = lib._load("exit_research").refusals(db, min_free_gb)
    if problems or not db.is_file():
        return problems
    problem = copy_problem(db) or table_problem(db)
    return [problem] if problem else []


# --- what each group picked --------------------------------------------------------


@dataclass
class StoredPool:
    run_id: int
    version: str
    status: str
    selected: list[tuple[int, int | None, int]]  # (instrument, rank, tier)


def stored_pools(con, kind: str) -> dict[date, StoredPool]:
    """{T: the evening run stored for T} of the list kind's pool versions;
    the latest run when two versions were stored the same day."""

    out: dict[date, StoredPool] = {}
    rows = con.execute(RUNS_SQL, (KINDS[kind].versions,)).fetchall()
    for run_id, day, version, status in rows:
        items = con.execute(ITEMS_SQL, (run_id,)).fetchall()
        out[date.fromisoformat(str(day)[:10])] = StoredPool(
            run_id, version, status, [(int(i), r, int(t)) for i, r, t in items]
        )
    return out


def quant_names(pool: StoredPool, count: int = TOP) -> list[int]:
    """The pool's selected tier-5 names in the pool's order: the first ``count``.

    The pure quant group takes ``TOP``; the review is handed
    ``REVIEW_CANDIDATES`` (#1686 reads the same definition).
    """

    market = [
        (rank if rank is not None else 10**9, iid)
        for iid, rank, tier in pool.selected
        if tier == MARKET_TIER
    ]
    return [iid for _rank, iid in sorted(market)][:count]


def review_status(
    status: str,
    has_input: bool,
    trigger: str | None,
    finished_at: str | None,
    session_date: str,
) -> str:
    """``backtest_baseline.reading_status`` with D's 09:00 open as the deadline:
    the review is never pushed, it must be done before the open it trades."""

    found = bb.reading_status(status, has_input, trigger, finished_at, session_date)
    if found != "done_after_push":
        return found
    deadline = f"{session_date} {OPEN_UTC}"
    if trigger == "scheduler" and finished_at is not None and finished_at < deadline:
        return "done"
    return DONE_AFTER_OPEN


def review_days(con) -> dict[tuple[str, str], dict[str, Any]]:
    """``backtest_baseline.live_push_days`` for the ``quant_review`` role."""

    out: dict[tuple[str, str], dict[str, Any]] = {}
    rows = con.execute(
        "select r.id, r.list_kind, r.list_date, r.session_date, r.status, "
        "r.prompt_version, r.llm_model, r.input_json is not null, r.trigger, "
        "r.finished_at from ai_list_readings r where r.role = ? "
        "order by r.list_date, r.list_kind, r.sequence, r.id",
        (QUANT_REVIEW,),
    )
    for row in rows:
        reading_id, kind, list_date, session_date, raw, prompt, model = row[:7]
        has_input, trigger, finished_at = row[7:]
        status = review_status(
            raw, bool(has_input), trigger, finished_at, str(session_date)
        )
        entry = out.setdefault(
            (kind, str(list_date)),
            {"list_kind": kind, "list_date": str(list_date), "statuses": [],
             "reading": None},
        )  # fmt: skip
        entry["statuses"].append(status)
        if status == "done" and entry["reading"] is None:
            entry["reading"] = {
                "id": reading_id,
                "session_date": str(session_date),
                "prompt_version": prompt,
                "llm_model": model,
            }
    return out


@dataclass
class ListDay:
    """One list date of one list kind: what each group decided."""

    day: date
    pool: list[int] | None  # the same pool, all of it (the benchmark)
    names: dict[str, list[int] | None]  # None: no decision that day
    status: dict[str, str]
    levels: dict[str, dict[int, Any]] = field(default_factory=dict)
    readings: dict[str, int] = field(default_factory=dict)
    not_in_pool: dict[str, int] = field(default_factory=dict)


def _instrument_ids(con, candidates: Sequence[Mapping[str, Any]]) -> list[int]:
    """The input's candidates by ``(exchange, symbol)``, as
    ``worker.ai_short_score.pool_ids``: the same code elsewhere is another."""

    wanted = [
        (item.get("exchange"), item.get("symbol"))
        for item in candidates
        if item.get("exchange") and item.get("symbol")
    ]
    out = []
    for exchange, symbol in wanted:
        row = con.execute(
            "select id from instruments where exchange = ? and symbol = ?",
            (exchange, symbol),
        ).fetchone()
        if row is not None and row[0] not in out:
            out.append(int(row[0]))
    return out


def reading_picks(con, reading_id: int) -> tuple[list[int], dict[int, Any]]:
    """Ranks 1..``TOP`` of a reading and their checked levels."""

    names, levels = [], {}
    for iid, rank, display in con.execute(
        "select instrument_id, rank, display_levels_json from ai_list_picks "
        "where reading_id = ? order by rank",
        (reading_id,),
    ):
        if rank is None or rank > TOP:
            continue
        names.append(int(iid))
        levels[int(iid)] = json.loads(display) if isinstance(display, str) else display
    return names, levels


def reading_pool(con, reading_id: int) -> list[int] | None:
    row = con.execute(
        "select input_json from ai_list_readings where id = ?", (reading_id,)
    ).fetchone()
    if row is None or row[0] is None:
        return None
    payload = json.loads(row[0]) if isinstance(row[0], str) else row[0]
    candidates = (payload or {}).get("candidates") or []
    return _instrument_ids(con, candidates) or None


def list_days(
    con, kind: str, sessions: Sequence[date], last_session: date
) -> tuple[list[ListDay], list[str]]:
    """Every list date T of ``kind`` from its first stored pool, bought on a
    session the data has; and the reserve list dates with no stored pool."""

    pools = stored_pools(con, kind)
    live = bb.live_push_days(con)
    reviews = review_days(con)
    roles = {"ai": live, "review": reviews}
    no_pool = [
        day.isoformat()
        for day in sessions
        if RESERVE_FIRST <= day < last_session and day not in pools
    ]
    if not pools:
        return [], no_pool
    first = min(pools)
    out = []
    for day in sessions:
        if day < first or day < RESERVE_FIRST or day >= last_session:
            continue
        key = (kind, day.isoformat())
        item = ListDay(day, None, {}, {})
        pool = pools.get(day)
        if pool is None:
            item.names["quant"], item.status["quant"] = None, "no_pool"
        else:
            item.names["quant"] = quant_names(pool)
            item.status["quant"] = pool.status
        for group, found in roles.items():
            entry = found.get(key)
            reading = None if entry is None else entry.get("reading")
            if reading is None:
                item.names[group] = None
                item.status[group] = (
                    "/".join(entry["statuses"]) if entry else "no_reading"
                )
                continue
            names, levels = reading_picks(con, reading["id"])
            item.names[group], item.levels[group] = names, levels
            item.status[group] = "done" if names else "empty"
            item.readings[group] = reading["id"]
        ai_id = item.readings.get("ai")
        if ai_id is not None:
            item.pool = reading_pool(con, ai_id)
        if item.pool is None and pool is not None:
            item.pool = [iid for iid, _rank, _tier in pool.selected]
        if item.pool is not None:
            members = set(item.pool)
            for group in GROUPS:
                names = item.names.get(group) or []
                missing = sum(1 for iid in names if iid not in members)
                if missing:
                    item.not_in_pool[group] = missing
        out.append(item)
    return out, no_pool


# --- A: selection, the same engine for every group ---------------------------------


def decided(item: ListDay, groups: Sequence[str]) -> bool:
    return all(item.names.get(group) is not None for group in groups)


@dataclass
class Curve:
    """The groups' curves of one list kind, period, K and set of list dates."""

    dates: list[date]
    taiex: list[float | None]
    regimes: list[str]
    variants: dict[str, bb.Variant]
    positions: dict[str, list[Any]]
    kept: list[date]


def curves(
    market,
    quote,
    ended,
    days: Sequence[ListDay],
    hold: int,
    end: int,
    regimes_at: Mapping[date, str],
    groups: Sequence[str],
    only_when: Sequence[str] | None,
    kind: str,
) -> Curve | None:
    """Every group of ``groups`` (and the pool, all of it) traded on the same
    sessions; with ``only_when`` a list date is traded only if those groups
    all decided (the paired view), else each group trades its own days."""

    panel = market.panel
    position = {day: k for k, day in enumerate(panel.sessions)}
    by_at = {position[item.day]: item for item in days if item.day in position}
    span = bb.variant_span(sorted(by_at), end, hold)
    if span is None:
        return None
    kept, first, last = span
    chosen = [at for at in kept if only_when is None or decided(by_at[at], only_when)]
    dates = list(panel.sessions[first : last + 1])
    taiex: list[float | None] = []
    for s in range(first, last + 1):
        now = panel.index_close.get(panel.sessions[s])
        before = panel.index_close.get(panel.sessions[s - 1])
        taiex.append(now / before - 1.0 if now and before and before > 0 else None)
    regimes = [
        regimes_at.get(panel.sessions[s - 1], "unknown") for s in range(first, last + 1)
    ]
    variants, positions = {}, {}
    for key in (*groups, "pool"):
        counts: Counter = Counter()
        raw = {}
        for at in chosen:
            names = by_at[at].pool if key == "pool" else by_at[at].names.get(key)
            if names is not None:
                raw[at + 1] = list(names)
        picks = bb.tradable_picks(raw, ended, counts)
        top = None if key == "pool" else TOP
        simulation = pr.simulate(picks, quote, first, last, hold, top)
        variants[key] = bb.Variant(
            KINDS[kind].pool,
            hold,
            key,
            pr.daily_returns(simulation.equity),
            [(p.bought - first, bb.trade_return(p)) for p in simulation.positions],
            {**dict(simulation.counts), **dict(counts)},
        )
        positions[key] = simulation.positions
    return Curve(
        dates,
        taiex,
        regimes,
        variants,
        positions,
        [panel.sessions[at] for at in chosen],
    )


def block_of(curve: Curve, key: str, versus: Sequence[str]) -> dict[str, Any]:
    """``backtest_baseline.evaluate_block`` against the pool, TAIEX and the
    groups of ``versus``, plus the mean daily return and the regimes."""

    variant = curve.variants[key]
    marks: dict[str, Sequence[float | None]] = {"taiex": curve.taiex}
    if key != "pool":
        marks["pool"] = curve.variants["pool"].returns
    for other in versus:
        marks[other] = curve.variants[other].returns
    rows = list(range(len(curve.dates)))
    block = bb.evaluate_block(variant, rows, marks)
    block["daily_mean"] = statistics.fmean(variant.returns) if variant.returns else None
    block["regimes"] = bb.by_regime(variant, curve.regimes, marks)
    block["counts"] = dict(variant.counts)
    return block


def verdict(
    candidate: Mapping[str, Any], current: Mapping[str, Any], matured: int
) -> str:
    """#1608 草案 5 (決定 7876371620 補充 2): the judged pair on the forward
    test, main K, paired list dates."""

    if candidate.get("days", 0) < MIN_SESSIONS or matured < MIN_MATURED:
        return INSUFFICIENT
    versus = candidate.get("vs_ai") or {}
    mean, t = versus.get("daily_mean"), versus.get("t")
    absolute = candidate.get("daily_mean")
    if mean is None or absolute is None or mean <= 0 or absolute <= 0:
        return KEEP
    mine, theirs = candidate.get("max_drawdown"), current.get("max_drawdown")
    # "not 5 points deeper or more": exactly 5 points deeper fails
    shallow = (
        mine is not None and theirs is not None and mine > theirs - DRAWDOWN_MARGIN
    )
    if t is not None and t >= T_MIN and shallow:
        return REPLACE
    return SIDE_BY_SIDE


def duplicate_holds(positions: Sequence[Any]) -> int:
    """Buys of a name another account still held at that open (kept, listed)."""

    count = 0
    for p in positions:
        for other in positions:
            if other is p or other.instrument_id != p.instrument_id:
                continue
            if other.bought >= p.bought:
                continue
            still = other.sold is None or other.sold > p.bought
            if other.sold == p.bought and other.how == "close":
                still = True  # sold at that session's close: held at its open
            if still:
                count += 1
                break
    return count


# --- B: entry and exit, the AI's levels against the open／K-th close ---------------


def levels_return(path, hold: int) -> float | None:
    """A filled ``tracking_v2`` path repriced at the engine's costs: the fill
    and the exit back on T's basis without the tracking slippage, then
    ``portfolio_research``'s slippage, fee and tax (the same as A)."""

    from app import tracking

    slip = tracking.EXECUTION_SLIPPAGE_BPS / 10_000.0
    if path.execution_price is None:
        return None
    entry = path.execution_price / (1.0 + slip) / (path.execution_factor or 1.0)
    early = path.outcome_session_no is not None and path.outcome_session_no <= hold
    if early and path.outcome_price is not None:
        exit_ = path.outcome_price / (1.0 - slip) / (path.outcome_factor or 1.0)
    else:
        exit_ = (path.sessions[hold - 1].adjusted or {}).get("close")
    if exit_ is None or entry <= 0:
        return None
    paid = entry * (1.0 + pr.SLIPPAGE) * (1.0 + pr.FEE)
    got = exit_ * (1.0 - pr.SLIPPAGE) * (1.0 - pr.FEE - pr.TAX)
    return got / paid - 1.0


def level_trade(display: Mapping[str, Any], tracked: Sequence[Any], hold: int):
    """(state, net return): ``filled``, ``unfilled`` (0: cash) or a missing
    reason, on the first ``hold`` stored sessions after T."""

    from app import ai_list_score as score
    from app import tracking

    window = list(tracked[:hold])
    if not window:
        return "missing_bar", None
    path = tracking.track_path(
        score.ai_track_levels(display), window, rules=tracking.TRACKING_RULES_V2
    )
    settled = tracking.settle(path, hold)
    if settled["comparable"]:
        value = levels_return(path, hold)
        return ("filled", value) if value is not None else ("no_price", None)
    reason = settled.get("incomparable_reason")
    if settled.get("execution_date") is None and reason in UNFILLED_REASONS:
        return "unfilled", 0.0
    if path.ambiguous:
        return "ambiguous", None
    return "incomparable", None


def entry_exit(
    db,
    days: Sequence[ListDay],
    group: str,
    hold: int,
    sessions: Sequence[date],
    unified: Mapping[tuple[date, int], float | None],
    counts: Counter,
) -> list[dict[str, Any]]:
    """B's pairs of one group: each checked pick on its levels and at the
    open／K-th close (``unified``: A's trade of that name and list date)."""

    from app import ai_list_score as score
    from worker import pipeline

    position = {day: k for k, day in enumerate(sessions)}
    rows = []
    for item in days:
        names = item.names.get(group)
        if not names:
            continue
        at = position[item.day]
        if at + hold >= len(sessions):
            counts["immature"] += len(names)
            continue
        for iid in names:
            display = item.levels.get(group, {}).get(iid)
            if not score.levels_passed(display):
                counts["levels_check_failed"] += 1
                continue
            _bars, tracked = pipeline._tracking_inputs(
                db, iid, item.day, evaluation_cutoff=sessions[at + hold]
            )
            state, value = level_trade(display, tracked, hold)
            counts[state] += 1
            base = unified.get((item.day, iid))
            if value is None:
                continue
            if base is None:
                counts["no_open_trade"] += 1
                continue
            rows.append(
                {
                    "list_date": item.day,
                    "instrument_id": iid,
                    "state": state,
                    "levels": value,
                    "unified": base,
                    "effect": value - base,
                }
            )
    return rows


def effect_block(rows: Sequence[Mapping[str, Any]], hold: int) -> dict[str, Any]:
    """The per-list-date mean of (levels − open／K-th close), and its t with
    ``overlap = K``; the filled-only version and the unfilled share."""

    def series(chosen):
        by_day: dict[date, list[float]] = {}
        for row in chosen:
            by_day.setdefault(row["list_date"], []).append(row["effect"])
        return [statistics.fmean(v) for _d, v in sorted(by_day.items())]

    def stats(chosen):
        values = series(chosen)
        return {
            "pairs": len(chosen),
            "list_dates": len(values),
            "mean": statistics.fmean(values) if values else None,
            "t": lib.t_stat(values, overlap=hold),
            "levels_mean": statistics.fmean([r["levels"] for r in chosen])
            if chosen
            else None,
            "unified_mean": statistics.fmean([r["unified"] for r in chosen])
            if chosen
            else None,
        }

    filled = [row for row in rows if row["state"] == "filled"]
    unfilled = sum(1 for row in rows if row["state"] == "unfilled")
    return {
        "all": stats(rows),
        "filled_only": stats(filled),
        "unfilled": unfilled,
        "unfilled_share": unfilled / len(rows) if rows else None,
    }


# --- the run ---------------------------------------------------------------------


def day_counts(days: Sequence[ListDay], group: str) -> dict[str, Any]:
    """空手 and 缺漏 of one group by list date."""

    statuses: Counter = Counter()
    empty = short = slots = not_in_pool = 0
    for item in days:
        names = item.names.get(group)
        if names is None:
            statuses[item.status.get(group, "no_reading")] += 1
            continue
        if not names:
            empty += 1
        elif len(names) < TOP:
            short += 1
            slots += TOP - len(names)
        not_in_pool += item.not_in_pool.get(group, 0)
    return {
        "list_dates": len(days),
        "decided": len(days) - sum(statuses.values()),
        "no_decision": dict(statuses),
        "empty_days": empty,
        "short_days": short,
        "missing_slots": slots,
        "not_in_pool": not_in_pool,
    }


def rebuilt_overlap(
    panel, taiex_days: Sequence[date], days_by_kind, db_path: Path
) -> dict[str, Any]:
    """#1608 決定 Q1: #1604's rebuilt top 5 against the stored pool (listed)."""

    from app import candidate_pool as cp

    session, engine = bb.orm_session(db_path)
    out: dict[str, Any] = {}
    try:
        at_of = {day: k for k, day in enumerate(taiex_days)}
        history = cp.DEFAULT_CONFIG.history_sessions
        rebuilt: dict[date, Any] = {}
        for kind, days in days_by_kind.items():
            in_pool = in_quant = total = dates = 0
            for item in days:
                pool_names = item.names.get("quant")
                at = at_of.get(item.day)
                if pool_names is None or at is None or at + 1 < history:
                    continue
                if item.day not in rebuilt:
                    rebuilt[item.day] = bb.slim(
                        bb.rebuild_day(panel, taiex_days, at, session)
                    )
                rebuilt_day = rebuilt[item.day]
                picks = rebuilt_day.short if kind == "short" else rebuilt_day.candidate
                top = bb.selected_ids(picks)[:TOP]
                stored = set(item.pool or [])
                dates += 1
                total += len(top)
                in_pool += sum(1 for iid in top if iid in stored)
                in_quant += sum(1 for iid in top if iid in set(pool_names))
            out[kind] = {
                "list_dates": dates,
                "rebuilt_names": total,
                "in_stored_pool": in_pool,
                "in_stored_pool_share": in_pool / total if total else None,
                "in_quant_top": in_quant,
                "in_quant_top_share": in_quant / total if total else None,
            }
    finally:
        session.close()
        engine.dispose()
    return out


def run(
    db: Path,
    out: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    con = lib.connect_read_only(db)
    try:
        first_pool = con.execute(
            "select min(trading_date) from candidate_pool_runs where phase = 'evening'"
        ).fetchone()[0]
    finally:
        con.close()
    if first_pool is None:
        raise SystemExit("no stored pool in the copy")
    start = min(date.fromisoformat(str(first_pool)[:10]), RESERVE_FIRST)
    market = pr.load_market(
        db,
        start - timedelta(days=LOAD_DAYS),
        out / "raw",
        capital_reduction=CAPITAL_REDUCTION,
    )
    panel = market.panel
    sessions = list(panel.sessions)
    taiex_days = [day for day in sessions if day in panel.index_close]
    con = lib.connect_read_only(db)
    try:
        statuses = dict(con.execute("select id, status from instruments"))
        days_by_kind, no_pool = {}, {}
        for kind in KINDS:
            days_by_kind[kind], no_pool[kind] = list_days(
                con, kind, taiex_days, sessions[-1]
            )
    finally:
        con.close()
    progress(f"list dates: { {k: len(v) for k, v in days_by_kind.items()} }")
    ended = bb.last_bars(panel, statuses)
    quote = bb.exit_quote(market, ended)
    regimes_at = bb.regimes_by_day(panel)
    end = len(sessions) - 1
    session, engine = bb.orm_session(db)
    kinds_out: dict[str, Any] = {}
    pick_rows: list[dict[str, Any]] = []
    trade_rows: list[dict[str, Any]] = []
    count_rows: list[dict[str, Any]] = []
    try:
        for kind, spec in KINDS.items():
            days = days_by_kind[kind]
            periods: dict[str, Any] = {}
            for period in PERIODS:
                mine = [
                    item
                    for item in days
                    if (item.day >= FORWARD_FIRST) == (period == "forward")
                ]
                part: dict[str, Any] = {
                    "list_dates": len(mine),
                    "first_list_date": mine[0].day.isoformat() if mine else None,
                    "last_list_date": mine[-1].day.isoformat() if mine else None,
                    "groups": {group: day_counts(mine, group) for group in GROUPS},
                    "holds": {},
                }
                for hold in spec.holds:
                    entry = _hold_part(
                        market, quote, ended, mine, hold, end, regimes_at, kind,
                        spec, period, session, sessions, trade_rows,
                    )  # fmt: skip
                    if entry is not None:
                        part["holds"][str(hold)] = entry
                if period == "forward" and str(spec.main) not in part["holds"]:
                    part["holds"][str(spec.main)] = unmatured(spec.main)
                periods[period] = part
                for group in GROUPS:
                    for key, value in part["groups"][group].items():
                        if isinstance(value, dict):
                            for sub, number in value.items():
                                count_rows.append(
                                    {"kind": kind, "period": period, "group": group,
                                     "key": f"{key}:{sub}", "value": number}
                                )  # fmt: skip
                        else:
                            count_rows.append(
                                {"kind": kind, "period": period, "group": group,
                                 "key": key, "value": value}
                            )  # fmt: skip
                main = part["holds"].get(str(spec.main), {})
                for group, data in main.get("counts", {}).items():
                    for key, value in data.items():
                        count_rows.append(
                            {"kind": kind, "period": period, "group": group,
                             "key": f"K{spec.main}:{key}", "value": value}
                        )  # fmt: skip
            for item in days:
                period = "forward" if item.day >= FORWARD_FIRST else "before"
                for group in GROUPS:
                    names = item.names.get(group)
                    for rank, iid in enumerate(names or [], start=1):
                        exchange, symbol, _name = panel.symbols.get(iid, ("", "", ""))
                        pick_rows.append(
                            {
                                "kind": kind,
                                "period": period,
                                "list_date": item.day.isoformat(),
                                "group": group,
                                "source_kind": GROUP_SOURCE[group],
                                "model_rerun": "",
                                "reading_id": item.readings.get(group, ""),
                                "rank": rank,
                                "exchange": exchange,
                                "symbol": symbol,
                                "status": item.status.get(group),
                            }
                        )
                    if names is None or not names:
                        pick_rows.append(
                            {
                                "kind": kind,
                                "period": period,
                                "list_date": item.day.isoformat(),
                                "group": group,
                                "source_kind": GROUP_SOURCE[group],
                                "model_rerun": "",
                                "reading_id": item.readings.get(group, ""),
                                "rank": "",
                                "exchange": "",
                                "symbol": "",
                                "status": item.status.get(group),
                            }
                        )
            kinds_out[kind] = {
                "name": KIND_NAMES[kind],
                "pool": spec.pool,
                "main": spec.main,
                "no_stored_pool": no_pool[kind],
                "periods": periods,
            }
            progress(f"{kind}: done")
    finally:
        session.close()
        engine.dispose()
    result = {
        "version": VERSION,
        "design": DESIGN,
        "tool": TOOL,
        "decision": DECISION,
        "command": command,
        "copy": pr.copy_facts(db),
        "definitions": definitions(),
        "definitions_sha256": definitions_sha256(),
        "costs": round_trip_bps(),
        "forward_first": FORWARD_FIRST.isoformat(),
        "rebuilt_overlap": {"status": "pending"},
        "kinds": kinds_out,
    }

    def finish() -> None:
        result["elapsed_seconds"] = round(time.monotonic() - started, 1)
        peak = lib._load("backtest_research").peak_memory_gb()
        result["peak_memory_gb"] = None if peak is None else round(peak, 2)
        write_outputs(out, result, pick_rows, trade_rows, count_rows)

    # The comparison is written first: the rebuilt pools are a listed check
    # only, and a failure there must not lose it (PR #1688 review 建議 2).
    finish()
    tick = time.monotonic()
    try:
        result["rebuilt_overlap"] = rebuilt_overlap(panel, taiex_days, days_by_kind, db)
    except Exception as error:  # noqa: BLE001 - listed only, recorded
        result["rebuilt_overlap"] = {"status": "failed", "error": repr(error)}
    progress(f"rebuilt overlap: {time.monotonic() - tick:.1f}s")
    finish()
    return result


def unmatured(hold: int) -> dict[str, Any]:
    """The forward test's main K before its first matured list date: no
    curve, and both judged pairs 樣本不足 (PR #1688 review 必修 2)."""

    return {
        "matured": False,
        "sessions": 0,
        "pairs": {
            f"{candidate}_vs_{current}": {
                "candidate": candidate,
                "current": current,
                "judged": True,
                "matured_list_dates": 0,
                "first_list_date": None,
                "last_list_date": None,
                "verdict": INSUFFICIENT,
            }
            for candidate, current in PAIRS
        },
    }


def _hold_part(
    market, quote, ended, mine, hold, end, regimes_at, kind, spec, period, db,
    sessions, trade_rows,
) -> dict[str, Any] | None:  # fmt: skip
    """One list kind, period and K: the actual view, the judged pairs, the
    listed pair, the three groups together and (main K) entry／exit."""

    groups = tuple(GROUPS)
    actual = curves(
        market, quote, ended, mine, hold, end, regimes_at, groups, None, kind
    )
    if actual is None:
        return None
    entry: dict[str, Any] = {
        "first_session": actual.dates[0].isoformat(),
        "last_session": actual.dates[-1].isoformat(),
        "sessions": len(actual.dates),
        "actual": {
            key: block_of(actual, key, ["ai"] if key in ("quant", "review") else [])
            for key in (*groups, "pool")
        },
        "pairs": {},
        "counts": {},
        # list dates of the curve each group decided (0: no record yet)
        "decided": {
            group: sum(
                1
                for item in mine
                if item.day in set(actual.kept) and item.names.get(group) is not None
            )
            for group in groups
        },
    }
    # A: every trade of the actual view (the paired views trade a subset)
    for group in groups:
        for p in actual.positions[group]:
            trade_rows.append(
                {
                    "part": "A",
                    "kind": kind,
                    "period": period,
                    "view": "actual",
                    "group": group,
                    "hold": hold,
                    "list_date": sessions[p.bought - 1].isoformat(),
                    "instrument_id": p.instrument_id,
                    "state": p.how or "unsold",
                    "buy_date": sessions[p.bought].isoformat(),
                    "sell_date": "" if p.sold is None else sessions[p.sold].isoformat(),
                    "return": bb.trade_return(p),
                }
            )
    for group in groups:
        entry["counts"][group] = {
            **{
                name: actual.variants[group].counts.get(name, 0)
                for name in ("bought", "limit_up", "not_tradable", "gone_before_buy")
            },
            "delayed_sales": sum(
                1 for p in actual.positions[group] if p.how == "delayed"
            ),
            "duplicate_holds": duplicate_holds(actual.positions[group]),
        }
    for candidate, current in (*PAIRS, *LISTED_PAIRS):
        paired = curves(
            market, quote, ended, mine, hold, end, regimes_at,
            (candidate, current), (candidate, current), kind,
        )  # fmt: skip
        if paired is None:
            continue
        judged = (candidate, current) in PAIRS
        pair: dict[str, Any] = {
            "candidate": candidate,
            "current": current,
            "judged": judged,
            "matured_list_dates": len(paired.kept),
            "first_list_date": paired.kept[0].isoformat() if paired.kept else None,
            "last_list_date": paired.kept[-1].isoformat() if paired.kept else None,
        }
        main_forward = period == "forward" and hold == spec.main
        if not paired.kept:  # no list date both decided: nothing to compare
            if judged:
                pair["verdict"] = INSUFFICIENT if main_forward else None
            entry["pairs"][f"{candidate}_vs_{current}"] = pair
            continue
        cand_block = block_of(paired, candidate, [current])
        cur_block = block_of(paired, current, [])
        if judged:
            cand_block["vs_ai"] = cand_block.get(f"vs_{current}")
        pair["candidate_block"] = cand_block
        pair["current_block"] = cur_block
        pair["pool_block"] = block_of(paired, "pool", [])
        if judged:
            pair["verdict"] = (
                verdict(cand_block, cur_block, len(paired.kept))
                if main_forward
                else None
            )
        entry["pairs"][f"{candidate}_vs_{current}"] = pair
    three = curves(
        market, quote, ended, mine, hold, end, regimes_at, groups, groups, kind
    )
    if three is not None and three.kept:
        entry[ALL_THREE] = {
            "matured_list_dates": len(three.kept),
            **{key: block_of(three, key, []) for key in (*groups, "pool")},
        }
    if hold == spec.main:
        effects = {}
        for group in LEVEL_GROUPS:
            unified = {
                (sessions[p.bought - 1], p.instrument_id): bb.trade_return(p)
                for p in actual.positions[group]
            }
            counts: Counter = Counter()
            rows = entry_exit(db, mine, group, hold, sessions, unified, counts)
            effects[group] = {**effect_block(rows, hold), "counts": dict(counts)}
            for row in rows:
                trade_rows.append(
                    {
                        "part": "B",
                        "kind": kind,
                        "period": period,
                        "view": "actual",
                        "group": group,
                        "hold": hold,
                        "list_date": row["list_date"].isoformat(),
                        "instrument_id": row["instrument_id"],
                        "state": row["state"],
                        "levels_return": row["levels"],
                        "unified_return": row["unified"],
                        "effect": row["effect"],
                    }
                )
        entry["entry_exit"] = effects
    return entry


# --- output --------------------------------------------------------------------------


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _bps(value: float | None) -> str:
    return "—" if value is None else f"{value * 10_000:.2f}"


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _versus(block: Mapping[str, Any], name: str) -> str:
    part = block.get(f"vs_{name}") or {}
    if not part.get("days"):
        return "—"
    return f"{_bps(part.get('daily_mean'))}（t {_num(part.get('t'))}）"


def _row(label: str, block: Mapping[str, Any], versus: str | None) -> str:
    cells = [
        label,
        _versus(block, "taiex"),
        _versus(block, "pool"),
        _versus(block, versus) if versus else "—",
        _bps(block.get("daily_mean")),
        _pct(block.get("expectancy")),
        _pct(block.get("win_rate"), 1),
        _pct(block.get("tail_p05")),
        _pct(block.get("max_drawdown")),
        str(block.get("trades", 0)),
    ]
    return "| " + " | ".join(cells) + " |"


HEADER = (
    "| 組 | 對加權指數超額日均 bps（t） | 對同池全部 | 對比較組 | 絕對報酬日均 bps "
    "| 淨期望 | 勝率 | 尾損 p05 | 最大回撤 | 筆數 |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
)


def markdown(result: Mapping[str, Any]) -> str:
    copy = result["copy"]
    costs = result["costs"]
    lines = [
        "# 同池比較：原 AI、純量化、量化加 AI 複核（#1608）",
        "",
        f"- 副本最新交易日 {copy.get('latest')}，alembic `{copy.get('alembic')}`；"
        f"`definitions_sha256` `{result['definitions_sha256']}`。",
        f"- 向前測試期從 {result['forward_first']} 起的名單日；之前是凍結前，只列出、不判定。",
        f"- 成本（`portfolio_research`）：手續費與稅 {costs['fee_and_tax_bps']} bps"
        f"＋兩邊滑價 {costs['slippage_bps']} bps＝來回 {costs['total_bps']} bps。",
        "- 來源：原 AI 與量化加 AI 複核是 `live_push`，純量化是 `historical_sim`；"
        "`model_rerun` 不跑（欄位空白）。",
        f"- 判定（只在向前測試期、主看的 K、配對的名單日）：成熟名單日與組合日數都要 ≥ "
        f"{MIN_SESSIONS}；替換要對原 AI 日均 > 0 且 t ≥ {T_MIN:.2f}、絕對報酬日均 > 0、"
        f"最大回撤不比原 AI 深 {DRAWDOWN_MARGIN * 100:.0f} 個百分點以上。",
        f"- 命令：`{result['command']}`；{result['elapsed_seconds']} 秒，"
        f"峰值 {result.get('peak_memory_gb')} GB。",
        "",
    ]
    for kind, part in result["kinds"].items():
        lines += [f"## {part['name']}（主看 K＝{part['main']}）", ""]
        for period, name in PERIODS.items():
            data = part["periods"].get(period) or {}
            lines += [
                f"### {name}",
                "",
                f"名單日 {data.get('list_dates', 0)} 個"
                f"（{data.get('first_list_date')}～{data.get('last_list_date')}）。",
                "",
            ]
            for hold, entry in (data.get("holds") or {}).items():
                if entry.get("matured") is False:
                    lines += [
                        f"#### K＝{hold}：尚無成熟名單日：{INSUFFICIENT}",
                        "",
                    ]
                    for pair in entry["pairs"].values():
                        lines.append(
                            f"- {GROUPS[pair['candidate']]} 對 "
                            f"{GROUPS[pair['current']]}（配對、判定）：成熟名單日 0，"
                            f"**{pair['verdict']}**"
                        )
                    lines.append("")
                    continue
                lines += [
                    f"#### K＝{hold}（{entry['first_session']}～{entry['last_session']}，"
                    f"{entry['sessions']} 個交易日）",
                    "",
                ]
                for key, pair in entry["pairs"].items():
                    tag = "判定" if pair["judged"] else "只列出"
                    found = pair.get("verdict")
                    if "candidate_block" not in pair:
                        lines += [
                            f"**{GROUPS[pair['candidate']]} 對 {GROUPS[pair['current']]}**"
                            f"（配對、{tag}）：尚無兩組都有決策的名單日"
                            + (f"，**{found}**" if found else ""),
                            "",
                        ]
                        continue
                    lines += [
                        f"**{GROUPS[pair['candidate']]} 對 {GROUPS[pair['current']]}**"
                        f"（配對、{tag}；成熟名單日 {pair['matured_list_dates']}）"
                        + (f"：**{found}**" if found else ""),
                        "",
                        HEADER,
                        _row(
                            GROUPS[pair["candidate"]],
                            pair["candidate_block"],
                            pair["current"],
                        ),
                        _row(GROUPS[pair["current"]], pair["current_block"], None),
                        _row("同池全部", pair["pool_block"], None),
                        "",
                    ]
                lines += ["照實際（沒有決策的日子留現金）：", "", HEADER]
                for group, block in entry["actual"].items():
                    label = GROUPS.get(group, "同池全部")
                    if group in GROUPS and not entry["decided"].get(group):
                        lines.append(f"| {label} | 尚無紀錄 |" + " |" * 8)
                        continue
                    versus = "ai" if group in ("quant", "review") else None
                    lines.append(_row(label, block, versus))
                lines.append("")
                three = entry.get(ALL_THREE)
                if three:
                    lines += [
                        f"三組都有決策的名單日（只列出；成熟 {three['matured_list_dates']}）：",
                        "",
                        HEADER,
                    ]
                    for group in (*GROUPS, "pool"):
                        lines.append(
                            _row(GROUPS.get(group, "同池全部"), three[group], None)
                        )
                    lines.append("")
                for group, effect in (entry.get("entry_exit") or {}).items():
                    every, filled = effect["all"], effect["filled_only"]
                    lines.append(
                        f"- 進出場（{GROUPS[group]}，只列出）：AI 價位減開盤買、第 K 根賣，"
                        f"每對平均 {_pct(every['mean'])}（t {_num(every['t'])}，"
                        f"{every['pairs']} 對、{every['list_dates']} 個名單日）；"
                        f"只算有成交 {_pct(filled['mean'])}（{filled['pairs']} 對）；"
                        f"未成交 {effect['unfilled']} 筆；計數 {effect['counts']}"
                    )
                if entry.get("entry_exit"):
                    lines.append("")
                lines += ["計數（照實際）：", ""]
                for group, counts in entry["counts"].items():
                    lines.append(f"- {GROUPS[group]}：{counts}")
                lines.append("")
            for group, counts in (data.get("groups") or {}).items():
                lines.append(f"- {GROUPS[group]} 名單日：{counts}")
            lines.append("")
        missing = part["no_stored_pool"]
        lines += [
            f"- 保留段沒有存下晚上那輪池的名單日：{len(missing)} 個"
            + (f"（{', '.join(missing)}）" if missing else ""),
            "",
        ]
    lines += ["## 重建池前 5 名落在存下的池裡（只列出）", ""]
    overlap = result["rebuilt_overlap"]
    if "status" in overlap:
        lines.append(f"- {overlap['status']}：{overlap.get('error', '')}")
    for kind, data in (overlap if "status" not in overlap else {}).items():
        lines.append(
            f"- {KIND_NAMES[kind]}：{data['list_dates']} 個名單日、{data['rebuilt_names']} 檔，"
            f"在存下的池 {_pct(data['in_stored_pool_share'], 1)}，"
            f"在純量化前 5 名 {_pct(data['in_quant_top_share'], 1)}"
        )
    lines.append("")
    return "\n".join(lines)


PICK_FIELDS = [
    "kind", "period", "list_date", "group", "source_kind", "model_rerun",
    "reading_id", "rank", "exchange", "symbol", "status",
]  # fmt: skip
TRADE_FIELDS = [
    "part", "kind", "period", "view", "group", "hold", "list_date",
    "instrument_id", "state", "buy_date", "sell_date", "return",
    "levels_return", "unified_return", "effect",
]  # fmt: skip
COUNT_FIELDS = ["kind", "period", "group", "key", "value"]


def write_outputs(out, result, pick_rows, trade_rows, count_rows) -> None:
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    for name, fields, rows in (
        ("picks.csv", PICK_FIELDS, pick_rows),
        ("trades.csv", TRADE_FIELDS, trade_rows),
        ("counts.csv", COUNT_FIELDS, count_rows),
    ):
        with (out / name).open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="same_pool_compare.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a copy_db.py production copy")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=bb.MIN_FREE_GB,
        help="refuse under this MemAvailable (GiB; default docs/ops/platform/macos.md)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    result = run(
        db,
        Path(args.out),
        command="python tools/research/same_pool_compare.py " + " ".join(argv),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(
        json.dumps(
            {
                "out": str(Path(args.out).resolve()),
                "definitions_sha256": result["definitions_sha256"],
                "elapsed_seconds": result["elapsed_seconds"],
                "peak_memory_gb": result["peak_memory_gb"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
