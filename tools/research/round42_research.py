"""Round 42 of the new-strategy exploration: BC1 (#1401).

docs/spec/evidence.md 第四十二輪：BC1 and 第四十二輪實作釋義: the hypothesis
was registered (commit ``27f964c6``, #1396, decision 7516480069) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round41_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BC1 is an event list
on K accounts, AR2's and K1's (``portfolio_research.simulate``,
``round14_research.segment_window`` and ``fill_days``); the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``,
read by ``portfolio_research.load_market(capital_reduction=True)`` as
evidence.md 開頭「還原」), ``explore_judge``, T+1's fills
(``round33_research._fillable``), the code reuse (``round34_research``), AU1's
``no_news_20`` (``round34_research``), the gate, the ledgers and the ledger's
write check are imported.  The officers in a subject are found as
``worker.management_changes`` finds them (``NOT_ROLES``, ``ACTING``).  New
here are only the reading of ``management_changes``, the events (第 3～4 點),
the listed parts (第 9 點) and, from version 2 (#1411), an account without
cash not buying (``simulate_with_cash``, 第四十二輪實作釋義).

Each signal date T (after its close, only rows announced before T):

- BC1: the instruments with a 總經理 or 執行長 row (not an amendment, not of a
  division) whose T is the first session after its announced_date d, none
  other in the 365 calendar days before d, in T's population; at most 20 by
  the hash, 1/n of T's account each, held 60 sessions (K = 60).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.455 (91 hypotheses) on the validation; a segment
with fewer than 60 event days with a fill is 無法判定.  Before the used
segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, events, dates and fills of the
exploration and the validation and the time of the parts, no return at all.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import re
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import cache
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round33_research as r33  # noqa: E402
import round34_research as r34  # noqa: E402
import round37_research as r37  # noqa: E402

VERSION = 2  # 2: an account without cash does not buy (#1411)
DESIGN = "1401"
TOOL = "round42_research"
REGISTRATION_COMMIT = "27f964c6"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1396#issuecomment-7516480069"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 7 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS): the "
    "exploration's signal dates from the start, a later segment's from the "
    "session before its first day (a signal is in the segment of T's next "
    "session); each segment reads the bars to its last day (included) only; "
    "the 365-day rule reads the management_changes rows before the segment"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十二輪 門檻: 1 − Φ(z) = 0.025 ÷ 91, z = 3.4554, 3.455 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.455
ROUND = 42
ROUND_SIZE = 1
# the 90 of round 41's paragraph and BC1
CUMULATIVE = 91
# Every segment reads the copy from its start, as round33_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars, the MOPS list "
    "(explore_research.load_context) and the management_changes rows with "
    "announced_date <= the last day"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, as round39_research and round41_research
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION; "
    "nothing else of the loading changes"
)

# 第 4 點: the table, its rule version and fields
CHANGE_TABLE = "management_changes"
RULE_VERSION = "management_change_v2"
FIELDS = ("instrument_id", "announced_date", "announced_time", "role",
          "change_hint", "amendment", "title", "rule_version")  # fmt: skip
ROLES = ("總經理", "執行長")
# 第 3 點 (方案 A) and 實作釋義「之後第一個交易日」
EVENT_DAY_RULE = (
    "d = announced_date; T = the first session after d (Panel.sessions, every "
    "market's sessions, not the instrument's own bars; d a weekend or a "
    "holiday too), whatever the announced_time; chosen after T's close and "
    "bought at T+1's open; a T not in T's population (suspended, no bar) is "
    "not listed and not put off"
)
KNOWN_RULE = (
    "only rows with announced_date < T are used (none after the segment's "
    "last day is read); rule_version RULE_VERSION only"
)
EVENT_RULE = (
    "a row of ROLES with amendment false and instrument_id not NULL, not of "
    "a division (DIVISION_RULE); an amendment row is no event and a held "
    "position is kept"
)
# 第 4 點, 實作釋義「事業部類的比對」
DIVISION_WORDS = ("事業部", "事業群", "事業處", "事業本部", "事業單位", "營運中心",
                  "分公司", "區")  # fmt: skip
DIVISION_RULE = (
    "in the title without whitespace, every place of the row's role as "
    "worker.management_changes finds an officer (the longest name of its "
    "ROLES, NOT_ROLES and JOINT_ROLES first, so 副總經理's 總經理 is not one; "
    "an ACTING word right before it: not the officer); the row is of a "
    "division when every place left comes right after one of DIVISION_WORDS; "
    "no place left: not of a division (counted apart); each row of a subject "
    "on its own"
)
# 第 4 點, 實作釋義「365 日規則看的是符合列」「同一檔同一個 T 只算一次」
WINDOW_DAYS = 365
WINDOW_RULE = (
    "an event: no other qualifying row (EVENT_RULE) of the same instrument "
    "announced in [d - 365 calendar days, d), d itself not in it, the rows "
    "before the segment read; the rows removed this way still block later ones"
)
SAME_T_RULE = (
    "one event per instrument and T however many rows (rows of the same d, or "
    "of days rolled to the same T)"
)
MEMBER_RULE = (
    "listed only when the instrument is in T's population "
    "(evidence_lib.universe(panel, T, MIN_LOTS))"
)
# 第 2 點: AR2's and K1's account
ORDER = (
    "not ranked: more than 20 events on T, the first 20 by "
    "sha256(<T>:<instrument_id>) (portfolio_research.tie_break); both markets "
    "in one list"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the n names taken (the first 20 by the hash, before buying) is "
    "1/n of T's account's cash; a name not bought leaves its share in cash; "
    "no event leaves the account in cash"
)
BENCHMARK = (
    "the population: the same account on the same event days buys T's whole "
    "population, 1/n each; a name not bought leaves its share in cash; no "
    "event leaves the account in cash"
)
MIN_FILL_DAYS = 60  # 第 2 點: per segment, or 無法判定
FILL_RULE = "a signal date T on which the hypothesis bought at least one name"
# 第四十二輪實作釋義 (#1411): T's account without cash does not buy that day
NO_CASH_RULE = (
    "T's account with no cash at T+1's open (its earlier positions due but "
    "unsold, their cash not back) buys nothing that day: listed as no_cash "
    "(T's names and the signal dates), not in the buys, the event days with "
    "a fill, the win rate nor the unsold share; the hypothesis and the "
    "population alike; found as the buys of cost below NO_CASH_COST, the "
    "account then run again without those days (the equity unchanged)"
)
NO_CASH_COST = 1e-12  # the equity starts at 1: below it is a float's residue
# 第 6 點: the 20th session from the OTC bars' 2007-12-03
OTC_ANCHOR = date(2007, 12, 3)
START_SESSIONS = 20
# 第 9 點: the listed parts
NEAR_DAYS = 90
LEAVE_WORDS = ("辭任", "辭職", "請辭", "解任", "退休", "離職", "卸任")
SAME_DAY_ROLES = {
    "finance": ("財務主管", "會計主管"),
    "audit": ("稽核主管",),
    "chairman": ("董事長",),
}
DELISTED_STATUSES = ("delisted", "transferred")
AU1 = "AU1"
LISTED_RULES = {
    "rows": (
        "by d's year: the ROLES rows not amendments whose T is a signal date of "
        "the segment, those with instrument_id NULL, of a division, removed by "
        "the 365-day rule (of them those whose latest qualifying row before d "
        "is fewer than NEAR_DAYS calendar days before), merged into an event "
        "of the same instrument and T; the events by T's year: in T's "
        "population or not, beyond 20, listed, filled (bought at T+1's open)"
    ),
    "same_day": (
        "the events in T's population whose instrument has a row (not an "
        "amendment) of SAME_DAY_ROLES' roles announced on one of the event's d; "
        "those with one of LEAVE_WORDS in a change_hint of the event's rows"
    ),
    "again": (
        "the bought positions whose instrument has a ROLES row (amendments and "
        "divisions too) announced from the buy session to the sale session "
        "(the segment's last for one unsold), both days in"
    ),
    "delisted": (
        "by T's year: the events in T's population whose instruments.status "
        "is delisted or transferred"
    ),
    "au1": (
        "AU1's no_news_20 (round34_research) of each listed (T, name) on every "
        "signal date s from T while the event's first d is in its window "
        "(sessions[s - 20] < d), to the segment's last signal date: the pairs "
        "checked, those with no_news_20 true (should be 0) and their events"
    ),
    "invested": ("the mean invested share and the unsold positions / the bought ones"),
    "held": (
        "--coverage-only: the names held each session of the segment, a name "
        "filled at T+1 held from T+1 to the 60th session (no delayed sale), "
        "the mean over the sessions"
    ),
    "registration": (
        "--coverage-only, rows only (no bar, to REGISTRATION_LAST): by d's "
        "year the (instrument, d) of ROLES rows not amendments, the 365-day "
        "rule on them without and with the division rule; the sums of "
        "REGISTERED's years against REGISTERED's counts"
    ),
}
CODE_REUSE_RULE = (
    "a listed name whose (exchange, symbol) has a code_reuse range of "
    "bar_exclusions.json holding T (first None: from the first bar)"
)
# 第 7 點's counts (365 日規則後、母體篩選前), 範圍第 4 項
REGISTERED = {EXPLORATION: (2008, 2019, 2533), VALIDATION: (2020, 2024, 1291)}
REGISTRATION_LAST = date(2024, 12, 31)
REGISTERED_SHARE = 0.10  # a difference above 10 % asks

# The registration (docs 第四十二輪：BC1), word for word.  ``start`` as
# ``explore_research``: ("session", anchor, n) is the n-th session counting the
# anchor (or the first session after it) as the first.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BC1": {
        "engine": PORTFOLIO,
        "direction": "事件：經理人異動",
        "label": "T 是總經理或執行長異動公告的發言日期之後第一個交易日（事業部類排除、補充更正不算、"
        "365 日內只算第一次），T 日那一份子帳戶等權買進當天的事件",
        "rule": "event_list",
        "conditions": (("ceo_change", "is", True),),
        "order": "the hash only",
        "short": SHORT_RULE,
        "weight": "1/n",
        "benchmark": "the population on the event days only",
        "window_days": WINDOW_DAYS,
        "top": 20,
        "hold": 60,
        "start": ("session", OTC_ANCHOR, START_SESSIONS),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = {
    **ex.REASONS,
    "too_few_event_days": f"有成交的事件日不足 {MIN_FILL_DAYS} 日",
}
LIMITS = {
    "BC1": "① 分不出強迫與自願、外部與內部接任（主旨分類，`change_hint` 只有主旨自己寫了字詞才有）；"
    "② 主旨分類的漏判沒有量化（清單外職稱、只寫「人事異動」、規則抓不到的代公告），不是隨機缺；"
    "③ 公告當天、隔天的反應買不到（T 是發言日期之後第一個交易日，T+1 開盤才買），量的是之後的漂移；"
    "④ 文獻的方向不一致，做多依的是績效改善與 lame duck 的反轉；"
    "⑤ 定義照摘要與索引頁，未讀全文。"
    "和前 90 個假設的關係：BC1 量的是經理人換人（治理變動）這件事本身，不是 AB2／AU1 的「近 20 日有沒有重大訊息」、"
    "AD1／AE1 的財報事件、AR2／X8 的發還現金，也不是 AL2、AM1 的內部人買賣或持股；"
    "公告後約 20 個交易日內的事件股不可能在 AU1 名單，互斥檢查只列出、不判定",
}
# The degenerate cases as the code judges them (第四十二輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BC1": "`management_changes` 只讀 `rule_version`＝`management_change_v2`、`announced_date` 到該段最後一天的列；"
    "事件是 `role` 為 `總經理` 或 `執行長`、`amendment` 是 false、`instrument_id` 不是 NULL、不是事業部類的列；"
    "d＝`announced_date`，T 是 d 之後第一個全市場交易日（數 `Panel.sessions`，d 是週末、休市也一樣），"
    "只用 `announced_date` < T 的列，發言時間不論盤前、盤中、盤後都在 T+1 開盤買；"
    "事業部類：主旨去空白後，這一列的職稱照分類程式找到的每個位置（先比最長的名稱，`副總經理` 等 `NOT_ROLES` 裡的不算，"
    "前面緊接代理、暫代、代的不算）都緊接在事業部、事業群、事業處、事業本部、事業單位、營運中心、分公司、區之後才排除，"
    "一個位置都沒有時照算（另列）；同一則的另一列各自判斷；"
    "同一檔在 [d − 365, d) 內有別的符合列時不算（不含 d 當天；可以看段前的列；被這條去掉的列照樣擋之後的列）；"
    "同一檔同一個 T 有幾則都只算一次；T 日不在母體內（停牌、沒有日線）的不進名單、不順延；"
    "被 `instrument_id` NULL、事業部類、365 日規則、不在母體去掉的分開記；"
    "事件超過 20 檔時以雜湊取前 20 名，沒有事件的日子那份子帳戶留現金；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BC1_survivor": "- 存活者偏差（BC1）：小。`management_changes` 含 #1277 補的下市與轉板股（之後下市的 `stock` 243 家、"
    "`ipo` 22 家，轉板 88 家），`instrument_id` NULL 0 列；轉板股的舊段在舊交易所標的，新交易所那列的日期早於它的日線，不在母體。"
    "資料限制：主旨分類（`management_change_v2`），沒有新舊任者、原因與生效日，強迫與自願分不出來。依年的檔次見 `BC1/summary.md` 的「依年的下市、轉板股」",
    "rows": "依年列 `總經理`／`執行長` 不是補充更正的列數（依發言日期 d 的年，只數 T 落在該段訊號日的列）、"
    "`instrument_id` 是 NULL、事業部類排除、被 365 日規則去掉（其中和同一檔前一個符合列相隔不到 90 個日曆日的）、"
    "併進同一檔同一個 T 的列；事件（同一檔同一個 T）依 T 的年列 T 在母體內與不在母體、超過 20 檔沒取到、進名單、"
    "有成交（T+1 開盤買到）的檔次。只列出、不判定",
    "same_day": "母體內的事件裡，同一檔在事件的發言日期 d 也有財務主管或會計主管、稽核主管、董事長（不是補充更正）的列的件數，"
    "與事件的列裡 `change_hint` 有辭任、辭職、請辭、解任、退休、離職、卸任之一的件數。只列出、不判定",
    "again": "買到的部位中，持有期間（買進那天到賣出那天，期末未賣的到段末，兩端都算）同一檔又有 `總經理`／`執行長` 列"
    "（含補充更正與事業部類）的檔次。只列出、不判定",
    "delisted": "依年（T 的年）列母體內的事件裡 `instruments.status` 是 `delisted`／`transferred` 的檔次。只列出、不判定",
    "BC1_AU1": "和 AU1 名單互斥的檢查：名單裡每個（T, 檔），從 T 起每個訊號日 s 只要事件的發言日期 d 還在 AU1 的窗口內"
    "（`sessions[s − 20]` < d），就用 AU1 的 `no_news_20`（`round34_research`）判一次，到該段最後一個訊號日為止；"
    "列判過的（T, 檔, s）數、其中 `no_news_20` 成立的數（應為 0）與它們的事件數。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數），同 K1 第 8 點。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "announced", "times",
               "roles", "rows", "events", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "coverage", "same_day", "flagged", "au1", "fill_days",
                 "held", "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


@cache
def officers():
    """``worker.management_changes`` (the classifier's names; imported when
    used, as ``round17_research`` imports ``worker.sources``)."""

    from worker import management_changes

    return management_changes


def classifier() -> dict[str, Any]:
    """The classifier's values the division rule reads (DIVISION_RULE)."""

    mc = officers()
    return {
        "roles": list(mc.ROLES),
        "not_roles": list(mc.NOT_ROLES),
        "joint_roles": sorted(mc.JOINT_ROLES),
        "acting": list(mc.ACTING),
        "space": mc._SPACE.pattern,
    }


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "ceo_change": {
                "table": [CHANGE_TABLE, RULE_VERSION],
                "fields": list(FIELDS),
                "roles": list(ROLES),
                "event_day": EVENT_DAY_RULE,
                "known": KNOWN_RULE,
                "event": EVENT_RULE,
                "division": [list(DIVISION_WORDS), DIVISION_RULE, classifier()],
                "window": [WINDOW_DAYS, WINDOW_RULE],
                "same_t": SAME_T_RULE,
                "members": MEMBER_RULE,
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                "min_fill_days": MIN_FILL_DAYS,
                "fill": FILL_RULE,
                "no_cash": [NO_CASH_RULE, NO_CASH_COST],
                # AR2's and K1's account and their tools (segment_window,
                # fill_days; _fillable), the population and explore_judge
                "k1": [r14.VERSION, r14.definitions_sha256()],
                "ar2": [r33.VERSION, r33.definitions_sha256()],
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [OTC_ANCHOR, START_SESSIONS, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "near_days": NEAR_DAYS,
                "leave_words": list(LEAVE_WORDS),
                "same_day_roles": SAME_DAY_ROLES,
                "delisted": list(DELISTED_STATUSES),
                "code_reuse": CODE_REUSE_RULE,
                "registered": [REGISTERED, REGISTRATION_LAST, REGISTERED_SHARE],
                # AU1's no_news_20 and the code reuse with their tool
                AU1: [r34.HYPOTHESES[AU1], r34.VERSION, r34.definitions_sha256()],
                "au1_window": r34.NEWS_SESSIONS,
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
    """Hash of every fixed number the verdicts depend on (the table, rule
    version and fields, the time a row is known, T, the event, the division
    rule with the classifier's names, the 365-day window, one event per
    instrument and T, the population, N, K, the weights, the benchmark and
    the floor of event days with a fill, the account without cash, the start and the bar exclusions,
    the listed parts with AU1's tool, the segments, the costs, the limits,
    the adjustment).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Change:
    """One ``management_changes`` row (第 4 點)."""

    instrument_id: int | None
    day: date  # announced_date, d
    time: str | None  # announced_time, HH:MM:SS
    role: str
    hint: str | None  # change_hint
    amendment: bool
    title: str


has_table = r33.has_table


def changes_of(rows: Iterator[tuple]) -> list[Change]:
    return [
        Change(
            None if iid is None else int(iid),
            day if isinstance(day, date) else date.fromisoformat(str(day)[:10]),
            None if at is None else str(at),
            str(role),
            hint,
            bool(amendment),
            title or "",
        )
        for iid, day, at, role, hint, amendment, title in rows
    ]


def load_changes(db: Path, end: date, start: date | None = None) -> list[Change]:
    """Every row of the rule version announced on or before ``end`` (from
    ``start`` when given), by date; every role and the NULL instruments kept
    (the listed counts)."""

    if not has_table(db, CHANGE_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        query = (
            "select instrument_id, announced_date, announced_time, role, "
            f"change_hint, amendment, title from {CHANGE_TABLE} "
            "where rule_version = ? and announced_date <= ?"
        )
        params: list[Any] = [RULE_VERSION, end.isoformat()]
        if start is not None:
            query += " and announced_date >= ?"
            params.append(start.isoformat())
        return changes_of(
            con.execute(
                query + " order by announced_date, announced_time, instrument_id, role",
                params,
            )
        )
    finally:
        con.close()


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the MOPS list
    AU1's ``no_news_20`` reads), the management changes and the statuses.
    One panel."""

    base: ex.Context
    changes: list[Change] = field(default_factory=list)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    news: dict[int, list[date]] | None = None  # round20_research.news_days' cache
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


@contextmanager
def reduction_adjusted() -> Iterator[None]:
    """evidence.md 開頭「還原」 (``ADJUST_RULE``): while
    ``explore_research.load_context`` runs, its
    ``portfolio_research.load_market`` is called with
    ``capital_reduction=CAPITAL_REDUCTION``; put back after, so the tools
    round 42 imports keep their own panel (as ``round41_research``)."""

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
    """The panel (adjusted for the capital reduction and par value change
    stops, ``reduction_adjusted``) with the MOPS list, the management changes
    and the statuses to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    changes = load_changes(db, end)
    statuses = r15.load_statuses(db)
    return Context(
        base,
        changes,
        statuses,
        tables={CHANGE_TABLE: has_table(db, CHANGE_TABLE)},
        load_seconds={"panel": panel_seconds, "changes": time.monotonic() - t0},
    )


# --- BC1: the events --------------------------------------------------------------


@cache
def _names() -> re.Pattern:
    """The classifier's officer names, the longest first (as
    ``worker.management_changes._NAMES``)."""

    mc = officers()
    names = {*mc.ROLES, *mc.NOT_ROLES, *mc.JOINT_ROLES}
    return re.compile(
        "|".join(re.escape(name) for name in sorted(names, key=lambda n: (-len(n), n)))
    )


def role_places(title: str, role: str) -> list[int]:
    """實作釋義「事業部類的比對」: where ``role`` is an officer in the title
    without whitespace (not inside a longer name, not after an ACTING word)."""

    mc = officers()
    text = mc.normalised(title)
    return [
        found.start()
        for found in _names().finditer(text)
        if found.group() == role and not text.endswith(mc.ACTING, 0, found.start())
    ]


def division(change: Change) -> bool | None:
    """``DIVISION_RULE``: True when every place of the row's role comes right
    after a division word; None when no place is left (counted apart, not of
    a division)."""

    places = role_places(change.title, change.role)
    if not places:
        return None
    text = officers().normalised(change.title)
    return all(text.endswith(DIVISION_WORDS, 0, place) for place in places)


def event_index(sessions: list[date], day: date) -> int | None:
    """第 3 點 (方案 A): T's index, the first session after d."""

    at = bisect_right(sessions, day)
    return at if at < len(sessions) else None


@dataclass
class Event:
    """One instrument on one T (第 4 點): its rows."""

    instrument_id: int
    at: int
    rows: list[Change] = field(default_factory=list)

    @property
    def days(self) -> list[date]:
        return sorted({row.day for row in self.rows})


@dataclass
class Fate:
    """What became of one ROLES row (第 9 點)."""

    day: date
    at: int | None
    fate: str  # null, division, window, no_session, same_t, event
    near: bool = False  # window: the latest qualifying row < NEAR_DAYS before
    no_place: bool = False  # the role has no place left in the title


@dataclass
class Events:
    """The events by T's index and the rows' fates."""

    by_at: dict[int, dict[int, Event]] = field(default_factory=dict)
    fates: list[Fate] = field(default_factory=list)


def ceo_events(changes: list[Change], sessions: list[date]) -> Events:
    """第 3～4 點 on every row: the ROLES rows not amendments, NULL rows
    dropped, the division rule, the 365-day window [d − 365, d) on the
    instrument's other qualifying rows, T and one event per instrument and
    T."""

    rows = [row for row in changes if row.role in ROLES and not row.amendment]
    flags = {id(row): division(row) for row in rows if row.instrument_id is not None}
    days: dict[int, list[date]] = defaultdict(list)
    for row in rows:
        if row.instrument_id is not None and not flags[id(row)]:
            days[row.instrument_id].append(row.day)
    for values in days.values():
        values.sort()
    out = Events()
    for row in rows:
        at = event_index(sessions, row.day)
        if row.instrument_id is None:
            out.fates.append(Fate(row.day, at, "null"))
            continue
        flag = flags[id(row)]
        if flag:
            out.fates.append(Fate(row.day, at, "division"))
            continue
        no_place = flag is None
        mine = days[row.instrument_id]
        lo = bisect_left(mine, row.day - timedelta(days=WINDOW_DAYS))
        hi = bisect_left(mine, row.day)
        if hi > lo:
            near = (row.day - mine[hi - 1]).days < NEAR_DAYS
            out.fates.append(Fate(row.day, at, "window", near, no_place))
            continue
        if at is None:
            out.fates.append(Fate(row.day, at, "no_session", no_place=no_place))
            continue
        on = out.by_at.setdefault(at, {})
        event = on.get(row.instrument_id)
        if event is None:
            on[row.instrument_id] = Event(row.instrument_id, at, [row])
            out.fates.append(Fate(row.day, at, "event", no_place=no_place))
        else:
            event.rows.append(row)
            out.fates.append(Fate(row.day, at, "same_t", no_place=no_place))
    return out


def role_days(changes: list[Change]) -> dict[str, set[tuple[int, date]]]:
    """第 9 點: (instrument, d) with a row (not an amendment) of each group of
    SAME_DAY_ROLES."""

    out: dict[str, set[tuple[int, date]]] = {key: set() for key in SAME_DAY_ROLES}
    for row in changes:
        if row.amendment or row.instrument_id is None:
            continue
        for key, roles in SAME_DAY_ROLES.items():
            if row.role in roles:
                out[key].add((row.instrument_id, row.day))
    return out


def announcement_days(changes: list[Change]) -> dict[int, list[date]]:
    """第 9 點: each instrument's ROLES days, amendments and divisions too."""

    out: dict[int, set[date]] = defaultdict(set)
    for row in changes:
        if row.role in ROLES and row.instrument_id is not None:
            out[row.instrument_id].add(row.day)
    return {key: sorted(values) for key, values in out.items()}


def left(event: Event) -> bool:
    """第 9 點: a change_hint of the event's rows holds one of LEAVE_WORDS."""

    return any(
        row.hint is not None and any(word in row.hint for word in LEAVE_WORDS)
        for row in event.rows
    )


segment_window = r14.segment_window
fill_days = r14.fill_days
no_news_20 = r34.no_news_20
code_reuse_ranges = r34.code_reuse_ranges
reused = r34.reused
_fillable = r33._fillable
_window_facts = r5._window_facts


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)  # by year
    same_day: Counter = field(default_factory=Counter)
    signal_days: int = 0
    event_days: int = 0  # signal dates with a list
    fill_days: int = 0  # signal dates with a name tradable at T+1's open
    filled: dict[int, int] = field(default_factory=dict)  # buy session -> names
    au1: Counter = field(default_factory=Counter)
    flagged: dict[str, int] = field(
        default_factory=lambda: {"null": 0, "code_reuse": 0}
    )


