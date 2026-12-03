"""Round 26 of the new-strategy exploration: AJ1 (#1126).

docs/spec/evidence.md 第二十六輪：AJ1 and 第二十六輪實作釋義: the hypothesis
was registered (commit ``999b2d92``, #1124, decision 7231203026) before anyone
ran a tool on the backfilled history.  Nothing here is a command-line option:
a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round25_research``: their ``definitions_sha256``
hash the whole table, so adding it would make the validation refuse the
exploration reports already run.  AJ1 trades on the K daily accounts
(``portfolio_research.simulate``, as X4, U1 and B1); the population, the
loading (``explore_research.load_context``), ``explore_judge``, the gate, the
ledgers and the ledger's write check are imported.  X5's list is
``explore_research._rank`` on ``explore_research`` 第 2 版的
``HYPOTHESES["X5"]`` on the same T, the overlap ``round10_research``'s
``overlap_share``／``overlap_summary``, the members by year
``round23_research.delisted_by_year`` and the statuses
``round15_research.load_statuses``.  New here are only ``foreign_pct``, its
missing reasons and the listed numbers.

Each signal day T (after its close, only T's data and before):

- AJ1: ``foreign_pct`` (T's official foreign holding % of the item's own
  market, ``foreign_holdings_daily``) high first, 20, K = 60.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.410 (77 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of dates, members and missing values and
the time of the features, no return at all.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import statistics
import sys
import time
from array import array
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402

VERSION = 1
DESIGN = "1126"
TOOL = "round26_research"
REGISTRATION_COMMIT = "999b2d92"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1124#issuecomment-7231203026"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第二十六輪 門檻: 1 − Φ(z) = 0.025 ÷ 77, z = 3.4101, 3.410 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.410
ROUND = 26
ROUND_SIZE = 1
# X1～X8, S1～S3, R1～R2, M1～M2, C1～C4, V1～V3, W1～W4, Y1～Y4, Z1～Z4, B1～B3,
# F1～F4, L1～L4, J1～J4, U1～U3, K1～K3, P1～P3, N1～N3, A1～A3, G1～G2, D1～D2,
# AB1～AB2, AD1, AE1, AF1～AF2, AG2, AH1, AJ1
CUMULATIVE = 77
# Every segment reads the copy from its start, as round10_research ..
# round25_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
HIGH = r5.HIGH

# 共同 排序與同分、調倉
ORDER = (
    "by the feature, high first (round5_research.order_key), missing last, "
    "ties by sha256(<T>:<instrument_id>)"
)
SHORT_RULE = "cash, not filled"
SALE = (
    "K daily accounts (portfolio_research.simulate): chosen after T's close, "
    "bought at T+1's open, 1/20 of the account's cash each, held K sessions; "
    "one not bought is skipped, not replaced; the population on the same rule"
)
# 第 8 點: the members later delisted or transferred, listed by year
DELISTED_STATUSES = ("delisted", "transferred")

# AJ1 (第 1～3 點, 實作釋義)
FOREIGN_TABLE = "foreign_holdings_daily"
FOREIGN_FIELD = "foreign_held_pct"
FOREIGN_DATE = "trading_date"
# the source of each market (第 1 點); an item's market is its instrument's
# exchange: a transfer is two instruments, each with its own bars
FOREIGN_SOURCES = {"TWSE": "twse_mi_qfiis", "TPEx": "tpex_insti_qfii"}
MARKET_RULE = (
    "the row of T (trading_date = T) whose source is the one of the market of "
    "the item's bar on T (its instrument's exchange); another market's row is "
    "not read"
)
CARRY = "not carried forward: no row on T is missing, an earlier row is not read"
ZERO_RULE = "0 (no share held) is 0, ranked by value, not missing"
FOREIGN_MISSING = "reasons: no_row (no row of T of the market), null (NULL)"
AJ1_ANCHOR = date(2007, 12, 3)  # the OTC bars are read from here (bar_exclusions)
# 第 8 點, listed only: KY and TDR (91) in the list
KY_RULE = "the instrument's name (instruments.name) ends with KY"
TDR_PREFIX = "91"
X5 = "X5"

# The registration (docs 第二十六輪：AJ1), word for word.  ``start`` as
# ``explore_research``: ("session", anchor, n) is the n-th session counting the
# anchor (or the first session after it) as the first.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AJ1": {
        "engine": PORTFOLIO,
        "direction": "籌碼：外資持股（持有的存量）",
        "label": "`foreign_pct`（T 日官方的外資及陸資持股比率）大者先取 20 檔",
        "rule": "daily",
        "keys": (("foreign_pct", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": 60,
        "start": ("session", AJ1_ANCHOR, 20),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AJ1": "定義照摘要與索引頁，未讀全文；文獻用的是 QFII 制度時期的資料（台灣 2003 年取消 QFII 制度、放寬外資限額），"
    "樣本期沒核對，放寬後效果可能變小；"
    "兩市口徑不同：上市的持有股數含集中市場以外的異動（異動原因 `2`～`5`：股本變動、存託憑證、海外有價證券轉換等），"
    "上櫃是「市場買賣之持有股數」，看名單裡上市、上櫃的檔數；"
    "上市公布時刻未公開，本假設假設 T+1 開盤前已公布；上櫃回補抓的是 22:00 定版；"
    "名單偏大型股：和 X5（成交金額前 50 名，狀態已知）的關係看重疊比例，Huang & Shiu 說控制規模後仍在；"
    "和法人流量的關係：X3、X6、L2 用 `institutional_flow_20`（三大法人 20 日淨買超 ÷ 均量），"
    "K3 用外資＋投信連續 5 個 60 根區塊的淨賣超，都是買賣的流量；AJ1 是累積多年持有的存量水準，"
    "不是近期買賣，不是它們的變形；KY 與 TDR 不排除、只列出",
}
# The degenerate cases as the code judges them (第二十六輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AJ1": "T 日沒有和 T 日日線同一個市場（標的的交易所：上市 `twse_mi_qfiis`、上櫃 `tpex_insti_qfii`）"
    "的 `foreign_holdings_daily` 列，或那一列的 `foreign_held_pct` 是 NULL 時缺值、排最後，原因分兩種記"
    "（沒有列、NULL）；不往前沿用前一天的列；另一個市場的列不讀（轉板前後是兩個標的，各讀各自市場的列）；"
    '`foreign_held_pct` 是 0（持有 0 股）時照值排序，不是缺值；同值照 `sha256("<T>:<instrument_id>")` 排；'
    "有值的不足 20 檔時以缺值的依雜湊補，母體不足 20 檔時餘額留現金",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AJ1_X5": 'AJ1 與 X5（`explore_research` 第 2 版的 `HYPOTHESES["X5"]`，同一個 T 算）每天名單的重疊比例：'
    "|AJ1 的名單 ∩ X5 的前 50 名| ÷ AJ1 當天的名單檔數；AJ1 或 X5 當天沒有名單的日子不計。"
    "外資偏好大型、流動的股票，名單可能偏大型股。只列出、不判定",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個訊號日數一次）與其中 "
    "`foreign_pct` 缺值的檔次，另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "listed": "每天的檔數與平均投入比例：名單檔數是取前 20 名之後，投入比例是買進那天（T+1）收盤時部位占淨值的比例（60 份子帳戶合計）；"
    "名單裡上市、上櫃的檔數，KY（`instruments.name` 以 `KY` 結尾）與 `91` 開頭（TDR）的檔次。只列出、不判定",
    "AJ1_survivor": "- 存活者偏差（AJ1）：上市 `MI_QFIIS`、上櫃 `insti/qfii` 都依當天的掛牌名單產生，含之後下市的公司；"
    "#1117 的三個抽樣日有日線的普通股 0 檔沒有列。不另列對照基準；依年的下市、轉板股缺值檔次在 "
    "`AJ1/summary.md` 的「依年的下市、轉板股」",
}
PICK_FIELDS = {"AJ1": ("foreign_pct",)}
COVERAGE_KEYS = {"AJ1": ("no_row", "null")}


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "delisted_statuses": list(DELISTED_STATUSES),
        # the account (portfolio_research.simulate, X4's): its module's version
        # and the tool of X4 (portfolio_research has no definitions hash)
        "simulate": [pr.VERSION, ex.VERSION, ex.definitions_sha256()],
        "features": {
            "foreign_pct": {
                "table": [FOREIGN_TABLE, FOREIGN_FIELD, FOREIGN_DATE],
                "sources": FOREIGN_SOURCES,
                "market": MARKET_RULE,
                "carry": CARRY,
                "zero": ZERO_RULE,
                "missing": FOREIGN_MISSING,
                "states": [NO_ROW, NULL, VALUED],
            },
            "listed": {"ky": KY_RULE, "tdr": TDR_PREFIX},
            "overlaps": {
                X5: [ex.HYPOTHESES[X5], ex.VERSION, ex.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
            },
        },
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],  # exit_research.daily_limit by the bar's date (#922)
        "segments": SEGMENTS,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": MIN_T,
        "validation_min_t": VALIDATION_MIN_T,
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "min_lots": MIN_LOTS,
        "load_from": LOAD_FROM,
        "load": LOAD_RULE,
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the definition,
    AJ1's table, field, date, the two sources, T's row of the bar's market,
    not carried forward, the missing reasons, 0 by value, high first, N, K,
    the start, the order, the account with its tool's hash, X5's list with its
    tool's hash, the overlap's tool, the segments, the costs).  A changed tool
    needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------

has_table = r23.has_table

# the state of T's row of an item's bar (``Foreign.state``)
NO_ROW, NULL, VALUED = 0, 1, 2


@dataclass
class Foreign:
    """One item's ``foreign_held_pct`` by its bar index (``value[k]``, NaN
    when not valued) and the state of the row of that bar's day."""

    value: array
    state: bytearray


