"""Round 57 of the new-strategy exploration: BW1 (#1592).

docs/spec/evidence.md 第五十七輪：BW1 and 第五十七輪實作釋義: the hypothesis
was registered (commit ``075e1639``, #1586, decision 7684847504) before
anyone ran a tool on it.  Nothing here is a command-line option: a change of
a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round56_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BW1 is one account
(``explore_research.simulate_events``, X7's event-day account, ``top`` 20)
on the first Monday-to-Friday session of every month; the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``
through ``round42_research.reduction_adjusted``), ``explore_judge``, the
shares (``model_features.load_shares``), the lists and the variables of the
overlap (Z1 ``round8_research``, Y2 ``round7_research``, W1 and W2
``round6_research``, J4 ``round12_research``, AN1 ``round30_research``, X5
``round26_research.x5_names``, AF1 ``round24_research.af_names`` on
``round14_research.quarter_events``), ``explore_research.turnover_60``, the
industries (``round50_research.industries_of``, the member table of
``mainstream_research``), the statuses, the overlap share, the gate, the
ledgers and the ledger's write check are imported.  New here are only the
monthly event days, to(d), TO(m), ``vt_60`` and 第 17 點's listed parts.

Each event day T (the month's first Monday-to-Friday session, T ≥
2012-12-03, after its close):

- to(d) = ``market_bars.volume`` ÷ ``shares_issued`` of the same instrument
  and day (its own exchange's source), both valued, a non-suspended bar;
- TO(m) the mean of month m's to(d) (by ``trading_date``'s year-month),
  missing with fewer than 10 days;
- the window is the 60 months before T's month; ``vt_60`` = the least
  squares slope of TO(k) on k = 1..60 ÷ the mean of the 60 TO; small first,
  ties by sha256(<T>:<instrument_id>); the first 20, 1/20 of T+1's cash
  each, held to the next event day's close.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.481 (100 hypotheses) on the validation.  Before
the used segment is loaded the validation's panel is let go (PR #905
review).  ``--coverage-only`` writes counts of the exploration and the
validation (each loaded to its own end), no return at all.  ``picks.csv``
and ``trades.csv`` name companies and stay in the local output folder, a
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
from array import array
from bisect import bisect_left, bisect_right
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
import model_features as mf  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round6_research as r6  # noqa: E402
import round7_research as r7  # noqa: E402
import round8_research as r8  # noqa: E402
import round10_research as r10  # noqa: E402
import round12_research as r12  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round24_research as r24  # noqa: E402
import round26_research as r26  # noqa: E402
import round29_research as r29  # noqa: E402
import round30_research as r30  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round50_research as r50  # noqa: E402

VERSION = 1
DESIGN = "1592"
TOOL = "round57_research"
REGISTRATION_COMMIT = "075e1639"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1586#issuecomment-7684847504"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 16 點: the common segments
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (SEGMENTS): the exploration's first event day from "
    "the start, a later segment's first event day from the session before its "
    "first day; equity from the session after it; each segment simulated on "
    "its own, reading the bars, the shares, the overlap's rows and the member "
    "snapshots to its last day (included) only"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第五十七輪 門檻: 1 − Φ(z) = 0.025 ÷ 100, z = 3.4808, 3.481 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.481
ROUND = 57
ROUND_SIZE = 1
# the 99 of round 56's paragraph and BW1
CUMULATIVE = 100
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the shares_outstanding_daily rows on "
    "the bars' days (model_features.load_shares), the stock/ipo bars with "
    "volume NULL, AN1's day trades (round30_research.load_day_trades), AF1's "
    "valuations on the quarter event days (round23_research.load_valuations), "
    "the member snapshots to the last day (mainstream_research.read_members), "
    "the instruments' status"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "valued_population"
TAIEX = pr.TAIEX
EVENTS = "events"
LOW = r5.LOW
# evidence.md 開頭「還原」 (#1343, #1349)
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading "
    "changes; the volumes are the stored ones (not divided)"
)

# 第 1 點, 實作釋義「事件日的取法」「事件日與持有」
WEEKDAYS = 5  # Monday .. Friday: date.weekday() < 5
EVENT_RULE = (
    "Panel.sessions (the stock bars' trading_date): the first session of "
    "every calendar month whose weekday is Monday to Friday; a Saturday "
    "make-up session skipped by the calendar only (round14_research's K2 "
    "rule); held to the next event day's close, the new list bought at its "
    "T+1 open"
)

# 第 2、9、10 點, 實作釋義「發行股數的取法」
SHARES_TABLE = mf.SHARES_TABLE
SHARES_COLUMNS = ("instrument_id", "trading_date", "shares_issued", "source")
SHARES_SOURCES = mf.SHARES_SOURCES
BARS_TABLE = "market_bars"
VOLUME = "volume"
TO_RULE = (
    "to(d) = market_bars.volume(d) / shares_issued(d) of the same instrument "
    "and day; the shares by model_features.load_shares (TWSE twse_mi_qfiis "
    "only; TPEx tpex_daily_quotes, that day without it tpex_daily_close_quotes; "
    "the other exchange's source not read; no earlier day carried; a share "
    "count <= 0 not valued); a volume NULL (read apart, evidence_lib reads "
    "it as 0) or no shares row: no to(d) that day; a volume 0 is a valued 0; "
    "a suspended bar not counted"
)
NO_FILTER_RULE = (
    "not filtered: both markets in one order; a transferred company's two "
    "instruments each on its own bars, not joined; the volume as stored, odd "
    "lots, after-hours fixed price and block trades not split off"
)

# 第 3、4、5、13 點, 實作釋義「窗口的月份」「迴歸的 k」
MONTHS = 60
MIN_DAYS = 10
MONTH_RULE = (
    "a month by trading_date's year and month; TO(m) the arithmetic mean of "
    "the month's to(d); fewer than MIN_DAYS days with a to(d): TO(m) missing; "
    "the TPEx bars 2007-04-23..2007-11-30 not read (the bar exclusions)"
)
WINDOW_RULE = (
    "T in month y-m: the window is (y-m - 60) .. (y-m - 1), T's own month "
    "not used; every one of the 60 TO valued, k = 1 the oldest month, k = 60 "
    "the month before T's, k not skipped"
)
K_MID = (MONTHS + 1) / 2  # 30.5
SXX = sum((k - K_MID) ** 2 for k in range(1, MONTHS + 1))  # 17,995
FORMULA = (
    "vt_60 = slope / mean, slope = sum((k - 30.5) * (TO(k) - mean)) / "
    "sum((k - 30.5) ** 2), mean the arithmetic mean of the 60 TO; mean <= 0 "
    "missing; not trimmed, not winsorized"
)
MEAN_MIN = 0.0  # a mean ≤ 0: missing
# 第 6 點, 實作釋義「缺值原因的順序」「『沒有日線』『不足 10 天』以 to(d) 數」
MISSING_ORDER = ("no_bars", "short", "nonpositive")
MISSING_RULE = (
    "in order, each name its first: no_bars (a month of the window without "
    "any to(d), the window earlier than the research DB's start or the "
    "instrument's first bar included), short (a month with fewer than "
    "MIN_DAYS days with a to(d)), nonpositive (the mean <= 0); missing: not "
    "in the sub-population, in the population and the benchmark; vt_60 = 0 "
    "or positive is ranked by its value"
)

# 第 7、8、12 點
ORDER = (
    "by vt_60, small first among the valued only (round5_research.order_key "
    "LOW), ties by sha256(<T>:<instrument_id>); both markets in one order"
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
    "the sub-population: T's population members with vt_60 valued, all of "
    "them, 1/n each, the same account rule (listed only)"
)
FIRST_SIGNAL = date(2012, 12, 3)
VALIDATION_FIRST_EVENT = date(2020, 1, 2)

# 第 17 點: the listed parts
DELISTED_STATUSES = r23.DELISTED_STATUSES
TOP_INDUSTRIES = r50.TOP_INDUSTRIES
RECENT_MONTHS = 12  # 近 12 個月: the window's last 12 TO
# the research DB's first month of each market (上櫃 after the bar exclusions)
DB_START = {"TWSE": (2004, 2), "TPEx": (2007, 12)}
CONCENTRATION_RULE = (
    "among the sub-population (round29_research.turnover_shares, the rank "
    "share (the valued below it + 1) / the valued), the median over the list: "
    "recent (the mean of the window's last RECENT_MONTHS TO), shares (the "
    "largest / the smallest shares_issued of the window's days with a to(d)), "
    "age (months from the first bar's month to T's month, the first bar of "
    "the loaded panel; a first bar in DB_START's month counted as is and the "
    "list's such names counted apart)"
)
AF1_SAME_DAY = True  # AF1: the latest quarter event day on or before T
AF1_RULE = (
    "AF1's list of the latest round14_research.quarter_events day E with E <= "
    "T (AF1_SAME_DAY), round24_research.af_names on E's population; before "
    "its first signal day (2013-05-15) no list"
)
Z1, Y2, W1, W2, J4, AN1, X5, AF1 = "Z1", "Y2", "W1", "W2", "J4", "AN1", "X5", "AF1"
OVERLAPS = (Z1, Y2, W1, W2, J4, AN1, X5, AF1)
# 統籌已定: the module and its version of each overlap's list
OVERLAP_TOOLS = {
    Z1: ("round8_research", 1),
    Y2: ("round7_research", 1),
    W1: ("round6_research", 1),
    W2: ("round6_research", 1),
    J4: ("round12_research", 1),
    AN1: ("round30_research", 1),
    X5: ("explore_research", 2),
    AF1: ("round23_research", 1),
}
SPEARMAN_KEYS = {Y2: "turnover_cv_240", W1: "amihud_60", W2: "reversal_720_240"}
# the Context's attribute each list is ranked with (the same base)
RANK_CONTEXTS = {Z1: "z1", Y2: "y2", W1: "w", W2: "w", J4: "j4"}
OVERLAP_RULE = (
    "each list on the same T by its tool's current version: Z1, Y2, W1, W2, "
    "J4 their HYPOTHESES ranked on T's population (round8/round7/round6 rank, "
    "round12 rank_j4), the first top; AN1 round30_research.dt_ratio_60 "
    "valued, small first, 20; X5 round26_research.x5_names (explore_research "
    "第 2 版 HYPOTHESES['X5'], 50); none before a list's own start; AF1 "
    "AF1_RULE; |BW1's list ∩ it| / BW1's names (round10_research."
    "overlap_share); a day without either list not averaged, counted apart"
)
SPEARMAN_RULE = (
    "Spearman of vt_60 and Y2's turnover_cv_240, W1's amihud_60, W2's "
    "reversal_720_240 among the sub-population with the other valued: "
    "Pearson of the average ranks (ties their mean rank); fewer than 2 or no "
    "spread: none"
)
LISTED_RULES = {
    "events": (
        "each event day: the population, the sub-population, the list and "
        "each missing reason (MISSING_ORDER)"
    ),
    "concentration": CONCENTRATION_RULE,
    "turnover": (
        "the list's rank share among the population's explore_research."
        "turnover_60 on T (round29_research.turnover_shares)"
    ),
    "industries": "round50_research.industries_of (第五十輪實作釋義「產業分布的取法」)",
    "delisted": (
        "by T's year, the population members whose instruments.status is in "
        "DELISTED_STATUSES and those of them with vt_60 missing, by reason "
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
    "unrestricted": "every instrument of the panel with vt_60 valued on T, not limited to the population",
}
# 範圍第 5 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 1738, VALIDATION: 1153}
REGISTERED_EVENTS = {
    EXPLORATION: (85, date(2012, 12, 3), date(2019, 12, 2)),
    VALIDATION: (57, date(2020, 1, 2), date(2024, 9, 2)),
}
REGISTERED_RANGE = {EXPLORATION: (267, 537), VALIDATION: (401, 798)}
# T: (近似母體, 60 個月版有值, ∩ 母體（BW1）)
REGISTERED_COUNTS = {
    date(2013, 1, 2): (410, 1015, 324),
    date(2013, 6, 3): (514, 1047, 417),
    date(2014, 1, 2): (522, 1074, 412),
    date(2014, 6, 3): (524, 1108, 425),
    date(2015, 1, 5): (424, 1148, 364),
    date(2015, 6, 1): (452, 1148, 385),
    date(2016, 1, 4): (377, 1195, 315),
    date(2016, 6, 1): (326, 1198, 273),
    date(2017, 1, 3): (351, 1247, 323),
    date(2017, 6, 1): (447, 1262, 392),
    date(2018, 1, 2): (456, 1289, 406),
    date(2018, 6, 1): (461, 1292, 416),
    date(2019, 1, 2): (373, 1328, 336),
    date(2019, 6, 3): (396, 1332, 363),
    date(2020, 1, 2): (453, 1359, 413),
    date(2020, 6, 1): (563, 1375, 510),
    date(2021, 1, 4): (677, 1405, 627),
    date(2021, 6, 1): (698, 1421, 642),
    date(2022, 1, 3): (621, 1451, 575),
    date(2022, 6, 1): (496, 1459, 459),
    date(2023, 1, 3): (495, 1468, 456),
    date(2023, 6, 1): (596, 1485, 549),
    date(2024, 1, 2): (606, 1522, 567),
    date(2024, 6, 3): (724, 1546, 688),
}
REGISTERED_SHARE = 0.10  # the sub-population off the registered by more than 10 % asks
FEW_NAMES = 20  # an event day with fewer valued names than N asks
DAYS_RULE = (
    "第 16 點的段內交易日數研究 DB 的 TAIEX trading_date（panel 的 index_close），"
    "探索段從 2012-12-03、驗證段從 2020-01-02 數到段末；事件日另以 TAIEX 的 "
    "trading_date 照同一個取法數，和 Panel.sessions 數的比；登記段「依事件日的"
    "檔數」落在段內的日期每一個都要是本工具的事件日，不是就提問"
)
CHECK_RULE = (
    "the stock/ipo market_bars rows to the segment's last day: volume NULL, "
    "volume 0, is_suspended; the TPEx instrument-days of shares_outstanding_"
    "daily to the last day with both TPEx sources; the panel's non-suspended "
    "bars without the instrument's own exchange's shares row (listed only)"
)

# The registration (docs 第五十七輪：BW1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BW1": {
        "engine": EVENTS,
        "direction": "交易活動的長期趨勢（不在原本的四個方向裡）",
        "label": "每月第一個交易日，`vt_60`（前 60 個完整月的月平均日週轉率對時間的斜率 "
        "÷ 60 個月的平均）小者先取 20 檔",
        "rule": "monthly",
        "keys": (("vt_60", LOW),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": "next_event",
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BW1": "① 原文沒讀全文：量用股數還是週轉率、Table 1 的內容、原文的解釋，都靠 CZ 的程式與二手轉述"
    "（決定第 1 點）。原文沒有自己的理論；"
    "② 和 CZ／文獻的差別：週轉率（CZ 是成交股數）、60 個月都要有值（CZ 至少 30）、不 trim（CZ 刪上下 1%）、"
    "窗口不含 T 所在月、每月換倉取 20 檔只做多（CZ 是五分位、每年 6 月換、持有 12 個月）；"
    "③ 做多那一邊的機制只是作者的解釋：L&S 的動能生命週期沒有被檢定過；L&S 的 ΔV 也不是本輪的斜率；"
    "④ 和低週轉、長期輸家、價值股可能重疊：L&S 說低量股多是價值股與被忽略的股票；看第 17 點的集中度與重疊；"
    "⑤ 排除的公司：上市未滿 5 年、窗口內有一個月不足 10 天（停牌超過半個月）、轉板後未滿 5 年的，都不在子集，"
    "母體仍含它們。停牌多半是困境，排除的方向和本假設相反；"
    "⑥ 每月整批換：慢變數每月換，多半換回同幾檔，成本比每年換多；母體也同樣每月換，超額不受影響，絕對報酬受影響；"
    "⑦ 量的口徑：成交股數含零股、盤後定價、鉅額；2020-10-26 起有盤中零股，零股的比例很小，不另處理；"
    "⑧ 反面與衰退：MP 的平均衰退、Hanna & Ready、Gervais 等的短期反向、HXZ 是否收錄沒核實、"
    "台股沒有直接證據（第 18 點）",
}
# The degenerate cases as the code judges them (第五十七輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BW1": "to(d) 是同一檔、同一天的 `market_bars.volume` ÷ `shares_outstanding_daily.shares_issued`，"
    "發行股數照 `model_features.load_shares`（上市只讀 `twse_mi_qfiis`；上櫃讀 `tpex_daily_quotes`，"
    "那一天沒有時讀 `tpex_daily_close_quotes`；另一個交易所的來源不讀；不往前沿用；股數 ≤ 0 當沒有值）；"
    "`volume` 是 NULL（另讀，`evidence_lib` 把它讀成 0）或那一天沒有發行股數列的日子沒有 to(d)，"
    "`volume`＝0 的日子 to(d)＝0 照算，停牌的日線不算；月份以 `trading_date` 的年月歸，"
    "有 to(d) 的日子 < 10 天的月缺值；T 在 y-m 月時窗口是 (y-m − 60)～(y-m − 1)，T 所在月份不用；"
    "缺值的原因依序判、每檔只算第一個：窗口裡有月份沒有任何 to(d)（含窗口早於研究 DB 的起始月或這一檔的第一根日線）、"
    "有月份不足 10 天、60 個 TO 的平均 ≤ 0；`vt_60`＝0 或是正的照值排序，不是缺值；"
    "缺值的不進子集，留在母體與基準；"
    '只在有值的檔裡小者先、同值以 `sha256("<T>:<instrument_id>")` 小者先取前 20，兩市一起排，每檔是 T+1 開盤帳戶現金的 1／20，'
    "不足 20 檔的部分留現金、不以缺值的檔遞補；名單裡買不到的那一份（停牌、沒有日線、漲停鎖死）留現金，不遞補",
}
OVERLAP_NOTE = {
    "literature": "文獻讀到哪裡：Haugen & Baker (1996) 沒取得全文（OpenAlex、Semantic Scholar 標 closed，"
    "ScienceDirect 403，Wayback 沒有快照），定義照 Chen & Zimmermann 的程式（讀了全文）與 `SignalDoc.csv`；"
    "Lee & Swaminathan (2000)、McLean & Pontiff (2016) 讀了出版版全文；Jacobs & Müller 讀了 2017 年工作論文全文"
    "（Online Appendix 沒取得）；Gervais, Kaniel & Mingelgrin (2001)、Hanna & Ready (2005) 只讀摘要；"
    "Merton (1987)、Brennan, Chordia & Subrahmanyam (1998) 只核對書目；Hou, Xue & Zhang 只讀 global-q.org 的 "
    "testing portfolios 頁；台股的文獻只讀摘要（期刊兩篇、碩士論文一篇）",
    "BW1_survivor": "- 存活者偏差（BW1）：`market_bars` 與 `shares_outstanding_daily` 含之後下市、轉板的公司；"
    "上櫃轉上市的公司是兩個標的，各自的日線各算、不接起來（第 12 點）；"
    "依年的下市、轉板股缺值檔次在 `BW1/summary.md` 的「依年的下市、轉板股」",
    "events": "每個事件日：母體檔數、子集檔數（母體裡 `vt_60` 有值的）、名單檔數、各缺值原因的檔數"
    "（窗口有月份沒有日線、有月份不足 10 天、平均 ≤ 0）。只列出、不判定",
    "concentration": "名單的集中度：名單在子集裡三個名次分位的中位數，每檔是（子集中比它小的檔數 + 1）÷ 子集檔數"
    "（最小的是 1／n、最大的是 1）：近 12 個月平均日週轉率（窗口最後 12 個 TO(m) 的算術平均）、"
    "窗口內發行股數最大 ÷ 最小（窗口內有 to(d) 的日子的 `shares_issued`）、上市月數（第一根日 K 的月份到 T 的月份；"
    "第一根日 K 落在研究 DB 起始月（上市 2004-02、上櫃 2007-12）的照算，另列名單裡這種檔的檔數）。只列出、不判定",
    "turnover": "名單在母體「60 日平均成交金額」（`explore_research.turnover_60`）的名次分位中位數，算法同上；"
    "`turnover_60` 缺值的不算。只列出、不判定",
    "industries": "名單的產業分布：每個事件日，名單依官方產業的逐月成員表（T 日取 `snapshot_date` ≤ T 的最新一份，"
    "`mainstream_research.group_members`）分的檔數，列檔數最多的 3 個產業（同數依產業代碼）與「未知」（成員表沒有這一檔）的檔數；"
    "一檔有幾個產業碼時每個碼各算一次，產業檔數加總可以大於名單檔數；成員表涵蓋 2013-01～2024-09，之後的事件日用最後一份；"
    "2012-12-03 早於第一份快照，名單都記「未知」。只列出、不改排序",
    "overlaps": "和 Z1（`round8_research`）、Y2（`round7_research`）、W1、W2（`round6_research`）、J4（`round12_research`）、"
    'AN1（`round30_research`）各第 1 版前 20 名、X5（`explore_research` 第 2 版的 `HYPOTHESES["X5"]`）的 50 檔的重疊比例，'
    "各輪用各自工具現行版本在同一個 T 算；AF1（`round23_research` 第 1 版，`round24_research.af_names`）用 T 當天或之前最近一個"
    "季事件日（`round14_research.quarter_events`）的前 20 名，2013-05-15 以前沒有名單：|BW1 的名單 ∩ 對方的名單| ÷ BW1 當天的名單檔數；"
    "BW1 或對方當天沒有名單的事件日不計入平均，天數另列。只列出、不判定",
    "spearman": "子集 ∩ 對方變數有值的公司裡，`vt_60` 和 `turnover_cv_240`（Y2）、`amihud_60`（W1）、`reversal_720_240`（W2）"
    "的 Spearman 排序相關（兩邊同值取平均名次）；不到 2 檔或一邊全部同值時不算。只列出、不判定",
    "unrestricted": "不限母體的 `vt_60` 有值（照登記段「依事件日的檔數」的「60 個月版有值」另列）："
    "數讀進來的全部 `stock`／`ipo` 標的，不只母體",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個事件日數一次）與其中 `vt_60` 缺值的檔次"
    "（依原因），另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "subset": "對子母體的超額：子母體是 T 日在母體內、`vt_60` 有值的全部股票，同一帳戶規則（X7 的事件日帳戶）等權買進、"
    "持有到下一個事件日。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "private": "`picks.csv`、`trades.csv` 有公司代號，只留在本機的輸出目錄（研究 volume 或 `stock-lab-data/evidence/<單號>/`），"
    "不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、"
    "`coverage.md`、`coverage.json`、`ledger-entries.json` 這類只含日期、假設代號與計數的檔，不寫股票代號與公司名稱",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "vt_60", "mean_to",
               "recent_to", "shares_ratio", "age_months", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "events", "coverage", "delisted", "overlap", "spearman",
                 "concentration", "turnover", "invested", "questions", "seconds")  # fmt: skip
REASON_NAMES = {
    "no_bars": "窗口有月份沒有日線",
    "short": "窗口有月份不足 10 天",
    "nonpositive": "平均 ≤ 0",
}
CONCENTRATION_KEYS = ("recent", "shares", "age")
CONCENTRATION_NAMES = {
    "recent": "近 12 個月平均日週轉率",
    "shares": "窗口內發行股數最大 ÷ 最小",
    "age": "上市月數",
}
CHECK_NAMES = {
    "null_volume": "`volume` 是 NULL 的列",
    "zero_volume": "`volume` 是 0 的列",
    "suspended": "`is_suspended` 的列",
    "both_tpex_sources": "上櫃兩個來源同一天都有列",
    "no_shares": "非停牌日線沒有本交易所發行股數列的日數（只列出）",
}


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hashed(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _overlap_definitions() -> dict[str, Any]:
    return {
        "lists": list(OVERLAPS),
        Z1: [r8.HYPOTHESES[Z1], r8.VERSION, r8.definitions_sha256()],
        Y2: [r7.HYPOTHESES[Y2], r7.VERSION, r7.definitions_sha256()],
        W1: [r6.HYPOTHESES[W1], r6.VERSION, r6.definitions_sha256()],
        W2: [r6.HYPOTHESES[W2], r6.VERSION, r6.definitions_sha256()],
        J4: [r12.HYPOTHESES[J4], r12.VERSION, r12.definitions_sha256()],
        AN1: [r30.HYPOTHESES[AN1], r30.VERSION, r30.definitions_sha256(),
              r30.DT_TABLE, r30.DT_SOURCES],
        X5: [ex.HYPOTHESES[X5], r26.VERSION, r26.definitions_sha256()],
        AF1: [r23.HYPOTHESES[AF1], r23.VERSION, r23.definitions_sha256(),
              r24.VERSION, r24.definitions_sha256(), AF1_SAME_DAY, AF1_RULE],
        "contexts": RANK_CONTEXTS,
        "tools": {name: list(pair) for name, pair in OVERLAP_TOOLS.items()},
        "share": [r10.VERSION, r10.definitions_sha256()],
        "spearman": [SPEARMAN_KEYS, SPEARMAN_RULE],
    }  # fmt: skip


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "event": [WEEKDAYS, EVENT_RULE, [r14.VERSION, r14.definitions_sha256()]],
            "to": {
                "table": [SHARES_TABLE, list(SHARES_COLUMNS), SHARES_SOURCES],
                "bars": [BARS_TABLE, VOLUME],
                "rule": TO_RULE,
                # load_shares: the model_features version, rules and code
                "load_shares": [
                    mf.VERSION,
                    _hashed(mf.definitions()),
                    mf._source_sha256(mf.load_shares),
                ],
                "no_filter": NO_FILTER_RULE,
            },
            "vt_60": {
                "months": MONTHS,
                "min_days": MIN_DAYS,
                "month": MONTH_RULE,
                "window": WINDOW_RULE,
                "formula": [K_MID, SXX, FORMULA],
                "mean_min": MEAN_MIN,
                "missing": [list(MISSING_ORDER), MISSING_RULE],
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
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, VALIDATION_FIRST_EVENT, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "statuses": list(DELISTED_STATUSES),
                "top_industries": TOP_INDUSTRIES,
                "concentration": [
                    RECENT_MONTHS,
                    DB_START,
                    CONCENTRATION_RULE,
                    list(CONCENTRATION_KEYS),
                    [r29.VERSION, r29.definitions_sha256()],
                ],
                "overlaps": _overlap_definitions(),
                # delisted_by_year, _gone
                "af2": [r23.VERSION, r23.definitions_sha256()],
                # industries_of, _fillable
                "bm1": [r50.VERSION, r50.definitions_sha256()],
                "mainstream": [
                    ms.VERSION,
                    ms.definitions_sha256(),
                    ms.MEMBERS_SHA256,
                    ms.REMAP_2023,
                    ms.REMAP_BEFORE,
                ],
                "statuses_reader": [r15.VERSION, r15.definitions_sha256()],
                "registered": [
                    REGISTERED_DAYS,
                    {k: list(v) for k, v in REGISTERED_EVENTS.items()},
                    {k: list(v) for k, v in REGISTERED_RANGE.items()},
                    {str(k): list(v) for k, v in REGISTERED_COUNTS.items()},
                    REGISTERED_SHARE,
                    FEW_NAMES,
                ],
                "days": DAYS_RULE,
                "checks": CHECK_RULE,
                "private": [OVERLAP_NOTE["private"], list(PICK_FIELDS)],
                "names": [REASON_NAMES, CONCENTRATION_NAMES, CHECK_NAMES],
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
    shares table, its columns and sources, load_shares, the volume, to(d),
    the month, 10 days, 60 months, the window, k and the formula, the mean's
    floor, the missing reasons in their order, the order, N, 1/20, the sale,
    the benchmark, the sub-population, the account and the tools imported
    with their hashes, the start and the bar exclusions, the listed parts,
    the overlap's lists and the registration's numbers, the member table,
    the segments, the costs, the limits, the thresholds and the adjustment).
    A changed tool needs a new exploration report before a validation."""

    return _hashed(definitions())


