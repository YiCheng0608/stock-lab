"""Round 39 of the new-strategy exploration: AZ1 (#1371).

docs/spec/evidence.md 第三十九輪：AZ1 and 第三十九輪實作釋義: the hypothesis
was registered (commit ``ba724838``, #1368, decision 7504862635) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round37_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  AZ1 is a daily list on
K accounts (``portfolio_research.simulate``, N = 10, K = 20, as round 1); the
population, the loading (``round28_al2_research.load``: the panel, IRB110, the
stock dividends, A1's statements and the statuses), ``explore_judge``, the
gate, the ledgers and the ledger's write check are imported.  AL2's list
(第 7 點) is ``round28_al2_research.plan_events`` (第 1 版的
``HYPOTHESES["AL2"]``) on AL2's latest event day on or before T, A1's
``round18_research.a1_names`` on A1's latest event day on or before T
(``round28_al2_research.a1_days``／``a1_list``), ``dir_net_buy`` AL2's own
(``round28_al2_research.dir_net_buy``).  The panel is read with
``portfolio_research.load_market(capital_reduction=True)`` (evidence.md 開頭
「還原」, as ``round37_research`` 第 3 版).  New here are only the reading of
``director_shortfall_monthly`` (IRB100, IRB210 for the listed parts) and the
IRB100 runs of ``ingestion_runs``, the event days, the cure events, the
eligibility and the order (第 3、4 點) and the listed parts (第 7 點).

Each signal date T (after its close, only T's data and before):

- AZ1: the instruments of T's population with a cure event (a symbol with a
  director shortfall in month m − 1's IRB100, on neither board's IRB100 of m)
  whose event day E is in (the 240th market session before T, T], not back
  on the latest IRB100 seen on T, ranked by m − 1's ``director_shortfall ÷
  shares_issued`` high first, ties by sha256(<T>:<instrument_id>); the first
  10, 1/10 of T's account each, held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.446 (88 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, names, dates and fills and the time
of the parts, no return at all.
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
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402
import round18_research as r18  # noqa: E402
import round28_al2_research as r28  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402

VERSION = 1
DESIGN = "1371"
TOOL = "round39_research"
REGISTRATION_COMMIT = "ba724838"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1368#issuecomment-7504862635"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十九輪 門檻: 1 − Φ(z) = 0.025 ÷ 88, z = 3.4464, 3.446 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.446
ROUND = 39
ROUND_SIZE = 1
# the 87 of round 38's paragraph and AZ1
CUMULATIVE = 88
# Every segment reads the copy from its start, as round10_research ..
# round37_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, as round37_research 第 3 版
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of round28_al2_research.load (explore_research.load_context), "
    "read by portfolio_research.load_market with capital_reduction="
    "CAPITAL_REDUCTION; nothing else of the loading changes"
)

# 第 2 點: the table and its fields
SHORTFALL_TABLE = "director_shortfall_monthly"
SHORTFALL_SOURCE = "siis_irb100"
SHORTFALL_FIELDS = ("period_month", "market", "symbol", "instrument_id",
                    "shares_issued", "director_shortfall", "data_as_of")  # fmt: skip
MARKETS = ("sii", "otc")  # both boards' IRB100 of a month
# the ingestion_runs rows of the IRB100 backfill (worker.insider_backfill)
RUN_TYPE = "insider_backfill_period"
RUN_FEED = "irb100"
RUN_KEY = "insider_backfill:{feed}:{market}:{period}"
SUCCESS = "success"
# 第 7 點: AL2's table (its list and dir_net_buy), needed with the IRB100 one
HOLDINGS_TABLE = r28.HOLDINGS_TABLE
# 第 3 點: the event day
EVENT_DAY_RULE = (
    "month m's event day E is the first session with data_as_of < E for the "
    "IRB100 rows of m of every market in MARKETS (the latest data_as_of of "
    "the two); a market of m with no row has no data_as_of: m has no event "
    "day (listed, a question before the exploration)"
)
SUCCESS_RULE = (
    "m has no cure event when the IRB100 run of m or of m - 1 of any market "
    "in MARKETS is not SUCCESS"
)
# 第 3 點: the cure event
CURE_RULE = (
    "a row of m - 1 (any market) with director_shortfall > SHORTFALL_MIN "
    "whose symbol has no IRB100 row of m in any market in MARKETS; by symbol, "
    "not instrument_id (a moved board keeps its symbol); the event is the "
    "m - 1 row's instrument_id, a NULL one is no event; director_shortfall 0 "
    "or NULL is no event; one event an instrument and month, the first row "
    "in MARKETS order"
)
SHORTFALL_MIN = 0
# 第 3 點 and 實作釋義「第 T−240 個交易日」
WINDOW_SESSIONS = 240
WINDOW_RULE = (
    "E in (sessions[T - 240], sessions[T]], counting the market's sessions "
    "(Panel.sessions), not the instrument's bars, so a halt does not change "
    "the window; T fewer than 240 sessions from the first: from sessions[0]"
)
LATEST_RULE = (
    "one event per instrument: the one whose E is the latest in the window "
    "(then the latest m); its fix_size decides, an earlier one's is not used"
)
MEMBER_RULE = (
    "eligible only when the instrument is in T's population "
    "(evidence_lib.universe(panel, T, MIN_LOTS))"
)
# 第 3 點最後一項 and 實作釋義「T 日看得到的最新一期」
RELAPSE_RULE = (
    "not eligible on T when the latest IRB100 seen on T has a row of the "
    "event's symbol with director_shortfall > SHORTFALL_MIN: each market in "
    "MARKETS on its own, the latest m with a row whose data_as_of < T; when "
    "its run is not SUCCESS, the latest earlier such m whose run is SUCCESS"
)
# 第 4 點
FIX_SIZE = "director_shortfall(m - 1) / shares_issued(m - 1)"
ISSUED_MIN = 0  # shares_issued NULL or ≤ 0: not eligible (missing)
ORDER = (
    "fix_size high first, ties by sha256(<T>:<instrument_id>) "
    "(portfolio_research.ranking_key, tie_break); both markets in one list"
)
# 第 5 點: round 1's account
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 10 is 1/10 of T's account's cash; fewer than 10 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20)"
)
# 第 9 點: the 241st session from the event day of month 2008-06
START_MONTH = date(2008, 6, 1)
START_SESSIONS = 241
# 第 7 點: the listed parts
DELISTED_STATUS = "delisted"
TRANSFERRED_STATUS = "transferred"
IRB210_SOURCE = "siis_irb210"
JUNE = 6
PAR_VALUE = 10  # capital = shares_issued × 10
CAPITAL_TIERS = (300_000_000, 1_000_000_000, 2_000_000_000, 4_000_000_000,
                 10_000_000_000, 50_000_000_000, 100_000_000_000)  # fmt: skip
NEAR_SHARE = 0.15  # below a tier by at most 15 %: 0.85 × tier ≤ capital < tier
RELAPSE_MONTHS = 12
LISTED_RULES = {
    "years": (
        "by E's year, the cure events whose E is in (sessions[first - 241], "
        "sessions[last - 1]] (they enter a window of the segment): all, E in "
        "the population on E, instruments.status delisted, transferred (the "
        "event stays the old id's), m June and the "
        "other months, m - 1's symbol in IRB210 of m - 1 (any market), m - 1's "
        "shares_issued × 10 in [0.85 × tier, tier) of a tier, a director "
        "shortfall row of the symbol in m + 1 .. m + 12 (any market, rows read); "
        "beside them the m - 1 rows leaving with instrument_id NULL"
    ),
    "relapsed": (
        "by T's year, the (instrument, T) whose latest event in the window is "
        "not eligible for RELAPSE_RULE"
    ),
    "al2": (
        "|AZ1's list ∩ AL2's list| / AZ1's names, AL2's list being the names "
        "of round28_al2_research.plan_events (HYPOTHESES['AL2'] 第 1 版) on "
        "AL2's latest event day on or before T; a T with no AZ1 list, before "
        "AL2's first event day or whose AL2 list is empty not in the share"
    ),
    "a1": (
        "|AZ1's list ∩ A1's list| / AZ1's names, A1's list being the first 20 "
        "of round17_research's HYPOTHESES['A1'] (round18_research.a1_names) "
        "on A1's latest event day on or before T "
        "(round28_al2_research.a1_list); a T with no AZ1 list, before A1's "
        "start or whose A1 list is empty not in the share"
    ),
    "net_buy": (
        "the cure events of the years' part: round28_al2_research.dir_net_buy "
        "of month m on AL2's event day of m, the share > 0 of those with a "
        "value; no AL2 event day of m and a missing value counted apart"
    ),
    "invested": "the mean invested share and the unsold positions / the bought ones",
    "counts": (
        "by T's year: each signal date's eligible names in T's population, "
        "the 10th／50th／90th percentiles (the smallest count whose share of "
        "the days at or below it is at least 10／50／90 %) and the share of "
        "the days with 10 or fewer"
    ),
    "questions": (
        "--coverage-only: the events whose instrument is transferred, and those "
        "whose symbol has another instrument's event in a T's window, by "
        "whether one of them is transferred (a move) or not (code reuse)"
    ),
}
CODE_REUSE_RULE = r33.CODE_REUSE_RULE
PERCENTILES = (0.1, 0.5, 0.9)
A1 = "A1"
AL2 = "AL2"

# The registration (docs 第三十九輪：AZ1), word for word.  ``start``: the
# START_SESSIONS-th session counting month START_MONTH's event day E as the
# first (``start_rule``).
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AZ1": {
        "engine": PORTFOLIO,
        "direction": "事件：董事持股補足",
        "label": "近 240 個交易日內有補足事件（m−1 月董事持股不足、m 月離開不足名單）、"
        "而且 T 日看得到的最新一期沒有又回到不足名單的股票，"
        "依 m−1 月的 `director_shortfall ÷ shares_issued` 大者先",
        "rule": "daily",
        "conditions": (("director_cure", "within", WINDOW_SESSIONS),),
        "order": "fix_size high first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population",
        "window_sessions": WINDOW_SESSIONS,
        "top": 10,
        "hold": 20,
        "start": ("event_month", START_MONTH, START_SESSIONS),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AZ1": "定義照摘要與索引頁，未讀全文；"
    "① 補足的原因分不開：董監買進、改選換人（m 是 6 月的占 26%）、選任獨立董事讓成數降為 80%、資本額跨級、"
    "增資或減資改變已發行股數，月報都只看得到「離開名單」；研究 DB 沒有改選日期，m 月沒有列，看不到 m 月的資本額"
    "（6 月與其他月、跨級的件數看第 7 點）；"
    "② 補足沒有期限、沒有罰則（`G0400051` 第 5 條第 2 項、第 6 條）：AZ1 不主張被迫的買盤，只主張補足之後的漂移；"
    "③ 只有董事：監察人不足不用（審計委員會取代監察人之後不適用，2023 年起幾乎沒有列）；"
    "④ 事件少、小公司多：每年董事不足的離開 33～57 次；母體門檻（20 日均量 ≥ 1,000 張）會剔掉很多不足名單上的小公司，"
    "而楊啟聖 (2005) 說效果在小公司較大；合格又在母體內的只有 10 檔以下時排序不起作用，天數比例看第 7 點；"
    "⑤ 定義照摘要與索引頁，未讀全文：Core & Larcker (2002) 是美國公司自訂的經理人最低持股計畫，不是法定的董事成數；"
    "楊啟聖 (2005) 量的是改選前、停止過戶日附近的反應，在 AZ1 的可得時點之前，只當台股有補足效果的背景；"
    "和前 87 個假設的關係：事件（離開法定不足名單）、資料（IRB100）、排序量（補足前的不足幅度）都和 AL2（IRB110 的董監淨增持）不同，"
    "機制是持股回到法定水準之後的誘因改善，不是內部人交易的資訊；AM1 是經理人持股水準；A1、AX1 的增資、減資可能造成補足；"
    "和 AL2、A1 的重疊只列出、不判定",
}
# The degenerate cases as the code judges them (第三十九輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AZ1": "`director_shortfall_monthly` 只讀 `source` 是 `siis_irb100` 的列；"
    "月份 m 的事件日 E 是上市（`sii`）、上櫃（`otc`）兩市 m 月列的 `data_as_of` 都早於 E 的第一個交易日，"
    "任一市場 m 月沒有列（讀不出 `data_as_of`）時 m 月沒有事件日；"
    "任一市場 m 或 m−1 月的 `ingestion_runs`（`insider_backfill:irb100:<sii|otc>:<YYYY-MM>`）不是 `success` 時 m 月沒有補足事件；"
    "補足事件是 m−1 月 `director_shortfall` > 0 的列、m 月兩市都沒有同一個代號（`symbol`）的列，"
    "事件屬於 m−1 月那一列的 `instrument_id`，留空的不是事件，`director_shortfall` 是 0 或 NULL 的列不是事件，"
    "同一檔同一個 m 在兩市都有列時只算一次（先上市再上櫃）；"
    "窗口是 (第 T−240 個全市場交易日, T]，數 `Panel.sessions`，停牌不影響窗口長度；"
    "同一檔窗口內有幾次只用 E 最近的一次，那一次 m−1 月的 `shares_issued` 是 NULL 或 ≤ 0 就不合格，不改用較早的一次；"
    "T 日看得到的最新一期（兩市各取 `data_as_of` < T 的最新一期有列的月份，不是 `success` 時往前取最近一期 `success` 的）"
    "有同一個代號 `director_shortfall` > 0 的列時不合格；T 日不在母體內的不合格"
    "（事件之後轉板（`instruments.status` 是 `transferred`）的，事件仍屬轉板前的舊 `instrument_id`，"
    "轉板之後舊 id 沒有日線、不在母體，窗口剩下的日子不合格，轉板後的新 id 不承接）；"
    '`fix_size` 同分以 `sha256("<T>:<instrument_id>")`；合格超過 10 檔取前 10 名，不足 10 檔的部分留現金，'
    "沒有合格的日子那份子帳戶留現金；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AZ1_survivor": "- 存活者偏差（AZ1）：小。名單依當月寫，含之後下市的公司"
    "（IRB100 出現過的標的 `delisted` 143 個、`transferred` 25 個）；依年的下市件數見 `AZ1/summary.md` 的「依年的補足事件」",
    "years": "依事件日 E 的年列補足事件（只數 E 落在該段第一個訊號日的窗口起點到最後一個訊號日之間的）："
    "全部、E 日在母體內的、之後下市（`instruments.status` 是 `delisted`）的、"
    "之後轉板（`transferred`，事件仍屬舊 id）的、m 是 6 月與其他月的、"
    "m−1 月的代號在 IRB210（`siis_irb210`，m−1 月，不分市場）的、"
    "m−1 月資本額（`shares_issued` × 10）在分級門檻（3 億、10 億、20 億、40 億、100 億、500 億、1,000 億）下方 15% 內"
    "（門檻 × 0.85 ≤ 資本額 < 門檻）的、m+1～m+12 月同一個代號又有 `director_shortfall` > 0 的列（不分市場，只數讀到的列）的件數，"
    "另列 m−1 月離開名單但 `instrument_id` 留空（不是事件）的列數。只列出、不判定",
    "relapsed": "窗口內有補足事件、但因 T 日看得到的最新一期又回到不足名單而不合格的（檔, 日）數，依 T 的年列。只列出、不判定",
    "counts": "每天合格、而且在母體內的檔數，依 T 的年列 p10／p50／p90（最小的檔數 x，使檔數 ≤ x 的天數至少占 10％／50％／90％）"
    "與只有 10 檔以下（N＝10，排序不起作用）的天數比例。只列出、不判定",
    "AZ1_AL2": 'AZ1 與 AL2（`round28_al2_research` 第 1 版的 `HYPOTHESES["AL2"]`）同一個 T 的重疊比例：'
    "AL2 取 T（含）以前最近一次 AL2 事件日的名單（`round28_al2_research.plan_events`），"
    "|AZ1 的名單 ∩ AL2 的名單| ÷ AZ1 當天的名單檔數；"
    "AZ1 當天沒有名單、第一個 AL2 事件日以前、AL2 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "AZ1_A1": 'AZ1 與 A1（`round17_research` 第 1 版的 `HYPOTHESES["A1"]`）同一個 T 的重疊比例：'
    "A1 取 T（含）以前最近一次 A1 事件日（`round14_research.quarter_events`，A1 的起日 2014-05-15 起）的前 20 名"
    "（`round18_research.a1_names`），|AZ1 的名單 ∩ A1 的名單| ÷ AZ1 當天的名單檔數；"
    "AZ1 當天沒有名單、2014-05-15 以前沒有 A1 名單、A1 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "net_buy": "補足事件（依年那一段的事件）裡 m 月 `dir_net_buy`（AL2 第 3 點的量，`round28_al2_research.dir_net_buy`，"
    "在 m 月的 AL2 事件日讀）> 0 的比例，分母是有值的件數；m 月沒有 AL2 事件日、`dir_net_buy` 缺值的件數另列。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
}
PICK_FIELDS = (
    "signal_date", "rank", "exchange", "symbol", "month", "event_date",
    "director_shortfall", "shares_issued", "fix_size", "eligible", "tie",
)  # fmt: skip
MONTH_KINDS = {
    "event": "有事件日",
    "not_success": "沒有補足事件（任一市場 m 或 m−1 月不是 `success`）",
    "no_as_of": "沒有事件日（任一市場 m 月沒有列，讀不出 `data_as_of`）",
    "no_session": "沒有事件日（`data_as_of` 之後沒有交易日）",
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
            "director_cure": {
                "table": [SHORTFALL_TABLE, SHORTFALL_SOURCE],
                "fields": list(SHORTFALL_FIELDS),
                "markets": list(MARKETS),
                "runs": [RUN_TYPE, RUN_FEED, RUN_KEY, SUCCESS],
                "event_day": EVENT_DAY_RULE,
                "success": SUCCESS_RULE,
                "cure": [CURE_RULE, SHORTFALL_MIN],
                "window": [WINDOW_SESSIONS, WINDOW_RULE],
                "latest": LATEST_RULE,
                "members": MEMBER_RULE,
                "relapse": RELAPSE_RULE,
                "fix_size": [FIX_SIZE, ISSUED_MIN, ORDER],
            },
            "account": {
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                # the window: explore_research.segment_window
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [START_MONTH, START_SESSIONS, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "statuses": [DELISTED_STATUS, TRANSFERRED_STATUS],
                "irb210": IRB210_SOURCE,
                "june": JUNE,
                "tiers": [PAR_VALUE, list(CAPITAL_TIERS), NEAR_SHARE],
                "relapse_months": RELAPSE_MONTHS,
                "code_reuse": CODE_REUSE_RULE,
                "percentiles": list(PERCENTILES),
                "month_kinds": MONTH_KINDS,
                "holdings_table": HOLDINGS_TABLE,
                # AL2's list, dir_net_buy and A1's list with their tools:
                # round28_al2_research 第 1 版 (plan_events, dir_net_buy,
                # a1_days, a1_list), round17_research 第 1 版's A1 ranked by
                # round18_research.a1_names, round10_research's share
                AL2: [r28.HYPOTHESES[AL2], r28.VERSION, r28.definitions_sha256()],
                A1: [r17.HYPOTHESES[A1], r17.VERSION, r17.definitions_sha256()],
                "a1_names": [r18.VERSION, r18.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
                # percentile, the fillable check: round37／round33's functions
                "percentile": [r37.VERSION, r37.definitions_sha256()],
                "fillable": [r33.VERSION, r33.definitions_sha256()],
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
    """Hash of every fixed number the verdicts depend on (the table, source,
    fields, runs, the event day, the cure, the 240-session window, the latest
    event, the population, the relapse, the order, N, K, the weights, the
    benchmark, the start and the bar exclusions, the listed parts with AL2's
    and A1's lists and their tools' hashes, the segments, the costs, the
    adjustment).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shortfall:
    """One IRB100 row of ``director_shortfall_monthly`` (None when NULL)."""

    month: date
    market: str
    symbol: str
    instrument_id: int | None
    issued: int | None
    shortfall: int | None  # director_shortfall
    as_of: date

    @property
    def short(self) -> bool:
        return self.shortfall is not None and self.shortfall > SHORTFALL_MIN


