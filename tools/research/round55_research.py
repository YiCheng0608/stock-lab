"""Round 55 of the new-strategy exploration: BU1 (#1576).

docs/spec/evidence.md 第五十五輪：BU1 and 第五十五輪實作釋義: the hypothesis
was registered (commit ``8db60955``, #1574, decision 7669364763) before
anyone ran a tool on it.  Nothing here is a command-line option: a change of
a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round50_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BU1 is one account
(``explore_research.simulate_events``, X7's event-day account, ``top`` 20)
on the 3/31 event day of K2's (``round14_research.quarter_events``); the
population (``evidence_lib.universe``), the loading
(``explore_research.load_context`` through
``round42_research.reduction_adjusted``), ``explore_judge``, the statement
reading and the ``not_applicable`` test (``round32_research``), the lists of
the overlap (AQ2, AG2, AH1, AB1 through ``round32_research``; AJ1 through
``round47_research.aj1_names``), ``explore_research.turnover_60``, the
industries (``round50_research.industries_of``, the member table of
``mainstream_research``), the statuses, the overlap share, the gate, the
ledgers and the ledger's write check are imported.  New here are only the
reading of ``patent_grants``, P_i, R_i (the y−3 Q4 row), IE and 第 11 點's
listed parts.

Each 3/31 event day T_y (y ≥ 2016, after its close):

- P_i: the distinct certificates of the rows announced in y−1 with
  ``available_date`` ≤ T and ``kind`` starting with ``B``, a row counted for
  its ``instrument_id``, else for its ``parent_instrument_id``;
- R_i: ``rd_expense_ytd`` of the (y−3)-12-31 Q4 row (``source``
  ``mops_tifrs_zip``, ``announcement_date`` ≤ T);
- IE_i = P_i ÷ R_i when P_i ≥ 1 and R_i > 0; large first, ties by
  sha256(<T>:<instrument_id>); the first 20, 1/20 of T+1's cash each, held
  to the next 3/31 event day's close.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.475 (98 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of the exploration and the validation
(each loaded to its own end), no return at all.  The patent gazette is not
to be spread (DATA_SOURCES「專利公報」): no applicant name is read;
``picks.csv`` and ``trades.csv`` name companies and stay in the local output
folder, a README beside them says so.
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
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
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
import round20_research as r20  # noqa: E402
import round23_research as r23  # noqa: E402
import round24_research as r24  # noqa: E402
import round25_research as r25  # noqa: E402
import round26_research as r26  # noqa: E402
import round29_research as r29  # noqa: E402
import round32_research as r32  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round47_research as r47  # noqa: E402
import round50_research as r50  # noqa: E402

VERSION = 1
DESIGN = "1576"
TOOL = "round55_research"
REGISTRATION_COMMIT = "8db60955"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1574#issuecomment-7669364763"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 10 點: the common segments
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (SEGMENTS): the exploration's first 3/31 event day "
    "from the start, a later segment's first 3/31 event day from the session "
    "before its first day; equity from the session after it; each segment "
    "simulated on its own, reading the bars, the patent rows, the statements "
    "and the member snapshots to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第五十五輪 門檻: 1 − Φ(z) = 0.025 ÷ 98, z = 3.4753, 3.475 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.475
ROUND = 55
ROUND_SIZE = 1
# the 97 of round 54's paragraph and BU1
CUMULATIVE = 98
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the patent_grants rows with "
    "announce_date <= the last day, the Q4 quarterly_statements rows with "
    "announcement_date <= the last day, the statements of the overlap's lists "
    "(round32_research.load_quarter_statements, round15_research."
    "load_statements), the foreign holdings to the last day "
    "(round26_research.load_foreign), the member snapshots to the last day "
    "(mainstream_research.read_members), the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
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

# 第 1 點, 實作釋義「只用 3/31 的事件日」
EVENT_QUARTER_MONTH = 12  # quarter_events' 3/31 deadline (the year before's Q4)
EVENT_RULE = (
    "round14_research.quarter_events' 3/31 deadline only (the first Monday-to-"
    "Friday session on or after it, a Saturday make-up session skipped); "
    "5/15, 8/14 and 11/14 are not event days; y = T's year >= 2016"
)

# 第 2、7 點 and 實作釋義「一列的歸屬」: patent_grants
PATENT_TABLE = "patent_grants"
ANNOUNCED = "announce_date"
AVAILABLE = "available_date"
KIND = "kind"
CERTIFICATE = "certificate_number"
OWN = "instrument_id"
PARENT = "parent_instrument_id"
PATENT_COLUMNS = (ANNOUNCED, AVAILABLE, KIND, CERTIFICATE, OWN, PARENT)
INVENTION = "B"  # kind's first letter (B and 2013's B1)
WINDOW_YEARS_BACK = 1  # announced in y − 1 (1/1～12/31)
PATENT_RULE = (
    "rows announced in y-1 (1/1 to 12/31), available_date <= T (a NULL not "
    "used), kind's first letter INVENTION; a row counts for its "
    "instrument_id, else for its parent_instrument_id, neither: for none; "
    "P_i the distinct certificate_number of i's rows (one count however many "
    "rows of i, its own or its subsidiaries'), a certificate of two companies "
    "counts for each; not by applicant_count; applicant names not read"
)
BOTH_RULE = (
    "every run, before the bars: the rows of the whole patent_grants with "
    "both instrument_id and parent_instrument_id valued must be 0, else "
    "refused with their count only"
)
# 第 3、8 點 and 實作釋義「Q4 列的取法」: quarterly_statements
STATEMENT_TABLE = r32.STATEMENT_TABLE
STATEMENT_SOURCE = r32.STATEMENT_SOURCE
RD = r32.RD
FISCAL = "fiscal_period"
Q4 = "Q4"
RD_YEARS_BACK = 3  # (y − 3)-12-31
INDUSTRY_KEY = r32.INDUSTRY_KEY  # in data_json
NOT_APPLICABLE_KEY = r32.NOT_APPLICABLE_KEY  # in data_json
FINANCIAL_CODES = r32.FINANCIAL_CODES
Q4_RULE = (
    "the row with period_end (y-3)-12-31, fiscal_period Q4, source "
    "STATEMENT_SOURCE, announcement_date <= T (unique by instrument_id, "
    "period_end, fiscal_period); one year, not added up, no difference"
)
# the columns read (BU1's, and the overlap's lists'): a DB without one refuses
NEEDED_COLUMNS = (
    "instrument_id", "announcement_date", "period_end", FISCAL, "source",
    "data_json", RD, r32.OPERATING, r32.ASSETS, r24.CASH, r25.LIABILITIES,
    r32.OPEX, r32.SELLING, r32.ADMIN,
)  # fmt: skip
# 第 4 點 and 統籌已定: the reasons, judged in this order, each name its first
MISSING_ORDER = ("no_q4", "financial", "mismatch", "rd_null", "rd_zero",
                 "rd_negative", "no_patents")  # fmt: skip
RD_REASONS = MISSING_ORDER[:-1]  # the denominator's, before the patents
MISSING_RULE = (
    "in order, each name its first: no_q4 (no Q4_RULE row known on T), "
    "financial (its data_json.not_applicable names rd_expense_ytd), mismatch "
    "(not_applicable naming it and the industry code in FINANCIAL_CODES "
    "disagree), rd_null, rd_zero, rd_negative (R < 0, no value), no_patents "
    "(P_i = 0); the denominator's first since without it there is no IE "
    "whatever the count; missing: not in the sub-population, in the "
    "population and the benchmark"
)
FORMULA = "IE = P_i / R_i (count over thousand NTD), P_i >= 1 and R_i > 0"
RD_MIN = 0.0  # R ≤ 0: missing (= 0 and < 0 apart)
NO_FILTER_RULE = (
    "not filtered: both markets in one order, the financial industries not "
    "excluded otherwise (their rd is not_applicable), a grant announced "
    "before the first bar counted, a -KY counted"
)

# 第 5、6 點
ORDER = (
    "by IE, large first among the valued only (round5_research.order_key "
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
    "3/31 event day T' (explore_research.simulate_events), the new list "
    "bought at T'+1's open"
)
BENCHMARK = (
    "the same account rule on the same event days buys T's whole population "
    "(evidence_lib.universe, TWSE and TPEx), 1/n each"
)
SUBSET_RULE = (
    "the sub-population: T's population members with IE valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)
FIRST_SIGNAL = date(2016, 3, 31)
VALIDATION_FIRST_EVENT = date(2020, 3, 31)

# 第 11 點: the listed parts
DELISTED_STATUSES = r23.DELISTED_STATUSES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
PATENT_BANDS = ((1, 1), (2, 4), (5, None))  # the list's P_i: 1, 2～4, ≥ 5
KY_MARK = "KY"
KY_RULE = "the instrument's name (instruments.name) contains KY_MARK"
LOW_SHARE = r29.LOW_SHARE
RANK_RULE = (
    "a name's rank share (round29_research.turnover_shares): (the valued "
    "below it + 1) / the valued, the smallest 1/n, the largest 1; the median "
    "over the list"
)
AQ2, AG2, AH1, AB1, AJ1 = "AQ2", "AG2", "AH1", "AB1", "AJ1"
OVERLAPS = (AQ2, AG2, AH1, AB1, AJ1)
OVERLAP_RULE = (
    "each list on the same T: AQ2 round32_research 第 1 版 HYPOTHESES['AQ2'] "
    "(rd_at high first, the valued only, 20, as round32_research."
    "plan_events); AG2, AH1, AB1 round32_research.other_names (their tools' "
    "第 1 版 HYPOTHESES); AJ1 round47_research.aj1_names (round26_research "
    "第 1 版 HYPOTHESES['AJ1'], foreign_pct on T); |BU1's list ∩ it| / BU1's "
    "names (round10_research.overlap_share); a day without either list not "
    "averaged, counted apart"
)
SPEARMAN_RULE = (
    "Spearman of IE and AQ2's rd_at among the sub-population with rd_at "
    "valued: Pearson of the average ranks (ties their mean rank); fewer than "
    "2 or no spread: none"
)
LISTED_RULES = {
    "events": (
        "each event day: the population, the sub-population, the list and "
        "each missing reason (MISSING_ORDER)"
    ),
    "patents": "the list's P_i in PATENT_BANDS",
    "rd_rank": "the list's R_i rank share among the sub-population's R_i (RANK_RULE)",
    "flags": (
        "the list's names whose count is from subsidiaries only, with a "
        "grant of the window announced before their first bar, KY_RULE"
    ),
    "turnover": (
        "the list's rank share among the population's explore_research."
        "turnover_60 on T (RANK_RULE)"
    ),
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "delisted": (
        "by T's year, the population members whose instruments.status is in "
        "DELISTED_STATUSES and those of them with IE missing "
        "(round23_research.delisted_by_year)"
    ),
    "subset": SUBSET_RULE,
    "invested": (
        "the simulation's mean invested share and the unsold share; "
        "--coverage-only: each event day with a list, its names bought at T+1 "
        "(a bar, not suspended, not locked up) ÷ 20, the mean"
    ),
    "overlaps": OVERLAP_RULE,
    "spearman": SPEARMAN_RULE,
    "unrestricted": (
        "not limited to the population, every instrument of the rows read: "
        "the companies with P_i >= 1, those with R_i > 0 (RD_REASONS none), "
        "both (IE valued)"
    ),
}
# 範圍第 5 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 923, VALIDATION: 1153}
REGISTERED_EVENTS = {
    EXPLORATION: (date(2016, 3, 31), date(2017, 3, 31), date(2018, 4, 2),
                  date(2019, 4, 1)),
    VALIDATION: (date(2020, 3, 31), date(2021, 3, 31), date(2022, 3, 31),
                 date(2023, 3, 31), date(2024, 4, 1)),
}  # fmt: skip
# T: (有發明的公司（併子公司）, y−3 研發 > 0 的公司, IE 有值, 其中在近似母體, 近似母體)
REGISTERED_COUNTS = {
    date(2016, 3, 31): (614, 1257, 519, 229, 477),
    date(2017, 3, 31): (603, 1318, 513, 219, 499),
    date(2018, 4, 2): (620, 1389, 535, 221, 499),
    date(2019, 4, 1): (601, 1398, 520, 209, 443),
    date(2020, 3, 31): (594, 1425, 504, 231, 532),
    date(2021, 3, 31): (591, 1447, 496, 275, 714),
    date(2022, 3, 31): (633, 1457, 538, 207, 527),
    date(2023, 3, 31): (634, 1472, 545, 244, 623),
    date(2024, 4, 1): (620, 1493, 541, 284, 711),
    date(2025, 3, 31): (641, 1531, 574, 233, 549),
    date(2026, 3, 31): (646, 1558, 592, 286, 642),
}
REGISTERED_SHARE = 0.10  # the sub-population off the registered by more than 10 % asks
FEW_NAMES = 20  # an event day with fewer valued names than N asks
PERIODS_PER_YEAR = 36  # a window year with another number of issues asks
KNOWN_KINDS = ("B", "U", "S", "B1", "U1", "S1")
DAYS_RULE = (
    "第 10 點的段內交易日數研究 DB 的 TAIEX trading_date（panel 的 index_close），"
    "探索段從 2016-03-31、驗證段從 2020-01-02 數到段末"
)
CHECK_RULE = (
    "patent_grants announced to the segment's last day: by announce year the "
    "issues (distinct announce_date) and the inventions (distinct "
    "certificate_number of kind B*); kind's values and rows; rows with "
    "available_date NULL in the window years; the rows of the whole table "
    "with both columns valued. The loaded Q4 rows by period_end year: R > 0, "
    "= 0, NULL, not_applicable, < 0"
)

# The registration (docs 第五十五輪：BU1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BU1": {
        "engine": EVENTS,
        "direction": "基本面：研發的產出效率（不在原本的四個方向裡）",
        "label": "每年 3/31 的事件日，`IE`（前一年公告的發明專利件數，子公司併入母公司，"
        "除以三年前的全年研發費用）大者先取 20 檔",
        "rule": "annual",
        "keys": (("ie", HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BU1": "① 分子是下限：只比對整串相同的全名（同一天兩家都涵蓋的名稱不對，#1572 後 477 列）；"
    "只有智慧局核准、有台灣申請人的案，同一家在美國等地的專利、外國申請人（-KY 的境外母公司、境外子公司）單獨申請的案不在表上；"
    "-KY 用中文名申請、抬頭是英文名的對不到；金控旗下銀行多半對不到（分母本來就缺值，不影響子集）；"
    "② 分母只有一年（第 8 點），不是文獻的五年研發資本；"
    "③ 核准落後變了很多：全部台灣申請人的發明，申請日到公告日的中位數 2013 年 1,382 天、2014 年 1,144 天、2015 年 961 天、"
    "2016 年 777 天、2017 年 604 天、2018 年起 476～509 天（新型 107～163 天、設計 211～310 天）；"
    "窗口固定是公告年，探索段前幾年的分子對到較早申請的案，2018 年起的接近文獻的約 2 年（智慧局消化積案，推論）；"
    "④ 探索段只有 4 份名單（923 個交易日）；t 用日超額算，獨立的名單只有 4 份；"
    "⑤ 整數件數除以研發：窗口只有 1 件的公司在子集裡每次 33～69 家，名單可能集中在研發少的小公司，看第 11 點的 P_i 分布與 R_i 名次分位；"
    "⑥ 反面證據：HXZ 沒複製成功，國際資料呈 U 型，發表後的效果沒有可靠的數字（第 12 點）；"
    "⑦ 存活者偏差：公報是當期全部核准案；名稱對照含之後下市公司當時的全名（2013 年起的整包），"
    "整包讀不出名稱的 9 家（8 家 -KY）永遠沒有 IE；`quarterly_statements` 含之後下市、轉板的公司，缺口同 AQ2 第 13 點；"
    "⑧ 子公司關係用 Q4 持股：3/31 已公開，但一家公司年中才成為子公司的，整年都算它的；"
    "⑨ 重產的檔：`patent.xml` 會重產，抓到的不一定是公告當天的內容；"
    "⑩ 和文獻的差別：只有台灣核准、只用發明、分母一年、0 件不進子集、每年 3/31 排、整個母體排 IE 等權取 20 只做多"
    "（文獻是 6 月底、2×3、市值加權、多空）、沒有被引版。"
    "反面或衰退：Hou, Xue & Zhang 的專利版與被引版都列在無法複製；McLean & Pontiff (2016) 樣本外低 26%、發表後低 58%；"
    "Basse Mama (2018) 國際資料呈 U 型",
}
# The degenerate cases as the code judges them (第五十五輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BU1": "缺值的原因依序判、每檔只算第一個：y−3 沒有 Q4 列（`quarterly_statements` 的 `source`＝`mops_tifrs_zip`、"
    "`period_end`＝(y−3)-12-31、`fiscal_period`＝`Q4`、`announcement_date` ≤ T 的列沒有）、"
    "`not_applicable` 含 `rd_expense_ytd`（金融格式）、`not_applicable` 和產業碼不一致（產業碼是 "
    "`basi`／`fh`／`ins`／`bd` 而 `not_applicable` 沒列 `rd_expense_ytd`；含 `rd_expense_ytd` 的已先記成金融格式）、R 是 NULL、R＝0、R < 0、0 件（P_i＝0）；分母的原因排在前面，"
    "因為分母缺值時不論件數都沒有 IE；P_i 只數公告日在 y−1 年、`available_date` ≤ T（NULL 不用）、`kind` 第一個字母是 `B` 的列，"
    "`instrument_id` 有值的列算那一家，`instrument_id` 空、`parent_instrument_id` 有值的列算母公司，兩個都空的不算，"
    "同一家以證書號去重、對到不同家各算一件；缺值的不進子集，留在母體與基準；"
    '只在有值的檔裡大者先、同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，兩市一起排，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金、不以缺值的檔遞補；名單裡買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Hirshleifer, Hsu & Li (2013) 讀了期刊排版全文；Hirshleifer, Hsu & Li (2018) 讀了兩版工作論文全文、"
    "RFS 終版沒讀；Hou, Xue & Zhang 讀了 2017 年 NBER 工作論文全文、RFS 終版的數字沒核實；Chen & Zimmermann 讀了程式與 "
    "PredictorSummary、論文沒讀；McLean & Pontiff、Basse Mama 只讀摘要；台股的文獻只讀摘要（碩士論文四篇）",
    "BU1_survivor": "- 存活者偏差（BU1）：公報是當期全部核准案；名稱對照含之後下市公司當時的全名（2013 年起的整包），"
    "整包讀不出名稱的 9 家（8 家 -KY）永遠沒有 IE；`quarterly_statements` 含之後下市、轉板的公司，缺口同 AQ2 第 13 點；"
    "依年的下市、轉板股缺值檔次在 `BU1/summary.md` 的「依年的下市、轉板股」",
    "events": "每個事件日：母體檔數、子集檔數（母體裡 IE 有值的）、名單檔數、各缺值原因的檔數（y−3 沒有 Q4 列、"
    "`not_applicable` 含 `rd_expense_ytd`、`not_applicable` 和產業碼不一致、R 是 NULL、R＝0、R < 0、0 件）。只列出、不判定",
    "patents": "名單的 P_i 分布：1 件、2～4 件、≥ 5 件的檔數。只列出、不判定",
    "rd_rank": "名單裡 R_i 在子集裡的名次分位中位數：每檔是（子集中 R_i 比它小的檔數 + 1）÷ 子集檔數"
    "（最小的是 1／n、最大的是 1），取名單的中位數；只讀研發的排序，不讀報酬。只列出、不判定",
    "flags": "名單裡只靠子公司件數的檔數（本身的列 0 件）、窗口內有上市前件數的檔數（公告日早於第一根日 K）、"
    "名稱含 KY 的檔數。只列出、不判定",
    "turnover": "名單在母體「60 日平均成交金額」（`explore_research.turnover_60`）的名次分位中位數，算法同上；"
    "`turnover_60` 缺值的不算。只列出、不判定",
    "industries": "名單的產業分布：每個事件日，名單依官方產業的逐月成員表（T 日取 `snapshot_date` ≤ T 的最新一份，"
    "`mainstream_research.group_members`）分的檔數，列檔數最多的 3 個產業（同數依產業代碼）與「未知」（成員表沒有這一檔）的檔數；"
    "一檔有幾個產業碼時每個碼各算一次，產業檔數加總可以大於名單檔數；成員表涵蓋 2013-01～2024-09，之後的事件日用最後一份。"
    "只列出、不改排序",
    "overlaps": '和 AQ2（`round32_research` 第 1 版的 `HYPOTHESES["AQ2"]`）、AG2（`round24_research`）、AH1（`round25_research`）、'
    "AB1（`round20_research`）、AJ1（`round26_research`，T 當天的排序）各第 1 版前 20 名的重疊比例，各輪用各自工具現行版本在同一個 T 算："
    "|BU1 的名單 ∩ 對方的名單| ÷ BU1 當天的名單檔數；BU1 或對方當天沒有名單的事件日不計入平均，天數另列。只列出、不判定",
    "spearman": "子集 ∩ AQ2 的 `rd_at` 有值的公司裡，IE 和 `rd_at` 的 Spearman 排序相關（兩邊同值取平均名次）；"
    "不到 2 檔或一邊全部同值時不算。只列出、不判定",
    "unrestricted": "不限母體的三欄（照登記段「依事件日的檔數」的口徑另列）：有發明的公司（併子公司，P_i ≥ 1）、"
    "y−3 研發 > 0 的公司（分母的缺值原因都沒有）、IE 有值；數讀進來的全部標的，不只母體",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 IE 缺值的檔次，"
    "另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "subset": "對子母體的超額：子母體是 T 日在母體內、IE 有值的全部股票，同一帳戶規則（X7 的事件日帳戶）等權買進、"
    "持有到下一個事件日。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "專利公報不散布（DATA_SOURCES「專利公報」）：工具不讀申請人名稱；`picks.csv`、`trades.csv` 有公司代號，"
    "只留在本機的輸出目錄（研究 volume 或 `stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；"
    "公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json` 這類只含期別、年度、日期、假設代號與計數的檔，不寫哪些公司 IE 高",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "window_year", "rd_year",
               "patents", "own_patents", "prelisting", "rd", "ie", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "coverage", "delisted", "overlap", "spearman",
                 "invested", "questions", "seconds")  # fmt: skip
REASON_NAMES = {
    "no_q4": "y−3 沒有 Q4 列",
    "financial": "`not_applicable` 含研發",
    "mismatch": "`not_applicable` 和產業碼不一致",
    "rd_null": "R 是 NULL",
    "rd_zero": "R＝0",
    "rd_negative": "R < 0",
    "no_patents": "0 件",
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
            "event": [EVENT_QUARTER_MONTH, EVENT_RULE],
            "patents": {
                "table": PATENT_TABLE,
                "columns": list(PATENT_COLUMNS),
                "kind": INVENTION,
                "window": WINDOW_YEARS_BACK,
                "rule": PATENT_RULE,
                "both": BOTH_RULE,
            },
            "rd": {
                "table": [STATEMENT_TABLE, STATEMENT_SOURCE, RD, FISCAL, Q4],
                "back": RD_YEARS_BACK,
                "columns": list(NEEDED_COLUMNS),
                "industry": [INDUSTRY_KEY, list(FINANCIAL_CODES)],
                "not_applicable": NOT_APPLICABLE_KEY,
                "rule": Q4_RULE,
                # the not_applicable test and the reading (round32_research)
                "aq2": [r32.VERSION, r32.definitions_sha256()],
            },
            "ie": {
                "formula": FORMULA,
                "rd_min": RD_MIN,
                "missing": [list(MISSING_ORDER), list(RD_REASONS), MISSING_RULE],
                "no_filter": NO_FILTER_RULE,
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                # X7's simulate_events, the population, the loading,
                # turnover_60 and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
                # quarter_events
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
                "bands": [list(band) for band in PATENT_BANDS],
                "ky": [KY_MARK, KY_RULE],
                "rank": [RANK_RULE, LOW_SHARE, [r29.VERSION, r29.definitions_sha256()]],
                "overlaps": {
                    "lists": list(OVERLAPS),
                    AQ2: [r32.HYPOTHESES[AQ2], r32.VERSION, r32.definitions_sha256()],
                    AG2: [r24.HYPOTHESES[AG2], r24.VERSION, r24.definitions_sha256()],
                    AH1: [r25.HYPOTHESES[AH1], r25.VERSION, r25.definitions_sha256()],
                    AB1: [r20.HYPOTHESES[AB1], r20.VERSION, r20.definitions_sha256()],
                    AJ1: [
                        r26.HYPOTHESES[AJ1],
                        r26.FOREIGN_TABLE,
                        r26.VERSION,
                        r26.definitions_sha256(),
                        r47.VERSION,
                        r47.definitions_sha256(),
                    ],  # fmt: skip
                    "share": [r10.VERSION, r10.definitions_sha256()],
                    # AB1's statements (round15_research.load_statements)
                    "p2": [r15.VERSION, r15.definitions_sha256()],
                    # delisted_by_year, _gone
                    "af2": [r23.VERSION, r23.definitions_sha256()],
                },
                # industries_of
                "bm1": [r50.VERSION, r50.definitions_sha256()],
                "mainstream": [
                    ms.VERSION,
                    ms.definitions_sha256(),
                    ms.MEMBERS_SHA256,
                    ms.REMAP_2023,
                    ms.REMAP_BEFORE,
                ],
                "registered": [
                    REGISTERED_DAYS,
                    {k: list(v) for k, v in REGISTERED_EVENTS.items()},
                    {str(k): list(v) for k, v in REGISTERED_COUNTS.items()},
                    REGISTERED_SHARE,
                    FEW_NAMES,
                    PERIODS_PER_YEAR,
                    list(KNOWN_KINDS),
                ],
                "days": DAYS_RULE,
                "checks": CHECK_RULE,
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": REASON_NAMES,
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
    """Hash of every fixed number the verdicts depend on (the event day, the
    patent table, its columns, the kind, the window, a row's company and the
    dedup, the both-columns check, the Q4 row, the formula, the missing
    reasons in their order, the order, N, 1/20, the sale, the benchmark, the
    sub-population, the account and the tools imported with their hashes,
    the start and the bar exclusions, the listed parts, the overlap's lists
    and the registration's numbers, the member table, the segments, the
    costs, the limits, the thresholds and the adjustment).  A changed tool
    needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Grant:
    """One ``patent_grants`` row as BU1 reads it (no applicant name)."""

    announced: date
    available: date | None
    kind: str | None
    certificate: str
    own: bool  # counted for its instrument_id (else for the parent)


