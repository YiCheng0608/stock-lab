"""The holding-period grid: both rebuilt pools held 1, 2, 3, 5, 7, 10, 15 and
20 sessions, stock picking and the trade apart (#1697, #1695 期 1).

只列不判，不計入多重比較累計，不得用來挑參數: a description, never a test.
No hypothesis is registered, no Bonferroni threshold is applied, and the
validation segment is never rebuilt nor written (#1695 修正 1、2).

The pools are #1604's (``backtest_baseline``: the same rebuild, segments,
engine and costs, imported); the metrics are docs/spec/perf_panel.md's
(``perf_panel.maturity``, ``duplicate_flags``; ``backtest_baseline``'s
``evaluate_block``, ``trade_block`` and ``excess_block``).  New here, and
written in docs/spec/backtest_data.md「持有期網格」: the fill rate, the payoff
ratio (平均賺賠比) and the cost per session (round trip ÷ K).

- **Stock picking**: the top ``TOP`` against the whole pool (the ranking),
  the whole pool against TAIEX (the pool), the top ``TOP`` against TAIEX.
- **The trade**: the buys due, made and missed (limit-up lock, not
  tradable, gone before the buy), the delayed sales and the duplicate holds;
  the holding period itself is the grid.

Read only (``mode=ro`` + ``query_only``) and refused as
``backtest_baseline`` (the production database, Taipei 21:30–23:30, too
little free memory).  Every row is ``historical_sim``.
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
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import perf_panel as pp  # noqa: E402
import portfolio_research as pr  # noqa: E402
import same_pool_compare as sp  # noqa: E402

VERSION = 1
DESIGN = "1697"
TOOL = "hold_grid"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1697#issuecomment-7889606875"
)
LABEL = "只列不判，不計入多重比較累計，不得用來挑參數"
GRID = (1, 2, 3, 5, 7, 10, 15, 20)
POOLS = ("short_pool", "candidate_pool")
HOLDS = {pool: GRID for pool in POOLS}
KEYS = ("top5", "pool")
TOP = bb.TOP
PAYOFF = "mean gain over the mean loss's absolute value; none without either"
FILL = "bought ÷ (bought + limit_up + not_tradable + gone_before_buy)"
COST_PER_SESSION = "same_pool_compare.round_trip_bps total ÷ K, a reference only"


# --- the new metrics -------------------------------------------------------------------


def payoff_ratio(returns: Sequence[float]) -> float | None:
    """平均賺賠比: the mean of the gains (> 0) over the absolute mean of the
    losses (< 0); a zero return is neither.  None when either side is empty."""

    gains = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    if not gains or not losses:
        return None
    return statistics.fmean(gains) / abs(statistics.fmean(losses))


def cost_per_session(hold: int) -> float:
    """The engine's round trip spread over the K sessions held (bps)."""

    return sp.round_trip_bps()["total_bps"] / hold


def due_names(
    names: Sequence[int],
    buy: int,
    ended: Mapping[int, tuple[int, float]],
    top: int | None,
) -> tuple[list[int], int]:
    """The names the engine reaches on a buy session and how many of them were
    gone: ``tradable_picks`` drops the gone ones first and ``simulate`` then
    takes the first ``top``, so a gone name ahead of the cut is due (and
    missed) and the ones behind it never are."""

    reached, gone = [], 0
    for instrument_id in names:
        if top is not None and len(reached) >= top:
            break
        last = ended.get(instrument_id)
        if last is not None and buy > last[0]:
            gone += 1
            continue
        reached.append(instrument_id)
    return reached, gone


def fills(
    counts: Mapping[str, int], gone: int, positions: Sequence[Any], duplicates: int
) -> dict[str, Any]:
    bought = counts.get("bought", 0)
    due = bought + counts.get("limit_up", 0) + counts.get("not_tradable", 0) + gone
    return {
        "due": due,
        "bought": bought,
        "fill_rate": bought / due if due else None,
        "limit_up": counts.get("limit_up", 0),
        "not_tradable": counts.get("not_tradable", 0),
        "gone_before_buy": gone,
        "delayed_sales": sum(1 for p in positions if p.how == "delayed"),
        "duplicate_holds": duplicates,
    }


