"""Round 50 of the new-strategy exploration: BM1 (#1538).

docs/spec/evidence.md 第五十輪：BM1 and 第五十輪實作釋義: the hypothesis was
registered (commit ``5c2be420``, #1533, decision 7640396927) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round49_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BM1 is one account,
AF2's (``explore_research.simulate_events``, X7's event-day account, ``top``
20) on K2's event days (``round14_research.quarter_events``); the window
(``round14_research.segment_window``), the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``
through ``round42_research.reduction_adjusted``), ``explore_judge``, AF2's
latest quarter (``round15_research._known`` as ``round23_research``) and
AF2's list for the overlap (``round23_research.load_quarter_statements``,
``accruals_4q``, ``HYPOTHESES["AF2"]``), the foreign issuers' Q2 count
(``round23_research.foreign_late``), the member table
(``mainstream_research``: ``members_problems``, ``read_members``,
``build_context``, ``group_members``), the statuses
(``round15_research.load_statuses``), the overlap
(``round10_research.overlap_share``, ``overlap_summary``), the gate, the
ledgers and the ledger's write check are imported.  New here are only
``cpl`` (the two regimes by ``period_end``), ``cpl_chg``, the blank event
days (both sides in cash), 第 11 點's listed parts and ``--coverage-only``'s
comparison and questions.

Each event day T (after its close, only rows with ``announcement_date`` ≤ T
for the latest quarter q; q − 4 by ``period_end``):

- BM1: ``cpl_chg`` = (cpl(q) − cpl(q−4)) ÷ ((total_assets(q) +
  total_assets(q−4)) / 2), cpl = ``advance_receipts`` for a ``period_end``
  ≤ 2017-12-31 and ``contract_liabilities_current`` for one ≥ 2018-03-31;
  large first among the valued, ties by sha256(<T>:<instrument_id>); the
  first 20, 1/20 of T+1's cash each, held to the next event day.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.473 (97 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of the exploration and the validation
(each loaded to its own end), no return at all.  ``picks.csv`` and
``trades.csv`` name companies: they stay in the local output folder (#1
decision 7573363626), a README beside them says so.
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
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402

VERSION = 1
DESIGN = "1538"
TOOL = "round50_research"
REGISTRATION_COMMIT = "5c2be420"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1533#issuecomment-7640396927"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 10 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS, rule "
    "quarterly): the exploration's first event day from the start, a later "
    "segment's first event day from the session before its first day; each "
    "segment simulated on its own, reading the bars, the statements and the "
    "member snapshots to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第五十輪 門檻: 1 − Φ(z) = 0.025 ÷ 97, z = 3.4726, 3.473 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.473
ROUND = 50
ROUND_SIZE = 1
# the 96 of round 49's paragraph and BM1
CUMULATIVE = 97
# Every segment reads the copy from its start, as round23_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the quarterly_statements rows with "
    "announcement_date <= the last day (BM1's and AF2's), the member snapshots "
    "to the last day (mainstream_research.read_members), the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, through round42_research.reduction_adjusted
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading changes"
)

# 第 2 點: the table and its fields (thousand NTD, not converted)
STATEMENT_TABLE = r23.STATEMENT_TABLE
STATEMENT_SOURCE = r23.STATEMENT_SOURCE
ADVANCE = "advance_receipts"  # AdvanceReceipts, 2017Q4 and before
CONTRACT = "contract_liabilities_current"  # CurrentContractLiabilities, 2018Q1 on
ASSETS = r23.ASSETS
INDUSTRY_KEY = r23.INDUSTRY_KEY  # in data_json
UNREAD = ("contract_liabilities_noncurrent",)  # 第 3 點: not added
# the columns read (BM1's, and AF2's for the overlap): a DB without one refuses
NEEDED_COLUMNS = ("instrument_id", "announcement_date", "period_end", "source",
                  "data_json", ADVANCE, CONTRACT, ASSETS, r23.OPERATING, r23.CFO)  # fmt: skip
# 第 3、4 點 and 實作釋義「制度看 q 的 period_end」
OLD_LAST = date(2017, 12, 31)
NEW_FIRST = date(2018, 3, 31)
OLD, NEW = "advance", "contract"
REGIME_RULE = (
    "a row's regime by its period_end only: <= OLD_LAST reads ADVANCE, >= "
    "NEW_FIRST reads CONTRACT, between them none; announcement_date and "
    "data_json.elements not looked at; 2018 on ADVANCE and every row's "
    "contract_liabilities_noncurrent are not read"
)
LAG = 4  # q − 4
LATEST_RULE = (
    "the latest quarter known on T (announcement_date <= T, the largest "
    "period_end of every row, round15_research._known) must be the deadline's "
    "quarter"
)
BACK_RULE = (
    "q-4 by period_end (round15_research._quarter_back) among every row read "
    "to the segment's end, its announcement_date not looked at"
)
FORMULA = (
    "(cpl(q) - cpl(q-4)) / ((total_assets(q) + total_assets(q-4)) / 2); a "
    "filed 0 is a value, 0 and negative values by value"
)
ASSETS_MIN = 0.0  # the mean total assets ≤ 0: missing
FINANCIAL_CODES = r23.FINANCIAL_CODES  # q's row's industry code; mim computed
MISSING_REASONS = ("stale", "financial", "regime", "rows", "both_null",
                   "one_null", "assets_null", "assets_nonpositive")  # fmt: skip
MISSING_RULE = (
    "reasons in order (each name its first): stale, financial (q's industry "
    "code in FINANCIAL_CODES), regime (q and q-4 not in one regime), rows (no "
    "row of q-4), both_null (cpl(q) and cpl(q-4) NULL), one_null (one NULL), "
    "assets_null (total_assets(q) or (q-4) NULL), assets_nonpositive (the mean "
    "<= ASSETS_MIN); missing: ranked last, not in the sub-population"
)
FOREIGN_KEY = r23.FOREIGN_KEY
FOREIGN_RULE = r23.FOREIGN_RULE

# 第 7、8 點 and 實作釋義「空窗的帳戶」
ORDER = (
    "by cpl_chg, large first among the valued only (round5_research.order_key "
    "HIGH), ties by sha256(<T>:<instrument_id>); not by industry"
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
    "(evidence_lib.universe, TWSE and TPEx), 1/n each, also on a day with "
    "fewer than 20 valued names; not on a blank event day"
)
BLANK_RULE = (
    "an event day whose deadline quarter q and q-4 are not in one regime (q "
    "in 2018Q1～2018Q4): the hypothesis, the population and the "
    "sub-population buy nothing, the positions of the event day before are "
    "sold at this day's close as due; the days to the next event day count "
    "in the segment's length and t"
)
SUBSET_RULE = (
    "the sub-population: T's population members with cpl_chg valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)
FIRST_SIGNAL = date(2014, 5, 15)
VALIDATION_FIRST_EVENT = date(2020, 3, 31)  # 第 10 點 (2019's annual deadline)

# 第 11 點: the listed parts
DELISTED_STATUSES = r23.DELISTED_STATUSES
TOP_INDUSTRIES = 3
AF2 = "AF2"
LISTED_RULES = {
    "events": (
        "each event day: the population, the latest quarter arrived, each "
        "missing reason, the sub-population, the list, cpl(q) and cpl(q-4) "
        "both 0 in the sub-population and in the list, the regime used"
    ),
    "industries": (
        "each event day, the list's names by the member table's groups on T "
        "(mainstream_research.group_members on the latest snapshot_date <= T, "
        "the last snapshot after it): a name in k groups counted in each, the "
        "TOP_INDUSTRIES largest (ties by group id) and the names in none "
        "(unknown); not in the order"
    ),
    "af2": (
        "|BM1's list ∩ AF2's first 20 (round23_research 第 1 版 "
        "HYPOTHESES['AF2'], accruals_4q on the same T)| ÷ BM1's names "
        "(round10_research.overlap_share); a day without either list not "
        "counted, its count listed"
    ),
    "delisted": (
        "by T's year, the population members whose instruments.status is in "
        "DELISTED_STATUSES, each event day, and those of them with cpl_chg "
        "missing (round23_research.delisted_by_year)"
    ),
    "subset": SUBSET_RULE,
    "invested": (
        "the simulation's mean invested share and the unsold share; "
        "--coverage-only: each event day with a list, its names bought at T+1 "
        "(a bar, not suspended, not locked up) ÷ 20, the mean"
    ),
}
# 範圍第 4 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1385, "blank": 245, VALIDATION: 1153}
BLANK_SPAN = (date(2018, 5, 16), date(2019, 5, 15))
BLANK_DAYS = (date(2018, 5, 15), date(2018, 8, 14), date(2018, 11, 14),
              date(2019, 4, 1))  # fmt: skip
REGISTERED_EVENTS = {EXPLORATION: (23, 19), VALIDATION: (19, 19)}
REGISTERED_ACCOUNTS = {EXPLORATION: {OLD: 16, NEW: 3}, VALIDATION: {OLD: 0, NEW: 19}}
# (first T, last T, low, high) of the sub-population by event day
REGISTERED_RANGES = (
    (date(2014, 1, 1), date(2018, 4, 2), 66, 131),
    (date(2019, 1, 1), date(2019, 12, 31), 226, 235),
    (date(2020, 1, 1), date(2024, 9, 27), 261, 491),
)
REGISTERED_SHARE = 0.10  # outside the range by more than 10 % asks
FEW_NAMES = 20  # a signal day with fewer valued names than N asks
DAYS_RULE = (
    "第 10 點的段內交易日數研究 DB 的 TAIEX trading_date（panel 的 index_close），"
    "探索段從 2014-05-15、驗證段從 2020-01-02 數到段末，空窗 2018-05-16～2019-05-15"
)

# The registration (docs 第五十輪：BM1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BM1": {
        "engine": EVENTS,
        "direction": "基本面：客戶預付（未來營收的領先指標，不在原本的四個方向裡）",
        "label": "每季法定期限的事件日，`cpl_chg`（客戶預付類負債本季減去年同季，除以本季與去年同季總資產的平均；"
        "2017Q4 以前是預收款項、2018Q1 起是流動合約負債，跨制度的不算）大者先取 20 檔",
        "rule": "quarterly",
        "keys": (("cpl_chg", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BM1": "① 兩段量的不是同一個科目：探索段有訊號的 19 個事件日裡，16 個（2014-05-15～2018-04-02）用預收款項（收現基礎），"
    "3 個（2019-05-15～2019-11-14）用合約負債（履約義務基礎，含已到期未收的對價）；驗證段 19 個都用合約負債。"
    "子母體的組成也不同：預收款項那幾季只有申報那一行的公司（一般格式約三成），合約負債的是約 54%～76%。Cui 等新制下只看了兩季；"
    "② 2018-05-16～2019-05-15 的 245 個交易日兩邊都是現金，探索段有部位的日子是 1,140 日；"
    "③ 分母用平均總資產，不是 Cui 等的季底市值；排序不分產業（Cui 等是產業內十分位）。"
    "名單可能集中在預收比重高的產業（例如建設業的預收房地款），看第 11 點的產業檔數；"
    "④ 沒申報（NULL）不當 0，申報的公司不是隨機的；「一 NULL 一有值」都缺值，剛開始申報（例如新接到預付訂單）的公司進不了名單；"
    "⑤ 整包存的是更正後的值（同 AF2 的限制）；遞延收入報在預收款項 element 的公司（例如 3587，DATA_SOURCES），"
    "2017 年以前的 `advance_receipts` 照申報值，含它；"
    "⑥ 定義照文獻：Cui 等讀了全文；Zhong, Wang & Ning 只讀到摘要，沒核實的：變動的分母、年或季、樣本期、組合的兩端；"
    "⑦ 外國發行人的 Q2：事件日用一般公司的期限（8/14）。外國發行人 2021 年起的 Q2 期限是 8/31，8/14 那天最新一季不是事件日對應的那一季，"
    "那一季它們不成訊號，只是少收、不會偷看（同 AF2 第 10 點）；"
    "⑧ 做多那一端：Cui 等等權下超額主要在增加多的那一端，市值加權兩端相近；美國的 Zhong 等摘要沒寫組合的兩端；"
    "⑨ 存活者偏差同 AF2 第 8 點：`quarterly_statements` 含之後下市、轉板的公司；剩下的缺口是 2013～2024 年 16 個公司年。"
    "反面或衰退：McLean & Pontiff (2016) 樣本外低 26%、發表後低 58%；Cui 等的新制只有兩季",
}
# The degenerate cases as the code judges them (第五十輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BM1": "最新一季（`announcement_date` ≤ T 的 `quarterly_statements` 列中期末最晚的一季）不是事件日對應的那一季、"
    "q 那一列 `data_json` 的產業碼是 `basi`／`fh`／`ins`／`bd`（`mim` 照算；q−4 是別的格式也照 q）、"
    "q 與 q−4 不在同一制度（制度只看 `period_end`：≤ 2017-12-31 讀 `advance_receipts`，≥ 2018-03-31 讀 "
    "`contract_liabilities_current`；q 在 2018Q1～2018Q4）、q−4 沒有列（q−4 以 `period_end` 對季，不看 `announcement_date`）、"
    "`cpl(q)` 與 `cpl(q−4)` 都是 NULL、一個 NULL 一個有值、`total_assets(q)` 或 `total_assets(q−4)` 是 NULL、"
    "平均總資產 ≤ 0 時缺值、排最後、不進子母體，留在母體與基準；缺值的原因依序判，每檔只算第一個；"
    "申報 0 是值：兩季都是 0 時 `cpl_chg`＝0，`cpl_chg` 可以是負的，都照值排序，不是缺值；"
    "2018 年起的 `advance_receipts` 與 `contract_liabilities_noncurrent` 不讀；"
    '只在有值的檔裡大者先、同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，不分產業，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金、不以缺值的檔遞補；名單裡買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補；"
    "q 與 q−4 跨制度的事件日（2018-05-15、2018-08-14、2018-11-14、2019-04-01）策略與母體都不買，"
    "前一個事件日買的部位照常在這一天收盤賣，兩邊留現金到下一個事件日；其他事件日子母體不足 20 檔時母體照常買",
}
OVERLAP_NOTE = {
    "literature": "定義照文獻：Cui, Qu & Gao (2024) 讀了全文，其餘只讀摘要與索引頁",
    "BM1_survivor": "- 存活者偏差（BM1）：小，同 AF2 第 8 點：`quarterly_statements` 含之後下市、轉板的公司，"
    "剩下的缺口是 2013～2024 年 16 個公司年；依年的下市、轉板股缺值檔次在 `BM1/summary.md` 的「依年的下市、轉板股」",
    "events": "每個事件日：母體檔數、最新一季已到的檔數、各缺值原因的檔數（最新一季不是對應的那一季、金融格式、"
    "2018 的跨制度、q−4 沒有列、兩季都是 NULL、一 NULL 一有值、總資產 NULL、平均總資產 ≤ 0）、子母體檔數、名單檔數、"
    "子母體與名單裡 `cpl(q)`、`cpl(q−4)` 都是 0 的檔數、用的科目（預收款項或合約負債）。只列出、不判定",
    "industries": "名單的產業分布：每個事件日，名單依官方產業的逐月成員表（T 日取 `snapshot_date` ≤ T 的最新一份，"
    "`mainstream_research.group_members`）分的檔數，列檔數最多的 3 個產業（同數依產業代碼）與「未知」（成員表沒有這一檔）的檔數；"
    "一檔有幾個產業碼時每個碼各算一次，產業檔數加總可以大於名單檔數；成員表涵蓋 2013-01～2024-09，之後的事件日用最後一份。"
    "只列出、不改排序",
    "af2": '和 AF2（`round23_research` 第 1 版的 `HYPOTHESES["AF2"]`，`accruals_4q` 小者先的前 20 名，同一個 T 算）的重疊比例：'
    "|BM1 的名單 ∩ AF2 的名單| ÷ BM1 當天的名單檔數；BM1 或 AF2 當天沒有名單的事件日不計入平均，天數另列。只列出、不判定",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 `cpl_chg` 缺值的檔次，"
    "另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "subset": "對子母體的超額：子母體是 T 日在母體內、`cpl_chg` 有值的全部股票，同一帳戶規則（X7 的事件日帳戶）等權買進、"
    "持有到下一個事件日。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 有公司代號：只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR（#1 決定 7573363626）；"
    "公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json` 這類只含日期、代碼與計數的檔",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "quarter", "regime",
               "cpl_chg", "cpl_q", "cpl_q4", "mean_assets", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "coverage", "delisted", "overlap",
                 "accounts", "blank", "invested", "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "cpl_chg": {
                "table": [STATEMENT_TABLE, STATEMENT_SOURCE],
                "fields": [ADVANCE, CONTRACT, ASSETS, list(UNREAD)],
                "columns": list(NEEDED_COLUMNS),
                "industry": [INDUSTRY_KEY, list(FINANCIAL_CODES)],
                "regime": [OLD_LAST, NEW_FIRST, OLD, NEW, REGIME_RULE],
                "lag": LAG,
                "latest": LATEST_RULE,
                "back": BACK_RULE,
                "formula": FORMULA,
                "assets_min": ASSETS_MIN,
                "missing": [list(MISSING_REASONS), MISSING_RULE],
                "foreign": [FOREIGN_KEY, FOREIGN_RULE],
                # AF2's reading (round15_research._known, _quarter_back via
                # round23_research), its list and foreign_late
                "af2": [r23.HYPOTHESES[AF2], r23.VERSION, r23.definitions_sha256()],
                "p2": [r15.VERSION, r15.definitions_sha256()],
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                "blank": BLANK_RULE,
                "subset": [SUBSET, SUBSET_RULE],
                # X7's simulate_events, the population, the loading and
                # explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
                # quarter_events, segment_window
                "k2": [r14.VERSION, r14.definitions_sha256()],
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, VALIDATION_FIRST_EVENT, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "statuses": list(DELISTED_STATUSES),
                "top_industries": TOP_INDUSTRIES,
                # the member table, its sha256 and REMAP_2023 (M1's)
                "mainstream": [
                    ms.VERSION,
                    ms.definitions_sha256(),
                    ms.MEMBERS_SHA256,
                    ms.REMAP_2023,
                    ms.REMAP_BEFORE,
                ],
                "registered": [
                    REGISTERED_DAYS,
                    list(BLANK_SPAN),
                    list(BLANK_DAYS),
                    REGISTERED_EVENTS,
                    REGISTERED_ACCOUNTS,
                    [list(row) for row in REGISTERED_RANGES],
                    REGISTERED_SHARE,
                ],
                "few": FEW_NAMES,
                "days": DAYS_RULE,
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": [{str(k): v for k, v in REGIME_NAMES.items()}, REASON_NAMES],
                "share": [r10.VERSION, r10.definitions_sha256()],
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
    fields and the columns read, the regimes by period_end, q's latest and
    q − 4's reading, cpl_chg and its mean assets, the financial codes, the
    missing reasons, the order, N, 1/20, the sale, the benchmark, the blank
    event days, the sub-population, the account and the tools imported with
    their hashes, the start and the bar exclusions, the listed parts and the
    registration's numbers, the member table, the segments, the costs, the
    limits, the thresholds and the adjustment).  A changed tool needs a new
    exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Statement:
    """One ``quarterly_statements`` row for BM1 (thousand NTD), None when the
    column is NULL."""

    announced: date
    period_end: date
    industry: str | None
    advance: float | None
    contract: float | None
    assets: float | None
    foreign: bool = False  # data_json names #1101's foreign issuers' Q2 rule


has_table = r23.has_table


def columns_of(db: Path, table: str) -> set[str]:
    con = lib.connect_read_only(db)
    try:
        return {row[1] for row in con.execute(f"pragma table_info({table})")}
    finally:
        con.close()


def quarter_end(day: date) -> bool:
    return (day.month, day.day) in ((3, 31), (6, 30), (9, 30), (12, 31))


def load_statements(
    db: Path, series: dict[int, lib.Series], end: date
) -> tuple[dict[int, list[Statement]], int]:
    """第 2 點: every ``quarterly_statements`` row with ``announcement_date`` ≤
    ``end`` (none after it read), by announcement; and the rows whose
    ``period_end`` is not a quarter's end (asked, 範圍第 4 項)."""

    out: dict[int, list[Statement]] = {}
    odd = 0
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, announcement_date, period_end, {ADVANCE}, "
            f"{CONTRACT}, {ASSETS}, json_extract(data_json, '$.{INDUSTRY_KEY}'), "
            f"json_extract(data_json, '$.{FOREIGN_KEY}') from {STATEMENT_TABLE} "
            "where source = ? and announcement_date is not null "
            "and announcement_date <= ? order by announcement_date, period_end",
            (STATEMENT_SOURCE, end.isoformat()),
        )
        for iid, announced, period_end, advance, contract, assets, code, rule in rows:
            if iid not in series:
                continue
            ended = date.fromisoformat(period_end)
            odd += not quarter_end(ended)
            out.setdefault(iid, []).append(
                Statement(
                    date.fromisoformat(announced),
                    ended,
                    code,
                    None if advance is None else float(advance),
                    None if contract is None else float(contract),
                    None if assets is None else float(assets),
                    rule == FOREIGN_RULE,
                )
            )
    finally:
        con.close()
    return out, odd