@dataclass(frozen=True, slots=True)
class Q4Row:
    """One Q4 ``quarterly_statements`` row (thousand NTD, None when NULL)."""

    announced: date
    period_end: date
    rd: float | None
    industry: str | None
    not_applicable: tuple[str, ...] = ()


has_table = r23.has_table
columns_of = r50.columns_of


def load_grants(db: Path, end: date) -> dict[int, dict[int, list[Grant]]]:
    """第 2 點, 實作釋義「一列的歸屬」: the rows announced to ``end`` (none
    after it read) with a company, by the company (``instrument_id``, else
    ``parent_instrument_id``) and the announce year."""

    out: dict[int, dict[int, list[Grant]]] = defaultdict(lambda: defaultdict(list))
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select {ANNOUNCED}, {AVAILABLE}, {KIND}, {CERTIFICATE}, {OWN}, {PARENT} "
            f"from {PATENT_TABLE} where {ANNOUNCED} <= ? "
            f"and ({OWN} is not null or {PARENT} is not null)",
            (end.isoformat(),),
        )
        for announced, available, kind, certificate, own, parent in rows:
            company = own if own is not None else parent
            day = date.fromisoformat(announced)
            out[company][day.year].append(
                Grant(
                    day,
                    None if available is None else date.fromisoformat(available),
                    kind,
                    certificate,
                    own is not None,
                )
            )
    finally:
        con.close()
    return {company: dict(years) for company, years in out.items()}


