"""Round 47 of the new-strategy exploration: BH2 (#1495).

docs/spec/evidence.md 第四十七輪：BH2 and 第四十七輪實作釋義: the hypothesis
was registered (commit ``48fc3c89``, #1488, decision 7607488686) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round46_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BH2 is one account,
AF1's (``explore_research.simulate_events``, X7's event-day account, ``top``
None: 1/n of the cash each), on its own rebalance days; the window
(``round14_research.segment_window``), the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``
through ``round42_research.reduction_adjusted``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), ``explore_judge``, X5's list (``round26_research.x5_names``), AJ1's
``foreign_pct`` (``round26_research.load_foreign``), the overlap
(``round10_research.overlap_share``), the statuses
(``round15_research.load_statuses``), the gate, the ledgers and the ledger's
write check are imported.  New here are only the reading of
``governance_evaluations``, the top 20 %, the rebalance days (the editions'
days and the segment's first signal date), 第 11 點's listed parts and
``--coverage-only``'s estimates and questions.

Each rebalance day T (after its close, only rows with ``available_date`` ≤ T):

- BH2: T's population ∩ the latest edition's (the largest ``edition`` with
  ``available_date`` ≤ T) ``market`` rows rated with ``pct_to`` ≤ 20, the
  TWSE and TPEx lists together; no order, no cap, 1/n of T+1's cash each,
  held to the next rebalance day's close.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.464 (94 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, rebalance days, members and fills
of the exploration and the validation, no return at all.  ``picks.csv`` and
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
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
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
import round26_research as r26  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402

VERSION = 1
DESIGN = "1495"
TOOL = "round47_research"
REGISTRATION_COMMIT = "48fc3c89"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1488#issuecomment-7607488686"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 7 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS): the "
    "exploration's first signal date is the start, a later segment's is the "
    "session before its first day (a signal is in the segment of T's next "
    "session); each segment simulated on its own, reading the bars and the "
    "rows to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十七輪 門檻: 1 − Φ(z) = 0.025 ÷ 94, z = 3.4641, 3.464 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.464
ROUND = 47
ROUND_SIZE = 1
# the 93 of round 46's paragraph and BH2
CUMULATIVE = 94
# Every segment reads the copy from its start, as round46_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the governance_evaluations rows with "
    "available_date <= the last day, foreign_holdings_daily to the last day "
    "(round26_research.load_foreign), the instruments' status, exchange and "
    "symbol"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
EVENTS = "events"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, through round42_research.reduction_adjusted
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading changes"
)

# 第 3 點: the table and its fields (market, symbol and name_in_source not read)
GOV_TABLE = "governance_evaluations"
GOV_FIELDS = ("edition", "group_name", "status", "pct_to", "instrument_id",
              "available_date")  # fmt: skip
MARKET_GROUP = "market"
RATED = "rated"
TOP_PCT = 20  # pct_to ≤ 20: 前 5% (0..5) and 6～20% (5..20)
TOP_RULE = (
    "a row of the edition with group_name MARKET_GROUP, status RATED, pct_to "
    "not NULL and <= TOP_PCT and instrument_id not NULL; the TWSE (sii) and "
    "TPEx (otc) lists together, not ranked; one instrument_id once an "
    "edition; matched by instrument_id only (a transferred company's new "
    "instrument is not in the list before the next edition)"
)
KNOWN_RULE = (
    "the rows with available_date <= the segment's last day are read; on T "
    "the latest edition is the largest edition among the rows with "
    "available_date <= T, and only its rows with available_date <= T are used"
)
# 第 4 點: the editions' days, the segment's first signal date
REBALANCE_RULE = (
    "the segment's first signal date T (round14_research.segment_window), and "
    "every available_date that is a session of Panel.sessions whose next "
    "session is in the segment (T + 1 <= the last session); an available_date "
    "that is not a session is not moved (no rebalance, listed and asked); one "
    "rebalance a day"
)
MEMBER_RULE = (
    "the list is T's population (evidence_lib.universe(panel, T, MIN_LOTS), "
    "TWSE and TPEx together) ∩ the top rows' instrument_id; one not in T's "
    "population is not listed and not put off to a later day"
)
ORDER = "no order: the list sorted by instrument_id only to be reproducible"
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "no cap: each of the n names is 1/n of the account's cash at T+1's open "
    "(explore_research.simulate_events, top None); a name not bought (no bar, "
    "suspended, locked up) leaves its share in cash; an empty list leaves the "
    "account in cash to the next rebalance day"
)
SALE = (
    "held to the next rebalance day T' and sold at its close; no next one in "
    "the segment: held to the segment's end, unsold; a sale delayed (T' "
    "suspended, no bar, locked down) goes at the first open it can, its cash "
    "in T'+1's buys when sold at T'+1's open, later kept in cash to the next "
    "rebalance day; a name held without bars to the end is marked at its last "
    "close, its cash never back (simulate_events as it is)"
)
BENCHMARK = (
    "the same account rule on the same rebalance days buys T's whole "
    "population, 1/n each, also on a day with an empty list"
)
# 第 6 點: the first edition's day, the first T
FIRST_SIGNAL = date(2015, 5, 4)
# 第 11 點: the listed parts
GROUP_FROM = 5  # the groups from 第 5 屆
GROUPS = ("financial", "cap100_electronics", "cap100_non_electronics",
          "cap50_100", "cap_under50")  # fmt: skip
GROUP_RULE = (
    "the names in each group of the list's edition (edition >= GROUP_FROM): "
    "a row of the same edition whose group_name is not MARKET_GROUP, matched "
    "by instrument_id, any status; a name in k groups counted in each of them, "
    "the names in 2 or more groups and in none apart"
)
DELISTED = "delisted"
TRANSFERRED = "transferred"
GONE_RULE = (
    "a position unsold at the segment's end whose instrument's last loaded "
    "bar is before the segment's last session: held when delisted "
    "(instruments.status DELISTED), held when transferred (status TRANSFERRED "
    "and an instrument of the same instruments.symbol on another exchange), "
    "else other"
)
TRANSFER_RULE = (
    "a top row's instrument whose status is TRANSFERRED, with an instrument "
    "of the same instruments.symbol on another exchange, not in T's "
    "population, without a bar on T and its last loaded bar before T (none "
    "loaded counts): moved before T"
)
LISTED_RULES = {
    "rebalances": (
        "each rebalance: the top rows' instruments, of them not in T's "
        "population, the list, of it TWSE and TPEx (Panel.symbols, "
        "instruments.exchange), not bought at T+1 (no bar or suspended, "
        "locked up), the invested share at T+1's close"
    ),
    "groups": GROUP_RULE,
    "overlaps": (
        "|BH2 ∩ X5| and |BH2 ∩ AJ1| ÷ BH2's names on the same T and panel "
        "(round10_research.overlap_share); a day without either list not counted"
    ),
    "transfers": TRANSFER_RULE,
    "years": (
        "by T's year, the names later DELISTED (instruments.status) or "
        "transferred (status TRANSFERRED and an instrument of the same "
        "instruments.symbol on another exchange), each rebalance"
    ),
    "fates": GONE_RULE,
    "empty": "the rebalance days with an empty list",
    "invested": (
        "the simulation's mean invested share; --coverage-only: each rebalance "
        "day's names bought at T+1 ÷ its names, the mean over the days with a list"
    ),
    "estimate": (
        "--coverage-only: each name bought at T+1 walked as simulate_events "
        "would on the quotes' tradable and locked flags only (no price): sold at "
        "its due close, delayed to T'+1 or later, unsold"
    ),
}
# 第 4 點's 12 days and 第 7 點's counts (the registration's approximation),
# 範圍第 4 項
REGISTERED_DAYS = {
    1: date(2015, 5, 4), 2: date(2016, 4, 27), 3: date(2017, 4, 17),
    4: date(2018, 5, 3), 5: date(2019, 5, 6), 6: date(2020, 5, 4),
    7: date(2021, 5, 5), 8: date(2022, 4, 29), 9: date(2023, 4, 28),
    10: date(2024, 5, 2), 11: date(2025, 5, 8), 12: date(2026, 5, 4),
}  # fmt: skip
REGISTERED = {
    EXPLORATION: (143, 148, 147, 140, 152),
    VALIDATION: (152, 169, 205, 174, 200, 198),
}
REGISTERED_SHARE = 0.10  # a difference above 10 % asks

# The registration (docs 第四十七輪：BH2), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BH2": {
        "engine": EVENTS,
        "direction": "公司治理",
        "label": "每屆換屆日（`available_date`）與每段的第一個訊號日 T，母體中最新一屆上市、上櫃"
        "各自評鑑級距前 20%（`pct_to ≤ 20`）的公司全部等權買進，持有到下一個調倉日",
        "rule": "governance",
        "conditions": (
            ("group_name", "=", MARKET_GROUP),
            ("status", "=", RATED),
            ("pct_to", "<=", TOP_PCT),
        ),  # fmt: skip
        "markets": ("sii", "otc"),
        "short": SHORT_RULE,
        "weight": "1/n",
        "top": None,
        "hold": "next_rebalance",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BH2": "① 級距是各市場內依得分排的百分位，不是分數；合併兩個市場是假定同一級距的意義相同；"
    "② 同一級距內不分名次；"
    "③ 第 1 屆只公布到 20%、第 2 屆到 50%：BH2 用不到更低的級距，但那兩屆的基準母體裡有「沒有列」的公司，照常在基準裡；"
    "④ 級距高的偏大型股：名單和市值、流動性有定義上的重疊，沒有在分組內排；"
    "⑤ 一年調倉一次：探索段只有 5 次獨立的選股、驗證段 6 次（含段首），日報酬的 t 的樣本數遠多於獨立的選股次數，t 會高估證據的強度；"
    "⑥ 公布當天與隔天的反應吃不到；評鑑公布的時刻查不到；"
    "⑦ 轉板股轉板後到下一屆前不在名單；"
    "⑧ 定義照摘要與索引頁，未讀全文；台股文獻只核對到書目或搜尋摘要；"
    "⑨ 2026 年起改名「ESG 評鑑」（受評年 2026，結果 2027 年公布），版面可能不同；只影響已用段之後；"
    "⑩ 持有中下市的部位以下市前最後一根收盤計到段末、錢不回到帳戶；順延到調倉日 T+1 以後才賣掉的，錢閒置到下一個調倉日。"
    "持有約一年，這兩種情形的影響比短持有的輪大；轉板也有同樣的效果：持有中轉板的部位一樣以轉板前最後一根收盤計到段末、"
    "錢不回到帳戶，另列「持有中轉板（期末未賣）」",
}
# The degenerate cases as the code judges them (第四十七輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BH2": "`governance_evaluations` 只讀 `edition`、`group_name`、`status`、`pct_to`、`instrument_id`、"
    "`available_date`，`available_date` ≤ 該段最後一天的列；T 用 `available_date` ≤ T 的列裡最大的 `edition`"
    "（最新一屆），只用這一屆 `available_date` ≤ T 的列；前 20% 是 `group_name`＝`market`、`status`＝`rated`、"
    "`pct_to` ≤ 20、`instrument_id` 不是 NULL 的列，上市、上櫃兩個名單合併、不分先後，同一屆同一個 `instrument_id` "
    "只算一次；分組列、`status`＝`excluded`、`pct_to` > 20 或 NULL、`instrument_id` 是 NULL 的列不進名單；"
    "以列的 `instrument_id` 對，轉板後的新 instrument 到下一屆前不在名單，不照代號接；"
    "調倉日是段的第一個訊號日 T，加上 T+1 落在段內的換屆日（各屆的 `available_date`，要是 `Panel.sessions` 的一天，"
    "不是的不調倉、不改日，`--coverage-only` 列出並提問），同一天只調倉一次；"
    "名單＝T 日母體（`evidence_lib.universe`，上市、上櫃都算；停牌、沒有日線、均量不足的不在）∩ 前 20%，"
    "不排序、不設上限（依 `instrument_id` 排只為了可重現），T 日不在母體的不進名單，到下一個調倉日之前不補；"
    "每檔是 T+1 開盤帳戶現金的 1／n，買不到的（停牌、沒有日線、漲停鎖死）那一份留現金，不遞補；"
    "名單是空的調倉日帳戶留現金到下一個調倉日，母體同一天照常買；"
    "舊名單在下一個調倉日收盤賣，段內沒有下一個調倉日的持有到段末、記期末未賣",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文；台股文獻只核對到書目或搜尋摘要",
    "BH2_survivor": "- 存活者偏差（BH2）：小。每屆是當年的名單，含之後下市的公司（前 20% 之後下市的，"
    "第 1～5 屆依序 22、27、23、27、17 家）；評級列對到的標的，上市 `stock` delisted 142、`ipo` delisted 93、"
    "上櫃 `stock` delisted 279、transferred 100（同一家在不同屆各算一列）。資料限制：各屆的公布範圍不同"
    "（第 1 屆只公布前 5%、6～20% 兩級，第 2 屆到 50%，第 3 屆起七個級距；公布範圍以下的公司沒有列），"
    "BH2 只用前 20%，十二屆都有、定義相同；只有級距、沒有分數",
    "counter": "反面證據：Core, Guay & Rusticus (2006)：治理弱的營運較差，但分析師預測誤差與盈餘公告報酬沒有顯示"
    "市場被嚇到，不支持「治理弱造成報酬差」；Bebchuk, Cohen & Wang (2013)：G、E index 在 2000～2008 年不再對應"
    "異常報酬，解釋是市場學會了分辨治理好壞；台股的評鑑 2015 年起每年公開，市場學得會的話，溢酬可能一開始就不在",
    "rebalances": "每次調倉（日期、屆別、換屆日或段首）：前 20% 評級列的檔數（同一屆同一個 `instrument_id` 只算一次）、"
    "其中不在 T 日母體的檔數、名單檔數（在母體的檔數）、上市／上櫃各幾檔（`Panel.symbols` 的交易所，就是 "
    "`instruments.exchange`，不依 `governance_evaluations.market`）、T+1 買不到的檔數（停牌或沒有日線、漲停鎖死）、"
    "投入比例（T+1 收盤時部位占淨值的比例）。只列出、不判定",
    "groups": "名單裡屬於各分組的檔數（第 5 屆起；同一屆 `group_name` 不是 `market` 的列以 `instrument_id` 對，"
    "不看 `status`）：一檔在幾個分組就在每個分組各數一次，另列在 2 個以上分組的檔數與不在任何分組的檔數；"
    "第 1～4 屆沒有分組，記「—」。只列出、不判定",
    "overlaps": '名單和 X5（`explore_research` 第 2 版的 `HYPOTHESES["X5"]`，同一個 T 的 60 日平均成交金額前 50 名）、'
    'AJ1（`round26_research` 第 1 版的 `HYPOTHESES["AJ1"]`，同一個 T 的 `foreign_pct` 大者先前 20 名）的重疊比例：'
    "同一個 T、同一份 panel 的母體上算，|BH2 的名單 ∩ 對方的名單| ÷ BH2 當天的名單檔數（`round10_research.overlap_share`）；"
    "BH2 或對方當天沒有名單的調倉日不計。只列出、不判定",
    "transfers": "轉板後到下一屆前不在名單的件數：每次調倉，前 20% 評級列的 instrument 的 `status` 是 `transferred`、"
    "另一個交易所有同代號（`instruments.symbol`）的標的、T 日不在母體，而且 T 日沒有日線、載入的最後一根日線早於 T"
    "（一根都沒有也算），就是 T 以前已經轉板。T 日還有日線、只因均量不足不在母體的不算。只列出、不判定",
    "years": "依年（T 的年）列名單裡之後下市（`instruments.status`＝`delisted`）、轉板（`status`＝`transferred`，"
    "而且另一個交易所有同代號的標的，同轉板件數與持有中轉板的判準）的檔次（每次調倉數一次）。只列出、不判定",
    "fates": "部位的去向：持有中下市（期末未賣）是到段末沒賣掉、這一檔載入的最後一根日線在段末以前、`status` 是 "
    "`delisted` 的部位；持有中轉板（期末未賣）是同樣到段末沒賣掉、最後一根日線在段末以前、`status` 是 "
    "`transferred`、另一個交易所有同代號的標的的部位；最後一根日線在段末以前、不是這兩種的另列「沒有日線到段末（其他）」；"
    "段末正常持有的期末未賣（持有到段末、段末那天有日線）另列；調倉日賣不掉而順延的部位數，其中在 T′+1 開盤賣掉、"
    "錢併進新名單的，與更晚才賣掉、錢留現金到下一個調倉日的分開數；調倉日之後到段末都賣不掉、仍有日線到段末的另列。"
    "只列出、不判定",
    "empty": "名單是空的調倉日數（帳戶留現金到下一個調倉日，母體照常買）。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 有公司代號：只留在本機的輸出目錄（研究 volume 或 "
    "`stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR（#1 決定 7573363626）；"
    "公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`coverage.md` 這類只含屆別、日期、"
    "假設代號與計數的檔",
}
PICK_FIELDS = ("signal_date", "edition", "exchange", "symbol", "group_count")
FATES = ("sold", "delayed_next", "delayed_later", "unsold_due", "end",
         "gone_delisted", "gone_transferred", "gone_other")  # fmt: skip
COVERAGE_KEYS = ("window", "rebalances", "editions", "null", "fates", "years",
                 "overlap", "empty", "invested", "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "top": {
                "table": GOV_TABLE,
                "fields": list(GOV_FIELDS),
                "market": MARKET_GROUP,
                "rated": RATED,
                "top_pct": TOP_PCT,
                "rule": TOP_RULE,
                "known": KNOWN_RULE,
                "members": MEMBER_RULE,
            },
            "account": {
                "rebalance": REBALANCE_RULE,
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "sale": SALE,
                "benchmark": BENCHMARK,
                # AF1's one account (X7's simulate_events), the population,
                # the loading and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
                # segment_window
                "k2": [r14.VERSION, r14.definitions_sha256()],
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
                # load_statuses
                "p2": [r15.VERSION, r15.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "gone": GONE_RULE,
                "transfer": TRANSFER_RULE,
                "group": GROUP_RULE,
                "fates": [list(FATES), FATE_NAMES, KIND_NAMES],
                "groups": [GROUP_FROM, list(GROUPS)],
                "statuses": [DELISTED, TRANSFERRED],
                "registered": [
                    {str(k): v for k, v in REGISTERED_DAYS.items()},
                    REGISTERED,
                    REGISTERED_SHARE,
                ],
                # X5's list and AJ1's foreign_pct and list
                "x5": [ex.HYPOTHESES["X5"], ex.VERSION, ex.definitions_sha256()],
                "aj1": [
                    r26.HYPOTHESES["AJ1"],
                    r26.FOREIGN_TABLE,
                    r26.VERSION,
                    r26.definitions_sha256(),
                ],
                "share": [r10.VERSION, r10.definitions_sha256()],
                "reduction_summary": [r37.VERSION, r37.definitions_sha256()],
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
    """Hash of every fixed number the verdicts depend on (the table and its
    fields, the time a row is known and the latest edition, the top 20 %, the
    rebalance days, the population, no order and no cap, 1/n, the sale, the
    benchmark, the account and the tools imported with their hashes, the
    start and the bar exclusions, the listed parts with X5's, AJ1's and the
    overlap's tools, the segments, the costs, the limits and the
    adjustment).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rating:
    """One ``governance_evaluations`` row (第 3 點)."""

    edition: int
    group: str
    status: str
    pct_to: int | None
    instrument_id: int | None
    available: date


