"""Round 61 of the new-strategy exploration: CE1 (#1783).

docs/spec/evidence.md 第六十一輪：CE1 and 第六十一輪實作釋義: the hypothesis was
registered (commit ``daa5d781``, #1779, decision 7969526451) before anyone ran
a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is in no other tool's ``HYPOTHESES``: their ``definitions_sha256`` hash the
whole table, so adding it would make the validation refuse the exploration
reports already run.  CE1 is one account (``explore_research.simulate_events``,
X7's event-day account, ``top`` 20) on the last TAIEX session of every
calendar month.  The population, the loading (``join_transfers`` on, the
capital reductions adjusted), ``explore_judge``, the lists of the overlap (M1,
BL1, L4, BU1, BX3's order value), the industries, the statuses, the gate and
the ledgers are imported.  New here are only the month ends, the reading of
the US patents, the technology vectors, the similarity, the month's return,
``tech_ret`` and the listed parts.

Each month end T (≥ 2013-06-28, after its close):

- S_i: company i's utility patents granted in the five calendar years before
  June's year by CPC subclass, one patent one class (the smallest
  ``sequence``); renewed on June's T, used to next May's;
- TECH_ij: the cosine of S_i and S_j, j ≠ i, no floor;
- r_j: the adjusted close of T over the one of the month end before, both
  days with a non-suspended bar;
- tech_ret_i = Σ TECH_ij·r_j ÷ Σ TECH_ij over the j with an r_j, missing
  under 5 of them; large first, ties by sha256(<T>:<instrument_id>); the
  first 20, 1/20 of T+1's cash each, held to the next month end's close.

``explore_judge`` judges with t ≥ 2 on the exploration and the fixed
Bonferroni t ≥ 3.513 (113 hypotheses) on the validation.  Before the used
segment is loaded the validation's panel is let go.  ``--coverage-only``
writes the counts of ``--segment``, no return after T.
``picks.csv`` and ``trades.csv`` name companies and stay in the local output
folder, a README beside them says so.
"""

from __future__ import annotations

import argparse
import ast
import csv
import gc
import hashlib
import inspect
import json
import math
import statistics
import sys
import time
import traceback
from bisect import bisect_left, bisect_right
from calendar import monthrange
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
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
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round49_research as r49  # noqa: E402
import round50_research as r50  # noqa: E402
import round55_research as r55  # noqa: E402
import round58_research as r58  # noqa: E402

VERSION = 1
DESIGN = "1783"
TOOL = "round61_research"
REGISTRATION_COMMIT = "daa5d781"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1779#issuecomment-7969526451"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (SEGMENTS): the event days are the month ends T inside "
    "the segment (the exploration's from FIRST_SIGNAL), none taken from the "
    "session before it; equity from the session after the first T; a T on the "
    "segment's last session is listed, its list is not bought; each segment "
    "simulated on its own, reading the bars, the patents, the overlap's rows and "
    "the member snapshots to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第六十一輪: 1 − Φ(z) = 0.025 ÷ 113, z = 3.5134, 3.513 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.513
ROUND = 61
ROUND_SIZE = 1
CUMULATIVE = 113  # the 112 of round 60's paragraph and CE1
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context, join_transfers), the US patents granted "
    "from the first window to the last day, BU1's patent and Q4 rows, BL1's io "
    "tables, the member snapshots to the last day, the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH

# 第 12 點 and evidence.md 開頭「還原」「轉板」
JOIN_TRANSFERS = True
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context(join_transfers=True) under "
    "round42_research.reduction_adjusted (portfolio_research.load_market with "
    "capital_reduction): the dividends, the capital reduction and par value "
    "change stops; the month's return and the equity on the same prices"
)
JOIN_RULE = (
    "a joined transfer (research_report.transfer_pairs) is one company under the "
    "new id on every day: the patents of both ids (own or a subsidiary's) are the "
    "new id's from the start, one patent once; a pair not joined stays two"
)

# 第 1 點
FIRST_SIGNAL = date(2013, 6, 28)
MONTH_END_RULE = (
    "TAIEX's trading dates (Panel.index_close): the last one of every calendar "
    "month, a Saturday session not skipped; a month counts once a later month's "
    "session is loaded or the segment's last day is the month's last calendar "
    "day; T must be a session of Panel.sessions, T+1 is the next of them"
)

# 第 2～5 點
PATENT_TABLE, ASSIGNEE_TABLE = "us_patents", "us_patent_assignees"
CLASS_TABLE, CITATION_TABLE = "us_patent_classes", "us_patent_citations"
PATENT_COLUMNS = {
    PATENT_TABLE: ("patent_id", "patent_date", "patent_type", "available_date",
                   "available_rule"),
    ASSIGNEE_TABLE: ("patent_id", "instrument_id", "parent_instrument_id"),
    CLASS_TABLE: ("patent_id", "scheme", "class_code", "sequence"),
    CITATION_TABLE: (),
}  # fmt: skip
PATENT_TYPE = "utility"
SCHEME = "cpc_current"
ALWAYS_AVAILABLE = "before_first_session"
DATED_RULE = "second_session_after_grant"
AVAILABLE_RULE = (
    "available_date <= T or available_rule = ALWAYS_AVAILABLE, T the June month "
    "end the vector is built on"
)
COMPANY_RULE = (
    "a row counts for its instrument_id, without one for its "
    "parent_instrument_id, without both for nobody; a patent once per company, "
    "once for each of several companies, not split; grants before the listing "
    "counted"
)
CLASS_RULE = (
    "one patent one class: us_patent_classes of SCHEME joined from us_patents and "
    "us_patent_assignees, the smallest sequence (NULL last), then the smallest "
    "class_code; a patent without a class not counted"
)
TURN_MONTH = 6
WINDOW_YEARS = 5
WINDOW_RULE = (
    "renewed on June's month end of year y with the grants of y-WINDOW_YEARS-01-01 "
    ".. (y-1)-12-31 and used to next May's month end"
)
# 第 6～9 點
SIMILARITY_RULE = (
    "TECH_ij = n_i.n_j / (|n_i| |n_j|) on the counts by class (the same as on the "
    "shares S), j != i, TECH_ij > 0, no other floor"
)
PEER_RULE = (
    "the peers of i: every company with TECH_ij > 0 and a month's return, stocks "
    "and IPOs delisted since included, no liquidity floor, both markets, the "
    "financials not left out"
)
RETURN_RULE = (
    "r_j = close(T) / close(the month end before T) - 1, adjusted, both days a "
    "non-suspended bar with a close > 0; else none"
)
TECH_RULE = (
    "tech_ret_i = sum(TECH_ij r_j) / sum(TECH_ij) over the j with an r_j only; "
    "fewer than MIN_PEERS of them: missing"
)
MIN_PEERS = 5
MISSING_ORDER = ("no_patents", "few_peers")
MISSING_RULE = (
    "in order, each name its first: no_patents (no vector), few_peers (fewer than "
    "MIN_PEERS peers with a month's return); missing: not in the sub-population "
    "nor the list, in the population and the benchmark"
)
NO_FILTER_RULE = (
    "not filtered: no floor on TECH, the financials kept, both markets in one "
    "order, a company with one patent kept, its own return not subtracted"
)