# --- reading ----------------------------------------------------------------------


has_table = r23.has_table
columns_of = r50.columns_of


def month_key(day: date) -> int:
    return day.year * 12 + day.month - 1


@dataclass
class Months:
    """One instrument's months with a to(d), from ``first`` (a month key) on:
    the days with a to(d), their sum and the smallest and the largest shares
    of those days."""

    first: int
    days: array = field(default_factory=lambda: array("i"))
    total: array = field(default_factory=lambda: array("d"))
    low: array = field(default_factory=lambda: array("d"))
    high: array = field(default_factory=lambda: array("d"))

    def at(self, key: int) -> int:
        """The index of month ``key``, or -1 outside."""

        i = key - self.first
        return i if 0 <= i < len(self.days) else -1


def load_null_volumes(db: Path, panel: lib.Panel, end: date) -> dict[int, set[date]]:
    """The stock/ipo bars to ``end`` whose ``volume`` is NULL, by instrument
    (``evidence_lib.Series.volume`` reads them as 0); only these two columns
    are read."""

    out: dict[int, set[date]] = defaultdict(set)
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select b.instrument_id, b.trading_date from {BARS_TABLE} b "
            "join instruments i on i.id = b.instrument_id "
            f"where i.instrument_type in ('stock', 'ipo') and b.{VOLUME} is null "
            "and b.trading_date <= ?",
            (end.isoformat(),),
        )
        for instrument_id, day in rows:
            if instrument_id in panel.series:
                out[instrument_id].add(date.fromisoformat(day))
    finally:
        con.close()
    return dict(out)