def _year(coverage: dict[str, Any], key: str) -> Counter:
    return coverage.setdefault(key, Counter())


def au1_check(
    ctx: Context, names: list[int], first_day: dict[int, date], at: int, last: int
) -> Counter:
    """第 9 點 (``LISTED_RULES["au1"]``): AU1's no_news_20 of the listed names
    on the signal dates s ≥ T whose window still holds the event's d."""

    sessions = ctx.panel.sessions
    out: Counter = Counter()
    for iid in names:
        d = first_day[iid]
        hit = False
        s = at
        while s <= last - 1 and (
            s < r34.NEWS_SESSIONS or sessions[s - r34.NEWS_SESSIONS] < d
        ):
            out["checked"] += 1
            if no_news_20(ctx, iid, s):
                out["no_news"] += 1
                hit = True
            s += 1
        out["events"] += hit
    return out


def plan_bc1(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows=True
) -> Plan:
    """BC1 第 2～4 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    events of T in T's population, at most 20 by the hash; the population
    bought on those dates only; the listed parts (第 9 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    t0 = time.perf_counter()
    events = ceo_events(ctx.changes, sessions)
    same_days = role_days(ctx.changes)
    ranges = code_reuse_ranges()
    ctx.seconds["events"] += time.perf_counter() - t0
    for fate in events.fates:
        if fate.at is None or not first - 1 <= fate.at <= last - 1:
            continue
        year = _year(out.coverage, str(fate.day.year))
        year["rows"] += 1
        year[fate.fate] += 1
        year["matched"] += fate.fate != "null"
        year["near"] += fate.near
        year["no_place"] += fate.no_place
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        on = events.by_at.get(at)
        if not on:
            continue
        day = sessions[at]
        key = str(day.year)
        year = _year(out.coverage, key)
        t0 = time.perf_counter()
        members = {
            item.instrument_id for item, _k in lib.universe(panel, day, MIN_LOTS)
        }
        found = [event for iid, event in on.items() if iid in members]
        year["events"] += len(on)
        year["outside"] += len(on) - len(found)
        year["members"] += len(found)
        for event in found:
            for group, pairs in same_days.items():
                out.same_day[group] += any(
                    (event.instrument_id, d) in pairs for d in event.days
                )
            out.same_day["leave"] += left(event)
            out.same_day["events"] += 1
            if ctx.statuses.get(event.instrument_id) in DELISTED_STATUSES:
                year["delisted"] += 1
        found.sort(key=lambda event: pr.tie_break(day, event.instrument_id))
        chosen = found[:top]
        year["capped"] += len(found) - len(chosen)
        year["listed"] += len(chosen)
        ctx.seconds["events"] += time.perf_counter() - t0
        if not chosen:
            continue
        out.event_days += 1
        year["event_days"] += 1
        names = [event.instrument_id for event in chosen]
        filled = _fillable(ctx, names, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        if filled:
            out.filled[at + 1] = len(filled)
        out.flagged["code_reuse"] += sum(reused(ctx, ranges, iid, day) for iid in names)
        t0 = time.perf_counter()
        out.au1.update(
            au1_check(
                ctx, names, {e.instrument_id: e.days[0] for e in chosen}, at, last
            )
        )
        ctx.seconds["au1"] += time.perf_counter() - t0
        if not keep_rows:
            continue
        out.picks[at + 1] = names
        out.population[at + 1] = sorted(members)
        for place, event in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(event.instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "announced": " ".join(d.isoformat() for d in event.days),
                    "times": " ".join(row.time or "" for row in event.rows),
                    "roles": " ".join(row.role for row in event.rows),
                    "rows": len(event.rows),
                    "events": len(found),
                    "tie": pr.tie_break(day, event.instrument_id)[:12],
                }
            )
    out.coverage = {year: dict(row) for year, row in sorted(out.coverage.items())}
    return out


def held_estimate(filled: dict[int, int], first: int, last: int, hold: int) -> dict:
    """``LISTED_RULES["held"]``: the names held each session, a fill held
    ``hold`` sessions from its buy session."""

    days = last - first + 1
    if days <= 0:
        return {"days": 0, "mean": None, "max": None}
    change = [0] * (days + 1)
    for bought, count in filled.items():
        lo = bought - first
        hi = min(lo + hold, days)
        if 0 <= lo < days:
            change[lo] += count
            change[hi] -= count
    held, values = 0, []
    for k in range(days):
        held += change[k]
        values.append(held)
    return {"days": days, "mean": statistics.fmean(values), "max": max(values)}


def again_parts(ctx: Context, positions: list[pr.Position], last: int) -> dict:
    """第 9 點: the bought positions whose instrument has another ROLES row
    while held."""

    sessions = ctx.panel.sessions
    days_of = announcement_days(ctx.changes)
    out = Counter()
    for position in positions:
        begin = sessions[position.bought]
        end = sessions[position.sold if position.sold is not None else last]
        days = days_of.get(position.instrument_id, [])
        lo = bisect_left(days, begin)
        out["again"] += lo < len(days) and days[lo] <= end
    out["bought"] = len(positions)
    return dict(out)


def questions(
    result: dict[str, Any], sessions: list[date], first: int, end: date
) -> dict[str, Any]:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration (the registration's counts are checked in
    ``registration_counts``).  A year counts when its signal dates are all in
    the segment (the segment's first signal date is no later than the year's
    first session and the segment ends on or after December 31); a year
    without a row is 0.  The partial years at the ends are listed apart."""

    coverage = result.get("coverage") or {}
    fills = (result.get("fill_days") or {}).get("days", 0)
    flagged = result.get("flagged") or {}
    start = sessions[first - 1]
    opening = {}
    for day in sessions:
        opening.setdefault(day.year, day)
    whole, partial = [], {}
    for year in range(start.year, end.year + 1):
        events = (coverage.get(str(year)) or {}).get("events", 0)
        if start <= opening.get(year, date(year, 1, 1)) and date(year, 12, 31) <= end:
            whole.append((str(year), events))
        else:
            partial[str(year)] = events
    return {
        "few_fill_days": fills < MIN_FILL_DAYS,
        "flagged": sum(flagged.values()),
        "zero_years": [year for year, events in whole if events == 0],
        "partial_years": partial,
        "no_place": sum(row.get("no_place", 0) for row in coverage.values()),
    }