has_table = r33.has_table


def ratings_of(rows) -> list[Rating]:
    return [
        Rating(
            int(edition),
            group,
            status,
            None if pct_to is None else int(pct_to),
            None if iid is None else int(iid),
            day if isinstance(day, date) else date.fromisoformat(str(day)[:10]),
        )
        for edition, group, status, pct_to, iid, day in rows
    ]


def load_ratings(db: Path, end: date) -> list[Rating]:
    """``KNOWN_RULE``: every row with ``available_date`` ≤ ``end``."""

    if not has_table(db, GOV_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        return ratings_of(
            con.execute(
                f"select {', '.join(GOV_FIELDS)} from {GOV_TABLE} "
                "where available_date <= ? order by edition, available_date, id",
                (end.isoformat(),),
            )
        )
    finally:
        con.close()


def load_instruments(db: Path) -> dict[int, tuple[str, str]]:
    """``instruments``' (exchange, symbol) of every instrument (the transfers
    look for the other exchange's instrument, not in the panel when it is not
    a stock)."""

    con = lib.connect_read_only(db)
    try:
        return {
            int(iid): (exchange, symbol)
            for iid, exchange, symbol in con.execute(
                "select id, exchange, symbol from instruments"
            )
        }
    finally:
        con.close()


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, X5's
    turnovers), the ratings, AJ1's foreign holdings, the instruments' status,
    exchange and symbol.  One panel."""

    base: ex.Context
    ratings: list[Rating] = field(default_factory=list)
    foreign: dict[int, Any] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    instruments: dict[int, tuple[str, str]] = field(default_factory=dict)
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


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``), the ratings, the foreign holdings, the
    statuses and the instruments to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    ratings = load_ratings(db, end)
    rating_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    foreign, _skipped = r26.load_foreign(db, base.market.panel, end)
    foreign_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    instruments = load_instruments(db)
    return Context(
        base,
        ratings,
        foreign,
        statuses,
        instruments,
        tables={name: has_table(db, name) for name in (GOV_TABLE, r26.FOREIGN_TABLE)},
        load_seconds={
            "panel": panel_seconds,
            "ratings": rating_seconds,
            "foreign": foreign_seconds,
            "instruments": time.monotonic() - t0,
        },
    )


# --- BH2: the editions and the list -----------------------------------------------


def latest_edition(ratings: list[Rating], day: date) -> int | None:
    """第 3 點「最新一屆」: the largest edition with available_date ≤ T."""

    known = [row.edition for row in ratings if row.available <= day]
    return max(known) if known else None


def is_top(row: Rating) -> bool:
    """``TOP_RULE`` on one row (the instrument_id checked apart)."""

    return (
        row.group == MARKET_GROUP
        and row.status == RATED
        and row.pct_to is not None
        and row.pct_to <= TOP_PCT
    )


def top_rows(ratings: list[Rating], edition: int | None, day: date) -> list[Rating]:
    """The edition's top rows known on T, ``instrument_id`` NULL ones too."""

    if edition is None:
        return []
    return [
        row
        for row in ratings
        if row.edition == edition and row.available <= day and is_top(row)
    ]


