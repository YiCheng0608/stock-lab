"""Round 65 of the new-strategy exploration: CJ1 (#1810).

docs/spec/evidence.md 第六十五輪：CJ1 and 第六十五輪實作釋義: the hypothesis was
registered (commit ``a1d32f22``, #1807, decision 7981313804) before anyone ran
a tool on it.  Nothing here is a command-line option: a change of a definition
is a new code.

It is in no other tool's ``HYPOTHESES``: their ``definitions_sha256`` hash the
whole table.  CJ1 is BU1's yearly account (``explore_research.simulate_events``,
``top`` 20) on the last TAIEX session of June.  The month ends, the patents'
window, the joined transfers and the overlap's CE1 and BU1 lists are
``round61_research``'s and ``round64_research``'s; the population, the loading,
``explore_judge``, the industries, the gate and the ledgers are imported too.
New here are only the reading of the citations and the cited patents' classes,
``orig`` and the listed parts.

Each June's T (≥ 2013-06-28, after its close):

- the utility patents of each company granted in the five calendar years
  before T's year and available on T;
- a patent's originality: the different classes (``cpc_current``) of all the US
  patents it cites, every class of each, section Y left out, H10* as H01L; a
  patent without a citation or without a class left has none;
- orig_i = the plain mean over the company's patents with one, 10 decimals;
  fewer than 5 of them: missing;
- large first, ties by sha256(<T>:<instrument_id>); the first 20, 1/20 of
  T+1's cash each, held to the next June T's close.

``explore_judge`` judges with t ≥ 2 on the exploration and the fixed
Bonferroni t ≥ 3.518 (115 hypotheses) on the validation.  The excess over the
valued sub-population stands beside every verdict (第 9 點).  Before the used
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
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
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
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round20_research as r20  # noqa: E402
import round23_research as r23  # noqa: E402
import round32_research as r32  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round50_research as r50  # noqa: E402
import round55_research as r55  # noqa: E402
import round61_research as r61  # noqa: E402
import round64_research as r64  # noqa: E402

VERSION = 1
DESIGN = "1810"
TOOL = "round65_research"
REGISTRATION_COMMIT = "a1d32f22"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1807#issuecomment-7981313804"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (SEGMENTS): the event days are June's month ends T "
    "inside the segment (the exploration's from FIRST_SIGNAL); equity from the "
    "session after the first T, the population's too; a T on the segment's last "
    "session is listed, its list is not bought; each segment simulated on its "
    "own, a position not sold by its end at the last close, none carried into "
    "the next; the bars, the patents, the overlap's rows and the member "
    "snapshots read to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第六十五輪: 1 − Φ(z) = 0.025 ÷ 115, z = 3.5180, 3.518 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.518
ROUND = 65
ROUND_SIZE = 1
CUMULATIVE = 115  # the 114 of round 64's paragraph and CJ1
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context, join_transfers), the US patents granted "
    "from the first T's window to the last day with their citations, CE1's own "
    "reading of them, BU1's, AQ2's and AB1's rows announced to the last day, the "
    "member snapshots to the last day, the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
TAIEX = pr.TAIEX
EVENTS = "events"
HIGH = r5.HIGH

# 第 10 點 and evidence.md 開頭「還原」「轉板」, as CE1's
JOIN_TRANSFERS = r61.JOIN_TRANSFERS
CAPITAL_REDUCTION = r61.CAPITAL_REDUCTION
ADJUST_RULE = r61.ADJUST_RULE
JOIN_RULE = (
    "a joined transfer (research_report.transfer_pairs) is one company under the "
    "new id on every day: its patents joined, one of both ids once; the overlap's "
    "statements joined too, a period both have keeps the new id's row"
)

# 第 1 點
FIRST_SIGNAL = date(2013, 6, 28)
EVENT_MONTH = 6
MONTH_END_RULE = (
    f"{r61.MONTH_END_RULE}; T: the ones of month EVENT_MONTH only, from FIRST_SIGNAL"
)

# 第 2 點
PATENT_TABLE, ASSIGNEE_TABLE = r61.PATENT_TABLE, r61.ASSIGNEE_TABLE
CLASS_TABLE, CITATION_TABLE = r61.CLASS_TABLE, r61.CITATION_TABLE
CITATION_COLUMNS = ("patent_id", "cited_patent_id")
PATENT_TYPE = r61.PATENT_TYPE
ALWAYS_AVAILABLE = r61.ALWAYS_AVAILABLE
AVAILABLE_RULE = "available_date <= T or available_rule = ALWAYS_AVAILABLE"
WINDOW_YEARS = 5
WINDOW_RULE = (
    "T of year y: the patents granted y-WINDOW_YEARS-01-01 .. (y-1)-12-31, "
    "PATENT_TYPE only"
)
# 第 3 點
OWNED = r61.OWNED
COMPANY_RULE = (
    "each us_patent_assignees row's instrument_id, else its "
    "parent_instrument_id; a patent once a company, once for each of several "
    "companies; one granted before the listing counts; only the patents with such "
    "a row are read, the others in the class and citation tables are not"
)
# The registered matching: us_patent_assignees' rows with a company, by content
# (第六十五輪實作釋義「名稱對照」); another content is refused before the bars.
ASSIGNEE_SHA256 = "9ecdd82518fe83e0112141531a27e649a42574a1015ad8e8750416fc8ad524e3"
ASSIGNEE_RULE = (
    "sha256 of '<patent_id>|<assignee_sequence>|<instrument_id>|"
    "<parent_instrument_id>\\n' (a NULL empty) of every row with either id, by "
    "patent_id and assignee_sequence"
)

# docs/ops/RESEARCH_DB.md「美國專利（#1747）」; cited patents or classes collected again
# would move the list too, so another count is refused as well
REGISTERED_ROWS = {
    PATENT_TABLE: 235_239,
    ASSIGNEE_TABLE: 253_559,
    CITATION_TABLE: 2_623_046,
    CLASS_TABLE: 1_340_718,
}

# 第 4、5 點
SCHEME = r61.SCHEME
LEFT_OUT_SECTION = "Y"
SPLIT_PREFIX, SPLIT_FROM = "H10", "H01L"
CLASS_RULE = (
    "a patent's originality: the number of different class_code of SCHEME over "
    "every US patent it cites, all the classes of each; its own classes not "
    "added; LEFT_OUT_SECTION's codes left out; a code of SPLIT_PREFIX is "
    "SPLIT_FROM, one class with SPLIT_FROM's of the same or another cited patent"
)
NO_VALUE_RULE = (
    "no US patent cited, or none with a class left: the patent is left out, not "
    "0; some without a class: the classes of the others (a floor)"
)
# 第 6 點
RANK_KEY = "orig"
MIN_PATENTS = 5
DIGITS = 10
ORIG_RULE = (
    "orig_i: the plain mean of the originality of i's patents that have one, "
    "rounded to DIGITS decimals before the comparison; fewer than MIN_PATENTS of "
    "them: missing"
)
MISSING_ORDER = ("no_patent", "few")
MISSING_RULE = (
    "in order, each name its first: no_patent (no utility patent of the window "
    "available on T), few (fewer than MIN_PATENTS with an originality, none "
    "included); missing: not in the sub-population nor the list, in the "
    "population and the benchmark"
)

# 第 7、8 點
ORDER = (
    "by orig, large first among the valued of the population only, ties by "
    "sha256(<T>:<instrument_id>) (round5_research.order_key); both markets in one "
    "order; financials not left out"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "1/20 of the account's cash at T+1's open each (explore_research."
    "simulate_events, top 20); fewer than 20 valued: the rest in cash; a name not "
    "bought (no bar, suspended, locked up) leaves its share in cash"
)
SALE = (
    "one account (X7): bought at T+1's open, sold at the close of the next June "
    "T, the new list bought at the session after it"
)
BENCHMARK = (
    "the same account rule on the same event days buys T's whole population "
    "(evidence_lib.universe, TWSE and TPEx), 1/n each"
)
# 第 9 點
SUBSET_RULE = (
    "the sub-population: T's population members with orig valued, all of them, "
    "1/n each, the same account rule; listed only, beside every verdict"
)

# the listed parts
GONE_KEYS, GONE_NAMES = r61.GONE_KEYS, r61.GONE_NAMES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
(CE1,) = r61.HYPOTHESES  # the name is its own tool's
AQ2, AB1, BU1 = r55.AQ2, r55.AB1, "BU1"
OVERLAPS = (CE1, AQ2, AB1, BU1)
OVERLAP_TOOLS = {
    CE1: ("round61_research", 1),
    AQ2: ("round32_research", 1),
    AB1: ("round20_research", 1),
    BU1: ("round55_research", 1),
}
OVERLAP_RULE = (
    "each list on T's population of the same joined and adjusted panel: CE1 "
    "round64_research.ce1_names (T's and the month end before's closes); AQ2 "
    "round55_research.aq2_order, AB1 round32_research.other_names, both on the "
    "quarter of the latest round14_research.quarter_events day on or before T, "
    "the rows announced by T; BU1 round61_research.bu1_names, the latest 3/31 "
    "event day on or before T, on that day's population; none before a list's own "
    "start; |CJ1's list ∩ it| / CJ1's names (round10_research.overlap_share); a T "
    "without either list not averaged, counted apart"
)
# the classes' treatment: (section Y left out, H10* as H01L)
REGISTERED_CLASSES = (True, True)
OTHER_CLASSES = {
    "with_y": (False, True),
    "split_h10": (True, False),
    "neither": (False, False),
}
OTHER_CLASSES_NAMES = {
    "with_y": "只保留 Y 部",
    "split_h10": "只不併 `H10*`",
    "neither": "兩個都不處理",
}
OTHER_CLASSES_RULE = (
    "CJ1's list again with the classes treated each way of OTHER_CLASSES, the "
    "patents with an originality and MIN_PATENTS by its own classes; CJ1's names "
    "not in it"
)
FEW_PATENTS = 10
SPEARMAN_RULE = (
    "evidence_lib.spearman among the sub-population: orig and the mean over i's "
    "patents with an originality of the cited patents that have a class left; "
    "orig and the number of those patents"
)
MAIN_CLASS_RULE = (
    "round61_research.main_class of T's technology vector (the company's own "
    "patents, one class each, not the cited ones'); a name without a vector apart"
)
PREVIOUS_RULE = (
    "CJ1's names also in the list of the June T before, built on the same panel "
    "when it is before the segment (counted only, not bought); none before "
    "FIRST_SIGNAL"
)
LISTED_RULES = {
    "events": (
        "each T: the population, the ones with a patent, the valued, each missing "
        "reason, the different values, the valued with the last name's value (a "
        "full list only); the list, its patents with an originality (least, "
        "quartiles, most) and the names under FEW_PATENTS"
    ),
    "main_classes": MAIN_CLASS_RULE,
    "previous": PREVIOUS_RULE,
    "other_classes": OTHER_CLASSES_RULE,
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "gone": r61.GONE_RULE,
    "subset": SUBSET_RULE,
    "invested": "the simulation's mean invested share and the unsold share",
    "overlaps": OVERLAP_RULE,
    "spearman": SPEARMAN_RULE,
}
# the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1601, VALIDATION: 1153}
REGISTERED_EQUITY_DAYS = {EXPLORATION: 1600, VALIDATION: 1037}
REGISTERED_KEYS = ("members", "patented", "valued", "values", "tie", "median", "under",
                   "industries", "top", "repeat", "bu1")  # fmt: skip
# 每次換倉的檔數: 近似母體、有專利、有值、不同的值、第 20 名同值、名單件數中位數、
# 不到 10 件、產業數、最大三個、和前一年相同、和 BU1 相同
REGISTERED_EVENTS = {
    date(2013, 6, 28): (478, 206, 130, 117, 1, 19.5, 5, 9, (5, 3, 3), None, None),
    date(2014, 6, 30): (595, 281, 167, 152, 2, 10, 9, 9, (4, 4, 3), 7, None),
    date(2015, 6, 30): (427, 202, 123, 111, 1, 20, 4, 11, (4, 4, 3), 7, None),
    date(2016, 6, 30): (340, 184, 112, 103, 1, 27, 3, 10, (3, 3, 3), 12, 1),
    date(2017, 6, 30): (427, 214, 137, 129, 1, 17.5, 6, 9, (4, 4, 3), 12, 3),
    date(2018, 6, 29): (515, 242, 158, 142, 1, 11.5, 9, 10, (6, 4, 2), 11, 1),
    date(2019, 6, 28): (350, 171, 120, 115, 1, 15, 7, 10, (4, 4, 3), 11, 2),
    date(2020, 6, 30): (612, 282, 169, 146, 1, 11.5, 8, 12, (3, 3, 2), 9, 1),
    date(2021, 6, 30): (628, 270, 165, 140, 1, 9, 10, 11, (4, 3, 3), 12, 2),
    date(2022, 6, 30): (510, 236, 133, 120, 1, 14.5, 6, 12, (3, 3, 3), 11, 2),
    date(2023, 6, 30): (657, 283, 147, 130, 2, 10, 10, 9, (3, 3, 3), 9, 0),
    date(2024, 6, 28): (732, 302, 158, 133, 1, 8.5, 11, 8, (7, 4, 2), 10, 2),
}
REGISTERED_SHARE = 0.10  # a T's valued off by more than 10 % asks
FEW_NAMES = 20  # a T with fewer valued names than N asks
CHECK_RULE = (
    "the companies' utility patents granted from the first T's window to the "
    "segment's end; ASKED_CHECKS expected 0, the others listed only; late: the "
    "patents of a T's window not available on it"
)
ASKED_CHECKS = ("self_cited", "both", "rules", "late")

# The registration (docs 第六十五輪：CJ1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "CJ1": {
        "engine": EVENTS,
        "direction": "基本面：專利的知識來源廣度（不在原本的四個方向裡）",
        "label": "每年 6 月最後一個交易日，`orig`（近 5 年美國發明專利，每件引用的美國專利涵蓋的"
        "不同技術類別數，對公司平均）大者先取 20 檔",
        "rule": "june_end",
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
    "CJ1": "① 類別是 2024-12 的版本：核准日、引用誰、件數是當時的，分到哪幾類不是；越拆越細的領域類別數會變多，"
    "會不會讓結果偏好沒有驗證；"
    "② `H10*` 只處理了已知最大的一塊拆分，其他拆分沒有處理；"
    "③ 份數少：兩段合計 12 份名單，前後年重複 7～12 檔，不是 12 次獨立的下注，t 值看不出這一點；"
    "④ 也受引用數影響：引用得多，類別自然多；"
    "⑤ 來源論文的期刊排版版與 Bedford 等 (2021) 的全文都沒有讀到；"
    "⑥ 有引用、但一件都沒有類別的整件不算，只缺一部分的是低估；"
    "⑦ 名稱對照是下限，只在台灣申請的公司沒有值，2013 年以前下市的公司對不到；"
    "⑧ 專利資料到 2024-12-31，2026 年 6 月的窗口缺 2025 年，通過後的前瞻監測要先補資料。"
    "反面證據：Bedford 等 (2021) 說控制專利活動之後來源論文的結果不成立，"
    "而基準母體含沒有專利的公司，贏母體可能只是因為「有專利」，要和對有值子母體的超額一起看；"
    "同一組作者在澳洲沒有找到錯價；台股沒有找到研究",
}
# The degenerate cases as the code judges them; the docs, coverage.md and
# summary.md say the same words (a test reads the docs' tool section).
DEGENERATE = {
    "CJ1": "6 月底 T 的算法同 CE1 的月底，只取 6 月；y 年的 T 用 y−5～y−1 年核准、T 當天已可得的發明專利；"
    "同一件對同一家只算一次、對到不同家各算一件；"
    "沒有引用美國專利，或被引專利去掉 `Y` 部之後一個類別都沒有的，整件不算、不當 0，只缺一部分的照有類別的算；"
    "`orig` 是算得出值的專利的簡單平均，四捨五入到小數第 10 位；"
    "缺值的原因依序判、每檔只算第一個：沒有專利、算得出值的不到 5 件（含 0 件）；"
    "缺值的不進子母體與名單，留在母體與基準；"
    '同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金；買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補；"
    "段末還沒賣的以最後收盤計，不帶進下一段",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Hirshleifer, Hsu & Li (2018) 的期刊排版版沒有讀到，"
    "讀的是 NBER w23432（2017-05）與作者網站 2017-07 版；Bedford 等 (2021) 只讀到摘要；其餘見登記段",
    "events": "每個 T：母體、有專利、有排序變數（子母體）的檔數與各缺值原因；不同的值、和第 20 名同值的檔數"
    "（名單滿 20 檔才算）；名單的專利件數（算得出值的）最少／四分位／最多與不到 10 件的檔數。只列出、不判定",
    "main_classes": "主要類別：公司自己的專利（同一個窗口，一件取 `sequence` 最小的一類）件數最多的一類，"
    "同件數取代碼小的（`round61_research` 的技術向量），不是被引專利的類別；自己的專利都沒有類別的檔數另列。只列出、不判定",
    "previous": "和前一年名單相同：前一個 6 月 T 的名單，在段外時用同一個 panel 另外算一次，只用來數、不買；"
    "2013-06-28 沒有前一年。只列出、不判定",
    "other_classes": "類別換一種處理時名單有幾檔不同：每一種都照自己的類別重新判斷哪些專利算得出值、有沒有滿 5 件，"
    "再重排一次取 20 檔。只列出、不判定",
    "industries": "名單的產業分布：依官方產業的逐月成員表，列檔數最多的 3 個產業與「未知」的檔數；"
    "一檔有幾個產業碼時每個碼各算一次；成員表到 2024-09，之後的 T 用最後一份。只列出、不判定",
    "overlaps": "重疊：|CJ1 的名單 ∩ 對方的名單| ÷ CJ1 的名單檔數，任一邊沒有名單的 T 不計、另計個數。"
    "都在同一個 panel（接轉板、還原減資）、同一份母體上算，和各輪當時的名單會有小差異："
    "CE1（`round61_research`）、AQ2（`round32_research`）、AB1（`round20_research`）各第 1 版的前 20 名，"
    "AQ2 與 AB1 用 ≤ T 的最近一個季報期限（5/15，第 1 季）；"
    "BU1（`round55_research` 第 1 版）用 ≤ T 的最近一個 3/31 事件日，用那一天的母體，2016-03-31 起。只列出、不判定",
    "spearman": "`orig` 和平均引用數（算得出值的專利，去掉 `Y` 部之後還有類別的被引專利數的平均）、"
    "和專利件數（算得出值的）的 Spearman 排序相關：子母體裡算，不到 3 檔或一邊全部同值時不算，各 T 平均。只列出、不判定",
    "gone": r61.OVERLAP_NOTE["gone"],
    "subset": "對有值子母體的超額：子母體是 T 日母體裡 `orig` 有值的全部股票，同一帳戶規則等權買進。"
    "只列出、不判定，但和判定並列（登記段第 9 點）",
    "invested": r61.OVERLAP_NOTE["invested"],
    "private": "`picks.csv`、`trades.csv` 與出錯時的 `error.log` 有公司代號，只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、"
    "`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json`，只含日期、假設代號與計數，不寫股票代號與公司名稱、不寫哪些公司原創性高、不寫專利的個別值",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "orig", "patents",
               "citations", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "gone", "overlap", "spearman", "questions",
                 "seconds")  # fmt: skip
SPEARMAN_NAMES = {"citations": "平均引用數", "patents": "專利件數"}
REASON_NAMES = {"no_patent": "沒有專利", "few": "算得出值的不到 5 件"}
EVENT_NAMES = {
    "members": "母體",
    "patented": "有專利",
    "valued": "有值",
    "values": "不同的值",
    "tie": "第 20 名同值",
    "median": "名單件數中位數",
    "under": "不到 10 件",
    "industries": "產業數",
    "top": "最大三個產業",
    "repeat": "和前一年相同",
    "bu1": "和 BU1 相同",
}
CHECK_NAMES = {
    "self_cited": "引用自己的專利（引證列）",
    "both": "一列同時有 `instrument_id` 與 `parent_instrument_id`（整張表）",
    "rules": "`available_rule` 不是已知兩種的專利（整張表）",
    "late": "窗口內的專利到 T 還不可得",
    "patents": "公司的發明專利（只列出）",
    "companies": "對到多家的專利（只列出）",
    "repeated": "對到同一家多次的專利（只列出）",
    "citations": "引證列（只列出）",
    "unclassed": "其中被引專利沒有任何類別的（只列出）",
    "no_citation": "沒有引用美國專利的專利（只列出）",
    "no_class": "有引用、被引專利一個類別都不剩的專利（只列出）",
    "partly": "只有一部分被引專利有類別的專利（只列出）",
}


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

    return [
        *r61.hashed_functions(),
        # by method: a class of ``__main__`` has no source under ``python -i``
        Patent.known, class_of, originality, load_patents, assignee_digest,
        window_of, patents_on, orig_of, ranked, june_ends, load, segment_ends,
        segment_window, plan_cj1, engines, _prerequisites, run_portfolio, Inputs.load,
    ]  # fmt: skip


def _overlap_definitions() -> dict[str, Any]:
    return {
        "lists": list(OVERLAPS),
        "tools": {name: list(pair) for name, pair in OVERLAP_TOOLS.items()},
        CE1: [r61.HYPOTHESES[CE1], r61.VERSION, r61.definitions_sha256()],
        AQ2: [r32.HYPOTHESES[AQ2], r32.VERSION, r32.definitions_sha256()],
        AB1: [r20.HYPOTHESES[AB1], r20.VERSION, r20.definitions_sha256()],
        BU1: [r55.HYPOTHESES[BU1], r55.VERSION, r55.definitions_sha256()],
        # of round64_research only what is used: CH1's own changes are not CJ1's
        "code": _sources([r64.ce1_names, r64.month_returns, r61.first_names,
                          r61.bu1_names, r61.bu1_event, r55.aq2_order,
                          r32.other_names, r14.quarter_events, joined_statements]),
        "share": [r10.VERSION, r10.definitions_sha256()],
    }  # fmt: skip


def definitions() -> dict[str, Any]:
    report = lib.research_report()
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "month_end": [MONTH_END_RULE, EVENT_MONTH],
            "patents": {
                "tables": [
                    PATENT_TABLE,
                    ASSIGNEE_TABLE,
                    CLASS_TABLE,
                    CITATION_TABLE,
                    list(CITATION_COLUMNS),
                ],
                "type": PATENT_TYPE,
                "available": [AVAILABLE_RULE, ALWAYS_AVAILABLE],
                "window": [WINDOW_RULE, WINDOW_YEARS],
                "company": [COMPANY_RULE, OWNED],
                "matching": [ASSIGNEE_RULE, ASSIGNEE_SHA256, REGISTERED_ROWS],
            },
            "originality": {
                "rule": [CLASS_RULE, SCHEME],
                "left_out": LEFT_OUT_SECTION,
                "split": [SPLIT_PREFIX, SPLIT_FROM],
                "classes": list(REGISTERED_CLASSES),
                "no_value": NO_VALUE_RULE,
            },
            "orig": {
                "formula": [RANK_KEY, ORIG_RULE, MIN_PATENTS, DIGITS],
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
                "other_classes": [OTHER_CLASSES, OTHER_CLASSES_NAMES],
                "few_patents": FEW_PATENTS,
                "gone": [list(GONE_KEYS), GONE_NAMES],
                "top_industries": TOP_INDUSTRIES,
                "overlaps": _overlap_definitions(),
                "mainstream": [ms.MEMBERS_SHA256, ms.REMAP_2023, ms.REMAP_BEFORE],
                "tools": {
                    module.__name__: [module.VERSION, module.definitions_sha256()]
                    for module in (r5, r14, r15, r23, r37, r50)
                },
                "registered": [
                    REGISTERED_DAYS,
                    REGISTERED_EQUITY_DAYS,
                    list(REGISTERED_KEYS),
                    {str(k): list(v) for k, v in REGISTERED_EVENTS.items()},
                    REGISTERED_SHARE,
                    FEW_NAMES,
                ],
                "checks": [CHECK_RULE, list(ASKED_CHECKS)],
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": [REASON_NAMES, EVENT_NAMES, CHECK_NAMES, SPEARMAN_NAMES],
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


# --- 第 2～5 點: the patents and what they cite ------------------------------------------


@dataclass(frozen=True, slots=True)
class Patent:
    """One utility patent of one or more companies: by treatment of the
    classes, (its different classes, the cited patents with one left)."""

    patent_id: str
    granted: date
    available: date | None
    rule: str
    companies: tuple[int, ...]
    cited: dict[tuple[bool, bool], tuple[int, int]]

    def known(self, day: date) -> bool:
        """AVAILABLE_RULE."""

        return self.rule == ALWAYS_AVAILABLE or (
            self.available is not None and self.available <= day
        )


def class_of(code: str, classes: tuple[bool, bool]) -> str | None:
    """CLASS_RULE of one code; None: left out."""

    leave_out, merge = classes
    if leave_out and code.startswith(LEFT_OUT_SECTION):
        return None
    return SPLIT_FROM if merge and code.startswith(SPLIT_PREFIX) else code


def originality(
    cited: Mapping[str, Iterable[str]], classes: tuple[bool, bool]
) -> tuple[int, int]:
    """第 4 點: (the different classes of the ``cited`` patents, the cited
    patents with one); (0, 0) is no value."""

    every: set[str] = set()
    having = 0
    for codes in cited.values():
        mine = {class_of(code, classes) for code in codes} - {None}
        having += bool(mine)
        every |= mine
    return len(every), having


def load_patents(
    db: Path, first: date, end: date, moved: Mapping[int, int]
) -> tuple[list[Patent], dict[str, int]]:
    """第 2～5 點: the companies' utility patents granted ``first`` .. ``end``,
    by grant date, and CHECK_RULE's counts of them.  ``moved``: a joined
    transfer's old id -> new id.  Unlike CE1's reading a patent without a class
    of its own is kept: only the cited patents' classes count here."""

    span = (PATENT_TYPE, first.isoformat(), end.isoformat())
    where = "p.patent_type = ? and p.patent_date >= ? and p.patent_date <= ?"
    facts: dict[str, tuple] = {}
    owners: dict[str, list[int]] = defaultdict(list)
    checks: Counter = Counter()
    cited_of: dict[str, dict] = {}
    con = lib.connect_read_only(db)
    try:
        for pid, granted, available, rule, own, parent in con.execute(
            "select p.patent_id, p.patent_date, p.available_date, p.available_rule, "
            f"a.instrument_id, a.parent_instrument_id from {PATENT_TABLE} p "
            f"cross join {ASSIGNEE_TABLE} a on a.patent_id = p.patent_id "
            f"where {where} and {OWNED}",
            span,
        ):
            company = own if own is not None else parent
            owners[pid].append(moved.get(company, company))
            facts[pid] = (granted, available, rule)
        # the patents first: the citations and classes of others are in the
        # same tables, and one patent's rows come together
        rows = con.execute(
            f"select c.patent_id, c.cited_patent_id, k.class_code from {PATENT_TABLE} p "
            f"cross join {CITATION_TABLE} c on c.patent_id = p.patent_id "
            f"left join {CLASS_TABLE} k on k.patent_id = c.cited_patent_id "
            f"and k.scheme = ? where {where} and exists (select 1 from "
            f"{ASSIGNEE_TABLE} a where a.patent_id = p.patent_id and {OWNED})",
            (SCHEME, *span),
        )
        for pid, part in groupby(rows, key=lambda row: row[0]):
            if pid in cited_of:
                raise ValueError("a patent's citations are not read together")
            cited: dict[str, set[str]] = defaultdict(set)
            for _pid, other, code in part:
                mine = cited[other]
                if code is not None:
                    mine.add(code)
            unclassed = sum(not codes for codes in cited.values())
            cited_of[pid] = {
                classes: originality(cited, classes)
                for classes in (REGISTERED_CLASSES, *OTHER_CLASSES.values())
            }
            checks["citations"] += len(cited)
            checks["unclassed"] += unclassed
            checks["self_cited"] += pid in cited
            checks["partly"] += 0 < unclassed < len(cited)
            checks["no_class"] += not cited_of[pid][REGISTERED_CLASSES][0]
    finally:
        con.close()
    checks["patents"] = len(facts)
    checks["no_citation"] = len(facts) - len(cited_of)
    for ids in owners.values():
        checks["companies"] += len(set(ids)) > 1
        checks["repeated"] += len(set(ids)) < len(ids)
    patents = [
        Patent(pid, r61._day(granted), r61._day(available), rule,
               tuple(sorted(set(owners[pid]))), cited_of.get(pid, {}))
        for pid, (granted, available, rule) in facts.items()
    ]  # fmt: skip
    patents.sort(key=lambda p: (p.granted, p.patent_id))
    found = r61.table_checks(db)
    checks.update(both=found["both"], rules=found["rules"])
    return patents, dict(checks)


