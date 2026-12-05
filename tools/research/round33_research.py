"""Round 33 of the new-strategy exploration: AR2 (#1287).

docs/spec/evidence.md 第三十三輪：AR2 and 第三十三輪實作釋義: the hypothesis
was registered (commit ``3f420ebe``, #1281, decision 7435976239) before anyone
ran a tool on the backfilled history.  Nothing here is a command-line option:
a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round32_research``: their ``definitions_sha256``
hash the whole table, so adding it would make the validation refuse the
exploration reports already run.  AR2 is an event list on K accounts, K1's
(``portfolio_research.simulate``, ``round14_research.segment_window`` and
``fill_days``); the population, the loading (``explore_research.load_context``),
``explore_judge``, the gate, the ledgers and the ledger's write check are
imported.  A1's list (第 9 點 ⑤) is ``round18_research.a1_names``
(``round17_research`` 第 1 版的 ``HYPOTHESES["A1"]``) on A1's latest event day
on or before T (``round28_al2_research.a1_days``／``a1_list``), its share
``round10_research.overlap_share``.  New here are only the reading of
``corporate_decisions``, the events (第 3～5 點) and the listed parts (第 9
點).

Each signal date T (after its close, only T's data and before):

- AR2: the instruments with a ``capital_reduction_cash`` board decision whose
  event day is T, none other in the 365 calendar days before its announcement
  day, in T's population; at most 20 by the hash, 1/n of T's account each,
  held 60 sessions (K = 60).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.431 (83 hypotheses) on the validation; a segment
with fewer than 60 event days with a fill is 無法判定.  Before the used
segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, events, dates and fills and the
time of the parts, no return at all.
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
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402
import round18_research as r18  # noqa: E402
import round23_research as r23  # noqa: E402
import round28_al2_research as r28  # noqa: E402

VERSION = 1
DESIGN = "1287"
TOOL = "round33_research"
REGISTRATION_COMMIT = "3f420ebe"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1281#issuecomment-7435976239"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十三輪 門檻: 1 − Φ(z) = 0.025 ÷ 83, z = 3.4305, 3.431 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.431
ROUND = 33
ROUND_SIZE = 1
# the 82 of round 32's paragraph and AR2
CUMULATIVE = 83
# Every segment reads the copy from its start, as round10_research ..
# round32_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"

# 第 2 點: the table, its source, rule version and fields
DECISION_TABLE = "corporate_decisions"
DECISION_SOURCE = "mops_t05st02"
RULE_VERSION = "board_decision_v1"
KIND = "capital_reduction_cash"
DIVIDEND_KINDS = ("dividend", "no_dividend")  # 第 9 點 ②
AMENDMENT = "amendment"  # 第 4 點 not an event; 第 9 點 ③
FIELDS = ("kind", "announced_date", "announced_time", "instrument_id")
# 第 3 點: the event day and the first day tradable
EVENT_DAY_RULE = (
    "d = announced_date; d a session: T = d; d no session (a weekend, a "
    "holiday): T = the first session after d; whatever the announced_time "
    "(before 09:00, during or after the session) chosen after T's close and "
    "bought at T+1's open, the first day tradable"
)
# 第 4 點
KNOWN_RULE = (
    "only rows with announced_date <= T are read (none after the segment's "
    "last day); a row whose instrument_id is NULL (unmatched, ambiguous, "
    "code_reuse) is not used; an amendment row is not an event and a held "
    "position is kept"
)
# 第 5 點, 實作釋義「同一檔同一個 T 只算一次」
WINDOW_DAYS = 365
WINDOW_RULE = (
    "an event: no other capital_reduction_cash row of the same instrument "
    "announced in [d - 365 calendar days, d), d itself not in it; the rows "
    "removed this way still block later ones"
)
SAME_T_RULE = (
    "one event per instrument and T however many rows (rows of the same d, or "
    "of days that are no session rolled to the same T)"
)
MEMBER_RULE = (
    "listed only when the instrument is in T's population "
    "(evidence_lib.universe(panel, T, MIN_LOTS))"
)
# 第 6 點: K1's account (同 K1 第 3～5 點)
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
    "population, 1/n each; a name not bought leaves its share in cash"
)
MIN_FILL_DAYS = 60  # 第 6 點: per segment, or 無法判定
FILL_RULE = "a signal date T on which the hypothesis bought at least one name"
# 第 8 點: the 20th session from the OTC bars' 2007-12-03
OTC_ANCHOR = date(2007, 12, 3)
START_SESSIONS = 20
# 第 9 點: the listed parts
DELISTED_STATUSES = ("delisted", "transferred")  # ⑥
LISTED_RULES = {
    "rows": (
        "① by d's year: the capital_reduction_cash rows whose T is a signal "
        "date of the segment, those with instrument_id NULL, matched, removed "
        "by the 365-day rule, merged into an event of the same instrument and "
        "T; the events by T's year: in T's population or not, beyond 20, "
        "listed, filled (bought at T+1's open)"
    ),
    "months": (
        "② the events in T's population by T's month; those whose instrument "
        "has a dividend or no_dividend row announced on one of the event's d"
    ),
    "amendments": (
        "③ the bought positions whose instrument has an amendment row "
        "announced from the buy session to the sale session (the segment's "
        "last for one unsold), both days in"
    ),
    "halts": (
        "④ the bought positions whose holding (the buy session to the sale "
        "session, the segment's last for one unsold) meets a trading_halts "
        "row [halt_start, resume_date) of the instrument; delayed: those of "
        "them sold after their due session (sold delayed, or unsold with the "
        "due in the segment)"
    ),
    "a1": (
        "⑤ |AR2's list ∩ A1's list| / AR2's names, A1's list being the first "
        "20 of round17_research's HYPOTHESES['A1'] (round18_research.a1_names) "
        "on A1's latest event day on or before T "
        "(round28_al2_research.a1_list); a T before A1's start not in the "
        "share, its names counted apart; a T whose A1 list is empty not in "
        "the share"
    ),
    "delisted": (
        "⑥ by T's year: the events in T's population whose instruments.status "
        "is delisted or transferred"
    ),
    "invested": (
        "⑦ the mean invested share and the unsold positions / the bought ones"
    ),
}
CODE_REUSE_RULE = (
    "a listed name whose (exchange, symbol) has a code_reuse range of "
    "bar_exclusions.json holding T (first None: from the first bar)"
)
# --coverage-only: the validation's bars are not read (#1287 決定 7436868885)
VALIDATION_BOUND_RULE = (
    "the validation's capital_reduction_cash rows only (no bar): matched, not "
    "removed by the 365-day rule, distinct announced_date; an upper bound of "
    "its event days with a fill, the weekend rows rolled to the same T not taken off"
)
A1 = "A1"
A1_START = r17.HYPOTHESES[A1]["start"][1]

# The registration (docs 第三十三輪：AR2), word for word.  ``start`` as
# ``explore_research``: ("session", anchor, n) is the n-th session counting the
# anchor (or the first session after it) as the first.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AR2": {
        "engine": PORTFOLIO,
        "direction": "事件：現金減資的決議",
        "label": "T 是一則 `capital_reduction_cash` 董事會決議的事件日，365 日內只算第一次，"
        "T 日那一份子帳戶等權買進當天的事件",
        "rule": "event_list",
        "conditions": (("cash_reduction", "is", True),),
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
    "AR2": "定義照摘要與索引頁，未讀全文；台股的期刊文獻只有 Chang & Lu 一篇（樣本到 2010），"
    "另一篇國內期刊論文（Chang & Wang 2019，只讀到搜尋結果的摘要）說顯著的正異常報酬只在宣告當天到第 1 天，"
    "T+1 開盤之後有沒有漂移，文獻沒有直接證據，方向依反應不足的理由事先定為買進；"
    "公告當晚到 T+1 開盤的反應買不到；"
    "很多現金減資和年度財報、股利決議在同一次董事會，量到的可能混了盈餘消息，看第 9 點 ②；"
    "董事會決議之後還要股東會通過，可能被取消或修改；`amendment` 不知道更正哪一類，持有照常，看第 9 點 ③；"
    "研究 DB 沒有減資比例與每股退還金額，大小不分；"
    "事件稀疏、集中在上半年，n 常常很小；"
    "和 X8、A1 的關係：X8 統籌決定不算同一機制，#1277 完成前不算重疊；和 A1 的重疊看第 9 點 ⑤，只列出、不判定",
}
# The degenerate cases as the code judges them (第三十三輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AR2": "`corporate_decisions` 只讀 `source`＝`mops_t05st02`、`rule_version`＝`board_decision_v1`、"
    "`announced_date` 到該段最後一天的列；`instrument_id` 是 NULL 的列不用（`unmatched`、`ambiguous`、`code_reuse`），"
    "`amendment` 與別的 `kind` 不當事件；d 是交易日時 T＝d，不是交易日時 T 是 d 之後第一個交易日，"
    "發言時間不論盤前、盤中、盤後都在 T+1 開盤買；同一檔在 [d − 365, d) 內有別的 `capital_reduction_cash` 列時不算"
    "（不含 d 當天；被這條去掉的列照樣擋之後的列）；同一檔同一個 T 有幾則都只算一次；"
    "T 日不在母體內的不進名單；被 365 日規則、`instrument_id` NULL、不在母體去掉的分開記；"
    "事件超過 20 檔時以雜湊取前 20 名，沒有事件的日子那份子帳戶留現金；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AR2_survivor": "- 存活者偏差（AR2）：小。`corporate_decisions` 含下市股的 `pub` 列（對到 `delisted` 2,378 列、"
    "`transferred` 452 列），轉板前的公告對到舊交易所的標的；減資停止買賣對到決議的覆蓋 2011～2024 年現存 550／591、"
    "下市 40／42（#1273 AC-3，該項另含彌補虧損與其他兩類）。剩下的缺口：週末白天的公告不在 raw"
    "（2013 年起每年約 1～16 則），與對不到標的的列，後者本來就不在母體。依年的檔次見 `AR2/summary.md` 的「依年的下市、轉板股」",
    "rows": "依年列 `capital_reduction_cash` 列數（依發言日期 d 的年，只數 T 落在該段訊號日的列）、"
    "`instrument_id` 是 NULL、對到標的、被 365 日規則去掉、併進同一檔同一個 T 的列；"
    "事件（同一檔同一個 T）依 T 的年列 T 在母體內與不在母體、超過 20 檔沒取到、進名單、有成交（T+1 開盤買到）的檔次。只列出、不判定",
    "months": "母體內的事件依 T 的月份的分布，以及同一檔在事件的發言日期 d 也有 `dividend`／`no_dividend` 決議的檔次"
    "（和年度財報同一次董事會）。只列出、不判定",
    "amendments": "買到的部位中，持有期間（買進那天到賣出那天，期末未賣的到段末，兩端都算）同一檔有 `amendment` 列的檔次。"
    "只列出、不判定",
    "halts": "買到的部位中，持有期間（買進那天到賣出那天，期末未賣的到段末）碰到同一檔 `trading_halts` 的 "
    "[`halt_start`, `resume_date`) 的檔次，與其中賣出被順延的筆數（順延賣出，或到期日在段內而期末未賣）。只列出、不判定",
    "AR2_A1": 'AR2 與 A1（`round17_research` 第 1 版的 `HYPOTHESES["A1"]`）每個事件日名單的重疊比例：'
    "A1 取 T（含）以前最近一次 A1 事件日（`round14_research.quarter_events`，A1 的起日 2014-05-15 起）的前 20 名"
    "（`round18_research.a1_names`），|AR2 的名單 ∩ A1 的名單| ÷ AR2 當天的名單檔數；"
    "2014-05-15 以前沒有 A1 名單，這段的事件日不計入比例、名單檔數另列；A1 名單是空的事件日也不計入。"
    "X8 讀 `events`，#1277 完成前不算和 X8 的重疊。只列出、不判定",
    "delisted": "依年（T 的年）列母體內的事件裡 `instruments.status` 是 `delisted`／`transferred` 的檔次。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數），同 K1 第 8 點。只列出、不判定",
}
PICK_FIELDS = {"AR2": ("announced", "times", "rows", "events")}
COVERAGE_KEYS = {
    "rows": ("rows", "null", "matched", "window", "same_t"),
    "events": ("events", "outside", "members", "capped", "listed", "filled"),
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
            "cash_reduction": {
                "table": [DECISION_TABLE, DECISION_SOURCE, RULE_VERSION, KIND],
                "fields": list(FIELDS),
                "event_day": EVENT_DAY_RULE,
                "known": KNOWN_RULE,
                "amendment": AMENDMENT,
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
                # K1's account and its tool (segment_window, fill_days)
                "k1": [r14.VERSION, r14.definitions_sha256()],
            },
            "start": [OTC_ANCHOR, START_SESSIONS, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "dividends": list(DIVIDEND_KINDS),
                "halts": "trading_halts",
                "delisted": list(DELISTED_STATUSES),
                "code_reuse": CODE_REUSE_RULE,
                "validation_bound": VALIDATION_BOUND_RULE,
                # A1's list and its tools: round17_research 第 1 版, ranked by
                # round18_research.a1_names on round28_al2_research.a1_list's
                # day (A1's event days are round14_research.quarter_events)
                A1: [r17.HYPOTHESES[A1], r17.VERSION, r17.definitions_sha256()],
                "a1_names": [r18.VERSION, r18.definitions_sha256()],
                "a1_list": [r28.VERSION, r28.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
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
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the table, source,
    rule version, kind and fields, the event day, the 365-day window, one
    event per instrument and T, the population, N, K, the weights, the
    benchmark and the floor of event days with a fill, the start and the bar
    exclusions, the listed parts with A1's list and its tools' hashes, the
    segments, the costs).  A changed tool needs a new exploration report
    before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True)
class Decision:
    """One ``corporate_decisions`` row (第 2 點)."""

    instrument_id: int | None
    day: date  # announced_date, d
    time: str  # announced_time, HH:MM:SS
    kind: str


has_table = r23.has_table


def load_decisions(db: Path, end: date, start: date | None = None) -> list[Decision]:
    """Every row of the source and rule version announced on or before
    ``end`` (from ``start`` when given), by date; NULL instruments kept (the
    listed counts)."""

    if not has_table(db, DECISION_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        query = (
            f"select instrument_id, announced_date, announced_time, kind "
            f"from {DECISION_TABLE} where source = ? and rule_version = ? "
            "and announced_date <= ?"
        )
        params: list[Any] = [DECISION_SOURCE, RULE_VERSION, end.isoformat()]
        if start is not None:
            query += " and announced_date >= ?"
            params.append(start.isoformat())
        rows = con.execute(
            query + " order by announced_date, announced_time, instrument_id", params
        )
        return [
            Decision(iid, date.fromisoformat(day), str(at), kind)
            for iid, day, at, kind in rows
        ]
    finally:
        con.close()


def load_halts(db: Path, end: date) -> dict[int, list[tuple[date, date]]]:
    """第 9 點 ④: each instrument's [halt_start, resume_date) starting on or
    before ``end``."""

    out: dict[int, list[tuple[date, date]]] = defaultdict(list)
    if not has_table(db, "trading_halts"):
        return {}
    con = lib.connect_read_only(db)
    try:
        for iid, start, resume in con.execute(
            "select instrument_id, halt_start, resume_date from trading_halts "
            "where halt_start <= ? order by halt_start",
            (end.isoformat(),),
        ):
            out[iid].append((date.fromisoformat(start), date.fromisoformat(resume)))
    finally:
        con.close()
    return dict(out)


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes), the board
    decisions, the halts, the statuses and A1's statements and stock
    dividends (``round17_research``'s context, the same base).  One panel."""

    base: ex.Context
    decisions: list[Decision] = field(default_factory=list)
    halts: dict[int, list[tuple[date, date]]] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    share_statements: dict[int, list[r17.ShareStatement]] = field(default_factory=dict)
    dividends: dict[int, list[tuple[date, float | None]]] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    a1: r17.Context | None = None
    a1_lists: dict[int, set[int]] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.a1 is None:
            self.a1 = r17.Context(
                self.base, self.share_statements, self.dividends, self.statuses
            )

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel, the board decisions, the halts, the statuses and A1's
    statements and stock dividends to ``end``; nothing after ``end`` is
    read."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    series = base.market.panel.series
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    decisions = load_decisions(db, end)
    halts = load_halts(db, end)
    statuses = r15.load_statuses(db)
    decision_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    share_statements = r17.load_share_statements(db, series, end)
    dividends = r17.load_stock_dividends(db, series, end)
    return Context(
        base,
        decisions,
        halts,
        statuses,
        share_statements,
        dividends,
        tables={
            name: has_table(db, name) for name in (DECISION_TABLE, "trading_halts")
        },
        load_seconds={
            "panel": panel_seconds,
            "decisions": decision_seconds,
            "a1": time.monotonic() - t0,
        },
    )


