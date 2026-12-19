"""Round 35's feature panel: the 19 features of AV1 and AV2 (#1297).

docs/spec/evidence.md 第三十五輪：AV1、AV2 (「19 個特徵」, 「共同」的特徵的截面處
理) and 第三十五輪實作釋義: registered (commit ``9bf99a4e``, #1296) before
anyone ran AV1 or AV2.  Nothing here is a command-line option; the entry is
``model_research`` and every rule below is in its ``definitions_sha256``
(through :func:`definitions`).

Each signal date T (after its close, only T's data and before):

1. the population ``evidence_lib.universe(panel, T, 1000)``;
2. each of the 19 features of each member, from the existing functions where
   the registration names one (``round10_research.mom_240_20``,
   ``round6_research.reversal_720_240``, ``round23_research.pb`` and
   ``accruals_4q``, ``round26_research.foreign_pct``,
   ``feature_evidence.revenue_yoy``, ``feature_evidence._flow``,
   ``round17_research.dividend_factor``, ``mainstream_research.group_members``);
3. each feature ranked among T's members with a value (average ranks), the
   rank r of n mapped to 2(r − 1)/(n − 1) − 1, times the direction; a missing
   value is 0 (the day's median), fewer than 2 values: the feature is 0 on T.

The cross section of T reads T's population and T's values only: no other
day's ranks, no other segment.  The panel keeps each day's members and their
19 values as ``float32`` (``array('f')``), one array per day.
"""

from __future__ import annotations

import gc
import hashlib
import inspect
import math
import sys
import time
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import explore_research as ex  # noqa: E402
import feature_evidence as fe  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round6_research as r6  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402
import round23_research as r23  # noqa: E402
import round26_research as r26  # noqa: E402

VERSION = 1
HIGH, LOW = 1, -1  # 「大者先」×(+1), 「小者先」×(−1)
MIN_LOTS = lib.DEFAULT_MIN_LOTS  # the common population (20-day mean ≥ 1,000 lots)
LOAD_FROM = ex.LOAD_FROM

# --- the 19 features (docs 第三十五輪「19 個特徵」), in the registered order ------
# (name, direction, table and fields, formula and window)
FEATURES: tuple[tuple[str, int, str, str], ...] = (
    ("log_size", LOW, "shares_outstanding_daily.shares_issued; market_bars.close (raw)",
     "ln(T's shares × T's raw close)"),
    ("log_pb", LOW, "valuation_daily.pb_ratio (round23_research.pb)",
     "ln(T's pb); pb ≤ 0 or missing is missing"),
    ("mom_240_20", HIGH, "bars (adjusted)", "round10_research.mom_240_20"),
    ("log_issues_36", LOW, "shares_issued; corporate_actions.stock_dividend_ratio",
     "ln(shares_T ÷ (shares_{T−720 bars} × g)), g as A1's net_issue"),
    ("accruals_4q", LOW, "quarterly_statements operating_income_ytd, cfo_ytd, total_assets",
     "round23_research.accruals_4q of the latest quarter known on T"),
    ("roa_4q", HIGH, "quarterly_statements net_income_ytd, total_assets",
     "TTM(net_income_ytd) as AF2 ÷ mean(total_assets(q), total_assets(q−4))"),
    ("log_ag", LOW, "quarterly_statements total_assets",
     "ln(total_assets(q) ÷ total_assets(q−4))"),
    ("reversal_720_240", LOW, "bars (adjusted)", "round6_research.reversal_720_240"),
    ("log_issues_12", LOW, "shares_issued; corporate_actions.stock_dividend_ratio",
     "ln(shares_T ÷ (shares_{T−240 bars} × g)), g as A1's net_issue"),
    ("vol_240", LOW, "bars (adjusted)",
     "sample sd (ddof 1) of the 240 returns of the 241 closes at − 240 … at; V1's rule"),
    ("turnover_240", LOW, "market_bars.volume; shares_issued",
     "mean of volume ÷ shares over the 240 bars at − 239 … at"),
    ("debt_price", HIGH, "quarterly_statements 5 interest-bearing debts; market value",
     "sum of the 5 (NULL as 0 on a row) × 1,000 ÷ T's market value"),
    ("sales_price", HIGH, "monthly_revenues.revenue; market value",
     "the 12 months to the latest known (all 12) × 1,000 ÷ T's market value"),
    ("revenue_yoy", HIGH, "monthly_revenues", "feature_evidence.revenue_yoy (80 days)"),
    ("foreign_flow_20", HIGH, "chip_snapshots.foreign_buy; market_bars.volume",
     "feature_evidence._flow((foreign_buy,), 20) ÷ 20"),
    ("short_int", LOW, "chip_snapshots.short_balance; shares_issued",
     "T's short_balance × 1,000 ÷ T's shares"),
    ("sbl_sell_20", LOW, "securities_lending_daily.sbl_sell_shares; market_bars.volume",
     "sum of sbl_sell ÷ sum of volume over the bars of at − 19 … at with a lending row"),
    ("foreign_pct", HIGH, "foreign_holdings_daily.foreign_held_pct",
     "round26_research.foreign_pct"),
    ("ind_mom_120", HIGH, "industry_members_v1.json; bars (adjusted)",
     "mean momentum_120 of T's population members of the industry (itself included)"),
)  # fmt: skip
NAMES = tuple(name for name, *_ in FEATURES)
DIRECTIONS = {name: direction for name, direction, *_ in FEATURES}
WIDTH = len(FEATURES)