def assignee_digest(db: Path) -> str:
    """ASSIGNEE_RULE."""

    digest = hashlib.sha256()
    con = lib.connect_read_only(db)
    try:
        for row in con.execute(
            "select a.patent_id, a.assignee_sequence, a.instrument_id, "
            f"a.parent_instrument_id from {ASSIGNEE_TABLE} a where {OWNED} "
            "order by a.patent_id, a.assignee_sequence"
        ):
            text = "|".join("" if value is None else str(value) for value in row)
            digest.update(f"{text}\n".encode())
    finally:
        con.close()
    return digest.hexdigest()


def matching_problems(db: Path) -> list[str]:
    """The registered matching and the tables' rows, before the bars."""

    con = lib.connect_read_only(db)
    try:
        found = {
            table: con.execute(f"select count(*) from {table}").fetchone()[0]
            for table in REGISTERED_ROWS
        }
    finally:
        con.close()
    out = [
        f"{db}: {table} has {found[table]:,} rows, {n:,} registered (#{DESIGN})"
        for table, n in REGISTERED_ROWS.items()
        if found[table] != n
    ]
    digest = assignee_digest(db)
    if digest != ASSIGNEE_SHA256:
        out.append(
            f"{db}: the companies of {ASSIGNEE_TABLE} are not the registered ones "
            f"(sha256 {digest[:16]}…, {ASSIGNEE_SHA256[:16]}… registered, #{DESIGN}): "
            "the matching was run again"
        )
    return out


