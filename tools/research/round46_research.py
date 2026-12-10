"""Round 46 of the new-strategy exploration: BG2 (#1474).

docs/spec/evidence.md 第四十六輪：BG2 and 第四十六輪實作釋義: the hypothesis
was registered (commit ``cbf2c330``, #1470, decision 7597273581) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round43_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BG2 is an event list
on K accounts, AR2's and BC1's (``round42_research.simulate_with_cash`` on
``portfolio_research.simulate``, an account without cash not buying;
``round14_research.segment_window`` and ``fill_days``); the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``
through ``round42_research.reduction_adjusted``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), ``explore_judge``, T+1's fills (``round33_research._fillable``), the
held estimate (``round42_research.held_estimate``), the gate, the ledgers and
the ledger's write check are imported.  New here are only the reading of
``block_trades``, the vwap and ``prem_close``, the population and the
benchmark of TWSE only, 第 11 點's listed parts and ``--coverage-only``'s
estimates and questions.

Each signal date T (after its close, only rows traded before T):

- BG2: the TWSE stocks／ipo with a block trade on D (T's previous session)
  whose vwap(D) is above D's raw close (``prem_close`` > 0, exact), in T's
  population of TWSE; ``prem_close`` large first, ties by
  sha256(<T>:<instrument_id>); at most 20, 1/n of T's account each, held 20
  sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.461 (93 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, events, dates and fills of the
exploration and the validation, no return at all.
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
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction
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
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402

VERSION = 1
DESIGN = "1474"
TOOL = "round46_research"
REGISTRATION_COMMIT = "cbf2c330"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1470#issuecomment-7597273581"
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
    "D may be before the segment (its block trades and raw close are read)"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十六輪 門檻: 1 − Φ(z) = 0.025 ÷ 93, z = 3.4613, 3.461 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.461
ROUND = 46
ROUND_SIZE = 1
# the 92 of round 45's paragraph and BG2
CUMULATIVE = 93
# Every segment reads the copy from its start, as round42_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the block_trades rows with trade_date "
    "<= the last day and the instruments' exchange and type"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, through round42_research.reduction_adjusted
CAPITAL_REDUCTION = r42.CAPITAL_REDUCTION
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION "
    "(round42_research.reduction_adjusted); nothing else of the loading changes"
)

# 第 3 點: the table and its fields (trade_kind for 第 11 點's listed parts
# only; settlement, symbol and name not read)
BLOCK_TABLE = "block_trades"
BLOCK_FIELDS = ("trade_date", "instrument_id", "price", "shares")
KIND_FIELD = "trade_kind"
INSTRUMENT_FIELDS = ("id", "exchange", "instrument_type")
EXCHANGE = "TWSE"
TYPES = ("stock", "ipo")
KINDS = {"matched": "配對交易", "single": "逐筆交易"}
EVENT_DAY_RULE = (
    "D = trade_date; T = the first session after D (Panel.sessions, every "
    "market's sessions, not the instrument's own bars); chosen after T's close "
    "and bought at T+1's open; a name not in T's population (suspended, no "
    "bar, volume) is not listed and not put off"
)
KNOWN_RULE = (
    "only rows with trade_date < T are used (none after the segment's last day "
    "is read); D from EVENT_START"
)
EVENT_RULE = (
    "an event is one (D, instrument): instrument_id not NULL (a NULL row is not "
    "matched by its symbol), instruments.exchange EXCHANGE and instrument_type "
    "in TYPES, with a row of price not NULL and shares > 0; trade_kind and "
    "settlement not read"
)
VWAP_RULE = (
    "vwap(D) = Σ price × shares ÷ Σ shares over the event's rows (price not "
    "NULL, shares > 0), matched and single trades together"
)
PREMIUM_RULE = (
    "prem_close = vwap(D) ÷ close(D) − 1, close(D) the raw close of the "
    "instrument's bar on D (Market.raw, the loaded bars with the bar "
    "exclusions), not the adjusted one; the event when prem_close > 0, exactly "
    "0 is not one"
)
EXACT_RULE = (
    "prem_close's sign and order exact: Fraction of the stored floats "
    "(Σ Fraction(price) × shares ÷ (Fraction(close) × Σ shares) − 1), compared "
    "as Fractions; the float only for the reports"
)
MISSING_RULE = (
    "第 5 點: no bar of the instrument on D in the loaded bars, or close(D) "
    "missing (0) or ≤ 0: not an event, counted apart; a suspended bar on D "
    "with close(D) > 0 is an event, counted apart"
)
# 第 6 點: D from 2008-05-12, the first T 2008-05-13
EVENT_START = date(2008, 5, 12)
FIRST_SIGNAL = date(2008, 5, 13)
MEMBER_RULE = (
    "listed only when the instrument is in T's population of TWSE "
    "(evidence_lib.universe(panel, T, MIN_LOTS) with instruments.exchange "
    "EXCHANGE); a transferred stock's OTC instrument is another instrument"
)
# 第 2 點: AR2's and BC1's account
ORDER = (
    "prem_close large first (exact, EXACT_RULE), ties by "
    "sha256(<T>:<instrument_id>) (portfolio_research.tie_break, small first); "
    "more than 20 events on T: the first 20"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the n names taken (the first 20, before buying) is 1/n of T's "
    "account's cash; a name not bought leaves its share in cash; no event "
    "leaves the account in cash"
)
BENCHMARK = (
    "the population of TWSE: the same account on the same event days buys "
    "T's whole population of TWSE, 1/n each; a name not bought leaves its "
    "share in cash; no event leaves the account in cash"
)
FILL_RULE = "a signal date T on which the hypothesis bought at least one name"
# 第 11 點: the listed parts
QUANTILES = (10, 25, 50, 75, 90)
QUANTILE_RULE = (
    "statistics.quantiles(values, n=100, method='inclusive') at QUANTILES; "
    "fewer than 2 values: none"
)
LISTED_RULES = {
    "years": (
        "by T's year, the events whose T is a signal date of the segment: all, "
        "removed (第 5 點), suspended bar on D, prem_close > 0, of them not in "
        "T's population, in it, beyond 20, listed, filled (bought at T+1's "
        "open), the signal dates with a list and with a fill"
    ),
    "rows": (
        "the events left after 第 5 點: those of ≥ 2 rows in the vwap, those with "
        "a row above and a row below close(D); matched only, single only, both "
        "(KINDS); the rows of trade_kind NULL or another value and their events"
    ),
    "capped": "the signal dates with more than 20 events in T's population",
    "removed": (
        "第 5 點's events (no bar on D, close missing or ≤ 0) and the events "
        "whose bar on D is suspended, apart; one in both counted in both and as "
        "both"
    ),
    "quantiles": (
        "prem_close of the events left after 第 5 點 and of those > 0, by "
        "segment, at QUANTILES (QUANTILE_RULE)"
    ),
    "invested": (
        "the simulation's mean invested share; --coverage-only: each session "
        "with an equity, the buy sessions with a fill among the last 20 "
        "(itself included) ÷ 20, the mean"
    ),
    "held": (
        "--coverage-only: the names held each session of the segment, a name "
        "filled at T+1 held from T+1 to the 20th session (no delayed sale), the "
        "mean (round42_research.held_estimate)"
    ),
    "null": (
        "--coverage-only: the rows of instrument_id NULL whose T is a signal "
        "date of the segment, and the listed names with instrument_id NULL "
        "(should be 0)"
    ),
}
# 第 7 點's counts (the registration's approximation: D's 20-session volume,
# by D's segment), 範圍第 4 項
REGISTERED = {EXPLORATION: (9305, 2551), VALIDATION: (5104, 1110)}
REGISTERED_SHARE = 0.10  # a difference above 10 % asks

# The registration (docs 第四十六輪：BG2), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BG2": {
        "engine": PORTFOLIO,
        "direction": "事件：鉅額溢價成交（只有上市）",
        "label": "上市股票 D 日鉅額成交的股數加權均價 vwap(D) 高於 D 日收盤（prem_close > 0），"
        "T＝D 的下一個交易日，T 日那一份子帳戶依 prem_close 大者先買進當天的事件",
        "rule": "event_list",
        "conditions": (("prem_close", ">", 0),),
        "order": "prem_close large first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/n",
        "benchmark": "the population of TWSE on the event days only",
        "exchange": EXCHANGE,
        "top": 20,
        "hold": 20,
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BG2": "① 只有上市，母體與基準都是上市；"
    "② 沒有買賣方，「溢價＝買方發動」是推論；配對交易的議定價可能是關係人移轉或稅務安排；"
    "③ 沒有成交時間：盤中成交的，D 日收盤在成交之後，`prem_close` 混了成交後到收盤的漲跌（成交後跌，溢價就變大），定義不處理；"
    "④ 「D 收盤後公布明細、市場反應不足、之後延續」是推論；文獻講的是買方大單的價格效果永久、不回落，沒有講公布之後的延續；台股沒有研究；"
    "⑤ D+1 的漲跌吃不到（可得時點）；"
    "⑥ 溢價的上限依漲跌幅限制，2015-06-01 前後不同，影響排序；"
    "⑦ 鉅額股數算在日線成交量裡，鉅額當天會讓那一檔比較容易過母體的均量門檻（所有假設都一樣）；"
    "⑧ 定義照摘要與索引頁，未讀全文",
}
# The degenerate cases as the code judges them (第四十六輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BG2": "`block_trades` 只讀 `trade_date`、`instrument_id`、`price`、`shares`（`trade_kind` 只用於另列），"
    "`trade_date` 2008-05-12 起、到該段最後一天的列；`instrument_id` 是 NULL 的列不照代號接，不是事件；"
    "事件是 `instruments.exchange`＝`TWSE`、`instrument_type` 是 `stock` 或 `ipo` 的一檔在 D 日有 `price` 不是 NULL、`shares` > 0 的列，"
    "一個（D, 股票）一件，配對與逐筆合在一起以股數加權算 vwap(D)；"
    "D＝`trade_date`，T 是 D 之後第一個全市場交易日（數 `Panel.sessions`，不數這一檔自己的日線），只用 `trade_date` < T 的列；"
    "`prem_close`＝vwap(D) ÷ D 日未還原收盤 − 1，以 `Fraction` 從存的 `price`、`shares` 與收盤精確算，"
    "> 0 才是事件，剛好 0 的不算，排序也用精確值；"
    "D 日這一檔沒有日線（載入的日線，含日線排除清單）、收盤缺或 ≤ 0 的不算（另列），D 日是停牌根而收盤 > 0 的照算（另列）；"
    "T 日不在上市母體（`evidence_lib.universe` 裡 `exchange`＝`TWSE` 的標的；停牌、沒有日線、均量不足）的不進名單、不順延；"
    '依 `prem_close` 大者先、同值以 `sha256("<T>:<instrument_id>")` 小者先，超過 20 檔取前 20，每檔 1／n；'
    "沒有事件的日子那份子帳戶留現金；名單裡買不到的那一份留現金，不遞補；"
    "T+1 那份子帳戶沒有現金（之前的部位到期未賣）時那一天不買，另列 `no_cash`、`no_cash_days`，母體同一條",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BG2_survivor": "- 存活者偏差（BG2）：小。`block_trades` 含之後下市的股票（2008-05-12 起有溢價事件（對前一日收盤 > 0，登記段的口徑，不是 BG2 的 `prem_close`）的 `stock` delisted 43、"
    "`ipo` delisted 12）。資料限制：只有上市，上櫃沒有鉅額的歷史，母體與基準都只取上市，結論只對上市股票成立；"
    "沒有買賣方、申報人與成交時間",
    "years": "依年（T 的年）列事件（一個（D, 股票））：全部、第 5 點去掉的、D 日是停牌根的、`prem_close` > 0 的，"
    "其中 T 不在上市母體、在母體內、超過 20 檔沒取到、進名單、有成交（T+1 開盤買得到，同 `--coverage-only` 的「有成交」，不看子帳戶的現金）的件數，與有名單、有成交的訊號日數（總表的有成交的事件日由模擬算，子帳戶沒有現金那天不算）。只列出、不判定",
    "rows": "第 5 點去掉之後的事件裡：算進 vwap 的列 ≥ 2 的（多筆）、同一天有列高於、也有列低於 D 日收盤的；"
    "只有配對交易、只有逐筆交易、兩種都有的；`trade_kind` 是 NULL 或別的值的列數與它們的事件數（起日以後應為 0）。只列出、不判定",
    "capped": "用到每天 20 檔上限的天數：T 日在母體內的事件超過 20 檔的訊號日。只列出、不判定",
    "removed": "第 5 點去掉的件數（D 日沒有日線、收盤缺或 ≤ 0）與 D 日日線是停牌根的件數分開數；"
    "一件兩邊都算到（停牌根而收盤缺或 ≤ 0）時兩邊都算，另列兩邊都算到的件數。只列出、不判定",
    "quantiles": "`prem_close` 的分位數（p10、p25、p50、p75、p90，`statistics.quantiles` 的 inclusive 算法），依段列："
    "第 5 點去掉之後的全部事件一組、`prem_close` > 0 的一組。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "event_date", "vwap",
               "close", "prem_close", "rows", "events", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "years", "rows", "capped", "removed", "quantiles",
                 "fill_days", "held", "invested", "null", "questions",
                 "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "prem_close": {
                "table": BLOCK_TABLE,
                "fields": list(BLOCK_FIELDS),
                "instrument_fields": list(INSTRUMENT_FIELDS),
                "exchange": EXCHANGE,
                "types": list(TYPES),
                "event_day": EVENT_DAY_RULE,
                "known": KNOWN_RULE,
                "event": EVENT_RULE,
                "vwap": VWAP_RULE,
                "premium": PREMIUM_RULE,
                "exact": EXACT_RULE,
                "missing": MISSING_RULE,
                "members": MEMBER_RULE,
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                "fill": FILL_RULE,
                # BC1's account without cash (simulate_with_cash, NO_CASH_RULE,
                # NO_CASH_COST), held_estimate and reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
                # K1's segment_window and fill_days; AR2's _fillable
                "k1": [r14.VERSION, r14.definitions_sha256()],
                "ar2": [r33.VERSION, r33.definitions_sha256()],
                # the population, the loading and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [EVENT_START, FIRST_SIGNAL, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "kinds": KINDS,
                "kind_field": KIND_FIELD,
                "quantiles": [list(QUANTILES), QUANTILE_RULE],
                "registered": [REGISTERED, REGISTERED_SHARE],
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
    fields, the time a row is known, T, the event, the vwap, prem_close on the
    raw close and its exact sign and order, the removed events, the
    population of TWSE, the order, N, K, the weights, the benchmark, the
    account without cash, the start and the bar exclusions, the listed parts,
    the segments, the costs, the limits, the adjustment and the tools
    imported).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Block:
    """One ``block_trades`` row (第 3 點)."""

    day: date  # trade_date, D
    instrument_id: int | None
    price: float | None
    shares: int | None
    kind: str | None  # trade_kind, 第 11 點 only


has_table = r33.has_table


def blocks_of(rows) -> list[Block]:
    return [
        Block(
            day if isinstance(day, date) else date.fromisoformat(str(day)[:10]),
            None if iid is None else int(iid),
            None if price is None else float(price),
            None if shares is None else int(shares),
            kind,
        )
        for day, iid, price, shares, kind in rows
    ]


def load_blocks(db: Path, end: date, start: date = EVENT_START) -> list[Block]:
    """Every row traded from ``start`` to ``end`` (both in), by date; the NULL
    instruments kept (the listed counts)."""

    if not has_table(db, BLOCK_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        fields = ", ".join((*BLOCK_FIELDS, KIND_FIELD))
        return blocks_of(
            con.execute(
                f"select {fields} from {BLOCK_TABLE} "
                "where trade_date >= ? and trade_date <= ? "
                "order by trade_date, instrument_id, id",
                (start.isoformat(), end.isoformat()),
            )
        )
    finally:
        con.close()


def load_instruments(db: Path) -> dict[int, tuple[str, str]]:
    """``instruments``' (exchange, instrument_type) of every instrument."""

    con = lib.connect_read_only(db)
    try:
        return {
            int(iid): (exchange, kind)
            for iid, exchange, kind in con.execute(
                f"select {', '.join(INSTRUMENT_FIELDS)} from instruments"
            )
        }
    finally:
        con.close()


