"""Shared reading and arithmetic of the evidence tools, read only.

``feature_evidence.py`` and ``candidate_scorecard.py`` answer one question each
about the same panel: the daily bars of every ``stock``／``ipo`` instrument
(``research_report.benchmark_universe``: by ``instrument_type``, not ``status``,
so an instrument delisted since is in the panel on the days it traded), the
chips and the monthly revenues, all read through ``mode=ro`` + ``query_only``.

Prices are put on one basis per instrument: a bar before a corporate action is
multiplied by that action's price factor (``worker.pipeline.
_corporate_action_factor``, the product's own), so a return across an
ex-dividend or split day is the holder's, not the raw gap.  Volumes are raw.

A forward return buys at the open of T+1 with the tracking's 5 bps buy
slippage and values at the close of T+N.  It is comparable only when the
instrument has a bar on each of the market's N sessions after T and none of
them is suspended, the rule of ``research_report.benchmark_return``.  Costs are
not in it: ``net`` takes the round trip off (``DEFAULT_COST_BPS``, the two
0.1425 % fees and the 0.3 % sell tax, undiscounted), and an excess return over
the same day's universe does not depend on it.

The segments are ``app.strategies.index_conditions``'s, fixed before any result
of these tools was read (a test keeps the two equal).
"""

from __future__ import annotations

import importlib.util
import math
import sqlite3
import statistics
import sys
from array import array
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
HORIZONS = (5, 20)
BUY_SLIPPAGE = 5.0 / 10_000.0
DEFAULT_COST_BPS = 58.5
SHARES_PER_LOT = 1000
DEFAULT_MIN_LOTS = 1000.0
LIQUIDITY_WINDOW = 20
NAN = float("nan")
# (key, label, first day, last day or None): index_conditions.SEGMENTS.
SEGMENTS = (
    ("exploration", "探索段", date(2024, 9, 30), date(2025, 12, 31)),
    ("validation", "驗證段", date(2026, 1, 1), None),
)
CHIP_FIELDS = (
    "foreign_buy",
    "trust_buy",
    "dealer_buy",
    "margin_balance",
    "short_balance",
    "borrowed_sell",
    "day_trade_ratio",
)
# Read from their own tables into ``Series.chips`` by ``load_panel`` (Issue
# #1089): ``securities_lending_daily.sbl_sell_shares`` and
# ``day_trade_daily.day_trade_shares``, shares.  An instrument the official table
# does not list that day has no row: NaN, never 0.  ``_load_chips`` (and so the
# round tools that call it) does not read them.
LENDING_DAY_TRADE_FIELDS = {
    "sbl_sell_shares": ("securities_lending_daily", "sbl_sell_shares"),
    "day_trade_shares": ("day_trade_daily", "day_trade_shares"),
}
# A revenue month older than this many calendar days at T is not "the latest".
REVENUE_STALE_DAYS = 80
# The same for a quarter's end: the next quarter is due within about 135 days,
# the annual report within about 180.
QUARTER_STALE_DAYS = 200


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "tools" / "research" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def research_report():
    return _load("research_report")


def production_problem(db: Path, environ: dict[str, str]) -> str | None:
    """Why ``db`` may not be read (it is the production database), or None."""

    return _load("backtest_research").production_problem(db, environ)


# --- the panel ------------------------------------------------------------


