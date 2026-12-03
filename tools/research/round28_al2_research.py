"""Round 28 of the new-strategy exploration: AL2 (#1194).

docs/spec/evidence.md 第二十八輪：AL1、AL2 and 第二十八輪實作釋義: the
hypothesis was registered (commit ``2afdca02``, #1157, decision 7244276149)
before anyone ran a tool on the backfilled history.  Nothing here is a
command-line option: a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round26_research``, and not in AL1's entry
(``round28_al1_research``): their ``definitions_sha256`` hash the whole
table, so adding it would make the validation refuse the exploration reports
already run.  AL2 trades on X7's event-day account
(``explore_research.simulate_events``) on its own monthly event days (the day
after both boards' IRB110 files of month m are made); the population, the
loading (``explore_research.load_context``), ``explore_judge``, the gate, the
ledgers and the ledger's write check are imported.  The stock dividends are
``round17_research.load_stock_dividends``'s rows of ``corporate_actions``;
A1's list is ``round18_research.a1_names`` (``round17_research`` 第 1 版的
``HYPOTHESES["A1"]``, ranked as ``round17_research.plan_a1``) on A1's latest
event day (``round14_research.quarter_events``) on or before T; the overlap is
``round10_research``'s ``overlap_share``／``overlap_summary``.  New here are
only the event days, ``dir_net_buy``, its missing reasons and the listed
numbers.

Each event day T (after its close, only T's data and before):

- AL2: ``dir_net_buy`` (month m's directors' and supervisors' increase less
  their decrease, over m's shares issued) > 0, high first, 20, held to the
  next event day.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.417 (79 hypotheses) on the validation.  Before the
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
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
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
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402
import round18_research as r18  # noqa: E402
import round23_research as r23  # noqa: E402

VERSION = 1
DESIGN = "1194"
TOOL = "round28_al2_research"
REGISTRATION_COMMIT = "2afdca02"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1157#issuecomment-7244276149"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第二十八輪 門檻: 1 − Φ(z) = 0.025 ÷ 79, z = 3.4171, 3.417 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.417
ROUND = 28
ROUND_SIZE = 2
# X1～X8, S1～S3, R1～R2, M1～M2, C1～C4, V1～V3, W1～W4, Y1～Y4, Z1～Z4, B1～B3,
# F1～F4, L1～L4, J1～J4, U1～U3, K1～K3, P1～P3, N1～N3, A1～A3, G1～G2, D1～D2,
# AB1～AB2, AD1, AE1, AF1～AF2, AG2, AH1, AJ1, AL1～AL2
CUMULATIVE = 79
# Every segment reads the copy from its start, as round10_research ..
# round26_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH

# 共同 排序與同分、選股與調倉
ORDER = (
    "by the feature, high first (round5_research.order_key), only the values "
    "> BUY_MIN listed, ties by sha256(<T>:<instrument_id>); both markets "
    "ranked together, financials not left out"
)
SHORT_RULE = "cash, not filled"
SALE = (
    "one account (X7): bought at T+1's open, 1/20 of the cash each, sold at "
    "the close of the next event day T' (explore_research.simulate_events), "
    "the new list bought at T'+1's open; the population on the same rule and "
    "event days"
)
# 第 9 點: the members later delisted or transferred, listed by year
DELISTED_STATUSES = ("delisted", "transferred")

# AL2 第 1～4 點 (PR #1136's columns of insider_holdings_monthly)
HOLDINGS_TABLE = "insider_holdings_monthly"
HOLDINGS_SOURCE = "siis_irb110"
INCREASE = "director_increase"
DECREASE = "director_decrease"
ISSUED = "shares_issued"
MONTH = "period_month"
AS_OF = "data_as_of"
MARKET = "market"
MARKETS = ("sii", "otc")  # both boards' files of month m
EVENT_DAY_RULE = (
    "month m's event day T is the first session after the latest data_as_of "
    "of the rows of m of every market in MARKETS (data_as_of < T)"
)
NO_FILE_RULE = (
    "a month with no row of HOLDINGS_SOURCE for a market in MARKETS has no "
    "event day; the positions are held to the next month's event day"
)
NOT_LATER_RULE = (
    "by month: an event day not later than the latest earlier event day is "
    "not a rebalance (listed)"
)
READ_RULE = (
    "the row of month m of the instrument (any market, the moved board's in "
    "the month it moved), read only when its data_as_of < T; no earlier month"
)
DIR_NET_BUY = "(director_increase(m) - director_decrease(m)) / shares_issued(m)"
ISSUED_MIN = 0  # shares_issued ≤ 0: missing
MISSING_ORDER = ("rows", "fields", "exright")  # 第 4 點, the first one counted
FIELDS_RULE = (
    "director_increase or director_decrease NULL, or shares_issued NULL or "
    "<= ISSUED_MIN"
)
# 實作釋義「AL2 的除權」: a stock dividend's ex-right day in m's calendar month
EXRIGHT_RULE = (
    "a corporate_actions row (round17_research.load_stock_dividends) with "
    "action_date in m's calendar month and stock_dividend_ratio not null and "
    "> DIVIDEND_MIN; a null ratio (cash only) is not one"
)
DIVIDEND_MIN = 0.0
BUY_MIN = 0.0  # 第 5 點: only dir_net_buy > 0; 0 or below is not listed, not missing
START_MONTH = date(2007, 12, 1)  # 第 7 點: month 2007-12's event day
# the ingestion_runs rows of the IRB110 backfill (worker.insider_backfill)
RUN_TYPE = "insider_backfill_period"
RUN_FEED = "irb110"
RUN_KEY = "insider_backfill:{feed}:{market}:{period}"
# The list AL2 overlaps with (第 9 點): round17_research 第 1 版's A1
A1 = "A1"

# The registration (docs 第二十八輪：AL1、AL2), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AL2": {
        "engine": EVENTS,
        "direction": "籌碼：內部人",
        "label": "每月事件日 T，`dir_net_buy`（最新一個月的董監本月增加股數減本月減少股數，"
        "除以實際發行股票總額）> 0 的股票大者先取 20 檔",
        "rule": "monthly_irb110",
        "keys": (("dir_net_buy", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("month", START_MONTH),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AL2": "定義照摘要與索引頁，未讀全文；反面證據：Chiang, Hwang & Wu (2004) 用台股資料，內部人交易沒有異常報酬；"
    "Lakonishok & Lee 說效果集中在小公司，母體要 20 日均量 ≥ 1,000 張；"
    "增加股數不只是買進：還含現金增資認購、受贈、信託返還、可轉債轉換，配股以第 4 點排除；"
    "現增認購和 A1（淨增發，前瞻觀察）有關，看和 A1 的重疊；"
    "董監改選：新任董監的持股怎麼記在增減欄，月報沒寫，研究 DB 也沒有改選日期，改選月份的大幅變動可能不是交易，"
    "看 6 月與其他月 `dir_net_buy` > 0 的檔數；"
    "月報不含金控子公司、不含法人代表人的分戶集保股數與保留運用決定權信託股數（表尾註）；"
    "產生日之後才補申報或更正的不在檔裡；"
    "和法人流量、外資存量的關係：X3、X6、L2、K3、N3 是法人的買賣流量，AJ1 是外資的持股存量；"
    "AL2 是公司內部人自己的持股增減，不同的投資人、不同的資料，不是它們的變形",
}
# The degenerate cases as the code judges them (第二十八輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AL2": "事件日：月份 m 的事件日 T 是上市（`sii`）、上櫃（`otc`）兩市 m 月 `insider_holdings_monthly`"
    "（`source` 是 `siis_irb110`）列的 `data_as_of` 最晚的一天之後第一個交易日；任一市場的 m 月在表裡沒有列時那個月沒有事件日"
    "（`ingestion_runs` 的狀態只列出），部位持有到下一個有事件日的月份；事件日照月份順序，T 不晚於前一個事件日時那個月不調倉，"
    "兩種都記一筆；讀 m 月那一列（代號對到的那一檔，不分市場），只讀 `data_as_of` < T 的列，不往前沿用上個月；"
    "m 月沒有列、`director_increase` 或 `director_decrease` 是 NULL、`shares_issued` 是 NULL 或 ≤ 0、"
    "m 月的日曆月內有配股的除權交易日（`corporate_actions` 的 `action_date` 在 m 月、`stock_dividend_ratio` 不是 NULL 且 > 0；"
    "`stock_dividend_ratio` 是 NULL 的列不算配股，只除息的不算）時缺值；缺值的原因依序判：沒有列、NULL 或發行總額 ≤ 0、m 月除權，"
    "每檔只算第一個；`dir_net_buy` 是 0 或負數時不進名單，不是缺值；缺值的不進名單；"
    "`dir_net_buy` > 0 的不足 20 檔時餘額留現金，不以缺值或 ≤ 0 的補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AL2_A1": 'AL2 與 A1（`round17_research` 第 1 版的 `HYPOTHESES["A1"]`）每個事件日名單的重疊比例：'
    "A1 取 T（含）以前最近一次 A1 事件日（`round14_research.quarter_events`，A1 的起日 2014-05-15 起）的前 20 名"
    "（`round18_research.a1_names`，排法同 `round17_research.plan_a1`）；"
    "|AL2 的名單 ∩ A1 的名單| ÷ AL2 當天的名單檔數；AL2 或 A1 沒有名單的事件日不計入平均。"
    "現增認購會記成增加股數，和 A1（淨增發）有關。只列出、不判定",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 "
    "`dir_net_buy` 缺值的檔次，另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "listed": "每次調倉的檔數與平均投入比例：`dir_net_buy` > 0 的檔數是取前 20 名之前，名單檔數是取前 20 名之後，"
    "投入比例是買進那天（T+1）收盤時部位占淨值的比例；名單裡上市、上櫃的檔數以標的所屬交易所（`instruments.exchange`）數",
    "june": "6 月與其他月：m 是 6 月的事件日與其他事件日，各自 `dir_net_buy` > 0 的檔數合計與每個事件日的平均"
    "（只看檔數，看董監改選的影響）。只列出、不判定",
    "months": "沒有事件日與不調倉的月份：任一市場的 m 月在表裡沒有列（附兩市在 `ingestion_runs` 的狀態）、"
    "兩市都有列但 `data_as_of` 之後沒有交易日（副本或段的最後一天以後），或 T 不晚於前一個事件日（不調倉）。只列出、不判定",
    "AL2_survivor": "- 存活者偏差（AL2）：月報依當時名單產生；2008-07、2013-07、2018-07 對照研究 DB 當月有日線的普通股，"
    "沒有列的上市 0／1／1、上櫃 4／1／0 檔，全部是當月下市或轉板，之後下市的幾乎都有列；上市 TDR 不在表裡，照第 4 點缺值。"
    "不另列對照基準；依年的下市、轉板股缺值檔次在 `AL2/summary.md` 的「依年的下市、轉板股」",
}
PICK_FIELDS = {
    "AL2": ("month", "dir_net_buy", "director_increase", "director_decrease",
            "shares_issued", "market"),
}  # fmt: skip
COVERAGE_KEYS = {"AL2": MISSING_ORDER}
MONTH_KINDS = {
    "no_file": "沒有事件日（任一市場沒有列）",
    "no_session": "沒有事件日（`data_as_of` 之後沒有交易日）",
    "not_later": "不調倉（T 不晚於前一個事件日）",
}


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "delisted_statuses": list(DELISTED_STATUSES),
        # the account (explore_research.simulate_events, X7's) with its tool
        "simulate_events": [ex.VERSION, ex.definitions_sha256()],
        "events": {
            "markets": list(MARKETS),
            "rule": EVENT_DAY_RULE,
            "no_file": NO_FILE_RULE,
            "not_later": NOT_LATER_RULE,
            "start_month": START_MONTH,
        },
        "features": {
            "dir_net_buy": {
                "table": [HOLDINGS_TABLE, HOLDINGS_SOURCE],
                "fields": [INCREASE, DECREASE, ISSUED, MONTH, AS_OF, MARKET],
                "read": READ_RULE,
                "formula": DIR_NET_BUY,
                "issued_min": ISSUED_MIN,
                "missing": [list(MISSING_ORDER), FIELDS_RULE],
                "exright": [EXRIGHT_RULE, DIVIDEND_MIN],
                # round17_research.load_stock_dividends: its tool
                "dividends": [r17.VERSION, r17.definitions_sha256()],
                "buy_min": BUY_MIN,
                "runs": [RUN_TYPE, RUN_FEED, RUN_KEY],
            },
            "overlaps": {
                # A1's list: round17_research 第 1 版, ranked by
                # round18_research.a1_names on A1's event days
                A1: [r17.HYPOTHESES[A1], r17.VERSION, r17.definitions_sha256()],
                "a1_names": [r18.VERSION, r18.definitions_sha256()],
                "a1_events": [r14.VERSION, r14.definitions_sha256()],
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
        # the wording of the months listed (report only, hashed so the static
        # check of #945 needs no exemption)
        "month_kinds": MONTH_KINDS,
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the definition,
    AL2's table, source, fields, event days, formula, missing rules and
    their order, the stock dividends' rule and tool, only > 0, N, the order,
    the start, the account with its tool's hash, A1's list with its tools'
    hashes, the overlap's tool, the segments, the costs).  A changed tool
    needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Holding:
    """One ``insider_holdings_monthly`` row of IRB110 (None when NULL)."""

    month: date
    increase: int | None
    decrease: int | None
    issued: int | None
    market: str
    as_of: date


@dataclass(frozen=True, slots=True)
class MonthFile:
    """The rows of one market and month: their ``data_as_of`` range, count."""

    first_as_of: date
    as_of: date  # the latest
    rows: int


has_table = r23.has_table


def _month(text: str) -> date:
    day = date.fromisoformat(text)
    return date(day.year, day.month, 1)


def load_holdings(
    db: Path, series: dict[int, lib.Series], end: date
) -> dict[int, dict[date, Holding]]:
    """AL2 第 1、3 點: the IRB110 rows of months ``START_MONTH`` .. ``end``
    made by ``end`` (``data_as_of`` ≤ ``end``), by instrument and month; no
    table, none."""

    if not has_table(db, HOLDINGS_TABLE):
        return {}
    out: dict[int, dict[date, Holding]] = defaultdict(dict)
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, {MONTH}, {INCREASE}, {DECREASE}, {ISSUED}, "
            f"{MARKET}, {AS_OF} from {HOLDINGS_TABLE} where source = ? "
            f"and {MONTH} >= ? and {MONTH} <= ? and {AS_OF} <= ?",
            (HOLDINGS_SOURCE, START_MONTH.isoformat(), end.isoformat(),
             end.isoformat()),
        )  # fmt: skip
        for instrument_id, month, up, down, issued, market, as_of in rows:
            if instrument_id not in series:
                continue
            m = _month(month)
            out[instrument_id][m] = Holding(
                m, up, down, issued, market, date.fromisoformat(as_of)
            )
    finally:
        con.close()
    return dict(out)


def load_files(db: Path, end: date) -> dict[tuple[str, date], MonthFile]:
    """AL2 第 2 點: each market and month ≤ ``end`` with a row, its
    ``data_as_of`` range and its rows (dates and counts only).  A file made
    after ``end`` is read too, only to tell its month has no event day in
    the segment (``no_session``); with ``data_as_of <= end`` it would read as
    no file (``no_file``) and as a success run without a row."""

    if not has_table(db, HOLDINGS_TABLE):
        return {}
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select {MARKET}, {MONTH}, min({AS_OF}), max({AS_OF}), count(*) "
            f"from {HOLDINGS_TABLE} where source = ? and {MONTH} <= ? "
            f"group by {MARKET}, {MONTH}",
            (HOLDINGS_SOURCE, end.isoformat()),
        )
        return {
            (market, _month(month)): MonthFile(
                date.fromisoformat(low), date.fromisoformat(high), count
            )
            for market, month, low, high, count in rows
        }
    finally:
        con.close()


def load_runs(db: Path, end: date) -> dict[tuple[str, date], str]:
    """The IRB110 backfill's ``ingestion_runs`` status by market and month
    ≤ ``end`` (``worker.insider_backfill``: one row a feed, market, month)."""

    con = lib.connect_read_only(db)
    out: dict[tuple[str, date], str] = {}
    prefix = RUN_KEY.format(feed=RUN_FEED, market="", period="")[:-1]
    try:
        for key, status in con.execute(
            "select request_key, status from ingestion_runs "
            "where run_type = ? and source = ? and request_key like ?",
            (RUN_TYPE, RUN_FEED, prefix + "%"),
        ):
            market, _sep, period = key[len(prefix) :].partition(":")
            try:
                month = date.fromisoformat(period + "-01")
            except ValueError:
                continue
            if month <= end:
                out[(market, month)] = status
    finally:
        con.close()
    return out


load_stock_dividends = r17.load_stock_dividends


def stock_dividend_months(rows: list[tuple[date, float | None]]) -> set[date]:
    """實作釋義「AL2 的除權」 (EXRIGHT_RULE): the months with a stock
    dividend's ex-right day."""

    return {
        date(day.year, day.month, 1)
        for day, ratio in rows
        if ratio is not None and ratio > DIVIDEND_MIN
    }


