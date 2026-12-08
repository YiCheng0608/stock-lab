"""Round 41 of the new-strategy exploration: BB1 (#1394).

docs/spec/evidence.md 第四十一輪：BB1 and 第四十一輪實作釋義: the hypothesis
was registered (commit ``0492eade``, #1392, decision 7512462275) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round40_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BB1 is a daily list on
K accounts (``portfolio_research.simulate``, N = 10, K = 20, as round 1); the
population (``evidence_lib.universe``), the loading
(``explore_research.load_context``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), the corporate actions (``research_report.load_actions``, as W3),
``explore_judge``, the gate, the ledgers and the ledger's write check are
imported.  B1's list (第 7 點) is ``round9_research.rank`` (第 1 版的
``HYPOTHESES["B1"]``), ``short_margin_ratio`` B1's own; X6's list is
``explore_research._rank`` (第 2 版的 ``HYPOTHESES["X6"]``), both on the same
T.  New here are only the reading of ``stock_futures_daily``, the contract of
a day, ``basis_5``, the dividend exclusions and the listed parts (第 7 點,
with the sub-population).

Each signal date T (after its close, only T's data and before):

- BB1: the stocks of T's population with a ``XXF`` contract on the latest
  ``trade_date`` < T, not excluded for a dividend (an ex-date in (T − 365,
  the near month's last trading day − 365] or in T−5 .. T−1), ranked by
  ``basis_5`` (the mean over T−5 .. T−1 of the near-month close ÷ the raw
  close − 1, at least 3 days) high first, ties by sha256(<T>:<instrument_id>);
  the first 10, 1/10 of T's account each, held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.452 (90 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, names, dates and fills of the
exploration and the validation and the time of the parts, no return at all.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import re
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round9_research as r9  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402

VERSION = 1
DESIGN = "1394"
TOOL = "round41_research"
REGISTRATION_COMMIT = "0492eade"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1392#issuecomment-7512462275"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 10 點: the common segments (explore_research.SEGMENTS)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (explore_research.segment_window): the exploration's "
    "signal dates from START, a later segment's from the session before its "
    "first day; each segment reads the bars and the futures to its last day "
    "(included) only; basis_5's T−5 .. T−1 and the corporate actions a year "
    "before may be before the segment"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十一輪 門檻: 1 − Φ(z) = 0.025 ÷ 90, z = 3.4524, 3.452 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.452
ROUND = 41
ROUND_SIZE = 1
# the 89 of round 40's paragraph and BB1
CUMULATIVE = 90
# Every segment reads the copy from its start, as round39_research: the
# population's volume, X6's turnover_60 and the actions a year before T.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars, the turnovers, "
    "the chips, the corporate actions (research_report.load_actions) and the "
    "stock_futures_daily rows with trade_date ≤ the last day"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "futures_population"
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, as round37_research 第 3 版 and round39_research
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION; "
    "nothing else of the loading changes; basis_5 uses the raw (unadjusted) "
    "close of the bar (Market.raw), not the adjusted one"
)

# 第 2 點: the table and its fields
FUTURES_TABLE = "stock_futures_daily"
FUTURES_FIELDS = ("trade_date", "contract", "instrument_id", "near_month", "close",
                  "open_interest")  # fmt: skip
STANDARD = r"^[A-Z]{2}F$"  # XXF: two letters and F (standard and mini)
ADJUSTED = r"^[A-Z]{2}[0-9]$"  # XX#: an adjusted contract, not used (listed)
CONTRACT_RULE = (
    "only contracts matching STANDARD; ADJUSTED ones and rows with "
    "instrument_id NULL are not used (counted apart); other codes not read "
    "into a basis"
)
AVAILABLE_RULE = (
    "signal date T uses only rows with trade_date < T; T−1 is the latest "
    "trade_date < T of the table"
)
CHOICE_RULE = (
    "two or more XXF rows of one instrument on one trade_date: the largest "
    "open_interest (NULL below any number), equal ones the smaller contract "
    "code; the chosen row's near-month close is the day's"
)
# 第 3 點: basis_5
BASIS_DAYS = 5
BASIS_MIN_DAYS = 3
BASIS = "close / raw_close - 1"
BASIS_RULE = (
    "the mean of BASIS over the BASIS_DAYS market sessions before T "
    "(Panel.sessions, not the stock's own bars); a day is not counted when "
    "the instrument has no chosen XXF row that day, its close is NULL or ≤ 0, "
    "the stock has no bar or a suspended bar that day, or the raw close is "
    "not > 0; fewer than BASIS_MIN_DAYS counted days: missing (not eligible)"
)
ELIGIBLE_RULE = (
    "a member of T's population (evidence_lib.universe(panel, T, MIN_LOTS)) "
    "with an XXF row on T−1, basis_5 not missing and neither dividend "
    "exclusion; T−1 without any XXF row of it: not eligible"
)
# 第 4 點 and 實作釋義: the dividend exclusions
YEAR_DAYS = 365
EXPIRY_WEEKDAY = 2  # Wednesday
EXPIRY_WEEK = 3  # the third one of the month
LAST_DAY_RULE = (
    "the near month M of the instrument's T−1 row: the last trade_date of the "
    "table (as read, to the segment's last day) with near_month = M; when that "
    "is the table's last trade_date (the data's tail), M's third Wednesday, "
    "not a session: the first session after it (after the panel's last "
    "session: the Wednesday itself)"
)
ACTION_RULE = (
    "corporate_actions rows (research_report.load_actions) whose "
    "cash_dividend or stock_dividend_ratio is > 0; a row with only a split or "
    "a capital reduction is not one; calendar days"
)
EXCLUDE_YEAR = "an action_date in (T - YEAR_DAYS, last_day(M) - YEAR_DAYS]"
EXCLUDE_RECENT = "an action_date in [T−BASIS_DAYS, T−1] (market sessions' dates)"
ORDER = (
    "basis_5 high first, ties by sha256(<T>:<instrument_id>) "
    "(portfolio_research.ranking_key, tie_break); both exchanges in one list"
)
# 第 5 點
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 10 is 1/10 of T's account's cash; fewer than 10 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20)"
)
SUBSET_RULE = (
    "listed only: the same engine (K = 20) every signal date buys all of T's "
    "eligible members of the population, 1/n each"
)
# 第 9 點
START = date(2014, 5, 9)
# 第 7 點: the listed parts
EXCHANGES = ("TWSE", "TPEx")
ETF_TYPE = "etf"
PERCENTILES = (0.1, 0.5, 0.9)
B1 = "B1"
X6 = "X6"
# 範圍第 4 項: the questions before the exploration
FEW_NAMES = 10  # a year whose p50 is below 10 asks
LISTED_RULES = {
    "days": (
        "by T's year: the XXF instruments on T−1 (TWSE and TPEx stock／ipo, "
        "ETF, other), those with two or more XXF rows, the members of the "
        "population with an XXF row on T−1, those with basis_5 missing, "
        "excluded by the year before, excluded by T−5 .. T−1 (each counted "
        "apart), the eligible, the listed, the filled; the rows of the "
        "trade_dates read (ADJUSTED rows, XXF rows with instrument_id NULL)"
    ),
    "counts": (
        "by T's year and month: each signal date's eligible names in T's "
        "population, the 10th／50th／90th percentiles (the smallest count "
        "whose share of the days at or below it is at least 10／50／90 %) and "
        "the share of the days with 10 or fewer"
    ),
    "subset": SUBSET_RULE,
    "b1": (
        "|BB1's list ∩ B1's first 20| / BB1's names, B1's list being "
        "round9_research.rank (HYPOTHESES['B1'] 第 1 版) on the same T and "
        "population; a T with no BB1 list, before B1's start or whose B1 list "
        "is empty not in the share (days apart); the mean short_margin_ratio "
        "of BB1's names with a value, then over the days"
    ),
    "x6": (
        "|BB1's list ∩ X6's first 10| / BB1's names, X6's list being "
        "explore_research._rank (HYPOTHESES['X6'] 第 2 版) on the same T and "
        "population; a T with no BB1 list, before X6's start or whose X6 list "
        "is empty not in the share (days apart)"
    ),
    "held": (
        "BB1's (T, name) with an action of ACTION_RULE dated in (the buy "
        "session, the K-th session] (capped at the segment's last session)"
    ),
    "invested": "the mean invested share and the unsold positions / the bought ones",
    "questions": (
        "--coverage-only: a year of the exploration or the validation whose "
        "p50 is below FEW_NAMES; a month whose p50 is 0; a signal date whose "
        "T−1 session has no futures row (the latest trade_date < T is older)"
    ),
}

# The registration (docs 第四十一輪：BB1), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BB1": {
        "engine": PORTFOLIO,
        "direction": "籌碼：股票期貨的基差",
        "label": "共同口徑母體裡、T 日看得到股票期貨、而且沒有被除權息排除的股票，"
        "依 `basis_5`（T−5～T−1 近月期貨收盤 ÷ 未還原收盤 − 1 的平均）大者先",
        "rule": "daily",
        "order": "basis_5 high first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population",
        "basis_days": BASIS_DAYS,
        "basis_min_days": BASIS_MIN_DAYS,
        "top": 10,
        "hold": 20,
        "start": ("date", START),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BB1": "① 期貨與現貨收盤差 15 分鐘，`basis_5` 含不同步的雜訊；"
    "② 除權息只用一年前的日子排除，今年新配的、改日子的排除不到，件數另列（名單裡持有期間實際除權息的件數）；"
    "③ 母體小（每天約 150～250 檔），名單集中在權值與熱門股；"
    "④ 期貨折價也可能反映放空需求（借券難時用期貨放空），和 B1 那一族分不乾淨，和 B1 的重疊與名單的平均券資比另列；"
    "⑤ 沒有找到股票期貨基差預測報酬的直接研究，依據是選擇權的同類研究與期貨價格發現；定義照摘要與索引頁，未讀全文。"
    "和前 89 個假設的關係：BB1 量的是期貨價格相對現貨的溢價，不是融資融券餘額、借券、法人買賣超或外資持股比率，"
    "機制是衍生性商品的價格發現；但期貨折價可能有一部分是放空需求，做多溢價高的一端可能接近 B1、AF4 那條軸的反方向，"
    "和 B1、X6 的重疊只列出、不判定",
}
# The degenerate cases as the code judges them (第四十一輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BB1": "`stock_futures_daily` 只用兩個字母＋`F` 的代號（`XXF`），兩個字母＋數字（`XX#`）的調整契約與 `instrument_id` 是空的列不用、列數另列；"
    "訊號日 T 只用 `trade_date` < T 的列，T−1 是表裡 `trade_date` < T 的最後一天；"
    "同一天同一檔 2 個以上 `XXF` 時取 `open_interest` 大的（NULL 比任何數小），同數取代號字母序小的；"
    "`basis_5` 是 T 之前 5 個全市場交易日（數 `Panel.sessions`）每天「選定契約的近月 `close` ÷ 未還原收盤 − 1」的平均，"
    "那天沒有這一檔的 `XXF` 列、近月 `close` 是 NULL 或 ≤ 0、這一檔沒有日線或停牌、未還原收盤不是 > 0 的不算，"
    "少於 3 天有值時缺值、不合格；T−1 沒有這一檔任何 `XXF` 列就不合格；"
    "近月最後交易日是 T−1 那列 `near_month` M 在表裡（讀到段末）的最後一個 `trade_date`，"
    "那一天就是表裡的最後一天時（資料尾端）取 M 月第三個星期三，不是交易日就取之後第一個交易日（在 panel 最後一天之後時取那個星期三本身）；"
    "除權息列是 `corporate_actions` 裡現金股利或配股任一 > 0 的列，只有分割或減資的不算，日期是日曆日；"
    "一年前區間（T − 365 日, 近月最後交易日 − 365 日］或 T−5～T−1 的交易日日期之間有除權息列的不合格（兩條各自計數）；"
    '依 `basis_5` 大者先、同值以 `sha256("<T>:<instrument_id>")`；T 日不在母體內的不入選；'
    "合格又在母體內的超過 10 檔取前 10 名，不足 10 檔的部分留現金，沒有合格的日子那份子帳戶留現金；"
    "名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BB1_survivor": "- 存活者偏差（BB1）：小。契約依當時列出，含之後下市的標的（`XXF` 對到的標的 `stock` `delisted` 30、"
    "`transferred` 2，`ipo` `delisted` 3）；對不到標的的代號沒有 `instrument_id`，不用、列數另列",
    "days": "依 T 的年列：T−1 有 `XXF` 的標的（上市、上櫃的股票，ETF，其他）、其中同日 2 個以上 `XXF` 的，"
    "母體內 T−1 有 `XXF` 的、其中 `basis_5` 缺值的、一年前區間有除權息排除的、T−5～T−1 有除權息排除的（兩條各自計數）、"
    "合格的、進名單的、有成交的件數；另列讀到的期貨列裡 `XX#` 的列數與 `instrument_id` 是空的 `XXF` 列數（依 `trade_date` 的年）。只列出、不判定",
    "counts": "每天合格、而且在母體內的檔數，依 T 的年與月列 p10／p50／p90（最小的檔數 x，使檔數 ≤ x 的天數至少占 10％／50％／90％）"
    "與只有 10 檔以下（N＝10，排序不起作用）的天數比例。只列出、不判定",
    "subset": "對有期貨的子母體的超額：子母體＝當天在母體內、合格的股票全部等權，同一引擎、K＝20。只列出、不判定",
    "BB1_B1": 'BB1 與 B1（`round9_research` 第 1 版的 `HYPOTHESES["B1"]`，同一個 T 算，`round9_research.rank` 的前 20 名）的重疊比例：'
    "|BB1 的名單 ∩ B1 的名單| ÷ BB1 當天的名單檔數；BB1 當天沒有名單、B1 的起日以前、B1 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "BB1_X6": 'BB1 與 X6（`explore_research` 第 2 版的 `HYPOTHESES["X6"]`，同一個 T 算，`explore_research._rank` 的前 10 名）的重疊比例：'
    "|BB1 的名單 ∩ X6 的名單| ÷ BB1 當天的名單檔數；BB1 當天沒有名單、X6 的起日以前、X6 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "margin": "名單的平均 `short_margin_ratio`（`round9_research.short_margin_ratio`）：每天名單裡有值的檔平均，再依 T 的年平均；"
    "名單裡都沒有值的日子另列。只列出、不判定",
    "held": "名單裡持有期間實際除權息的件數：BB1 名單的（T, 檔）裡，買進那天之後到第 20 個交易日（含，到段末為止）"
    "有除權息列（現金股利或配股 > 0）的件數。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "contract",
               "near_month", "basis_5", "basis_days", "eligible", "tie")  # fmt: skip
DAY_KEYS = ("futures_twse", "futures_tpex", "futures_etf", "futures_other",
            "multi", "candidates", "basis_missing", "excluded_year",
            "excluded_recent", "eligible", "listed", "list_days", "filled",
            "fill_days", "held_ex", "futures_gap")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "basis_5": {
                "table": FUTURES_TABLE,
                "fields": list(FUTURES_FIELDS),
                "contracts": [STANDARD, ADJUSTED, CONTRACT_RULE],
                "available": AVAILABLE_RULE,
                "choice": CHOICE_RULE,
                "basis": [BASIS_DAYS, BASIS_MIN_DAYS, BASIS, BASIS_RULE],
                "eligible": ELIGIBLE_RULE,
                "order": ORDER,
            },
            "exclusion": {
                "year_days": YEAR_DAYS,
                "expiry": [EXPIRY_WEEKDAY, EXPIRY_WEEK],
                "last_day": LAST_DAY_RULE,
                "actions": ACTION_RULE,
                "rules": [EXCLUDE_YEAR, EXCLUDE_RECENT],
                # the corporate actions as W3 reads them
                # (research_report.load_actions leaves these out)
                "loading": list(lib.research_report().PRODUCT_FACTOR_ACTIONS),
            },
            "account": {
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                # the population, the loading, the window and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [START, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "subset": [SUBSET, SUBSET_RULE],
                "exchanges": list(EXCHANGES),
                "etf": ETF_TYPE,
                "percentiles": list(PERCENTILES),
                "questions": FEW_NAMES,
                "day_keys": list(DAY_KEYS),
                # B1's list and short_margin_ratio with their tool:
                # round9_research 第 1 版 (rank, short_margin_ratio); X6's
                # list: explore_research 第 2 版 (_rank), in "explore" too
                B1: [r9.HYPOTHESES[B1], r9.VERSION, r9.definitions_sha256()],
                X6: [ex.HYPOTHESES[X6], ex.VERSION, ex.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
                "percentile": [r37.VERSION, r37.definitions_sha256()],
                "fillable": [r33.VERSION, r33.definitions_sha256()],
            },
        },
        "limit": [
            str(er.LIMIT_BEFORE_WIDENING),
            str(er.LIMIT_WIDENED_ON),
            str(er.LIMIT),
        ],  # exit_research.daily_limit by the bar's date (#922)
        "segments": SEGMENTS,
        "segment_rule": SEGMENT_RULE,
        "min_segment_days": MIN_SEGMENT_DAYS,
        "min_t": MIN_T,
        "validation_min_t": VALIDATION_MIN_T,
        "round": [ROUND, ROUND_SIZE, CUMULATIVE],
        "costs": [pr.SLIPPAGE, pr.FEE, pr.TAX],
        "min_lots": MIN_LOTS,
        "load_from": LOAD_FROM,
        "load": LOAD_RULE,
        # evidence.md 開頭「還原」: the stops in the adjusted prices
        "adjust": {
            "capital_reduction": CAPITAL_REDUCTION,
            "rule": ADJUST_RULE,
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the table, its
    fields and contracts, the time a row is known, the contract of a day,
    basis_5, the last trading day, the dividend exclusions and their actions,
    the order, the population, N, K, the weights, the benchmark, the start
    and the bar exclusions, the segments, the listed parts with B1's and
    X6's lists and their tools' hashes, the costs, the limits, the
    adjustment).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """The chosen XXF row of one instrument on one trade_date (CHOICE_RULE);
    ``count`` is how many XXF rows it had."""

    contract: str
    near_month: str
    close: float | None
    open_interest: int | None
    count: int


@dataclass
class Futures:
    """``stock_futures_daily`` to the segment's last day: the chosen XXF row
    of each (trade_date, instrument), the last trade_date of each near month
    and the rows not used, by the trade_date's year."""

    days: dict[date, dict[int, Row]] = field(default_factory=dict)
    dates: list[date] = field(default_factory=list)
    last_day: dict[str, date] = field(default_factory=dict)
    rows: dict[str, Counter] = field(default_factory=dict)

    @property
    def table_last(self) -> date | None:
        return self.dates[-1] if self.dates else None