# 第 10、11 點
RANK_KEY = "tech_ret"
ORDER = (
    "by tech_ret, large first among the valued of the population only, ties by "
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
    "the sub-population: T's population members with tech_ret valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)

# the listed parts
DELISTED_STATUSES = r23.DELISTED_STATUSES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
M1, BL1, L4, BU1, BX3, OWN = "M1", "BL1", "L4", "BU1", "BX3", "OWN"
OVERLAPS = (M1, BL1, L4, BU1, BX3, OWN)
OVERLAP_NAMES = {
    M1: "M1", BL1: "BL1", L4: "L4", BU1: "BU1", BX3: "所屬產業 5 日報酬",
    OWN: "自己當月報酬",
}  # fmt: skip
OVERLAP_TOOLS = {
    M1: ("mainstream_research", 1),
    BL1: ("round49_research", 1),
    L4: ("round11_research", 1),
    BU1: ("round55_research", 1),
    BX3: ("round58_research", 1),
}
OTHER_TOP = 20  # BX3's order value and the own return: the first 20
BU1_SAME_DAY = True  # BU1: the latest 3/31 event day on or before T
OVERLAP_RULE = (
    "each list on T's population of the same joined and adjusted panel: M1 "
    "mainstream_research.signal_day's picks; BL1 round49_research signal_day, "
    "values_of with T's table, ranked, the first top; L4 round11_research.rank_l4, "
    "the first top (its missing ones filled in as there); BU1 round55_research.ie "
    "large first among the valued, the first top, on the latest annual_events day "
    "E <= T (BU1_SAME_DAY) and E's population, the rows of a joined transfer "
    "under the new id (one Q4 row a period, the new id's first); BX3 "
    "round58_research.group_momentum of the name's groups, the largest, the "
    "liquid ones T's population, large first, OTHER_TOP; OWN the month's return "
    "large first, OTHER_TOP; ties by the hash; none before a list's own start; "
    "|CE1's list ∩ it| / CE1's names (round10_research.overlap_share); a T "
    "without either list not averaged, counted apart"
)
SPEARMAN_RULE = (
    "evidence_lib.spearman of tech_ret and the own month's return among the "
    "sub-population with both; fewer than 3 or no spread: none"
)
SAME_INDUSTRY_RULE = (
    "the groups of mainstream_research.group_members on T, the same industry when "
    "one is shared; each name's sum of TECH over its peers (PEER_RULE) of the same "
    "industry / over its peers with an industry, the mean over the list's names "
    "with an industry; the peers without one and their share of the TECH apart"
)
MAIN_CLASS_RULE = "a company's class with the most patents, then the smallest code"
GONE_RULE = (
    "the population's members by T's year: instruments.status delisted, "
    "transferred (not joined), and the joined transfers' new ids"
)
LISTED_RULES = {
    "events": (
        "each T: the population, those with a vector, with tech_ret, each missing "
        "reason, the list, its names with one patent, its main classes "
        "(MAIN_CLASS_RULE)"
    ),
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "same_industry": SAME_INDUSTRY_RULE,
    "gone": GONE_RULE,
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
REGISTERED_DAYS = {EXPLORATION: 1601, VALIDATION: 1153}
REGISTERED_EVENTS = {
    EXPLORATION: (79, date(2013, 6, 28), date(2019, 12, 31)),
    VALIDATION: (56, date(2020, 1, 31), date(2024, 8, 30)),
}
REGISTERED_KEYS = (
    "patents",
    "vectors",
    "valued_all",
    "valued",
    "members",
    "one_patent",
)
# June's T: 專利、有技術向量、有排序變數、也在近似母體、近似母體、只有 1 件專利
REGISTERED_COUNTS = {
    date(2013, 6, 28): (28571, 544, 404, 192, 478, 19),
    date(2014, 6, 30): (32741, 577, 443, 265, 595, 37),
    date(2015, 6, 30): (36857, 606, 473, 189, 427, 22),
    date(2016, 6, 30): (39667, 627, 485, 178, 340, 18),
    date(2017, 6, 30): (42299, 642, 495, 204, 427, 22),
    date(2018, 6, 29): (43592, 647, 505, 233, 515, 26),
    date(2019, 6, 28): (43585, 640, 516, 170, 350, 13),
    date(2020, 6, 30): (43306, 639, 519, 277, 612, 39),
    date(2021, 6, 30): (43269, 646, 527, 263, 628, 35),
    date(2022, 6, 30): (42500, 651, 544, 232, 510, 40),
    date(2023, 6, 30): (42053, 641, 536, 275, 657, 42),
    date(2024, 6, 28): (42861, 646, 548, 291, 732, 44),
}
REGISTERED_SHARE = 0.10  # 也在母體 off the registered by more than 10 % asks
FEW_NAMES = 20  # a T with fewer valued names than N asks
CHECK_RULE = (
    "the companies' utility patents from the first window to the last day: with "
    "two classes at the smallest sequence, with a NULL smallest sequence, without "
    "a class; the whole tables: the rows with both company columns, "
    "available_date NULL or not by available_rule; each window's patents not "
    "available on its June month end"
)

# The registration (docs 第六十一輪：CE1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "CE1": {
        "engine": EVENTS,
        "direction": "公司間的資訊擴散：技術相近公司的報酬領先（不在原本的四個方向裡）",
        "label": "每月最後一個交易日，`tech_ret`（技術相近公司當月報酬以專利類別的"
        "餘弦相似度加權平均）大者先取 20 檔",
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
    "CE1": "① 類別是 2024-12 的版本：2015 年起核准的專利，每年 33.6～40.9% 和核准時的小類集合不同，"
    "這算看到了未來的分類，不是未來的報酬；"
    "② 名單可能集中在一兩個技術，也可能和產業動能重疊；"
    "③ 每月整批換一次，成本約每年 7.0%，影響主要在絕對報酬那一關；"
    "④ 專利資料到 2024-12-31，2026 年 6 月起的向量缺一年，通過後的前瞻監測要先補資料；"
    "⑤ 名稱對照是下限，2013 年以前的子公司件數是 0；"
    "⑥ 只有 1 件專利的公司向量只有一類，相似度不穩。"
    "反面證據很重：用類別算的技術動能在 2000 年以後的美國資料已不顯著（Ali & Hirshleifer 2020），"
    "Bekkerman 等 (2023) 說用全文算的才有效，台股沒有找到研究",
}
# The degenerate cases as the code judges them; the docs, coverage.md and
# summary.md say the same words (a test reads the docs' tool section).
DEGENERATE = {
    "CE1": "月底 T 是 TAIEX 每個日曆月的最後一個交易日，週六補班日照用；段末以後不讀，"
    "所以一個月要載入範圍內有下個月的交易日、或段末就是該月最後一個日曆日才算；"
    "專利只算 `utility`、有 `cpc_current` 類別、6 月的 T 已可得的（`available_date` ≤ T 或 "
    "`before_first_session`）；一件只算 `sequence` 最小的一類；"
    "`instrument_id` 有值算那一家，沒有時算 `parent_instrument_id`；"
    "月報酬的兩端要有非停牌、收盤 > 0 的日線，缺一端就沒有月報酬，不進分子也不進分母；"
    "缺值的原因依序判、每檔只算第一個：沒有技術向量、有月報酬的相近公司不到 5 家；"
    "`tech_ret` 是 0 或負的照值排序；缺值的不進子母體與名單，留在母體與基準；"
    '同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金；買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Lee, Sun, Wang & Zhang (2019) 沒取得全文，只讀摘要與作者的介紹文，"
    "最高一組自己的 alpha 沒有核實；做多端的數字來自 Qiu, Wang & Zhou 的工作論文（讀了全文）；"
    "其餘見登記段",
    "events": "每個 T：母體、有技術向量、有排序變數（子母體）、名單的檔數與各缺值原因；"
    "名單裡只有 1 件專利的檔數、不同主要類別的個數（件數最多的一類，同件數取代碼小的）。只列出、不判定",
    "industries": "名單的產業分布：依官方產業的逐月成員表，列檔數最多的 3 個產業與「未知」的檔數；"
    "一檔有幾個產業碼時每個碼各算一次；成員表到 2024-09，之後的 T 用最後一份。只列出、不判定",
    "same_industry": "同產業占 Σ TECH：名單每一檔，有月報酬的相近公司裡同產業的 TECH ÷ 有產業的 TECH，"
    "取名單平均；有任一個共同產業就算同產業；沒有產業的相近公司不在分母，占全部 TECH 的比例另列；"
    "自己沒有產業的不算，檔數另列。只列出、不判定",
    "overlaps": "重疊：|CE1 的名單 ∩ 對方的名單| ÷ CE1 的名單檔數，任一邊沒有名單的 T 不計、另計個數。"
    "都在同一個 panel（接轉板、還原減資）、同一份母體上算，和各輪當時的名單會有小差異："
    "M1（`mainstream_research`）、BL1（`round49_research`）、L4（`round11_research`）、"
    "BU1（`round55_research`，取 ≤ T 的最近一個 3/31 事件日，2016-03-31 起）各第 1 版的前 20 名；"
    "所屬產業 5 日報酬（`round58_research.group_momentum`，BX3 的排序值，一檔多個產業取最大）與"
    "自己當月報酬的前 20 名。只列出、不判定",
    "spearman": "`tech_ret` 和自己當月報酬的 Spearman 排序相關：子母體裡兩個值都有的，"
    "不到 3 檔或一邊全部同值時不算，各 T 平均。只列出、不判定",
    "gone": "依年的母體檔次（每個 T 數一次）裡：之後下市、沒接上的轉板、接上的轉板（新標的的 id），"
    "與其中缺值的檔次。只列出、不判定",
    "subset": "對子母體的超額：子母體是 T 日母體裡 `tech_ret` 有值的全部股票，同一帳戶規則等權買進。"
    "只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 與出錯時的 `error.log` 有公司代號，只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、"
    "`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json`，只含日期、假設代號與計數，不寫股票代號與公司名稱、不寫哪些公司技術相近、"
    "不寫專利的個別值",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "tech_ret", "peers",
               "patents", "main_class", "own_ret", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "gone", "overlap", "spearman", "same_industry",
                 "invested", "questions", "seconds")  # fmt: skip
REASON_NAMES = {
    "no_patents": "沒有技術向量",
    "few_peers": "相近公司不到 5 家",
}
GONE_KEYS = ("delisted", "transferred", "joined")
GONE_NAMES = {
    "delisted": "之後下市",
    "transferred": "沒接上的轉板",
    "joined": "接上的轉板",
}
COUNT_NAMES = {
    "patents": "專利",
    "vectors": "有技術向量",
    "valued_all": "有排序變數",
    "valued": "也在母體",
    "members": "母體",
    "one_patent": "其中只有 1 件專利",
}
CHECK_NAMES = {
    "ties": "同一件有兩個以上的類別同為最小 `sequence`",
    "null_sequence": "最小的 `sequence` 是空值",
    "both": "`instrument_id` 與 `parent_instrument_id` 都有值的列",
    "rules": "`available_date`／`available_rule` 不是已知的兩種組合的列",
    "late": "窗口的專利到 6 月的 T 還不可得",
    "no_class": "沒有 `cpc_current` 類別的發明專利（只列出，不算進向量）",
}
ASKED_CHECKS = ("ties", "null_sequence", "both", "rules", "late")


def _module_name(function: Callable) -> str:
    """The same name from the command line (``__main__``) as from an import:
    the ledger's hash is compared with an imported tool's (``forward_watch``;
    PR #1786 review 必修 1)."""

    module = function.__module__
    return TOOL if module == "__main__" else module.rpartition(".")[2]


def _sources(functions: Iterable[Callable]) -> dict[str, str]:
    return {
        f"{_module_name(f)}.{f.__qualname__}": hashlib.sha256(
            inspect.getsource(f).encode("utf-8")
        ).hexdigest()
        for f in functions
    }


def _bytes_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# The product's code under backend/ the panel and the fills run (#1801): the
# corporate actions' factors and the rounding of the price limits, each with
# the functions and the constants it uses.
PRODUCT_CODE: dict[str, tuple[str, ...]] = {
    "app/strategies/levels.py": (
        "TICK_LADDERS", "STOCK_LADDER_2027_FROM", "STOCK_LADDER_2027_EXCHANGES",
        "STOCK_LADDER_2027", "_ladder", "_price", "_band", "tick_ceil", "tick_floor",
    ),
    "worker/pipeline.py": (
        "_safe_float", "ACTION_REFERENCE_TOLERANCE", "_OFFICIAL_ACTION_PRICES",
        "EMPLOYEE_BONUS_COUNTED_BEFORE", "EMPLOYEE_BONUS_MAX_RATIO",
        "EMPLOYEE_BONUS_BASIS", "TWSE_EMPLOYEE_BONUS_KEY", "_employee_bonus_ratio",
        "action_factor_check", "_field_reference_check", "_field_action_factor",
        "_OFFICIAL_EX_RIGHTS_PRICES", "official_ex_rights_prices",
        "_explicit_price_factor", "official_reference_factor",
        "_corporate_action_factor",
    ),
    "worker/sources.py": ("parse_number",),
}  # fmt: skip


@lru_cache(maxsize=8)
def _top_level(text: str) -> dict[str, Any]:
    """Each top-level name of a module: a function's or a class's source, a
    constant's value (its source when it is not a literal)."""

    lines, out = text.splitlines(), {}
    for node in ast.parse(text).body:
        source = "\n".join(lines[node.lineno - 1 : node.end_lineno])
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = source
        elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            try:
                value: Any = ast.literal_eval(node.value)
            except ValueError:
                value = source
            out.update({t.id: value for t in targets if isinstance(t, ast.Name)})
    return out


def _product_text(path: str) -> str:
    return (lib.ROOT / "backend" / path).read_text(encoding="utf-8")


def product_sources(code: Mapping[str, Iterable[str]]) -> dict[str, Any]:
    """``PRODUCT_CODE`` by the files' text, the functions and the constants
    the same way.  A name no longer there raises."""

    out = {}
    for path, names in code.items():
        found = _top_level(_product_text(path))
        out.update({f"{path}:{name}": found[name] for name in names})
    return out


def hashed_functions() -> list[Callable]:
    """The code the list, the account and the verdicts run, by source: the
    shared modules' versions do not step with every edit (PR #1629 review
    必修 2), and this tool's own."""

    report = lib.research_report()
    return [
        lib.universe, lib.average_lots, lib.spearman, lib.average_ranks, lib._series,
        ex.load_context, ex.simulate_events, ex.explore_judge, ex.Context.quote,
        pr.load_market, pr.load_reductions, pr.Market, pr.tie_break, pr._sell,
        pr.buy_units, pr.sale_proceeds, pr.daily_returns, pr.excess_metrics,
        er.daily_limit, er.price_limits,
        r5.order_key, r42.reduction_adjusted,
        report.transfer_pairs, report.transfer_name, report.load_transfer_links,
        report.Transfers, report.dated_owner, report.benchmark_bars,
        report._joined_bars, report.load_actions, report.index_closes,
        report.market_sessions,
        month_ends, previous_end, june_end, window_of, load_patents, Patent.known,
        technology, similarities, main_class, month_return, tech_ret,
        plan_ce1, segment_window, segment_ends, engines, run_portfolio,
        # PR #1786 review 必修 2, and what a trace of the fixture's run found
        lib.t_stat, lib.Series.is_suspended, lib._until,
        ex.delisted_count, r55.taiex_days,
        report.load_exclusions, report.excluded_ranges, report._is_excluded,
        report._bar_days, report.last_kept_bars, report._until,
        report._benchmark_bars, report.transfers, report.Bar.suspended.fget,
        _day, load, moved_ids, technology_on, _session_at, _prerequisites,
        # #1801: the reductions' factors and this tool's own quote (by method: a
        # class of ``__main__`` has no source under ``python -i``)
        pr.reduction_prices, pr.Reduction, Context.quote, Technology.total,
    ]  # fmt: skip


def _overlap_definitions() -> dict[str, Any]:
    return {
        "lists": list(OVERLAPS),
        "names": OVERLAP_NAMES,
        "tools": {name: list(pair) for name, pair in OVERLAP_TOOLS.items()},
        M1: [ms.HYPOTHESES[M1], ms.VERSION, ms.definitions_sha256()],
        BL1: [r49.HYPOTHESES[BL1], r49.VERSION, r49.definitions_sha256(),
              r49.MAP_SHA256],
        L4: [r11.HYPOTHESES[L4], r11.VERSION, r11.definitions_sha256()],
        BU1: [r55.HYPOTHESES[BU1], r55.VERSION, r55.definitions_sha256(),
              BU1_SAME_DAY, [r14.VERSION, r14.definitions_sha256()]],
        BX3: [r58.HYPOTHESES[BX3], r58.MOMENTUM_SESSIONS, r58.VERSION,
              r58.definitions_sha256(), _sources([r58.group_momentum])],
        "top": OTHER_TOP,
        "share": [r10.VERSION, r10.definitions_sha256()],
    }  # fmt: skip


def definitions() -> dict[str, Any]:
    report = lib.research_report()
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "month_end": MONTH_END_RULE,
            "patents": {
                "columns": {k: list(v) for k, v in PATENT_COLUMNS.items()},
                "type": PATENT_TYPE,
                "available": [AVAILABLE_RULE, ALWAYS_AVAILABLE, DATED_RULE],
                "company": [COMPANY_RULE, OWNED],
                "class": [SCHEME, CLASS_RULE],
                "window": [TURN_MONTH, WINDOW_YEARS, WINDOW_RULE],
            },
            "tech_ret": {
                "similarity": SIMILARITY_RULE,
                "peers": [PEER_RULE, MIN_PEERS],
                "return": RETURN_RULE,
                "formula": [RANK_KEY, TECH_RULE],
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
                "explore": [ex.VERSION, ex.definitions_sha256()],
                "bc1": [r42.VERSION, r42.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, _bytes_sha256(report.EXCLUSIONS_PATH)],
            # only listed, not judged (決定 7970412031 第 2 點): Q5～Q7
            "listed": {
                "judged": False,
                "rules": LISTED_RULES,
                "main_class": MAIN_CLASS_RULE,
                "gone": [list(DELISTED_STATUSES), list(GONE_KEYS), GONE_NAMES],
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
                    {str(k): list(v) for k, v in REGISTERED_COUNTS.items()},
                    REGISTERED_SHARE,
                    FEW_NAMES,
                ],
                "checks": [CHECK_RULE, list(ASKED_CHECKS)],
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS), ERROR_LOG],
                "names": [REASON_NAMES, COUNT_NAMES, CHECK_NAMES],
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
            "links": _bytes_sha256(report.TRANSFER_LINKS_PATH),
            "limit": [
                str(report.LIMIT_CHANGE),
                report.LIMIT_BEFORE,
                report.LIMIT_AFTER,
            ],
            "types": list(report.BENCHMARK_TYPES),
        },
        "sources": _sources(hashed_functions()),
        "product": product_sources(PRODUCT_CODE),
    }


