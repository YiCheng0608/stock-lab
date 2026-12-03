"""Round 30 of the new-strategy exploration: AN1 (#1240).

docs/spec/evidence.md 第三十輪：AN1 and 第三十輪實作釋義: the hypothesis was
registered (commit ``6e28608b``, #1235, decision 7388834718) before anyone
ran a tool on the backfilled history.  Nothing here is a command-line option:
a change of a definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``
nor ``round4_research`` .. ``round29_research``: their ``definitions_sha256``
hash the whole table, so adding it would make the validation refuse the
exploration reports already run.  AN1 trades on the K daily accounts
(``portfolio_research.simulate``, as V1, Y2 and AJ1); the population, the
loading (``explore_research.load_context``), ``explore_judge``, the gate, the
ledgers and the ledger's write check are imported, so are
``explore_research.turnover_60`` with ``round29_research.turnover_shares``
(the rank share), V1's, Y2's and Z2's orders (``round5_research.rank``,
``round7_research.rank``, ``round8_research.rank`` on their own
``HYPOTHESES``), ``round10_research``'s ``overlap_share``／
``overlap_summary``, the members by year ``round23_research.delisted_by_year``
and the statuses ``round15_research.load_statuses``.  New here are only
``dt_ratio_60``, its four missing reasons and the listed numbers.

Each signal day T (after its close, only T−2's day trades and T's bars and
before):

- AN1: ``dt_ratio_60`` (the day-trade shares over the shares traded, summed
  over the item's own 60 non-suspended bars to T−2) small first, 20, K = 60.

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.424 (81 hypotheses) on the validation.  Before the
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
from array import array
from bisect import bisect_left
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
import round7_research as r7  # noqa: E402
import round8_research as r8  # noqa: E402
import round10_research as r10  # noqa: E402
import round15_research as r15  # noqa: E402
import round23_research as r23  # noqa: E402
import round29_research as r29  # noqa: E402

VERSION = 1
DESIGN = "1240"
TOOL = "round30_research"
REGISTRATION_COMMIT = "6e28608b"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1235#issuecomment-7388834718"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十輪 門檻: 1 − Φ(z) = 0.025 ÷ 81, z = 3.4239, 3.424 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.424
ROUND = 30
ROUND_SIZE = 1
# X1～X8, S1～S3, R1～R2, M1～M2, C1～C4, V1～V3, W1～W4, Y1～Y4, Z1～Z4, B1～B3,
# F1～F4, L1～L4, J1～J4, U1～U3, K1～K3, P1～P3, N1～N3, A1～A3, G1～G2, D1～D2,
# AB1～AB2, AD1, AE1, AF1～AF2, AG2, AH1, AJ1, AL1～AL2, AM1, AN1
CUMULATIVE = 81
# Every segment reads the copy from its start, as round10_research ..
# round29_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
LOW = r5.LOW

# 第 6 點 選股與調倉 (PR #1204 review 7366139579 必修 1: what is not
# filtered is in the hashed rule too)
ORDER = (
    "by the feature, small first (round5_research.order_key), a missing value "
    "not listed, ties by sha256(<T>:<instrument_id>); both markets ranked "
    "together, financials not left out"
)
SHORT_RULE = "cash, not filled"
SALE = (
    "K daily accounts (portfolio_research.simulate): chosen after T's close, "
    "bought at T+1's open, 1/20 of the account's cash each, held K sessions; "
    "one not bought is skipped, not replaced; the population on the same rule"
)
# 第 11 點: the members later delisted or transferred, listed by year
DELISTED_STATUSES = ("delisted", "transferred")

# AN1 第 2～5 點 (backend/app/models.py DayTradeDaily), 實作釋義
DT_TABLE = "day_trade_daily"
DT_FIELD = "day_trade_shares"
DT_AS_OF = "data_as_of"  # 實作釋義: a row is the bar of its data_as_of
DT_DATE = "trading_date"  # read for the coverage counts only
# the source of each market (第 2 點); an item's market is its instrument's
# exchange: a transfer is two instruments, each with its own bars
DT_SOURCES = {"TWSE": "twse_twtb4u", "TPEx": "tpex_intraday_stat"}
MARKET_RULE = (
    "the rows whose source is the one of the market of the item (its "
    "instrument's exchange); another market's row is not read"
)
AS_OF_RULE = (
    "a row is on the item's bar of the day of its data_as_of; a row without "
    "a bar that day is not read"
)
DUPLICATE_RULE = (
    "two or more rows of the item's source on one bar: that bar has no row "
    "(which one is the bar's is not known)"
)
# 第 2 點: the denominator is feature_evidence 第 3 版 day_trade_ratio's,
# the bar's volume (market_bars.volume, shares; evidence_lib.Series.volume)
VOLUME_RULE = "evidence_lib.Series.volume: market_bars.volume in shares, NULL as 0"
WINDOW = 60  # 第 3 點: 60 bars
LAG = 2  # 第 3 點: the window ends at T−2
WINDOW_RULE = (
    "the item's own non-suspended bars: T−LAG is the LAG-th non-suspended bar "
    "before T, the window the WINDOW non-suspended bars to T−LAG inclusive; a "
    "suspended bar is not counted, the window reaches back past it; not the "
    "market's sessions"
)
RATIO_RULE = "sum of day_trade_shares / sum of the volumes over the window"
# 第 5 點 and 實作釋義: the four missing reasons, the first one that holds
# counted (one reason per item): too few bars first (nothing else can be
# read), then a bar without a row, a row with NULL, the volumes' sum ≤ 0
MISSING_ORDER = ("short", "no_row", "null", "volume")
MISSING_RULES = {
    "short": "fewer than WINDOW non-suspended bars to T−LAG inclusive",
    "no_row": "a bar of the window without a row (no row is no data, not 0)",
    "null": "a bar of the window whose day_trade_shares is NULL",
    "volume": "the sum of the window's volumes <= VOLUME_MIN",
}
VOLUME_MIN = 0
ZERO_RULE = "0 (no day-trade share in the window) is valued and ranked first"
START_ANCHOR = date(2016, 7, 1)  # 第 8 點: the 62nd session from 2016-07-01
START_SESSIONS = 62
# 第 11 點: the list's rank in the population by 60-day mean turnover
# (round29_research.turnover_shares), its median and the two ends counted
TURNOVER = "turnover_60"
TURNOVER_RULE = (
    "explore_research.turnover_60 on T; a name's rank share is (the "
    "population's valued turnover_60 below it + 1) / the population's valued "
    "turnover_60 (the smallest 1/n, the largest 1); the median over the names "
    "valued"
)
LOW_SHARE = 0.2  # the smallest fifth, counted (listed only)
HIGH_SHARE = 0.8  # the largest fifth (above it), counted (listed only)
# 第 11 點, 實作釋義「重疊比例只列出」: V1, Y2 and Z2 on their own tools
V1, Y2, Z2 = "V1", "Y2", "Z2"
OVERLAP_RULE = (
    "the first top names of each list's own rank (its tool's HYPOTHESES) of "
    "T's population; |AN1 ∩ it| / AN1's names, a day without AN1's list not "
    "averaged"
)
# 第 11 點: the population's dt_ratio_60 median before and after the cut of
# the day-trade tax (T before TAX_CUT, T on or after it)
TAX_CUT = date(2017, 4, 28)
MEDIAN_RULE = (
    "each signal day the median of the population's valued dt_ratio_60; "
    "before (T < TAX_CUT) and after (T >= TAX_CUT) the median of those days' "
    "medians"
)

# The registration (docs 第三十輪：AN1), word for word.  ``start`` as
# ``explore_research``: ("session", anchor, n) is the n-th session counting the
# anchor (or the first session after it) as the first.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AN1": {
        "engine": PORTFOLIO,
        "direction": "散戶投機交易",
        "label": "`dt_ratio_60`（T−2 往前 60 根非停牌日線的當沖成交股數合計 ÷ 同 60 根的成交股數合計）"
        "小者先取 20 檔",
        "rule": "daily",
        "keys": (("dt_ratio_60", LOW),),
        "short": SHORT_RULE,
        "top": 20,
        "hold": 60,
        "start": ("session", START_ANCHOR, START_SESSIONS),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AN1": "定義照摘要與索引頁，未讀全文；台股沒有直接證據：Han & Kumar 用的是美股的散戶（小額成交）占比，"
    "不是當沖，台股沒有找到以當沖比預測之後報酬的研究，以當沖比代理散戶投機是推論；"
    "只做多那一邊較弱：文獻的報酬差多半來自高占比那一端跑輸，只做多的低占比這一端是不是贏母體，文獻沒有分開的證據；"
    "小型股、低交易量與大型權值股的傾斜：當沖比低的可能是沒人關注、交易冷清的股票（和 Y2、U1、W1 有關），"
    "也可能是大型權值股（和 X5 有關）；母體 20 日均量 ≥ 1,000 張擋掉最冷的，看名單的成交金額名次分位；"
    "制度變化：2017-04-28 起當沖證交稅減半、之後延長，當沖比整體水準會跳，排序是同一天的橫斷面，看降稅前後的中位數；"
    "探索段約 3 年多，比前幾輪短；"
    "之後下市的上櫃股有列的比例較低（2016～2023 年 7 月 50%～65%，現存 73%～79%），照第 5 點缺值、不進名單；"
    "和 Z2 的關係：Han & Kumar 的解釋（散戶偏好彩券型股票）和 Z2 相近，統籌決定不算同一機制，看重疊比例",
}
# The degenerate cases as the code judges them (第三十輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AN1": "窗口數的是這一檔自己的非停牌日線（不數全市場交易日）：T−2 是 T 往前第 2 根非停牌日線，"
    "窗口是 T−2（含）往前 60 根非停牌日線，停牌的根不算、往前補；當沖表的列以 `data_as_of` 對到同一天的日線，"
    "只讀標的自己市場的來源（上市 `twse_twtb4u`、上櫃 `tpex_intraday_stat`），另一個市場的列不讀，"
    "同一根日線有兩列以上時那一根當作沒有列；轉板在研究 DB 是兩個標的，各讀各自市場的列、各數各自的日線，"
    "轉板後的標的從轉板日起前 61 個 T（約 3 個月）記不足 60 根；"
    "缺值的原因分四種，依序判、每檔只算第一個：不足 60 根（T−2（含）往前的非停牌日線不到 60 根）、"
    "60 根中任一根沒有列、任一根 `day_trade_shares` 是 NULL、60 根的成交股數合計 ≤ 0；"
    '缺值的不進名單；`dt_ratio_60` 是 0 是有值、排最前；同值照 `sha256("<T>:<instrument_id>")` 排；'
    "有值的不足 20 檔時餘額留現金，不以缺值補；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AN1_V1": 'AN1 與 V1（`round5_research` 第 1 版的 `HYPOTHESES["V1"]`：`vol_60` 小者先，同一個 T 算）每天名單的重疊比例：'
    "|AN1 的名單 ∩ V1 的前 20 名| ÷ AN1 當天的名單檔數；AN1 或 V1 當天沒有名單的日子不計入平均。只列出、不判定",
    "AN1_Y2": 'AN1 與 Y2（`round7_research` 第 1 版的 `HYPOTHESES["Y2"]`：`turnover_cv_240` 小者先，同一個 T 算）每天名單的重疊比例：'
    "|AN1 的名單 ∩ Y2 的前 20 名| ÷ AN1 當天的名單檔數；AN1 或 Y2 當天沒有名單的日子不計入平均。只列出、不判定",
    "AN1_Z2": 'AN1 與 Z2（`round8_research` 第 1 版的 `HYPOTHESES["Z2"]`：`skew_240` 小者先，同一個 T 算）每天名單的重疊比例：'
    "|AN1 的名單 ∩ Z2 的前 20 名| ÷ AN1 當天的名單檔數；AN1 或 Z2 當天沒有名單的日子不計入平均。只列出、不判定",
    "delisted": "依年（T 的年）列母體裡 `status` 是 `delisted`／`transferred` 的檔次（每個訊號日數一次）與其中 "
    "`dt_ratio_60` 缺值的檔次，另列其他檔次（現存股）的缺值比例對照。只列出、不判定",
    "listed": "每天的檔數與平均投入比例：有值的檔數是取前 20 名之前，名單檔數是取前 20 名之後，"
    "投入比例是買進那天（T+1）收盤時部位占淨值的比例（60 份子帳戶合計）；"
    "缺值的檔數分四種原因；名單裡上市、上櫃的檔數以標的所屬交易所（`instruments.exchange`）數。只列出、不判定",
    "turnover": "名單在母體「60 日平均成交金額」（`explore_research.turnover_60`，T 日（含）以前 60 根）的名次分位："
    "每檔是（母體中 `turnover_60` 有值、比它小的檔數 + 1）÷ 母體中 `turnover_60` 有值的檔數（最小的是 1／n、最大的是 1），"
    "名單裡 `turnover_60` 缺值的不算；每天取名單的中位數，全段與依年取所有名單檔次的中位數，"
    "另數名次分位 ≤ 0.2（最小的五分之一）與 > 0.8（最大的五分之一）的檔次。只列出、不判定",
    "tax": "2017-04-28 當沖降稅前後的 `dt_ratio_60` 母體中位數：每個訊號日取母體中 `dt_ratio_60` 有值的中位數，"
    "T 在 2017-04-28 之前與之後（含）各取那些日子的中位數的中位數。窗口停在 T−2、往前 60 根，"
    "降稅後約 60 個交易日內的 T，窗口還含降稅前的日子。只列出、不判定",
    "AN1_survivor": "- 存活者偏差（AN1）：當沖表依當天的當沖標的名單產生，含之後下市的公司；"
    "但之後下市的上櫃股有列的比例較低（2016～2023 年 7 月 50%～65%，現存 73%～79%，RESEARCH_DB「借券賣出與當沖（#1089）」），"
    "照第 5 點缺值、不進名單。不另列對照基準；依年的下市、轉板股缺值檔次在 "
    "`AN1/summary.md` 的「依年的下市、轉板股」",
}
PICK_FIELDS = {"AN1": ("dt_ratio_60", "day_trade_shares", "volume", "turnover_share")}
COVERAGE_KEYS = {"AN1": MISSING_ORDER}
OTHERS = (V1, Y2, Z2)


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "delisted_statuses": list(DELISTED_STATUSES),
        # the account (portfolio_research.simulate, X4's): its module's version
        # and the tool of X4 and turnover_60 (portfolio_research has no
        # definitions hash)
        "simulate": [pr.VERSION, ex.VERSION, ex.definitions_sha256()],
        "features": {
            "dt_ratio_60": {
                "table": [DT_TABLE, DT_FIELD, DT_AS_OF, DT_DATE],
                "sources": DT_SOURCES,
                "market": MARKET_RULE,
                "as_of": AS_OF_RULE,
                "duplicate": DUPLICATE_RULE,
                "volume": VOLUME_RULE,
                "window": [WINDOW, LAG, WINDOW_RULE],
                "ratio": RATIO_RULE,
                "missing": [list(MISSING_ORDER), MISSING_RULES, VOLUME_MIN],
                "zero": ZERO_RULE,
                "states": [NO_ROW, NULL, VALUED],
            },
            "listed": {
                "turnover": [
                    TURNOVER,
                    TURNOVER_RULE,
                    LOW_SHARE,
                    HIGH_SHARE,
                    ex.TURNOVER_WINDOW,
                    ex.TURNOVER_AVAILABLE,
                    # round29_research.turnover_shares
                    [r29.VERSION, r29.definitions_sha256()],
                ],
                "tax": [TAX_CUT, MEDIAN_RULE],
            },
            "overlaps": {
                V1: [r5.HYPOTHESES[V1], r5.VERSION, r5.definitions_sha256()],
                Y2: [r7.HYPOTHESES[Y2], r7.VERSION, r7.definitions_sha256()],
                Z2: [r8.HYPOTHESES[Z2], r8.VERSION, r8.definitions_sha256()],
                "lists": list(OTHERS),
                "rule": OVERLAP_RULE,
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
        # the wording of the missing reasons and the lists (report only, hashed
        # so the static check of #945 needs no exemption)
        "labels": [MISSING_LABELS, OTHER_LABELS],
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the definition,
    AN1's table, fields, the two sources, the row of the item's market on the
    bar of its data_as_of, a duplicate's rule, the volume, the window of 60
    own non-suspended bars to T−2, sum over sum, the four missing reasons and
    their order, 0 valued, small first, N, K, the start, the order with both
    markets together and financials kept, the account with its tool's hash,
    turnover_60 and the rank share, V1's, Y2's and Z2's lists with their
    tools' hashes, the overlap's tool, the tax cut, the segments, the costs).
    A changed tool needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------

has_table = r23.has_table

# the state of the row of an item's bar (``DayTrades.state``)
NO_ROW, NULL, VALUED = 0, 1, 2


@dataclass
class DayTrades:
    """One item's ``day_trade_shares`` by its bar index (``shares[k]``, 0 when
    not valued) and the state of the row of that bar."""

    shares: array
    state: bytearray


@dataclass
class Window:
    """One item's sums over its non-suspended bars, in their order:
    ``before[k]`` is the count of non-suspended bars before bar k, and the
    running sums (``volume[j]``, ``shares[j]``, ``no_row[j]``, ``null[j]``:
    over the first j of them)."""

    before: array
    volume: array
    shares: array
    no_row: array
    null: array


def load_day_trades(
    db: Path, panel: lib.Panel, end: date
) -> tuple[dict[int, DayTrades], Counter]:
    """AN1 第 2 點, 實作釋義: the rows of ``day_trade_daily`` whose
    ``data_as_of`` is to ``end`` (none after it read), each instrument's own
    market source only, on its bar of the day of ``data_as_of``; and the rows
    not used (another market's, a day without a bar, two on one bar)."""

    out: dict[int, DayTrades] = {}
    skipped: Counter = Counter()
    if not has_table(db, DT_TABLE):
        return out, skipped
    seen: dict[int, set[int]] = {}
    duplicates: dict[int, set[int]] = {}
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            f"select instrument_id, {DT_AS_OF}, {DT_FIELD}, source "
            f"from {DT_TABLE} where {DT_AS_OF} >= ? and {DT_AS_OF} <= ?",
            (LOAD_FROM.isoformat(), end.isoformat()),
        )
        for instrument_id, day, value, source in rows:
            item = panel.series.get(instrument_id)
            if item is None:
                skipped["no_series"] += 1
                continue
            exchange = panel.symbols.get(instrument_id, ("", "", ""))[0]
            if DT_SOURCES.get(exchange) != source:
                skipped["other_market"] += 1  # not mixed
                continue
            k = item.position.get(date.fromisoformat(day))
            if k is None:
                skipped["no_bar"] += 1
                continue
            found = out.get(instrument_id)
            if found is None:
                size = len(item.dates)
                found = DayTrades(array("d", [0.0]) * size, bytearray(size))
                out[instrument_id] = found
            mine = seen.setdefault(instrument_id, set())
            if k in mine:
                duplicates.setdefault(instrument_id, set()).add(k)
                skipped["duplicate"] += 1
                continue
            mine.add(k)
            if value is None:
                found.state[k] = NULL
            else:
                found.state[k] = VALUED
                found.shares[k] = float(value)
    finally:
        con.close()
    for instrument_id, bars in duplicates.items():  # DUPLICATE_RULE
        found = out[instrument_id]
        for k in bars:
            found.state[k] = NO_ROW
            found.shares[k] = 0.0
    return out, skipped