@dataclass
class Context:
    """``explore_research``'s context (the market and the quotes), BM1's
    statements (and each instrument's rows by ``period_end``), AF2's
    statements, the member snapshots (``mainstream_research``'s context on the
    same market) and the statuses.  One panel."""

    base: ex.Context
    statements: dict[int, list[Statement]] = field(default_factory=dict)
    by_end: dict[int, dict[date, Statement]] = field(default_factory=dict)
    af2_statements: dict[int, list[r23.QuarterStatement]] = field(default_factory=dict)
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


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``), BM1's and AF2's statements, the member
    snapshots and the statuses to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel = base.market.panel
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    statements, odd = load_statements(db, panel.series, end)
    by_end = {iid: _known(rows, date.max) for iid, rows in statements.items()}
    af2_statements = r23.load_quarter_statements(db, panel.series, end)
    statement_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    groups = ms.build_context(base.market, ms.read_members(members, end))
    member_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    return Context(
        base,
        statements,
        by_end,
        af2_statements,
        groups,
        statuses,
        odd,
        load_seconds={
            "panel": panel_seconds,
            "statements": statement_seconds,
            "members": member_seconds,
            "statuses": time.monotonic() - t0,
        },
    )


# --- BM1: cpl and cpl_chg ---------------------------------------------------------


