"""Backtest data inventory and the rolling 60／120-session quant baseline (#1604).

Two entry points, both read only (``mode=ro`` + ``query_only``) and both
refusing the production database, Taipei 21:30–23:30 and less free memory
than ``--min-free-gb`` as ``exit_research.py`` does:

- ``--inventory``: per data item the short pool, the candidate pool and the
  two AI lists read (``INVENTORY``), the first and last date, the rows, the
  days, the market sessions in between without a row, the delisted and
  transferred instruments with rows, and the fixed publication and
  availability notes; ``inventory.md``／``inventory.json``.  This is the
  table of docs/spec/backtest_data.md, run on a production copy and on the
  research DB.
- the baseline (default): every market session T of the reconstructible
  range, the evening short pool and candidate pool rebuilt from what was
  known by T's evening (``rebuild_day``: the product's own source functions
  and ``select_entries`` on bars, chips, MOPS material information and
  monthly revenues; the sources without history are empty and listed), the
  top ``TOP`` of each pool bought at T+1's open and held K sessions through
  ``portfolio_research.simulate`` (#682's engine: K accounts, costs, limit
  locks, delayed sales), against the whole selected pool (same pool) and
  TAIEX; rolling 60 and 120-session windows and the regimes of T.

Every output row carries ``source_kind`` (``SOURCE_KINDS``): this tool writes
``historical_sim`` rows only; ``live_push`` days are read from the stored AI
lists (``live_push_days``) and listed beside them, never made up for a day
without a stored reading; ``model_rerun`` is never produced here.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402

VERSION = 1
DESIGN = "1604"

# --- the three source kinds (docs/spec/backtest_data.md「三種來源」) -----------

LIVE_PUSH = "live_push"
HISTORICAL_SIM = "historical_sim"
MODEL_RERUN = "model_rerun"
SOURCE_KINDS = {
    LIVE_PUSH: "真實推送",
    HISTORICAL_SIM: "歷史模擬",
    MODEL_RERUN: "新模型重跑",
}


# --- the inventory ----------------------------------------------------------

STOCK_TYPES = ("stock", "ipo")
STOCKS = "i.instrument_type in ('stock', 'ipo')"
GONE = ("delisted", "transferred")


@dataclass(frozen=True)
class Item:
    """One data item: where it lives, who reads it, when it is known."""

    key: str
    name: str
    used_by: str
    table: str
    day: str  # the date expression (a column or substr of one)
    where: str = "1 = 1"  # on the table aliased ``t``
    # On ``instruments i``: the rows of these instruments only (t.instrument_id)
    instruments: str | None = None
    # Read the table front to back (``not indexed``): a column outside the
    # index (foreign_buy, margin_balance, turnover_status) makes the index
    # walk a random read of the whole table, an hour on the research DB.
    scan: bool = False
    daily: bool = False  # one row per market session expected: count the gaps
    published: str = ""
    available: str = ""


INVENTORY: tuple[Item, ...] = (
    Item(
        "taiex",
        "加權指數日 K（交易日曆、對指數的超額、行情分段）",
        "短線池、候選池、AI 兩份",
        "market_bars",
        "t.trading_date",
        instruments="i.instrument_type = 'index' and i.exchange = 'TWSE' "
        "and i.symbol = 'TAIEX'",
        daily=True,
        published="T 收盤後（daily 21:30 起收）",
        available="T 晚上可用；盤前截止前可得",
    ),
    Item(
        "bars_twse",
        "上市個股日 K（開高低收、量）",
        "短線池（母體、volume_up、breakout20）、候選池（流動、volume、near_high_240、limit、gap）、AI 兩份（price、level_facts）",
        "market_bars",
        "t.trading_date",
        instruments="i.instrument_type in ('stock', 'ipo') and i.exchange = 'TWSE'",
        daily=True,
        published="T 收盤後",
        available="T 晚上可用",
    ),
    Item(
        "bars_tpex",
        "上櫃個股日 K（開高低收、量）",
        "同上市個股日 K",
        "market_bars",
        "t.trading_date",
        instruments="i.instrument_type in ('stock', 'ipo') and i.exchange = 'TPEx'",
        daily=True,
        published="T 收盤後",
        available="T 晚上可用",
    ),
    Item(
        "turnover",
        "個股成交金額（turnover_status = available）",
        "候選池 features 的 20 日均額（只給 AI 看，不選股）",
        "market_bars",
        "t.trading_date",
        "t.turnover_status = 'available'",
        instruments=STOCKS,
        daily=True,
        published="T 收盤後",
        available="T 晚上可用",
        scan=True,
    ),
    Item(
        "corporate_actions",
        "除權息（價格基準）",
        "兩池的報酬與 240 日高點、AI 的還原價",
        "corporate_actions",
        "t.action_date",
        instruments=STOCKS,
        published="除權息交易日前公告",
        available="除權息日前已知；研究工具以 action_date 回看",
    ),
    Item(
        "trading_halts",
        "減資、面額變更停止買賣（還原因子）",
        "回測的還原（portfolio_research capital_reduction）、AI 的 level_facts",
        "trading_halts",
        "t.halt_start",
        "t.reason in ('capital_reduction', 'par_value_change')",
        instruments=STOCKS,
        published="停止買賣前公告；參考價表恢復前才列",
        available="保守以 halt_start 起才算知道",
    ),
    Item(
        "chips_twse",
        "上市三大法人買賣超（外資有值）",
        "短線池 chips_top20、候選池 chips、AI 的 chips",
        "chip_snapshots",
        "t.trading_date",
        "t.foreign_buy is not null",
        instruments="i.exchange = 'TWSE' and i.instrument_type in ('stock', 'ipo')",
        daily=True,
        published="T 約 16:00 後；23:00 法人重抓會改寫 T",
        available="T 晚上可用（晚上那輪讀 21:30 的值）",
        scan=True,
    ),
    Item(
        "chips_tpex",
        "上櫃三大法人買賣超（外資有值）",
        "同上市三大法人",
        "chip_snapshots",
        "t.trading_date",
        "t.foreign_buy is not null",
        instruments="i.exchange = 'TPEx' and i.instrument_type in ('stock', 'ipo')",
        daily=True,
        published="T 約 16:00 後；23:00 法人重抓會改寫 T",
        available="T 晚上可用",
        scan=True,
    ),
    Item(
        "margin",
        "融資、融券餘額",
        "AI 短線的 chips（margin_balance、short_balance）",
        "chip_snapshots",
        "t.trading_date",
        "t.margin_balance is not null",
        instruments=STOCKS,
        daily=True,
        published="T 收盤後",
        available="T 晚上可用",
        scan=True,
    ),
    Item(
        "theme_members",
        "題材成員（theme_groups 的 group_type = theme／group_memberships，valid_from）",
        "兩池 hot_theme、theme_rising 與同題材上限、AI 的 groups",
        "group_memberships",
        "t.valid_from",
        "t.role = 'member' and t.group_id in "
        "(select g.id from theme_groups g where g.group_type = 'theme')",
        instruments=STOCKS,
        published="題材表版本日（初版 2026-10-17）",
        available="表版本日起：初版的 valid_from 2026-01-01 是回溯，2026-10-17 前不可知；"
        "2026-11-24 加的不回溯",
    ),
    Item(
        "theme_heat",
        "題材熱度 theme_heat_v1（run）",
        "兩池 hot_theme、theme_rising，AI 的 theme_heat",
        "theme_heat_runs",
        "t.trading_date",
        "t.status = 'computed'",
        daily=True,
        published="daily 當晚",
        available="T 晚上可用；需要當時的新聞，不能重算",
    ),
    Item(
        "theme_cluster",
        "量價共振分群（run）",
        "候選池 cluster",
        "theme_cluster_runs",
        "t.trading_date",
        daily=True,
        published="daily 當晚",
        available="T 晚上可用",
    ),
    Item(
        "rule_list",
        "背景規則名單（candidate_runs）",
        "候選池 rule_signal、AI 的 on_today_list／strategy_levels",
        "candidate_runs",
        "t.trading_date",
        daily=True,
        published="daily 當晚",
        available="T 晚上可用；歷史要跑研究回測才有",
    ),
    Item(
        "strategy_lists",
        "H2、X4 名單（strategy_list_runs）",
        "候選池 h2、x4，AI 持有版的 ranks",
        "strategy_list_runs",
        "t.trading_date",
        daily=True,
        published="daily 當晚",
        available="T 晚上可用",
    ),
    Item(
        "mainstream",
        "主流族群名單（mainstream_runs）",
        "AI 持有版的 ranks",
        "mainstream_runs",
        "t.trading_date",
        daily=True,
        published="daily 當晚",
        available="T 晚上可用",
    ),
    Item(
        "news_media",
        "媒體新聞（news_items，source_kind = media，台北發布日）",
        "候選池 news、兩池 morning_news、AI 的 news",
        "news_items",
        "substr(datetime(t.published_at, '+8 hours'), 1, 10)",
        "t.source_kind = 'media' and t.published_at is not null",
        published="發布時",
        available="collected_at 起；只有上線後收的，不能回補",
    ),
    Item(
        "news_ai",
        "新聞 AI 判讀（news_llm_results，done）",
        "候選池 news（要有判讀）、AI 的 news 方向",
        "news_llm_results",
        "substr(datetime(t.llm_run_at, '+8 hours'), 1, 10)",
        "t.llm_status = 'done'",
        published="判讀完成時",
        available="llm_run_at 起",
    ),
    Item(
        "mops_events",
        "重大訊息（events，material_information）",
        "候選池 mops_event",
        "events",
        "t.event_date",
        "t.event_type = 'material_information'",
        instruments=STOCKS,
        published="事件日（盤中或盤後）",
        available="T 晚上可用（晚上那輪讀 T 的事件）",
    ),
    Item(
        "revenues",
        "月營收（monthly_revenues，公布日）",
        "候選池 revenue、AI 持有版的 revenue",
        "monthly_revenues",
        "t.announcement_date",
        "t.yoy is not null",
        instruments=STOCKS,
        published="次月 10 日前；回補列的公布日是法定期限",
        available="announcement_date 當晚起",
    ),
    Item(
        "fundamentals",
        "季報 EPS（fundamental_snapshots，Q1～Q4）",
        "AI 持有版的 fundamental",
        "fundamental_snapshots",
        "t.announcement_date",
        "t.fiscal_period in ('Q1', 'Q2', 'Q3', 'Q4')",
        instruments=STOCKS,
        published="法定期限前",
        available="announcement_date 起",
    ),
    Item(
        "watchlist",
        "自選（instruments.is_watchlisted，只有現況）",
        "候選池 watchlist",
        "instruments",
        "substr(t.created_at, 1, 10)",
        "t.is_watchlisted = 1",
        published="—",
        available="只有現在的值，沒有歷史",
    ),
    Item(
        "holdings",
        "持股（portfolio_positions，只有現況）",
        "候選池 holding",
        "portfolio_positions",
        "substr(t.updated_at, 1, 10)",
        "t.shares > 0",
        published="—",
        available="只有現在的值，沒有歷史",
    ),
    Item(
        "us_indices",
        "美股四檔指數日 K",
        "AI 兩份的市場輸入",
        "market_bars",
        "t.trading_date",
        instruments="i.instrument_type = 'index' and i.exchange = 'US'",
        published="美東收盤後（台北清晨）",
        available="D 08:15 截止前可得",
    ),
    Item(
        "tx_day",
        "台指期一般時段日 K",
        "AI 兩份的市場輸入",
        "market_bars",
        "t.trading_date",
        instruments="i.instrument_type = 'futures'",
        daily=True,
        published="T 13:45 後",
        available="T 晚上可用",
    ),
    Item(
        "tx_night",
        "台指期夜盤（futures_night_bars）",
        "AI 兩份的市場輸入",
        "futures_night_bars",
        "t.trading_date",
        published="D 05:00 收盤",
        available="D 08:15 截止前可得",
    ),
    Item(
        "candidate_pool",
        "候選池 run（candidate_pool_v1／v2）",
        "AI 持有版的股票來源",
        "candidate_pool_runs",
        "t.trading_date",
        "t.version like 'candidate_pool_%' and t.phase = 'evening'",
        daily=True,
        published="daily 當晚（早上那輪 08:20）",
        available="T 晚上可用；寫了不改",
    ),
    Item(
        "short_pool",
        "短線池 run（short_pool_v1）",
        "AI 短線的股票來源",
        "candidate_pool_runs",
        "t.trading_date",
        "t.version like 'short_pool_%' and t.phase = 'evening'",
        daily=True,
        published="daily 當晚（早上那輪 08:20）",
        available="T 晚上可用；寫了不改",
    ),
    Item(
        "premarket_ai",
        "早盤 AI 判讀（premarket_ai_readings，done）",
        "早報、候選池對答案",
        "premarket_ai_readings",
        "t.session_date",
        "t.status = 'done'",
        published="D 08:0x",
        available="寫了不改；input_json 是當時的快照",
    ),
    Item(
        "ai_hold",
        "AI 持有名單（ai_list_readings，list_kind = hold，done）",
        "真實推送（持有）",
        "ai_list_readings",
        "t.session_date",
        "t.role = 'champion' and t.list_kind = 'hold' and t.status = 'done'",
        published="D 08:21",
        available="寫了不改；input_json 是當時的快照",
    ),
    Item(
        "ai_short",
        "AI 短線名單（ai_list_readings，list_kind = short，done）",
        "真實推送（短線）",
        "ai_list_readings",
        "t.session_date",
        "t.role = 'champion' and t.list_kind = 'short' and t.status = 'done'",
        published="D 08:21",
        available="寫了不改；input_json 是當時的快照",
    ),
    Item(
        "ai_failed",
        "AI 名單沒產出（ai_list_readings，failed／rejected）",
        "真實推送的缺口",
        "ai_list_readings",
        "t.session_date",
        "t.role = 'champion' and t.status in ('failed', 'rejected')",
        published="D 08:21",
        available="這些日子沒有 AI 決策",
    ),
    Item(
        "ai_scores",
        "AI 名單對答案（ai_list_scores）",
        "真實推送的成績",
        "ai_list_scores",
        "t.session_date",
        "t.role = 'champion'",
        published="T+N 收盤後的 daily",
        available="horizon 到期才寫",
    ),
)


def item_sql(item: Item) -> dict[str, str]:
    """The queries of one item, as written in docs/spec/backtest_data.md.

    ``days`` counts the rows per day (first, last, rows, days and the gaps
    all come from it); ``gone`` counts the delisted and transferred
    instruments with a row.  An instrument filter is a subquery so that the
    bars are read through their (instrument_id, trading_date) index.
    """

    scope = (
        f" and t.instrument_id in (select i.id from instruments i where {item.instruments})"
        if item.instruments
        else ""
    )
    hint = " not indexed" if item.scan else ""
    out = {
        "days": f"select {item.day}, count(*) from {item.table} t{hint} "
        f"where {item.where}{scope} group by 1"
    }
    if item.instruments:
        out["gone"] = (
            f"select i.status, count(*) from instruments i where {item.instruments} "
            f"and i.status in ('delisted', 'transferred') and exists (select 1 from "
            f"{item.table} t where t.instrument_id = i.id and {item.where}) "
            f"group by i.status"
        )
    return out


def _tables(con) -> set[str]:
    return {
        row[0]
        for row in con.execute("select name from sqlite_master where type = 'table'")
    }


def taiex_sessions(con) -> list[str]:
    return [
        row[0]
        for row in con.execute(
            "select t.trading_date from market_bars t join instruments i "
            "on i.id = t.instrument_id where i.instrument_type = 'index' "
            "and i.exchange = 'TWSE' and i.symbol = 'TAIEX' order by 1"
        )
    ]


def rows_by_year(counts: Mapping[str, int]) -> Counter:
    years: Counter = Counter()
    for day, count in counts.items():
        years[day[:4]] += count
    return years


def measure(con, item: Item, sessions: Sequence[str]) -> dict[str, Any]:
    """One item's numbers on one database; ``missing`` when the table is not there."""

    if item.table not in _tables(con):
        return {"status": "no_table"}
    queries = item_sql(item)
    counts = {day: count for day, count in con.execute(queries["days"]) if day}
    if not counts:
        return {"status": "empty", "rows": 0}
    first, last = min(counts), max(counts)
    out: dict[str, Any] = {
        "status": "rows",
        "first": first,
        "last": last,
        "rows": sum(counts.values()),
        "days": len(counts),
        "years": dict(sorted(rows_by_year(counts).items())),
    }
    if item.daily:
        inside = [day for day in sessions if first <= day <= last]
        gaps = [day for day in inside if day not in counts]
        out["sessions"] = len(inside)
        out["gap_sessions"] = len(gaps)
        out["gap_examples"] = gaps[:5]
        out["gap_years"] = dict(sorted(Counter(day[:4] for day in gaps).items()))
    if item.instruments:
        out["gone"] = {status: count for status, count in con.execute(queries["gone"])}
    return out