# 「共同」特徵的截面處理, 第 1～4 點
RANK_RULE = (
    "each feature ranked among the members of T's population with a value, "
    "ties sharing the mean rank (evidence_lib.average_ranks); x = 2(r − 1)/"
    "(n − 1) − 1; times the direction; missing is 0; fewer than 2 values: the "
    "feature is 0 for every member on T; T's population and values only"
)
MIN_VALUED = 2
STORE = "f"  # array('f'): float32
STORE_RULE = "each day's members (array('i')) and values member by member (array('f'))"

# 實作釋義「第 T−n 根」: each instrument's own bars
BAR_RULE = (
    "a window of n bars is the instrument's own bars (Series positions), not "
    "the market's sessions; fewer bars: missing"
)
ISSUES_LONG, ISSUES_SHORT = 720, 240  # features 4 and 9
VOL_WINDOW, VOL_DDOF = 240, 1  # feature 10 (V1's vol_60 with another window)
VOL_RULE = (
    "the 240 returns of the 241 adjusted closes at − 240 … at; missing with "
    "fewer bars, a suspended bar or a close missing or ≤ 0 among them "
    "(round5_research.vol_60's rule; sums as round10_research.vol_720)"
)
TURNOVER_WINDOW = 240  # feature 11
TURNOVER_RULE = (
    "mean over the 240 bars at − 239 … at of volume ÷ shares_issued of the bar; "
    "missing with fewer bars, a suspended bar or a bar without shares among them"
)
FLOW_WINDOW, FLOW_SCALE = 20, 20  # feature 15: ÷ (the 20-bar mean volume × 20)
FLOW_FIELDS = ("foreign_buy",)
SBL_WINDOW = 20  # feature 17
SBL_FIELD = "sbl_sell_shares"
SBL_RULE = (
    "the bars of at − 19 … at with a securities_lending_daily row (NaN is no "
    "row, not 0): their sbl_sell_shares sum ÷ their volume sum; no row in the "
    "20 or a volume sum ≤ 0: missing"
)
SHORT_FIELD = "short_balance"
IND_WINDOW = 120  # feature 19: feature_evidence's momentum_120
IND_RULE = (
    "the members of T's population in the instrument's industry "
    "(mainstream_research.group_members, snapshot_date <= T; in several "
    "groups: the first group id, as Y4), itself included, their momentum_120 "
    "(feature_evidence) averaged; a member without it not counted; no "
    "industry or no member with a value: missing"
)
LOTS = 1000  # short_balance is in lots
THOUSANDS = 1000  # statements and revenues are in thousand NTD
SHARES_TABLE = "shares_outstanding_daily"
# each exchange's own source; TPEx: the first source of the day, else the second
SHARES_SOURCES = {
    "TWSE": ("twse_mi_qfiis",),
    "TPEx": ("tpex_daily_quotes", "tpex_daily_close_quotes"),
}
SHARES_RULE = (
    "the row of T (trading_date = T) of the instrument's exchange source (TPEx: "
    "tpex_daily_quotes, else tpex_daily_close_quotes); NULL or no row: missing; "
    "no earlier day"
)
MARKET_VALUE = "T's shares_issued × T's raw close (market_bars.close)"
# 實作釋義「季報與月營收的可用期」
QUARTER_RULE = (
    "the latest quarter of the quarterly_statements rows with announcement_date "
    "<= T (round15_research._known: the later row of a quarter), no day limit; "
    "features 5, 6, 7 and 12 read the same quarter"
)
NET = "net_income_ytd"
ASSETS = r23.ASSETS
DEBTS = (
    "short_term_borrowings",
    "short_term_bills_payable",
    "long_term_current_portion",
    "bonds_payable_noncurrent",
    "long_term_borrowings",
)
DEBT_RULE = "a NULL debt is 0 on a row of the quarter; leases not counted"
DEBT_MISSING_CODES = ("basi", "fh", "ins")  # bank, holding, insurance formats
ROA_RULE = (
    "TTM(net_income_ytd) as AF2's TTM (round23_research._ttm) ÷ the mean of "
    "total_assets(q) and total_assets(q−4); a row or field missing, or the mean "
    "≤ 0: missing"
)
AG_RULE = (
    "ln(total_assets(q) ÷ total_assets(q−4)); a row or field missing or ≤ 0: missing"
)
REVENUE_MONTHS = 12
REVENUE_RULE = (
    "feature_evidence._latest_revenue (the latest month announced by T, missing "
    "when T − its revenue_month > evidence_lib.REVENUE_STALE_DAYS); the 12 "
    "months from it back, all of them, else missing"
)
DELISTED_STATUSES = ("delisted", "transferred")  # the coverage's later-gone column