def regime(period_end: date) -> str | None:
    """``REGIME_RULE``: OLD, NEW or None (between the two)."""

    if period_end <= OLD_LAST:
        return OLD
    if period_end >= NEW_FIRST:
        return NEW
    return None


def cpl(row: Statement) -> float | None:
    """第 3 點: the row's customer prepayments by its own ``period_end``."""

    kind = regime(row.period_end)
    if kind == OLD:
        return row.advance
    if kind == NEW:
        return row.contract
    return None


def blank(quarter: date) -> bool:
    """``BLANK_RULE``: the deadline's quarter and q − 4 not in one regime."""

    kind = regime(quarter)
    return kind is None or regime(_quarter_back(quarter, LAG)) != kind


@dataclass(frozen=True)
class Change:
    value: float | None
    reason: str | None = None  # one of MISSING_REASONS or None
    now: float | None = None  # cpl(q)
    back: float | None = None  # cpl(q − 4)
    assets: float | None = None  # the mean total assets
    regime: str | None = None


def cpl_chg(ctx: Any, item: lib.Series, day: date, quarter: date) -> Change:
    """第 3～6 點 on T (``day``) for the deadline's ``quarter``."""

    iid = item.instrument_id
    known = _known(ctx.statements.get(iid, []), day)
    if not known or max(known) != quarter:
        return Change(None, "stale")
    now = known[quarter]
    if now.industry in FINANCIAL_CODES:
        return Change(None, "financial")
    if blank(quarter):
        return Change(None, "regime")
    back = ctx.by_end.get(iid, {}).get(_quarter_back(quarter, LAG))
    if back is None:
        return Change(None, "rows")
    kind = regime(quarter)
    a, b = cpl(now), cpl(back)
    if a is None and b is None:
        return Change(None, "both_null", regime=kind)
    if a is None or b is None:
        return Change(None, "one_null", a, b, regime=kind)
    if now.assets is None or back.assets is None:
        return Change(None, "assets_null", a, b, regime=kind)
    mean = (now.assets + back.assets) / 2
    if mean <= ASSETS_MIN:
        return Change(None, "assets_nonpositive", a, b, mean, kind)
    return Change((a - b) / mean, None, a, b, mean, kind)


