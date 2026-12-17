"""Round 32 of the new-strategy exploration: AQ2 (#1264).

docs/spec/evidence.md 第三十二輪：AQ2 and 第三十二輪實作釋義: the hypothesis
was registered (commit ``fcf9d3ed``, #1260, decision 7410959447) before anyone
ran a tool on the backfilled history.  Nothing here is a command-line option:
a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round30_research``: their ``definitions_sha256``
hash the whole table, so adding it would make the validation refuse the
exploration reports already run.  AQ2 trades on X7's event-day account
(``explore_research.simulate_events``) on K2's event days
(``round14_research.quarter_events``); the population, the loading
(``explore_research.load_context``), ``explore_judge``, the gate, the ledgers
and the ledger's write check are imported.  The latest quarter is AF2's
reading (``round23_research._known``, P2's ``round15_research._known``) and
the four quarters AF2's difference (``round23_research._ttm``) of
``quarterly_statements`` with ``round23_research``'s table, source, financial
codes and foreign issuers' Q2 mark.  The financial format is not AF2's: it is
the row's ``data_json.not_applicable`` naming ``rd_expense_ytd``
(實作釋義「金融格式以 `not_applicable` 判」); ``fundamental_snapshots`` is
not read for it.  The overlaps take AH1 (``round25_research.book_lev``), AG2
(``round24_research.cash_to_assets``), AB1 (``round20_research.op_margin_4q``)
and AF1 (``round23_research.pb``) ranked as their own tools on the same T,
``round10_research``'s ``overlap_share``／``overlap_summary``, and the
turnover rank shares are ``explore_research.turnover_60`` with
``round29_research.turnover_shares``.  New here are only ``rd_at``, its
missing reasons and the listed numbers.

Each event day T (after its close, only T's data and before):

- AQ2: ``rd_at`` (TTM R&D expense over the mean of q's and q−4's total
  assets) high first, 20, a missing value not listed, held to the next event
  day.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.427 (82 hypotheses) on the validation.  Before the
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
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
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
import round20_research as r20  # noqa: E402
import round23_research as r23  # noqa: E402
import round24_research as r24  # noqa: E402
import round25_research as r25  # noqa: E402
import round29_research as r29  # noqa: E402

VERSION = 1
DESIGN = "1264"
TOOL = "round32_research"
REGISTRATION_COMMIT = "fcf9d3ed"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1260#issuecomment-7410959447"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十二輪 門檻: 1 − Φ(z) = 0.025 ÷ 82, z = 3.4272, 3.427 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.427
ROUND = 32
ROUND_SIZE = 1
# the 81 of round 30's paragraph (round 31 registered none) and AQ2
CUMULATIVE = 82
# Every segment reads the copy from its start, as round10_research ..
# round30_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH

# 第 9 點、第 10 點: the order, the list and the account
ORDER = (
    "by rd_at, high first (round5_research.order_key), ties by "
    "sha256(<T>:<instrument_id>); a missing value is not listed; both markets "
    "in one order; the financial formats not excluded otherwise (their "
    "rd_expense_ytd is not_applicable, so missing)"
)
SHORT_RULE = "cash, not filled"
SALE = (
    "one account (X7): bought at T+1's open, 1/20 of the cash each, sold at "
    "the close of the next event day T' (explore_research.simulate_events), "
    "the new list bought at T'+1's open; the population on the same rule and "
    "event days"
)
# 第 9 點 ⑤: the members later delisted or transferred, listed by year
DELISTED_STATUSES = ("delisted", "transferred")

# AQ2 第 3～8 點: round23_research's table, source, codes and marks (AF2 第
# 2、3、5 點), imported
STATEMENT_TABLE = r23.STATEMENT_TABLE
STATEMENT_SOURCE = r23.STATEMENT_SOURCE
INDUSTRY_KEY = r23.INDUSTRY_KEY  # in data_json
FINANCIAL_CODES = r23.FINANCIAL_CODES
FOREIGN_KEY = r23.FOREIGN_KEY
FOREIGN_RULE = r23.FOREIGN_RULE
ASSETS = r23.ASSETS
OPERATING = r23.OPERATING  # 第 9 點 ③
RD = "rd_expense_ytd"
OPEX = "operating_expense_ytd"  # 第 9 點 ①: only the total filed
SELLING = "selling_expense_ytd"
ADMIN = "admin_expense_ytd"
NOT_APPLICABLE_KEY = "not_applicable"  # in data_json
LAG = r23.LAG  # q − 4
LATEST_RULE = (
    "the latest quarter known on T (announcement_date <= T, the largest "
    "period_end of every row, round23_research._known) must be the deadline's "
    "quarter"
)
TTM_RULE = (
    "TTM(x) = x(q) when q is a Q4, else x(q) + x(the year before's Q4) - "
    "x(q-4), each YTD (round23_research._ttm); q-4 and the year before's Q4 "
    "by period_end among the rows known on T"
)
RD_AT = (
    "TTM(rd_expense_ytd) / ((total_assets(q) + total_assets(q-4)) / 2), "
    "q's and q-4's quarter-end values; a filed 0 is a value (ranked after), a "
    "negative TTM by value"
)
ASSETS_MIN = 0.0  # the mean total assets ≤ 0: missing
# The missing reasons, judged in this order; a member is counted under the
# first one only (第 8 點, 第 9 點 ①, 實作釋義).  "R&D rows" are the rows
# whose rd_expense_ytd TTM(rd) reads: q when q is a Q4, else q, the year
# before's Q4 and q-4.
MISSING_ORDER = (
    "stale",  # the latest quarter is not the deadline's
    "rows",  # q-4 (or, q not a Q4, the year before's Q4) has no row known on T
    "mismatch",  # q's row: not_applicable and the industry code disagree
    "financial",  # an R&D row's not_applicable names rd_expense_ytd
    "total_only",  # the first R&D row with rd NULL files only the total
    "no_rd_line",  # the first R&D row with rd NULL: any other NULL
    "assets_null",  # total_assets(q) or total_assets(q-4) NULL
    "assets",  # the mean total assets <= 0
)
MISSING_RULES = (
    "stale: LATEST_RULE fails (no row known on T too); rows: q-4, or q not a "
    "Q4 the year before's Q4, has no row known on T; mismatch: q's row only "
    "(實作釋義), its data_json.not_applicable names rd_expense_ytd while its "
    "industry code is not in FINANCIAL_CODES, or the other way round; "
    "financial: any R&D row whose not_applicable names rd_expense_ytd (read "
    "from not_applicable, not from the NULL); total_only: the first R&D row (q, the year before's Q4, q-4) "
    "whose rd_expense_ytd is NULL has operating_expense_ytd valued and "
    "selling_expense_ytd and admin_expense_ytd NULL; no_rd_line: that row "
    "otherwise; assets_null: total_assets(q) or total_assets(q-4) NULL; "
    "assets: the mean <= ASSETS_MIN; fundamental_snapshots not read"
)
# 第 9 點 ①: the financial format among the names (a check, never expected)
FINANCIAL_NAMES_RULE = (
    "a name whose q row's industry code is in FINANCIAL_CODES or whose "
    "not_applicable names rd_expense_ytd"
)
# 第 9 點 ③: TTM operating income below 0 among the names
OPERATING_RULE = (
    "TTM(operating_income_ytd) by TTM_RULE on the same rows; below 0 "
    "counted; a NULL or a needed row missing counted apart"
)
AQ2_START = date(2014, 5, 15)
# 第 9 點 ⑥: the list's rank in the population by 60-day mean turnover
# (round29_research.turnover_shares), its median and the smallest fifth
TURNOVER = "turnover_60"
TURNOVER_RULE = (
    "explore_research.turnover_60 on T; a name's rank share is (the "
    "population's valued turnover_60 below it + 1) / the population's valued "
    "turnover_60 (the smallest 1/n, the largest 1); the median over the names "
    "valued"
)
LOW_SHARE = r29.LOW_SHARE  # the smallest fifth, counted (listed only)
# 第 9 點 ④, 實作釋義「重疊比例只列出」: the lists AQ2 overlaps with, each on
# its own tool's HYPOTHESES (第 1 版) on the same T
AH1, AG2, AB1, AF1 = "AH1", "AG2", "AB1", "AF1"
OVERLAPS = (AH1, AG2, AB1, AF1)
OVERLAP_RULE = (
    "each list's own first top names (its tool's HYPOTHESES: keys, top, "
    "start; round5_research.order_key, a missing value last, ties by the "
    "hash) of T's population on the same T; |AQ2's list ∩ it| / AQ2's names; "
    "a day without AQ2's list (or without its) not averaged"
)

# The registration (docs 第三十二輪：AQ2), word for word.  ``start`` as
# ``explore_research``.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AQ2": {
        "engine": EVENTS,
        "direction": "基本面：研發投入",
        "label": "每季法定期限的事件日，`rd_at`（近 4 季研發費用合計 ÷ 本季與去年同季總資產的平均）"
        "大者先取 20 檔",
        "rule": "quarterly",
        "keys": (("rd_at", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", AQ2_START),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AQ2": "定義照摘要與索引頁，未讀全文；台股的兩篇是同一組作者、樣本到 2005 年，之後有沒有效果沒有找到；"
    "錯價與風險兩種解釋都有（Chan 等、Lev & Sougiannis 說錯價；Chambers 等、Li 說風險），"
    "方向兩種解釋都是大者先，不影響假設，只影響「為什麼」；"
    "研發 NULL 分不出是「沒有研發」還是「沒拆」：只報合計的公司每季 1.6～4.1 個百分點，照缺值、不從合計推；"
    "資本化的開發支出不在研發費用裡（IAS 38 允許開發階段資本化，之後的攤銷在 `amortisation_ytd`，混了其他無形資產），"
    "研發費用低估了這些公司的投入，不調整；"
    "產業集中：研發密集的多是電子、半導體、生技，名單量到的可能是產業；研究 DB 只有報表格式碼，"
    "沒有可靠的細產業，不做產業內排序，看 TTM 營業利益 < 0 的檔數與成交金額名次分位；"
    "IFRS 9（2018）的呆帳費用從推銷、管理移出，不影響研發這一行；"
    "外國發行人的 Q2：事件日用一般公司的期限（8/14），外國發行人 2021 年起的 Q2 期限是 8/31，"
    "8/14 那天最新一季不是事件日對應的那一季，那一季它們不成訊號，只是少收、不會偷看（同 AF2）；"
    "整包存的是更正後的值：同一份季報更正過，更正後的值在原期限就被看到（同 AF2）；"
    "和 AH1 的關係：統籌決定不算同一機制，看和 AH1 的重疊比例，重疊高也只列出、不判定",
}
# The degenerate cases as the code judges them (第三十二輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AQ2": "缺值的原因依序判、每檔只算第一個（「研發列」是 TTM 研發要讀的列：q 是 Q4 時只有 q，"
    "其他季是 q、前一年 Q4、q−4）：最新一季（`announcement_date` ≤ T 的 `quarterly_statements` 列中期末最晚的一季）"
    "不是事件日對應的那一季（沒有任何列也算）、要用的季沒有列（q−4，或 q 不是 Q4 時的前一年 Q4，"
    "沒有 `announcement_date` ≤ T 的列）、`not_applicable` 和產業碼不一致（只比 q 那一列：q 那一列的 `data_json.not_applicable` "
    "含 `rd_expense_ytd` 而產業碼不是 `basi`／`fh`／`ins`／`bd`，或反過來）、金融格式（任一研發列的 "
    "`not_applicable` 含 `rd_expense_ytd`，直接看 `not_applicable`）、只報合計（依 q、前一年 Q4、q−4 的順序第一個 "
    "`rd_expense_ytd` 是 NULL 的研發列，`operating_expense_ytd` 有值、`selling_expense_ytd` 與 "
    "`admin_expense_ytd` 都是 NULL）、沒有研發一行（那一列的其他情況）、`total_assets` 是 NULL（q 或 q−4）、"
    "平均總資產 ≤ 0；先判最新一季與要用的季，是因為沒有列就沒有格式可判；不一致排在金融格式前，"
    "是因為 q 那一列兩者一致才判得出它的格式；`total_assets` 排在研發後面，照登記段第 8 點的順序；"
    "不讀 `fundamental_snapshots`；`rd_at` 是 0（申報 0）是有值、排在正值之後；TTM 研發是負數照算、照值排；"
    "缺值的不進名單；有值的不足 20 檔時餘額留現金，不以缺值補；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AQ2_AH1": 'AQ2 與 AH1（`round25_research` 第 1 版的 `HYPOTHESES["AH1"]`，`book_lev` 小者先，同一個 T 算）'
    "每個事件日名單的重疊比例：|AQ2 的名單 ∩ AH1 的前 20 名| ÷ AQ2 當天的名單檔數；AQ2 或 AH1 當天沒有名單的事件日不計入平均。"
    "統籌決定不算同一機制，只列出、不判定",
    "AQ2_AG2": 'AQ2 與 AG2（`round24_research` 第 1 版的 `HYPOTHESES["AG2"]`，`cash_to_assets` 大者先，同一個 T 算）'
    "每個事件日名單的重疊比例：|AQ2 的名單 ∩ AG2 的前 20 名| ÷ AQ2 當天的名單檔數；AQ2 或 AG2 當天沒有名單的事件日不計入平均。"
    "研發密集的公司可能多持現金。只列出、不判定",
    "AQ2_AB1": 'AQ2 與 AB1（`round20_research` 第 1 版的 `HYPOTHESES["AB1"]`，`op_margin_4q` 大者先，同一個 T 算）'
    "每個事件日名單的重疊比例：|AQ2 的名單 ∩ AB1 的前 20 名| ÷ AQ2 當天的名單檔數；AQ2 或 AB1 當天沒有名單的事件日不計入平均。"
    "只列出、不判定",
    "AQ2_AF1": 'AQ2 與 AF1（`round23_research` 第 1 版的 `HYPOTHESES["AF1"]`，`pb` 小者先，同一個 T 算）'
    "每個事件日名單的重疊比例：|AQ2 的名單 ∩ AF1 的前 20 名| ÷ AQ2 當天的名單檔數；AQ2 或 AF1 當天沒有名單的事件日不計入平均。"
    "只列出、不判定",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 "
    "`rd_at` 缺值的檔次，另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "AQ2_foreign": "外國發行人的 Q2 期限從 2021 年起才適用，探索段這一欄都是 0；2021～2024 的值在驗證段的 `summary.md`",
    "listed": "每次調倉的檔數與平均投入比例：有值的檔數是取前 20 名之前，名單檔數是取前 20 名之後，"
    "投入比例是買進那天（T+1）收盤時部位占淨值的比例；名單裡上市、上櫃的檔數以標的所屬交易所（`instruments.exchange`）數；"
    "名單裡金融格式的檔數是 q 那一列產業碼是 `basi`／`fh`／`ins`／`bd` 或 `not_applicable` 含 `rd_expense_ytd` 的檔數"
    "（照缺值規則不會進名單，是檢查）",
    "operating": "名單裡 TTM 營業利益（`operating_income_ytd`，同 `rd_at` 的差法、同一組列）< 0 的檔數；"
    "營業利益是 NULL 或要用的季沒有列的另數。只列出、不判定",
    "turnover": "名單在母體「60 日平均成交金額」（`explore_research.turnover_60`，T 日（含）以前 60 根）的名次分位："
    "每檔是（母體中 `turnover_60` 有值、比它小的檔數 + 1）÷ 母體中 `turnover_60` 有值的檔數（最小的是 1／n、最大的是 1），"
    "名單裡 `turnover_60` 缺值的不算；每個事件日取名單的中位數，全段與依年取所有名單檔次的中位數，"
    "另數名次分位 ≤ 0.2（最小的五分之一）的檔次。只列出、不判定",
    "AQ2_survivor": "- 存活者偏差（AQ2）：`quarterly_statements` 含之後下市、轉板的公司（季底起 670 天內有日線就寫）；"
    "研發缺值比例下市、轉板和 active 相近（2014Q2 active 22.5%、下市 16.9%、轉板 18.2%；2019Q2 20.5%／16.9%／6.7%）。"
    "剩下的缺口是整包沒有那一季的下市股，2013～2024 年 16 個公司年，同 AF2。"
    "不另列對照基準；依年的下市、轉板股缺值檔次在 `AQ2/summary.md` 的「依年的下市、轉板股」",
}
PICK_FIELDS = {
    "AQ2": ("quarter", "rd_at", "rd_ttm", "mean_assets", "operating_ttm",
            "turnover_share"),
}  # fmt: skip
COVERAGE_KEYS = {"AQ2": MISSING_ORDER}


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "delisted_statuses": list(DELISTED_STATUSES),
        # the event days (round14_research.quarter_events, K2's) and the
        # account (explore_research.simulate_events, X7's), with their tools
        "deadlines": [r14.DEADLINES, r14.EVENT_DAY_RULE],
        "quarter_events": [r14.VERSION, r14.definitions_sha256()],
        "simulate_events": [ex.VERSION, ex.definitions_sha256()],
        "features": {
            "rd_at": {
                "table": [STATEMENT_TABLE, STATEMENT_SOURCE],
                "fields": [RD, ASSETS, OPEX, SELLING, ADMIN],
                # read with them, for AH1's and AG2's lists (their columns)
                "ah1_ag2_fields": [r25.LIABILITIES, r24.CASH],
                "industry": [INDUSTRY_KEY, FINANCIAL_CODES],
                "not_applicable": NOT_APPLICABLE_KEY,
                "latest": LATEST_RULE,
                "lag": LAG,
                "ttm": TTM_RULE,
                # AF2's reading of the latest quarter and its difference
                # (round23_research._known, _ttm; round15_research's) and
                # their tools
                "known": [r15.VERSION, r15.definitions_sha256()],
                "reading": [r23.VERSION, r23.definitions_sha256()],
                "formula": RD_AT,
                "assets_min": ASSETS_MIN,
                "missing": [list(MISSING_ORDER), MISSING_RULES],
                "foreign": [FOREIGN_KEY, FOREIGN_RULE],
            },
            "listed": {
                "financial_names": FINANCIAL_NAMES_RULE,
                "operating": [OPERATING, OPERATING_RULE],
                "turnover": [
                    TURNOVER,
                    TURNOVER_RULE,
                    LOW_SHARE,
                    ex.TURNOVER_WINDOW,
                    ex.TURNOVER_AVAILABLE,
                    # round29_research.turnover_shares
                    [r29.VERSION, r29.definitions_sha256()],
                ],
            },
            "overlaps": {
                "lists": list(OVERLAPS),
                "rule": OVERLAP_RULE,
                AH1: [r25.HYPOTHESES[AH1], r25.VERSION, r25.definitions_sha256()],
                AG2: [r24.HYPOTHESES[AG2], r24.VERSION, r24.definitions_sha256()],
                AB1: [r20.HYPOTHESES[AB1], r20.VERSION, r20.definitions_sha256()],
                AF1: [r23.HYPOTHESES[AF1], r23.VERSION, r23.definitions_sha256()],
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
        # the wording of the missing reasons (report only, hashed so the
        # static check of #945 needs no exemption)
        "missing_labels": MISSING_LABELS,
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the definition,
    AQ2's table, source, fields, latest quarter, TTM, formula, financial
    codes, ``not_applicable`` and the missing reasons in their order, N, the
    order, the event days and the account with their tools' hashes, the
    reading of the latest quarter, the listed parts and the overlaps' lists
    with their tools' hashes, the segments, the costs).  A changed tool needs
    a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True)
class RdStatement(r25.LevStatement):
    """``round25_research.LevStatement`` (what AH1 and AG2 read: q's industry
    code, ``total_assets``, ``cash``, ``total_liabilities``; with
    ``operating_income_ytd``) with the R&D, the expense lines and the row's
    ``not_applicable`` (thousand NTD, None when NULL): one read serves AQ2,
    AH1 and AG2."""

    rd: float | None = None
    opex: float | None = None
    selling: float | None = None
    admin: float | None = None
    not_applicable: tuple[str, ...] = ()


has_table = r23.has_table
_data = r23._data
load_valuations = r23.load_valuations


def _float(value: Any) -> float | None:
    return None if value is None else float(value)


def _names(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(name for name in value if isinstance(name, str))


def load_quarter_statements(
    db: Path, series: dict[int, lib.Series], end: date
) -> dict[int, list[RdStatement]]:
    """``round25_research.load_quarter_statements``'s rows (``announcement_date``
    ≤ ``end``, by announcement) with ``operating_income_ytd``, AQ2's four
    expense columns and ``data_json.not_applicable``; no table, none."""

    out: dict[int, list[RdStatement]] = defaultdict(list)
    if not has_table(db, STATEMENT_TABLE):
        return {}
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, announcement_date, period_end, {OPERATING}, "
            f"{ASSETS}, {r24.CASH}, {r25.LIABILITIES}, {RD}, {OPEX}, {SELLING}, "
            f"{ADMIN}, sl_json(data_json) from {STATEMENT_TABLE} "
            "where source = ? and announcement_date is not null "
            "and announcement_date <= ? order by announcement_date, period_end",
            (STATEMENT_SOURCE, end.isoformat()),
        )
        for (instrument_id, announced, period_end, op, assets, cash, owed, rd,
             opex, selling, admin, text) in rows:  # fmt: skip
            if instrument_id not in series:
                continue
            data = _data(text)
            out[instrument_id].append(
                RdStatement(
                    date.fromisoformat(announced),
                    date.fromisoformat(period_end),
                    data.get(INDUSTRY_KEY),
                    _float(op),
                    None,
                    _float(assets),
                    data.get(FOREIGN_KEY) == FOREIGN_RULE,
                    _float(cash),
                    _float(owed),
                    _float(rd),
                    _float(opex),
                    _float(selling),
                    _float(admin),
                    _names(data.get(NOT_APPLICABLE_KEY)),
                )
            )
    finally:
        con.close()
    return dict(out)


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the
    turnovers), AF1's ``pb`` on the event days, the statements AQ2, AH1 and
    AG2 read, AB1's (``round15_research.load_statements``) and the
    instruments' status.  One panel."""

    base: ex.Context
    valuations: dict[int, dict[date, float | None]] = field(default_factory=dict)
    statements: dict[int, list[RdStatement]] = field(default_factory=dict)
    ab1_statements: dict[int, list[r15.Statement]] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)

    @property
    def ab1(self) -> SimpleNamespace:
        """What ``round20_research.op_margin_4q`` reads (its statements only)."""

        return SimpleNamespace(statements=self.ab1_statements)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel, ``pb`` on the event days (AF1's list), the statements,
    AB1's statements and the statuses to ``end``; nothing after ``end`` is
    read."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    panel = base.market.panel
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    days = [panel.sessions[at] for at, _q in r14.quarter_events(panel.sessions)]
    valuations = load_valuations(db, panel, [day for day in days if day <= end])
    valuation_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statements = load_quarter_statements(db, panel.series, end)
    statuses = r15.load_statuses(db)
    statement_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    ab1_statements = r15.load_statements(db, panel.series, end)
    return Context(
        base,
        valuations,
        statements,
        ab1_statements,
        statuses,
        tables={
            name: has_table(db, name) for name in ("valuation_daily", STATEMENT_TABLE)
        },
        load_seconds={
            "panel": panel_seconds,
            "valuations": valuation_seconds,
            "statements": statement_seconds,
            "ab1_statements": time.monotonic() - t0,
        },
    )


# --- AQ2: rd_at -------------------------------------------------------------------


@dataclass(frozen=True)
class RdAt:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    rd: float | None = None  # TTM(rd_expense_ytd)
    assets: float | None = None  # the mean total assets


_known = r23._known
_quarter_back = r23._quarter_back
_year_before_q4 = r23._year_before_q4
_ttm = r23._ttm


def _rows(known: dict[date, RdStatement], quarter: date):
    """(q, the year before's Q4 or None for a Q4, q − 4), any of them None
    when not known."""

    annual = quarter.month == 12
    q4 = None if annual else known.get(_year_before_q4(quarter))
    return known.get(quarter), q4, known.get(_quarter_back(quarter, LAG))


def _rd_rows(quarter: date, now, q4, back) -> list:
    return [now] if quarter.month == 12 else [now, q4, back]


def _says_not_applicable(row: RdStatement) -> bool:
    return RD in row.not_applicable


def _financial_code(row: RdStatement) -> bool:
    return row.industry in FINANCIAL_CODES


def _total_only(row: RdStatement) -> bool:
    return row.opex is not None and row.selling is None and row.admin is None


def rd_at(ctx: Context, item: lib.Series, day: date, quarter: date) -> RdAt:
    """AQ2 第 4～8 點 and 實作釋義 on T (``day``) for the deadline's ``quarter``;
    the reasons in ``MISSING_ORDER``, only the first counted."""

    known = _known(ctx.statements.get(item.instrument_id, []), day)
    if not known or max(known) != quarter:
        return RdAt(None, "stale")
    now, q4, back = _rows(known, quarter)
    annual = quarter.month == 12
    if back is None or (not annual and q4 is None):
        return RdAt(None, "rows")
    rd_rows = _rd_rows(quarter, now, q4, back)
    if _says_not_applicable(now) != _financial_code(now):  # q's row only
        return RdAt(None, "mismatch")
    if any(_says_not_applicable(row) for row in rd_rows):
        return RdAt(None, "financial")
    empty = next((row for row in rd_rows if row.rd is None), None)
    if empty is not None:
        return RdAt(None, "total_only" if _total_only(empty) else "no_rd_line")
    if now.assets is None or back.assets is None:
        return RdAt(None, "assets_null")
    rd = _ttm(now.rd, None if annual else q4.rd, back.rd, annual)
    assets = (now.assets + back.assets) / 2
    if assets <= ASSETS_MIN:
        return RdAt(None, "assets", rd, assets)
    return RdAt(rd / assets, None, rd, assets)


def operating_ttm(ctx: Context, item: lib.Series, day: date, quarter: date):
    """第 9 點 ③ (OPERATING_RULE): TTM(operating_income_ytd) on the rows
    ``rd_at`` read, or None."""

    known = _known(ctx.statements.get(item.instrument_id, []), day)
    now, q4, back = _rows(known, quarter)
    annual = quarter.month == 12
    rows = _rd_rows(quarter, now, q4, back)
    if any(row is None or row.operating is None for row in rows):
        return None
    return _ttm(
        now.operating,
        None if annual else q4.operating,
        None if annual else back.operating,
        annual,
    )


def financial_name(ctx: Context, item: lib.Series, day: date, quarter: date) -> bool:
    """第 9 點 ① (FINANCIAL_NAMES_RULE): q's row says a financial format."""

    row = _known(ctx.statements.get(item.instrument_id, []), day).get(quarter)
    return row is not None and (_financial_code(row) or _says_not_applicable(row))


def foreign_late(ctx: Context, item: lib.Series, day: date, quarter: date) -> bool:
    """``round23_research.foreign_late`` on AQ2's rows (``--coverage-only``)."""

    return r23.foreign_late(ctx, item, day, quarter)


# --- the plans --------------------------------------------------------------------


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None: the
    session after the first event day in the segment (as X7's)."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    if first_day is None:
        base = ex.start_index(sessions, spec["start"])
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    found = [at for at, _q in r14.quarter_events(sessions) if at >= base]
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
    turnover: dict[str, list[float]] = field(default_factory=dict)
    rebalances: list[dict[str, Any]] = field(default_factory=list)


_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_timed = r23._timed
delisted_by_year = r23.delisted_by_year
turnover_shares = r29.turnover_shares
turnover_summary = r29.turnover_summary


def _gone(ctx: Context, members, missing: set[int]) -> tuple[int, int]:
    """第 9 點 ⑤ (as ``round23_research._gone``, on this module's
    ``DELISTED_STATUSES``): (the delisted or transferred members, those with
    ``rd_at`` missing)."""

    gone = gone_missing = 0
    for item, _k in members:
        if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
            gone += 1
            gone_missing += item.instrument_id in missing
    return gone, gone_missing


def _exchange(ctx: Context, instrument_id: int) -> str:
    return ctx.panel.symbols.get(instrument_id, ("", "", ""))[0]


def _other_value(ctx: Context, name: str, item: lib.Series, day: date, quarter: date):
    if name == AH1:
        return r25.book_lev(ctx, item, day, quarter).value
    if name == AG2:
        return r24.cash_to_assets(ctx, item, day, quarter).value
    if name == AB1:
        return r20.op_margin_4q(ctx.ab1, item, day, quarter).value
    return r23.pb(ctx, item, day).value


def _other_spec(name: str) -> dict[str, Any]:
    return {
        AH1: r25.HYPOTHESES,
        AG2: r24.HYPOTHESES,
        AB1: r20.HYPOTHESES,
        AF1: r23.HYPOTHESES,
    }[name][name]


def other_names(ctx: Context, name: str, day: date, members, quarter: date) -> set[int]:
    """AH1's, AG2's, AB1's or AF1's list on ``day`` (OVERLAP_RULE: the
    tool's 第 1 版 ``HYPOTHESES[name]``: ``book_lev`` low first,
    ``cash_to_assets`` high first, ``op_margin_4q`` high first, ``pb`` low
    first; ``round5_research.order_key``, 20, as their ``plan_events``); none
    before its first signal day."""

    def run() -> set[int]:
        spec = _other_spec(name)
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        start = ex.start_index(ctx.panel.sessions, spec["start"])
        if start is None or day < ctx.panel.sessions[start]:
            return set()
        rows = sorted(
            (
                r5.order_key(
                    {feature: _other_value(ctx, name, item, day, quarter)},
                    keys,
                    pr.tie_break(day, item.instrument_id),
                ),
                item.instrument_id,
            )
            for item, _k in members
        )
        return {instrument_id for _key, instrument_id in rows[: spec["top"]]}

    return _timed(ctx, f"{name.lower()}_order", run)


def turnover_of(ctx: Context, item: lib.Series, k: int) -> float | None:
    """``explore_research.turnover_60`` of the member on T (its bar ``k``)."""

    return ex.turnover_60(ctx.base, item, k)


def plan_events(ctx: Context, name: str, first: int, last: int, keep_rows=True) -> Plan:
    """AQ2 第 1～9 點: the event days of the segment, ``rd_at`` in T's
    population high first, 20, a missing value not listed, held to the next
    event day (X7); the listed counts, the turnover rank shares and AH1's,
    AG2's, AB1's, AF1's lists on the same days."""

    spec = HYPOTHESES[name]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={f"{name}_{other}": {} for other in OVERLAPS})
    top = spec["top"]
    keys = tuple(spec["keys"])
    every = r14.quarter_events(sessions)
    following = {at: nxt for (at, _q), (nxt, _n) in zip(every, every[1:])}
    feature = keys[0][0]
    for at, quarter in every:
        if not first - 1 <= at <= last - 1:
            continue
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        year = _year(out.coverage, day, len(members))
        out.signal_days += 1
        out.event_days += 1
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, k in members:
            got = rd_at(ctx, item, day, quarter)
            reasons[got.reason] += 1
            rows.append((item, got, pr.tie_break(day, item.instrument_id)))
        ctx.seconds[feature] += time.perf_counter() - t0
        listed = [row for row in rows if row[1].value is not None]
        listed.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = listed[:top]
        names = [item.instrument_id for item, _g, _t in chosen]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        markets = Counter(_exchange(ctx, i) for i in names)
        operating = {
            item.instrument_id: operating_ttm(ctx, item, day, quarter)
            for item, _g, _t in chosen
        }

        def shares() -> dict[int, float]:
            found = {}
            for item, k in members:
                value = turnover_of(ctx, item, k)
                if value is not None:
                    found[item.instrument_id] = value
            return turnover_shares(found)

        ranks = _timed(ctx, TURNOVER, shares)
        mine = [ranks[i] for i in names if i in ranks]
        others = {
            other: other_names(ctx, other, day, members, quarter) for other in OVERLAPS
        }
        event = {
            "signal_date": day.isoformat(),
            "quarter": quarter.isoformat(),
            "members": len(members),
            "valued": reasons[None],
            **{key: reasons[key] for key in COVERAGE_KEYS[name]},
            "zero": sum(1 for _i, got, _t in listed if got.value == 0),
            "negative": sum(1 for _i, got, _t in listed if got.value < 0),
            "names": len(chosen),
            "twse": markets["TWSE"],
            "tpex": markets["TPEx"],
            "financial_names": sum(
                1 for item, _g, _t in chosen if financial_name(ctx, item, day, quarter)
            ),
            "operating_negative": sum(
                1 for v in operating.values() if v is not None and v < 0
            ),
            "operating_missing": sum(1 for v in operating.values() if v is None),
            "turnover_valued": len(mine),
            "turnover_median": statistics.median(mine) if mine else None,
            "turnover_low": sum(1 for v in mine if v <= LOW_SHARE),
            **{
                f"{other.lower()}_common": len(set(names) & others[other])
                for other in OVERLAPS
            },
            **{f"{other.lower()}_names": len(others[other]) for other in OVERLAPS},
            "delisted": gone,
            "delisted_missing": gone_missing,
        }
        event["foreign_stale"] = _timed(
            ctx,
            "foreign",
            lambda: sum(
                1
                for item, got, _t in rows
                if got.reason == "stale" and foreign_late(ctx, item, day, quarter)
            ),
        )
        for key in ("valued", *COVERAGE_KEYS[name], "zero", "negative", "names",
                    "twse", "tpex", "financial_names", "operating_negative",
                    "operating_missing", "delisted", "delisted_missing",
                    "foreign_stale"):  # fmt: skip
            _add(year, key, event[key])
        year["min_valued"] = min(
            year.get("min_valued", event["valued"]), event["valued"]
        )
        year.setdefault("events", []).append(event)
        out.turnover.setdefault(str(day.year), []).extend(mine)
        if not keep_rows:
            continue
        overlap = {}
        for other in OVERLAPS:
            share = overlap_share(names, others[other])
            overlap[other] = share
            if share is not None:
                out.overlap[f"{name}_{other}"].setdefault(str(day.year), []).append(
                    share
                )
        out.rebalances.append({**event, "overlap": overlap})
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _ in members]
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        for place, (item, got, tie) in enumerate(chosen, 1):
            values = {"quarter": quarter.isoformat(), "rd_at": got.value,
                      "rd_ttm": got.rd, "mean_assets": got.assets,
                      "operating_ttm": operating[item.instrument_id],
                      "turnover_share": ranks.get(item.instrument_id)}  # fmt: skip
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    return out


overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
_window_facts = r5._window_facts


def missing_by_year(coverage: dict[str, Any]) -> dict[str, Any]:
    """第 9 點 ①／``--coverage-only``: by year the event days, the members,
    each reason's count and share of the members, the least valued day."""

    out = {}
    for year, row in sorted(coverage.items()):
        members = row["members"]
        valued = row.get("valued", 0)
        out[year] = {
            "events": row["days"],
            "members": members,
            "valued": valued,
            "min_valued": row.get("min_valued"),
            "missing_share": (members - valued) / members if members else None,
            **{key: row.get(key, 0) for key in MISSING_ORDER},
            "shares": {
                key: row.get(key, 0) / members if members else None
                for key in MISSING_ORDER
            },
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
    """AQ2 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_events(ctx, name, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result["coverage"] = planned.coverage
    result["missing"] = missing_by_year(planned.coverage)
    result["delisted"] = delisted_by_year(planned.coverage)
    result["turnover"] = turnover_summary(planned.turnover)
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
turnover_lines = r29.turnover_lines
# the missing reasons' column names (report only)
MISSING_LABELS = {
    "stale": "最新一季不對",
    "rows": "要用的季沒有列",
    "mismatch": "`not_applicable` 和產業碼不一致",
    "financial": "金融格式",
    "total_only": "只報合計",
    "no_rd_line": "沒有研發一行",
    "assets_null": "`total_assets` 是 NULL",
    "assets": "平均總資產 ≤ 0",
}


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
    """Each event day: the members, the valued, each reason, the list."""

    head = ["事件日", "對應的季", "母體檔次", "有 `rd_at` 的檔數",
            *(MISSING_LABELS[key] for key in MISSING_ORDER), "缺值比例",
            "`rd_at` 是 0", "TTM 研發 < 0", "名單檔數", "上市", "上櫃", "名單裡金融格式",
            "成交金額名次分位中位數", "（≤ 0.2）",
            *(f"和 {other} 共同" for other in OVERLAPS),
            "外國發行人 Q2（8/14）", "母體裡的下市、轉板股", "（其中缺值）"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | " + " | ".join("---:" for _ in head[2:]) + " |",
    ]
    for _year_, row in sorted(coverage.items()):
        for e in row.get("events", []):
            missing = e["members"] - e["valued"]
            foreign = f"{e['foreign_stale']:,}" if e["quarter"][5:7] == "06" else "—"
            cells = [e["signal_date"], e["quarter"], f"{e['members']:,}",
                     f"{e['valued']:,}", *(f"{e[key]:,}" for key in MISSING_ORDER),
                     _share(missing, e["members"]), f"{e['zero']:,}", f"{e['negative']:,}",
                     f"{e['names']:,}", f"{e['twse']:,}", f"{e['tpex']:,}",
                     f"{e['financial_names']:,}", _pct(e["turnover_median"], 1),
                     f"{e['turnover_low']:,}",
                     *(f"{e[other.lower() + '_common']:,}／{e[other.lower() + '_names']:,}"
                       for other in OVERLAPS),
                     foreign, f"{e['delisted']:,}", f"{e['delisted_missing']:,}"]  # fmt: skip
            lines.append("| " + " | ".join(cells) + " |")
    return lines


def missing_lines(rows: dict[str, Any]) -> list[str]:
    """第 9 點 ①: by year, each reason's count and share of the members."""

    lines = [
        "| 年 | 事件日 | 母體檔次 | 有值 | 單日最少有值 | 缺值比例 | "
        + " | ".join(MISSING_LABELS[key] for key in MISSING_ORDER)
        + " |",
        "| --- | ---: | ---: | ---: | ---: | ---: | "
        + " | ".join("---:" for _ in MISSING_ORDER)
        + " |",
    ]
    for year, row in rows.items():
        cells = [year, f"{row['events']:,}", f"{row['members']:,}", f"{row['valued']:,}",
                 f"{row['min_valued']:,}" if row["min_valued"] is not None else "—",
                 _pct(row["missing_share"], 1),
                 *(f"{row[key]:,}（{_pct(row['shares'][key], 1)}）"
                   for key in MISSING_ORDER)]  # fmt: skip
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
        f"## 每次調倉（{name} 第 9 點 ②③⑥，只列出、不判定）",
        "",
        OVERLAP_NOTE["listed"] + "。",
        "",
        OVERLAP_NOTE["operating"] + "。",
        "",
        "| 事件日 | 對應的季 | 母體檔次 | 有 `rd_at` | 名單檔數 | 上市 | 上櫃 | 名單裡金融格式 "
        "| 投入比例 | TTM 營業利益 < 0 | （營業利益缺值） | 成交金額名次分位中位數 "
        + "".join(f"| 和 {other} 的重疊 " for other in OVERLAPS)
        + "|",
        "| --- | --- | " + " | ".join("---:" for _ in range(10 + len(OVERLAPS))) + " |",
        *(
            f"| {e['signal_date']} | {e['quarter']} | {e['members']:,} | {e['valued']:,} "
            f"| {e['names']:,} | {e['twse']:,} | {e['tpex']:,} | {e['financial_names']:,} "
            f"| {_pct(e.get('invested'), 1)} | {e['operating_negative']:,} "
            f"| {e['operating_missing']:,} | {_pct(e['turnover_median'], 1)} "
            + "".join(f"| {_pct(e['overlap'][other], 1)} " for other in OVERLAPS)
            + "|"
            for e in rebalances
        ),
    ]
    invested = [e["invested"] for e in rebalances if e.get("invested") is not None]
    names = [e["names"] for e in rebalances]
    lines += [
        "",
        f"平均每次調倉 {lib.num(statistics.fmean(names), 1)} 檔、平均投入比例 "
        f"{_pct(statistics.fmean(invested) if invested else None, 1)}"
        f"、名單裡 TTM 營業利益 < 0 的共 {sum(e['operating_negative'] for e in rebalances):,} 檔次"
        "（和 AH1、AG2、AB1、AF1 的重疊見下）。",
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
    for other in OVERLAPS:
        key = f"{name}_{other}"
        if key in result.get("overlap", {}):
            lines += _yearly_lines(
                f"## 和 {other} 的重疊（{name} 第 9 點 ④）",
                OVERLAP_NOTE[key],
                result["overlap"][key],
                lambda v: _pct(v, 1),
            )
    if result.get("turnover"):
        lines += [
            f"## 成交金額名次分位（{name} 第 9 點 ⑥，只列出、不判定）",
            "",
            OVERLAP_NOTE["turnover"] + "。",
            "",
            *turnover_lines(result["turnover"]),
            "",
        ]
    if result.get("missing"):
        lines += [
            f"## 依年的缺值（{name} 第 9 點 ①，只列出、不判定）",
            "",
            *missing_lines(result["missing"]),
            "",
        ]
    if result.get("delisted"):
        lines += [
            f"## 依年的下市、轉板股（{name} 第 9 點 ⑤，只列出、不判定）",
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
    for key, part in (result.get("overlap") or {}).items():
        row[f"overlap_{key.split('_')[1].lower()}"] = {
            k: part[k] for k in ("days", "mean")
        }
    if result.get("turnover"):
        row["turnover_median"] = result["turnover"]["median"]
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
        OVERLAP_NOTE["AQ2_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十二輪：AQ2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AQ2 是 X7 的事件日帳戶（`explore_research.simulate_events`），"
        "事件日是 `round14_research.quarter_events`；日數是有淨值的交易日",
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
        for other in OVERLAPS:
            part = row.get(f"overlap_{other.lower()}")
            if part:
                listed.append(
                    f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
                )
        if "turnover_median" in row:
            listed.append(
                f"- {name} 名單的成交金額名次分位中位數 {_pct(row['turnover_median'], 1)}"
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
    f"- AQ2：{DEGENERATE['AQ2']}。每個事件日一列；「外國發行人 Q2（8/14）」是 8/14 事件日因最新一季不是對應的那一季缺值、"
    "而那一季的列照外國發行人的 Q2 期限（`data_json` 的 `deadline_rule`）在 T 之後才可得的檔數，只數、不讀它的值（"
    + OVERLAP_NOTE["AQ2_foreign"]
    + "）；「和 AH1 共同」等是 AQ2 名單和同一個 T 算的 AH1、AG2、AB1、AF1 前 20 名共同的檔數／它們的名單檔數，"
    "`--coverage-only` 不算重疊比例，各段的 `summary.md` 才列；`ah1_order`、`ag2_order`、`ab1_order`、`af1_order` "
    "是算它們名單的時間",
    "- 名單（第 9 點 ②⑥）：" + OVERLAP_NOTE["listed"] + "；" + OVERLAP_NOTE["turnover"],
    "- 「依年的下市、轉板股」：" + OVERLAP_NOTE["delisted"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AQ2 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有（全部缺值）'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、事件日的 `pb`（AF1 的名單）"
        f"{load_seconds.get('valuations', 0):.0f} 秒、`quarterly_statements` 與標的狀態 "
        f"{load_seconds.get('statements', 0):.0f} 秒、AB1 的季報（`fundamental_snapshots`）"
        f"{load_seconds.get('ab1_statements', 0):.0f} 秒），"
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
        events = [
            e for year in row["coverage"].values() for e in year.get("events", [])
        ]
        least = min(events, key=lambda e: e["valued"]) if events else None
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            "探索段前先提問的三種情況（統籌決定 7410959447）：",
            "",
            "- 有值的母體檔數最少的事件日："
            + (
                f"{least['signal_date']}，{least['valued']:,} 檔"
                f"（{'不到' if least['valued'] < 100 else '不少於'} 100）"
                if least
                else "—"
            ),
            f"- 名單裡金融格式：共 {sum(e['financial_names'] for e in events):,} 檔次",
            "- 依年的缺值比例有沒有明顯斷點：看下面「依年的缺值」",
            "",
            *coverage_lines(name, row["coverage"]),
            "",
            "依年的缺值：",
            "",
            *missing_lines(row["missing"]),
            "",
            "成交金額名次分位：",
            "",
            *turnover_lines(row["turnover"]),
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(name, row["delisted"]),
            "",
        ]
    lines += [
        "某個事件日 `rd_at` 有值的母體檔數不到 100、依年的缺值比例有明顯斷點，或名單裡有金融格式時，"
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
        row = {
            "window": result["window"],
            "coverage": result.get("coverage", {}),
            "missing": result.get("missing", {}),
            "delisted": result.get("delisted", {}),
            "turnover": result.get("turnover", turnover_summary({})),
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
    """The exploration and the validation need both tables: without
    ``quarterly_statements`` every value would be missing, without
    ``valuation_daily`` AF1's list (the overlap) would be the hash's."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第三十二輪「需要的資料」)"
        for name in ("valuation_daily", STATEMENT_TABLE)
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
        help="exploration (required, not with --coverage-only): AQ2; each runs "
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
