"""Round 56 of the new-strategy exploration: BV1 (#1588).

docs/spec/evidence.md 第五十六輪：BV1 and 第五十六輪實作釋義: the hypothesis
was registered (commit ``d3bcc94c``, #1585, decision 7684430607) before
anyone ran a tool on it.  Nothing here is a command-line option: a change of
a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round55_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BV1 is one account
(``explore_research.simulate_events``, X7's event-day account, ``top`` 20)
on K2's four deadlines (``round14_research.quarter_events``); the window
(``round14_research.segment_window``), the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``
through ``round42_research.reduction_adjusted``), ``explore_judge``, AF2's
latest quarter, its ``period_end`` reading and its financial codes
(``round23_research``), the monthly revenues of the panel
(``feature_evidence._revenues_known``), the lists of the overlap (AF2, P2,
AB1, AG2, AH1, BM1, X7, A2, AV1 through their own tools),
``explore_research.turnover_60``, the rank shares, the industries, the
statuses, the overlap share, the Spearman, the gate, the ledgers and the
ledger's write check are imported.  New here are only NOA, REV12,
``d_ato``, 第 16 點's listed parts and the reference.

Each event day T (after its close; only ``quarterly_statements`` and
``monthly_revenues`` rows with ``announcement_date`` ≤ T):

- NOA(x) = (total_assets − cash − Σ the 7 short-term investments −
  other_current_financial_assets) − (total_liabilities − Σ the 5 debts), x =
  q, q−4, q−8 by ``period_end``;
- REV12(x): the 12 monthly revenues to x's quarter-end month;
- ``d_ato`` = REV12(q) ÷ mean(NOA(q), NOA(q−4)) − REV12(q−4) ÷
  mean(NOA(q−4), NOA(q−8)); large first among the valued, ties by
  sha256(<T>:<instrument_id>); the first 20, 1/20 of T+1's cash each, held
  to the next event day's close.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.478 (99 hypotheses) on the validation.  Before
the used segment is loaded the validation's panel is let go (PR #905
review).  ``--coverage-only`` writes counts of the exploration and the
validation (each loaded to its own end), no return at all.  ``picks.csv``
and ``trades.csv`` name companies: they stay in the local output folder, a
README beside them says so.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import math
import statistics
import sys
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import feature_evidence as fe  # noqa: E402
import mainstream_research as ms  # noqa: E402
import model_features as mf  # noqa: E402
import model_research as mr  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round16_research as r16  # noqa: E402
import round17_research as r17  # noqa: E402
import round20_research as r20  # noqa: E402
import round23_research as r23  # noqa: E402
import round24_research as r24  # noqa: E402
import round25_research as r25  # noqa: E402
import round26_research as r26  # noqa: E402
import round29_research as r29  # noqa: E402
import round32_research as r32  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round50_research as r50  # noqa: E402
import round55_research as r55  # noqa: E402

VERSION = 1
DESIGN = "1588"
TOOL = "round56_research"
REGISTRATION_COMMIT = "d3bcc94c"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1585#issuecomment-7684430607"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 15 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS, rule "
    "quarterly): the exploration's first event day from the start, a later "
    "segment's first event day from the session before its first day; equity "
    "from the session after it; each segment simulated on its own, reading "
    "the bars, the revenues, the statements and the member snapshots to its "
    "last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第五十六輪 門檻: 1 − Φ(z) = 0.025 ÷ 99, z = 3.4781, 3.478 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.478
ROUND = 56
ROUND_SIZE = 1
# the 98 of round 55's paragraph and BV1
CUMULATIVE = 99
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars and the monthly "
    "revenues with announcement_date <= the last day (explore_research."
    "load_context), the quarterly_statements rows with announcement_date <= "
    "the last day (BV1's and the overlap's lists'), the overlap's other tables "
    "to the last day (round15_research.load_statements, model_features' "
    "tables of AV1), the member snapshots to the last day "
    "(mainstream_research.read_members), the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
REFERENCE = "reference"
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH
# evidence.md 開頭「還原」 (#1343, #1349)
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading changes"
)

# 第 1 點 and 實作釋義「事件日與持有」
EVENT_RULE = (
    "round14_research.quarter_events: the four deadlines (3/31, 5/15, 8/14, "
    "11/14; the first Monday-to-Friday session on or after it, a Saturday "
    "make-up session skipped), q the deadline's quarter; T >= FIRST_SIGNAL"
)

# 第 2、3 點 and 實作釋義「產業碼看 q 那一列」「q−4、q−8 以 period_end 對季」
STATEMENT_TABLE = r23.STATEMENT_TABLE
STATEMENT_SOURCE = r23.STATEMENT_SOURCE
ASSETS = r23.ASSETS
LIABILITIES = r25.LIABILITIES
CASH = r24.CASH
REQUIRED = (ASSETS, LIABILITIES, CASH)  # NULL: missing
INVESTMENTS = ("st_inv_fvtpl", "st_inv_fvoci", "st_inv_amortised", "st_inv_afs",
               "st_inv_htm", "st_inv_no_active_market", "st_inv_at_cost")  # fmt: skip
OTHER_FINANCIAL = "other_current_financial_assets"
DEBTS = ("short_term_borrowings", "short_term_bills_payable",
         "long_term_current_portion", "bonds_payable_noncurrent",
         "long_term_borrowings")  # fmt: skip
ZERO_WHEN_NULL = (*INVESTMENTS, OTHER_FINANCIAL, *DEBTS)  # NULL: 0 on a row of q
UNREAD = ("lease_liabilities_current", "lease_liabilities_noncurrent")  # not debts
NOA_FIELDS = (*REQUIRED, *ZERO_WHEN_NULL)  # the 16 columns
INDUSTRY_KEY = r23.INDUSTRY_KEY  # in data_json
FINANCIAL_CODES = r23.FINANCIAL_CODES  # q's row's industry code
FOREIGN_KEY = r23.FOREIGN_KEY
FOREIGN_RULE = r23.FOREIGN_RULE
# the columns read (BV1's, and the overlap's lists'): a DB without one refuses
NEEDED_COLUMNS = (
    "instrument_id", "announcement_date", "period_end", "source", "data_json",
    *NOA_FIELDS, r23.OPERATING, r23.CFO, r32.RD, r32.OPEX, r32.SELLING,
    r32.ADMIN, r50.ADVANCE, r50.CONTRACT, mf.NET,
)  # fmt: skip
NOA_FORMULA = (
    "NOA(x) = (total_assets - cash - sum(INVESTMENTS) - other_current_"
    "financial_assets) - (total_liabilities - sum(DEBTS)), x = q, q-4, q-8; on "
    "a row of the quarter a NULL of ZERO_WHEN_NULL is 0, a NULL of REQUIRED "
    "is missing; the lease liabilities not read"
)
LATEST_RULE = (
    "the latest quarter known on T (announcement_date <= T, the largest "
    "period_end of every row, round23_research._known) must be the deadline's "
    "quarter q; the financial codes read on q's row only"
)
BACK = (4, 8)  # q − 4, q − 8
BACK_RULE = (
    "q-4 and q-8 by period_end (round23_research._quarter_back) among the rows "
    "with announcement_date <= T (round23_research._known); fiscal_period not "
    "read"
)
# 第 4 點 and 實作釋義「月營收的月份對法」
REVENUE_TABLE = "monthly_revenues"
REVENUE_COLUMNS = ("instrument_id", "announcement_date", "revenue_month",
                   "revenue", "prior_year_revenue")  # fmt: skip
REVENUE_MONTHS = 12
REVENUE_RULE = (
    "REV12(x): the revenue of the 12 revenue_month (each the 1st) from x's "
    "period_end month back, that month included, each with a row announced "
    "by T and revenue not NULL (feature_evidence._revenues_known on the "
    "panel's monthly revenues); summed by math.fsum, not annualised, no 0 "
    "filled"
)
# 第 5、6 點 and 實作釋義「缺值原因的順序」
FORMULA = (
    "d_ato = REV12(q) / ((NOA(q) + NOA(q-4)) / 2) - REV12(q-4) / ((NOA(q-4) + "
    "NOA(q-8)) / 2); 0 and negative values by value"
)
NOA_MIN = 0.0  # NOA(q), NOA(q−4) or NOA(q−8) ≤ 0: missing
REVENUE_MIN = 0.0  # REV12(q) or REV12(q−4) ≤ 0: missing
MISSING_ORDER = ("stale", "financial", "rows", "fields", "noa", "months",
                 "revenue")  # fmt: skip
MISSING_RULE = (
    "in order, each name its first: stale (latest quarter not q), financial "
    "(q's industry code in FINANCIAL_CODES), rows (q-4 or q-8 without a row "
    "known on T), fields (a REQUIRED column NULL on one of the three), noa "
    "(NOA(q), NOA(q-4) or NOA(q-8) <= NOA_MIN), months (one of the 24 months "
    "without a revenue), revenue (REV12(q) or REV12(q-4) <= REVENUE_MIN); "
    "missing: ranked last, not in the sub-population, in the population and "
    "the benchmark"
)
NO_FILTER_RULE = (
    "not filtered: both markets in one order, the leases not interest-bearing "
    "debt, the foreign issuers counted (their Q2 not known on the 8/14 event "
    "day is stale, as AF2)"
)

# 第 7、8 點
ORDER = (
    "by d_ato, large first among the valued only (round5_research.order_key "
    "HIGH), ties by sha256(<T>:<instrument_id>); both markets in one order"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "1/20 of the account's cash at T+1's open each (explore_research."
    "simulate_events, top 20); fewer than 20 valued: the rest in cash; a name "
    "not bought (no bar, suspended, locked up) leaves its share in cash"
)
SALE = (
    "one account (X7): bought at T+1's open, sold at the close of the next "
    "event day T' (explore_research.simulate_events), the new list bought at "
    "T'+1's open"
)
BENCHMARK = (
    "the same account rule on the same event days buys T's whole population "
    "(evidence_lib.universe, TWSE and TPEx), 1/n each"
)
SUBSET_RULE = (
    "the sub-population: T's population members with d_ato valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)
DELISTED_STATUSES = r23.DELISTED_STATUSES
REFERENCE_REASON = "months"
REFERENCE_RULE = (
    "the reference: T's population less the members whose instruments.status "
    "is in DELISTED_STATUSES and whose missing reason on T is "
    "REFERENCE_REASON; the other reasons kept; 1/n each, the same account "
    "rule (listed only)"
)
FIRST_SIGNAL = date(2015, 5, 15)
VALIDATION_FIRST_EVENT = date(2020, 3, 31)

# 第 16 點: the listed parts
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
LOW_SHARE = r29.LOW_SHARE
RANK_RULE = (
    "a name's rank share (round29_research.turnover_shares): (the valued "
    "below it + 1) / the valued, the smallest 1/n, the largest 1; the median "
    "over the list"
)
CONCENTRATION = ("noa_assets", "ato_back", "revenue_growth", "noa_growth")
CONCENTRATION_RULE = (
    "the list's rank shares among the sub-population (RANK_RULE) of: "
    "noa_assets = mean(NOA(q), NOA(q-4)) / mean(total_assets(q), "
    "total_assets(q-4)); ato_back = REV12(q-4) / mean(NOA(q-4), NOA(q-8)); "
    "revenue_growth = REV12(q) / REV12(q-4) - 1; noa_growth = (NOA(q) + "
    "NOA(q-4)) / (NOA(q-4) + NOA(q-8)) - 1"
)
AF2, P2, AB1, AG2, AH1, BM1, X7, A2, AV1 = (
    "AF2", "P2", "AB1", "AG2", "AH1", "BM1", "X7", "A2", "AV1",
)  # fmt: skip
OVERLAPS = (AF2, P2, AB1, AG2, AH1, BM1, X7, A2, AV1)
# 統籌已定 (#1588): each list's tool and version, checked when run
OVERLAP_TOOLS = {
    AF2: ("round23_research", 1),
    P2: ("round15_research", 1),
    AB1: ("round20_research", 1),
    AG2: ("round24_research", 1),
    AH1: ("round25_research", 1),
    BM1: ("round50_research", 1),
    X7: ("explore_research", 2),
    A2: ("round17_research", 1),
    AV1: ("model_research", 1),
}
OVERLAP_RULE = (
    "each list on the same T by its own tool: AF2 round50_research.af2_names "
    "(round23_research HYPOTHESES['AF2']); P2 round16_research.p2_names "
    "(round15_research.margins_up); AB1, AG2, AH1 round32_research."
    "other_names; BM1 round50_research.cpl_chg large first among the valued, "
    "20; X7 and A2 the list of their latest event day on or before T "
    "(explore_research.event_days; X7 round17_research.x7_names, A2 "
    "round17_research.sales_growth_36 small first, 20, as plan_a2); AV1 "
    "model_research.ranked on T (model_features.day_of), 20; none before a "
    "list's own start; |BV1's list ∩ it| / BV1's names "
    "(round10_research.overlap_share); a day without either list not "
    "averaged, counted apart"
)
SPEARMAN_RULE = (
    "Spearman of d_ato and AF2's accruals_4q among the sub-population with "
    "accruals_4q valued (round55_research.spearman: ties their mean rank); "
    "fewer than 2 or no spread: none"
)
LISTED_RULES = {
    "events": (
        "each event day: the population, the sub-population, the list and "
        "each missing reason (MISSING_ORDER); rows and noa split by the "
        "quarter (q-4, or q-8 only; q or q-4, or q-8 only)"
    ),
    "reference": REFERENCE_RULE,
    "delisted": (
        "by T's year, the population members whose instruments.status is in "
        "DELISTED_STATUSES, those of them with d_ato missing "
        "(round23_research.delisted_by_year) and by reason"
    ),
    "concentration": CONCENTRATION_RULE,
    "turnover": (
        "the list's rank share among the population's explore_research."
        "turnover_60 on T (RANK_RULE)"
    ),
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "subset": SUBSET_RULE,
    "invested": (
        "the simulation's mean invested share and the unsold share; "
        "--coverage-only: each event day with a list, its names bought at T+1 "
        "(a bar, not suspended, not locked up) ÷ 20, the mean"
    ),
    "overlaps": OVERLAP_RULE,
    "spearman": SPEARMAN_RULE,
    "unrestricted": (
        "not limited to the population, every instrument of the panel: each "
        "missing reason and d_ato valued"
    ),
}
# 範圍第 5 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1139, VALIDATION: 1153}
REGISTERED_EVENTS = {
    EXPLORATION: (19, date(2015, 5, 15), date(2019, 11, 14)),
    VALIDATION: (19, date(2020, 3, 31), date(2024, 8, 14)),
}
REGISTERED_FIELDS = (
    "latest", "financial", "rows_q4", "rows_q8", "noa_recent", "noa_q8",
    "months", "valued", "approximate", "valued_population", "delisted",
    "delisted_months", "subset",
)  # fmt: skip
# 第 15 點「依事件日的檔數」, column by column (REGISTERED_FIELDS)
REGISTERED_COUNTS = {
    date(2015, 5, 15): (1595, 30, 70, 30, 21, 3, 131, 1309, 466, 379, 47, 34, 379),
    date(2015, 8, 14): (1711, 0, 97, 7, 37, 5, 167, 1395, 372, 302, 45, 31, 300),
    date(2015, 11, 16): (1611, 30, 58, 33, 23, 3, 129, 1333, 450, 365, 49, 35, 364),
    date(2016, 3, 31): (1811, 47, 89, 7, 30, 5, 189, 1441, 477, 409, 39, 32, 408),
    date(2016, 5, 16): (1634, 28, 59, 37, 22, 2, 128, 1355, 360, 299, 31, 23, 298),
    date(2016, 8, 15): (1740, 0, 43, 6, 36, 9, 197, 1446, 460, 395, 39, 31, 392),
    date(2016, 11, 14): (1653, 29, 62, 33, 19, 6, 119, 1382, 332, 278, 30, 24, 277),
    date(2017, 3, 31): (1825, 46, 36, 15, 30, 4, 195, 1496, 499, 431, 39, 28, 431),
    date(2017, 5, 15): (1662, 29, 44, 37, 24, 4, 112, 1410, 424, 361, 41, 31, 360),
    date(2017, 8, 14): (1760, 0, 37, 2, 34, 6, 156, 1521, 468, 400, 47, 35, 399),
    date(2017, 11, 14): (1678, 29, 47, 34, 21, 6, 106, 1433, 506, 440, 43, 32, 440),
    date(2018, 4, 2): (1847, 44, 39, 0, 30, 8, 168, 1554, 499, 433, 46, 32, 431),
    date(2018, 5, 15): (1703, 29, 54, 24, 29, 4, 101, 1461, 437, 378, 34, 24, 378),
    date(2018, 8, 14): (1782, 0, 38, 1, 47, 5, 133, 1555, 413, 358, 33, 23, 356),
    date(2018, 11, 14): (1717, 28, 55, 30, 29, 2, 89, 1482, 338, 292, 24, 14, 292),
    date(2019, 4, 1): (1867, 43, 40, 3, 33, 4, 147, 1594, 443, 398, 25, 15, 397),
    date(2019, 5, 15): (1720, 28, 42, 34, 31, 7, 85, 1491, 451, 394, 23, 14, 394),
    date(2019, 8, 14): (1805, 0, 45, 5, 54, 6, 108, 1584, 433, 386, 22, 11, 386),
    date(2019, 11, 14): (1730, 28, 30, 41, 35, 2, 77, 1515, 433, 383, 21, 11, 383),
}
# 第 15 點 the validation's ranges (before the other financial assets were
# taken off: the sub-population held against them)
REGISTERED_RANGES = {
    "valued": (1539, 1752),
    "valued_population": (392, 778),
    "delisted": (6, 30),
    "delisted_months": (1, 17),
}
REGISTERED_SHARE = 0.10  # the sub-population off the registered by more than 10 % asks
FEW_NAMES = 20  # an event day with fewer valued names than N asks
Q2_MONTH = 6  # the 8/14 deadline's quarter: no financial format expected
DAYS_RULE = (
    "第 15 點的段內交易日數研究 DB 的 TAIEX trading_date（panel 的 index_close），"
    "探索段從 2015-05-15、驗證段從 2020-01-02 數到段末"
)

# The registration (docs 第五十六輪：BV1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BV1": {
        "engine": EVENTS,
        "direction": "基本面：營運效率的改善（不在原本的四個方向裡）",
        "label": "每季法定期限的事件日，`d_ato`（近 12 個月營收 ÷ 本季與去年同季淨營運資產的平均，"
        "減去年同季的同一個值）大者先取 20 檔",
        "rule": "quarterly",
        "keys": (("d_ato", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BV1": "① 原文沒讀全文：分母、NOA 的科目、控制變數與報酬數字，出處是 CZ 的程式與 Amir 等 (2011) 的轉述（決定第 1 點）。"
    "原文是年資料的迴歸，沒有組合排序；"
    "② NOA 的口徑：減法式含長期投資（CZ 的加法式不含）；租賃不算有息負債；扣掉的其他金融資產也含受限制存款；"
    "一年內到期長期負債沒拆出來的存 NULL、當 0，有息負債可能低估、NOA 偏小；"
    "③ 存活者偏差：下市股的月營收大多補不到（RESEARCH_DB #786 的 `not_public` 130 檔等），排出子集、母體仍含它們，"
    "偏差方向對假設有利；探索段每個事件日近似母體裡 NOA 有值、營收缺的下市、轉板股 11～35 檔。看第 16 點的對照基準。"
    "`quarterly_statements` 本身含下市、轉板（剩下的缺口同 AF2 第 8 點）；"
    "④ IFRS 9／16 的斷點：靠「扣其他金融資產」與「租賃不算債」處理；兩個制度下分類不一樣的其他項目照存，不另調；"
    "⑤ 前 20 名是尾端：子集每次 278～440 檔（探索段），20 檔約是前 4.5%～7.2%。"
    "不縮放的 ΔATO 在 NOA 小、週轉率高的公司變動大，名單可能集中在那裡；看第 16 點的集中度；"
    "⑥ 反面與衰退：CZ 發表後約剩 31%；做多那一邊比做空小（樣本內 Q5 比五組平均高 0.12 個百分點、Q1 低 0.17）；"
    "MP 的平均衰退、HXZ 沒收、GHZ 沒核實（第 17 點）；"
    "⑦ 和文獻的差別：季資料的近 12 個月（文獻是年資料）、每季期限換倉、整個母體等權取 20 只做多"
    "（CZ 是五分位、每年 6 月調倉）；三個 NOA 都 > 0（CZ 只在 ATO < 0 時缺值）；NOA 是減法式；"
    "沒有 `abs(prc)>5`（母體用均量門檻）；營收是月營收的合計；"
    "⑧ 整包存的是更正後的值：同 AF2 限制；月營收的更正也以 MOPS 頁為準（DATA_SOURCES「兩個來源同一個月」）；"
    "⑨ 外國發行人的 Q2：同 AF2 限制，8/14 不成訊號",
}
# The degenerate cases as the code judges them (第五十六輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BV1": "缺值的原因依序判、每檔只算第一個：最新一季（`announcement_date` ≤ T 的 `quarterly_statements` 列中期末最晚的一季）"
    "不是事件日對應的那一季 q、q 那一列 `data_json` 的產業碼是 `basi`／`fh`／`ins`／`bd`（金融格式，q−4、q−8 是別的格式也照 q）、"
    "q−4 或 q−8 沒有列（以 `period_end` 對季，`announcement_date` ≤ T 的列才算）、三季任一季的 `total_assets`、"
    "`total_liabilities`、`cash` 是 NULL、NOA(q)、NOA(q−4)、NOA(q−8) 任一個 ≤ 0、REV12(q)、REV12(q−4) 要用的 24 個月任一個月缺"
    "（`revenue_month` 以季底那個月往前 12 個月含本月，每個月都要有 `announcement_date` ≤ T、`revenue` 不是 NULL 的列）、"
    "REV12(q) 或 REV12(q−4) ≤ 0；短期投資 7 欄、`other_current_financial_assets`、有息負債 5 欄的 NULL 當 0，租賃負債不讀；"
    "缺值的不進子集，留在母體與基準；`d_ato`＝0 或是負的照值排序，不是缺值；"
    '只在有值的檔裡大者先、同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，兩市一起排，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金、不以缺值的檔遞補；名單裡買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Soliman (2008) 只讀到 SSRN 摘要；Chen & Zimmermann 讀了程式（Stata 與 Python 版）與 "
    "PredictorSummary；Amir, Kama & Livnat (2011)、McLean & Pontiff (2016) 讀了出版版全文；Fairfield & Yohn (2001)、"
    "Green, Hand & Zhang (2017) 只讀摘要；Hou, Xue & Zhang 只讀 global-q.org 的 testing portfolios 頁；"
    "台股的文獻只讀摘要（碩士論文三篇）",
    "BV1_survivor": "- 存活者偏差（BV1）：下市股的月營收大多補不到（RESEARCH_DB #786 的 `not_public` 130 檔等），"
    "因營收缺而缺值的檔排出子集、留在母體與基準，偏差方向對假設有利；報告另列對對照基準（母體去掉 T 日因營收缺而缺值的下市、轉板股）的超額；"
    "`quarterly_statements` 含之後下市、轉板的公司；依年的下市、轉板股缺值檔次在 `BV1/summary.md` 的「依年的下市、轉板股」",
    "events": "每個事件日：母體檔數、子集檔數（母體裡 `d_ato` 有值的）、名單檔數、各缺值原因的檔數（最新一季不是 q、金融格式、"
    "q−4／q−8 沒有列、總資產／負債總額／現金 NULL、NOA ≤ 0、24 個月任一個月缺、REV12 ≤ 0；沒有列另分 q−4 沒有與只有 q−8 沒有，"
    "NOA ≤ 0 另分 q 或 q−4 與只有 q−8）。只列出、不判定",
    "reference": "對照基準：T 日在母體內、`status` 是 `delisted` 或 `transferred`、而且缺值原因是「24 個月任一個月缺」的檔，"
    "從對照基準的母體拿掉，其他原因缺值的不拿掉；同一帳戶規則、同一組事件日等權。報告列 BV1 對它的超額與 t，和對母體的超額並列；"
    "判定仍只比母體",
    "concentration": "名單的集中度：名單在子集裡的名次分位中位數（每檔是（子集中比它小的檔數 + 1）÷ 子集檔數，最小的是 1／n、"
    "最大的是 1）：平均 NOA ÷ 平均總資產（本季與去年同季）、ATO(q−4)、REV12(q) ÷ REV12(q−4) − 1、平均 NOA 的年增"
    "（(NOA(q)＋NOA(q−4)) ÷ (NOA(q−4)＋NOA(q−8)) − 1）。只列出、不判定",
    "turnover": "名單在母體「60 日平均成交金額」（`explore_research.turnover_60`）的名次分位中位數，算法同上；"
    "`turnover_60` 缺值的不算。只列出、不判定",
    "industries": "名單的產業分布：每個事件日，名單依官方產業的逐月成員表（T 日取 `snapshot_date` ≤ T 的最新一份，"
    "`mainstream_research.group_members`）分的檔數，列檔數最多的 3 個產業（同數依產業代碼）與「未知」（成員表沒有這一檔）的檔數；"
    "一檔有幾個產業碼時每個碼各算一次，產業檔數加總可以大於名單檔數；成員表涵蓋 2013-01～2024-09，之後的事件日用最後一份。"
    "只列出、不改排序",
    "overlaps": "和 AF2（`round23_research`）、P2（`round15_research`）、AB1（`round20_research`）、AG2（`round24_research`）、"
    "AH1（`round25_research`）、BM1（`round50_research`）、A2（`round17_research`）、AV1（`model_research`）各第 1 版與 X7"
    "（`explore_research` 第 2 版）前 20 名的重疊比例，各輪用各自工具現行版本在同一個 T 算（X7、A2 用 T 以前最近一個它們的事件日的名單，"
    "AV1 用 T 當天的排序；本工具的 panel 經 `round42_research.reduction_adjusted` 還原減資，`model_research` 自己的 panel 不還原，"
    "AV1 的價格類特徵可能和 `model_research` 自己算的差一點，只影響這裡的重疊數字）：|BV1 的名單 ∩ 對方的名單| ÷ BV1 當天的名單檔數；BV1 或對方當天沒有名單（含對方起日以前）的事件日不計入平均，"
    "天數另列。只列出、不判定",
    "spearman": "子集 ∩ AF2 的 `accruals_4q` 有值的公司裡，`d_ato` 和 `accruals_4q` 的 Spearman 排序相關（兩邊同值取平均名次）；"
    "不到 2 檔或一邊全部同值時不算。只列出、不判定",
    "unrestricted": "不限母體的各欄（照登記段「依事件日的檔數」的口徑另列）：panel 裡全部標的的各缺值原因與 `d_ato` 有值的家數；"
    "最新一季是 q 的家數是全部減去「最新一季不是 q」",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 `d_ato` 缺值的檔次"
    "（另依原因分），另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "subset": "對子母體的超額：子母體是 T 日在母體內、`d_ato` 有值的全部股票，同一帳戶規則（X7 的事件日帳戶）等權買進、"
    "持有到下一個事件日。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 有公司代號：只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；"
    "公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json` 這類只含日期、季別、假設代號與計數的檔",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "quarter", "d_ato",
               "rev_q", "rev_q4", "noa_q", "noa_q4", "noa_q8", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "coverage", "delisted", "delisted_reasons",
                 "overlap", "spearman", "concentration", "turnover", "invested",
                 "questions", "seconds")  # fmt: skip
REASON_NAMES = {
    "stale": "最新一季不是 q",
    "financial": "金融格式",
    "rows": "q−4／q−8 沒有列",
    "fields": "總資產／負債總額／現金 NULL",
    "noa": "NOA ≤ 0",
    "months": "24 個月任一個月缺",
    "revenue": "REV12 ≤ 0",
}
CONCENTRATION_NAMES = {
    "noa_assets": "平均 NOA ÷ 平均總資產",
    "ato_back": "ATO(q−4)",
    "revenue_growth": "REV12 年增",
    "noa_growth": "平均 NOA 年增",
}


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "event": EVENT_RULE,
            "statements": {
                "table": [STATEMENT_TABLE, STATEMENT_SOURCE],
                "required": list(REQUIRED),
                "investments": list(INVESTMENTS),
                "other": OTHER_FINANCIAL,
                "debts": list(DEBTS),
                "zero": list(ZERO_WHEN_NULL),
                "unread": list(UNREAD),
                "columns": list(NEEDED_COLUMNS),
                "industry": [INDUSTRY_KEY, list(FINANCIAL_CODES)],
                "foreign": [FOREIGN_KEY, FOREIGN_RULE],
                "noa": NOA_FORMULA,
                "latest": LATEST_RULE,
                "back": [list(BACK), BACK_RULE],
                # _known, _quarter_back and the financial codes
                "af2": [r23.VERSION, r23.definitions_sha256()],
            },
            "revenues": {
                "table": [REVENUE_TABLE, list(REVENUE_COLUMNS)],
                "months": REVENUE_MONTHS,
                "rule": REVENUE_RULE,
                # _revenues_known
                "shared": fe.SHARED_VERSION,
            },
            "d_ato": {
                "formula": FORMULA,
                "noa_min": NOA_MIN,
                "revenue_min": REVENUE_MIN,
                "missing": [list(MISSING_ORDER), MISSING_RULE],
                "no_filter": NO_FILTER_RULE,
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                "reference": [
                    REFERENCE,
                    list(DELISTED_STATUSES),
                    REFERENCE_REASON,
                    REFERENCE_RULE,
                ],  # fmt: skip
                # X7's simulate_events, the population, the loading,
                # turnover_60, event_days and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
                # quarter_events, segment_window
                "k2": [
                    r14.VERSION,
                    r14.definitions_sha256(),
                    r14.DEADLINES,
                    r14.EVENT_DAY_RULE,
                ],  # fmt: skip
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, VALIDATION_FIRST_EVENT, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "statuses": list(DELISTED_STATUSES),
                "top_industries": TOP_INDUSTRIES,
                "concentration": [list(CONCENTRATION), CONCENTRATION_RULE],
                "rank": [RANK_RULE, LOW_SHARE, [r29.VERSION, r29.definitions_sha256()]],
                "overlaps": {
                    "lists": list(OVERLAPS),
                    "rule": OVERLAP_RULE,
                    "tools": {k: list(v) for k, v in OVERLAP_TOOLS.items()},
                    AF2: [r23.HYPOTHESES[AF2], r23.VERSION, r23.definitions_sha256()],
                    P2: [
                        r15.HYPOTHESES[P2],
                        r15.VERSION,
                        r15.definitions_sha256(),
                        r16.VERSION,
                        r16.definitions_sha256(),
                    ],  # fmt: skip
                    AB1: [r20.HYPOTHESES[AB1], r20.VERSION, r20.definitions_sha256()],
                    AG2: [r24.HYPOTHESES[AG2], r24.VERSION, r24.definitions_sha256()],
                    AH1: [r25.HYPOTHESES[AH1], r25.VERSION, r25.definitions_sha256()],
                    # other_names
                    "aq2": [r32.VERSION, r32.definitions_sha256()],
                    BM1: [r50.HYPOTHESES[BM1], r50.VERSION, r50.definitions_sha256()],
                    X7: [ex.HYPOTHESES[X7], ex.VERSION],
                    A2: [r17.HYPOTHESES[A2], r17.VERSION, r17.definitions_sha256()],
                    AV1: [
                        mr.HYPOTHESES[AV1],
                        mr.VERSION,
                        mr.definitions_sha256(),
                        mf.VERSION,
                    ],  # fmt: skip
                    # AV1's features read these tables
                    "av1_tables": [r26.FOREIGN_TABLE, mf.SHARES_TABLE],
                    "share": [r10.VERSION, r10.definitions_sha256()],
                    "spearman": [SPEARMAN_RULE, r55.VERSION, r55.definitions_sha256()],
                },
                "mainstream": [
                    ms.VERSION,
                    ms.definitions_sha256(),
                    ms.MEMBERS_SHA256,
                    ms.REMAP_2023,
                    ms.REMAP_BEFORE,
                ],
                "registered": [
                    REGISTERED_DAYS,
                    {k: [v[0], v[1], v[2]] for k, v in REGISTERED_EVENTS.items()},
                    list(REGISTERED_FIELDS),
                    {str(k): list(v) for k, v in REGISTERED_COUNTS.items()},
                    {k: list(v) for k, v in REGISTERED_RANGES.items()},
                    REGISTERED_SHARE,
                    FEW_NAMES,
                    Q2_MONTH,
                ],
                "days": DAYS_RULE,
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": [REASON_NAMES, CONCENTRATION_NAMES, FIELD_NAMES],
                "reduction_summary": [r37.VERSION, r37.definitions_sha256()],
                "r5": [r5.VERSION, r5.definitions_sha256()],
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
        # evidence.md 開頭「還原」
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
    """Hash of every fixed number the verdicts depend on (the event days,
    the table and its 16 columns, which NULL is 0 and which is missing, the
    leases not read, the financial codes, q's latest and q − 4／q − 8's
    reading, the revenue months, the formula, NOA > 0, the missing reasons
    in their order, the order, N, 1/20, the sale, the benchmark, the
    sub-population, the reference, the account and the tools imported with
    their hashes, the start and the bar exclusions, the listed parts, the
    overlap's lists and the registration's numbers, the member table, the
    segments, the costs, the limits, the thresholds and the adjustment).  A
    changed tool needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Statement:
    """One ``quarterly_statements`` row for BV1 (thousand NTD), None when the
    column is NULL; ``investments`` and ``debts`` in their tuples' order."""

    announced: date
    period_end: date
    industry: str | None
    assets: float | None
    liabilities: float | None
    cash: float | None
    investments: tuple[float | None, ...]
    other: float | None
    debts: tuple[float | None, ...]
    foreign: bool = False  # data_json names #1101's foreign issuers' Q2 rule