def registration_counts(db: Path) -> dict[str, Any]:
    """``LISTED_RULES["registration"]``: rows only (no bar), the 365-day rule
    on (instrument, d) without and with the division rule, by d's year."""

    changes = [
        row
        for row in load_changes(db, REGISTRATION_LAST)
        if row.role in ROLES and not row.amendment and row.instrument_id is not None
    ]
    pairs: dict[tuple[int, date], bool] = {}
    for row in changes:
        key = (row.instrument_id, row.day)
        pairs[key] = pairs.get(key, False) or not division(row)
    years: dict[str, Counter] = {}

    def kept(qualified: dict[int, list[date]], iid: int, day: date) -> bool:
        mine = qualified.get(iid, [])
        lo = bisect_left(mine, day - timedelta(days=WINDOW_DAYS))
        return bisect_left(mine, day) == lo

    every: dict[int, list[date]] = defaultdict(list)
    qualified: dict[int, list[date]] = defaultdict(list)
    for (iid, day), ok in sorted(pairs.items(), key=lambda item: item[0][1]):
        every[iid].append(day)
        if ok:
            qualified[iid].append(day)
    for (iid, day), ok in pairs.items():
        year = years.setdefault(str(day.year), Counter())
        year["pairs"] += 1
        year["division"] += not ok
        year["kept_all"] += kept(every, iid, day)
        year["kept"] += ok and kept(qualified, iid, day)
    out: dict[str, Any] = {
        "years": {key: dict(row) for key, row in sorted(years.items())}
    }
    for segment, (lo, hi, registered) in REGISTERED.items():
        rows = [row for key, row in years.items() if lo <= int(key) <= hi]
        kept_all = sum(row["kept_all"] for row in rows)
        kept_ = sum(row["kept"] for row in rows)
        out[segment] = {
            "years": [lo, hi],
            "registered": registered,
            "kept_all": kept_all,
            "kept": kept_,
            "share": kept_ / registered - 1 if registered else None,
            "ask": registered == 0 or abs(kept_ / registered - 1) > REGISTERED_SHARE,
        }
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
    """(the hypothesis, the population): 1/n of T's account on its event
    days (the picks are at most 20 already, top None), the population on the
    same days; K = hold."""

    hold = HYPOTHESES[name]["hold"]
    mine = simulate_with_cash(planned.picks, ctx.quote, first, last, hold)
    population = simulate_with_cash(planned.population, ctx.quote, first, last, hold)
    return mine, population