def definitions_sha256() -> str:
    """Hash of every fixed number, rule and function the verdicts depend on,
    the imported tools' hashes and sources included.  A changed tool needs a
    new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 第 1 點: the month ends -------------------------------------------------------


def month_ends(days: Iterable[date], end: date) -> list[date]:
    """MONTH_END_RULE on TAIEX's ``days``; nothing after ``end`` is loaded."""

    last: dict[tuple[int, int], date] = {}
    for day in sorted(days):
        if day <= end:
            last[(day.year, day.month)] = day
    out = [last[key] for key in sorted(last)]
    if out:
        year, month = out[-1].year, out[-1].month
        if end < date(year, month, monthrange(year, month)[1]):
            out.pop()  # the last loaded month is not over on ``end``
    return out


def previous_end(ends: list[date], day: date) -> date | None:
    """The month end of the calendar month before ``day``'s."""

    year, month = (day.year, day.month - 1) if day.month > 1 else (day.year - 1, 12)
    at = bisect_left(ends, day) - 1
    if at < 0 or (ends[at].year, ends[at].month) != (year, month):
        return None
    return ends[at]


def june_end(ends: list[date], day: date) -> date | None:
    """WINDOW_RULE: the latest June month end on or before ``day``, within a
    year of it."""

    year = day.year if day.month >= TURN_MONTH else day.year - 1
    return next((d for d in ends if (d.year, d.month) == (year, TURN_MONTH)), None)