# --- 第 6 點: orig ---------------------------------------------------------------------


@dataclass(frozen=True)
class Signal:
    """One company on one T."""

    value: float | None
    reason: str | None
    patents: int  # with an originality
    citations: float | None  # the mean of the cited patents with a class left


def window_of(day: date) -> tuple[date, date]:
    """WINDOW_RULE: the first and the last grant date."""

    return date(day.year - WINDOW_YEARS, 1, 1), date(day.year - 1, 12, 31)


def patents_on(patents: list[Patent], day: date) -> tuple[dict[int, list[Patent]], int]:
    """T's patents by company, and the ones of the window not available on T."""

    first, last = window_of(day)
    low = bisect_left(patents, first, key=lambda p: p.granted)
    high = bisect_right(patents, last, key=lambda p: p.granted)
    out: dict[int, list[Patent]] = defaultdict(list)
    late = 0
    for patent in patents[low:high]:
        if not patent.known(day):
            late += 1
            continue
        for company in patent.companies:
            out[company].append(patent)
    return dict(out), late


def orig_of(
    patents: Iterable[Patent], classes: tuple[bool, bool] = REGISTERED_CLASSES
) -> Signal:
    """第 5、6 點 on one company's patents of the window."""

    found = [p.cited.get(classes, (0, 0)) for p in patents]
    if not found:
        return Signal(None, "no_patent", 0, None)
    valued = [pair for pair in found if pair[0]]
    n = len(valued)
    citations = sum(having for _codes, having in valued) / n if n else None
    if n < MIN_PATENTS:
        return Signal(None, "few", n, citations)
    return Signal(round(sum(c for c, _h in valued) / n, DIGITS), None, n, citations)