@dataclass
class Series:
    """One instrument's bars in date order, prices on its latest basis."""

    instrument_id: int
    dates: list[date] = field(default_factory=list)
    session: array = field(default_factory=lambda: array("i"))
    open: array = field(default_factory=lambda: array("d"))
    high: array = field(default_factory=lambda: array("d"))
    low: array = field(default_factory=lambda: array("d"))
    close: array = field(default_factory=lambda: array("d"))
    volume: array = field(default_factory=lambda: array("d"))
    # scale[k]: the adjusted price of bar k over its raw price (the product of
    # the factors of the actions after its day); raw = adjusted ÷ scale.
    scale: array = field(default_factory=lambda: array("d"))
    # suspended[k] counts the suspended bars before position k.
    suspended: array = field(default_factory=lambda: array("i"))
    position: dict[date, int] = field(default_factory=dict)
    chips: dict[str, array] = field(default_factory=dict)
    # (announcement_date, revenue_month, revenue, prior_year_revenue), by announcement.
    revenues: list[tuple[date, date, float | None, float | None]] = field(
        default_factory=list
    )

    # (announcement_date, period_end, cumulative basic EPS of the year), by announcement.
    quarters: list[tuple[date, date, float]] = field(default_factory=list)

    def is_suspended(self, at: int) -> bool:
        return self.suspended[at + 1] != self.suspended[at]


@dataclass
class Panel:
    sessions: list[date]
    series: dict[int, Series]
    listed: dict[date, list[int]]
    index_close: dict[date, float]
    symbols: dict[int, tuple[str, str, str]]  # id -> exchange, symbol, name
    # research_report.Transfers of a panel read with join_transfers (#1648);
    # None: no transfer joined, every id its own.
    transfers: Any = None

    def exchange_on(self, instrument_id: int, day: date) -> str:
        """The exchange ``instrument_id`` traded on on ``day``: a joined
        transfer's old exchange before its new stock's first day (#1648)."""

        exchange = self.symbols.get(instrument_id, ("", "", ""))[0]
        if self.transfers is None:
            return exchange
        joined = self.transfers.by_new.get(instrument_id)
        if joined is not None and day < joined.new_first:
            return joined.old_exchange
        return exchange


def connect_read_only(db: Path) -> sqlite3.Connection:
    return research_report().connect_read_only(db)


def load_panel(
    db: Path,
    start: date,
    raw_dir: Path,
    end: date | None = None,
    join_transfers: bool = False,
) -> Panel:
    """Every stock／ipo bar from ``start`` on (to ``end``), adjusted, with chips
    and revenues.

    With ``end`` nothing after it is read: bars, sessions, the index, the
    actions (so prices are on ``end``'s basis, not the latest), chips, lending,
    revenues and quarters.  ``end=None`` reads to the last row, as before.

    ``join_transfers`` (#1648, off by default: then nothing of it is read and
    the panel is the one before) reads each joined transfer
    (``research_report.transfer_pairs``) as one series under the new id: the
    bars, the actions, the dated sources each on its side of the junction
    (``research_report.Transfers.owner_map``), the revenues and quarters of
    both ids with one row a period (``_joined_periods``).  ``Panel.transfers``
    lists the pairs.
    """

    report = research_report()
    con = connect_read_only(db)
    try:
        joins = report.transfers(con) if join_transfers else None
        instruments, listed = report.benchmark_universe(con, start, end, joins)
        sessions = report.market_sessions(con, start, end)
        index_close = report.index_closes(con, start, end)
        factor_of = report.load_actions(db, instruments, start, raw_dir, end, joins)
        session_index = {day: index for index, day in enumerate(sessions)}
        series = {
            instrument_id: _series(instrument_id, instrument, factor_of, session_index)
            for instrument_id, instrument in instruments.items()
        }
        _load_chips(con, series, start, end, joins)
        _load_lending_day_trade(con, series, start, end, joins)
        _load_revenues(con, series, end, joins)
        _load_quarters(con, series, end, joins)
        symbols = {
            row[0]: (row[1], row[2], row[3])
            for row in con.execute("select id, exchange, symbol, name from instruments")
            if row[0] in series
        }
    finally:
        con.close()
    return Panel(sessions, series, dict(listed), index_close, symbols, joins)