has_table = r33.has_table
_STANDARD = re.compile(STANDARD)
_ADJUSTED = re.compile(ADJUSTED)


def _choice(rows: list[tuple[str, str, float | None, int | None]]) -> Row:
    """CHOICE_RULE: the largest open_interest (NULL lowest), then the code."""

    contract, month, close, interest = min(
        rows, key=lambda row: (row[3] is None, -(row[3] or 0), row[0])
    )
    return Row(contract, month, close, interest, len(rows))


def futures_of(rows: Iterator[tuple]) -> Futures:
    """第 2 點 (``CONTRACT_RULE``, ``CHOICE_RULE``): (trade_date, contract,
    instrument_id, near_month, close, open_interest) rows into ``Futures``."""

    out = Futures()
    raw: dict[date, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    seen: set[date] = set()
    for day, contract, iid, month, close, interest in rows:
        when = day if isinstance(day, date) else date.fromisoformat(str(day)[:10])
        year = out.rows.setdefault(str(when.year), Counter())
        if _ADJUSTED.match(contract or ""):
            year["adjusted"] += 1
            continue
        if not _STANDARD.match(contract or ""):
            year["other"] += 1
            continue
        year["standard"] += 1
        seen.add(when)
        month = str(month)
        held = out.last_day.get(month)
        if held is None or when > held:
            out.last_day[month] = when
        if iid is None:
            year["unmatched"] += 1
            continue
        raw[when][int(iid)].append(
            (contract, month, None if close is None else float(close),
             None if interest is None else int(interest))
        )  # fmt: skip
    for when in sorted(raw):
        out.days[when] = {iid: _choice(found) for iid, found in raw[when].items()}
    # the trade_dates with an XXF row (matched or not): T−1 and the tail
    out.dates = sorted(seen)
    out.rows = {year: dict(out.rows[year]) for year in sorted(out.rows)}
    return out


def load_futures(db: Path, end: date) -> Futures:
    """第 2 點: the rows with trade_date ≤ ``end``; no table, none."""

    if not has_table(db, FUTURES_TABLE):
        return Futures()
    con = lib.connect_read_only(db)
    try:
        return futures_of(
            con.execute(
                "select trade_date, contract, instrument_id, near_month, close, "
                f"open_interest from {FUTURES_TABLE} where trade_date <= ?",
                (end.isoformat(),),
            )
        )
    finally:
        con.close()


def load_kinds(db: Path) -> dict[int, tuple[str, str]]:
    """(instrument_type, exchange) of every instrument (第 7 點's counts)."""

    con = lib.connect_read_only(db)
    try:
        return {
            int(iid): (kind or "", exchange or "")
            for iid, kind, exchange in con.execute(
                "select id, instrument_type, exchange from instruments"
            )
        }
    finally:
        con.close()


def actions_of(rows: list[Any]) -> list[date]:
    """ACTION_RULE: the sorted dates of the rows with a cash dividend or a
    stock dividend > 0."""

    out = []
    for row in rows:
        cash = row.cash_dividend
        stock = row.stock_dividend_ratio
        if (cash is not None and cash > 0) or (stock is not None and stock > 0):
            out.append(row.action_date)
    return sorted(out)


@dataclass
class Context:
    """``explore_research``'s context (the market, the turnovers, the
    quotes; X6's ranker reads it), the futures, the ex-dates and the
    instruments' kinds.  One panel."""

    base: ex.Context
    futures: Futures = field(default_factory=Futures)
    ex_dates: dict[int, list[date]] = field(default_factory=dict)
    kinds: dict[int, tuple[str, str]] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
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


@contextmanager
def reduction_adjusted() -> Iterator[None]:
    """evidence.md 開頭「還原」 (``ADJUST_RULE``): while
    ``explore_research.load_context`` runs, its
    ``portfolio_research.load_market`` is called with
    ``capital_reduction=CAPITAL_REDUCTION``; put back after, so the tools
    round 41 imports keep their own panel (as ``round39_research``)."""

    market = ex.pr
    original = market.load_market

    def load_market(*args: Any, **kwargs: Any) -> pr.Market:
        return original(*args, capital_reduction=CAPITAL_REDUCTION, **kwargs)

    market.load_market = load_market
    try:
        yield
    finally:
        market.load_market = original


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``), the turnovers, the corporate actions
    (``research_report.load_actions``), the futures and the instruments'
    kinds to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    report = lib.research_report()
    holders = {iid: report.Instrument() for iid in base.market.panel.series}
    report.load_actions(db, holders, start, raw_dir, end)
    ex_dates = {
        iid: dates
        for iid, holder in holders.items()
        if (dates := actions_of(holder.actions))
    }
    actions_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    futures = load_futures(db, end)
    kinds = load_kinds(db)
    ctx = Context(
        base,
        futures=futures,
        ex_dates=ex_dates,
        kinds=kinds,
        load_seconds={
            "panel": panel_seconds,
            "actions": actions_seconds,
            "futures": time.monotonic() - t0,
        },
    )
    ctx.tables = {FUTURES_TABLE: has_table(db, FUTURES_TABLE)}
    return ctx