@dataclass
class Context:
    """``explore_research``'s context (the market and the quotes), the block
    trades and the instruments' exchange and type.  One panel."""

    base: ex.Context
    blocks: list[Block] = field(default_factory=list)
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
    stops, ``reduction_adjusted``), the block trades to ``end`` and the
    instruments; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    blocks = load_blocks(db, end)
    instruments = load_instruments(db)
    return Context(
        base,
        blocks,
        instruments,
        tables={BLOCK_TABLE: has_table(db, BLOCK_TABLE)},
        load_seconds={"panel": panel_seconds, "blocks": time.monotonic() - t0},
    )


# --- BG2: the events --------------------------------------------------------------


def event_index(sessions: list[date], day: date) -> int | None:
    """第 4 點: T's index, the first session after D."""

    at = bisect_right(sessions, day)
    return at if at < len(sessions) else None


@dataclass
class Event:
    """One instrument on one D (第 3 點): its rows in the vwap."""

    instrument_id: int
    day: date  # D
    at: int | None  # T's index
    rows: list[Block] = field(default_factory=list)
    close: float | None = None  # close(D), raw
    removed: bool = False  # 第 5 點
    suspended: bool = False  # D's bar suspended
    premium: Fraction | None = None  # prem_close, exact

    @property
    def shares(self) -> int:
        return sum(row.shares for row in self.rows)

    def vwap(self) -> Fraction:
        """``VWAP_RULE``, exact."""

        return sum(Fraction(row.price) * row.shares for row in self.rows) / self.shares

    @property
    def above(self) -> bool:
        return self.premium is not None and self.premium > 0