def simulate_with_cash(
    picks: dict[int, list[int]],
    quote: Callable[[int, int], pr.Quote | None],
    first: int,
    last: int,
    hold: int,
) -> pr.Simulation:
    """``portfolio_research.simulate`` (top None) under NO_CASH_RULE: a day
    whose buys cost nothing (T's account has no cash) is taken out of the
    picks and the account run again; such a buy has no units, so the cash
    and the equity are the same.  ``counts["no_cash"]`` are those days'
    names, ``counts["no_cash_days"]`` the days."""

    simulation = pr.simulate(picks, quote, first, last, hold, None)
    empty = {p.bought for p in simulation.positions if p.cost < NO_CASH_COST}
    if not empty:
        return simulation
    kept = {s: names for s, names in picks.items() if s not in empty}
    simulation = pr.simulate(kept, quote, first, last, hold, None)
    simulation.counts["no_cash"] = sum(len(picks[s]) for s in empty)
    simulation.counts["no_cash_days"] = len(empty)
    return simulation


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BC1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bc1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result["coverage"] = planned.coverage
    result["same_day"] = dict(planned.same_day)
    result["flagged"] = planned.flagged
    result["au1"] = {k: planned.au1.get(k, 0) for k in ("checked", "no_news", "events")}
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = {"days": planned.fill_days, "min_days": MIN_FILL_DAYS}
        result["held"] = held_estimate(planned.filled, first, last, spec["hold"])
        result["questions"] = questions(result, sessions, first, SEGMENTS[segment][1])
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
    result["counts"] = {name: dict(mine.counts), POPULATION: dict(population.counts)}
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    result["again"] = again_parts(ctx, mine.positions, last)
    filled = fill_days(mine)
    result["fill_days"] = {"days": filled, "min_days": MIN_FILL_DAYS}
    if segment != USED:
        result["min_t"] = min_t
        result["verdict"] = ex.explore_judge(
            segment, days, True, excess[POPULATION], absolute, min_t
        )
        if filled < MIN_FILL_DAYS:
            result["verdict"] = ex.UNDECIDED
            result["reason"] = "too_few_event_days"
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
_excess_line = r15._excess_line