def load_foreign(
    db: Path, panel: lib.Panel, end: date
) -> tuple[dict[int, Foreign], Counter]:
    """AJ1 第 1～3 點: the rows of ``foreign_holdings_daily`` to ``end`` (none
    after it read), each instrument's own market source only, on the days of
    its bars; and the rows not used (another market's, a day without a bar)."""

    out: dict[int, Foreign] = {}
    skipped: Counter = Counter()
    if not has_table(db, FOREIGN_TABLE):
        return out, skipped
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, {FOREIGN_DATE}, {FOREIGN_FIELD}, source "
            f"from {FOREIGN_TABLE} where {FOREIGN_DATE} >= ? and {FOREIGN_DATE} <= ?",
            (LOAD_FROM.isoformat(), end.isoformat()),
        )
        for instrument_id, day, value, source in rows:
            item = panel.series.get(instrument_id)
            if item is None:
                skipped["no_series"] += 1
                continue
            exchange = panel.symbols.get(instrument_id, ("", "", ""))[0]
            if FOREIGN_SOURCES.get(exchange) != source:
                skipped["other_market"] += 1  # not mixed
                continue
            k = item.position.get(date.fromisoformat(day))
            if k is None:
                skipped["no_bar"] += 1
                continue
            found = out.get(instrument_id)
            if found is None:
                size = len(item.dates)
                found = Foreign(array("d", [lib.NAN]) * size, bytearray(size))
                out[instrument_id] = found
            if value is None:
                found.state[k] = NULL
            else:
                found.state[k] = VALUED
                found.value[k] = float(value)
    finally:
        con.close()
    return out, skipped


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, X5's
    turnovers), T's foreign holdings and the instruments' status.  One
    panel."""

    base: ex.Context
    foreign: dict[int, Foreign] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel, the foreign holdings and the statuses to ``end``; nothing
    after ``end`` is read."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    foreign, skipped = load_foreign(db, base.market.panel, end)
    foreign_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    return Context(
        base,
        foreign,
        statuses,
        tables={FOREIGN_TABLE: has_table(db, FOREIGN_TABLE)},
        skipped=dict(skipped),
        load_seconds={
            "panel": panel_seconds,
            "foreign": foreign_seconds,
            "statuses": time.monotonic() - t0,
        },
    )


# --- AJ1: foreign_pct ---------------------------------------------------------------


@dataclass(frozen=True)
class ForeignPct:
    value: float | None
    reason: str | None = None  # "no_row", "null" or None


def foreign_pct(ctx: Context, item: lib.Series, k: int) -> ForeignPct:
    """AJ1 第 2、3 點 on the item's bar ``k`` (T): T's row of its market."""

    found = ctx.foreign.get(item.instrument_id)
    state = NO_ROW if found is None or k >= len(found.state) else found.state[k]
    if state == NO_ROW:
        return ForeignPct(None, "no_row")
    if state == NULL:
        return ForeignPct(None, "null")
    return ForeignPct(found.value[k])


def is_ky(ctx: Context, instrument_id: int) -> bool:
    name = ctx.panel.symbols.get(instrument_id, ("", "", ""))[2] or ""
    return name.rstrip().upper().endswith("KY")


def is_tdr(ctx: Context, instrument_id: int) -> bool:
    symbol = ctx.panel.symbols.get(instrument_id, ("", "", ""))[1] or ""
    return symbol.startswith(TDR_PREFIX)


# --- the plans --------------------------------------------------------------------


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None
    (``round13_research``'s ``segment_window`` on this tool's segments)."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    if first_day is None:
        base = ex.start_index(sessions, spec["start"])
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    first = base + 1
    return (first, last) if first <= last else None


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    signal_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    days: list[dict[str, Any]] = field(default_factory=list)


_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_timed = r23._timed


def _gone(ctx: Context, members, missing: set[int]) -> tuple[int, int]:
    """(the members whose status is in this module's DELISTED_STATUSES, those
    with ``foreign_pct`` missing): ``round23_research._gone`` on the constant
    hashed here."""

    gone = gone_missing = 0
    for item, _k in members:
        if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
            gone += 1
            gone_missing += item.instrument_id in missing
    return gone, gone_missing


delisted_by_year = r23.delisted_by_year


def x5_names(ctx: Context, day: date, members) -> set[int]:
    """X5's list on ``day`` (``explore_research`` 第 2 版的
    ``HYPOTHESES["X5"]``: the 50 highest ``turnover_60`` of T's population,
    ``explore_research._rank``); none before its first signal day."""

    def run() -> set[int]:
        spec = ex.HYPOTHESES[X5]
        start = ex.start_index(ctx.panel.sessions, spec["start"])
        if start is None or day < ctx.panel.sessions[start]:
            return set()
        rows, _missing = ex._rank(ctx.base, spec, day, members)
        return {row[0] for row in rows[: spec["top"]]}

    return _timed(ctx, "x5_order", run)


def plan(ctx: Context, name: str, first: int, last: int, keep_rows=True) -> Plan:
    """AJ1 第 1～5、8 點: each signal day ``first − 1`` .. ``last − 1``,
    ``foreign_pct`` in T's population high first, 20; the listed counts and
    X5's list on the same day (only T's data and before is read)."""

    spec = HYPOTHESES[name]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={f"{name}_{X5}": {}})
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    for at in range(first - 1, last):
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        year = _year(out.coverage, day, len(members))
        out.signal_days += 1
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, k in members:
            got = foreign_pct(ctx, item, k)
            reasons[got.reason] += 1
            rows.append((item, got, pr.tie_break(day, item.instrument_id)))
        ctx.seconds[feature] += time.perf_counter() - t0
        rows.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = rows[:top]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        names = [item.instrument_id for item, _g, _t in chosen]

        def listed() -> dict[str, int]:
            markets = Counter(
                panel.symbols.get(i, ("", "", ""))[0] for i in names
            )  # fmt: skip
            return {
                "twse": markets.get("TWSE", 0),
                "tpex": markets.get("TPEx", 0),
                "ky": sum(is_ky(ctx, i) for i in names),
                "tdr": sum(is_tdr(ctx, i) for i in names),
            }

        entry = {
            "signal_date": day.isoformat(),
            "members": len(members),
            "valued": reasons[None],
            **{key: reasons[key] for key in COVERAGE_KEYS[name]},
            "names": len(chosen),
            "named_valued": sum(1 for _i, got, _t in chosen if got.value is not None),
            **_timed(ctx, "listed", listed),
            "delisted": gone,
            "delisted_missing": gone_missing,
        }
        for key in ("valued", *COVERAGE_KEYS[name], "names", "named_valued", "twse",
                    "tpex", "ky", "tdr", "delisted", "delisted_missing"):  # fmt: skip
            _add(year, key, entry[key])
        year["min_valued"] = min(
            year.get("min_valued", entry["valued"]), entry["valued"]
        )
        year.setdefault("days_list", []).append(entry)
        other = x5_names(ctx, day, members)  # timed in the coverage too
        if not keep_rows:
            continue
        share = r10.overlap_share(names, other)
        if share is not None:
            out.overlap[f"{name}_{X5}"].setdefault(str(day.year), []).append(share)
        out.days.append({**entry, "overlap": {X5: share}})
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _ in members]
        for place, (item, got, tie) in enumerate(chosen, 1):
            values = {"foreign_pct": got.value}
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    return out


overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
_window_facts = r5._window_facts


def listed_by_year(days: list[dict[str, Any]]) -> dict[str, Any]:
    """第 8 點 by year: the signal days, the mean names and invested share,
    the list's TWSE, TPEx, KY and 91 names."""

    years: dict[str, list[dict[str, Any]]] = {}
    for entry in days:
        years.setdefault(entry["signal_date"][:4], []).append(entry)
    out = {}
    for year, rows in sorted(years.items()):
        invested = [e["invested"] for e in rows if e.get("invested") is not None]
        out[year] = {
            "days": len(rows),
            "names": statistics.fmean(e["names"] for e in rows),
            "invested": statistics.fmean(invested) if invested else None,
            **{key: sum(e[key] for e in rows) for key in ("twse", "tpex", "ky", "tdr")},
        }
    return out