def _series(
    instrument_id: int,
    instrument,
    factor_of,
    session_index,
    stops: list[tuple[date, float]] | None = None,
) -> Series:
    """The instrument's bars on its latest basis.  ``stops`` (#1343,
    ``portfolio_research.load_market(capital_reduction=True)``) are more
    (day, factor) actions, each on the bars before its day as a corporate
    action's; on one day the corporate actions come first.  Without them the
    walk is the one before #1343."""

    out = Series(instrument_id)
    actions = sorted(instrument.actions, key=lambda action: action.action_date)
    own = [
        (action.action_date, factor_of([action], None, instrument))
        for action in actions
    ]
    if stops:
        own = sorted([*own, *stops], key=lambda pair: pair[0])
    # Walk the bars from the last one back; ``factor`` is the product of the
    # factors of every action after the bar's day.
    factors = [1.0] * len(instrument.bars)
    factor, pending = 1.0, len(own) - 1
    for at in range(len(instrument.bars) - 1, -1, -1):
        day = instrument.bars[at].trading_date
        while pending >= 0 and own[pending][0] > day:
            factor *= own[pending][1]
            pending -= 1
        factors[at] = factor
    out.suspended.append(0)
    for at, bar in enumerate(instrument.bars):
        if bar.trading_date not in session_index:
            continue
        scale = factors[at]
        out.position[bar.trading_date] = len(out.dates)
        out.dates.append(bar.trading_date)
        out.session.append(session_index[bar.trading_date])
        for name in ("open", "high", "low", "close"):
            value = getattr(bar, name)
            getattr(out, name).append(value * scale if value else NAN)
        out.volume.append(float(bar.volume or 0))
        out.scale.append(scale)
        out.suspended.append(out.suspended[-1] + (1 if bar.suspended else 0))
    return out


def _until(column: str, end: date | None) -> tuple[str, tuple[str, ...]]:
    """``research_report._until``: an ``and <column> <= ?`` clause, or nothing."""

    return research_report()._until(column, end)


def owners(transfers) -> dict[int, tuple[int, str, str]]:
    """``research_report.Transfers.owner_map`` of a join, {} without one."""

    return {} if transfers is None else transfers.owner_map()


def owner(owners_: dict[int, tuple[int, str, str]], instrument_id: int, day: str):
    """The panel id of a dated row (#1648); the id itself without a join."""

    if not owners_:
        return instrument_id
    return research_report().dated_owner(owners_, instrument_id, day)


def _load_chips(
    con: sqlite3.Connection,
    series: dict[int, Series],
    start: date,
    end: date | None = None,
    transfers=None,
) -> None:
    for item in series.values():
        item.chips = {name: array("d", [NAN]) * len(item.dates) for name in CHIP_FIELDS}
    until, extra = _until("trading_date", end)
    rows = con.execute(
        f"select instrument_id, trading_date, {', '.join(CHIP_FIELDS)} "
        f"from chip_snapshots where trading_date >= ?{until}",
        (start.isoformat(), *extra),
    )
    held = owners(transfers)
    for instrument_id, day, *values in rows:
        item = series.get(owner(held, instrument_id, day))
        if item is None:
            continue
        at = item.position.get(date.fromisoformat(day))
        if at is None:
            continue
        for name, value in zip(CHIP_FIELDS, values):
            if value is not None:
                item.chips[name][at] = float(value)


def _load_lending_day_trade(
    con: sqlite3.Connection,
    series: dict[int, Series],
    start: date,
    end: date | None = None,
    transfers=None,
) -> None:
    """``LENDING_DAY_TRADE_FIELDS`` into ``chips``; NaN where no row or no table."""

    tables = {
        row[0]
        for row in con.execute("select name from sqlite_master where type = 'table'")
    }
    until, extra = _until("trading_date", end)
    for name, (table, column) in LENDING_DAY_TRADE_FIELDS.items():
        for item in series.values():
            item.chips[name] = array("d", [NAN]) * len(item.dates)
        if table not in tables:
            continue
        rows = con.execute(
            f"select instrument_id, trading_date, {column} from {table} "
            f"where trading_date >= ?{until}",
            (start.isoformat(), *extra),
        )
        held = owners(transfers)
        for instrument_id, day, value in rows:
            item = series.get(owner(held, instrument_id, day))
            if item is None or value is None:
                continue
            at = item.position.get(date.fromisoformat(day))
            if at is not None:
                item.chips[name][at] = float(value)