@dataclass
class Rows:
    """The block rows' fates (第 3 點, 第 11 點)."""

    null: list[Block] = field(default_factory=list)
    other: list[Block] = field(default_factory=list)  # not TWSE stock／ipo
    no_value: list[Block] = field(default_factory=list)  # price NULL or shares ≤ 0


def bg2_events(
    blocks: list[Block],
    instruments: dict[int, tuple[str, str]],
    sessions: list[date],
) -> tuple[dict[int, dict[tuple[int, date], Event]], Rows]:
    """第 3 點 on every row: one event per (D, instrument) of TWSE
    stocks／ipo with a row of price not NULL and shares > 0, by T's index.
    A D that is not a session has no bar (第 5 點), so one instrument has at
    most one event left on a T."""

    out: dict[int, dict[tuple[int, date], Event]] = defaultdict(dict)
    fates = Rows()
    for row in blocks:
        if row.day < EVENT_START:
            continue
        if row.instrument_id is None:
            fates.null.append(row)
            continue
        exchange, kind = instruments.get(row.instrument_id, (None, None))
        if exchange != EXCHANGE or kind not in TYPES:
            fates.other.append(row)
            continue
        if row.price is None or row.shares is None or not row.shares > 0:
            fates.no_value.append(row)
            continue
        at = event_index(sessions, row.day)
        if at is None:
            continue
        on = out[at]
        key = (row.instrument_id, row.day)
        event = on.get(key)
        if event is None:
            event = on[key] = Event(row.instrument_id, row.day, at)
        event.rows.append(row)
    return dict(out), fates