def _next_month(month: date) -> date:
    return date(month.year + month.month // 12, month.month % 12 + 1, 1)


def month_events(
    files: dict[tuple[str, date], MonthFile], sessions: list[date]
) -> tuple[list[tuple[int, date]], list[dict[str, Any]]]:
    """AL2 第 2 點, 實作釋義「AL2 的事件日」: (the event days (index of T,
    month m) by month, the months without one or not rebalanced)."""

    months = sorted({month for _market, month in files})
    events: list[tuple[int, date]] = []
    records: list[dict[str, Any]] = []
    if not months:
        return events, records
    latest: int | None = None
    month = months[0]
    while month <= months[-1]:
        present = {
            market: files[(market, month)].as_of
            for market in MARKETS
            if (market, month) in files
        }
        if len(present) < len(MARKETS):
            records.append(
                {
                    "month": month,
                    "kind": "no_file",
                    "markets": [m for m in MARKETS if m not in present],
                }
            )
        else:
            at = bisect_right(sessions, max(present.values()))
            if at >= len(sessions):
                records.append({"month": month, "kind": "no_session"})
            elif latest is not None and at <= latest:
                records.append(
                    {"month": month, "kind": "not_later", "signal_date": sessions[at],
                     "previous": sessions[latest]}
                )  # fmt: skip
            else:
                events.append((at, month))
                latest = at
        month = _next_month(month)
    return events, records


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes), AL2's rows
    and files, the backfill's runs, the stock dividends, A1's statements
    (``round17_research``'s context, the same base) and the instruments'
    status.  One panel."""

    base: ex.Context
    holdings: dict[int, dict[date, Holding]] = field(default_factory=dict)
    files: dict[tuple[str, date], MonthFile] = field(default_factory=dict)
    runs: dict[tuple[str, date], str] = field(default_factory=dict)
    dividends: dict[int, list[tuple[date, float | None]]] = field(default_factory=dict)
    share_statements: dict[int, list[r17.ShareStatement]] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    a1: r17.Context | None = None
    exrights: dict[int, set[date]] = field(default_factory=dict)
    a1_lists: dict[int, set[int]] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    _events: tuple | None = None

    def __post_init__(self) -> None:
        if self.a1 is None:
            self.a1 = r17.Context(
                self.base, self.share_statements, self.dividends, self.statuses
            )
        if not self.exrights:
            self.exrights = {
                instrument_id: months
                for instrument_id, rows in self.dividends.items()
                if (months := stock_dividend_months(rows))
            }

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)

    @property
    def events(self) -> tuple[list[tuple[int, date]], list[dict[str, Any]]]:
        if self._events is None:
            self._events = month_events(self.files, self.panel.sessions)
        return self._events


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel, AL2's rows and files, the runs, the stock dividends, A1's
    statements and the statuses to ``end``; nothing after ``end`` is read but
    the ``data_as_of`` and counts of a month ≤ ``end`` whose file was made
    after ``end`` (``load_files``: only that month has no event day)."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    series = base.market.panel.series
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    holdings = load_holdings(db, series, end)
    files = load_files(db, end)
    runs = load_runs(db, end)
    holding_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    dividends = load_stock_dividends(db, series, end)
    statuses = r15.load_statuses(db)
    dividend_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    share_statements = r17.load_share_statements(db, series, end)
    return Context(
        base,
        holdings,
        files,
        runs,
        dividends,
        share_statements,
        statuses,
        tables={HOLDINGS_TABLE: has_table(db, HOLDINGS_TABLE)},
        load_seconds={
            "panel": panel_seconds,
            "holdings": holding_seconds,
            "dividends": dividend_seconds,
            "a1_statements": time.monotonic() - t0,
        },
    )


# --- AL2: dir_net_buy -------------------------------------------------------------


@dataclass(frozen=True)
class NetBuy:
    value: float | None
    reason: str | None = None  # "rows", "fields", "exright" or None
    row: Holding | None = None


def dir_net_buy(ctx: Context, item: lib.Series, day: date, month: date) -> NetBuy:
    """AL2 第 3、4 點 on T (``day``) for month ``month``."""

    row = ctx.holdings.get(item.instrument_id, {}).get(month)
    if row is None or row.as_of >= day:
        return NetBuy(None, "rows")
    if (
        row.increase is None
        or row.decrease is None
        or row.issued is None
        or row.issued <= ISSUED_MIN
    ):
        return NetBuy(None, "fields", row)
    if month in ctx.exrights.get(item.instrument_id, ()):
        return NetBuy(None, "exright", row)
    return NetBuy((row.increase - row.decrease) / row.issued, None, row)


# --- the plans --------------------------------------------------------------------


def segment_window(
    sessions: list[date],
    events: list[tuple[int, date]],
    segment: str,
    spec: dict[str, Any],
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None: the
    session after the first event day in the segment from the start month on
    (as X7's)."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    base = 0 if first_day is None else max(bisect_left(sessions, first_day), 1) - 1
    found = [at for at, month in events if month >= spec["start"][1] and at >= base]
    if not found:
        return None
    first = found[0] + 1
    return (first, last) if first <= last else None


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    signal_days: int = 0
    event_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    rebalances: list[dict[str, Any]] = field(default_factory=list)
    months: list[dict[str, Any]] = field(default_factory=list)


_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_timed = r23._timed
delisted_by_year = r23.delisted_by_year


def _gone(ctx: Context, members, missing: set[int]) -> tuple[int, int]:
    """(the members whose status is in this module's DELISTED_STATUSES, those
    with ``dir_net_buy`` missing): ``round23_research._gone`` on the constant
    hashed here (as ``round26_research._gone``)."""

    gone = gone_missing = 0
    for item, _k in members:
        if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
            gone += 1
            gone_missing += item.instrument_id in missing
    return gone, gone_missing


def a1_days(sessions: list[date]) -> list[tuple[int, date]]:
    """A1's event days (``round14_research.quarter_events`` from A1's start,
    as ``round17_research.segment_window``)."""

    start = ex.start_index(sessions, r17.HYPOTHESES[A1]["start"])
    if start is None:
        return []
    return [(at, q) for at, q in r14.quarter_events(sessions) if at >= start]


def a1_list(
    ctx: Context, at: int, days: list[tuple[int, date]]
) -> tuple[date | None, set[int]]:
    """(A1's latest event day on or before session ``at``, its list): the
    population of that day ranked by ``round18_research.a1_names``; none
    before A1's first event day."""

    found = bisect_right([a for a, _q in days], at) - 1
    if found < 0:
        return None, set()
    a1_at, quarter = days[found]
    day = ctx.panel.sessions[a1_at]
    if a1_at not in ctx.a1_lists:
        members = _timed(
            ctx, "a1_members", lambda: lib.universe(ctx.panel, day, MIN_LOTS)
        )
        ctx.a1_lists[a1_at] = r18.a1_names(ctx, day, members, quarter)
    return day, ctx.a1_lists[a1_at]


def _exchange(ctx: Context, instrument_id: int) -> str:
    return ctx.panel.symbols.get(instrument_id, ("", "", ""))[0]


def plan_events(ctx: Context, name: str, first: int, last: int, keep_rows=True) -> Plan:
    """AL2 第 2～5、9 點: the event days of the segment, ``dir_net_buy`` > 0
    in T's population high first, 20, held to the next event day (X7); the
    listed counts and A1's latest list."""

    spec = HYPOTHESES[name]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={f"{name}_{A1}": {}})
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    every, records = ctx.events
    following = {at: nxt for (at, _m), (nxt, _n) in zip(every, every[1:])}
    a1_events = a1_days(sessions)
    first_month = None
    for at, month in every:
        if not first - 1 <= at <= last - 1 or month < spec["start"][1]:
            continue
        first_month = first_month or month
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        year = _year(out.coverage, day, len(members))
        out.signal_days += 1
        out.event_days += 1
        t0 = time.perf_counter()
        rows, reasons, nulls = [], Counter(), Counter()
        for item, _k in members:
            got = dir_net_buy(ctx, item, day, month)
            reasons[got.reason] += 1
            if got.reason == "fields":
                row = got.row
                nulls["increase_null"] += row.increase is None
                nulls["decrease_null"] += row.decrease is None
                nulls["issued_null"] += row.issued is None
                nulls["issued_low"] += (
                    row.issued is not None and row.issued <= ISSUED_MIN
                )
            rows.append((item, got, pr.tie_break(day, item.instrument_id)))
        ctx.seconds[feature] += time.perf_counter() - t0
        listed = [
            row for row in rows if row[1].value is not None and row[1].value > BUY_MIN
        ]
        listed.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = listed[:top]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        names = [item.instrument_id for item, _g, _t in chosen]
        markets = Counter(_exchange(ctx, i) for i in names)
        event = {
            "signal_date": day.isoformat(),
            "month": month.isoformat()[:7],
            **{
                f"as_of_{market}": ctx.files[(market, month)].as_of.isoformat()
                for market in MARKETS
            },
            "members": len(members),
            "valued": reasons[None],
            "positive": len(listed),
            "zero": sum(1 for _i, got, _t in rows if got.value == 0),
            "negative": sum(
                1 for _i, got, _t in rows if got.value is not None and got.value < 0
            ),
            **{key: reasons[key] for key in COVERAGE_KEYS[name]},
            **{key: nulls[key] for key in
               ("increase_null", "decrease_null", "issued_null", "issued_low")},
            "names": len(chosen),
            "twse": markets["TWSE"],
            "tpex": markets["TPEx"],
            "delisted": gone,
            "delisted_missing": gone_missing,
        }  # fmt: skip
        for key in ("valued", "positive", "delisted", "delisted_missing"):
            _add(year, key, event[key])
        year.setdefault("events", []).append(event)
        a1_day, a1_names = _timed(ctx, "a1_list", lambda: a1_list(ctx, at, a1_events))
        if not keep_rows:
            continue
        share = r10.overlap_share(names, a1_names)
        if share is not None:
            out.overlap[f"{name}_{A1}"].setdefault(str(day.year), []).append(share)
        out.rebalances.append(
            {**event, "a1_date": a1_day.isoformat() if a1_day else None,
             "overlap": {A1: share}}
        )  # fmt: skip
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _ in members]
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        for place, (item, got, tie) in enumerate(chosen, 1):
            row = got.row
            values = {"month": month.isoformat()[:7], "dir_net_buy": got.value,
                      "director_increase": row.increase,
                      "director_decrease": row.decrease, "shares_issued": row.issued,
                      "market": row.market}  # fmt: skip
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    if first_month is not None:
        out.months = [
            month_record(ctx, record)
            for record in records
            if record["month"] >= first_month
        ]
    return out