@dataclass(frozen=True, slots=True)
class MonthFile:
    """The rows of one market and month: their latest ``data_as_of``, count."""

    as_of: date
    rows: int


has_table = r33.has_table
_month = r28._month


def _add_months(month: date, n: int) -> date:
    k = month.year * 12 + month.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def load_shortfalls(db: Path, end: date) -> list[Shortfall]:
    """第 2 點: the IRB100 rows of months from START_MONTH − 1 made by
    ``end`` (``data_as_of`` ≤ ``end``); no table, none."""

    if not has_table(db, SHORTFALL_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select {', '.join(SHORTFALL_FIELDS)} from {SHORTFALL_TABLE} "
            "where source = ? and period_month >= ? and data_as_of <= ?",
            (SHORTFALL_SOURCE, _add_months(START_MONTH, -1).isoformat(),
             end.isoformat()),
        )  # fmt: skip
        return [
            Shortfall(_month(month), market, symbol, iid, issued, short,
                      date.fromisoformat(as_of))
            for month, market, symbol, iid, issued, short, as_of in rows
        ]  # fmt: skip
    finally:
        con.close()


def load_files(db: Path, end: date) -> dict[tuple[str, date], MonthFile]:
    """Each market and month ≤ ``end`` with an IRB100 row: its latest
    ``data_as_of`` and rows (dates and counts only).  A file made after
    ``end`` is read too, only to tell its month has no event day in the
    segment (``no_session``)."""

    if not has_table(db, SHORTFALL_TABLE):
        return {}
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select market, period_month, max(data_as_of), count(*) from "
            f"{SHORTFALL_TABLE} where source = ? and period_month <= ? "
            "group by market, period_month",
            (SHORTFALL_SOURCE, end.isoformat()),
        )
        return {
            (market, _month(month)): MonthFile(date.fromisoformat(high), count)
            for market, month, high, count in rows
        }
    finally:
        con.close()