# the functions imported without a VERSION of their own: their source is hashed
IMPORTED = (
    lib.universe,
    lib.average_lots,
    lib.average_ranks,
    fe._latest_revenue,
    fe._revenues_known,
    fe._yoy,
    fe.revenue_yoy,
    fe._flow,
    fe._mean_volume,
    fe._total,
    fe._momentum,
    pr.tie_break,
)


def _source_sha256(function: Callable) -> str:
    return hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()


def definitions() -> dict[str, Any]:
    """Every rule of the panel (``model_research`` hashes it)."""

    return {
        "version": VERSION,
        "features": FEATURES,
        "rank": [RANK_RULE, MIN_VALUED, STORE, STORE_RULE],
        "population": [MIN_LOTS, LOAD_FROM],
        "bars": BAR_RULE,
        "issues": [ISSUES_LONG, ISSUES_SHORT],
        "vol": [VOL_WINDOW, VOL_DDOF, VOL_RULE],
        "turnover": [TURNOVER_WINDOW, TURNOVER_RULE],
        "flow": [FLOW_WINDOW, FLOW_SCALE, FLOW_FIELDS],
        "sbl": [SBL_WINDOW, SBL_FIELD, SBL_RULE],
        "short": [SHORT_FIELD, LOTS],
        # ms.group_members reads the member rules (SOURCE_EXCHANGES, RETROACTIVE,
        # REMAP_2023) and the table: as round7_research
        "industry": [IND_WINDOW, IND_RULE, ms.definitions()["members"]],
        "shares": [SHARES_TABLE, SHARES_SOURCES, SHARES_RULE, MARKET_VALUE],
        "statements": [
            QUARTER_RULE,
            r23.STATEMENT_TABLE,
            r23.STATEMENT_SOURCE,
            NET,
            ASSETS,
            DEBTS,
            DEBT_RULE,
            DEBT_MISSING_CODES,
            ROA_RULE,
            AG_RULE,
            r23.INDUSTRY_KEY,
            r23.ASSETS_MIN,
            THOUSANDS,
        ],
        "revenues": [REVENUE_MONTHS, REVENUE_RULE, lib.REVENUE_STALE_DAYS],
        "delisted": DELISTED_STATUSES,
        # the tools whose functions the features call
        "tools": {
            "round6_research": [r6.VERSION, r6.definitions_sha256()],
            "round10_research": [r10.VERSION, r10.definitions_sha256()],
            "round15_research": [r15.VERSION, r15.definitions_sha256()],
            "round17_research": [r17.VERSION, r17.definitions_sha256()],
            "round23_research": [r23.VERSION, r23.definitions_sha256()],
            "round26_research": [r26.VERSION, r26.definitions_sha256()],
            "explore_research": ex.VERSION,
        },
        "imported": {
            f"{function.__module__}.{function.__name__}": _source_sha256(function)
            for function in IMPORTED
        },
    }


# --- the context ------------------------------------------------------------------


@dataclass(frozen=True)
class Statement:
    """One ``quarterly_statements`` row for features 6, 7 and 12 (thousand NTD;
    the debts as a tuple in ``DEBTS``' order, None for NULL)."""

    announced: date
    period_end: date
    industry: str | None
    net: float | None
    assets: float | None
    debts: tuple[float | None, ...]