# --- the plans --------------------------------------------------------------------


segment_window = r14.segment_window
quarter_events = r14.quarter_events
_window_facts = r5._window_facts
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
foreign_late = r23.foreign_late
delisted_by_year = r23.delisted_by_year
_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_group_labels = r15._group_labels


def _timed(ctx: Any, key: str, run: Callable[[], Any]) -> Any:
    t0 = time.perf_counter()
    try:
        return run()
    finally:
        ctx.seconds[key] += time.perf_counter() - t0


def af2_names(ctx: Any, day: date, members, quarter: date) -> set[int]:
    """AF2's list on ``day`` (``round23_research`` 第 1 版的
    ``HYPOTHESES["AF2"]``: ``accruals_4q`` small first, missing last, ties by
    the hash, 20, as ``round23_research.plan_events``)."""

    def run() -> set[int]:
        spec = r23.HYPOTHESES[AF2]
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        af2 = ctx.af2
        rows = sorted(
            (
                r5.order_key(
                    {feature: r23.accruals_4q(af2, item, day, quarter).value},
                    keys,
                    pr.tie_break(day, item.instrument_id),
                ),
                item.instrument_id,
            )
            for item, _k in members
        )
        return {iid for _key, iid in rows[: spec["top"]]}

    return _timed(ctx, "af2_order", run)