def ranked(day: date, found: Mapping[int, Signal]) -> list[int]:
    """ORDER: the valued, the first first."""

    keys = tuple(HYPOTHESES["CJ1"]["keys"])
    rows = [
        (r5.order_key({RANK_KEY: s.value}, keys, pr.tie_break(day, i)), i)
        for i, s in found.items()
        if s.value is not None
    ]
    return [i for _key, i in sorted(rows)]


# --- the context --------------------------------------------------------------------


@dataclass
class Context(r61.Context):
    """CE1's context (its patents with their own class are ``patents``)
    without BL1's tables, CJ1's patents and AQ2's and AB1's statements."""

    citing: list[Patent] = field(default_factory=list)
    aq2: Any = None  # round32_research.Context, AQ2 and AB1


def joined_statements(
    rows: Mapping[int, list], moved: Mapping[int, int]
) -> dict[int, list]:
    """JOIN_RULE for AQ2's and AB1's statements: one row a period, the new
    id's first, by announcement as loaded."""

    out: dict[int, list] = {}
    for iid, mine in rows.items():
        if iid not in moved:
            out[iid] = list(mine)
    for old, new in moved.items():
        have = {row.period_end for row in out.get(new, ())}
        extra = [row for row in rows.get(old, ()) if row.period_end not in have]
        if extra:
            both = [*out.get(new, ()), *extra]
            out[new] = sorted(both, key=lambda row: (row.announced, row.period_end))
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
    panel = base.market.panel
    moved = r61.moved_ids(panel)
    first = window_of(FIRST_SIGNAL)[0]
    citing, checks = timed("citations", lambda: load_patents(db, first, end, moved))
    patents, _checks = timed("ce1", lambda: r61.load_patents(db, first, end, moved))
    grants, q4 = timed(
        "bu1",
        lambda: (
            r61.joined_grants(r55.load_grants(db, end), moved),
            r61.joined_q4(r55.load_q4(db, end), moved),
        ),
    )
    statuses = r15.load_statuses(db)
    ids = {**panel.series, **dict.fromkeys(moved)}  # the old ids' rows too
    aq2 = timed(
        "statements",
        lambda: r32.Context(
            base,
            {},
            joined_statements(r32.load_quarter_statements(db, ids, end), moved),
            joined_statements(r15.load_statements(db, ids, end), moved),
            statuses,
        ),
    )
    groups = timed(
        "members",
        lambda: ms.build_context(base.market, ms.read_members(members, end)),
    )
    return Context(
        base, end, patents, checks, grants, q4, groups=groups, statuses=statuses,
        load_seconds=seconds, citing=citing, aq2=aq2,
    )  # fmt: skip