@dataclass
class Context:
    """``explore_research``'s context and what the 19 features read beyond it.

    The attributes are the ones the imported functions read: ``valuations``
    (``round23_research.pb``, the days of one chunk at a time), ``statements``
    (``round23_research.accruals_4q``), ``foreign``
    (``round26_research.foreign_pct``), ``prefix`` (``round10_research._prefix``),
    ``base`` and ``seconds`` (``round10_research.x2_names``,
    ``round14_research.x4_names``)."""

    base: ex.Context
    groups: ms.Context | None = None
    shares: dict[int, array] = field(default_factory=dict)
    valuations: dict[int, dict[date, float | None]] = field(default_factory=dict)
    statements: dict[int, list[r23.QuarterStatement]] = field(default_factory=dict)
    extras: dict[int, list[Statement]] = field(default_factory=dict)
    dividends: dict[int, list[tuple[date, float | None]]] = field(default_factory=dict)
    foreign: dict[int, Any] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    prefix: dict[int, tuple[array, array, array]] = field(default_factory=dict)
    turnover_prefix: dict[int, tuple[array, array]] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    db: Path | None = None
    cache: dict[Any, Any] = field(default_factory=dict)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)

    def release(self) -> None:
        """Let go of what only the features read (the panel is built)."""

        self.shares, self.valuations, self.statements = {}, {}, {}
        self.extras, self.dividends, self.foreign = {}, {}, {}
        self.prefix, self.turnover_prefix = {}, {}
        for item in self.panel.series.values():
            for name in (SBL_FIELD, "day_trade_shares"):
                item.chips.pop(name, None)
        gc.collect()


def _has_table(con, name: str) -> bool:
    return (
        con.execute(
            "select 1 from sqlite_master where type = 'table' and name = ?", (name,)
        ).fetchone()
        is not None
    )


def load_shares(db: Path, panel: lib.Panel, end: date) -> dict[int, array]:
    """``shares_outstanding_daily`` on the bars' days to ``end`` (none after it
    read), each instrument's own exchange source (``SHARES_SOURCES``)."""

    out: dict[int, array] = {}
    chosen: dict[int, bytearray] = {}  # the source's place in SHARES_SOURCES + 1
    days = {day.isoformat(): day for day in panel.sessions}
    con = lib.connect_read_only(db)
    try:
        if not _has_table(con, SHARES_TABLE):
            return {}
        rows = con.execute(
            f"select instrument_id, trading_date, shares_issued, source from {SHARES_TABLE} "
            "where trading_date >= ? and trading_date <= ?",
            (LOAD_FROM.isoformat(), end.isoformat()),
        )
        for instrument_id, day, shares, source in rows:
            item = panel.series.get(instrument_id)
            if item is None:
                continue
            sources = SHARES_SOURCES.get(panel.symbols.get(instrument_id, ("",))[0], ())
            if source not in sources:
                continue  # another exchange's source: not mixed
            at = item.position.get(days.get(day))
            if at is None:
                continue
            values = out.get(instrument_id)
            if values is None:
                values = out[instrument_id] = array("d", [lib.NAN]) * len(item.dates)
                chosen[instrument_id] = bytearray(len(item.dates))
            place = sources.index(source) + 1
            held = chosen[instrument_id]
            if held[at] and held[at] < place:
                continue  # the day's first source is kept
            held[at] = place
            values[at] = float(shares) if shares and shares > 0 else lib.NAN
    finally:
        con.close()
    return out


def load_shares_joined(db: Path, panel: lib.Panel, end: date) -> dict[int, array]:
    """``load_shares`` of a panel read with ``join_transfers`` (#1648,
    ``Panel.transfers``): a joined transfer's rows of each stock on its side
    of the junction (``research_report.Transfers.owner_map``), each from the
    source of the exchange it traded on that day (``Panel.exchange_on``).

    ``load_shares`` itself is not changed: round 57 hashes its source
    (``definitions_sha256``).  A panel without a join gives ``load_shares``'s
    result."""

    owners_ = lib.owners(panel.transfers)
    if not owners_:
        return load_shares(db, panel, end)
    out: dict[int, array] = {}
    chosen: dict[int, bytearray] = {}  # the source's place in SHARES_SOURCES + 1
    days = {day.isoformat(): day for day in panel.sessions}
    con = lib.connect_read_only(db)
    try:
        if not _has_table(con, SHARES_TABLE):
            return {}
        rows = con.execute(
            f"select instrument_id, trading_date, shares_issued, source from {SHARES_TABLE} "
            "where trading_date >= ? and trading_date <= ?",
            (LOAD_FROM.isoformat(), end.isoformat()),
        )
        for row_id, day, shares, source in rows:
            instrument_id = lib.owner(owners_, row_id, day)
            when = days.get(day)
            item = None if instrument_id is None else panel.series.get(instrument_id)
            if item is None or when is None:
                continue
            sources = SHARES_SOURCES.get(panel.exchange_on(instrument_id, when), ())
            if source not in sources:
                continue  # another exchange's source: not mixed
            at = item.position.get(when)
            if at is None:
                continue
            values = out.get(instrument_id)
            if values is None:
                values = out[instrument_id] = array("d", [lib.NAN]) * len(item.dates)
                chosen[instrument_id] = bytearray(len(item.dates))
            place = sources.index(source) + 1
            held = chosen[instrument_id]
            if held[at] and held[at] < place:
                continue  # the day's first source is kept
            held[at] = place
            values[at] = float(shares) if shares and shares > 0 else lib.NAN
    finally:
        con.close()
    return out