# --- one hypothesis on one segment ------------------------------------------------


def _result(name: str, segment: str) -> dict[str, Any]:
    return {
        "hypothesis": name,
        "engine": HYPOTHESES[name]["engine"],
        "segment": segment,
        "verdict": None if segment == USED else ex.UNDECIDED,
        "reason": None,
        "window": {"days": 0},
        "prerequisites": None,
    }


def _prerequisites(
    db: Path, result: dict[str, Any], segment: str, sessions, first: int, last: int
) -> bool:
    """docs 段長下限、先決條件: False (not run) when they fail."""

    days = last - first + 1
    need = MIN_SEGMENT_DAYS[segment]
    delisted = ex.delisted_count(db, sessions[first], sessions[last])
    result["prerequisites"] = {
        "days": days,
        "min_days": need,
        "delisted": delisted,
        "ok": days >= need and delisted > 0,
    }
    if not result["prerequisites"]["ok"]:
        result["reason"] = "segment_too_short" if days < need else "no_delisted"
        return False
    return True


def engines(
    ctx: Context, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population): K daily accounts, the same rule."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AJ1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window = segment_window(sessions, segment, spec)
    if window is None:
        result["reason"] = "no_sessions"
        return result
    first, last = window
    days = last - first + 1
    result["window"] = _window_facts(sessions, window)
    if segment != USED and not coverage_only:
        if not _prerequisites(db, result, segment, sessions, first, last):
            return result
    ctx.seconds.clear()
    started = time.monotonic()
    planned = plan(ctx, name, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["coverage"] = planned.coverage
    result["delisted"] = delisted_by_year(planned.coverage)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        return result
    result["overlap"] = {
        key: overlap_summary(by_year) for key, by_year in planned.overlap.items()
    }
    mine, population = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    differences = [a - b for a, b in zip(returns, others)]
    excess = {
        POPULATION: pr.excess_metrics(differences),
        TAIEX: pr.excess_metrics(
            [a - b for a, b in zip(returns, taiex) if b is not None]
        ),
    }
    absolute = statistics.fmean(returns) if returns else None
    result["excess"] = excess
    result["absolute"] = {"days": len(returns), "mean": absolute}
    result["curves"] = {
        name: pr.curve_metrics(returns, mine.invested, ex._turnover(mine)),
        POPULATION: pr.curve_metrics(
            others, population.invested, ex._turnover(population)
        ),
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
    }
    result["win"] = ex.win_rate(mine)
    result["counts"] = {name: dict(mine.counts), POPULATION: dict(population.counts)}
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    for entry in planned.days:
        s = bisect_left(sessions, date.fromisoformat(entry["signal_date"])) + 1
        entry["invested"] = mine.invested[s - first] if s <= last else None
    result["days"] = planned.days
    result["listed"] = listed_by_year(planned.days)
    if segment != USED:
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment, days, True, excess[POPULATION], absolute, min_t
        )
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (mine.equity, population.equity)
    result["_positions"] = mine.positions
    result["_rows"] = planned.rows
    return result