class TransferConflict(ValueError):
    """A period both stocks of a joined transfer hold with different values."""


def _joined_periods(transfers, series: dict[int, Series], kind: str, rows) -> None:
    """``rows`` (instrument_id, announcement, period, *values) of both ids of
    every joined transfer into the new id's series: a period both stocks hold
    keeps the new stock's rows (#1645: both hold the #782 copies), every one of
    them (``fundamental_snapshots`` may hold two rows of one period end, other
    ``fiscal_period``s, as an unjoined stock keeps both); a period only one
    stock holds keeps its rows.  An old row whose values none of the new rows
    of its period has stops the read, every such period listed.  ``kind`` is
    ``revenues`` or ``quarters``."""

    by_old, by_new = transfers.by_old, transfers.by_new
    # new id -> period -> ([new stock's rows], [old stock's rows]), in read order
    held: dict[int, dict[str, tuple[list, list]]] = defaultdict(dict)
    pairs: dict[int, Any] = {}
    for instrument_id, announced, period, *values in rows:
        joined = by_old.get(instrument_id) or by_new.get(instrument_id)
        if joined is None or joined.new_id not in series:
            continue
        pairs[joined.new_id] = joined
        sides = held[joined.new_id].setdefault(period, ([], []))
        sides[0 if instrument_id == joined.new_id else 1].append(
            (announced, period, *values)
        )
    conflicts: list[str] = []
    for new_id, periods in held.items():
        joined = pairs[new_id]
        for period, (new_rows, old_rows) in periods.items():
            if not new_rows:
                continue
            values = {tuple(row[2:]) for row in new_rows}
            for row in old_rows:
                if tuple(row[2:]) not in values:
                    conflicts.append(
                        f"{joined.old_exchange}→{joined.new_exchange} {joined.symbol} "
                        f"{period}: {sorted(values)} (new) != {tuple(row[2:])} (old)"
                    )
    if conflicts:
        raise TransferConflict(
            f"{len(conflicts)} {kind} differ between the two stocks of a joined "
            "transfer: " + "; ".join(conflicts)
        )
    for new_id, periods in held.items():
        kept = [
            row
            for new_rows, old_rows in periods.values()
            for row in (new_rows or old_rows)
        ]
        kept.sort(key=lambda row: (row[0], row[1]))  # stable: read order on ties
        target = getattr(series[new_id], kind)
        for announced, period, *values in kept:
            target.append(
                (date.fromisoformat(announced), date.fromisoformat(period), *values)
            )


def _load_revenues(
    con: sqlite3.Connection,
    series: dict[int, Series],
    end: date | None = None,
    transfers=None,
) -> None:
    until, extra = _until("announcement_date", end)
    rows = con.execute(
        "select instrument_id, announcement_date, revenue_month, revenue, "
        f"prior_year_revenue from monthly_revenues where 1 = 1{until} "
        "order by announcement_date, revenue_month",
        extra,
    )
    joined: list[tuple] = []
    pair_ids = set() if transfers is None else {*transfers.by_old, *transfers.by_new}
    for instrument_id, announced, month, revenue, prior in rows:
        if instrument_id in pair_ids:
            joined.append((instrument_id, announced, month, revenue, prior))
            continue
        item = series.get(instrument_id)
        if item is not None:
            item.revenues.append(
                (
                    date.fromisoformat(announced),
                    date.fromisoformat(month),
                    revenue,
                    prior,
                )
            )
    if pair_ids:
        _joined_periods(transfers, series, "revenues", joined)