has_table = r23.has_table
columns_of = r50.columns_of
quarter_end = r50.quarter_end


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def load_statements(
    db: Path, series: dict[int, lib.Series], end: date
) -> tuple[dict[int, list[Statement]], int]:
    """第 3 點: every ``quarterly_statements`` row of ``STATEMENT_SOURCE``
    with ``announcement_date`` ≤ ``end`` (none after it read), by
    announcement; and the rows whose ``period_end`` is not a quarter's end
    (listed)."""

    out: dict[int, list[Statement]] = {}
    odd = 0
    columns = ", ".join(NOA_FIELDS)
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, announcement_date, period_end, {columns}, "
            f"json_extract(sl_json(data_json), '$.{INDUSTRY_KEY}'), "
            f"json_extract(sl_json(data_json), '$.{FOREIGN_KEY}') from {STATEMENT_TABLE} "
            "where source = ? and announcement_date is not null "
            "and announcement_date <= ? order by announcement_date, period_end",
            (STATEMENT_SOURCE, end.isoformat()),
        )
        n_inv = len(INVESTMENTS)
        for iid, announced, period_end, *values in rows:
            if iid not in series:
                continue
            *numbers, code, rule = values
            assets, liabilities, cash, *rest = (_number(v) for v in numbers)
            ended = date.fromisoformat(period_end)
            odd += not quarter_end(ended)
            out.setdefault(iid, []).append(
                Statement(
                    date.fromisoformat(announced),
                    ended,
                    code,
                    assets,
                    liabilities,
                    cash,
                    tuple(rest[:n_inv]),
                    rest[n_inv],
                    tuple(rest[n_inv + 1 :]),
                    rule == FOREIGN_RULE,
                )
            )
    finally:
        con.close()
    return out, odd


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the turnovers
    and the monthly revenues), BV1's statements, the overlap's statements
    (AF2's ``round23_research``, P2's and AB1's ``round15_research``, AG2's
    and AH1's ``round32_research`` context, BM1's ``round50_research``),
    AV1's features (``model_features``' context on the same panel), the
    member snapshots and the statuses.  One panel."""

    base: ex.Context
    statements: dict[int, list[Statement]] = field(default_factory=dict)
    af2_statements: dict[int, list[r23.QuarterStatement]] = field(default_factory=dict)
    p2_statements: dict[int, list[r15.Statement]] = field(default_factory=dict)
    aq2: Any = None  # round32_research.Context (AB1, AG2, AH1)
    bm1: Any = None  # what round50_research.cpl_chg reads
    features: Any = None  # model_features.Context (AV1)
    groups: ms.Context | None = None
    statuses: dict[int, str] = field(default_factory=dict)
    odd_ends: int = 0
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)

    @property
    def af2(self) -> SimpleNamespace:
        """What ``round23_research.accruals_4q`` reads (its statements only)."""

        return SimpleNamespace(statements=self.af2_statements)

    @property
    def p2(self) -> SimpleNamespace:
        """What ``round15_research.margins_up`` reads (its statements only)."""

        return SimpleNamespace(statements=self.p2_statements)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


reduction_adjusted = r42.reduction_adjusted
_known = r23._known
_quarter_back = r23._quarter_back


@contextmanager
def _revenue_seconds(sink: dict[str, float]) -> Iterator[None]:
    """The panel's ``evidence_lib._load_revenues`` timed apart (the coverage's
    load parts); nothing it reads changes."""

    original = lib._load_revenues

    def timed(*args: Any, **kwargs: Any) -> Any:
        t0 = time.monotonic()
        try:
            return original(*args, **kwargs)
        finally:
            sink["revenues"] = sink.get("revenues", 0.0) + time.monotonic() - t0

    lib._load_revenues = timed
    try:
        yield
    finally:
        lib._load_revenues = original


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``; the monthly revenues in it), BV1's
    statements, the overlap's tables, the member snapshots and the statuses
    to ``end``; nothing after ``end`` is read."""

    seconds: dict[str, float] = {}
    started = time.monotonic()
    with reduction_adjusted(), _revenue_seconds(seconds):
        base = ex.load_context(db, start, end, raw_dir)
    base.announcements = []  # the MOPS list: neither BV1 nor an overlap reads it
    gc.collect()
    panel = base.market.panel
    seconds["panel"] = time.monotonic() - started - seconds.get("revenues", 0.0)
    t0 = time.monotonic()
    statements, odd = load_statements(db, panel.series, end)
    seconds["statements"] = time.monotonic() - t0
    t0 = time.monotonic()
    af2_statements = r23.load_quarter_statements(db, panel.series, end)
    p2_statements = r15.load_statements(db, panel.series, end)
    statuses = r15.load_statuses(db)
    aq2 = r32.Context(
        base,
        {},
        r32.load_quarter_statements(db, panel.series, end),
        p2_statements,
        statuses,
    )
    bm1_rows, _odd = r50.load_statements(db, panel.series, end)
    bm1 = SimpleNamespace(
        statements=bm1_rows,
        by_end={iid: _known(rows, date.max) for iid, rows in bm1_rows.items()},
    )
    seconds["overlap_statements"] = time.monotonic() - t0
    t0 = time.monotonic()
    features = mf.Context(base, db=db, statements=af2_statements, statuses=statuses)
    con = lib.connect_read_only(db)
    try:
        lib._load_lending_day_trade(con, panel.series, LOAD_FROM, end)
    finally:
        con.close()
    features.shares = mf.load_shares(db, panel, end)
    features.foreign, _skipped = r26.load_foreign(db, panel, end)
    features.extras = mf.load_extras(db, panel.series, end)
    features.dividends = r17.load_stock_dividends(db, panel.series, end)
    seconds["av1_tables"] = time.monotonic() - t0
    t0 = time.monotonic()
    groups = ms.build_context(base.market, ms.read_members(members, end))
    features.groups = groups
    seconds["members"] = time.monotonic() - t0
    return Context(
        base,
        statements,
        af2_statements,
        p2_statements,
        aq2,
        bm1,
        features,
        groups,
        statuses,
        odd,
        load_seconds=seconds,
    )