# --- AR2: the events --------------------------------------------------------------


def event_index(sessions: list[date], day: date) -> int | None:
    """第 3 點: T's index, d itself when a session, else the first after it."""

    at = bisect_left(sessions, day)
    return at if at < len(sessions) else None


@dataclass
class Event:
    """One instrument on one T (第 5 點): its rows, the first d."""

    instrument_id: int
    at: int
    rows: list[Decision] = field(default_factory=list)

    @property
    def days(self) -> list[date]:
        return sorted({row.day for row in self.rows})


@dataclass
class Events:
    """The events by T's index and the rows' fates (第 9 點 ①)."""

    by_at: dict[int, dict[int, Event]] = field(default_factory=dict)
    # per row: (d, T's index or None, fate): null, window, same_t or event
    fates: list[tuple[date, int | None, str]] = field(default_factory=list)


def cash_events(decisions: list[Decision], sessions: list[date]) -> Events:
    """第 3～5 點 on every row: T, NULL rows dropped, the 365-day window
    [d − 365, d) on the instrument's other rows, one event per instrument
    and T."""

    rows = [row for row in decisions if row.kind == KIND]
    days: dict[int, list[date]] = defaultdict(list)
    for row in rows:
        if row.instrument_id is not None:
            days[row.instrument_id].append(row.day)
    for values in days.values():
        values.sort()
    out = Events()
    for row in rows:
        at = event_index(sessions, row.day)
        if row.instrument_id is None:
            out.fates.append((row.day, at, "null"))
            continue
        mine = days[row.instrument_id]
        lo = bisect_left(mine, row.day - timedelta(days=WINDOW_DAYS))
        hi = bisect_left(mine, row.day)
        if hi > lo:
            out.fates.append((row.day, at, "window"))
            continue
        if at is None:
            out.fates.append((row.day, at, "no_session"))
            continue
        on = out.by_at.setdefault(at, {})
        event = on.get(row.instrument_id)
        if event is None:
            on[row.instrument_id] = Event(row.instrument_id, at, [row])
            out.fates.append((row.day, at, "event"))
        else:
            event.rows.append(row)
            out.fates.append((row.day, at, "same_t"))
    return out