def load_q4(db: Path, end: date) -> dict[int, dict[date, Q4Row]]:
    """第 3 點, 實作釋義「Q4 列的取法」: every Q4 row of ``STATEMENT_SOURCE``
    announced to ``end`` (none after it read), every instrument (the
    unrestricted counts), by ``period_end``.  ``round32_research.
    load_quarter_statements`` does not read ``fiscal_period``: this is its
    reading with it (``round32_research._names``, ``_float``, ``_data``)."""

    out: dict[int, dict[date, Q4Row]] = defaultdict(dict)
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, announcement_date, period_end, {RD}, sl_json(data_json) "
            f"from {STATEMENT_TABLE} where source = ? and {FISCAL} = ? "
            "and announcement_date is not null and announcement_date <= ?",
            (STATEMENT_SOURCE, Q4, end.isoformat()),
        )
        for iid, announced, period_end, rd, text in rows:
            data = r32._data(text)
            ended = date.fromisoformat(period_end)
            out[iid][ended] = Q4Row(
                date.fromisoformat(announced),
                ended,
                r32._float(rd),
                data.get(INDUSTRY_KEY),
                r32._names(data.get(NOT_APPLICABLE_KEY)),
            )
    finally:
        con.close()
    return dict(out)


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the
    turnovers), the patent rows, the Q4 rows, the statements of AQ2, AG2,
    AH1 (``round32_research``'s context, with AB1's), AJ1's foreign
    holdings, the member snapshots and the statuses.  One panel."""

    base: ex.Context
    grants: dict[int, dict[int, list[Grant]]] = field(default_factory=dict)
    q4: dict[int, dict[date, Q4Row]] = field(default_factory=dict)
    aq2: Any = None  # round32_research.Context
    foreign: dict[int, Any] = field(default_factory=dict)
    groups: ms.Context | None = None
    statuses: dict[int, str] = field(default_factory=dict)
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


reduction_adjusted = r42.reduction_adjusted


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``), the patent rows, the Q4 rows, the
    overlap's statements and foreign holdings, the member snapshots and the
    statuses to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel = base.market.panel
    seconds = {"panel": time.monotonic() - started}
    t0 = time.monotonic()
    grants = load_grants(db, end)
    seconds["patents"] = time.monotonic() - t0
    t0 = time.monotonic()
    q4 = load_q4(db, end)
    seconds["q4"] = time.monotonic() - t0
    t0 = time.monotonic()
    statements = r32.load_quarter_statements(db, panel.series, end)
    ab1_statements = r15.load_statements(db, panel.series, end)
    statuses = r15.load_statuses(db)
    aq2 = r32.Context(base, {}, statements, ab1_statements, statuses)
    seconds["overlap_statements"] = time.monotonic() - t0
    t0 = time.monotonic()
    foreign, _skipped = r26.load_foreign(db, panel, end)
    seconds["foreign"] = time.monotonic() - t0
    t0 = time.monotonic()
    groups = ms.build_context(base.market, ms.read_members(members, end))
    seconds["members"] = time.monotonic() - t0
    return Context(
        base,
        grants,
        q4,
        aq2,
        foreign,
        groups,
        statuses,
        tables={
            name: has_table(db, name) for name in (PATENT_TABLE, r26.FOREIGN_TABLE)
        },
        load_seconds=seconds,
    )


# --- BU1: P_i, R_i, IE ------------------------------------------------------------


def annual_events(sessions: list[date]) -> list[tuple[int, date]]:
    """第 1 點, 實作釋義「只用 3/31 的事件日」: ``quarter_events``' 3/31
    deadline (the year before's Q4) only."""

    return [
        (at, quarter)
        for at, quarter in r14.quarter_events(sessions)
        if quarter.month == EVENT_QUARTER_MONTH
    ]


def window_year(quarter: date) -> int:
    """y − 1 for the event day's quarter ((y − 1)-12-31)."""

    return quarter.year + 1 - WINDOW_YEARS_BACK


def rd_end(quarter: date) -> date:
    """(y − 3)-12-31 for the event day's quarter ((y − 1)-12-31)."""

    return date(quarter.year + 1 - RD_YEARS_BACK, 12, 31)


@dataclass(frozen=True)
class Patents:
    count: int = 0
    own: int = 0  # of them on the company's own rows
    prelisting: int = 0  # of them announced before ``first_bar``


def patents(ctx: Any, company: int, day: date, quarter: date,
            first_bar: date | None = None) -> Patents:  # fmt: skip
    """第 2 點 (PATENT_RULE) on T (``day``): the company's distinct
    certificates of the window's inventions available on T."""

    rows = ctx.grants.get(company, {}).get(window_year(quarter), ())
    every: dict[str, date] = {}
    own: set[str] = set()
    for row in rows:
        if row.available is None or row.available > day:
            continue
        if not (row.kind or "").startswith(INVENTION):
            continue
        before = every.get(row.certificate)
        every[row.certificate] = (
            row.announced if before is None else min(before, row.announced)
        )
        if row.own:
            own.add(row.certificate)
    early = (
        0
        if first_bar is None
        else sum(1 for announced in every.values() if announced < first_bar)
    )
    return Patents(len(every), len(own), early)


_says_not_applicable = r32._says_not_applicable
_financial_code = r32._financial_code


def rd_reason(row: Q4Row | None, day: date) -> str | None:
    """The denominator's reasons (RD_REASONS) of the Q4_RULE row, or None."""

    if row is None or row.announced > day:
        return "no_q4"
    if _says_not_applicable(row):
        return "financial"
    if _says_not_applicable(row) != _financial_code(row):
        return "mismatch"
    if row.rd is None:
        return "rd_null"
    if row.rd == RD_MIN:
        return "rd_zero"
    if row.rd < RD_MIN:
        return "rd_negative"
    return None


@dataclass(frozen=True)
class Efficiency:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    patents: Patents = field(default_factory=Patents)
    rd: float | None = None


def ie(ctx: Any, instrument_id: int, day: date, quarter: date,
       first_bar: date | None = None) -> Efficiency:  # fmt: skip
    """第 2～4 點 on T (``day``) for the event day's ``quarter``; the reasons
    in ``MISSING_ORDER``, only the first counted."""

    row = ctx.q4.get(instrument_id, {}).get(rd_end(quarter))
    reason = rd_reason(row, day)
    rd = None if row is None or reason == "no_q4" else row.rd
    found = patents(ctx, instrument_id, day, quarter, first_bar)
    if reason is not None:
        return Efficiency(None, reason, found, rd)
    if found.count < 1:
        return Efficiency(None, "no_patents", found, rd)
    return Efficiency(found.count / rd, None, found, rd)


def unrestricted(ctx: Any, day: date, quarter: date) -> dict[str, int]:
    """LISTED_RULES["unrestricted"]: every company of the rows read."""

    inventions = {
        company
        for company in ctx.grants
        if patents(ctx, company, day, quarter).count >= 1
    }
    end = rd_end(quarter)
    positive = {
        iid for iid, rows in ctx.q4.items() if rd_reason(rows.get(end), day) is None
    }
    return {
        "inventions": len(inventions),
        "rd_positive": len(positive),
        "ie_valued": len(inventions & positive),
    }


# --- the listed parts ---------------------------------------------------------------


def average_ranks(values: list[float]) -> list[float]:
    """1-based ranks, ties their mean rank."""

    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for m in range(i, j + 1):
            ranks[order[m]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """SPEARMAN_RULE."""

    if len(xs) < 2:
        return None
    rx, ry = average_ranks(xs), average_ranks(ys)
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx == 0 or vy == 0:
        return None
    return cov / math.sqrt(vx * vy)


rank_shares = r29.turnover_shares
turnover_summary = r29.turnover_summary
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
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


def band_counts(counts: list[int]) -> list[int]:
    """The list's P_i in PATENT_BANDS."""

    return [
        sum(1 for n in counts if n >= low and (high is None or n <= high))
        for low, high in PATENT_BANDS
    ]


def is_ky(ctx: Any, instrument_id: int) -> bool:
    """KY_RULE."""

    name = ctx.panel.symbols.get(instrument_id, ("", "", ""))[2] or ""
    return KY_MARK in name.upper()


def aq2_order(ctx: Any, day: date, members, quarter: date):
    """AQ2's list on ``day`` (``round32_research`` 第 1 版的
    ``HYPOTHESES["AQ2"]``: ``rd_at`` high first among the valued, ties by the
    hash, 20, as ``round32_research.plan_events``) and every member's
    ``rd_at`` valued."""

    def run():
        spec = r32.HYPOTHESES[AQ2]
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        values = {}
        for item, _k in members:
            got = r32.rd_at(ctx.aq2, item, day, quarter)
            if got.value is not None:
                values[item.instrument_id] = got.value
        start = ex.start_index(ctx.panel.sessions, spec["start"])
        if start is None or day < ctx.panel.sessions[start]:
            return set(), values
        rows = sorted(
            (r5.order_key({feature: v}, keys, pr.tie_break(day, iid)), iid)
            for iid, v in values.items()
        )
        return {iid for _key, iid in rows[: spec["top"]]}, values

    return _timed(ctx, "aq2_order", run)


def other_names(ctx: Any, name: str, day: date, members, quarter: date) -> set[int]:
    """AG2's, AH1's, AB1's (``round32_research.other_names``) or AJ1's
    (``round47_research.aj1_names``) list on ``day``."""

    if name == AJ1:
        return r47.aj1_names(ctx, day, members)
    return _timed(
        ctx,
        f"{name.lower()}_order",
        lambda: r32.other_names(ctx.aq2, name, day, members, quarter),
    )


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    apart: Counter = field(default_factory=Counter)
    spearman: dict[str, list[float]] = field(default_factory=dict)
    rd_rank: dict[str, list[float]] = field(default_factory=dict)
    turnover: dict[str, list[float]] = field(default_factory=dict)
    signal_days: int = 0
    event_days: int = 0


def _first_bar(ctx: Any, instrument_id: int) -> date | None:
    item = ctx.panel.series.get(instrument_id)
    return item.dates[0] if item is not None and item.dates else None


def plan_bu1(ctx: Any, first: int, last: int, keep_rows=True) -> Plan:
    """BU1 第 1～6 點 on the 3/31 event days of the segment: IE in T's
    population large first among the valued, 20, held to the next 3/31
    event day (X7); the population and the sub-population on the same days;
    第 11 點's listed parts."""

    spec = HYPOTHESES["BU1"]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={name: {} for name in OVERLAPS})
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    every = annual_events(sessions)
    following = {at: nxt for (at, _q), (nxt, _n) in zip(every, every[1:])}
    for at, quarter in every:
        if not first - 1 <= at <= last - 1:
            continue
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, _k in members:
            iid = item.instrument_id
            got = ie(ctx, iid, day, quarter, _first_bar(ctx, iid))
            reasons[got.reason] += 1
            rows.append((item, got, pr.tie_break(day, iid)))
        ctx.seconds[feature] += time.perf_counter() - t0
        valued = [row for row in rows if row[1].value is not None]
        valued.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = valued[:top]
        names = [item.instrument_id for item, _g, _t in chosen]
        missing = {item.instrument_id for item, got, _t in rows if got.value is None}
        gone, gone_missing = _gone(ctx, members, missing)
        out.event_days += 1
        out.signal_days += bool(valued)

        def listed():
            rd_shares = rank_shares(
                {item.instrument_id: got.rd for item, got, _t in valued}
            )
            mine_rd = [rd_shares[i] for i in names]
            found = {}
            for item, k in members:
                value = ex.turnover_60(ctx.base, item, k)
                if value is not None:
                    found[item.instrument_id] = value
            shares = rank_shares(found)
            mine_turnover = [shares[i] for i in names if i in shares]
            return mine_rd, mine_turnover

        mine_rd, mine_turnover = _timed(ctx, "listed", listed)
        year_key = str(day.year)
        out.rd_rank.setdefault(year_key, []).extend(mine_rd)
        out.turnover.setdefault(year_key, []).extend(mine_turnover)
        aq2_names, rd_at = aq2_order(ctx, day, members, quarter)
        others = {AQ2: aq2_names}
        for name in OVERLAPS[1:]:
            others[name] = other_names(ctx, name, day, members, quarter)
        shares = {name: overlap_share(names, others[name]) for name in OVERLAPS}
        for name, share in shares.items():
            if share is None:
                out.apart[name] += 1
            else:
                out.overlap[name].setdefault(year_key, []).append(share)
        pairs = [
            (got.value, rd_at[item.instrument_id])
            for item, got, _t in valued
            if item.instrument_id in rd_at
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
            "window_year": window_year(quarter),
            "rd_year": rd_end(quarter).year,
            "members": len(members),
            **{key: reasons[key] for key in MISSING_ORDER},
            "valued": len(valued),
            "names": len(names),
            "patent_bands": band_counts([got.patents.count for _i, got, _t in chosen]),
            "rd_rank_median": statistics.median(mine_rd) if mine_rd else None,
            "subsidiary_only": sum(1 for _i, got, _t in chosen if got.patents.own == 0),
            "prelisting": sum(1 for _i, got, _t in chosen if got.patents.prelisting),
            "ky": sum(1 for item, _g, _t in chosen if is_ky(ctx, item.instrument_id)),
            "turnover_median": statistics.median(mine_turnover)
            if mine_turnover
            else None,
            "fillable": _fillable(ctx, names, at + 1),
            "delisted": gone,
            "delisted_missing": gone_missing,
            "industries": industries_of(ctx, day, names),
            "overlap": shares,
            "spearman": rho,
            "spearman_n": len(pairs),
            "unrestricted": _timed(
                ctx, "unrestricted", lambda: unrestricted(ctx, day, quarter)
            ),
        }
        year = _year(out.coverage, day, len(members))
        for key in ("valued", "delisted", "delisted_missing"):
            _add(year, key, event[key])
        out.events.append(event)
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _k in members]
        out.subset[at + 1] = sorted(item.instrument_id for item, _g, _t in valued)
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        if not keep_rows:
            continue
        for place, (item, got, tie) in enumerate(chosen, 1):
            values = {
                "window_year": window_year(quarter),
                "rd_year": rd_end(quarter).year,
                "patents": got.patents.count,
                "own_patents": got.patents.own,
                "prelisting": got.patents.prelisting,
                "rd": got.rd,
                "ie": got.value,
            }
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    return out


