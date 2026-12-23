"""Round 66 of the new-strategy exploration: CK1 (#1822).

docs/spec/evidence.md 第六十六輪：CK1 and 第六十六輪實作釋義: the hypothesis was
registered (commit ``7ee467d6``, #1815, decision 7989435142) before anyone ran
a tool on it.  Nothing here is a command-line option: a change of a definition
is a new code.

It is in no other tool's ``HYPOTHESES``: their ``definitions_sha256`` hash the
whole table.  CK1 is BU1's and CJ1's yearly account (``explore_research.
simulate_events``, ``top`` 20) on the last TAIEX session of June.  The month
ends, the joined transfers and BU1's list are ``round61_research``'s, CJ1's
list ``round65_research``'s, AQ2's ``round55_research``'s, the reading of the
name map ``round64_research``'s; the population, the loading, ``explore_judge``,
the industries, the gate and the ledgers are imported too.  New here are only
the reading of the trademarks and the total assets, ``trat``, the size list and
the listed parts.

Each June's T (≥ 2014-06-30, after its close), y its year:

- n_i: the different register numbers of company i (a subsidiary's its
  parent's) announced in y-1 and available on T, ``mark_type`` '0' only;
- trat_i = n_i / the total assets of (y-1)-12-31 announced by T; n_i = 0 or no
  total assets: missing;
- large first, ties by sha256(<T>:<instrument_id>); the first 20, 1/20 of
  T+1's cash each, held to the next June T's close;
- the size list: of the same valued names the 20 with the smallest total
  assets, the same account.

``explore_judge`` judges with t ≥ 2 on the exploration and the fixed
Bonferroni t ≥ 3.520 (116 hypotheses) on the validation.  The excess over the
size list and over the valued sub-population stand beside every verdict, and
SIZE_SENTENCE when the first is not above 0 (第 9、10 點).  Before the used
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
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import industry_members as im  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round32_research as r32  # noqa: E402
import round42_research as r42  # noqa: E402
import round50_research as r50  # noqa: E402
import round55_research as r55  # noqa: E402
import round61_research as r61  # noqa: E402
import round64_research as r64  # noqa: E402
import round65_research as r65  # noqa: E402

VERSION = 1
DESIGN = "1822"
TOOL = "round66_research"
REGISTRATION_COMMIT = "7ee467d6"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1815#issuecomment-7989435142"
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
    "the next; the bars, the trademarks, the statements, the overlap's rows and "
    "the member snapshots read to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第六十六輪: 1 − Φ(z) = 0.025 ÷ 116, z = 3.5203, 3.520 to the 3rd decimal;
# fixed, not computed when run.
VALIDATION_MIN_T = 3.520
ROUND = 66
ROUND_SIZE = 1
CUMULATIVE = 116  # the 115 of round 65's paragraph and CK1
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context, join_transfers), the trademarks announced "
    "from the first T's window to the last day, the year-end total assets "
    "announced to the last day, the name map, CJ1's, BU1's and AQ2's own rows, "
    "the member snapshots to the last day, the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
SMALL = "smallest_assets"
TAIEX = pr.TAIEX
ACCOUNTS = ("CK1", POPULATION, SUBSET, SMALL)  # engines' order
EVENTS = "events"
HIGH, LOW = r5.HIGH, r5.LOW

# 第 11 點 and evidence.md 開頭「還原」「轉板」, as CE1's and CJ1's
JOIN_TRANSFERS = r61.JOIN_TRANSFERS
CAPITAL_REDUCTION = r61.CAPITAL_REDUCTION
ADJUST_RULE = r61.ADJUST_RULE
JOIN_RULE = (
    "a joined transfer (research_report.transfer_pairs) is one company under the "
    "new id on every day: its trademarks joined, one of both ids once; of a "
    "year-end both ids have, the new id's row"
)

# 第 1 點
FIRST_SIGNAL = date(2014, 6, 30)
EVENT_MONTH = 6
MONTH_END_RULE = (
    f"{r61.MONTH_END_RULE}; T: the ones of month EVENT_MONTH only, from FIRST_SIGNAL"
)

# 第 2、3 點
MARK_TABLE = "trademark_registrations"
MARK_KEY = ("volume", "issue", "register_number", "owner_seq")
MARK_FIELDS = (
    *MARK_KEY, "mark_type", "announce_date", "available_date", "available_rule",
    "instrument_id", "parent_instrument_id",
)  # fmt: skip
MARK_TYPE = "0"
KNOWN_RULE = "second_session_after_announce"
AVAILABLE_RULE = "available_date <= T; a NULL is never available"
WINDOW_YEARS = 1
WINDOW_RULE = (
    "T of year y: the trademarks announced (y-WINDOW_YEARS)-01-01 .. (y-1)-12-31, "
    "both included, MARK_TYPE only"
)
OWNED = "(instrument_id is not null or parent_instrument_id is not null)"
COMPANY_RULE = (
    "each row's instrument_id, else its parent_instrument_id; n_i is the number of "
    "different register_number: a mark once whatever its classes, once a company, "
    "once for each of several companies; one registered before the listing counts"
)
# 第 13 點 and 第六十六輪實作釋義「對到的件數與雜湊」: another content is refused
# before the bars.
MARKS_SHA256 = "c26da9c5c2346365db7600bb3cc995b79323c97017f1320d27a6884e10eba9c1"
MARKS_RULE = (
    "sha256 of MARK_FIELDS joined by '|' and '\\n' (a NULL empty) of every row with "
    "either id, by MARK_KEY: volume, issue and owner_seq as integers, "
    "register_number by its text's bytes; the dates YYYY-MM-DD"
)
REGISTERED_ROWS = {"rows": 484_085, "matched": 57_127, "marks": 57_117}

# 第 4、5 點
STATEMENT_TABLE, STATEMENT_SOURCE = r55.STATEMENT_TABLE, r55.STATEMENT_SOURCE
FISCAL, Q4, ASSETS = r55.FISCAL, r55.Q4, r32.ASSETS
ASSETS_RULE = (
    "the STATEMENT_SOURCE row of fiscal period Q4 with period_end (y-1)-12-31 and "
    "announcement_date <= T: its total_assets (thousand NTD), used when > 0"
)
RANK_KEY = "trat"
MIN_MARKS = 1
TRAT_RULE = "trat_i = n_i / total_assets_i, not rounded; n_i >= MIN_MARKS"
# 第 6 點
NAME_RULE = (
    "a relation 'self' entry of the name map of the company's symbol (both ids of a "
    "joined transfer have the same one) with valid_from <= the window's last day and "
    "valid_to >= its first, a blank end open"
)
MISSING_ORDER = ("zero", "unknown", "no_assets")
MISSING_RULE = (
    "each name one: n_i = 0 and NAME_RULE: zero; n_i = 0 and no own name over the "
    "window (none at all, or only of other years): unknown; n_i >= "
    "MIN_MARKS without total assets: no_assets; missing: not in the sub-population "
    "nor the lists, in the population and the benchmark"
)

# 第 7、8 點
ORDER = (
    "by trat, large first among the valued of the population only, ties by "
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
# 第 9、10 點
SMALL_KEYS = (("assets", LOW),)
SMALL_RULE = (
    "the size list: of the names with trat valued the 20 with the smallest total "
    "assets of ASSETS_RULE, ties by the same hash, the same T and account rule; "
    "listed only, beside every verdict"
)
SUBSET_RULE = (
    "the sub-population: T's population members with trat valued, all of them, "
    "1/n each, the same account rule; listed only, beside every verdict"
)
SIZE_SENTENCE = "沒有證據顯示商標在公司大小之外有貢獻"
SIZE_RULE = (
    "SIZE_SENTENCE is written when CK1's mean daily excess over the size list is "
    "<= 0, whatever the verdict: the days and the arithmetic of the excess over the "
    "population, the mean not rounded; the verdict does not read it"
)

# the listed parts
GONE_KEYS, GONE_NAMES = r61.GONE_KEYS, r61.GONE_NAMES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
BIOTECH = "Biotechnology"
(CJ1,) = r65.HYPOTHESES  # the name is its own tool's
AQ2, BU1 = r65.AQ2, r65.BU1
OVERLAPS = (BU1, AQ2, CJ1)
OVERLAP_TOOLS = {
    BU1: ("round55_research", 1),
    AQ2: ("round32_research", 1),
    CJ1: ("round65_research", 1),
}
OVERLAP_RULE = (
    "each list on T's population of the same joined and adjusted panel: CJ1 "
    "round65_research.orig_of and ranked on the same T; AQ2 round55_research."
    "aq2_order on the quarter of round65_research.quarter_on, the rows announced by "
    "T; BU1 round61_research.bu1_names, the latest 3/31 event day on or before T, on "
    "that day's population; none before a list's own start; |CK1's list ∩ it| / "
    "CK1's names (round10_research.overlap_share); a T without either list not "
    "averaged, counted apart"
)
FEW_MARKS = 2
MORE_MARKS = 3
VARIANTS = {"own": "不併子公司", "three": "至少 3 件"}
VARIANTS_RULE = (
    "CK1's list again, own: the rows' instrument_id only; three: MORE_MARKS or more; "
    "each values its own names; CK1's names not in it"
)
SPEARMAN_RULE = "evidence_lib.spearman of trat and the total assets, among the valued"
ASSETS_PLACE_RULE = (
    "the median over the list of the share of the population's names with total "
    "assets that have less"
)
SHARE_RULE = "the most n_i of the valued / the sum of the valued's"
PREVIOUS_RULE = (
    "CK1's names also in the list of the June T before, built on the same panel "
    "when it is before the segment (counted only, not bought); none before "
    "FIRST_SIGNAL"
)
LISTED_RULES = {
    "events": (
        "each T: the population, the valued, each missing reason, the different "
        "values, the valued with the last name's value (a full list only); the "
        "list, its n_i (least, quartiles, most) and the names of FEW_MARKS or fewer"
    ),
    "share": SHARE_RULE,
    "assets_place": ASSETS_PLACE_RULE,
    "same_small": "CK1's names also in the size list",
    "previous": PREVIOUS_RULE,
    "variants": VARIANTS_RULE,
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "biotech": "the list's names in the BIOTECH group on T",
    "gone": r61.GONE_RULE,
    "subset": SUBSET_RULE,
    "small": SMALL_RULE,
    "size": SIZE_RULE,
    "invested": "the simulation's mean invested share and the unsold share",
    "overlaps": OVERLAP_RULE,
    "spearman": SPEARMAN_RULE,
}
# the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1354, VALIDATION: 1153}
REGISTERED_EQUITY_DAYS = {EXPLORATION: 1353, VALIDATION: 1037}
REGISTERED_KEYS = ("members", "valued", "median", "few", "place", "same_small",
                   "industries", "top", "biotech", "share", "repeat", "overlap")  # fmt: skip
# 每次換倉的檔數: 近似母體、有值、名單件數中位數、只有 1～2 件、名單總資產的百分位、
# 和總資產最小 20 檔相同、產業數、最大三個、其中生技、一家占全部件數（%）、和前一年相同、
# 和 BU1／AQ2／CJ1 相同
REGISTERED_EVENTS = {
    date(2014, 6, 30): (595, 192, 8.5, 2, 6, 12, 8, (12, 2, 1), 12, 10, None, (None, 0, 0)),
    date(2015, 6, 30): (427, 140, 6, 1, 19, 11, 12, (4, 3, 2), 4, 26, 2, (None, 0, 1)),
    date(2016, 6, 30): (340, 109, 10.5, 1, 34, 10, 13, (3, 2, 2), 3, 24, 2, (0, 1, 1)),
    date(2017, 6, 30): (427, 115, 6.5, 6, 18, 15, 11, (3, 3, 2), 2, 34.5, 3, (2, 1, 0)),
    date(2018, 6, 29): (515, 135, 10, 2, 31, 9, 9, (4, 4, 4), 4, 40, 4, (2, 1, 0)),
    date(2019, 6, 28): (350, 112, 12, 3, 26, 9, 12, (4, 3, 3), 1, 36, 5, (1, 4, 0)),
    date(2020, 6, 30): (612, 165, 13.5, 0, 18, 7, 8, (10, 3, 2), 10, 28, 4, (1, 2, 1)),
    date(2021, 6, 30): (628, 147, 15.5, 3, 23, 10, 13, (6, 2, 2), 6, 23, 6, (1, 1, 1)),
    date(2022, 6, 30): (510, 147, 5.5, 5, 8, 13, 11, (5, 3, 2), 5, 35, 5, (1, 0, 1)),
    date(2023, 6, 30): (657, 195, 11.5, 0, 26, 9, 9, (6, 3, 3), 6, 34, 3, (0, 0, 0)),
    date(2024, 6, 28): (732, 191, 9.5, 6, 14, 12, 9, (5, 4, 3), 5, 25, 5, (2, 1, 0)),
}  # fmt: skip
REGISTERED_SHARE = 0.10  # a T's valued off by more than 10 % asks
FEW_NAMES = 20  # a T with fewer valued names than N asks
CHECK_RULE = (
    "the companies' trademarks of MARK_TYPE announced from the first T's window to "
    "the segment's end; both and rules of the whole table; ASKED_CHECKS expected 0, "
    "the others listed only; late: the marks of a T's window not available on it; "
    "extra: the whole table's rows with a company beyond one a mark, by the table's "
    "own ids: another company of the mark, the same company again, or (unexplained) "
    "a mark in several issues"
)
ASKED_CHECKS = ("both", "rules", "late", "unexplained")

# The registration (docs 第六十六輪：CK1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "CK1": {
        "engine": EVENTS,
        "direction": "基本面：新產品上市（新註冊商標，不在原本的四個方向裡）",
        "label": "每年 6 月最後一個交易日，`trat`（前一個曆年新註冊的商標件數，子公司併入母公司，"
        "除以前一年底總資產）大者先取 20 檔",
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
    "CK1": "① 名單偏小公司：`trat` 和總資產的等級相關約 −0.8，所以另列總資產最小的 20 檔；"
    "② 2014-06-30 那一份名單用的公報，開放資料當時還沒上架（2014-08 事後一次上架），依據是公告日就固定的件數；"
    "③ 份數少：兩段合計 11 份名單，用每日超額算的 t 值看不出這一點；"
    "④ 生技偏多：2014、2020 年各占 12、10 檔，名單可能部分在押產業；"
    "⑤ 件數不分價值：重要的主品牌和防禦性註冊同樣算 1 件；"
    "⑥ 對到的件數是下限：名稱要整串相同，一些公司（多為 -KY）的真名對不到；"
    "⑦ 子公司的歸屬最近一年會少算，2026 年的窗口是 2025 年，不受影響。"
    "反面證據：來源論文自己寫小公司組不顯著，而 CK1 的名單偏小、又是等權；"
    "廣告多、沒有研發的公司也不顯著；台灣的一篇碩士論文（只讀摘要）說商標使用件數和同期股價、報酬無關",
}
# The degenerate cases as the code judges them; the docs, coverage.md and
# summary.md say the same words (a test reads the docs' tool section).
DEGENERATE = {
    "CK1": "6 月底 T 的算法同 CJ1；y 年的 T 用 y−1 年 1/1～12/31 公告、T 當天已可得、`mark_type` 是 `0` 的商標；"
    "一件不管幾個類別、對到同一家幾次都算 1 件，對到不同家各算 1 件，子公司的併入母公司；"
    "總資產是 y−1 年底那一列，公告日晚於 T 的不用，不退回更早的一期；"
    "`trat` 是件數 ÷ 總資產，不四捨五入；"
    "沒有值的每檔只算一種：件數 0 而名稱期間和窗口有重疊的是 0 件，件數 0 又沒有和窗口重疊的名稱（沒有名稱，或名稱的期間不重疊）的是不知道，"
    "有件數而總資產沒有列、是 NULL 或 ≤ 0 的是沒有總資產；"
    "缺值的不進子母體與兩份名單，留在母體與基準；"
    '同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金；買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補；"
    "段末還沒賣的以最後收盤計，不帶進下一段",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Hsu, Li, Li, Teoh & Tseng (2022) 讀了刊出版的定義、Table 1～4 與第 7、8 節，"
    "線上附錄（分大小與十分位的表）沒有讀到；其餘見登記段",
    "events": "每個 T：母體、有值（子母體）的檔數，沒有值的三種（0 件、不知道、沒有總資產）；不同的值、和第 20 名同值的檔數"
    "（名單滿 20 檔才算）；名單的件數最少／四分位／最多與只有 1～2 件的檔數；"
    "一家占的比例是有值的檔裡件數最多的那一家 ÷ 有值的檔的件數合計。只列出、不判定",
    "size": "名單總資產的百分位：每檔取「母體裡總資產有值的檔中，總資產比它小的比例」，再取名單的中位數；"
    "和對照名單相同的檔數；`trat` 和總資產的 Spearman 排序相關在有值的檔裡算（不到 3 檔或一邊全部同值時不算）。只列出、不判定",
    "previous": "和前一年名單相同：前一個 6 月 T 的名單，在段外時用同一個 panel 另外算一次，只用來數、不買；"
    "2014-06-30 沒有前一年。只列出、不判定",
    "variants": "換一種算法時名單有幾檔不同：不併子公司（只算對到公司本身的件數）、至少 3 件才算有值，"
    "各自重新判斷哪些檔有值，再重排取 20 檔。只列出、不判定",
    "industries": "名單的產業分布：依官方產業的逐月成員表，列檔數最多的 3 個產業、生技的檔數與「未知」的檔數；"
    "一檔有幾個產業碼時每個碼各算一次；成員表到 2024-09，之後的 T 用最後一份。只列出、不判定",
    "overlaps": "重疊：|CK1 的名單 ∩ 對方的名單| ÷ CK1 的名單檔數，任一邊沒有名單的 T 不計、另計個數。"
    "都在同一個 panel（接轉板、還原減資）、同一份母體上算，和各輪當時的名單會有小差異："
    "CJ1（`round65_research`）用同一個 6 月 T；AQ2（`round32_research`）用 ≤ T 的最近一個季報期限（5/15，第 1 季）；"
    "BU1（`round55_research`）用 ≤ T 的最近一個 3/31 事件日，用那一天的母體，2016-03-31 起；各第 1 版的前 20 名。只列出、不判定",
    "gone": r61.OVERLAP_NOTE["gone"],
    "beside": "對照名單是 T 日有值的檔裡總資產最小的 20 檔，子母體是 T 日母體裡 `trat` 有值的全部股票等權，"
    "都是同一組 T、同一個帳戶規則。只列出、不判定，但一定和判定並列（登記段第 9 點）",
    "sentence": f"CK1 對對照名單的超額日均不大於 0 時，不論判定結果都寫「{SIZE_SENTENCE}」，用沒有四捨五入的值和 0 比；大於 0 時不寫（登記段第 10 點）",
    "invested": r61.OVERLAP_NOTE["invested"],
    "private": "`picks.csv`、`trades.csv` 與出錯時的 `error.log` 有公司代號，只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、"
    "`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、"
    "`ledger-entries.json`，只含日期、假設代號與計數，不寫股票代號、公司名稱與權利人名稱，也不寫哪些公司的商標多",
}
PICK_FIELDS = ("signal_date", "list", "rank", "exchange", "symbol", "trat", "marks",
               "assets", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "gone", "overlap", "spearman", "questions",
                 "seconds")  # fmt: skip
REASON_NAMES = {"zero": "0 件", "unknown": "不知道", "no_assets": "沒有總資產"}
EVENT_NAMES = {
    "members": "母體",
    "valued": "有值",
    "median": "名單件數中位數",
    "few": "只有 1～2 件",
    "place": "名單總資產的百分位",
    "same_small": "和總資產最小 20 檔相同",
    "industries": "產業數",
    "top": "最大三個產業",
    "biotech": "其中生技",
    "share": "一家占全部件數（%）",
    "repeat": "和前一年相同",
    "overlap": "和 BU1／AQ2／CJ1 相同",
}
CHECK_NAMES = {
    "both": "一列同時有 `instrument_id` 與 `parent_instrument_id`（整張表）",
    "rules": f"`available_rule` 不是 `{KNOWN_RULE}` 或沒有 `available_date` 的列（整張表）",
    "late": "窗口內的商標到 T 還不可得",
    "marks": "公司的商標（只列出）",
    "companies": "對到多家的商標（只列出）",
    "repeated": "對到同一家多次的商標（只列出）",
    "extra": "有歸屬的列數比件數多的（整張表，只列出）",
    "extra_companies": "其中同一件對到另一家的列（整張表，只列出）",
    "extra_same": "其中同一件重複對到同一家的列（整張表，只列出）",
    "same_twice": "同一件對到同一家剛好 2 列的（整張表，只列出）",
    "same_more": "同一件對到同一家 3 列以上的（整張表，只列出）",
    "unexplained": "多出的列裡不是上面兩種的（整張表）",
    "other_type": "`mark_type` 不是 `0`、不算的（只列出）",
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
    """The code the lists, the accounts and the verdicts run, by source: the
    shared modules' versions do not step with every edit.  Of an older round's
    module only the functions used, not its definitions (PR #1811 review); a
    test traces the fixture's exploration for a function not here."""

    report = lib.research_report()
    return [
        lib.universe, lib.average_lots, lib._series, lib.t_stat, lib._until,
        lib.Series.is_suspended,
        ex.load_context, ex.simulate_events, ex.explore_judge, ex.Context.quote,
        ex.delisted_count,
        pr.load_market, pr.load_reductions, pr.Market, pr.tie_break, pr._sell,
        pr.buy_units, pr.sale_proceeds, pr.daily_returns, pr.excess_metrics,
        pr.reduction_prices, pr.Reduction,
        er.daily_limit, er.price_limits,
        r5.order_key, r42.reduction_adjusted, r55.taiex_days,
        report.transfer_pairs, report.transfer_name, report.load_transfer_links,
        report.Transfers, report.dated_owner, report.benchmark_bars,
        report._joined_bars, report.load_actions, report.index_closes,
        report.market_sessions, report.load_exclusions, report.excluded_ranges,
        report._is_excluded, report._bar_days, report.last_kept_bars, report._until,
        report._benchmark_bars, report.transfers, report.Bar.suspended.fget,
        r61.month_ends, r61._session_at, r61.moved_ids, r61._day, r61.joined_q4,
        r61.Context.quote,
        r64.read_name_map,
        # by method: a class of ``__main__`` has no source under ``python -i``
        Mark.known, load_marks, marks_digest, load_assets, window_of, marks_on,
        assets_on, signal_of, ranked, first_names, named_in, names_of, on_day, june_ends, load,
        segment_ends, segment_window, plan_ck1, engines, size_note, _prerequisites,
        run_portfolio, Inputs.load,
    ]  # fmt: skip


def _overlap_definitions() -> dict[str, Any]:
    return {
        "lists": list(OVERLAPS),
        "tools": {name: list(pair) for name, pair in OVERLAP_TOOLS.items()},
        BU1: [r55.HYPOTHESES[BU1], r55.VERSION],
        AQ2: [r32.HYPOTHESES[AQ2], r32.VERSION],
        CJ1: [r65.HYPOTHESES[CJ1], r65.VERSION],
        # what is used of them only: their own later changes are not CK1's
        "code": _sources([
            r61.bu1_names, r61.bu1_event, r61.joined_grants, r55.load_grants,
            r55.load_q4, r55.ie, r55.aq2_order, r32.load_quarter_statements, r32.rd_at,
            r65.joined_statements, r65.quarter_on, r14.quarter_events, r65.window_of,
            r65.load_patents, r65.patents_on, r65.originality, r65.orig_of, r65.ranked,
            r10.overlap_share, lib.spearman, lib.average_ranks,
        ]),
    }  # fmt: skip


def definitions() -> dict[str, Any]:
    report = lib.research_report()
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "month_end": [MONTH_END_RULE, EVENT_MONTH],
            "trademarks": {
                "table": [MARK_TABLE, list(MARK_FIELDS), list(MARK_KEY)],
                "type": MARK_TYPE,
                "available": [AVAILABLE_RULE, KNOWN_RULE],
                "window": [WINDOW_RULE, WINDOW_YEARS],
                "company": [COMPANY_RULE, OWNED],
                "matching": [MARKS_RULE, MARKS_SHA256, REGISTERED_ROWS],
                "name_map": [r64.NAME_MAP_SHA256, r64.NAME_MAP_GENERATED],
            },
            "assets": [
                ASSETS_RULE,
                STATEMENT_TABLE,
                STATEMENT_SOURCE,
                FISCAL,
                Q4,
                ASSETS,
            ],
            "trat": {
                "formula": [RANK_KEY, TRAT_RULE, MIN_MARKS],
                "missing": [list(MISSING_ORDER), MISSING_RULE, NAME_RULE, r64.SELF],
            },
            "account": {
                "accounts": list(ACCOUNTS),
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                "small": [SMALL, SMALL_RULE, list(SMALL_KEYS)],
                "size": [SIZE_RULE, SIZE_SENTENCE],
            },
            "start": [FIRST_SIGNAL, r61._bytes_sha256(report.EXCLUSIONS_PATH)],
            # only listed, not judged
            "listed": {
                "judged": False,
                "rules": LISTED_RULES,
                "marks": [FEW_MARKS, MORE_MARKS, VARIANTS],
                "gone": [list(GONE_KEYS), GONE_NAMES],
                "industries": [TOP_INDUSTRIES, BIOTECH],
                "overlaps": _overlap_definitions(),
                "mainstream": [ms.MEMBERS_SHA256, ms.REMAP_2023, ms.REMAP_BEFORE],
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
                "names": [REASON_NAMES, EVENT_NAMES, CHECK_NAMES],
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
        # explore_judge's own floors and labels
        "judge": [
            ex.MIN_SEGMENT_DAYS,
            ex.MIN_T,
            [
                ex.EXPLORATION,
                ex.UNDECIDED,
                ex.EXPLORATION_PASSED,
                ex.EXPLORATION_FAILED,
            ],
            [ex.PASSED, ex.FORWARD_WATCH, ex.REVERSED, ex.VALIDATION_FAILED],
        ],
        "direction": [r5.HIGH, r5.LOW],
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
    """Hash of every fixed number, rule and function the verdicts depend on.  A
    changed tool needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- 第 2、3 點: the trademarks ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mark:
    """One row: a trademark and one company of it."""

    number: str
    announced: date
    available: date | None
    company: int
    own: bool  # the company itself, not a subsidiary

    def known(self, day: date) -> bool:
        """AVAILABLE_RULE."""

        return self.available is not None and self.available <= day


def load_marks(
    db: Path, first: date, end: date, moved: Mapping[int, int]
) -> tuple[list[Mark], dict[str, int]]:
    """第 2、3 點: the companies' trademarks announced ``first`` .. ``end``, by
    announcement, and CHECK_RULE's counts.  ``moved``: a joined transfer's old
    id -> new id."""

    marks: list[Mark] = []
    owners: dict[str, list[int]] = defaultdict(list)
    others: set[str] = set()
    con = lib.connect_read_only(db)
    try:
        for kind, number, announced, available, own, parent in con.execute(
            "select mark_type, register_number, announce_date, available_date, "
            f"instrument_id, parent_instrument_id from {MARK_TABLE} where {OWNED} "
            "and announce_date >= ? and announce_date <= ? "
            "order by announce_date, register_number, owner_seq",
            (first.isoformat(), end.isoformat()),
        ):
            if kind != MARK_TYPE:
                others.add(number)
                continue
            company = own if own is not None else parent
            company = moved.get(company, company)
            owners[number].append(company)
            marks.append(
                Mark(number, r61._day(announced), r61._day(available), company,
                     own is not None)
            )  # fmt: skip
        both, rules = con.execute(
            "select coalesce(sum(instrument_id is not null and parent_instrument_id is "
            "not null), 0), coalesce(sum(available_rule is not ? or available_date is "
            f"null), 0) from {MARK_TABLE}",
            (KNOWN_RULE,),
        ).fetchone()
    finally:
        con.close()
    return marks, {
        **extra_rows(db),
        "both": both,
        "rules": rules,
        "marks": len(owners),
        "companies": sum(len(set(ids)) > 1 for ids in owners.values()),
        "repeated": sum(len(set(ids)) < len(ids) for ids in owners.values()),
        "other_type": len(others),
    }


def extra_rows(db: Path) -> dict[str, int]:
    """CHECK_RULE's extra: where the rows beyond one a mark come from.  A
    group is one mark in one issue; the ids are the table's, not joined."""

    groups: dict[tuple, Counter] = defaultdict(Counter)
    con = lib.connect_read_only(db)
    try:
        for volume, issue, number, company in con.execute(
            "select volume, issue, register_number, coalesce(instrument_id, "
            f"parent_instrument_id) from {MARK_TABLE} where {OWNED}"
        ):
            groups[volume, issue, number][company] += 1
    finally:
        con.close()
    again = [n for found in groups.values() for n in found.values() if n > 1]
    numbers = len({number for _volume, _issue, number in groups})
    out = {
        "extra": sum(sum(found.values()) for found in groups.values()) - numbers,
        "extra_companies": sum(len(found) - 1 for found in groups.values()),
        "extra_same": sum(n - 1 for n in again),
        "same_twice": sum(n == 2 for n in again),
        "same_more": sum(n > 2 for n in again),
    }
    known = out["extra_companies"] + out["extra_same"]
    return {**out, "unexplained": out["extra"] - known}


def marks_digest(db: Path) -> tuple[dict[str, int], str]:
    """REGISTERED_ROWS' counts and MARKS_RULE."""

    digest, matched, numbers = hashlib.sha256(), 0, set()
    at = MARK_FIELDS.index("register_number")
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(f"select count(*) from {MARK_TABLE}").fetchone()[0]
        for row in con.execute(
            f"select {', '.join(MARK_FIELDS)} from {MARK_TABLE} where {OWNED} "
            f"order by {', '.join(MARK_KEY)}"
        ):
            text = "|".join("" if value is None else str(value) for value in row)
            digest.update(f"{text}\n".encode())
            matched += 1
            numbers.add(row[at])
    finally:
        con.close()
    found = {"rows": rows, "matched": matched, "marks": len(numbers)}
    return found, digest.hexdigest()


def matching_problems(db: Path) -> list[str]:
    """The registered trademarks and their companies, before the bars."""

    found, digest = marks_digest(db)
    out = [
        f"{db}: {MARK_TABLE} has {found[key]:,} {key}, {n:,} registered (#{DESIGN})"
        for key, n in REGISTERED_ROWS.items()
        if found[key] != n
    ]
    if digest != MARKS_SHA256:
        out.append(
            f"{db}: the companies' rows of {MARK_TABLE} are not the registered ones "
            f"(sha256 {digest[:16]}…, {MARKS_SHA256[:16]}… registered, #{DESIGN}): the "
            "matching was run again or an issue was read again"
        )
    return out


def window_of(day: date) -> tuple[date, date]:
    """WINDOW_RULE: the first and the last announcement."""

    return date(day.year - WINDOW_YEARS, 1, 1), date(day.year - 1, 12, 31)


def marks_on(marks: list[Mark], day: date) -> tuple[dict[int, dict[str, bool]], int]:
    """T's trademarks by company, {register number: the company's own}, and the
    ones of the window not available on T."""

    first, last = window_of(day)
    low = bisect_left(marks, first, key=lambda m: m.announced)
    high = bisect_right(marks, last, key=lambda m: m.announced)
    out: dict[int, dict[str, bool]] = defaultdict(dict)
    late = set()
    for mark in marks[low:high]:
        if not mark.known(day):
            late.add(mark.number)
            continue
        mine = out[mark.company]
        mine[mark.number] = mine.get(mark.number, False) or mark.own
    return dict(out), len(late)


# --- 第 4～6 點: the total assets and trat ------------------------------------------------


def load_assets(db: Path, end: date) -> dict[int, dict[date, tuple]]:
    """第 4 點: {id: {period end: (announced, total assets)}} of the Q4 rows
    announced to ``end`` (unique by instrument, period end and fiscal period)."""

    out: dict[int, dict[date, tuple]] = defaultdict(dict)
    con = lib.connect_read_only(db)
    try:
        for iid, ended, announced, assets in con.execute(
            f"select instrument_id, period_end, announcement_date, {ASSETS} "
            f"from {STATEMENT_TABLE} where source = ? and {FISCAL} = ? "
            "and announcement_date <= ?",
            (STATEMENT_SOURCE, Q4, end.isoformat()),
        ):
            out[iid][r61._day(ended)] = (r61._day(announced), assets)
    finally:
        con.close()
    return dict(out)


def assets_on(rows: Mapping[date, tuple] | None, day: date) -> float | None:
    """ASSETS_RULE of one company: None without a row, a value or one > 0."""

    announced, assets = (rows or {}).get(date(day.year - 1, 12, 31), (None, None))
    if announced is None or announced > day or assets is None or assets <= 0:
        return None
    return assets


@dataclass(frozen=True)
class Signal:
    """One company on one T."""

    value: float | None
    reason: str | None
    marks: int
    assets: float | None


def signal_of(
    marks: int, assets: float | None, named: bool, least: int = MIN_MARKS
) -> Signal:
    """第 5、6 點 (TRAT_RULE, MISSING_RULE)."""

    if marks < least:
        return Signal(None, "zero" if named else "unknown", marks, assets)
    if assets is None:
        return Signal(None, "no_assets", marks, None)
    return Signal(marks / assets, None, marks, assets)


def named_in(
    periods: Iterable[tuple[date | None, date | None]], window: tuple[date, date]
) -> bool:
    """NAME_RULE of one company's (valid_from, valid_to)."""

    first, last = window
    return any(
        (a is None or a <= last) and (b is None or b >= first) for a, b in periods
    )


def ranked(
    day: date, values: Mapping[int, float], keys: tuple[tuple[str, str], ...]
) -> list[int]:
    """ORDER, and SMALL_RULE's with SMALL_KEYS: the first first."""

    ((name, _direction),) = keys
    return [
        i
        for _key, i in sorted(
            (r5.order_key({name: value}, keys, pr.tie_break(day, i)), i)
            for i, value in values.items()
        )
    ]


def first_names(day: date, found: Mapping[int, Signal]) -> tuple[list[int], list[int]]:
    """(the valued by ORDER, the valued by SMALL_RULE), all of them."""

    valued = {i: s for i, s in found.items() if s.value is not None}
    return (
        ranked(day, {i: s.value for i, s in valued.items()},
               tuple(HYPOTHESES["CK1"]["keys"])),
        ranked(day, {i: s.assets for i, s in valued.items()}, SMALL_KEYS),
    )  # fmt: skip


# --- the context --------------------------------------------------------------------


@dataclass
class Context(r65.Context):
    """CJ1's context (its patents, BU1's and AQ2's rows for their lists) with
    the trademarks, the year-end total assets and the names' periods."""

    marks: list[Mark] = field(default_factory=list)
    assets: dict[int, dict[date, tuple]] = field(default_factory=dict)
    names: dict[str, list[tuple]] = field(default_factory=dict)  # by symbol


def names_of(entries: Iterable[Any]) -> dict[str, list[tuple]]:
    """NAME_RULE: symbol -> the periods of the company's own names."""

    out: dict[str, list[tuple]] = defaultdict(list)
    for entry in entries:
        if entry.relation == r64.SELF:
            out[entry.symbol].append((entry.valid_from, entry.valid_to))
    return dict(out)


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

    base = timed("panel", panel_of)
    panel = base.market.panel
    moved = r61.moved_ids(panel)
    marks, checks = timed(
        "trademarks", lambda: load_marks(db, window_of(FIRST_SIGNAL)[0], end, moved)
    )
    assets = timed("assets", lambda: r61.joined_q4(load_assets(db, end), moved))
    names = timed("names", lambda: names_of(r64.read_name_map(name_map)))
    first = r65.window_of(FIRST_SIGNAL)[0]
    citing, _checks = timed("cj1", lambda: r65.load_patents(db, first, end, moved))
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
        "aq2",
        lambda: r32.Context(
            base,
            {},
            r65.joined_statements(r32.load_quarter_statements(db, ids, end), moved),
            {},
            statuses,
        ),
    )
    groups = timed(
        "members",
        lambda: ms.build_context(base.market, ms.read_members(members, end)),
    )
    return Context(
        base, end, [], checks, grants, q4, groups=groups, statuses=statuses,
        load_seconds=seconds, citing=citing, aq2=aq2, marks=marks, assets=assets,
        names=names,
    )  # fmt: skip


# --- one segment ----------------------------------------------------------------------


_timed = r23._timed
_num, _labels, _cell = r55._num, r55._labels, r55._cell
taiex_days = r55.taiex_days
_summary = r55._summary
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
industries_of = r50.industries_of
spread = r65.spread
_window_facts = r5._window_facts
_group_labels = r15._group_labels
_by_year = r61._by_year


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    small: dict[int, list[int]] = field(default_factory=dict)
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


def on_day(
    ctx: Any, day: date, ids: Iterable[int]
) -> tuple[dict, dict[int, Signal], int]:
    """(T's trademarks by company, every ``ids``' signal, the late marks)."""

    mine, late = marks_on(ctx.marks, day)
    window = window_of(day)
    symbols = ctx.panel.symbols
    found = {
        i: signal_of(
            len(mine.get(i, ())),
            assets_on(ctx.assets.get(i), day),
            named_in(ctx.names.get(symbols[i][1], ()), window),
        )
        for i in ids
    }
    return mine, found, late


def plan_ck1(ctx: Any, segment: str, last: int, keep_rows: bool = True) -> Plan:
    """CK1 on the segment's June T: ``trat`` in T's population large first
    among the valued, 20, held to the next June T; the size list, the
    population and the sub-population on the same days; the listed parts."""

    panel, sessions = ctx.panel, ctx.panel.sessions
    top = HYPOTHESES["CK1"]["top"]
    ends = r61.month_ends(taiex_days(ctx), ctx.end)
    every = june_ends(ends)
    following = dict(zip(every, every[1:]))
    before = dict(zip(every[1:], every))

    def population(day: date) -> list[int]:
        found = lib.universe(panel, day, MIN_LOTS)
        return [item.instrument_id for item, _k in found]

    out = Plan()
    previous: list[int] | None = None
    for day in segment_ends(ends, segment):
        at = r61._session_at(sessions, day)
        if previous is None and day in before:  # the T before the segment's first
            earlier = before[day]
            _mine, found, _late = on_day(ctx, earlier, population(earlier))
            previous = first_names(earlier, found)[0][:top]
        ids = population(day)
        mine, found, late = _timed(ctx, RANK_KEY, lambda: on_day(ctx, day, ids))
        subset, by_size = first_names(day, found)
        names, small = subset[:top], by_size[:top]
        out.events.append(
            {
                "signal_date": day.isoformat(),
                "names": len(names),
                # a T on the segment's last session is not bought
                "bought": at + 1 <= last,
                "late": late,
                **listed_event(ctx, at, day, mine, found, subset, small, previous),
            }
        )
        previous = names
        if at + 1 > last:
            continue
        due = following.get(day)
        out.picks[at + 1], out.small[at + 1] = names, small
        out.population[at + 1], out.subset[at + 1] = ids, subset
        out.dues[at + 1] = last + 1 if due is None else r61._session_at(sessions, due)
        if not keep_rows:
            continue
        for label, listed in (("CK1", names), (SMALL, small)):
            for place, iid in enumerate(listed, 1):
                signal = found[iid]
                values = {
                    "list": label,
                    "trat": signal.value,
                    "marks": signal.marks,
                    "assets": signal.assets,
                }
                tie = pr.tie_break(day, iid)
                out.rows.append(r15._pick_row(ctx, day, place, iid, values, tie))
    return out


# --- the listed parts ---------------------------------------------------------------


def cj1_names(ctx: Any, day: date, ids: list[int]) -> set[int]:
    """OVERLAP_RULE: CJ1's list of the same T."""

    mine, _late = r65.patents_on(ctx.citing, day)
    found = {i: r65.orig_of(mine.get(i, ())) for i in ids}
    return set(r65.ranked(day, found)[: r65.HYPOTHESES[CJ1]["top"]])


def variant_names(day: date, mine, found: Mapping[int, Signal], kind: str) -> set[int]:
    """VARIANTS_RULE."""

    def signal(i: int) -> Signal:
        marks = mine.get(i, {})
        if kind == "own":
            return signal_of(sum(marks.values()), found[i].assets, True)
        return signal_of(len(marks), found[i].assets, True, MORE_MARKS)

    top = HYPOTHESES["CK1"]["top"]
    return set(first_names(day, {i: signal(i) for i in found})[0][:top])


def assets_place(names: list[int], found: Mapping[int, Signal]) -> float | None:
    """ASSETS_PLACE_RULE."""

    every = sorted(s.assets for s in found.values() if s.assets is not None)
    places = [bisect_left(every, found[i].assets) / len(every) for i in names]
    return statistics.median(places) if places else None


def listed_event(ctx, at, day, mine, found, subset, small, previous) -> dict[str, Any]:
    """The listed parts of one T; nothing here moves a pick, nothing here
    reads a bar after T."""

    top = HYPOTHESES["CK1"]["top"]
    ids, names = list(found), subset[:top]
    members = lib.universe(ctx.panel, day, MIN_LOTS)
    reasons = Counter(s.reason for s in found.values())
    gone: Counter = Counter()
    for iid, signal in found.items():
        kind = r61.gone_kind(ctx, iid)
        if kind is not None:
            gone[kind] += 1
            gone[f"{kind}_missing"] += signal.value is None
    values = Counter(found[i].value for i in subset)
    counts = [found[i].marks for i in names]
    every = [found[i].marks for i in subset]
    quarter = r65.quarter_on(ctx.panel.sessions, at)
    others = {
        BU1: _timed(ctx, BU1, lambda: r61.bu1_names(ctx, at)),
        AQ2: set() if quarter is None else r55.aq2_order(ctx, day, members, quarter)[0],
        CJ1: _timed(ctx, CJ1, lambda: cj1_names(ctx, day, ids)),
    }  # fmt: skip
    groups = ms.group_members(ctx.groups, day)[0]
    return {
        "members": len(ids),
        "valued": len(subset),
        **{key: reasons[key] for key in MISSING_ORDER},
        "values": len(values),
        "tie": values[found[names[-1]].value] if len(names) == top else None,
        "marks": spread(counts),
        "few": sum(n <= FEW_MARKS for n in counts),
        "share": max(every) / sum(every) if every else None,
        "place": assets_place(names, found),
        "same_small": len(set(names) & set(small)),
        "repeat": None if previous is None else len(set(names) & set(previous)),
        "differ": {k: len(set(names) - variant_names(day, mine, found, k)) for k in VARIANTS},
        "gone": {k: gone[k] for key in GONE_KEYS for k in (key, f"{key}_missing")},
        "industries": industries_of(ctx, day, names),
        "biotech": len(set(names) & set(groups.get(im.group_id(BIOTECH), ()))),
        "overlap": {n: overlap_share(names, others[n]) for n in OVERLAPS},
        "same": {n: len(set(names) & others[n]) if names and others[n] else None
                 for n in OVERLAPS},
        "spearman": lib.spearman(
            [found[i].value for i in subset], [found[i].assets for i in subset]
        ),
    }  # fmt: skip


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

    modules = {BU1: r55, AQ2: r32, CJ1: r65}
    return {
        name: [module, modules[name].VERSION, version]
        for name, (module, version) in OVERLAP_TOOLS.items()
        if modules[name].VERSION != version
    }


def event_row(event: dict[str, Any]) -> list[Any]:
    """REGISTERED_KEYS of one T, the shares in % (the table's are rounded)."""

    counts, groups = event["marks"], event["industries"]

    def percent(value: float | None, digits: int) -> float | None:
        return None if value is None else round(100 * value, digits)

    values = {
        **{k: event[k] for k in REGISTERED_KEYS if k in event},
        "median": counts[2] if counts else None,
        "place": percent(event["place"], 0),
        "industries": groups["groups"],
        "top": [n for _group, n in groups["top"]],
        "share": percent(event["share"], 1),
        "overlap": [event["same"][name] for name in OVERLAPS],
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
    """(CK1 ``top`` 20, the population and the sub-population 1/n each, the
    size list ``top`` 20)."""

    top = HYPOTHESES["CK1"]["top"]
    return tuple(
        ex.simulate_events(names, planned.dues, ctx.quote, first, last, size)
        for names, size in (
            (planned.picks, top),
            (planned.population, None),
            (planned.subset, None),
            (planned.small, top),
        )
    )


def size_note(excess: Mapping[str, Any]) -> str | None:
    """SIZE_RULE on the excess over the size list: the sentence, or None."""

    mean = excess["mean"]
    return SIZE_SENTENCE if mean is not None and mean <= 0 else None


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
    """CK1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_ck1(ctx, segment, last, keep_rows=not coverage_only)
    result["window"]["event_days"] = len(planned.events)
    result["window"]["signal_days"] = sum(bool(e["names"]) for e in planned.events)
    result["window"]["bought_days"] = len(planned.picks)
    result.update(_listed(planned.events))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        return result
    sims = dict(zip(ACCOUNTS, engines(ctx, planned, first, last)))
    mine = sims["CK1"]
    returns = {key: pr.daily_returns(sim.equity) for key, sim in sims.items()}
    taiex = ex._taiex(ctx.panel, first, last)
    own = returns["CK1"]
    # 第 10 點: the size list's on the days and by the arithmetic of the judged one
    result["excess"] = {
        key: pr.excess_metrics([a - b for a, b in zip(own, returns[key])])
        for key in (POPULATION, SMALL, SUBSET)
    }
    result["excess"][TAIEX] = pr.excess_metrics(
        [a - b for a, b in zip(own, taiex) if b is not None]
    )
    result["size_note"] = size_note(result["excess"][SMALL])
    absolute = statistics.fmean(own) if own else None
    result["absolute"] = {"days": len(own), "mean": absolute}
    result["curves"] = {
        key: pr.curve_metrics(returns[key], sim.invested, ex._turnover(sim))
        for key, sim in sims.items()
    }
    result["curves"][TAIEX] = pr.curve_metrics(
        [v for v in taiex if v is not None], [1.0], [0.0]
    )
    result["win"] = ex.win_rate(mine)
    result["counts"] = {key: dict(sim.counts) for key, sim in sims.items()}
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
    result["_equity"] = tuple(sim.equity for sim in sims.values())
    result["_positions"] = mine.positions
    result["_rows"] = planned.rows
    return result


# --- output -----------------------------------------------------------------------


SEGMENT_NAMES = ex.SEGMENT_NAMES
_pct, _t = ex._pct, ex._t
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
_excess_line = r15._excess_line
_industry_cell = r50._industry_cell
table_lines = r61.table_lines
_write_json = r61._write_json
_joined_text = r61._joined_text
_spread_cell = r65._spread_cell


def threshold(value: float) -> str:
    """2 → "2", 3.52 → "3.520", as the registration writes them."""

    return f"{value:.0f}" if value == int(value) else f"{value:.3f}"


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
        ["T", "母體", "有值", *(REASON_NAMES[k] for k in MISSING_ORDER), "不同的值",
         "第 20 名同值", "名單", "名單件數：最少／四分位／最多", "只有 1～2 件", "一家占的比例",
         "和前一年相同"],
        (
            [e["signal_date"], e["members"], e["valued"],
             *(e[k] for k in MISSING_ORDER), e["values"], e["tie"], e["names"],
             _spread_cell(e["marks"]), e["few"], _pct(e["share"], 1), e["repeat"]]
            for e in events
        ),
    )  # fmt: skip
    size = table_lines(
        ["T", "名單總資產的百分位", "和對照名單相同", "Spearman：總資產",
         *(f"{name}：不同" for name in VARIANTS.values()),
         *(f"和 {n} 的重疊" for n in OVERLAPS)],
        (
            [e["signal_date"], _pct(e["place"], 1), e["same_small"], _num(e["spearman"]),
             *(e["differ"][k] for k in VARIANTS),
             *(_pct(e["overlap"][n], 1) for n in OVERLAPS)]
            for e in events
        ),
    )  # fmt: skip
    industries = table_lines(
        ["T", "產業（前 3）", "產業數", "其中生技", "未知"],
        (
            [e["signal_date"], _industry_cell(e["industries"], labels),
             e["industries"]["groups"], e["biotech"], e["industries"]["unknown"]]
            for e in events
        ),
        2,
    )  # fmt: skip
    return [*counts, "", *size, "", *industries]


def listed_lines(result: dict[str, Any], labels: dict[str, str]) -> list[str]:
    """The listed parts (no return after T)."""

    overlap, rho = result.get("overlap") or {}, result.get("spearman") or {}
    notes = ("events", "size", "previous", "variants", "industries", "overlaps")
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
                ["`trat` 和總資產的 Spearman", rho.get("days", 0),
                 _num(rho.get("mean")), None],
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


def _beside_lines(result: dict[str, Any]) -> list[str]:
    """第 9、10 點: beside the verdict, not judged."""

    if "excess" not in result:
        return []
    mine, small, sub = (result["excess"][k] for k in (POPULATION, SMALL, SUBSET))
    lines = [
        f"- 對母體的超額（判定）日均 {_pct(mine['mean'], 3)}、t {_t(mine['t'])}；"
        f"**對對照名單（總資產最小的 20 檔）的超額（只列出）日均 {_pct(small['mean'], 3)}、"
        f"t {_t(small['t'])}**；"
        f"**對有值子母體的超額（只列出）日均 {_pct(sub['mean'], 3)}、t {_t(sub['t'])}**"
    ]
    if result.get("size_note"):
        lines.append(
            f"- **{result['size_note']}**（對對照名單的超額日均不大於 0，登記段第 10 點）"
        )
    return lines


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
        *_beside_lines(result),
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
            _excess_line("超額（對對照名單，只列出）", e[SMALL]),
            _excess_line("超額（對母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。{OVERLAP_NOTE['beside']}。"
            f"{OVERLAP_NOTE['sentence']}。",
            "",
            "## 只列出",
            "",
        ]
        labels = {name: name, POPULATION: "母體（基準）", SMALL: "對照名單（只列出）",
                  SUBSET: "子母體（只列出）", TAIEX: "加權指數（價格指數）"}  # fmt: skip
        rows = []
        for key in (TAIEX, name, POPULATION, SMALL, SUBSET):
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
        writer.writerow(["date", name, POPULATION, SUBSET, SMALL, "taiex_close"])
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
    overlap, excess = result.get("overlap") or {}, result.get("excess") or {}
    rho = result.get("spearman") or {}
    return {
        "engine": result["engine"],
        **r5._row(result),
        "window": result.get("window"),
        "small_excess": excess.get(SMALL),
        "subset_excess": excess.get(SUBSET),
        "size_note": result.get("size_note"),
        "invested": result.get("invested"),
        "unsold_share": result.get("unsold_share"),
        "overlaps": {
            name: {
                k: (overlap.get(name) or {}).get(k) for k in ("days", "mean", "apart")
            }
            for name in OVERLAPS
        },
        "spearman": {k: rho.get(k) for k in ("days", "mean")},
        "names": statistics.fmean(with_list) if with_list else None,
    }


def _overview_line(name: str, row: dict[str, Any], judged: bool) -> str:
    e, x = row.get("excess") or {}, row.get("taiex_excess") or {}
    small, sub = row.get("small_excess") or {}, row.get("subset_excess") or {}
    verdict = (row["verdict"] or "—") if judged else "只列出"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {HYPOTHESES[name]['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} "
        f"| {_pct(small.get('mean'), 3)} | {_t(small.get('t'))} "
        f"| {_pct(sub.get('mean'), 3)} | {_t(sub.get('t'))} |"
    )


def _size_lines(rows: Mapping[str, dict[str, Any]]) -> list[str]:
    """第 10 點, under the verdicts' table."""

    return [
        line
        for name, row in rows.items()
        if row.get("size_note")
        for line in (
            "",
            f"**{name}：{row['size_note']}**（對對照名單的超額日均不大於 0，登記段第 10 點）",
        )
    ]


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
    rho = row.get("spearman") or {}
    if rho.get("days"):
        lines.append(
            f"- {name} 的 `trat` 和總資產的 Spearman：平均 {_num(rho['mean'])}"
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
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第六十六輪：CK1」）：{DECISION}",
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
        "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 "
        "| 對對照名單超額（只列出） | t | 對有值子母體超額（只列出） | t |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    rows = report["hypotheses"]
    lines += ["", "## 判定", "", *head]
    lines += [_overview_line(name, row, judged=True) for name, row in rows.items()]
    lines += _size_lines(rows)
    lines += ["", f"{OVERLAP_NOTE['beside']}。{OVERLAP_NOTE['sentence']}。"]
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
        lines += _size_lines(report["used"])
    lines += ["", "數字、只列出的指標與檔數見 `<代號>/summary.md`。", ""]
    return "\n".join(lines)


COVERAGE_NOTES = (
    "- 只數檔數、日期與計數；沒有任何一欄用到 T 之後的日線；不跑模擬",
    f"- CK1：{DEGENERATE['CK1']}",
    "- 和登記段對照：段內交易日數研究 DB 的 TAIEX 日期，探索段從 2014-06-30、驗證段從 2020-01-02 數到段末；"
    "有淨值的交易日從段內第一個 T 的下一個交易日起；T 另以日線的交易日（`Panel.sessions`）數一次，列出兩邊不同的日子",
    "- 每個 T 那張表的口徑差：登記段的母體是近似（往前 20 個交易日都有列；工具取這一檔自己的最近 20 根，另有日線排除清單），"
    "百分位、名單與其餘各欄跟著變；登記段的轉板照代號與日線期間接，工具用 `join_transfers`；"
    "產業兩邊都用 #779 成員表，工具另外還原 2023 年的產業調整；"
    "登記段的一家占比四捨五入到整數（2017 年除外），工具到小數第 1 位；"
    "和 BU1、AQ2 相同，登記段用計數腳本自己重建的名單，工具用 `round61_research.bu1_names`、`round55_research.aq2_order`",
    "- 探索段前先提問的情況，出現任一種就在工具單提問、不跑探索段：段內交易日數、有淨值的日數或 T 和登記段不同、兩種日曆數的 T 不同；"
    "任一個 T 的有值檔數差超過 10% 或不足 20；資料的檢查有非預期的值；重疊用的模組版本不是第 1 版。"
    "名稱對照檔、商標表的件數或雜湊不同時，讀日線之前就拒絕",
)


def _registered_cell(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return "、".join("—" if n is None else str(n) for n in value)
    return f"{value:g}" if isinstance(value, float) else value


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = ["## 和登記段的對照與探索段前先提問的情況", ""]
    for segment, part in segments.items():
        q = part["hypotheses"]["CK1"].get("questions")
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
        f"# 新策略探索 第 {body['round']} 輪 CK1 資料覆蓋（"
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
        row = part["hypotheses"]["CK1"]
        window, seconds = row["window"] or {}, row.get("seconds") or {}
        late = sum(e["late"] for e in row.get("events") or [])
        checks = {**part["checks"], "late": late}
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
                ["資料的檢查（2013 年到段末公告的商標；標「整張表」的不分期）", "數"],
                ([CHECK_NAMES[k], checks.get(k, 0)] for k in CHECK_NAMES),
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
    """Every run needs the trademarks and the year-end total assets with the
    columns read, and the tables of CJ1's, BU1's and AQ2's lists."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第六十六輪 CK1 的假設」)"
    if r23.has_table(db, MARK_TABLE):
        found = r50.columns_of(db, MARK_TABLE)
        problems = [
            f"{db}: the {MARK_TABLE} table has no {column} column {where}"
            for column in MARK_FIELDS
            if column not in found
        ]
    else:
        problems = [f"{db} has no {MARK_TABLE} table {where}"]
    # STATEMENT_TABLE and its columns, ASSETS among them, are BU1's too
    return problems + r65.table_problems(db)


def data_problems(inputs: Inputs) -> list[str]:
    """Before the bars, every run (--coverage-only too): the member table, the
    name map, the tables, then the registered trademarks and companies."""

    db = inputs.db
    problems = [
        *ms.members_problems(inputs.members),
        *r64.name_map_problems(inputs.name_map),
        *table_problems(db),
    ]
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
    parser.add_argument(
        "--name-map",
        help="the registered name map (default: patent_gazette/name_map.json beside "
        "the DB); another file is refused",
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
        help="exploration (required, not with --coverage-only): CK1; each runs "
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
        Path(args.name_map) if args.name_map else r64.name_map_path(db),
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
