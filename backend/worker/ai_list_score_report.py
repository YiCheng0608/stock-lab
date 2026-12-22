"""The monthly report of the AI list scores (Issues #1147, #1233).

``worker.cli ai-list-score-report --month YYYY-MM [--out PATH]``: markdown,
read only.  Two segments by ``list_kind``, short first, then hold; each has
one section per prompt version and role.

* **Short** (``ai_short_score_v1``, ``app.ai_short_score``): the reading
  days, the list against the market population, the 5,000-lot universe and
  the short pool (T+1, T+3, T+5), the AI levels over 5 sessions (fill rate,
  first trigger, ``time_exit``), the method groups, and after 20 short
  reading days the days with a theme over 2 picks.
* **Hold** (``ai_list_score_v1``, ``app.ai_list_score``): the reading days,
  the list against the population, AI levels against the rule levels, AI
  picks against the rule list, the not-applicable and failed-levels counts,
  and the method groups.
* **Overlap**: the picks on both lists (same day, role and symbol; a challenger
  with the one of the same version ending only), their
  count and each side's means.

Each part is cumulative through the month's last day and the month alone.  A
group with fewer than ``MIN_GROUP_COMPARABLE`` comparable results is 樣本不足.
The coordinator reads it in the monthly review
(``tools/research/monthly_review.py``); this module posts nothing.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import ai_list_score as score
from app import ai_short_score as short
from app.ai_list import HOLD
from app.models import AiListReading, AiListScore
from app.premarket_ai import CHAMPION, DONE
from worker import pipeline
from worker.ai_list_reading import CHALLENGER, SHORT
from worker.premarket_score_report import month_bounds, month_problem  # noqa: F401

GROUP_LABELS = {
    "setup": "型態 `setup`",
    "basis_primary": "主要依據 `basis_primary`",
    "basis": "依據含 `basis`（可重複計）",
    "confidence": "把握 `confidence`",
    "setup_confidence": "型態×把握",
    "state": "狀態（價位核對不過／D 沒有開盤價／今日不適用／可進場）",
}


def _mean(values: Iterable[float | None]) -> float | None:
    numbers = [value for value in values if value is not None]
    return statistics.fmean(numbers) if numbers else None


def _pct(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value * 100:.{digits}f}%"


def _count(value: int | None) -> str:
    return "—" if value is None else str(value)


# The score version of each list kind's rows.
SCORE_VERSIONS = {SHORT: short.SCORE_VERSION, HOLD: score.SCORE_VERSION}
KIND_TITLES = {SHORT: "短線", HOLD: "持有"}


def collect(db: Session, end: date) -> dict[str, dict[tuple[str, str], dict[str, Any]]]:
    """Per list kind, then (prompt_version, role): the day statuses and the
    score rows (of the kind's score version) through ``end``."""

    out: dict[str, dict[tuple[str, str], dict[str, Any]]] = {
        kind: defaultdict(lambda: {"days": {}, "scores": []}) for kind in SCORE_VERSIONS
    }
    kinds: dict[tuple[str, str], str] = {}
    for session_date, kind, version, role, status in db.execute(
        select(
            AiListReading.session_date,
            AiListReading.list_kind,
            AiListReading.prompt_version,
            AiListReading.role,
            AiListReading.status,
        )
        .where(AiListReading.session_date <= end)
        .order_by(AiListReading.session_date, AiListReading.sequence)
    ):
        if kind not in out:
            continue
        kinds[(version, role)] = kind
        days = out[kind][(version, role)]["days"]
        if days.get(session_date) != DONE:
            days[session_date] = status
    for row in db.scalars(
        select(AiListScore).where(
            AiListScore.session_date <= end,
            AiListScore.score_version.in_(tuple(SCORE_VERSIONS.values())),
        )
    ):
        kind = kinds.get((row.prompt_version, row.role))
        if kind is not None and SCORE_VERSIONS[kind] == row.score_version:
            out[kind][(row.prompt_version, row.role)]["scores"].append(row)
    return {kind: dict(part) for kind, part in out.items()}


def theme_checks(db: Session, end: date) -> dict[date, list[dict[str, Any]]]:
    """``checks_json.theme_over_limit`` of each done champion short reading day
    through ``end`` (#1231; a day missing it is an empty list)."""

    out: dict[date, list[dict[str, Any]]] = {}
    for session_date, checks in db.execute(
        select(AiListReading.session_date, AiListReading.checks_json)
        .where(
            AiListReading.session_date <= end,
            AiListReading.list_kind == SHORT,
            AiListReading.role == CHAMPION,
            AiListReading.status == DONE,
        )
        .order_by(AiListReading.session_date, AiListReading.sequence)
    ):
        out[session_date] = list((checks or {}).get("theme_over_limit") or [])
    return out


def result_date(row: AiListScore) -> date:
    """The day a row's result came out: its horizon's last session.

    A stock row's ``open_hold.exit_date``, a market row's ``close_date``, an
    overall row's ``end_date``; the reading's day when the row has none (a
    confirmed closure is scored on that day).  The report counts a result in
    this day's month, as the pre-market misses do (docs/spec/premarket_ai.md
    判錯清單): a T+20 comes out about a month after its reading.
    """

    outcome = row.outcome_json or {}
    if row.scope == score.STOCK:
        text = (outcome.get("open_hold") or {}).get("exit_date")
    elif row.scope == score.MARKET:
        text = outcome.get("close_date")
    else:
        text = outcome.get("end_date")
    return date.fromisoformat(text) if text else row.session_date


def overall_part(rows: list[AiListScore], horizon: str) -> dict[str, Any]:
    items = [
        row.outcome_json
        for row in rows
        if row.scope == score.OVERALL
        and row.horizon == horizon
        and "ai_list" in row.outcome_json
    ]
    rule_days = [item for item in items if item["rule_list"]["status"] != score.NO_LIST]

    def values(key: str) -> list[float]:
        return [item[key]["value"] for item in items if item[key]["value"] is not None]

    levels, picks = values("ai_vs_rule_levels"), values("ai_vs_rule_picks")
    counts: Counter[str] = Counter()
    for item in items:
        counts.update(item["counts"])
    return {
        "days": len(items),
        "ai_excess": _mean(item["ai_list"]["open_hold"]["excess"] for item in items),
        "rule_days": len(rule_days),
        "rule_excess": _mean(
            item["rule_list"]["open_hold"]["excess"] for item in rule_days
        ),
        "levels_value": _mean(levels),
        "levels_days": len(levels),
        "levels_pairs": sum(item["ai_vs_rule_levels"]["pairs"] for item in items),
        "picks_value": _mean(picks),
        "picks_days": len(picks),
        "counts": counts,
    }


def pick_rows(rows: list[AiListScore]) -> list[dict[str, dict[str, Any] | None]]:
    """``{horizon: outcome}`` per pick (``pick_id``), in date and rank order."""

    picks: dict[int, dict[str, Any]] = {}
    order: dict[int, tuple] = {}
    for row in rows:
        if row.scope != score.STOCK or row.pick_id is None:
            continue
        picks.setdefault(row.pick_id, {})[row.horizon] = row.outcome_json
        order[row.pick_id] = (row.session_date, row.outcome_json.get("rank") or 0)
    return [picks[key] for key in sorted(picks, key=lambda key: order[key])]


def group_table(groups: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| 組 | 筆數 | 樣本 | 有價位 | 成交 | 成交率 | 可比 | 勝率 | 平均 | 中位數 "
        "| 先碰目標一 | 先碰停損 | 都沒碰 | open_hold T+5 超額（可比） "
        "| open_hold T+20 超額（可比） | 不能比 |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: "
        "| ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, part in groups.items():
        triggers = part["first_trigger"]
        sample = "樣本不足" if part["status"] == score.INSUFFICIENT_SAMPLE else "足"
        reasons = "、".join(f"`{k}` {v}" for k, v in part["incomparable"].items())
        lines.append(
            f"| `{key}` | {part['n']} | {sample} | {part['levels_n']} | {part['filled']} | "
            f"{_pct(part['fill_rate'], 1)} | {part['comparable']} | "
            f"{_pct(part['win_rate'], 1)} | {_pct(part['mean'])} | {_pct(part['median'])} | "
            f"{_count(triggers[score.TARGET_HIT])} | {_count(triggers[score.STOP_HIT])} | "
            f"{_count(triggers['None'])} | "
            f"{_pct(part['open_hold_t5_excess'])}（{part['open_hold_t5_n']}） | "
            f"{_pct(part['open_hold_t20_excess'])}（{part['open_hold_t20_n']}） | "
            f"{reasons or '—'} |"
        )
    return lines


def market_table(rows: list[AiListScore]) -> list[str]:
    outcomes = [
        {"horizon": row.horizon, **row.outcome_json}
        for row in rows
        if row.scope == score.MARKET
    ]
    lines = [
        "| 大盤主要依據 | 當日天數 | 當日判對率 | T+5 天數 | T+5 判對率 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for key, part in score.market_groups(outcomes).items():
        d0, t5 = part["d0"], part["t5"]
        lines.append(
            f"| `{key}` | {d0['days']} | "
            + ("樣本不足" if d0["hit_rate"] is None else _pct(d0["hit_rate"], 1))
            + f" | {t5['days']} | "
            + ("樣本不足" if t5["hit_rate"] is None else _pct(t5["hit_rate"], 1))
            + " |"
        )
    return lines


def overall_lines(rows: list[AiListScore]) -> list[str]:
    lines = [
        "| 整體 | 天數 | AI 名單 open_hold 超額 | 規則名單超額（有名單天數） "
        "| AI 價位對規則價位（天數，配對檔數） | AI 選股對規則選股（天數） |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    parts = {horizon: overall_part(rows, horizon) for horizon in score.STOCK_HORIZONS}
    for horizon, part in parts.items():
        lines.append(
            f"| {horizon.upper()} | {part['days']} | {_pct(part['ai_excess'])} | "
            f"{_pct(part['rule_excess'])}（{part['rule_days']}） | "
            f"{_pct(part['levels_value'])}（{part['levels_days']}，{part['levels_pairs']}） | "
            f"{_pct(part['picks_value'])}（{part['picks_days']}） |"
        )
    counts = parts[score.LEVELS_HORIZON]["counts"]
    lines += [
        "",
        f"- T+20 已對答案的每檔 {counts.get('picks', 0)} 筆：價位核對不過 "
        f"{counts.get('levels_check_failed', 0)}、今日不適用 {counts.get('not_applicable', 0)}、"
        f"沒有規則價位 {counts.get('no_rule_levels', 0)}、名單日到 D 有除權息 "
        f"{counts.get('corporate_action_on_session', 0)}",
        "",
    ]
    return lines


def block(rows: list[AiListScore], title: str) -> list[str]:
    """The comparisons and the method groups of the results in ``rows``."""

    lines = [f"### {title}", "", *overall_lines(rows)]
    picks = pick_rows(rows)
    lines += ["#### 依判讀方式分組", ""]
    if not picks:
        # The market rows do not need a pick (#1269): list them all the same.
        lines += ["尚無已對答案的每檔列。", ""]
    else:
        lines.append(
            f"每檔 {len(picks)} 筆；`ai_levels` 看 T+20，可比 < "
            f"{score.MIN_GROUP_COMPARABLE} 的組"
            "標樣本不足，只列筆數；open_hold 超額的可比也要滿同一門檻才列。"
        )
        lines.append("")
        for name, groups in score.grouped(picks).items():
            lines += [f"**{GROUP_LABELS[name]}**", "", *group_table(groups), ""]
    lines += ["**大盤**", "", *market_table(rows), ""]
    return lines


def section(
    version: str, role: str, data: dict[str, Any], start: date, end: date
) -> list[str]:
    rows = [row for row in data["scores"] if result_date(row) <= end]
    lines = [
        f"## `{version}`／`{role}`",
        "",
        *_days_lines(data["days"], start),
        "- 結果歸到它那個期間最後一個交易日的月份（T+20 約在判讀日一個月後）；"
        "累積只算月底前已到期的結果。",
        "",
    ]
    lines += block(rows, f"累積（結果在 {end.isoformat()} 以前）")
    lines += block(
        [row for row in rows if result_date(row) >= start],
        f"當月（結果在 {start.isoformat()}～{end.isoformat()}）",
    )
    return lines


def _days_lines(days: dict[date, str], start: date) -> list[str]:
    statuses = Counter(days.values())
    month_statuses = Counter(status for day, status in days.items() if day >= start)
    return [
        f"- 判讀日 {len(days)} 天：`done` {statuses.get(DONE, 0)}、`failed` "
        f"{statuses.get('failed', 0)}、`rejected` {statuses.get('rejected', 0)}"
        + (f"（{min(days).isoformat()}～{max(days).isoformat()}）" if days else ""),
        f"- 當月判讀日：`done` {month_statuses.get(DONE, 0)}、`failed` "
        f"{month_statuses.get('failed', 0)}、`rejected` {month_statuses.get('rejected', 0)}",
    ]


# --- the short segment (ai_short_score_v1) -----------------------------------------

BASELINE_LABELS = {
    "population": "對全市場母體",
    "universe": "對 5,000 張母體",
    "short_pool": "對短線池",
}


def short_overall_lines(rows: list[AiListScore]) -> list[str]:
    head = " | ".join(f"{label}超額（天數）" for label in BASELINE_LABELS.values())
    lines = [
        f"| 整體 | 天數 | AI 名單 open_hold 平均 | {head} |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    counts: Counter[str] = Counter()
    for horizon in short.STOCK_HORIZONS:
        items = [
            row.outcome_json
            for row in rows
            if row.scope == short.OVERALL
            and row.horizon == horizon
            and "ai_list" in row.outcome_json
        ]
        cells = []
        for key in BASELINE_LABELS:
            values = [
                item["excess"][key]["value"]
                for item in items
                if item["excess"][key]["value"] is not None
            ]
            cells.append(f"{_pct(_mean(values))}（{len(values)}）")
        mean = _mean(item["ai_list"]["open_hold"]["mean"] for item in items)
        lines.append(
            f"| T+{short.STOCK_HORIZONS[horizon]} | {len(items)} | {_pct(mean)} | "
            + " | ".join(cells)
            + " |"
        )
        if horizon == short.LEVELS_HORIZON:
            for item in items:
                counts.update(item["counts"])
    lines += [
        "",
        f"- T+5 已對答案的每檔 {counts.get('picks', 0)} 筆：價位核對不過 "
        f"{counts.get('levels_check_failed', 0)}、今日不適用 {counts.get('not_applicable', 0)}、"
        f"名單日到 D 有除權息 {counts.get('corporate_action_on_session', 0)}",
        "",
    ]
    return lines


def short_group_table(groups: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "| 組 | 筆數 | 樣本 | 有價位 | 成交 | 成交率 | 可比 | 勝率 | 平均 | 中位數 "
        "| 先碰目標一 | 先碰停損 | 時間出場 | 時間出場比例 "
        "| open_hold 超額 T+1 全市場／5,000 張（可比） "
        "| T+3 | T+5 | 不能比 |",
        "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: "
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for key, part in groups.items():
        triggers = part["first_trigger"]
        sample = "樣本不足" if part["status"] == short.INSUFFICIENT_SAMPLE else "足"
        reasons = "、".join(f"`{k}` {v}" for k, v in part["incomparable"].items())
        holds = [
            f"{_pct(part[f'open_hold_{h}_excess'])}／"
            f"{_pct(part[f'open_hold_{h}_universe_excess'])}"
            f"（{part[f'open_hold_{h}_n']}）"
            for h in short.STOCK_HORIZONS
        ]
        lines.append(
            f"| `{key}` | {part['n']} | {sample} | {part['levels_n']} | {part['filled']} | "
            f"{_pct(part['fill_rate'], 1)} | {part['comparable']} | "
            f"{_pct(part['win_rate'], 1)} | {_pct(part['mean'])} | {_pct(part['median'])} | "
            f"{_count(triggers[short.TARGET_HIT])} | {_count(triggers[short.STOP_HIT])} | "
            f"{_count(triggers[short.TIME_EXIT])} | {_pct(part['time_exit_rate'], 1)} | "
            + " | ".join(holds)
            + f" | {reasons or '—'} |"
        )
    return lines


def short_block(rows: list[AiListScore], title: str) -> list[str]:
    lines = [f"#### {title}", "", *short_overall_lines(rows)]
    picks = pick_rows(rows)
    if not picks:
        return lines + ["尚無已對答案的每檔列。", ""]
    lines += [
        "##### AI 價位（T+5，最多 5 根）",
        "",
        *short_group_table({"全部": short.group_stats(picks)}),
        "",
        "##### 依判讀方式分組",
        "",
        f"每檔 {len(picks)} 筆；`ai_levels` 看 T+5，可比 < {short.MIN_GROUP_COMPARABLE} 的組"
        "標樣本不足，只列筆數；open_hold 超額的可比也要滿同一門檻才列。",
        "",
    ]
    for name, groups in short.grouped(picks).items():
        lines += [f"**{GROUP_LABELS[name]}**", "", *short_group_table(groups), ""]
    return lines


def short_section(
    version: str, role: str, data: dict[str, Any], start: date, end: date
) -> list[str]:
    rows = [row for row in data["scores"] if result_date(row) <= end]
    lines = [
        f"### `{version}`／`{role}`",
        "",
        *_days_lines(data["days"], start),
        "- 結果歸到它那個期間最後一個交易日的月份；累積只算月底前已到期的結果。",
        "",
    ]
    lines += short_block(rows, f"累積（結果在 {end.isoformat()} 以前）")
    lines += short_block(
        [row for row in rows if result_date(row) >= start],
        f"當月（結果在 {start.isoformat()}～{end.isoformat()}）",
    )
    return lines


def theme_lines(checks: dict[date, list[dict[str, Any]]], start: date) -> list[str]:
    lines = ["### 同題材超過 2 檔的天數", ""]
    found = short.theme_days(checks)
    if found["status"] == short.INSUFFICIENT_SAMPLE:
        return lines + [
            f"短線 `done` 判讀日 {found['days']} 天，未滿 {short.MIN_GROUP_COMPARABLE} 天，"
            "先不列（#1223 Q4 附帶）。",
            "",
        ]
    month = short.theme_days(
        {day: items for day, items in checks.items() if day >= start}, gated=False
    )
    themes = "、".join(f"{name} {days}" for name, days in found["themes"].items())
    lines += [
        f"- 累積：短線 `done` 判讀日 {found['days']} 天，同一題材超過 2 檔的 {found['over']} 天"
        + (f"（題材：{themes}）" if themes else ""),
        f"- 當月：判讀日 {month['days']} 天，超過的 {month['over']} 天",
        "- 只記錄，要不要擋另議。",
        "",
    ]
    return lines


# --- the overlap -------------------------------------------------------------------


def keyed_picks(rows: list[AiListScore]) -> dict[tuple, dict[str, dict[str, Any]]]:
    """``{(session_date, role, symbol): {horizon: outcome}}`` of the stock rows.

    Two challengers share a role (#1741): theirs carries the version's ending, so
    ``ai_short_v3`` meets ``ai_hold_v3`` only."""

    out: dict[tuple, dict[str, dict[str, Any]]] = {}
    for row in rows:
        if row.scope == score.STOCK and row.pick_id is not None:
            role = row.role
            if role == CHALLENGER:
                role = f"{role}:{row.prompt_version.rsplit('_', 1)[-1]}"
            key = (row.session_date, role, row.subject)
            out.setdefault(key, {})[row.horizon] = row.outcome_json
    return out


def overlap_lines(
    data: dict[str, dict[tuple[str, str], dict[str, Any]]], start: date, end: date
) -> list[str]:
    def rows(kind: str) -> list[AiListScore]:
        return [
            row
            for part in data[kind].values()
            for row in part["scores"]
            if result_date(row) <= end
        ]

    short_rows, hold_rows = rows(SHORT), rows(HOLD)
    lines = [
        "## 兩份重疊",
        "",
        "同一天、同一角色、同一檔在兩份名單上（挑戰者只和同版本的比）。open_hold T+5 是同一筆買賣，兩份相同；"
        f"AI 價位各照自己的口徑（短線 T+5、持有 T+20）。可比 < {short.MIN_GROUP_COMPARABLE} "
        "只列筆數。每列依結果出來的月份歸屬：持有的 T+20 比短線的 T+5 晚約三週，"
        "當月那列的持有 AI 價位多半還沒有。",
        "",
        "| 期間 | 重疊 | 短線每檔 | 持有每檔 | 重疊 open_hold T+5（可比） "
        "| 只在短線 open_hold T+5（可比） | 只在持有 open_hold T+5（可比） "
        "| 重疊的短線 AI 價位 T+5（可比） | 重疊的持有 AI 價位 T+20（可比） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]

    def cell(part: dict[str, Any]) -> str:
        value = "樣本不足" if part["mean"] is None else _pct(part["mean"])
        return f"{value}（{part['comparable']}）"

    for label, keep in (
        ("累積", lambda row: True),
        ("當月", lambda row: result_date(row) >= start),
    ):
        found = short.overlap(
            keyed_picks([row for row in short_rows if keep(row)]),
            keyed_picks([row for row in hold_rows if keep(row)]),
        )
        lines.append(
            f"| {label} | {found['n']} | {found['short_n']} | {found['hold_n']} | "
            f"{cell(found['open_hold_t5'])} | {cell(found['short_only_open_hold_t5'])} | "
            f"{cell(found['hold_only_open_hold_t5'])} | {cell(found['short_levels'])} | "
            f"{cell(found['hold_levels'])} |"
        )
    return lines + [""]


def _demote(lines: list[str]) -> list[str]:
    return [("#" + line) if line.startswith("#") else line for line in lines]


def _ordered(part: dict[tuple[str, str], dict[str, Any]]):
    return sorted(part.items(), key=lambda item: (item[0][1] != CHAMPION, item[0]))


def render(db: Session, month: str) -> str:
    start, end = month_bounds(month)
    data = collect(db, end)
    lines = [
        f"# AI 名單對答案月報 {month}（累積到 {end.isoformat()}）",
        "",
        "依份別分兩段：短線（`list_kind=short`）、持有（`list_kind=hold`），最後列兩份重疊。"
        "數字是每天 daily 寫的對答案列；超額與差是每日值的平均，報酬已扣 30 bps 與滑價。"
        "AI 名單不能回測，以上線後的逐日紀錄判定。",
        "",
        "## 短線",
        "",
        f"口徑 `{short.SCORE_VERSION}`（docs/spec/ai_short.md「對答案」，daily 的 "
        "`ai_short_score`）。基準是全市場母體、5,000 張母體（短線池的母體）與短線池全部：只記錄，不提案。",
        "",
    ]
    if not data[SHORT]:
        lines += ["尚無判讀紀錄。", ""]
    for (version, role), part in _ordered(data[SHORT]):
        lines += short_section(version, role, part, start, end)
    if data[SHORT]:
        lines += theme_lines(theme_checks(db, end), start)
    lines += [
        "## 持有",
        "",
        f"口徑 `{score.SCORE_VERSION}`（docs/spec/ai_list.md「對答案」，daily 的 "
        "`ai_list_score`）。規則名單是對答案的基準：只記錄，不提案。",
        "",
    ]
    if not data[HOLD]:
        lines += ["尚無判讀紀錄。", ""]
    for (version, role), part in _ordered(data[HOLD]):
        lines += _demote(section(version, role, part, start, end))
    lines += overlap_lines(data, start, end)
    return "\n".join(lines)


def run(month: str, out: str | None = None) -> str:
    """The month's report; also written to ``out`` when given."""

    with pipeline.SessionLocal() as db:
        text = render(db, month)
    if out:
        Path(out).write_text(text + "\n", encoding="utf-8")
    return text