def top_ids(rows: list[Rating]) -> set[int]:
    """``TOP_RULE``: one ``instrument_id`` once, the NULL ones out."""

    return {row.instrument_id for row in rows if row.instrument_id is not None}


def edition_days(ratings: list[Rating]) -> dict[int, list[date]]:
    """Each edition's available_date values (第 4 點; more than one asks)."""

    out: dict[int, set[date]] = defaultdict(set)
    for row in ratings:
        out[row.edition].add(row.available)
    return {edition: sorted(days) for edition, days in sorted(out.items())}


def rebalance_days(
    ratings: list[Rating], sessions: list[date], first: int, last: int
) -> dict[int, list[str]]:
    """``REBALANCE_RULE``: {T's index: ["start"] and／or ["edition"]}."""

    out: dict[int, list[str]] = {first - 1: ["start"]}
    index = {day: at for at, day in enumerate(sessions)}
    for day in sorted({row.available for row in ratings}):
        at = index.get(day)
        if at is None or not first - 1 <= at <= last - 1:
            continue
        out.setdefault(at, []).append("edition")
    return dict(sorted(out.items()))


def groups_of(ratings: list[Rating], edition: int | None) -> dict[int, set[str]] | None:
    """``GROUP_RULE``: {instrument_id: its groups} of the edition, None before
    GROUP_FROM."""

    if edition is None or edition < GROUP_FROM:
        return None
    out: dict[int, set[str]] = defaultdict(set)
    for row in ratings:
        if (
            row.edition == edition
            and row.group != MARKET_GROUP
            and row.instrument_id is not None
        ):
            out[row.instrument_id].add(row.group)
    return dict(out)