def table_facts(db: Path, end: date) -> dict[str, int | None]:
    """第 4 項 (``--coverage-only``): the rows to ``end`` whose
    ``trading_date`` is not their ``data_as_of``, and the rows of an item and
    a day (``trading_date``) that both sources have; None without the table."""

    if not has_table(db, DT_TABLE):
        return {"rows": None, "as_of_differs": None, "both_sources": None}
    con = lib.connect_read_only(db)
    try:
        bounds = (LOAD_FROM.isoformat(), end.isoformat())
        where = f"where {DT_AS_OF} >= ? and {DT_AS_OF} <= ?"
        total, differs = con.execute(
            f"select count(*), coalesce(sum({DT_DATE} != {DT_AS_OF}), 0) "
            f"from {DT_TABLE} {where}",
            bounds,
        ).fetchone()
        both = con.execute(
            f"select coalesce(sum(n), 0) from (select count(*) as n from {DT_TABLE} "
            f"{where} group by instrument_id, {DT_DATE} "
            "having count(distinct source) > 1)",
            bounds,
        ).fetchone()[0]
    finally:
        con.close()
    return {"rows": total, "as_of_differs": differs, "both_sources": both}


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes, the
    turnovers), the day trades, the instruments' status and the contexts
    ``round5_research`` (V1), ``round7_research`` (Y2) and
    ``round8_research`` (Z2) rank with (the same base).  One panel."""

    base: ex.Context
    trades: dict[int, DayTrades] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    facts: dict[str, int | None] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    windows: dict[int, Window] = field(default_factory=dict)
    v1: r5.Context | None = None
    y2: r7.Context | None = None
    z2: r8.Context | None = None

    def __post_init__(self) -> None:
        if self.v1 is None:
            self.v1 = r5.Context(self.base)
        if self.y2 is None:
            self.y2 = r7.Context(self.base)
        if self.z2 is None:
            self.z2 = r8.Context(self.base)

    @property
    def market(self) -> pr.Market:
        return self.base.market

    @property
    def panel(self) -> lib.Panel:
        return self.base.market.panel

    def quote(self, instrument_id: int, s: int) -> pr.Quote | None:
        return self.base.quote(instrument_id, s)


def load(db: Path, start: date, end: date, raw_dir: Path) -> Context:
    """The panel, the day trades and the statuses to ``end``; nothing after
    ``end`` is read."""

    started = time.monotonic()
    base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    trades, skipped = load_day_trades(db, base.market.panel, end)
    facts = table_facts(db, end)
    trades_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    statuses = r15.load_statuses(db)
    return Context(
        base,
        trades,
        statuses,
        tables={DT_TABLE: has_table(db, DT_TABLE)},
        skipped=dict(skipped),
        facts=facts,
        load_seconds={
            "panel": panel_seconds,
            "day_trades": trades_seconds,
            "statuses": time.monotonic() - t0,
        },
    )


# --- AN1: dt_ratio_60 ---------------------------------------------------------------


@dataclass(frozen=True)
class DtRatio:
    value: float | None
    reason: str | None = None  # one of MISSING_ORDER, or None
    shares: float | None = None  # the window's sums (valued only)
    volume: float | None = None


def window_of(ctx: Context, item: lib.Series) -> Window:
    """The item's running sums over its non-suspended bars (built once)."""

    found = ctx.windows.get(item.instrument_id)
    if found is not None:
        return found
    trades = ctx.trades.get(item.instrument_id)
    before, count = array("i"), 0
    volume, shares = array("d", [0.0]), array("d", [0.0])
    no_row, null = array("i", [0]), array("i", [0])
    for k in range(len(item.dates)):
        before.append(count)
        if item.is_suspended(k):
            continue
        count += 1
        state = NO_ROW if trades is None else trades.state[k]
        volume.append(volume[-1] + item.volume[k])
        shares.append(shares[-1] + (trades.shares[k] if state == VALUED else 0.0))
        no_row.append(no_row[-1] + (state == NO_ROW))
        null.append(null[-1] + (state == NULL))
    found = ctx.windows[item.instrument_id] = Window(
        before, volume, shares, no_row, null
    )
    return found