def invested_estimate(events: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only): bought at T+1 ÷ 20,
    the mean over the event days with a list."""

    top = HYPOTHESES["BU1"]["top"]
    values = [e["fillable"] / top for e in events if e["names"]]
    return statistics.fmean(values) if values else None


def _summary(by_year: dict[str, list[float]]) -> dict[str, Any]:
    every = [v for values in by_year.values() for v in values]
    return {
        "days": len(every),
        "mean": statistics.fmean(every) if every else None,
        "years": {
            year: {"days": len(values), "mean": statistics.fmean(values)}
            for year, values in sorted(by_year.items())
        },
    }


# --- the registration's numbers (範圍第 5 項) ----------------------------------------


def taiex_days(ctx: Any) -> list[date]:
    """``DAYS_RULE``: TAIEX's trading dates in the research DB."""

    return sorted(ctx.panel.index_close)


def segment_days(sessions: list[date], segment: str) -> int:
    """第 10 點's 交易日: the exploration from the first T, the validation
    from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in sessions)


def gazette_checks(db: Path, end: date) -> dict[str, Any]:
    """CHECK_RULE's patent_grants part (counts only)."""

    con = lib.connect_read_only(db)
    try:
        years = {
            year: {"issues": issues, "inventions": inventions}
            for year, issues, inventions in con.execute(
                f"select cast(strftime('%Y', {ANNOUNCED}) as integer), "
                f"count(distinct {ANNOUNCED}), count(distinct case when "
                f"substr({KIND}, 1, 1) = ? then {CERTIFICATE} end) "
                f"from {PATENT_TABLE} where {ANNOUNCED} <= ? group by 1 order by 1",
                (INVENTION, end.isoformat()),
            )
        }
        kinds = dict(
            con.execute(
                f"select coalesce({KIND}, ''), count(*) from {PATENT_TABLE} "
                f"where {ANNOUNCED} <= ? group by 1 order by 1",
                (end.isoformat(),),
            ).fetchall()
        )
        unavailable = dict(
            con.execute(
                f"select cast(strftime('%Y', {ANNOUNCED}) as integer), count(*) "
                f"from {PATENT_TABLE} where {ANNOUNCED} <= ? and {AVAILABLE} is null "
                "group by 1 order by 1",
                (end.isoformat(),),
            ).fetchall()
        )
    finally:
        con.close()
    return {"years": years, "kinds": kinds, "unavailable": unavailable}