def group_counts(names: list[int], groups: dict[int, set[str]] | None):
    if groups is None:
        return None
    counts = Counter()
    for iid in names:
        mine = groups.get(iid, set())
        for group in mine:
            counts[group] += 1
        counts["multi"] += len(mine) >= 2
        counts["none"] += not mine
    return {key: counts.get(key, 0) for key in (*GROUPS, "multi", "none")}


def other_market(ctx: Any, instrument_id: int) -> bool:
    """An instrument of the same ``instruments.symbol`` on another exchange."""

    exchange, symbol = ctx.instruments.get(instrument_id, (None, None))
    if symbol is None:
        return False
    return any(
        iid != instrument_id and other == symbol and where != exchange
        for iid, (where, other) in ctx.instruments.items()
    )


def transferred(ctx: Any, instrument_id: int) -> bool:
    return ctx.statuses.get(instrument_id) == TRANSFERRED and other_market(
        ctx, instrument_id
    )


def moved_before(ctx: Any, instrument_id: int, day: date) -> bool:
    """``TRANSFER_RULE``'s instrument side: transferred and its last loaded
    bar before ``day`` (no bar loaded counts), so not on ``day`` either."""

    item = ctx.panel.series.get(instrument_id)
    if item is not None and item.dates and item.dates[-1] >= day:
        return False
    return transferred(ctx, instrument_id)