def _threshold_line(segment: str, min_t: float) -> str:
    return (
        f"- 門檻：超額日均 > 0 且 t ≥ {threshold(min_t)}，且絕對報酬日均 > 0；"
        f"段長下限 {MIN_SEGMENT_DAYS.get(segment, '—')} 日；研究 DB 要有段內已下市公司；"
        f"另要有成交的事件日至少 {MIN_FILL_DAYS} 日（不足記「無法判定」）。"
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
        f"- 段落（第 7 點，共同的分段）：探索段 {date(2007, 12, 28)}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）"
    )


def coverage_lines(coverage: dict[str, Any]) -> list[str]:
    """第 9 點's counts by year."""

    head = ["年", "列數", "`instrument_id` 是 NULL", "事業部類排除", "被 365 日規則去掉",
                     "其中相隔不到 90 日", "併進同一個 T", "職稱找不到位置（照算）", "事件（同一檔同一個 T）",
                     "T 不在母體", "T 在母體內", "超過 20 檔沒取到", "進名單", "有成交的檔次",
                     "有名單的事件日", "有成交的事件日", "母體內的下市、轉板股"]  # fmt: skip
    keys = ("rows", "null", "division", "window", "near", "same_t", "no_place",
                        "events", "outside", "members", "capped", "listed", "filled",
                        "event_days", "fill_days", "delisted")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    total = Counter()
    for year, row in sorted(coverage.items()):
        total.update(row)
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def same_day_line(same_day: dict[str, int]) -> str:
    return (
        f"母體內的事件 {same_day.get('events', 0):,} 件：同一天也有財務或會計主管 "
        f"{same_day.get('finance', 0):,} 件、稽核主管 {same_day.get('audit', 0):,} 件、"
        f"董事長 {same_day.get('chairman', 0):,} 件；有離職類 `change_hint` "
        f"{same_day.get('leave', 0):,} 件。"
    )