def first_flags(positions: Sequence[Any]) -> list[bool]:
    """``perf_panel.duplicate_flags`` by instrument: the rule only compares a
    position with the same instrument's, so the flags are the same, without
    comparing every pair of the segment's positions."""

    flags = [False] * len(positions)
    by_name: dict[int, list[int]] = defaultdict(list)
    for at, p in enumerate(positions):
        by_name[p.instrument_id].append(at)
    for rows in by_name.values():
        for at, flag in zip(rows, pp.duplicate_flags([positions[i] for i in rows])):
            flags[at] = flag
    return flags


# --- the definitions ---------------------------------------------------------------------


def _module_name(function: Callable) -> str:
    module = function.__module__
    return TOOL if module == "__main__" else module


def imported_functions() -> list[Callable]:
    """The code the grid runs, by source (as ``same_pool_compare``): the
    rebuild, the engine, the metrics and this tool's own."""

    from app import candidate_pool as cp

    er = lib._load("exit_research")
    report = lib.research_report()
    return [
        bb.rebuild_range, bb.rebuild_day, bb.slim, bb.selected_ids, bb.short_entries,
        bb.pool_context, bb.liquid_of, bb.ratios_of, bb.bars_of, bb._merge,
        bb._with_themes, bb.segment_of, bb.segment_end, bb.baseline, bb.variant_span,
        bb.tradable_picks, bb.exit_quote, bb.last_bars, bb.trade_return,
        bb.evaluate_block, bb.excess_block, bb.trade_block, bb.benchmarks_of,
        bb.rolling, bb.window_ends, bb.by_regime, bb.summarize_rolling,
        bb.regimes_by_day, bb.regime_of,
        cp.select_entries, cp.stock_features,
        pr.simulate, pr.daily_returns, pr.max_drawdown, pr.buy_units,
        pr.sale_proceeds, pr._sell, pr.load_market, pr.load_reductions, pr.Market,
        er.daily_limit, er.price_limits,
        report.benchmark_bars, report.load_actions, report.load_exclusions,
        lib._series, lib._load_chips, lib.t_stat,
        pp.maturity, pp.duplicate_flags, sp.round_trip_bps,
        payoff_ratio, cost_per_session, due_names, fills, first_flags,
        list_days, variant_block, grid_segment, run,
    ]  # fmt: skip