def gone_kind(ctx: Any, instrument_id: int, last: int) -> str | None:
    """``GONE_RULE``: "gone_delisted", "gone_transferred", "gone_other" or None
    (bars to the segment's last session)."""

    item = ctx.panel.series.get(instrument_id)
    if item is not None and item.dates and item.dates[-1] >= ctx.panel.sessions[last]:
        return None
    if transferred(ctx, instrument_id):
        return "gone_transferred"
    if ctx.statuses.get(instrument_id) == DELISTED:
        return "gone_delisted"
    return "gone_other"


segment_window = r14.segment_window
_window_facts = r5._window_facts
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary


def x5_names(ctx: Context, day: date, members) -> set[int]:
    """X5's list (``round26_research.x5_names``: ``explore_research._rank``,
    ``explore_research`` 第 2 版的定義)."""

    return r26.x5_names(ctx, day, members)


def aj1_names(ctx: Context, day: date, members) -> set[int]:
    """AJ1's list on ``day`` (``round26_research`` 第 1 版的
    ``HYPOTHESES["AJ1"]``: ``foreign_pct`` high first, ties by the hash, 20,
    as ``round26_research.plan``); none before its first signal day."""

    t0 = time.perf_counter()
    try:
        spec = r26.HYPOTHESES["AJ1"]
        start = ex.start_index(ctx.panel.sessions, spec["start"])
        if start is None or day < ctx.panel.sessions[start]:
            return set()
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        rows = sorted(
            (
                r5.order_key(
                    {feature: r26.foreign_pct(ctx, item, k).value},
                    keys,
                    pr.tie_break(day, item.instrument_id),
                ),
                item.instrument_id,
            )
            for item, k in members
        )
        return {iid for _key, iid in rows[: spec["top"]]}
    finally:
        ctx.seconds["aj1_order"] += time.perf_counter() - t0


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    rebalances: list[dict[str, Any]] = field(default_factory=list)
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    years: dict[str, Counter] = field(default_factory=dict)
    null: Counter = field(default_factory=Counter)
    empty: int = 0
    signal_days: int = 0


def _unbought(ctx: Any, names: list[int], s: int) -> Counter:
    """The names ``simulate_events`` would not buy at ``s``: no bar or not
    tradable, locked up (the account's cash does not decide)."""

    out = Counter()
    for iid in names:
        q = ctx.quote(iid, s)
        if q is None or not q.tradable:
            out["not_tradable"] += 1
        elif q.locked_up:
            out["limit_up"] += 1
    return out


def plan_bh2(ctx: Context, first: int, last: int, keep_rows=True) -> Plan:
    """BH2 第 2～5 點 on the rebalance days of the segment: T's population ∩
    the latest edition's top 20 %, held to the next rebalance day; the
    population on the same days; 第 11 點's listed parts."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={"X5": {}, "AJ1": {}})
    t0 = time.perf_counter()
    days = rebalance_days(ctx.ratings, sessions, first, last)
    ctx.seconds["days"] += time.perf_counter() - t0
    order = list(days)
    following = dict(zip(order, order[1:]))
    out.signal_days = len(order)
    for at, kinds in days.items():
        day = sessions[at]
        t0 = time.perf_counter()
        members = lib.universe(panel, day, MIN_LOTS)
        member_ids = {item.instrument_id for item, _k in members}
        edition = latest_edition(ctx.ratings, day)
        rows = top_rows(ctx.ratings, edition, day)
        tops = top_ids(rows)
        null_rows = sum(row.instrument_id is None for row in rows)
        names = sorted(tops & member_ids)
        markets = Counter(panel.symbols.get(i, ("", "", ""))[0] for i in names)
        unbought = _unbought(ctx, names, at + 1)
        groups = groups_of(ctx.ratings, edition)
        transfers = sum(
            1 for iid in tops if iid not in member_ids and moved_before(ctx, iid, day)
        )
        later = Counter(
            TRANSFERRED
            if transferred(ctx, i)
            else DELISTED
            if ctx.statuses.get(i) == DELISTED
            else None
            for i in names
        )
        ctx.seconds["list"] += time.perf_counter() - t0
        x5 = x5_names(ctx, day, members)
        aj1 = aj1_names(ctx, day, members)
        shares = {"X5": overlap_share(names, x5), "AJ1": overlap_share(names, aj1)}
        for key, share in shares.items():
            if share is not None:
                out.overlap[key].setdefault(str(day.year), []).append(share)
        event = {
            "signal_date": day.isoformat(),
            "edition": edition,
            "kind": "+".join(kinds),
            "top": len(tops),
            "null": null_rows,
            "outside": len(tops - member_ids),
            "members": len(members),
            "names": len(names),
            "twse": markets.get("TWSE", 0),
            "tpex": markets.get("TPEx", 0),
            "not_tradable": unbought.get("not_tradable", 0),
            "limit_up": unbought.get("limit_up", 0),
            "groups": group_counts(names, groups),
            "transfers": transfers,
            "delisted_later": later.get(DELISTED, 0),
            "transferred_later": later.get(TRANSFERRED, 0),
            "overlap": shares,
        }
        out.rebalances.append(event)
        out.null["rows"] += null_rows
        out.empty += not names
        year = out.years.setdefault(str(day.year), Counter())
        year["rebalances"] += 1
        year["names"] += len(names)
        year["delisted"] += event["delisted_later"]
        year["transferred"] += event["transferred_later"]
        out.picks[at + 1] = names
        out.population[at + 1] = sorted(member_ids)
        due = following.get(at)
        out.dues[at + 1] = due if due is not None and due <= last else last + 1
        if not keep_rows:
            continue
        for iid in names:
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "edition": edition,
                    "exchange": exchange,
                    "symbol": symbol,
                    "group_count": None if groups is None else len(groups.get(iid, ())),
                }
            )
    return out


def fate(ctx: Any, position: pr.Position, last: int) -> str:
    """One position of the simulation (``FATES``, ``GONE_RULE``)."""

    if position.how == "close":
        return "sold"
    if position.how == "delayed":
        return "delayed_next" if position.sold == position.due + 1 else "delayed_later"
    gone = gone_kind(ctx, position.instrument_id, last)
    if gone is not None:
        return gone
    return "end" if position.due > last else "unsold_due"


def fates_of(ctx: Any, positions: list[pr.Position], last: int) -> dict[str, int]:
    counts = Counter(fate(ctx, p, last) for p in positions)
    return {key: counts.get(key, 0) for key in FATES}


def fates_estimate(ctx: Any, planned: Plan, last: int) -> dict[str, int]:
    """``LISTED_RULES["estimate"]`` (--coverage-only): each name bought at
    T+1, walked on the tradable and locked flags only."""

    counts = Counter()
    for s, names in planned.picks.items():
        if s > last:
            continue
        due = planned.dues[s]
        for iid in names:
            q = ctx.quote(iid, s)
            if q is None or not q.tradable or q.locked_up:
                continue
            if due <= last:
                q = ctx.quote(iid, due)
                if q is not None and q.tradable and not q.locked_down:
                    counts["sold"] += 1
                    continue
                sold = next(
                    (
                        k
                        for k in range(due + 1, last + 1)
                        if (q := ctx.quote(iid, k)) is not None
                        and q.tradable
                        and not q.locked_down
                    ),
                    None,
                )
                if sold is not None:
                    counts["delayed_next" if sold == due + 1 else "delayed_later"] += 1
                    continue
            gone = gone_kind(ctx, iid, last)
            counts[gone or ("end" if due > last else "unsold_due")] += 1
    return {key: counts.get(key, 0) for key in FATES}


def invested_estimate(rebalances: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only): bought at T+1 ÷ names,
    the mean over the days with a list."""

    values = [
        (e["names"] - e["not_tradable"] - e["limit_up"]) / e["names"]
        for e in rebalances
        if e["names"]
    ]
    return statistics.fmean(values) if values else None


