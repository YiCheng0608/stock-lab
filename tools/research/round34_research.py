"""Round 34 of the new-strategy exploration: AU1 (#1294).

docs/spec/evidence.md 第三十四輪：AU1 and 第三十四輪實作釋義: the hypothesis
was registered (commit ``c1a01a98``, #1288, decision 7437008633) before anyone
ran AU1 on the ``events`` #1277 completed.  Nothing here is a command-line
option: a change of a definition is a new code.

AU1 is AB2 (``round20_research``, #1057) with only its input changed: the
``events`` rows #1277 added (``details_json.reread``) are read with the
others.  It is not in ``round20_research``, ``explore_research.HYPOTHESES``,
``trade_research.HYPOTHESES`` nor ``round4_research`` .. ``round33_research``:
their ``definitions_sha256`` hash the whole table, so adding it would make
the validation refuse the exploration reports already run, and AB2's ledger
entry refuses the same code twice.

Everything that decides the list is imported, not rewritten: the loading
(``explore_research.load_context``, its MOPS list), the population
(``evidence_lib.universe``), AB2's plan ``round20_research.plan_ab2`` (with
``no_news_20``／``news_days``, ``round5_research.momentum_20``, V2's and Y4's
lists ``round20_research.v2_names``／``y4_names`` and the later delisted
names), the engine ``portfolio_research.simulate`` (K 20), ``explore_judge``,
the gate, the ledgers and the ledger's write check (#899).  New here are only
the weekend rows of ``--coverage-only``, the code reuse count and the
questions before the exploration.

Each signal date T (after its close, only T's data and before):

- AU1: the members with ``no_news_20`` (no material information on any
  calendar day of (session T − 20, T]), ``momentum_20`` small first, 20,
  K 20.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.434 (84 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of dates, members and missing values and
the time of the features, no return at all.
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
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import mainstream_research as ms  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round7_research as r7  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round20_research as r20  # noqa: E402

VERSION = 1
DESIGN = "1294"
TOOL = "round34_research"
REGISTRATION_COMMIT = "c1a01a98"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1288#issuecomment-7437008633"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十四輪 門檻: 1 − Φ(z) = 0.025 ÷ 84, z = 3.4338, 3.434 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.434
ROUND = 34
ROUND_SIZE = 1
# the 83 of round 33's paragraph and AU1
CUMULATIVE = 84
# Every segment reads the copy from its start, as round10_research ..
# round33_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = r20.MIN_LOTS  # the population plan_ab2 takes
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
LOW = r5.LOW

# 共同 排序與同分, 第 3～5 點 (AB2's, word for word)
ORDER = (
    "by momentum_20 (round5_research.order_key), small first among the "
    "members with no_news_20, missing last and not dropped, ties by "
    "sha256(<T>:<instrument_id>); a condition missing does not qualify; both "
    "markets in one order (TWSE and TPEx, not ranked apart)"
)
SHORT_RULE = "cash, not filled"
SALE = (
    "K accounts (portfolio_research.simulate, K 20): bought at T+1's open, "
    "1/20 of the account's cash each, sold at the close of T+20; a name not "
    "bought (suspended, no bar, locked limit up) skipped and not filled; the "
    "population on the same rule"
)

# 第 1 點: the input (the only point not AB2's)
NEWS_SOURCE = r20.NEWS_SOURCE  # explore_research.load_context's MOPS list
NEWS_EVENT_TYPE = r20.NEWS_EVENT_TYPE
NEWS_READING = (
    "events where source and event_type are NEWS_SOURCE／NEWS_EVENT_TYPE and "
    "instrument_id is not null, by event_date (explore_research.load_context); "
    "details_json.reread not read (#1277's rows with the others); each "
    "instrument_id on its own (a transferred company's two rows not merged); "
    "event_date <= T"
)
# 第 2 點, 實作釋義 (round20_research's)
NEWS_SESSIONS = r20.NEWS_SESSIONS
NEWS_RULE = r20.NEWS_RULE
NEWS_MISSING = r20.NEWS_MISSING
MOMENTUM_RULE = (
    "round5_research.momentum_20 (V2's), small first among the members with "
    "no_news_20, missing last, not dropped"
)
# 共同 起日
OTC_ANCHOR = date(2007, 12, 3)  # the OTC bars the tools read
START_SESSIONS = r5.MOMENTUM_WINDOW + 1  # momentum_20 needs 21 bars
# 第 7 點: the listed parts
DELISTED_STATUS = r20.DELISTED_STATUS
V2, Y4 = r20.V2, r20.Y4  # the lists AU1 overlaps with
OVERLAP_RULE = (
    "|AU1's list ∩ the other's first 20| / AU1's names on the same T; a day "
    "without AU1's or the other's list not in the mean; V2 and Y4 as "
    "round20_research.v2_names／y4_names (round5_research／round7_research "
    "第 1 版)"
)
LISTED_RULES = (
    "no_news_20's members and share of T's population, by year; the list's "
    "later delisted names (instruments.status) over its names, by year"
)
CODE_REUSE_RULE = (
    "a listed name whose (exchange, symbol) has a code_reuse range of "
    "bar_exclusions.json holding T (first None: from the first bar); expected 0"
)
# --coverage-only: the weekend rows (第 6 點's size)
WEEKEND_SPLIT = date(2012, 4, 1)  # the research DB asks Monday to Friday from here
WEEKEND_RULE = (
    "rows whose event_date is a Saturday or a Sunday, by year, 2012 split at "
    "WEEKEND_SPLIT; the estimate (inferred): the weekend rows per weekday row "
    "before WEEKEND_SPLIT times the weekday rows after, less the weekend rows "
    "after"
)
# --coverage-only: the questions before the exploration (#1294 範圍第 4 項)
SHARE_FLOOR, SHARE_CEILING = 0.01, 0.99  # no_news_20's share of a year
BREAK_SHARE = 0.5  # a year below half of both years beside it
QUESTION_RULE = (
    "a year of the exploration whose no_news_20 share is < SHARE_FLOOR or > "
    "SHARE_CEILING; a year whose rows or instruments are < BREAK_SHARE of both "
    "years beside it (one beside it at the ends); a listed name with code reuse"
)

# The registration (docs 第三十四輪：AU1), word for word.  ``start`` as
# ``explore_research``.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AU1": {
        "engine": PORTFOLIO,
        "direction": "短期反轉：無消息（AB2 的新代號，定義照 AB2、只換輸入）",
        "label": "`no_news_20`（近 20 個交易日的日曆區間內沒有任何一則重大訊息）成立，依 `momentum_20`"
        "（20 日報酬）小者先",
        "rule": "daily",
        "condition": "no_news_20",
        "keys": (("momentum_20", LOW),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": 20,
        "start": ("session", OTC_ANCHOR, START_SESSIONS),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AU1": "定義照摘要與索引頁（[EconPapers](https://econpapers.repec.org/RePEc:eee:jfinec:v:70:y:2003:i:2:p:223-260)），"
    "未讀全文；消息的代理：文獻的消息是媒體標題，MOPS 重大訊息含很多例行公告（代子公司公告、股東會、取得資產），"
    "所以「無消息」比文獻嚴，大型股可能幾乎都有消息，看 `no_news_20` 成立的檔數與比例；"
    "文獻說效果集中在小型、流動性低的股票，母體的 20 日均量 ≥ 1,000 張會去掉一部分這類股票；"
    "存活者偏差：週末白天的公告不在 raw，這些公司在那幾天被當成無消息、可能進名單（對假設不利）；"
    "覆蓋統計（`--coverage-only` 的重大訊息依年則數）會把轉板股的 11,768 筆雙列算兩次，訊號與名單不受影響；"
    "和原 AB2 的關係：AU1 是 AB2 只換輸入的新代號，原 AB2 的結果照狀態紀錄的限制段保留、不重跑，"
    "AU1 是獨立的一次檢定；和 V2、Y4、X8 的關係同 AB2：V2、Y4 都是短期反轉，X8 用了同一張重大訊息表"
    "（只用庫藏股的主旨），AD1、AE1 也讀同一張表、只用一個主旨當事件，AU1 只用有無，看重疊比例",
}
# The degenerate cases as the code judges them (第三十四輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AU1": "`no_news_20` 沒有缺值：窗口內沒有重大訊息的列就是無消息；`momentum_20` 缺值（不足 21 根、收盤缺值，"
    "照 V2 的 `round5_research.momentum_20`）時排在成立的檔的最後、不剔除；"
    "T 往前不足 20 個全市場交易日時，窗口取到 `Panel.sessions` 的第一天（起日以後不會發生）；"
    "成立的不足 20 檔時餘額留現金，不以不成立的檔補",
}
OVERLAP_NOTE = {
    "AU1_V2": 'AU1 與 V2（`round5_research` 第 1 版的 `HYPOTHESES["V2"]`，同一個 T 算）每日名單的重疊比例：'
    "|AU1 的名單 ∩ V2 的前 20 名| ÷ AU1 當天的名單檔數；AU1 或 V2 當天沒有名單的日子不計。只列出、不判定",
    "AU1_Y4": 'AU1 與 Y4（`round7_research` 第 1 版的 `HYPOTHESES["Y4"]`，同一個 T 算）每日名單的重疊比例：'
    "|AU1 的名單 ∩ Y4 的前 20 名| ÷ AU1 當天的名單檔數；AU1 或 Y4 當天沒有名單的日子不計。只列出、不判定",
    "AU1_survivor": "- 存活者偏差（第 6 點）：下市股的 `pub` 列、轉板股舊段、collect 沒寫的列都已由 #1277 補；"
    "剩下週末白天的公告不在 raw（研究 DB 的 `t05st02` 從 2012 年 4 月起只查週一到週五），"
    "這些公司在那幾天被當成無消息、可能進名單，對假設不利（推論）；規模看 `--coverage-only` 的週末則數",
    "AU1_listed": "每天母體裡 `no_news_20` 成立的檔數與比例：成立的檔次 ÷ 母體檔次，依年加總。只列出、不判定",
    "AU1_delisted": "名單裡之後下市的檔次比例：每天名單裡標的 `status` 是 `delisted` 的檔次 ÷ 名單檔次，依年加總。"
    "只列出、不判定",
    "AU1_reuse": "名單裡代號重用的列：名單裡的檔的（交易所、代號）在日線排除清單有 `code_reuse` 區間且區間含 T 的列數，"
    "應為 0",
    "summary_only": "定義照摘要與索引頁，未讀全文",
}
FEATURE_LABELS = {
    "no_news_20": "近 20 日無重大訊息",
    "momentum_20": "20 日報酬",
}
PICK_FIELDS = {"AU1": ("no_news_20", "momentum_20")}
QUESTION_LABELS = {
    "share": "探索段某一年 `no_news_20` 成立的比例 < 1% 或 > 99%",
    "break": "重大訊息依年的則數或有公告的檔數比前後兩年都少一半以上",
    "code_reuse": "名單裡有代號重用的列（應為 0）",
}
# plan_ab2's overlap keys, as AU1's
OVERLAP_KEYS = {"AB2_V2": "AU1_V2", "AB2_Y4": "AU1_Y4"}


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "features": {
            "no_news_20": {
                "source": [NEWS_SOURCE, NEWS_EVENT_TYPE],
                "reading": NEWS_READING,
                "sessions": NEWS_SESSIONS,
                "window": NEWS_RULE,
                "missing": NEWS_MISSING,
            },
            "momentum_20": {
                "window": r5.MOMENTUM_WINDOW,
                "rule": MOMENTUM_RULE,
                "tool": [r5.VERSION, r5.definitions_sha256()],
            },
            # AB2's plan (no_news_20, news_days, plan_ab2, v2_names, y4_names),
            # its population and its lists: round20_research 第 1 版
            "ab2": [r20.HYPOTHESES["AB2"], r20.VERSION, r20.definitions_sha256()],
            "overlaps": {
                V2: [r5.HYPOTHESES[V2], r5.VERSION, r5.definitions_sha256()],
                Y4: [r7.HYPOTHESES[Y4], r7.VERSION, r7.definitions_sha256()],
                "rule": OVERLAP_RULE,
                "members": ms.MEMBERS_SHA256,
                "share": r10.VERSION,  # overlap_share／overlap_summary's tool
                "keys": OVERLAP_KEYS,
            },
            "listed": {
                "rules": LISTED_RULES,
                "delisted": DELISTED_STATUS,
                "code_reuse": CODE_REUSE_RULE,
                "statuses": r15.VERSION,  # load_statuses's tool
            },
            "coverage": {
                "weekend": [WEEKEND_SPLIT, WEEKEND_RULE],
                "questions": [SHARE_FLOOR, SHARE_CEILING, BREAK_SHARE, QUESTION_RULE],
                "labels": QUESTION_LABELS,
            },
        },
        "start": [OTC_ANCHOR, START_SESSIONS, _exclusions_sha256()],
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
        "engine": ex.VERSION,  # load_context, explore_judge, the gate
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the source and
    reading of ``events``, the 20 sessions and the calendar window with T,
    momentum_20 small first, N and K, the order with both markets, the
    start with the exclusions, AB2's tool, V2's and Y4's lists, the segments,
    the thresholds, the costs).  A changed tool needs a new exploration
    report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the context ------------------------------------------------------------------


Context = r20.Context


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel with the MOPS list (``explore_research.load_context``), the
    statuses and the member snapshots (Y4's) to ``end``, in
    ``round20_research``'s context so ``plan_ab2`` reads them as AB2's;
    nothing after ``end`` is read.  AB1's statements are not read."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    status_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    groups = ms.build_context(base.market, ms.read_members(members, end))
    return Context(
        base,
        statuses=statuses,
        groups=groups,
        load_seconds={
            "panel": panel_seconds,
            "statuses": status_seconds,
            "members": time.monotonic() - t0,
        },
    )


# --- the plan ---------------------------------------------------------------------


no_news_20 = r20.no_news_20
news_days = r20.news_days
plan_ab2 = r20.plan_ab2
delisted_summary = r20.delisted_summary
news_by_year = r20.news_by_year
overlap_summary = r10.overlap_summary
_window_facts = r5._window_facts


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    if first_day is None:
        base = ex.start_index(sessions, spec["start"])
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    first = base + 1
    return (first, last) if first <= last else None


def code_reuse_ranges() -> dict[tuple[str, str], list[tuple[date | None, date]]]:
    out: dict[tuple[str, str], list[tuple[date | None, date]]] = defaultdict(list)
    for item in lib.research_report().load_exclusions():
        if item.reason == "code_reuse" and item.symbol is not None:
            out[(item.exchange, item.symbol)].append((item.first, item.last))
    return dict(out)


def reused(ctx: Context, ranges, instrument_id: int, day: date) -> bool:
    exchange, symbol, _ = ctx.panel.symbols.get(instrument_id, ("", "", ""))
    for first, last in ranges.get((exchange, symbol), ()):
        if (first is None or first <= day) and day <= last:
            return True
    return False


def plan_au1(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows=True
) -> r20.Plan:
    """AU1 第 2～5、7 點: AB2's plan (``round20_research.plan_ab2``) on the
    signal dates ``first − 1`` .. ``last − 1``, its overlap keys as AU1's;
    the listed names with code reuse counted in the coverage."""

    planned = plan_ab2(ctx, spec, first, last, keep_rows=True)
    planned.overlap = {OVERLAP_KEYS[key]: v for key, v in planned.overlap.items()}
    ranges = code_reuse_ranges()
    sessions = ctx.panel.sessions
    for s, names in planned.picks.items():
        day = sessions[s - 1]
        found = sum(1 for i in names if reused(ctx, ranges, i, day))
        r15._add(planned.coverage[str(day.year)], "code_reuse", found)
    if not keep_rows:  # --coverage-only: the counts only
        planned.picks, planned.population, planned.rows = {}, {}, []
        planned.overlap, planned.delisted = {}, {}
    return planned


def weekend_by_year(ctx: Context) -> dict[str, Any]:
    """第 6 點's size (``--coverage-only``): the MOPS list's rows whose date is
    a Saturday or a Sunday, by year (2012 split at ``WEEKEND_SPLIT``), and
    the estimate of the weekend rows not asked after it (inferred)."""

    rows: dict[str, Counter] = defaultdict(Counter)
    parts: dict[str, Counter] = {"before": Counter(), "after": Counter()}
    for _at, _instrument_id, _title, listed in ctx.base.announcements:
        key = str(listed.year)
        if listed.year == WEEKEND_SPLIT.year:
            key += "-01～03" if listed < WEEKEND_SPLIT else "-04～12"
        weekend = listed.weekday() >= 5
        rows[key]["rows"] += 1
        rows[key]["weekend"] += weekend
        side = parts["before" if listed < WEEKEND_SPLIT else "after"]
        side["rows"] += 1
        side["weekend"] += weekend
    before, after = parts["before"], parts["after"]
    weekdays_before = before["rows"] - before["weekend"]
    ratio = before["weekend"] / weekdays_before if weekdays_before else None
    expected = None if ratio is None else ratio * (after["rows"] - after["weekend"])
    return {
        "years": {
            key: {"rows": c["rows"], "weekend": c["weekend"]}
            for key, c in sorted(rows.items())
        },
        "before": dict(before),
        "after": dict(after),
        "ratio": ratio,
        "expected_after": expected,
        "missed_after": None if expected is None else expected - after["weekend"],
    }


def questions(
    coverage: dict[str, Any], news: dict[str, dict[str, int]]
) -> dict[str, list[str]]:
    """#1294 範圍第 4 項「探索段前先提問」: the years and counts that call for
    a question before the exploration (empty lists: none)."""

    shares = [
        year
        for year, row in sorted(coverage.items())
        if row["members"]
        and not SHARE_FLOOR <= row.get("hits", 0) / row["members"] <= SHARE_CEILING
    ]
    years = sorted(news)
    exploration = set(coverage)
    breaks = []
    for at, year in enumerate(years):
        if year not in exploration:
            continue
        beside = [years[k] for k in (at - 1, at + 1) if 0 <= k < len(years)]
        for key in ("rows", "instruments"):
            value = news[year][key]
            if beside and all(value < BREAK_SHARE * news[b][key] for b in beside):
                breaks.append(f"{year} {key}")
    reuse = sum(row.get("code_reuse", 0) for row in coverage.values())
    return {
        "share": shares,
        "break": breaks,
        "code_reuse": [f"{reuse} rows"] if reuse else [],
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
    ctx: Context, name: str, planned: r20.Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population): K accounts, AB2's engine."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AU1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_au1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["coverage"] = planned.coverage
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        return result
    result["overlap"] = {
        key: overlap_summary(by_year) for key, by_year in planned.overlap.items()
    }
    result["delisted"] = delisted_summary(planned.delisted)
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
_share = r5._share
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
seconds_lines = r10.seconds_lines
_yearly_lines = r15._yearly_lines
_excess_line = r15._excess_line


def _round_line() -> str:
    return (
        f"- 比較次數：本輪 {ROUND_SIZE} 個、累計 {CUMULATIVE} 個；驗證段門檻 t ≥ "
        f"{threshold(VALIDATION_MIN_T)}（Bonferroni：1 − Φ(z)＝0.025 ÷ {CUMULATIVE}，寫死不重算）"
    )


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


def coverage_lines(coverage: dict[str, Any]) -> list[str]:
    head = ["年", "日數", "母體檔次", "`no_news_20` 成立的檔次", "（比例）",
            "其中之後下市的檔次", "成立的檔中 `momentum_20` 缺值", "名單檔次",
            "成立的不足 20 檔的訊號日", "沒有一檔成立的訊號日", "名單裡代號重用的列"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    for year, row in sorted(coverage.items()):
        members, hits = row["members"], row.get("hits", 0)
        lines.append(
            f"| {year} | {row['days']:,} | {members:,} | {hits:,} | {_share(hits, members)} "
            f"| {row.get('hits_delisted', 0):,} | {row.get('momentum_missing', 0):,} "
            f"| {row.get('names', 0):,} | {row.get('short_days', 0):,} "
            f"| {row.get('empty_days', 0):,} | {row.get('code_reuse', 0):,} |"
        )
    return lines


def news_lines(news: dict[str, dict[str, int]]) -> list[str]:
    lines = [
        "| 年 | 則數 | 有公告的檔數 | 其中之後下市的檔數 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, row in news.items():
        lines.append(
            f"| {year} | {row['rows']:,} | {row['instruments']:,} | {row['delisted']:,} |"
        )
    return lines


def weekend_lines(weekend: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 則數 | 週六、週日的則數 | （比例） |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, row in weekend["years"].items():
        lines.append(
            f"| {year} | {row['rows']:,} | {row['weekend']:,} "
            f"| {_share(row['weekend'], row['rows'])} |"
        )
    before, after = weekend["before"], weekend["after"]
    for label, part in (
        (f"{WEEKEND_SPLIT} 以前", before),
        (f"{WEEKEND_SPLIT} 起", after),
    ):
        rows, found = part.get("rows", 0), part.get("weekend", 0)
        lines.append(f"| {label} | {rows:,} | {found:,} | {_share(found, rows)} |")
    expected, missed = weekend["expected_after"], weekend["missed_after"]
    lines += [
        "",
        "**推論**（不是量到的數）：以 "
        f"{WEEKEND_SPLIT} 以前每一則平日公告對應的週末則數（{lib.num(weekend['ratio'], 4)}）"
        f"乘上 {WEEKEND_SPLIT} 起的平日則數，估 {WEEKEND_SPLIT} 起應有的週末則數約 "
        f"{lib.num(expected, 0)}，減去實際收到的 {after.get('weekend', 0):,} 則，"
        f"估漏掉約 {lib.num(missed, 0)} 則。週末公告的比例在兩段之間不變是假設。",
    ]
    return lines


def question_lines(found: dict[str, list[str]]) -> list[str]:
    lines = []
    for key, label in QUESTION_LABELS.items():
        hits = found.get(key) or []
        lines.append(f"- {label}：" + ("、".join(hits) if hits else "沒有"))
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
        OVERLAP_NOTE["AU1_survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、K＝{spec['hold']}",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        _round_line(),
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日",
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


def _delisted_lines(summary: dict[str, Any]) -> list[str]:
    lines = [
        "## 名單裡之後下市的比例（AU1 第 7 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["AU1_delisted"] + "。",
        "",
        "| 年 | 名單檔次 | 之後下市的檔次 | 比例 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, row in summary["years"].items():
        lines.append(
            f"| {year} | {row['names']:,} | {row['delisted']:,} | {_pct(row['share'], 1)} |"
        )
    lines += [
        f"| 全段 | {summary['names']:,} | {summary['delisted']:,} "
        f"| {_pct(summary['share'], 1)} |",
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
    for key, summary in (result.get("overlap") or {}).items():
        lines += _yearly_lines(
            f"## 和 {key.split('_')[1]} 的重疊（AU1 第 7 點）",
            OVERLAP_NOTE[key],
            summary,
            lambda v: _pct(v, 1),
        )
    if result.get("delisted"):
        lines += _delisted_lines(result["delisted"])
    if result.get("coverage"):
        lines += [
            "## 資料覆蓋（不含報酬）",
            "",
            OVERLAP_NOTE["AU1_listed"] + "；" + OVERLAP_NOTE["AU1_reuse"] + "。",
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
    for key, part in (result.get("overlap") or {}).items():
        row[f"overlap_{key.split('_')[1].lower()}"] = {
            k: part[k] for k in ("days", "mean")
        }
    if result.get("delisted"):
        row["delisted"] = {
            k: result["delisted"][k] for k in ("names", "delisted", "share")
        }
    if result.get("coverage"):
        members = sum(y["members"] for y in result["coverage"].values())
        hits = sum(y.get("hits", 0) for y in result["coverage"].values())
        row["hits_share"] = hits / members if members else None
        row["code_reuse"] = sum(
            y.get("code_reuse", 0) for y in result["coverage"].values()
        )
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
        OVERLAP_NOTE["AU1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十四輪：AU1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：組合引擎（`portfolio_research.simulate`，K＝20，同 AB2）；日數是有淨值的交易日",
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
        for other in (V2, Y4):
            part = row.get(f"overlap_{other.lower()}")
            if part:
                listed.append(
                    f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
                )
        if row.get("hits_share") is not None:
            listed.append(
                f"- {name} 母體裡 `no_news_20` 成立的比例：{_pct(row['hits_share'], 1)}"
            )
        if row.get("delisted"):
            part = row["delisted"]
            listed.append(
                f"- {name} 名單裡之後下市的比例：{_pct(part['share'], 1)}"
                f"（{part['delisted']:,}／{part['names']:,} 檔次）"
            )
        if row.get("code_reuse") is not None:
            listed.append(
                f"- {name} 名單裡代號重用的列：{row['code_reuse']:,}（應為 0）"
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
    "- 缺值比例的分母是母體檔次（每個訊號日的母體加總）；每個訊號日都數；不跑模擬、不算報酬",
    f"- AU1：{DEGENERATE['AU1']}。依年一列：「`no_news_20` 成立的檔次」與比例（分母是母體檔次）、"
    "其中標的 `status` 是 `delisted` 的檔次（之後下市）、成立的檔中 `momentum_20` 缺值的檔次、名單檔次、"
    "成立的不足 20 檔與沒有一檔成立的訊號日數、名單裡代號重用的列（應為 0）；"
    "`no_news_20`、`momentum_20` 是兩個特徵的計算時間，`v2_order`、`y4_order` 是同一個 T 算 V2、Y4 名單的時間"
    "（另列），`--coverage-only` 不算重疊比例與名單裡之後下市的比例，各段的 `summary.md` 才列",
    "- 重大訊息依清單日期（`event_date`）的年列則數、有公告的檔數與其中之後下市的檔數"
    "（`explore_research.load_context` 讀的 `events`，含 #1277 補的列，讀到探索段最後一天）；"
    "則數會把轉板股的 11,768 筆雙列算兩次（RESEARCH_DB「重複計到的工具」），訊號與名單不受影響",
    "- 週末則數：發言日期是週六、週日的列，依年；2012 年 4 月起研究 DB 只查週一到週五，2012 年分 1～3 月與 4～12 月兩列",
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AU1 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE["AU1_survivor"],
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 本輪 {body['round_size']} 個、累計 {body['cumulative']} 個；驗證段門檻 t ≥ "
        f"{threshold(body['validation_min_t'])}，t < {threshold(body['validation_min_t'])} 判「前瞻觀察」，沒有 t 下限",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel（含重大訊息清單）{load_seconds.get('panel', 0):.0f} 秒、標的狀態 "
        f"{load_seconds.get('statuses', 0):.0f} 秒、成員表 {load_seconds.get('members', 0):.0f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        *COVERAGE_NOTES,
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            *coverage_lines(row["coverage"]),
            "",
        ]
    lines += [
        "## 重大訊息依年（`events` 的 `material_information`，清單日期的年）",
        "",
        *news_lines(body["news"]),
        "",
        "## 週末的重大訊息（第 6 點的規模）",
        "",
        *weekend_lines(body["weekend"]),
        "",
        "## 探索段前先提問的三種情況",
        "",
        *question_lines(body["questions"]),
        "",
        "任一種不是「沒有」時，先在工具單提問、不跑探索段（2012 年 4 月週末查詢方式的改變是已知的，不算斷點）。",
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
        "members_sha256": ms.MEMBERS_SHA256,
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
    """``--coverage-only``: counts of the exploration, no return."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    loaded = time.monotonic() - started
    progress(f"loaded ({loaded:.1f}s)")
    header = _header(db, EXPLORATION, command, end)
    hypotheses = {}
    for name in HYPOTHESES:
        result = run_portfolio(ctx, db, name, EXPLORATION, coverage_only=True)
        row = {
            "window": result["window"],
            "coverage": result.get("coverage", {}),
            "seconds": result.get("seconds", {}),
        }
        hypotheses[name] = row
        progress(f"{name} coverage ({row['seconds'].get('plan', 0.0):.1f}s)")
    t0 = time.monotonic()
    news = news_by_year(ctx)
    weekend = weekend_by_year(ctx)
    news_seconds = time.monotonic() - t0
    body = {
        **public(header),
        "coverage_only": True,
        "hypotheses": hypotheses,
        "news": news,
        "weekend": weekend,
        "questions": questions(hypotheses["AU1"]["coverage"], news),
        "news_seconds": news_seconds,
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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument(
        "--db", required=True, help="the research DB (/research/stock.db)"
    )
    parser.add_argument("--out", required=True)
    parser.add_argument("--segment", required=True, choices=STAGES)
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument(
        "--members",
        help="the #779 member table (default: research/industry_members/"
        "industry_members_v1.json beside the DB); AU1's overlap with Y4 only",
    )
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: counts of dates, members and missing values "
        "and the time of the features, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AU1; it runs "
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
    members = Path(args.members) if args.members else ms.members_path(db)
    problems = [*er.refusals(db, args.min_free_gb), *ms.members_problems(members)]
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
            line = run_coverage(db, Path(args.out), members, command, progress=progress)
        else:
            line = run_exploration(
                db, Path(args.out), names, members, command, progress=progress
            )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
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
            members,
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