def load_extras(
    db: Path, series: dict[int, lib.Series], end: date
) -> dict[int, list[Statement]]:
    """Features 6, 7, 12: the ``quarterly_statements`` rows of
    ``round23_research``'s source with ``announcement_date`` ≤ ``end``, by
    announcement (the same rows as ``round23_research.load_quarter_statements``)."""

    out: dict[int, list[Statement]] = defaultdict(list)
    con = lib.connect_read_only(db)
    try:
        if not _has_table(con, r23.STATEMENT_TABLE):
            return {}
        rows = con.execute(
            f"select instrument_id, announcement_date, period_end, {NET}, {ASSETS}, "
            f"{', '.join(DEBTS)}, sl_json(data_json) from {r23.STATEMENT_TABLE} "
            "where source = ? and announcement_date is not null "
            "and announcement_date <= ? order by announcement_date, period_end",
            (r23.STATEMENT_SOURCE, end.isoformat()),
        )
        for instrument_id, announced, period_end, net, assets, *rest in rows:
            if instrument_id not in series:
                continue
            *debts, text = rest
            out[instrument_id].append(
                Statement(
                    date.fromisoformat(announced),
                    date.fromisoformat(period_end),
                    r23._data(text).get(r23.INDUSTRY_KEY),
                    None if net is None else float(net),
                    None if assets is None else float(assets),
                    tuple(None if v is None else float(v) for v in debts),
                )
            )
    finally:
        con.close()
    return dict(out)


def load(db: Path, members: Path, end: date, raw_dir: Path) -> Context:
    """The panel (``explore_research.load_context``) and every table the 19
    features read, to ``end``; nothing after ``end`` is read.  ``pb`` is read
    a chunk of days at a time while the panel is built."""

    started = time.monotonic()
    base = ex.load_context(db, LOAD_FROM, end, raw_dir)
    base.announcements = []  # the MOPS list: no feature reads it
    gc.collect()
    parts = {"panel": time.monotonic() - started}
    panel = base.market.panel
    ctx = Context(base, db=db)
    t0 = time.monotonic()
    con = lib.connect_read_only(db)
    try:
        lib._load_lending_day_trade(con, panel.series, LOAD_FROM, end)
    finally:
        con.close()
    parts["lending"] = time.monotonic() - t0
    t0 = time.monotonic()
    ctx.shares = load_shares(db, panel, end)
    parts["shares"] = time.monotonic() - t0
    t0 = time.monotonic()
    ctx.foreign, _skipped = r26.load_foreign(db, panel, end)
    parts["foreign"] = time.monotonic() - t0
    t0 = time.monotonic()
    ctx.statements = r23.load_quarter_statements(db, panel.series, end)
    ctx.extras = load_extras(db, panel.series, end)
    ctx.dividends = r17.load_stock_dividends(db, panel.series, end)
    parts["statements"] = time.monotonic() - t0
    t0 = time.monotonic()
    ctx.statuses = r15.load_statuses(db)
    ctx.groups = ms.build_context(base.market, ms.read_members(members, end))
    parts["members"] = time.monotonic() - t0
    ctx.load_seconds = parts
    return ctx


# --- the features -----------------------------------------------------------------