def both_count(db: Path) -> int:
    """BOTH_RULE: the rows of the whole table with both columns valued."""

    con = lib.connect_read_only(db)
    try:
        return con.execute(
            f"select count(*) from {PATENT_TABLE} "
            f"where {OWN} is not null and {PARENT} is not null"
        ).fetchone()[0]
    finally:
        con.close()


def rd_distribution(q4: dict[int, dict[date, Q4Row]]) -> dict[int, dict[str, int]]:
    """CHECK_RULE's Q4 part: by period_end year, the rows' R."""

    out: dict[int, Counter] = defaultdict(Counter)
    for rows in q4.values():
        for ended, row in rows.items():
            if ended.month != 12:
                continue
            part = out[ended.year]
            part["rows"] += 1
            if _says_not_applicable(row):
                part["not_applicable"] += 1
            elif row.rd is None:
                part["null"] += 1
            elif row.rd > RD_MIN:
                part["positive"] += 1
            elif row.rd == RD_MIN:
                part["zero"] += 1
            else:
                part["negative"] += 1
    keys = ("rows", "positive", "zero", "null", "not_applicable", "negative")
    return {year: {k: out[year][k] for k in keys} for year in sorted(out)}


def off_share(n: int, registered: int) -> bool:
    """Off the registered count by more than REGISTERED_SHARE of it."""

    return abs(n - registered) > registered * REGISTERED_SHARE


