"""Round 28 of the new-strategy exploration: AL1 (#1193).

docs/spec/evidence.md 第二十八輪：AL1、AL2 and 第二十八輪實作釋義: the
hypothesis was registered (commit ``2afdca02``, #1157, decision 7244276149)
before anyone ran a tool on the backfilled history.  Nothing here is a
command-line option: a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round26_research``, and AL2 has its own entry
(#1194): their ``definitions_sha256`` hash the whole table, so adding it would
make the validation refuse the exploration reports already run.  AL1 holds
inside a window and cash between windows on X7's account
(``explore_research.simulate_events``, the buy day and the sale day apart, as
P1's ``round15_research.plan_p1``); the population, the loading
(``explore_research.load_context``), ``explore_judge``, the gate, the ledgers
and the ledger's write check are imported.  New here are only the buy day,
the sale day and the members of each periodic review of 臺灣50／臺灣中型100
(``index_constituent_changes``, #1149) and the listed numbers.

Each periodic review (one ``source_doc_id``):

- T is the first session after the later of ``announced_date`` and
  ``site_file_date``; after T's close, T's population's members of the
  review's additions (臺灣50's, and 臺灣中型100's not deleted from 臺灣50 in
  the same review), at most 20 by sha256, are bought at T+1's open, each the
  cash ÷ n, and sold at the close of the session before the first session on
  or after ``effective_date``; cash to the next review's T+1.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.417 (79 hypotheses) on the validation, on the
whole segment's daily differences (cash days 0 on both sides).  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes the reviews' dates and counts and the time of the
parts, no return at all.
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
from collections import Counter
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
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402

VERSION = 1
DESIGN = "1193"
TOOL = "round28_al1_research"
REGISTRATION_COMMIT = "2afdca02"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1157#issuecomment-7244276149"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第二十八輪 門檻: 1 − Φ(z) = 0.025 ÷ 79, z = 3.4171, 3.417 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.417
ROUND = 28
ROUND_SIZE = 2
# X1～X8, S1～S3, R1～R2, M1～M2, C1～C4, V1～V3, W1～W4, Y1～Y4, Z1～Z4, B1～B3,
# F1～F4, L1～L4, J1～J4, U1～U3, K1～K3, P1～P3, N1～N3, A1～A3, G1～G2, D1～D2,
# AB1～AB2, AD1, AE1, AF1～AF2, AG2, AH1, AJ1, AL1～AL2
CUMULATIVE = 79
# Every segment reads the copy from its start, as round10_research ..
# round25_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
EVENTS = "events"

# AL1 第 1 點: the table and its columns (PR #1150's model)
CHANGES_TABLE = "index_constituent_changes"
CHANGE_COLUMNS = (
    "source_doc_id", "index_code", "symbol", "instrument_id", "action",
    "review_kind", "announced_date", "site_file_date", "effective_date",
)  # fmt: skip
TW50, TWMC100 = "TW50", "TWMC100"
INDEX_CODES = (TW50, TWMC100)
ADD, DELETE = "add", "delete"  # 第 4 點: ``reserve`` is not used
ACTIONS = (ADD, DELETE)
REVIEW_KIND = "periodic"  # 第 2 點: ``ad_hoc`` is not used
# 第 3 點: the buy day
BUY_DAY_RULE = (
    "T = the first session after max(announced_date, site_file_date) of the "
    "source_doc_id's rows; site_file_date NULL: no T (announced_date is not "
    "used instead)"
)
# 第 4 點: the members
MEMBER_RULE = (
    "TW50 add, and TWMC100 add whose symbol has no TW50 delete in the same "
    "source_doc_id (moved down from TW50: not bought); one per symbol; "
    "instrument_id NULL or not in T's population: not bought, counted"
)
# 第 5 點, 實作釋義「AL1 的生效日」: the sale day
SALE_DAY_RULE = (
    "the session before the first session on or after effective_date (a "
    "holiday: the first session after it), sold at its close; every add row "
    "of the source_doc_id (both indexes, the moved-down, NULL instrument_id "
    "and repeated symbols too; reserve not) must have one non-NULL "
    "effective_date, else the window is not bought (counted); a review with "
    "no add row is not bought (counted); an effective_date after the copy's "
    "last session: held to the segment's end"
)
# 實作釋義「AL1 的窗口」
WINDOW_RULE = (
    "one window per periodic source_doc_id; T+1 on or after the sale day: not "
    "bought, counted, cash; a window is in the segment when T+1 is (T from "
    "the session before the segment's first, as P1); a sale day after the "
    "segment: valued at the segment's last close (unsold); the first window "
    "is the first with T on or after AL1_START; a second window with the "
    "same T as an earlier bought one: not bought, counted"
)
WINDOW_DAYS = "the sessions from T+1 to the sale day, both included"
# 第 6 點: the account
ORDER = "at most 20 members by sha256(<T>:<instrument_id>), the smallest first"
SHORT_RULE = "cash, not filled"
SHARE_RULE = "each member the account's cash at T+1's open ÷ n (n ≤ 20, the list)"
SALE = (
    "one account (X7): bought at T+1's open (each cash ÷ n), sold at the sale "
    "day's close (explore_research.simulate_events, delays as X7), cash "
    "between the windows; the population on the same rule, T+1 and sale days "
    "(all of T's population, equal shares)"
)
JUDGED_ON = (
    "the whole segment's daily returns less the population's, the cash days "
    "between the windows 0 on both sides (as P1 第 6 點); only this one"
)
AL1_START = date(2005, 3, 1)
# 第 10 點: the names later delisted
DELISTED_STATUSES = ("delisted",)

# The registration (docs 第二十八輪：AL1), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AL1": {
        "engine": EVENTS,
        "direction": "事件：指數成分股納入",
        "label": "每次定審公告的「`announced_date` 與 `site_file_date` 較晚的一天」之後第一個交易日 T，"
        "母體中這份公告的納入股（臺灣50 的納入，加上中型100 的納入裡同一份公告不是從臺灣50 刪除的）"
        "等權買進，持有到生效日前最後一個交易日收盤，窗口之間留現金",
        "rule": "window",
        "short": SHORT_RULE,
        "top": 20,
        "hold": "sale_day",
        "start": ("date", AL1_START),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AL1": "定義照摘要與索引頁，未讀全文；台股的兩篇是碩士論文，樣本期沒核對；"
    "成大另一篇（2010～2023 年）的摘要說只有做多臺灣50 剔除股有獲利，樣本和驗證段重疊，不當依據，只列出（同 AF5 的理由）；"
    "只有上市：富櫃50（#1134）沒有公告日，做不出「公告後、生效前」，上櫃這一側不加；"
    "母體在 2007-12-03 前後不同：上櫃日線研究工具 2007-12-03 起才讀，2005-03～2007-11 的母體只有上市股，2007-12-03 起才加上櫃；"
    "後續研究說美股的納入效果近年變小；"
    "事件稀疏：每次約 4～10 檔、窗口約 5～10 個交易日，帳戶在窗口外全是現金，檢定力低；"
    "和 B2（停止融券前的強制回補）同屬「規則造成、和公司消息無關的需求」，事件與資料都不同，B2 的狀態已知，不是 B2 的變形；"
    "研究 DB 的缺口：整份讀不到的定審公告（#1177 的 171、80）在表裡沒有列，依年份數見 `--coverage-only`；"
    "補人工判讀或當限制由統籌在 `--coverage-only` 之後決定，當限制時那兩個窗口兩邊都是現金",
}
# The degenerate cases as the code judges them (第二十八輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AL1": "只讀 `review_kind` 是 `periodic` 的列，窗口只看 `action` 是 `add`／`delete` 的列，一個 `source_doc_id` 一個窗口；"
    "`site_file_date` 是 NULL 的公告沒有 T、不買、記一筆（不以 `announced_date` 代替）；"
    "沒有 `add` 列的公告（例如只有 `reserve` 列）不買、記一筆；"
    "同一份公告的全部納入列（`add` 列，兩個指數都算，含向下納入、`instrument_id` 是 NULL 與同代號重複的列，`reserve` 不算）"
    "`effective_date` 有 NULL 或不只一個值的公告沒有賣出日、不買、記一筆；"
    "T+1 已是或晚於賣出日的窗口不買、記一筆；和前面一個買的窗口 T 同一天的窗口不買、記一筆；納入股是同一代號只算一次，向下納入以代號比對同一份公告的臺灣50 刪除；"
    "`instrument_id` 是 NULL 或 T 日不在母體的納入股不買、另計，不遞補；"
    '超過 20 檔時以 `sha256("<T>:<instrument_id>")` 小者先取 20 檔；'
    "母體中沒有納入股的窗口，帳戶留現金，母體照樣在 T+1 開盤買、賣出日收盤賣；"
    "賣出日在副本最後一個交易日之後（生效日還沒到）的窗口照買，以段末收盤計（期末未賣）",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AL1_survivor": "- 存活者偏差（AL1）：每一份公告依當時寫，之後下市的公司也在；研究 DB 沒有那個代號的列"
    "（`instrument_id` 是 NULL）不買，計數另列；名單裡之後下市的檔數在 `AL1/summary.md` 的「每個窗口」",
    "listed": "每個窗口的買進日（T+1）、賣出日、窗口長度（T+1 到賣出日的交易日數，兩端都算）、"
    "納入檔數（臺灣50、中型100 分開，另列排除的向下納入）、`instrument_id` 是 NULL 與不在母體的檔數、"
    "名單檔數、買不到的檔數（漲停鎖死、停牌或沒有日線）、名單裡之後下市（`status` 是 `delisted`）的檔數，"
    "與投入比例（T+1 收盤時部位占淨值的比例）；沒有買的窗口另寫原因。只列出、不判定",
}
PICK_FIELDS = {
    "AL1": ("source_doc_id", "index_code", "sale_date", "delisted"),
}


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "table": [CHANGES_TABLE, list(CHANGE_COLUMNS)],
        "index_codes": list(INDEX_CODES),
        "codes": [TW50, TWMC100],
        "actions": [ADD, DELETE, list(ACTIONS)],
        "review_kind": REVIEW_KIND,
        "buy_day": BUY_DAY_RULE,
        "members": MEMBER_RULE,
        "sale_day": SALE_DAY_RULE,
        "window": WINDOW_RULE,
        "window_days": WINDOW_DAYS,
        "order": ORDER,
        "short": SHORT_RULE,
        "share": SHARE_RULE,
        "sale": SALE,
        "judged_on": JUDGED_ON,
        "start": AL1_START,
        "delisted_statuses": list(DELISTED_STATUSES),
        # the account (explore_research.simulate_events, X7's) with its tool,
        # and the instruments' statuses (round15_research.load_statuses)
        "simulate_events": [ex.VERSION, ex.definitions_sha256()],
        "statuses": [r15.VERSION, r15.definitions_sha256()],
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
    """Hash of every fixed number the verdicts depend on (the definition, the
    table, its columns, index codes, actions and review kind, the buy day,
    the members, the sale day, the windows, N 20 and the hash order, the
    share, the account with its tool's hash, the start, the segments, the
    costs).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    """One ``index_constituent_changes`` row of a periodic review."""

    index_code: str
    symbol: str
    instrument_id: int | None
    action: str
    effective: date | None