def run_one(
    ctx: Context, db: Path, name: str, segment: str, min_t: float = MIN_T
) -> dict[str, Any]:
    return run_portfolio(ctx, db, name, segment, min_t=min_t)


# --- output -----------------------------------------------------------------------


SEGMENT_NAMES = ex.SEGMENT_NAMES
_pct = ex._pct
_t = ex._t
public = ex.public
threshold = r5.threshold
_share = r5._share
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
seconds_lines = r10.seconds_lines
_yearly_lines = r15._yearly_lines
_excess_line = r15._excess_line


def _threshold_line(segment: str, min_t: float) -> str:
    return (
        f"- 門檻：超額日均 > 0 且 t ≥ {threshold(min_t)}，且絕對報酬日均 > 0；"
        f"段長下限 {MIN_SEGMENT_DAYS.get(segment, '—')} 日；研究 DB 要有段內已下市公司。"
        f"探索段 t ≥ {threshold(MIN_T)}，驗證段 t ≥ {threshold(VALIDATION_MIN_T)}"
        f"（Bonferroni，累計 {CUMULATIVE} 個：1 − Φ(z)＝0.025 ÷ {CUMULATIVE}，寫死不重算）"
    )


def _watch_line(min_t: float) -> str:
    return (
        f"- 前瞻觀察：超額 > 0 但 t < {threshold(min_t)}（沒有 t 下限），且絕對報酬 > 0；"
        "只當紀錄，不算通過、不進產品"
    )