def load_runs(db: Path, end: date) -> dict[tuple[str, date], str]:
    """The IRB100 backfill's ``ingestion_runs`` status by market and month
    ≤ ``end`` (one row a feed, market, month)."""

    con = lib.connect_read_only(db)
    out: dict[tuple[str, date], str] = {}
    prefix = RUN_KEY.format(feed=RUN_FEED, market="", period="")[:-1]
    try:
        for key, status in con.execute(
            "select request_key, status from ingestion_runs "
            "where run_type = ? and source = ? and request_key like ?",
            (RUN_TYPE, RUN_FEED, prefix + "%"),
        ):
            market, _sep, period = key[len(prefix) :].partition(":")
            try:
                month = date.fromisoformat(period + "-01")
            except ValueError:
                continue
            if month <= end:
                out[(market, month)] = status
    finally:
        con.close()
    return out


def load_irb210(db: Path, end: date) -> dict[date, set[str]]:
    """第 7 點 (listed only): the symbols of each month's IRB210 (any market)
    made by ``end``."""

    if not has_table(db, SHORTFALL_TABLE):
        return {}
    con = lib.connect_read_only(db)
    out: dict[date, set[str]] = defaultdict(set)
    try:
        for month, symbol in con.execute(
            f"select period_month, symbol from {SHORTFALL_TABLE} "
            "where source = ? and data_as_of <= ?",
            (IRB210_SOURCE, end.isoformat()),
        ):
            out[_month(month)].add(symbol)
    finally:
        con.close()
    return dict(out)