def questions(
    segment: str,
    rebalances: list[dict[str, Any]],
    editions: dict[int, list[date]],
    sessions: list[date],
    null: int,
) -> dict[str, Any]:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration."""

    known = set(sessions)
    registered_ = REGISTERED.get(segment, ())
    mine = [e["names"] for e in rebalances]
    pairs = []
    for at in range(max(len(mine), len(registered_))):
        a = mine[at] if at < len(mine) else None
        b = registered_[at] if at < len(registered_) else None
        share = a / b - 1 if a is not None and b else None
        pairs.append([a, b, share])
    odd = {}
    for edition, days in editions.items():
        problems = []
        if len(days) > 1:
            problems.append("more_than_one")
        if any(day not in known for day in days):
            problems.append("not_a_session")
        if days != [REGISTERED_DAYS.get(edition)]:
            problems.append("not_registered")
        if problems:
            odd[str(edition)] = {"days": [d.isoformat() for d in days],
                                 "problems": problems}  # fmt: skip
    return {
        "zero_days": [e["signal_date"] for e in rebalances if not e["names"]],
        "registered": pairs,
        "registered_ask": len(mine) != len(registered_)
        or any(s is None or abs(s) > REGISTERED_SHARE for _a, _b, s in pairs),
        "null": null,
        "editions": odd,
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
    ctx: Any, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population): AF1's one account
    (``explore_research.simulate_events``), ``top`` None (1/n each), the same
    rebalance days."""

    mine = ex.simulate_events(planned.picks, planned.dues, ctx.quote, first, last, None)
    population = ex.simulate_events(
        planned.population, planned.dues, ctx.quote, first, last, None
    )
    return mine, population


