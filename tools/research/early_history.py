"""Did the two pools' top 5 beat their own pool in 2012-05 to 2014-12?
(#1950, #1314 item 158)

只列不判: an exploratory look at years 74 registered hypotheses were judged on,
only not with today's two pools.  Nothing is registered, and there is no option
for a segment, a pool or a definition.  The definitions were fixed before any
return was read (``PROPOSAL``, ``DECISION``).

The pools, ranks, fills and costs are ``backtest_baseline``'s.  One input
changes: before ``OFFICIAL_FIRST`` the TPEx stocks' three institutions come
from ``finmind_institutional_daily`` (#1755) in place of ``chip_snapshots``,
which has none (``overlay``).  A day FinMind has no row for stays missing: the
stock has no 5-session ratio then, never a 0.  From ``OFFICIAL_FIRST`` on, and
for every TWSE stock, the official values are untouched.

The early segment is ``FIRST`` to ``EARLY_LAST`` and every trade of it is due
by ``EARLY_LAST``, so it shares no session's return with the explore segment.

- ``--inventory`` rebuilds the lists and counts names and missing values.  It
  trades nothing and computes no return.
- The whole run rebuilds the explore segment too, and its lists must be
  ``evidence/1842``'s, its daily returns ``evidence/1896``'s and
  ``evidence/1905``'s, before the early segment is traded; any difference stops
  the run.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402

VERSION = 1
DESIGN = "1950"
TOOL = "early_history"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
APPROVAL = _ISSUE + "1#issuecomment-8127723317"
PROPOSAL = _ISSUE + "1950#issuecomment-8128156301"
DECISION = _ISSUE + "1950#issuecomment-8128191444"
LABEL = "只列不判：2014-12 以前有 74 個登記的假設判定過，不能當成乾淨的樣本外證據"

HOLDS, MAIN, TOP = mb.HOLDS, mb.MAIN, mb.TOP
FAMILY = len(MAIN)  # the two main comparisons together at 95 %
OFFICIAL_FIRST = date(2014, 12, 1)  # the first TPEx day of chip_snapshots
# The short pool: the 5th session of the TWSE institutions (2012-05-02 on).
# The candidate pool: the first session after the first monthly revenues.
FIRST = {"short_pool": date(2012, 5, 8), "candidate_pool": date(2013, 2, 18)}
EARLY_LAST = date(2014, 12, 4)  # the session before backtest_baseline.FIRST_T
CHECKED = "explore"  # the segment that must come out as published
CHUNK = 50
CHIPS = {
    "foreign_buy": "foreign_net_shares",
    "trust_buy": "trust_net_shares",
    "dealer_buy": "dealer_net_shares",
}
CHIP_SOURCE = {"short_pool": "chips_top20", "candidate_pool": "chips"}
NOTES = (
    "這段歷史有 74 個登記的假設判定過；沒讀過的只是現行兩個池的定義。",
    "上櫃的投信與自營商來自 FinMind，沒有官方核對過；沒有列當缺值，不當 0。",
    "「分不出來」是樣本不夠，不等於沒有差別。",
    "合併那一欄含探索段，探索段先前看過，只供參考，不拿來下結論。",
    "候選池早年等於少一個來源：漲跌幅 7%，「漲停級漲幅」占前 5 名從探索段的 "
    "36.3% 降到 0.1%。#1905 在探索段拿掉它，前 5 名重疊 82.7%，差距分不出來。",
    "上櫃股算不出 5 日法人比率的：候選池 2013 年 21.3%、2014 年 13.9%，探索段 "
    "2015～2019 年 2.0～5.6%。不用 FinMind 重建，前 5 名重疊短線池 94.9%、"
    "候選池 91.5%。",
)


class EarlyError(Exception):
    """The run does not hold what the definitions promise."""


# --- the TPEx institutions before the official table ---------------------------------


def overlay(con, panel: lib.Panel) -> dict[str, int]:
    """FinMind's net buys into the TPEx stocks' ``chips`` before
    ``OFFICIAL_FIRST``; the days without a row stay NaN.

    Refuses an official value on such a day (nothing is ever replaced), a row
    of another exchange, and one not known by its own evening."""

    counts: Counter = Counter()
    for item in panel.series.values():
        if panel.symbols[item.instrument_id][0] != "TPEx":
            continue
        for at, day in enumerate(item.dates):
            if day >= OFFICIAL_FIRST:
                break
            for name in CHIPS:
                value = item.chips[name][at]
                if value == value:
                    raise EarlyError(f"{item.instrument_id} {day}: an official {name}")
            counts["bars"] += 1
    rows = con.execute(
        "select instrument_id, trading_date, available_date, "
        f"{', '.join(CHIPS.values())} from finmind_institutional_daily "
        "where trading_date >= ? and trading_date < ?",
        (panel.sessions[0].isoformat(), OFFICIAL_FIRST.isoformat()),
    )
    for instrument_id, day, available, *values in rows:
        if available > day:
            raise EarlyError(f"{instrument_id} {day}: available on {available}")
        item = panel.series.get(instrument_id)
        at = None if item is None else item.position.get(date.fromisoformat(day))
        if at is None:
            counts["rows_without_a_bar"] += 1
            continue
        if panel.symbols[instrument_id][0] != "TPEx":
            raise EarlyError(f"{instrument_id} {day}: not a TPEx stock")
        for name, value in zip(CHIPS, values, strict=True):
            if value is not None:
                item.chips[name][at] = float(value)
        counts["rows"] += 1
        counts["without_foreign"] += values[0] is None
        counts["without_trust_or_dealer"] += None in values[1:]
    return dict(sorted(counts.items()))


# --- the lists ---------------------------------------------------------------------------


def taiex_days(panel: lib.Panel) -> list[date]:
    return [day for day in panel.sessions if day in panel.index_close]


def list_days(panel: lib.Panel, first: date, last: date) -> list[date]:
    """The TAIEX sessions from ``first`` whose buy session is by ``last``."""

    end = max(day for day in panel.sessions if day <= last)
    return [day for day in taiex_days(panel) if first <= day < end]


def rebuild(
    panel: lib.Panel,
    db: Path,
    days: Sequence[date],
    jobs: int = 1,
    read: Callable[..., Any] | None = None,
) -> list[list[Any]]:
    """[day, short rows, candidate rows] of each list date in the product's
    order (``rank_ablation.rows_of``), and ``read(day)`` when given."""

    calendar = taiex_days(panel)
    at_of = {day: at for at, day in enumerate(calendar)}

    def part(number: int) -> list[list[Any]]:
        session, engine = ra.session_of(db)
        try:
            out = []
            for day in days[number * CHUNK : (number + 1) * CHUNK]:
                item = bb.rebuild_day(panel, calendar, at_of[day], session)
                row = [day.isoformat()]
                for pool in MAIN:
                    row.append(ra.rows_of(getattr(item, bb._attr(pool)), pool))
                if read is not None:
                    row.append(read(calendar, at_of[day]))
                out.append(row)
            return out
        finally:
            session.close()
            engine.dispose()

    found = []
    for rows in ra.spread(part, math.ceil(len(days) / CHUNK), jobs):
        found += rows
    return found


def names_of(rows: Sequence[Sequence[Any]], pool: str) -> dict[date, list[int]]:
    """{list date: the pool's ids in order}, from the pool's first list date."""

    at = 1 + list(MAIN).index(pool)
    return {date.fromisoformat(row[0]): [r[0] for r in row[at]] for row in rows}


def early_names(rows: Sequence[Sequence[Any]], pool: str) -> dict[date, list[int]]:
    return {d: n for d, n in names_of(rows, pool).items() if d >= FIRST[pool]}


def against_1842(rows: Sequence[Sequence[Any]], stored: Sequence[Sequence[Any]]):
    """Refuses a list date whose names or order are not the stored ones."""

    mine = [[r[0], *([x[0] for x in r[at]] for at in (1, 2))] for r in rows]
    for got, want in zip(mine, stored):
        if got != list(want):
            raise EarlyError(f"{got[0]}: not #1842's list of {want[0]}")
    if len(mine) != len(stored):
        raise EarlyError(f"{len(mine)} list dates, #1842 has {len(stored)}")


# --- the inventory (no return) --------------------------------------------------------------


def chip_facts(panel: lib.Panel, calendar: Sequence[date], at: int) -> dict[str, Any]:
    """{pool: {exchange: [stocks of its universe, without a foreign value on T,
    without one on every one of the 5 sessions, with a trust or dealer value
    missing beside a foreign one]}} of one list date."""

    average_days, floors = mb.floors()
    sessions = bb.window_sessions(calendar, at, average_days)
    lots = bb.liquid_of(panel, sessions, average_days, min(floors.values()))
    recent = sessions[-5:]
    out: dict[str, Any] = {pool: {} for pool in MAIN}
    for name, mean in lots.items():
        item = panel.series[name]
        chips = [
            [item.chips[key][item.position[day]] for key in CHIPS] for day in recent
        ]
        known = [foreign == foreign for foreign, _, _ in chips]
        partial = any(
            f == f and (trust != trust or dealer != dealer)
            for f, trust, dealer in chips
        )
        for pool in MAIN:
            if mean < floors[pool]:
                continue
            cell = out[pool].setdefault(panel.symbols[name][0], [0, 0, 0, 0])
            for k, one in enumerate((True, not known[-1], not all(known), partial)):
                cell[k] += one
    return out


def share(part: float, whole: float) -> float | None:
    return part / whole if whole else None


def year_table(panel: lib.Panel, rows, pool: str, first: date) -> dict[str, Any]:
    """Each year's list dates, pool sizes, missing institutions; counts only."""

    at = 1 + list(MAIN).index(pool)
    by_year: dict[str, list[Any]] = defaultdict(list)
    for row in rows:
        if date.fromisoformat(row[0]) >= first:
            by_year[row[0][:4]].append(row)
    out = {}
    for year, mine in sorted(by_year.items()):
        sizes = [len(row[at]) for row in mine]
        top = [r[0] for row in mine for r in row[at][:TOP]]
        cells: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
        for row in mine:
            for exchange, counts in row[3][pool].items():
                for k, value in enumerate(counts):
                    cells[exchange][k] += value
        tpex = sum(panel.symbols[name][0] == "TPEx" for name in top)
        out[year] = {
            "list_dates": len(mine),
            "size": [statistics.fmean(sizes), min(sizes), max(sizes)],
            "under_top": sum(size < TOP for size in sizes),
            "top_tpex": share(tpex, len(top)),
            "limit_hits": sum("limit" in r[1] for row in mine for r in row[at]),
            "universe": {
                exchange: {
                    "stocks_a_day": counts[0] / len(mine),
                    "missing_today": share(counts[1], counts[0]),
                    "without_a_ratio": share(counts[2], counts[0]),
                    "trust_or_dealer_missing": share(counts[3], counts[0]),
                }
                for exchange, counts in sorted(cells.items())
            },
        }
    return out


def kept_share(rows, others, pool: str, first: date) -> dict[str, Any]:
    """How much of the top 5 is the same in the lists ``others``."""

    a, b = names_of(rows, pool), names_of(others, pool)
    shares: dict[str, list[float]] = defaultdict(list)
    for day, names in a.items():
        if day >= first and names:
            mine = set(names[:TOP])
            value = len(mine & set(b[day][:TOP])) / len(mine)
            shares[str(day.year)].append(value)
            shares["all"].append(value)
    return {
        key: {
            "overlap": statistics.fmean(values),
            "days_changed": sum(value < 1 for value in values),
            "list_dates": len(values),
        }
        for key, values in sorted(shares.items())
    }


def source_facts(con, panel: lib.Panel) -> dict[str, Any]:
    """Where each input starts and the sessions of the early range without it."""

    seen: dict[str, set[date]] = {"TWSE": set(), "TPEx": set()}
    for name, item in panel.series.items():
        days = seen.get(panel.symbols[name][0])
        if days is None:
            continue
        values = item.chips["foreign_buy"]
        for at, day in enumerate(item.dates):
            if day > EARLY_LAST:
                break
            if values[at] == values[at]:
                days.add(day)
    early = [d for d in taiex_days(panel) if FIRST["short_pool"] <= d <= EARLY_LAST]
    calendar = [d for d in taiex_days(panel) if d <= EARLY_LAST]
    fifth = next(
        (
            day
            for at, day in enumerate(calendar)
            if at >= 4 and all(d in seen["TWSE"] for d in calendar[at - 4 : at + 1])
        ),
        None,
    )
    revenue = con.execute(
        "select min(announcement_date) from monthly_revenues where yoy is not null"
    ).fetchone()[0]

    def by_year(table: str, day: str, where: str = "1 = 1") -> dict[str, int]:
        return dict(
            con.execute(
                f"select substr({day}, 1, 4), count(*) from {table} where {where} "
                f"and {day} >= '2011-01-01' and {day} < '2017-01-01' group by 1 "
                "order by 1"
            ).fetchall()
        )

    return {
        "first_list_date_with_5_twse_sessions": fifth and fifth.isoformat(),
        "first_revenue_announcement": revenue,
        "sessions": len(early),
        "sessions_without": {
            exchange: [d.isoformat() for d in early if d not in days]
            for exchange, days in seen.items()
        },
        "rows_by_year": {
            "monthly_revenues": by_year(
                "monthly_revenues", "announcement_date", "yoy is not null"
            ),
            "material_information": by_year(
                "events", "event_date", "event_type = 'material_information'"
            ),
            "corporate_actions": by_year("corporate_actions", "action_date"),
            "trading_halts": by_year(
                "trading_halts",
                "halt_start",
                "reason in ('capital_reduction', 'par_value_change')",
            ),
        },
    }


# --- the trades ------------------------------------------------------------------------------------


@dataclass
class Traded:
    """One pool and hold over one segment."""

    dates: list[date]
    series: dict[str, list[float]]  # top5, pool, taiex: daily, after costs
    closed: list[float]  # the top 5's sold trades, after costs
    block: dict[str, Any]


def trade(
    panel: lib.Panel,
    names: Mapping[date, Sequence[int]],
    ended: Mapping[int, tuple[int, float]],
    quote: Callable,
    end: int,
    hold: int,
) -> Traded:
    """``backtest_baseline.baseline``'s two portfolios on ``names``: every
    trade is due by session ``end``."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    at = {position[day]: list(ids) for day, ids in names.items()}
    span = bb.variant_span(sorted(at), end, hold)
    if span is None:
        raise EarlyError(f"K={hold}: no list date is sold in the segment")
    kept, first, last = span
    gone: Counter = Counter()
    picks = bb.tradable_picks({s + 1: at[s] for s in kept}, ended, gone)
    series, lists, closed = {}, {}, []
    for key, top in (("top5", TOP), ("pool", None)):
        done = pr.with_cash(
            pr.simulate(picks, quote, first, last, hold, top), quote, last
        )
        returns = [pr.paid_return(p) for p in done.positions]
        sold = [value for value in returns if value is not None]
        series[key] = pr.daily_returns(done.equity)
        lists[key] = {
            "daily_mean": statistics.fmean(series[key]),
            "return": ec.compounded(series[key]),
            "max_drawdown": pr.max_drawdown(list(series[key])),
            "trades": bb.trade_block(sold),
            **{
                k: done.counts[k]
                for k in ("bought", "limit_up", "not_tradable", "unsold", "no_cash")
            },
        }
        if key == "top5":
            closed = sold
    series["taiex"] = [ra.index_return(panel, s - 1, s) for s in range(first, last + 1)]
    return Traded(
        panel.sessions[first : last + 1],
        series,
        closed,
        {
            "first_list_date": panel.sessions[kept[0]].isoformat(),
            "last_list_date": panel.sessions[kept[-1]].isoformat(),
            "first_session": panel.sessions[first].isoformat(),
            "last_session": panel.sessions[last].isoformat(),
            "list_dates": len(kept),
            "independent": len(kept) // hold,
            "under_top": sum(len(picks[s + 1]) < TOP for s in kept),
            "gone_before_buy_in_pool": gone["gone_before_buy"],
            "lists": lists,
        },
    )


def compared(series: Mapping[str, Sequence[float]], hold: int) -> dict[str, Any]:
    """X (the top 5 less the pool, each day), the same against TAIEX, and the
    top 5 alone, with #1905's intervals over ``FAMILY``."""

    bound = mg.MEANINGFUL / hold

    def less(other: str) -> list[float]:
        return [a - b for a, b in zip(series["top5"], series[other], strict=True)]

    return {
        "less_pool": ra.intervals(less("pool"), hold, bound, FAMILY),
        "less_taiex": ra.intervals(less("taiex"), hold, bound, FAMILY),
        "alone": ra.intervals(series["top5"], hold, bound, FAMILY),
    }


def outcome(expectancy: float, both: Mapping[str, Any]) -> str:
    """The row of ``APPROVAL``'s table, first match from the top: ``behind``
    needs the corrected interval below 0 with both block lengths."""

    if all("joint_high" in one and one["joint_high"] < 0 for one in both.values()):
        return "behind"
    if expectancy > 0 and both["main"]["mean"] > 0:
        return "ahead"
    return "unsupported"


def together(early: Traded, explore: Traded, hold: int) -> dict[str, Any]:
    """Both segments in one column: the trades pooled, the days end to end."""

    if early.dates[-1] >= explore.dates[0]:
        raise EarlyError("the two segments share a session")
    series = {key: early.series[key] + explore.series[key] for key in early.series}
    return {
        "trades": bb.trade_block(early.closed + explore.closed),
        **compared(series, hold),
    }


def batch(
    panel: lib.Panel,
    names: Mapping[date, Sequence[int]],
    ended: Mapping[int, tuple[int, float]],
    quote: Callable,
    end: int,
) -> dict[str, Any]:
    """The same list dates and buys sold after 5, 10 and 20 sessions: every
    list date's pool bought afresh, so no hold is short of cash.  A trade still
    locked in on session ``end`` is valued at its last close."""

    longest = max(HOLDS)
    position = {day: k for k, day in enumerate(panel.sessions)}
    kept = [day for day in names if position[day] + longest <= end]
    if not kept:
        raise EarlyError("no list date holds the longest hold in the segment")
    counts: Counter = Counter()
    holds, buys = {}, None
    for hold in HOLDS:
        trades, less_pool, less_taiex, mine = [], [], [], []
        for day in kept:
            buy = position[day] + 1
            picks = bb.tradable_picks({buy: list(names[day])}, ended, Counter())
            done = pr.with_cash(
                pr.simulate(picks, quote, buy, end, hold, None), quote, end
            )
            found = {p.instrument_id: ra.valued(p, counts) for p in done.positions}
            top = [name for name in picks[buy][:TOP] if name in found]
            mine += [(day, name) for name in top]
            if not top:
                continue
            values = [found[name] for name in top]
            trades += values
            mean = statistics.fmean(values)
            less_pool.append(mean - statistics.fmean(found.values()))
            less_taiex.append(mean - ra.index_return(panel, buy - 1, buy + hold - 1))
        if buys is None:
            buys = mine
        if mine != buys:
            raise EarlyError(f"K={hold}: not the same buys")
        holds[str(hold)] = {
            "trades": bb.trade_block(trades),
            "per_session": statistics.fmean(trades) / hold,
            "less_pool": ra.intervals(less_pool, longest, mg.MEANINGFUL, 1),
            "less_taiex": ra.intervals(less_taiex, longest, mg.MEANINGFUL, 1),
        }
    return {
        "list_dates": len(kept),
        "first_list_date": kept[0].isoformat(),
        "last_list_date": kept[-1].isoformat(),
        "bought": len(buys or []),
        "valued_at_the_end": counts["valued_at_the_end"],
        "holds": holds,
    }


# --- the definitions ---------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        overlay, taiex_days, list_days, rebuild, names_of, early_names, against_1842,
        trade, compared, outcome, together, batch, checked_cell,
    ]  # fmt: skip
    imported = [
        bb.rebuild_day, bb.short_entries, bb.pool_context, bb.liquid_of, bb.ratios_of,
        bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.variant_span, bb.trade_block,
        ra.rows_of, ra.session_of, ra.interval, ra.intervals, ra.valued,
        ra.index_return, mg.interval, mg.block_length, mg.block_error,
        mg.circular_sums, pr.simulate, pr.with_cash, pr.no_cash, pr.paid_return,
        pr.buy_units, pr.sale_proceeds, pr.daily_returns, pr.max_drawdown,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "official_first": OFFICIAL_FIRST.isoformat(),
        "first": {pool: day.isoformat() for pool, day in FIRST.items()},
        "early_last": EARLY_LAST.isoformat(),
        "checked": CHECKED,
        "chips": CHIPS,
        "holds": list(HOLDS),
        "main": MAIN,
        "top": TOP,
        "family": FAMILY,
        "meaningful": mg.MEANINGFUL,
        "alpha": mg.ALPHA,
        "power": mg.POWER,
        "wide_block": mg.WIDE_BLOCK,
        "load_days": bb.LOAD_DAYS,
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "code": {
            f"{'own' if f in own else f.__module__}.{f.__qualname__}": hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in (*own, *imported)
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the run --------------------------------------------------------------------------------------------


def cell_names() -> list[tuple[str, int]]:
    return [(pool, hold) for pool in MAIN for hold in HOLDS]


def checked_cell(traded: Traded, name: str, evidence: Mapping[str, Path]) -> None:
    """Refuses a cell whose dates or daily returns are not the published ones:
    the list's from #1896, the pool's from #1905."""

    dates = [day.isoformat() for day in traded.dates]
    for issue, theirs, mine in (
        ("1896", "list_net", "top5"),
        ("1905", "list_net", "top5"),
        ("1905", "pool_net", "pool"),
    ):
        stored = ra.stored_daily(evidence[issue] / "run1" / "daily" / f"{name}.csv")
        if stored["date"] != dates or stored[theirs] != traded.series[mine]:
            raise EarlyError(f"{name}: {mine} is not #{issue}'s {theirs}")


def run(
    db: Path,
    out: Path,
    lists: Path,
    evidence: Mapping[str, Path],
    inventory: bool = False,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``lists`` is the folder of #1842, ``evidence`` those of #1896 and #1905."""

    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    source: dict[str, Any] = {"lists_1842_sha256": mb.verify_lists(lists)}
    if not inventory:
        files = [f"run1/daily/{CHECKED}-{p}-K{k}.csv" for p, k in cell_names()]
        for issue, folder in evidence.items():
            source[f"evidence_{issue}_sha256"] = mg.verify_1875(folder, files)
    copy = pr.copy_facts(db)
    source.update(
        latest=copy["latest"],
        alembic=copy["alembic"],
        definitions_sha256=definitions_sha256(),
        tool_commit=lib._load("explore_research").tool_commit(),
    )
    market, statuses = ec.load_market(db, out, min(FIRST.values()))
    panel = market.panel
    lap("load_market")

    segment = next(s for s in bb.SEGMENTS if s.key == CHECKED)
    explore_days = list_days(panel, bb.FIRST_T, segment.last)
    early_days = list_days(panel, min(FIRST.values()), EARLY_LAST)
    read = (lambda *a: chip_facts(panel, *a)) if inventory else None
    without = rebuild(panel, db, early_days, jobs) if inventory else None
    con = lib.connect_read_only(db)
    try:
        source["finmind"] = overlay(con, panel)
        facts = source_facts(con, panel) if inventory else None
    finally:
        con.close()
    rows = {}
    for name, days in ((CHECKED, explore_days), ("early", early_days)):
        rows[name] = rebuild(panel, db, days, jobs, read)
        lap(f"lists-{name}")
        if name == CHECKED:
            stored = ec.read_json(lists / mb.LISTS / f"{CHECKED}.json")["days"]
            against_1842(rows[name], stored)
        ec.write_json(
            out / "ranks" / f"{name}.json", {"days": [row[:3] for row in rows[name]]}
        )
    result: dict[str, Any]
    if inventory:
        result = {"source": source, "inputs": facts, "pools": {}}
        for pool in MAIN:
            mine = [r for r in rows["early"] if date.fromisoformat(r[0]) >= FIRST[pool]]
            result["pools"][pool] = {
                "years": year_table(panel, mine, pool, FIRST[pool]),
                "years_explore": year_table(panel, rows[CHECKED], pool, bb.FIRST_T),
                "without_finmind": kept_share(mine, without, pool, FIRST[pool]),
                "sources": ra.overlap_block([r[:3] for r in mine], pool),
                "sources_explore": ra.overlap_block(
                    [r[:3] for r in rows[CHECKED]], pool
                ),
            }
        ec.write_json(out / "inventory.json", result)
        (out / "inventory.md").write_text(inventory_markdown(result), "utf-8")
    else:
        result = returns(
            market, statuses, rows, segment, out, evidence, source, jobs, progress
        )
        lap("cells")
    peak = lib._load("backtest_research").peak_memory_gb()
    ec.write_json(
        out / "timings.json",
        {
            **{key: round(value, 1) for key, value in timings.items()},
            "elapsed": round(time.monotonic() - started, 1),
            "peak_memory_gb": None if peak is None else round(peak, 2),
        },
    )
    return result


def returns(
    market, statuses, rows, segment, out, evidence, source, jobs, progress
) -> dict[str, Any]:
    """The published cells first, all of them; then the early segment."""

    panel = market.panel
    ended = bb.last_bars(panel, statuses)
    asked = bb.exit_quote(market, ended)
    ends = {
        CHECKED: bb.segment_end(panel.sessions, segment),
        "early": max(k for k, d in enumerate(panel.sessions) if d <= EARLY_LAST),
    }
    wanted = cell_names()

    def one(name: str, names: Callable) -> Callable[[int], Traded]:
        def work(at: int) -> Traded:
            pool, hold = wanted[at]
            quote = mg.remembered(asked)
            return trade(panel, names(rows[name], pool), ended, quote, ends[name], hold)

        return work

    explore = {}
    for (pool, hold), got in zip(
        wanted, ra.spread(one(CHECKED, names_of), len(wanted), jobs)
    ):
        checked_cell(got, f"{CHECKED}-{pool}-K{hold}", evidence)
        explore[pool, hold] = got
        progress(f"{CHECKED} {pool} K={hold}: as published")
    cells = {}
    for (pool, hold), got in zip(
        wanted, ra.spread(one("early", early_names), len(wanted), jobs)
    ):
        found = compared(got.series, hold)
        cell = {
            "pool": pool,
            "hold": hold,
            "main": MAIN[pool] == hold,
            "bound": mg.MEANINGFUL / hold,
            "family": FAMILY,
            **got.block,
            **found,
            "with_explore": together(got, explore[pool, hold], hold),
        }
        if cell["main"]:
            expectancy = got.block["lists"]["top5"]["trades"]["expectancy"]
            cell["outcome"] = outcome(expectancy, found["less_pool"])
        cells[pool, hold] = cell
        name = f"{pool}-K{hold}"
        ec.write_json(out / "cells" / f"{name}.json", {"source": source, **cell})
        mg.write_rows(
            out / "daily" / f"{name}.csv",
            ["date", *got.series],
            [
                [d.isoformat(), *v]
                for d, *v in zip(got.dates, *got.series.values(), strict=True)
            ],
        )
    batches = {}
    for pool in MAIN:
        names = early_names(rows["early"], pool)
        batches[pool] = batch(panel, names, ended, mg.remembered(asked), ends["early"])
        ec.write_json(
            out / "batch" / f"{pool}.json", {"source": source, **batches[pool]}
        )
    (out / "summary.md").write_text(markdown(cells, batches, source), "utf-8")
    return {"cells": cells, "batches": batches}


# --- the reports --------------------------------------------------------------------------------------------

OUTCOMES = {
    "behind": "X 校正後區間整段 < 0：在 #1 提案這一區不做，或只留研究預覽",
    "ahead": "E > 0 而且 X > 0（只看平均的正負，分不分得出來看區間）：在 #1 問使用者要不要用這段歷史代替 60 日",
    "unsupported": "其他：這段歷史不支持決策條件第 4 點",
}


def _share(value: float | None, digits: int = 1) -> str:
    return "—" if value is None else ec._pct(value, digits)


def inventory_markdown(result: Mapping[str, Any]) -> str:
    inputs = result["inputs"]
    lines = [
        f"# 早年段盤點（{TOOL} 第 {VERSION} 版，#{DESIGN}），不看報酬",
        "",
        f"- `definitions_sha256` `{result['source']['definitions_sha256']}`",
        f"- FinMind：{json.dumps(result['source']['finmind'])}",
        f"- 上市法人滿 5 天的第一個名單日 {inputs['first_list_date_with_5_twse_sessions']}；"
        f"月營收第一個公布日 {inputs['first_revenue_announcement']}",
        f"- 早年段 {inputs['sessions']} 個交易日，整天沒有外資值："
        f"{json.dumps(inputs['sessions_without'])}",
        f"- 逐年列數：{json.dumps(inputs['rows_by_year'])}",
        "",
    ]
    for pool, found in result["pools"].items():
        rows = []
        for key, label in (("years", "早年段"), ("years_explore", "探索段")):
            for year, b in found[key].items():
                cells = [b["universe"].get(x, {}) for x in ("TPEx", "TWSE")]
                rows.append(
                    [label, year, b["list_dates"], f"{b['size'][0]:.1f}",
                     f"{b['size'][1]}～{b['size'][2]}", b["under_top"],
                     _share(b["top_tpex"]), b["limit_hits"],
                     *(x for c in cells for x in (
                         f"{c.get('stocks_a_day', 0):.0f}",
                         _share(c.get("missing_today")),
                         _share(c.get("without_a_ratio"))))]
                )  # fmt: skip
        lines += [f"## {hp.POOLS[pool]}", ""]
        lines += hp.table(
            ["段", "年", "名單日", "平均檔數", "最少～最多", "不滿 5 檔的天數",
             "前 5 名裡的上櫃", "漲停級漲幅命中", "母體上櫃檔數", "上櫃當天缺外資",
             "上櫃沒有 5 日比率", "母體上市檔數", "上市當天缺外資", "上市沒有 5 日比率"],
            rows,
        )  # fmt: skip
        lines += ["", "前 5 名和「上櫃法人全部缺值」重建出來的重疊：", ""]
        lines += hp.table(
            ["年", "重疊", "有變的天數", "名單日"],
            [
                [year, _share(b["overlap"]), b["days_changed"], b["list_dates"]]
                for year, b in found["without_finmind"].items()
            ],
        )
        lines += ["", "各來源的占比，與拿掉一項後前 5 名的重疊：", ""]
        rows = []
        for key, label in (("sources", "早年段"), ("sources_explore", "探索段")):
            for drop, b in found[key]["ablations"].items():
                rows.append(
                    [label, ra.NAMES[drop], _share(b["share_of_top"]),
                     _share(b["share_of_pool"]), _share(b["overlap"])]
                )  # fmt: skip
        lines += hp.table(["段", "項目", "占前 5 名", "占池", "拿掉後重疊"], rows)
        lines.append("")
    return "\n".join(lines) + "\n"


def _needed(both: Mapping[str, Any]) -> str:
    return " ／ ".join(str(both[k].get("joint_days_needed", "—")) for k in both)


def _more(both: Mapping[str, Any]) -> str:
    """The days still missing with each block length."""

    return " ／ ".join(
        str(max(0, one["joint_days_needed"] - one["days"]))
        if "joint_days_needed" in one
        else "—"
        for one in both.values()
    )


def markdown(cells, batches, source) -> str:
    def head(cell) -> list[Any]:
        return [hp.POOLS[cell["pool"]], f"{cell['hold']}{'（主看）' if cell['main'] else ''}"]  # fmt: skip

    main = [c for c in cells.values() if c["main"]]
    verdict = [
        [*head(c), ec._pct(c["lists"]["top5"]["trades"]["expectancy"]),
         ra._daily(c["less_pool"]["main"]["mean"]),
         *(ra._range(c["less_pool"][k], "joint_") for k in ("main", "wide")),
         ra._plain(c["bound"]), c["less_pool"]["main"]["days"],
         _needed(c["less_pool"]), _more(c["less_pool"]), OUTCOMES[c["outcome"]]]
        for c in main
    ]  # fmt: skip
    detail, trades, both = [], [], []
    for c in cells.values():
        for key, label in (
            ("less_pool", "前 5 名 − 同池"),
            ("less_taiex", "前 5 名 − 加權指數"),
            ("alone", "前 5 名自己"),
        ):
            m, w = c[key]["main"], c[key]["wide"]
            detail.append(
                [*head(c), label, m["days"], ra._daily(m["mean"]), ra._range(m),
                 ra._range(w), ra._range(m, "joint_"), ra._range(w, "joint_")]
            )  # fmt: skip
        for key, label in (("top5", "前 5 名"), ("pool", "同池等權")):
            b = c["lists"][key]
            t = b["trades"]
            trades.append(
                [*head(c), label, c["first_list_date"], c["last_list_date"],
                 c["last_session"], c["list_dates"], c["independent"], b["bought"],
                 b["limit_up"], b["not_tradable"], b["unsold"], b["no_cash"],
                 t["trades"], ec._pct(t.get("expectancy")),
                 _share(t.get("win_rate")), ec._pct(t.get("tail_p05")),
                 ec._pct(b["return"]), ec._pct(b["max_drawdown"])]
            )  # fmt: skip
        a = c["with_explore"]
        both.append(
            [*head(c), ec._pct(c["lists"]["top5"]["trades"]["expectancy"]),
             ec._pct(a["trades"]["expectancy"]),
             ra._daily(c["less_pool"]["main"]["mean"]),
             ra._daily(a["less_pool"]["main"]["mean"]),
             ra._range(a["less_pool"]["main"]), ra._range(a["less_pool"]["wide"]),
             ra._daily(a["less_taiex"]["main"]["mean"]),
             ra._range(a["less_taiex"]["main"]), a["less_pool"]["main"]["days"]]
        )  # fmt: skip
    same = []
    for pool, b in batches.items():
        for hold, x in b["holds"].items():
            same.append(
                [hp.POOLS[pool], hold, b["list_dates"], x["trades"]["trades"],
                 ec._pct(x["trades"]["expectancy"]), ra._daily(x["per_session"]),
                 _share(x["trades"]["win_rate"]), ec._pct(x["trades"]["tail_p05"]),
                 *(v for key in ("less_pool", "less_taiex") for v in (
                     ec._points(x[key]["main"]["mean"]),
                     ra._range(x[key]["main"], text=ec._points)))]
            )  # fmt: skip
    interval = ["95% 區間", "95% 區間（60 日區塊）"]
    sections = {
        "結論（條件事先寫死）": hp.table(
            ["池", "K", "E：每筆淨報酬", "X：每日平均", "X 校正後區間",
             "X 校正後區間（60 日區塊）", "界線", "交易日", "要多少交易日（兩種區塊）",
             "還差多少交易日", "落在哪一列"],
            verdict,
        ),
        "每日差的區間（百分點）": hp.table(
            ["池", "K", "比較", "交易日", "平均", *interval, "校正後區間",
             "校正後區間（60 日區塊）"],
            detail,
        ),
        "成交與每筆": hp.table(
            ["池", "K", "名單", "第一個名單日", "最後一個名單日", "最後一個交易日",
             "名單日", "獨立樣本", "買進", "鎖漲停", "停牌或沒有日線", "段末沒賣掉",
             "沒有現金", "已賣出", "每筆淨報酬", "勝率", "尾損 p05", "整段報酬",
             "最大回撤"],
            trades,
        ),
        "早年段＋探索段（探索段先前看過，不下結論）": hp.table(
            ["池", "K", "E：早年段", "E：合併", "X：早年段", "X：合併",
             *interval, "對加權指數：合併", "95% 區間", "合併交易日"],
            both,
        ),
        "同一批買進，5／10／20 日（每筆，百分點；未校正）": hp.table(
            ["池", "K", "名單日", "筆數", "每筆淨報酬", "÷ K", "勝率", "尾損 p05",
             "對同池", "95% 區間", "對加權指數", "95% 區間"],
            same,
        ),
    }  # fmt: skip
    lines = [
        f"# 早年段（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 定義：[核准]({APPROVAL})、[草案]({PROPOSAL})、[決定]({DECISION})",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        f"- 校正後區間：兩個主看的比較一起 95%（Bonferroni，{FAMILY} 個）",
        *(f"- {note}" for note in NOTES),
        "",
    ]
    for title, table in sections.items():
        lines += [f"## {title}", "", *table, ""]
    return "\n".join(lines)


# --- the command line -----------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", help="the folder of 1896/ and 1905/ (read only)")
    parser.add_argument(
        "--inventory", action="store_true", help="count names only: no return"
    )
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if not args.inventory and not args.evidence:
        parser.error("--evidence is needed without --inventory")
    db, out, lists = Path(args.db), Path(args.out), Path(args.lists)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    evidence = {n: Path(args.evidence or ".") / n for n in ("1896", "1905")}
    try:
        if not args.inventory and not DECISION:
            raise EarlyError("the definitions are not approved yet: --inventory only")
        for folder in (lists, *(evidence.values() if args.evidence else ())):
            if out.resolve().is_relative_to(folder.resolve()):
                raise EarlyError("--out is inside an evidence directory (read only)")
        if out.exists() and any(out.iterdir()):
            raise EarlyError("--out is not empty; use a new one")
        out.mkdir(parents=True, exist_ok=True)
        with mb.reading(db):
            run(
                db, out, lists, evidence, args.inventory, args.jobs,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )  # fmt: skip
    except (EarlyError, ra.AblationError, mb.MomentumError, mg.GapError) as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