# --- BV1: NOA, REV12, d_ato -------------------------------------------------------


def noa(row: Statement) -> float | None:
    """第 3 點 (``NOA_FORMULA``): None when a ``REQUIRED`` column is NULL."""

    if row.assets is None or row.liabilities is None or row.cash is None:
        return None
    financial = math.fsum(
        (row.cash, *(v or 0.0 for v in row.investments), row.other or 0.0)
    )
    debts = math.fsum(v or 0.0 for v in row.debts)
    return (row.assets - financial) - (row.liabilities - debts)


_month_back = mf._month_back


def revenue_months(end: date) -> list[date]:
    """實作釋義「月營收的月份對法」: the 12 ``revenue_month`` from ``end``'s
    month back, that month included, latest first."""

    first = date(end.year, end.month, 1)
    return [_month_back(first, n) for n in range(REVENUE_MONTHS)]


def known_revenues(item: lib.Series | None, day: date) -> dict[date, float]:
    """Each month's revenue announced by ``day`` (``feature_evidence.
    _revenues_known``: a NULL revenue is no row)."""

    if item is None:
        return {}
    return {month: revenue for month, revenue, _prior in fe._revenues_known(item, day)}


def rev12(months: dict[date, float], end: date) -> float | None:
    """第 4 點: the 12 months to ``end``'s month, None when one is missing."""

    values = [months.get(month) for month in revenue_months(end)]
    if any(value is None for value in values):
        return None
    return math.fsum(values)


