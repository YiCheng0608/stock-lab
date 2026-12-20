"""三區早報預覽 (#1707, #1695 期 3): short, trend and swing, 5 names each at most.

docs/spec/backtest_data.md 三區預覽: a research output, never pushed nor shown
on a page.  Each list date T from the reserve segment's first session to the
copy's last (T's own list is the next morning's preview, so the last session
counts) rebuilds both evening pools (``backtest_baseline.rebuild_day``) from
what was known that evening and takes three zones:

- short (1～5 日, K 5): the short pool's top ``TOP`` in the pool's order
  (#1604's baseline S0);
- trend (5～10 日, K 10): round60_research 第 1 版's CC3, the candidate pool
  with the names meeting ``trend_ids`` first (``ordered``), its top ``TOP``
  (a name not meeting it is marked, #1707 決定 7893891822 Q1);
- swing (10～20 日, K 20): the candidate pool's top ``TOP`` in the pool's order.

A name in more than one zone stays in the zone of the longest hold and is
listed in the others as ``also_meets``; the slot it leaves is not refilled
(Q2), so each zone's names are a subset of its registered definition.  A zone
left empty says 今天沒有.  No stop and no target (Q3): the engine has none.
The overlaps of the zones are taken before the de-duplication.

Nothing here computes a return or reads a bar after T.  Nothing is a
command-line option: the definitions are frozen (``FROZEN_SHA256``) and the
command refuses a source tool whose version or ``definitions_sha256`` is not
the one frozen, as ``forward_watch`` does.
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
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import evidence_lib as lib  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round60_research as r60  # noqa: E402

VERSION = 1
DESIGN = "1707"
TOOL = "three_zone_preview"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1707#issuecomment-7893891822"
)
# The source tools as frozen (#1 決定 7893786699: CC3 第 1 版, not changed).
SOURCE_VERSIONS = {"backtest_baseline": 1, "round60_research": 1}
ROUND60_SHA256 = "77b512942490bf3df4c1c1ce1fb0f9587d017e1761e1080ee611bdf3046d2a54"
# This tool's own definitions_sha256 as frozen (docs 三區預覽): a change of a
# definition, a text or the code is a new version and a new freeze.
FROZEN_SHA256 = "3948584e8672cccbb95c8b9a402b191e394c5cc61331ec6d6086f04a24c0b7dc"

RESERVE = next(segment for segment in bb.SEGMENTS if segment.key == "reserve")
FIRST_DAY = RESERVE.first  # 2026-11-14: the first list date is the next session
LOAD_DAYS = r60.LOAD_DAYS
CAPITAL_REDUCTION = r60.CAPITAL_REDUCTION
RAW_DIR_NAME = r60.RAW_DIR_NAME
TREND = "CC3"
TOP = bb.TOP  # 5 a zone (使用者決定 7885324625)
SHORT, TREND_ZONE, SWING = "short", "trend", "swing"
LABEL = "研究預覽，未經驗證"
EMPTY = "今天沒有"
STOP_TARGET = "停損與目標：無（引擎不設，第 K 根收盤出場）"
TREND_NOT_MET = "未符合趨勢條件，照池名次排入（CC3 的定義）"
ALSO = "也符合（列在{zone}區）"
# backtest_data.md 進出場、成本與下市 (the engine's words)
ENTRY = "T+1 開盤買；買進那根一字鎖漲停不買"
EXIT = "第 {hold} 根收盤賣；賣出那根一字鎖跌停、停牌或沒有日線就順延到下一根的開盤"
# The zones in the order of their hold: a name in two stays in the later one.
ZONES: dict[str, dict[str, Any]] = {
    SHORT: {
        "name": "短線",
        "span": "1～5 日",
        "pool": bb.LIST_KINDS["short"],
        "hold": bb.MAIN_HOLD[bb.LIST_KINDS["short"]],
        "definition": "短線池照池的名次前 5（#1604 基線 S0）",
        "evidence": (
            "短線池照池的名次前 5（#1604 基線 S0，不是登記的假設）："
            "探索段對加權指數 t −4.31"
        ),
    },
    TREND_ZONE: {
        "name": "趨勢",
        "span": "5～10 日",
        "pool": r60.HYPOTHESES[TREND]["pool"],
        "hold": r60.HYPOTHESES[TREND]["hold"],
        "definition": f"{TREND} {r60.HYPOTHESES[TREND]['name']}："
        f"{r60.HYPOTHESES[TREND]['label']}（round60_research 第 1 版）",
        "evidence": f"{TREND} {r60.HYPOTHESES[TREND]['name']}，前瞻觀察（未通過驗證）",
    },
    SWING: {
        "name": "波段",
        "span": "10～20 日",
        "pool": bb.LIST_KINDS["hold"],
        "hold": bb.MAIN_HOLD[bb.LIST_KINDS["hold"]],
        "definition": "候選池照池的名次前 5（#1604 基線）",
        "evidence": (
            "候選池照名次前 5（第五十九輪留下的現行做法），驗證段對同池 t 2.15，"
            "不是通過驗證的假設"
        ),
    },
}
ORDER = (SHORT, TREND_ZONE, SWING)  # by hold, shortest first
TOTAL = TOP * len(ZONES)  # 15
# Overlap before the de-duplication, share(shorter, longer): |A∩B| ÷ |A|.
OVERLAPS = (
    (SHORT, TREND_ZONE, True),
    (TREND_ZONE, SWING, True),
    (SHORT, SWING, False),  # not adjacent: listed only
)
PICK = "pick"
ALSO_MEETS = "also_meets"
PICK_FIELDS = [
    "list_date",
    "zone",
    "zone_name",
    "status",
    "zone_rank",
    "exchange",
    "symbol",
    "name",
    "pool",
    "pool_rank",
    "sources",
    "trend_met",
    "trend_note",
    "entry",
    "exit",
    "stop",
    "target",
    "ref_close",
    "data_date",
    "evidence",
    "also_meets",
    "kept_zone",
    "source_kind",
]
DAY_FIELDS = [
    "list_date",
    "short_pool",
    "candidate_pool",
    "trend_met",
    *[f"{zone}_{part}" for zone in ORDER for part in ("before", "after", "empty")],
    *[f"overlap_{a}_{b}" for a, b, _adjacent in OVERLAPS],
]
FILES = ("picks.csv", "days.csv", "summary.md", "tables.json", "definitions.json")
VOLATILE_KEYS = ("command", "tool_commit", "elapsed_seconds", "peak_memory_gb")
VOLATILE_LINES = ("- 副本：", "- 耗時 ", "- 重現：")


# --- the zones of one list date ---------------------------------------------------


def zone_lists(item: bb.Day, met: set[int]) -> dict[str, list[bb.Pick]]:
    """Each zone's names before the de-duplication, in the zone's order."""

    short = list(item.short[:TOP])
    swing = list(item.candidate[:TOP])
    by_id = {pick.instrument_id: pick for pick in item.candidate}
    order = r60.ordered([pick.instrument_id for pick in item.candidate], met)
    trend = [by_id[instrument_id] for instrument_id in order[:TOP]]
    return {SHORT: short, TREND_ZONE: trend, SWING: swing}


def dedupe(lists: Mapping[str, Sequence[bb.Pick]]) -> dict[str, list[dict[str, Any]]]:
    """Each zone's rows: ``pick`` where the name's longest zone is this one,
    else ``also_meets`` with that zone (not refilled; the zone rank is the
    rank before)."""

    ids = {zone: [pick.instrument_id for pick in lists[zone]] for zone in ORDER}
    kept: dict[int, str] = {}
    for zone in ORDER:  # a later (longer) zone overwrites
        for instrument_id in ids[zone]:
            kept[instrument_id] = zone
    out: dict[str, list[dict[str, Any]]] = {}
    for zone in ORDER:
        rows = []
        for rank, pick in enumerate(lists[zone], start=1):
            home = kept[pick.instrument_id]
            also = [
                other
                for other in ORDER
                if other != zone and pick.instrument_id in ids[other]
            ]
            rows.append(
                {
                    "pick": pick,
                    "zone_rank": rank,
                    "status": PICK if home == zone else ALSO_MEETS,
                    "kept_zone": home,
                    "also": also if home == zone else [],
                }
            )
        out[zone] = rows
    picked = [row for rows in out.values() for row in rows if row["status"] == PICK]
    assert all(
        sum(row["status"] == PICK for row in rows) <= TOP for rows in out.values()
    )
    assert len(picked) <= TOTAL
    assert len({row["pick"].instrument_id for row in picked}) == len(picked)
    return out


def overlaps(lists: Mapping[str, Sequence[bb.Pick]]) -> dict[str, float | None]:
    """``share(shorter, longer)`` of each pair, before the de-duplication."""

    ids = {zone: [pick.instrument_id for pick in lists[zone]] for zone in ORDER}
    return {f"{a}_{b}": r60.share(ids[a], ids[b]) for a, b, _adjacent in OVERLAPS}


# --- rebuilding ---------------------------------------------------------------------


def list_positions(taiex_days: Sequence[date], first: date) -> list[int]:
    """Indexes in ``taiex_days`` of the list dates: from ``first`` to the last
    session, 241 sessions behind each (``history_sessions``)."""

    from app import candidate_pool as cp

    history = cp.DEFAULT_CONFIG.history_sessions
    return [
        at for at, day in enumerate(taiex_days) if day >= first and at + 1 >= history
    ]


def rebuild_one(panel: lib.Panel, taiex_days: Sequence[date], at: int, db):
    """One list date: both pools and the names of the candidate pool meeting
    CC3's condition, read as ``round60_research.rebuild_one`` reads them."""

    from app import candidate_pool as cp

    item = bb.slim(bb.rebuild_day(panel, taiex_days, at, db))
    sessions = bb.window_sessions(taiex_days, at, cp.DEFAULT_CONFIG.history_sessions)
    ids = [pick.instrument_id for pick in item.candidate]
    bars = {iid: bb.bars_of(panel.series[iid], sessions) for iid in ids}
    return item, r60.trend_ids(ids, bars)


