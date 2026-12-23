"""Round 64 of the new-strategy exploration: CH1 (#1791).

docs/spec/evidence.md 第六十四輪：CH1 and 第六十四輪實作釋義: the hypothesis was
registered (commit ``5440709a``, #1788, decisions 7972714497 and 7972822977)
before anyone ran a tool on it.  Nothing here is a command-line option: a
change of a definition is a new code.

It is in no other tool's ``HYPOTHESES``: their ``definitions_sha256`` hash the
whole table.  CH1 is CE1's account (``explore_research.simulate_events``,
``top`` 20) on the last TAIEX session of every calendar month.  The month
ends, the month's return, the joined transfers, CE1's own list and the lists
of the overlap are ``round61_research``'s; the population, the loading,
``explore_judge``, the industries, the gate and the ledgers are imported too.
New here are only the reading of the investee tables, the names, the
holdings, the related companies, ``group_ret`` and the listed parts.

Each month end T (≥ 2014-04-30, after its close):

- the investee table of each company: its latest ``period_end`` announced by
  T, at most two calendar years old, none of a financial's format;
- an investee is a listed company when its normalized name is that company's
  own in the fixed name map on ``period_end``;
- a parent holds ≥ 20 % of its child, the rows of one table summed;
- the related of i: its parents, its children, its parents' other children;
- group_ret_i = the plain mean of the month's returns of the related that
  have one; large first, ties by sha256(<T>:<instrument_id>); the first 20,
  1/20 of T+1's cash each, held to the next month end's close.

``explore_judge`` judges with t ≥ 2 on the exploration and the fixed
Bonferroni t ≥ 3.516 (114 hypotheses) on the validation.  Before the used
segment is loaded the validation's panel is let go.  ``--coverage-only``
writes the counts of ``--segment``, no return after T.  ``picks.csv`` and
``trades.csv`` name companies and stay in the local output folder.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import inspect
import json
import math
import statistics
import sys
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from itertools import groupby
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round11_research as r11  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round49_research as r49  # noqa: E402
import round50_research as r50  # noqa: E402
import round55_research as r55  # noqa: E402
import round58_research as r58  # noqa: E402
import round61_research as r61  # noqa: E402

VERSION = 1
DESIGN = "1791"
TOOL = "round64_research"
REGISTRATION_COMMIT = "5440709a"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1788#issuecomment-7972714497"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (SEGMENTS): the event days are the month ends T inside "
    "the segment (the exploration's from FIRST_SIGNAL), none taken from the "
    "session before it; equity from the session after the first T; a T on the "
    "segment's last session is listed, its list is not bought; each segment "
    "simulated on its own, reading the bars, the investee tables, the overlap's "
    "rows and the member snapshots to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第六十四輪: 1 − Φ(z) = 0.025 ÷ 114, z = 3.5157, 3.516 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.516
ROUND = 64
ROUND_SIZE = 1
CUMULATIVE = 114  # the 113 of round 61's paragraph and CH1
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context, join_transfers), the investee tables "
    "announced to the last day (of a later one the date only), CE1's US patents "
    "granted from its first window to the last day, BL1's io tables, the member "
    "snapshots to the last day, the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH

# 第 11 點 and evidence.md 開頭「還原」「轉板」, as CE1's
JOIN_TRANSFERS = r61.JOIN_TRANSFERS
CAPITAL_REDUCTION = r61.CAPITAL_REDUCTION
ADJUST_RULE = r61.ADJUST_RULE
JOIN_RULE = (
    "a joined transfer (research_report.transfer_pairs) is one company under the "
    "new id on every day, as a filer and as an investee; a period both ids filed "
    "keeps the new id's rows only, one only the old id filed keeps the old's; its "
    "announcement is the latest of both; a pair not joined stays two filers"
)

# 第 1 點
FIRST_SIGNAL = date(2014, 4, 30)
MONTH_END_RULE = r61.MONTH_END_RULE

# 第 2、3 點
INVESTEE_TABLE = "xbrl_investees"
INVESTEE_COLUMNS = (
    "instrument_id", "period_end", "fiscal_period", "announcement_date",
    "industry_code", "table_kind", "row_order", "investee_name", "ownership",
)  # fmt: skip
FISCAL_PERIOD = "Q4"
MAX_YEARS = 2
TABLE_RULE = (
    "each filer's rows of FISCAL_PERIOD: the latest period_end announced on or "
    "before T, the period's announcement the latest of its rows' "
    "announcement_date; used while T's year - period_end's year <= MAX_YEARS, "
    "else no table; a year without a row is not told from a year not filed: the "
    "table before it is used"
)
FINANCIAL_FORMATS = ("bd", "basi", "fh", "ins")
FINANCIAL_RULE = (
    "the latest table first, then its industry_code: with any row of "
    "FINANCIAL_FORMATS the whole table is not used, the one before it neither; "
    "mim used; today's industry not read; a financial as an investee counted"
)

# 第 4 點
NAME_MAP_DIR, NAME_MAP_NAME = "patent_gazette", "name_map.json"
NAME_MAP_SHA256 = "039b92cfb37df7db2c95c44465b050d03bde2ca4193fe4c1583be1945faa4587"
NAME_MAP_GENERATED = "2026-12-13T07:54:00.689560"
SELF = "self"
COMPANY, LIMITED, FULL = "公司", "有限公司", "股份有限公司"
NAME_RULE = (
    "patent_gazette.normalize of investee_name equal to the whole name of an "
    "entry of relation SELF whose dates cover period_end; only when none is: a "
    "name that ends with COMPANY and not with LIMITED again with FULL in place of "
    "COMPANY; two symbols or more: not matched, not tried again; the filer's own "
    "symbol: not counted"
)
SYMBOL_RULE = (
    "the map has symbols: the stock／ipo of the symbol, a joined transfer the new "
    "id; of two not joined the one whose bars span period_end, else the nearest, "
    "then the smaller id (patent_gazette.Instruments.on)"
)

# 第 5、6 點
MIN_OWNERSHIP = 0.2
OWNERSHIP_DIGITS = 6
HOLDING_RULE = (
    "a filer's ownership of one investee is the sum of every row of its table, "
    "the ones held by its subsidiaries too; a NULL row is left out, not 0; "
    "math.fsum rounded to OWNERSHIP_DIGITS decimals before the comparison; >= "
    "MIN_OWNERSHIP is parent and child; the sum is no weight"
)
NO_SECOND_LAYER_RULE = "an investee's own table adds nothing to its parent's children"
RELATED_RULE = (
    "the related of i: its parents, its children and the other children of its "
    "parents, one set without i; two companies that only hold the same third are "
    "not related; a parent needs no bar and no month's return to relate its "
    "children"
)

# 第 7、8 點
RETURN_RULE = r61.RETURN_RULE
MIN_RELATED = 1
GROUP_RULE = (
    "group_ret_i = the plain mean of r_j over the related j with an r_j only, "
    "stocks and IPOs delisted since included, no liquidity floor, both markets; "
    "fewer than MIN_RELATED of them: missing"
)
MISSING_ORDER = ("no_related", "no_return")
MISSING_RULE = (
    "in order, each name its first: no_related (no related company), no_return "
    "(fewer than MIN_RELATED with a month's return); missing: not in the "
    "sub-population nor the list, in the population and the benchmark"
)

# 第 9、10 點
RANK_KEY = "group_ret"
ORDER = (
    "by group_ret, large first among the valued of the population only, ties by "
    "sha256(<T>:<instrument_id>) (round5_research.order_key); both markets in one "
    "order"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "1/20 of the account's cash at T+1's open each (explore_research."
    "simulate_events, top 20); fewer than 20 valued: the rest in cash; a name not "
    "bought (no bar, suspended, locked up) leaves its share in cash"
)
SALE = (
    "one account (X7): bought at T+1's open, sold at the close of the next month "
    "end, the new list bought at the session after it"
)
BENCHMARK = (
    "the same account rule on the same event days buys T's whole population "
    "(evidence_lib.universe, TWSE and TPEx), 1/n each"
)
SUBSET_RULE = (
    "the sub-population: T's population members with group_ret valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)

# the listed parts
GONE_KEYS, GONE_NAMES = r61.GONE_KEYS, r61.GONE_NAMES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
(CE1,) = r61.HYPOTHESES  # the name is its own tool's
BL1, L4, M1, BX3, OWN = "BL1", "L4", "M1", "BX3", "OWN"
OVERLAPS = (CE1, BL1, L4, M1, BX3, OWN)
OVERLAP_NAMES = {
    CE1: CE1, BL1: "BL1", L4: "L4", M1: "M1", BX3: "所屬產業 5 日報酬",
    OWN: "自己當月報酬",
}  # fmt: skip
OVERLAP_TOOLS = {
    CE1: ("round61_research", 1),
    BL1: ("round49_research", 1),
    L4: ("round11_research", 1),
    M1: ("mainstream_research", 1),
    BX3: ("round58_research", 1),
}
OTHER_TOP = r61.OTHER_TOP
OVERLAP_RULE = (
    "each list on T's population of the same joined and adjusted panel: CE1 by "
    "round61_research's technology_on, month_return and tech_ret, first_names of "
    "its top; BL1, L4, M1, BX3 by its bl1_names, l4_names, m1_names, bx3_names; "
    "OWN the month's return large first, OTHER_TOP; ties by the hash; none before "
    "a list's own start; |CH1's list ∩ it| / CH1's names "
    "(round10_research.overlap_share); a T without either list not averaged, "
    "counted apart"
)
SPEARMAN_RULE = (
    "evidence_lib.spearman of group_ret and the own month's return among the "
    "sub-population with both; fewer than 3 or no spread: none"
)
GROUP_OF_RULE = (
    "a group: the companies connected by T's parent and child pairs in either "
    "direction, through a company without a bar too"
)
TOP_GROUPS = 5
SAME_INDUSTRY_RULE = (
    "the groups of mainstream_research.group_members on T, the same industry when "
    "one is shared; each name's related of the same industry / its related with "
    "an industry, both with a month's return, the mean over the names with an "
    "industry; the names without one and the related without one apart"
)
LISTED_RULES = {
    "events": (
        "each T: the population, the valued, each missing reason, the valued with "
        "1, 2, 3 or more related with a return, the different values, the most "
        "names of one value and of one set of related, the ones valued by "
        "siblings only, the share of the TOP_GROUPS largest groups; the list, its "
        "names with 1 related, its groups, the most names of one group; the "
        "tables used by age"
    ),
    "group": GROUP_OF_RULE,
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "same_industry": SAME_INDUSTRY_RULE,
    "gone": r61.GONE_RULE,
    "subset": SUBSET_RULE,
    "invested": (
        "the simulation's mean invested share and the unsold share; "
        "--coverage-only: each T's names bought at T+1 (a bar, not suspended, not "
        "locked up) / 20, the mean"
    ),
    "overlaps": OVERLAP_RULE,
    "spearman": SPEARMAN_RULE,
}
# the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1395, VALIDATION: 1153}
REGISTERED_EVENTS = {
    EXPLORATION: (69, date(2014, 4, 30), date(2019, 12, 31)),
    VALIDATION: (56, date(2020, 1, 31), date(2024, 8, 30)),
}
REGISTERED_KEYS = ("events", "members", "valued", "least", "most", "one", "two",
                   "three", "tie", "top_groups", "same_industry")  # fmt: skip
# 每年的檔數: T、近似母體、有值（最少～最多）、1／2／3 家以上、同值、前 5 個集團、同產業
REGISTERED_YEARS = {
    2014: (9, 482, 107, 80, 121, 50, 27, 32, 1, 0.24, 0.37),
    2015: (12, 427, 96, 88, 110, 39, 20, 38, 1, 0.25, 0.37),
    2016: (12, 365, 85, 72, 96, 32, 21, 32, 1, 0.26, 0.39),
    2017: (12, 457, 112, 91, 122, 52, 23, 36, 1, 0.23, 0.40),
    2018: (12, 416, 107, 96, 122, 51, 18, 38, 1, 0.23, 0.42),
    2019: (12, 427, 102, 87, 117, 47, 14, 37, 1, 0.25, 0.40),
    2020: (12, 565, 142, 103, 163, 76, 16, 50, 2, 0.22, 0.43),
    2021: (12, 628, 146, 135, 176, 77, 21, 53, 2, 0.21, 0.46),
    2022: (12, 510, 131, 114, 146, 66, 17, 47, 1, 0.20, 0.45),
    2023: (12, 586, 145, 118, 168, 65, 25, 49, 1, 0.18, 0.43),
    2024: (9, 689, 165, 126, 174, 78, 29, 57, 2, 0.18, 0.42),
}
REGISTERED_SHARE = 0.10  # a year's median valued off by more than 10 % asks
REGISTERED_PAIRS_OVER_1 = 1  # pair-periods whose sum is over 1
FEW_NAMES = 20  # a T with fewer valued names than N asks
CHECK_RULE = (
    "the tables announced to the segment's end, a joined transfer's once: "
    "ASKED_CHECKS expected 0, over_pair at most REGISTERED_PAIRS_OVER_1, the "
    "others listed only; the rows' checks on the matched rows of the tables used "
    "(not a financial's)"
)
ASKED_CHECKS = ("dates", "null", "negative", "over_row", "twins_differ", "mixed",
                "not_q4", "bank")  # fmt: skip

# The registration (docs 第六十四輪：CH1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "CH1": {
        "engine": EVENTS,
        "direction": "公司間的資訊擴散：持股關係企業的報酬領先（不在原本的四個方向裡）",
        "label": "每月最後一個交易日，`group_ret`（有持股關係的其他上市櫃公司的當月報酬，"
        "等權平均）大者先取 20 檔",
        "rule": "month_end",
        "keys": ((RANK_KEY, HIGH),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "CH1": "① 約 46% 的檔只有 1 家關係企業，排序變數就是那一家的月報酬，雜訊大；"
    "② 值不同不等於獨立：同一集團的值會很接近，名單可能一次放進好幾檔同集團的；"
    "③ 持股一年只更新一次，年中的買賣要到隔年才看得到；"
    "④ 名稱對照只有漏：用英文名申報的 -KY 公司與沒有名稱的已下市公司對不到；"
    "⑤ 整包是後來抓的，公司更正過的附註讀到的可能是更正版；"
    "⑥ 某一年沒有任何轉投資列的公司，分不出是沒有轉投資還是沒抓到，沿用前一期最多到年份差 2。"
    "反面證據：每月整批換一次，成本約每月 0.585%，高過文獻最高一組的 alpha（0.35～0.54%）；"
    "日本最弱；台股沒有找到研究",
}
# The degenerate cases as the code judges them; the docs, coverage.md and
# summary.md say the same words (a test reads the docs' tool section).
DEGENERATE = {
    "CH1": "月底 T 的算法同 CE1；轉投資表取公告日（同一期取最晚的一天）≤ T 的最新一期，"
    "年份差超過 2 就當作沒有申報；先取最新一期再看格式，那一期是四種金融業格式就整份不用、不退回前一期；"
    "名稱整串相同才算，對不到才把結尾的「公司」補成「股份有限公司」再比一次，對到兩家以上或自己的不算；"
    "同一家被投資公司的各列持股加總，空值的列不算，四捨五入到小數第 6 位後 ≥ 0.2 才是母子；"
    "不往下推第二層，只是共同投資同一家的不算；母公司已下市或沒有月報酬時，子公司仍互為兄弟；"
    "月報酬的兩端要有非停牌、收盤 > 0 的日線，缺一端就沒有月報酬，不補 0、不留在分母；"
    "缺值的原因依序判、每檔只算第一個：沒有關係企業、關係企業都沒有月報酬；"
    "`group_ret` 是 0 或負的照值排序；缺值的不進子母體與名單，留在母體與基準；"
    '同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金；買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Chang, Gonzalez, Sarkissian & Tu (2022) 的期刊版沒有取到，"
    "讀的是 2020-03-22 工作論文版，期刊版的數字可能不同；其餘見登記段",
    "events": "每個 T：母體、有排序變數（子母體）、名單的檔數與各缺值原因；有月報酬的關係企業 1／2／3 家以上的檔數、"
    "不同的值、最大一組同值（另列關係企業集合完全相同的最大一組）、只靠兄弟公司才有值的檔數。只列出、不判定",
    "groups": "集團：T 當時有效的 ≥ 20% 關係，不分方向連得起來的一群；列名單有幾個集團、同一集團最多幾檔、"
    "有值的檔裡前 5 個集團占的比例。只列出、不判定",
    "industries": "名單的產業分布：依官方產業的逐月成員表，列檔數最多的 3 個產業與「未知」的檔數；"
    "一檔有幾個產業碼時每個碼各算一次；成員表到 2024-09，之後的 T 用最後一份。只列出、不判定",
    "same_industry": "關係企業和自己同產業的比例：有月報酬的關係企業裡，同產業的家數 ÷ 有產業的家數，先算每檔、再平均；"
    "有任一個共同產業就算同產業；自己沒有產業的檔數與沒有產業的關係企業占的比例另列。只列出、不判定",
    "overlaps": "重疊：|CH1 的名單 ∩ 對方的名單| ÷ CH1 的名單檔數，任一邊沒有名單的 T 不計、另計個數。"
    "都在同一個 panel（接轉板、還原減資）、同一份母體上算，和各輪當時的名單會有小差異："
    "CE1（`round61_research`）、BL1（`round49_research`）、L4（`round11_research`）、"
    "M1（`mainstream_research`）各第 1 版的前 20 名；"
    "所屬產業 5 日報酬（`round58_research.group_momentum`，BX3 的排序值，一檔多個產業取最大）與"
    "自己當月報酬的前 20 名。只列出、不判定",
    "spearman": "`group_ret` 和自己當月報酬的 Spearman 排序相關：子母體裡兩個值都有的，"
    "不到 3 檔或一邊全部同值時不算，各 T 平均。只列出、不判定",
    "gone": r61.OVERLAP_NOTE["gone"],
    "subset": "對子母體的超額：子母體是 T 日母體裡 `group_ret` 有值的全部股票，同一帳戶規則等權買進。"
    "只列出、不判定",
    "invested": r61.OVERLAP_NOTE["invested"],
    "private": "`picks.csv`、`trades.csv` 與出錯時的 `error.log` 有公司代號，只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、"
    "`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json`，只含日期、假設代號與計數，不寫股票代號與公司名稱、不寫哪些公司有持股關係",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "group_ret", "related",
               "own_ret", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "gone", "overlap", "spearman", "same_industry",
                 "invested", "questions", "seconds")  # fmt: skip
REASON_NAMES = {"no_related": "沒有關係企業", "no_return": "關係企業都沒有月報酬"}
YEAR_NAMES = {
    "events": "T",
    "members": "母體",
    "valued": "有值",
    "least": "最少",
    "most": "最多",
    "one": "1 家",
    "two": "2 家",
    "three": "3 家以上",
    "tie": "最大一組（集合相同）",
    "top_groups": "前 5 個集團",
    "same_industry": "同產業",
}
CHECK_NAMES = {
    "dates": "同一家同一期有兩個以上 `announcement_date`",
    "null": "對得到的列 `ownership` 是空值",
    "negative": "對得到的列 `ownership` 小於 0",
    "over_row": "對得到的列 `ownership` 單列大於 1",
    "twins_differ": "轉板的兩個標的都申報同一期、內容不同",
    "mixed": "同一份表有兩種 `industry_code`",
    "not_q4": "`fiscal_period` 不是 Q4 的列",
    "bank": "用到的表裡 `table_kind` 是 `bank` 的列",
    "over_pair": "同一對同一期加總大於 1（登記時 1 個）",
    "rounded": "四捨五入讓 20% 的判斷改變的「一對 × 期」（只列出）",
    "twins": "轉板的兩個標的都申報同一期（只列出）",
    "to_self": "對到申報公司自己的列（只列出）",
    "ambiguous": "對到兩家以上的列（只列出）",
    "no_instrument": "對到的代號沒有標的的列（只列出）",
    "longer": "補成「股份有限公司」才對到的列（只列出）",
    "matched": "對得到的列（只列出）",
    "pairs": "對得到的「一對 × 期」（只列出）",
    "held": "其中加總 ≥ 20% 的（只列出）",
    "tables": "申報的「公司 × 期」（只列出）",
    "financial": "其中金融業格式、不用的（只列出）",
    "shared_symbols": "沒接上、同一代號有兩個以上標的的代號（只列出）",
    "shared_pairs": "對到這種代號的「一對 × 期」（只列出）",
}


@cache
def gazette():
    """``worker.patent_gazette`` (the names; imported when used, as
    ``round42_research`` imports ``worker.management_changes``)."""

    from worker import patent_gazette

    return patent_gazette


def _module_name(function: Callable) -> str:
    """The same name from the command line (``__main__``) as from an import
    (PR #1786 review 必修 1)."""

    module = function.__module__
    return TOOL if module == "__main__" else module.rpartition(".")[2]


def _sources(functions: Iterable[Callable]) -> dict[str, str]:
    return {
        f"{_module_name(f)}.{f.__qualname__}": hashlib.sha256(
            inspect.getsource(f).encode("utf-8")
        ).hexdigest()
        for f in functions
    }


def hashed_functions() -> list[Callable]:
    """The code the list, the account and the verdicts run, by source: the
    shared modules' versions do not step with every edit.  ``round61_research``'s
    own list has the shared ones; a test traces the fixture's exploration for
    a function in neither."""

    gz = gazette()
    return [
        *r61.hashed_functions(),
        r61.previous_end, r61.month_return, r61._session_at, r61.moved_ids,
        gz.normalize, gz.NameEntry, gz.entry_of, gz._day,
        read_name_map, full_name, symbol_owners, owner_on,
        # by method: a class of ``__main__`` has no source under ``python -i``
        Names.__init__, Names.on, Names.match, Links.direct, Links.related,
        load_filings, filing_of, filing_on, links_on, link,
        group_ret, month_returns, load, segment_ends, segment_window, plan_ch1, engines,
        _prerequisites, run_portfolio, Inputs.load, r61.Context.quote,
    ]  # fmt: skip


def _overlap_definitions() -> dict[str, Any]:
    return {
        "lists": list(OVERLAPS),
        "names": OVERLAP_NAMES,
        "tools": {name: list(pair) for name, pair in OVERLAP_TOOLS.items()},
        CE1: [r61.HYPOTHESES[CE1], r61.VERSION, r61.definitions_sha256()],
        BL1: [r49.HYPOTHESES[BL1], r49.VERSION, r49.definitions_sha256(),
              r49.MAP_SHA256],
        L4: [r11.HYPOTHESES[L4], r11.VERSION, r11.definitions_sha256()],
        M1: [ms.HYPOTHESES[M1], ms.VERSION, ms.definitions_sha256()],
        BX3: [r58.HYPOTHESES[BX3], r58.VERSION, r58.definitions_sha256()],
        "code": _sources([ce1_names, r61.first_names, r61.m1_names, r61.bl1_names,
                          r61.l4_names, r61.bx3_names]),
        "top": OTHER_TOP,
        "share": [r10.VERSION, r10.definitions_sha256()],
    }  # fmt: skip


def definitions() -> dict[str, Any]:
    report, gz = lib.research_report(), gazette()
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "month_end": MONTH_END_RULE,
            "tables": {
                "columns": [INVESTEE_TABLE, *INVESTEE_COLUMNS],
                "latest": [TABLE_RULE, FISCAL_PERIOD, MAX_YEARS],
                "financial": [FINANCIAL_RULE, list(FINANCIAL_FORMATS)],
            },
            "names": {
                "rule": [NAME_RULE, SELF, COMPANY, LIMITED, FULL],
                "map": [NAME_MAP_SHA256, NAME_MAP_GENERATED],
                "normalize": [gz.VARIANTS, gz.MAINLAND_PREFIX],
                "symbol": SYMBOL_RULE,
            },
            "holding": [HOLDING_RULE, MIN_OWNERSHIP, OWNERSHIP_DIGITS],
            "related": [RELATED_RULE, NO_SECOND_LAYER_RULE],
            "group_ret": {
                "return": RETURN_RULE,
                "formula": [RANK_KEY, GROUP_RULE, MIN_RELATED],
                "missing": [list(MISSING_ORDER), MISSING_RULE],
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                "explore": [ex.VERSION, ex.definitions_sha256()],
                "ce1": [r61.VERSION, r61.definitions_sha256()],
                "bc1": [r42.VERSION, r42.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, r61._bytes_sha256(report.EXCLUSIONS_PATH)],
            # only listed, not judged
            "listed": {
                "judged": False,
                "rules": LISTED_RULES,
                "top_groups": TOP_GROUPS,
                "gone": [list(GONE_KEYS), GONE_NAMES],
                "top_industries": TOP_INDUSTRIES,
                "overlaps": _overlap_definitions(),
                "mainstream": [ms.MEMBERS_SHA256, ms.REMAP_2023, ms.REMAP_BEFORE],
                "tools": {
                    module.__name__: [module.VERSION, module.definitions_sha256()]
                    for module in (r5, r15, r23, r37, r50, r55)
                },
                "registered": [
                    REGISTERED_DAYS,
                    {k: list(v) for k, v in REGISTERED_EVENTS.items()},
                    list(REGISTERED_KEYS),
                    {str(k): list(v) for k, v in REGISTERED_YEARS.items()},
                    REGISTERED_SHARE,
                    REGISTERED_PAIRS_OVER_1,
                    FEW_NAMES,
                ],
                "checks": [CHECK_RULE, list(ASKED_CHECKS)],
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": [REASON_NAMES, YEAR_NAMES, CHECK_NAMES],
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
        # the shared constants the population and the reading use
        "reading": {
            "liquidity": [lib.LIQUIDITY_WINDOW, lib.SHARES_PER_LOT],
            "actions_left_out": list(report.PRODUCT_FACTOR_ACTIONS),
            "index": report.INDEX_SYMBOL,
        },
        "load_from": LOAD_FROM,
        "load": LOAD_RULE,
        "adjust": {
            "capital_reduction": CAPITAL_REDUCTION,
            "rule": ADJUST_RULE,
            "factor": pr.REDUCTION_RULE,
            "table": pr.REDUCTION_TABLE,
            "reasons": list(pr.REDUCTION_REASONS),
            "fields": [list(names) for names in pr.REDUCTION_FIELDS],
        },
        "transfers": {
            "join": JOIN_TRANSFERS,
            "rule": JOIN_RULE,
            "links": r61._bytes_sha256(report.TRANSFER_LINKS_PATH),
            "limit": [
                str(report.LIMIT_CHANGE),
                report.LIMIT_BEFORE,
                report.LIMIT_AFTER,
            ],
            "types": list(report.BENCHMARK_TYPES),
        },
        "sources": _sources(hashed_functions()),
        # the factors and the ticks, by the files' text (#1801)
        "product": r61.product_sources(r61.PRODUCT_CODE),
    }


def definitions_sha256() -> str:
    """Hash of every fixed number, rule and function the verdicts depend on,
    the imported tools' hashes and sources included.  A changed tool needs a
    new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 第 4 點: the names -------------------------------------------------------------


def name_map_path(db: Path) -> Path:
    return db.resolve().parent / NAME_MAP_DIR / NAME_MAP_NAME


def read_name_map(path: Path) -> list[Any]:
    """The entries of the fixed map (``patent_gazette.NameEntry``).  The bytes
    hashed are the ones parsed; another map is refused (ValueError)."""

    if not path.is_file():
        raise ValueError(f"{path} does not exist (the name map of 第六十四輪)")
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != NAME_MAP_SHA256:
        raise ValueError(
            f"{path} has sha256 {digest}, not the registered name map's {NAME_MAP_SHA256}"
        )
    data = json.loads(content)
    if data.get("generated_at") != NAME_MAP_GENERATED:
        raise ValueError(
            f"{path} was generated at {data.get('generated_at')}, not {NAME_MAP_GENERATED}"
        )
    return [gazette().entry_of(item) for item in data["entries"]]


def name_map_problems(path: Path) -> list[str]:
    """The refusal says which option takes the registered file (決定
    7973487488): no other file is looked for."""

    try:
        read_name_map(path)
    except ValueError as error:
        return [f"{error}; give the registered file with --name-map"]
    return []


def full_name(name: str) -> str | None:
    """NAME_RULE's second try: a name filed without 股份有限, or None."""

    if not name.endswith(COMPANY) or name.endswith(LIMITED):
        return None
    return name[: -len(COMPANY)] + FULL


class Names:
    """NAME_RULE on the map's entries: a filed name on a day -> symbols."""

    def __init__(self, entries: Iterable[Any]) -> None:
        self.by_name: dict[str, list[Any]] = defaultdict(list)
        for entry in entries:
            if entry.relation == SELF:
                self.by_name[entry.name].append(entry)
        self.keys: dict[str | None, str] = {}

    def on(self, key: str | None, day: date) -> set[str]:
        return {e.symbol for e in self.by_name.get(key, ()) if e.covers(day)}

    def match(self, name: str | None, day: date) -> tuple[set[str], bool]:
        """(the symbols, whether only the longer name has them)."""

        if name not in self.keys:
            self.keys[name] = gazette().normalize(name)
        key = self.keys[name]
        found = self.on(key, day)
        if found:
            return found, False
        found = self.on(full_name(key), day)
        return found, bool(found)


def symbol_owners(
    stocks: Mapping[int, str], moved: Mapping[int, int], spans: Mapping[int, tuple]
) -> dict[str, list[tuple[int, date | None, date | None]]]:
    """symbol -> its (id, first bar, last bar), a joined transfer's old id not
    among them; ``spans`` are the panel's."""

    out: dict[str, list[tuple[int, date | None, date | None]]] = defaultdict(list)
    for iid in sorted(stocks):
        if iid not in moved:
            out[stocks[iid]].append((iid, *spans.get(iid, (None, None))))
    return dict(out)


def owner_on(owners: Mapping[str, list[tuple]], symbol: str, day: date) -> int | None:
    """SYMBOL_RULE."""

    def distance(row: tuple[int, date | None, date | None]) -> tuple[int, int]:
        iid, first, last = row
        if first is None or last is None:
            return 10**6, iid
        return max((first - day).days, (day - last).days, 0), iid

    rows = owners.get(symbol)
    return min(rows, key=distance)[0] if rows else None


# --- 第 2、3、5 點: the investee tables --------------------------------------------------


@dataclass(frozen=True)
class Filing:
    """One company's investee table: the listed investees and their summed
    ownership (none of a financial's format)."""

    period: date
    announced: date
    financial: bool
    holdings: dict[int, float]


def filing_of(
    company: int,
    symbol: str,
    period: date,
    announced: date,
    rows: list[tuple],
    names: Names,
    owners: Mapping[str, list[tuple]],
) -> tuple[Filing, Counter]:
    """第 3～5 點 on one table's ``rows`` (industry_code, table_kind, row_order,
    investee_name, ownership), with CHECK_RULE's counts of it."""

    found: Counter = Counter(tables=1)
    formats = {row[0] for row in rows}
    found["mixed"] = int(len(formats) > 1)
    if formats & set(FINANCIAL_FORMATS):
        found["financial"] = 1
        return Filing(period, announced, True, {}), found
    parts: dict[int, list[float | None]] = defaultdict(list)
    shared: set[int] = set()
    for _format, kind, _order, name, owned in rows:
        found["bank"] += kind == "bank"
        symbols, longer = names.match(name, period)
        if not symbols:
            continue
        if len(symbols) > 1:
            found["ambiguous"] += 1
            continue
        (other,) = symbols
        if other == symbol:
            found["to_self"] += 1
            continue
        target = owner_on(owners, other, period)
        if target is None:
            found["no_instrument"] += 1
            continue
        if len(owners[other]) > 1:
            shared.add(target)
        found["matched"] += 1
        found["longer"] += longer
        found["null"] += owned is None
        found["negative"] += owned is not None and owned < 0
        found["over_row"] += owned is not None and owned > 1
        parts[target].append(owned)
    holdings = {}
    for target, values in parts.items():
        known = [v for v in values if v is not None]
        if not known:
            continue
        raw = math.fsum(known)
        total = holdings[target] = round(raw, OWNERSHIP_DIGITS)
        found["over_pair"] += total > 1
        found["held"] += total >= MIN_OWNERSHIP
        found["rounded"] += (raw >= MIN_OWNERSHIP) != (total >= MIN_OWNERSHIP)
    found["pairs"] = len(parts)
    found["shared_pairs"] = len(shared)
    return Filing(period, announced, False, holdings), found


def load_filings(
    db: Path,
    end: date,
    names: Names,
    moved: Mapping[int, int],
    spans: Mapping[int, tuple],
) -> tuple[dict[int, list[Filing]], dict[str, int]]:
    """第 2～5 點: company -> its tables announced to ``end``, by period, and
    CHECK_RULE's counts.  ``moved``: a joined transfer's old id -> new id."""

    report = lib.research_report()
    dates: dict[tuple[int, str], set[str]] = defaultdict(set)
    tables: dict[tuple[int, str], dict[int, list[tuple]]] = defaultdict(dict)
    con = lib.connect_read_only(db)
    try:
        marks = ",".join("?" * len(report.BENCHMARK_TYPES))
        stocks = dict(
            con.execute(
                f"select id, symbol from instruments where instrument_type in ({marks})",
                report.BENCHMARK_TYPES,
            )
        )
        for iid, period, day in con.execute(
            "select distinct instrument_id, period_end, announcement_date "
            f"from {INVESTEE_TABLE} where fiscal_period = ?",
            (FISCAL_PERIOD,),
        ):
            if iid in stocks:
                dates[(moved.get(iid, iid), period)].add(day)
        last = end.isoformat()
        kept = {key for key, days in dates.items() if max(days) <= last}
        for (iid, period), rows in groupby(
            con.execute(
                "select instrument_id, period_end, industry_code, table_kind, "
                f"row_order, investee_name, ownership from {INVESTEE_TABLE} "
                "where fiscal_period = ? and announcement_date <= ? "
                "order by instrument_id, period_end, table_kind, row_order",
                (FISCAL_PERIOD, last),
            ),
            key=lambda row: row[:2],
        ):
            company = moved.get(iid, iid)
            if iid in stocks and (company, period) in kept:
                tables[(company, period)][iid] = [row[2:] for row in rows]
        not_q4 = con.execute(
            f"select count(*) from {INVESTEE_TABLE} where fiscal_period <> ?",
            (FISCAL_PERIOD,),
        ).fetchone()[0]
    finally:
        con.close()
    owners = symbol_owners(stocks, moved, spans)
    checks: Counter = Counter({key: 0 for key in CHECK_NAMES})
    checks["not_q4"] = not_q4
    checks["shared_symbols"] = sum(len(rows) > 1 for rows in owners.values())
    out: dict[int, list[Filing]] = defaultdict(list)
    for (company, period), filed in sorted(tables.items()):
        days = dates[(company, period)]
        checks["dates"] += len(days) > 1
        if len(filed) > 1:  # JOIN_RULE: both ids of a joined transfer
            checks["twins"] += 1
            first, *others = filed.values()
            checks["twins_differ"] += any(rows != first for rows in others)
        rows = filed.get(company) or next(iter(filed.values()))
        filing, found = filing_of(
            company, stocks[company], date.fromisoformat(period),
            date.fromisoformat(max(days)), rows, names, owners,
        )  # fmt: skip
        checks.update(found)
        out[company].append(filing)
    return dict(out), dict(checks)


def filing_on(filings: list[Filing], day: date) -> Filing | None:
    """TABLE_RULE: ``filings`` by period."""

    for filing in reversed(filings):
        if filing.announced <= day:
            fresh = day.year - filing.period.year <= MAX_YEARS
            return filing if fresh else None
    return None


# --- 第 6～8 點: the related companies and group_ret ------------------------------------


@dataclass
class Links:
    """One set of tables' parents and children, and the groups they make."""

    key: tuple
    children: dict[int, set[int]] = field(default_factory=dict)
    parents: dict[int, set[int]] = field(default_factory=dict)
    group: dict[int, int] = field(default_factory=dict)
    kept: dict[int, tuple[int, ...]] = field(default_factory=dict)

    def direct(self, company: int) -> set[int]:
        return self.parents.get(company, set()) | self.children.get(company, set())

    def related(self, company: int) -> tuple[int, ...]:
        """RELATED_RULE, by id."""

        if company not in self.kept:
            found = set(self.direct(company))
            for parent in self.parents.get(company, ()):
                found |= self.children[parent]
            found.discard(company)
            self.kept[company] = tuple(sorted(found))
        return self.kept[company]


def link(used: Mapping[int, Filing], key: tuple = ()) -> Links:
    """HOLDING_RULE's pairs of the tables ``used``."""

    out = Links(key)
    root: dict[int, int] = {}

    def top(i: int) -> int:
        while root.setdefault(i, i) != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for company in sorted(used):
        for other, total in used[company].holdings.items():
            if total >= MIN_OWNERSHIP:
                out.children.setdefault(company, set()).add(other)
                out.parents.setdefault(other, set()).add(company)
                a, b = sorted((top(company), top(other)))
                root[b] = a
    out.group = {i: top(i) for i in root}
    return out


def links_on(ctx: Any, day: date) -> tuple[Links, Counter]:
    """T's links (one for the months of the same tables) and the tables used
    by age in years."""

    used = {}
    for company, filings in ctx.filings.items():
        filing = filing_on(filings, day)
        if filing is not None:
            used[company] = filing
    key = tuple(sorted((company, filing.period) for company, filing in used.items()))
    if ctx.links is None or ctx.links.key != key:
        ctx.links = link(used, key)
    ages = Counter(day.year - f.period.year for f in used.values() if not f.financial)
    return ctx.links, ages


@dataclass(frozen=True)
class Signal:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    related: tuple[int, ...] = ()  # with a month's return


def group_ret(links: Links, company: int, returns: Mapping[int, float]) -> Signal:
    """第 8 點 (GROUP_RULE); ``returns`` has only the companies with one."""

    every = links.related(company)
    if not every:
        return Signal(None, "no_related")
    found = tuple(j for j in every if j in returns)
    if len(found) < MIN_RELATED:
        return Signal(None, "no_return", found)
    return Signal(math.fsum(returns[j] for j in found) / len(found), None, found)


# --- the context --------------------------------------------------------------------


@dataclass
class Context(r61.Context):
    """CE1's context without BU1's rows (its list is not in CH1's overlap),
    and the investee tables."""

    filings: dict[int, list[Filing]] = field(default_factory=dict)
    filing_checks: dict[str, int] = field(default_factory=dict)
    links: Links | None = None  # the last T's


def load(
    db: Path, members: Path, name_map: Path, start: date, end: date, raw_dir: Path
) -> Context:
    """Everything a segment reads, to ``end``; nothing after it is read."""

    seconds: dict[str, float] = {}

    def timed(key: str, run: Callable[[], Any]) -> Any:
        t0 = time.monotonic()
        try:
            return run()
        finally:
            seconds[key] = time.monotonic() - t0

    def panel_of() -> ex.Context:
        with r42.reduction_adjusted():
            base = ex.load_context(
                db, start, end, raw_dir, join_transfers=JOIN_TRANSFERS
            )
        base.announcements.clear()  # not used
        return base

    names = timed("names", lambda: Names(read_name_map(name_map)))
    base = timed("panel", panel_of)
    panel = base.market.panel
    moved = r61.moved_ids(panel)
    spans = {i: (s.dates[0], s.dates[-1]) for i, s in panel.series.items() if s.dates}
    filings, checks = timed(
        "investees", lambda: load_filings(db, end, names, moved, spans)
    )
    first = r61.window_of(r61.FIRST_SIGNAL)[0]
    patents, _checks = timed("patents", lambda: r61.load_patents(db, first, end, moved))
    io = timed("io", lambda: r49.read_io(db))
    groups = timed(
        "members",
        lambda: ms.build_context(base.market, ms.read_members(members, end)),
    )
    return Context(
        base, end, patents, io=io, sector_map=r49.read_map(), groups=groups,
        statuses=r15.load_statuses(db), load_seconds=seconds, filings=filings,
        filing_checks=checks,
    )  # fmt: skip


# --- the listed parts ---------------------------------------------------------------


_timed = r23._timed
_num, _labels, _cell = r55._num, r55._labels, r55._cell
taiex_days = r55.taiex_days
_summary = r55._summary
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
industries_of = r50.industries_of
_fillable = r50._fillable
_window_facts = r5._window_facts
_group_labels = r15._group_labels
_by_year = r61._by_year


def month_returns(
    ctx: Any, companies: Iterable[int], before: date | None, day: date
) -> dict[int, float]:
    """The month's return of the ``companies`` with one."""

    out = {}
    for iid in sorted(companies):
        item = ctx.panel.series.get(iid)
        value = None if item is None else r61.month_return(item, before, day)
        if value is not None:
            out[iid] = value
    return out


def ce1_names(ctx: Any, ends: list[date], day: date, ids: list[int]) -> set[int]:
    """CE1's list on T by ``round61_research``'s own functions."""

    spec = r61.HYPOTHESES[CE1]
    if not r61._started(ctx, spec, day):
        return set()
    tech = r61.technology_on(ctx, ends, day)
    before = r61.previous_end(ends, day)
    returns = month_returns(ctx, tech.counts, before, day)
    found = {i: r61.tech_ret(tech, i, returns).value for i in ids}
    values = {i: value for i, value in found.items() if value is not None}
    return set(r61.first_names(day, values, spec["top"]))


def industry_shares(
    names: list[int],
    related: Mapping[int, tuple[int, ...]],
    groups: Mapping[str, set[int]],
) -> dict[str, Any]:
    """SAME_INDUSTRY_RULE on one T; ``related`` with a month's return."""

    of: dict[int, set[str]] = defaultdict(set)
    for group_id, ids in groups.items():
        for iid in ids:
            of[iid].add(group_id)
    same, unknown = [], []
    for iid in names:
        others = related[iid]
        known = [j for j in others if j in of]
        if others:
            unknown.append(1.0 - len(known) / len(others))
        if iid in of and known:
            same.append(sum(bool(of[j] & of[iid]) for j in known) / len(known))
    return {
        "mean": statistics.fmean(same) if same else None,
        "names": len(same),
        "no_industry": sum(iid not in of for iid in names),
        "unknown": statistics.fmean(unknown) if unknown else None,
    }


def valued_facts(
    links: Links, found: Mapping[int, Signal], subset: list[int]
) -> dict[str, Any]:
    """LISTED_RULES["events"] of the valued names."""

    counts = Counter(min(len(found[i].related), 3) for i in subset)
    values = Counter(found[i].value for i in subset)
    sets = Counter(found[i].related for i in subset)
    groups = Counter(links.group[i] for i in subset)
    top = sum(n for _g, n in groups.most_common(TOP_GROUPS))
    return {
        "one": counts[1],
        "two": counts[2],
        "three": counts[3],
        "values": len(values),
        "largest_tie": max(values.values(), default=0),
        "largest_set": max(sets.values(), default=0),
        "siblings_only": sum(
            not links.direct(i) & set(found[i].related) for i in subset
        ),
        "top_groups": top / len(subset) if subset else None,
    }


# --- one segment ----------------------------------------------------------------------


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


def segment_ends(ends: list[date], segment: str) -> list[date]:
    """SEGMENT_RULE: the month ends of the segment."""

    first_day, last_day = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else max(first_day, FIRST_SIGNAL)
    return [d for d in ends if start <= d <= last_day]


def segment_window(
    sessions: list[date], ends: list[date], segment: str
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None."""

    found = segment_ends(ends, segment)
    if not found:
        return None
    first = r61._session_at(sessions, found[0]) + 1
    last = bisect_right(sessions, SEGMENTS[segment][1]) - 1
    return (first, last) if first <= last else None


def plan_ch1(ctx: Any, segment: str, last: int, keep_rows: bool = True) -> Plan:
    """CH1 on the segment's month ends: ``group_ret`` in T's population large
    first among the valued, 20, held to the next month end; the population
    and the sub-population on the same days; the listed parts."""

    spec = HYPOTHESES["CH1"]
    panel, sessions = ctx.panel, ctx.panel.sessions
    keys, top = tuple(spec["keys"]), spec["top"]
    ends = r61.month_ends(taiex_days(ctx), ctx.end)
    following = dict(zip(ends, ends[1:]))
    out = Plan()
    for day in segment_ends(ends, segment):
        at = r61._session_at(sessions, day)
        before = r61.previous_end(ends, day)
        links, ages = _timed(ctx, "links", lambda: links_on(ctx, day))
        members = lib.universe(panel, day, MIN_LOTS)
        ids = [item.instrument_id for item, _k in members]

        def signals():
            companies = {*ids, *(j for i in ids for j in links.related(i))}
            returns = month_returns(ctx, companies, before, day)
            return returns, {i: group_ret(links, i, returns) for i in ids}

        returns, found = _timed(ctx, RANK_KEY, signals)
        valued = [
            (r5.order_key({RANK_KEY: found[i].value}, keys, pr.tie_break(day, i)), i)
            for i in ids
            if found[i].value is not None
        ]
        valued.sort()
        subset = [i for _key, i in valued]
        names = subset[:top]
        out.events.append(
            {
                "signal_date": day.isoformat(),
                "names": len(names),
                # a T on the segment's last session is not bought
                "bought": at + 1 <= last,
                "fillable": _fillable(ctx, names, at + 1) if at + 1 <= last else None,
                **listed_event(
                    ctx, ends, at, day, members, links, ages, returns, found, subset,
                    names,
                ),
            }
        )  # fmt: skip
        if at + 1 > last:
            continue
        due = following.get(day)
        out.picks[at + 1] = names
        out.population[at + 1] = ids
        out.subset[at + 1] = subset
        out.dues[at + 1] = last + 1 if due is None else r61._session_at(sessions, due)
        if not keep_rows:
            continue
        for place, iid in enumerate(names, 1):
            values = {
                "group_ret": found[iid].value,
                "related": len(found[iid].related),
                "own_ret": returns.get(iid),
            }
            tie = pr.tie_break(day, iid)
            out.rows.append(r15._pick_row(ctx, day, place, iid, values, tie))
    return out


def listed_event(
    ctx, ends, at, day, members, links, ages, returns, found, subset, names
) -> dict[str, Any]:
    """The listed parts of one T; nothing here moves a pick."""

    ids = [item.instrument_id for item, _k in members]
    reasons = Counter(found[i].reason for i in ids)
    gone: Counter = Counter()
    for iid in ids:
        kind = r61.gone_kind(ctx, iid)
        if kind is not None:
            gone[kind] += 1
            gone[f"{kind}_missing"] += found[iid].value is None
    groups = ms.group_members(ctx.groups, day)[0]
    own = {i: returns[i] for i in ids if i in returns}
    others = {
        CE1: _timed(ctx, CE1, lambda: ce1_names(ctx, ends, day, ids)),
        BL1: _timed(ctx, BL1, lambda: r61.bl1_names(ctx, at, day)),
        L4: _timed(ctx, L4, lambda: r61.l4_names(ctx, day, members)),
        M1: _timed(ctx, M1, lambda: r61.m1_names(ctx, at, day)),
        BX3: _timed(ctx, BX3, lambda: r61.bx3_names(ctx, day, members, groups)),
        OWN: set(r61.first_names(day, own, OTHER_TOP)),
    }
    related = {i: found[i].related for i in subset}
    pairs = [(found[i].value, returns[i]) for i in subset if i in returns]
    mine = Counter(links.group[i] for i in names)
    return {
        "members": len(ids),
        **{key: reasons[key] for key in MISSING_ORDER},
        "valued": len(subset),
        **valued_facts(links, found, subset),
        "ages": {str(k): ages[k] for k in range(MAX_YEARS + 1)},
        "names_one": sum(len(found[i].related) == 1 for i in names),
        "groups": len(mine),
        "group_most": max(mine.values(), default=0),
        "gone": {k: gone[k] for key in GONE_KEYS for k in (key, f"{key}_missing")},
        "industries": industries_of(ctx, day, names),
        "same_industry": industry_shares(names, related, groups),
        "same_industry_valued": industry_shares(subset, related, groups)["mean"],
        "overlap": {n: overlap_share(names, others[n]) for n in OVERLAPS},
        "spearman": lib.spearman([a for a, _b in pairs], [b for _a, b in pairs]),
        "spearman_n": len(pairs),
    }


def _listed(events: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "events": events,
        "gone": r61.gone_by_year(events),
        "overlap": {
            name: {
                **overlap_summary(_by_year(events, lambda e: e["overlap"][name])),
                "apart": sum(e["overlap"][name] is None for e in events),
            }
            for name in OVERLAPS
        },
        "spearman": _summary(_by_year(events, lambda e: e["spearman"])),
        "same_industry": {
            **_summary(_by_year(events, lambda e: e["same_industry"]["mean"])),
            "unknown": _summary(
                _by_year(events, lambda e: e["same_industry"]["unknown"])
            )["mean"],
        },
    }


def invested_estimate(events: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only)."""

    top = HYPOTHESES["CH1"]["top"]
    values = [e["fillable"] / top for e in events if e["names"] and e["bought"]]
    return statistics.fmean(values) if values else None


# --- the registration's numbers -------------------------------------------------------


def segment_days(days: list[date], segment: str) -> int:
    """登記段「分段與檔數」's 交易日: the exploration from the first T, a later
    segment from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in days)


def overlap_versions() -> dict[str, list]:
    """Each overlap's (module, version) now against OVERLAP_TOOLS."""

    modules = {CE1: r61, BL1: r49, L4: r11, M1: ms, BX3: r58}
    return {
        name: [module, modules[name].VERSION, version]
        for name, (module, version) in OVERLAP_TOOLS.items()
        if modules[name].VERSION != version
    }


def year_row(events: list[dict[str, Any]]) -> dict[str, Any]:
    """REGISTERED_KEYS of one year's T: ``median_low`` as the counting script."""

    def middle(key: str) -> int:
        return statistics.median_low([e[key] for e in events])

    def mean(key: str) -> float | None:
        values = [e[key] for e in events if e[key] is not None]
        return statistics.fmean(values) if values else None

    valued = [e["valued"] for e in events]
    return {
        "events": len(events),
        "members": middle("members"),
        "valued": middle("valued"),
        "least": min(valued),
        "most": max(valued),
        **{key: middle(key) for key in ("one", "two", "three")},
        "tie": max(e["largest_set"] for e in events),
        "top_groups": mean("top_groups"),
        "same_industry": mean("same_industry_valued"),
    }


def questions(
    events: list[dict[str, Any]],
    segment: str,
    taiex: list[date],
    sessions: list[date],
    checks: Mapping[str, int],
) -> dict[str, Any]:
    """The cases to ask about before the exploration, one segment against the
    registration's tables."""

    end = SEGMENTS[segment][1]
    days = [segment_days(taiex, segment), REGISTERED_DAYS[segment]]
    found = [e["signal_date"] for e in events]
    count, first, last = REGISTERED_EVENTS[segment]
    mine = [len(found), found[0] if found else None, found[-1] if found else None]
    theirs = [count, first.isoformat(), last.isoformat()]
    by_sessions = segment_ends(r61.month_ends(sessions, end), segment)
    differs = sorted({d.isoformat() for d in by_sessions} ^ set(found))
    years: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        years[int(e["signal_date"][:4])].append(e)
    rows, off = [], []
    for year, part in sorted(years.items()):
        registered = REGISTERED_YEARS.get(year)
        if registered is None:
            continue
        got = year_row(part)
        rows.append(
            {"year": year, "mine": [got[key] for key in REGISTERED_KEYS],
             "registered": list(registered)}
        )  # fmt: skip
        theirs_valued = registered[REGISTERED_KEYS.index("valued")]
        if abs(got["valued"] - theirs_valued) > theirs_valued * REGISTERED_SHARE:
            off.append([year, got["valued"], theirs_valued])
    few = [[e["signal_date"], e["valued"]] for e in events if e["valued"] < FEW_NAMES]
    data = {key: checks[key] for key in ASKED_CHECKS if checks.get(key)}
    if checks.get("over_pair", 0) > REGISTERED_PAIRS_OVER_1:
        data["over_pair"] = checks["over_pair"]
    versions = overlap_versions()
    return {
        "days": days,
        "session_days": segment_days(sessions, segment),
        "events": [mine, theirs],
        "sessions_differ": differs,
        "rows": rows,
        "off": off,
        "few": few,
        "data": data,
        "versions": versions,
        "ask": bool(
            days[0] != days[1] or mine != theirs or differs or off or few or data
            or versions
        ),
    }  # fmt: skip


# --- the account and the verdict --------------------------------------------------------


def engines(ctx: Any, planned: Plan, first: int, last: int) -> tuple:
    """(CH1 ``top`` 20, the population, the sub-population 1/n each)."""

    top = HYPOTHESES["CH1"]["top"]
    return tuple(
        ex.simulate_events(names, planned.dues, ctx.quote, first, last, size)
        for names, size in (
            (planned.picks, top),
            (planned.population, None),
            (planned.subset, None),
        )
    )


def _prerequisites(db: Path, result, segment: str, sessions, first, last) -> bool:
    days, need = last - first + 1, MIN_SEGMENT_DAYS[segment]
    delisted = ex.delisted_count(db, sessions[first], sessions[last])
    ok = days >= need and delisted > 0
    result["prerequisites"] = {
        "days": days,
        "min_days": need,
        "delisted": delisted,
        "ok": ok,
    }
    if not ok:
        result["reason"] = "segment_too_short" if days < need else "no_delisted"
    return ok


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """CH1 on one segment: its numbers, verdict and private parts."""

    sessions = ctx.panel.sessions
    result: dict[str, Any] = {
        "hypothesis": name,
        "engine": HYPOTHESES[name]["engine"],
        "segment": segment,
        "verdict": None if segment == USED else ex.UNDECIDED,
        "reason": None,
        "window": {"days": 0},
        "prerequisites": None,
    }
    ends = r61.month_ends(taiex_days(ctx), ctx.end)
    window = segment_window(sessions, ends, segment)
    if window is None:
        result["reason"] = "no_sessions"
        return result
    first, last = window
    result["window"] = _window_facts(sessions, window)
    if segment != USED and not coverage_only:
        if not _prerequisites(db, result, segment, sessions, first, last):
            return result
    ctx.seconds.clear()
    started = time.monotonic()
    planned = plan_ch1(ctx, segment, last, keep_rows=not coverage_only)
    result["window"]["event_days"] = len(planned.events)
    result["window"]["signal_days"] = sum(bool(e["names"]) for e in planned.events)
    result["window"]["bought_days"] = len(planned.picks)
    result.update(_listed(planned.events))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["invested"] = invested_estimate(planned.events)
        return result
    mine, population, subset = engines(ctx, planned, first, last)
    returns, others, subs = (
        pr.daily_returns(s.equity) for s in (mine, population, subset)
    )
    taiex = ex._taiex(ctx.panel, first, last)
    result["excess"] = {
        POPULATION: pr.excess_metrics([a - b for a, b in zip(returns, others)]),
        SUBSET: pr.excess_metrics([a - b for a, b in zip(returns, subs)]),
        TAIEX: pr.excess_metrics(
            [a - b for a, b in zip(returns, taiex) if b is not None]
        ),
    }
    absolute = statistics.fmean(returns) if returns else None
    result["absolute"] = {"days": len(returns), "mean": absolute}
    result["curves"] = {
        key: pr.curve_metrics(values, sim.invested, ex._turnover(sim))
        for key, values, sim in (
            (name, returns, mine),
            (POPULATION, others, population),
            (SUBSET, subs, subset),
        )
    }
    result["curves"][TAIEX] = pr.curve_metrics(
        [v for v in taiex if v is not None], [1.0], [0.0]
    )
    result["win"] = ex.win_rate(mine)
    result["counts"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    result["invested"] = statistics.fmean(mine.invested) if mine.invested else None
    if segment != USED:
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment,
            last - first + 1,
            True,
            result["excess"][POPULATION],
            absolute,
            min_t,
        )
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (mine.equity, population.equity, subset.equity)
    result["_positions"] = mine.positions
    result["_rows"] = planned.rows
    return result


# --- output -----------------------------------------------------------------------


SEGMENT_NAMES = ex.SEGMENT_NAMES
_pct, _t = ex._pct, ex._t
threshold = r5.threshold
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
_excess_line = r15._excess_line
_industry_cell = r50._industry_cell
table_lines = r61.table_lines
_write_json = r61._write_json
_joined_text = r61._joined_text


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
    counts = table_lines(
        ["T", "母體", *(REASON_NAMES[k] for k in MISSING_ORDER), "有值", "1 家", "2 家",
         "3 家以上", "不同的值", "最大一組同值", "集合相同的最大一組", "只靠兄弟",
         "前 5 個集團", "用到的表：年份差 0／1／2"],
        (
            [e["signal_date"], e["members"], *(e[k] for k in MISSING_ORDER), e["valued"],
             e["one"], e["two"], e["three"], e["values"], e["largest_tie"],
             e["largest_set"], e["siblings_only"], _pct(e["top_groups"], 1),
             "／".join(f"{n:,}" for n in e["ages"].values())]
            for e in events
        ),
    )  # fmt: skip
    names = table_lines(
        ["T", "產業（前 3）", "未知", "名單", "只有 1 家", "集團數", "同集團最多",
         "T+1 買得到", "同產業", "無產業的關係企業", "自己無產業",
         *(f"和 {OVERLAP_NAMES[n]} 的重疊" for n in OVERLAPS), "Spearman（檔數）"],
        (
            [e["signal_date"], _industry_cell(e["industries"], labels),
             e["industries"]["unknown"], e["names"], e["names_one"], e["groups"],
             e["group_most"], e["fillable"] if e["bought"] else "段外",
             _pct(e["same_industry"]["mean"], 1), _pct(e["same_industry"]["unknown"], 1),
             e["same_industry"]["no_industry"],
             *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
             f"{_num(e['spearman'])}（{e['spearman_n']:,}）"]
            for e in events
        ),
        2,
    )  # fmt: skip
    return [*counts, "", *names]


def listed_lines(result: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """The listed parts (no return after T)."""

    overlap = result.get("overlap") or {}
    rho, same = result.get("spearman") or {}, result.get("same_industry") or {}
    notes = ("events", "groups", "industries", "same_industry", "overlaps", "spearman")
    gone_head = [f"{GONE_NAMES[k]}{x}" for k in GONE_KEYS for x in ("", "（缺值）")]
    return [
        "## 每個 T（只列出、不判定）",
        "",
        *(f"- {OVERLAP_NOTE[key]}。" for key in notes),
        "",
        *event_lines(result.get("events") or [], labels),
        "",
        "各 T 平均：",
        "",
        *table_lines(
            ["項目", "計入的 T", "平均", "不計入的 T"],
            [
                *(
                    [f"和 {OVERLAP_NAMES[n]} 的重疊", part.get("days", 0),
                     _pct(part.get("mean"), 1), part.get("apart", 0)]
                    for n in OVERLAPS
                    for part in [overlap.get(n) or {}]
                ),
                ["`group_ret` 和自己當月報酬的 Spearman", rho.get("days", 0),
                 _num(rho.get("mean")), None],
                ["關係企業和自己同產業", same.get("days", 0), _pct(same.get("mean"), 1),
                 None],
                ["無產業的關係企業", same.get("days", 0), _pct(same.get("unknown"), 1),
                 None],
            ],
        ),
        "",
        "## 依年的下市、轉板股（只列出、不判定）",
        "",
        OVERLAP_NOTE["gone"] + "。",
        "",
        *table_lines(
            ["年", "T", "母體檔次", "有排序變數的檔次", *gone_head],
            ([year, *row.values()] for year, row in (result.get("gone") or {}).items()),
        ),
        "",
    ]  # fmt: skip


def _head_lines(result: dict[str, Any], header: dict[str, Any]) -> list[str]:
    name = result["hypothesis"]
    spec, window = HYPOTHESES[name], result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    lines = [
        f"# {name} {SEGMENT_NAMES[result['segment']]}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['literature']}",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一個月底",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：第一個 T {window.get('first_signal', '—')}，有淨值的交易日 "
        f"{window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；T {window.get('event_days', 0)} 個、有名單的 "
        f"{window.get('signal_days', 0)} 個、段內買進的 {window.get('bought_days', 0)} 個",
        f"- 退化：{DEGENERATE[name]}",
        f"- 限制：{LIMITS[name]}",
    ]
    need = result.get("prerequisites")
    if need:
        lines.append(
            f"- 先決條件：段長 {need['days']}／下限 {need['min_days']} 日；"
            f"段內已下市公司 {need['delisted']} 檔"
        )
    if result["segment"] == VALIDATION:
        lines.append(_watch_line(result.get("min_t", VALIDATION_MIN_T)))
    if result["segment"] == USED:
        lines.append(f"- 成員表只到 {ms.MEMBERS_LAST}，之後的 T 用最後一份")
    return [
        *lines,
        f"- 副本：最新交易日 {header['copy']['latest']}，alembic `{header['copy']['alembic']}`",
        f"- 重現：`{header['command']}`",
        "",
    ]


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
        ]
        labels = {name: name, POPULATION: "母體（基準）", SUBSET: "子母體（只列出）",
                  TAIEX: "加權指數（價格指數）"}  # fmt: skip
        rows = []
        for key in (TAIEX, name, POPULATION, SUBSET):
            c = result["curves"][key]
            held = (
                [None, None]
                if key == TAIEX
                else [_pct(c.get("invested"), 1), lib.num(c.get("turnover"), 1)]
            )
            rows.append(
                [labels[key], c["days"], _pct(c.get("annual")), _pct(c.get("volatility")),
                 _pct(c.get("max_drawdown")), *held]
            )  # fmt: skip
        w, counts = result["win"], result["counts"][name]
        head = [
            "組合",
            "日數",
            "年化報酬",
            "年化波動",
            "最大回撤",
            "平均投入",
            "年化換手",
        ]
        lines += [
            *table_lines(head, rows),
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
    return "\n".join(lines + listed_lines(result, _labels(header)))


def write_hypothesis(out: Path, result: dict[str, Any], header: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    spec = HYPOTHESES[result["hypothesis"]]
    named = ("tool", "version", "design", "definitions_sha256")
    texts = ("label", "direction")
    _write_json(
        out / "tables.json",
        {
            **{key: header[key] for key in named},
            **{key: spec[key] for key in texts},
            "parameters": {k: v for k, v in spec.items() if k not in texts},
            **result,
        },
    )
    (out / "summary.md").write_text(
        portfolio_markdown(result, header), encoding="utf-8"
    )
    if "_dates" in result:
        _write_portfolio(out, result, header["_panel"])


def _write_portfolio(out: Path, result: dict[str, Any], panel: lib.Panel) -> None:
    name = result["hypothesis"]
    (out / "README.md").write_text(
        f"# {name} 的輸出\n\n{OVERLAP_NOTE['private']}。\n", encoding="utf-8"
    )
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, SUBSET, "taiex_close"])
        for day, *values in zip(result["_dates"], *result["_equity"]):
            writer.writerow(
                [day.isoformat(), *(f"{v:.8f}" for v in values),
                 panel.index_close.get(day)]
            )  # fmt: skip
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PICK_FIELDS))
        writer.writeheader()
        writer.writerows(result["_rows"])
    sessions = panel.sessions

    def day_of(s: int | None) -> str:
        return "" if s is None or s >= len(sessions) else sessions[s].isoformat()

    with (out / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(PORTFOLIO_TRADE_FIELDS)
        for p in result["_positions"]:
            exchange, symbol, _ = panel.symbols.get(p.instrument_id, ("", "", ""))
            writer.writerow(
                [p.account, exchange, symbol, day_of(p.bought), day_of(p.due),
                 day_of(p.sold), p.how, f"{p.cost:.10f}",
                 "" if p.proceeds is None else f"{p.proceeds:.10f}"]
            )  # fmt: skip


def _row(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's row: the engine's excess and the listed parts."""

    with_list = [e["names"] for e in result.get("events") or [] if e["names"]]
    overlap = result.get("overlap") or {}
    return {
        "engine": result["engine"],
        **r5._row(result),
        "window": result.get("window"),
        "subset_excess": (result.get("excess") or {}).get(SUBSET),
        "invested": result.get("invested"),
        "unsold_share": result.get("unsold_share"),
        "overlaps": {
            name: {
                k: (overlap.get(name) or {}).get(k) for k in ("days", "mean", "apart")
            }
            for name in OVERLAPS
        },
        "spearman": {
            k: (result.get("spearman") or {}).get(k) for k in ("days", "mean")
        },
        "names": statistics.fmean(with_list) if with_list else None,
    }


def _overview_line(name: str, row: dict[str, Any], judged: bool) -> str:
    e, x = row.get("excess") or {}, row.get("taiex_excess") or {}
    verdict = (row["verdict"] or "—") if judged else "只列出"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {HYPOTHESES[name]['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} |"
    )


def _listed_overview(name: str, row: dict[str, Any]) -> list[str]:
    lines = []
    sub, rho = row.get("subset_excess") or {}, row.get("spearman") or {}
    if sub:
        lines.append(
            f"- {name} 對子母體的超額：日均 {_pct(sub.get('mean'), 3)}、t {_t(sub.get('t'))}"
        )
    if row.get("names") is not None:
        lines.append(f"- {name} 每次調倉的名單檔數：平均 {lib.num(row['names'], 1)}")
    for other, part in (row.get("overlaps") or {}).items():
        if part.get("days"):
            lines.append(
                f"- {name} 和 {OVERLAP_NAMES[other]} 的重疊：平均 {_pct(part['mean'], 1)}"
                f"（{part['days']:,} 個 T，不計入 {part.get('apart', 0):,} 個）"
            )
    if rho.get("days"):
        lines.append(
            f"- {name} 的 `group_ret` 和自己當月報酬的 Spearman：平均 {_num(rho['mean'])}"
            f"（{rho['days']:,} 個 T）"
        )
    if row.get("invested") is not None:
        lines.append(
            f"- {name} 的平均投入比例 {_pct(row['invested'], 1)}、期末未賣的比例 "
            f"{_pct(row.get('unsold_share'), 1)}"
        )
    return lines


def overview_markdown(report: dict[str, Any], sha256: str) -> str:
    segment = report["segment"]
    lines = [
        f"explore.json 的 sha256：`{sha256}`",
        "",
        f"# 新策略探索 第 {report['round']} 輪 {SEGMENT_NAMES[segment]}"
        f"（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['literature']}",
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第六十四輪：CH1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：X7 的事件日帳戶（`explore_research.simulate_events`），事件日是每個日曆月的最後一個 "
        "TAIEX 交易日；日數是有淨值的交易日",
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
        source = report["exploration"]
        lines += [
            _watch_line(report["min_t"]),
            f"- 探索段報告：{source['url']}（sha256 `{source['sha256']}`）",
        ]
    head = [
        "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    rows = report["hypotheses"]
    lines += ["", "## 判定", "", *head]
    lines += [_overview_line(name, row, judged=True) for name, row in rows.items()]
    listed = [
        line for name, row in rows.items() for line in _listed_overview(name, row)
    ]
    if listed:
        lines += ["", "只列出、不判定：", "", *listed]
    if report.get("used"):
        lines += ["", "## 已用段（驗證通過的假設，只列出、不判定）", "", *head]
        lines += [
            _overview_line(name, row, judged=False)
            for name, row in report["used"].items()
        ]
    lines += ["", "數字、只列出的指標與檔數見 `<代號>/summary.md`。", ""]
    return "\n".join(lines)


COVERAGE_NOTES = (
    "- 只數檔數、日期與計數；當月報酬是訊號的輸入，照算；不跑模擬、不算 T 之後的報酬",
    f"- CH1：{DEGENERATE['CH1']}",
    "- 平均投入比例是不模擬的估計：每個 T 的名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均",
    "- 和登記段對照：段內交易日數研究 DB 的 TAIEX 日期，探索段從 2014-04-30、驗證段從 2020-01-02 數到段末；"
    "本工具有淨值的交易日從第一個 T 的下一個交易日起，是口徑差；T 另以日線的交易日（`Panel.sessions`）數一次，"
    "列出兩邊不同的日子",
    "- 每年那張表的口徑差：登記段的母體與關係企業是近似（往前 20 個交易日都有列；工具取這一檔自己的最近 20 根，"
    "關係企業要有月報酬）；登記段沒有接轉板、20% 沒有四捨五入；登記段 2024 年數到 9 月（9 個 T），"
    "工具的驗證段只到 8 月（8 個）；同產業登記段用 `instruments.industry`，工具用 #779 成員表；"
    "中位數同登記段取 `median_low`，最大一組比的是關係企業集合完全相同的檔數",
    "- 探索段前先提問的情況，出現任一種就在工具單提問、不跑探索段：段內交易日數或 T（數目、第一個與最後一個）"
    "和登記段不同、兩種日曆數的 T 不同；任一年的有值檔數中位數差超過 10%；任一個 T 的有值檔數不足 20；"
    "資料的檢查有非預期的值；重疊用的模組版本不是第 1 版",
)


def _year_cells(values: list[Any]) -> list[Any]:
    shares = {REGISTERED_KEYS.index(k) for k in ("top_groups", "same_industry")}
    return [_pct(v, 0) if k in shares else v for k, v in enumerate(values)]


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = part["hypotheses"]["CH1"].get("questions")
        if not q:
            continue
        days, (mine, theirs) = q["days"], q["events"]
        lines += [
            f"### {SEGMENT_NAMES[segment]}（要提問：{_cell(q['ask'])}）",
            "",
            *table_lines(
                ["項目", "本工具", "登記段", "不同"],
                [
                    ["段內交易日（TAIEX）", *days, days[0] != days[1]],
                    ["日線的交易日（並列）", q["session_days"], None, None],
                    ["T 的數目", mine[0], theirs[0], mine[0] != theirs[0]],
                    ["第一個 T", mine[1], theirs[1], mine[1] != theirs[1]],
                    ["最後一個 T", mine[2], theirs[2], mine[2] != theirs[2]],
                ],
            ),
            "",
            *table_lines(
                ["年", "來源", *(YEAR_NAMES[k] for k in REGISTERED_KEYS)],
                (
                    [str(row["year"]), label, *_year_cells(row[key])]
                    for row in q["rows"]
                    for label, key in (("本工具", "mine"), ("登記段", "registered"))
                ),
                2,
            ),
            "",
            f"- 兩種日曆數的 T 不同的日子：{_joined_text(q['sessions_differ'])}",
            "- 有值檔數的中位數差超過 10% 的年："
            + _joined_text(f"{y}（{n}，登記 {r}）" for y, n, r in q["off"]),
            "- 有值檔數不足 20 的 T："
            + _joined_text(f"{d}（{n} 檔）" for d, n in q["few"]),
            "- 資料的檢查有非預期值的項："
            + _joined_text(f"{CHECK_NAMES[k]} {n:,}" for k, n in q["data"].items()),
            "- 重疊用的模組版本不同的："
            + _joined_text(
                f"{k}（`{v[0]}` 第 {v[1]} 版，定的是第 {v[2]} 版）"
                for k, v in q["versions"].items()
            ),
            "",
        ]
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 CH1 資料覆蓋（"
        + "、".join(SEGMENT_NAMES[segment] for segment in body["segments"])
        + "，不含 T 之後的報酬）",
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
        row = part["hypotheses"]["CH1"]
        window, seconds = row["window"] or {}, row.get("seconds") or {}
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀到 {part['read_until']}；第一個 T "
            f"{window.get('first_signal', '—')}，有淨值的交易日 {window.get('days', 0):,} 日，"
            f"段內買進的 T {window.get('bought_days', 0):,} 個）",
            "",
            f"- 載入 {part['load_seconds']:.0f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in part["load_seconds_parts"].items())
            + f"），到這裡的峰值記憶體 {lib.num(part['peak_memory_gb'], 2)} GB，"
            f"日線 {part['bars']:,} 根",
            f"- 名單與另列 {seconds.get('plan', 0.0):.1f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in seconds.items() if k != "plan")
            + "）",
            f"- 平均投入比例的估計 {_pct(row.get('invested'), 1)}",
            *r61.adjust_lines(part["adjusted"]),
            "",
            *table_lines(
                ["資料的檢查（公告日到段末的表）", "數"],
                ([CHECK_NAMES[k], part["checks"].get(k, 0)] for k in CHECK_NAMES),
            ),
            "",
            *listed_lines(row, labels),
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


def _finish(out: Path, report: dict[str, Any], started: float) -> str:
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = r61._peak_memory_gb()
    path = out / "explore.json"
    _write_json(path, report)
    sha256 = ex.file_sha256(path)
    (out / "explore.md").write_text(overview_markdown(report, sha256), encoding="utf-8")
    return sha256


@dataclass(frozen=True)
class Inputs:
    """What a run reads."""

    db: Path
    members: Path
    name_map: Path

    def load(self, segment: str, out: Path) -> Context:
        end = SEGMENTS[segment][1]
        return load(
            self.db, self.members, self.name_map, LOAD_FROM, end, out / RAW_DIR_NAME
        )


def run_coverage(
    inputs: Inputs,
    out: Path,
    segment: str,
    command: str = "",
    progress: Callable[[str], None] = r61._silent,
) -> dict[str, Any]:
    """``--coverage-only``: the counts of ``segment``, loaded to its last day;
    no ledger, no gate."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    ctx = inputs.load(segment, out)
    loaded = time.monotonic() - started
    progress(f"{segment} loaded ({loaded:.1f}s)")
    end = SEGMENTS[segment][1]
    part: dict[str, Any] = {
        "read_until": end.isoformat(),
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
        "adjusted": r61.adjust_facts(ctx),
        "checks": ctx.filing_checks,
        "hypotheses": {},
    }
    for name in HYPOTHESES:
        result = run_portfolio(ctx, inputs.db, name, segment, coverage_only=True)
        result["questions"] = questions(
            result.get("events") or [], segment, taiex_days(ctx), ctx.panel.sessions,
            ctx.filing_checks,
        )  # fmt: skip
        part["hypotheses"][name] = {key: result.get(key) for key in COVERAGE_KEYS}
        seconds = (result.get("seconds") or {}).get("plan", 0.0)
        progress(f"{name} {segment} coverage ({seconds:.1f}s)")
    part["peak_memory_gb"] = r61._peak_memory_gb()
    body = {
        **_header(inputs.db, segment, command, end),
        "coverage_only": True,
        "labels": _group_labels(ctx.groups),
        "segments": {segment: part},
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": r61._peak_memory_gb(),
    }
    _write_json(out / "coverage.json", body)
    (out / "coverage.md").write_text(coverage_markdown(body), encoding="utf-8")
    return {"out": str(out.resolve()), "coverage_only": True}


def _headed(ctx: Context, header: dict[str, Any]) -> dict[str, Any]:
    return {**header, "_panel": ctx.panel, "_labels": _group_labels(ctx.groups)}


def run_exploration(
    inputs: Inputs,
    out: Path,
    names: list[str] | tuple[str, ...],
    command: str = "",
    progress: Callable[[str], None] = r61._silent,
) -> dict[str, Any]:
    """``names`` on the exploration segment; nothing after its end read."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    db, end = inputs.db, SEGMENTS[EXPLORATION][1]
    ctx = inputs.load(EXPLORATION, out)
    header = _headed(ctx, _header(db, EXPLORATION, command, end))
    report = {**header, "min_t": MIN_T, "selected": list(names), "hypotheses": {}}
    for name in names:
        t0 = time.monotonic()
        result = run_portfolio(ctx, db, name, EXPLORATION)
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
    return r61._line(out, EXPLORATION, sha256, report)


def run_validation(
    inputs: Inputs,
    out: Path,
    names: list[str],
    source: dict[str, str],
    command: str = "",
    progress: Callable[[str], None] = r61._silent,
) -> dict[str, Any]:
    """``names`` on the validation segment, once: the ledger first, then the data."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    db, sha = inputs.db, definitions_sha256()
    ledger, commit = ex.ledger_path(db), ex.tool_commit()
    mine = [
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
            "definitions_sha256": sha,
        }
        for name in names
    ]
    entries = [*ex.read_ledger(ledger), *mine]
    ex.write_ledger(ledger, entries)  # before any validation data is read
    ctx = inputs.load(VALIDATION, out)
    header = _headed(ctx, _header(db, VALIDATION, command, SEGMENTS[VALIDATION][1]))
    min_t = VALIDATION_MIN_T
    report = {**header, "min_t": min_t, "exploration": source, "hypotheses": {}}
    result: dict[str, Any] = {}
    for name in names:
        result = run_portfolio(ctx, db, name, VALIDATION, min_t=min_t)
        write_hypothesis(out / name, result, header)
        report["hypotheses"][name] = _row(result)
        progress(f"{name}: {result['verdict']}")
    for entry in mine:
        entry["status"] = "finished"
        entry["finished_at"] = ex._now()
        entry["verdict"] = report["hypotheses"][entry["hypothesis"]]["verdict"]
    ex.write_ledger(ledger, entries)
    passed = [n for n in names if report["hypotheses"][n]["verdict"] == ex.PASSED]
    if passed:  # the used segment only for the passed ones
        # Let the validation's panel go before the used one is loaded, so only
        # one panel is held at a time (PR #905 review 7053124013).
        for kept in (header, report):
            kept.pop("_panel", None)
        del ctx, result
        gc.collect()
        ctx = inputs.load(USED, out)
        header = _headed(ctx, header)
        report["used"] = {}
        for name in passed:
            result = run_portfolio(ctx, db, name, USED)
            write_hypothesis(out / name / USED, result, header)
            report["used"][name] = _row(result)
    sha256 = _finish(out, report, started)
    ex.write_ledger(out / "ledger-entries.json", mine)
    return r61._line(out, VALIDATION, sha256, report)


def table_problems(db: Path) -> list[str]:
    """Every run needs ``xbrl_investees`` with the columns read: without it
    every ``group_ret`` would be missing, not a run of the registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第六十四輪 CH1 的假設」)"
    if not r23.has_table(db, INVESTEE_TABLE):
        return [f"{db} has no {INVESTEE_TABLE} table {where}"]
    found = r50.columns_of(db, INVESTEE_TABLE)
    return [
        f"{db}: the {INVESTEE_TABLE} table has no {column} column {where}"
        for column in INVESTEE_COLUMNS
        if column not in found
    ]


def data_problems(inputs: Inputs) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table, the
    name map, the investee table, and the tables of CE1's and BL1's lists."""

    db = inputs.db
    problems = [
        *ms.members_problems(inputs.members),
        *name_map_problems(inputs.name_map),
        *table_problems(db),
        *r61.table_problems(db),
        *r49.map_problems(),
    ]
    return problems or r49.io_problems(db)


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
    parser.add_argument(
        "--name-map",
        help="the registered name map (default: patent_gazette/name_map.json beside "
        "the DB); another sha256 is refused",
    )
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="counts of dates, names and missing values of --segment, no return "
        "after T, no ledger",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): CH1; each runs "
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
    exploring = args.segment == EXPLORATION
    if (exploring or args.coverage_only) and any(gate):
        parser.error(
            "--exploration-* go with --segment validation only, not --coverage-only"
        )
    if args.hypotheses is not None and (not exploring or args.coverage_only):
        parser.error(
            "--hypotheses goes with --segment exploration only, not --coverage-only"
        )
    db, out = Path(args.db), Path(args.out)
    inputs = Inputs(
        db,
        Path(args.members) if args.members else ms.members_path(db),
        Path(args.name_map) if args.name_map else name_map_path(db),
    )
    problems = list(er.refusals(db, args.min_free_gb))
    names: list[str] = []
    if exploring and not args.coverage_only:
        chosen, names = ex.exploration_problems(
            db, args.hypotheses, HYPOTHESES, VERSION
        )
        problems += chosen
    if not exploring and not args.coverage_only and not problems:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
    problems = problems or data_problems(inputs)
    if problems:
        return r61._refuse(problems)
    command = f"python tools/research/{TOOL}.py " + " ".join(argv)

    def progress(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    def run() -> dict[str, Any]:
        if args.coverage_only:
            return run_coverage(inputs, out, args.segment, command, progress)
        if exploring:
            return run_exploration(inputs, out, names, command, progress)
        source = {
            "sha256": args.exploration_sha256.strip().lower(),
            "url": args.exploration_url,
        }
        return run_validation(inputs, out, names, source, command, progress)

    line = r61.guarded(out, run)
    if line is None:
        return 1
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