def notify_logs(log_dir: Path | None) -> dict[str, Any] | None:
    """The 08:45 send records (``notify-YYYYMMDD.log``, no table)."""

    if log_dir is None:
        return None
    names = sorted(path.name for path in log_dir.glob("notify-*.log"))
    days = sorted(name[len("notify-") : len("notify-") + 8] for name in names)
    return {
        "dir": str(log_dir),
        "files": len(names),
        "first": days[0] if days else None,
        "last": days[-1] if days else None,
    }


def inventory(db: Path, label: str, log_dir: Path | None = None) -> dict[str, Any]:
    con = lib.connect_read_only(db)
    try:
        sessions = taiex_sessions(con)
        try:
            alembic = con.execute("select version_num from alembic_version").fetchone()[
                0
            ]
        except Exception:  # noqa: BLE001 - an isolated test database has none
            alembic = None
        statuses = {
            f"{status}:{kind}": count
            for status, kind, count in con.execute(
                "select status, instrument_type, count(*) from instruments "
                "where instrument_type in ('stock', 'ipo') group by 1, 2"
            )
        }
        items = []
        for item in INVENTORY:
            started = time.monotonic()
            numbers = measure(con, item, sessions)
            numbers["seconds"] = round(time.monotonic() - started, 1)
            items.append({"key": item.key, **numbers})
    finally:
        con.close()
    return {
        "label": label,
        "db": str(db),
        "alembic": alembic,
        "taiex_first": sessions[0] if sessions else None,
        "taiex_last": sessions[-1] if sessions else None,
        "instrument_status": statuses,
        "items": items,
        "notify_logs": notify_logs(log_dir),
    }