def ref_close(panel: lib.Panel, instrument_id: int, day: date) -> float | None:
    """T's close as it was on T (the panel's adjusted close over its scale)."""

    item = panel.series.get(instrument_id)
    at = None if item is None else item.position.get(day)
    if at is None:
        return None
    close, scale = item.close[at], item.scale[at]
    if close != close or close <= 0 or not scale:
        return None
    return round(close / scale, 4)


def day_rows(
    panel: lib.Panel, item: bb.Day, met: set[int]
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    lists = zone_lists(item, met)
    zones = dedupe(lists)
    shares = overlaps(lists)
    day = item.day.isoformat()
    picks = []
    for zone in ORDER:
        spec = ZONES[zone]
        for row in zones[zone]:
            pick = row["pick"]
            exchange, symbol, name = panel.symbols.get(pick.instrument_id, ("", "", ""))
            trend = zone == TREND_ZONE
            meets = pick.instrument_id in met
            picks.append(
                {
                    "list_date": day,
                    "zone": zone,
                    "zone_name": spec["name"],
                    "status": row["status"],
                    "zone_rank": row["zone_rank"],
                    "exchange": exchange,
                    "symbol": symbol,
                    "name": name,
                    "pool": spec["pool"],
                    "pool_rank": pick.rank,
                    "sources": "+".join(pick.sources),
                    "trend_met": ("是" if meets else "否") if trend else "",
                    "trend_note": TREND_NOT_MET if trend and not meets else "",
                    "entry": ENTRY,
                    "exit": EXIT.format(hold=spec["hold"]),
                    "stop": "",
                    "target": "",
                    "ref_close": ref_close(panel, pick.instrument_id, item.day),
                    "data_date": day,
                    "evidence": spec["evidence"],
                    "also_meets": "+".join(row["also"]),
                    "kept_zone": row["kept_zone"],
                    "source_kind": bb.HISTORICAL_SIM,
                }
            )
    counts: dict[str, Any] = {
        "list_date": day,
        "short_pool": len(item.short),
        "candidate_pool": len(item.candidate),
        "trend_met": len(met),
    }
    for zone in ORDER:
        after = sum(row["status"] == PICK for row in zones[zone])
        counts[f"{zone}_before"] = len(lists[zone])
        counts[f"{zone}_after"] = after
        counts[f"{zone}_empty"] = after == 0
    for key, value in shares.items():
        counts[f"overlap_{key}"] = None if value is None else round(value, 6)
    return picks, counts


# --- the summary ----------------------------------------------------------------------


def stats(days: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"zones": {}, "overlaps": {}}
    for zone in ORDER:
        after = [row[f"{zone}_after"] for row in days]
        before = [row[f"{zone}_before"] for row in days]
        out["zones"][zone] = {
            "mean_after": round(statistics.fmean(after), 6) if after else None,
            "mean_before": round(statistics.fmean(before), 6) if before else None,
            "empty_days": sum(value == 0 for value in after),
            "under_top_days": sum(value < TOP for value in after),
        }
    totals = [sum(row[f"{zone}_after"] for zone in ORDER) for row in days]
    out["mean_total"] = round(statistics.fmean(totals), 6) if totals else None
    out["max_total"] = max(totals) if totals else None
    for a, b, adjacent in OVERLAPS:
        values = [row[f"overlap_{a}_{b}"] for row in days]
        counted = [value for value in values if value is not None]
        out["overlaps"][f"{a}_{b}"] = {
            "adjacent": adjacent,
            "mean": round(statistics.fmean(counted), 6) if counted else None,
            "days": len(counted),
            "skipped_days": len(values) - len(counted),
        }
    return out


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}"