def build_months(
    panel: lib.Panel,
    shares: dict[int, array],
    null_volumes: dict[int, set[date]],
) -> tuple[dict[int, Months], Counter]:
    """第 2、3 點 (TO_RULE, MONTH_RULE): each instrument's months with a
    to(d); and the non-suspended bars without a to(d) by why (listed)."""

    out: dict[int, Months] = {}
    skipped: Counter = Counter()
    for instrument_id, item in panel.series.items():
        mine = shares.get(instrument_id)
        nulls = null_volumes.get(instrument_id, ())
        months: Months | None = None
        for k, day in enumerate(item.dates):
            if item.is_suspended(k):
                continue
            if day in nulls:
                skipped["null_volume"] += 1
                continue
            count = lib.NAN if mine is None else mine[k]
            if not count == count:  # no shares row (or <= 0)
                skipped["no_shares"] += 1
                continue
            key = month_key(day)
            if months is None:
                months = out[instrument_id] = Months(key)
            while months.first + len(months.days) <= key:
                months.days.append(0)
                months.total.append(0.0)
                months.low.append(math.inf)
                months.high.append(0.0)
            i = key - months.first
            months.days[i] += 1
            months.total[i] += item.volume[k] / count
            months.low[i] = min(months.low[i], count)
            months.high[i] = max(months.high[i], count)
    return out, skipped


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the
    turnovers), the months of to(d), AN1's day trades, AF1's valuations, the
    member snapshots, the statuses and the contexts the overlap's tools rank
    with (the same base).  One panel."""

    base: ex.Context
    months: dict[int, Months] = field(default_factory=dict)
    trades: dict[int, Any] = field(default_factory=dict)
    valuations: dict[int, dict[date, float | None]] = field(default_factory=dict)
    groups: ms.Context | None = None
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    z1: Any = None
    y2: Any = None
    w: Any = None
    j4: Any = None
    an1: Any = None
    af1_lists: dict[int, set[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.z1 is None:
            self.z1 = r8.Context(self.base)
        if self.y2 is None:
            self.y2 = r7.Context(self.base)
        if self.w is None:
            self.w = r6.Context(self.base)
        if self.j4 is None:
            self.j4 = r12.Context(self.base)
        if self.an1 is None:
            self.an1 = r30.Context(self.base, self.trades)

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
    stops, ``reduction_adjusted``), the shares, the NULL volumes, the months
    of to(d), AN1's day trades, AF1's valuations, the member snapshots and
    the statuses to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel = base.market.panel
    seconds = {"panel": time.monotonic() - started}
    t0 = time.monotonic()
    shares = mf.load_shares(db, panel, end)
    seconds["shares"] = time.monotonic() - t0
    t0 = time.monotonic()
    nulls = load_null_volumes(db, panel, end)
    seconds["null_volumes"] = time.monotonic() - t0
    t0 = time.monotonic()
    months, skipped = build_months(panel, shares, nulls)
    del shares, nulls
    seconds["months"] = time.monotonic() - t0
    t0 = time.monotonic()
    trades, _unused = r30.load_day_trades(db, panel, end)
    seconds["day_trades"] = time.monotonic() - t0
    t0 = time.monotonic()
    days = [panel.sessions[at] for at, _q in r14.quarter_events(panel.sessions)]
    valuations = r23.load_valuations(db, panel, [day for day in days if day <= end])
    seconds["valuations"] = time.monotonic() - t0
    t0 = time.monotonic()
    groups = ms.build_context(base.market, ms.read_members(members, end))
    seconds["members"] = time.monotonic() - t0
    statuses = r15.load_statuses(db)
    return Context(
        base,
        months,
        trades,
        valuations,
        groups,
        statuses,
        tables={
            name: has_table(db, name)
            for name in (SHARES_TABLE, r30.DT_TABLE, "valuation_daily")
        },
        skipped=dict(skipped),
        load_seconds=seconds,
    )


# --- BW1: the event days, TO(m), vt_60 --------------------------------------------


def monthly_events(sessions: list[date]) -> list[int]:
    """第 1 點 (EVENT_RULE): the index of the first Monday-to-Friday session
    of every month, in date order."""

    out: list[int] = []
    seen: set[int] = set()
    for at, day in enumerate(sessions):
        key = month_key(day)
        if key in seen or day.weekday() >= WEEKDAYS:
            continue
        seen.add(key)
        out.append(at)
    return out


@dataclass(frozen=True)
class Trend:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    mean: float | None = None
    recent: float | None = None  # the mean of the last RECENT_MONTHS TO
    shares_ratio: float | None = None


def vt_60(ctx: Any, instrument_id: int, day: date) -> Trend:
    """第 3～6 點 on T (``day``): the 60 months before T's, the reasons in
    ``MISSING_ORDER``, only the first counted."""

    months = ctx.months.get(instrument_id)
    now = month_key(day)
    keys = range(now - MONTHS, now)
    places = [-1 if months is None else months.at(key) for key in keys]
    if any(i < 0 or months.days[i] == 0 for i in places):
        return Trend(None, "no_bars")
    if any(months.days[i] < MIN_DAYS for i in places):
        return Trend(None, "short")
    values = [months.total[i] / months.days[i] for i in places]
    mean = math.fsum(values) / MONTHS
    if not mean > MEAN_MIN:
        return Trend(None, "nonpositive", mean)
    slope = math.fsum((k - K_MID) * (v - mean) for k, v in enumerate(values, 1)) / SXX
    recent = math.fsum(values[-RECENT_MONTHS:]) / RECENT_MONTHS
    ratio = max(months.high[i] for i in places) / min(months.low[i] for i in places)
    return Trend(slope / mean, None, mean, recent, ratio)


def first_month(ctx: Any, instrument_id: int) -> int | None:
    item = ctx.panel.series.get(instrument_id)
    return month_key(item.dates[0]) if item is not None and item.dates else None


def at_start(ctx: Any, instrument_id: int) -> bool:
    """The first bar in DB_START's month of the instrument's market."""

    exchange = ctx.panel.symbols.get(instrument_id, ("", "", ""))[0]
    start = DB_START.get(exchange)
    first = first_month(ctx, instrument_id)
    return start is not None and first == start[0] * 12 + start[1] - 1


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
_timed = r23._timed
_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_group_labels = r15._group_labels
industries_of = r50.industries_of
_fillable = r50._fillable
_window_facts = r5._window_facts


def _started(ctx: Any, spec: dict[str, Any], day: date) -> bool:
    start = ex.start_index(ctx.panel.sessions, spec["start"])
    return start is not None and day >= ctx.panel.sessions[start]


def ranked_names(ctx: Any, name: str, day: date, members) -> tuple[set[int], dict]:
    """Z1's, Y2's, W1's, W2's or J4's list on ``day`` (their tools' 第 1 版
    ``HYPOTHESES`` ranked by their own ``rank``, the first ``top``, as
    ``round30_research.y2_names``; none before the list's start) and every
    member's value of its key (the Spearman's)."""

    module, rank = {
        Z1: (r8, r8.rank),
        Y2: (r7, r7.rank),
        W1: (r6, r6.rank),
        W2: (r6, r6.rank),
        J4: (r12, r12.rank_j4),
    }[name]
    attr = RANK_CONTEXTS[name]

    def run():
        spec = module.HYPOTHESES[name]
        feature = spec["keys"][0][0]
        rows = rank(getattr(ctx, attr), spec, day, members).rows
        values = {iid: v[feature] for iid, v, _t in rows if v[feature] is not None}
        if not _started(ctx, spec, day):
            return set(), values
        return {row[0] for row in rows[: spec["top"]]}, values

    return _timed(ctx, f"{name.lower()}_order", run)


def an1_names(ctx: Any, day: date, members) -> set[int]:
    """AN1's list on ``day`` (``round30_research`` 第 1 版的
    ``HYPOTHESES["AN1"]``: ``dt_ratio_60`` small first among the valued, 20,
    as ``round30_research.plan``); none before its start."""

    def run() -> set[int]:
        spec = r30.HYPOTHESES[AN1]
        if not _started(ctx, spec, day):
            return set()
        keys = tuple(spec["keys"])
        feature = keys[0][0]
        rows = []
        for item, k in members:
            got = r30.dt_ratio_60(ctx.an1, item, k)
            if got.value is not None:
                tie = pr.tie_break(day, item.instrument_id)
                rows.append((r5.order_key({feature: got.value}, keys, tie),
                             item.instrument_id))  # fmt: skip
        rows.sort()
        return {iid for _key, iid in rows[: spec["top"]]}

    return _timed(ctx, "an1_order", run)


def x5_names(ctx: Any, day: date, members) -> set[int]:
    """X5's list (``round26_research.x5_names``: ``explore_research`` 第 2
    版的 ``HYPOTHESES["X5"]``, 50)."""

    return r26.x5_names(ctx, day, members)


def af1_event(ctx: Any, at: int) -> tuple[int, date] | None:
    """AF1_RULE: the latest quarter event day on or before T's index ``at``."""

    every = r14.quarter_events(ctx.panel.sessions)
    ats = [e for e, _q in every]
    found = (bisect_right if AF1_SAME_DAY else bisect_left)(ats, at) - 1
    return None if found < 0 else every[found]