def same_day_dividends(decisions: list[Decision]) -> set[tuple[int, date]]:
    """第 9 點 ②: (instrument, d) with a dividend or no_dividend row."""

    return {
        (row.instrument_id, row.day)
        for row in decisions
        if row.kind in DIVIDEND_KINDS and row.instrument_id is not None
    }


def amendment_days(decisions: list[Decision]) -> dict[int, list[date]]:
    out: dict[int, list[date]] = defaultdict(list)
    for row in decisions:
        if row.kind == AMENDMENT and row.instrument_id is not None:
            out[row.instrument_id].append(row.day)
    return {key: sorted(values) for key, values in out.items()}


def code_reuse_ranges() -> dict[tuple[str, str], list[tuple[date | None, date]]]:
    out: dict[tuple[str, str], list[tuple[date | None, date]]] = defaultdict(list)
    for item in lib.research_report().load_exclusions():
        if item.reason == "code_reuse" and item.symbol is not None:
            out[(item.exchange, item.symbol)].append((item.first, item.last))
    return dict(out)


segment_window = r14.segment_window
fill_days = r14.fill_days
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
a1_days = r28.a1_days
a1_list = r28.a1_list
_window_facts = r5._window_facts
_timed = r23._timed


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)  # by year
    months: dict[str, dict[str, int]] = field(default_factory=dict)
    signal_days: int = 0
    event_days: int = 0  # signal dates with a list
    fill_days: int = 0  # signal dates with a name tradable at T+1's open
    overlap: dict[str, list[float]] = field(default_factory=dict)  # ⑤ by year
    before_a1: dict[str, int] = field(default_factory=lambda: {"days": 0, "names": 0})
    a1_empty: int = 0  # event days whose A1 list is empty
    a1_common: dict[str, list[int]] = field(default_factory=dict)  # by year
    flagged: dict[str, int] = field(
        default_factory=lambda: {"null": 0, "code_reuse": 0}
    )