def markdown(result: Mapping[str, Any], picks: Sequence[Mapping[str, Any]]) -> str:
    s = result["stats"]
    copy = result.get("copy") or {}
    lines = [
        f"# 三區早報預覽（{LABEL}）",
        "",
        f"- 名單日：{result['first_list_date']}～{result['last_list_date']}，"
        f"{result['list_dates']} 天；來源標示 `{bb.HISTORICAL_SIM}`（重建，不是推送）",
        f"- 定義：`{TOOL}` 第 {VERSION} 版，`definitions_sha256` "
        f"`{result['definitions_sha256']}`；CC3 用 `round60_research` 第 1 版 "
        f"`{ROUND60_SHA256}`",
        f"- 每區最多 {TOP} 檔、三區合計最多 {TOTAL} 檔；同一檔落在多區時留在持有期較長的一區，"
        "另一區標「也符合」，空出的名額不遞補；空缺寫「今天沒有」",
        "- 不算報酬，也不讀名單日之後的日線",
        f"- 副本：最新日線 {copy.get('latest')}，alembic {copy.get('alembic')}",
        f"- 重現：`{result.get('command', '')}`，`tool_commit` "
        f"`{result.get('tool_commit', '')}`",
        f"- 耗時 {result.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{_num(result.get('peak_memory_gb'))} GB",
        "",
        "## 三區",
        "",
        "| 區 | 持有期 | K | 定義 | 證據狀態 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for zone in ORDER:
        spec = ZONES[zone]
        lines.append(
            f"| {spec['name']} | {spec['span']} | {spec['hold']} | "
            f"{spec['definition']} | {spec['evidence']} |"
        )
    lines += [
        "",
        f"進場：{ENTRY}。出場：{EXIT.format(hold='K')}。{STOP_TARGET}。"
        "`ref_close` 是 T 的收盤（當天的價位），只當參考。",
        "",
        "## 檔數與空缺",
        "",
        "| 區 | 每天平均（去重後） | 每天平均（去重前） | 空缺天數 | 不足 5 檔天數 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for zone in ORDER:
        row = s["zones"][zone]
        lines.append(
            f"| {ZONES[zone]['name']} | {_num(row['mean_after'])} | "
            f"{_num(row['mean_before'])} | {row['empty_days']} | "
            f"{row['under_top_days']} |"
        )
    lines += [
        "",
        f"三區合計每天平均 {_num(s['mean_total'])} 檔，最多 {s['max_total']} 檔。",
        "",
        "## 去重前的重疊率（名單日平均，|短的區 ∩ 長的區| ÷ |短的區|）",
        "",
        "| 兩區 | 相鄰 | 平均 | 算入天數 | 任一區空、不算的天數 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for a, b, adjacent in OVERLAPS:
        row = s["overlaps"][f"{a}_{b}"]
        lines.append(
            f"| {ZONES[a]['name']} 對 {ZONES[b]['name']} | "
            f"{'是' if adjacent else '否（只列）'} | {_pct(row['mean'])} | "
            f"{row['days']} | {row['skipped_days']} |"
        )
    lines += ["", "## 每天的名單", ""]
    by_day: dict[str, list[Mapping[str, Any]]] = {}
    for row in picks:
        by_day.setdefault(row["list_date"], []).append(row)
    for day in result["list_date_values"]:
        lines += [f"### {day}", ""]
        rows = by_day.get(day, [])
        for zone in ORDER:
            spec = ZONES[zone]
            mine = [row for row in rows if row["zone"] == zone]
            chosen = [row for row in mine if row["status"] == PICK]
            lines.append(
                f"**{spec['name']}（{spec['span']}，K {spec['hold']}）**："
                f"{spec['evidence']}；{STOP_TARGET}"
            )
            lines.append("")
            if not chosen:
                lines.append(f"- {EMPTY}")
            else:
                lines += [
                    "| 順位 | 股票 | 池名次 | 候選來源 | 參考收盤 | 備註 |",
                    "| --- | --- | --- | --- | --- | --- |",
                ]
                for row in chosen:
                    notes = []
                    if row["trend_note"]:
                        notes.append(row["trend_note"])
                    if row["also_meets"]:
                        names = "、".join(
                            ZONES[z]["name"] for z in row["also_meets"].split("+")
                        )
                        notes.append(f"也符合{names}區")
                    lines.append(
                        f"| {row['zone_rank']} | {row['symbol']} {row['name']} | "
                        f"{row['pool_rank']} | {row['sources']} | "
                        f"{_num(row['ref_close'])} | {'；'.join(notes)} |"
                    )
            for row in mine:
                if row["status"] == ALSO_MEETS:
                    lines.append(
                        f"- 第 {row['zone_rank']} 名 {row['symbol']} {row['name']}："
                        + ALSO.format(zone=ZONES[row["kept_zone"]]["name"])
                    )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _write_csv(path: Path, fields: Sequence[str], rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fields), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {key: "" if row[key] is None else row[key] for key in fields}
            )


def write_outputs(
    out: Path,
    result: dict[str, Any],
    picks: Sequence[Mapping[str, Any]],
    days: Sequence[Mapping[str, Any]],
) -> None:
    out.mkdir(parents=True, exist_ok=True)
    _write_csv(out / "picks.csv", PICK_FIELDS, picks)
    _write_csv(out / "days.csv", DAY_FIELDS, days)
    (out / "summary.md").write_text(markdown(result, picks), encoding="utf-8")
    tables = {k: v for k, v in result.items() if k != "list_date_values"}
    (out / "tables.json").write_text(
        json.dumps(tables, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "definitions.json").write_text(
        json.dumps(
            definitions(), ensure_ascii=False, indent=2, sort_keys=True, default=str
        )
        + "\n",
        encoding="utf-8",
    )


# --- the run ------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    first: date | None = None,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """Write the preview of every list date from ``first`` on.

    ``first`` replaces the frozen start for the tests only; the command line
    has no way to set it.
    """

    started = time.monotonic()
    first = first or FIRST_DAY
    out.mkdir(parents=True, exist_ok=True)
    market = pr.load_market(
        db,
        first - timedelta(days=LOAD_DAYS),
        out / RAW_DIR_NAME,
        capital_reduction=CAPITAL_REDUCTION,
    )
    panel = market.panel
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    chosen = list_positions(taiex_days, first)
    if not chosen:
        raise SystemExit(f"no list date from {first}")
    session, engine = bb.orm_session(db)
    picks: list[dict[str, Any]] = []
    days: list[dict[str, Any]] = []
    try:
        for number, at in enumerate(chosen):
            item, met = rebuild_one(panel, taiex_days, at, session)
            rows, counts = day_rows(panel, item, met)
            picks += rows
            days.append(counts)
            if number % 20 == 0:
                progress(f"rebuilt {item.day} ({number + 1}/{len(chosen)})")
    finally:
        session.close()
        engine.dispose()
    list_dates = [row["list_date"] for row in days]
    result: dict[str, Any] = {
        "tool": TOOL,
        "version": VERSION,
        "design": DESIGN,
        "decision": DECISION,
        "label": LABEL,
        "definitions_sha256": definitions_sha256(),
        "round60_sha256": ROUND60_SHA256,
        "command": command,
        "tool_commit": ex.tool_commit(),
        "copy": pr.copy_facts(db),
        "source_kind": bb.HISTORICAL_SIM,
        "first_list_date": list_dates[0],
        "last_list_date": list_dates[-1],
        "list_dates": len(list_dates),
        "list_date_values": list_dates,
        "zones": {
            zone: {
                key: ZONES[zone][key] for key in ("name", "span", "hold", "evidence")
            }
            for zone in ORDER
        },
        "stats": stats(days),
        "days": days,
    }
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    result["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    write_outputs(out, result, picks, days)
    return result


# --- definitions ----------------------------------------------------------------------------


def _source_sha256(function: Callable) -> str:
    return hashlib.sha256(inspect.getsource(function).encode("utf-8")).hexdigest()


def definitions() -> dict[str, Any]:
    """What the preview is frozen on; round60_research's hash covers the
    pools' rebuild (``rebuild_day`` and the product code it calls),
    ``trend_ids``, ``ordered`` and ``share``."""

    return {
        "version": VERSION,
        "design": DESIGN,
        "zones": ZONES,
        "order": ORDER,
        "top": TOP,
        "total": TOTAL,
        "dedupe": {
            "keep": "the zone of the longest hold (the last of order)",
            "compare": "the lists before the de-duplication",
            "refill": False,
        },
        "trend": [TREND, r60.HYPOTHESES[TREND]],
        "texts": {
            "label": LABEL,
            "empty": EMPTY,
            "stop_target": STOP_TARGET,
            "trend_not_met": TREND_NOT_MET,
            "also": ALSO,
            "entry": ENTRY,
            "exit": EXIT,
        },
        "overlaps": [list(pair) for pair in OVERLAPS],
        "overlap_rule": "share(shorter, longer) before the de-duplication; "
        "a day with either zone empty is not counted",
        "files": FILES,
        "pick_fields": PICK_FIELDS,
        "day_fields": DAY_FIELDS,
        "first_day": FIRST_DAY,
        "list_dates": "every TAIEX session from the first on or after first_day "
        "to the copy's last, 241 sessions behind",
        "load_days": LOAD_DAYS,
        "capital_reduction": CAPITAL_REDUCTION,
        "list_kinds": bb.LIST_KINDS,
        "main_hold": bb.MAIN_HOLD,
        "source_kind": bb.HISTORICAL_SIM,
        "sources": {
            "backtest_baseline": bb.VERSION,
            "round60_research": [r60.VERSION, r60.definitions_sha256()],
        },
        "code": {
            f"{TOOL}.{function.__qualname__}": _source_sha256(function)
            for function in OWN_CODE
        }
        | {
            f"backtest_baseline.{bb.orm_session.__qualname__}": _source_sha256(
                bb.orm_session
            )
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def source_problems() -> list[str]:
    """Refuse when a source tool or this tool is not the one frozen."""

    problems = []
    for name, module in (("backtest_baseline", bb), ("round60_research", r60)):
        if module.VERSION != SOURCE_VERSIONS[name]:
            problems.append(
                f"{name} is version {module.VERSION}, the preview was frozen on "
                f"version {SOURCE_VERSIONS[name]}"
            )
    if r60.definitions_sha256() != ROUND60_SHA256:
        problems.append(
            "round60_research's definitions_sha256 is not the one the preview "
            "was frozen on"
        )
    if definitions_sha256() != FROZEN_SHA256:
        problems.append(
            f"{TOOL}'s definitions_sha256 is not the frozen one: a change is a "
            "new version and a new freeze"
        )
    return problems


# --- the command -----------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="three_zone_preview.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a copy_db.py copy of stock.db")
    parser.add_argument("--out", required=True)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    problems += source_problems()
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    result = run(
        db,
        Path(args.out),
        command="python tools/research/three_zone_preview.py " + " ".join(argv),
        progress=progress,
    )
    line = {
        "list_dates": result["list_dates"],
        "first_list_date": result["first_list_date"],
        "last_list_date": result["last_list_date"],
        "definitions_sha256": result["definitions_sha256"],
        "elapsed_seconds": result["elapsed_seconds"],
        "peak_memory_gb": result["peak_memory_gb"],
    }
    print(json.dumps(line, ensure_ascii=False))
    return 0


# This tool's own functions, fixed when the module loads: a test that swaps
# one of them (a spy) does not change the definitions, an edit of one does.
OWN_CODE = (
    zone_lists, dedupe, overlaps, list_positions, rebuild_one, ref_close,
    day_rows, stats, markdown, _write_csv, write_outputs, run, main, _parser,
)  # fmt: skip


if __name__ == "__main__":
    sys.exit(main())