def window_of(june: date) -> tuple[date, date]:
    return date(june.year - WINDOW_YEARS, 1, 1), date(june.year - 1, 12, 31)


# --- 第 2～6 點: the patents, the vectors, the similarity ----------------------------


@dataclass(frozen=True, slots=True)
class Patent:
    """One patent of one or more companies, with its one class."""

    patent_id: str
    granted: date
    available: date | None
    rule: str
    class_code: str
    companies: tuple[int, ...]

    def known(self, day: date) -> bool:
        """AVAILABLE_RULE."""

        return self.rule == ALWAYS_AVAILABLE or (
            self.available is not None and self.available <= day
        )


def _day(value: str | None) -> date | None:
    return None if value is None else date.fromisoformat(value)


OWNED = "(a.instrument_id is not null or a.parent_instrument_id is not null)"


def load_patents(
    db: Path, first: date, end: date, moved: Mapping[int, int]
) -> tuple[list[Patent], dict[str, int]]:
    """第 2～4 點: the companies' utility patents granted ``first`` .. ``end``
    with a class, by grant date, and CHECK_RULE's counts of them.  The classes
    are read from us_patents and us_patent_assignees on: the cited patents'
    are in the same table.  ``moved``: a joined transfer's old id -> new id."""

    best: dict[str, tuple[int, str]] = {}
    tied: set[str] = set()
    facts: dict[str, tuple] = {}
    owners: dict[str, set[int]] = defaultdict(set)
    span = (PATENT_TYPE, first.isoformat(), end.isoformat())
    con = lib.connect_read_only(db)
    try:
        for pid, granted, available, rule, own, parent, code, sequence in con.execute(
            "select p.patent_id, p.patent_date, p.available_date, p.available_rule, "
            "a.instrument_id, a.parent_instrument_id, c.class_code, c.sequence "
            f"from {PATENT_TABLE} p cross join {ASSIGNEE_TABLE} a "
            f"on a.patent_id = p.patent_id cross join {CLASS_TABLE} c "
            "on c.patent_id = p.patent_id and c.scheme = ? "
            "where p.patent_type = ? and p.patent_date >= ? and p.patent_date <= ? "
            f"and {OWNED}",
            (SCHEME, *span),
        ):
            company = own if own is not None else parent
            owners[pid].add(moved.get(company, company))
            facts[pid] = (granted, available, rule)
            place = (sys.maxsize if sequence is None else sequence, code)
            before = best.get(pid)
            if before is None or place < before:
                if before is None or place[0] < before[0]:
                    tied.discard(pid)
                else:
                    tied.add(pid)
                best[pid] = place
            elif place[0] == before[0] and place[1] != before[1]:
                tied.add(pid)
        every = con.execute(
            f"select count(distinct p.patent_id) from {PATENT_TABLE} p "
            f"join {ASSIGNEE_TABLE} a on a.patent_id = p.patent_id "
            "where p.patent_type = ? and p.patent_date >= ? and p.patent_date <= ? "
            f"and {OWNED}",
            span,
        ).fetchone()[0]
    finally:
        con.close()
    patents = [
        Patent(pid, _day(granted), _day(available), rule, best[pid][1],
               tuple(sorted(owners[pid])))
        for pid, (granted, available, rule) in facts.items()
    ]  # fmt: skip
    patents.sort(key=lambda p: (p.granted, p.patent_id))
    return patents, {
        "ties": len(tied),
        "null_sequence": sum(place[0] == sys.maxsize for place in best.values()),
        "no_class": every - len(best),
    }


def similarities(
    counts: Mapping[int, Mapping[str, int]],
) -> dict[int, list[tuple[int, float]]]:
    """第 6 點 (SIMILARITY_RULE): each company's (j, TECH_ij > 0), by j."""

    holders: dict[str, list[int]] = defaultdict(list)
    norm = {}
    for i in sorted(counts):
        norm[i] = sum(n * n for n in counts[i].values())
        for code in counts[i]:
            holders[code].append(i)
    out = {}
    for i, mine in counts.items():
        dots: dict[int, int] = defaultdict(int)
        for code, n in mine.items():
            for j in holders[code]:
                dots[j] += n * counts[j][code]
        dots.pop(i, None)
        out[i] = [(j, dots[j] / math.sqrt(norm[i] * norm[j])) for j in sorted(dots)]
    return out


def main_class(counts: Mapping[str, int]) -> str:
    """MAIN_CLASS_RULE."""

    return min(counts, key=lambda code: (-counts[code], code))


@dataclass
class Technology:
    """One June's vectors (the counts by class) and similarities."""

    june: date
    window: tuple[date, date]
    counts: dict[int, dict[str, int]]
    peers: dict[int, list[tuple[int, float]]]
    patents: int  # the distinct patents counted
    late: int  # of the window, not available on ``june``

    def total(self, company: int) -> int:
        return sum(self.counts.get(company, {}).values())


def technology(patents: list[Patent], june: date) -> Technology:
    """第 2～6 點 on June's month end."""

    window = window_of(june)
    counts: dict[int, dict[str, int]] = {}
    used = late = 0
    low = bisect_left(patents, window[0], key=lambda p: p.granted)
    high = bisect_right(patents, window[1], key=lambda p: p.granted)
    for patent in patents[low:high]:
        if not patent.known(june):
            late += 1
            continue
        used += 1
        for company in patent.companies:
            mine = counts.setdefault(company, {})
            mine[patent.class_code] = mine.get(patent.class_code, 0) + 1
    return Technology(june, window, counts, similarities(counts), used, late)


# --- 第 8、9 點: the month's return and tech_ret --------------------------------------


def month_return(item: lib.Series, before: date | None, day: date) -> float | None:
    """RETURN_RULE."""

    a = None if before is None else item.position.get(before)
    b = item.position.get(day)
    if a is None or b is None or item.is_suspended(a) or item.is_suspended(b):
        return None
    start, close = item.close[a], item.close[b]
    if not (start > 0 and close > 0):  # NaN fails too
        return None
    return close / start - 1.0


@dataclass(frozen=True)
class Signal:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    peers: int = 0  # with a month's return