def _load_quarters(
    con: sqlite3.Connection,
    series: dict[int, Series],
    end: date | None = None,
    transfers=None,
) -> None:
    """Quarterly statements with a known availability date and an EPS.

    ``eps`` is the year's cumulative figure to the quarter's end
    (docs/DATA_SOURCES.md 季度財報回補); ``announcement_date`` is the day the
    row counts from (the filing deadline for a backfilled quarter).
    """

    until, extra = _until("announcement_date", end)
    rows = con.execute(
        "select instrument_id, announcement_date, period_end, eps "
        "from fundamental_snapshots where announcement_date is not null "
        f"and eps is not null{until} order by announcement_date, period_end",
        extra,
    )
    joined: list[tuple] = []
    pair_ids = set() if transfers is None else {*transfers.by_old, *transfers.by_new}
    for instrument_id, announced, period_end, eps in rows:
        if instrument_id in pair_ids:
            joined.append((instrument_id, announced, period_end, eps))
            continue
        item = series.get(instrument_id)
        if item is not None:
            item.quarters.append(
                (date.fromisoformat(announced), date.fromisoformat(period_end), eps)
            )
    if pair_ids:
        _joined_periods(transfers, series, "quarters", joined)


# --- returns and the universe ---------------------------------------------


def forward_return(item: Series, at: int, horizon: int) -> float | None:
    """Open of T+1 (with buy slippage) to the close of T+``horizon``; before costs."""

    end = at + horizon
    if end >= len(item.dates):
        return None
    if item.session[end] - item.session[at] != horizon:
        return None  # a market session without a bar
    if item.suspended[end + 1] != item.suspended[at + 1]:
        return None  # a suspended session in T+1..T+N
    entry, exit_ = item.open[at + 1], item.close[end]
    if not (entry > 0 and exit_ > 0):
        return None
    return exit_ / (entry * (1.0 + BUY_SLIPPAGE)) - 1.0


def is_pending(panel: Panel, day: date, horizon: int) -> bool:
    """T+``horizon`` of ``day`` is after the panel's last session."""

    at = bisect_right(panel.sessions, day)
    return at + horizon > len(panel.sessions)


def average_lots(item: Series, at: int) -> float | None:
    """Mean volume in lots of the 20 bars to T inclusive; None with fewer bars."""

    if at + 1 < LIQUIDITY_WINDOW:
        return None
    window = item.volume[at + 1 - LIQUIDITY_WINDOW : at + 1]
    return sum(window) / LIQUIDITY_WINDOW / SHARES_PER_LOT


def universe(panel: Panel, day: date, min_lots: float) -> list[tuple[Series, int]]:
    """The instruments tradable on ``day``: a bar, not suspended, liquid enough."""

    members = []
    for instrument_id in panel.listed.get(day, ()):
        item = panel.series[instrument_id]
        at = item.position.get(day)
        if at is None or item.is_suspended(at):
            continue
        lots = average_lots(item, at)
        if lots is None or lots < min_lots:
            continue
        members.append((item, at))
    return members


def index_return(panel: Panel, day: date, horizon: int) -> float | None:
    """TAIEX close of T to its close ``horizon`` market sessions later."""

    at = bisect_right(panel.sessions, day)
    if (
        at == 0
        or panel.sessions[at - 1] != day
        or at - 1 + horizon >= len(panel.sessions)
    ):
        return None
    start = panel.index_close.get(day)
    end = panel.index_close.get(panel.sessions[at - 1 + horizon])
    if not (start and end and start > 0):
        return None
    return end / start - 1.0


SEGMENT_LABELS = {key: label for key, label, _first, _last in SEGMENTS}


