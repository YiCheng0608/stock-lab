"""The trend and swing zones on the last 60 list dates of the used segment
(#1993, #1314 item 166; #1 決定 8248590933).

只列不判: the used segment has been looked at many times, so nothing here is
out-of-sample evidence.  Nothing is registered, and there is no option for a
segment, a window, a hold or a zone.  Which number leads to which proposal was
written in the issue before any return was read (``place``).

The lists, the de-duplication, the fills and the costs are the frozen ones,
imported: ``three_zone_preview`` 第 1 版 (``rebuild_one``, ``zone_lists``,
``dedupe``, ``day_rows``, ``stats``) and ``forward_watch``'s two zones
(``zone_sizing``, ``_simulated``, ``net_expectancy``, ``zone_rows``).  A hash
that is not the frozen one stops the run.

- A **common list date** has a candidate pool, and both zones' trades of it are
  due by the segment's last session (the swing zone's 20 sessions decide).
- The **main window** is the last ``WINDOW`` common list dates; the others are
  cut backwards from it, never overlapping, and a rest under ``WINDOW`` is left
  out.  The whole segment is every common list date.
- Every window starts in cash and ends when its last buy is due; no window
  shares a position with another.  A zone's empty day is a list date in cash.
- A trade is every buy sold (``forward_watch.net_expectancy``); the same with
  the first buy of a name only (``hold_grid.first_flags``) is listed beside it.

``--inventory`` rebuilds the lists and counts names and missing bars: no trade,
no return.  The whole run first compares the lists with ``evidence/1842``'s and
the swing zone's whole segment with ``evidence/1697``'s published cell; any
difference stops it before a window is traded.

The outputs carry no clock (``timings.json`` apart), so a rerun is
byte-identical.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import early_history as eh  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import forward_watch as fw  # noqa: E402
import hold_grid as hg  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402
import three_zone_preview as tzp  # noqa: E402

VERSION = 1
DESIGN = "1993"
TOOL = "zone_history"
DECISION = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8248590933"
LABEL = "只列不判：已用段是看過的樣本，不是樣本外證據"
SEGMENT = next(s for s in bb.SEGMENTS if s.key == "used")
FIRST, LAST = SEGMENT.first, SEGMENT.last  # 2024-09-30, 2026-11-13
WINDOW = 60  # common list dates
CHUNK = 25  # list dates rebuilt by one process at a time
CODES = ("TZT", "TZW")  # forward_watch's rows of the trend and the swing zone
MAIN, WHOLE = "main", "whole"
OVERLAP = "trend_swing"
OVERLAP_LIMIT = fw.TZ_OVERLAP_LIMIT  # above it
DRAWDOWN_LIMIT = fw.TZ_DRAWDOWN_LIMIT  # 5 points deeper, 5 exactly included
LISTS_FILE = "run1/lists/used.json"  # of evidence/1842
GRID_FILE = "run/tables.json"  # of evidence/1697
# backtest_data.md 持有期網格, 已用段・候選池, K = 20
PUBLISHED = {"win_rate": "43.5%", "expectancy": "1.72%", "max_drawdown": "-42.96%"}
PLACES = {
    "merge": "第 1 列：併區（趨勢區併進波段區）",
    "drop": "第 3 列：不做",
    "preview": "第 4 列：留在研究預覽",
    "unknown": "無法判定（缺數字）",
}
NOTES = (
    "已用段看過很多次，結果不能當成策略有效的證據，也不能拿來挑參數。",
    "趨勢區（CC3 去重後）在已用段是第一次跑；波段區整段的數字就是 #1697 公布過的那一格。",
    "主看的 60 天，抱 20 日只有約 3 個獨立樣本、抱 10 日約 6 個，接近丟銅板。",
    "兩區都沒有通過決策條件第 1 點（更早兩段歷史），所以沒有「獨立推薦」這個選項。",
)


class ZoneError(Exception):
    """The run does not hold what the issue promises."""


# --- the lists ---------------------------------------------------------------------------


@dataclass
class ListDay:
    """One list date: both pools and every zone's rows, by the preview."""

    item: bb.Day
    met: set[int]
    zones: dict[str, list[dict[str, Any]]]  # tzp.dedupe
    counts: dict[str, Any]  # tzp.day_rows

    @property
    def day(self) -> date:
        return self.item.day

    @property
    def pool(self) -> list[int]:
        return [pick.instrument_id for pick in self.item.candidate]

    def names(self, code: str) -> list[int]:
        """The zone's names after the de-duplication, not refilled."""

        return [
            row["pick"].instrument_id
            for row in self.zones[fw.TZ_ZONES[code]]
            if row["status"] == tzp.PICK
        ]