def dt_ratio_60(ctx: Context, item: lib.Series, k: int) -> DtRatio:
    """AN1 第 3～5 點 on the item's bar ``k`` (T): its own non-suspended bars,
    the window of WINDOW to T−LAG; the first missing reason of MISSING_ORDER."""

    sums = window_of(ctx, item)
    j = sums.before[k]  # the non-suspended bars before T
    if j - LAG + 1 < WINDOW:  # T−LAG is the (j − LAG + 1)-th of them
        return DtRatio(None, "short")
    hi, lo = j - LAG + 1, j - LAG + 1 - WINDOW  # the window is bars[lo:hi]
    if sums.no_row[hi] - sums.no_row[lo]:
        return DtRatio(None, "no_row")
    if sums.null[hi] - sums.null[lo]:
        return DtRatio(None, "null")
    volume = sums.volume[hi] - sums.volume[lo]
    if not volume > VOLUME_MIN:
        return DtRatio(None, "volume")
    shares = sums.shares[hi] - sums.shares[lo]
    return DtRatio(shares / volume, None, shares, volume)


# --- the plans --------------------------------------------------------------------


def segment_window(
    sessions: list[date], segment: str, spec: dict[str, Any]
) -> tuple[int, int] | None:
    """(first, last) index of the sessions with an equity value, or None
    (``round26_research``'s ``segment_window`` on this tool's segments): the
    exploration's first signal day is the registered start, a later
    segment's the session before its first day, never before the start."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_left(sessions, last_day + timedelta(days=1)) - 1
    start = ex.start_index(sessions, spec["start"])
    if start is None:
        return None
    if first_day is None:
        base = start
    else:
        base = max(max(bisect_left(sessions, first_day), 1) - 1, start)
    first = base + 1
    return (first, last) if first <= last else None


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    signal_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    turnover: dict[str, list[float]] = field(default_factory=dict)
    medians: list[tuple[date, float]] = field(default_factory=list)
    days: list[dict[str, Any]] = field(default_factory=list)


_year = r15._year
_add = r15._add
_pick_row = r15._pick_row
_timed = r23._timed
delisted_by_year = r23.delisted_by_year
turnover_shares = r29.turnover_shares
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
_window_facts = r5._window_facts


def _gone(ctx: Context, members, missing: set[int]) -> tuple[int, int]:
    """(the members whose status is in this module's DELISTED_STATUSES, those
    with ``dt_ratio_60`` missing): ``round23_research._gone`` on the constant
    hashed here."""

    gone = gone_missing = 0
    for item, _k in members:
        if ctx.statuses.get(item.instrument_id) in DELISTED_STATUSES:
            gone += 1
            gone_missing += item.instrument_id in missing
    return gone, gone_missing


def _exchange(ctx: Context, instrument_id: int) -> str:
    return ctx.panel.symbols.get(instrument_id, ("", "", ""))[0]


def v1_names(ctx: Context, day: date, members) -> set[int]:
    """V1's list on ``day`` (``round5_research`` 第 1 版的定義, not rewritten)."""

    def run() -> set[int]:
        spec = r5.HYPOTHESES[V1]
        rows = r5.rank(ctx.v1, spec, day, members).rows
        return {row[0] for row in rows[: spec["top"]]}

    return _timed(ctx, "v1_order", run)