@dataclass
class Notice:
    """One periodic review (``source_doc_id``): its dates and add／delete rows."""

    doc_id: str
    announced: date
    site_file: date | None
    site_file_null: bool = False
    rows: list[Change] = field(default_factory=list)

    @property
    def later(self) -> date | None:
        """第 3 點: the later of the two dates; None when ``site_file_date`` is NULL."""

        if self.site_file_null or self.site_file is None:
            return None
        return max(self.announced, self.site_file)


has_table = r23.has_table


def _day(text: str | None) -> date | None:
    return None if text is None else date.fromisoformat(str(text)[:10])


def load_notices(db: Path, end: date) -> list[Notice]:
    """The periodic reviews announced on or before ``end`` (every
    ``source_doc_id``, its ``add``／``delete`` rows only), by date; no table,
    none."""

    if not has_table(db, CHANGES_TABLE):
        return []
    notices: dict[str, Notice] = {}
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select {', '.join(CHANGE_COLUMNS)} from {CHANGES_TABLE} "
            "where review_kind = ? and announced_date <= ? "
            "order by announced_date, source_doc_id, id",
            (REVIEW_KIND, end.isoformat()),
        )
        for (doc, code, symbol, instrument_id, action, _kind, announced, site_file,
             effective) in rows:  # fmt: skip
            announced_day, site_day = _day(announced), _day(site_file)
            notice = notices.get(str(doc))
            if notice is None:
                notice = notices[str(doc)] = Notice(str(doc), announced_day, site_day)
            notice.announced = max(notice.announced, announced_day)
            if site_day is None:
                notice.site_file_null = True
            elif notice.site_file is None or site_day > notice.site_file:
                notice.site_file = site_day
            if action not in ACTIONS:  # reserve: the review counts, the row not
                continue
            notice.rows.append(
                Change(code, str(symbol), instrument_id, action, _day(effective))
            )
    finally:
        con.close()
    return sorted(notices.values(), key=lambda n: (n.announced, n.doc_id))


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes), the periodic
    reviews and the instruments' status.  One panel."""

    base: ex.Context
    notices: list[Notice] = field(default_factory=list)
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