# --- BB1: the contract, basis_5, the exclusions and the order ---------------------


def third_wednesday(month: str) -> date:
    """M's third Wednesday (``YYYYMM``)."""

    first = date(int(month[:4]), int(month[4:6]), 1)
    shift = (EXPIRY_WEEKDAY - first.weekday()) % 7
    return first + timedelta(days=shift + 7 * (EXPIRY_WEEK - 1))


def last_trading_day(futures: Futures, sessions: list[date], month: str) -> date:
    """實作釋義 (``LAST_DAY_RULE``): near month ``month``'s last trading day."""

    found = futures.last_day.get(month)
    if found is not None and found != futures.table_last:
        return found
    wednesday = third_wednesday(month)
    at = bisect_left(sessions, wednesday)
    return sessions[at] if at < len(sessions) else wednesday


def previous_date(futures: Futures, day: date) -> date | None:
    """``AVAILABLE_RULE``: the latest trade_date < ``day``."""

    at = bisect_left(futures.dates, day) - 1
    return futures.dates[at] if at >= 0 else None


def basis_5(ctx: Context, item: lib.Series, at: int) -> tuple[float | None, int]:
    """第 3 點 (``BASIS_RULE``): (the mean, the counted days) over sessions
    ``at − 5`` .. ``at − 1``."""

    sessions = ctx.panel.sessions
    raw_close = ctx.market.raw[item.instrument_id][2]
    values = []
    for k in range(max(at - BASIS_DAYS, 0), at):
        day = sessions[k]
        row = ctx.futures.days.get(day, {}).get(item.instrument_id)
        if row is None or row.close is None or not row.close > 0:
            continue
        pos = item.position.get(day)
        if pos is None or item.is_suspended(pos):
            continue
        close = raw_close[pos]
        if not close > 0:  # NaN fails too
            continue
        values.append(row.close / close - 1.0)
    if len(values) < BASIS_MIN_DAYS:
        return None, len(values)
    return statistics.fmean(values), len(values)