@dataclass
class Context(r28.Context):
    """``round28_al2_research``'s context (the panel, IRB110, the runs of
    IRB110, the stock dividends, A1's statements and the statuses) and AZ1's
    IRB100 rows, files and runs, and IRB210's symbols.  One panel."""

    shortfalls: list[Shortfall] = field(default_factory=list)
    shortfall_files: dict[tuple[str, date], MonthFile] = field(default_factory=dict)
    shortfall_runs: dict[tuple[str, date], str] = field(default_factory=dict)
    irb210: dict[date, set[str]] = field(default_factory=dict)
    _cures: tuple | None = None

    @property
    def cures(self) -> tuple[list[Cure], list[dict[str, Any]]]:
        if self._cures is None:
            self._cures = cure_events(
                self.shortfalls, self.shortfall_files, self.shortfall_runs,
                self.panel.sessions,
            )  # fmt: skip
        return self._cures


@contextmanager
def reduction_adjusted() -> Iterator[None]:
    """evidence.md 開頭「還原」 (``ADJUST_RULE``): while
    ``round28_al2_research.load`` runs, ``explore_research.load_context``'s
    ``portfolio_research.load_market`` is called with
    ``capital_reduction=CAPITAL_REDUCTION``; put back after, so the tools
    round 39 imports keep their own panel (as ``round37_research``)."""

    market = ex.pr
    original = market.load_market

    def load_market(*args: Any, **kwargs: Any) -> pr.Market:
        return original(*args, capital_reduction=CAPITAL_REDUCTION, **kwargs)

    market.load_market = load_market
    try:
        yield
    finally:
        market.load_market = original


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """``round28_al2_research.load`` (the panel, IRB110, its runs, the stock
    dividends, A1's statements and the statuses) and AZ1's IRB100 rows,
    files and runs and IRB210's symbols to ``end``; nothing after ``end`` is
    read but the ``data_as_of`` and counts of a month ≤ ``end`` whose file
    was made after ``end`` (``load_files``).  The panel is adjusted for the
    capital reduction and par value change stops (``reduction_adjusted``)."""

    with reduction_adjusted():
        base = r28.load(db, start, end, raw_dir)
    t0 = time.monotonic()
    ctx = Context(
        **{item.name: getattr(base, item.name) for item in fields(r28.Context)},
        shortfalls=load_shortfalls(db, end),
        shortfall_files=load_files(db, end),
        shortfall_runs=load_runs(db, end),
        irb210=load_irb210(db, end),
    )
    ctx.tables = {
        HOLDINGS_TABLE: has_table(db, HOLDINGS_TABLE),
        SHORTFALL_TABLE: has_table(db, SHORTFALL_TABLE),
    }
    ctx.load_seconds["shortfalls"] = time.monotonic() - t0
    return ctx


# --- AZ1: the events and the eligible names ---------------------------------------


@dataclass(frozen=True)
class Cure:
    """第 3 點: one cure event, the m − 1 row of its instrument."""

    instrument_id: int
    symbol: str
    market: str  # the m − 1 row's
    month: date  # m
    at: int  # E's index
    day: date  # E
    shortfall: int
    issued: int | None

    @property
    def fix_size(self) -> float | None:
        if self.issued is None or self.issued <= ISSUED_MIN:
            return None
        return self.shortfall / self.issued


def _status(runs: dict[tuple[str, date], str], month: date) -> dict[str, str | None]:
    return {market: runs.get((market, month)) for market in MARKETS}