def questions(
    result: dict[str, Any],
    segment: str,
    sessions: list[date],
    checks: dict[str, Any],
    rd_years: dict[int, dict[str, int]],
    panel_sessions: list[date] | None = None,
) -> dict[str, Any]:
    """範圍第 5 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    mine_days = segment_days(sessions, segment)
    days = [mine_days, REGISTERED_DAYS[segment], mine_days != REGISTERED_DAYS[segment],
            None if panel_sessions is None else segment_days(panel_sessions, segment)]  # fmt: skip
    found = [e["signal_date"] for e in result.get("events") or []]
    expected = [d.isoformat() for d in REGISTERED_EVENTS[segment]]
    events = [found, expected, found != expected]
    rows, ranges, few, unrestricted_ = [], [], [], []
    windows, rd_back = set(), set()
    for e in result.get("events") or []:
        day = date.fromisoformat(e["signal_date"])
        windows.add(e["window_year"])
        rd_back.add(e["rd_year"])
        registered = REGISTERED_COUNTS.get(day)
        mine = e["unrestricted"]
        row = {
            "signal_date": e["signal_date"],
            "valued": e["valued"],
            "members": e["members"],
            **mine,
            "registered": None if registered is None else list(registered),
        }
        rows.append(row)
        if e["valued"] < FEW_NAMES:
            few.append([e["signal_date"], e["valued"]])
        if registered is None:
            continue
        if off_share(e["valued"], registered[3]):
            ranges.append([e["signal_date"], e["valued"], registered[3]])
        theirs = dict(zip(("inventions", "rd_positive", "ie_valued"), registered[:3]))
        differ = {k: [mine[k], v] for k, v in theirs.items() if mine[k] != v}
        if differ:
            unrestricted_.append([e["signal_date"], differ])
    years = checks.get("years") or {}
    periods = {
        year: (years.get(year) or {}).get("issues", 0) for year in sorted(windows)
    }
    odd_periods = {y: n for y, n in periods.items() if n != PERIODS_PER_YEAR}
    odd_kinds = {k: n for k, n in (checks.get("kinds") or {}).items()
                 if k not in KNOWN_KINDS}  # fmt: skip
    unavailable = {
        y: n for y, n in (checks.get("unavailable") or {}).items() if y in windows and n
    }
    negative = {
        y: part["negative"]
        for y, part in rd_years.items()
        if y in rd_back and part["negative"]
    }
    out = {
        "days": days,
        "events": events,
        "rows": rows,
        "ranges": ranges,
        "few": few,
        "unrestricted": unrestricted_,
        "periods": periods,
        "odd_periods": odd_periods,
        "odd_kinds": odd_kinds,
        "unavailable": unavailable,
        "negative": negative,
    }
    out["ask"] = bool(
        days[2] or events[2] or ranges or few or unrestricted_ or odd_periods
        or odd_kinds or unavailable or negative
    )  # fmt: skip
    return out


# --- one hypothesis on one segment ------------------------------------------------


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None: the
    session after the first 3/31 event day in the segment (SEGMENT_RULE)."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    if first_day is None:
        base = ex.start_index(sessions, spec["start"])
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    found = [at for at, _q in annual_events(sessions) if at >= base]
    if not found:
        return None
    first = found[0] + 1
    return (first, last) if first <= last else None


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
    (``explore_research.simulate_events``), BU1 ``top`` 20, the population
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
        "overlap": {
            name: {
                **overlap_summary(planned.overlap[name]),
                "apart": planned.apart[name],
            }
            for name in OVERLAPS
        },
        "spearman": _summary(planned.spearman),
        "rd_rank": turnover_summary(planned.rd_rank),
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
    """BU1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bu1(ctx, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result.update(_listed(planned))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["invested"] = invested_estimate(planned.events)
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
_industry_cell = r50._industry_cell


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


def _num(value: float | None, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def event_lines(events: list[dict[str, Any]], labels: dict[str, str]) -> list[str]:
    """第 11 點 each event day (no return)."""

    head = ["事件日", "窗口年", "分母年", "母體", *(REASON_NAMES[k] for k in MISSING_ORDER),
            "子集", "名單", "1 件", "2～4 件", "≥ 5 件", "R 名次分位中位數",
            "只靠子公司", "上市前件數", "KY", "成交金額名次分位中位數", "T+1 買得到",
            "產業（前 3）", "未知", *(f"和 {n} 的重疊" for n in OVERLAPS),
            "Spearman（檔數）"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | --- | "
        + " | ".join("---:" for _ in head[3 : -(len(OVERLAPS) + 3)])
        + " | --- | ---: | "
        + " | ".join("---:" for _ in OVERLAPS)
        + " | ---: |",
    ]
    for e in events:
        cells = [
            e["signal_date"],
            str(e["window_year"]),
            str(e["rd_year"]),
            f"{e['members']:,}",
            *(f"{e[k]:,}" for k in MISSING_ORDER),
            f"{e['valued']:,}",
            f"{e['names']:,}",
            *(f"{n:,}" for n in e["patent_bands"]),
            _num(e["rd_rank_median"]),
            f"{e['subsidiary_only']:,}",
            f"{e['prelisting']:,}",
            f"{e['ky']:,}",
            _num(e["turnover_median"]),
            f"{e['fillable']:,}",
            _industry_cell(e["industries"], labels),
            f"{e['industries']['unknown']:,}",
            *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
            f"{_num(e['spearman'])}（{e['spearman_n']:,}）",
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def delisted_lines(rows: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 事件日 | 母體檔次 | IE 缺值的檔次 | 母體裡的下市、轉板股檔次 "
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


def overlap_lines(result: dict[str, Any]) -> list[str]:
    overlap = result.get("overlap") or {}
    rho = result.get("spearman") or {}
    lines = [
        "## 重疊與排序相關（第 11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["overlaps"] + "。",
        "",
        OVERLAP_NOTE["spearman"] + "。",
        "",
        "| 對方 | 計入的事件日 | 平均重疊 | 不計入的事件日 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name in OVERLAPS:
        part = overlap.get(name) or {}
        lines.append(
            f"| {name} | {part.get('days', 0):,} | {_pct(part.get('mean'), 1)} "
            f"| {part.get('apart', 0):,} |"
        )
    lines += [
        "",
        f"IE 和 `rd_at` 的 Spearman：平均 {_num(rho.get('mean'))}（{rho.get('days', 0):,} 個事件日）。",
        "",
    ]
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
        OVERLAP_NOTE["BU1_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一年的 3/31 事件日",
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
    """第 11 點 (only listed): the events, the overlaps, the years."""

    rd_rank = result.get("rd_rank") or {}
    turnover = result.get("turnover") or {}
    lines = [
        "## 每個事件日（第 11 點，只列出、不判定）",
        "",
        "；".join(OVERLAP_NOTE[k] for k in ("events", "patents", "rd_rank", "flags",
                                            "turnover", "industries", "unrestricted"))
        + "。",
        "",
        f"全段名單的 R_i 名次分位中位數 {_num(rd_rank.get('median'))}（{rd_rank.get('names', 0):,} 檔次）；"
        f"成交金額名次分位中位數 {_num(turnover.get('median'))}（{turnover.get('names', 0):,} 檔次）。",
        "",
        *event_lines(result.get("events") or [], labels),
        "",
        *unrestricted_lines(result.get("events") or []),
        "",
        *overlap_lines(result),
    ]  # fmt: skip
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


def unrestricted_lines(events: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 事件日 | 有發明的公司（併子公司） | y−3 研發 > 0 的公司 | IE 有值 | 其中在母體（子集） | 母體 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for e in events:
        u = e["unrestricted"]
        lines.append(
            f"| {e['signal_date']} | {u['inventions']:,} | {u['rd_positive']:,} "
            f"| {u['ie_valued']:,} | {e['valued']:,} | {e['members']:,} |"
        )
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
        OVERLAP_NOTE["BU1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第五十五輪：BU1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：BU1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是 "
        "`round14_research.quarter_events` 的 3/31 那一個；日數是有淨值的交易日",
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
        sub = row.get("subset_excess") or {}
        if sub:
            listed.append(
                f"- {name} 對子母體的超額：日均 {_pct(sub.get('mean'), 3)}、t {_t(sub.get('t'))}"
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
                f"- {name} 的 IE 和 `rd_at` 的 Spearman：平均 {_num(rho['mean'])}"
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
    "- 只數檔數、日期與計數；IE 是訊號的輸入，照算；不跑模擬、不算持有期間的報酬，對子母體的超額不列",
    f"- BU1：{DEGENERATE['BU1']}",
    "- " + OVERLAP_NOTE["events"],
    "- " + OVERLAP_NOTE["patents"],
    "- " + OVERLAP_NOTE["rd_rank"],
    "- " + OVERLAP_NOTE["flags"],
    "- " + OVERLAP_NOTE["turnover"],
    "- " + OVERLAP_NOTE["industries"],
    "- " + OVERLAP_NOTE["overlaps"],
    "- " + OVERLAP_NOTE["spearman"],
    "- " + OVERLAP_NOTE["unrestricted"],
    "- 依年的下市、轉板股：" + OVERLAP_NOTE["delisted"],
    "- 平均投入比例是不讀價格的估計：每個有名單的事件日，名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均，"
    "不計順延；期末未賣的比例由探索段、驗證段的報告列模擬的實數",
    "- 資料的檢查：`patent_grants`（公告日 ≤ 段末）每個公告年的期數（不同的 `announce_date` 數）與發明件數（`kind` 第一個字母是 `B` "
    "的不同證書號）、`kind` 的各個值與列數、窗口年 `available_date` 是 NULL 的列數；全表 `instrument_id` 與 `parent_instrument_id` "
    "都有值的列數；讀進來的 Q4 列依期末年的 R 分布（> 0、＝0、NULL、`not_applicable`、< 0 的家數）",
    "- 和登記段第 10 點的段落表對照：段內交易日數研究 DB 的 TAIEX `trading_date`（同登記段），探索段從第一個訊號日 2016-03-31、"
    "驗證段從 2020-01-02 數到段末；日線的交易日（`Panel.sessions`）並列、不比；本工具有淨值的交易日從第一個事件日的下一個交易日起，"
    "和登記段從第一個訊號日（驗證段從段首）算的日數差是口徑差",
    "- 和登記段「依事件日的檔數」對照：工具的子集（共同口徑母體 ∩ IE 有值）對登記段的「其中在近似母體」，工具的母體對登記段的「近似母體」"
    "（登記段只看 T 日沒停牌、往前 20 根均量與 `stock`／`ipo`，是近似）；不限母體的三欄對登記段同名的三欄，"
    "口徑差：工具只讀 `source`＝`mops_tifrs_zip`、`fiscal_period`＝`Q4`、`announcement_date` ≤ T 的列，"
    "`not_applicable` 和產業碼不一致的列不算研發 > 0",
    "- 探索段前先提問的情況（#1576 範圍第 5 項），出現任一種先在工具單提問、不跑探索段：段內交易日數或事件日和第 10 點的表不同；"
    "任一個事件日的子集檔數和登記段「其中在近似母體」差超過 10%，或不足 20 檔；不限母體的三欄和登記段不同；"
    "窗口年任一年期數不是 36、`kind` 有 `B`／`U`／`S`／`B1`／`U1`／`S1` 以外的值，或窗口內有 `available_date` 是 NULL 的列；"
    "分母年的 Q4 列有 R < 0",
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
        q = part["hypotheses"]["BU1"].get("questions") or {}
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
            f"| 事件日 | {'、'.join(events[0]) or '—'} | {'、'.join(events[1])} | {_cell(events[2])} |",
            "",
            "| 事件日 | 子集 | 登記段「其中在近似母體」 | 母體 | 登記段「近似母體」 "
            "| 有發明的公司（併子公司） | 登記段 | y−3 研發 > 0 | 登記段 | IE 有值 | 登記段 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in q["rows"]:
            reg = row["registered"] or [None] * 5
            lines.append(
                f"| {row['signal_date']} | {_cell(row['valued'])} | {_cell(reg[3])} "
                f"| {_cell(row['members'])} | {_cell(reg[4])} | {_cell(row['inventions'])} "
                f"| {_cell(reg[0])} | {_cell(row['rd_positive'])} | {_cell(reg[1])} "
                f"| {_cell(row['ie_valued'])} | {_cell(reg[2])} |"
            )
        lines += [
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
            "不限母體的三欄和登記段不同的事件日："
            + (
                "、".join(
                    f"{d}（"
                    + "，".join(f"{k} {v[0]:,}／登記 {v[1]:,}" for k, v in diff.items())
                    + "）"
                    for d, diff in q["unrestricted"]
                )
                or "沒有"
            )
            + "。",
            "",
            "窗口年的期數："
            + "、".join(f"{y} 年 {n}" for y, n in q["periods"].items())
            + f"；不是 {PERIODS_PER_YEAR} 期的年："
            + ("、".join(str(y) for y in q["odd_periods"]) or "沒有")
            + "；`kind` 的意外值："
            + (
                "、".join(f"`{k}` {n:,} 列" for k, n in q["odd_kinds"].items())
                or "沒有"
            )
            + "；窗口內 `available_date` 是 NULL 的列："
            + (
                "、".join(f"{y} 年 {n:,}" for y, n in q["unavailable"].items())
                or "沒有"
            )
            + "；分母年 R < 0 的家數："
            + ("、".join(f"{y} 年 {n:,}" for y, n in q["negative"].items()) or "沒有")
            + "。",
            "",
        ]
    return lines


def check_lines(part: dict[str, Any]) -> list[str]:
    checks = part["checks"]
    lines = [
        "| 公告年 | 期數 | 發明件數 | `available_date` NULL 的列 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, row in checks["years"].items():
        lines.append(
            f"| {year} | {row['issues']:,} | {row['inventions']:,} "
            f"| {checks['unavailable'].get(year, 0):,} |"
        )
    lines += [
        "",
        "`kind` 的值與列數："
        + "、".join(f"`{k or '（空）'}` {n:,}" for k, n in checks["kinds"].items())
        + "。",
        "",
        "| Q4 期末年 | 列 | R > 0 | R＝0 | NULL | `not_applicable` | R < 0 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in part["rd_years"].items():
        lines.append(
            f"| {year} | {row['rows']:,} | {row['positive']:,} | {row['zero']:,} "
            f"| {row['null']:,} | {row['not_applicable']:,} | {row['negative']:,} |"
        )
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BU1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB",
        f"- `patent_grants` 全表 `instrument_id` 與 `parent_instrument_id` 都有值的列：{body['both_columns']:,}",
        f"- {OVERLAP_NOTE['private']}",
        *COVERAGE_NOTES,
        "",
        *question_lines(body["segments"]),
    ]
    for segment, part in body["segments"].items():
        row = part["hypotheses"]["BU1"]
        window = row["window"] or {}
        parts = part.get("load_seconds_parts") or {}
        seconds = row.get("seconds") or {}
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀到 {part['read_until']}；第一個事件日 "
            f"{window.get('first_signal', '—')}，有淨值的交易日 {window.get('days', 0):,} 日）",
            "",
            f"- 載入 {part['load_seconds']:.0f} 秒（"
            + "、".join(f"`{k}` {v:.0f} 秒" for k, v in parts.items())
            + f"；資料的檢查 {part.get('check_seconds', 0):.1f} 秒），"
            f"日線 {part.get('bars', 0):,} 根；名單與另列 {seconds.get('plan', 0.0):.1f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in seconds.items() if k != "plan")
            + "）",
            f"- 平均投入比例的估計 {_pct(row.get('invested'), 1)}",
            "",
            *event_lines(row.get("events") or [], labels),
            "",
            *unrestricted_lines(row.get("events") or []),
            "",
            *overlap_lines(row),
            "依年的下市、轉板股：",
            "",
            *delisted_lines(row.get("delisted") or {}),
            "",
            "資料的檢查：",
            "",
            *check_lines(part),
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
        t0 = time.monotonic()
        checks = gazette_checks(db, end)
        rd_years = rd_distribution(ctx.q4)
        check_seconds = time.monotonic() - t0
        hypotheses = {}
        for name in HYPOTHESES:
            result = run_portfolio(ctx, db, name, segment, coverage_only=True)
            result["questions"] = questions(
                result, segment, taiex_days(ctx), checks, rd_years, ctx.panel.sessions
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
            "check_seconds": check_seconds,
            "checks": checks,
            "rd_years": rd_years,
            "tables": ctx.tables,
            "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    body = {
        **public(header),
        "coverage_only": True,
        "both_columns": both_count(db),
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
    """Every run needs ``patent_grants`` and ``quarterly_statements`` with the
    columns read: without one every value would be missing, not a run of the
    registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第五十五輪 BU1 的假設」)"
    out = []
    for table, needed in (
        (PATENT_TABLE, PATENT_COLUMNS),
        (STATEMENT_TABLE, NEEDED_COLUMNS),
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


def both_problems(db: Path) -> list[str]:
    """BOTH_RULE (PR #1575 review): the count only, no other column read."""

    n = both_count(db)
    if not n:
        return []
    return [
        f"{db}: {PATENT_TABLE} has {n} rows with both {OWN} and {PARENT} "
        "(docs/spec/evidence.md 第五十五輪實作釋義「一列的歸屬」)"
    ]


def data_problems(db: Path, members: Path) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table
    (``mainstream_research.members_problems``), ``table_problems`` and
    ``both_problems``."""

    problems = [*ms.members_problems(members), *table_problems(db)]
    if not problems:
        problems = both_problems(db)
    return problems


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
        help="exploration (required, not with --coverage-only): BU1; each runs "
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