def _year(coverage: dict[str, Any], key: str) -> dict[str, int]:
    return coverage.setdefault(key, Counter())


def _fillable(ctx: Context, chosen: list[int], s: int, last: int) -> list[int]:
    """The names ``simulate`` buys at session ``s``: a tradable bar not
    locked up (the account's cash does not decide)."""

    if s > last:
        return []
    out = []
    for instrument_id in chosen:
        q = ctx.quote(instrument_id, s)
        if q is not None and q.tradable and not q.locked_up:
            out.append(instrument_id)
    return out


def _reused(ctx: Context, ranges, instrument_id: int, day: date) -> bool:
    exchange, symbol, _ = ctx.panel.symbols.get(instrument_id, ("", "", ""))
    for first, last in ranges.get((exchange, symbol), ()):
        if (first is None or first <= day) and day <= last:
            return True
    return False


def plan_ar2(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows=True
) -> Plan:
    """AR2 第 3～6 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    events of T in T's population, at most 20 by the hash; the population
    bought on those dates only; the listed parts ①②⑤⑥."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    t0 = time.perf_counter()
    events = cash_events(ctx.decisions, sessions)
    dividends = same_day_dividends(ctx.decisions)
    ranges = code_reuse_ranges()
    ctx.seconds["events"] += time.perf_counter() - t0
    for day, at, fate in events.fates:
        if at is None or not first - 1 <= at <= last - 1:
            continue
        year = _year(out.coverage, str(day.year))
        year["rows"] += 1
        year["null" if fate == "null" else "matched"] += 1
        if fate in ("window", "same_t"):
            year[fate] += 1
    days = a1_days(sessions)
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
        month = out.months.setdefault(f"{day.month:02d}", Counter())
        for event in found:
            month["events"] += 1
            month["dividend"] += any(
                (event.instrument_id, d) in dividends for d in event.days
            )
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
        names = [event.instrument_id for event in chosen]
        filled = _fillable(ctx, names, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        year["event_days"] += 1
        out.flagged["code_reuse"] += sum(
            _reused(ctx, ranges, iid, day) for iid in names
        )
        t0 = time.perf_counter()
        a1_day, a1 = a1_list(ctx, at, days)
        ctx.seconds["a1_list"] += time.perf_counter() - t0
        if a1_day is None:
            out.before_a1["days"] += 1
            out.before_a1["names"] += len(names)
        else:
            common = len(set(names) & a1)
            out.a1_common.setdefault(key, []).append(common)
            share = overlap_share(names, a1)
            if share is None:
                out.a1_empty += 1
            else:
                out.overlap.setdefault(key, []).append(share)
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
                    "times": " ".join(row.time for row in event.rows),
                    "rows": len(event.rows),
                    "events": len(found),
                    "tie": pr.tie_break(day, event.instrument_id)[:12],
                }
            )
    out.coverage = {year: dict(row) for year, row in sorted(out.coverage.items())}
    out.months = {month: dict(row) for month, row in sorted(out.months.items())}
    return out


def held_parts(ctx: Context, positions: list[pr.Position], last: int) -> dict[str, Any]:
    """第 9 點 ③④ on the bought positions."""

    sessions = ctx.panel.sessions
    amendments = amendment_days(ctx.decisions)
    out = Counter()
    for position in positions:
        begin = sessions[position.bought]
        end = sessions[position.sold if position.sold is not None else last]
        days = amendments.get(position.instrument_id, [])
        lo = bisect_left(days, begin)
        out["amendment"] += lo < len(days) and days[lo] <= end
        halted = any(
            start <= end and resume > begin
            for start, resume in ctx.halts.get(position.instrument_id, ())
        )
        if halted:
            out["halted"] += 1
            late = position.how == "delayed" or (
                position.how == "unsold" and position.due <= last
            )
            out["delayed"] += late
    out["bought"] = len(positions)
    return dict(out)


def validation_bound(db: Path) -> dict[str, Any]:
    """``--coverage-only`` (提問 7436813895): the validation's rows only, no
    bar; the 365-day window reads the rows of the year before."""

    first, last = SEGMENTS[VALIDATION]
    rows = [
        row
        for row in load_decisions(db, last, first - timedelta(days=WINDOW_DAYS))
        if row.kind == KIND
    ]
    days: dict[int, list[date]] = defaultdict(list)
    for row in rows:
        if row.instrument_id is not None:
            days[row.instrument_id].append(row.day)
    out = Counter()
    kept = set()
    for row in rows:
        if row.day < first:
            continue
        out["rows"] += 1
        if row.instrument_id is None:
            out["null"] += 1
            continue
        mine = sorted(days[row.instrument_id])
        lo = bisect_left(mine, row.day - timedelta(days=WINDOW_DAYS))
        if bisect_left(mine, row.day) > lo:
            out["window"] += 1
            continue
        out["events"] += 1
        kept.add(row.day)
    return {**dict(out), "days": len(kept), "min_days": MIN_FILL_DAYS}


def fill_estimate(coverage: dict[str, Any], sessions: list[date], first: int) -> dict:
    """``round14_research.k1_estimate`` on the exploration's event days with a
    fill (no validation data read)."""

    signal_days: Counter = Counter()
    for at in range(first - 1, len(sessions) - 1):
        signal_days[str(sessions[at].year)] += 1
    years = {
        year: {"days": signal_days.get(year, 0), "event_days": row.get("fill_days", 0)}
        for year, row in coverage.items()
    }
    for year, count in signal_days.items():
        years.setdefault(year, {"days": count, "event_days": 0})
    return r14.k1_estimate(years)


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
    mine = pr.simulate(planned.picks, ctx.quote, first, last, hold, None)
    population = pr.simulate(planned.population, ctx.quote, first, last, hold, None)
    return mine, population


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AR2 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_ar2(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result["coverage"] = planned.coverage
    result["months"] = planned.months
    result["flagged"] = planned.flagged
    result["a1"] = {
        "common": {
            year: {"days": len(v), "common": sum(v)}
            for year, v in sorted(planned.a1_common.items())
        },
        "before": planned.before_a1,
        "empty": planned.a1_empty,
    }
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = {"days": planned.fill_days, "min_days": MIN_FILL_DAYS}
        result["estimate"] = fill_estimate(planned.coverage, sessions, first)
        return result
    result["overlap"] = overlap_summary(planned.overlap)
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
    result["held"] = held_parts(ctx, mine.positions, last)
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
_share = r5._share
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
seconds_lines = r10.seconds_lines
_yearly_lines = r15._yearly_lines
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


def coverage_lines(coverage: dict[str, Any]) -> list[str]:
    """第 9 點 ① and ⑥ by year."""

    head = ["年", "列數", "`instrument_id` 是 NULL", "對到標的", "被 365 日規則去掉",
            "併進同一個 T", "事件（同一檔同一個 T）", "T 不在母體", "T 在母體內",
            "超過 20 檔沒取到", "進名單", "有成交的檔次", "有名單的事件日", "有成交的事件日",
            "母體內的下市、轉板股"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    keys = ("rows", "null", "matched", "window", "same_t", "events", "outside",
            "members", "capped", "listed", "filled", "event_days", "fill_days",
            "delisted")  # fmt: skip
    for year, row in sorted(coverage.items()):
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    total = Counter()
    for row in coverage.values():
        total.update(row)
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def month_lines(months: dict[str, Any]) -> list[str]:
    lines = ["| 月 | 母體內的事件 | 同一天也有股利決議 |", "| --- | ---: | ---: |"]
    for month, row in sorted(months.items()):
        lines.append(
            f"| {month} | {row.get('events', 0):,} | {row.get('dividend', 0):,} |"
        )
    return lines


def a1_lines(a1: dict[str, Any]) -> list[str]:
    before = a1["before"]
    lines = [
        f"2014-05-15 以前（沒有 A1 名單，不計入比例）：{before['days']:,} 個事件日、"
        f"名單 {before['names']:,} 檔次；A1 名單是空的事件日 {a1['empty']:,} 個。",
        "",
        "| 年 | 有 A1 名單的事件日 | 和 A1 共同的檔次 |",
        "| --- | ---: | ---: |",
    ]
    for year, row in a1["common"].items():
        lines.append(f"| {year} | {row['days']:,} | {row['common']:,} |")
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
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 9 點 ⑦）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
            "",
        ]
    held = result.get("held")
    if held is not None:
        lines += [
            f"## 持有期間的更正與停止買賣（{name} 第 9 點 ③④）",
            "",
            OVERLAP_NOTE["amendments"] + "。",
            "",
            OVERLAP_NOTE["halts"] + "。",
            "",
            f"買到的部位 {held.get('bought', 0):,} 筆：持有期間有 `amendment` 列 "
            f"{held.get('amendment', 0):,} 檔次；碰到 `trading_halts` "
            f"{held.get('halted', 0):,} 檔次，其中賣出被順延 {held.get('delayed', 0):,} 筆。",
            "",
        ]
    if "overlap" in result:
        lines += _yearly_lines(
            f"## 和 A1 的重疊（{name} 第 9 點 ⑤）",
            OVERLAP_NOTE["AR2_A1"],
            result["overlap"],
            lambda v: _pct(v, 1),
        )
    if result.get("a1"):
        lines += [*a1_lines(result["a1"]), ""]
    if result.get("months"):
        lines += [
            f"## 事件的月份（{name} 第 9 點 ②，只列出、不判定）",
            "",
            OVERLAP_NOTE["months"] + "。",
            "",
            *month_lines(result["months"]),
            "",
        ]
    if result.get("coverage"):
        lines += [
            f"## 依年的檔次（{name} 第 9 點 ①⑥，只列出、不判定）",
            "",
            OVERLAP_NOTE["rows"] + "。",
            "",
            "依年的下市、轉板股：" + OVERLAP_NOTE["delisted"] + "。",
            "",
            *coverage_lines(result["coverage"]),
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
    fields = ["signal_date", "rank", "exchange", "symbol", *PICK_FIELDS[name], "tie"]
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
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
    if result.get("overlap") is not None:
        row["overlap_a1"] = {k: result["overlap"][k] for k in ("days", "mean")}
    if result.get("fill_days") is not None:
        row["fill_days"] = result["fill_days"]
    if result.get("held") is not None:
        row["held"] = result["held"]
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
        OVERLAP_NOTE["AR2_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十三輪：AR2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AR2 是事件名單＋K 份子帳戶（K1 的帳戶，`portfolio_research.simulate`，K＝60）；"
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
        part = row.get("overlap_a1")
        if part:
            listed.append(
                f"- {name} 和 A1 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個事件日）"
            )
        held = row.get("held")
        if held:
            listed.append(
                f"- {name} 持有期間有 `amendment` 列 {held.get('amendment', 0):,} 檔次、"
                f"碰到 `trading_halts` {held.get('halted', 0):,} 檔次（順延 {held.get('delayed', 0):,} 筆）"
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
    "- 只數列、事件、日期與成交；不跑模擬、不算報酬",
    f"- AR2：{DEGENERATE['AR2']}",
    "- 依年的檔次（第 9 點 ①）：" + OVERLAP_NOTE["rows"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 「依年的下市、轉板股」：" + OVERLAP_NOTE["delisted"],
    "- 驗證段不讀日線：驗證段的上限只讀 `corporate_decisions`（2019-01-02 起的列，365 日規則要讀前一年），"
    "數對到標的、過 365 日規則的列與不同的發言日期（上限、未扣週末併到同一個 T；有成交的事件日不會多於它）；估計是 "
    "`round14_research.k1_estimate` 的算法（探索段完整年平均每年有成交的事件日 × 驗證段的年數）",
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AR2 資料覆蓋（探索段，不含報酬）",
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
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、`corporate_decisions`、`trading_halts` "
        f"與標的狀態 {load_seconds.get('decisions', 0):.0f} 秒、A1 的季報與配股 "
        f"{load_seconds.get('a1', 0):.0f} 秒；驗證段的上限 {body.get('bound_seconds', 0):.1f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        *COVERAGE_NOTES,
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
        "`events` 是事件與名單（含母體與 T+1 能不能買）的時間，`a1_list` 是另列 ⑤ 的 A1 名單"
        "（`a1_members`、`a1_order` 是它的母體與排序，算在 `a1_list` 裡）。",
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        coverage = row["coverage"]
        zero = [
            year
            for year, values in sorted(coverage.items())
            if values.get("members", 0) == 0
        ]
        fills = row["fill_days"]
        bound = body.get("validation", {})
        estimate = row.get("estimate", {})
        flagged = row.get("flagged", {})
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            "探索段前先提問的三種情況（統籌決定 7435976239）：",
            "",
            f"- 探索段有成交的事件日：{fills['days']:,}"
            f"（{'不到' if fills['days'] < MIN_FILL_DAYS else '不少於'} {MIN_FILL_DAYS}）",
            "- `capital_reduction_cash` 對到母體的檔次是 0 的年："
            + ("、".join(zero) if zero else "沒有"),
            f"- 名單裡 `instrument_id` 是 NULL 的列 {flagged.get('null', 0):,}、代號重用的列 "
            f"{flagged.get('code_reuse', 0):,}（應為 0）",
            "",
            "驗證段（估計與上限，不讀驗證段日線，統籌決定 7436868885；照實列出，不在提問條件內；驗證段跑的時候由驗證段的報告列實數）：",
            "",
            f"- 只讀 `corporate_decisions` 的上限：列數 {bound.get('rows', 0):,}、"
            f"`instrument_id` 是 NULL {bound.get('null', 0):,}、被 365 日規則去掉 "
            f"{bound.get('window', 0):,}、留下 {bound.get('events', 0):,} 列、"
            f"不同的發言日期 {bound.get('days', 0):,} 天（上限、未扣週末併到同一個 T）",
            f"- 估計：探索段完整年 {estimate.get('full_years', 0)} 年、平均每年有成交的事件日 "
            f"{lib.num(estimate.get('per_year'), 1)} × 驗證段 "
            f"{lib.num(estimate.get('validation_years'), 2)} 年＝"
            f"{lib.num(estimate.get('validation'), 1)}",
            "",
            "依年的檔次：",
            "",
            *coverage_lines(coverage),
            "",
            "事件的月份：",
            "",
            *month_lines(row["months"]),
            "",
            "和 A1 的共同檔次（`--coverage-only` 不算重疊比例，各段的 `summary.md` 才列）：",
            "",
            *a1_lines(row["a1"]),
            "",
        ]
    lines += [
        f"探索段有成交的事件日 < {MIN_FILL_DAYS}、某一年 `capital_reduction_cash` 對到母體的檔次是 0，"
        "或名單裡有 `instrument_id` 是 NULL 或代號重用的列時，先在工具單提問、不跑探索段。",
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
    """``--coverage-only``: counts of the exploration, no return; the
    validation's rows only (no bar)."""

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
                "coverage",
                "months",
                "flagged",
                "a1",
                "fill_days",
                "estimate",
                "seconds",
            )  # fmt: skip
        }
        progress(f"{name} coverage ({result['seconds'].get('plan', 0.0):.1f}s)")
    t0 = time.monotonic()
    bound = validation_bound(db)
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
        "hypotheses": hypotheses,
        "validation": bound,
        "bound_seconds": time.monotonic() - t0,
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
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
    """The exploration and the validation need ``corporate_decisions``
    (without it there is no event) and ``trading_halts`` (第 9 點 ④)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第三十三輪「需要的資料」)"
        for name in (DECISION_TABLE, "trading_halts")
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
        help="exploration only: counts of rows, events, dates and fills and "
        "the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AR2; each runs "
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
