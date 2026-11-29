"""Does a feature known at T's close say anything about the next 5／20 sessions?

Read only (``mode=ro`` + ``query_only``); refuses the production database as
``backtest_research.py`` does.  Reads a ``tools/ops/copy_db.py`` copy and writes
``summary.md`` and ``tables.json`` to ``--out``.  No research backtest run is
needed: it reads bars, chips and monthly revenues directly, so the whole range
takes minutes.

Every session T, among the tradable instruments (``evidence_lib.universe``:
stock／ipo, a bar that is not suspended, 20-session mean volume of at least
``--min-lots`` lots, the candidate pool's floor), for each feature in
``FEATURES`` and each horizon:

- **IC**: the rank correlation between the feature and the forward return
  (``evidence_lib.forward_return``), over the instruments that have both;
- **quintiles**: the mean excess return (the forward return less the mean of
  the day's universe) of each fifth of the feature's ranks, and the spread of
  the top fifth over the bottom one; when ties leave the top or the bottom
  fifth empty (a discrete feature), the spread of the high side over the low side of one
  cut between values instead (``day_spread``).

A day counts only with ``--min-names`` instruments.  ``CONDITIONS`` are the
yes／no parts of the live rules (breakout, pullback, the institutional and
margin confirmations; the group confirmation needs the scored boards and is
not here): per day the mean excess return of the instruments that meet one.

The days are then averaged per segment and per quarter.  ``judge`` is the rule
a report may quote and is fixed here (version ``VERSION``; version 2 came after
reading #619's results, which the report says):

- **selected in exploration**: at least ``MIN_DAYS`` days, ``|mean IC|`` at
  least ``MIN_IC``, ``|t|`` at least ``MIN_T`` with the days counted as
  ``days / horizon`` (``evidence_lib.t_stat``), and a spread of the IC's sign;
- **confirmed in validation**: at least ``MIN_DAYS`` days, the mean IC and the
  spread both of the exploration's sign, and ``|t|`` at least ``MIN_T`` there
  too.  The same IC sign with a smaller ``|t|`` or a spread of the other sign
  is "same direction, not significant" (``weak``): worth watching, not a basis.

Anything else is "no evidence", "reversed" (the validation IC has the other
sign) or "cannot tell" (too few days, or a missing spread).  A condition is judged the same way on
its daily mean excess return instead of the IC.  ``len(FEATURES)`` features
times two horizons are compared at once: a few pass by chance, which the
report says.

Every feature uses rows dated T or earlier.  A monthly revenue counts from
its ``announcement_date``, a quarterly statement from its own (the filing
deadline for a backfilled quarter).  Chips of T are taken as known at T's close, the
live rules' assumption (docs/spec/README.md).
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import evidence_lib as lib  # noqa: E402

# Version 1 is #616's (#619 read it).  Version 2 (#643) was put forward after
# reading #619's results: the two-group fallback of ``day_spread`` and the
# rows of ``judge`` for a missing or opposite spread.  Bump it with any change
# to the rule or the grouping, and say why in the report (evidence.md rule 3).
# Version 3 (#1089) changes the inputs of two features only: borrowed_sell_surge
# reads securities_lending_daily and day_trade_ratio is day_trade_daily's shares
# over the bar's volume; chip_snapshots never had either value.
VERSION = 3
VERSION_NOTE = (
    "第 2 版是看完第一輪（#619）結果後提出（#643）：最高或最低一組因同值整段為空時（離散值特徵）"
    "改用高低兩組算五分位差；"
    "判定表補上五分位差缺值與異號。"
    "第 3 版（#1089）只改兩個特徵的輸入：借券賣出速度改讀官方借券賣出表，"
    "當沖比改為官方當沖成交股數 ÷ 日線成交股數（兩者在 chip_snapshots 從來沒有值）"
)
# The version of the pieces other tools borrow: ``INSTITUTIONS``, ``_flow`` (and
# its ``_total``), ``_mean_volume``, ``_quarter_eps``, ``_revenues_known`` and the
# ``revenue_yoy`` feature (round11～20 put it in their ``definitions()``, #1089
# decision 7209651492).  Bump it with any change
# to one of them; that changes those rounds' definitions_sha256 on purpose.  It
# is not the report's ``VERSION``: version 3 changed none of them.
SHARED_VERSION = 2
MIN_DAYS = 60
MIN_IC = 0.02
MIN_T = 2.0
QUINTILES = 5
RAW_DIR_NAME = ".raw-unused"
DEFAULT_START = lib.SEGMENTS[0][2]


# --- features -------------------------------------------------------------


def _total(values) -> float | None:
    """Sum of a window; None when a value is missing (NaN)."""

    total = sum(values)
    return None if total != total else total


def _mean_volume(item: lib.Series, at: int) -> float | None:
    """Mean volume of the 20 bars before T (the live rules' base)."""

    if at < 20:
        return None
    mean = sum(item.volume[at - 20 : at]) / 20.0
    return mean if mean > 0 else None


def _momentum(sessions: int) -> Callable[[lib.Series, int], float | None]:
    def feature(item: lib.Series, at: int) -> float | None:
        if at < sessions:
            return None
        then, now = item.close[at - sessions], item.close[at]
        return now / then - 1.0 if then > 0 and now > 0 else None

    return feature


def _high_gap(sessions: int) -> Callable[[lib.Series, int], float | None]:
    def feature(item: lib.Series, at: int) -> float | None:
        if at + 1 < sessions:
            return None
        top = _peak(item.high[at + 1 - sessions : at + 1])
        now = item.close[at]
        return now / top - 1.0 if top and now > 0 else None

    return feature


def _peak(values) -> float | None:
    top = max(values, default=lib.NAN)
    if top != top or any(value != value for value in values):
        return None
    return top if top > 0 else None


def volume_ratio(item: lib.Series, at: int) -> float | None:
    base = _mean_volume(item, at)
    return item.volume[at] / base if base else None


def _flow(names: tuple[str, ...], sessions: int):
    def feature(item: lib.Series, at: int) -> float | None:
        base = _mean_volume(item, at)
        if base is None or at + 1 < sessions:
            return None
        total = 0.0
        for name in names:
            part = _total(item.chips[name][at + 1 - sessions : at + 1])
            if part is None:
                return None
            total += part
        return total / base

    return feature


INSTITUTIONS = ("foreign_buy", "trust_buy", "dealer_buy")
institutional_flow_5 = _flow(INSTITUTIONS, 5)


def trust_buy_days(item: lib.Series, at: int) -> float | None:
    if at < 4:
        return None
    window = item.chips["trust_buy"][at - 4 : at + 1]
    if any(value != value for value in window):
        return None
    return float(sum(1 for value in window if value > 0))


def _change(name: str, sessions: int):
    def feature(item: lib.Series, at: int) -> float | None:
        if at < sessions:
            return None
        then, now = item.chips[name][at - sessions], item.chips[name][at]
        if then != then or now != now or then <= 0:
            return None
        return (now - then) / then

    return feature


margin_change_5 = _change("margin_balance", 5)


def borrowed_sell_surge(item: lib.Series, at: int) -> float | None:
    """Borrowed shares sold in 5 sessions over the 20-session pace."""

    if at < 19:
        return None
    month = _total(item.chips["sbl_sell_shares"][at - 19 : at + 1])
    week = _total(item.chips["sbl_sell_shares"][at - 4 : at + 1])
    if month is None or week is None or month <= 0:
        return None
    return (week / 5.0) / (month / 20.0)


def day_trade_ratio(item: lib.Series, at: int) -> float | None:
    """Day-trade shares of T over T's volume; missing when either is or volume is 0."""

    shares, volume = item.chips["day_trade_shares"][at], item.volume[at]
    if shares != shares or volume != volume or volume <= 0:
        return None
    return shares / volume


def _revenues_known(
    item: lib.Series, day: date
) -> list[tuple[date, float, float | None]]:
    """(month, revenue, prior year) announced by ``day``, by month, latest last."""

    known = bisect_right(item.revenues, day, key=lambda row: row[0])
    months: dict[date, tuple[float, float | None]] = {}
    for _announced, month, revenue, prior in item.revenues[:known]:
        if revenue is not None:
            months[month] = (revenue, prior)
    return [(month, *months[month]) for month in sorted(months)]


def _latest_revenue(item: lib.Series, at: int):
    day = item.dates[at]
    rows = _revenues_known(item, day)
    if not rows or (day - rows[-1][0]).days > lib.REVENUE_STALE_DAYS:
        return None
    return rows


def _yoy(revenue: float, prior: float | None) -> float | None:
    return revenue / prior - 1.0 if prior and prior > 0 else None


def revenue_yoy(item: lib.Series, at: int) -> float | None:
    rows = _latest_revenue(item, at)
    return _yoy(rows[-1][1], rows[-1][2]) if rows else None


def revenue_yoy_change(item: lib.Series, at: int) -> float | None:
    """The latest month's year-on-year growth less the month before's."""

    rows = _latest_revenue(item, at)
    if not rows or len(rows) < 2:
        return None
    now, before = _yoy(rows[-1][1], rows[-1][2]), _yoy(rows[-2][1], rows[-2][2])
    return None if now is None or before is None else now - before


def revenue_high_12(item: lib.Series, at: int) -> float | None:
    """1 when the latest month is the highest of the last 12 known, else 0."""

    rows = _latest_revenue(item, at)
    if not rows or len(rows) < 12:
        return None
    last = [revenue for _month, revenue, _prior in rows[-12:]]
    return 1.0 if last[-1] >= max(last) else 0.0


def _quarter_eps(item: lib.Series, at: int) -> tuple[float, float | None] | None:
    """(the latest quarter's own EPS, the same quarter's a year before) known at T.

    Statements carry the year's cumulative EPS, so a quarter's own is the
    difference from the quarter before in the same year (the first quarter's
    is the cumulative figure).  None when the latest known quarter is stale or
    the quarter before it is not known.
    """

    day = item.dates[at]
    known = bisect_right(item.quarters, day, key=lambda row: row[0])
    cumulative = {end: eps for _announced, end, eps in item.quarters[:known]}
    if not cumulative:
        return None
    latest = max(cumulative)
    if (day - latest).days > lib.QUARTER_STALE_DAYS:
        return None

    def own(end: date) -> float | None:
        if end not in cumulative:
            return None
        if end.month == 3:
            return cumulative[end]
        before = date(end.year, end.month - 3, 31 if end.month == 6 else 30)
        return cumulative[end] - cumulative[before] if before in cumulative else None

    now = own(latest)
    if now is None:
        return None
    return now, own(date(latest.year - 1, latest.month, latest.day))


def eps_yield(item: lib.Series, at: int) -> float | None:
    """The latest quarter's EPS, annualised, over T's close."""

    eps, close = _quarter_eps(item, at), item.close[at]
    return eps[0] * 4.0 / close if eps and close > 0 else None


def eps_growth_yield(item: lib.Series, at: int) -> float | None:
    """The quarter's EPS less the same quarter's a year before, over T's close.

    Over the price, not over last year's EPS: a ratio of EPS breaks down
    when last year's was near zero or negative.
    """

    eps, close = _quarter_eps(item, at), item.close[at]
    if not eps or eps[1] is None or not close > 0:
        return None
    return (eps[0] - eps[1]) / close


# (key, label, group, function).  Adding one adds a comparison: say so in the report.
FEATURES: tuple[
    tuple[str, str, str, Callable[[lib.Series, int], float | None]], ...
] = (
    ("momentum_20", "20 日報酬", "價量", _momentum(20)),
    ("momentum_60", "60 日報酬", "價量", _momentum(60)),
    ("momentum_120", "120 日報酬", "價量", _momentum(120)),
    ("high_gap_60", "收盤距 60 日最高價", "價量", _high_gap(60)),
    ("high_gap_240", "收盤距 240 日最高價", "價量", _high_gap(240)),
    ("volume_ratio", "量比（當日量 ÷ 前 20 日均量）", "價量", volume_ratio),
    (
        "institutional_flow_5",
        "三大法人 5 日淨買超 ÷ 20 日均量",
        "籌碼",
        institutional_flow_5,
    ),
    (
        "institutional_flow_20",
        "三大法人 20 日淨買超 ÷ 20 日均量",
        "籌碼",
        _flow(INSTITUTIONS, 20),
    ),
    (
        "foreign_flow_5",
        "外資 5 日淨買超 ÷ 20 日均量",
        "籌碼",
        _flow(("foreign_buy",), 5),
    ),
    ("trust_flow_5", "投信 5 日淨買超 ÷ 20 日均量", "籌碼", _flow(("trust_buy",), 5)),
    ("trust_buy_days_5", "投信近 5 日買超天數", "籌碼", trust_buy_days),
    ("margin_change_5", "融資餘額 5 日變化率", "籌碼", margin_change_5),
    ("short_change_5", "融券餘額 5 日變化率", "籌碼", _change("short_balance", 5)),
    ("borrowed_sell_surge", "借券賣出 5 日相對 20 日速度", "籌碼", borrowed_sell_surge),
    ("day_trade_ratio", "當沖比", "籌碼", day_trade_ratio),
    ("revenue_yoy", "最新月營收年增率", "營收", revenue_yoy),
    ("revenue_yoy_change", "月營收年增率較前月變化", "營收", revenue_yoy_change),
    ("revenue_high_12", "月營收創近 12 個月新高", "營收", revenue_high_12),
    ("eps_yield", "最新一季 EPS 年化 ÷ 股價", "財報", eps_yield),
    ("eps_growth_yield", "單季 EPS 年增額 ÷ 股價", "財報", eps_growth_yield),
)


# --- the live rules' yes／no parts -----------------------------------------


def _mean_close(item: lib.Series, at: int, sessions: int) -> float | None:
    if at + 1 < sessions:
        return None
    total = _total(item.close[at + 1 - sessions : at + 1])
    return None if total is None else total / sessions


def breakout_price(item: lib.Series, at: int) -> bool | None:
    if at < 20:
        return None
    top = _peak(item.high[at - 20 : at])
    return None if top is None else item.close[at] > top


def breakout_volume(item: lib.Series, at: int) -> bool | None:
    ratio = volume_ratio(item, at)
    return None if ratio is None else ratio >= 1.20


def pullback_setup(item: lib.Series, at: int) -> bool | None:
    ma20, ma60 = _mean_close(item, at, 20), _mean_close(item, at, 60)
    ratio = volume_ratio(item, at)
    if ma20 is None or ma60 is None or ratio is None:
        return None
    close = item.close[at]
    return bool(
        ma20 > ma60
        and close >= ma60
        and 0.97 <= close / ma20 <= 1.02
        and 0.60 <= ratio <= 1.20
    )


def institutional_ok(item: lib.Series, at: int) -> bool | None:
    flow = institutional_flow_5(item, at)
    return None if flow is None else flow >= -0.003


def margin_ok(item: lib.Series, at: int) -> bool | None:
    change = margin_change_5(item, at)
    return None if change is None else change <= 0.05


def _every(*parts) -> Callable[[lib.Series, int], bool | None]:
    def condition(item: lib.Series, at: int) -> bool | None:
        met = True
        for part in parts:
            value = part(item, at)
            if value is None:
                return None
            met = met and value
        return met

    return condition


breakout_rule = _every(breakout_price, breakout_volume)
CONDITIONS: tuple[tuple[str, str, Callable[[lib.Series, int], bool | None]], ...] = (
    ("breakout_price", "收盤站上前 20 日最高價", breakout_price),
    ("breakout_volume", "量比 ≥ 1.20", breakout_volume),
    ("breakout_rule", "突破（價＋量）", breakout_rule),
    ("pullback_setup", "回踩（趨勢、支撐區、量縮）", pullback_setup),
    ("institutional_ok", "法人 5 日淨買超 ≥ −0.3% 均量", institutional_ok),
    ("margin_ok", "融資 5 日增幅 ≤ 5%", margin_ok),
    (
        "breakout_confirmed",
        "突破＋法人＋融資（不含族群）",
        _every(breakout_rule, institutional_ok, margin_ok),
    ),
    (
        "pullback_confirmed",
        "回踩＋法人＋融資（不含族群）",
        _every(pullback_setup, institutional_ok, margin_ok),
    ),
)


# --- one day ---------------------------------------------------------------


def quintile_means(values: list[float], excess: list[float]) -> list[float | None]:
    """Mean excess return of each fifth of ``values``' ranks (ties share a fifth)."""

    ranks = lib.average_ranks(values)
    buckets: list[list[float]] = [[] for _ in range(QUINTILES)]
    for rank, value in zip(ranks, excess):
        at = min(int((rank - 0.5) / len(values) * QUINTILES), QUINTILES - 1)
        buckets[at].append(value)
    return [statistics.fmean(bucket) if bucket else None for bucket in buckets]


def two_groups(values: list[float], excess: list[float]) -> list[float] | None:
    """Mean excess return of the low and the high side of one cut between values.

    The cut lies between two neighbouring distinct values, so equal values
    stay on one side; of the possible cuts, the one whose sides are nearest
    in size (the lower cut on a tie).  None with fewer than two distinct values.
    """

    counts = Counter(values)
    if len(counts) < 2:
        return None
    best, gap, below = None, None, 0
    for cut in sorted(counts)[:-1]:
        below += counts[cut]
        if gap is None or abs(2 * below - len(values)) < gap:
            best, gap = cut, abs(2 * below - len(values))
    low = [r for value, r in zip(values, excess) if value <= best]
    high = [r for value, r in zip(values, excess) if value > best]
    return [statistics.fmean(low), statistics.fmean(high)]


def day_spread(values: list[float], excess: list[float]) -> dict[str, Any]:
    """The day's quintiles and spread (top group less bottom group).

    With the top and the bottom fifth filled, the spread is the top less the
    bottom (an empty middle fifth does not matter), as in version 1.  When
    ties leave either end empty (a discrete feature such as a 0～5 count or a
    0／1 flag), it is the high side less the low side of ``two_groups``
    instead, and ``groups`` says 2.
    """

    quintiles = quintile_means(values, excess)
    if quintiles[0] is not None and quintiles[-1] is not None:
        return {"q": quintiles, "spread": quintiles[-1] - quintiles[0], "groups": 5}
    sides = two_groups(values, excess)
    spread = None if sides is None else sides[1] - sides[0]
    return {"q": quintiles, "spread": spread, "groups": 2}


def day_values(members: list[tuple[lib.Series, int]]) -> dict[str, list[Any]]:
    """Each feature's and condition's value per member (None when not known)."""

    values = {
        key: [function(item, at) for item, at in members]
        for key, _label, _group, function in FEATURES
    }
    for key, _label, function in CONDITIONS:
        values[key] = [function(item, at) for item, at in members]
    return values


def day_rows(
    members: list[tuple[lib.Series, int]],
    values: dict[str, list[Any]],
    horizon: int,
    min_names: int,
) -> dict[str, Any] | None:
    """The day's IC and quintiles per feature and mean excess per condition."""

    returns = [lib.forward_return(item, at, horizon) for item, at in members]
    known = [value for value in returns if value is not None]
    if len(known) < min_names:
        return None
    base = statistics.fmean(known)
    features: dict[str, Any] = {}
    for key, _label, _group, _function in FEATURES:
        pairs = [
            (value, forward - base)
            for value, forward in zip(values[key], returns)
            if value is not None and forward is not None
        ]
        if len(pairs) < min_names:
            continue
        xs, excess = [pair[0] for pair in pairs], [pair[1] for pair in pairs]
        ic = lib.spearman(xs, excess)
        if ic is None:
            continue
        features[key] = {"ic": ic, "n": len(xs), **day_spread(xs, excess)}
    conditions: dict[str, Any] = {}
    for key, _label, _function in CONDITIONS:
        met = [
            forward - base
            for flag, forward in zip(values[key], returns)
            if flag and forward is not None
        ]
        if met:
            conditions[key] = {
                "n": len(met),
                "mean": statistics.fmean(met),
                "beat": sum(1 for value in met if value > 0),
            }
    return {"names": len(known), "features": features, "conditions": conditions}


# --- averaging and the rule -------------------------------------------------


def _mean(values) -> float | None:
    values = [value for value in values if value is not None]
    return statistics.fmean(values) if values else None


def feature_table(rows: list[dict[str, Any]], horizon: int) -> dict[str, Any]:
    """Averages of one feature's daily rows (``day_rows``: ``ic``, ``n``, ``q``,
    ``spread``, ``groups``); ``two_group_days`` counts the days of two groups."""

    if not rows:
        return {"days": 0}
    ics = [row["ic"] for row in rows]
    quintiles = [_mean(row["q"][k] for row in rows) for k in range(QUINTILES)]
    spreads = [row["spread"] for row in rows if row["spread"] is not None]
    return {
        "days": len(rows),
        "names": statistics.fmean(row["n"] for row in rows),
        "ic": statistics.fmean(ics),
        "ic_positive": sum(1 for value in ics if value > 0) / len(ics),
        "t": lib.t_stat(ics, horizon),
        "t_naive": lib.t_stat(ics),
        "quintiles": quintiles,
        "spread": statistics.fmean(spreads) if spreads else None,
        "two_group_days": sum(1 for row in rows if row["groups"] == 2),
    }


def condition_table(rows: list[dict[str, Any]], horizon: int) -> dict[str, Any]:
    if not rows:
        return {"days": 0}
    means = [row["mean"] for row in rows]
    total = sum(row["n"] for row in rows)
    return {
        "days": len(rows),
        "n": total,
        "mean": statistics.fmean(means),
        "pooled": sum(row["mean"] * row["n"] for row in rows) / total,
        "beat": sum(row["beat"] for row in rows) / total,
        "t": lib.t_stat(means, horizon),
        "t_naive": lib.t_stat(means),
    }


def judge(exploration: dict[str, Any], validation: dict[str, Any], key: str) -> str:
    """``evidence``／``weak``／``not_selected``／``reversed``／``cannot_tell``.

    ``key`` is the averaged value the rule reads: ``ic`` for a feature,
    ``mean`` for a condition.  Each return is one row of evidence.md's table,
    in its order; a condition has no spread, so the spread rows skip it.
    """

    if exploration.get("days", 0) < MIN_DAYS:
        return "cannot_tell"
    value, t = exploration[key], exploration.get("t")
    floor = MIN_IC if key == "ic" else 0.0
    if t is None or abs(t) < MIN_T or abs(value) < floor or value == 0:
        return "not_selected"
    sign = 1 if value > 0 else -1
    if key == "ic":
        spread = exploration.get("spread")
        if spread is None:
            return "cannot_tell"
        if spread * sign <= 0:
            return "not_selected"
    if validation.get("days", 0) < MIN_DAYS:
        return "cannot_tell"
    if validation[key] * sign < 0:
        return "reversed"
    if validation[key] == 0:
        return "not_selected"
    if key == "ic":
        spread = validation.get("spread")
        if spread is None:
            return "cannot_tell"
        if spread * sign <= 0:
            return "weak"
    confirmed = validation.get("t")
    return "evidence" if confirmed is not None and abs(confirmed) >= MIN_T else "weak"


VERDICTS = {
    "evidence": "有證據",
    "weak": "方向一致但不顯著",
    "not_selected": "沒有證據",
    "reversed": "驗證段反轉",
    "cannot_tell": "無法判定",
}


def build(
    db: Path,
    start: date,
    end: date | None,
    min_lots: float,
    min_names: int,
    raw_dir: Path,
    progress: Callable[[str], None] = lambda _text: None,
) -> dict[str, Any]:
    panel = lib.load_panel(db, start, raw_dir)
    days = [day for day in panel.sessions if end is None or day <= end]
    progress(f"panel: {len(panel.series)} instruments, {len(days)} sessions")
    daily: dict[int, list[tuple[date, dict[str, Any]]]] = {h: [] for h in lib.HORIZONS}
    for count, day in enumerate(days, 1):
        members = lib.universe(panel, day, min_lots)
        values = day_values(members)
        for horizon in lib.HORIZONS:
            row = day_rows(members, values, horizon, min_names)
            if row is not None:
                daily[horizon].append((day, row))
        if count % 50 == 0:
            progress(f"{count}/{len(days)} sessions")
    result: dict[str, Any] = {
        "version": VERSION,
        "range": [
            days[0].isoformat() if days else None,
            days[-1].isoformat() if days else None,
        ],
        "sessions": len(days),
        "min_lots": min_lots,
        "min_names": min_names,
        "rule": {"min_days": MIN_DAYS, "min_ic": MIN_IC, "min_t": MIN_T},
        "comparisons": len(FEATURES) * len(lib.HORIZONS),
        "segments": [
            {"key": key, "label": label, "first": first, "last": last}
            for key, label, first, last in lib.SEGMENTS
        ],
        "horizons": {},
    }
    for horizon in lib.HORIZONS:
        rows = daily[horizon]
        groups = lib.by_segment([day for day, _row in rows])
        tables: dict[str, Any] = {
            "days": {key: len(positions) for key, positions in groups.items()},
            "names": _mean(row["names"] for _day, row in rows),
            "features": {},
            "conditions": {},
        }
        for kind, keys, table, value in (
            ("features", [feature[0] for feature in FEATURES], feature_table, "ic"),
            (
                "conditions",
                [condition[0] for condition in CONDITIONS],
                condition_table,
                "mean",
            ),
        ):
            for key in keys:
                per_group = {
                    group: table(
                        [
                            rows[at][1][kind][key]
                            for at in positions
                            if key in rows[at][1][kind]
                        ],
                        horizon,
                    )
                    for group, positions in groups.items()
                }
                for segment, *_ in lib.SEGMENTS:
                    per_group.setdefault(segment, {"days": 0})
                per_group["verdict"] = judge(
                    per_group["exploration"], per_group["validation"], value
                )
                tables[kind][key] = per_group
        result["horizons"][str(horizon)] = tables
    return result


# --- the report --------------------------------------------------------------


def _feature_line(label: str, table: dict[str, Any]) -> str:
    cells = []
    for segment, *_ in lib.SEGMENTS:
        part = table[segment]
        if not part.get("days"):
            cells += ["0", "—", "—", "—"]
            continue
        cells += [
            str(part["days"]),
            lib.num(part["ic"]),
            lib.num(part["t"], 2),
            lib.pct(part["spread"]) + _two_groups_mark(part),
        ]
    return f"| {label} | {' | '.join(cells)} | {VERDICTS[table['verdict']]} |"


def _two_groups_mark(part: dict[str, Any]) -> str:
    two = part.get("two_group_days", 0)
    if not two:
        return ""
    return "（兩組）" if two == part["days"] else f"（{two} 日兩組）"


def _condition_line(label: str, table: dict[str, Any]) -> str:
    cells = []
    for segment, *_ in lib.SEGMENTS:
        part = table[segment]
        if not part.get("days"):
            cells += ["0", "—", "—", "—"]
            continue
        cells += [
            f"{part['n']:,}",
            lib.pct(part["mean"]),
            lib.pct(part["beat"], 1),
            lib.num(part["t"], 2),
        ]
    return f"| {label} | {' | '.join(cells)} | {VERDICTS[table['verdict']]} |"


def markdown(result: dict[str, Any], command: str) -> str:
    lines = [
        f"# 特徵證據（feature_evidence 第 {result['version']} 版）",
        "",
        f"- 版本：第 {result['version']} 版。{VERSION_NOTE}",
        f"- 範圍：{result['range'][0]}～{result['range'][1]}，{result['sessions']} 個交易日",
        f"- 每日母體：股票與 IPO、當日有成交、20 日均量 ≥ {result['min_lots']:g} 張；"
        f"少於 {result['min_names']} 檔的日子不計",
        "- 報酬：T+1 開盤買（含 5 bps 滑價）、T+N 收盤計價；超額報酬＝減去當日母體平均，與成本無關",
        f"- 判定規則（寫死在程式）：探索段至少 {MIN_DAYS} 日、|IC| ≥ {MIN_IC}、"
        f"|t| ≥ {MIN_T}（天數以「日數 ÷ N」計）且五分位差和 IC 同號才算選出；"
        f"驗證段 IC 與五分位差同號且 |t| ≥ {MIN_T} 才算有證據，IC 同號但 |t| 不到或五分位差異號的記"
        "「方向一致但不顯著」；五分位差缺值記「無法判定」（docs/spec/evidence.md 判定表）",
        f"- 同時比較了 {result['comparisons']} 組（特徵 × 期間）：其中幾組碰巧通過並不意外",
        f"- 重現：`{command}`",
        "",
    ]
    labels = {key: (label, group) for key, label, group, _function in FEATURES}
    for horizon, tables in result["horizons"].items():
        lines += [
            f"## T+{horizon}：特徵",
            "",
            "IC 是每日排序相關的平均；五分位差是特徵最高一組減最低一組的平均超額報酬。"
            "標「兩組」的是同值讓最高或最低一組整段為空的日子，改以一個切點分成高低兩組相減（離散值特徵）。",
            "",
            "| 特徵 | 探索段日數 | IC | t | 五分位差 | 驗證段日數 | IC | t | 五分位差 | 判定 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        for key, table in tables["features"].items():
            label, group = labels[key]
            lines.append(_feature_line(f"{group}｜{label}", table))
        lines += [
            "",
            f"## T+{horizon}：現行規則的各個條件",
            "",
            "符合條件的股票，相對當日母體平均的超額報酬；「贏過平均」是筆數比例。",
            "",
            "| 條件 | 探索段筆數 | 平均超額 | 贏過平均 | t | 驗證段筆數 | 平均超額 | 贏過平均 | t | 判定 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
        names = {key: label for key, label, _function in CONDITIONS}
        for key, table in tables["conditions"].items():
            lines.append(_condition_line(names[key], table))
        lines.append("")
    lines += [
        "## 樣本限制",
        "",
        "- 只有一段歷史；驗證段只有一段，涵蓋的市況有限。",
        "- t 值把重疊的 N 日報酬以「日數 ÷ N」計，是保守的下限，不是精確檢定。",
        "- 超額報酬是對當日母體的等權平均，不含部位大小、漲跌停買不到與成交量限制。",
        "- 當日籌碼視為收盤後已知，與現行規則相同（docs/spec/README.md）。",
        "- 逐季數字在 `tables.json`；單季樣本小，不單獨作結論。",
        "",
    ]
    return "\n".join(lines)


# --coverage-only reads the panel this many calendar years at a time (#1089: one
# read from 2005 needs more than 3 GB); 0 reads it once.
COVERAGE_YEARS = 5
# Bars a segment's read reaches back per instrument before the segment's first
# day: high_gap_240 (the longest window) needs 239; 20 spare for the bars
# ``bar_exclusions.json`` keeps out of the panel.
COVERAGE_LOOKBACK_BARS = 260


def _coverage_segments(
    db: Path, start: date, end: date | None, years: int
) -> list[tuple[date, date | None, date]]:
    """(first day, last day or None for the end, read from) of each read.

    A segment's read starts at the earliest of the ``COVERAGE_LOOKBACK_BARS``-th
    last bars before its first day of the instruments with a bar in it (or at
    the instrument's first bar from ``start``), so every feature of every
    counted day sees the bars a single read from ``start`` gives it.
    """

    if years <= 0:
        return [(start, end, start)]
    types = lib.research_report().BENCHMARK_TYPES
    marks = ",".join("?" * len(types))
    con = lib.connect_read_only(db)
    try:
        last = date.fromisoformat(
            con.execute(
                "select max(mb.trading_date) from market_bars mb "
                "join instruments i on i.id = mb.instrument_id "
                f"where i.instrument_type in ({marks})",
                types,
            ).fetchone()[0]
        )
        if end is not None:
            last = min(last, end)
        out = []
        for year in range(start.year, last.year + 1, years):
            first = max(start, date(year, 1, 1))
            until = min(last, date(year + years - 1, 12, 31))
            if first > until:
                continue
            read_from = first
            if first > start:
                inside = {
                    row[0]
                    for row in con.execute(
                        "select distinct mb.instrument_id from market_bars mb "
                        "join instruments i on i.id = mb.instrument_id "
                        f"where i.instrument_type in ({marks}) "
                        "and mb.trading_date between ? and ?",
                        (*types, first.isoformat(), until.isoformat()),
                    )
                }
                recent: dict[int, list[str]] = {}
                for instrument_id, day in con.execute(
                    "select mb.instrument_id, mb.trading_date from market_bars mb "
                    "join instruments i on i.id = mb.instrument_id "
                    f"where i.instrument_type in ({marks}) "
                    "and mb.trading_date >= ? and mb.trading_date < ? "
                    "order by mb.instrument_id, mb.trading_date",
                    (*types, start.isoformat(), first.isoformat()),
                ):
                    if instrument_id not in inside:
                        continue
                    kept = recent.setdefault(instrument_id, [])
                    kept.append(day)
                    if len(kept) > COVERAGE_LOOKBACK_BARS:
                        del kept[0]
                if recent:
                    read_from = min(
                        read_from,
                        min(date.fromisoformat(k[0]) for k in recent.values()),
                    )
            out.append(
                (first, until if until < last or end is not None else None, read_from)
            )
        return out
    finally:
        con.close()


def coverage(
    db: Path,
    start: date,
    end: date | None,
    raw_dir: Path,
    keys: list[str] | None = None,
    years: int = COVERAGE_YEARS,
) -> dict[str, Any]:
    """Per year, the panel's bars and how many have each feature; no return read.

    For a backfill's acceptance (#1089): every bar of every stock／ipo of the
    panel from ``start`` on, not the liquid universe, and no forward return.
    The panel is read ``years`` calendar years at a time (``_coverage_segments``);
    the counts are those of one read from ``start``.
    """

    chosen = [feature for feature in FEATURES if keys is None or feature[0] in keys]
    bars: Counter[int] = Counter()
    present: dict[str, Counter[int]] = {feature[0]: Counter() for feature in chosen}
    segments = _coverage_segments(db, start, end, years)
    for first, until, read_from in segments:
        panel = lib.load_panel(db, read_from, raw_dir, until)
        for item in panel.series.values():
            for at, day in enumerate(item.dates):
                if day < first or (until is not None and day > until):
                    continue
                bars[day.year] += 1
                for name, *_rest, function in chosen:
                    if function(item, at) is not None:
                        present[name][day.year] += 1
        del panel
    return {
        "version": VERSION,
        "start": start.isoformat(),
        "end": end.isoformat() if end else None,
        "years_per_read": years,
        "segments": [
            {
                "start": first.isoformat(),
                "end": until.isoformat() if until else None,
                "read_from": read_from.isoformat(),
            }
            for first, until, read_from in segments
        ],
        "years": {
            str(year): {
                "bars": bars[year],
                "features": {name: present[name][year] for name in present},
            }
            for year in sorted(bars)
        },
    }


def coverage_markdown(result: dict[str, Any], command: str) -> str:
    names = sorted({n for row in result["years"].values() for n in row["features"]})
    lines = [
        f"# 特徵覆蓋（feature_evidence 第 {result['version']} 版，--coverage-only）",
        "",
        f"- 命令：`{command}`",
        "- 每年 panel 的日線列數（stock／ipo，含下市），與各特徵有值的列數；不算報酬。",
        "- 分段讀："
        + "、".join(
            f"{part['start']}～{part['end'] or '最後'}（從 {part['read_from']} 讀）"
            for part in result.get("segments", [])
        ),
        "",
        "| 年 | 日線 | " + " | ".join(f"`{name}`" for name in names) + " |",
        "| --- | --- | " + " | ".join("---" for _ in names) + " |",
    ]
    for year, row in result["years"].items():
        cells = [f"{row['features'][name]:,}" for name in names]
        lines.append(f"| {year} | {row['bars']:,} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="feature_evidence.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a tools/ops/copy_db.py copy")
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        default=None,
        help=f"預設是探索段的第一天（未指定 --segment 時 {DEFAULT_START}）",
    )
    lib.add_segment_argument(parser)
    parser.add_argument("--end", type=date.fromisoformat, default=None)
    parser.add_argument("--min-lots", type=float, default=lib.DEFAULT_MIN_LOTS)
    parser.add_argument("--min-names", type=int, default=30)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="只寫 coverage.md／coverage.json：每年日線列數與各特徵有值的列數，不算報酬",
    )
    parser.add_argument(
        "--feature",
        action="append",
        choices=[feature[0] for feature in FEATURES],
        help="--coverage-only 只量這個特徵（可重複）；預設全部",
    )
    parser.add_argument(
        "--coverage-years",
        type=int,
        default=None,
        help=f"--coverage-only 每次讀幾個日曆年（預設 {COVERAGE_YEARS}；0 一次讀完）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        lib.use_segments(args.segment)
    except ValueError as exc:
        parser.error(str(exc))
    if args.start is None:
        args.start = lib.SEGMENTS[0][2]
    db = Path(args.db)
    problem = lib.production_problem(db, dict(os.environ))
    if problem or not db.is_file():
        print(json.dumps({"refused": [problem or f"{db} does not exist"]}))
        return 2
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    command = "python tools/research/feature_evidence.py " + " ".join(argv)
    if args.coverage_only:
        years = COVERAGE_YEARS if args.coverage_years is None else args.coverage_years
        counted = coverage(
            db, args.start, args.end, out / RAW_DIR_NAME, args.feature, years
        )
        counted["command"] = command
        (out / "coverage.json").write_text(
            json.dumps(counted, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (out / "coverage.md").write_text(
            coverage_markdown(counted, command), encoding="utf-8"
        )
        print(json.dumps({"out": str(out.resolve()), "years": len(counted["years"])}))
        return 0
    if args.feature:
        parser.error("--feature only goes with --coverage-only")
    if args.coverage_years is not None:
        parser.error("--coverage-years only goes with --coverage-only")
    result = build(
        db,
        args.start,
        args.end,
        args.min_lots,
        args.min_names,
        out / RAW_DIR_NAME,
        lambda text: print(text, file=sys.stderr, flush=True),
    )
    result["command"] = command
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (out / "summary.md").write_text(markdown(result, command), encoding="utf-8")
    print(json.dumps({"out": str(out.resolve()), "sessions": result["sessions"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