# --- one segment ----------------------------------------------------------------------


_timed = r23._timed
_num, _labels, _cell = r55._num, r55._labels, r55._cell
taiex_days = r55.taiex_days
_summary = r55._summary
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
industries_of = r50.industries_of
_window_facts = r5._window_facts
_group_labels = r15._group_labels
_by_year = r61._by_year


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)


def june_ends(ends: list[date]) -> list[date]:
    """MONTH_END_RULE: every T, whatever the segment."""

    return [d for d in ends if d.month == EVENT_MONTH and d >= FIRST_SIGNAL]


def segment_ends(ends: list[date], segment: str) -> list[date]:
    """SEGMENT_RULE: the June T of the segment."""

    first_day, last_day = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return [d for d in june_ends(ends) if start <= d <= last_day]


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


def plan_cj1(ctx: Any, segment: str, last: int, keep_rows: bool = True) -> Plan:
    """CJ1 on the segment's June T: ``orig`` in T's population large first
    among the valued, 20, held to the next June T; the population and the
    sub-population on the same days; the listed parts."""

    panel, sessions = ctx.panel, ctx.panel.sessions
    top = HYPOTHESES["CJ1"]["top"]
    ends = r61.month_ends(taiex_days(ctx), ctx.end)
    every = june_ends(ends)
    following = dict(zip(every, every[1:]))
    before = dict(zip(every[1:], every))

    def signals(day: date, ids: list[int]):
        mine, late = patents_on(ctx.citing, day)
        return mine, {i: orig_of(mine.get(i, ())) for i in ids}, late

    def population(day: date) -> list[int]:
        found = lib.universe(panel, day, MIN_LOTS)
        return [item.instrument_id for item, _k in found]

    out = Plan()
    previous: list[int] | None = None
    for day in segment_ends(ends, segment):
        at = r61._session_at(sessions, day)
        if previous is None and day in before:  # the T before the segment's first
            earlier = before[day]
            _mine, found, _late = signals(earlier, population(earlier))
            previous = ranked(earlier, found)[:top]
        ids = population(day)
        mine, found, late = _timed(ctx, RANK_KEY, lambda: signals(day, ids))
        subset = ranked(day, found)
        names = subset[:top]
        out.events.append(
            {
                "signal_date": day.isoformat(),
                "names": len(names),
                # a T on the segment's last session is not bought
                "bought": at + 1 <= last,
                "late": late,
                **listed_event(
                    ctx, ends, at, day, mine, found, subset, names, previous
                ),
            }
        )
        previous = names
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
            signal = found[iid]
            values = {
                "orig": signal.value,
                "patents": signal.patents,
                "citations": signal.citations,
            }
            tie = pr.tie_break(day, iid)
            out.rows.append(r15._pick_row(ctx, day, place, iid, values, tie))
    return out