def industries_of(ctx: Any, day: date, names: list[int]) -> dict[str, Any]:
    """``LISTED_RULES["industries"]``: the list's groups on T."""

    def run() -> dict[str, Any]:
        groups, _retro, _remapped = ms.group_members(ctx.groups, day)
        counts: Counter = Counter()
        unknown = 0
        for iid in names:
            mine = [g for g, ids in groups.items() if iid in ids]
            for g in mine:
                counts[g] += 1
            unknown += not mine
        snapshot = ms.snapshot_on(ctx.groups, day)
        top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_INDUSTRIES]
        return {
            "snapshot": None if snapshot is None else snapshot.isoformat(),
            "top": [[g, n] for g, n in top],
            "unknown": unknown,
            "groups": len(counts),
        }

    return _timed(ctx, "industries", run)


def _gone(ctx: Any, members, missing: set[int]) -> tuple[int, int]:
    """(the delisted or transferred members, those with cpl_chg missing)."""

    gone = gone_missing = 0
    for item, _k in members:
        if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
            gone += 1
            gone_missing += item.instrument_id in missing
    return gone, gone_missing


def _fillable(ctx: Any, names: list[int], s: int) -> int:
    """The names ``simulate_events`` can buy at ``s`` (a bar, tradable, not
    locked up; the account's cash does not decide)."""

    out = 0
    for iid in names:
        q = ctx.quote(iid, s)
        out += q is not None and q.tradable and not q.locked_up
    return out


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    overlap: dict[str, list[float]] = field(default_factory=dict)
    apart: int = 0  # event days without either list (not in the overlap)
    accounts: Counter = field(default_factory=Counter)
    blank: list[str] = field(default_factory=list)
    signal_days: int = 0
    event_days: int = 0


def plan_bm1(ctx: Any, first: int, last: int, keep_rows=True) -> Plan:
    """BM1 第 5～8 點 on the event days of the segment: ``cpl_chg`` in T's
    population large first among the valued, 20, held to the next event day
    (X7); the population and the sub-population on the same days, none on a
    blank one; 第 11 點's listed parts."""

    spec = HYPOTHESES["BM1"]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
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
        empty = blank(quarter)
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, _k in members:
            got = cpl_chg(ctx, item, day, quarter)
            reasons[got.reason] += 1
            rows.append((item, got, pr.tie_break(day, item.instrument_id)))
        ctx.seconds[feature] += time.perf_counter() - t0
        valued = [row for row in rows if row[1].value is not None]
        valued.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = valued[:top]
        names = [item.instrument_id for item, _g, _t in chosen]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        kind = regime(quarter)
        out.event_days += 1
        if valued:
            out.signal_days += 1
            out.accounts[kind] += 1
        if empty:
            out.blank.append(day.isoformat())
        zero = [got.now == 0 and got.back == 0 for _i, got, _t in valued]
        event = {
            "signal_date": day.isoformat(),
            "quarter": quarter.isoformat(),
            "account": kind if not empty else None,
            "blank": empty,
            "members": len(members),
            "arrived": len(members) - reasons["stale"],
            **{key: reasons[key] for key in MISSING_REASONS},
            "valued": len(valued),
            "names": len(names),
            "zero_subset": sum(zero),
            "zero_names": sum(zero[:top]),
            "foreign_stale": _timed(
                ctx,
                "foreign",
                lambda: sum(
                    1
                    for item, got, _t in rows
                    if got.reason == "stale" and foreign_late(ctx, item, day, quarter)
                ),
            ),
            "fillable": _fillable(ctx, names, at + 1),
            "delisted": gone,
            "delisted_missing": gone_missing,
            "industries": industries_of(ctx, day, names),
        }
        year = _year(out.coverage, day, len(members))
        for key in ("valued", "delisted", "delisted_missing"):
            _add(year, key, event[key])
        others = af2_names(ctx, day, members, quarter) if names else set()
        share = overlap_share(names, others)
        event["af2"] = share
        if share is None:
            out.apart += 1
        else:
            out.overlap.setdefault(str(day.year), []).append(share)
        out.events.append(event)
        out.picks[at + 1] = names
        out.population[at + 1] = (
            [] if empty else [item.instrument_id for item, _k in members]
        )
        out.subset[at + 1] = sorted(item.instrument_id for item, _g, _t in valued)
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        if not keep_rows:
            continue
        for place, (item, got, tie) in enumerate(chosen, 1):
            values = {
                "quarter": quarter.isoformat(),
                "regime": got.regime,
                "cpl_chg": got.value,
                "cpl_q": got.now,
                "cpl_q4": got.back,
                "mean_assets": got.assets,
            }
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    return out