def cure_events(
    rows: list[Shortfall],
    files: dict[tuple[str, date], MonthFile],
    runs: dict[tuple[str, date], str],
    sessions: list[date],
) -> tuple[list[Cure], list[dict[str, Any]]]:
    """第 3 點, 實作釋義: (the cure events by E then m, one record a month m
    from START_MONTH: its E, both markets' ``data_as_of`` and runs, its kind
    and counts)."""

    by_month: dict[date, list[Shortfall]] = defaultdict(list)
    for row in rows:
        by_month[row.month].append(row)
    months = sorted({month for _market, month in files} | set(by_month))
    events: list[Cure] = []
    records: list[dict[str, Any]] = []
    if not months:
        return events, records
    month = START_MONTH
    while month <= months[-1]:
        before = _add_months(month, -1)
        record: dict[str, Any] = {
            "month": month,
            **{f"as_of_{m}": files[(m, month)].as_of if (m, month) in files else None
               for m in MARKETS},
            **{f"run_{m}": runs.get((m, month)) for m in MARKETS},
            **{f"run_before_{m}": runs.get((m, before)) for m in MARKETS},
            "events": 0,
            "null": 0,
        }  # fmt: skip
        records.append(record)
        month, this = _add_months(month, 1), month
        statuses = [*_status(runs, this).values(), *_status(runs, before).values()]
        if any(status != SUCCESS for status in statuses):
            record["kind"] = "not_success"
            continue
        dates = [record[f"as_of_{m}"] for m in MARKETS]
        if None in dates:
            record["kind"] = "no_as_of"
            continue
        at = bisect_right(sessions, max(dates))
        if at >= len(sessions):
            record["kind"] = "no_session"
            continue
        record["kind"] = "event"
        record["event_date"] = sessions[at]
        present = {row.symbol for row in by_month.get(this, ())}
        seen: set[int] = set()
        order = {m: k for k, m in enumerate(MARKETS)}
        leaving = sorted(
            (row for row in by_month.get(before, ()) if row.short),
            key=lambda row: (order.get(row.market, len(order)), row.symbol),
        )
        for row in leaving:
            if row.symbol in present:
                continue
            if row.instrument_id is None:
                record["null"] += 1
                continue
            if row.instrument_id in seen:
                continue
            seen.add(row.instrument_id)
            record["events"] += 1
            events.append(
                Cure(row.instrument_id, row.symbol, row.market, this, at,
                     sessions[at], row.shortfall, row.issued)
            )  # fmt: skip
    events.sort(key=lambda e: (e.at, e.month, e.instrument_id))
    return events, records


def start_rule(ctx: Context) -> tuple | None:
    """第 9 點: ("session", E of START_MONTH, START_SESSIONS) as
    ``explore_research.start_index`` reads it; None without that E."""

    for record in ctx.cures[1]:
        if record["month"] == START_MONTH and record.get("kind") == "event":
            return ("session", record["event_date"], START_SESSIONS)
    return None


def segment_window(
    ctx: Context, segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """``explore_research.segment_window`` with the start resolved; no E of
    START_MONTH, no exploration."""

    rule = start_rule(ctx)
    if segment == EXPLORATION and rule is None:
        return None
    resolved = {**spec, "start": rule or ("session", date.min, START_SESSIONS)}
    return ex.segment_window(ctx.panel.sessions, segment, resolved)


def window_events(cures: list[Cure], ats: list[int], at: int) -> list[Cure]:
    """第 3 點: the events whose E is in (sessions[at − 240], sessions[at]],
    ``cures`` sorted by E (``ats`` their indexes)."""

    hi = bisect_right(ats, at)
    lo = bisect_right(ats, at - WINDOW_SESSIONS) if at >= WINDOW_SESSIONS else 0
    return cures[lo:hi]


def latest(found: list[Cure]) -> dict[int, Cure]:
    """第 3 點: one event per instrument, the latest E (then the latest m)."""

    out: dict[int, Cure] = {}
    for event in found:
        held = out.get(event.instrument_id)
        if held is None or (event.at, event.month) > (held.at, held.month):
            out[event.instrument_id] = event
    return out


class Seen:
    """實作釋義「T 日看得到的最新一期」: the symbols with a director shortfall
    on the latest IRB100 of each market seen on a day."""

    def __init__(self, ctx: Context) -> None:
        self.short: dict[tuple[str, date], set[str]] = defaultdict(set)
        for row in ctx.shortfalls:
            if row.short:
                self.short[(row.market, row.month)].add(row.symbol)
        self.files: dict[str, list[tuple[date, date]]] = {}
        for market in MARKETS:
            self.files[market] = sorted(
                (as_of.as_of, month)
                for (m, month), as_of in ctx.shortfall_files.items()
                if m == market
            )
        self.runs = ctx.shortfall_runs
        self.cache: dict[tuple, frozenset[str]] = {}

    def months(self, day: date) -> tuple[date | None, ...]:
        out = []
        for market in MARKETS:
            seen = [month for as_of, month in self.files[market] if as_of < day]
            chosen = None
            for month in sorted(seen, reverse=True):
                if self.runs.get((market, month)) == SUCCESS:
                    chosen = month
                    break
            out.append(chosen)
        return tuple(out)

    def symbols(self, day: date) -> frozenset[str]:
        key = self.months(day)
        if key not in self.cache:
            found: set[str] = set()
            for market, month in zip(MARKETS, key):
                if month is not None:
                    found |= self.short.get((market, month), set())
            self.cache[key] = frozenset(found)
        return self.cache[key]


def ranked(day: date, rows: list[Cure]) -> list[Cure]:
    """第 4 點: fix_size high first, ties by the hash."""

    return sorted(
        rows,
        key=lambda row: pr.ranking_key(
            {"fix_size": row.fix_size},
            ("fix_size",),
            pr.tie_break(day, row.instrument_id),
        ),
    )


percentile = r37.percentile
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
a1_days = r28.a1_days
a1_list = r28.a1_list
plan_events = r28.plan_events
dir_net_buy = r28.dir_net_buy
code_reuse_ranges = r33.code_reuse_ranges
_reused = r33._reused
_fillable = r33._fillable
_window_facts = r5._window_facts


def count_summary(by_year: dict[str, list[int]]) -> dict[str, Any]:
    """第 7 點: each year's p10／p50／p90 of the eligible names in the
    population and the share of days with ≤ N."""

    top = HYPOTHESES["AZ1"]["top"]

    def part(values: list[int]) -> dict[str, Any]:
        return {
            "days": len(values),
            **{f"p{round(q * 100)}": percentile(values, q) for q in PERCENTILES},
            "at_most_n": sum(v <= top for v in values) / len(values)
            if values
            else None,
        }

    out = {year: part(values) for year, values in sorted(by_year.items())}
    out["all"] = part([v for values in by_year.values() for v in values])
    return out


def near_tier(issued: int | None) -> bool:
    """第 7 點: m − 1's capital (``shares_issued`` × 10) in [0.85 × tier, tier)."""

    if issued is None or issued <= ISSUED_MIN:
        return False
    capital = issued * PAR_VALUE
    return any(tier * (1 - NEAR_SHARE) <= capital < tier for tier in CAPITAL_TIERS)


def short_months(rows: list[Shortfall]) -> dict[str, set[date]]:
    """The months of each symbol's director shortfall rows (any market)."""

    out: dict[str, set[date]] = defaultdict(set)
    for row in rows:
        if row.short:
            out[row.symbol].add(row.month)
    return dict(out)


def relapses_within(months: dict[str, set[date]], event: Cure) -> bool:
    """第 7 點: a director shortfall row of the symbol in m + 1 .. m + 12."""

    found = months.get(event.symbol, set())
    return any(
        _add_months(event.month, k) in found for k in range(1, RELAPSE_MONTHS + 1)
    )


def al2_lists(
    ctx: Context, first: int, last: int
) -> tuple[list[int], dict[int, list[int]]]:
    """AL2's event days (index, from its start) and their lists
    (``round28_al2_research.plan_events``) from its latest event day on or
    before session ``first − 1`` to ``last − 1``."""

    spec = r28.HYPOTHESES[AL2]
    days = [at for at, month in ctx.events[0] if month >= spec["start"][1]]
    before = [at for at in days if at <= first - 1]
    lo = before[-1] + 1 if before else first
    planned = plan_events(ctx, AL2, lo, last)
    return days, {at - 1: names for at, names in planned.picks.items()}


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    years: dict[str, Any] = field(default_factory=dict)  # 第 7 點 by E's year
    days: dict[str, Any] = field(default_factory=dict)  # by T's year
    counts: dict[str, list[int]] = field(default_factory=dict)  # by T's year
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: {AL2: {}, A1: {}}
    )
    apart: dict[str, int] = field(
        default_factory=lambda: {
            "before_al2": 0,
            "al2_empty": 0,
            "before_a1": 0,
            "a1_empty": 0,
        }  # fmt: skip
    )
    net_buy: dict[str, int] = field(default_factory=Counter)
    flagged: dict[str, int] = field(
        default_factory=lambda: {
            "transferred": 0,
            "moved": 0,
            "reused": 0,
            "code_reuse": 0,
        }  # fmt: skip
    )
    months: list[dict[str, Any]] = field(default_factory=list)