# --- the listed parts ---------------------------------------------------------------


def quarter_on(sessions: list[date], at: int) -> date | None:
    """OVERLAP_RULE: the quarter of the latest deadline on or before T."""

    found = [quarter for e, quarter in r14.quarter_events(sessions) if e <= at]
    return found[-1] if found else None


def spread(values: list[int]) -> list[float] | None:
    """Least, quartiles, most."""

    if not values:
        return None
    if len(values) == 1:
        return [float(values[0])] * 5
    quarters = statistics.quantiles(values, n=4, method="inclusive")
    return [float(v) for v in (min(values), *quarters, max(values))]


def listed_event(
    ctx, ends, at, day, mine, found, subset, names, previous
) -> dict[str, Any]:
    """The listed parts of one T; nothing here moves a pick, nothing here
    reads a bar after T."""

    top = HYPOTHESES["CJ1"]["top"]
    ids = list(found)
    members = lib.universe(ctx.panel, day, MIN_LOTS)
    reasons = Counter(s.reason for s in found.values())
    gone: Counter = Counter()
    for iid, signal in found.items():
        kind = r61.gone_kind(ctx, iid)
        if kind is not None:
            gone[kind] += 1
            gone[f"{kind}_missing"] += signal.value is None
    values = Counter(found[i].value for i in subset)
    counts = [found[i].patents for i in names]
    vectors = r61.technology_on(ctx, ends, day).counts
    classes = {r61.main_class(vectors[i]) for i in names if vectors.get(i)}

    def differing() -> dict[str, int]:
        out = {}
        for key, treated in OTHER_CLASSES.items():
            other = {i: orig_of(mine.get(i, ()), treated) for i in ids}
            out[key] = len(set(names) - set(ranked(day, other)[:top]))
        return out

    quarter = quarter_on(ctx.panel.sessions, at)
    others = {
        CE1: _timed(ctx, CE1, lambda: r64.ce1_names(ctx, ends, day, ids)),
        AQ2: set() if quarter is None else r55.aq2_order(ctx, day, members, quarter)[0],
        AB1: set() if quarter is None
        else r32.other_names(ctx.aq2, AB1, day, members, quarter),
        BU1: _timed(ctx, BU1, lambda: r61.bu1_names(ctx, at)),
    }  # fmt: skip
    orig = [found[i].value for i in subset]
    return {
        "members": len(ids),
        "patented": len(ids) - reasons["no_patent"],
        **{key: reasons[key] for key in MISSING_ORDER},
        "valued": len(subset),
        "values": len(values),
        "tie": values[found[names[-1]].value] if len(names) == top else None,
        "patents": spread(counts),
        "under": sum(n < FEW_PATENTS for n in counts),
        "main_classes": len(classes),
        "no_main_class": sum(not vectors.get(i) for i in names),
        "repeat": None if previous is None else len(set(names) & set(previous)),
        "differ": _timed(ctx, "other_classes", differing),
        "gone": {k: gone[k] for key in GONE_KEYS for k in (key, f"{key}_missing")},
        "industries": industries_of(ctx, day, names),
        "overlap": {n: overlap_share(names, others[n]) for n in OVERLAPS},
        "bu1": len(set(names) & others[BU1]) if names and others[BU1] else None,
        "spearman": {
            "citations": lib.spearman(orig, [found[i].citations for i in subset]),
            "patents": lib.spearman(orig, [found[i].patents for i in subset]),
        },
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
        "spearman": {
            key: _summary(_by_year(events, lambda e: e["spearman"][key]))
            for key in SPEARMAN_NAMES
        },
    }


# --- the registration's numbers -------------------------------------------------------


def segment_days(days: list[date], segment: str) -> int:
    """登記段「分段與檔數」's 交易日: the exploration from the first T, a later
    segment from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in days)


def overlap_versions() -> dict[str, list]:
    """Each overlap's (module, version) now against OVERLAP_TOOLS."""

    modules = {CE1: r61, AQ2: r32, AB1: r20, BU1: r55}
    return {
        name: [module, modules[name].VERSION, version]
        for name, (module, version) in OVERLAP_TOOLS.items()
        if modules[name].VERSION != version
    }