def _cell(numbers: Mapping[str, Any]) -> str:
    if numbers.get("status") == "no_table":
        return "沒有這張表"
    if numbers.get("status") == "empty":
        return "0 列"
    text = f"{numbers['first']}～{numbers['last']}，{numbers['rows']:,} 列、{numbers['days']:,} 天"
    if "gap_sessions" in numbers:
        text += (
            f"；區間內缺 {numbers['gap_sessions']:,}／{numbers['sessions']:,} 個交易日"
        )
    gone = numbers.get("gone")
    if gone is not None:
        parts = [f"{key} {value}" for key, value in sorted(gone.items())]
        text += "；下市、轉板檔數：" + ("、".join(parts) if parts else "0")
    return text


def inventory_markdown(result: Mapping[str, Any]) -> str:
    lines = [
        f"# 資料盤點：{result['label']}",
        "",
        f"- DB：`{result['db']}`，alembic `{result['alembic']}`；TAIEX "
        f"{result['taiex_first']}～{result['taiex_last']}",
        "- 標的狀態（stock／ipo）："
        + "、".join(
            f"{k} {v:,}" for k, v in sorted(result["instrument_status"].items())
        ),
    ]
    logs = result.get("notify_logs")
    if logs is not None:
        lines.append(
            f"- 發送紀錄 `notify-*.log`：{logs['files']} 個檔，{logs['first']}～{logs['last']}"
        )
    lines += [
        "",
        "| 項目 | 誰讀 | 範圍 | 缺口的年 | 公告 | 可用 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    by_key = {item.key: item for item in INVENTORY}
    for numbers in result["items"]:
        item = by_key[numbers["key"]]
        years = numbers.get("gap_years") or {}
        gap_text = "、".join(f"{year}:{count}" for year, count in years.items()) or "—"
        lines.append(
            f"| `{item.key}` {item.name} | {item.used_by} | {_cell(numbers)} | "
            f"{gap_text} | {item.published} | {item.available} |"
        )
    return "\n".join(lines) + "\n"


def write_inventory(out: Path, result: Mapping[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "inventory.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "inventory.md").write_text(inventory_markdown(result), encoding="utf-8")


# --- the three sources on a day ---------------------------------------------

LIST_KINDS = {"short": "short_pool", "hold": "candidate_pool"}


# 08:45 Taipei on the session date: the Telegram push (docs/spec/ai_list.md 顯示),
# 00:45 in the UTC-naive finished_at.
PUSH_UTC = "00:45:00"


def reading_status(
    status: str,
    has_input: bool,
    trigger: str | None,
    finished_at: str | None,
    session_date: str,
) -> str:
    """What one champion reading was on its session date.

    ``done`` only for the scheduled run that finished with its input snapshot
    before the 08:45 push: that is what was sent.  A ``done`` run after the
    push or by hand (a rerun after a failed schedule, #1603) is
    ``done_after_push``; it was not that morning's decision.
    """

    if status != "done":
        return status
    if not has_input:
        return "done_without_snapshot"
    pushed = f"{session_date} {PUSH_UTC}"
    if trigger == "scheduler" and finished_at is not None and finished_at < pushed:
        return "done"
    return "done_after_push"


def live_push_days(con) -> dict[tuple[str, str], dict[str, Any]]:
    """{(list kind, list date T): the stored AI list of that day}.

    Only the champion's scheduled ``done`` reading with its input snapshot,
    finished before the 08:45 push, is an AI decision of that day
    (``reading_status``); ``failed``／``rejected`` readings, reruns after the
    push and days without any reading give none (``ai_decision`` returns
    None), and nothing is ever filled in from another day or from the
    rebuilt pool.
    """

    if "ai_list_readings" not in _tables(con):
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    rows = con.execute(
        "select r.id, r.list_kind, r.list_date, r.session_date, r.status, "
        "r.prompt_version, r.llm_model, r.input_json is not null, r.trigger, "
        "r.finished_at, "
        "(select count(*) from ai_list_picks p where p.reading_id = r.id) "
        "from ai_list_readings r where r.role = 'champion' "
        "order by r.list_date, r.list_kind, r.sequence, r.id"
    )
    for (
        reading_id,
        kind,
        list_date,
        session_date,
        raw_status,
        prompt,
        model,
        has_input,
        trigger,
        finished_at,
        picks,
    ) in rows:
        status = reading_status(
            raw_status, bool(has_input), trigger, finished_at, session_date
        )
        key = (kind, list_date)
        entry = out.setdefault(
            key,
            {
                "list_kind": kind,
                "list_date": list_date,
                "statuses": [],
                "reading": None,
            },
        )
        entry["statuses"].append(status)
        if status == "done" and entry["reading"] is None:
            entry["reading"] = {
                "id": reading_id,
                "session_date": session_date,
                "prompt_version": prompt,
                "llm_model": model,
                "picks": picks,
            }
    return out


def ai_decision(
    live: Mapping[tuple[str, str], Mapping[str, Any]], kind: str, day: str
) -> Mapping[str, Any] | None:
    """The stored AI decision of ``day`` (list date), or None: never made up."""

    entry = live.get((kind, day))
    return None if entry is None else entry.get("reading")


def source_rows(
    days: Sequence[str],
    live: Mapping[tuple[str, str], Mapping[str, Any]],
    rebuilt: Mapping[str, set[str]],
) -> list[dict[str, Any]]:
    """Per list date and list kind, what each source kind has (``sources.csv``)."""

    rows = []
    for day in days:
        for kind, pool in LIST_KINDS.items():
            decision = ai_decision(live, kind, day)
            entry = live.get((kind, day))
            rows.append(
                {
                    "list_date": day,
                    "list_kind": kind,
                    HISTORICAL_SIM: pool in rebuilt.get(day, set()),
                    LIVE_PUSH: decision["id"] if decision else "",
                    "live_push_status": "done"
                    if decision
                    else ("/".join(entry["statuses"]) if entry else "no_reading"),
                    MODEL_RERUN: "",
                }
            )
    return rows


# --- the pools rebuilt from history -----------------------------------------

TOP = 5  # the AI lists name at most 5
HOLDS = {"short_pool": (1, 3, 5), "candidate_pool": (5, 10, 20)}
MAIN_HOLD = {"short_pool": 5, "candidate_pool": 20}
WINDOWS = (60, 120)
STEP = 20  # a window ends every STEP sessions (and on the last one)
TAIL = 0.05
# The sources each pool keeps in the rebuild, and why the others are empty.
SHORT_KEPT = ("volume_up", "breakout20", "chips_top20")
CANDIDATE_KEPT = (
    "mops_event",
    "revenue",
    "chips",
    "volume",
    "near_high_240",
    "limit",
    "gap",
)
NOT_REBUILT = {
    "watchlist": "只有現在的自選，沒有歷史",
    "holding": "只有現在的持股，沒有歷史",
    "rule_signal": "背景規則名單只有上線後的 run；歷史要另跑研究回測",
    "hot_theme": "題材熱度要當時的新聞，上線前沒有",
    "theme_rising": "同 hot_theme",
    "h2": "H2 名單只有上線後的 run",
    "x4": "X4 名單只有上線後的 run",
    "cluster": "量價共振分群只有上線後的 run",
    "news": "媒體新聞與 AI 判讀只有上線後收的",
    "morning_news": "早上那輪的新聞窗口過了就補不回",
}
# 2015-06-01 起漲跌幅 ±10%；上櫃三大法人 2014-12-01 起（DATA_SOURCES「各來源最早
# 可得」），5 天都要有外資值：第一個兩市都有的 T 是 2014-12-05。
FIRST_T = date(2014, 12, 5)
LOAD_DAYS = 400  # calendar days of bars before FIRST_T (241 sessions)
# docs/INDUSTRY_CLASSIFICATION.md 初版與回溯限制: themes_v1 2026.10.17.
THEME_TABLE_DATE = date(2026, 10, 17)


@dataclass(frozen=True)
class Segment:
    key: str
    name: str
    first: date | None
    last: date | None


# docs/spec/evidence.md「分段」; the validation segment is left out unless
# asked for (#1604 決定 7817584670): it is kept unseen for the hypotheses that
# pass exploration, so a baseline must not show the pools' rules on it.
SEGMENTS = (
    Segment("explore", "探索段", None, date(2019, 12, 31)),
    Segment("validation", "驗證段", date(2020, 1, 2), date(2024, 9, 27)),
    Segment("used", "已用段", date(2024, 9, 30), date(2026, 11, 13)),
    Segment("reserve", "保留段", date(2026, 11, 14), None),
)
VALIDATION = "validation"
# docs/ops/platform/macos.md: start when the container's MemAvailable is at
# least 4,928,307 kB (free_memory_gb reads GiB).
MIN_FREE_GB = 4_928_307 / 2**20


def segment_of(day: date) -> Segment:
    for segment in SEGMENTS:
        if (segment.first is None or day >= segment.first) and (
            segment.last is None or day <= segment.last
        ):
            return segment
    raise ValueError(f"{day} is between segments")


@dataclass(frozen=True)
class Pick:
    instrument_id: int
    rank: int | None
    sources: tuple[str, ...]


@dataclass
class Day:
    """One list date's two rebuilt pools."""

    day: date
    short: list[Any]  # app.candidate_pool.Entry (run keeps the selected Picks)
    candidate: list[Any]
    universe: dict[str, int]
    regime: str


def slim(item: Day) -> Day:
    """Keep only the selected entries of a day: thousands of list dates hold
    every liquid stock's Entry otherwise."""

    def picks(entries):
        return [
            Pick(entry.instrument_id, entry.rank, tuple(sorted(entry.hits)))
            for entry in entries
            if entry.selected
        ]

    return Day(
        item.day, picks(item.short), picks(item.candidate), item.universe, item.regime
    )


def window_sessions(sessions: Sequence[date], at: int, count: int) -> list[date]:
    return list(sessions[max(0, at + 1 - count) : at + 1])


def _value(array_, at: int) -> float | None:
    value = array_[at]
    return None if value != value or value <= 0 else float(value)  # NaN, 0 → None


def bars_of(item: lib.Series, sessions: Sequence[date]):
    """``app.candidate_pool.Bars`` of ``item`` on ``sessions`` (None: no bar)."""

    from app.candidate_pool import Bars

    size = len(sessions)
    out = Bars(item.instrument_id, *([None] * size for _ in range(6)))
    for k, day in enumerate(sessions):
        at = item.position.get(day)
        if at is None:
            continue
        out.close[k] = _value(item.close, at)
        out.open[k] = _value(item.open, at)
        out.high[k] = _value(item.high, at)
        out.low[k] = _value(item.low, at)
        out.volume[k] = float(item.volume[at])
    out.last_bar_id = None
    return out


def liquid_of(
    panel: lib.Panel, sessions: Sequence[date], days: int, min_lots: float
) -> dict[int, float]:
    """``candidate_pool.liquid_ids`` without ``status = 'active'``: every stock
    or IPO with a bar on each of the last ``days`` sessions, mean ≥ the floor.

    The product reads today's status; history must keep the stocks delisted
    since (they were listed then).
    """

    window = list(sessions[-days:])
    out: dict[int, float] = {}
    for instrument_id in panel.listed.get(window[-1], ()):
        item = panel.series[instrument_id]
        volumes = []
        for day in window:
            at = item.position.get(day)
            if at is None:
                break
            volumes.append(float(item.volume[at]))
        if len(volumes) != len(window):
            continue
        lots = sum(volumes) / len(volumes) / lib.SHARES_PER_LOT
        if lots >= min_lots:
            out[instrument_id] = lots
    return out


def ratios_of(
    panel: lib.Panel,
    ids: Iterable[int],
    sessions: Sequence[date],
    bars: Mapping[int, Any],
    config,
) -> dict[int, tuple[float, int | None]]:
    """``candidate_pool.institutional_ratios`` on the panel's chips: the three
    institutions' net buy of the last 5 sessions (a foreign value on each)
    over the volume of the last 20."""

    out: dict[int, tuple[float, int | None]] = {}
    recent_days = sessions[-config.chips_sessions :]
    for instrument_id in ids:
        item = panel.series.get(instrument_id)
        if item is None:
            continue
        flows = []
        for day in recent_days:
            at = item.position.get(day)
            if at is None:
                break
            foreign = item.chips["foreign_buy"][at]
            if foreign != foreign:
                break
            trust = item.chips["trust_buy"][at]
            dealer = item.chips["dealer_buy"][at]
            flows.append(
                foreign
                + (0.0 if trust != trust else trust)
                + (0.0 if dealer != dealer else dealer)
            )
        if len(flows) != config.chips_sessions:
            continue
        held = bars.get(instrument_id)
        recent = [] if held is None else held.volume[-config.liquidity_days :]
        if not recent or any(v is None for v in recent):
            continue
        total = sum(recent)
        if total <= 0:
            continue
        out[instrument_id] = (sum(flows) / total, None)
    return out


def regime_of(closes: Sequence[float]) -> str:
    """TAIEX on T: 多頭 close > MA60 and MA20 > MA60; 空頭 close < MA60 and
    MA20 < MA60; else 盤整 (fewer than 60 closes: 資料不足)."""

    if len(closes) < 60:
        return "unknown"
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes[-60:]) / 60
    close = closes[-1]
    if close > ma60 and ma20 > ma60:
        return "bull"
    if close < ma60 and ma20 < ma60:
        return "bear"
    return "range"


REGIMES = {"bull": "多頭", "bear": "空頭", "range": "盤整", "unknown": "資料不足"}


def _merge(pairs, tiers, features):
    from app.candidate_pool import FEATURE_KEYS, Entry

    entries: dict[int, Any] = {}
    for instrument_id, hit in pairs:
        entry = entries.get(instrument_id)
        if entry is None:
            entry = entries[instrument_id] = Entry(instrument_id, tiers=tiers)
        entry.add(hit)
    for entry in entries.values():
        values = features.get(entry.instrument_id, {})
        entry.features = {key: values.get(key) for key in FEATURE_KEYS}
    return list(entries.values())


def rebuild_day(
    panel: lib.Panel,
    taiex_days: Sequence[date],
    at: int,
    db,
    short_config=None,
    candidate_config=None,
) -> Day:
    """Both evening pools of ``taiex_days[at]`` from what was known that evening.

    The rules are the product's (``app.candidate_pool``, ``app.short_pool``):
    the same features, source functions, tiers, order, caps and theme cap;
    only the inputs differ: bars and chips from the panel (every stock or IPO
    listed that day, delisted since or not), MOPS material information,
    monthly revenues and theme memberships from ``db`` as of that day; the
    sources of ``NOT_REBUILT`` are empty.
    """

    from app import candidate_pool as cp
    from app import short_pool as sp

    short_config = short_config or sp.DEFAULT_SHORT_CONFIG
    candidate_config = candidate_config or cp.DEFAULT_CONFIG
    day = taiex_days[at]
    sessions = window_sessions(taiex_days, at, candidate_config.history_sessions)
    index_close = [panel.index_close[d] for d in sessions]
    liquid = liquid_of(
        panel,
        sessions,
        candidate_config.liquidity_days,
        candidate_config.min_average_lots,
    )
    universe = {
        key: value
        for key, value in liquid.items()
        if value >= short_config.min_average_lots
    }
    bars = {iid: bars_of(panel.series[iid], sessions) for iid in liquid}
    features = {
        iid: cp.stock_features(item, index_close, candidate_config)
        for iid, item in bars.items()
    }
    # The theme table's first version (2026-10-17) back-dated its members to
    # 2026-01-01 (docs/INDUSTRY_CLASSIFICATION.md 初版與回溯限制): before the
    # version date no theme was known, so the theme cap has nothing to count.
    known = db is not None and day >= THEME_TABLE_DATE
    themes = cp.theme_memberships(db, day) if known else {}

    short = short_entries(
        panel,
        day,
        sessions,
        index_close,
        universe,
        features,
        bars,
        themes,
        short_config,
    )
    cand_ctx = pool_context(
        panel,
        day,
        sessions,
        index_close,
        liquid,
        features,
        bars,
        themes,
        candidate_config,
    )
    pairs = []
    if db is not None:
        pairs += cp.mops_hits(db, cand_ctx)
        pairs += cp.revenue_hits(db, cand_ctx)
    pairs += cp.chips_hits(cand_ctx, cand_ctx.ratios)
    pairs += cp.price_hits(cand_ctx, set())
    candidate = _with_themes(_merge(pairs, cp.SOURCE_TIERS, features), themes)
    candidate = cp.select_entries(
        candidate,
        candidate_config.evening_cap,
        candidate_config.theme_cap,
        reserve=candidate_config.market_reserve,
        tier4_reserve=candidate_config.tier4_reserve,
    )
    closes = [panel.index_close[d] for d in sessions]
    return Day(
        day,
        short,
        candidate,
        {"liquid": len(liquid), "short_universe": len(universe)},
        regime_of(closes),
    )


def pool_context(
    panel: lib.Panel,
    day: date,
    sessions: Sequence[date],
    index_close: Sequence[float],
    members: Mapping[int, float],
    features: Mapping[int, Any],
    bars: Mapping[int, Any],
    themes: Mapping[int, list[str]],
    config,
):
    """``candidate_pool.Context`` on the panel: ``members`` is the pool's
    "liquid" (its universe), the chips ratios read from the panel."""

    from app import candidate_pool as cp

    ctx = cp.Context(
        day=day,
        sessions=sessions,
        index_close=index_close,
        liquid=members,
        features=features,
        bar_ids={},
        themes=themes,
        config=config,
        bars=bars,
    )
    ctx.ratios = ratios_of(panel, members, sessions, bars, config)
    return ctx


def short_entries(
    panel: lib.Panel,
    day: date,
    sessions: Sequence[date],
    index_close: Sequence[float],
    universe: Mapping[int, float],
    features: Mapping[int, Any],
    bars: Mapping[int, Any],
    themes: Mapping[int, list[str]],
    short_config=None,
) -> list[Any]:
    """The evening short pool on ``universe``: the product's ``volume_up``,
    ``breakout20`` and ``chips_top20`` merged, ranked and capped by
    ``select_entries`` (every entry, the selected first).  ``rebuild_day``
    passes the 5,000-lot universe; #1606 passes others (``bars`` and
    ``features`` must cover the universe)."""

    from app import candidate_pool as cp
    from app import short_pool as sp

    short_config = short_config or sp.DEFAULT_SHORT_CONFIG
    ctx = pool_context(
        panel,
        day,
        sessions,
        index_close,
        universe,
        features,
        bars,
        themes,
        short_config,
    )
    pairs = []
    pairs += sp.volume_up_hits(ctx)
    pairs += sp.breakout_hits(ctx)
    pairs += sp._renamed(cp.chips_hits(ctx, ctx.ratios), "chips_top20")
    entries = _with_themes(_merge(pairs, sp.SHORT_SOURCE_TIERS, features), themes)
    return cp.select_entries(entries, short_config.evening_cap, short_config.theme_cap)


def _with_themes(entries, themes):
    for entry in entries:
        entry.themes = [
            {"theme_id": group_id, "name": group_id}
            for group_id in themes.get(entry.instrument_id, [])
        ]
    return entries


def selected_ids(entries: Sequence[Any]) -> list[int]:
    return [
        entry.instrument_id for entry in entries if getattr(entry, "selected", True)
    ]


# --- trading the rebuilt pools (#682's engine) --------------------------------


def last_bars(
    panel: lib.Panel, statuses: Mapping[int, str]
) -> dict[int, tuple[int, float]]:
    """{instrument: (session index of its last bar, its last close)} of the
    delisted and transferred instruments whose bars end before the panel's."""

    position = {day: k for k, day in enumerate(panel.sessions)}
    final = len(panel.sessions) - 1
    out = {}
    for instrument_id, item in panel.series.items():
        if statuses.get(instrument_id) not in GONE or not item.dates:
            continue
        last = position[item.dates[-1]]
        if last >= final:
            continue
        close = None
        for at in range(len(item.dates) - 1, -1, -1):
            value = item.close[at]
            if value == value and value > 0:
                close = float(value)
                break
        if close is not None:
            out[instrument_id] = (last, close)
    return out


def exit_quote(market, ended: Mapping[int, tuple[int, float]]):
    """``market.quote`` that quotes a delisted or transferred stock, after its
    last bar, at that bar's close: held there, sold there on its due session
    (the holder's last price; costs and tax still apply).  Buys never reach it
    (``tradable_picks``)."""

    portfolio = lib._load("portfolio_research")

    def quote(instrument_id: int, s: int):
        found = market.quote(instrument_id, s)
        if found is not None:
            return found
        gone = ended.get(instrument_id)
        if gone is not None and s > gone[0]:
            return portfolio.Quote(gone[1], gone[1], True)
        return None

    return quote


def tradable_picks(
    picks: Mapping[int, list[int]],
    ended: Mapping[int, tuple[int, float]],
    counts: Counter,
) -> dict[int, list[int]]:
    """``picks`` without the names whose bars ended before the buy session."""

    out = {}
    for s, names in picks.items():
        kept = []
        for instrument_id in names:
            gone = ended.get(instrument_id)
            if gone is not None and s > gone[0]:
                counts["gone_before_buy"] += 1
                continue
            kept.append(instrument_id)
        out[s] = kept
    return out


def trade_return(position) -> float | None:
    """Net of every cost: proceeds over cash paid; None while unsold."""

    if position.proceeds is None or position.cost <= 0:
        return None
    return position.proceeds / position.cost - 1.0


def _compound(returns: Sequence[float]) -> float:
    return math.prod(1.0 + value for value in returns) - 1.0


def trade_block(returns: Sequence[float]) -> dict[str, Any]:
    if not returns:
        return {"trades": 0}
    quantile = lib.research_report().quantile
    tail = quantile(returns, TAIL)
    worst = [value for value in returns if value <= tail]
    return {
        "trades": len(returns),
        "win_rate": sum(1 for value in returns if value > 0) / len(returns),
        "expectancy": statistics.fmean(returns),
        "tail_p05": tail,
        "tail_mean": statistics.fmean(worst),
        "worst": min(returns),
    }


def excess_block(
    mine: Sequence[float], other: Sequence[float | None]
) -> dict[str, Any]:
    pairs = [(a, b) for a, b in zip(mine, other) if b is not None]
    if not pairs:
        return {"days": 0}
    differences = [a - b for a, b in pairs]
    return {
        "days": len(pairs),
        "excess": _compound([a for a, _ in pairs]) - _compound([b for _, b in pairs]),
        "daily_mean": statistics.fmean(differences),
        "t": lib.t_stat(differences),
    }


def window_ends(days: int, width: int, step: int = STEP) -> list[int]:
    if days < width:
        return []
    ends = list(range(width - 1, days, step))
    if ends[-1] != days - 1:
        ends.append(days - 1)
    return ends


@dataclass
class Variant:
    pool: str
    hold: int
    key: str  # top5 or pool
    returns: list[float]
    trades: list[tuple[int, float | None]]  # (buy session offset, net return)
    counts: dict[str, int] = field(default_factory=dict)


def evaluate_block(
    variant: Variant,
    rows: Sequence[int],
    benchmarks: Mapping[str, Sequence[float | None]],
    trade_rows: set[int] | None = None,
) -> dict[str, Any]:
    mine = [variant.returns[i] for i in rows]
    chosen = set(rows) if trade_rows is None else trade_rows
    closed = [
        ret for offset, ret in variant.trades if offset in chosen and ret is not None
    ]
    block = {
        "days": len(rows),
        "return": _compound(mine) if mine else None,
        "max_drawdown": lib._load("portfolio_research").max_drawdown(mine),
        **trade_block(closed),
    }
    for name, series in benchmarks.items():
        block[f"vs_{name}"] = excess_block(mine, [series[i] for i in rows])
    return block


def benchmarks_of(
    variant: Variant, pool_returns, taiex
) -> dict[str, Sequence[float | None]]:
    if variant.key == "pool":
        return {"taiex": taiex}
    return {"pool": pool_returns, "taiex": taiex}


def rolling(
    variant: Variant, dates: Sequence[date], benchmarks
) -> list[dict[str, Any]]:
    rows = []
    for width in WINDOWS:
        for end in window_ends(len(dates), width):
            span = list(range(end + 1 - width, end + 1))
            block = evaluate_block(variant, span, benchmarks)
            rows.append(
                {
                    "window": width,
                    "start": dates[span[0]].isoformat(),
                    "end": dates[end].isoformat(),
                    **block,
                }
            )
    return rows


def by_regime(
    variant: Variant, regimes: Sequence[str], benchmarks
) -> dict[str, dict[str, Any]]:
    """Each day's return under the regime of the session before it (what was
    known at the open); each trade under its list date's regime."""

    out = {}
    for regime in REGIMES:
        rows = [i for i, value in enumerate(regimes) if value == regime]
        if not rows:
            continue
        out[regime] = evaluate_block(variant, rows, benchmarks)
    return out


def summarize_rolling(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    out = {}
    for width in WINDOWS:
        chosen = [row for row in rows if row["window"] == width]
        if not chosen:
            out[str(width)] = {"windows": 0}
            continue
        entry: dict[str, Any] = {"windows": len(chosen)}
        for name in ("pool", "taiex"):
            values = [
                row[f"vs_{name}"]["excess"]
                for row in chosen
                if f"vs_{name}" in row and row[f"vs_{name}"].get("days")
            ]
            if values:
                entry[f"vs_{name}"] = {
                    "positive_share": sum(1 for v in values if v > 0) / len(values),
                    "median": statistics.median(values),
                    "min": min(values),
                    "max": max(values),
                }
        for name in ("win_rate", "expectancy", "tail_p05"):
            values = [row[name] for row in chosen if row.get(name) is not None]
            if values:
                entry[name] = {"median": statistics.median(values), "min": min(values)}
        entry["latest"] = chosen[-1]
        out[str(width)] = entry
    return out


def regimes_by_day(panel: lib.Panel) -> dict[date, str]:
    """Each TAIEX session's regime (``regime_of`` on the closes up to it)."""

    days = [day for day in panel.sessions if day in panel.index_close]
    closes = [panel.index_close[day] for day in days]
    return {
        day: regime_of(closes[max(0, at - 59) : at + 1]) for at, day in enumerate(days)
    }


def variant_span(
    list_positions: Sequence[int], end: int, hold: int
) -> tuple[list[int], int, int] | None:
    """The list dates whose K-th session is on or before ``end`` (the
    segment's last session), and the curve's first and last session: the
    day after the first list date to the last list date's K-th session.
    """

    kept = [at for at in list_positions if at + hold <= end]
    if not kept:
        return None
    return kept, kept[0] + 1, kept[-1] + hold


def baseline(
    market,
    days: Sequence[Day],
    statuses: Mapping[int, str],
    end: int,
    regimes_at: Mapping[date, str],
    progress: Callable[[str], None] = lambda text: None,
    holds: Mapping[str, Sequence[int]] = HOLDS,
) -> dict[str, Any]:
    """Trade one segment's rebuilt pools: the top ``TOP`` and the whole
    selected pool, each held K sessions, against the pool and TAIEX.

    ``end`` is the segment's last session (index of ``market.panel.sessions``):
    no trade is sold after it, so a segment's curve never reads the next one.
    ``holds`` is the K of each pool (#1697's grid passes its own); each
    variant keeps its positions in ``_positions``, never written.
    """

    portfolio = lib._load("portfolio_research")
    panel = market.panel
    position = {day: k for k, day in enumerate(panel.sessions)}
    ended = last_bars(panel, statuses)
    quote = exit_quote(market, ended)
    by_position = {position[item.day]: item for item in days}
    out: dict[str, Any] = {"variants": {}}
    for pool in holds:
        for hold in holds[pool]:
            span = variant_span(sorted(by_position), end, hold)
            if span is None:
                continue
            kept, first, last = span
            counts: Counter = Counter()
            picks = tradable_picks(
                {
                    at + 1: selected_ids(getattr(by_position[at], _attr(pool)))
                    for at in kept
                },
                ended,
                counts,
            )
            dates = panel.sessions[first : last + 1]
            taiex: list[float | None] = []
            for s in range(first, last + 1):
                now = panel.index_close.get(panel.sessions[s])
                before = panel.index_close.get(panel.sessions[s - 1])
                taiex.append(
                    now / before - 1.0 if now and before and before > 0 else None
                )
            # A day's return under the regime of the session before it (known at the open).
            regimes = [
                regimes_at.get(panel.sessions[s - 1], "unknown")
                for s in range(first, last + 1)
            ]
            simulated = {}
            positions = {}
            for key, top in (("top5", TOP), ("pool", None)):
                started = time.monotonic()
                simulation = portfolio.simulate(picks, quote, first, last, hold, top)
                positions[key] = simulation.positions
                simulated[key] = Variant(
                    pool,
                    hold,
                    key,
                    portfolio.daily_returns(simulation.equity),
                    [(p.bought - first, trade_return(p)) for p in simulation.positions],
                    {**dict(simulation.counts), **dict(counts)},
                )
                progress(f"{pool} K={hold} {key}: {time.monotonic() - started:.1f}s")
            for key, variant in simulated.items():
                marks = benchmarks_of(variant, simulated["pool"].returns, taiex)
                windows = rolling(variant, dates, marks)
                out["variants"][f"{pool}:K{hold}:{key}"] = {
                    "pool": pool,
                    "hold": hold,
                    "key": key,
                    "source_kind": HISTORICAL_SIM,
                    "first_list_date": panel.sessions[kept[0]].isoformat(),
                    "last_list_date": panel.sessions[kept[-1]].isoformat(),
                    "list_dates": len(kept),
                    "first_session": dates[0].isoformat(),
                    "last_session": dates[-1].isoformat(),
                    "regime_days": dict(Counter(regimes)),
                    "all": evaluate_block(variant, list(range(len(dates))), marks),
                    "regimes": by_regime(variant, regimes, marks),
                    "rolling": summarize_rolling(windows),
                    "counts": variant.counts,
                    "_windows": windows,
                    "_returns": variant.returns,
                    "_dates": dates,
                    "_taiex": taiex,
                    "_regimes": regimes,
                    "_positions": positions[key],
                }
    return out


def _attr(pool: str) -> str:
    return "short" if pool == "short_pool" else "candidate"


def orm_session(db: Path):
    """A read-only SQLAlchemy session for the product's source queries."""

    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    engine = create_engine(
        f"sqlite:///{db.resolve().as_uri()}?mode=ro&uri=true",
        connect_args={"uri": True},
    )

    @event.listens_for(engine, "connect")
    def _query_only(connection, _record):  # pragma: no cover - sqlite hook
        connection.execute("PRAGMA query_only=1")

    return Session(engine), engine


def segment_end(sessions: Sequence[date], segment: Segment) -> int:
    """Index of the segment's last session in ``sessions`` (-1: none)."""

    if segment.last is None:
        return len(sessions) - 1
    return bisect.bisect_right(list(sessions), segment.last) - 1


@dataclass
class Rebuilt:
    """The loaded market and every list date's rebuilt pools."""

    market: Any
    statuses: dict[int, str]
    live: dict[tuple[str, str], dict[str, Any]]
    days: list[Day]
    ends: dict[str, int]
    timings: dict[str, float]


def rebuild_range(
    db: Path,
    out: Path,
    first_t: date = FIRST_T,
    last_t: date | None = None,
    progress: Callable[[str], None] = lambda text: None,
    include_validation: bool = False,
) -> Rebuilt:
    """Load the market and rebuild both pools on every list date of the
    range (the validation segment's only with ``include_validation``); a
    list date is kept when its buy session is still in its segment.  The
    baseline and #1697's hold grid share it."""

    portfolio = lib._load("portfolio_research")
    timings: dict[str, float] = {}
    tick = time.monotonic()
    market = portfolio.load_market(
        db,
        first_t - timedelta(days=LOAD_DAYS),
        out / "raw",
        capital_reduction=True,
    )
    timings["load_market"] = time.monotonic() - tick
    panel = market.panel
    con = lib.connect_read_only(db)
    try:
        statuses = dict(con.execute("select id, status from instruments"))
        live = live_push_days(con)
    finally:
        con.close()
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    position = {day: k for k, day in enumerate(panel.sessions)}
    ends = {segment.key: segment_end(panel.sessions, segment) for segment in SEGMENTS}
    from app import candidate_pool as cp

    history = cp.DEFAULT_CONFIG.history_sessions
    chosen = []
    for at, day in enumerate(taiex_days):
        segment = segment_of(day)
        if (
            day >= first_t
            and (last_t is None or day <= last_t)
            and at + 1 >= history
            and (include_validation or segment.key != VALIDATION)
            # bought the next session, still in the segment
            and position[day] + 1 <= ends[segment.key]
        ):
            chosen.append(at)
    if not chosen:
        raise SystemExit("no list date in the range")
    session, engine = orm_session(db)
    tick = time.monotonic()
    days: list[Day] = []
    try:
        for number, at in enumerate(chosen):
            days.append(slim(rebuild_day(panel, taiex_days, at, session)))
            if number % 100 == 0:
                progress(f"rebuilt {taiex_days[at]} ({number + 1}/{len(chosen)})")
    finally:
        session.close()
        engine.dispose()
    timings["rebuild"] = time.monotonic() - tick
    return Rebuilt(market, statuses, live, days, ends, timings)


def run(
    db: Path,
    out: Path,
    first_t: date = FIRST_T,
    last_t: date | None = None,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
    include_validation: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    portfolio = lib._load("portfolio_research")
    out.mkdir(parents=True, exist_ok=True)
    rebuilt = rebuild_range(db, out, first_t, last_t, progress, include_validation)
    market, statuses, live = rebuilt.market, rebuilt.statuses, rebuilt.live
    days, ends, timings = rebuilt.days, rebuilt.ends, dict(rebuilt.timings)
    panel = market.panel
    tick = time.monotonic()
    regimes_at = regimes_by_day(panel)
    segments: dict[str, Any] = {}
    for segment in SEGMENTS:
        mine = [item for item in days if segment_of(item.day).key == segment.key]
        if not mine:
            continue
        part = baseline(market, mine, statuses, ends[segment.key], regimes_at, progress)
        segments[segment.key] = {
            "name": segment.name,
            "first": segment.first.isoformat() if segment.first else None,
            "last": segment.last.isoformat() if segment.last else None,
            "first_list_date": mine[0].day.isoformat(),
            "last_list_date": mine[-1].day.isoformat(),
            "list_dates": len(mine),
            "regime_days": dict(Counter(item.regime for item in mine)),
            "pool_sizes": {
                pool: _size_summary([len(getattr(item, _attr(pool))) for item in mine])
                for pool in HOLDS
            },
            **part,
        }
    timings["simulate"] = time.monotonic() - tick
    list_dates = [item.day.isoformat() for item in days]
    rebuilt = {item.day.isoformat(): {"short_pool", "candidate_pool"} for item in days}
    sources = source_rows(list_dates, live, rebuilt)
    pool_rows = []
    for item in days:
        for pool, picks in (
            ("short_pool", item.short),
            ("candidate_pool", item.candidate),
        ):
            for pick in picks:
                exchange, symbol, _ = panel.symbols.get(
                    pick.instrument_id, ("", "", "")
                )
                pool_rows.append(
                    {
                        "segment": segment_of(item.day).key,
                        "list_date": item.day.isoformat(),
                        "pool": pool,
                        "source_kind": HISTORICAL_SIM,
                        "rank": pick.rank,
                        "exchange": exchange,
                        "symbol": symbol,
                        "sources": "+".join(pick.sources),
                        "regime": item.regime,
                    }
                )
    for key, part in segments.items():
        part["source_mix"] = {
            pool: dict(
                Counter(
                    row["sources"]
                    for row in pool_rows
                    if row["pool"] == pool and row["segment"] == key
                ).most_common(12)
            )
            for pool in HOLDS
        }
    result = {
        "version": VERSION,
        "design": DESIGN,
        "command": command,
        "copy": portfolio.copy_facts(db),
        "source_kind": HISTORICAL_SIM,
        "source_kinds": SOURCE_KINDS,
        "include_validation": include_validation,
        "skipped_segments": []
        if include_validation
        else [segment.key for segment in SEGMENTS if segment.key == VALIDATION],
        "first_list_date": list_dates[0],
        "last_list_date": list_dates[-1],
        "list_dates": len(list_dates),
        "rule": {
            "top": TOP,
            "holds": HOLDS,
            "main_hold": MAIN_HOLD,
            "windows": WINDOWS,
            "step": STEP,
            "tail": TAIL,
            "slippage_bps": portfolio.SLIPPAGE * 10_000,
            "fee": portfolio.FEE,
            "tax": portfolio.TAX,
            "kept": {"short_pool": SHORT_KEPT, "candidate_pool": CANDIDATE_KEPT},
            "not_rebuilt": NOT_REBUILT,
            "regimes": REGIMES,
            "theme_table_date": THEME_TABLE_DATE.isoformat(),
            "segments": {
                segment.key: [
                    segment.first.isoformat() if segment.first else None,
                    segment.last.isoformat() if segment.last else None,
                ]
                for segment in SEGMENTS
            },
        },
        "live_push": {
            kind: sum(
                1 for row in sources if row["list_kind"] == kind and row[LIVE_PUSH]
            )
            for kind in LIST_KINDS
        },
        "segments": segments,
    }
    timings = {key: round(value, 1) for key, value in timings.items()}
    result["timings"] = timings
    result["elapsed_seconds"] = round(time.monotonic() - started, 1)
    result["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    write_outputs(out, result, pool_rows, sources)
    return result


def _size_summary(values: Sequence[int]) -> dict[str, Any]:
    if not values:
        return {"days": 0}
    return {
        "days": len(values),
        "mean": statistics.fmean(values),
        "min": min(values),
        "max": max(values),
        "zero_days": sum(1 for value in values if value == 0),
    }


# --- the report ---------------------------------------------------------------

POOL_NAMES = {
    "short_pool": "短線池（short_pool_v1 規則）",
    "candidate_pool": "候選池（candidate_pool_v2 規則）",
}
KEY_NAMES = {"top5": f"前 {TOP} 名", "pool": "同池全部"}


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def _excess(block: Mapping[str, Any], name: str) -> str:
    cell = block.get(f"vs_{name}")
    if not cell or not cell.get("days"):
        return "—"
    return f"{_pct(cell['excess'])}（t {_num(cell['t'])}）"


def _block_row(label: str, block: Mapping[str, Any]) -> str:
    return (
        f"| {label} | {block['days']} | {_pct(block.get('return'))} | "
        f"{_excess(block, 'pool')} | {_excess(block, 'taiex')} | "
        f"{block.get('trades', 0)} | {_pct(block.get('win_rate'), 1)} | "
        f"{_pct(block.get('expectancy'))} | {_pct(block.get('tail_p05'))} | "
        f"{_pct(block.get('max_drawdown'))} |"
    )


HEADER = (
    "| 區段 | 日數 | 報酬 | 對同池超額 | 對加權指數超額 | 筆數 | 勝率 | 淨期望 | 尾損 p05 | 最大回撤 |\n"
    "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
)


def _rolling_rows(variant: Mapping[str, Any]) -> list[str]:
    lines = [
        "| 滾動窗 | 窗數 | 對同池超額 > 0 的比例（中位數、最小） | 對加權指數超額 > 0 的比例（中位數、最小） | 勝率中位數 | 淨期望中位數 | 尾損 p05 中位數 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for width, entry in variant["rolling"].items():
        if not entry.get("windows"):
            lines.append(f"| {width} | 0 | — | — | — | — | — |")
            continue

        def share(name: str) -> str:
            cell = entry.get(f"vs_{name}")
            if not cell:
                return "—"
            return f"{_pct(cell['positive_share'], 0)}（{_pct(cell['median'])}、{_pct(cell['min'])}）"

        lines.append(
            f"| {width} | {entry['windows']} | {share('pool')} | {share('taiex')} | "
            f"{_pct(entry.get('win_rate', {}).get('median'), 1)} | "
            f"{_pct(entry.get('expectancy', {}).get('median'))} | "
            f"{_pct(entry.get('tail_p05', {}).get('median'))} |"
        )
    return lines


def markdown(result: Mapping[str, Any]) -> str:
    rule = result["rule"]
    skipped = result["skipped_segments"]
    lines = [
        f"# 純量化基線（backtest_baseline 第 {result['version']} 版，#{result['design']}）",
        "",
        f"來源標示：**{SOURCE_KINDS[HISTORICAL_SIM]}**（`{HISTORICAL_SIM}`）。用當時可得的資料、照現行池的規則重建，"
        "不呼叫 LLM；不是當時實際推送的名單，也不是 AI 決策。",
        "",
        f"- 副本：最新交易日 {result['copy']['latest']}，alembic `{result['copy']['alembic']}`",
        f"- 名單日 {result['first_list_date']}～{result['last_list_date']}（重建 {result['list_dates']} 天），"
        "照 evidence.md「分段」分開列，每段各自算、滾動窗不跨段；每段的部位到段的最後一天前賣完",
        "- **驗證段沒有跑**（2020-01-02～2024-09-27，留給探索通過的假設只跑一次）"
        if skipped
        else "- **含驗證段（`--include-validation`）**：只供第二批假設的驗證步驟用",
        "- 行情（前一個交易日的加權指數）：多頭 = 收盤 > MA60 且 MA20 > MA60；空頭 = 收盤 < MA60 且 MA20 < MA60；其餘盤整",
        f"- 每天買池的前 {rule['top']} 名（池的名次）與同池全部，T+1 開盤買、第 K 根收盤賣（#682 引擎：K 份子帳戶、"
        f"滑價 {rule['slippage_bps']:.0f} bps、手續費 {rule['fee'] * 100:.4f}%、證交稅 {rule['tax'] * 100:.1f}%、"
        "漲停鎖死不買、跌停鎖死順延；下市、轉板股在最後一根日線之後以最後收盤計價、到期以它賣出）",
        f"- 勝率、淨期望（扣全部成本的每筆報酬平均）、尾損（每筆報酬的 {rule['tail'] * 100:.0f}% 分位）以買進那天歸區段；"
        "重疊的部位用組合的每日報酬算超額與 t，不把每筆當獨立樣本；滾動窗每 20 天一個、互相重疊，"
        "「超額 > 0 的比例」不是獨立樣本",
        f"- 題材表版本日 {rule['theme_table_date']} 前不套同題材上限（初版的成員是回溯的）",
        "- 只列出、不判定：不是新策略假設，不計入 evidence.md 的多重比較累計數，也不得用來挑驗證段要測的假設",
        "",
        "## 沒有重建的來源",
        "",
    ]
    for source, reason in rule["not_rebuilt"].items():
        lines.append(f"- `{source}`：{reason}")
    lines += [
        "",
        f"短線池保留 {', '.join(rule['kept']['short_pool'])}；候選池保留 {', '.join(rule['kept']['candidate_pool'])}。",
        "",
    ]
    for part in result["segments"].values():
        lines += [
            f"## {part['name']}（名單日 {part['first_list_date']}～{part['last_list_date']}，{part['list_dates']} 天）",
            "",
            "名單日的行情天數："
            + "、".join(
                f"{REGIMES[k]} {v}" for k, v in sorted(part["regime_days"].items())
            ),
            "",
        ]
        for pool in HOLDS:
            sizes = part["pool_sizes"][pool]
            lines += [
                f"### {POOL_NAMES[pool]}",
                "",
                f"每天入選 {sizes.get('mean', 0):.1f} 檔（{sizes.get('min')}～{sizes.get('max')}，0 檔 {sizes.get('zero_days')} 天）；"
                f"主看 K={MAIN_HOLD[pool]}。",
                "",
            ]
            for hold in rule["holds"][pool]:
                for key in ("top5", "pool"):
                    variant = part["variants"].get(f"{pool}:K{hold}:{key}")
                    if variant is None:
                        continue
                    lines += [
                        f"#### K={hold}，{KEY_NAMES[key]}",
                        "",
                        f"名單日 {variant['first_list_date']}～{variant['last_list_date']}（{variant['list_dates']} 天），"
                        f"淨值 {variant['first_session']}～{variant['last_session']}",
                        "",
                        HEADER,
                        _block_row("全段", variant["all"]),
                    ]
                    for regime, block in variant["regimes"].items():
                        lines.append(_block_row(REGIMES[regime], block))
                    lines.append("")
                    lines += _rolling_rows(variant)
                    lines.append("")
    live = result["live_push"]
    lines += [
        "## 三種來源",
        "",
        f"- {SOURCE_KINDS[HISTORICAL_SIM]}：上表全部。",
        f"- {SOURCE_KINDS[LIVE_PUSH]}：同一份 DB 存的 AI 名單，只算 champion 排程那次在 08:45 推送前完成、有輸入快照的 done："
        f"短線 {live['short']} 天、持有 {live['hold']} 天；逐日在 `sources.csv`，其他日子是空的，不拿歷史模擬或補跑頂替。",
        f"- {SOURCE_KINDS[MODEL_RERUN]}：本工具不產生。",
        "",
        f"耗時 {result['elapsed_seconds']} 秒（{result['timings']}），峰值記憶體 {result['peak_memory_gb']} GB。",
    ]
    return "\n".join(lines) + "\n"


ROLLING_FIELDS = [
    "segment",
    "pool",
    "hold",
    "variant",
    "source_kind",
    "window",
    "start",
    "end",
    "days",
    "return",
    "excess_vs_pool",
    "t_vs_pool",
    "excess_vs_taiex",
    "t_vs_taiex",
    "trades",
    "win_rate",
    "expectancy",
    "tail_p05",
    "tail_mean",
    "max_drawdown",
]


def write_outputs(
    out: Path,
    result: dict[str, Any],
    pool_rows: Sequence[Mapping[str, Any]],
    sources: Sequence[Mapping[str, Any]],
) -> None:
    private = {}
    for segment, part in result["segments"].items():
        for name, variant in part["variants"].items():
            private[(segment, name)] = {
                key: variant.pop(key)
                for key in (
                    "_windows",
                    "_returns",
                    "_dates",
                    "_taiex",
                    "_regimes",
                    "_positions",
                )
            }
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    with (out / "rolling.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=ROLLING_FIELDS)
        writer.writeheader()
        for (segment, name), data in private.items():
            variant = result["segments"][segment]["variants"][name]
            for row in data["_windows"]:
                writer.writerow(
                    {
                        "segment": segment,
                        "pool": variant["pool"],
                        "hold": variant["hold"],
                        "variant": variant["key"],
                        "source_kind": HISTORICAL_SIM,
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
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["segment", "variant", "date", "regime", "source_kind", "return", "taiex"]
        )
        for (segment, name), data in private.items():
            for at, day in enumerate(data["_dates"]):
                taiex = data["_taiex"][at]
                writer.writerow(
                    [
                        segment,
                        name,
                        day.isoformat(),
                        data["_regimes"][at],
                        HISTORICAL_SIM,
                        f"{data['_returns'][at]:.8f}",
                        "" if taiex is None else f"{taiex:.8f}",
                    ]
                )
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "segment",
                "list_date",
                "pool",
                "source_kind",
                "rank",
                "exchange",
                "symbol",
                "sources",
                "regime",
            ],
        )
        writer.writeheader()
        writer.writerows(pool_rows)
    with (out / "sources.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "list_date",
                "list_kind",
                HISTORICAL_SIM,
                LIVE_PUSH,
                "live_push_status",
                MODEL_RERUN,
            ],
        )
        writer.writeheader()
        writer.writerows(sources)


# --- the command line -------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="backtest_baseline.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="a copy_db.py copy or the research DB"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=MIN_FREE_GB,
        help="refuse under this MemAvailable (GiB; default docs/ops/platform/macos.md)",
    )
    parser.add_argument(
        "--inventory",
        default=None,
        metavar="LABEL",
        help="write the data inventory of --db (labelled, e.g. production／research)",
    )
    parser.add_argument(
        "--notify-logs",
        default=None,
        help="with --inventory: the logs directory holding notify-YYYYMMDD.log",
    )
    parser.add_argument(
        "--first",
        type=date.fromisoformat,
        default=None,
        help=f"first list date (default {FIRST_T}; earlier misses TPEx chips)",
    )
    parser.add_argument(
        "--last",
        type=date.fromisoformat,
        default=None,
        help="last list date (default: the session before the copy's last)",
    )
    parser.add_argument(
        "--include-validation",
        action="store_true",
        help="also run evidence.md's validation segment (only the second batch's "
        "validation step; the output says so)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    args = parser.parse_args(argv)
    db = Path(args.db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    out = Path(args.out)
    if args.inventory is not None:
        started = time.monotonic()
        result = inventory(
            db,
            args.inventory,
            Path(args.notify_logs) if args.notify_logs else None,
        )
        result["command"] = "python tools/research/backtest_baseline.py " + " ".join(
            argv
        )
        result["elapsed_seconds"] = round(time.monotonic() - started, 1)
        write_inventory(out, result)
        print(
            json.dumps(
                {
                    "out": str(out.resolve()),
                    "elapsed_seconds": result["elapsed_seconds"],
                }
            )
        )
        return 0
    if args.notify_logs:
        parser.error("--notify-logs needs --inventory")
    result = run(
        db,
        out,
        first_t=args.first or FIRST_T,
        last_t=args.last,
        command="python tools/research/backtest_baseline.py " + " ".join(argv),
        progress=lambda text: print(text, file=sys.stderr, flush=True),
        include_validation=args.include_validation,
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


if __name__ == "__main__":
    raise SystemExit(main())