def invested_estimate(events: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only): bought at T+1 ÷ 20,
    the mean over the event days with a list."""

    top = HYPOTHESES["BM1"]["top"]
    values = [e["fillable"] / top for e in events if e["names"]]
    return statistics.fmean(values) if values else None


# --- the registration's numbers (範圍第 4 項) ----------------------------------------


def taiex_days(ctx: Any) -> list[date]:
    """``DAYS_RULE``: TAIEX's trading dates in the research DB (the panel's
    ``index_close``, read from the copy's start to the segment's end)."""

    return sorted(ctx.panel.index_close)


def segment_days(sessions: list[date], segment: str) -> int:
    """第 10 點's 交易日: the exploration from the first T, the validation
    from its first day, the blank span, each to its last day."""

    if segment == "blank":
        start, end = BLANK_SPAN
    else:
        first_day, end = SEGMENTS[segment]
        start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in sessions)


def registered_range(day: date) -> tuple[int, int] | None:
    for first, last, low, high in REGISTERED_RANGES:
        if first <= day <= last:
            return low, high
    return None


def out_of_range(n: int, low: int, high: int) -> bool:
    """Outside [low, high] by more than REGISTERED_SHARE of the bound."""

    return n < low * (1 - REGISTERED_SHARE) or n > high * (1 + REGISTERED_SHARE)


def questions(
    result: dict[str, Any],
    segment: str,
    sessions: list[date],
    odd_ends: int,
    panel_sessions: list[date] | None = None,
) -> dict[str, Any]:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    keys = [segment, "blank"] if segment == EXPLORATION else [segment]
    # [TAIEX's days, the registration's, differ, the panel's sessions (listed)]
    days = {
        key: [
            segment_days(sessions, key),
            REGISTERED_DAYS[key],
            segment_days(sessions, key) != REGISTERED_DAYS[key],
            None if panel_sessions is None else segment_days(panel_sessions, key),
        ]
        for key in keys
    }
    window = result.get("window") or {}
    mine = (window.get("event_days", 0), window.get("signal_days", 0))
    registered_ = REGISTERED_EVENTS[segment]
    events = [list(mine), list(registered_), mine != registered_]
    accounts = result.get("accounts") or {}
    theirs = REGISTERED_ACCOUNTS[segment]
    account_rows = {
        kind: [
            accounts.get(kind, 0),
            theirs[kind],
            accounts.get(kind, 0) != theirs[kind],
        ]
        for kind in (OLD, NEW)
    }
    expected_blank = (
        [d.isoformat() for d in BLANK_DAYS] if segment == EXPLORATION else []
    )
    blank_row = [result.get("blank") or [], expected_blank,
                 (result.get("blank") or []) != expected_blank]  # fmt: skip
    ranges, few, unranged = [], [], []
    for e in result.get("events") or []:
        if e["blank"]:
            continue
        day = date.fromisoformat(e["signal_date"])
        bounds = registered_range(day)
        if bounds is None:
            unranged.append([e["signal_date"], e["valued"]])
        elif out_of_range(e["valued"], *bounds):
            ranges.append([e["signal_date"], e["valued"], list(bounds)])
        if e["valued"] < FEW_NAMES:
            few.append([e["signal_date"], e["valued"]])
    out = {
        "days": days,
        "events": events,
        "accounts": account_rows,
        "blank": blank_row,
        "ranges": ranges,
        "unranged": unranged,
        "few": few,
        "odd_ends": odd_ends,
    }
    out["ask"] = bool(
        any(row[2] for row in days.values())
        or events[2]
        or any(row[2] for row in account_rows.values())
        or blank_row[2]
        or ranges
        or few
        or odd_ends
    )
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
) -> tuple[pr.Simulation, pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population, the sub-population): X7's account
    (``explore_research.simulate_events``), BM1 ``top`` 20, the population
    and the sub-population ``top`` None (1/n each), the same event days."""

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
    return mine, population, subset