def _finite(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(value)


def _shares(ctx: Context, item: lib.Series, at: int) -> float | None:
    values = ctx.shares.get(item.instrument_id)
    if values is None or at < 0:
        return None
    value = values[at]
    return value if value > 0 else None  # NaN fails too


def market_value(ctx: Context, item: lib.Series, at: int) -> float | None:
    shares = _shares(ctx, item, at)
    close = ctx.market.raw[item.instrument_id][2][at]
    if shares is None or not close > 0:
        return None
    return shares * close


def log_size(ctx: Context, item: lib.Series, at: int) -> float | None:
    value = market_value(ctx, item, at)
    return math.log(value) if value else None


def log_pb(ctx: Context, item: lib.Series, at: int) -> float | None:
    value = r23.pb(ctx, item, item.dates[at]).value
    return math.log(value) if value is not None else None


def mom_240_20(ctx: Context, item: lib.Series, at: int) -> float | None:
    return r10.mom_240_20(item, at)


def _issues(window: int) -> Callable[[Context, lib.Series, int], float | None]:
    def feature(ctx: Context, item: lib.Series, at: int) -> float | None:
        if at < window:
            return None
        now, then = _shares(ctx, item, at), _shares(ctx, item, at - window)
        if now is None or then is None:
            return None
        g, _nulls = r17.dividend_factor(
            ctx.dividends.get(item.instrument_id, []),
            item.dates[at - window],
            item.dates[at],
        )
        ratio = now / (then * g)
        return 0.0 if ratio == 1.0 else math.log(ratio)

    return feature


log_issues_36 = _issues(ISSUES_LONG)
log_issues_12 = _issues(ISSUES_SHORT)


def _quarter(ctx: Context, item: lib.Series, at: int) -> tuple[date | None, dict]:
    """The latest quarter known on T (實作釋義): the same for 5, 6, 7, 12."""

    key = ("quarter", item.instrument_id, at)
    if key not in ctx.cache:
        known = r15._known(ctx.extras.get(item.instrument_id, []), item.dates[at])
        ctx.cache[key] = (max(known), known) if known else (None, {})
    return ctx.cache[key]


def accruals_4q(ctx: Context, item: lib.Series, at: int) -> float | None:
    quarter, _known = _quarter(ctx, item, at)
    if quarter is None:
        return None
    return r23.accruals_4q(ctx, item, item.dates[at], quarter).value


def _quarters(ctx: Context, item: lib.Series, at: int):
    quarter, known = _quarter(ctx, item, at)
    if quarter is None:
        return None, None, None, False
    annual = quarter.month == 12
    back = known.get(r15._quarter_back(quarter, r23.LAG))
    q4 = None if annual else known.get(r23._year_before_q4(quarter))
    return known[quarter], back, q4, annual


def roa_4q(ctx: Context, item: lib.Series, at: int) -> float | None:
    now, back, q4, annual = _quarters(ctx, item, at)
    if now is None or back is None or (not annual and q4 is None):
        return None
    needed = [now.net, now.assets, back.assets]
    if not annual:
        needed += [back.net, q4.net]
    if any(value is None for value in needed):
        return None
    net = r23._ttm(now.net, None if annual else q4.net, back.net, annual)
    assets = (now.assets + back.assets) / 2
    if assets <= r23.ASSETS_MIN:
        return None
    return net / assets


def log_ag(ctx: Context, item: lib.Series, at: int) -> float | None:
    now, back, _q4, _annual = _quarters(ctx, item, at)
    if now is None or back is None or now.assets is None or back.assets is None:
        return None
    if now.assets <= 0 or back.assets <= 0:
        return None
    return math.log(now.assets / back.assets)


def reversal_720_240(ctx: Context, item: lib.Series, at: int) -> float | None:
    return r6.reversal_720_240(ctx, item, at)


def vol_240(ctx: Context, item: lib.Series, at: int) -> float | None:
    """``round10_research.vol_720``'s sums on 240 returns (V1's rule)."""

    n = VOL_WINDOW
    first = at - n
    if first < 0:
        return None
    if item.suspended[at + 1] != item.suspended[first]:
        return None
    s1, s2, bad = r10._prefix(ctx, item)
    if bad[at + 1] != bad[first]:
        return None
    total = s1[at + 1] - s1[first + 1]  # the returns of first + 1 .. at
    squares = s2[at + 1] - s2[first + 1]
    variance = (squares - total * total / n) / (n - VOL_DDOF)
    return math.sqrt(max(variance, 0.0))


def _turnover_prefix(ctx: Context, item: lib.Series) -> tuple[array, array]:
    parts = ctx.turnover_prefix.get(item.instrument_id)
    if parts is None:
        sums, bad = array("d", [0.0]), array("i", [0])
        total, nbad = 0.0, 0
        for at in range(len(item.dates)):
            shares = _shares(ctx, item, at)
            if shares is None:
                nbad += 1
            else:
                total += item.volume[at] / shares
            sums.append(total)
            bad.append(nbad)
        parts = (sums, bad)
        ctx.turnover_prefix[item.instrument_id] = parts
    return parts


def turnover_240(ctx: Context, item: lib.Series, at: int) -> float | None:
    first = at + 1 - TURNOVER_WINDOW
    if first < 0:
        return None
    if item.suspended[at + 1] != item.suspended[first]:
        return None
    sums, bad = _turnover_prefix(ctx, item)
    if bad[at + 1] != bad[first]:
        return None
    return (sums[at + 1] - sums[first]) / TURNOVER_WINDOW


def debt_price(ctx: Context, item: lib.Series, at: int) -> float | None:
    now, _back, _q4, _annual = _quarters(ctx, item, at)
    if now is None or now.industry in DEBT_MISSING_CODES:
        return None
    value = market_value(ctx, item, at)
    if value is None:
        return None
    debt = math.fsum(v for v in now.debts if v is not None)
    return debt * THOUSANDS / value


def _month_back(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 - n
    return date(index // 12, index % 12 + 1, 1)


def sales_price(ctx: Context, item: lib.Series, at: int) -> float | None:
    rows = fe._latest_revenue(item, at)
    if not rows:
        return None
    revenues = {month: revenue for month, revenue, _prior in rows}
    latest = rows[-1][0]
    months = [_month_back(latest, n) for n in range(REVENUE_MONTHS)]
    if any(month not in revenues for month in months):
        return None
    value = market_value(ctx, item, at)
    if value is None:
        return None
    return math.fsum(revenues[month] for month in months) * THOUSANDS / value


def revenue_yoy(ctx: Context, item: lib.Series, at: int) -> float | None:
    return fe.revenue_yoy(item, at)


FOREIGN_FLOW = fe._flow(FLOW_FIELDS, FLOW_WINDOW)


def foreign_flow_20(ctx: Context, item: lib.Series, at: int) -> float | None:
    value = FOREIGN_FLOW(item, at)
    return None if value is None else value / FLOW_SCALE


def short_int(ctx: Context, item: lib.Series, at: int) -> float | None:
    balance = item.chips[SHORT_FIELD][at]
    shares = _shares(ctx, item, at)
    if balance != balance or shares is None:
        return None
    return balance * LOTS / shares


def sbl_sell_20(ctx: Context, item: lib.Series, at: int) -> float | None:
    first = at + 1 - SBL_WINDOW
    if first < 0:
        return None
    sold = item.chips[SBL_FIELD]
    pairs = [
        (sold[k], item.volume[k]) for k in range(first, at + 1) if sold[k] == sold[k]
    ]
    if not pairs:
        return None
    volume = math.fsum(v for _s, v in pairs)
    if not volume > 0:
        return None
    return math.fsum(s for s, _v in pairs) / volume


def foreign_pct(ctx: Context, item: lib.Series, at: int) -> float | None:
    return r26.foreign_pct(ctx, item, at).value


MOMENTUM_120 = fe._momentum(IND_WINDOW)


def ind_mom_120(
    ctx: Context, day: date, members: list[tuple[lib.Series, int]]
) -> list[float | None]:
    """Feature 19 for every member of T's population (a day-level feature)."""

    momentum = {
        item.instrument_id: _finite(MOMENTUM_120(item, at)) for item, at in members
    }
    group_of: dict[int, str] = {}
    if ctx.groups is not None:
        grouped, _retro, _remapped = ms.group_members(ctx.groups, day)
        for group_id in sorted(grouped):
            for instrument_id in grouped[group_id]:
                if instrument_id in momentum:
                    group_of.setdefault(instrument_id, group_id)
    totals: dict[str, list[float]] = defaultdict(list)
    for item, _at in members:  # in the population's order
        group = group_of.get(item.instrument_id)
        value = momentum[item.instrument_id]
        if group is not None and value is not None:
            totals[group].append(value)
    out: list[float | None] = []
    for item, _at in members:
        values = totals.get(group_of.get(item.instrument_id), [])
        out.append(math.fsum(values) / len(values) if values else None)
    return out


MEMBER_FEATURES: dict[str, Callable[[Context, lib.Series, int], float | None]] = {
    "log_size": log_size,
    "log_pb": log_pb,
    "mom_240_20": mom_240_20,
    "log_issues_36": log_issues_36,
    "accruals_4q": accruals_4q,
    "roa_4q": roa_4q,
    "log_ag": log_ag,
    "reversal_720_240": reversal_720_240,
    "log_issues_12": log_issues_12,
    "vol_240": vol_240,
    "turnover_240": turnover_240,
    "debt_price": debt_price,
    "sales_price": sales_price,
    "revenue_yoy": revenue_yoy,
    "foreign_flow_20": foreign_flow_20,
    "short_int": short_int,
    "sbl_sell_20": sbl_sell_20,
    "foreign_pct": foreign_pct,
}


def raw_values(
    ctx: Context, day: date, members: list[tuple[lib.Series, int]]
) -> dict[str, list[float | None]]:
    """The 19 features of T's members, before the cross section (None: missing)."""

    ctx.cache.clear()
    out: dict[str, list[float | None]] = {}
    for name in NAMES:
        t0 = time.perf_counter()
        if name == "ind_mom_120":
            out[name] = ind_mom_120(ctx, day, members)
        else:
            function = MEMBER_FEATURES[name]
            out[name] = [_finite(function(ctx, item, at)) for item, at in members]
        ctx.seconds[name] += time.perf_counter() - t0
    return out


def cross_section(values: list[float | None], direction: int) -> list[float]:
    """第 1～4 點 on one feature of one day."""

    valued = [k for k, value in enumerate(values) if value is not None]
    out = [0.0] * len(values)
    n = len(valued)
    if n < MIN_VALUED:
        return out
    ranks = lib.average_ranks([values[k] for k in valued])
    for k, rank in zip(valued, ranks):
        out[k] = direction * (2.0 * (rank - 1.0) / (n - 1) - 1.0)
    return out


# --- the panel --------------------------------------------------------------------


@dataclass
class Day:
    ids: array  # array('i'): the members, in the population's order
    x: array  # array('f'): WIDTH values per member, member by member

    def row(self, k: int) -> list[float]:
        return list(self.x[k * WIDTH : (k + 1) * WIDTH])


@dataclass
class Panel:
    days: dict[int, Day] = field(default_factory=dict)  # by session index
    # by year: member-days, valued per feature; "gone": the members later
    # delisted or transferred, the same counts
    coverage: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0


def _count(coverage: dict[str, Any], day: date, gone: list[bool], values) -> None:
    year = coverage.setdefault(
        str(day.year),
        {
            "days": 0,
            "members": 0,
            "gone": 0,
            "valued": Counter(),
            "gone_valued": Counter(),
        },
    )
    year["days"] += 1
    year["members"] += len(gone)
    year["gone"] += sum(gone)
    for name in NAMES:
        for k, value in enumerate(values[name]):
            if value is not None:
                year["valued"][name] += 1
                year["gone_valued"][name] += gone[k]


def day_of(
    ctx: Context, at: int, values: dict[str, list[float | None]] | None = None
) -> tuple[Day, dict[str, list[float | None]], list[tuple[lib.Series, int]]]:
    """T's members and their 19 transformed values (T's data only)."""

    panel = ctx.panel
    day = panel.sessions[at]
    members = lib.universe(panel, day, MIN_LOTS)
    if values is None:
        values = raw_values(ctx, day, members)
    columns = [cross_section(values[name], DIRECTIONS[name]) for name in NAMES]
    x = array(STORE, bytes(4 * WIDTH * len(members)))
    for j, column in enumerate(columns):
        for k, value in enumerate(column):
            x[k * WIDTH + j] = value
    ids = array("i", [item.instrument_id for item, _at in members])
    return Day(ids, x), values, members


CHUNK = 250  # days of valuation_daily read at a time


def build(
    ctx: Context,
    first: int,
    last: int,
    progress: Callable[[str], None] = lambda text: None,
) -> Panel:
    """The panel on the sessions ``first`` .. ``last`` (indexes)."""

    started = time.monotonic()
    out = Panel()
    sessions = ctx.panel.sessions
    for chunk in range(first, last + 1, CHUNK):
        top = min(chunk + CHUNK - 1, last)
        days = sessions[chunk : top + 1]
        t0 = time.perf_counter()
        ctx.valuations = (
            r23.load_valuations(ctx.db, ctx.panel, days) if ctx.db is not None else {}
        )
        ctx.seconds["valuations"] += time.perf_counter() - t0
        for at in range(chunk, top + 1):
            built, values, members = day_of(ctx, at)
            out.days[at] = built
            gone = [
                ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES
                for item, _at in members
            ]
            _count(out.coverage, sessions[at], gone, values)
        progress(f"panel to {sessions[top]} ({time.monotonic() - started:.0f}s)")
    ctx.valuations = {}
    out.seconds = time.monotonic() - started
    return out


def first_session(sessions: list[date], rule: tuple) -> int | None:
    """``explore_research.start_index``."""

    return ex.start_index(sessions, rule)


def year_start(sessions: list[date], at: int) -> int:
    """The first session of the year of session ``at``."""

    return bisect_left(sessions, date(sessions[at].year, 1, 1))