def _any_between(dates: list[date], low: date, high: date, open_low: bool) -> bool:
    """A date in (low, high] (``open_low``) or [low, high]."""

    lo = bisect_right(dates, low) if open_low else bisect_left(dates, low)
    return lo < len(dates) and dates[lo] <= high


def excluded_year(ctx: Context, iid: int, day: date, last_day: date) -> bool:
    """第 4 點 (``EXCLUDE_YEAR``)."""

    dates = ctx.ex_dates.get(iid)
    if not dates:
        return False
    low = day - timedelta(days=YEAR_DAYS)
    high = last_day - timedelta(days=YEAR_DAYS)
    return high > low and _any_between(dates, low, high, open_low=True)


def excluded_recent(ctx: Context, iid: int, at: int) -> bool:
    """第 4 點 (``EXCLUDE_RECENT``)."""

    dates = ctx.ex_dates.get(iid)
    if not dates or at < 1:
        return False
    sessions = ctx.panel.sessions
    low = sessions[max(at - BASIS_DAYS, 0)]
    return _any_between(dates, low, sessions[at - 1], open_low=False)


def ranked(day: date, values: dict[int, float]) -> list[int]:
    """第 3 點: basis_5 high first, then the hash."""

    return sorted(
        values,
        key=lambda iid: pr.ranking_key(
            {"basis_5": values[iid]}, ("basis_5",), pr.tie_break(day, iid)
        ),
    )