def _listed(planned: Plan) -> dict[str, Any]:
    return {
        "events": planned.events,
        "coverage": planned.coverage,
        "delisted": delisted_by_year(planned.coverage),
        "overlap": {**overlap_summary(planned.overlap), "apart": planned.apart},
        "accounts": {kind: planned.accounts.get(kind, 0) for kind in (OLD, NEW)},
        "blank": planned.blank,
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BM1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bm1(ctx, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result.update(_listed(planned))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["invested"] = invested_estimate(planned.events)
        if segment != USED:
            result["questions"] = questions(
                result, segment, taiex_days(ctx), ctx.odd_ends, sessions
            )
        return result
    mine, population, subset = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    subs = pr.daily_returns(subset.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    excess = {
        POPULATION: pr.excess_metrics([a - b for a, b in zip(returns, others)]),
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
    result["counts"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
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
_excess_line = r15._excess_line
_yearly_lines = r15._yearly_lines
REGIME_NAMES = {OLD: "預收款項", NEW: "合約負債", None: "—"}
REASON_NAMES = {
    "stale": "最新一季不是對應的那一季",
    "financial": "金融格式",
    "regime": "2018 的跨制度",
    "rows": "q−4 沒有列",
    "both_null": "兩季都是 NULL",
    "one_null": "一 NULL 一有值",
    "assets_null": "總資產 NULL",
    "assets_nonpositive": "平均總資產 ≤ 0",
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


def _industry_cell(part: dict[str, Any], labels: dict[str, str]) -> str:
    top = "、".join(f"{labels.get(g, g)} {n}" for g, n in part["top"])
    return top or "—"


def event_lines(events: list[dict[str, Any]], labels: dict[str, str]) -> list[str]:
    """第 11 點 each event day (no return)."""

    head = ["事件日", "對應的季", "科目", "母體", "最新一季已到",
            *(REASON_NAMES[key] for key in MISSING_REASONS), "子母體", "名單",
            "兩季都是 0（子母體）", "（名單）", "外國發行人 Q2（8/14）", "T+1 買得到",
            "產業（前 3）", "未知", "和 AF2 的重疊"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | --- | "
        + " | ".join("---:" for _ in head[3:-3])
        + " | --- | ---: | ---: |",
    ]
    for e in events:
        foreign = f"{e['foreign_stale']:,}" if e["quarter"][5:7] == "06" else "—"
        cells = [
            e["signal_date"] + ("（空窗）" if e["blank"] else ""),
            e["quarter"],
            REGIME_NAMES[e["account"]],
            f"{e['members']:,}",
            f"{e['arrived']:,}",
            *(f"{e[key]:,}" for key in MISSING_REASONS),
            f"{e['valued']:,}",
            f"{e['names']:,}",
            f"{e['zero_subset']:,}",
            f"{e['zero_names']:,}",
            foreign,
            f"{e['fillable']:,}",
            _industry_cell(e["industries"], labels),
            f"{e['industries']['unknown']:,}",
            _pct(e.get("af2"), 1),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def delisted_lines(rows: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 事件日 | 母體檔次 | `cpl_chg` 缺值的檔次 | 母體裡的下市、轉板股檔次 "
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
        OVERLAP_NOTE["BM1_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一個事件日",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：第一個事件日 {window.get('first_signal', '—')}，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日（空窗的日子也算）；事件日 {window.get('event_days', 0)} 個、"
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
    """第 11 點 (only listed): the events, the overlap, the years."""

    accounts = result.get("accounts") or {}
    lines = [
        "## 每個事件日（第 11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["events"] + "；" + OVERLAP_NOTE["industries"] + "。",
        "",
        f"有訊號的事件日用的科目：預收款項 {accounts.get(OLD, 0)} 個、合約負債 {accounts.get(NEW, 0)} 個；"
        f"空窗的事件日：{'、'.join(result.get('blank') or []) or '沒有'}。",
        "",
        *event_lines(result.get("events") or [], labels),
        "",
    ]
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            "## 和 AF2 的重疊（第 11 點）",
            OVERLAP_NOTE["af2"],
            overlap,
            lambda v: _pct(v, 1),
        )
        lines += [f"不計入的事件日：{overlap.get('apart', 0):,} 個。", ""]
    if result.get("delisted"):
        lines += [
            "## 依年的下市、轉板股（第 11 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            *delisted_lines(result["delisted"]),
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
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。{OVERLAP_NOTE['subset']}。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {name: name, POPULATION: "母體（基準）", SUBSET: "子母體（只列出）",
                  TAIEX: "加權指數（價格指數）"}  # fmt: skip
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
    mine, population, subset = result["_equity"]
    (out / "README.md").write_text(
        f"# {name} 的輸出\n\n{OVERLAP_NOTE['private']}。\n", encoding="utf-8"
    )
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
    row["invested"] = result.get("invested")
    row["unsold_share"] = result.get("unsold_share")
    row["accounts"] = result.get("accounts")
    row["blank"] = result.get("blank")
    overlap = result.get("overlap") or {}
    row["overlap_af2"] = {k: overlap.get(k) for k in ("days", "mean", "apart")}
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
        OVERLAP_NOTE["BM1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第五十輪：BM1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：BM1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是 "
        "`round14_research.quarter_events`；日數是有淨值的交易日（空窗兩邊都是現金的日子也算）",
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
        sub = row.get("subset_excess") or {}
        if sub:
            listed.append(
                f"- {name} 對子母體的超額：日均 {_pct(sub.get('mean'), 3)}、t {_t(sub.get('t'))}"
            )
        if row.get("names") is not None:
            listed.append(
                f"- {name} 每次調倉的名單檔數：平均 {lib.num(row['names'], 1)}"
            )
        part = row.get("overlap_af2") or {}
        if part.get("days"):
            listed.append(
                f"- {name} 和 AF2 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個事件日，"
                f"不計入 {part.get('apart', 0):,} 個）"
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
    "- 只數檔數、日期與科目；`cpl_chg` 是訊號的輸入，照算；不跑模擬、不算持有期間的報酬，對子母體的超額不列",
    f"- BM1：{DEGENERATE['BM1']}",
    "- " + OVERLAP_NOTE["events"],
    "- " + OVERLAP_NOTE["industries"],
    "- " + OVERLAP_NOTE["af2"],
    "- 依年的下市、轉板股：" + OVERLAP_NOTE["delisted"],
    "- 平均投入比例是不讀價格的估計：每個有名單的事件日，名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均，"
    "不計順延；期末未賣的比例由探索段、驗證段的報告列模擬的實數",
    "- 外國發行人 Q2（8/14）：8/14 事件日因最新一季不是對應的那一季缺值、而那一季的列照外國發行人的 Q2 期限"
    "（`data_json` 的 `deadline_rule`）在 T 之後才可得的檔數，只數、不讀它的值",
    "- 和登記段第 10 點的段落表對照：段內交易日數研究 DB 的 TAIEX `trading_date`（同登記段），探索段從第一個訊號日 2014-05-15、"
    "驗證段從 2020-01-02 數到段末，空窗從 2018-05-16 數到 2019-05-15；日線的交易日（`Panel.sessions`）並列、不比；"
    "本工具有淨值的交易日從第一個事件日的下一個交易日起（探索段 2014-05-16、驗證段 2020-04-01），和登記段從第一個訊號日"
    "（驗證段從段首）算的日數差是口徑差",
    "- 和登記段「依事件日的檔數」對照：登記段的母體是近似（T 日沒停牌、往前 20 根均量 ≥ 1,000 張，沒排除總資產 NULL 或平均 ≤ 0），"
    "本工具的子母體是共同口徑母體裡 `cpl_chg` 有值的檔；檔數落在登記段的範圍外、且差超過 10% 時提問",
    "- 探索段前先提問的情況（#1538 範圍第 4 項），出現任一種先在工具單提問、不跑探索段：段內交易日數（探索段、空窗、驗證段）和第 10 點的表不同；"
    "事件日數或有訊號的事件日數不同；各段用哪個科目的事件日數不同；空窗的事件日不是登記的 4 個；"
    "任一個有訊號的事件日的子母體檔數落在登記段的範圍外、且差超過 10%；有訊號的事件日子母體不足 20 檔（列出日期與檔數）；"
    "`quarterly_statements` 有 `period_end` 不是季底的列",
)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = (part["hypotheses"]["BM1"].get("questions")) or {}
        if not q:
            continue
        lines += [
            f"### {SEGMENT_NAMES[segment]}（要提問：{_cell(q['ask'])}）",
            "",
            "| 項目 | 本工具 | 登記段 | 不同 | 日線的交易日（並列） |",
            "| --- | ---: | ---: | --- | ---: |",
        ]
        names = {EXPLORATION: "探索段的交易日", VALIDATION: "驗證段的交易日",
                 "blank": "其中兩邊都是現金（空窗）"}  # fmt: skip
        for key, row in q["days"].items():
            lines.append(
                f"| {names[key]} | {_cell(row[0])} | {_cell(row[1])} | {_cell(row[2])} "
                f"| {_cell(row[3])} |"
            )
        mine, theirs, differ = q["events"]
        lines += [
            f"| 事件日 | {mine[0]:,} | {theirs[0]:,} | {_cell(differ)} | — |",
            f"| 有訊號的事件日 | {mine[1]:,} | {theirs[1]:,} | {_cell(differ)} | — |",
            *(
                f"| 用{REGIME_NAMES[kind]}的事件日 | {row[0]:,} | {row[1]:,} | {_cell(row[2])} | — |"
                for kind, row in q["accounts"].items()
            ),
            f"| 空窗的事件日 | {'、'.join(q['blank'][0]) or '—'} | {'、'.join(q['blank'][1]) or '—'} "
            f"| {_cell(q['blank'][2])} | — |",
            f"| `period_end` 不是季底的列 | {q['odd_ends']:,} | 0 | {_cell(bool(q['odd_ends']))} | — |",
            "",
            "子母體落在登記段範圍外、且差超過 10% 的事件日："
            + (
                "、".join(
                    f"{d}（{n} 檔，登記 {r[0]}～{r[1]}）" for d, n, r in q["ranges"]
                )
                or "沒有"
            )
            + "。",
            "",
            "有訊號、子母體不足 20 檔的事件日："
            + ("、".join(f"{d}（{n} 檔）" for d, n in q["few"]) or "沒有")
            + "。",
            "",
        ]
        if q["unranged"]:
            lines += [
                "登記段沒有範圍的事件日（只列出）："
                + "、".join(f"{d}（{n} 檔）" for d, n in q["unranged"])
                + "。",
                "",
            ]
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BM1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB",
        *COVERAGE_NOTES,
        "",
        *question_lines(body["segments"]),
    ]
    for segment, part in body["segments"].items():
        row = part["hypotheses"]["BM1"]
        window = row["window"] or {}
        parts = part.get("load_seconds_parts") or {}
        seconds = row.get("seconds") or {}
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀到 {part['read_until']}；第一個事件日 "
            f"{window.get('first_signal', '—')}，有淨值的交易日 {window.get('days', 0):,} 日）",
            "",
            f"- 載入 {part['load_seconds']:.0f} 秒（panel {parts.get('panel', 0):.0f} 秒、"
            f"`quarterly_statements` {parts.get('statements', 0):.0f} 秒、成員表 "
            f"{parts.get('members', 0):.0f} 秒、標的狀態 {parts.get('statuses', 0):.0f} 秒），"
            f"日線 {part.get('bars', 0):,} 根；名單與另列 {seconds.get('plan', 0.0):.1f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in seconds.items() if k != "plan")
            + "）",
            f"- 平均投入比例的估計 {_pct(row.get('invested'), 1)}；和 AF2 的重疊平均 "
            f"{_pct((row.get('overlap') or {}).get('mean'), 1)}（不計入 "
            f"{(row.get('overlap') or {}).get('apart', 0):,} 個事件日）",
            "",
            *event_lines(row.get("events") or [], labels),
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(row.get("delisted") or {}),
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
        progress(f"{segment} loaded ({loaded:.1f}s)")
        header = header or _header(db, EXPLORATION, command, SEGMENTS[VALIDATION][1])
        labels.update(_group_labels(ctx.groups))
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
    """Every run needs ``quarterly_statements`` and the columns read: without
    one every value would be missing, not a run of the registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第五十輪 BM1 的假設」)"
    if not has_table(db, STATEMENT_TABLE):
        return [f"{db} has no {STATEMENT_TABLE} table {where}"]
    found = columns_of(db, STATEMENT_TABLE)
    return [
        f"{db}: the {STATEMENT_TABLE} table has no {column} column {where}"
        for column in NEEDED_COLUMNS
        if column not in found
    ]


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
        help="exploration (required, not with --coverage-only): BM1; each runs "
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