def tech_ret(tech: Technology, company: int, returns: Mapping[int, float]) -> Signal:
    """第 9 點 (TECH_RULE); ``returns`` has only the companies with one."""

    if company not in tech.counts:
        return Signal(None, "no_patents")
    found = [(t, returns[j]) for j, t in tech.peers[company] if j in returns]
    if len(found) < MIN_PEERS:
        return Signal(None, "few_peers", len(found))
    return Signal(
        math.fsum(t * r for t, r in found) / math.fsum(t for t, _r in found),
        None,
        len(found),
    )


# --- the context --------------------------------------------------------------------


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the turnovers),
    the patents, BU1's rows, BL1's tables, the member snapshots and the
    statuses.  One panel."""

    base: ex.Context
    end: date
    patents: list[Patent] = field(default_factory=list)
    checks: dict[str, int] = field(default_factory=dict)
    grants: dict[int, dict[int, list]] = field(default_factory=dict)  # BU1
    q4: dict[int, dict[date, Any]] = field(default_factory=dict)  # BU1
    io: Any = None  # BL1
    sector_map: Any = None  # BL1
    groups: ms.Context | None = None
    statuses: dict[int, str] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    tech: Technology | None = None  # the last June's
    bu1: dict[int, set[int]] = field(default_factory=dict)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


def moved_ids(panel: lib.Panel) -> dict[int, int]:
    """JOIN_RULE: a joined transfer's old id -> its new id."""

    if panel.transfers is None:
        return {}
    return {old: item.new_id for old, item in panel.transfers.by_old.items()}


def joined_grants(grants: dict[int, dict[int, list]], moved: Mapping[int, int]):
    """BU1's patent rows with a joined transfer's under the new id."""

    out: dict[int, dict[int, list]] = {}
    for company, years in grants.items():
        mine = out.setdefault(moved.get(company, company), {})
        for year, rows in years.items():
            mine[year] = [*mine.get(year, ()), *rows]
    return out


def joined_q4(q4: dict[int, dict[date, Any]], moved: Mapping[int, int]):
    """BU1's Q4 rows likewise, one a period, the new id's first."""

    out = {i: dict(rows) for i, rows in q4.items() if i not in moved}
    for old, new in moved.items():
        for ended, row in q4.get(old, {}).items():
            out.setdefault(new, {}).setdefault(ended, row)
    return out


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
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

    base = timed("panel", panel_of)
    moved = moved_ids(base.market.panel)
    first = window_of(FIRST_SIGNAL)[0]
    patents, checks = timed("patents", lambda: load_patents(db, first, end, moved))
    grants, q4 = timed(
        "bu1",
        lambda: (
            joined_grants(r55.load_grants(db, end), moved),
            joined_q4(r55.load_q4(db, end), moved),
        ),
    )
    io = timed("io", lambda: r49.read_io(db))
    groups = timed(
        "members",
        lambda: ms.build_context(base.market, ms.read_members(members, end)),
    )
    return Context(
        base, end, patents, checks, grants, q4, io, r49.read_map(), groups,
        r15.load_statuses(db), load_seconds=seconds,
    )  # fmt: skip


def technology_on(ctx: Any, ends: list[date], day: date) -> Technology:
    """T's vectors: June's, kept for its twelve T."""

    june = june_end(ends, day)
    if june is None:
        raise ValueError(f"no June month end for {day} in the TAIEX dates loaded")
    if ctx.tech is None or ctx.tech.june != june:
        ctx.tech = technology(ctx.patents, june)
    return ctx.tech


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


def _started(ctx: Any, spec: dict[str, Any], day: date) -> bool:
    start = ex.start_index(ctx.panel.sessions, spec["start"])
    return start is not None and day >= ctx.panel.sessions[start]


def first_names(day: date, values: Mapping[int, float], top: int) -> list[int]:
    """Large first, ties by the hash, the first ``top``."""

    return sorted(values, key=lambda i: (-values[i], pr.tie_break(day, i)))[:top]


def m1_names(ctx: Any, at: int, day: date) -> set[int]:
    if not _started(ctx, ms.HYPOTHESES[M1], day):
        return set()
    return set(ms.signal_day(ctx.groups, at).picks)


def bl1_names(ctx: Any, at: int, day: date) -> set[int]:
    spec = r49.HYPOTHESES[BL1]
    if not _started(ctx, spec, day):
        return set()
    found = r49.signal_day(ctx, at)
    values, _found = r49.values_of(found, ctx.io.on(day))
    return set(r49.ranked(day, values)[: spec["top"]])


def l4_names(ctx: Any, day: date, members) -> set[int]:
    spec = r11.HYPOTHESES[L4]
    if not _started(ctx, spec, day):
        return set()
    return {row[0] for row in r11.rank_l4(ctx, spec, day, members).rows[: spec["top"]]}


def bu1_event(sessions: list[date], at: int) -> tuple[int, date] | None:
    """BU1_SAME_DAY: the latest 3/31 event day on or before T's index."""

    every = r55.annual_events(sessions)
    ats = [e for e, _quarter in every]
    found = (bisect_right if BU1_SAME_DAY else bisect_left)(ats, at) - 1
    return None if found < 0 else every[found]


def bu1_names(ctx: Any, at: int) -> set[int]:
    """The list of ``bu1_event``, on its own day's population, kept per day."""

    spec = r55.HYPOTHESES[BU1]
    found = bu1_event(ctx.panel.sessions, at)
    if found is None:
        return set()
    e, quarter = found
    day = ctx.panel.sessions[e]
    if not _started(ctx, spec, day):
        return set()
    if e not in ctx.bu1:
        keys = tuple(spec["keys"])
        rows = []
        for item, _k in lib.universe(ctx.panel, day, MIN_LOTS):
            iid = item.instrument_id
            value = r55.ie(ctx, iid, day, quarter).value
            if value is not None:
                tie = pr.tie_break(day, iid)
                rows.append((r5.order_key({keys[0][0]: value}, keys, tie), iid))
        ctx.bu1[e] = {iid for _key, iid in sorted(rows)[: spec["top"]]}
    return ctx.bu1[e]


def bx3_names(ctx: Any, day: date, members, groups: Mapping[str, set[int]]) -> set[int]:
    """BX3's order value on the population: each name's groups' largest."""

    days = taiex_days(ctx)
    sessions = days[: bisect_right(days, day)][-(r58.MOMENTUM_SESSIONS + 1) :]
    liquid = {item.instrument_id: lib.average_lots(item, k) for item, k in members}
    best: dict[int, float] = {}
    inputs = SimpleNamespace(panel=ctx.panel)
    for group_id in sorted(groups):
        value = r58.group_momentum(inputs, sorted(groups[group_id]), sessions, liquid)
        if value is None:
            continue
        for iid in groups[group_id]:
            if iid in liquid:
                best[iid] = max(value, best.get(iid, value))
    return set(first_names(day, best, OTHER_TOP))