percentile = r37.percentile
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
short_margin_ratio = r9.short_margin_ratio
_fillable = r33._fillable
_window_facts = r5._window_facts


def segment_window(sessions: list[date], segment: str) -> tuple[int, int] | None:
    """第 10 點 (``SEGMENT_RULE``): (first, last) index of the sessions with
    an equity value, or None, as ``explore_research.segment_window`` on a
    daily rule: the exploration's first signal date is START's session
    (``explore_research.start_index``), a later segment's the session before
    its first day; the first signal date is ``first − 1``."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_right(sessions, last_day) - 1
    if first_day is None:
        base = ex.start_index(sessions, ("date", START))
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    first = base + 1
    return (first, last) if first <= last else None


def count_summary(by_key: dict[str, list[int]]) -> dict[str, Any]:
    """第 7 點: each key's (year or month) p10／p50／p90 of the eligible names
    in the population and the share of days with ≤ N."""

    top = HYPOTHESES["BB1"]["top"]

    def part(values: list[int]) -> dict[str, Any]:
        return {
            "days": len(values),
            **{f"p{round(q * 100)}": percentile(values, q) for q in PERCENTILES},
            "at_most_n": sum(v <= top for v in values) / len(values)
            if values
            else None,
        }

    out = {key: part(values) for key, values in sorted(by_key.items())}
    out["all"] = part([v for values in by_key.values() for v in values])
    return out


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    days: dict[str, Any] = field(default_factory=dict)  # by T's year
    counts: dict[str, list[int]] = field(default_factory=dict)  # by T's year
    months: dict[str, list[int]] = field(default_factory=dict)  # by T's month
    gaps: list[str] = field(default_factory=list)  # T whose T−1 has no futures row
    rows_read: dict[str, dict[str, int]] = field(default_factory=dict)
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: {B1: {}, X6: {}}
    )
    margin: dict[str, list[float]] = field(default_factory=dict)
    apart: dict[str, int] = field(
        default_factory=lambda: {
            "no_list": 0,
            "before_b1": 0,
            "b1_empty": 0,
            "before_x6": 0,
            "x6_empty": 0,
            "margin_missing": 0,
        }  # fmt: skip
    )


def _year(table: dict[str, Any], key: str) -> Counter:
    return table.setdefault(key, Counter())


def _kind(ctx: Context, iid: int) -> str:
    kind, exchange = ctx.kinds.get(iid, ("", ""))
    if kind == ETF_TYPE:
        return "futures_etf"
    if kind in lib.research_report().BENCHMARK_TYPES and exchange in EXCHANGES:
        return "futures_twse" if exchange == "TWSE" else "futures_tpex"
    return "futures_other"


def held_ex(ctx: Context, iid: int, at: int, hold: int, last: int) -> bool:
    """第 7 點: an ex-date in (the buy session, the K-th session]."""

    dates = ctx.ex_dates.get(iid)
    if not dates or at + 1 > last:
        return False
    sessions = ctx.panel.sessions
    return _any_between(
        dates, sessions[at + 1], sessions[min(at + hold, last)], open_low=True
    )


def plan_bb1(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True
) -> Plan:
    """BB1 第 3～5 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    eligible members of T's population, the first 10 by basis_5; the
    population and the sub-population every signal date; the listed parts
    (第 7 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    futures = ctx.futures
    out = Plan()
    top, hold = spec["top"], spec["hold"]
    b1_spec, x6_spec = r9.HYPOTHESES[B1], ex.HYPOTHESES[X6]
    b1_start = ex.start_index(sessions, b1_spec["start"])
    x6_start = ex.start_index(sessions, x6_spec["start"])
    out.signal_days = last - first + 1
    # 第 7 點: the rows read, counted by the trade_date's year over the whole
    # year, for the years the segment's signal dates read (the year of T−5 of
    # the first one to the year of T−1 of the last)
    lo_day = sessions[max(first - 1 - BASIS_DAYS, 0)]
    hi_day = sessions[last - 2] if last >= 2 else sessions[0]
    for year, counter in futures.rows.items():
        if int(year) < lo_day.year or int(year) > hi_day.year:
            continue
        out.rows_read[year] = dict(counter)
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = _year(out.days, key)
        t0 = time.perf_counter()
        previous = previous_date(futures, day)
        if at < 1 or previous != sessions[at - 1]:
            year["futures_gap"] += 1
            out.gaps.append(day.isoformat())
        on_previous = futures.days.get(previous, {}) if previous else {}
        for iid, row in on_previous.items():
            year[_kind(ctx, iid)] += 1
            year["multi"] += row.count >= 2
        members = lib.universe(panel, day, MIN_LOTS)
        ids = [item.instrument_id for item, _k in members]
        values: dict[int, float] = {}
        counted: dict[int, int] = {}
        for item, _k in members:
            iid = item.instrument_id
            row = on_previous.get(iid)
            if row is None:
                continue
            year["candidates"] += 1
            value, n = basis_5(ctx, item, at)
            last_day = last_trading_day(futures, sessions, row.near_month)
            by_year = excluded_year(ctx, iid, day, last_day)
            recent = excluded_recent(ctx, iid, at)
            year["basis_missing"] += value is None
            year["excluded_year"] += by_year
            year["excluded_recent"] += recent
            if value is None or by_year or recent:
                continue
            values[iid] = value
            counted[iid] = n
        order = ranked(day, values)
        year["eligible"] += len(order)
        out.counts.setdefault(key, []).append(len(order))
        out.months.setdefault(day.isoformat()[:7], []).append(len(order))
        chosen = order[:top]
        year["listed"] += len(chosen)
        ctx.seconds["names"] += time.perf_counter() - t0
        out.population[at + 1] = ids
        out.subset[at + 1] = order
        if not chosen:
            out.apart["no_list"] += 1
            continue
        out.list_days += 1
        year["list_days"] += 1
        filled = _fillable(ctx, chosen, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        year["held_ex"] += sum(held_ex(ctx, iid, at, hold, last) for iid in chosen)
        t0 = time.perf_counter()
        if b1_start is None or at < b1_start:
            out.apart["before_b1"] += 1
        else:
            b1 = [row[0] for row in r9.rank(ctx, b1_spec, day, members).rows]
            share = overlap_share(chosen, set(b1[: b1_spec["top"]]))
            if share is None:
                out.apart["b1_empty"] += 1
            else:
                out.overlap[B1].setdefault(key, []).append(share)
        ctx.seconds["b1"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        if x6_start is None or at < x6_start:
            out.apart["before_x6"] += 1
        else:
            x6 = [row[0] for row in ex._rank(ctx.base, x6_spec, day, members)[0]]
            share = overlap_share(chosen, set(x6[: x6_spec["top"]]))
            if share is None:
                out.apart["x6_empty"] += 1
            else:
                out.overlap[X6].setdefault(key, []).append(share)
        ctx.seconds["x6"] += time.perf_counter() - t0
        ratios = []
        for iid in chosen:
            item = panel.series[iid]
            value = short_margin_ratio(item, item.position[day])
            if value is not None:
                ratios.append(value)
        if ratios:
            out.margin.setdefault(key, []).append(statistics.fmean(ratios))
        else:
            out.apart["margin_missing"] += 1
        if not keep_rows:
            continue
        out.picks[at + 1] = chosen
        for place, iid in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            row = on_previous[iid]
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "contract": row.contract,
                    "near_month": row.near_month,
                    "basis_5": values[iid],
                    "basis_days": counted[iid],
                    "eligible": len(order),
                    "tie": pr.tie_break(day, iid)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
        out.subset = {}
    out.days = {year: dict(row) for year, row in sorted(out.days.items())}
    return out


def questions(result: dict[str, Any]) -> dict[str, Any]:
    """範圍第 4 項: the cases to ask about before the exploration."""

    counts = result.get("counts") or {}
    months = result.get("months") or {}
    return {
        "few_years": [
            year
            for year, values in sorted(counts.items())
            if year != "all" and (values.get("p50") or 0) < FEW_NAMES
        ],
        "zero_months": [
            month
            for month, values in sorted(months.items())
            if month != "all" and values.get("p50") == 0
        ],
        "futures_gaps": list(result.get("gaps") or []),
    }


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
) -> tuple[pr.Simulation, pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population, the sub-population): the first N,
    1/N of T's account each; the population and the sub-population every
    signal date, 1/n each; K = hold."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    subset = pr.simulate(planned.subset, ctx.quote, first, last, spec["hold"], None)
    return mine, population, subset


def _overlaps(planned: Plan) -> dict[str, Any]:
    return {
        B1: overlap_summary(planned.overlap[B1]),
        X6: overlap_summary(planned.overlap[X6]),
        "short_margin_ratio": overlap_summary(planned.margin),
        "apart": dict(planned.apart),
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BB1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window = segment_window(sessions, segment)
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
    planned = plan_bb1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result["days"] = planned.days
    result["rows_read"] = planned.rows_read
    result["counts"] = count_summary(planned.counts)
    result["months"] = count_summary(planned.months)
    result["gaps"] = planned.gaps
    result["overlap"] = _overlaps(planned)
    result["questions"] = questions(result)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = planned.fill_days
        return result
    mine, population, subset = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    subs = pr.daily_returns(subset.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    differences = [a - b for a, b in zip(returns, others)]
    excess = {
        POPULATION: pr.excess_metrics(differences),
        SUBSET: pr.excess_metrics([a - b for a, b in zip(returns, subs)]),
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
        SUBSET: pr.curve_metrics(subs, subset.invested, ex._turnover(subset)),
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
    }
    result["win"] = ex.win_rate(mine)
    result["trade_counts"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    if segment != USED:
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment, days, True, excess[POPULATION], absolute, min_t
        )
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (mine.equity, population.equity, subset.equity)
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


def _segment_line() -> str:
    first = SEGMENTS[VALIDATION][0]
    return (
        f"- 段落（第 10 點，共同的分段）：探索段 {START}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {first}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）"
    )


def day_lines(days: dict[str, Any], counts: dict[str, Any]) -> list[str]:
    """第 7 點's counts by T's year and the daily eligible names."""

    head = ["年", "訊號日", "T−1 沒有期貨列的日", "T−1 有 `XXF`：上市", "上櫃", "ETF", "其他",
            "同日 2 個以上 `XXF`", "母體內有 `XXF`", "`basis_5` 缺值", "一年前除權息排除",
            "T−5～T−1 除權息排除", "合格", "進名單", "有名單的日", "有成交的檔次", "有成交的日",
            "持有期間除權息", "p10", "p50", "p90", "10 檔以下的天數比例"]  # fmt: skip
    keys = ("futures_gap", "futures_twse", "futures_tpex", "futures_etf", "futures_other",
            "multi", "candidates", "basis_missing", "excluded_year", "excluded_recent",
            "eligible", "listed", "list_days", "filled", "fill_days", "held_ex")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]

    def tail(row: dict[str, Any]) -> str:
        return " | ".join(
            [*("—" if row.get(k) is None else f"{row[k]:,}" for k in ("p10", "p50", "p90")),
             _pct(row.get("at_most_n"), 1)]
        )  # fmt: skip

    total = Counter()
    for year, row in sorted(days.items()):
        total.update(row)
        c = counts.get(year, {})
        lines.append(
            f"| {year} | {c.get('days', 0):,} | "
            + " | ".join(f"{row.get(k, 0):,}" for k in keys)
            + f" | {tail(c)} |"
        )
    c = counts.get("all", {})
    lines.append(
        f"| 全段 | {c.get('days', 0):,} | "
        + " | ".join(f"{total.get(k, 0):,}" for k in keys)
        + f" | {tail(c)} |"
    )
    return lines


def month_lines(months: dict[str, Any]) -> list[str]:
    lines = [
        "| 月 | 訊號日 | p10 | p50 | p90 | 10 檔以下的天數比例 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for month, row in months.items():
        if month == "all":
            continue
        cells = (
            "—" if row.get(k) is None else f"{row[k]:,}" for k in ("p10", "p50", "p90")
        )
        lines.append(
            f"| {month} | {row['days']:,} | " + " | ".join(cells)
            + f" | {_pct(row.get('at_most_n'), 1)} |"
        )  # fmt: skip
    return lines


def rows_lines(rows: dict[str, dict[str, int]]) -> list[str]:
    lines = [
        "| `trade_date` 的年 | `XXF` 列 | 其中 `instrument_id` 是空的 | `XX#` 列（不用） | 其他代號 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for year, row in rows.items():
        lines.append(
            f"| {year} | {row.get('standard', 0):,} | {row.get('unmatched', 0):,} "
            f"| {row.get('adjusted', 0):,} | {row.get('other', 0):,} |"
        )
    return lines


def apart_line(apart: dict[str, int]) -> str:
    return (
        f"不計入的日子：BB1 沒有名單 {apart.get('no_list', 0):,} 日、"
        f"B1 的起日以前 {apart.get('before_b1', 0):,} 日、B1 名單是空的 {apart.get('b1_empty', 0):,} 日、"
        f"X6 的起日以前 {apart.get('before_x6', 0):,} 日、X6 名單是空的 {apart.get('x6_empty', 0):,} 日、"
        f"名單都沒有 `short_margin_ratio` {apart.get('margin_missing', 0):,} 日。"
    )


def question_lines(q: dict[str, Any]) -> list[str]:
    gaps = q.get("futures_gaps") or []
    shown = "、".join(gaps[:20]) + ("…" if len(gaps) > 20 else "")
    return [
        f"- 某一年合格又在母體內的檔數 p50 低於 {FEW_NAMES} 的年："
        + ("、".join(q.get("few_years") or []) or "沒有"),
        "- 某個月 p50 是 0 的月：" + ("、".join(q.get("zero_months") or []) or "沒有"),
        f"- T−1 那個交易日沒有任何期貨列的訊號日（期貨資料缺日）{len(gaps):,} 日"
        + (f"：{shown}" if gaps else ""),
    ]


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
        f"- 假設：{spec['direction']}；{spec['label']}；每天前 {spec['top']} 名、"
        f"K＝{spec['hold']}（持有 {spec['hold']} 日）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；有名單的訊號日 {window.get('list_days', '—')}",
        _segment_line(),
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


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 7 點 in summary.md and coverage.md (counts and statistics only)."""

    lines: list[str] = []
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            f"## 和 B1 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["BB1_B1"],
            overlap[B1],
            lambda v: _pct(v, 1),
        )
        lines += _yearly_lines(
            f"## 和 X6 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["BB1_X6"],
            overlap[X6],
            lambda v: _pct(v, 1),
        )
        lines += _yearly_lines(
            f"## 名單的平均 `short_margin_ratio`（{name} 第 7 點）",
            OVERLAP_NOTE["margin"],
            overlap["short_margin_ratio"],
            lambda v: lib.num(v, 3),
        )
        lines += [apart_line(overlap["apart"]), ""]
    if result.get("days"):
        lines += [
            f"## 每天的期貨、排除與合格檔數（{name} 第 7 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["days"] + "。",
            "",
            OVERLAP_NOTE["counts"] + "。",
            "",
            OVERLAP_NOTE["held"] + "。",
            "",
            *day_lines(result["days"], result.get("counts") or {}),
            "",
            "依 T 的月：",
            "",
            *month_lines(result.get("months") or {}),
            "",
            "讀到的期貨列（依 `trade_date` 的年、整年計；列出段內訊號日讀到的 T−5～T−1 所在的年）：",
            "",
            *rows_lines(result.get("rows_read") or {}),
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
            _excess_line("超額（對有期貨的子母體，只列出）", e[SUBSET]),
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。",
            "",
            OVERLAP_NOTE["subset"] + "。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {
            name: name,
            POPULATION: "母體（基準）",
            SUBSET: "有期貨的子母體（只列出）",
            TAIEX: "加權指數（價格指數）",
        }
        for key in (TAIEX, name, POPULATION, SUBSET):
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
        counts = result["trade_counts"][name]
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 7 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
        ]
    lines += listed_lines(name, result)
    return "\n".join(lines)


def write_hypothesis(
    out: Path, result: dict[str, Any], header: dict[str, Any], private: Path
) -> None:
    """Public files in ``out``; picks.csv and trades.csv in ``private``, which
    the caller roots at the run's --out (never under ``out``)."""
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
        _write_portfolio(out, result, header, private)


def _write_portfolio(
    out: Path, result: dict[str, Any], header: dict[str, Any], private: Path
) -> None:
    name = result["hypothesis"]
    panel = header["_panel"]
    mine, population, subset = result["_equity"]
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, SUBSET, "taiex_close"])
        for at, day in enumerate(result["_dates"]):
            writer.writerow(
                [
                    day.isoformat(),
                    f"{mine[at]:.8f}",
                    f"{population[at]:.8f}",
                    f"{subset[at]:.8f}",
                    panel.index_close.get(day),
                ]
            )
    # picks.csv holds each name's basis_5 (a TAIFEX price over the close) and
    # trades.csv the names: under <--out>/private/<code>/ (the used segment's
    # under <--out>/private/<code>/used/), apart from the public files
    # (DATA_SOURCES 期交所「授權」: not to be published)
    private.mkdir(parents=True, exist_ok=True)
    with (private / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PICK_FIELDS))
        writer.writeheader()
        writer.writerows(result["_rows"])
    sessions = panel.sessions
    with (private / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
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
    if "excess" in result:
        row["subset_excess"] = result["excess"][SUBSET]
    overlap = result.get("overlap")
    if overlap is not None:
        row["overlap"] = {
            name: {k: overlap[name][k] for k in ("days", "mean")} for name in (B1, X6)
        }
        row["short_margin_ratio"] = overlap["short_margin_ratio"]["mean"]
    if result.get("counts") is not None:
        row["at_most_n"] = result["counts"]["all"]["at_most_n"]
    if result.get("days") is not None:
        row["held_ex"] = sum(day.get("held_ex", 0) for day in result["days"].values())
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
        OVERLAP_NOTE["BB1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十一輪：BB1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BB1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝10、K＝20）；"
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
        sub = row.get("subset_excess")
        if sub is not None:
            listed.append(
                f"- {name} 對有期貨的子母體的超額：日均 {_pct(sub.get('mean'), 3)}、t {_t(sub.get('t'))}"
            )
        for other, part in (row.get("overlap") or {}).items():
            listed.append(
                f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
            )
        if row.get("short_margin_ratio") is not None:
            listed.append(
                f"- {name} 名單的平均 `short_margin_ratio` {lib.num(row['short_margin_ratio'], 3)}"
            )
        if row.get("at_most_n") is not None:
            listed.append(
                f"- {name} 合格且在母體內只有 10 檔以下的天數比例 {_pct(row['at_most_n'], 1)}"
            )
        if row.get("held_ex") is not None:
            listed.append(f"- {name} 名單裡持有期間實際除權息的件數 {row['held_ex']:,}")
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
    "- 只數列、名單、日期與成交；不跑模擬、不算報酬；不寫逐列的期貨價格或逐日的基差（期交所使用條件）",
    f"- BB1：{DEGENERATE['BB1']}",
    "- 每天的期貨、排除與合格檔數（第 7 點）：" + OVERLAP_NOTE["days"],
    "- 每天合格且在母體內的檔數（第 7 點）：" + OVERLAP_NOTE["counts"],
    "- 持有期間除權息（第 7 點、限制 ②）：" + OVERLAP_NOTE["held"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 重疊比例：" + OVERLAP_NOTE["BB1_B1"] + "；" + OVERLAP_NOTE["BB1_X6"],
    "- 平均 `short_margin_ratio`：" + OVERLAP_NOTE["margin"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BB1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB；兩段各自載入（同一時間只留一份 panel）",
        _segment_line(),
        *COVERAGE_NOTES,
        "",
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、除權息 {load_seconds.get('actions', 0):.0f} 秒、"
            f"期貨與標的 {load_seconds.get('futures', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根。",
            "",
            "### 還原的減資停止買賣",
            "",
            "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
            "同 `round39_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
            "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
            "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
            "",
            *r37.reduction_lines(part.get("reductions") or {}),
            "",
            "### 耗時",
            "",
            *seconds_lines(part),
            "",
            "`names` 是期貨、`basis_5`、除權息排除、母體與排序，`b1` 是 B1 的名單（`round9_research.rank`），"
            "`x6` 是 X6 的名單（`explore_research._rank`）。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window = row["window"] or {}
            lines += [
                f"### {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
                "",
                "探索段前先提問的情況（#1394 範圍第 4 項）：",
                "",
                *question_lines(row.get("questions") or {}),
                "",
                f"有名單的訊號日 {window.get('list_days', 0):,}、有成交的訊號日 {row.get('fill_days', 0):,}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        f"探索段或驗證段某一年合格又在母體內的檔數 p50 低於 {FEW_NAMES}、某個月 p50 是 0，"
        "或段內有交易日讀不到 T−1 的期貨列時，先在工具單提問、不跑探索段。",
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


COVERAGE_KEYS = ("window", "days", "counts", "months", "rows_read", "gaps",
                 "overlap", "questions", "fill_days", "seconds")  # fmt: skip


def run_coverage(
    db: Path,
    out: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``--coverage-only``: counts of the exploration and the validation, no
    return; each segment loaded to its own last day, one panel at a time."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    header: dict[str, Any] = {}
    segments: dict[str, Any] = {}
    tables: dict[str, bool] = {}
    for segment in (EXPLORATION, VALIDATION):
        t0 = time.monotonic()
        end = SEGMENTS[segment][1]
        ctx = load(db, LOAD_FROM, end, out / RAW_DIR_NAME)
        loaded = time.monotonic() - t0
        progress(f"{segment} loaded ({loaded:.1f}s)")
        header = header or _header(db, EXPLORATION, command, SEGMENTS[VALIDATION][1])
        tables = ctx.tables
        hypotheses = {}
        for name in HYPOTHESES:
            result = run_portfolio(ctx, db, name, segment, coverage_only=True)
            hypotheses[name] = {key: result.get(key) for key in COVERAGE_KEYS}
            progress(
                f"{name} {segment} coverage "
                f"({(result.get('seconds') or {}).get('plan', 0.0):.1f}s)"
            )
        segments[segment] = {
            "read_until": end.isoformat(),
            "hypotheses": hypotheses,
            "load_seconds": loaded,
            "load_seconds_parts": ctx.load_seconds,
            "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    body = {
        **public(header),
        "coverage_only": True,
        "tables": tables,
        "segments": segments,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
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
        write_hypothesis(out / name, result, header, out / "private" / name)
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
        write_hypothesis(out / name, result, header, out / "private" / name)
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
            write_hypothesis(
                out / name / USED, result, used_header, out / "private" / name / USED
            )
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
    """The exploration and the validation need ``stock_futures_daily``
    (without it there is no basis)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十一輪「需要的資料」)"
        for name in (FUTURES_TABLE,)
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
        help="exploration only: counts of rows, names, dates and fills of the "
        "exploration and the validation and the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BB1; each runs "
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