def _listed(planned: Plan) -> dict[str, Any]:
    return {
        "rebalances": planned.rebalances,
        "overlap": {
            key: overlap_summary(by_year) for key, by_year in planned.overlap.items()
        },
        "years": {key: dict(row) for key, row in sorted(planned.years.items())},
        "null": dict(planned.null),
        "empty": planned.empty,
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BH2 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bh2(ctx, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result.update(_listed(planned))
    result["editions"] = {
        str(k): [d.isoformat() for d in v] for k, v in edition_days(ctx.ratings).items()
    }
    if coverage_only:
        result["fates"] = fates_estimate(ctx, planned, last)
        result["invested"] = invested_estimate(planned.rebalances)
        result["questions"] = questions(
            segment,
            planned.rebalances,
            edition_days(ctx.ratings),
            sessions,
            planned.null.get("rows", 0),
        )
        result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
        return result
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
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
    result["fates"] = fates_of(ctx, mine.positions, last)
    rebalance_results(ctx, planned, mine, first, last)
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


def rebalance_results(
    ctx: Any, planned: Plan, mine: Any, first: int, last: int
) -> None:
    """第 11 點 each rebalance: the invested share at T+1's close (the
    positions' value ÷ the equity, ``simulate_events``) and the fates of the
    positions bought at T+1."""

    sessions = ctx.panel.sessions
    by_buy: dict[int, list[pr.Position]] = defaultdict(list)
    for position in mine.positions:
        by_buy[position.bought].append(position)
    for event in planned.rebalances:
        s = sessions.index(date.fromisoformat(event["signal_date"])) + 1
        event["invested"] = mine.invested[s - first] if s <= last else None
        event["fates"] = fates_of(ctx, by_buy.get(s, []), last)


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
_excess_line = r15._excess_line
_yearly_lines = r15._yearly_lines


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
    return (
        f"- 段落（第 7 點，共同的分段）：探索段 {FIRST_SIGNAL}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）；"
        "訊號依 T 的下一個交易日分段，兩段各自獨立模擬"
    )


KIND_NAMES = {"start": "段首", "edition": "換屆日", "start+edition": "段首、換屆日"}
FATE_NAMES = {
    "sold": "調倉日收盤賣出",
    "delayed_next": "順延到 T′+1 開盤賣（錢併進新名單）",
    "delayed_later": "順延到 T′+1 以後（錢留現金到下一個調倉日）",
    "unsold_due": "調倉日之後到段末都賣不掉（仍有日線）",
    "end": "段末正常持有（期末未賣）",
    "gone_delisted": "持有中下市（期末未賣）",
    "gone_transferred": "持有中轉板（期末未賣）",
    "gone_other": "沒有日線到段末（其他）",
}


def rebalance_lines(rebalances: list[dict[str, Any]], simulated: bool) -> list[str]:
    head = ["調倉日 T", "屆別", "調倉的原因", "前 20% 評級列的檔數", "其中不在母體", "名單檔數",
            "上市", "上櫃", "T+1 停牌或沒有日線", "T+1 漲停鎖死",
            "投入比例" if simulated else "T+1 買得到的比例（估計）",
            "轉板後不在名單", "之後下市", "之後轉板", "和 X5 的重疊", "和 AJ1 的重疊"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | ---: | --- | " + " | ".join("---:" for _ in head[3:]) + " |",
    ]
    for e in rebalances:
        if simulated:
            invested = _pct(e.get("invested"), 1)
        else:
            bought = e["names"] - e["not_tradable"] - e["limit_up"]
            invested = _pct(bought / e["names"] if e["names"] else None, 1)
        cells = [e["signal_date"], str(e["edition"] if e["edition"] is not None else "—"),
                 KIND_NAMES.get(e["kind"], e["kind"]), f"{e['top']:,}", f"{e['outside']:,}",
                 f"{e['names']:,}", f"{e['twse']:,}", f"{e['tpex']:,}",
                 f"{e['not_tradable']:,}", f"{e['limit_up']:,}", invested,
                 f"{e['transfers']:,}", f"{e['delisted_later']:,}",
                 f"{e['transferred_later']:,}", _pct(e["overlap"]["X5"], 1),
                 _pct(e["overlap"]["AJ1"], 1)]  # fmt: skip
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def group_lines(rebalances: list[dict[str, Any]]) -> list[str]:
    keys = (*GROUPS, "multi", "none")
    head = [
        "調倉日 T",
        "屆別",
        *(f"`{g}`" for g in GROUPS),
        "2 個以上分組",
        "不在任何分組",
    ]
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | ---: | " + " | ".join("---:" for _ in keys) + " |",
    ]
    for e in rebalances:
        groups = e.get("groups")
        cells = [f"{groups[k]:,}" if groups else "—" for k in keys]
        edition = str(e["edition"] if e["edition"] is not None else "—")
        lines.append(f"| {e['signal_date']} | {edition} | " + " | ".join(cells) + " |")
    return lines


def year_lines(years: dict[str, Any]) -> list[str]:
    lines = [
        "| T 的年 | 調倉次數 | 名單檔次 | 之後下市的檔次 | 之後轉板的檔次 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for year, row in sorted(years.items()):
        lines.append(
            f"| {year} | {row.get('rebalances', 0):,} | {row.get('names', 0):,} "
            f"| {row.get('delisted', 0):,} | {row.get('transferred', 0):,} |"
        )
    return lines


def fate_lines(fates: dict[str, int]) -> list[str]:
    return [
        "| 去向 | 部位數 |",
        "| --- | ---: |",
        *(f"| {FATE_NAMES[key]} | {fates.get(key, 0):,} |" for key in FATES),
    ]


def overlap_line(overlap: dict[str, Any]) -> str:
    parts = []
    for key in ("X5", "AJ1"):
        part = overlap.get(key) or {}
        parts.append(
            f"和 {key} 的重疊平均 {_pct(part.get('mean'), 1)}（{part.get('days', 0):,} 個調倉日）"
        )
    return "；".join(parts) + "。"


def listed_lines(name: str, result: dict[str, Any], simulated: bool) -> list[str]:
    """第 11 點 in summary.md and coverage.md (counts only)."""

    if result.get("rebalances") is None:
        return []
    fates_title = "部位的去向" + ("" if simulated else "（估計，不讀價格）")
    return [
        f"## 每次調倉（{name} 第 7、11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["rebalances"] + "。",
        "",
        *rebalance_lines(result["rebalances"], simulated),
        "",
        f"名單是空的調倉日 {result.get('empty', 0):,} 個（"
        + OVERLAP_NOTE["empty"]
        + "）。",
        "",
        f"## 和 X5、AJ1 的重疊（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["overlaps"] + "。",
        "",
        overlap_line(result.get("overlap") or {}),
        "",
        f"## 名單裡屬於各分組的檔數（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["groups"] + "。",
        "",
        *group_lines(result["rebalances"]),
        "",
        f"## 轉板後不在名單（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["transfers"] + "。",
        "",
        f"全段 {sum(e['transfers'] for e in result['rebalances']):,} 件（每次調倉見上表）。",
        "",
        f"## 依年的之後下市、轉板（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["years"] + "。",
        "",
        *year_lines(result.get("years") or {}),
        "",
        f"## {fates_title}（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["fates"] + "。",
        "",
        *fate_lines(result.get("fates") or {}),
        "",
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
        f"- 假設：{spec['direction']}；{spec['label']}；不設上限、每檔 1／n、持有到下一個調倉日",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：第一個訊號日 {window.get('first_signal', '—')}，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；調倉 {window.get('signal_days', '—')} 次",
        _segment_line(),
        f"- 退化：{DEGENERATE[name]}",
        f"- 限制：{LIMITS[name]}",
        f"- {OVERLAP_NOTE['counter']}",
        f"- {OVERLAP_NOTE['private']}",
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
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
        ]
    lines += listed_lines(name, result, simulated="excess" in result)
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
    (out / "README.md").write_text(
        f"# {name} 的輸出\n\n{OVERLAP_NOTE['private']}。\n", encoding="utf-8"
    )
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
    events = result.get("rebalances")
    if events:
        row["names"] = statistics.fmean(e["names"] for e in events)
        row["rebalances"] = len(events)
        row["empty"] = result.get("empty", 0)
    for key in ("fates", "overlap"):
        if result.get(key) is not None:
            row[key] = result[key]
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
        OVERLAP_NOTE["BH2_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十七輪：BH2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BH2 是一個帳戶（AF1 的帳戶，`explore_research.simulate_events`，不設上限、每檔 1／n），"
        "調倉日是換屆日與段的第一個訊號日；母體與基準是上市、上櫃都算的共同口徑母體；日數是有淨值的交易日",
        *(f"- {name} 的限制：{text}" for name, text in LIMITS.items()),
        f"- {OVERLAP_NOTE['counter']}",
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
        if row.get("names") is not None:
            listed.append(
                f"- {name} 調倉 {row['rebalances']:,} 次，每次的名單檔數平均 "
                f"{lib.num(row['names'], 1)}；名單是空的調倉日 {row.get('empty', 0):,} 個"
            )
        if row.get("overlap"):
            listed.append(f"- {name} " + overlap_line(row["overlap"]))
        fates = row.get("fates")
        if fates:
            listed.append(
                f"- {name} 的部位："
                + "、".join(f"{FATE_NAMES[k]} {fates.get(k, 0):,}" for k in FATES)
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
    "- 只數評鑑列、調倉日、母體、名單與 T+1 買不買得到；不跑模擬、不算報酬",
    f"- BH2：{DEGENERATE['BH2']}",
    "- 每次調倉（第 7、11 點）：" + OVERLAP_NOTE["rebalances"],
    "- 和 X5、AJ1 的重疊（第 11 點）：" + OVERLAP_NOTE["overlaps"],
    "- 名單裡屬於各分組的檔數（第 11 點）：" + OVERLAP_NOTE["groups"],
    "- 轉板後不在名單（第 11 點）：" + OVERLAP_NOTE["transfers"],
    "- 依年的之後下市、轉板（第 11 點）：" + OVERLAP_NOTE["years"],
    "- 部位的去向（第 11 點）：" + OVERLAP_NOTE["fates"],
    "- 平均投入比例是不讀價格的估計：每個調倉日 T+1 買得到的檔數 ÷ 名單檔數，再平均（名單是空的調倉日不計）；"
    "探索段、驗證段的報告列模擬的實數（T+1 收盤時部位占淨值的比例）",
    "- 部位的去向在 `--coverage-only` 是估計：T+1 買得到的每一檔，照 `simulate_events` 的順序只看日線的有無、"
    "能不能成交與跌停鎖死（不讀價格）：到期那天賣得掉的記賣出，賣不掉的找之後第一個賣得掉的開盤，"
    "在 T′+1 的記「順延到 T′+1」、更晚的記「順延到 T′+1 以後」，到段末都賣不掉的照持有中下市、轉板的判準分類",
    "- 前 20% 評級列裡 `instrument_id` 是 NULL 的列數：登記段寫評級列都對得到，應為 0",
    "- 各屆的 `available_date`：讀到的每一屆列出它的日子，和登記段第 4 點的 12 個日子對照；"
    "同一屆不只一個日子、不是 `Panel.sessions` 的一天，或和第 4 點不同時列出",
    "- 和登記段第 7 點的對照：每次調倉在母體的檔數（名單檔數）對「各次前 20% 在近似母體的家數」，逐次列兩邊的數。"
    "口徑差：① 第 7 點只要換屆日當天有日線、含當天往前 20 根平均 ≥ 1,000 張的 `stock`／`ipo`，本工具用 T 日的母體"
    "（`evidence_lib.universe`：T 日有非停牌的日線、20 日均量 ≥ 1,000 張，扣停牌根）；② 第 7 點沒扣日線排除清單，"
    "本工具的日線是載入的日線（含日線排除清單）；③ 段首那一列登記段的數和同一屆換屆日相同"
    "（驗證段 152＝第 5 屆），本工具數的是段首 T 當天的母體",
)


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = []
    for segment, part in segments.items():
        stage = SEGMENT_NAMES[segment]
        for name, row in part["hypotheses"].items():
            q = row.get("questions") or {}
            editions = q.get("editions") or {}
            lines += [
                f"- {stage} {name} 名單是 0 檔的調倉日："
                + ("、".join(q.get("zero_days") or []) or "沒有"),
                f"- {stage} {name} 前 20% 評級列裡 `instrument_id` 是 NULL 的列 "
                f"{q.get('null', 0):,}（應為 0）",
                f"- {stage} {name} 和登記段第 7 點的對照差超過 10%（或調倉次數不同）："
                + ("是" if q.get("registered_ask") else "否"),
                f"- {stage} {name} 各屆的 `available_date` 和第 4 點不同、不是交易日或同一屆不只一個："
                + (
                    "、".join(
                        f"第 {k} 屆 {'／'.join(v['days'])}（{'、'.join(v['problems'])}）"
                        for k, v in editions.items()
                    )
                    or "沒有"
                ),
            ]
    return lines


def registered_lines(segments: dict[str, Any]) -> list[str]:
    lines = [
        "| 段 | 第幾次調倉 | 調倉日 T | 在母體的檔數（本工具） | 第 7 點的家數 | 差 |",
        "| --- | ---: | --- | ---: | ---: | ---: |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            q = row.get("questions") or {}
            days = [e["signal_date"] for e in row.get("rebalances") or []]
            for at, (mine, theirs, share) in enumerate(q.get("registered") or [], 1):
                day = days[at - 1] if at <= len(days) else "—"
                lines.append(
                    f"| {SEGMENT_NAMES[segment]} | {at} | {day} "
                    f"| {'—' if mine is None else f'{mine:,}'} "
                    f"| {'—' if theirs is None else f'{theirs:,}'} | {_pct(share, 1)} |"
                )
    return lines


def edition_lines(editions: dict[str, list[str]]) -> list[str]:
    lines = [
        "| 屆別 | 表裡的 `available_date` | 第 4 點的日子 |",
        "| ---: | --- | --- |",
    ]
    for edition, days in editions.items():
        registered_ = REGISTERED_DAYS.get(int(edition))
        lines.append(
            f"| {edition} | {'、'.join(days)} | "
            f"{registered_.isoformat() if registered_ else '—'} |"
        )
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BH2 資料覆蓋（探索段與驗證段，不含報酬）",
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
        "## 探索段前先提問的情況（#1495 範圍第 4 項）",
        "",
        *question_lines(body["segments"]),
        "",
        "## 和登記段第 7 點的對照",
        "",
        *registered_lines(body["segments"]),
        "",
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、`governance_evaluations` "
            f"{load_seconds.get('ratings', 0):.1f} 秒、`foreign_holdings_daily` "
            f"{load_seconds.get('foreign', 0):.0f} 秒、標的 "
            f"{load_seconds.get('instruments', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根，"
            f"評鑑列 {part.get('rating_rows', 0):,} 列。",
            "",
            "### 還原的減資停止買賣",
            "",
            "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
            "同 `round42_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
            "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
            "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
            "",
            *r37.reduction_lines(part.get("reductions") or {}),
            "",
            "### 耗時",
            "",
            *seconds_lines(part),
            "",
            "`days` 是調倉日、`list` 是母體與名單（含 T+1 買不買得到與另列），"
            "`x5_order`、`aj1_order` 是同一個 T 算 X5、AJ1 名單的時間。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window = row["window"] or {}
            lines += [
                f"### {name}（第一個訊號日 {window.get('first_signal', '—')}，{window.get('days', 0)} 日）",
                "",
                "各屆的 `available_date`（讀到的列）：",
                "",
                *edition_lines(row.get("editions") or {}),
                "",
                f"平均投入比例（估計）{_pct(row.get('invested'), 1)}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row, simulated=False)),
            ]  # fmt: skip
    lines += [
        "某個調倉日名單是 0 檔、某次調倉在母體的檔數和登記段第 7 點的家數差超過 10%、"
        "前 20% 評級列裡有 `instrument_id` 是 NULL 的列，或某屆的 `available_date` 和第 4 點的日子不同、"
        "不是交易日或同一屆不只一個時，先在工具單提問、不跑探索段。",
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
            "rating_rows": len(ctx.ratings),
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
    """The exploration and the validation need ``governance_evaluations``
    (the list) and ``foreign_holdings_daily`` (AJ1's overlap, as
    ``round24_research`` with the tables of its overlaps)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十七輪「需要的資料」)"
        for name in (GOV_TABLE, r26.FOREIGN_TABLE)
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
        help="exploration only: counts of rows, rebalance days, members and "
        "fills of the exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BH2; each runs "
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