def y2_names(ctx: Context, day: date, members) -> set[int]:
    """Y2's list on ``day`` (``round7_research`` 第 1 版的定義, not rewritten)."""

    def run() -> set[int]:
        spec = r7.HYPOTHESES[Y2]
        rows = r7.rank(ctx.y2, spec, day, members).rows
        return {row[0] for row in rows[: spec["top"]]}

    return _timed(ctx, "y2_order", run)


def z2_names(ctx: Context, day: date, members) -> set[int]:
    """Z2's list on ``day`` (``round8_research`` 第 1 版的定義, not rewritten)."""

    def run() -> set[int]:
        spec = r8.HYPOTHESES[Z2]
        rows = r8.rank(ctx.z2, spec, day, members).rows
        return {row[0] for row in rows[: spec["top"]]}

    return _timed(ctx, "z2_order", run)


def other_names(ctx: Context, day: date, members) -> dict[str, set[int]]:
    return {
        V1: v1_names(ctx, day, members),
        Y2: y2_names(ctx, day, members),
        Z2: z2_names(ctx, day, members),
    }


def turnover_of(ctx: Context, item: lib.Series, k: int) -> float | None:
    """``explore_research.turnover_60`` of the member on T (its bar ``k``)."""

    return ex.turnover_60(ctx.base, item, k)