def premium(ctx: Any, event: Event) -> None:
    """``PREMIUM_RULE``, ``EXACT_RULE`` and ``MISSING_RULE`` on one event."""

    item = ctx.panel.series.get(event.instrument_id)
    pos = None if item is None else item.position.get(event.day)
    if pos is None:
        event.removed = True
        return
    close = ctx.market.raw[event.instrument_id][2][pos]
    event.suspended = item.is_suspended(pos)
    if not close > 0:  # 0 is a missing close; NaN fails too
        event.removed = True
        return
    event.close = close
    event.premium = event.vwap() / Fraction(close) - 1


def ranked(day: date, events: list[Event]) -> list[Event]:
    """``ORDER``: prem_close large first (exact), then the hash."""

    return sorted(
        events, key=lambda e: (-e.premium, pr.tie_break(day, e.instrument_id))
    )


segment_window = r14.segment_window
fill_days = r14.fill_days
_fillable = r33._fillable
_window_facts = r5._window_facts
held_estimate = r42.held_estimate
simulate_with_cash = r42.simulate_with_cash


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    years: dict[str, Counter] = field(default_factory=dict)
    kinds: Counter = field(default_factory=Counter)
    capped: int = 0
    removed: Counter = field(default_factory=Counter)
    values: list[Fraction] = field(default_factory=list)  # after 第 5 點
    signal_days: int = 0
    event_days: int = 0  # signal dates with a list
    fill_days: int = 0  # signal dates with a name tradable at T+1's open
    filled: dict[int, int] = field(default_factory=dict)  # buy session -> names
    null: Counter = field(default_factory=Counter)