def list_day(panel: lib.Panel, item: bb.Day, met: set[int]) -> ListDay:
    _picks, counts = tzp.day_rows(panel, item, met)
    return ListDay(item, met, tzp.dedupe(tzp.zone_lists(item, met)), counts)


def rebuild(
    panel: lib.Panel,
    db: Path,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> list[ListDay]:
    """Every list date of the segment, once: the TAIEX sessions with the
    pools' history behind them and a buy session by ``LAST``."""

    calendar = eh.taiex_days(panel)
    wanted = set(eh.list_days(panel, FIRST, LAST))
    chosen = [
        at for at in tzp.list_positions(calendar, FIRST) if calendar[at] in wanted
    ]

    def part(number: int) -> list[tuple[Any, ...]]:
        """Plain values: they come back from another process."""

        session, engine = ra.session_of(db)
        try:
            out = []
            for at in chosen[number * CHUNK : (number + 1) * CHUNK]:
                item, met = tzp.rebuild_one(panel, calendar, at, session)
                pools = [
                    [(p.instrument_id, p.rank, tuple(p.sources)) for p in pool]
                    for pool in (item.short, item.candidate)
                ]
                out.append((item.day, *pools, sorted(met)))
            return out
        finally:
            session.close()
            engine.dispose()

    days = []
    for rows in ra.spread(part, math.ceil(len(chosen) / CHUNK), jobs):
        for day, short, candidate, met in rows:
            pools = [[bb.Pick(*p) for p in pool] for pool in (short, candidate)]
            days.append(list_day(panel, bb.Day(day, *pools, {}, ""), set(met)))
        progress(f"rebuilt {days[-1].day} ({len(days)}/{len(chosen)})")
    return days


def positions_of(panel: lib.Panel) -> dict[date, int]:
    return {day: at for at, day in enumerate(panel.sessions)}


def common_days(
    days: Sequence[ListDay], position: Mapping[date, int], end: int
) -> list[ListDay]:
    """The list dates with a candidate pool whose trades are due by session
    ``end`` in both zones."""

    longest = max(fw.zone_sizing(code)["hold"] for code in CODES)
    return [d for d in days if d.item.candidate and position[d.day] + longest <= end]


def windows_of(common: Sequence[ListDay]) -> list[list[ListDay]]:
    """The main window first, then the ones before it, ``WINDOW`` list dates
    each; a rest under ``WINDOW`` is left out."""

    out = []
    stop = len(common)
    while stop >= WINDOW:
        out.append(list(common[stop - WINDOW : stop]))
        stop -= WINDOW
    if not out:
        raise ZoneError(f"{len(common)} common list dates, the window needs {WINDOW}")
    return out


def against_1842(days: Sequence[ListDay], stored: Sequence[Sequence[Any]]) -> None:
    """Refuses a list date whose two pools are not #1842's, name by name."""

    rows = [
        [
            d.day.isoformat(),
            [[pick.instrument_id] for pick in d.item.short],
            [[pick.instrument_id] for pick in d.item.candidate],
        ]
        for d in days
    ]
    eh.against_1842(rows, stored)


# --- the inventory (no return) --------------------------------------------------------------


def missing_bars(
    market,
    days: Sequence[ListDay],
    names: Callable[[ListDay], Sequence[int]],
    hold: int,
    end: int,
) -> dict[str, Any]:
    """The stocks without a bar, or with one that cannot trade, on a session
    from the buy to the K-th; counts of the stock-sessions held."""

    panel = market.panel
    position = positions_of(panel)
    held = bad = picks = touched = 0
    stocks: dict[int, dict[str, set[date]]] = {}
    for d in days:
        buy = position[d.day] + 1
        for name in names(d):
            picks += 1
            lacking = 0
            for s in range(buy, min(buy + hold - 1, end) + 1):
                held += 1
                quote = market.quote(name, s)
                if quote is not None and quote.tradable:
                    continue
                lacking += 1
                kind = "no_bar" if quote is None else "not_tradable"
                stocks.setdefault(name, {}).setdefault(kind, set()).add(
                    panel.sessions[s]
                )
            bad += lacking
            touched += lacking > 0
    return {
        "picks": picks,
        "picks_touched": touched,
        "stock_sessions": held,
        "missing": bad,
        "stocks": [
            {
                "symbol": panel.symbols[name][1],
                "name": panel.symbols[name][2],
                **{
                    kind: [day.isoformat() for day in sorted(found)]
                    for kind, found in sorted(kinds.items())
                },
            }
            for name, kinds in sorted(
                stocks.items(), key=lambda pair: panel.symbols[pair[0]][1]
            )
        ],
    }  # fmt: skip


def chip_share(panel: lib.Panel, day: date) -> dict[str, float | None]:
    """Of the stocks with a bar on ``day``, the share with a foreign value."""

    counts: Counter = Counter()
    for name in panel.listed.get(day, ()):
        item = panel.series[name]
        value = item.chips["foreign_buy"][item.position[day]]
        exchange = panel.symbols[name][0]
        counts[exchange, "all"] += 1
        counts[exchange, "known"] += value == value
    return {
        exchange: eh.share(counts[exchange, "known"], counts[exchange, "all"])
        for exchange in ("TWSE", "TPEx")
    }


def inventory_block(market, days: Sequence[ListDay], end: int) -> dict[str, Any]:
    panel = market.panel
    position = positions_of(panel)
    first, last = position[days[0].day], position[days[-1].day]
    chips = [chip_share(panel, d.day) for d in days]
    longest = max(fw.zone_sizing(code)["hold"] for code in CODES)
    held = range(first + 1, min(last + longest, end) + 1)
    return {
        **span_block(days),
        "sessions_without_a_list_date": last - first + 1 - len(days),
        "no_short_pool": [d.day.isoformat() for d in days if not d.item.short],
        "pool_size": [min(len(d.pool) for d in days), max(len(d.pool) for d in days)],
        "taiex_missing": [
            panel.sessions[s].isoformat()
            for s in held
            if not panel.index_close.get(panel.sessions[s])
        ],
        "least_chip_share": {
            exchange: min(
                (c[exchange] for c in chips if c[exchange] is not None), default=None
            )
            for exchange in ("TWSE", "TPEx")
        },
        "counts": tzp.stats([d.counts for d in days]),
        "missing": {
            code: {
                "zone": missing_bars(
                    market, days, lambda d, code=code: d.names(code), hold, end
                ),
                "pool": missing_bars(market, days, lambda d: d.pool, hold, end),
            }
            for code, hold in (
                (code, fw.zone_sizing(code)["hold"]) for code in CODES
            )
        },
    }  # fmt: skip


# --- the trades ------------------------------------------------------------------------------


def span_block(days: Sequence[ListDay]) -> dict[str, Any]:
    return {
        "list_dates": len(days),
        "first_list_date": days[0].day.isoformat(),
        "last_list_date": days[-1].day.isoformat(),
    }


def trades_of(positions: Sequence[Any]) -> dict[str, Any]:
    """Every sold trade net of its costs, and the first buy of a name only."""

    flags = hg.first_flags(positions)
    paid = [pr.paid_return(p) for p in positions]
    every = [value for value in paid if value is not None]
    first = [v for v, dup in zip(paid, flags, strict=True) if v is not None and not dup]
    net = fw.net_expectancy(list(positions))
    block = bb.trade_block(every)
    if (block["trades"], block.get("expectancy")) != (net["trades"], net["mean"]):
        raise ZoneError("the trades are not forward_watch's net_expectancy")
    return {"all": block, "first_only": bb.trade_block(first), "duplicates": sum(flags)}


@dataclass
class Traded:
    """One zone over one window."""

    dates: list[date]
    returns: dict[str, list[float | None]]  # zone, pool, taiex: daily
    positions: list[Any]
    block: dict[str, Any]


def trade(
    market,
    days: Sequence[ListDay],
    code: str,
    ended: Mapping[int, tuple[int, float]],
    quote: Callable,
    end: int,
) -> Traded:
    """The zone's names and its pool, all of it, from cash until the window's
    last buy is due, in ``forward_watch``'s own simulation."""

    panel = market.panel
    position = positions_of(panel)
    sizing = fw.zone_sizing(code)
    hold = sizing["hold"]
    first, last = position[days[0].day] + 1, position[days[-1].day] + hold
    if last > end:
        raise ZoneError(f"{code}: {days[-1].day} is not due by session {end}")
    gone = {"zone": Counter(), "pool": Counter()}

    def tradable(key: str, names: Callable[[ListDay], list[int]]):
        lists = {position[d.day] + 1: names(d) for d in days}
        return tzp.bb.tradable_picks(lists, ended, gone[key])

    planned = SimpleNamespace(
        picks=tradable("zone", lambda d: d.names(code)),
        population=tradable("pool", lambda d: d.pool),
        rows=[],
        coverage={},
    )
    run = fw._simulated({"panel": panel}, code, sizing, planned, quote, first, last)
    mine, pool = run["returns"]
    counts, positions = run["counts"][code], run["positions"]
    trades = trades_of(positions)
    fills = hg.fills(
        counts, gone["zone"]["gone_before_buy"], positions, trades["duplicates"]
    )
    fills["no_cash"] = counts.get("no_cash", 0)
    fills["unsold"] = counts.get("unsold", 0)
    listed = sum(len(d.names(code)) for d in days)
    if fills["due"] + fills["no_cash"] != listed:
        raise ZoneError(f"{code}: {listed} names listed, {fills} accounted for")
    zone = fw.TZ_ZONES[code]
    stats = tzp.stats([d.counts for d in days])
    drawdown, pool_drawdown = pr.max_drawdown(mine), pr.max_drawdown(pool)
    block = {
        "code": code,
        "zone": zone,
        "hold": hold,
        **span_block(days),
        "first_session": panel.sessions[first].isoformat(),
        "last_session": panel.sessions[last].isoformat(),
        "independent": len(days) // hold,
        "counts": stats["zones"][zone],
        "overlaps": {key: value["mean"] for key, value in stats["overlaps"].items()},
        "fills": fills,
        "trades": trades,
        "return": ec.compounded(mine),
        "pool_return": ec.compounded(pool),
        "less_pool": bb.excess_block(mine, pool),
        "less_taiex": bb.excess_block(mine, run["taiex"]),
        "max_drawdown": drawdown,
        "pool_max_drawdown": pool_drawdown,
        "drawdown_gap": round(drawdown - pool_drawdown, 12),
    }
    return Traded(
        run["dates"],
        {"zone": mine, "pool": pool, "taiex": run["taiex"]},
        positions,
        block,
    )  # fmt: skip


def against_1697(block: Mapping[str, Any], cell: Mapping[str, Any]) -> dict[str, Any]:
    """The swing zone over the whole segment is #1697's candidate pool, top 5,
    K = 20: the fills, trades and curve, unrounded, and the figures as
    published.  Refuses any difference."""

    top, pool = cell["top5"], cell["pool"]
    first = block["trades"]["first_only"]
    pairs = {
        **{
            key: (block[key], top[key])
            for key in ("first_list_date", "last_list_date", "list_dates",
                        "first_session", "last_session")
        },
        "independent": (block["independent"], top["samples"]["independent"]),
        **{key: (block["fills"][key], value) for key, value in top["fills"].items()},
        **{
            key: (first[key], top["all"][key])
            for key in ("trades", "win_rate", "expectancy", "tail_p05", "worst")
        },
        "return": (block["return"], top["all"]["return"]),
        "max_drawdown": (block["max_drawdown"], top["all"]["max_drawdown"]),
        "pool_return": (block["pool_return"], pool["all"]["return"]),
        "pool_max_drawdown": (block["pool_max_drawdown"], pool["all"]["max_drawdown"]),
        "t_less_pool": (block["less_pool"]["t"], top["all"]["vs_pool"]["t"]),
        "t_less_taiex": (block["less_taiex"]["t"], top["all"]["vs_taiex"]["t"]),
    }  # fmt: skip
    for key, (mine, theirs) in pairs.items():
        same = mine == theirs or (
            isinstance(mine, float)
            and isinstance(theirs, float)
            and math.isclose(mine, theirs, rel_tol=1e-9)
        )
        if not same:
            raise ZoneError(f"#1697's {key} is {theirs}, not {mine}")
    shown = {
        "win_rate": ec._pct(first["win_rate"], 1),
        "expectancy": ec._pct(first["expectancy"]),
        "max_drawdown": ec._pct(block["max_drawdown"]),
    }
    if shown != PUBLISHED:
        raise ZoneError(f"{shown} is not the published {PUBLISHED}")
    return {"compared": sorted(pairs), "published": shown}


# --- the table fixed beforehand ------------------------------------------------------------------


def failing(net: float | None, gap: float | None) -> dict[str, bool] | None:
    """The third row's two conditions on one window; None without a number."""

    if net is None or gap is None:
        return None
    return {"net": net <= 0, "drawdown": round(gap, 12) <= DRAWDOWN_LIMIT}


def place(
    code: str, main: Mapping[str, Any], whole: Mapping[str, Any]
) -> dict[str, Any]:
    """The row of the issue's table one zone falls on, from its main window and
    the whole segment.  ``alone`` is the third or fourth row without the
    merge, listed for the trend zone when the first row holds."""

    shares = {MAIN: main["overlaps"][OVERLAP], WHOLE: whole["overlaps"][OVERLAP]}
    over = [value is not None and value > OVERLAP_LIMIT for value in shares.values()]
    state = "both" if all(over) else "one" if any(over) else "none"
    found = {
        key: failing(b["trades"]["all"].get("expectancy"), b["drawdown_gap"])
        for key, b in ((MAIN, main), (WHOLE, whole))
    }
    if found[MAIN] is None:
        alone = "unknown"
    else:
        alone = "drop" if any(found[MAIN].values()) else "preview"
    merged = state == "both" and code == "TZT"
    return {
        "overlap": shares,
        "overlap_state": state,
        "place": "merge" if merged else alone,
        "alone": alone,
        "failing": found,
        "whole_agrees": {
            key: found[MAIN][key] == found[WHOLE][key] for key in found[MAIN]
        }
        if found[MAIN] and found[WHOLE]
        else None,
    }


def ranks(blocks: Sequence[Mapping[str, Any]]) -> dict[str, int | None]:
    """Where the first block stands among all of them, 1 the highest."""

    def rank(read: Callable[[Mapping[str, Any]], float | None]) -> int | None:
        values = [read(block) for block in blocks]
        if values[0] is None:
            return None
        return 1 + sum(v is not None and v > values[0] for v in values[1:])

    return {
        "of": len(blocks),
        "expectancy": rank(lambda b: b["trades"]["all"].get("expectancy")),
        "drawdown_gap": rank(lambda b: b["drawdown_gap"]),
        "less_pool": rank(lambda b: b["less_pool"].get("excess")),
        "less_taiex": rank(lambda b: b["less_taiex"].get("excess")),
    }


# --- the definitions -------------------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    own = [
        ListDay, list_day, rebuild, positions_of, common_days, windows_of,
        against_1842, span_block, trades_of, trade, against_1697, failing, place, ranks,
    ]  # fmt: skip
    imported = [
        eh.taiex_days, eh.list_days, eh.against_1842, ra.session_of, ec.compounded,
        fw.zone_sizing, fw._simulated, fw.net_expectancy, fw.zone_rows,
        hg.first_flags, hg.fills, pp.duplicate_flags,
        bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.trade_block,
        bb.excess_block, pr.simulate, pr.with_cash, pr.no_cash, pr.paid_return,
        pr.buy_units, pr.sale_proceeds, pr.daily_returns, pr.max_drawdown,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "decision": DECISION,
        "segment": [FIRST.isoformat(), LAST.isoformat()],
        "window": WINDOW,
        "zones": {code: fw.zone_sizing(code) for code in CODES},
        "overlap": [OVERLAP, OVERLAP_LIMIT],
        "drawdown_limit": DRAWDOWN_LIMIT,
        "places": PLACES,
        "published": PUBLISHED,
        "load_days": tzp.LOAD_DAYS,
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "three_zone_preview": [tzp.VERSION, tzp.FROZEN_SHA256],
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


def source_problems() -> list[str]:
    """Refuse when a zone is not the one frozen (its version and hashes)."""

    return list(dict.fromkeys(p for code in CODES for p in fw.source_problems(code)))


# --- the run ----------------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    evidence: Path,
    inventory: bool = False,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``evidence`` is the folder of ``1842/`` and ``1697/``."""

    timings, started = {}, time.monotonic()

    def lap(name: str) -> None:
        timings[name] = time.monotonic() - started - sum(timings.values())
        progress(f"{name}: {timings[name]:.0f} s")

    copy = pr.copy_facts(db)
    source = {
        "evidence_1842_sha256": mg.verify_1875(evidence / "1842", [LISTS_FILE]),
        "evidence_1697_sha256": mg.verify_1875(evidence / "1697", [GRID_FILE]),
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "definitions_sha256": definitions_sha256(),
        "zones_sha256": tzp.FROZEN_SHA256,
        "tool_commit": lib._load("explore_research").tool_commit(),
    }
    market = pr.load_market(
        db,
        FIRST - timedelta(days=tzp.LOAD_DAYS),
        out / fw.RAW_DIR_NAME,
        end=LAST,
        capital_reduction=tzp.CAPITAL_REDUCTION,
    )
    panel = market.panel
    if panel.sessions[-1] != LAST:
        raise ZoneError(f"the last session read is {panel.sessions[-1]}, not {LAST}")
    end = len(panel.sessions) - 1
    lap("load_market")
    days = rebuild(panel, db, jobs, progress)
    against_1842(days, ec.read_json(evidence / "1842" / LISTS_FILE)["days"])
    progress(f"{len(days)} list dates: #1842's")
    common = common_days(days, positions_of(panel), end)
    windows = windows_of(common)
    lap("lists")
    result: dict[str, Any] = {
        "source": source,
        "list_dates": len(days),
        "no_candidate_pool": [d.day.isoformat() for d in days if not d.item.candidate],
        "common": span_block(common),
        "windows": [span_block(w) for w in windows],
        "left_out": len(common) - WINDOW * len(windows),
    }
    if inventory:
        for name, part in ((MAIN, windows[0]), (WHOLE, common)):
            result[name] = inventory_block(market, part, end)
        result["empty_by_window"] = [
            {
                code: tzp.stats([d.counts for d in w])["zones"][fw.TZ_ZONES[code]]
                for code in CODES
            }
            for w in windows
        ]
        ec.write_json(out / "inventory.json", result)
        lap("inventory")
    else:
        returns(market, db, out, evidence, result, common, windows, end, progress)
        lap("trades")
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
    market, db: Path, out: Path, evidence: Path, result: dict[str, Any],
    common: Sequence[ListDay], windows: Sequence[Sequence[ListDay]], end: int,
    progress: Callable[[str], None],
) -> None:  # fmt: skip
    """The published cell first; then both zones, every window."""

    panel = market.panel
    ended = bb.last_bars(panel, fw.r60.statuses_of(db))
    quote = mg.remembered(bb.exit_quote(market, ended))
    swing = trade(market, common, "TZW", ended, quote, end)
    grid = ec.read_json(evidence / "1697" / GRID_FILE)
    cell = grid["segments"]["used"]["pools"]["candidate_pool"]["20"]
    result["check_1697"] = against_1697(swing.block, cell)
    progress("the swing zone's whole segment: #1697's")
    result["zones"] = {}
    trades, daily = [], []
    for code in CODES:
        whole = (
            swing if code == "TZW" else trade(market, common, code, ended, quote, end)
        )
        mine = [trade(market, w, code, ended, quote, end) for w in windows]
        parts = {WHOLE: whole, **{f"w{n}": t for n, t in enumerate(mine, start=1)}}
        blocks = [t.block for t in mine]
        result["zones"][code] = {
            "whole": whole.block,
            "windows": blocks,
            "place": place(code, blocks[0], whole.block),
            "ranks": ranks(blocks),
        }
        for name, t in parts.items():
            flags = hg.first_flags(t.positions)
            for p, dup in zip(t.positions, flags, strict=True):
                trades.append(
                    [code, name, panel.sessions[p.bought - 1].isoformat(),
                     panel.symbols[p.instrument_id][1],
                     panel.sessions[p.bought].isoformat(),
                     "" if p.sold is None else panel.sessions[p.sold].isoformat(),
                     p.how, pr.paid_return(p), int(dup)]
                )  # fmt: skip
            daily += [
                [code, name, d.isoformat(), *values]
                for d, *values in zip(t.dates, *t.returns.values(), strict=True)
            ]
        progress(f"{code}: {len(mine)} windows")
    picks = []
    for code in CODES:
        zone = fw.TZ_ZONES[code]
        listed = [
            {"day": d.day, "rows": d.zones[zone], "met": d.met, "pool": d.pool}
            for d in common
        ]
        rows = fw.zone_rows(panel, zone, listed)
        picks += [[code, *row.values()] for row in rows]
    mg.write_rows(out / "picks.csv", ["zone", *rows[0]], picks)
    mg.write_rows(
        out / "trades.csv",
        ["zone", "window", "list_date", "symbol", "bought", "sold", "how", "net",
         "duplicate"],
        trades,
    )  # fmt: skip
    mg.write_rows(
        out / "daily.csv",
        ["zone", "window", "date", "zone_return", "pool_return", "taiex"],
        daily,
    )
    ec.write_json(out / "tables.json", result)
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")


# --- the report --------------------------------------------------------------------------------------


def _t(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def _versus(block: Mapping[str, Any]) -> str:
    if not block.get("days"):
        return "—"
    return f"{ec._points(block['excess'])}（t {_t(block['t'])}）"


def _window_rows(zone: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    main, *others = zone["windows"]
    return [
        ("**主看**", main),
        ("整個已用段", zone["whole"]),
        *((f"往前第 {n} 窗", b) for n, b in enumerate(others, start=1)),
    ]


def markdown(result: Mapping[str, Any]) -> str:
    source, zones = result["source"], result["zones"]
    lines = [
        f"# 趨勢、波段兩區的歷史回測（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 依據：[決定]({DECISION})；規則 `three_zone_preview` 第 {tzp.VERSION} 版 "
        f"`{source['zones_sha256']}`",
        f"- `tool_commit` `{source['tool_commit']}`；`definitions_sha256` "
        f"`{source['definitions_sha256']}`",
        f"- 研究 DB：最新交易日 {source['latest']}，alembic `{source['alembic']}`",
        f"- 名單日 {result['list_dates']} 天，共同名單日 "
        f"{result['common']['list_dates']} 天（{result['common']['first_list_date']}～"
        f"{result['common']['last_list_date']}）；{len(result['windows'])} 個 {WINDOW} "
        f"日窗，最前面剩 {result['left_out']} 天不足一窗，不列",
        "- 對帳：兩個池的名單和 #1842 相同；波段區整段和 #1697 的候選池 K＝20 相同"
        f"（勝率 {PUBLISHED['win_rate']}、淨期望 {PUBLISHED['expectancy']}、最大回撤 "
        f"{PUBLISHED['max_drawdown']}）",
        *(f"- {note}" for note in NOTES),
        "",
        "## 落在哪一列（讀報酬前寫死）",
        "",
    ]
    rows = []
    for code, zone in zones.items():
        at, main, whole = zone["place"], zone["windows"][0], zone["whole"]
        agrees = at["whole_agrees"]
        rows.append(
            [tzp.ZONES[main["zone"]]["name"],
             *(ec._pct(at["overlap"][key], 1) for key in (MAIN, WHOLE)),
             ec._pct(main["trades"]["all"].get("expectancy")),
             ec._pct(whole["trades"]["all"].get("expectancy")),
             ec._points(main["drawdown_gap"]), ec._points(whole["drawdown_gap"]),
             PLACES[at["place"]], PLACES[at["alone"]],
             "—" if agrees is None else "、".join(
                 f"{label}{'同' if agrees[key] else '不同'}"
                 for key, label in (("net", "淨期望"), ("drawdown", "回撤")))]
        )  # fmt: skip
    lines += hp.table(
        ["區", "趨勢對波段重疊：主看", "重疊：整段", "每筆淨期望：主看",
         "每筆淨期望：整段", "回撤差：主看（點）", "回撤差：整段（點）", "落在",
         "不看重疊時", "整段是否同方向"],
        rows,
    )  # fmt: skip
    if zones["TZT"]["place"]["overlap_state"] == "one":
        lines += ["", "第 2 列：重疊率只有一個超過 50%，兩個數字不一致。"]
    for zone in zones.values():
        listed = _window_rows(zone)
        main = zone["windows"][0]
        rank = zone["ranks"]
        lines += [
            "",
            f"## {tzp.ZONES[main['zone']]['name']}區（K＝{main['hold']}）",
            "",
            f"主看的 60 天在 {rank['of']} 個窗裡（1 是最高）：每筆淨期望第 "
            f"{rank['expectancy']}、回撤差第 {rank['drawdown_gap']}、對同池超額第 "
            f"{rank['less_pool']}、對加權指數超額第 {rank['less_taiex']}。",
            "",
        ]
        lines += hp.table(
            ["窗", "名單日", "天數", "獨立樣本", "空單天數", "不足 5 檔天數",
             "平均檔數", "趨勢對波段重疊", "短線對趨勢重疊（只列出）", "應買", "買進",
             "鎖漲停", "停牌或沒有日線", "已下市", "沒有現金", "期末沒賣掉"],
            [
                [label, f"{b['first_list_date']}～{b['last_list_date']}",
                 b["list_dates"], b["independent"], b["counts"]["empty_days"],
                 b["counts"]["under_top_days"], f"{b['counts']['mean_after']:.2f}",
                 ec._pct(b["overlaps"][OVERLAP], 1),
                 ec._pct(b["overlaps"]["short_trend"], 1),
                 *(b["fills"][key] for key in (
                     "due", "bought", "limit_up", "not_tradable", "gone_before_buy",
                     "no_cash", "unsold"))]
                for label, b in listed
            ],
        )  # fmt: skip
        lines.append("")
        lines += hp.table(
            ["窗", "筆數", "勝率", "每筆淨期望", "筆數（第一筆）", "勝率（第一筆）",
             "每筆淨期望（第一筆）", "整窗報酬", "對同池（點）", "對加權指數（點）",
             "最大回撤", "同池最大回撤", "差（點）"],
            [
                [label,
                 *(v for key in ("all", "first_only") for v in (
                     b["trades"][key]["trades"],
                     ec._pct(b["trades"][key].get("win_rate"), 1),
                     ec._pct(b["trades"][key].get("expectancy")))),
                 ec._pct(b["return"]), _versus(b["less_pool"]),
                 _versus(b["less_taiex"]), ec._pct(b["max_drawdown"]),
                 ec._pct(b["pool_max_drawdown"]), ec._points(b["drawdown_gap"])]
                for label, b in listed
            ],
        )  # fmt: skip
    return "\n".join(lines) + "\n"


# --- the command line -----------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument(
        "--evidence", required=True, help="the folder of 1842/ and 1697/ (read only)"
    )
    parser.add_argument(
        "--inventory", action="store_true", help="count names only: no return"
    )
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db, out, evidence = Path(args.db), Path(args.out), Path(args.evidence)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    problems += source_problems()
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        if out.resolve().is_relative_to(evidence.resolve()):
            raise ZoneError("--out is inside the evidence directory (read only)")
        if out.exists() and any(out.iterdir()):
            raise ZoneError("--out is not empty; use a new one")
        out.mkdir(parents=True, exist_ok=True)
        with mb.reading(db):
            run(
                db, out, evidence, args.inventory, args.jobs,
                progress=lambda text: print(text, file=sys.stderr, flush=True),
            )  # fmt: skip
    except (ZoneError, eh.EarlyError, mb.MomentumError, mg.GapError) as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return 3
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