def plan(ctx: Context, name: str, first: int, last: int, keep_rows=True) -> Plan:
    """AN1 第 1～6、11 點: each signal day ``first − 1`` .. ``last − 1``,
    ``dt_ratio_60`` in T's population small first, 20, a missing value not
    listed; the listed counts, the turnover rank shares, the population's
    median and V1's, Y2's and Z2's lists on the same day (only T's data and
    before is read, the day trades to T−2)."""

    spec = HYPOTHESES[name]
    panel = ctx.panel
    sessions = panel.sessions
    out = Plan(overlap={f"{name}_{other}": {} for other in OTHERS})
    top = spec["top"]
    keys = tuple(spec["keys"])
    feature = keys[0][0]
    for at in range(first - 1, last):
        day = sessions[at]
        members = lib.universe(panel, day, MIN_LOTS)
        year = _year(out.coverage, day, len(members))
        out.signal_days += 1
        t0 = time.perf_counter()
        rows, reasons = [], Counter()
        for item, k in members:
            got = dt_ratio_60(ctx, item, k)
            reasons[got.reason] += 1
            rows.append((item, k, got, pr.tie_break(day, item.instrument_id)))
        ctx.seconds[feature] += time.perf_counter() - t0
        listed = [row for row in rows if row[2].value is not None]
        listed.sort(key=lambda row: r5.order_key({feature: row[2].value}, keys, row[3]))
        chosen = listed[:top]
        values = [row[2].value for row in listed]
        median = statistics.median(values) if values else None
        missing = {
            item.instrument_id for item, _k, got, _t in rows if got.value is None
        }
        gone, gone_missing = _gone(ctx, members, missing)
        names = [item.instrument_id for item, _k, _g, _t in chosen]
        markets = Counter(_exchange(ctx, i) for i in names)

        def shares() -> dict[int, float]:
            found = {}
            for item, k in members:
                value = turnover_of(ctx, item, k)
                if value is not None:
                    found[item.instrument_id] = value
            return turnover_shares(found)

        ranks = _timed(ctx, TURNOVER, shares)
        mine = [ranks[i] for i in names if i in ranks]
        others = other_names(ctx, day, members)
        entry = {
            "signal_date": day.isoformat(),
            "members": len(members),
            "valued": reasons[None],
            **{key: reasons[key] for key in COVERAGE_KEYS[name]},
            "zero": sum(1 for v in values if v == 0),
            "median": median,
            "names": len(chosen),
            "twse": markets["TWSE"],
            "tpex": markets["TPEx"],
            "delisted": gone,
            "delisted_missing": gone_missing,
            "turnover_valued": len(mine),
            "turnover_median": statistics.median(mine) if mine else None,
            "turnover_low": sum(1 for v in mine if v <= LOW_SHARE),
            "turnover_high": sum(1 for v in mine if v > HIGH_SHARE),
            **{
                f"{other.lower()}_common": len(set(names) & others[other])
                for other in OTHERS
            },
            **{f"{other.lower()}_names": len(others[other]) for other in OTHERS},
        }
        for key in ("valued", *COVERAGE_KEYS[name], "zero", "names", "twse", "tpex",
                    "delisted", "delisted_missing"):  # fmt: skip
            _add(year, key, entry[key])
        year["min_valued"] = min(
            year.get("min_valued", entry["valued"]), entry["valued"]
        )
        year.setdefault("days_list", []).append(entry)
        out.turnover.setdefault(str(day.year), []).extend(mine)
        if median is not None:
            out.medians.append((day, median))
        if not keep_rows:
            continue
        overlap = {}
        for other in OTHERS:
            share = overlap_share(names, others[other])
            overlap[other] = share
            if share is not None:
                out.overlap[f"{name}_{other}"].setdefault(str(day.year), []).append(
                    share
                )
        out.days.append({**entry, "overlap": overlap})
        out.picks[at + 1] = names
        out.population[at + 1] = [item.instrument_id for item, _ in members]
        for place, (item, _k, got, tie) in enumerate(chosen, 1):
            values_ = {"dt_ratio_60": got.value, "day_trade_shares": got.shares,
                       "volume": got.volume,
                       "turnover_share": ranks.get(item.instrument_id)}  # fmt: skip
            out.rows.append(
                _pick_row(ctx, day, place, item.instrument_id, values_, tie)
            )
    return out