def month_record(ctx: Context, record: dict[str, Any]) -> dict[str, Any]:
    """A month without an event day or not rebalanced, with both markets'
    ``ingestion_runs`` status and rows (``--coverage-only`` and summary)."""

    month = record["month"]
    out = {"month": month.isoformat()[:7], "kind": record["kind"]}
    for market in MARKETS:
        found = ctx.files.get((market, month))
        out[f"rows_{market}"] = found.rows if found else 0
        out[f"as_of_{market}"] = found.as_of.isoformat() if found else None
        out[f"run_{market}"] = ctx.runs.get((market, month))
    for key in ("signal_date", "previous"):
        if key in record:
            out[key] = record[key].isoformat()
    return out


def june_counts(events: list[dict[str, Any]]) -> dict[str, Any]:
    """第 9 點, #1157 決定第 3 點: ``dir_net_buy`` > 0 counts of m = June and
    of the other months (counts only)."""

    out = {}
    for key, part in (
        ("june", [e for e in events if e["month"].endswith("-06")]),
        ("other", [e for e in events if not e["month"].endswith("-06")]),
    ):
        total = sum(e["positive"] for e in part)
        out[key] = {
            "events": len(part),
            "positive": total,
            "mean": total / len(part) if part else None,
        }
    return out


def success_without_rows(ctx: Context, first_month: date | None) -> list[str]:
    """The markets and months whose run is ``success`` with no row of the
    table (#1133 expects none)."""

    return [
        f"{market}:{month.isoformat()[:7]}"
        for (market, month), status in sorted(ctx.runs.items(), key=lambda kv: kv[0][1])
        if status == "success"
        and (market, month) not in ctx.files
        and (first_month is None or month >= first_month)
    ]