def _year(table: dict[str, Any], key: str) -> Counter:
    return table.setdefault(key, Counter())


def plan_az1(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True
) -> Plan:
    """AZ1 第 3～5 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    eligible names of T's population, the first 10 by fix_size; the
    population every signal date; the listed parts (第 7 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    t0 = time.perf_counter()
    cures, records = ctx.cures
    ats = [event.at for event in cures]
    seen = Seen(ctx)
    shorts = short_months(ctx.shortfalls)
    ranges = code_reuse_ranges()
    ctx.seconds["events"] += time.perf_counter() - t0
    # 第 7 點 by E's year: the events entering a window of the segment
    lo_at = max(first - 1 - WINDOW_SESSIONS + 1, 0)
    listed = [event for event in cures if lo_at <= event.at <= last - 1]
    t0 = time.perf_counter()
    al2_days, al2 = al2_lists(ctx, first, last)
    ctx.seconds["al2"] += time.perf_counter() - t0
    al2_day_of = {month: at for at, month in ctx.events[0]}
    members_on: dict[int, set[int]] = {}

    def members_at(at: int) -> set[int]:
        if at not in members_on:
            members_on[at] = {
                item.instrument_id
                for item, _k in lib.universe(panel, sessions[at], MIN_LOTS)
            }
        return members_on[at]

    t0 = time.perf_counter()
    for event in listed:
        year = _year(out.years, str(event.day.year))
        year["events"] += 1
        year["members"] += event.instrument_id in members_at(event.at)
        year["delisted"] += ctx.statuses.get(event.instrument_id) == DELISTED_STATUS
        year["june" if event.month.month == JUNE else "other"] += 1
        before = _add_months(event.month, -1)
        year["irb210"] += event.symbol in ctx.irb210.get(before, ())
        year["near_tier"] += near_tier(event.issued)
        year["relapse_12m"] += relapses_within(shorts, event)
        moved_id = ctx.statuses.get(event.instrument_id) == TRANSFERRED_STATUS
        year["transferred"] += moved_id
        out.flagged["transferred"] += moved_id
        found = al2_day_of.get(event.month)
        item = panel.series.get(event.instrument_id)
        if found is None:
            out.net_buy["no_al2_day"] += 1
        elif item is None:
            out.net_buy["rows"] += 1
        else:
            got = dir_net_buy(ctx, item, sessions[found], event.month)
            if got.value is None:
                out.net_buy[got.reason] += 1
            else:
                out.net_buy["valued"] += 1
                out.net_buy["positive"] += got.value > 0
    # each m from START_MONTH to the last signal date's month; the leaving
    # rows with instrument_id NULL by E's year as the events
    last_month = date(sessions[last - 1].year, sessions[last - 1].month, 1)
    for record in records:
        if record["month"] > last_month:
            continue
        out.months.append(record)
        day = record.get("event_date")
        if day is not None and lo_at <= bisect_left(sessions, day) <= last - 1:
            _year(out.years, str(day.year))["null"] += record["null"]
    ctx.seconds["listed"] += time.perf_counter() - t0
    a1 = a1_days(sessions)
    out.signal_days = last - first + 1
    shared: set[tuple[int, date]] = set()
    moved: set[tuple[int, date]] = set()
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = _year(out.days, key)
        t0 = time.perf_counter()
        members = [
            item.instrument_id for item, _k in lib.universe(panel, day, MIN_LOTS)
        ]
        inside = set(members)
        mine = latest(window_events(cures, ats, at))
        year["window"] += len(mine)
        by_symbol: dict[str, list[Cure]] = defaultdict(list)
        for event in mine.values():
            by_symbol[event.symbol].append(event)
        for events in by_symbol.values():
            if len(events) < 2:
                continue
            transfer = any(
                ctx.statuses.get(e.instrument_id) == TRANSFERRED_STATUS for e in events
            )
            (moved if transfer else shared).update(
                (e.instrument_id, e.month) for e in events
            )
        back = seen.symbols(day)
        kept = [event for event in mine.values() if event.symbol not in back]
        year["relapsed"] += len(mine) - len(kept)
        valued = [event for event in kept if event.fix_size is not None]
        year["missing"] += len(kept) - len(valued)
        eligible = [event for event in valued if event.instrument_id in inside]
        year["outside"] += len(valued) - len(eligible)
        year["eligible"] += len(eligible)
        out.counts.setdefault(key, []).append(len(eligible))
        chosen = ranked(day, eligible)[:top]
        year["listed"] += len(chosen)
        ctx.seconds["names"] += time.perf_counter() - t0
        out.population[at + 1] = members
        if not chosen:
            continue
        names = [event.instrument_id for event in chosen]
        out.list_days += 1
        year["list_days"] += 1
        filled = _fillable(ctx, names, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        out.flagged["code_reuse"] += sum(
            _reused(ctx, ranges, iid, day) for iid in names
        )
        found = bisect_right(al2_days, at) - 1
        if found < 0:
            out.apart["before_al2"] += 1
        else:
            share = overlap_share(names, set(al2.get(al2_days[found], ())))
            if share is None:
                out.apart["al2_empty"] += 1
            else:
                out.overlap[AL2].setdefault(key, []).append(share)
        t0 = time.perf_counter()
        a1_day, a1_names = a1_list(ctx, at, a1)
        ctx.seconds["a1_list"] += time.perf_counter() - t0
        if a1_day is None:
            out.apart["before_a1"] += 1
        else:
            share = overlap_share(names, a1_names)
            if share is None:
                out.apart["a1_empty"] += 1
            else:
                out.overlap[A1].setdefault(key, []).append(share)
        if not keep_rows:
            continue
        out.picks[at + 1] = names
        for place, event in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(event.instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "month": event.month.isoformat()[:7],
                    "event_date": event.day.isoformat(),
                    "director_shortfall": event.shortfall,
                    "shares_issued": event.issued,
                    "fix_size": event.fix_size,
                    "eligible": len(eligible),
                    "tie": pr.tie_break(day, event.instrument_id)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
    out.flagged["moved"] = len(moved)
    out.flagged["reused"] = len(shared)
    out.years = {year: dict(row) for year, row in sorted(out.years.items())}
    out.days = {year: dict(row) for year, row in sorted(out.days.items())}
    out.net_buy = dict(out.net_buy)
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
    """(the hypothesis, the population): the first N, 1/N of T's account
    each; the population every signal date, 1/n each; K = hold."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def _overlaps(planned: Plan) -> dict[str, Any]:
    return {name: overlap_summary(planned.overlap[name]) for name in (AL2, A1)} | {
        "apart": planned.apart
    }