def turnover_summary(by_year: dict[str, list[float]]) -> dict[str, Any]:
    """The median rank share of the names, overall and by year, and those in
    the smallest (≤ LOW_SHARE) and the largest (> HIGH_SHARE) fifth."""

    def part(values: list[float]) -> dict[str, Any]:
        low = sum(1 for v in values if v <= LOW_SHARE)
        high = sum(1 for v in values if v > HIGH_SHARE)
        return {
            "names": len(values),
            "median": statistics.median(values) if values else None,
            "low": low,
            "low_share": low / len(values) if values else None,
            "high": high,
            "high_share": high / len(values) if values else None,
        }

    every = [v for values in by_year.values() for v in values]
    return {
        **part(every),
        "years": {year: part(values) for year, values in sorted(by_year.items())},
    }


def tax_medians(medians: list[tuple[date, float]]) -> dict[str, Any]:
    """MEDIAN_RULE: the median of the days' population medians before and
    after TAX_CUT."""

    def part(values: list[float]) -> dict[str, Any]:
        return {
            "days": len(values),
            "median": statistics.median(values) if values else None,
        }

    return {
        "cut": TAX_CUT.isoformat(),
        "before": part([v for day, v in medians if day < TAX_CUT]),
        "after": part([v for day, v in medians if day >= TAX_CUT]),
    }