@dataclass(frozen=True)
class Ato:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER or None
    detail: str | None = None  # rows: "q4"／"q8"; noa: "recent"／"q8"
    noas: tuple[float, float, float] | None = None  # NOA(q), (q−4), (q−8)
    revenues: tuple[float, float] | None = None  # REV12(q), (q−4)
    assets: tuple[float, float] | None = None  # total_assets(q), (q−4)

    def concentration(self) -> dict[str, float] | None:
        """``CONCENTRATION_RULE``'s four values (valued only)."""

        if self.value is None or self.noas is None:
            return None
        now, back, back2 = self.noas
        r_now, r_back = self.revenues
        a_now, a_back = self.assets
        return {
            "noa_assets": ((now + back) / 2) / ((a_now + a_back) / 2),
            "ato_back": r_back / ((back + back2) / 2),
            "revenue_growth": r_now / r_back - 1.0,
            "noa_growth": (now + back) / (back + back2) - 1.0,
        }


def d_ato(ctx: Any, instrument_id: int, day: date, quarter: date) -> Ato:
    """第 2～6 點 on T (``day``) for the deadline's ``quarter``; the reasons
    in ``MISSING_ORDER``, only the first counted."""

    known = _known(ctx.statements.get(instrument_id, []), day)
    if not known or max(known) != quarter:
        return Ato(None, "stale")
    now = known[quarter]
    if now.industry in FINANCIAL_CODES:
        return Ato(None, "financial")
    back = known.get(_quarter_back(quarter, BACK[0]))
    back2 = known.get(_quarter_back(quarter, BACK[1]))
    if back is None or back2 is None:
        return Ato(None, "rows", "q4" if back is None else "q8")
    values = [noa(row) for row in (now, back, back2)]
    if any(value is None for value in values):
        return Ato(None, "fields")
    if any(value <= NOA_MIN for value in values):
        recent = values[0] <= NOA_MIN or values[1] <= NOA_MIN
        return Ato(None, "noa", "recent" if recent else "q8", tuple(values))
    months = known_revenues(ctx.panel.series.get(instrument_id), day)
    r_now = rev12(months, quarter)
    r_back = rev12(months, back.period_end)
    if r_now is None or r_back is None:
        return Ato(None, "months", None, tuple(values))
    if r_now <= REVENUE_MIN or r_back <= REVENUE_MIN:
        return Ato(None, "revenue", None, tuple(values), (r_now, r_back))
    a, b, c = values
    value = r_now / ((a + b) / 2) - r_back / ((b + c) / 2)
    return Ato(value, None, None, tuple(values), (r_now, r_back),
               (now.assets, back.assets))  # fmt: skip