def _months(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for record in records:
        row = {}
        for key, value in record.items():
            row[key] = value.isoformat() if isinstance(value, date) else value
        row["month"] = row["month"][:7]
        out.append(row)
    return out


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AZ1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window = segment_window(ctx, segment, spec)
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
    planned = plan_az1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result["years"] = planned.years
    result["days"] = planned.days
    result["counts"] = count_summary(planned.counts)
    result["flagged"] = planned.flagged
    result["net_buy"] = planned.net_buy
    result["overlap"] = _overlaps(planned)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = planned.fill_days
        result["months"] = _months(planned.months)
        return result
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
    result["trade_counts"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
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
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
seconds_lines = r10.seconds_lines
_yearly_lines = r15._yearly_lines
_excess_line = r15._excess_line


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


def year_lines(years: dict[str, Any]) -> list[str]:
    """第 7 點: the cure events by E's year."""

    head = ["年", "補足事件", "E 日在母體內", "之後下市", "之後轉板", "m 是 6 月", "其他月",
            "m−1 月在 IRB210", "資本額在門檻下方 15% 內", "12 個月內又回到名單",
            "`instrument_id` 留空（不是事件）"]  # fmt: skip
    keys = ("events", "members", "delisted", "transferred", "june", "other", "irb210",
            "near_tier", "relapse_12m", "null")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in keys) + " |",
    ]
    total = Counter()
    for year, row in sorted(years.items()):
        total.update(row)
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def day_lines(days: dict[str, Any], counts: dict[str, Any]) -> list[str]:
    """The names by T's year and 第 7 點's daily counts."""

    head = ["年", "訊號日", "窗口內的檔次", "又回到不足名單", "`fix_size` 缺值", "不在母體",
            "合格且在母體內", "進名單", "有名單的日", "有成交的檔次", "有成交的日",
            "p10", "p50", "p90", "10 檔以下的天數比例"]  # fmt: skip
    keys = ("window", "relapsed", "missing", "outside", "eligible", "listed",
            "list_days", "filled", "fill_days")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]

    def tail(row: dict[str, Any]) -> str:
        return " | ".join(
            [*("—" if row.get(k) is None else f"{row[k]:,}" for k in ("p10", "p50", "p90")),
             _pct(row.get("at_most_n"), 1)]
        )  # fmt: skip

    total = Counter()
    for year, row in sorted(days.items()):
        total.update(row)
        c = counts.get(year, {})
        lines.append(
            f"| {year} | {c.get('days', 0):,} | "
            + " | ".join(f"{row.get(k, 0):,}" for k in keys)
            + f" | {tail(c)} |"
        )
    c = counts.get("all", {})
    lines.append(
        f"| 全段 | {c.get('days', 0):,} | "
        + " | ".join(f"{total.get(k, 0):,}" for k in keys)
        + f" | {tail(c)} |"
    )
    return lines


def relapsed_lines(days: dict[str, Any]) -> list[str]:
    lines = ["| 年 | （檔, 日） |", "| --- | ---: |"]
    total = 0
    for year, row in sorted(days.items()):
        total += row.get("relapsed", 0)
        lines.append(f"| {year} | {row.get('relapsed', 0):,} |")
    lines.append(f"| 全段 | {total:,} |")
    return lines


def net_buy_line(net_buy: dict[str, int]) -> str:
    valued = net_buy.get("valued", 0)
    share = net_buy.get("positive", 0) / valued if valued else None
    return (
        f"`dir_net_buy` > 0 的比例 {_pct(share, 1)}（{net_buy.get('positive', 0):,}／{valued:,}）；"
        f"m 月沒有 AL2 事件日 {net_buy.get('no_al2_day', 0):,} 件、沒有列 {net_buy.get('rows', 0):,} 件、"
        f"欄位缺值 {net_buy.get('fields', 0):,} 件、m 月除權 {net_buy.get('exright', 0):,} 件。"
    )