def definitions() -> dict[str, Any]:
    """Everything the grid is defined by (``definitions_sha256``)."""

    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "grid": list(GRID),
        "pools": list(POOLS),
        "keys": list(KEYS),
        "top": TOP,
        "windows": list(bb.WINDOWS),
        "step": bb.STEP,
        "tail": bb.TAIL,
        "segments": {
            s.key: [s.first and s.first.isoformat(), s.last and s.last.isoformat()]
            for s in bb.SEGMENTS
        },
        "skipped": bb.VALIDATION,
        "first_t": bb.FIRST_T.isoformat(),
        "load_days": bb.LOAD_DAYS,
        "slippage": pr.SLIPPAGE,
        "fee": pr.FEE,
        "tax": pr.TAX,
        "regimes": bb.REGIMES,
        "kept": {"short_pool": bb.SHORT_KEPT, "candidate_pool": bb.CANDIDATE_KEPT},
        "theme_table_date": bb.THEME_TABLE_DATE.isoformat(),
        "bar_exclusions": sp._exclusions_sha256(),
        "metrics": {
            "first_only": "perf_panel.duplicate_flags, trade statistics only",
            "independent": pp.DEFINITIONS["independent"],
            "fill_rate": FILL,
            "payoff_ratio": PAYOFF,
            "cost_per_session": COST_PER_SESSION,
        },
        "tools": {"backtest_baseline": bb.VERSION, "portfolio_research": pr.VERSION},
        "code": {
            f"{_module_name(function)}.{function.__qualname__}": hashlib.sha256(
                inspect.getsource(function).encode("utf-8")
            ).hexdigest()
            for function in imported_functions()
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the grid ----------------------------------------------------------------------------


def list_days(days: Sequence[bb.Day], pool: str, key: str) -> list[sp.ListDay]:
    """The rebuilt list dates as ``perf_panel.maturity`` reads them: the
    top ``TOP`` (or the whole pool) is the group's decision every day."""

    out = []
    for item in days:
        names = bb.selected_ids(getattr(item, bb._attr(pool)))
        if key == "top5":
            names = names[:TOP]
        out.append(sp.ListDay(item.day, None, {key: names}, {}))
    return out


def variant_block(
    data: dict[str, Any],
    variant: bb.Variant,
    marks: Mapping[str, Sequence[float | None]],
    first_only: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
    """One variant's statistics: the trade statistics on the first buy of a
    name only (``first_only``, perf_panel.md 第 4 點); the daily returns,
    excess and drawdown as traded."""

    positions = data["_positions"]
    duplicates = 0
    if first_only:
        flags = first_flags(positions)
        duplicates = sum(flags)
        variant = replace(
            variant,
            trades=[t for t, dup in zip(variant.trades, flags) if not dup],
        )
    rows = list(range(len(data["_dates"])))
    block = bb.evaluate_block(variant, rows, marks)
    block["daily_mean"] = statistics.fmean(variant.returns) if variant.returns else None
    block["payoff_ratio"] = payoff_ratio(
        [ret for _, ret in variant.trades if ret is not None]
    )
    windows = bb.rolling(variant, data["_dates"], marks)
    return (
        {
            "all": block,
            "regimes": bb.by_regime(variant, data["_regimes"], marks),
            "rolling": bb.summarize_rolling(windows),
        },
        windows,
        duplicates,
    )


def grid_segment(
    market,
    days: Sequence[bb.Day],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    rolling_rows: list[dict[str, Any]],
    segment: str,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """Every pool × K of one segment, one K at a time (the whole pool's
    positions are dropped before the next K)."""

    panel = market.panel
    sessions = list(panel.sessions)
    position = {day: k for k, day in enumerate(sessions)}
    ended = bb.last_bars(panel, statuses)
    out: dict[str, Any] = {}
    for pool in POOLS:
        out[pool] = {}
        for hold in GRID:
            part = bb.baseline(
                market, days, statuses, end, regimes_at, progress, holds={pool: (hold,)}
            )
            if not part["variants"]:
                continue
            cell: dict[str, Any] = {"cost_per_session_bps": cost_per_session(hold)}
            pool_returns = part["variants"][f"{pool}:K{hold}:pool"]["_returns"]
            for key in KEYS:
                data = part["variants"][f"{pool}:K{hold}:{key}"]
                first = position[data["_dates"][0]]
                variant = bb.Variant(
                    pool,
                    hold,
                    key,
                    data["_returns"],
                    [
                        (p.bought - first, bb.trade_return(p))
                        for p in data["_positions"]
                    ],
                )
                marks = bb.benchmarks_of(variant, pool_returns, data["_taiex"])
                stats, windows, duplicates = variant_block(
                    data, variant, marks, first_only=key == "top5"
                )
                gone = 0
                for item in days:
                    if position[item.day] + hold > end:
                        continue  # not kept (bb.variant_span)
                    _, missed = due_names(
                        bb.selected_ids(getattr(item, bb._attr(pool))),
                        position[item.day] + 1,
                        ended,
                        TOP if key == "top5" else None,
                    )
                    gone += missed
                cell[key] = {
                    "source_kind": bb.HISTORICAL_SIM,
                    "first_list_date": data["first_list_date"],
                    "last_list_date": data["last_list_date"],
                    "list_dates": data["list_dates"],
                    "first_session": data["first_session"],
                    "last_session": data["last_session"],
                    "regime_days": data["regime_days"],
                    "samples": pp.maturity(
                        list_days(days, pool, key), key, sessions, end, hold
                    ),
                    "fills": fills(
                        data["counts"], gone, data["_positions"], duplicates
                    ),
                    **stats,
                }
                for row in windows:
                    rolling_rows.append(
                        {"segment": segment, "pool": pool, "hold": hold,
                         "variant": key, **row}
                    )  # fmt: skip
            out[pool][str(hold)] = cell
            del part
    return out


def run(
    db: Path,
    out: Path,
    first_t: date = bb.FIRST_T,
    last_t: date | None = None,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    rebuilt = bb.rebuild_range(db, out, first_t, last_t, progress)
    timings = dict(rebuilt.timings)
    tick = time.monotonic()
    regimes_at = bb.regimes_by_day(rebuilt.market.panel)
    rolling_rows: list[dict[str, Any]] = []
    segments: dict[str, Any] = {}
    for segment in bb.SEGMENTS:
        mine = [d for d in rebuilt.days if bb.segment_of(d.day).key == segment.key]
        if not mine or segment.key == bb.VALIDATION:
            continue
        segments[segment.key] = {
            "name": segment.name,
            "first_list_date": mine[0].day.isoformat(),
            "last_list_date": mine[-1].day.isoformat(),
            "list_dates": len(mine),
            "pools": grid_segment(
                rebuilt.market, mine, rebuilt.statuses, rebuilt.ends[segment.key],
                regimes_at, rolling_rows, segment.key, progress,
            ),
        }  # fmt: skip
    timings["simulate"] = time.monotonic() - tick
    result = {
        "version": VERSION,
        "design": DESIGN,
        "tool": TOOL,
        "decision": DECISION,
        "label": LABEL,
        "command": command,
        "tool_commit": lib._load("explore_research").tool_commit(),
        "definitions_sha256": definitions_sha256(),
        "copy": pr.copy_facts(db),
        "source_kind": bb.HISTORICAL_SIM,
        "costs": sp.round_trip_bps(),
        "grid": list(GRID),
        "top": TOP,
        "skipped_segments": [bb.VALIDATION],
        "first_list_date": rebuilt.days[0].day.isoformat(),
        "last_list_date": rebuilt.days[-1].day.isoformat(),
        "list_dates": len(rebuilt.days),
        "segments": segments,
        "timings": {key: round(value, 1) for key, value in timings.items()},
    }
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    peak = lib._load("backtest_research").peak_memory_gb()
    result["peak_memory_gb"] = None if peak is None else round(peak, 2)
    write_outputs(out, result, rolling_rows)
    return result


# --- output ------------------------------------------------------------------------------

KEY_NAMES = {"top5": f"前 {TOP} 名", "pool": "同池全部"}


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _versus(block: Mapping[str, Any], name: str) -> str:
    cell = block.get(f"vs_{name}")
    if not cell or not cell.get("days"):
        return "—"
    return f"{_pct(cell['excess'])}（t {_num(cell['t'])}）"


GRID_FIELDS = [
    "segment", "pool", "hold", "variant", "source_kind", "cost_per_session_bps",
    "list_dates", "matured", "matured_picks", "independent",
    "due", "bought", "fill_rate", "limit_up", "not_tradable", "gone_before_buy",
    "delayed_sales", "duplicate_holds",
    "days", "return", "daily_mean", "max_drawdown",
    "excess_vs_pool", "t_vs_pool", "excess_vs_taiex", "t_vs_taiex",
    "trades", "win_rate", "expectancy", "payoff_ratio", "tail_p05", "tail_mean",
    "worst",
]  # fmt: skip


def grid_rows(result: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for segment, part in result["segments"].items():
        for pool, cells in part["pools"].items():
            for hold, cell in cells.items():
                for key in KEYS:
                    data = cell[key]
                    block, samples, fill = data["all"], data["samples"], data["fills"]
                    rows.append(
                        {
                            "segment": segment,
                            "pool": pool,
                            "hold": int(hold),
                            "variant": key,
                            "source_kind": data["source_kind"],
                            "cost_per_session_bps": cell["cost_per_session_bps"],
                            "list_dates": data["list_dates"],
                            "matured": samples["matured"],
                            "matured_picks": samples["matured_picks"],
                            "independent": samples["independent"],
                            **{name: fill[name] for name in (
                                "due", "bought", "fill_rate", "limit_up",
                                "not_tradable", "gone_before_buy", "delayed_sales",
                                "duplicate_holds")},
                            "days": block["days"],
                            "return": block.get("return"),
                            "daily_mean": block.get("daily_mean"),
                            "max_drawdown": block.get("max_drawdown"),
                            "excess_vs_pool": block.get("vs_pool", {}).get("excess"),
                            "t_vs_pool": block.get("vs_pool", {}).get("t"),
                            "excess_vs_taiex": block.get("vs_taiex", {}).get("excess"),
                            "t_vs_taiex": block.get("vs_taiex", {}).get("t"),
                            "trades": block.get("trades", 0),
                            "win_rate": block.get("win_rate"),
                            "expectancy": block.get("expectancy"),
                            "payoff_ratio": block.get("payoff_ratio"),
                            "tail_p05": block.get("tail_p05"),
                            "tail_mean": block.get("tail_mean"),
                            "worst": block.get("worst"),
                        }
                    )  # fmt: skip
    return rows


SELECTION_HEADER = (
    "| K | 每日成本門檻 | 名單日 | 獨立樣本 | 前 5 名報酬 | 前 5 名對同池（排序） | 同池對加權指數（池） | 前 5 名對加權指數 | 前 5 名最大回撤 | 同池最大回撤 |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
)
TRADE_HEADER = (
    "| K | 名次 | 應買 | 買進 | 成交率 | 鎖漲停 | 不能買 | 已下市 | 順延賣出 | 重複持有 | 筆數（第一筆） | 勝率 | 淨期望 | 盈虧比（平均賺賠比） | 尾損 p05 | 絕對報酬日均 |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
)


def _selection_row(hold: str, cell: Mapping[str, Any]) -> str:
    top, pool = cell["top5"], cell["pool"]
    return (
        f"| {hold} | {cell['cost_per_session_bps']:.1f} bps | {top['list_dates']} | "
        f"{top['samples']['independent']} | {_pct(top['all'].get('return'))} | "
        f"{_versus(top['all'], 'pool')} | {_versus(pool['all'], 'taiex')} | "
        f"{_versus(top['all'], 'taiex')} | {_pct(top['all'].get('max_drawdown'))} | "
        f"{_pct(pool['all'].get('max_drawdown'))} |"
    )


def _trade_row(hold: str, key: str, data: Mapping[str, Any]) -> str:
    fill, block = data["fills"], data["all"]
    return (
        f"| {hold} | {KEY_NAMES[key]} | {fill['due']} | {fill['bought']} | "
        f"{_pct(fill['fill_rate'], 1)} | {fill['limit_up']} | {fill['not_tradable']} | "
        f"{fill['gone_before_buy']} | {fill['delayed_sales']} | "
        f"{fill['duplicate_holds'] if key == 'top5' else '—'} | "
        f"{block.get('trades', 0)} | {_pct(block.get('win_rate'), 1)} | "
        f"{_pct(block.get('expectancy'))} | "
        f"{'無' if block.get('payoff_ratio') is None else _num(block['payoff_ratio'])} | "
        f"{_pct(block.get('tail_p05'))} | {_pct(block.get('daily_mean'), 3)} |"
    )


def markdown(result: Mapping[str, Any]) -> str:
    costs = result["costs"]
    lines = [
        f"# 持有期網格（hold_grid 第 {result['version']} 版，#{result['design']}）",
        "",
        f"**{LABEL}。**",
        "",
        f"- 來源標示：**{bb.SOURCE_KINDS[bb.HISTORICAL_SIM]}**（`{bb.HISTORICAL_SIM}`），#1604 的重建池（`backtest_baseline`），不呼叫 LLM。",
        f"- 命令：`{result['command']}`",
        f"- `tool_commit` `{result['tool_commit']}`；`definitions_sha256` `{result['definitions_sha256']}`",
        f"- 副本：最新交易日 {result['copy']['latest']}，alembic `{result['copy']['alembic']}`",
        f"- 成本（引擎常數）：手續費與稅 {costs['fee_and_tax_bps']} bps＋滑價 {costs['slippage_bps']} bps，來回 {costs['total_bps']} bps；每日成本門檻＝來回 ÷ K，只當對照。",
        f"- K＝{'、'.join(str(k) for k in result['grid'])}，兩個池都跑；每個 K 只收第 K 根落在段內的名單日。",
        "- **驗證段沒有跑、沒有輸出**（2020-01-02～2024-09-27）。",
        "- 選股：前 5 名對同池全部（排序）、同池全部對加權指數（池）、前 5 名對加權指數；組合每日報酬的差，日均與 t。",
        "- 進出場：T+1 開盤買、第 K 根收盤賣；成交率＝買進 ÷ 應買（應買含鎖漲停、不能買與名單日已過最後一根）。",
        "- 每筆統計（勝率、淨期望、盈虧比、尾損）的前 5 名只算同一檔的第一筆（perf_panel.md 第 4 點）；同池全部不剔除。組合報酬、超額、回撤照實際。",
        "- 盈虧比＝平均賺 ÷ 平均賠的絕對值（平均賺賠比）；一邊沒有就寫「無」。",
        "",
    ]
    for part in result["segments"].values():
        lines += [
            f"## {part['name']}（名單日 {part['first_list_date']}～{part['last_list_date']}，{part['list_dates']} 天）",
            "",
        ]
        for pool, cells in part["pools"].items():
            lines += [f"### {bb.POOL_NAMES[pool]}：選股", "", SELECTION_HEADER]
            lines += [_selection_row(hold, cell) for hold, cell in cells.items()]
            lines += ["", f"### {bb.POOL_NAMES[pool]}：進出場與每筆", "", TRADE_HEADER]
            for hold, cell in cells.items():
                for key in KEYS:
                    lines.append(_trade_row(hold, key, cell[key]))
            lines += [
                "",
                f"### {bb.POOL_NAMES[pool]}：滾動窗與分行情（前 5 名）",
                "",
                "| K | 60 日窗對同池超額 > 0 的比例（中位數） | 120 日窗對同池超額 > 0 的比例（中位數） | "
                + " | ".join(f"{bb.REGIMES[r]}：對同池（t）" for r in bb.REGIMES)
                + " |",
                "| --- | --- | --- | " + " | ".join("---" for _ in bb.REGIMES) + " |",
            ]
            for hold, cell in cells.items():
                top = cell["top5"]

                def share(width: str) -> str:
                    entry = top["rolling"].get(width, {}).get("vs_pool")
                    if not entry:
                        return "—"
                    return (
                        f"{_pct(entry['positive_share'], 0)}（{_pct(entry['median'])}）"
                    )

                regimes = [
                    _versus(top["regimes"][r], "pool") if r in top["regimes"] else "—"
                    for r in bb.REGIMES
                ]
                lines.append(
                    f"| {hold} | {share('60')} | {share('120')} | "
                    + " | ".join(regimes)
                    + " |"
                )
            lines.append("")
    lines += [
        "## 限制",
        "",
        "- 重建池的限制同 backtest_data.md「純量化基線」（沒有歷史的來源是 0 檔、法人是重抓後的值、月營收用法定期限、同題材上限只在題材表版本日起作用）。",
        "- 月營收補不到下市股，`revenue` 來源略偏存活公司。",
        "- 滾動窗互相重疊、分行情是同一段裡的描述，都不是另一次樣本外。",
        "",
        f"耗時 {result['elapsed_seconds']} 秒（{result['timings']}），峰值記憶體 {result['peak_memory_gb']} GB。",
    ]
    return "\n".join(lines) + "\n"


def write_outputs(
    out: Path, result: dict[str, Any], rolling_rows: Sequence[Mapping[str, Any]]
) -> None:
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    with (out / "grid.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=GRID_FIELDS)
        writer.writeheader()
        writer.writerows(grid_rows(result))
    with (out / "rolling.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=bb.ROLLING_FIELDS)
        writer.writeheader()
        for row in rolling_rows:
            writer.writerow(
                {
                    "segment": row["segment"],
                    "pool": row["pool"],
                    "hold": row["hold"],
                    "variant": row["variant"],
                    "source_kind": bb.HISTORICAL_SIM,
                    "window": row["window"],
                    "start": row["start"],
                    "end": row["end"],
                    "days": row["days"],
                    "return": row.get("return"),
                    "excess_vs_pool": row.get("vs_pool", {}).get("excess"),
                    "t_vs_pool": row.get("vs_pool", {}).get("t"),
                    "excess_vs_taiex": row.get("vs_taiex", {}).get("excess"),
                    "t_vs_taiex": row.get("vs_taiex", {}).get("t"),
                    "trades": row.get("trades"),
                    "win_rate": row.get("win_rate"),
                    "expectancy": row.get("expectancy"),
                    "tail_p05": row.get("tail_p05"),
                    "tail_mean": row.get("tail_mean"),
                    "max_drawdown": row.get("max_drawdown"),
                }
            )


# --- the command line ----------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hold_grid.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--first",
        type=date.fromisoformat,
        default=None,
        help=f"first list date (default {bb.FIRST_T})",
    )
    parser.add_argument(
        "--last",
        type=date.fromisoformat,
        default=None,
        help="last list date (default: the session before the copy's last)",
    )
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
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    out = Path(args.out)
    result = run(
        db,
        out,
        first_t=args.first or bb.FIRST_T,
        last_t=args.last,
        command="python tools/research/hold_grid.py " + " ".join(argv),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
    )
    print(
        json.dumps(
            {
                "out": str(out.resolve()),
                "list_dates": result["list_dates"],
                "elapsed_seconds": result["elapsed_seconds"],
                "peak_memory_gb": result["peak_memory_gb"],
            }
        )
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