def load(
    db: Path, start: date, end: date, raw_dir: Path, notices_end: date | None = None
) -> Context:
    """The panel, the periodic reviews and the statuses to ``end``; nothing
    after ``end`` is read (``notices_end``: ``--coverage-only`` reads the
    reviews' dates and counts to a later day, no bar)."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    notices = load_notices(db, notices_end or end)
    notice_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    return Context(
        base,
        notices,
        statuses,
        tables={CHANGES_TABLE: has_table(db, CHANGES_TABLE)},
        load_seconds={
            "panel": panel_seconds,
            "notices": notice_seconds,
            "statuses": time.monotonic() - t0,
        },
    )


# --- AL1: the buy day, the members, the sale day ----------------------------------


@dataclass
class Members:
    """第 4 點 on one review: the members' rows and the moved-down ones."""

    rows: list[Change]
    tw50: int
    twmc100: int
    downward: int


def members_of(notice: Notice) -> Members:
    """臺灣50's ``add``, and 臺灣中型100's ``add`` with no 臺灣50 ``delete`` of
    the same symbol in the same review; one row per symbol."""

    deleted = {
        row.symbol
        for row in notice.rows
        if row.index_code == TW50 and row.action == DELETE
    }
    rows, seen = [], set()
    tw50 = twmc100 = downward = 0
    for code in INDEX_CODES:
        for row in notice.rows:
            if row.index_code != code or row.action != ADD or row.symbol in seen:
                continue
            if code == TWMC100 and row.symbol in deleted:
                downward += 1
                continue
            seen.add(row.symbol)
            rows.append(row)
            if code == TW50:
                tw50 += 1
            else:
                twmc100 += 1
    return Members(rows, tw50, twmc100, downward)