def apart_line(apart: dict[str, int]) -> str:
    return (
        f"不計入比例的有名單日：第一個 AL2 事件日以前 {apart.get('before_al2', 0):,} 日、"
        f"AL2 名單是空的 {apart.get('al2_empty', 0):,} 日、"
        f"2014-05-15 以前（沒有 A1 名單）{apart.get('before_a1', 0):,} 日、"
        f"A1 名單是空的 {apart.get('a1_empty', 0):,} 日。"
    )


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
        f"- 假設：{spec['direction']}；{spec['label']}；每天前 {spec['top']} 名、"
        f"K＝{spec['hold']}（持有 {spec['hold']} 日）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；有名單的訊號日 {window.get('list_days', '—')}",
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
        counts = result["trade_counts"][name]
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 7 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
        ]
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            f"## 和 AL2 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["AZ1_AL2"],
            overlap[AL2],
            lambda v: _pct(v, 1),
        )
        lines += _yearly_lines(
            f"## 和 A1 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["AZ1_A1"],
            overlap[A1],
            lambda v: _pct(v, 1),
        )
        lines += [apart_line(overlap["apart"]), ""]
    if result.get("net_buy") is not None:
        lines += [
            f"## 補足事件裡 m 月的董監淨增持（{name} 第 7 點）",
            "",
            OVERLAP_NOTE["net_buy"] + "。",
            "",
            net_buy_line(result["net_buy"]),
            "",
        ]
    if result.get("days"):
        lines += [
            f"## 每天合格的檔數（{name} 第 7 點、限制 ④，只列出、不判定）",
            "",
            OVERLAP_NOTE["counts"] + "。",
            "",
            *day_lines(result["days"], result["counts"]),
            "",
            f"## 因又回到不足名單而不合格的（檔, 日）（{name} 第 7 點）",
            "",
            OVERLAP_NOTE["relapsed"] + "。",
            "",
            *relapsed_lines(result["days"]),
            "",
        ]
    if result.get("years"):
        lines += [
            f"## 依年的補足事件（{name} 第 7 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["years"] + "。",
            "",
            *year_lines(result["years"]),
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
    overlap = result.get("overlap")
    if overlap is not None:
        row["overlap"] = {
            name: {k: overlap[name][k] for k in ("days", "mean")} for name in (AL2, A1)
        }
    if result.get("counts") is not None:
        row["at_most_n"] = result["counts"]["all"]["at_most_n"]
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
        OVERLAP_NOTE["AZ1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十九輪：AZ1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AZ1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝10、K＝20）；"
        "日數是有淨值的交易日",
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
        for other, part in (row.get("overlap") or {}).items():
            listed.append(
                f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
            )
        if row.get("at_most_n") is not None:
            listed.append(
                f"- {name} 合格且在母體內只有 10 檔以下的天數比例 {_pct(row['at_most_n'], 1)}"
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
    "- 只數列、名單、日期與成交；不跑模擬、不算報酬",
    f"- AZ1：{DEGENERATE['AZ1']}",
    "- 依年的補足事件（第 7 點）：" + OVERLAP_NOTE["years"],
    "- 因又回到不足名單而不合格的（檔, 日）（第 7 點）：" + OVERLAP_NOTE["relapsed"],
    "- 每天合格的檔數（第 7 點、限制 ④）：" + OVERLAP_NOTE["counts"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 重疊比例：" + OVERLAP_NOTE["AZ1_AL2"] + "；" + OVERLAP_NOTE["AZ1_A1"],
    "- 董監淨增持：" + OVERLAP_NOTE["net_buy"],
)


def month_lines(months: list[dict[str, Any]]) -> list[str]:
    """Each m: its E, both markets' ``data_as_of`` and runs, kind, counts."""

    lines = [
        "| m | E | `data_as_of` 上市 | `data_as_of` 上櫃 | 狀態 m（上市／上櫃） "
        "| 狀態 m−1（上市／上櫃） | 補足事件 | 留空 | 原因 |",
        "| --- | --- | --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for row in months:
        lines.append(
            f"| {row['month']} | {row.get('event_date') or '—'} "
            f"| {row.get('as_of_sii') or '—'} | {row.get('as_of_otc') or '—'} "
            f"| {row.get('run_sii') or '—'}／{row.get('run_otc') or '—'} "
            f"| {row.get('run_before_sii') or '—'}／{row.get('run_before_otc') or '—'} "
            f"| {row.get('events', 0):,} | {row.get('null', 0):,} "
            f"| {MONTH_KINDS[row.get('kind', 'event')]} |"
        )
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AZ1 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、IRB110 "
        f"{load_seconds.get('holdings', 0):.0f} 秒、配股與標的狀態 "
        f"{load_seconds.get('dividends', 0):.0f} 秒、A1 的季報 "
        f"{load_seconds.get('a1_statements', 0):.0f} 秒、IRB100 與 IRB210 "
        f"{load_seconds.get('shortfalls', 0):.1f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        *COVERAGE_NOTES,
        "",
        "## 還原的減資停止買賣",
        "",
        "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
        "同 `round37_research` 第 3 版）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
        "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
        "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
        "",
        *r37.reduction_lines(body.get("reductions") or {}),
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
        "`names` 是窗口、母體與排序（含 T+1 能不能買）的時間，`events` 是整理補足事件，"
        "`listed` 是依年的補足事件（含 E 日的母體與 `dir_net_buy`），`al2` 是 AL2 的名單"
        "（`round28_al2_research.plan_events`，含它的 A1 名單），`a1_list` 是 A1 的名單"
        "（`a1_members`、`a1_order` 是它的母體與排序，算在 `a1_list` 裡）。",
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        counts = row.get("counts") or {}
        zero = [
            year
            for year, values in sorted(counts.items())
            if year != "all" and values.get("p50") == 0
        ]
        flagged = row.get("flagged") or {}
        months = row.get("months") or []
        unread = [m["month"] for m in months if m.get("kind") == "no_as_of"]
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            "探索段前先提問的情況（#1371 範圍第 4 項）：",
            "",
            "- 合格且在母體內的檔數 p50 是 0 的年："
            + ("、".join(zero) if zero else "沒有"),
            f"- 事件的 `instrument_id` 是 `transferred` 的件數 {flagged.get('transferred', 0):,}（應為 0）；"
            f"同一代號在窗口內對到兩個以上 `instrument_id` 的件數：轉板 {flagged.get('moved', 0):,}、"
            f"不是轉板（代號重用）{flagged.get('reused', 0):,}（應為 0）；"
            f"名單裡在日線排除清單代號重用範圍內的檔次 {flagged.get('code_reuse', 0):,}",
            "- 事件日 E 讀不出來（任一市場 m 月沒有 `data_as_of`）的 m："
            + ("、".join(unread) if unread else "沒有"),
            "",
            f"有名單的訊號日 {window.get('list_days', 0):,}、有成交的訊號日 {row.get('fill_days', 0):,}。",
            "",
            "每天合格的檔數（依 T 的年）：",
            "",
            *day_lines(row.get("days") or {}, counts),
            "",
            "因又回到不足名單而不合格的（檔, 日）（依 T 的年）：",
            "",
            *relapsed_lines(row.get("days") or {}),
            "",
            "依年的補足事件（依 E 的年）：",
            "",
            *year_lines(row.get("years") or {}),
            "",
            "董監淨增持：" + net_buy_line(row.get("net_buy") or {}),
            "",
            "每個 m 的事件日 E、兩市的 `data_as_of` 與 `ingestion_runs` 狀態、沒有事件的原因：",
            "",
            *month_lines(months),
            "",
        ]
        overlap = row.get("overlap")
        if overlap:
            lines += [
                "重疊比例（只列出）："
                f"AL2 平均 {_pct(overlap[AL2]['mean'], 1)}（{overlap[AL2]['days']:,} 日）、"
                f"A1 平均 {_pct(overlap[A1]['mean'], 1)}（{overlap[A1]['days']:,} 日）。"
                + apart_line(overlap["apart"]),
                "",
            ]
    lines += [
        "探索段某一年合格且在母體內的檔數 p50 是 0、事件的 `instrument_id` 是 `transferred`、有代號重用，"
        "或某個 m 的事件日 E 讀不出來時，先在工具單提問、不跑探索段。",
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
        "engines": {"portfolio_research": "simulate"},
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
        hypotheses[name] = {
            key: result.get(key)
            for key in (
                "window",
                "years",
                "days",
                "counts",
                "flagged",
                "net_buy",
                "overlap",
                "fill_days",
                "months",
                "seconds",
            )  # fmt: skip
        }
        progress(
            f"{name} coverage ({(result.get('seconds') or {}).get('plan', 0.0):.1f}s)"
        )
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
        "reductions": r37.reduction_summary(ctx.market),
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
    """The exploration and the validation need ``director_shortfall_monthly``
    (without it there is no event) and ``insider_holdings_monthly`` (AL2's
    list and ``dir_net_buy``, 第 7 點)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第三十九輪「需要的資料」)"
        for name in (SHORTFALL_TABLE, HOLDINGS_TABLE)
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
        help="exploration only: counts of rows, names, dates and fills and "
        "the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AZ1; each runs "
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