# --- the listed parts ---------------------------------------------------------------


rank_shares = r29.turnover_shares
turnover_summary = r29.turnover_summary
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
spearman = r55.spearman
delisted_by_year = r23.delisted_by_year
_gone = r23._gone
_timed = r23._timed
_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_group_labels = r15._group_labels
industries_of = r50.industries_of
_fillable = r50._fillable
_window_facts = r5._window_facts
foreign_late = r23.foreign_late
_summary = r55._summary
segment_window = r14.segment_window
quarter_events = r14.quarter_events


def unrestricted(values: dict[int, Ato]) -> dict[str, int]:
    """``LISTED_RULES["unrestricted"]``: every instrument of the panel."""

    reasons = Counter(got.reason for got in values.values())
    details = Counter((got.reason, got.detail) for got in values.values())
    return {
        "instruments": len(values),
        "latest": len(values) - reasons["stale"],
        **{key: reasons[key] for key in MISSING_ORDER},
        "rows_q4": details[("rows", "q4")],
        "rows_q8": details[("rows", "q8")],
        "noa_recent": details[("noa", "recent")],
        "noa_q8": details[("noa", "q8")],
        "valued": reasons[None],
    }


def _started(sessions: list[date], spec: dict[str, Any], at: int) -> bool:
    start = ex.start_index(sessions, spec["start"])
    return start is not None and at >= start


def bm1_names(ctx: Any, day: date, members, quarter: date) -> set[int]:
    """BM1's list on ``day`` (``round50_research`` 第 1 版的 ``HYPOTHESES
    ["BM1"]``: ``cpl_chg`` large first among the valued, ties by the hash,
    20, as ``round50_research.plan_bm1``; none on its blank event days)."""

    def run() -> set[int]:
        spec = r50.HYPOTHESES[BM1]
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        rows = []
        for item, _k in members:
            got = r50.cpl_chg(ctx.bm1, item, day, quarter)
            if got.value is not None:
                key = r5.order_key(
                    {feature: got.value}, keys, pr.tie_break(day, item.instrument_id)
                )
                rows.append((key, item.instrument_id))
        rows.sort()
        return {iid for _key, iid in rows[: spec["top"]]}

    return _timed(ctx, "bm1_order", run)


def _latest_event(sessions: list[date], at: int) -> int | None:
    """The latest ``explore_research.event_days`` index on or before ``at``."""

    found = [e for e in ex.event_days(sessions) if e <= at]
    return found[-1] if found else None


def x7_names(ctx: Any, at: int) -> set[int]:
    """X7's list of its latest event day on or before T
    (``round17_research.x7_names``: ``explore_research`` 第 2 版的定義)."""

    sessions = ctx.panel.sessions
    e = _latest_event(sessions, at)
    if e is None or not _started(sessions, ex.HYPOTHESES[X7], e):
        return set()
    members = lib.universe(ctx.panel, sessions[e], MIN_LOTS)
    return r17.x7_names(ctx, sessions[e], members)


def a2_names(ctx: Any, at: int) -> set[int]:
    """A2's list of its latest event day on or before T (``round17_research``
    第 1 版的 ``HYPOTHESES["A2"]``: ``sales_growth_36`` small first, the
    missing last, ties by the hash, 20, as ``round17_research.plan_a2``)."""

    def run() -> set[int]:
        sessions = ctx.panel.sessions
        spec = r17.HYPOTHESES[A2]
        e = _latest_event(sessions, at)
        if e is None or not _started(sessions, spec, e):
            return set()
        day = sessions[e]
        keys = tuple(spec["keys"])
        rows = sorted(
            (
                r5.order_key(
                    {keys[0][0]: r17.sales_growth_36(item, day).value},
                    keys,
                    pr.tie_break(day, item.instrument_id),
                ),
                item.instrument_id,
            )
            for item, _k in lib.universe(ctx.panel, day, MIN_LOTS)
        )
        return {iid for _key, iid in rows[: spec["top"]]}

    return _timed(ctx, "a2_order", run)


def av1_names(ctx: Any, at: int) -> set[int]:
    """AV1's list on T (``model_research`` 第 1 版: ``model_features.day_of``
    on T's ``valuation_daily`` rows only, ``model_research.ranked``, 20);
    none before its first signal date or without the features' context."""

    def run() -> set[int]:
        spec = mr.HYPOTHESES[AV1]
        features = ctx.features
        sessions = ctx.panel.sessions
        if features is None or not _started(sessions, spec, at):
            return set()
        day = sessions[at]
        features.valuations = (
            r23.load_valuations(features.db, ctx.panel, [day])
            if features.db is not None
            else {}
        )
        try:
            built, _values, _members = mf.day_of(features, at)
        finally:
            features.valuations = {}
        models = mr.Models(mf.Panel(days={at: built}), None)
        rows = mr.ranked(features, models, AV1, at) or []
        return {row[0] for row in rows[: spec["top"]]}

    return _timed(ctx, "av1_order", run)


def other_lists(ctx: Any, at: int, members, quarter: date) -> dict[str, set[int]]:
    """Each list of ``OVERLAPS`` on T (``OVERLAP_RULE``)."""

    day = ctx.panel.sessions[at]
    out = {AF2: r50.af2_names(ctx, day, members, quarter)}
    out[P2] = r16.p2_names(ctx, day, members, quarter)
    for name in (AB1, AG2, AH1):
        out[name] = _timed(
            ctx,
            f"{name.lower()}_order",
            lambda name=name: r32.other_names(ctx.aq2, name, day, members, quarter),
        )
    out[BM1] = bm1_names(ctx, day, members, quarter)
    out[X7] = x7_names(ctx, at)
    out[A2] = a2_names(ctx, at)
    out[AV1] = av1_names(ctx, at)
    return out


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    reference: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    delisted_reasons: dict[str, Counter] = field(default_factory=dict)
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    apart: Counter = field(default_factory=Counter)
    spearman: dict[str, list[float]] = field(default_factory=dict)
    concentration: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    turnover: dict[str, list[float]] = field(default_factory=dict)
    signal_days: int = 0
    event_days: int = 0


def plan_bv1(ctx: Any, first: int, last: int, keep_rows=True) -> Plan:
    """BV1 第 1～8 點 on the event days of the segment: ``d_ato`` in T's
    population large first among the valued, 20, held to the next event day
    (X7); the population, the sub-population and the reference on the same
    days; 第 16 點's listed parts."""

    spec = HYPOTHESES["BV1"]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(
        overlap={name: {} for name in OVERLAPS},
        concentration={name: {} for name in CONCENTRATION},
    )
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    every = quarter_events(sessions)
    following = {at: nxt for (at, _q), (nxt, _n) in zip(every, every[1:])}
    for at, quarter in every:
        if not first - 1 <= at <= last - 1:
            continue
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        t0 = time.perf_counter()
        values = {iid: d_ato(ctx, iid, day, quarter) for iid in panel.series}
        ctx.seconds[feature] += time.perf_counter() - t0
        rows, reasons, details = [], Counter(), Counter()
        for item, _k in members:
            got = values[item.instrument_id]
            reasons[got.reason] += 1
            details[(got.reason, got.detail)] += 1
            rows.append((item, got, pr.tie_break(day, item.instrument_id)))
        valued = [row for row in rows if row[1].value is not None]
        valued.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = valued[:top]
        names = [item.instrument_id for item, _g, _t in chosen]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        gone_reasons = Counter(
            got.reason
            for item, got, _t in rows
            if got.value is None
            and ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES
        )
        excluded = {
            item.instrument_id
            for item, got, _t in rows
            if got.reason == REFERENCE_REASON
            and ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES
        }
        out.event_days += 1
        out.signal_days += bool(valued)
        year_key = str(day.year)

        def listed():
            mine: dict[str, list[float]] = {}
            parts = {
                item.instrument_id: got.concentration() for item, got, _t in valued
            }
            for key in CONCENTRATION:
                shares = rank_shares({i: v[key] for i, v in parts.items()})
                mine[key] = [shares[i] for i in names]
            found = {}
            for item, k in members:
                value = ex.turnover_60(ctx.base, item, k)
                if value is not None:
                    found[item.instrument_id] = value
            shares = rank_shares(found)
            return mine, [shares[i] for i in names if i in shares]

        mine, mine_turnover = _timed(ctx, "listed", listed)
        for key in CONCENTRATION:
            out.concentration[key].setdefault(year_key, []).extend(mine[key])
        out.turnover.setdefault(year_key, []).extend(mine_turnover)
        others = other_lists(ctx, at, members, quarter)
        shares = {name: overlap_share(names, others[name]) for name in OVERLAPS}
        for name, share in shares.items():
            if share is None:
                out.apart[name] += 1
            else:
                out.overlap[name].setdefault(year_key, []).append(share)

        def accruals() -> dict[int, float]:
            found = {}
            for item, got, _t in valued:
                acc = r23.accruals_4q(ctx.af2, item, day, quarter).value
                if acc is not None:
                    found[item.instrument_id] = acc
            return found

        acc = _timed(ctx, "accruals", accruals)
        pairs = [
            (got.value, acc[item.instrument_id])
            for item, got, _t in valued
            if item.instrument_id in acc
        ]
        rho = _timed(
            ctx,
            "spearman",
            lambda: spearman([a for a, _b in pairs], [b for _a, b in pairs]),
        )
        if rho is not None:
            out.spearman.setdefault(year_key, []).append(rho)
        event = {
            "signal_date": day.isoformat(),
            "quarter": quarter.isoformat(),
            "members": len(members),
            "arrived": len(members) - reasons["stale"],
            **{key: reasons[key] for key in MISSING_ORDER},
            "rows_q4": details[("rows", "q4")],
            "rows_q8": details[("rows", "q8")],
            "noa_recent": details[("noa", "recent")],
            "noa_q8": details[("noa", "q8")],
            "valued": len(valued),
            "names": len(names),
            "nonpositive_names": sum(1 for _i, got, _t in chosen if got.value <= 0),
            "concentration": {
                key: statistics.median(mine[key]) if mine[key] else None
                for key in CONCENTRATION
            },
            "turnover_median": statistics.median(mine_turnover)
            if mine_turnover
            else None,
            "fillable": _fillable(ctx, names, at + 1),
            "delisted": gone,
            "delisted_missing": gone_missing,
            "delisted_reasons": {key: gone_reasons[key] for key in MISSING_ORDER},
            "reference_excluded": len(excluded),
            "foreign_stale": _timed(
                ctx,
                "foreign",
                lambda: sum(
                    1
                    for item, got, _t in rows
                    if got.reason == "stale" and foreign_late(ctx, item, day, quarter)
                ),
            ),
            "industries": industries_of(ctx, day, names),
            "overlap": shares,
            "spearman": rho,
            "spearman_n": len(pairs),
            "unrestricted": unrestricted(values),
        }
        year = _year(out.coverage, day, len(members))
        for key in ("valued", "delisted", "delisted_missing"):
            _add(year, key, event[key])
        out.delisted_reasons.setdefault(year_key, Counter()).update(gone_reasons)
        out.events.append(event)
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _k in members]
        out.subset[at + 1] = sorted(item.instrument_id for item, _g, _t in valued)
        out.reference[at + 1] = [
            item.instrument_id
            for item, _k in members
            if item.instrument_id not in excluded
        ]
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        if not keep_rows:
            continue
        for place, (item, got, tie) in enumerate(chosen, 1):
            values_row = {
                "quarter": quarter.isoformat(),
                "d_ato": got.value,
                "rev_q": got.revenues[0],
                "rev_q4": got.revenues[1],
                "noa_q": got.noas[0],
                "noa_q4": got.noas[1],
                "noa_q8": got.noas[2],
            }
            out.rows.append(
                _pick_row(ctx, day, place, item.instrument_id, values_row, tie)
            )
    return out