def event_row(event: dict[str, Any]) -> list[Any]:
    """REGISTERED_KEYS of one T."""

    counts, groups = event["patents"], event["industries"]
    values = {
        **{k: event[k] for k in REGISTERED_KEYS if k in event},
        "median": counts[2] if counts else None,
        "industries": groups["groups"],
        "top": [n for _group, n in groups["top"]],
    }
    return [values[key] for key in REGISTERED_KEYS]


def questions(
    events: list[dict[str, Any]],
    segment: str,
    taiex: list[date],
    sessions: list[date],
    checks: Mapping[str, Any],
) -> dict[str, Any]:
    """The cases to ask about before the exploration, one segment against the
    registration's tables."""

    first_day, end = SEGMENTS[segment]
    first_day = FIRST_SIGNAL if first_day is None else first_day
    days = [segment_days(taiex, segment), REGISTERED_DAYS[segment]]
    found = [e["signal_date"] for e in events]
    registered = [d for d in REGISTERED_EVENTS if first_day <= d <= end]
    theirs = [d.isoformat() for d in registered]
    ends = r61.month_ends(sessions, end)
    differs = sorted({d.isoformat() for d in segment_ends(ends, segment)} ^ set(found))
    window = segment_window(sessions, ends, segment)
    equity = [0 if window is None else window[1] - window[0] + 1,
              REGISTERED_EQUITY_DAYS[segment]]  # fmt: skip
    rows, off = [], []
    for e in events:
        numbers = REGISTERED_EVENTS.get(date.fromisoformat(e["signal_date"]))
        if numbers is None:
            continue
        rows.append({"day": e["signal_date"], "mine": event_row(e),
                     "registered": list(numbers)})  # fmt: skip
        valued = numbers[REGISTERED_KEYS.index("valued")]
        if abs(e["valued"] - valued) > valued * REGISTERED_SHARE:
            off.append([e["signal_date"], e["valued"], valued])
    few = [[e["signal_date"], e["valued"]] for e in events if e["valued"] < FEW_NAMES]
    checks = {**checks, "late": sum(e["late"] for e in events)}
    data = {key: checks[key] for key in ASKED_CHECKS if checks.get(key)}
    versions = overlap_versions()
    return {
        "days": days,
        "equity_days": equity,
        "session_days": segment_days(sessions, segment),
        "events": [found, theirs],
        "sessions_differ": differs,
        "rows": rows,
        "off": off,
        "few": few,
        "data": data,
        "versions": versions,
        "ask": bool(
            days[0] != days[1] or equity[0] != equity[1] or found != theirs or differs
            or off or few or data or versions
        ),
    }  # fmt: skip


# --- the account and the verdict --------------------------------------------------------