def af1_names(ctx: Any, at: int) -> tuple[date | None, set[int]]:
    """AF1's list of ``af1_event`` (``round24_research.af_names`` on E's
    population), kept per E."""

    found = af1_event(ctx, at)
    if found is None:
        return None, set()
    e, quarter = found
    day = ctx.panel.sessions[e]
    if e not in ctx.af1_lists:
        members = lib.universe(ctx.panel, day, MIN_LOTS)
        ctx.af1_lists[e] = r24.af_names(ctx, AF1, day, members, quarter)
    return day, ctx.af1_lists[e]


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
    spearman: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    concentration: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    turnover: dict[str, list[float]] = field(default_factory=dict)
    signal_days: int = 0
    event_days: int = 0


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def plan_bw1(ctx: Any, first: int, last: int, keep_rows=True) -> Plan:
    """BW1 第 1～8 點 on the monthly event days of the segment: ``vt_60`` in
    T's population small first among the valued, 20, held to the next event
    day (X7); the population and the sub-population on the same days;
    第 17 點's listed parts."""

    spec = HYPOTHESES["BW1"]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(
        overlap={name: {} for name in OVERLAPS},
        spearman={name: {} for name in SPEARMAN_KEYS},
        concentration={key: {} for key in CONCENTRATION_KEYS},
    )
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    every = monthly_events(sessions)
    following = dict(zip(every, every[1:]))
    start = ex.start_index(sessions, spec["start"])
    for at in every:
        if start is None or at < start or not first - 1 <= at <= last - 1:
            continue
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, _k in members:
            iid = item.instrument_id
            got = vt_60(ctx, iid, day)
            reasons[got.reason] += 1
            rows.append((item, got, pr.tie_break(day, iid)))
        ctx.seconds[feature] += time.perf_counter() - t0
        valued = [row for row in rows if row[1].value is not None]
        valued.sort(key=lambda row: r5.order_key({feature: row[1].value}, keys, row[2]))
        chosen = valued[:top]
        names = [item.instrument_id for item, _g, _t in chosen]
        missing = {item.instrument_id: got.reason for item, got, _t in rows
                   if got.value is None}  # fmt: skip
        gone = Counter()
        for item, _k in members:
            if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
                gone["delisted"] += 1
                reason = missing.get(item.instrument_id)
                if reason is not None:
                    gone["delisted_missing"] += 1
                    gone[f"delisted_{reason}"] += 1
        out.event_days += 1
        out.signal_days += bool(valued)
        now = month_key(day)
        ages = {}
        for item, _g, _t in valued:
            first_bar = first_month(ctx, item.instrument_id)
            if first_bar is not None:
                ages[item.instrument_id] = now - first_bar

        def listed():
            mine = {}
            for key, values in (
                ("recent", {i.instrument_id: g.recent for i, g, _t in valued}),
                ("shares", {i.instrument_id: g.shares_ratio for i, g, _t in valued}),
                ("age", ages),
            ):
                shares = rank_shares(values)
                mine[key] = [shares[i] for i in names if i in shares]
            found = {}
            for item, k in members:
                value = ex.turnover_60(ctx.base, item, k)
                if value is not None:
                    found[item.instrument_id] = value
            shares = rank_shares(found)
            return mine, [shares[i] for i in names if i in shares]

        mine, mine_turnover = _timed(ctx, "listed", listed)
        year_key = str(day.year)
        for key in CONCENTRATION_KEYS:
            out.concentration[key].setdefault(year_key, []).extend(mine[key])
        out.turnover.setdefault(year_key, []).extend(mine_turnover)
        others: dict[str, set[int]] = {}
        variables: dict[str, dict[int, float]] = {}
        for name in (Z1, Y2, W1, W2, J4):
            others[name], variables[name] = ranked_names(ctx, name, day, members)
        others[AN1] = an1_names(ctx, day, members)
        others[X5] = x5_names(ctx, day, members)
        af1_day, others[AF1] = _timed(ctx, "af1_order", lambda: af1_names(ctx, at))
        shares_ = {name: overlap_share(names, others[name]) for name in OVERLAPS}
        for name, share in shares_.items():
            if share is None:
                out.apart[name] += 1
            else:
                out.overlap[name].setdefault(year_key, []).append(share)
        rhos, counts = {}, {}
        for name in SPEARMAN_KEYS:
            pairs = [
                (got.value, variables[name][item.instrument_id])
                for item, got, _t in valued
                if item.instrument_id in variables[name]
            ]
            rho = _timed(
                ctx,
                "spearman",
                lambda: spearman([a for a, _b in pairs], [b for _a, b in pairs]),
            )
            rhos[name], counts[name] = rho, len(pairs)
            if rho is not None:
                out.spearman[name].setdefault(year_key, []).append(rho)
        event = {
            "signal_date": day.isoformat(),
            "members": len(members),
            **{key: reasons[key] for key in MISSING_ORDER},
            "valued": len(valued),
            "names": len(names),
            **{f"{key}_median": _median(mine[key]) for key in CONCENTRATION_KEYS},
            "at_start": sum(1 for i in names if at_start(ctx, i)),
            "turnover_median": _median(mine_turnover),
            "fillable": _fillable(ctx, names, at + 1),
            "delisted": gone["delisted"],
            "delisted_missing": gone["delisted_missing"],
            "delisted_reasons": {k: gone[f"delisted_{k}"] for k in MISSING_ORDER},
            "industries": industries_of(ctx, day, names),
            "overlap": shares_,
            "af1_day": None if af1_day is None else af1_day.isoformat(),
            "spearman": rhos,
            "spearman_n": counts,
            "unrestricted": _timed(ctx, "unrestricted", lambda: unrestricted(ctx, day)),
        }
        year = _year(out.coverage, day, len(members))
        for key in ("valued", "delisted", "delisted_missing"):
            _add(year, key, event[key])
        for key in MISSING_ORDER:
            _add(year, f"delisted_{key}", gone[f"delisted_{key}"])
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
                "vt_60": got.value,
                "mean_to": got.mean,
                "recent_to": got.recent,
                "shares_ratio": got.shares_ratio,
                "age_months": ages.get(item.instrument_id),
            }
            out.rows.append(_pick_row(ctx, day, place, item.instrument_id, values, tie))
    return out