def parse_segments(
    specs: Sequence[str],
) -> tuple[tuple[str, str, date, date | None], ...]:
    """``--segment exploration:2004-02-11:2018-12-31 --segment validation:2019-01-01:``.

    A research history (Issue #692) is cut into the same two segments at other
    days, chosen before any result is read (#697).  Both keys are required,
    once each; a segment's last day may be empty (open-ended) only for the
    later one; the exploration ends before the validation starts.
    """

    parsed: dict[str, tuple[date, date | None]] = {}
    for spec in specs:
        key, sep, rest = spec.partition(":")
        first_text, sep2, last_text = rest.partition(":")
        if not sep or not sep2 or key not in SEGMENT_LABELS:
            raise ValueError(
                f"--segment {spec!r}: expected <exploration|validation>:YYYY-MM-DD:[YYYY-MM-DD]"
            )
        if key in parsed:
            raise ValueError(f"--segment {key} given twice")
        first = date.fromisoformat(first_text)
        last = date.fromisoformat(last_text) if last_text else None
        if last is not None and last < first:
            raise ValueError(f"--segment {spec!r}: the last day is before the first")
        parsed[key] = (first, last)
    if set(parsed) != set(SEGMENT_LABELS):
        raise ValueError("--segment needs exploration and validation, once each")
    exploration_first, exploration_last = parsed["exploration"]
    validation_first, _validation_last = parsed["validation"]
    if exploration_last is None or exploration_last >= validation_first:
        raise ValueError(
            "--segment: the exploration must end before the validation starts"
        )
    return tuple(
        (key, SEGMENT_LABELS[key], *parsed[key])
        for key in ("exploration", "validation")
    )


def use_segments(specs: Sequence[str]) -> None:
    """Replace ``SEGMENTS`` for this process (``--segment``); none given keeps them."""

    global SEGMENTS
    if specs:
        SEGMENTS = parse_segments(specs)


def add_segment_argument(parser: Any) -> None:
    parser.add_argument(
        "--segment",
        action="append",
        default=[],
        metavar="KEY:FIRST:[LAST]",
        help="exploration／validation 的起訖（兩個都要給）；未指定時用 SEGMENTS"
        "（探索 2024-09-30～2025-12-31、驗證 2026-01-01 起）",
    )


def segment_of(day: date) -> str | None:
    for key, _label, first, last in SEGMENTS:
        if day >= first and (last is None or day <= last):
            return key
    return None


def quarter_of(day: date) -> str:
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


# --- statistics -----------------------------------------------------------


def average_ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks, ties sharing the mean of their ranks."""

    order = sorted(range(len(values)), key=values.__getitem__)
    ranks = [0.0] * len(values)
    at = 0
    while at < len(order):
        end = at
        while end + 1 < len(order) and values[order[end + 1]] == values[order[at]]:
            end += 1
        shared = (at + end) / 2.0 + 1.0
        for k in range(at, end + 1):
            ranks[order[k]] = shared
        at = end + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Rank correlation; None with fewer than 3 pairs or a constant side."""

    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = average_ranks(xs), average_ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(sxx * syy)


def t_stat(values: Sequence[float], overlap: int = 1) -> float | None:
    """Mean over its standard error, the sample counted as ``len / overlap``.

    Daily values of an N-session forward return overlap N−1 sessions with the
    next day's, so ``overlap=N`` counts only the non-overlapping share of the
    days: a floor, not an estimate.
    """

    if len(values) < 2:
        return None
    spread = statistics.stdev(values)
    effective = len(values) / max(overlap, 1)
    if spread <= 0 or effective < 2:
        return None
    return statistics.fmean(values) / (spread / math.sqrt(effective))


def summary(values: Sequence[float]) -> dict[str, Any]:
    if not values:
        return {"n": 0}
    return {
        "n": len(values),
        "mean": statistics.fmean(values),
        "median": statistics.median(values),
        "positive": sum(1 for value in values if value > 0) / len(values),
    }


def by_segment(days: Sequence[date]) -> dict[str, list[int]]:
    """Positions of ``days`` per segment key, per quarter and for ``all``."""

    groups: dict[str, list[int]] = defaultdict(list)
    for at, day in enumerate(days):
        groups["all"].append(at)
        key = segment_of(day)
        if key:
            groups[key].append(at)
        groups[quarter_of(day)].append(at)
    return groups


def pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def num(value: float | None, digits: int = 3) -> str:
    return "—" if value is None else f"{value:.{digits}f}"