def _kinds(event: Event, out: Counter) -> None:
    """第 11 點: the rows of the event above and below close(D), its kinds."""

    out["events"] += 1
    out["multi"] += len(event.rows) >= 2
    close = Fraction(event.close)
    out["mixed"] += any(Fraction(r.price) > close for r in event.rows) and any(
        Fraction(r.price) < close for r in event.rows
    )
    kinds = {row.kind for row in event.rows}
    known = {KINDS["matched"], KINDS["single"]}
    if kinds <= known:
        out[
            "both"
            if kinds == known
            else ("matched" if KINDS["matched"] in kinds else "single")
        ] += 1
    else:
        out["other_events"] += 1
    out["other_rows"] += sum(row.kind not in known for row in event.rows)


def plan_bg2(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows=True
) -> Plan:
    """BG2 第 2～5 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    events of T in T's population of TWSE, ``prem_close`` large first, at
    most 20; the population of TWSE bought on those dates only; the listed
    parts (第 11 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    t0 = time.perf_counter()
    by_at, fates = bg2_events(ctx.blocks, ctx.instruments, sessions)
    ctx.seconds["events"] += time.perf_counter() - t0
    for row in fates.null:
        at = event_index(sessions, row.day)
        out.null["rows"] += at is not None and first - 1 <= at <= last - 1
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        on = by_at.get(at)
        if not on:
            continue
        day = sessions[at]
        year = out.years.setdefault(str(day.year), Counter())
        t0 = time.perf_counter()
        found = []
        for event in on.values():
            premium(ctx, event)
            year["events"] += 1
            year["removed"] += event.removed
            year["suspended"] += event.suspended
            out.removed["removed"] += event.removed
            out.removed["suspended"] += event.suspended
            out.removed["both"] += event.removed and event.suspended
            if event.removed:
                continue
            out.values.append(event.premium)
            _kinds(event, out.kinds)
            if event.above:
                found.append(event)
        year["premium"] += len(found)
        members = {
            item.instrument_id
            for item, _k in lib.universe(panel, day, MIN_LOTS)
            if ctx.instruments.get(item.instrument_id, (None,))[0] == EXCHANGE
        }
        inside = [event for event in found if event.instrument_id in members]
        year["outside"] += len(found) - len(inside)
        year["members"] += len(inside)
        chosen = ranked(day, inside)[:top]
        year["capped"] += len(inside) - len(chosen)
        out.capped += len(inside) > top
        year["listed"] += len(chosen)
        ctx.seconds["events"] += time.perf_counter() - t0
        if not chosen:
            continue
        out.event_days += 1
        year["event_days"] += 1
        names = [event.instrument_id for event in chosen]
        out.null["picks"] += sum(iid is None for iid in names)
        filled = _fillable(ctx, names, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        if filled:
            out.filled[at + 1] = len(filled)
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
                    "event_date": event.day.isoformat(),
                    "vwap": f"{float(event.vwap()):.6f}",
                    "close": event.close,
                    "prem_close": f"{float(event.premium):.8f}",
                    "rows": len(event.rows),
                    "events": len(inside),
                    "tie": pr.tie_break(day, event.instrument_id)[:12],
                }
            )
    out.years = {key: out.years[key] for key in sorted(out.years)}
    return out


def quantiles(values: list[Fraction]) -> dict[str, float] | None:
    """``QUANTILE_RULE``."""

    if len(values) < 2:
        return None
    cuts = statistics.quantiles([float(v) for v in values], n=100, method="inclusive")
    return {f"p{q}": cuts[q - 1] for q in QUANTILES}


def quantile_parts(values: list[Fraction]) -> dict[str, Any]:
    above = [v for v in values if v > 0]
    return {
        "all": {"count": len(values), "values": quantiles(values)},
        "above": {"count": len(above), "values": quantiles(above)},
    }


def invested_estimate(filled: dict[int, int], first: int, last: int, hold: int):
    """``LISTED_RULES["invested"]`` (--coverage-only): each session with an
    equity, the buy sessions with a fill in (s − hold, s] ÷ hold, the mean."""

    days = last - first + 1
    if days <= 0:
        return None
    window, values = 0, []
    for s in range(first, last + 1):
        window += s in filled
        window -= (s - hold) in filled
        values.append(window / hold)
    return statistics.fmean(values)


def questions(result: dict[str, Any], sessions: list[date], first: int, end: date):
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration.  A year counts when its signal dates are all in the segment
    (the segment's first signal date is no later than the year's first
    session and the segment ends on or after December 31); a year without an
    event is 0.  The partial years at the ends are listed apart; the
    registration's counts in ``registered``."""

    years = result.get("years") or {}
    null = result.get("null") or {}
    start = sessions[first - 1]
    opening: dict[int, date] = {}
    for day in sessions:
        opening.setdefault(day.year, day)
    whole, partial = [], {}
    for year in range(start.year, end.year + 1):
        members = (years.get(str(year)) or {}).get("members", 0)
        if start <= opening.get(year, date(year, 1, 1)) and date(year, 12, 31) <= end:
            whole.append((str(year), members))
        else:
            partial[str(year)] = members
    return {
        "picks_null": null.get("picks", 0),
        "zero_years": [year for year, members in whole if members == 0],
        "partial_years": partial,
    }