def unrestricted(ctx: Any, day: date) -> int:
    """LISTED_RULES["unrestricted"]: every instrument of the panel."""

    return sum(1 for iid in ctx.panel.series if vt_60(ctx, iid, day).value is not None)


def delisted_rows(coverage: dict[str, Any]) -> dict[str, Any]:
    """``round23_research.delisted_by_year`` and the missing by reason."""

    out = delisted_by_year(coverage)
    for year, row in out.items():
        row["reasons"] = {
            k: coverage[year].get(f"delisted_{k}", 0) for k in MISSING_ORDER
        }
    return out


def invested_estimate(events: list[dict[str, Any]]) -> float | None:
    """``LISTED_RULES["invested"]`` (--coverage-only): bought at T+1 ÷ 20,
    the mean over the event days with a list."""

    top = HYPOTHESES["BW1"]["top"]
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
    """第 16 點's 交易日: the exploration from the first T, the validation
    from its first day, each to its last day."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= end for d in sessions)


def segment_events(sessions: list[date], segment: str) -> list[date]:
    """The event days (``monthly_events``) from FIRST_SIGNAL in the segment."""

    first_day, end = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return [
        sessions[at] for at in monthly_events(sessions) if start <= sessions[at] <= end
    ]


def bar_checks(db: Path, end: date) -> dict[str, int]:
    """CHECK_RULE's SQL part (counts only)."""

    con = lib.connect_read_only(db)
    try:
        null, zero, suspended = con.execute(
            f"select coalesce(sum(b.{VOLUME} is null), 0), "
            f"coalesce(sum(b.{VOLUME} = 0), 0), coalesce(sum(b.is_suspended = 1), 0) "
            f"from {BARS_TABLE} b join instruments i on i.id = b.instrument_id "
            "where i.instrument_type in ('stock', 'ipo') and b.trading_date <= ?",
            (end.isoformat(),),
        ).fetchone()
        sources = SHARES_SOURCES["TPEx"]
        both = con.execute(
            "select count(*) from (select instrument_id, trading_date "
            f"from {SHARES_TABLE} where trading_date <= ? and source in (?, ?) "
            "group by instrument_id, trading_date having count(distinct source) > 1)",
            (end.isoformat(), *sources),
        ).fetchone()[0]
    finally:
        con.close()
    return {
        "null_volume": null,
        "zero_volume": zero,
        "suspended": suspended,
        "both_tpex_sources": both,
    }