def au1_line(au1: dict[str, int]) -> str:
    return (
        f"判過的（T, 檔, s）{au1.get('checked', 0):,} 個，`no_news_20` 成立 "
        f"{au1.get('no_news', 0):,} 個（應為 0），涉及 {au1.get('events', 0):,} 件事件。"
    )


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 9 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    if result.get("same_day") is not None:
        lines += [
            f"## 同一天的其他職稱與離職字詞（{name} 第 9 點）",
            "",
            OVERLAP_NOTE["same_day"] + "。",
            "",
            same_day_line(result["same_day"]),
            "",
        ]
    if result.get("au1") is not None:
        lines += [
            f"## 和 AU1 名單互斥的檢查（{name} 第 9 點）",
            "",
            OVERLAP_NOTE["BC1_AU1"] + "。",
            "",
            au1_line(result["au1"]),
            "",
        ]
    if result.get("coverage"):
        lines += [
            f"## 依年的檔次（{name} 第 9 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["rows"] + "。",
            "",
            "依年的下市、轉板股：" + OVERLAP_NOTE["delisted"] + "。",
            "",
            *coverage_lines(result["coverage"]),
            "",
        ]
    return lines


def _head_lines(
    result: dict[str, Any], header: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    name = result["hypothesis"]
    segment = SEGMENT_NAMES[result["segment"]]
    window = result["window"] or {}
    verdict = result["verdict"] or "只列出、不判定"
    fills = result.get("fill_days") or {}
    lines = [
        f"# {name} {segment}（{TOOL} 第 {VERSION} 版，#{DESIGN}）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE[f"{name}_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；每天最多 {spec['top']} 檔、"
        f"K＝{spec['hold']}（持有 {spec['hold']} 日）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日",
        f"- 有成交的事件日：{fills.get('days', '—')}（下限 {MIN_FILL_DAYS}，不足記「無法判定」）",
        _segment_line(),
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
        counts = result["counts"][name]
        again = result.get("again") or {}
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            no_cash_line(name, result["counts"]) + "。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 9 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
            f"## 持有期間又有總經理或執行長公告（{name} 第 9 點）",
            "",
            OVERLAP_NOTE["again"] + "。",
            "",
            f"買到的部位 {again.get('bought', 0):,} 筆，持有期間又有公告 "
            f"{again.get('again', 0):,} 檔次。",
            "",
        ]
    lines += listed_lines(name, result)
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


def no_cash_line(name: str, counts: dict[str, dict[str, int]]) -> str:
    """NO_CASH_RULE's listed counts of the hypothesis and the population."""

    def one(c: dict[str, int]) -> str:
        return f"{c.get('no_cash', 0):,} 檔次（{c.get('no_cash_days', 0):,} 個訊號日）"

    return (
        "子帳戶沒有現金不買（第四十二輪實作釋義，不算進買進、有成交的事件日、勝率與"
        f"期末未賣）：{name} {one(counts[name])}、母體 {one(counts[POPULATION])}"
    )


def _row(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's row: the engine's excess and the listed parts."""

    row = {"engine": result["engine"], **r5._row(result)}
    for key in ("fill_days", "again", "same_day", "au1"):
        if result.get(key) is not None:
            row[key] = result[key]
    if "counts" in result:
        row["no_cash"] = {
            key: {k: counts.get(k, 0) for k in ("no_cash", "no_cash_days")}
            for key, counts in result["counts"].items()
        }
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
        OVERLAP_NOTE["BC1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十二輪：BC1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BC1 是事件名單＋K 份子帳戶（AR2、K1 的帳戶，`portfolio_research.simulate`，K＝60）；"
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
        fills = row.get("fill_days")
        if fills:
            listed.append(
                f"- {name} 有成交的事件日 {fills['days']:,}（下限 {fills['min_days']}）"
            )
        again = row.get("again")
        if again:
            listed.append(
                f"- {name} 持有期間又有總經理或執行長公告 {again.get('again', 0):,} 檔次"
                f"（買到的部位 {again.get('bought', 0):,} 筆）"
            )
        no_cash = row.get("no_cash")
        if no_cash:
            listed.append("- " + no_cash_line(name, no_cash))
        if row.get("same_day") is not None:
            listed.append(f"- {name}：" + same_day_line(row["same_day"]))
        if row.get("au1") is not None:
            listed.append(f"- {name} 和 AU1 名單互斥的檢查：" + au1_line(row["au1"]))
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
    "- 只數列、事件、日期與成交；不跑模擬、不算報酬",
    f"- BC1：{DEGENERATE['BC1']}",
    "- 依年的檔次（第 9 點）：" + OVERLAP_NOTE["rows"],
    "- 同一天的其他職稱與離職字詞（第 9 點）：" + OVERLAP_NOTE["same_day"],
    "- 和 AU1 名單互斥的檢查（第 9 點）：" + OVERLAP_NOTE["BC1_AU1"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 每天平均持有檔數是估計：T+1 有成交的每一檔都持有 60 個交易日（買進那天算第 1 天，不計跌停、停牌的順延），"
    "每個有淨值的交易日數一次再平均",
    "- 和登記段第 7 點的對照只讀 `management_changes`（不讀日線，讀到 2024-12-31，和登記時的年份範圍相同）："
    "依發言日期 d 的年數（標的, d），365 日規則照登記時的算法（不排除事業部類）與照本工具（排除事業部類）各算一次",
)


def registration_lines(reg: dict[str, Any]) -> list[str]:
    lines = [
        "| d 的年 | （標的, d） | 事業部類（整組都排除） | 365 日規則後（不排除事業部類，登記的算法） "
        "| 365 日規則後（排除事業部類，本工具） |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for year, row in reg.get("years", {}).items():
        lines.append(
            f"| {year} | {row.get('pairs', 0):,} | {row.get('division', 0):,} "
            f"| {row.get('kept_all', 0):,} | {row.get('kept', 0):,} |"
        )
    lines.append("")
    for segment in (EXPLORATION, VALIDATION):
        part = reg.get(segment)
        if not part:
            continue
        lo, hi = part["years"]
        lines.append(
            f"- {SEGMENT_NAMES[segment]}（{lo}～{hi} 年）：登記段第 7 點 {part['registered']:,} 件；"
            f"登記的算法 {part['kept_all']:,} 件；本工具 {part['kept']:,} 件"
            f"（和登記段差 {_pct(part['share'], 1)}，{'超過' if part['ask'] else '不超過'} 10%）"
        )
    return lines


def question_lines(segments: dict[str, Any], reg: dict[str, Any]) -> list[str]:
    lines = []
    for segment, part in segments.items():
        for name, row in part["hypotheses"].items():
            q = row.get("questions") or {}
            fills = (row.get("fill_days") or {}).get("days", 0)
            lines += [
                f"- {SEGMENT_NAMES[segment]} {name} 有成交的事件日 {fills:,}"
                f"（{'不到' if q.get('few_fill_days') else '不少於'} {MIN_FILL_DAYS}）",
                f"- {SEGMENT_NAMES[segment]} {name} 名單裡 `instrument_id` 是 NULL 或代號重用的列 "
                f"{q.get('flagged', 0):,}（應為 0）",
                f"- {SEGMENT_NAMES[segment]} {name} 365 日規則後的事件是 0 件的年（訊號日整年在段內的年）："
                + ("、".join(q.get("zero_years") or []) or "沒有"),
                f"- {SEGMENT_NAMES[segment]} {name} 段頭段尾的殘年（只列出）："
                + (
                    "、".join(
                        f"{year} 年 {events:,} 件"
                        for year, events in (q.get("partial_years") or {}).items()
                    )
                    or "沒有"
                ),
                f"- {SEGMENT_NAMES[segment]} {name} 職稱找不到位置的列 "
                f"{q.get('no_place', 0):,}（應為 0）",
            ]
    for segment in (EXPLORATION, VALIDATION):
        part = reg.get(segment) or {}
        if part:
            lines.append(
                f"- {SEGMENT_NAMES[segment]}和登記段第 7 點的件數差超過 10%："
                + ("是" if part["ask"] else "否")
            )
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    reg = body.get("registration") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BC1 資料覆蓋（探索段與驗證段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（和登記段的對照 "
        f"{body.get('registration_seconds', 0):.1f} 秒），峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB；兩段各自載入（同一時間只留一份 panel）",
        _segment_line(),
        *COVERAGE_NOTES,
        "",
        "## 探索段前先提問的情況（#1401 範圍第 4 項）",
        "",
        *question_lines(body["segments"], reg),
        "",
        "## 和登記段第 7 點的對照",
        "",
        *registration_lines(reg),
        "",
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、`management_changes` 與標的狀態 "
            f"{load_seconds.get('changes', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根。",
            "",
            "### 還原的減資停止買賣",
            "",
            "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
            "同 `round39_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
            "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
            "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
            "",
            *r37.reduction_lines(part.get("reductions") or {}),
            "",
            "### 耗時",
            "",
            *seconds_lines(part),
            "",
            "`events` 是事件、母體與名單（含 T+1 能不能買），`au1` 是和 AU1 名單互斥的檢查。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window = row["window"] or {}
            held = row.get("held") or {}
            fills = row.get("fill_days") or {}
            lines += [
                f"### {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
                "",
                f"有名單的事件日 {window.get('event_days', 0):,}、有成交的事件日 {fills.get('days', 0):,}"
                f"（下限 {MIN_FILL_DAYS}）；每天平均持有檔數（估計）{lib.num(held.get('mean'), 1)}、"
                f"最多 {held.get('max', '—')}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        f"探索段或驗證段有成交的事件日 < {MIN_FILL_DAYS}、名單裡有 `instrument_id` 是 NULL 或代號重用的列、"
        "職稱找不到位置的列不是 0、段內某一年（訊號日整年在段內的年，段頭段尾的殘年只列出）365 日規則後的事件是 0 件，"
        "或和登記段第 7 點的件數差超過 10% 時，先在工具單提問、不跑探索段。",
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
    """``--coverage-only``: counts of the exploration and the validation, no
    return; each segment loaded to its own last day, one panel at a time;
    the registration's counts from the rows only."""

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
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    t0 = time.monotonic()
    registration = registration_counts(db)
    body = {
        **public(header),
        "coverage_only": True,
        "tables": tables,
        "segments": segments,
        "registration": registration,
        "registration_seconds": time.monotonic() - t0,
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
        report["hypotheses"][name] = {
            **_row(result),
            "coverage": result.get("coverage"),
        }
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
    """The exploration and the validation need ``management_changes``
    (without it there is no event)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十二輪「需要的資料」)"
        for name in (CHANGE_TABLE,)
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
        help="exploration only: counts of rows, events, dates and fills of the "
        "exploration and the validation and the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BC1; each runs "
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