def registered(segment: str, members: int, event_days: int) -> dict[str, Any]:
    """範圍第 4 項: the members against 第 7 點's 過均量的事件, the signal
    dates with a list against its 事件日."""

    events_, days = REGISTERED[segment]

    def share(mine: int, theirs: int) -> float | None:
        return mine / theirs - 1 if theirs else None

    out = {
        "members": [members, events_, share(members, events_)],
        "event_days": [event_days, days, share(event_days, days)],
    }
    out["ask"] = any(
        value is None or abs(value) > REGISTERED_SHARE
        for _m, _t, value in (out["members"], out["event_days"])
    )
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
    days (the picks are at most 20 already, top None), the population of TWSE
    on the same days; K = hold; an account without cash does not buy."""

    hold = HYPOTHESES[name]["hold"]
    mine = simulate_with_cash(planned.picks, ctx.quote, first, last, hold)
    population = simulate_with_cash(planned.population, ctx.quote, first, last, hold)
    return mine, population


def _listed(planned: Plan) -> dict[str, Any]:
    return {
        "years": {key: dict(row) for key, row in planned.years.items()},
        "rows": dict(planned.kinds),
        "capped": planned.capped,
        "removed": dict(planned.removed),
        "quantiles": quantile_parts(planned.values),
        "null": dict(planned.null),
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BG2 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_bg2(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["event_days"] = planned.event_days
    result.update(_listed(planned))
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = {"days": planned.fill_days}
        result["held"] = held_estimate(planned.filled, first, last, spec["hold"])
        result["invested"] = invested_estimate(
            planned.filled, first, last, spec["hold"]
        )
        result["questions"] = questions(result, sessions, first, SEGMENTS[segment][1])
        members = sum(row.get("members", 0) for row in planned.years.values())
        result["questions"]["registered"] = registered(
            segment, members, planned.event_days
        )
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
    result["fill_days"] = {"days": fill_days(mine)}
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


def _segment_line() -> str:
    return (
        f"- 段落（第 7 點，共同的分段）：探索段 {FIRST_SIGNAL}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）；"
        "訊號依 T 的下一個交易日分段，D 可以在段前"
    )


def years_lines(years: dict[str, Any]) -> list[str]:
    """第 11 點's counts by T's year."""

    head = ["T 的年", "事件", "第 5 點去掉", "D 日停牌根", "`prem_close` > 0", "T 不在母體",
            "在母體內", "超過 20 檔沒取到", "進名單", "有成交的檔次", "有名單的訊號日",
            "有成交的訊號日"]  # fmt: skip
    keys = ("events", "removed", "suspended", "premium", "outside", "members",
            "capped", "listed", "filled", "event_days", "fill_days")  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in head[1:]) + " |",
    ]
    total: Counter = Counter()
    for year, row in sorted(years.items()):
        total.update(row)
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def rows_line(rows: dict[str, int]) -> str:
    return (
        f"第 5 點去掉之後的事件 {rows.get('events', 0):,} 件：多筆 {rows.get('multi', 0):,} 件、"
        f"同一天有列高於也有列低於收盤 {rows.get('mixed', 0):,} 件；只有配對 {rows.get('matched', 0):,} 件、"
        f"只有逐筆 {rows.get('single', 0):,} 件、兩種都有 {rows.get('both', 0):,} 件；"
        f"`trade_kind` 是 NULL 或別的值的列 {rows.get('other_rows', 0):,} 列"
        f"（{rows.get('other_events', 0):,} 件，應為 0）。"
    )


def removed_line(removed: dict[str, int]) -> str:
    return (
        f"第 5 點去掉 {removed.get('removed', 0):,} 件；D 日日線是停牌根 "
        f"{removed.get('suspended', 0):,} 件；兩邊都算到 {removed.get('both', 0):,} 件。"
    )


def quantile_lines(parts: dict[str, Any]) -> list[str]:
    head = "| 組 | 件數 | " + " | ".join(f"p{q}" for q in QUANTILES) + " |"
    lines = [head, "| --- | ---: | " + " | ".join("---:" for _ in QUANTILES) + " |"]
    for key, label in (("all", "第 5 點去掉之後的全部"), ("above", "`prem_close` > 0")):
        part = parts.get(key) or {}
        values = part.get("values") or {}
        cells = " | ".join(_pct(values.get(f"p{q}"), 3) for q in QUANTILES)
        lines.append(f"| {label} | {part.get('count', 0):,} | {cells} |")
    return lines


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 11 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    if result.get("years") is not None:
        lines += [
            f"## 依年的事件數（{name} 第 11 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["years"] + "。",
            "",
            *years_lines(result["years"]),
            "",
        ]
    if result.get("rows") is not None:
        lines += [
            f"## 多筆與交易別（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["rows"] + "。",
            "",
            rows_line(result["rows"]),
            "",
            f"## 用到每天 20 檔上限的天數（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["capped"] + "。",
            "",
            f"{result.get('capped', 0):,} 個訊號日。",
            "",
            f"## 第 5 點去掉的與停牌根（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["removed"] + "。",
            "",
            removed_line(result.get("removed") or {}),
            "",
            f"## `prem_close` 的分位數（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["quantiles"] + "。",
            "",
            *quantile_lines(result.get("quantiles") or {}),
            "",
        ]
    return lines


def no_cash_line(name: str, counts: dict[str, dict[str, int]]) -> str:
    """round42_research's NO_CASH_RULE's listed counts of the hypothesis and
    the population."""

    def one(c: dict[str, int]) -> str:
        return f"{c.get('no_cash', 0):,} 檔次（{c.get('no_cash_days', 0):,} 個訊號日）"

    return (
        "子帳戶沒有現金不買（第四十六輪實作釋義，不算進買進、有成交的事件日、勝率與"
        f"期末未賣）：{name} {one(counts[name])}、母體 {one(counts[POPULATION])}"
    )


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
        f"- 有成交的事件日：{fills.get('days', '—')}（只列出，不設下限）",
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
            _excess_line("超額（對上市母體，判定）", e[POPULATION]),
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
        labels = {
            name: name,
            POPULATION: "上市母體（基準）",
            TAIEX: "加權指數（價格指數）",
        }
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
            no_cash_line(name, result["counts"]) + "。",
            "",
            f"## 平均投入比例與期末未賣（{name} 第 11 點）",
            "",
            OVERLAP_NOTE["invested"] + "。",
            "",
            f"平均投入比例 {_pct(result['curves'][name].get('invested'), 1)}、"
            f"期末未賣的比例 {_pct(result.get('unsold_share'), 1)}。",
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


def _row(result: dict[str, Any]) -> dict[str, Any]:
    """The overview's row: the engine's excess and the listed parts."""

    row = {"engine": result["engine"], **r5._row(result)}
    for key in ("fill_days", "capped", "removed", "rows"):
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
        OVERLAP_NOTE["BG2_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十六輪：BG2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BG2 是事件名單＋K 份子帳戶（AR2、BC1 的帳戶，`portfolio_research.simulate`，K＝20）；"
        "母體與基準只取上市；日數是有淨值的交易日",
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
            listed.append(f"- {name} 有成交的事件日 {fills['days']:,}")
        if row.get("capped") is not None:
            listed.append(f"- {name} 用到每天 20 檔上限的天數 {row['capped']:,}")
        if row.get("removed") is not None:
            listed.append(f"- {name}：" + removed_line(row["removed"]))
        no_cash = row.get("no_cash")
        if no_cash:
            listed.append("- " + no_cash_line(name, no_cash))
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
    "- 只數列、事件、日期與成交，讀鉅額價格與 D 日收盤；不跑模擬、不算報酬",
    f"- BG2：{DEGENERATE['BG2']}",
    "- 依年的事件數（第 11 點）：" + OVERLAP_NOTE["years"],
    "- 多筆與交易別（第 11 點）：" + OVERLAP_NOTE["rows"],
    "- 用到每天 20 檔上限的天數（第 11 點）：" + OVERLAP_NOTE["capped"],
    "- 第 5 點去掉的與停牌根（第 11 點）：" + OVERLAP_NOTE["removed"],
    "- `prem_close` 的分位數（第 11 點）：" + OVERLAP_NOTE["quantiles"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬、不看子帳戶的現金",
    "- 每天平均持有檔數是估計（`round42_research.held_estimate`）：T+1 有成交的每一檔都持有 20 個交易日"
    "（買進那天算第 1 天，不計跌停、停牌的順延），每個有淨值的交易日數一次再平均",
    "- 平均投入比例是不讀價格的估計：每個有淨值的交易日，含當天在內的前 20 個買進日中有成交的天數 ÷ 20，"
    "再平均（每份子帳戶有成交就當成全額投入，不計買不到的那一份與順延）；探索段、驗證段的報告列模擬的實數",
    "- 名單裡 `instrument_id` 是 NULL 的列數：名單由事件組成，事件要有 `instrument_id`，應為 0；"
    "另列 T 落在該段訊號日、`instrument_id` 是 NULL 的 `block_trades` 列數（不是事件）",
    "- 和登記段第 7 點的對照：在母體的件數對「過均量的事件」、有名單的訊號日數對「事件日」。口徑差："
    "① 第 7 點用 D 日的 20 日均量，本工具用 T 日的母體（T 日的 20 日均量、T 日有日線且沒停牌）；"
    "② 第 7 點依 D 所在的段分段，本工具依 T 的下一個交易日分段（驗證段第一個 T 是 2019-12-31，D 2019-12-30）；"
    "③ 第 7 點不看 T 日停牌與沒有日線，本工具的 T 日不在母體就不算；"
    "④ 本工具的 D 日收盤是載入的日線（含日線排除清單），去掉第 5 點的事件",
)


def registered_lines(segments: dict[str, Any]) -> list[str]:
    lines = [
        "| 段 | 在母體的件數 | 第 7 點「過均量的事件」 | 差 | 有名單的訊號日 | 第 7 點「事件日」 | 差 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            reg = (row.get("questions") or {}).get("registered") or {}
            if not reg:
                continue
            m, d = reg["members"], reg["event_days"]
            lines.append(
                f"| {SEGMENT_NAMES[segment]} | {m[0]:,} | {m[1]:,} | {_pct(m[2], 1)} "
                f"| {d[0]:,} | {d[1]:,} | {_pct(d[2], 1)} |"
            )
    return lines


def question_lines(segments: dict[str, Any]) -> list[str]:
    lines = []
    for segment, part in segments.items():
        stage = SEGMENT_NAMES[segment]
        for name, row in part["hypotheses"].items():
            q = row.get("questions") or {}
            reg = q.get("registered") or {}
            lines += [
                f"- {stage} {name} 名單裡 `instrument_id` 是 NULL 的列 "
                f"{q.get('picks_null', 0):,}（應為 0）",
                f"- {stage} {name} 在母體的事件是 0 件的年（訊號日整年在段內的年）："
                + ("、".join(q.get("zero_years") or []) or "沒有"),
                f"- {stage} {name} 段頭段尾的殘年（只列出）："
                + (
                    "、".join(
                        f"{year} 年 {members:,} 件"
                        for year, members in (q.get("partial_years") or {}).items()
                    )
                    or "沒有"
                ),
                f"- {stage} {name} 和登記段第 7 點的對照差超過 10%："
                + ("是" if reg.get("ask") else "否"),
            ]
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BG2 資料覆蓋（探索段與驗證段，不含報酬）",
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
        "## 探索段前先提問的情況（#1474 範圍第 4 項）",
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
            f"{load_seconds.get('panel', 0):.0f} 秒、`block_trades` 與標的 "
            f"{load_seconds.get('blocks', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根，"
            f"`block_trades` {part.get('block_rows', 0):,} 列。",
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
            "`events` 是事件、`prem_close`、母體與名單（含 T+1 能不能買）。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window = row["window"] or {}
            held = row.get("held") or {}
            fills = row.get("fill_days") or {}
            null = row.get("null") or {}
            lines += [
                f"### {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
                "",
                f"有名單的訊號日 {window.get('event_days', 0):,}、有成交的事件日 {fills.get('days', 0):,}；"
                f"每天平均持有檔數（估計）{lib.num(held.get('mean'), 1)}、最多 {held.get('max', '—')}；"
                f"平均投入比例（估計）{_pct(row.get('invested'), 1)}；"
                f"名單裡 `instrument_id` 是 NULL 的列 {null.get('picks', 0):,}、"
                f"T 在段內的 `block_trades` 列裡 `instrument_id` 是 NULL 的 {null.get('rows', 0):,} 列。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        "名單裡有 `instrument_id` 是 NULL 的列、段內某一年（訊號日整年在段內的年，段頭段尾的殘年只列出）"
        "在母體的事件是 0 件，或在母體的件數、有名單的訊號日數和登記段第 7 點的對照差超過 10% 時，"
        "先在工具單提問、不跑探索段。",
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
            "block_rows": len(ctx.blocks),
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
        report["hypotheses"][name] = {**_row(result), "years": result.get("years")}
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
    """The exploration and the validation need ``block_trades`` (without it
    there is no event)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十六輪「需要的資料」)"
        for name in (BLOCK_TABLE,)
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
        "exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BG2; each runs "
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