def listed_by_year(days: list[dict[str, Any]]) -> dict[str, Any]:
    """第 11 點 by year: the signal days, the mean names and invested share,
    the list's TWSE and TPEx names."""

    years: dict[str, list[dict[str, Any]]] = {}
    for entry in days:
        years.setdefault(entry["signal_date"][:4], []).append(entry)
    out = {}
    for year, rows in sorted(years.items()):
        invested = [e["invested"] for e in rows if e.get("invested") is not None]
        out[year] = {
            "days": len(rows),
            "names": statistics.fmean(e["names"] for e in rows),
            "invested": statistics.fmean(invested) if invested else None,
            **{key: sum(e[key] for e in rows) for key in ("twse", "tpex")},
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
    """(the hypothesis, the population): K daily accounts, the same rule."""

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
    """AN1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan(ctx, name, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["coverage"] = planned.coverage
    result["delisted"] = delisted_by_year(planned.coverage)
    result["turnover"] = turnover_summary(planned.turnover)
    result["tax"] = tax_medians(planned.medians)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        return result
    result["overlap"] = {
        key: overlap_summary(by_year) for key, by_year in planned.overlap.items()
    }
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
    for entry in planned.days:
        s = bisect_left(sessions, date.fromisoformat(entry["signal_date"])) + 1
        entry["invested"] = mine.invested[s - first] if s <= last else None
    result["days"] = planned.days
    result["listed"] = listed_by_year(planned.days)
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
MISSING_LABELS = {
    "short": "不足 60 根",
    "no_row": "沒有列",
    "null": "`day_trade_shares` NULL",
    "volume": "成交股數合計 ≤ 0",
}
OTHER_LABELS = {V1: "V1", Y2: "Y2", Z2: "Z2"}


def _ratio(value: float | None) -> str:
    return "—" if value is None else f"{value:.4f}"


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


def coverage_lines(name: str, coverage: dict[str, Any]) -> list[str]:
    """By year: the members, the valued, each missing reason, the missing
    share, the smallest day, 0, the names and their markets, the delisted."""

    head = ["年", "訊號日", "母體檔次", "有 `dt_ratio_60` 的檔次",
            *(MISSING_LABELS[key] for key in MISSING_ORDER), "缺值比例",
            "單日最少有值檔數", "是 0 的檔次", "名單檔次", "上市", "上櫃",
            "母體裡的下市、轉板股", "（其中缺值）"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    for year, row in sorted(coverage.items()):
        missing = row["members"] - row.get("valued", 0)
        cells = [year, f"{row['days']:,}", f"{row['members']:,}",
                 f"{row.get('valued', 0):,}",
                 *(f"{row.get(key, 0):,}" for key in MISSING_ORDER),
                 _share(missing, row["members"]), f"{row.get('min_valued', 0):,}",
                 f"{row.get('zero', 0):,}", f"{row.get('names', 0):,}",
                 f"{row.get('twse', 0):,}", f"{row.get('tpex', 0):,}",
                 f"{row.get('delisted', 0):,}",
                 f"{row.get('delisted_missing', 0):,}"]  # fmt: skip
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def daily_lines(coverage: dict[str, Any]) -> list[str]:
    """Each signal day: the counts, the population median, the names'
    turnover rank share and the names in common with V1, Y2 and Z2."""

    head = ["訊號日", "母體檔次", "有值", *(MISSING_LABELS[key] for key in MISSING_ORDER),
            "缺值比例", "母體中位數", "名單檔數", "上市", "上櫃", "名次分位中位數",
            "≤ 0.2", "> 0.8", "和 V1 共同", "和 Y2 共同", "和 Z2 共同"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    for _year_, row in sorted(coverage.items()):
        for e in row.get("days_list", []):
            missing = e["members"] - e["valued"]
            cells = [e["signal_date"], f"{e['members']:,}", f"{e['valued']:,}",
                     *(f"{e[key]:,}" for key in MISSING_ORDER),
                     _share(missing, e["members"]), _ratio(e["median"]),
                     f"{e['names']:,}", f"{e['twse']:,}", f"{e['tpex']:,}",
                     _pct(e["turnover_median"], 1), f"{e['turnover_low']:,}",
                     f"{e['turnover_high']:,}",
                     *(f"{e[other.lower() + '_common']:,}／{e[other.lower() + '_names']:,}"
                       for other in OTHERS)]  # fmt: skip
            lines.append("| " + " | ".join(cells) + " |")
    return lines


def delisted_lines(name: str, rows: dict[str, Any]) -> list[str]:
    feature = HYPOTHESES[name]["keys"][0][0]
    lines = [
        f"| 年 | 訊號日 | 母體檔次 | `{feature}` 缺值的檔次 | 母體裡的下市、轉板股檔次 "
        "| 其中缺值的檔次 | 下市、轉板股的缺值比例 | 其他檔次的缺值比例 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in rows.items():
        lines.append(
            f"| {year} | {row['events']:,} | {row['members']:,} | {row['missing']:,} "
            f"| {row['delisted']:,} | {row['delisted_missing']:,} "
            f"| {_pct(row['delisted_share'], 1)} | {_pct(row['others_share'], 1)} |"
        )
    return lines


def turnover_lines(summary: dict[str, Any]) -> list[str]:
    lines = [
        f"全段：名單檔次 {summary['names']:,}，中位數 {_pct(summary['median'], 1)}，"
        f"≤ 0.2 的 {summary['low']:,}（{_pct(summary['low_share'], 1)}），"
        f"> 0.8 的 {summary['high']:,}（{_pct(summary['high_share'], 1)}）。",
        "",
        "| 年 | 名單檔次（有值） | 中位數 | ≤ 0.2 | 比例 | > 0.8 | 比例 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in summary["years"].items():
        lines.append(
            f"| {year} | {row['names']:,} | {_pct(row['median'], 1)} | {row['low']:,} "
            f"| {_pct(row['low_share'], 1)} | {row['high']:,} "
            f"| {_pct(row['high_share'], 1)} |"
        )
    return lines


def tax_lines(tax: dict[str, Any]) -> list[str]:
    return [
        "| T | 訊號日 | 母體中位數的中位數 |",
        "| --- | ---: | ---: |",
        f"| {tax['cut']} 之前 | {tax['before']['days']:,} | {_ratio(tax['before']['median'])} |",
        f"| {tax['cut']}（含）之後 | {tax['after']['days']:,} "
        f"| {_ratio(tax['after']['median'])} |",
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
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、K＝{spec['hold']}"
        "（每日 K 份子帳戶）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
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


def _listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    rows = result.get("listed") or {}
    days = result.get("days") or []
    invested = [e["invested"] for e in days if e.get("invested") is not None]
    lines = [
        f"## 每天的名單（{name} 第 11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["listed"] + "。每天的值在 `tables.json` 的 `days`。",
        "",
        "| 年 | 訊號日 | 平均名單檔數 | 平均投入比例 | 上市檔次 | 上櫃檔次 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
        *(
            f"| {year} | {row['days']:,} | {lib.num(row['names'], 1)} "
            f"| {_pct(row['invested'], 1)} | {row['twse']:,} | {row['tpex']:,} |"
            for year, row in rows.items()
        ),
        "",
    ]
    if days:
        lines += [
            f"全段平均每天 {lib.num(statistics.fmean(e['names'] for e in days), 1)} 檔、"
            f"平均投入比例 {_pct(statistics.fmean(invested) if invested else None, 1)}"
            "（和 V1、Y2、Z2 的重疊見下）。",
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
    if result.get("days"):
        lines += _listed_lines(name, result)
    for other in OTHERS:
        key = f"{name}_{other}"
        if key in result.get("overlap", {}):
            lines += _yearly_lines(
                f"## 和 {OTHER_LABELS[other]} 的重疊（{name} 第 11 點）",
                OVERLAP_NOTE[key],
                result["overlap"][key],
                lambda v: _pct(v, 1),
            )
    if result.get("turnover"):
        lines += [
            f"## 成交金額名次分位（{name} 第 11 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["turnover"] + "。",
            "",
            *turnover_lines(result["turnover"]),
            "",
        ]
    if result.get("tax"):
        lines += [
            f"## 降稅前後的母體中位數（{name} 第 11 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["tax"] + "。",
            "",
            *tax_lines(result["tax"]),
            "",
        ]
    if result.get("delisted"):
        lines += [
            f"## 依年的下市、轉板股（{name} 第 11 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            *delisted_lines(name, result["delisted"]),
            "",
        ]
    if result.get("coverage"):
        lines += [
            "## 資料覆蓋（不含報酬）",
            "",
            *coverage_lines(name, result["coverage"]),
            "",
        ]
    return "\n".join(lines)


def _public_result(result: dict[str, Any]) -> dict[str, Any]:
    """``public`` without the per-day coverage rows (they are in ``days``)."""

    body = public(result)
    coverage = body.get("coverage")
    if coverage:
        body["coverage"] = {
            year: {k: v for k, v in row.items() if k != "days_list"}
            for year, row in coverage.items()
        }
    return body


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
        **_public_result(result),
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
    if result.get("days"):
        row["names"] = statistics.fmean(e["names"] for e in result["days"])
    if result.get("turnover"):
        row["turnover_median"] = result["turnover"]["median"]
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
        OVERLAP_NOTE["AN1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十輪：AN1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AN1 是組合引擎（`portfolio_research.simulate`，每日 K 份子帳戶，K＝60）；"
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
        if row.get("names") is not None:
            listed.append(f"- {name} 每天的名單檔數：平均 {lib.num(row['names'], 1)}")
        for other in OTHERS:
            part = row.get(f"overlap_{other.lower()}")
            if part:
                listed.append(
                    f"- {name} 和 {OTHER_LABELS[other]} 的重疊：平均 {_pct(part['mean'], 1)}"
                    f"（{part['days']:,} 個訊號日）"
                )
        if row.get("turnover_median") is not None:
            listed.append(
                f"- {name} 名單的成交金額名次分位中位數 {_pct(row['turnover_median'], 1)}"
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
    f"- AN1：{DEGENERATE['AN1']}。「單日最少有值檔數」是那一年有 `dt_ratio_60` 的檔數最少的一天；"
    "名單的上市、上櫃是取前 20 名之後的檔次；`turnover_60` 是名單的成交金額名次分位的時間，"
    "`v1_order`、`y2_order`、`z2_order` 是同一個 T 算 V1、Y2、Z2 名單的時間；"
    "`--coverage-only` 只列名單和它們共同的檔數（「共同／它們的名單檔數」），不算重疊比例，各段的 `summary.md` 才列",
    "- 「成交金額名次分位」：" + OVERLAP_NOTE["turnover"],
    "- 「降稅前後的母體中位數」：" + OVERLAP_NOTE["tax"],
    "- 「依年的下市、轉板股」：" + OVERLAP_NOTE["delisted"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    skipped = body.get("skipped", {})
    facts = body.get("facts", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AN1 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有（全部缺值）'}"
            for name, present in tables.items()
        ),
        f"- `{DT_TABLE}`（`data_as_of` 在讀取範圍內）：{lib.num(facts.get('rows'), 0)} 列；"
        f"`trading_date` 和 `data_as_of` 不同的 {lib.num(facts.get('as_of_differs'), 0)} 列；"
        f"同一檔同一天（`trading_date`）兩個 `source` 都有列的 "
        f"{lib.num(facts.get('both_sources'), 0)} 列",
        f"- 沒用到的 `{DT_TABLE}` 列：另一個市場的 {skipped.get('other_market', 0):,}、"
        f"那天沒有日線的 {skipped.get('no_bar', 0):,}、不在 panel 的標的 "
        f"{skipped.get('no_series', 0):,}、同一根日線第二列以後的 {skipped.get('duplicate', 0):,}",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、`{DT_TABLE}` "
        f"{load_seconds.get('day_trades', 0):.0f} 秒、標的狀態 {load_seconds.get('statuses', 0):.0f} 秒），"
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
            *coverage_lines(name, row["coverage"]),
            "",
            "成交金額名次分位：",
            "",
            *turnover_lines(row["turnover"]),
            "",
            "降稅前後的母體中位數：",
            "",
            *tax_lines(row["tax"]),
            "",
            "依年的下市、轉板股：",
            "",
            *delisted_lines(name, row["delisted"]),
            "",
            "每個訊號日：",
            "",
            *daily_lines(row["coverage"]),
            "",
        ]
    lines += [
        "`trading_date` 和 `data_as_of` 不同的列數、同一檔同一天兩個 `source` 都有列的列數任一個不是 0，"
        "依年缺值比例有明顯斷點、某天 `dt_ratio_60` 有值的檔數不到 20，或名單在成交金額名次分位明顯集中在"
        "最小或最大的一段時，先在工具單提問、不跑探索段。",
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
        row = {
            "window": result["window"],
            "coverage": result.get("coverage", {}),
            "delisted": result.get("delisted", {}),
            "turnover": result.get("turnover", {}),
            "tax": result.get("tax", {}),
            "seconds": result.get("seconds", {}),
        }
        hypotheses[name] = row
        progress(f"{name} coverage ({row['seconds'].get('plan', 0.0):.1f}s)")
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
        "skipped": ctx.skipped,
        "facts": ctx.facts,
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
    """The exploration and the validation need the table: without
    ``day_trade_daily`` every value would be missing."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第三十輪「需要的資料」)"
        for name in (DT_TABLE,)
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
        help="exploration only: counts of dates, members and missing values "
        "and the time of the features, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AN1; each runs "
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