def coverage_lines(name: str, coverage: dict[str, Any]) -> list[str]:
    """By year: the members, the valued, each missing reason, the smallest
    day, the list's markets, KY and 91, the delisted or transferred."""

    head = ["年", "訊號日", "母體檔次", "有 `foreign_pct` 的檔次", "沒有列", "NULL",
            "缺值比例", "單日最少有值檔數", "名單檔次", "（其中有值）", "上市", "上櫃",
            "KY", "`91` 開頭", "母體裡的下市、轉板股", "（其中缺值）"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    for year, row in sorted(coverage.items()):
        missing = row["members"] - row.get("valued", 0)
        cells = [year, f"{row['days']:,}", f"{row['members']:,}",
                 f"{row.get('valued', 0):,}", f"{row.get('no_row', 0):,}",
                 f"{row.get('null', 0):,}", _share(missing, row["members"]),
                 f"{row.get('min_valued', 0):,}", f"{row.get('names', 0):,}",
                 f"{row.get('named_valued', 0):,}", f"{row.get('twse', 0):,}",
                 f"{row.get('tpex', 0):,}", f"{row.get('ky', 0):,}",
                 f"{row.get('tdr', 0):,}", f"{row.get('delisted', 0):,}",
                 f"{row.get('delisted_missing', 0):,}"]  # fmt: skip
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def daily_lines(coverage: dict[str, Any]) -> list[str]:
    """Each signal day: members, valued, no row, NULL, the missing share."""

    lines = [
        "| 訊號日 | 母體檔次 | 有 `foreign_pct` | 沒有列 | NULL | 缺值比例 | 名單檔數 "
        "| （其中有值） |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for _year_, row in sorted(coverage.items()):
        for e in row.get("days_list", []):
            missing = e["members"] - e["valued"]
            lines.append(
                f"| {e['signal_date']} | {e['members']:,} | {e['valued']:,} "
                f"| {e['no_row']:,} | {e['null']:,} | {_share(missing, e['members'])} "
                f"| {e['names']:,} | {e['named_valued']:,} |"
            )
    return lines


def delisted_lines(name: str, rows: dict[str, Any]) -> list[str]:
    feature = HYPOTHESES[name]["keys"][0][0]
    lines = [
        f"| 年 | 訊號日 | 母體檔次 | `{feature}` 缺值的檔次 | 母體裡的下市、轉板股檔次 "
        "| 其中缺值的檔次 | 下市、轉板股的缺值比例 | 其他檔次的缺值比例 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in rows.items():
        lines.append(
            f"| {year} | {row['events']:,} | {row['members']:,} | {row['missing']:,} "
            f"| {row['delisted']:,} | {row['delisted_missing']:,} "
            f"| {_pct(row['delisted_share'], 1)} | {_pct(row['others_share'], 1)} |"
        )
    return lines


def _head_lines(
    result: dict[str, Any], header: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    name = result["hypothesis"]
    segment = SEGMENT_NAMES[result["segment"]]
    window = result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    lines = [
        f"# {name} {segment}（round26_research 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE[f"{name}_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、K＝{spec['hold']}"
        "（每日 K 份子帳戶）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日",
        f"- 退化：{DEGENERATE[name]}",
        f"- 限制：{LIMITS[name]}",
    ]
    prerequisites = result.get("prerequisites")
    if prerequisites:
        lines.append(
            f"- 先決條件：段長 {prerequisites['days']}／下限 {prerequisites['min_days']} 日；"
            f"段內已下市公司 {prerequisites['delisted']} 檔"
        )
    if result["segment"] == VALIDATION:
        lines.append(_watch_line(result.get("min_t", VALIDATION_MIN_T)))
    lines += [
        f"- 副本：最新交易日 {header['copy']['latest']}，alembic `{header['copy']['alembic']}`",
        f"- 重現：`{header['command']}`",
        "",
    ]
    return lines


def _listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    rows = result.get("listed") or {}
    days = result.get("days") or []
    invested = [e["invested"] for e in days if e.get("invested") is not None]
    lines = [
        f"## 每天的名單（{name} 第 8 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["listed"] + "。每天的值在 `tables.json` 的 `days`。",
        "",
        "| 年 | 訊號日 | 平均名單檔數 | 平均投入比例 | 上市檔次 | 上櫃檔次 | KY 檔次 "
        "| `91` 開頭檔次 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *(
            f"| {year} | {row['days']:,} | {lib.num(row['names'], 1)} "
            f"| {_pct(row['invested'], 1)} | {row['twse']:,} | {row['tpex']:,} "
            f"| {row['ky']:,} | {row['tdr']:,} |"
            for year, row in rows.items()
        ),
        "",
    ]
    if days:
        lines += [
            f"全段平均每天 {lib.num(statistics.fmean(e['names'] for e in days), 1)} 檔、"
            f"平均投入比例 {_pct(statistics.fmean(invested) if invested else None, 1)}"
            "（和 X5 的重疊見下）。",
            "",
        ]
    return lines


def portfolio_markdown(result: dict[str, Any], header: dict[str, Any]) -> str:
    name = result["hypothesis"]
    spec = HYPOTHESES[name]
    lines = _head_lines(result, header, spec)
    if "excess" in result:
        e, a = result["excess"], result["absolute"]
        lines += [
            "## 數字",
            "",
            "| 量 | 日數 | 日均 | 年化 | t |",
            "| --- | ---: | ---: | ---: | ---: |",
            _excess_line("超額（對加權指數，只列出）", e[TAIEX]),
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {name: name, POPULATION: "母體（基準）", TAIEX: "加權指數（價格指數）"}
        for key in (TAIEX, name, POPULATION):
            c = result["curves"][key]
            held = (
                "| — | — |"
                if key == TAIEX
                else f"| {_pct(c.get('invested'), 1)} | {lib.num(c.get('turnover'), 1)} |"
            )
            lines.append(
                f"| {labels[key]} | {c['days']} | {_pct(c.get('annual'))} "
                f"| {_pct(c.get('volatility'))} | {_pct(c.get('max_drawdown'))} " + held
            )
        w = result["win"]
        counts = result["counts"][name]
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}，"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
        ]
    if result.get("days"):
        lines += _listed_lines(name, result)
    key = f"{name}_{X5}"
    if key in result.get("overlap", {}):
        lines += _yearly_lines(
            f"## 和 X5 的重疊（{name} 第 8 點）",
            OVERLAP_NOTE[key],
            result["overlap"][key],
            lambda v: _pct(v, 1),
        )
    if result.get("delisted"):
        lines += [
            f"## 依年的下市、轉板股（{name} 第 8 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            *delisted_lines(name, result["delisted"]),
            "",
        ]
    if result.get("coverage"):
        lines += [
            "## 資料覆蓋（不含報酬）",
            "",
            *coverage_lines(name, result["coverage"]),
            "",
        ]
    return "\n".join(lines)


def _public_result(result: dict[str, Any]) -> dict[str, Any]:
    """``public`` without the per-day coverage rows (they are in ``days``)."""

    body = public(result)
    coverage = body.get("coverage")
    if coverage:
        body["coverage"] = {
            year: {k: v for k, v in row.items() if k != "days_list"}
            for year, row in coverage.items()
        }
    return body


def write_hypothesis(out: Path, result: dict[str, Any], header: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    name = result["hypothesis"]
    spec = HYPOTHESES[name]
    body = {
        **{
            key: header[key]
            for key in ("tool", "version", "design", "definitions_sha256")
        },
        "label": spec["label"],
        "direction": spec["direction"],
        "parameters": {
            key: value
            for key, value in spec.items()
            if key not in ("label", "direction")
        },
        **_public_result(result),
    }
    (out / "tables.json").write_text(
        json.dumps(body, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(
        portfolio_markdown(result, header), encoding="utf-8"
    )
    if "_dates" in result:
        _write_portfolio(out, result, header)


def _write_portfolio(out: Path, result: dict[str, Any], header: dict[str, Any]) -> None:
    name = result["hypothesis"]
    panel = header["_panel"]
    mine, population = result["_equity"]
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, "taiex_close"])
        for at, day in enumerate(result["_dates"]):
            writer.writerow(
                [
                    day.isoformat(),
                    f"{mine[at]:.8f}",
                    f"{population[at]:.8f}",
                    panel.index_close.get(day),
                ]
            )
    fields = ["signal_date", "rank", "exchange", "symbol", *PICK_FIELDS[name], "tie"]
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(result["_rows"])
    sessions = panel.sessions
    with (out / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(PORTFOLIO_TRADE_FIELDS)
        for position in result["_positions"]:
            exchange, symbol, _ = panel.symbols.get(
                position.instrument_id, ("", "", "")
            )
            writer.writerow(
                [
                    position.account,
                    exchange,
                    symbol,
                    sessions[position.bought].isoformat(),
                    sessions[position.due].isoformat()
                    if position.due < len(sessions)
                    else "",
                    sessions[position.sold].isoformat()
                    if position.sold is not None
                    else "",
                    position.how,
                    f"{position.cost:.10f}",
                    "" if position.proceeds is None else f"{position.proceeds:.10f}",
                ]
            )


def _row(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's row: the engine's excess and the listed parts."""

    row = {"engine": result["engine"], **r5._row(result)}
    for key, part in (result.get("overlap") or {}).items():
        row[f"overlap_{key.split('_')[1].lower()}"] = {
            k: part[k] for k in ("days", "mean")
        }
    if result.get("days"):
        row["names"] = statistics.fmean(e["names"] for e in result["days"])
    if "curves" in result:
        row["invested"] = result["curves"][result["hypothesis"]].get("invested")
        row["unsold_share"] = result.get("unsold_share")
    return row


def overview_markdown(report: dict[str, Any], sha256: str) -> str:
    segment = report["segment"]
    stage = SEGMENT_NAMES[segment]
    lines = [
        f"explore.json 的 sha256：`{sha256}`",
        "",
        f"# 新策略探索 第 {report['round']} 輪 {stage}（round26_research 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE["AJ1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第二十六輪：AJ1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AJ1 是組合引擎（`portfolio_research.simulate`，每日 K 份子帳戶，K＝60）；"
        "日數是有淨值的交易日",
        *(f"- {name} 的限制：{text}" for name, text in LIMITS.items()),
        f"- 副本：最新交易日 {report['copy']['latest']}，alembic `{report['copy']['alembic']}`",
        f"- 讀取的資料到 {report['read_until']}（之後的列不讀）",
        f"- 耗時 {report.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(report.get('peak_memory_gb'), 2)} GB",
        f"- 重現：`{report['command']}`",
    ]
    if segment == EXPLORATION:
        lines.append("- 本次跑的假設：" + "、".join(report.get("selected") or []))
    if segment == VALIDATION:
        lines.append(_watch_line(report["min_t"]))
        source = report["exploration"]
        lines.append(f"- 探索段報告：{source['url']}（sha256 `{source['sha256']}`）")
    head = (
        "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |"
    )
    rule = "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    lines += ["", "## 判定", "", head, rule]
    for name, row in report["hypotheses"].items():
        lines.append(_overview_line(name, row, judged=True))
    listed = []
    for name, row in report["hypotheses"].items():
        if row.get("names") is not None:
            listed.append(f"- {name} 每天的名單檔數：平均 {lib.num(row['names'], 1)}")
        part = row.get("overlap_x5")
        if part:
            listed.append(
                f"- {name} 和 X5 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
            )
        if row.get("invested") is not None:
            listed.append(
                f"- {name} 的平均投入比例 {_pct(row['invested'], 1)}、期末未賣的比例 "
                f"{_pct(row.get('unsold_share'), 1)}"
            )
    if listed:
        lines += ["", "只列出、不判定：", "", *listed]
    if report.get("used"):
        lines += [
            "",
            "## 已用段（驗證通過的假設，只列出、不判定）",
            "",
            head,
            rule,
        ]
        for name, row in report["used"].items():
            lines.append(_overview_line(name, row, judged=False))
    lines += [
        "",
        "各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。",
        "",
    ]
    return "\n".join(lines)


def _overview_line(name: str, row: dict[str, Any], judged: bool) -> str:
    spec = HYPOTHESES[name]
    e = row.get("excess") or {}
    x = row.get("taiex_excess") or {}
    verdict = (row["verdict"] or "—") if judged else "只列出"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {spec['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} |"
    )


COVERAGE_NOTES = (
    "- 缺值比例的分母是母體檔次（每個訊號日的母體加總）；每個訊號日都數；不跑模擬、不算報酬",
    f"- AJ1：{DEGENERATE['AJ1']}。「單日最少有值檔數」是那一年有 `foreign_pct` 的檔數最少的一天；"
    "名單的上市、上櫃、KY、`91` 開頭是取前 20 名之後的檔次；`x5_order` 是同一個 T 算 X5 名單的時間，"
    "`--coverage-only` 不算重疊比例，各段的 `summary.md` 才列",
    "- 「依年的下市、轉板股」：" + OVERLAP_NOTE["delisted"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    skipped = body.get("skipped", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AJ1 資料覆蓋（探索段，不含報酬）",
        "",
        f"- round26_research 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有（全部缺值）'}"
            for name, present in tables.items()
        ),
        "- 沒用到的 `foreign_holdings_daily` 列：另一個市場的 "
        f"{skipped.get('other_market', 0):,}、那天沒有日線的 {skipped.get('no_bar', 0):,}、"
        f"不在 panel 的標的 {skipped.get('no_series', 0):,}",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、`foreign_holdings_daily` "
        f"{load_seconds.get('foreign', 0):.0f} 秒、標的狀態 {load_seconds.get('statuses', 0):.0f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        *COVERAGE_NOTES,
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            *coverage_lines(name, row["coverage"]),
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(name, row["delisted"]),
            "",
            "每個訊號日：",
            "",
            *daily_lines(row["coverage"]),
            "",
        ]
    lines += [
        "有明顯斷點或缺值比例異常的年份或日子（含 2009-04-30／05-04 上市改版前後）、某天能進名單的檔數"
        "（有值的檔數）不到 20、下市、轉板股的缺值比例明顯高於現存股，或 KY、`91` 開頭的檔次占名單的比例明顯偏高時，"
        "先在工具單提問、不跑探索段。",
        "",
    ]
    return "\n".join(lines)


# --- the runs ---------------------------------------------------------------------


def _header(db: Path, segment: str, command: str, read_until: date) -> dict[str, Any]:
    return {
        "tool": TOOL,
        "version": VERSION,
        "design": DESIGN,
        "registration_commit": REGISTRATION_COMMIT,
        "segment": segment,
        "round": ROUND,
        "round_size": ROUND_SIZE,
        "cumulative": CUMULATIVE,
        "validation_min_t": VALIDATION_MIN_T,
        "definitions_sha256": definitions_sha256(),
        "engines": {"portfolio_research": "simulate"},
        "tool_commit": ex.tool_commit(),
        "command": command,
        "copy": pr.copy_facts(db),
        "read_until": read_until.isoformat(),
    }


def _peak_memory_gb() -> float | None:
    return lib._load("backtest_research").peak_memory_gb()


def _finish(out: Path, report: dict[str, Any], started: float) -> str:
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = _peak_memory_gb()
    path = out / "explore.json"
    path.write_text(
        json.dumps(public(report), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    sha256 = ex.file_sha256(path)
    (out / "explore.md").write_text(overview_markdown(report, sha256), encoding="utf-8")
    return sha256


def run_coverage(
    db: Path,
    out: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``--coverage-only``: counts of the exploration, no return."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, LOAD_FROM, end, out / RAW_DIR_NAME)
    loaded = time.monotonic() - started
    progress(f"loaded ({loaded:.1f}s)")
    header = _header(db, EXPLORATION, command, end)
    hypotheses = {}
    for name in HYPOTHESES:
        result = run_portfolio(ctx, db, name, EXPLORATION, coverage_only=True)
        row = {
            "window": result["window"],
            "coverage": result.get("coverage", {}),
            "delisted": result.get("delisted", {}),
            "seconds": result.get("seconds", {}),
        }
        hypotheses[name] = row
        progress(f"{name} coverage ({row['seconds'].get('plan', 0.0):.1f}s)")
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
        "skipped": ctx.skipped,
        "hypotheses": hypotheses,
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
    }
    (out / "coverage.json").write_text(
        json.dumps(body, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "coverage.md").write_text(coverage_markdown(body), encoding="utf-8")
    return {"out": str(out.resolve()), "coverage_only": True}


def run_exploration(
    db: Path,
    out: Path,
    names: list[str] | tuple[str, ...],
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the exploration segment; nothing after its end read."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, EXPLORATION, command, end)
    header["_panel"] = ctx.panel
    report = {**header, "min_t": MIN_T, "selected": list(names), "hypotheses": {}}
    for name in names:
        t0 = time.monotonic()
        result = run_one(ctx, db, name, EXPLORATION)
        write_hypothesis(out / name, result, header)
        report["hypotheses"][name] = _row(result)
        progress(f"{name}: {result['verdict']} ({time.monotonic() - t0:.1f}s)")
    sha256 = _finish(out, report, started)
    # Only a finished run with its report written counts as the one run (#721).
    commit, finished = ex.tool_commit(), ex._now()
    mine = [
        {
            "hypothesis": name,
            "tool": TOOL,
            "round": ROUND,
            "segment": EXPLORATION,
            "version": VERSION,
            "status": "finished",
            "finished_at": finished,
            "report_sha256": sha256,
            "tool_commit": commit,
            "definitions_sha256": report["definitions_sha256"],
            "verdict": report["hypotheses"][name]["verdict"],
        }
        for name in names
    ]
    ledger = ex.ledger_path(db)
    ex.write_ledger(ledger, ex.read_ledger(ledger) + mine)
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": EXPLORATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def run_validation(
    db: Path,
    out: Path,
    names: list[str],
    source: dict[str, str],
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the validation segment, once: the ledger first, then the data."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    commit = ex.tool_commit()
    ledger = ex.ledger_path(db)
    entries = ex.read_ledger(ledger)
    for name in names:
        entries.append(
            {
                "hypothesis": name,
                "tool": TOOL,
                "round": ROUND,
                "segment": VALIDATION,
                "version": VERSION,
                "status": "started",
                "started_at": ex._now(),
                "report_sha256": source["sha256"],
                "url": source["url"],
                "tool_commit": commit,
                "definitions_sha256": definitions_sha256(),
            }
        )
    ex.write_ledger(ledger, entries)  # before any validation data is read
    end = SEGMENTS[VALIDATION][1]
    ctx = load(db, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, VALIDATION, command, end)
    header["_panel"] = ctx.panel
    min_t = VALIDATION_MIN_T
    report = {**header, "min_t": min_t, "exploration": source, "hypotheses": {}}
    result: dict[str, Any] = {}
    for name in names:
        result = run_one(ctx, db, name, VALIDATION, min_t=min_t)
        write_hypothesis(out / name, result, header)
        report["hypotheses"][name] = _row(result)
        progress(f"{name}: {result['verdict']}")
    for entry in entries:
        if (
            entry.get("tool") == TOOL
            and entry["status"] == "started"
            and entry["hypothesis"] in report["hypotheses"]
        ):
            entry["status"] = "finished"
            entry["finished_at"] = ex._now()
            entry["verdict"] = report["hypotheses"][entry["hypothesis"]]["verdict"]
    ex.write_ledger(ledger, entries)
    passed = [
        name for name in names if report["hypotheses"][name]["verdict"] == ex.PASSED
    ]
    if passed:  # the used segment only for the passed ones
        # Let the validation's panel go before the used one is loaded, so only
        # one panel is held at a time (PR #905 review 7053124013).
        header.pop("_panel", None)
        report.pop("_panel", None)
        del ctx, result
        gc.collect()
        used_ctx = load(db, LOAD_FROM, SEGMENTS[USED][1], out / RAW_DIR_NAME)
        used_header = {**header, "_panel": used_ctx.panel}
        report["used"] = {}
        for name in passed:
            result = run_one(used_ctx, db, name, USED)
            write_hypothesis(out / name / USED, result, used_header)
            report["used"][name] = _row(result)
    sha256 = _finish(out, report, started)
    mine = [
        entry
        for entry in entries
        if entry.get("tool") == TOOL
        and entry["hypothesis"] in names
        and entry.get("segment") == VALIDATION
    ]
    ex.write_ledger(out / "ledger-entries.json", mine)
    return {
        "out": str(out.resolve()),
        "segment": VALIDATION,
        "sha256": sha256,
        "verdicts": {
            name: row["verdict"] for name, row in report["hypotheses"].items()
        },
    }


def table_problems(db: Path) -> list[str]:
    """The exploration and the validation need the table: without
    ``foreign_holdings_daily`` every value would be missing."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第二十六輪「需要的資料」)"
        for name in (FOREIGN_TABLE,)
        if not has_table(db, name)
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="round26_research.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: counts of dates, members and missing values "
        "and the time of the features, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AJ1; each runs "
        "once per tool version",
    )
    parser.add_argument(
        "--exploration-report", help="validation: the exploration explore.json"
    )
    parser.add_argument(
        "--exploration-sha256",
        help="validation: the sha256 quoted in the public comment",
    )
    parser.add_argument(
        "--exploration-url", help="validation: the public comment or pr-assets link"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    args = parser.parse_args(argv)
    gate = (args.exploration_report, args.exploration_sha256, args.exploration_url)
    if args.segment == EXPLORATION and any(gate):
        parser.error("--exploration-* go with --segment validation only")
    if args.segment == VALIDATION and args.coverage_only:
        parser.error("--coverage-only goes with --segment exploration only")
    if args.hypotheses is not None and (
        args.segment == VALIDATION or args.coverage_only
    ):
        parser.error(
            "--hypotheses goes with --segment exploration only, not --coverage-only"
        )
    db = Path(args.db)
    problems = list(er.refusals(db, args.min_free_gb))
    names: list[str] = []
    if args.segment == EXPLORATION and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems = [*problems, *chosen]
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    command = "python tools/research/round26_research.py " + " ".join(argv)
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    if args.segment == EXPLORATION:
        if args.coverage_only:
            line = run_coverage(db, Path(args.out), command, progress=progress)
        else:
            problems = table_problems(db)
            if problems:
                print(json.dumps({"refused": problems}, ensure_ascii=False))
                return 2
            line = run_exploration(
                db, Path(args.out), names, command, progress=progress
            )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
        if not problems:
            problems = table_problems(db)
        if problems:
            print(json.dumps({"refused": problems}, ensure_ascii=False))
            return 2
        line = run_validation(
            db,
            Path(args.out),
            names,
            {
                "sha256": args.exploration_sha256.strip().lower(),
                "url": args.exploration_url,
            },
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