def null_ratio_rows(ctx: Context) -> dict[str, int]:
    """The ``corporate_actions`` rows with ``stock_dividend_ratio`` NULL, by
    year of ``action_date`` (instruments in the panel)."""

    out: Counter = Counter()
    for rows in ctx.dividends.values():
        for day, ratio in rows:
            if ratio is None:
                out[str(day.year)] += 1
    return dict(sorted(out.items()))


overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
_window_facts = r5._window_facts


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
    """(the hypothesis, the population): X7's account, the same event days."""

    spec = HYPOTHESES[name]
    mine = ex.simulate_events(
        planned.picks, planned.dues, ctx.quote, first, last, spec["top"]
    )
    population = ex.simulate_events(
        planned.population, planned.dues, ctx.quote, first, last, None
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
    """AL2 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window = segment_window(sessions, ctx.events[0], segment, spec)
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
    planned = plan_events(ctx, name, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result["coverage"] = planned.coverage
    result["delisted"] = delisted_by_year(planned.coverage)
    events = [e for row in planned.coverage.values() for e in row.get("events", [])]
    result["june"] = june_counts(events)
    result["months"] = planned.months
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
    for event in planned.rebalances:
        s = sessions.index(date.fromisoformat(event["signal_date"])) + 1
        event["invested"] = mine.invested[s - first] if s <= last else None
    result["rebalances"] = planned.rebalances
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
    """Each event day, then the delisted or transferred members by year."""

    head = ["事件日", "m", "上市 `data_as_of`", "上櫃 `data_as_of`", "母體檔次",
            "有 `dir_net_buy`", "> 0", "＝ 0", "< 0", "沒有列", "NULL 或發行總額 ≤ 0",
            "（增加 NULL）", "（減少 NULL）", "（發行總額 NULL）", "（發行總額 ≤ 0）",
            "m 月除權", "缺值比例", "名單檔數", "上市", "上櫃",
            "母體裡的下市、轉板股", "（其中缺值）"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | --- | --- | " + " | ".join("---:" for _ in head[4:]) + " |",
    ]
    for _year_, row in sorted(coverage.items()):
        for e in row.get("events", []):
            missing = e["members"] - e["valued"]
            cells = [e["signal_date"], e["month"], e["as_of_sii"], e["as_of_otc"],
                     *(f"{e[k]:,}" for k in ("members", "valued", "positive", "zero",
                                             "negative", "rows", "fields",
                                             "increase_null", "decrease_null",
                                             "issued_null", "issued_low", "exright")),
                     _share(missing, e["members"]),
                     *(f"{e[k]:,}" for k in ("names", "twse", "tpex", "delisted",
                                             "delisted_missing"))]  # fmt: skip
            lines.append("| " + " | ".join(cells) + " |")
    return lines


def delisted_lines(name: str, rows: dict[str, Any]) -> list[str]:
    feature = HYPOTHESES[name]["keys"][0][0]
    lines = [
        f"| 年 | 事件日 | 母體檔次 | `{feature}` 缺值的檔次 | 母體裡的下市、轉板股檔次 "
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


def june_lines(june: dict[str, Any]) -> list[str]:
    labels = {"june": "m 是 6 月", "other": "其他月"}
    return [
        "| 月份 | 事件日 | `dir_net_buy` > 0 的檔數合計 | 每個事件日平均 |",
        "| --- | ---: | ---: | ---: |",
        *(
            f"| {labels[key]} | {row['events']:,} | {row['positive']:,} "
            f"| {lib.num(row['mean'], 1)} |"
            for key, row in june.items()
        ),
    ]


def month_lines(months: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| m | 情況 | 上市列數 | 上市 `ingestion_runs` | 上櫃列數 | 上櫃 `ingestion_runs` "
        "| 算出的 T | 前一個事件日 |",
        "| --- | --- | ---: | --- | ---: | --- | --- | --- |",
    ]
    for row in months:
        lines.append(
            f"| {row['month']} | {MONTH_KINDS[row['kind']]} | {row['rows_sii']:,} "
            f"| {row['run_sii'] or '沒有'} | {row['rows_otc']:,} | {row['run_otc'] or '沒有'} "
            f"| {row.get('signal_date', '—')} | {row.get('previous', '—')} |"
        )
    if not months:
        lines.append("| — | 沒有 | — | — | — | — | — | — |")
    return lines


def _head_lines(
    result: dict[str, Any], header: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    name = result["hypothesis"]
    segment = SEGMENT_NAMES[result["segment"]]
    window = result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    lines = [
        f"# {name} {segment}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE[f"{name}_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一個事件日",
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


def _rebalance_lines(name: str, rebalances: list[dict[str, Any]]) -> list[str]:
    lines = [
        f"## 每次調倉（{name} 第 9 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["listed"] + "。",
        "",
        "| 事件日 | m | 母體檔次 | `dir_net_buy` > 0 | 名單檔數 | 上市 | 上櫃 | 投入比例 "
        "| A1 的事件日 | 和 A1 的重疊 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |",
        *(
            f"| {e['signal_date']} | {e['month']} | {e['members']:,} | {e['positive']:,} "
            f"| {e['names']:,} | {e['twse']:,} | {e['tpex']:,} "
            f"| {_pct(e.get('invested'), 1)} | {e.get('a1_date') or '—'} "
            f"| {_pct(e['overlap'][A1], 1)} |"
            for e in rebalances
        ),
    ]
    invested = [e["invested"] for e in rebalances if e.get("invested") is not None]
    names = [e["names"] for e in rebalances]
    lines += [
        "",
        f"平均每次調倉 {lib.num(statistics.fmean(names), 1)} 檔、平均投入比例 "
        f"{_pct(statistics.fmean(invested) if invested else None, 1)}"
        "（和 A1 的重疊見下）。",
        "",
    ]
    return lines


def _listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    lines = []
    if result.get("june"):
        lines += [
            f"## 6 月與其他月（{name} 第 9 點、#1157 決定第 3 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["june"] + "。",
            "",
            *june_lines(result["june"]),
            "",
        ]
    if "months" in result:
        lines += [
            f"## 沒有事件日與不調倉的月份（{name} 第 2 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["months"] + "。",
            "",
            *month_lines(result["months"]),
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
    if result.get("rebalances"):
        lines += _rebalance_lines(name, result["rebalances"])
    key = f"{name}_{A1}"
    if key in result.get("overlap", {}):
        lines += _yearly_lines(
            f"## 和 A1 的重疊（{name} 第 9 點）",
            OVERLAP_NOTE[key],
            result["overlap"][key],
            lambda v: _pct(v, 1),
        )
    lines += _listed_lines(name, result)
    if result.get("delisted"):
        lines += [
            f"## 依年的下市、轉板股（{name} 第 9 點，只列出、不判定）",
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
        **public(result),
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
    part = (result.get("overlap") or {}).get(f"{result['hypothesis']}_{A1}")
    if part is not None:
        row["overlap_a1"] = {k: part[k] for k in ("days", "mean")}
    if result.get("rebalances"):
        row["names"] = statistics.fmean(e["names"] for e in result["rebalances"])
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
        f"# 新策略探索 第 {report['round']} 輪 {stage}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE["AL2_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第二十八輪：AL1、AL2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AL2 是 X7 的事件日帳戶（`explore_research.simulate_events`），"
        "事件日是兩市 m 月 IRB110 的 `data_as_of` 都 < T 的第一個交易日；日數是有淨值的交易日",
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
            listed.append(
                f"- {name} 每次調倉的名單檔數：平均 {lib.num(row['names'], 1)}"
            )
        part = row.get("overlap_a1")
        if part:
            listed.append(
                f"- {name} 和 A1 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個事件日）"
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
    "- 缺值比例的分母是母體檔次（每個事件日的母體）；每個事件日都數；不跑模擬、不算報酬",
    f"- AL2：{DEGENERATE['AL2']}。每個事件日一列；「（增加 NULL）」「（減少 NULL）」「（發行總額 NULL）」「（發行總額 ≤ 0）」"
    "是「NULL 或發行總額 ≤ 0」裡各欄的檔數（一檔可以同時算進幾欄）；`a1_list`、`a1_members`、`a1_order` 是同一個 T "
    "取 A1 最近一次名單的時間（含那天的母體與排序），`--coverage-only` 不算重疊比例，各段的 `summary.md` 才列",
    "- 「6 月與其他月」：" + OVERLAP_NOTE["june"],
    "- 「沒有事件日與不調倉的月份」：" + OVERLAP_NOTE["months"],
    "- 「依年的下市、轉板股」：" + OVERLAP_NOTE["delisted"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AL2 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有（沒有事件日）'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、`insider_holdings_monthly` 與 `ingestion_runs` "
        f"{load_seconds.get('holdings', 0):.0f} 秒、`corporate_actions` 與標的狀態 "
        f"{load_seconds.get('dividends', 0):.0f} 秒、A1 的季報 {load_seconds.get('a1_statements', 0):.0f} 秒），"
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
        success = row.get("success_without_rows", [])
        nulls = row.get("null_ratio_rows", {})
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            *coverage_lines(name, row["coverage"]),
            "",
            "6 月與其他月：",
            "",
            *june_lines(row["june"]),
            "",
            "沒有事件日與不調倉的月份：",
            "",
            *month_lines(row["months"]),
            "",
            "`ingestion_runs` 是 `success` 但表裡那個市場、那個月沒有任何列的："
            + ("、".join(success) if success else "沒有")
            + f"（{len(success)} 筆）。",
            "",
            "`corporate_actions` 裡 `stock_dividend_ratio` 是 NULL 的列（依 `action_date` 的年，panel 裡的標的）："
            + (
                "、".join(f"{year} 年 {count:,}" for year, count in nulls.items())
                or "沒有"
            )
            + f"（共 {sum(nulls.values()):,} 筆）。",
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(name, row["delisted"]),
            "",
        ]
    lines += [
        "有明顯斷點或缺值比例異常的年份或事件日（含增加、減少股數或發行總額是 NULL 的比例）、某個事件日母體裡 "
        "`dir_net_buy` > 0 的檔數不到 20，或下市、轉板股的缺值比例明顯高於現存股時，先在工具單提問、不跑探索段。",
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
        "engines": {"explore_research": "simulate_events"},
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
        start = HYPOTHESES[name]["start"][1]
        row = {
            "window": result["window"],
            "coverage": result.get("coverage", {}),
            "delisted": result.get("delisted", {}),
            "june": result.get("june", june_counts([])),
            "months": result.get("months", []),
            "success_without_rows": success_without_rows(ctx, start),
            "null_ratio_rows": null_ratio_rows(ctx),
            "seconds": result.get("seconds", {}),
        }
        hypotheses[name] = row
        progress(f"{name} coverage ({row['seconds'].get('plan', 0.0):.1f}s)")
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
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
        report["hypotheses"][name] = {
            **_row(result),
            "coverage": result.get("coverage"),
        }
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
    """The exploration and the validation need ``insider_holdings_monthly``:
    without it there is no event day."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第二十八輪「需要的資料」)"
        for name in (HOLDINGS_TABLE,)
        if not has_table(db, name)
    ]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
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
        help="exploration (required, not with --coverage-only): AL2; each runs "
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
    command = f"python tools/research/{TOOL}.py " + " ".join(argv)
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