def invested_estimate(events: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only): bought at T+1 ÷ 20,
    the mean over the event days with a list."""

    top = HYPOTHESES["BV1"]["top"]
    values = [e["fillable"] / top for e in events if e["names"]]
    return statistics.fmean(values) if values else None


# --- the registration's numbers (範圍第 5 項) ----------------------------------------


def taiex_days(ctx: Any) -> list[date]:
    """``DAYS_RULE``: TAIEX's trading dates in the research DB."""

    return sorted(ctx.panel.index_close)


def segment_days(sessions: list[date], segment: str) -> int:
    """第 15 點's 交易日: the exploration from the first T, the validation
    from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in sessions)


def off_share(n: int, registered: int) -> bool:
    """Off the registered count by more than REGISTERED_SHARE of it."""

    return abs(n - registered) > registered * REGISTERED_SHARE


def out_of_range(n: int, low: int, high: int) -> bool:
    """Outside [low, high] by more than REGISTERED_SHARE of the bound."""

    return n < low * (1 - REGISTERED_SHARE) or n > high * (1 + REGISTERED_SHARE)


def tool_versions() -> dict[str, list[Any]]:
    """統籌已定's tool and version of each overlap's list against the
    imported module's ``VERSION``: [tool, expected, found, differ]."""

    imported = {m.__name__: m for m in (r23, r15, r20, r24, r25, r50, ex, r17, mr)}
    out = {}
    for name, (module, version) in OVERLAP_TOOLS.items():
        found = getattr(imported.get(module), "VERSION", None)
        out[name] = [module, version, found, found != version]
    return out


def mine_counts(e: dict[str, Any]) -> dict[str, int]:
    """The event's counts in ``REGISTERED_FIELDS``' order (the tool's side)."""

    u = e["unrestricted"]
    return {
        "latest": u["latest"],
        "financial": u["financial"],
        "rows_q4": u["rows_q4"],
        "rows_q8": u["rows_q8"],
        "noa_recent": u["noa_recent"],
        "noa_q8": u["noa_q8"],
        "months": u["months"],
        "valued": u["valued"],
        "approximate": e["members"],
        "valued_population": e["valued"],
        "delisted": e["delisted"],
        "delisted_months": e["reference_excluded"],
        "subset": e["valued"],
    }


def questions(
    result: dict[str, Any],
    segment: str,
    sessions: list[date],
    panel_sessions: list[date] | None = None,
) -> dict[str, Any]:
    """範圍第 5 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    mine_days = segment_days(sessions, segment)
    days = [mine_days, REGISTERED_DAYS[segment], mine_days != REGISTERED_DAYS[segment],
            None if panel_sessions is None else segment_days(panel_sessions, segment)]  # fmt: skip
    events_ = result.get("events") or []
    found = [len(events_), events_[0]["signal_date"] if events_ else None,
             events_[-1]["signal_date"] if events_ else None]  # fmt: skip
    n, first_, last_ = REGISTERED_EVENTS[segment]
    expected = [n, first_.isoformat(), last_.isoformat()]
    events = [found, expected, found != expected]
    rows, ranges, few, financial = [], [], [], []
    for e in events_:
        day = date.fromisoformat(e["signal_date"])
        registered = REGISTERED_COUNTS.get(day)
        mine = mine_counts(e)
        rows.append(
            {
                "signal_date": e["signal_date"],
                "mine": mine,
                "registered": None
                if registered is None
                else dict(zip(REGISTERED_FIELDS, registered)),
            }
        )
        if e["valued"] < FEW_NAMES:
            few.append([e["signal_date"], e["valued"]])
        if date.fromisoformat(e["quarter"]).month == Q2_MONTH and (
            e["unrestricted"]["financial"] or e["financial"]
        ):
            financial.append([e["signal_date"], e["unrestricted"]["financial"]])
        if registered is not None:
            theirs = dict(zip(REGISTERED_FIELDS, registered))["subset"]
            if off_share(e["valued"], theirs):
                ranges.append([e["signal_date"], e["valued"], theirs])
        elif segment == VALIDATION and out_of_range(
            e["valued"], *REGISTERED_RANGES["valued_population"]
        ):
            ranges.append(
                [
                    e["signal_date"],
                    e["valued"],
                    list(REGISTERED_RANGES["valued_population"]),
                ]
            )
    # PR #1591 review: every registered date of the segment must be one of the
    # tool's event days (the tool's days not in the table are not asked: the
    # table is a sample)
    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    signal_days = {e["signal_date"] for e in events_}
    unmatched = [
        day.isoformat()
        for day in sorted(REGISTERED_COUNTS)
        if start <= day <= end and day.isoformat() not in signal_days
    ]
    tools = tool_versions()
    out = {
        "days": days,
        "events": events,
        "unmatched": unmatched,
        "rows": rows,
        "ranges": ranges,
        "few": few,
        "financial": financial,
        "tools": tools,
    }
    out["ask"] = bool(
        days[2] or events[2] or unmatched or ranges or few or financial
        or any(row[3] for row in tools.values())
    )  # fmt: skip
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
    ctx: Any, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation, pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population, the sub-population, the reference):
    X7's account (``explore_research.simulate_events``), BV1 ``top`` 20, the
    others ``top`` None (1/n each), the same event days."""

    spec = HYPOTHESES[name]
    mine = ex.simulate_events(
        planned.picks, planned.dues, ctx.quote, first, last, spec["top"]
    )
    population = ex.simulate_events(
        planned.population, planned.dues, ctx.quote, first, last, None
    )
    subset = ex.simulate_events(
        planned.subset, planned.dues, ctx.quote, first, last, None
    )
    reference = ex.simulate_events(
        planned.reference, planned.dues, ctx.quote, first, last, None
    )
    return mine, population, subset, reference