def buy_index(sessions: list[date], notice: Notice) -> int | None:
    """第 3 點: T's index, the first session after the later of the two
    dates; None without ``site_file_date`` or after the last session."""

    later = notice.later
    if later is None or not sessions or later < sessions[0]:
        return None  # before the copy's first session: T is not known
    at = bisect_right(sessions, later)
    return at if at < len(sessions) else None


def effective_of(rows: list[Change]) -> tuple[date | None, list[Change]]:
    """(the members' one ``effective_date``, or None; the rows that make it
    unclear: every row when one is NULL or they differ)."""

    found = {row.effective for row in rows}
    if not rows or None in found or len(found) > 1:
        return None, list(rows)
    return found.pop(), []


def sale_index(sessions: list[date], effective: date) -> int | None:
    """第 5 點: the session before the first session on or after
    ``effective``; None when that first session is after the copy's last."""

    e = bisect_left(sessions, effective)
    if e == 0 or e >= len(sessions):
        return None
    return e - 1


@dataclass
class Window:
    notice: Notice
    members: Members
    at: int | None  # T's index
    sale: int | None  # the sale day's index (None: after the copy)
    effective: date | None
    unclear: list[Change]
    # "site_file_null", "no_adds", "effective_unclear", "late", "same_buy_day"
    reason: str | None