def industry_shares(
    names: list[int],
    tech: Technology,
    returns: Mapping[int, float],
    groups: Mapping[str, set[int]],
) -> dict[str, Any]:
    """SAME_INDUSTRY_RULE on one T."""

    of: dict[int, set[str]] = defaultdict(set)
    for group_id, ids in groups.items():
        for iid in ids:
            of[iid].add(group_id)
    same, unknown = [], []
    for iid in names:
        weights = [(j, t) for j, t in tech.peers.get(iid, ()) if j in returns]
        total = math.fsum(t for _j, t in weights)
        known = math.fsum(t for j, t in weights if j in of)
        if total > 0:
            unknown.append(1.0 - known / total)
        if iid in of and known > 0:
            shared = math.fsum(t for j, t in weights if j in of and of[j] & of[iid])
            same.append(shared / known)
    return {
        "mean": statistics.fmean(same) if same else None,
        "names": len(same),
        "no_industry": sum(iid not in of for iid in names),
        "unknown": statistics.fmean(unknown) if unknown else None,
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


def _session_at(sessions: list[date], day: date) -> int:
    at = bisect_left(sessions, day)
    if at == len(sessions) or sessions[at] != day:
        raise ValueError(f"the TAIEX month end {day} is not a session of the panel")
    return at


def segment_window(
    sessions: list[date], ends: list[date], segment: str
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None."""

    found = segment_ends(ends, segment)
    if not found:
        return None
    first = _session_at(sessions, found[0]) + 1
    last = bisect_right(sessions, SEGMENTS[segment][1]) - 1
    return (first, last) if first <= last else None


def gone_kind(ctx: Any, instrument_id: int) -> str | None:
    """GONE_RULE."""

    transfers = ctx.panel.transfers
    if transfers is not None and instrument_id in transfers.by_new:
        return "joined"
    status = ctx.statuses.get(instrument_id)
    return status if status in DELISTED_STATUSES else None


def plan_ce1(ctx: Any, segment: str, last: int, keep_rows: bool = True) -> Plan:
    """CE1 on the segment's month ends: ``tech_ret`` in T's population large
    first among the valued, 20, held to the next month end; the population
    and the sub-population on the same days; the listed parts."""

    spec = HYPOTHESES["CE1"]
    panel, sessions = ctx.panel, ctx.panel.sessions
    keys, top = tuple(spec["keys"]), spec["top"]
    ends = month_ends(taiex_days(ctx), ctx.end)
    following = dict(zip(ends, ends[1:]))
    out = Plan()
    for day in segment_ends(ends, segment):
        at = _session_at(sessions, day)
        before = previous_end(ends, day)
        tech = _timed(ctx, "vectors", lambda: technology_on(ctx, ends, day))
        members = lib.universe(panel, day, MIN_LOTS)
        ids = [item.instrument_id for item, _k in members]

        def signals():
            companies = {*ids, *(i for i in tech.counts if i in panel.series)}
            returns = {}
            for iid in sorted(companies):
                value = month_return(panel.series[iid], before, day)
                if value is not None:
                    returns[iid] = value
            # the peers' returns are the companies' with a vector: TECH > 0
            return returns, {i: tech_ret(tech, i, returns) for i in ids}

        returns, found = _timed(ctx, RANK_KEY, signals)
        valued = [
            (r5.order_key({RANK_KEY: found[i].value}, keys, pr.tie_break(day, i)), i)
            for i in ids
            if found[i].value is not None
        ]
        valued.sort()
        subset = [i for _key, i in valued]
        names = subset[:top]
        reasons = Counter(found[i].reason for i in ids)
        gone: Counter = Counter()
        for iid in ids:
            kind = gone_kind(ctx, iid)
            if kind is not None:
                gone[kind] += 1
                gone[f"{kind}_missing"] += found[iid].value is None
        groups = ms.group_members(ctx.groups, day)[0]
        others = {
            M1: _timed(ctx, "M1", lambda: m1_names(ctx, at, day)),
            BL1: _timed(ctx, "BL1", lambda: bl1_names(ctx, at, day)),
            L4: _timed(ctx, "L4", lambda: l4_names(ctx, day, members)),
            BU1: _timed(ctx, "BU1", lambda: bu1_names(ctx, at)),
            BX3: _timed(ctx, "BX3", lambda: bx3_names(ctx, day, members, groups)),
            OWN: set(
                first_names(
                    day, {i: returns[i] for i in ids if i in returns}, OTHER_TOP
                )
            ),
        }
        pairs = [(found[i].value, returns[i]) for i in subset if i in returns]
        june = day == tech.june
        out.events.append(
            {
                "signal_date": day.isoformat(),
                "vector_date": tech.june.isoformat(),
                "members": len(ids),
                "with_vector": sum(i in tech.counts for i in ids),
                **{key: reasons[key] for key in MISSING_ORDER},
                "valued": len(subset),
                "names": len(names),
                "one_patent": sum(tech.total(i) == 1 for i in names),
                "main_classes": len({main_class(tech.counts[i]) for i in names}),
                "peers_median": statistics.median(found[i].peers for i in subset)
                if subset
                else None,
                "gone": {
                    k: gone[k] for key in GONE_KEYS for k in (key, f"{key}_missing")
                },
                "industries": industries_of(ctx, day, names),
                "same_industry": industry_shares(names, tech, returns, groups),
                "overlap": {n: overlap_share(names, others[n]) for n in OVERLAPS},
                "spearman": lib.spearman(
                    [a for a, _b in pairs], [b for _a, b in pairs]
                ),
                "spearman_n": len(pairs),
                # a T on the segment's last session is not bought
                "bought": at + 1 <= last,
                "fillable": _fillable(ctx, names, at + 1) if at + 1 <= last else None,
                "registered": _timed(
                    ctx,
                    "registered",
                    lambda: june_counts(ctx, tech, returns, subset, day),
                )
                if june
                else None,
            }
        )
        if at + 1 > last:
            continue
        due = following.get(day)
        out.picks[at + 1] = names
        out.population[at + 1] = ids
        out.subset[at + 1] = subset
        out.dues[at + 1] = last + 1 if due is None else _session_at(sessions, due)
        if not keep_rows:
            continue
        for place, iid in enumerate(names, 1):
            values = {
                "tech_ret": found[iid].value,
                "peers": found[iid].peers,
                "patents": tech.total(iid),
                "main_class": main_class(tech.counts[iid]),
                "own_ret": returns.get(iid),
            }
            tie = pr.tie_break(day, iid)
            out.rows.append(r15._pick_row(ctx, day, place, iid, values, tie))
    return out


def june_counts(ctx: Any, tech: Technology, returns, subset, day: date) -> dict:
    """The registration's columns on a June month end (REGISTERED_KEYS but
    the population's); 有排序變數 is every company with a non-suspended bar on
    T, not only the population's."""

    valued_all = 0
    for iid in tech.counts:
        item = ctx.panel.series.get(iid)
        k = None if item is None else item.position.get(day)
        if k is not None and not item.is_suspended(k):
            valued_all += tech_ret(tech, iid, returns).value is not None
    return {
        "patents": tech.patents,
        "vectors": len(tech.counts),
        "valued_all": valued_all,
        "one_patent": sum(tech.total(i) == 1 for i in subset),
        "late": tech.late,
    }


def gone_by_year(events: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, Counter] = {}
    for e in events:
        year = out.setdefault(e["signal_date"][:4], Counter())
        year.update({"events": 1, "members": e["members"], "valued": e["valued"]})
        year.update(e["gone"])
    keys = ("events", "members", "valued",
            *(k for key in GONE_KEYS for k in (key, f"{key}_missing")))  # fmt: skip
    return {year: {k: row[k] for k in keys} for year, row in sorted(out.items())}


def _by_year(events, value: Callable[[dict[str, Any]], float | None]) -> dict:
    out: dict[str, list[float]] = {}
    for e in events:
        found = value(e)
        if found is not None:
            out.setdefault(e["signal_date"][:4], []).append(found)
    return out


def _listed(events: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "events": events,
        "gone": gone_by_year(events),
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

    top = HYPOTHESES["CE1"]["top"]
    values = [e["fillable"] / top for e in events if e["names"] and e["bought"]]
    return statistics.fmean(values) if values else None


# --- the registration's numbers -------------------------------------------------------


def segment_days(days: list[date], segment: str) -> int:
    """登記段「分段與檔數」's 交易日: the exploration from the first T, a later
    segment from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in days)


def table_checks(db: Path) -> dict[str, int]:
    """CHECK_RULE's counts of the whole tables."""

    con = lib.connect_read_only(db)
    try:
        both = con.execute(
            f"select count(*) from {ASSIGNEE_TABLE} where instrument_id is not null "
            "and parent_instrument_id is not null"
        ).fetchone()[0]
        rules = [
            [rule, bool(null), rows]
            for rule, null, rows in con.execute(
                "select available_rule, available_date is null, count(*) "
                f"from {PATENT_TABLE} group by 1, 2 order by 1, 2"
            )
        ]
    finally:
        con.close()
    known = {(ALWAYS_AVAILABLE, True), (DATED_RULE, False)}
    return {
        "both": both,
        "rules": sum(n for rule, null, n in rules if (rule, null) not in known),
        "available": rules,
    }


def off_share(n: int, registered: int) -> bool:
    return abs(n - registered) > registered * REGISTERED_SHARE


def overlap_versions() -> dict[str, list]:
    """Each overlap's (module, version) now against OVERLAP_TOOLS."""

    modules = {M1: ms, BL1: r49, L4: r11, BU1: r55, BX3: r58}
    return {
        name: [module, modules[name].VERSION, version]
        for name, (module, version) in OVERLAP_TOOLS.items()
        if modules[name].VERSION != version
    }


def questions(
    events: list[dict[str, Any]],
    segment: str,
    taiex: list[date],
    sessions: list[date],
    checks: dict[str, Any],
) -> dict[str, Any]:
    """The cases to ask about before the exploration, one segment against the
    registration's tables."""

    end = SEGMENTS[segment][1]
    days = [segment_days(taiex, segment), REGISTERED_DAYS[segment]]
    found = [e["signal_date"] for e in events]
    count, first, last = REGISTERED_EVENTS[segment]
    mine = [len(found), found[0] if found else None, found[-1] if found else None]
    theirs = [count, first.isoformat(), last.isoformat()]
    by_sessions = segment_ends(month_ends(sessions, end), segment)
    differs = sorted({d.isoformat() for d in by_sessions} ^ set(found))
    rows, off = [], []
    for e in events:
        registered = REGISTERED_COUNTS.get(date.fromisoformat(e["signal_date"]))
        if registered is None or e["registered"] is None:
            continue
        got = {**e["registered"], "valued": e["valued"], "members": e["members"]}
        row = {
            "signal_date": e["signal_date"],
            "mine": [got[key] for key in REGISTERED_KEYS],
            "registered": list(registered),
        }
        rows.append(row)
        at = REGISTERED_KEYS.index("valued")
        if off_share(e["valued"], registered[at]):
            off.append([e["signal_date"], e["valued"], registered[at]])
    seen = {row["signal_date"] for row in rows}
    start = SEGMENTS[segment][0] or FIRST_SIGNAL
    absent = [
        d.isoformat()
        for d in sorted(REGISTERED_COUNTS)
        if start <= d <= end and d.isoformat() not in seen
    ]
    few = [[e["signal_date"], e["valued"]] for e in events if e["valued"] < FEW_NAMES]
    data = {key: checks[key] for key in ASKED_CHECKS if checks.get(key)}
    versions = overlap_versions()
    return {
        "days": days,
        "session_days": segment_days(sessions, segment),
        "events": [mine, theirs],
        "sessions_differ": differs,
        "rows": rows,
        "absent": absent,
        "off": off,
        "few": few,
        "data": data,
        "versions": versions,
        "ask": bool(
            days[0] != days[1] or mine != theirs or differs or absent or off or few
            or data or versions
        ),
    }  # fmt: skip


# --- the account and the verdict --------------------------------------------------------


def engines(ctx: Any, planned: Plan, first: int, last: int) -> tuple:
    """(CE1 ``top`` 20, the population, the sub-population 1/n each)."""

    top = HYPOTHESES["CE1"]["top"]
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
    """CE1 on one segment: its numbers, verdict and private parts."""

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
    window = segment_window(sessions, month_ends(taiex_days(ctx), ctx.end), segment)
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
    planned = plan_ce1(ctx, segment, last, keep_rows=not coverage_only)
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
public = ex.public
threshold = r5.threshold
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
_excess_line = r15._excess_line
_industry_cell = r50._industry_cell


def table_lines(head: list[str], rows: Iterable[Iterable[Any]], text: int = 1):
    """A Markdown table, the first ``text`` columns left-aligned."""

    marks = ["---" if k < text else "---:" for k in range(len(head))]
    return [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join(marks) + " |",
        *("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows),
    ]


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
        ["T", "向量的 6 月 T", "母體", "有技術向量", *(REASON_NAMES[k] for k in MISSING_ORDER),
         "有排序變數", "名單", "只有 1 件專利", "主要類別數", "相近公司家數中位數",
         "T+1 買得到"],
        (
            [e["signal_date"], e["vector_date"], e["members"], e["with_vector"],
             *(e[k] for k in MISSING_ORDER), e["valued"], e["names"], e["one_patent"],
             e["main_classes"], _num(e["peers_median"], 1),
             e["fillable"] if e["bought"] else "段外"]
            for e in events
        ),
        2,
    )  # fmt: skip
    shares = table_lines(
        ["T", "產業（前 3）", "未知", "同產業占 Σ TECH", "無產業的 TECH", "自己無產業",
         *(f"和 {OVERLAP_NAMES[n]} 的重疊" for n in OVERLAPS), "Spearman（檔數）"],
        (
            [e["signal_date"], _industry_cell(e["industries"], labels),
             e["industries"]["unknown"], _pct(e["same_industry"]["mean"], 1),
             _pct(e["same_industry"]["unknown"], 1), e["same_industry"]["no_industry"],
             *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
             f"{_num(e['spearman'])}（{e['spearman_n']:,}）"]
            for e in events
        ),
        2,
    )  # fmt: skip
    return [*counts, "", *shares]


def listed_lines(result: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """The listed parts (no return after T)."""

    overlap = result.get("overlap") or {}
    rho, same = result.get("spearman") or {}, result.get("same_industry") or {}
    notes = ("events", "industries", "same_industry", "overlaps", "spearman")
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
                ["`tech_ret` 和自己當月報酬的 Spearman", rho.get("days", 0),
                 _num(rho.get("mean")), None],
                ["同產業占 Σ TECH", same.get("days", 0), _pct(same.get("mean"), 1), None],
                ["無產業的相近公司占 Σ TECH", same.get("days", 0),
                 _pct(same.get("unknown"), 1), None],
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
        lines += [
            *table_lines(
                [
                    "組合",
                    "日數",
                    "年化報酬",
                    "年化波動",
                    "最大回撤",
                    "平均投入",
                    "年化換手",
                ],
                rows,
            ),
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


def _write_json(path: Path, body: Any) -> None:
    path.write_text(
        json.dumps(public(body), ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )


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
            f"- {name} 的 `tech_ret` 和自己當月報酬的 Spearman：平均 {_num(rho['mean'])}"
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
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第六十一輪：CE1」）：{DECISION}",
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
    f"- CE1：{DEGENERATE['CE1']}",
    "- 平均投入比例是不模擬的估計：每個 T 的名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均",
    "- 和登記段對照：段內交易日數研究 DB 的 TAIEX 日期，探索段從 2013-06-28、驗證段從 2020-01-02 數到段末；"
    "本工具有淨值的交易日從第一個 T 的下一個交易日起，是口徑差；T 另以日線的交易日（`Panel.sessions`）數一次，"
    "列出兩邊不同的日子",
    "- 每年 6 月那張表的口徑差：登記段的母體是近似（往前 20 個交易日都有列；工具取這一檔自己的最近 20 根）；"
    "登記段只在轉板日以後、依代號把兩個標的合併，工具從頭就合併、依 `research_report.transfer_pairs`；"
    "工具不讀日線排除清單裡的日線、月報酬另要收盤 > 0",
    "- 探索段前先提問的情況，出現任一種就在工具單提問、不跑探索段：段內交易日數或 T（數目、第一個與最後一個）"
    "和登記段不同、兩種日曆數的 T 不同；任一列「也在母體」差超過 10%；任一個 T 的子母體不足 20 檔；"
    "資料的檢查有非預期的值；重疊用的模組版本不是第 1 版",
)


def _joined_text(values: Iterable[str]) -> str:
    return "、".join(values) or "沒有"


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = part["hypotheses"]["CE1"].get("questions")
        if not q:
            continue
        days, (mine, theirs) = q["days"], q["events"]
        head = ["T", *(f"{COUNT_NAMES[k]}{x}" for k in REGISTERED_KEYS
                       for x in ("", "（登記）"))]  # fmt: skip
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
                head,
                (
                    [row["signal_date"],
                     *(v for pair in zip(row["mine"], row["registered"]) for v in pair)]
                    for row in q["rows"]
                ),
            ),
            "",
            f"- 兩種日曆數的 T 不同的日子：{_joined_text(q['sessions_differ'])}",
            f"- 登記段有、本工具沒有的 6 月 T：{_joined_text(q['absent'])}",
            "- 「也在母體」差超過 10% 的："
            + _joined_text(f"{d}（{n}，登記 {r}）" for d, n, r in q["off"]),
            "- 子母體不足 20 檔的 T："
            + _joined_text(f"{d}（{n} 檔）" for d, n in q["few"]),
            "- 資料的檢查有非預期值的項："
            + _joined_text(f"{CHECK_NAMES[k]} {n:,}" for k, n in q["data"].items()),
            "- 重疊用的模組版本不同的："
            + _joined_text(
                f"{k}（`{v[0]}` 第 {v[1]} 版，定的是第 {v[2]} 版）"
                for k, v in q["versions"].items()
            ),
            "",
        ]  # fmt: skip
    return lines


def adjust_facts(ctx: Context) -> dict[str, Any]:
    """The stops and the transfers read, counts only: their own summaries
    name the stocks (``round37_research.reduction_summary``)."""

    stops = r37.reduction_summary(ctx.market)
    transfers = ctx.panel.transfers
    joined = {} if transfers is None else transfers.summary()
    return {
        "stops": [stops["read"], stops["applied"]],
        "stops_skipped": dict(Counter(row["why"] for row in stops["skipped"])),
        "joined": joined.get("joined", 0),
        "not_joined": dict(Counter(r["reason"] for r in joined.get("not_joined", ()))),
    }


def adjust_lines(facts: dict[str, Any]) -> list[str]:
    def counts(found: dict[str, int]) -> str:
        return _joined_text(f"`{k}` {n:,}" for k, n in sorted(found.items()))

    read, applied = facts["stops"]
    return [
        f"- 減資、面額變更的停止買賣：讀到 {read:,} 列、給因子 {applied:,} 列；"
        f"沒有給因子的原因：{counts(facts['stops_skipped'])}",
        f"- 轉板：接上 {facts['joined']:,} 對；沒接的原因：{counts(facts['not_joined'])}",
    ]


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 CE1 資料覆蓋（"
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
        row = part["hypotheses"]["CE1"]
        window, seconds = row["window"] or {}, row.get("seconds") or {}
        checks = part["checks"]
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀到 {part['read_until']}；第一個 T "
            f"{window.get('first_signal', '—')}，有淨值的交易日 {window.get('days', 0):,} 日，"
            f"段內買進的 T {window.get('bought_days', 0):,} 個）",
            "",
            f"- 載入 {part['load_seconds']:.0f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in part["load_seconds_parts"].items())
            + f"），到這裡的峰值記憶體 {lib.num(part['peak_memory_gb'], 2)} GB，"
            f"日線 {part['bars']:,} 根；資料的檢查 {part['check_seconds']:.1f} 秒",
            f"- 名單與另列 {seconds.get('plan', 0.0):.1f} 秒（"
            + "、".join(f"`{k}` {v:.1f}" for k, v in seconds.items() if k != "plan")
            + "）",
            f"- 平均投入比例的估計 {_pct(row.get('invested'), 1)}",
            *adjust_lines(part["adjusted"]),
            "",
            *table_lines(
                ["資料的檢查", "數"],
                ([CHECK_NAMES[k], checks.get(k, 0)] for k in CHECK_NAMES),
            ),
            "",
            *table_lines(
                ["`available_rule`", "`available_date` 是空值", "列數（全表）"],
                checks["available"],
                2,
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


def _peak_memory_gb() -> float | None:
    return lib._load("backtest_research").peak_memory_gb()


def _finish(out: Path, report: dict[str, Any], started: float) -> str:
    report["elapsed_seconds"] = time.monotonic() - started
    report["peak_memory_gb"] = _peak_memory_gb()
    path = out / "explore.json"
    _write_json(path, report)
    sha256 = ex.file_sha256(path)
    (out / "explore.md").write_text(overview_markdown(report, sha256), encoding="utf-8")
    return sha256


def _line(out: Path, segment: str, sha256: str, report: dict[str, Any]) -> dict:
    return {
        "out": str(out.resolve()),
        "segment": segment,
        "sha256": sha256,
        "verdicts": {n: row["verdict"] for n, row in report["hypotheses"].items()},
    }


def _silent(text: str) -> None:
    del text


def run_coverage(
    db: Path,
    out: Path,
    members: Path,
    segment: str,
    command: str = "",
    progress: Callable[[str], None] = _silent,
) -> dict[str, Any]:
    """``--coverage-only``: the counts of ``segment``, loaded to its last day
    (#1783 決定 7972040220: the validation's only when the exploration's ask
    nothing, so each is a run of its own)."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    segments: dict[str, Any] = {}
    labels: dict[str, str] = {}
    t0 = time.monotonic()
    end = SEGMENTS[segment][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    loaded = time.monotonic() - t0
    progress(f"{segment} loaded ({loaded:.1f}s)")
    labels.update(_group_labels(ctx.groups))
    part = segments[segment] = {
        "read_until": end.isoformat(),
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
        "adjusted": adjust_facts(ctx),
        "hypotheses": {},
    }
    t0 = time.monotonic()
    checks = {**ctx.checks, **table_checks(db)}
    part["check_seconds"] = time.monotonic() - t0
    for name in HYPOTHESES:
        result = run_portfolio(ctx, db, name, segment, coverage_only=True)
        events = result.get("events") or []
        checks["late"] = sum(e["registered"]["late"] for e in events if e["registered"])
        result["questions"] = questions(
            events, segment, taiex_days(ctx), ctx.panel.sessions, checks
        )
        part["hypotheses"][name] = {key: result.get(key) for key in COVERAGE_KEYS}
        seconds = (result.get("seconds") or {}).get("plan", 0.0)
        progress(f"{name} {segment} coverage ({seconds:.1f}s)")
    part["checks"] = checks
    part["peak_memory_gb"] = _peak_memory_gb()
    body = {
        **_header(db, segment, command, SEGMENTS[segment][1]),
        "coverage_only": True,
        "labels": labels,
        "segments": segments,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
    }
    _write_json(out / "coverage.json", body)
    (out / "coverage.md").write_text(coverage_markdown(body), encoding="utf-8")
    return {"out": str(out.resolve()), "coverage_only": True}


def _headed(ctx: Context, header: dict[str, Any]) -> dict[str, Any]:
    return {**header, "_panel": ctx.panel, "_labels": _group_labels(ctx.groups)}


def run_exploration(
    db: Path,
    out: Path,
    names: list[str] | tuple[str, ...],
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = _silent,
) -> dict[str, Any]:
    """``names`` on the exploration segment; nothing after its end read."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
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
    return _line(out, EXPLORATION, sha256, report)


def run_validation(
    db: Path,
    out: Path,
    names: list[str],
    source: dict[str, str],
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = _silent,
) -> dict[str, Any]:
    """``names`` on the validation segment, once: the ledger first, then the data."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    commit, sha = ex.tool_commit(), definitions_sha256()
    ledger = ex.ledger_path(db)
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
    end = SEGMENTS[VALIDATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    header = _headed(ctx, _header(db, VALIDATION, command, end))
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
        ctx = load(db, members, LOAD_FROM, SEGMENTS[USED][1], out / RAW_DIR_NAME)
        header = _headed(ctx, header)
        report["used"] = {}
        for name in passed:
            result = run_portfolio(ctx, db, name, USED)
            write_hypothesis(out / name / USED, result, header)
            report["used"][name] = _row(result)
    sha256 = _finish(out, report, started)
    ex.write_ledger(out / "ledger-entries.json", mine)
    return _line(out, VALIDATION, sha256, report)


def table_problems(db: Path) -> list[str]:
    """Every run needs the four US patent tables with the columns read:
    without one every ``tech_ret`` would be missing, not a run of the
    registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第六十一輪 CE1 的假設」)"
    out = []
    for table, needed in PATENT_COLUMNS.items():
        if not r23.has_table(db, table):
            out.append(f"{db} has no {table} table {where}")
            continue
        found = r50.columns_of(db, table)
        out += [
            f"{db}: the {table} table has no {column} column {where}"
            for column in needed
            if column not in found
        ]
    return out


def data_problems(db: Path, members: Path) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table, the
    patent tables, and the tables of BU1's and BL1's lists."""

    problems = [
        *ms.members_problems(members),
        *table_problems(db),
        *r55.table_problems(db),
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
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="counts of dates, names and missing values of --segment, no return "
        "after T, no ledger",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): CE1; each runs "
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


ERROR_LOG = "error.log"


def guarded(out: Path, run: Callable[[], dict[str, Any]]) -> dict[str, Any] | None:
    """The run's line, or None when it stopped: the message and the traceback
    may name stocks (``evidence_lib.TransferConflict``), so they stay in the
    local ERROR_LOG and the terminal gets the type and the time only."""

    try:
        return run()
    except Exception as error:
        out.mkdir(parents=True, exist_ok=True)
        path = out / ERROR_LOG
        path.write_text(traceback.format_exc(), encoding="utf-8")
        line = {"failed": type(error).__name__, "at": ex._now(), "details": str(path)}
        print(json.dumps(line, ensure_ascii=False))
        return None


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
    members = Path(args.members) if args.members else ms.members_path(db)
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
    problems = problems or data_problems(db, members)
    if problems:
        return _refuse(problems)
    command = f"python tools/research/{TOOL}.py " + " ".join(argv)

    def progress(text: str) -> None:
        print(text, file=sys.stderr, flush=True)

    def run() -> dict[str, Any]:
        if args.coverage_only:
            return run_coverage(db, out, members, args.segment, command, progress)
        if exploring:
            return run_exploration(db, out, names, members, command, progress)
        source = {
            "sha256": args.exploration_sha256.strip().lower(),
            "url": args.exploration_url,
        }
        return run_validation(db, out, names, source, members, command, progress)

    line = guarded(out, run)
    if line is None:
        return 1
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