def _listed(planned: Plan) -> dict[str, Any]:
    return {
        "events": planned.events,
        "coverage": planned.coverage,
        "delisted": delisted_by_year(planned.coverage),
        "delisted_reasons": {
            year: {key: counts[key] for key in MISSING_ORDER}
            for year, counts in sorted(planned.delisted_reasons.items())
        },
        "overlap": {
            name: {
                **overlap_summary(planned.overlap[name]),
                "apart": planned.apart[name],
            }
            for name in OVERLAPS
        },
        "spearman": _summary(planned.spearman),
        "concentration": {
            key: turnover_summary(planned.concentration[key]) for key in CONCENTRATION
        },
        "turnover": turnover_summary(planned.turnover),
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BV1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bv1(ctx, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result.update(_listed(planned))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["invested"] = invested_estimate(planned.events)
        return result
    mine, population, subset, reference = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    subs = pr.daily_returns(subset.equity)
    refs = pr.daily_returns(reference.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    excess = {
        POPULATION: pr.excess_metrics([a - b for a, b in zip(returns, others)]),
        SUBSET: pr.excess_metrics([a - b for a, b in zip(returns, subs)]),
        REFERENCE: pr.excess_metrics([a - b for a, b in zip(returns, refs)]),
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
        REFERENCE: pr.curve_metrics(refs, reference.invested, ex._turnover(reference)),
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
    }
    result["win"] = ex.win_rate(mine)
    result["counts"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
        REFERENCE: dict(reference.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    result["invested"] = statistics.fmean(mine.invested) if mine.invested else None
    for event in result["events"]:
        s = sessions.index(date.fromisoformat(event["signal_date"])) + 1
        event["invested"] = mine.invested[s - first] if s <= last else None
    if segment != USED:
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment, days, True, excess[POPULATION], absolute, min_t
        )
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (
        mine.equity,
        population.equity,
        subset.equity,
        reference.equity,
    )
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
_excess_line = r15._excess_line
_industry_cell = r50._industry_cell
_num = r55._num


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


def event_lines(events: list[dict[str, Any]], labels: dict[str, str]) -> list[str]:
    """第 16 點 each event day (no return)."""

    head = ["事件日", "對應的季", "母體", *(REASON_NAMES[k] for k in MISSING_ORDER),
            "其中 q−4 沒有列", "其中 q 或 q−4 的 NOA ≤ 0", "子集", "名單",
            "名單裡 `d_ato` ≤ 0", *(CONCENTRATION_NAMES[k] for k in CONCENTRATION),
            "成交金額名次分位中位數", "T+1 買得到", "對照基準拿掉的", "外國發行人 Q2（8/14）",
            "產業（前 3）", "未知"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | " + " | ".join("---:" for _ in head[2:-2]) + " | --- | ---: |",
    ]
    for e in events:
        foreign = f"{e['foreign_stale']:,}" if e["quarter"][5:7] == "06" else "—"
        cells = [
            e["signal_date"],
            e["quarter"],
            f"{e['members']:,}",
            *(f"{e[k]:,}" for k in MISSING_ORDER),
            f"{e['rows_q4']:,}",
            f"{e['noa_recent']:,}",
            f"{e['valued']:,}",
            f"{e['names']:,}",
            f"{e['nonpositive_names']:,}",
            *(_num(e["concentration"][k]) for k in CONCENTRATION),
            _num(e["turnover_median"]),
            f"{e['fillable']:,}",
            f"{e['reference_excluded']:,}",
            foreign,
            _industry_cell(e["industries"], labels),
            f"{e['industries']['unknown']:,}",
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def overlap_event_lines(events: list[dict[str, Any]]) -> list[str]:
    head = ["事件日", *(f"和 {n} 的重疊" for n in OVERLAPS), "Spearman（檔數）"]
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    for e in events:
        cells = [
            e["signal_date"],
            *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
            f"{_num(e['spearman'])}（{e['spearman_n']:,}）",
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def unrestricted_lines(events: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 事件日 | 最新一季是 q | 金融格式 | q−4 沒有列 | 只有 q−8 沒有列 | 總資產／負債總額／現金 NULL "
        "| NOA ≤ 0（q 或 q−4） | NOA ≤ 0（只有 q−8） | 24 個月任一個月缺 | REV12 ≤ 0 | `d_ato` 有值 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for e in events:
        u = e["unrestricted"]
        lines.append(
            f"| {e['signal_date']} | {u['latest']:,} | {u['financial']:,} | {u['rows_q4']:,} "
            f"| {u['rows_q8']:,} | {u['fields']:,} | {u['noa_recent']:,} | {u['noa_q8']:,} "
            f"| {u['months']:,} | {u['revenue']:,} | {u['valued']:,} |"
        )
    return lines


def delisted_lines(rows: dict[str, Any], reasons: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 事件日 | 母體檔次 | `d_ato` 缺值的檔次 | 母體裡的下市、轉板股檔次 "
        "| 其中缺值的檔次 | "
        + " | ".join(REASON_NAMES[k] for k in MISSING_ORDER)
        + " | 下市、轉板股的缺值比例 | 其他檔次的缺值比例 |",
        "| --- | " + " | ".join("---:" for _ in range(7 + len(MISSING_ORDER))) + " |",
    ]
    for year, row in rows.items():
        by = reasons.get(year) or {}
        lines.append(
            f"| {year} | {row['events']:,} | {row['members']:,} | {row['missing']:,} "
            f"| {row['delisted']:,} | {row['delisted_missing']:,} | "
            + " | ".join(f"{by.get(k, 0):,}" for k in MISSING_ORDER)
            + f" | {_pct(row['delisted_share'], 1)} | {_pct(row['others_share'], 1)} |"
        )
    return lines


def overlap_lines(result: dict[str, Any]) -> list[str]:
    overlap = result.get("overlap") or {}
    rho = result.get("spearman") or {}
    lines = [
        "## 重疊與排序相關（第 16 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["overlaps"] + "。",
        "",
        OVERLAP_NOTE["spearman"] + "。",
        "",
        "| 對方 | 工具 | 計入的事件日 | 平均重疊 | 不計入的事件日 |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for name in OVERLAPS:
        part = overlap.get(name) or {}
        module, version = OVERLAP_TOOLS[name]
        lines.append(
            f"| {name} | `{module}` 第 {version} 版 | {part.get('days', 0):,} "
            f"| {_pct(part.get('mean'), 1)} | {part.get('apart', 0):,} |"
        )
    lines += [
        "",
        f"`d_ato` 和 `accruals_4q` 的 Spearman：平均 {_num(rho.get('mean'))}"
        f"（{rho.get('days', 0):,} 個事件日）。",
        "",
    ]
    return lines


def concentration_lines(result: dict[str, Any]) -> list[str]:
    parts = result.get("concentration") or {}
    turnover = result.get("turnover") or {}
    cells = [
        f"{CONCENTRATION_NAMES[k]} {_num((parts.get(k) or {}).get('median'))}"
        for k in CONCENTRATION
    ]
    return [
        "全段名單的名次分位中位數："
        + "、".join(cells)
        + f"；成交金額 {_num(turnover.get('median'))}（{turnover.get('names', 0):,} 檔次）。",
    ]


def _labels(header: dict[str, Any]) -> dict[str, str]:
    return header.get("_labels") or {}


def _head_lines(result: dict[str, Any], header: dict[str, Any]) -> list[str]:
    name = result["hypothesis"]
    spec = HYPOTHESES[name]
    segment = SEGMENT_NAMES[result["segment"]]
    window = result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    lines = [
        f"# {name} {segment}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['literature']}",
        OVERLAP_NOTE["BV1_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一個事件日",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：第一個事件日 {window.get('first_signal', '—')}，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；事件日 {window.get('event_days', 0)} 個、"
        f"有訊號的 {window.get('signal_days', 0)} 個",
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
    if result["segment"] == USED:
        lines.append(f"- 成員表只到 {ms.MEMBERS_LAST}，之後的事件日用最後一份")
    lines += [
        f"- 副本：最新交易日 {header['copy']['latest']}，alembic `{header['copy']['alembic']}`",
        f"- 重現：`{header['command']}`",
        "",
    ]
    return lines


def listed_lines(result: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """第 16 點 (only listed): the events, the overlaps, the years."""

    events = result.get("events") or []
    lines = [
        "## 每個事件日（第 16 點，只列出、不判定）",
        "",
        "；".join(OVERLAP_NOTE[k] for k in ("events", "reference", "concentration",
                                            "turnover", "industries", "unrestricted"))
        + "。",
        "",
        *concentration_lines(result),
        "",
        *event_lines(events, labels),
        "",
        *unrestricted_lines(events),
        "",
        *overlap_lines(result),
        *overlap_event_lines(events),
        "",
    ]  # fmt: skip
    if result.get("delisted"):
        lines += [
            "## 依年的下市、轉板股（第 16 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            *delisted_lines(result["delisted"], result.get("delisted_reasons") or {}),
            "",
        ]
    return lines


def portfolio_markdown(result: dict[str, Any], header: dict[str, Any]) -> str:
    name = result["hypothesis"]
    lines = _head_lines(result, header)
    if "excess" in result:
        e, a = result["excess"], result["absolute"]
        lines += [
            "## 數字",
            "",
            "| 量 | 日數 | 日均 | 年化 | t |",
            "| --- | ---: | ---: | ---: | ---: |",
            _excess_line("超額（對加權指數，只列出）", e[TAIEX]),
            _excess_line("超額（對子母體，只列出）", e[SUBSET]),
            _excess_line("超額（對對照基準，只列出）", e[REFERENCE]),
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。{OVERLAP_NOTE['subset']}。"
            f"{OVERLAP_NOTE['reference']}。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {name: name, POPULATION: "母體（基準）", SUBSET: "子母體（只列出）",
                  REFERENCE: "對照基準（只列出）", TAIEX: "加權指數（價格指數）"}  # fmt: skip
        for key in (TAIEX, name, POPULATION, SUBSET, REFERENCE):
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
            f"{OVERLAP_NOTE['invested']}：平均投入比例 {_pct(result.get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
        ]
    lines += listed_lines(result, _labels(header))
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
    mine, population, subset, reference = result["_equity"]
    (out / "README.md").write_text(
        f"# {name} 的輸出\n\n{OVERLAP_NOTE['private']}。\n", encoding="utf-8"
    )
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, SUBSET, REFERENCE, "taiex_close"])
        for at, day in enumerate(result["_dates"]):
            writer.writerow(
                [
                    day.isoformat(),
                    f"{mine[at]:.8f}",
                    f"{population[at]:.8f}",
                    f"{subset[at]:.8f}",
                    f"{reference[at]:.8f}",
                    panel.index_close.get(day),
                ]
            )
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PICK_FIELDS))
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
    row["window"] = result.get("window")
    row["subset_excess"] = (result.get("excess") or {}).get(SUBSET)
    row["reference_excess"] = (result.get("excess") or {}).get(REFERENCE)
    row["invested"] = result.get("invested")
    row["unsold_share"] = result.get("unsold_share")
    overlap = result.get("overlap") or {}
    row["overlaps"] = {
        name: {k: (overlap.get(name) or {}).get(k) for k in ("days", "mean", "apart")}
        for name in OVERLAPS
    }
    rho = result.get("spearman") or {}
    row["spearman"] = {k: rho.get(k) for k in ("days", "mean")}
    events = result.get("events") or []
    with_list = [e for e in events if e["names"]]
    row["names"] = (
        statistics.fmean(e["names"] for e in with_list) if with_list else None
    )
    return row


def overview_markdown(report: dict[str, Any], sha256: str) -> str:
    segment = report["segment"]
    stage = SEGMENT_NAMES[segment]
    lines = [
        f"explore.json 的 sha256：`{sha256}`",
        "",
        f"# 新策略探索 第 {report['round']} 輪 {stage}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['literature']}",
        OVERLAP_NOTE["BV1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第五十六輪：BV1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：BV1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是 "
        "`round14_research.quarter_events` 的四個期限；日數是有淨值的交易日",
        *(f"- {name} 的限制：{text}" for name, text in LIMITS.items()),
        f"- {OVERLAP_NOTE['private']}",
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
        for key, label in (
            ("subset_excess", "子母體"),
            ("reference_excess", "對照基準"),
        ):
            part = row.get(key) or {}
            if part:
                listed.append(
                    f"- {name} 對{label}的超額：日均 {_pct(part.get('mean'), 3)}、t {_t(part.get('t'))}"
                )
        if row.get("names") is not None:
            listed.append(
                f"- {name} 每次調倉的名單檔數：平均 {lib.num(row['names'], 1)}"
            )
        for other, part in (row.get("overlaps") or {}).items():
            if part.get("days"):
                listed.append(
                    f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}"
                    f"（{part['days']:,} 個事件日，不計入 {part.get('apart', 0):,} 個）"
                )
        rho = row.get("spearman") or {}
        if rho.get("days"):
            listed.append(
                f"- {name} 的 `d_ato` 和 `accruals_4q` 的 Spearman：平均 {_num(rho['mean'])}"
                f"（{rho['days']:,} 個事件日）"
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
    "- 只數檔數、日期與計數；`d_ato` 是訊號的輸入，照算；不跑模擬、不算持有期間的報酬，對子母體與對照基準的超額不列",
    f"- BV1：{DEGENERATE['BV1']}",
    "- " + OVERLAP_NOTE["events"],
    "- " + OVERLAP_NOTE["reference"],
    "- " + OVERLAP_NOTE["concentration"],
    "- " + OVERLAP_NOTE["turnover"],
    "- " + OVERLAP_NOTE["industries"],
    "- " + OVERLAP_NOTE["overlaps"],
    "- " + OVERLAP_NOTE["spearman"],
    "- " + OVERLAP_NOTE["unrestricted"],
    "- 依年的下市、轉板股：" + OVERLAP_NOTE["delisted"],
    "- 平均投入比例是不讀價格的估計：每個有名單的事件日，名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均，"
    "不計順延；期末未賣的比例由探索段、驗證段的報告列模擬的實數",
    "- 外國發行人 Q2（8/14）：8/14 事件日因最新一季不是 q 缺值、而那一季的列照外國發行人的 Q2 期限"
    "（`data_json` 的 `deadline_rule`）在 T 之後才可得的檔數，只數、不讀它的值",
    "- 和登記段第 15 點的段落表對照：段內交易日數研究 DB 的 TAIEX `trading_date`（同登記段），探索段從第一個訊號日 2015-05-15、"
    "驗證段從 2020-01-02 數到段末；日線的交易日（`Panel.sessions`）並列、不比；本工具有淨值的交易日從第一個事件日的下一個交易日起"
    "（探索段 2015-05-18、驗證段 2020-04-01），和登記段從第一個訊號日（驗證段從段首）算的日數差是口徑差",
    "- 和登記段「依事件日的檔數」對照：工具的子集（共同口徑母體 ∩ `d_ato` 有值）對登記段最右欄「扣其他金融資產後∩母體」，"
    "工具的母體對登記段的「近似母體」（登記段只看 T 日沒停牌、往前 20 根均量與 `stock`／`ipo`，是近似）；"
    "不限母體的各欄對登記段同名的欄，口徑差：登記段的缺值欄是扣其他金融資產之前的計數（扣了以後 NOA ≤ 0 的每次多 0～4 家），"
    "工具數 panel 裡的全部標的（`stock`／`ipo` 有日線的），各原因依序只記第一個；"
    "「母體裡下市、轉板」與「其中 NOA 有值、營收缺」對工具母體裡 `status` 是 `delisted`／`transferred` 的檔與其中缺值原因是"
    "「24 個月任一個月缺」的檔（對照基準拿掉的）；驗證段登記段只有範圍（有值∩母體 392～778 檔），子集落在範圍外、且差超過 10% 時提問",
    "- 探索段前先提問的情況（#1588 範圍第 5 項），出現任一種先在工具單提問、不跑探索段：段內交易日數或事件日數（含第一個、最後一個事件日）"
    "和第 15 點的表不同；登記段「依事件日的檔數」的日期有不是本工具事件日的（本工具的事件日不在表上的不問，表是抽樣）；任一個事件日的子集檔數和登記段最右欄差超過 10%（驗證段：落在 392～778 外、且差超過 10%），或不足 20 檔；"
    "8/14 的事件日有金融格式的檔；重疊用的模組或版本和 #1588「統籌已定」列的不同",
)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


FIELD_NAMES = {
    "latest": "最新＝q 的公司",
    "financial": "金融格式",
    "rows_q4": "q−4 列缺",
    "rows_q8": "q−8 列缺",
    "noa_recent": "NOA ≤ 0（q 或 q−4）",
    "noa_q8": "NOA ≤ 0（只有 q−8）",
    "months": "營收缺",
    "valued": "`d_ato` 有值",
    "approximate": "近似母體（工具：母體）",
    "valued_population": "有值∩母體（扣其他金融資產前；工具：子集）",
    "delisted": "母體裡下市、轉板",
    "delisted_months": "其中 NOA 有值、營收缺（工具：對照基準拿掉的）",
    "subset": "扣其他金融資產後∩母體（工具：子集）",
}


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = part["hypotheses"]["BV1"].get("questions") or {}
        if not q:
            continue
        days, events = q["days"], q["events"]
        lines += [
            f"### {SEGMENT_NAMES[segment]}（要提問：{_cell(q['ask'])}）",
            "",
            "| 項目 | 本工具 | 登記段 | 不同 |",
            "| --- | --- | --- | --- |",
            f"| 段內交易日（TAIEX） | {_cell(days[0])} | {_cell(days[1])} | {_cell(days[2])} |",
            f"| 日線的交易日（並列） | {_cell(days[3])} | — | — |",
            f"| 事件日數、第一個、最後一個 | {'、'.join(_cell(v) for v in events[0])} "
            f"| {'、'.join(_cell(v) for v in events[1])} | {_cell(events[2])} |",
            *(
                f"| 和 {name} 的重疊用的工具 | `{row[0]}` 第 {_cell(row[2])} 版 "
                f"| 第 {row[1]} 版 | {_cell(row[3])} |"
                for name, row in q["tools"].items()
            ),
            "",
            "| 事件日 | "
            + " | ".join(FIELD_NAMES[k] for k in REGISTERED_FIELDS)
            + " |",
            "| --- | " + " | ".join("---" for _ in REGISTERED_FIELDS) + " |",
        ]
        for row in q["rows"]:
            reg = row["registered"] or {}
            cells = [
                f"{_cell(row['mine'][k])}／{_cell(reg.get(k))}"
                for k in REGISTERED_FIELDS
            ]
            lines.append(f"| {row['signal_date']} | " + " | ".join(cells) + " |")
        lines += [
            "",
            "（每格是「本工具／登記段」。）",
            "",
            "登記段的日期不是本工具事件日的："
            + ("、".join(q.get("unmatched") or []) or "沒有")
            + "。",
            "",
            "子集和登記段差超過 10% 的事件日："
            + (
                "、".join(f"{d}（{n} 檔，登記 {r}）" for d, n, r in q["ranges"])
                or "沒有"
            )
            + "。",
            "",
            "子集不足 20 檔的事件日："
            + ("、".join(f"{d}（{n} 檔）" for d, n in q["few"]) or "沒有")
            + "。",
            "",
            "8/14 的事件日有金融格式的檔："
            + ("、".join(f"{d}（{n} 家）" for d, n in q["financial"]) or "沒有")
            + "。",
            "",
        ]
        if segment == VALIDATION:
            lines += [
                "驗證段登記段的範圍："
                + "、".join(
                    f"{FIELD_NAMES[k]} {low:,}～{high:,}"
                    for k, (low, high) in REGISTERED_RANGES.items()
                )
                + "。",
                "",
            ]
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BV1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB",
        f"- {OVERLAP_NOTE['private']}",
        *COVERAGE_NOTES,
        "",
        *question_lines(body["segments"]),
    ]
    for segment, part in body["segments"].items():
        row = part["hypotheses"]["BV1"]
        window = row["window"] or {}
        parts = part.get("load_seconds_parts") or {}
        seconds = row.get("seconds") or {}
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀到 {part['read_until']}；第一個事件日 "
            f"{window.get('first_signal', '—')}，有淨值的交易日 {window.get('days', 0):,} 日，"
            f"事件日 {window.get('event_days', 0):,} 個）",
            "",
            f"- 載入 {part['load_seconds']:.0f} 秒（"
            + "、".join(f"`{k}` {v:.0f} 秒" for k, v in parts.items())
            + f"），日線 {part.get('bars', 0):,} 根、月營收 {part.get('revenues', 0):,} 列、"
            f"`period_end` 不是季底的季報列 {part.get('odd_ends', 0):,}；名單與另列 "
            f"{seconds.get('plan', 0.0):.1f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in seconds.items() if k != "plan")
            + "）",
            f"- 平均投入比例的估計 {_pct(row.get('invested'), 1)}",
            "",
            *concentration_lines(row),
            "",
            *event_lines(row.get("events") or [], labels),
            "",
            *unrestricted_lines(row.get("events") or []),
            "",
            *overlap_lines(row),
            *overlap_event_lines(row.get("events") or []),
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(
                row.get("delisted") or {}, row.get("delisted_reasons") or {}
            ),
            "",
            *r37.reduction_lines(part["reductions"]),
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
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``--coverage-only``: counts of the exploration and the validation, no
    return; each segment loaded to its own last day, one panel at a time."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    header: dict[str, Any] = {}
    segments: dict[str, Any] = {}
    labels: dict[str, str] = {}
    for segment in (EXPLORATION, VALIDATION):
        t0 = time.monotonic()
        end = SEGMENTS[segment][1]
        ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
        loaded = time.monotonic() - t0
        progress(f"{segment} loaded ({loaded:.1f}s, {_peak_memory_gb()} GB)")
        header = header or _header(db, EXPLORATION, command, SEGMENTS[VALIDATION][1])
        labels.update(_group_labels(ctx.groups))
        hypotheses = {}
        for name in HYPOTHESES:
            result = run_portfolio(ctx, db, name, segment, coverage_only=True)
            result["questions"] = questions(
                result, segment, taiex_days(ctx), ctx.panel.sessions
            )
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
            "revenues": sum(len(item.revenues) for item in ctx.panel.series.values()),
            "odd_ends": ctx.odd_ends,
            "peak_memory_gb": _peak_memory_gb(),
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    body = {
        **public(header),
        "coverage_only": True,
        "labels": labels,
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
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``names`` on the exploration segment; nothing after its end read."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, EXPLORATION, command, end)
    header["_panel"] = ctx.panel
    header["_labels"] = _group_labels(ctx.groups)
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
    members: Path,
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
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _header(db, VALIDATION, command, end)
    header["_panel"] = ctx.panel
    header["_labels"] = _group_labels(ctx.groups)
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
        used_ctx = load(db, members, LOAD_FROM, SEGMENTS[USED][1], out / RAW_DIR_NAME)
        used_header = {
            **header,
            "_panel": used_ctx.panel,
            "_labels": _group_labels(used_ctx.groups),
        }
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
    """Every run needs ``quarterly_statements`` and ``monthly_revenues`` with
    the columns read: without one every value would be missing, not a run of
    the registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第五十六輪 BV1 的假設」)"
    out = []
    for table, needed in (
        (STATEMENT_TABLE, NEEDED_COLUMNS),
        (REVENUE_TABLE, REVENUE_COLUMNS),
    ):
        if not has_table(db, table):
            out.append(f"{db} has no {table} table {where}")
            continue
        found = columns_of(db, table)
        out += [
            f"{db}: the {table} table has no {column} column {where}"
            for column in needed
            if column not in found
        ]
    return out


def data_problems(db: Path, members: Path) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table
    (``mainstream_research.members_problems``) and ``table_problems``."""

    return [*ms.members_problems(members), *table_problems(db)]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument(
        "--members",
        help="the #779 member table (default: research/industry_members/ beside the DB)",
    )
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: counts of dates, names and missing values of the "
        "exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BV1; each runs "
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


def _refuse(problems: list[str]) -> int:
    print(json.dumps({"refused": problems}, ensure_ascii=False))
    return 2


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
    members = Path(args.members) if args.members else ms.members_path(db)
    problems = list(er.refusals(db, args.min_free_gb))
    names: list[str] = []
    if args.segment == EXPLORATION and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems = [*problems, *chosen]
    if problems:
        return _refuse(problems)
    command = f"python tools/research/{TOOL}.py " + " ".join(argv)
    progress = lambda text: print(text, file=sys.stderr, flush=True)  # noqa: E731
    if args.segment == EXPLORATION:
        problems = data_problems(db, members)
        if problems:
            return _refuse(problems)
        if args.coverage_only:
            line = run_coverage(db, Path(args.out), members, command, progress=progress)
        else:
            line = run_exploration(
                db, Path(args.out), names, members, command, progress=progress
            )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
        if not problems:
            problems = data_problems(db, members)
        if problems:
            return _refuse(problems)
        line = run_validation(
            db,
            Path(args.out),
            names,
            {
                "sha256": args.exploration_sha256.strip().lower(),
                "url": args.exploration_url,
            },
            members,
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