def windows(ctx: Context) -> list[Window]:
    """Every periodic review as a window, by T (第 3～5 點, 實作釋義)."""

    sessions = ctx.panel.sessions
    out = []
    bought: set[int] = set()
    for notice in ctx.notices:
        t0 = time.perf_counter()
        members = members_of(notice)
        ctx.seconds["members"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        at = buy_index(sessions, notice)
        ctx.seconds["buy_day"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        adds = [row for row in notice.rows if row.action == ADD]
        effective, unclear = effective_of(adds)
        sale = None if effective is None else sale_index(sessions, effective)
        ctx.seconds["sale_day"] += time.perf_counter() - t0
        if notice.later is None:
            reason = "site_file_null"
        elif not adds:
            reason = "no_adds"
        elif effective is None:
            reason = "effective_unclear"
        elif at is not None and sale is not None and at + 1 >= sale:
            reason = "late"
        elif at is not None and at in bought:
            reason = "same_buy_day"
        else:
            reason = None
            if at is not None:
                bought.add(at)
        out.append(Window(notice, members, at, sale, effective, unclear, reason))
    return out


# --- the plan ---------------------------------------------------------------------


def segment_window(
    ctx: Context, segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None: the
    session after the first window's T in the segment (as P1's)."""

    sessions = ctx.panel.sessions
    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    if first_day is None:
        base = ex.start_index(sessions, spec["start"])
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    found = sorted(w.at for w in windows(ctx) if w.at is not None and w.at >= base)
    if not found:
        return None
    first = found[0] + 1
    return (first, last) if first <= last else None


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    dues: dict[int, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    windows: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    signal_days: int = 0
    event_days: int = 0


_pick_row = r15._pick_row


def _iso(sessions: list[date], at: int | None) -> str | None:
    return (
        sessions[at].isoformat() if at is not None and 0 <= at < len(sessions) else None
    )


def _base_row(sessions: list[date], w: Window) -> dict[str, Any]:
    n = w.notice
    return {
        "source_doc_id": n.doc_id,
        "announced_date": n.announced.isoformat(),
        "site_file_date": None if n.site_file is None else n.site_file.isoformat(),
        "site_file_null": n.site_file_null,
        "signal_date": _iso(sessions, w.at),
        "buy_date": _iso(sessions, None if w.at is None else w.at + 1),
        "effective_date": None if w.effective is None else w.effective.isoformat(),
        "sale_date": _iso(sessions, w.sale),
        "days": (w.sale - w.at) if w.at is not None and w.sale is not None else None,
        "tw50": w.members.tw50,
        "twmc100": w.members.twmc100,
        "downward": w.members.downward,
        "null_id": sum(1 for row in w.members.rows if row.instrument_id is None),
        "reason": w.reason,
    }


def plan_al1(
    ctx: Context, first: int, last: int, keep_rows=True, since: date | None = None
) -> Plan:
    """AL1 第 3～6、10 點: each window whose T+1 is in the segment; T's
    population's members, at most 20 by the hash, held to the sale day; the
    windows not bought are counted (one without T from ``since``, the
    segment's nominal start, else the first window's T)."""

    spec = HYPOTHESES["AL1"]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    low, high = since or sessions[first - 1], sessions[last]
    for w in windows(ctx):
        if w.at is None:
            if w.reason == "site_file_null" and low <= w.notice.announced <= high:
                out.skipped.append(_base_row(sessions, w))
            continue
        if not first - 1 <= w.at <= last - 1:
            continue
        row = _base_row(sessions, w)
        out.signal_days += 1
        if w.reason is not None:
            out.skipped.append(row)
            continue
        out.event_days += 1
        day = sessions[w.at]
        t0 = time.perf_counter()
        members = lib.universe(panel, day, MIN_LOTS)
        ctx.seconds["population"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        inside = {item.instrument_id for item, _k in members}
        candidates = [r for r in w.members.rows if r.instrument_id is not None]
        listed = [r for r in candidates if r.instrument_id in inside]
        listed.sort(key=lambda r: pr.tie_break(day, r.instrument_id))
        chosen = listed[:top]
        ctx.seconds["members"] += time.perf_counter() - t0
        due = w.sale if w.sale is not None and w.sale <= last else last + 1
        names = [r.instrument_id for r in chosen]
        gone = sum(1 for i in names if ctx.statuses.get(i) in DELISTED_STATUSES)
        row.update(
            {
                "members": len(members),
                "in_population": len(listed),
                "not_in_population": len(candidates) - len(listed),
                "names": len(names),
                "delisted": gone,
                "unsold": due > last,
            }
        )
        out.windows.append(row)
        if not keep_rows:
            continue
        out.picks[w.at + 1] = names
        out.population[w.at + 1] = [item.instrument_id for item, _ in members]
        out.dues[w.at + 1] = due
        for place, r in enumerate(chosen, 1):
            values = {"source_doc_id": w.notice.doc_id, "index_code": r.index_code,
                      "sale_date": _iso(sessions, w.sale),
                      "delisted": ctx.statuses.get(r.instrument_id) in DELISTED_STATUSES}  # fmt: skip
            out.rows.append(
                _pick_row(ctx, day, place, r.instrument_id, values,
                          pr.tie_break(day, r.instrument_id))
            )  # fmt: skip
    return out


_window_facts = r5._window_facts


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
    """(the hypothesis, the population): X7's account, each name the cash ÷ n
    (``top`` None: equal shares of the list), the same T+1 and sale days."""

    mine = ex.simulate_events(planned.picks, planned.dues, ctx.quote, first, last, None)
    population = ex.simulate_events(
        planned.population, planned.dues, ctx.quote, first, last, None
    )
    return mine, population


def window_facts(
    ctx: Context, planned: Plan, mine: pr.Simulation, first: int, last: int
) -> None:
    """第 10 點 on each bought window: the names not bought (limit up, or
    suspended／no bar) and the invested share at T+1's close."""

    sessions = ctx.panel.sessions
    for row in planned.windows:
        s = sessions.index(date.fromisoformat(row["buy_date"]))
        limit_up = not_tradable = 0
        for instrument_id in planned.picks.get(s, []):
            q = ctx.quote(instrument_id, s)
            if q is None or not q.tradable:
                not_tradable += 1
            elif q.locked_up:
                limit_up += 1
        row["limit_up"], row["not_tradable"] = limit_up, not_tradable
        row["invested"] = mine.invested[s - first] if first <= s <= last else None


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AL1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    ctx.seconds.clear()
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
    since = SEGMENTS[segment][0] or spec["start"][1]
    planned = plan_al1(ctx, first, last, keep_rows=not coverage_only, since=since)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    result["skipped"] = planned.skipped
    if coverage_only:
        result["windows"] = planned.windows
        return result
    mine, population = engines(ctx, name, planned, first, last)
    window_facts(ctx, planned, mine, first, last)
    result["windows"] = planned.windows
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


# --- the coverage ----------------------------------------------------------------


def coverage_of(ctx: Context, end: date) -> dict[str, Any]:
    """``--coverage-only``: every periodic review read (to the table's last
    one), its dates, T, the sale day and the counts; the population only
    for T on or before ``end`` (the panel's last day); no price."""

    sessions = ctx.panel.sessions
    out: dict[str, Any] = {"notices": [], "unclear_rows": [], "years": {}}
    for w in windows(ctx):
        row = _base_row(sessions, w)
        row["in_panel"] = w.at is not None and sessions[w.at] <= end
        row["before_start"] = (
            sessions[w.at] < AL1_START
            if w.at is not None
            else w.notice.announced < AL1_START
        )
        if row["in_panel"] and w.reason != "site_file_null":
            day = sessions[w.at]
            t0 = time.perf_counter()
            inside = {
                item.instrument_id
                for item, _k in lib.universe(ctx.panel, day, MIN_LOTS)
            }
            ctx.seconds["population"] += time.perf_counter() - t0
            ids = [
                r.instrument_id for r in w.members.rows if r.instrument_id is not None
            ]
            row["in_population"] = sum(1 for i in ids if i in inside)
            row["not_in_population"] = len(ids) - row["in_population"]
        else:
            row["in_population"] = row["not_in_population"] = None
        if w.at is None or sessions[w.at] > end:
            row["signal_date"] = row["buy_date"] = row["sale_date"] = None
            row["days"] = None
        out["notices"].append(row)
        for change in w.unclear:
            out["unclear_rows"].append(
                {"source_doc_id": w.notice.doc_id, "index_code": change.index_code,
                 "symbol": change.symbol,
                 "effective_date": None if change.effective is None
                 else change.effective.isoformat()}
            )  # fmt: skip
        year = out["years"].setdefault(str(w.notice.announced.year), [])
        year.append(
            {"source_doc_id": w.notice.doc_id,
             "announced_date": w.notice.announced.isoformat(),
             "site_file_date": row["site_file_date"]}
        )  # fmt: skip
    return out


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
        f"段長下限 {MIN_SEGMENT_DAYS.get(segment, '—')} 日；研究 DB 要有段內已下市公司。"
        f"探索段 t ≥ {threshold(MIN_T)}，驗證段 t ≥ {threshold(VALIDATION_MIN_T)}"
        f"（Bonferroni，累計 {CUMULATIVE} 個：1 − Φ(z)＝0.025 ÷ {CUMULATIVE}，寫死不重算）"
    )


def _watch_line(min_t: float) -> str:
    return (
        f"- 前瞻觀察：超額 > 0 但 t < {threshold(min_t)}（沒有 t 下限），且絕對報酬 > 0；"
        "只當紀錄，不算通過、不進產品"
    )


def _n(value: Any) -> str:
    return "—" if value is None else f"{value:,}"


def _skip_word(reason: str) -> str:
    """The report's wording of a window not bought."""

    return {
        "site_file_null": "`site_file_date` 是 NULL",
        "no_adds": "沒有 `add` 列",
        "effective_unclear": "納入列的 `effective_date` 不一致或是 NULL",
        "late": "T+1 已是或晚於賣出日",
        "same_buy_day": "和前面一個買的窗口 T 同一天",
    }[reason]


def window_lines(rows: list[dict[str, Any]]) -> list[str]:
    """第 10 點: each bought window."""

    head = ["`source_doc_id`", "T", "買進日（T+1）", "賣出日", "窗口長度", "臺灣50 納入",
            "中型100 納入", "（排除的向下納入）", "`instrument_id` 是 NULL", "不在母體",
            "名單檔數", "漲停買不到", "停牌或沒有日線", "之後下市", "投入比例"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | --- | --- | " + " | ".join("---:" for _ in head[4:]) + " |",
    ]
    for e in rows:
        cells = [e["source_doc_id"], e["signal_date"], e["buy_date"],
                 (e["sale_date"] or "副本之後") + ("（期末未賣）" if e.get("unsold") else ""),
                 _n(e["days"]), _n(e["tw50"]), _n(e["twmc100"]), _n(e["downward"]),
                 _n(e["null_id"]), _n(e.get("not_in_population")), _n(e.get("names")),
                 _n(e.get("limit_up")), _n(e.get("not_tradable")), _n(e.get("delisted")),
                 _pct(e.get("invested"), 1)]  # fmt: skip
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return lines


def skipped_lines(rows: list[dict[str, Any]]) -> list[str]:
    """實作釋義「AL1 的窗口」: the windows not bought, one line each."""

    if not rows:
        return ["沒有。"]
    lines = [
        "| `source_doc_id` | `announced_date` | `site_file_date` | T | 賣出日 | 原因 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for e in rows:
        lines.append(
            f"| {e['source_doc_id']} | {e['announced_date']} | {e['site_file_date'] or 'NULL'} "
            f"| {e['signal_date'] or '—'} | {e['sale_date'] or '—'} | {_skip_word(e['reason'])} |"
        )
    return lines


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
        f"- 假設：{spec['direction']}；{spec['label']}；上限 {spec['top']} 檔、持有到生效日前最後一個交易日收盤",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日（含窗口之間的現金日）",
        "- 判定的算法：全段每日組合報酬 − 每日母體報酬，窗口之間的現金日兩邊都是 0，只用這一種",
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
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}，"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            "",
        ]
    if result.get("windows") is not None:
        rows = result["windows"]
        names = [e["names"] for e in rows]
        invested = [e["invested"] for e in rows if e.get("invested") is not None]
        lines += [
            f"## 每個窗口（{name} 第 10 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["listed"] + "。",
            "",
            *window_lines(rows),
            "",
            f"買的窗口 {len(rows):,} 個；平均名單 "
            f"{lib.num(statistics.fmean(names) if names else None, 1)} 檔、平均投入比例 "
            f"{_pct(statistics.fmean(invested) if invested else None, 1)}；"
            f"`instrument_id` 是 NULL {sum(e['null_id'] for e in rows):,} 檔、"
            f"名單裡之後下市 {sum(e['delisted'] for e in rows):,} 檔。",
            "",
            "沒有買的窗口（實作釋義「AL1 的窗口」）：",
            "",
            *skipped_lines(result.get("skipped") or []),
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
    rows = result.get("windows")
    if rows is not None:
        row["windows"] = len(rows)
        row["skipped"] = len(result.get("skipped") or [])
        row["names"] = statistics.fmean(e["names"] for e in rows) if rows else None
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
        OVERLAP_NOTE["AL1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第二十八輪：AL1、AL2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AL1 是 X7 的帳戶（`explore_research.simulate_events`），買進日（T+1）與賣出日分開，"
        "窗口之間兩邊留現金；判定用全段每日組合報酬 − 每日母體報酬（現金日兩邊都是 0）；日數是有淨值的交易日",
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
        if row.get("windows") is not None:
            listed.append(
                f"- {name} 買的窗口 {row['windows']:,} 個、沒有買的窗口 {row['skipped']:,} 個、"
                f"平均名單 {lib.num(row.get('names'), 1)} 檔"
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
        "各假設的數字、每個窗口與沒有買的窗口見 `<代號>/summary.md`。",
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
    f"- AL1：{DEGENERATE['AL1']}",
    "- 每份定審公告一列（讀到表的最後一份，只讀日期與筆數）；T、買進日、賣出日、窗口長度與在不在母體只算 T 在探索段末以前的"
    "（panel 只讀到探索段末），之後的寫「—」；「T 早於起日」是 T 早於 2005-03-01、不買的公告；不跑模擬、不算報酬",
    "- 「不在母體」是 `instrument_id` 有值、T 日不在母體（`evidence_lib.universe`）的納入股；"
    "納入檔數是同一代號只算一次之後的，向下納入另列、不算在中型100 納入裡",
    "- 依年的份數數的是 `review_kind` 是 `periodic` 的全部 `source_doc_id`（只有 `reserve` 列的也算，備註寫「沒有 `add` 列」）；"
    "整份讀不到、表裡沒有任何列的定審不在裡面",
    "- 「納入列的 `effective_date` 不一致或是 NULL」看同一份公告的全部 `add` 列（兩個指數都算，含向下納入、"
    "`instrument_id` 是 NULL 與同代號重複的列，`reserve` 不算），逐列列出；"
    "和前面一個買的窗口 T 同一天的窗口，在「每份定審公告」的備註與「沒有買的窗口」寫出",
)


def notice_lines(rows: list[dict[str, Any]]) -> list[str]:
    head = ["`source_doc_id`", "`announced_date`", "`site_file_date`", "T", "買進日（T+1）",
            "`effective_date`", "賣出日", "窗口長度", "臺灣50 納入", "中型100 納入",
            "（排除的向下納入）", "在母體", "不在母體", "`instrument_id` 是 NULL", "備註"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | --- | --- | --- | --- | --- | "
        + " | ".join("---:" for _ in head[7:-1])
        + " | --- |",
    ]
    for e in rows:
        notes = []
        if e["before_start"]:
            notes.append("T 早於起日")
        if e["reason"]:
            notes.append(_skip_word(e["reason"]))
        cells = [e["source_doc_id"], e["announced_date"], e["site_file_date"] or "NULL",
                 e["signal_date"] or "—", e["buy_date"] or "—", e["effective_date"] or "—",
                 e["sale_date"] or "—", _n(e["days"]), _n(e["tw50"]), _n(e["twmc100"]),
                 _n(e["downward"]), _n(e["in_population"]), _n(e["not_in_population"]),
                 _n(e["null_id"]), "；".join(notes) or "—"]  # fmt: skip
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return lines


def year_lines(years: dict[str, list[dict[str, Any]]]) -> list[str]:
    lines = ["| 年 | 定審公告份數 | 各份（`source_doc_id`：`announced_date`／`site_file_date`） |",
             "| --- | ---: | --- |"]  # fmt: skip
    for year, rows in sorted(years.items()):
        listed = "、".join(
            f"{r['source_doc_id']}：{r['announced_date']}／{r['site_file_date'] or 'NULL'}"
            for r in rows
        )
        flag = "" if len(rows) == 4 else "（不是 4 份）"
        lines.append(f"| {year} | {len(rows):,}{flag} | {listed} |")
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    cov = body["notices"]
    site_null = [r for r in cov["notices"] if r["site_file_null"]]
    seconds = body.get("seconds", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AL1 資料覆蓋（不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 日線讀到 {body['read_until']}（探索段末）；`{CHANGES_TABLE}` 讀到 {body['notices_until']}；"
        f"副本最新交易日 {body['copy']['latest']}，alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有（沒有窗口）'}"
            for name, present in tables.items()
        ),
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、`{CHANGES_TABLE}` "
        f"{load_seconds.get('notices', 0):.1f} 秒、標的狀態 {load_seconds.get('statuses', 0):.1f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，日線 {body.get('bars', 0):,} 根",
        f"- 計算：買進日 {seconds.get('buy_day', 0.0):.3f} 秒、賣出日 {seconds.get('sale_day', 0.0):.3f} 秒、"
        f"納入股 {seconds.get('members', 0.0):.3f} 秒、母體 {seconds.get('population', 0.0):.1f} 秒",
        *COVERAGE_NOTES,
        "",
        "## 耗時（探索段的窗口）",
        "",
        *seconds_lines(body),
        "",
        "## 每份定審公告",
        "",
        *notice_lines(cov["notices"]),
        "",
        "## 納入列（同一份公告的全部 `add` 列）的 `effective_date` 不一致或是 NULL（逐列）",
        "",
    ]
    if cov["unclear_rows"]:
        lines += [
            "| `source_doc_id` | 指數 | 代號 | `effective_date` |",
            "| --- | --- | --- | --- |",
        ]
        lines += [
            f"| {r['source_doc_id']} | {r['index_code']} | {r['symbol']} | {r['effective_date'] or 'NULL'} |"
            for r in cov["unclear_rows"]
        ]
    else:
        lines.append("沒有。")
    lines += [
        "",
        f"## `site_file_date` 是 NULL 的公告：{len(site_null):,} 份",
        "",
        *(
            [
                f"- {r['source_doc_id']}（`announced_date` {r['announced_date']}）"
                for r in site_null
            ]
            or ["沒有。"]
        ),
        "",
        "## 依年的定審公告份數",
        "",
        *year_lines(cov["years"]),
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        lines += [
            f"## {name} 探索段的窗口（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            *window_lines(row["windows"]),
            "",
            "沒有買的窗口：",
            "",
            *skipped_lines(row["skipped"]),
            "",
        ]
    lines += [
        "同一份公告的納入列（全部 `add` 列）`effective_date` 不一致或是 NULL、`site_file_date` 是 NULL 的公告、"
        "沒有 `add` 列的定審、T 同一天的兩個窗口、2005～2025 有一年的定審不是 4 份，"
        "或有明顯斷點、`instrument_id` 是 NULL 或不在母體的比例異常的年份或窗口時，先在工具單提問、不跑探索段。",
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
    """``--coverage-only``: the reviews' dates and counts, the exploration's
    windows, no return."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    notices_end = SEGMENTS[USED][1]
    ctx = load(db, LOAD_FROM, end, out / RAW_DIR_NAME, notices_end=notices_end)
    loaded = time.monotonic() - started
    progress(f"loaded ({loaded:.1f}s)")
    header = _header(db, EXPLORATION, command, end)
    ctx.seconds.clear()
    notices = coverage_of(ctx, end)
    seconds = dict(ctx.seconds)
    hypotheses = {}
    for name in HYPOTHESES:
        result = run_portfolio(ctx, db, name, EXPLORATION, coverage_only=True)
        hypotheses[name] = {
            "window": result["window"],
            "windows": result.get("windows", []),
            "skipped": result.get("skipped", []),
            "seconds": result.get("seconds", {}),
        }
        progress(
            f"{name} coverage ({hypotheses[name]['seconds'].get('plan', 0.0):.1f}s)"
        )
    body = {
        **public(header),
        "coverage_only": True,
        "notices_until": notices_end.isoformat(),
        "tables": ctx.tables,
        "notices": notices,
        "seconds": seconds,
        "hypotheses": hypotheses,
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
    """The exploration and the validation need the table: without it there
    is no window."""

    return (
        [
            f"{db} has no {CHANGES_TABLE} table: run the exploration after its data is in "
            "(docs/spec/evidence.md 第二十八輪「需要的資料」)"
        ]
        if not has_table(db, CHANGES_TABLE)
        else []
    )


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
        help="exploration only: the periodic reviews' dates and counts and the "
        "time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AL1; runs once "
        "per tool version",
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