def engines(ctx: Any, planned: Plan, first: int, last: int) -> tuple:
    """(CJ1 ``top`` 20, the population, the sub-population 1/n each)."""

    top = HYPOTHESES["CJ1"]["top"]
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
    """CJ1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_cj1(ctx, segment, last, keep_rows=not coverage_only)
    result["window"]["event_days"] = len(planned.events)
    result["window"]["signal_days"] = sum(bool(e["names"]) for e in planned.events)
    result["window"]["bought_days"] = len(planned.picks)
    result.update(_listed(planned.events))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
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


def _spread_cell(values: list[float] | None) -> str:
    return "—" if values is None else "／".join(f"{v:g}" for v in values)


def event_lines(events: list[dict[str, Any]], labels: dict[str, str]) -> list[str]:
    counts = table_lines(
        ["T", "母體", "有專利", *(REASON_NAMES[k] for k in MISSING_ORDER), "有值",
         "不同的值", "第 20 名同值", "名單", "名單件數：最少／四分位／最多", "不到 10 件",
         "和前一年相同", "主要類別", "無主要類別"],
        (
            [e["signal_date"], e["members"], e["patented"],
             *(e[k] for k in MISSING_ORDER), e["valued"], e["values"], e["tie"],
             e["names"], _spread_cell(e["patents"]), e["under"], e["repeat"],
             e["main_classes"], e["no_main_class"]]
            for e in events
        ),
    )  # fmt: skip
    names = table_lines(
        ["T", "產業（前 3）", "產業數", "未知",
         *(f"{OTHER_CLASSES_NAMES[k]}：不同" for k in OTHER_CLASSES),
         *(f"和 {n} 的重疊" for n in OVERLAPS),
         *(f"Spearman：{name}" for name in SPEARMAN_NAMES.values())],
        (
            [e["signal_date"], _industry_cell(e["industries"], labels),
             e["industries"]["groups"], e["industries"]["unknown"],
             *(e["differ"][k] for k in OTHER_CLASSES),
             *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
             *(_num(e["spearman"][k]) for k in SPEARMAN_NAMES)]
            for e in events
        ),
        2,
    )  # fmt: skip
    return [*counts, "", *names]


def listed_lines(result: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """The listed parts (no return after T)."""

    overlap, rho = result.get("overlap") or {}, result.get("spearman") or {}
    notes = ("events", "previous", "main_classes", "other_classes", "industries",
             "overlaps", "spearman")  # fmt: skip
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
                    [f"和 {n} 的重疊", part.get("days", 0), _pct(part.get("mean"), 1),
                     part.get("apart", 0)]
                    for n in OVERLAPS
                    for part in [overlap.get(n) or {}]
                ),
                *(
                    [f"`orig` 和{name}的 Spearman", part.get("days", 0),
                     _num(part.get("mean")), None]
                    for key, name in SPEARMAN_NAMES.items()
                    for part in [rho.get(key) or {}]
                ),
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


def _subset_lines(result: dict[str, Any]) -> list[str]:
    """第 9 點: beside the verdict, not judged."""

    if "excess" not in result:
        return []
    mine, sub = result["excess"][POPULATION], result["excess"][SUBSET]
    return [
        f"- 對母體的超額（判定）日均 {_pct(mine['mean'], 3)}、t {_t(mine['t'])}；"
        f"**對有值子母體的超額（只列出）日均 {_pct(sub['mean'], 3)}、t {_t(sub['t'])}**："
        "基準母體含沒有專利的公司，只贏母體可能只是因為「有專利」"
    ]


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
        *_subset_lines(result),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、持有到下一個 6 月 T",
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
            _excess_line("超額（對有值子母體，只列出）", e[SUBSET]),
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
            key: {k: part.get(k) for k in ("days", "mean")}
            for key, part in (result.get("spearman") or {}).items()
        },
        "names": statistics.fmean(with_list) if with_list else None,
    }


def _overview_line(name: str, row: dict[str, Any], judged: bool) -> str:
    e, x = row.get("excess") or {}, row.get("taiex_excess") or {}
    sub = row.get("subset_excess") or {}
    verdict = (row["verdict"] or "—") if judged else "只列出"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {HYPOTHESES[name]['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} "
        f"| {_pct(sub.get('mean'), 3)} | {_t(sub.get('t'))} |"
    )


def _listed_overview(name: str, row: dict[str, Any]) -> list[str]:
    lines = []
    if row.get("names") is not None:
        lines.append(f"- {name} 每次調倉的名單檔數：平均 {lib.num(row['names'], 1)}")
    for other, part in (row.get("overlaps") or {}).items():
        if part.get("days"):
            lines.append(
                f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}"
                f"（{part['days']:,} 個 T，不計入 {part.get('apart', 0):,} 個）"
            )
    for key, part in (row.get("spearman") or {}).items():
        if part.get("days"):
            lines.append(
                f"- {name} 的 `orig` 和{SPEARMAN_NAMES[key]}的 Spearman：平均 "
                f"{_num(part['mean'])}（{part['days']:,} 個 T）"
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
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第六十五輪：CJ1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：X7 的事件日帳戶（`explore_research.simulate_events`），事件日是每年 6 月的最後一個 "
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
        "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 | 對有值子母體超額（只列出） | t |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |",
    ]
    rows = report["hypotheses"]
    lines += ["", "## 判定", "", *head]
    lines += [_overview_line(name, row, judged=True) for name, row in rows.items()]
    lines += ["", f"{OVERLAP_NOTE['subset']}。"]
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
    "- 只數檔數、日期與計數；和 CE1 的重疊要用前一個月底與 T 的收盤，沒有任何一欄用到 T 之後的日線；不跑模擬",
    f"- CJ1：{DEGENERATE['CJ1']}",
    "- 和登記段對照：段內交易日數研究 DB 的 TAIEX 日期，探索段從 2013-06-28、驗證段從 2020-01-02 數到段末；"
    "有淨值的交易日從段內第一個 T 的下一個交易日起；T 另以日線的交易日（`Panel.sessions`）數一次，列出兩邊不同的日子",
    "- 每個 T 那張表的口徑差：登記段的母體是近似（往前 20 個交易日都有列；工具取這一檔自己的最近 20 根，另有日線排除清單）；"
    "登記段的轉板照代號與日線期間接，工具用 `join_transfers`；產業數登記段用 `instruments.industry`，"
    "工具用 #779 成員表、一檔有幾個產業碼時每個碼各算一次；"
    "和 BU1 相同，登記段用近似母體，工具用 `evidence_lib.universe`",
    "- 類別換一種處理的三欄：登記段的「14～19 檔相同」是兩個都不處理的那一種，計數腳本判斷「算不算得出值」時一律不看 Y 部，"
    "也沒有數過「只保留 Y 部」；本工具每一種都照自己的類別判斷，可能差一點",
    "- 探索段前先提問的情況，出現任一種就在工具單提問、不跑探索段：段內交易日數、有淨值的日數或 T 和登記段不同、兩種日曆數的 T 不同；"
    "任一個 T 的有值檔數差超過 10% 或不足 20；資料的檢查有非預期的值；重疊用的模組版本不是第 1 版。"
    "名稱對照或四張美國專利表的列數不同時，讀日線之前就拒絕",
)


def _registered_cell(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return "、".join(str(n) for n in value)
    return f"{value:g}" if isinstance(value, float) else value


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = part["hypotheses"]["CJ1"].get("questions")
        if not q:
            continue
        days, equity, (mine, theirs) = q["days"], q["equity_days"], q["events"]
        lines += [
            f"### {SEGMENT_NAMES[segment]}（要提問：{_cell(q['ask'])}）",
            "",
            *table_lines(
                ["項目", "本工具", "登記段", "不同"],
                [
                    ["段內交易日（TAIEX）", *days, days[0] != days[1]],
                    ["有淨值的交易日", *equity, equity[0] != equity[1]],
                    ["日線的交易日（並列）", q["session_days"], None, None],
                    ["T 的數目", len(mine), len(theirs), len(mine) != len(theirs)],
                    ["T", _joined_text(mine), _joined_text(theirs), mine != theirs],
                ],
            ),
            "",
            *table_lines(
                ["T", "來源", *(EVENT_NAMES[k] for k in REGISTERED_KEYS)],
                (
                    [row["day"], label, *map(_registered_cell, row[key])]
                    for row in q["rows"]
                    for label, key in (("本工具", "mine"), ("登記段", "registered"))
                ),
                2,
            ),
            "",
            f"- 兩種日曆數的 T 不同的日子：{_joined_text(q['sessions_differ'])}",
            "- 有值檔數差超過 10% 的 T："
            + _joined_text(f"{d}（{n}，登記 {r}）" for d, n, r in q["off"]),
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
        f"# 新策略探索 第 {body['round']} 輪 CJ1 資料覆蓋（"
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
        row = part["hypotheses"]["CJ1"]
        window, seconds = row["window"] or {}, row.get("seconds") or {}
        late = sum(e["late"] for e in row.get("events") or [])
        checks = {**part["checks"], "late": late}
        cited = checks.get("citations", 0)
        unclassed = checks.get("unclassed", 0) / cited if cited else None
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
            *r61.adjust_lines(part["adjusted"]),
            "",
            *table_lines(
                ["資料的檢查（2008 年到段末核准的專利）", "數"],
                ([CHECK_NAMES[k], checks.get(k, 0)] for k in CHECK_NAMES),
            ),
            "",
            f"- 被引專利沒有任何類別的比例 {_pct(unclassed, 1)}（占引證列）",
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

    def load(self, segment: str, out: Path) -> Context:
        end = SEGMENTS[segment][1]
        return load(self.db, self.members, LOAD_FROM, end, out / RAW_DIR_NAME)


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
        "checks": ctx.checks,
        "hypotheses": {},
    }
    for name in HYPOTHESES:
        result = run_portfolio(ctx, inputs.db, name, segment, coverage_only=True)
        result["questions"] = questions(
            result.get("events") or [], segment, taiex_days(ctx), ctx.panel.sessions,
            ctx.checks,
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
    """Every run needs the four US patent tables with the columns read (CE1's,
    and the citations'), and those of BU1's, AQ2's and AB1's lists."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第六十五輪 CJ1 的假設」)"
    problems = r61.table_problems(db)
    if not problems:
        found = r50.columns_of(db, CITATION_TABLE)
        problems = [
            f"{db}: the {CITATION_TABLE} table has no {column} column {where}"
            for column in CITATION_COLUMNS
            if column not in found
        ]
        if "assignee_sequence" not in r50.columns_of(db, ASSIGNEE_TABLE):
            problems.append(
                f"{db}: the {ASSIGNEE_TABLE} table has no assignee_sequence column {where}"
            )
    problems += r55.table_problems(db)
    if not r23.has_table(db, "fundamental_snapshots"):
        problems.append(f"{db} has no fundamental_snapshots table {where}")
    return problems


def data_problems(inputs: Inputs) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table, the
    tables, then the registered matching and the tables' rows."""

    db = inputs.db
    problems = [*ms.members_problems(inputs.members), *table_problems(db)]
    return problems or matching_problems(db)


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
        help="exploration (required, not with --coverage-only): CJ1; each runs "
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
    inputs = Inputs(db, Path(args.members) if args.members else ms.members_path(db))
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