def off_share(n: int, registered: int) -> bool:
    """Off the registered count by more than REGISTERED_SHARE of it."""

    return abs(n - registered) > registered * REGISTERED_SHARE


def overlap_versions() -> dict[str, list]:
    """統籌已定: each overlap's (module, version) now against OVERLAP_TOOLS."""

    out = {}
    for name, (module, version) in OVERLAP_TOOLS.items():
        found = sys.modules.get(module) or lib._load(module)
        out[name] = [module, found.VERSION, version, found.VERSION != version]
    return out


def questions(
    result: dict[str, Any],
    segment: str,
    taiex: list[date],
    checks: dict[str, int],
    panel_sessions: list[date],
) -> dict[str, Any]:
    """範圍第 5 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    mine_days = segment_days(taiex, segment)
    days = [mine_days, REGISTERED_DAYS[segment], mine_days != REGISTERED_DAYS[segment],
            segment_days(panel_sessions, segment)]  # fmt: skip
    found = [date.fromisoformat(e["signal_date"]) for e in result.get("events") or []]
    count, first, last = REGISTERED_EVENTS[segment]
    mine = [len(found), found[0] if found else None, found[-1] if found else None]
    events = [
        [mine[0], None if mine[1] is None else mine[1].isoformat(),
         None if mine[2] is None else mine[2].isoformat()],
        [count, first.isoformat(), last.isoformat()],
        mine != [count, first, last],
    ]  # fmt: skip
    by_taiex = segment_events(taiex, segment)
    taiex_differs = [d.isoformat() for d in sorted(set(by_taiex) ^ set(found))]
    low, high = REGISTERED_RANGE[segment]
    rows, ranges, few, outside = [], [], [], []
    for e in result.get("events") or []:
        day = date.fromisoformat(e["signal_date"])
        if e["valued"] < FEW_NAMES:
            few.append([e["signal_date"], e["valued"]])
        if not low <= e["valued"] <= high:
            outside.append([e["signal_date"], e["valued"]])
        registered = REGISTERED_COUNTS.get(day)
        if registered is None:
            continue
        rows.append(
            {
                "signal_date": e["signal_date"],
                "valued": e["valued"],
                "members": e["members"],
                "unrestricted": e["unrestricted"],
                "registered": list(registered),
            }
        )
        if off_share(e["valued"], registered[2]):
            ranges.append([e["signal_date"], e["valued"], registered[2]])
    # 決定 7686188236 第 4 點: each registered row's date in the segment is an
    # event day the tool found
    first_day, last_day = SEGMENTS[segment]
    first_day = first_day or FIRST_SIGNAL
    not_events = [
        d.isoformat()
        for d in sorted(REGISTERED_COUNTS)
        if first_day <= d <= last_day and d not in set(found)
    ]
    data = {k: v for k, v in checks.items() if k != "no_shares" and v}
    versions = {k: v for k, v in overlap_versions().items() if v[3]}
    out = {
        "days": days,
        "events": events,
        "taiex_events": len(by_taiex),
        "taiex_differs": taiex_differs,
        "rows": rows,
        "not_events": not_events,
        "ranges": ranges,
        "few": few,
        "outside": outside,
        "range": [low, high],
        "data": data,
        "versions": versions,
    }
    out["ask"] = bool(
        days[2] or events[2] or taiex_differs or not_events or ranges or few or outside
        or data or versions
    )  # fmt: skip
    return out


# --- one hypothesis on one segment ------------------------------------------------


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None: the
    session after the first event day in the segment (SEGMENT_RULE)."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    start = ex.start_index(sessions, spec["start"])
    if start is None:
        return None
    if first_day is None:
        base = start
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    found = [at for at in monthly_events(sessions) if at >= base and at >= start]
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
    (``explore_research.simulate_events``), BW1 ``top`` 20, the population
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
        "delisted": delisted_rows(planned.coverage),
        "overlap": {
            name: {
                **overlap_summary(planned.overlap[name]),
                "apart": planned.apart[name],
            }
            for name in OVERLAPS
        },
        "spearman": {name: _summary(planned.spearman[name]) for name in SPEARMAN_KEYS},
        "concentration": {
            key: turnover_summary(planned.concentration[key])
            for key in CONCENTRATION_KEYS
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
    """BW1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bw1(ctx, first, last, keep_rows=not coverage_only)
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
    """第 17 點 each event day (no return)."""

    head = ["事件日", "母體", *(REASON_NAMES[k] for k in MISSING_ORDER), "子集", "名單",
            *(f"{CONCENTRATION_NAMES[k]}名次分位中位數" for k in CONCENTRATION_KEYS),
            "起始月的檔", "成交金額名次分位中位數", "T+1 買得到", "產業（前 3）", "未知",
            "AF1 的事件日", *(f"和 {n} 的重疊" for n in OVERLAPS),
            *(f"和 {n} 的 Spearman（檔數）" for n in SPEARMAN_KEYS)]  # fmt: skip
    text = {"事件日", "產業（前 3）", "AF1 的事件日"}
    rule = ["---" if name in text else "---:" for name in head]
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(rule) + " |"]
    for e in events:
        cells = [
            e["signal_date"],
            f"{e['members']:,}",
            *(f"{e[k]:,}" for k in MISSING_ORDER),
            f"{e['valued']:,}",
            f"{e['names']:,}",
            *(_num(e[f"{k}_median"]) for k in CONCENTRATION_KEYS),
            f"{e['at_start']:,}",
            _num(e["turnover_median"]),
            f"{e['fillable']:,}",
            _industry_cell(e["industries"], labels),
            f"{e['industries']['unknown']:,}",
            e["af1_day"] or "—",
            *(_pct(e["overlap"][n], 1) for n in OVERLAPS),
            *(
                f"{_num(e['spearman'][n])}（{e['spearman_n'][n]:,}）"
                for n in SPEARMAN_KEYS
            ),
        ]
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def delisted_lines(rows: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 事件日 | 母體檔次 | `vt_60` 缺值的檔次 | 母體裡的下市、轉板股檔次 | 其中缺值的檔次 | "
        + " | ".join(f"其中{REASON_NAMES[k]}" for k in MISSING_ORDER)
        + " | 下市、轉板股的缺值比例 | 其他檔次的缺值比例 |",
        "| --- | " + " | ".join("---:" for _ in range(7 + len(MISSING_ORDER))) + " |",
    ]
    for year, row in rows.items():
        reasons = row.get("reasons") or {}
        lines.append(
            f"| {year} | {row['events']:,} | {row['members']:,} | {row['missing']:,} "
            f"| {row['delisted']:,} | {row['delisted_missing']:,} | "
            + " | ".join(f"{reasons.get(k, 0):,}" for k in MISSING_ORDER)
            + f" | {_pct(row['delisted_share'], 1)} | {_pct(row['others_share'], 1)} |"
        )
    return lines


def overlap_lines(result: dict[str, Any]) -> list[str]:
    overlap = result.get("overlap") or {}
    rho = result.get("spearman") or {}
    lines = [
        "## 重疊與排序相關（第 17 點，只列出、不判定）",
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
    lines += ["", "| 對方的變數 | 事件日 | 平均 Spearman |", "| --- | ---: | ---: |"]
    for name, key in SPEARMAN_KEYS.items():
        part = rho.get(name) or {}
        lines.append(
            f"| {name} `{key}` | {part.get('days', 0):,} | {_num(part.get('mean'))} |"
        )
    lines.append("")
    return lines


def concentration_line(result: dict[str, Any]) -> str:
    parts = result.get("concentration") or {}
    turnover = result.get("turnover") or {}
    return (
        "全段名單的名次分位中位數："
        + "、".join(
            f"{CONCENTRATION_NAMES[k]} {_num((parts.get(k) or {}).get('median'))}"
            f"（{(parts.get(k) or {}).get('names', 0):,} 檔次）"
            for k in CONCENTRATION_KEYS
        )
        + f"；成交金額 {_num(turnover.get('median'))}（{turnover.get('names', 0):,} 檔次）。"
    )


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
        OVERLAP_NOTE["BW1_survivor"],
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
    """第 17 點 (only listed): the events, the overlaps, the years."""

    lines = [
        "## 每個事件日（第 17 點，只列出、不判定）",
        "",
        "；".join(OVERLAP_NOTE[k] for k in ("events", "concentration", "turnover",
                                            "industries", "unrestricted"))
        + "。",
        "",
        concentration_line(result),
        "",
        *event_lines(result.get("events") or [], labels),
        "",
        *unrestricted_lines(result.get("events") or []),
        "",
        *overlap_lines(result),
    ]  # fmt: skip
    if result.get("delisted"):
        lines += [
            "## 依年的下市、轉板股（第 17 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            *delisted_lines(result["delisted"]),
            "",
        ]
    return lines


def unrestricted_lines(events: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 事件日 | 不限母體的 `vt_60` 有值 | 其中在母體（子集） | 母體 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for e in events:
        lines.append(
            f"| {e['signal_date']} | {e['unrestricted']:,} | {e['valued']:,} "
            f"| {e['members']:,} |"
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
    row["spearman"] = {
        name: {k: (rho.get(name) or {}).get(k) for k in ("days", "mean")}
        for name in SPEARMAN_KEYS
    }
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
        OVERLAP_NOTE["BW1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第五十七輪：BW1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：BW1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是每月第一個"
        "週一～週五的交易日（`Panel.sessions`）；日數是有淨值的交易日",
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
        for other, rho in (row.get("spearman") or {}).items():
            if rho.get("days"):
                listed.append(
                    f"- {name} 的 `vt_60` 和 {other} 的 `{SPEARMAN_KEYS[other]}` 的 Spearman："
                    f"平均 {_num(rho['mean'])}（{rho['days']:,} 個事件日）"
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
    "- 只數檔數、日期與計數；`vt_60` 是訊號的輸入，照算；不跑模擬、不算持有期間的報酬，對子母體的超額不列",
    f"- BW1：{DEGENERATE['BW1']}",
    "- " + OVERLAP_NOTE["events"],
    "- " + OVERLAP_NOTE["concentration"],
    "- " + OVERLAP_NOTE["turnover"],
    "- " + OVERLAP_NOTE["industries"],
    "- " + OVERLAP_NOTE["overlaps"],
    "- " + OVERLAP_NOTE["spearman"],
    "- " + OVERLAP_NOTE["unrestricted"],
    "- 依年的下市、轉板股：" + OVERLAP_NOTE["delisted"],
    "- 平均投入比例是不讀價格的估計：每個有名單的事件日，名單裡 T+1 買得到（有日線、沒停牌、不是漲停鎖死）的檔數 ÷ 20 的平均，"
    "不計順延；期末未賣的比例由探索段、驗證段的報告列模擬的實數",
    "- 資料的檢查：`stock`／`ipo` 的日線（`trading_date` ≤ 段末）`volume` 是 NULL、是 0、`is_suspended` 的列數；"
    "`shares_outstanding_daily`（`trading_date` ≤ 段末）上櫃兩個來源同一檔、同一天都有列的筆數；"
    "載入的非停牌日線裡沒有本交易所發行股數列的日數（只列出）",
    "- 和登記段第 16 點的段落表對照：段內交易日數研究 DB 的 TAIEX `trading_date`（同登記段），探索段從第一個訊號日 2012-12-03、"
    "驗證段從 2020-01-02 數到段末；日線的交易日（`Panel.sessions`）並列、不比；本工具有淨值的交易日從第一個事件日的下一個交易日起，"
    "和登記段從第一個訊號日（驗證段從段首）算的日數差是口徑差；事件日以 `Panel.sessions` 數，另以 TAIEX 的 `trading_date` 照同一個取法數、"
    "列出兩邊不同的日子",
    "- 和登記段「依事件日的檔數」對照（每年 1 月、6 月的抽樣）：工具的子集（共同口徑母體 ∩ `vt_60` 有值）對登記段的「∩ 母體（BW1）」，"
    "工具的母體對登記段的「近似母體」，不限母體的 `vt_60` 有值對「60 個月版有值」；口徑差：登記段的母體是近似"
    "（T 日有日線、往前 20 根均量、`stock`／`ipo`），提問的腳本的「60 個月版有值」不要求 T 日有日線，"
    "發行股數取當天各來源的最大值、不分交易所；「30 個月版」與它的三欄是提問時的比較，不對照",
    "- 探索段前先提問的情況（#1592 範圍第 5 項），出現任一種先在工具單提問、不跑探索段：段內交易日數或事件日（數目、第一個與最後一個）"
    "和第 16 點的表不同，或以 `Panel.sessions` 數的事件日和以 TAIEX 數的不同；「依事件日的檔數」落在段內的日期有一個不是本工具的事件日；表上任一列的子集檔數和「∩ 母體（BW1）」差超過 10%，"
    "任一個事件日的子集不足 20 檔，或子集檔數落在第 16 點的範圍（探索段 267～537、驗證段 401～798 檔）之外；"
    "資料的檢查裡 `volume` 是 NULL、是 0、`is_suspended` 的列數，或上櫃兩個來源同一天都有列的筆數，有一項不是 0；"
    "重疊用的模組或版本和 Issue「統籌已定」列的不同",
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
        q = part["hypotheses"]["BW1"].get("questions") or {}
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
            f"| 事件日（數目、第一個、最後一個） | {_cell(events[0][0])}、{_cell(events[0][1])}、"
            f"{_cell(events[0][2])} | {_cell(events[1][0])}、{events[1][1]}、{events[1][2]} "
            f"| {_cell(events[2])} |",
            f"| 以 TAIEX 數的事件日 | {_cell(q['taiex_events'])} | — "
            f"| {_cell(bool(q['taiex_differs']))} |",
            "",
            "| 事件日 | 子集 | 登記段「∩ 母體（BW1）」 | 母體 | 登記段「近似母體」 "
            "| 不限母體的 `vt_60` 有值 | 登記段「60 個月版有值」 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        for row in q["rows"]:
            reg = row["registered"]
            lines.append(
                f"| {row['signal_date']} | {_cell(row['valued'])} | {_cell(reg[2])} "
                f"| {_cell(row['members'])} | {_cell(reg[0])} | {_cell(row['unrestricted'])} "
                f"| {_cell(reg[1])} |"
            )
        low, high = q["range"]
        lines += [
            "",
            "以 `Panel.sessions` 與 TAIEX 數不同的事件日："
            + ("、".join(q["taiex_differs"]) or "沒有")
            + "。",
            "",
            "登記段「依事件日的檔數」裡不是本工具事件日的日期："
            + ("、".join(q["not_events"]) or "沒有")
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
            f"子集落在 {low:,}～{high:,} 檔之外的事件日："
            + ("、".join(f"{d}（{n} 檔）" for d, n in q["outside"]) or "沒有")
            + "。",
            "",
            "資料的檢查不是 0 的項："
            + ("、".join(f"`{k}` {n:,}" for k, n in q["data"].items()) or "沒有")
            + "；重疊用的模組或版本和「統籌已定」不同的："
            + (
                "、".join(
                    f"{k}（`{v[0]}` 第 {v[1]} 版，定的是第 {v[2]} 版）"
                    for k, v in q["versions"].items()
                )
                or "沒有"
            )  # fmt: skip
            + "。",
            "",
        ]
    return lines


def check_lines(part: dict[str, Any]) -> list[str]:
    checks = part["checks"]
    lines = ["| 項目 | 數 |", "| --- | ---: |"]
    for key, label in CHECK_NAMES.items():
        lines.append(f"| {label} | {_cell(checks.get(key))} |")
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    labels = body.get("labels") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BW1 資料覆蓋（探索段與驗證段，不含報酬）",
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
        row = part["hypotheses"]["BW1"]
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
            "- 讀到的表："
            + "、".join(f"`{k}` {_cell(v)}" for k, v in part["tables"].items()),
            "",
            concentration_line(row),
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
        checks = {**bar_checks(db, end), "no_shares": ctx.skipped.get("no_shares", 0)}
        check_seconds = time.monotonic() - t0
        hypotheses = {}
        for name in HYPOTHESES:
            result = run_portfolio(ctx, db, name, segment, coverage_only=True)
            result["questions"] = questions(
                result, segment, taiex_days(ctx), checks, ctx.panel.sessions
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
            "tables": ctx.tables,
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
    """Every run needs ``shares_outstanding_daily`` with the columns read:
    ``model_features.load_shares`` returns nothing without the table (no
    refusal there), every ``vt_60`` would be missing, not a run of the
    registration."""

    where = "(docs/spec/evidence.md 第 2 步的工具「第五十七輪 BW1 的假設」)"
    if not has_table(db, SHARES_TABLE):
        return [f"{db} has no {SHARES_TABLE} table {where}"]
    found = columns_of(db, SHARES_TABLE)
    return [
        f"{db}: the {SHARES_TABLE} table has no {column} column {where}"
        for column in SHARES_COLUMNS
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
        help="exploration (required, not with --coverage-only): BW1; each runs "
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
