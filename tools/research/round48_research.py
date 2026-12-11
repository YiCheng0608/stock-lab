"""Round 48 of the new-strategy exploration: BJ1 (#1501).

docs/spec/evidence.md 第四十八輪：BJ1 and 第四十八輪實作釋義: the hypothesis
was registered (commit ``3af9becb``, #1496, decision 7609682580) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round47_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BJ1 is a daily list
on K accounts, BD1's account (``round43_research.simulate_with_cash`` with
``top``, on ``portfolio_research.simulate``, an account without cash not
buying); the window of a segment and the signal dates with a fill
(``round14_research.segment_window``, ``fill_days``), T+1's fills
(``round33_research._fillable``), the population (``evidence_lib.universe``),
the loading (``explore_research.load_context`` through
``round42_research.reduction_adjusted``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), ``explore_judge``, B1's list and ratio (``round9_research.rank``,
``short_margin_ratio``), the overlap (``round10_research.overlap_share``,
``overlap_summary``), the percentiles (``round37_research.percentile``), the
rank correlation (``evidence_lib.spearman``), the gate, the ledgers and the
ledger's write check are imported.  New here are only the reading of
``warrant_underlying_daily`` (and of ``warrants`` for the listed gaps),
``put_share_5``, the eligibility, the population and the benchmark of TPEx
only, 第 11 點's listed parts and ``--coverage-only``'s estimates and
questions.

Each signal date T (after its close):

- BJ1: the TPEx stocks／ipo of T's population with a put warrant listed on T
  (T's row ``put_count`` > 0) and a warrant amount in T−4 .. T (the market's
  sessions, rows with trade_date ≤ T), no NULL amount in the window;
  ``put_share_5`` = Σput_amount ÷ (Σcall_amount + Σput_amount) small first
  (exact), ties by sha256(<T>:<instrument_id>); the first 10, 1/10 of T's
  account each, held 5 sessions (K = 5).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.467 (95 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, names, dates and fills of the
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
from collections import Counter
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
import round9_research as r9  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402
import round42_research as r42  # noqa: E402
import round43_research as r43  # noqa: E402

VERSION = 1
DESIGN = "1501"
TOOL = "round48_research"
REGISTRATION_COMMIT = "3af9becb"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1496#issuecomment-7609682580"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 5 點: the common segments (round14_research.segment_window reads them)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (round14_research.segment_window on SEGMENTS): the "
    "exploration's signal dates from the start, a later segment's from the "
    "session before its first day (a signal is in the segment of T's next "
    "session); each segment reads the bars and the warrant rows to its last "
    "day (included) only; the window of a segment's first T reads the rows "
    "before the segment"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十八輪 門檻: 1 − Φ(z) = 0.025 ÷ 95, z = 3.4670, 3.467 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.467
ROUND = 48
ROUND_SIZE = 1
# the 94 of round 47's paragraph and BJ1
CUMULATIVE = 95
# Every segment reads the copy from its start, as round42_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars "
    "(explore_research.load_context), the warrant_underlying_daily rows of "
    "RULE_VERSION and SOURCE with trade_date <= the last day, the warrants "
    "rows of RULE_VERSION with instrument_id NULL (the listed gaps) and the "
    "instruments' exchange and type"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
SUBSET = "eligible_population"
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

# 「需要的資料」: the table and its fields (the volumes only for the rank
# correlation, call_count only for the rows' state; *_new and
# *_issued_units not read)
WARRANT_TABLE = "warrant_underlying_daily"
WARRANT_FIELDS = ("instrument_id", "trade_date", "call_amount", "put_amount",
                  "put_count")  # fmt: skip
LISTED_FIELDS = ("call_volume", "put_volume", "call_count")
RULE_FIELD = "rule_version"
SOURCE_FIELD = "source"
# 實作釋義「只讀推法 v2 的列」
RULE_VERSION = "tpex_warrants_v2"
SOURCE = "tpex_dailyquotes_warrant"
VERSION_RULE = (
    "only rows of rule_version RULE_VERSION and source SOURCE are read; a row "
    "of another source is not read; a row of another rule_version (whatever "
    "its source) refuses every run, --coverage-only too, before the data is "
    "read, with the rows of each rule_version"
)
# 第 11 點's gaps only: the warrants without an underlying
ISSUE_TABLE = "warrants"
ISSUE_FIELDS = ("name", "first_date", "last_date", "kind", "instrument_id",
                "unmatched_reason")  # fmt: skip
ISSUE_RULE = (
    "warrants rows of rule_version RULE_VERSION only (the rows of another "
    "version listed by --coverage-only, not refused); instrument_id NULL; "
    "for the gaps only, never for the list"
)
INSTRUMENT_FIELDS = ("id", "exchange", "instrument_type")
EXCHANGE = "TPEx"
WINDOW = 5
WINDOW_RULE = (
    "T−4 .. T: T and the 4 market sessions before it (Panel.sessions, not the "
    "instrument's own bars); a session with a row counts its values (a "
    "suspended stock or one without a bar that day too); a session without a "
    "row counts 0"
)
KNOWN_RULE = (
    "rows with trade_date ≤ T (the row and the bar of D come from the same "
    "dailyQuotes, known after D's close); bought at T+1's open"
)
SHARE_RULE = (
    "put_share_5 = Σput_amount ÷ (Σcall_amount + Σput_amount) over the window, "
    "the sums integers (NT$)"
)
EXACT_RULE = (
    "put_share_5 a Fraction of the integer sums, compared and sorted as a "
    "Fraction (1/3 and 2/6 equal); the float only for the reports"
)
ELIGIBLE_RULE = (
    "in T's population of TPEx; T's row with put_count > 0 (no row on T: not "
    "eligible); Σcall_amount + Σput_amount > 0 over the window; no "
    "call_amount nor put_amount NULL in the window (a row of amount 0 counts "
    "0)"
)
REASON_RULE = (
    "the members of T's population of TPEx not eligible, each once, the "
    "first reason of: no row on T (no_row), T's put_count 0 (no_put), a NULL "
    "amount in the window (null), the window's amounts 0 (no_trade); the "
    "rows on T of instruments not in it apart: TPEx stock／ipo not in T's "
    "population (outside), another exchange or type (other)"
)
DUPLICATE_RULE = (
    "one row per (instrument_id, trade_date): of two or more the one of the "
    "smallest id is read, the others counted apart (should be 0)"
)
MEMBER_RULE = (
    "the population and the benchmark: evidence_lib.universe(panel, T, "
    "MIN_LOTS) with instruments.exchange EXCHANGE; a transferred stock's TWSE "
    "instrument is another instrument, not in it"
)
ORDER = (
    "put_share_5 small first (exact, EXACT_RULE), ties by "
    "sha256(<T>:<instrument_id>) (portfolio_research.tie_break, small first); "
    "the first 10"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 10 is 1/10 of T's account's cash; fewer than 10 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population of TPEx: the same account every signal date buys T's "
    "whole population of TPEx, 1/n each (K = 5)"
)
SUBSET_RULE = (
    "listed only: the same engine (K = 5) every signal date buys all of T's "
    "eligible members of the population of TPEx, 1/n each"
)
FILL_RULE = "a signal date T on which the hypothesis bought at least one name"
# 第 5 點: the first T 2017-04-27 (its window from 2017-04-21, after the last
# day of the old-format warrants)
FIRST_SIGNAL = date(2017, 4, 27)
OLD_FORMAT = "old_name_format"
OLD_FORMAT_LAST = date(2017, 4, 20)  # 第 5 點: the last day of the old format
OLD_FORMAT_RULE = (
    "the warrants of unmatched_reason OLD_FORMAT whose last_date is after "
    "OLD_FORMAT_LAST (should be 0)"
)
# 第 11 點: the listed parts
PERCENTILES = (0.1, 0.5, 0.9)
B1 = "B1"
BJ2_WINDOW = 20
BJ2_RULE = (
    "wv_20 = Σ(call_amount + put_amount) ÷ Σ market_bars.turnover over T−19 .. "
    "T (the market's sessions; the warrant side as WINDOW_RULE, a NULL amount "
    "makes it missing; a session without the instrument's bar counts 0 "
    "turnover, a bar whose turnover_status is not available or turnover NULL "
    "makes it missing; a sum of turnover 0 makes it missing); the mean of the "
    "list's names with a value, then over the days by T's year"
)
UNITS_RULE = (
    "the units' put share Σput_volume ÷ (Σcall_volume + Σput_volume) over the "
    "window of each eligible name; a NULL volume or a sum 0 leaves the name "
    "out (counted); each T the Spearman correlation (evidence_lib.spearman) of "
    "the units' and the amounts' shares (floats) of the names left; a T with "
    "fewer than 3 or a constant side not in the mean (counted); the mean by "
    "T's year"
)
# 第 11 點 and 資料限制: the gaps (the warrants with instrument_id NULL, by
# unmatched_reason and the short name the name starts with).  ``symbols``:
# the underlyings the table names (5317 and 6554 inferred), counted as (T,
# name) when in T's population of TPEx; the others only their days.
GAPS = (
    {"label": "綠界*", "prefix": "綠界*", "reason": "no_name_match", "symbols": ("6763",),
     "inferred": False},
    {"label": "藏壽司", "prefix": "藏壽司", "reason": "no_name_match", "symbols": ("2754",),
     "inferred": False},
    {"label": "凱美", "prefix": "凱美", "reason": "ambiguous_name", "symbols": ("5317",),
     "inferred": True},
    {"label": "冠科", "prefix": "冠科", "reason": "no_name_match", "symbols": ("6554",),
     "inferred": True},
    {"label": "大億科", "prefix": "大億科", "reason": "no_name_match", "symbols": (),
     "inferred": False},
    {"label": "泰博科", "prefix": "泰博科", "reason": "no_name_match", "symbols": (),
     "inferred": False},
    {"label": "太景＊", "prefix": "太景＊", "reason": "no_name_match", "symbols": (),
     "inferred": False},
    {"label": "台銘板", "prefix": "台銘板", "reason": "no_name_match", "symbols": (),
     "inferred": False},
    {"label": "宏大", "prefix": "宏大", "reason": "no_name_match", "symbols": (),
     "inferred": False},
)  # fmt: skip
GAP_KINDS = ("call", "put")
GAP_RULE = (
    "a gap's warrants: rule_version RULE_VERSION, instrument_id NULL, "
    "unmatched_reason the gap's and the name starting with its short name; "
    "listed on d when first_date ≤ d ≤ last_date and kind in GAP_KINDS; its "
    "days: the sessions with one listed; its (T, name): a signal date T with "
    "one listed and the gap's symbol in T's population of TPEx"
)
LISTED_RULES = {
    "years": (
        "by T's year, (T, name) of the signal dates of the segment: the "
        "population of TPEx, with a row on T, the reasons (REASON_RULE), the "
        "eligible, of them with Σput_amount 0 (ties at 0), the listed, the "
        "filled (bought at T+1's open), the signal dates with a list and with "
        "a fill; the window's (T, name, session) of the names with a put "
        "listed on T: a NULL amount, no row, a row of both amounts 0"
    ),
    "counts": (
        "by T's year and month: each signal date's eligible names, the "
        "10th／50th／90th percentiles (round37_research.percentile: the "
        "smallest count whose share of the days at or below it is at least "
        "10／50／90 %), the days with 10 or fewer and their share"
    ),
    "subset": SUBSET_RULE,
    "gaps": GAP_RULE,
    "old_format": OLD_FORMAT_RULE,
    "b1": (
        "|BJ1's list ∩ B1's first 20| / BJ1's names, B1's list being "
        "round9_research.rank (HYPOTHESES['B1'] 第 1 版) on the same T and the "
        "common population of both exchanges (B1's own); a T with no BJ1 "
        "list, before B1's start or whose B1 list is empty not in the share "
        "(days apart); the mean short_margin_ratio of BJ1's names with a "
        "value, then over the days"
    ),
    "bj2": BJ2_RULE,
    "units": UNITS_RULE,
    "invested": (
        "the simulation's mean invested share and the unsold positions / the "
        "bought ones; --coverage-only: each session with an equity, the "
        "names filled at T+1 of the last 5 buy sessions (itself included) ÷ "
        "10, their mean, then the mean over the sessions"
    ),
    "sample": (
        "第 5 點's table: the first session of each month whose signal date is "
        "in the segment; the population of TPEx, with a row on T, with a "
        "window amount > 0 (the non-NULL amounts), eligible, eligible with "
        "Σput_amount 0, and of those with a window amount the share with "
        "Σput_amount 0; each year's median of the months"
    ),
}
# 範圍第 4 項: the registration's numbers the coverage is held against
REGISTERED_DAYS = {EXPLORATION: 662, VALIDATION: 1153}
REGISTERED_YEAR_KEYS = ("population", "with_row", "traded", "eligible", "zero_put",
                        "zero_share")  # fmt: skip
# 第 5 點「依年的檔數」: months, then REGISTERED_YEAR_KEYS
REGISTERED_YEARS = {
    "2016": (6, 93, 44.5, 44.5, 33.5, 1.5, 0.293),
    "2017": (12, 127, 60.5, 61, 44.5, 1, 0.271),
    "2018": (12, 114, 60.5, 60.5, 34.5, 1, 0.435),
    "2019": (12, 102, 52.5, 52.5, 31.5, 1.5, 0.401),
    "2020": (12, 134.5, 64.5, 63.5, 40, 1.5, 0.421),
    "2021": (12, 174.5, 89, 89, 34.5, 2, 0.632),
    "2022": (12, 139.5, 85, 85, 49.5, 2, 0.341),
    "2023": (12, 170, 105.5, 105.5, 76, 5.5, 0.298),
    "2024": (12, 187.5, 117, 117, 75.5, 9, 0.449),
    "2025": (12, 139.5, 97, 96.5, 68, 6, 0.381),
    "2026": (11, 176, 128, 128, 65, 8, 0.594),
}
WHOLE_YEARS = ("2018", "2019", "2020", "2021", "2022", "2023")
# 資料限制「列的狀態」
REGISTERED_ROWS = {
    "rows": 522707,
    "first": "2016-07-01",
    "last": "2026-11-10",
    "null_amount": 0,
    "null_volume": 0,
    "call_count_zero": 83,
    "put_count_zero": 311849,
    "underlyings": {
        "TPEx/stock": [559, 518440],
        "TPEx/ipo": [1, 23],
        "TPEx/etf": [3, 2318],
        "TWSE/stock": [13, 1926],
    },
}
# 資料限制「覆蓋缺口」: warrants, exploration days, validation days (the
# registration counts its exploration from the data's first day)
REGISTERED_GAPS = {
    "綠界*": (77, 0, 10),
    "藏壽司": (61, 0, 700),
    "凱美": (137, 482, 0),
    "冠科": (11, 260, 0),
    "大億科": (3, 131, 0),
    "泰博科": (1, 243, 0),
    "太景＊": (1, 0, 125),
    "台銘板": (8, 0, 107),
    "宏大": (4, 0, 242),
}
REGISTERED_SHARE = 0.10  # a difference above 10 % asks
FEW_NAMES = 10  # a signal date with fewer eligible names than N asks

# The registration (docs 第四十八輪：BJ1), word for word.  ``start`` as
# ``explore_research``: ("date", day) is the first session from day.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BJ1": {
        "engine": PORTFOLIO,
        "direction": "籌碼：權證的購售比（只有上櫃）",
        "label": "上櫃共同口徑母體裡、T 日有認售權證掛牌、近 5 日有權證成交的股票，"
        "依 `put_share_5`（T−4～T 的 Σput_amount ÷ (Σcall_amount + Σput_amount)）小者先",
        "rule": "daily",
        "order": "put_share_5 low first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population of TPEx",
        "exchange": EXCHANGE,
        "window": WINDOW,
        "amounts": ("call_amount", "put_amount"),
        "top": 10,
        "hold": 5,
        "start": ("date", FIRST_SIGNAL),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BJ1": "① 只有上櫃，結論只對上櫃股成立；"
    "② 量沒有買賣方向、分不出開倉與平倉；"
    "③ 金額是權利金，不是標的的股數或 delta；"
    "④ 散戶為主，發行商造市；"
    "⑤ 覆蓋缺口（資料限制的表；含已知缺口 138 檔：`綠界*` 77、`藏壽司` 61）；"
    "⑥ 合格子集小（每天約 30～45 檔），名單是 10 檔；"
    "⑦ 定義照摘要與索引頁，未讀全文；沒核實的兩點：Pan & Poteshman 用公開的量建的訊號只能預測一兩天、之後反轉（只看到搜尋摘錄）；"
    "多空差裡兩端各占多少沒核實；"
    "⑧ 認售權證的避險是發行商在標的上的賣出，購售比和 `dealer_buy` 的方向有一部分是同一筆流量；"
    "⑨ 存活者偏差小。"
    "反面證據：Chan, Chung & Fong (2002) 選擇權淨成交量沒有增量的預測力；"
    "Xiong & Yu (2011) 中國權證泡沫，權證成交可以和資訊無關；"
    "Pan & Poteshman 公開訊號短命、反轉（未核實）",
}
# The degenerate cases as the code judges them (第四十八輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BJ1": "`warrant_underlying_daily` 只讀 `rule_version`＝`tpex_warrants_v2`、`source`＝`tpex_dailyquotes_warrant` 的列，"
    "`source` 不同的列不讀，有別的 `rule_version` 的列就在讀資料前拒絕（`--coverage-only` 也拒絕）；"
    "同一檔同一天兩列以上只讀 `id` 最小的那一列，其餘另列件數（應為 0）；"
    "窗口是 T 與它之前 4 個全市場交易日（數 `Panel.sessions`，不數這一檔自己的日線），只用 `trade_date` ≤ T 的列，"
    "這一檔停牌或沒有日線、但有列的那天照列的值，沒有列的那天算 0；"
    "`put_share_5`＝Σput_amount ÷ (Σcall_amount + Σput_amount)，以整數合計的 `Fraction` 精確比較與排序（1/3 與 2/6 同分）；"
    "合格是 T 日在上櫃母體（`evidence_lib.universe` 裡 `exchange`＝`TPEx` 的標的；停牌、沒有日線、均量不足的不在）、"
    "T 日那一列 `put_count` > 0（T 日沒有列的不合格）、窗口金額合計 > 0、窗口內沒有 `call_amount` 或 `put_amount` 是 NULL（有列但金額是 0 的照 0 算）；"
    "不合格的依序只記第一個原因：T 日沒有列、T 日 `put_count`＝0、窗口有 NULL、窗口金額合計 0；"
    "T 日有列而不在上櫃母體的（上櫃股不在母體、上市與 ETF 標的）另列，不用；"
    '依 `put_share_5` 小者先、同值以 `sha256("<T>:<instrument_id>")` 小者先，取前 10，每檔是那份子帳戶現金的 1／10，不足 10 檔的部分留現金、不遞補；'
    "名單裡買不到的那一份留現金，不遞補；"
    "T+1 那份子帳戶沒有現金（之前的部位到期未賣）時那一天不買，另列 `no_cash`、`no_cash_days`，母體與子母體同一條",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BJ1_survivor": "- 存活者偏差（BJ1）：小。`warrant_underlying_daily` 含之後下市的標的（2016～2019 年對到的標的之後不是 active 的依序 19、28、26、19 檔，#1480 回報 7607878626）。"
    "資料限制：只有上櫃，上市權證認不出標的、不收，母體與基準都只取上櫃，結論只對上櫃股成立；"
    "覆蓋缺口含已知缺口 138 檔（`綠界*` 77、`藏壽司` 61），不修、件數另列；量沒有買賣方向",
    "years": "依年（T 的年）列（T, 標的）：上櫃母體、T 日有權證列的、不合格的原因（T 日沒有列、T 日 `put_count`＝0、窗口有 NULL、窗口金額合計 0，只記第一個）、"
    "合格、其中窗口認售金額 0 的（同分，照雜湊排序）、進名單、有成交（T+1 開盤買得到，不看子帳戶的現金）的件數，與有名單、有成交的訊號日數；"
    "T 日有列而不在上櫃母體的件數（上櫃股不在母體、上市與 ETF 標的）；T 日有認售掛牌的檔的窗口裡（T, 標的, 交易日）："
    "有 NULL 的列、沒有列、有列但兩邊金額都是 0 的件數；同一檔同一天的重複列數。只列出、不判定",
    "counts": "每天合格檔數依年、依月的 p10、p50、p90（`round37_research.percentile`：最小的 x，使 ≤ x 的天數占比至少 10%／50%／90%），"
    "與合格 10 檔以下的天數與占比。只列出、不判定",
    "subset": "對合格子母體的超額：每個訊號日 T+1 開盤等權買進 T 日上櫃母體內合格的全部股票，同一引擎、K＝5（同 `round41_research` 的 `SUBSET`）。只列出、不判定",
    "gaps": "覆蓋缺口（資料限制的表）：缺口以 `warrants` 的 `instrument_id` 是 NULL、`unmatched_reason` 與名稱開頭的簡稱認，"
    "掛牌中（`first_date` ≤ d ≤ `last_date`，認購或認售）的日子是該缺口的交易日；表上寫了標的的（`綠界*` 6763、`藏壽司` 2754；"
    "`凱美` 的上櫃 5317、`冠科` 的 6554 是推論）另數該標的在 T 日上櫃母體內的（T, 標的）件數，寫「不推」的只數交易日；"
    "`old_name_format` 的權證 `last_date` 在 2017-04-20 以後的檔數（應為 0）。只列出、不判定",
    "b1": "和 B1（`round9_research` 第 1 版）的重疊：B1 的名單照 B1 自己的定義（`round9_research.rank` 前 20 名、共同口徑母體、兩個市場）在同一個 T 算，"
    "重疊比例＝|BJ1 名單 ∩ B1 前 20 名| ÷ BJ1 名單檔數；BJ1 沒有名單、B1 起日以前、B1 名單是空的日子不計入，天數另列。"
    "名單的平均券資比是名單裡有值的檔平均，再依年平均。只列出、不判定",
    "bj2": "名單的平均 BJ2 量：`wv_20`＝Σ(call_amount + put_amount) ÷ Σ`market_bars.turnover`，T−19～T 的 20 個全市場交易日；"
    "權證那邊照窗口的規則（沒有列算 0，有 NULL 就沒有值），這一檔那天沒有日線的成交金額算 0，`turnover_status` 不是 `available` 或成交金額是 NULL 就沒有值，"
    "分母是 0 也沒有值；名單裡有值的檔平均，再依年平均，沒有值的檔數另列。只列出、不判定",
    "units": "單位版和金額版的名次相關：每個合格的檔另算 Σput_volume ÷ (Σcall_volume + Σput_volume)（同一個窗口），"
    "有 NULL 或分母 0 的檔不算（另列件數）；每個 T 在其餘的檔算 `evidence_lib.spearman`，不足 3 檔或一邊全同的 T 不計入（另列天數），再依年平均。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）；BJ1、上櫃母體、合格子母體各自的子帳戶沒有現金不買的檔次與訊號日數（`no_cash`、`no_cash_days`）。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "put_share_5",
               "call_amount_5", "put_amount_5", "put_count", "eligible",
               "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "years", "counts", "months", "gaps", "gap_days",
                 "old_format", "overlap", "sample", "few", "null_rows", "fill_days",
                 "invested", "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "put_share_5": {
                "table": WARRANT_TABLE,
                "fields": list(WARRANT_FIELDS),
                "listed_fields": list(LISTED_FIELDS),
                "version": [
                    RULE_FIELD,
                    RULE_VERSION,
                    SOURCE_FIELD,
                    SOURCE,
                    VERSION_RULE,
                ],
                "instrument_fields": list(INSTRUMENT_FIELDS),
                "exchange": EXCHANGE,
                "window": [WINDOW, WINDOW_RULE],
                "known": KNOWN_RULE,
                "share": SHARE_RULE,
                "exact": EXACT_RULE,
                "eligible": ELIGIBLE_RULE,
                "reasons": REASON_RULE,
                "duplicates": DUPLICATE_RULE,
                "members": MEMBER_RULE,
            },
            "account": {
                "order": ORDER,
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                "subset": [SUBSET, SUBSET_RULE],
                "fill": FILL_RULE,
                # BD1's account without cash (simulate_with_cash with top,
                # NO_CASH_RULE, NO_CASH_COST)
                "bd1": [r43.VERSION, r43.definitions_sha256()],
                # reduction_adjusted
                "bc1": [r42.VERSION, r42.definitions_sha256()],
                # K1's segment_window and fill_days; AR2's _fillable
                "k1": [r14.VERSION, r14.definitions_sha256()],
                "ar2": [r33.VERSION, r33.definitions_sha256()],
                # the population, the loading and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [FIRST_SIGNAL, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "issues": [ISSUE_TABLE, list(ISSUE_FIELDS), ISSUE_RULE],
                "gaps": [list(GAPS), list(GAP_KINDS), GAP_RULE],
                "old_format": [OLD_FORMAT, OLD_FORMAT_LAST, OLD_FORMAT_RULE],
                "percentiles": list(PERCENTILES),
                "few": FEW_NAMES,
                "bj2": [BJ2_WINDOW, BJ2_RULE],
                "units": UNITS_RULE,
                "registered": [
                    REGISTERED_DAYS,
                    list(REGISTERED_YEAR_KEYS),
                    REGISTERED_YEARS,
                    list(WHOLE_YEARS),
                    REGISTERED_ROWS,
                    REGISTERED_GAPS,
                    REGISTERED_SHARE,
                ],  # fmt: skip
                # B1's list and short_margin_ratio with their tool:
                # round9_research 第 1 版 (rank, short_margin_ratio)
                B1: [r9.HYPOTHESES[B1], r9.VERSION, r9.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
                "percentile": [r37.VERSION, r37.definitions_sha256()],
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
    """Hash of every fixed number the verdicts depend on (the table, its
    fields, rule_version and source, the time a row is known, the window,
    put_share_5 and its exact order, the eligibility, the duplicates, the
    population of TPEx, the order, N, K, the weights, the benchmark, the
    sub-population, the account without cash, the start and the bar
    exclusions, the listed parts with B1's list and the registration's
    numbers, the segments, the costs, the limits, the adjustment and the
    tools imported).  A changed tool needs a new exploration report before a
    validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """One ``warrant_underlying_daily`` row (v2) of one instrument on one day."""

    call_amount: int | None
    put_amount: int | None
    put_count: int
    call_count: int | None  # the rows' state only
    call_volume: int | None  # the rank correlation only
    put_volume: int | None


@dataclass
class Warrants:
    """The rows by instrument and day; the duplicates and the rows by day."""

    rows: dict[int, dict[date, Row]] = field(default_factory=dict)
    days: dict[date, list[int]] = field(default_factory=dict)
    duplicates: list[tuple[int, date]] = field(default_factory=list)
    count: int = 0  # the rows read (duplicates included)


@dataclass(frozen=True, slots=True)
class Issue:
    """One ``warrants`` row without an underlying (the gaps only)."""

    name: str
    first: date
    last: date
    kind: str | None
    reason: str | None


has_table = r33.has_table


def _day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _int(value: Any) -> int | None:
    return None if value is None else int(value)


def warrants_of(rows) -> Warrants:
    """``DUPLICATE_RULE`` on rows in (instrument_id, trade_date, id) order:
    the first of an (instrument, day) is read, the others counted."""

    out = Warrants()
    for iid, day, call_amount, put_amount, put_count, cv, pv, call_count in rows:
        out.count += 1
        iid, day = int(iid), _day(day)
        on = out.rows.setdefault(iid, {})
        if day in on:
            out.duplicates.append((iid, day))
            continue
        on[day] = Row(_int(call_amount), _int(put_amount), int(put_count or 0),
                      _int(call_count), _int(cv), _int(pv))  # fmt: skip
        out.days.setdefault(day, []).append(iid)
    return out


def load_warrants(db: Path, end: date) -> Warrants:
    """``VERSION_RULE`` and ``KNOWN_RULE``: the v2 rows of SOURCE to ``end``."""

    if not has_table(db, WARRANT_TABLE):
        return Warrants()
    con = lib.connect_read_only(db)
    try:
        fields = ", ".join((*WARRANT_FIELDS, *LISTED_FIELDS))
        return warrants_of(
            con.execute(
                f"select {fields} from {WARRANT_TABLE} "
                f"where {RULE_FIELD} = ? and {SOURCE_FIELD} = ? and trade_date <= ? "
                "order by instrument_id, trade_date, id",
                (RULE_VERSION, SOURCE, end.isoformat()),
            )
        )
    finally:
        con.close()


def load_issues(db: Path) -> list[Issue]:
    """``ISSUE_RULE``: the v2 warrants without an underlying."""

    if not has_table(db, ISSUE_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        return [
            Issue(name or "", _day(first), _day(last), kind, reason)
            for name, first, last, kind, _iid, reason in con.execute(
                f"select {', '.join(ISSUE_FIELDS)} from {ISSUE_TABLE} "
                f"where {RULE_FIELD} = ? and instrument_id is null order by id",
                (RULE_VERSION,),
            )
        ]
    finally:
        con.close()


def load_instruments(db: Path) -> dict[int, tuple[str, str]]:
    """``instruments``' (exchange, instrument_type) of every instrument (as
    ``round46_research.load_instruments``)."""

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


def rule_versions(db: Path) -> dict[str, int]:
    """The rows of each rule_version of ``warrant_underlying_daily`` (count only)."""

    if not has_table(db, WARRANT_TABLE):
        return {}
    con = lib.connect_read_only(db)
    try:
        return {
            str(version): int(n)
            for version, n in con.execute(
                f"select {RULE_FIELD}, count(*) from {WARRANT_TABLE} group by 1 order by 1"
            )
        }
    finally:
        con.close()


def rule_problems(db: Path) -> list[str]:
    """``VERSION_RULE``: a row of another rule_version refuses every run."""

    found = rule_versions(db)
    others = {key: n for key, n in found.items() if key != RULE_VERSION}
    if not others:
        return []
    counts = ", ".join(f"{key}: {n:,}" for key, n in found.items())
    return [
        f"{db}: {WARRANT_TABLE} has rows of a rule_version other than "
        f"{RULE_VERSION} ({counts}): BJ1 reads {RULE_VERSION} only and does not "
        "mix versions (docs/spec/evidence.md 第四十八輪實作釋義「只讀推法 v2 的列」)"
    ]


def row_state(db: Path) -> dict[str, Any]:
    """--coverage-only: the whole tables' rows' state (count only)."""

    out: dict[str, Any] = {}
    con = lib.connect_read_only(db)
    try:
        if has_table(db, WARRANT_TABLE):
            out["versions"] = [
                [version, source, n, first, last]
                for version, source, n, first, last in con.execute(
                    f"select {RULE_FIELD}, {SOURCE_FIELD}, count(*), min(trade_date), "
                    f"max(trade_date) from {WARRANT_TABLE} group by 1, 2 order by 1, 2"
                )
            ]
            (row,) = con.execute(
                "select count(*), min(trade_date), max(trade_date), "
                "sum(call_amount is null or put_amount is null), "
                "sum(call_volume is null or put_volume is null), "
                "sum(call_count = 0), sum(put_count = 0) "
                f"from {WARRANT_TABLE}"
            )
            keys = ("rows", "first", "last", "null_amount", "null_volume",
                    "call_count_zero", "put_count_zero")  # fmt: skip
            out.update({key: value or 0 for key, value in zip(keys, row)})
            out["underlyings"] = {
                f"{exchange}/{kind}": [names, n]
                for exchange, kind, names, n in con.execute(
                    "select i.exchange, i.instrument_type, count(distinct w.instrument_id), "
                    f"count(*) from {WARRANT_TABLE} w join instruments i "
                    "on i.id = w.instrument_id group by 1, 2 order by 1, 2"
                )
            }
        if has_table(db, ISSUE_TABLE):
            out["issues"] = [
                [version, reason, n]
                for version, reason, n in con.execute(
                    f"select {RULE_FIELD}, unmatched_reason, count(*) from {ISSUE_TABLE} "
                    "group by 1, 2 order by 1, 2"
                )
            ]
    finally:
        con.close()
    return out


@dataclass
class Context:
    """``explore_research``'s context (the market, the quotes and the
    turnovers), the warrant rows, the gaps' warrants and the instruments'
    exchange and type.  One panel."""

    base: ex.Context
    warrants: Warrants = field(default_factory=Warrants)
    issues: list[Issue] = field(default_factory=list)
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
    stops, ``reduction_adjusted``), the warrant rows to ``end``, the gaps'
    warrants and the instruments; no bar nor row after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    warrants = load_warrants(db, end)
    issues = load_issues(db)
    instruments = load_instruments(db)
    return Context(
        base,
        warrants,
        issues,
        instruments,
        tables={name: has_table(db, name) for name in (WARRANT_TABLE, ISSUE_TABLE)},
        load_seconds={"panel": panel_seconds, "warrants": time.monotonic() - t0},
    )


# --- BJ1: the window and the list -------------------------------------------------


@dataclass
class Judged:
    """One member on one T: its window (``WINDOW_RULE``) and its reason."""

    instrument_id: int
    reason: str | None = None  # None: eligible
    call: int = 0  # Σcall_amount (the non-NULL ones)
    put: int = 0  # Σput_amount
    put_count: int = 0  # T's row
    with_row: bool = False  # a row on T
    null: bool = False  # a NULL amount in the window
    null_days: int = 0
    missing_days: int = 0
    zero_days: int = 0
    share: Fraction | None = None  # put_share_5, exact

    @property
    def traded(self) -> bool:
        return self.call + self.put > 0


def window(sessions: list[date], at: int, size: int = WINDOW) -> list[date]:
    """``WINDOW_RULE``: T and the ``size − 1`` market sessions before it."""

    return sessions[max(at - size + 1, 0) : at + 1]


def judge(rows: dict[date, Row] | None, days: list[date], iid: int) -> Judged:
    """``ELIGIBLE_RULE``, ``SHARE_RULE``, ``EXACT_RULE`` and ``REASON_RULE``
    of one member of T's population; ``days[-1]`` is T."""

    out = Judged(iid)
    rows = rows or {}
    today = rows.get(days[-1])
    out.with_row = today is not None
    out.put_count = 0 if today is None else today.put_count
    for day in days:
        row = rows.get(day)
        if row is None:
            out.missing_days += 1
            continue
        if row.call_amount is None or row.put_amount is None:
            out.null = True
            out.null_days += 1
        out.call += row.call_amount or 0
        out.put += row.put_amount or 0
        if row.call_amount == 0 and row.put_amount == 0:
            out.zero_days += 1
    if today is None:
        out.reason = "no_row"
    elif not today.put_count > 0:
        out.reason = "no_put"
    elif out.null:
        out.reason = "null"
    elif not out.traded:
        out.reason = "no_trade"
    else:
        out.share = Fraction(out.put, out.call + out.put)
    return out


def ranked(day: date, eligible: list[Judged]) -> list[Judged]:
    """``ORDER``: put_share_5 small first (exact), then the hash."""

    return sorted(eligible, key=lambda j: (j.share, pr.tie_break(day, j.instrument_id)))


def units_share(rows: dict[date, Row], days: list[date]) -> float | None:
    """``UNITS_RULE``: the units' put share of one name, or None."""

    call = put = 0
    for day in days:
        row = rows.get(day)
        if row is None:
            continue
        if row.call_volume is None or row.put_volume is None:
            return None
        call += row.call_volume
        put += row.put_volume
    return put / (call + put) if call + put > 0 else None


def wv_20(ctx: Any, iid: int, sessions: list[date], at: int) -> float | None:
    """``BJ2_RULE``: one name's warrant amount ÷ its turnover over T−19..T."""

    rows = ctx.warrants.rows.get(iid, {})
    item = ctx.panel.series.get(iid)
    turnovers = ctx.base.turnover.get(iid)
    amount = turnover = 0.0
    for day in window(sessions, at, BJ2_WINDOW):
        row = rows.get(day)
        if row is not None:
            if row.call_amount is None or row.put_amount is None:
                return None
            amount += row.call_amount + row.put_amount
        pos = None if item is None else item.position.get(day)
        if pos is None:
            continue
        value = turnovers[pos] if turnovers is not None else lib.NAN
        if value != value:  # NaN: not available or NULL
            return None
        turnover += value
    return amount / turnover if turnover > 0 else None


segment_window = r14.segment_window
fill_days = r14.fill_days
_fillable = r33._fillable
_window_facts = r5._window_facts
simulate_with_cash = r43.simulate_with_cash
percentile = r37.percentile
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
short_margin_ratio = r9.short_margin_ratio


@dataclass
class Gap:
    """One gap's warrants as intervals of call／put listing (``GAP_RULE``)."""

    label: str
    warrants: int
    spans: list[tuple[date, date]]
    symbols: tuple[str, ...]

    def listed(self, day: date) -> bool:
        return any(first <= day <= last for first, last in self.spans)


def gaps_of(issues: list[Issue]) -> list[Gap]:
    out = []
    for gap in GAPS:
        mine = [
            issue
            for issue in issues
            if issue.reason == gap["reason"] and issue.name.startswith(gap["prefix"])
        ]
        spans = [(i.first, i.last) for i in mine if i.kind in GAP_KINDS]
        out.append(Gap(gap["label"], len(mine), spans, tuple(gap["symbols"])))
    return out


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    subset: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    years: dict[str, Counter] = field(default_factory=dict)
    counts: dict[str, list[int]] = field(default_factory=dict)  # by T's year
    months: dict[str, list[int]] = field(default_factory=dict)  # by T's month
    few: list[tuple[str, int]] = field(default_factory=list)  # < FEW_NAMES
    samples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    gaps: dict[str, Counter] = field(default_factory=dict)
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    filled: dict[int, int] = field(default_factory=dict)  # buy session -> names
    overlap: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: {B1: {}, "margin": {}, "bj2": {}, "units": {}}
    )
    apart: Counter = field(default_factory=Counter)


def _members(ctx: Any, day: date) -> tuple[list, list]:
    """(the common population of both exchanges, its TPEx members)."""

    every = lib.universe(ctx.panel, day, MIN_LOTS)
    mine = [
        (item, k)
        for item, k in every
        if ctx.instruments.get(item.instrument_id, (None,))[0] == EXCHANGE
    ]
    return every, mine


def _sample(judged: list[Judged]) -> dict[str, Any]:
    """第 5 點's columns on one sampled signal date."""

    traded = [j for j in judged if j.traded]
    eligible = [j for j in judged if j.reason is None]
    return {
        "population": len(judged),
        "with_row": sum(j.with_row for j in judged),
        "traded": len(traded),
        "eligible": len(eligible),
        "zero_put": sum(j.put == 0 for j in eligible),
        "zero_share": sum(j.put == 0 for j in traded) / len(traded) if traded else None,
    }


def plan_bj1(
    ctx: Any, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True
) -> Plan:
    """BJ1 第 2、3 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    eligible members of T's population of TPEx, the first 10 by
    put_share_5; the population and the sub-population every signal date;
    the listed parts (第 11 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    warrants = ctx.warrants
    out = Plan()
    top = spec["top"]
    b1_spec = r9.HYPOTHESES[B1]
    b1_start = ex.start_index(sessions, b1_spec["start"])
    gaps = gaps_of(ctx.issues)
    types = lib.research_report().BENCHMARK_TYPES
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = out.years.setdefault(key, Counter())
        t0 = time.perf_counter()
        every, members = _members(ctx, day)
        ids = [item.instrument_id for item, _k in members]
        inside = set(ids)
        for iid in warrants.days.get(day, ()):
            if iid in inside:
                continue
            exchange, kind = ctx.instruments.get(iid, (None, None))
            other = exchange != EXCHANGE or kind not in types
            year["other" if other else "outside"] += 1
        days = window(sessions, at, spec["window"])
        judged = [judge(warrants.rows.get(iid), days, iid) for iid in ids]
        eligible = []
        for j in judged:
            year["population"] += 1
            year["with_row"] += j.with_row
            if j.with_row and j.put_count > 0:
                year["null_days"] += j.null_days
                year["missing_days"] += j.missing_days
                year["zero_days"] += j.zero_days
            if j.reason is None:
                eligible.append(j)
            else:
                year[j.reason] += 1
        year["eligible"] += len(eligible)
        year["zero_put"] += sum(j.put == 0 for j in eligible)
        order = ranked(day, eligible)
        out.counts.setdefault(key, []).append(len(order))
        out.months.setdefault(day.isoformat()[:7], []).append(len(order))
        if len(order) < FEW_NAMES:
            out.few.append((day.isoformat(), len(order)))
        if at == 0 or sessions[at - 1].month != day.month:
            out.samples.setdefault(key, []).append(
                {"day": day.isoformat(), **_sample(judged)}
            )
        for gap in gaps:
            if not gap.listed(day):
                continue
            part = out.gaps.setdefault(gap.label, Counter())
            part["signal_days"] += 1
            part["names"] += sum(
                panel.symbols.get(iid, ("", "", ""))[1] in gap.symbols for iid in ids
            )
        chosen = [j.instrument_id for j in order[:top]]
        year["listed"] += len(chosen)
        ctx.seconds["names"] += time.perf_counter() - t0
        out.population[at + 1] = ids
        out.subset[at + 1] = [j.instrument_id for j in order]
        t0 = time.perf_counter()
        _units(warrants, days, order, key, out)
        ctx.seconds["units"] += time.perf_counter() - t0
        if not chosen:
            out.apart["no_list"] += 1
            continue
        out.list_days += 1
        year["list_days"] += 1
        filled = _fillable(ctx, chosen, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        if filled:
            out.filled[at + 1] = len(filled)
        t0 = time.perf_counter()
        if b1_start is None or at < b1_start:
            out.apart["before_b1"] += 1
        else:
            b1 = [row[0] for row in r9.rank(ctx, b1_spec, day, every).rows]
            share = overlap_share(chosen, set(b1[: b1_spec["top"]]))
            if share is None:
                out.apart["b1_empty"] += 1
            else:
                out.overlap[B1].setdefault(key, []).append(share)
        ctx.seconds["b1"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        ratios, flows = [], []
        for iid in chosen:
            item = panel.series[iid]
            value = short_margin_ratio(item, item.position[day])
            if value is not None:
                ratios.append(value)
            flow = wv_20(ctx, iid, sessions, at)
            if flow is None:
                out.apart["bj2_missing"] += 1
            else:
                flows.append(flow)
        if ratios:
            out.overlap["margin"].setdefault(key, []).append(statistics.fmean(ratios))
        else:
            out.apart["margin_missing"] += 1
        if flows:
            out.overlap["bj2"].setdefault(key, []).append(statistics.fmean(flows))
        else:
            out.apart["bj2_days_missing"] += 1
        ctx.seconds["listed"] += time.perf_counter() - t0
        if not keep_rows:
            continue
        out.picks[at + 1] = chosen
        for place, j in enumerate(order[:top], 1):
            exchange, symbol, _ = panel.symbols.get(j.instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "put_share_5": f"{float(j.share):.8f}",
                    "call_amount_5": j.call,
                    "put_amount_5": j.put,
                    "put_count": j.put_count,
                    "eligible": len(order),
                    "tie": pr.tie_break(day, j.instrument_id)[:12],
                }
            )
    year_dup = Counter(str(d.year) for _iid, d in warrants.duplicates
                       if sessions[first - 1] <= d <= sessions[last - 1])  # fmt: skip
    for key, n in year_dup.items():
        out.years.setdefault(key, Counter())["duplicates"] += n
    if not keep_rows:
        out.population = {}
        out.subset = {}
    out.years = {key: out.years[key] for key in sorted(out.years)}
    return out


def _units(warrants: Warrants, days, order: list[Judged], key: str, out: Plan) -> None:
    """``UNITS_RULE`` on one T's eligible names."""

    xs, ys = [], []
    for j in order:
        value = units_share(warrants.rows.get(j.instrument_id, {}), days)
        if value is None:
            out.apart["units_missing"] += 1
            continue
        xs.append(float(j.share))
        ys.append(value)
    rho = lib.spearman(xs, ys)
    if rho is None:
        out.apart["units_days_missing"] += 1
    else:
        out.overlap["units"].setdefault(key, []).append(rho)


def count_summary(by_key: dict[str, list[int]]) -> dict[str, Any]:
    """第 11 點: each key's (year or month) p10／p50／p90 of the eligible names
    and the days with ≤ N."""

    top = HYPOTHESES["BJ1"]["top"]

    def part(values: list[int]) -> dict[str, Any]:
        few = sum(v <= top for v in values)
        return {
            "days": len(values),
            **{f"p{round(q * 100)}": percentile(values, q) for q in PERCENTILES},
            "at_most_n_days": few,
            "at_most_n": few / len(values) if values else None,
        }

    out = {key: part(values) for key, values in sorted(by_key.items())}
    out["all"] = part([v for values in by_key.values() for v in values])
    return out


def sample_summary(samples: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """第 5 點's table: each year's median of its sampled months."""

    out = {}
    for year, rows in sorted(samples.items()):
        part: dict[str, Any] = {"months": len(rows)}
        for key in REGISTERED_YEAR_KEYS:
            values = [row[key] for row in rows if row[key] is not None]
            part[key] = statistics.median(values) if values else None
        out[year] = part
    return out


def gap_days(ctx: Any, segment: str) -> dict[str, dict[str, int]]:
    """``GAP_RULE``: each gap's warrants and sessions listed in the segment by
    the registration's calendar (the exploration from the data's first day)."""

    first_day, last_day = SEGMENTS[segment]
    days = [
        d
        for d in ctx.panel.sessions
        if (first_day is None or d >= first_day) and d <= last_day
    ]
    return {
        gap.label: {"warrants": gap.warrants, "days": sum(gap.listed(d) for d in days)}
        for gap in gaps_of(ctx.issues)
    }


def old_format(ctx: Any) -> int:
    """``OLD_FORMAT_RULE``."""

    return sum(
        issue.reason == OLD_FORMAT and issue.last > OLD_FORMAT_LAST
        for issue in ctx.issues
    )


def null_rows(ctx: Any, first: int, last: int) -> int:
    """The v2 rows with a NULL amount dated from the segment's first window
    to its end: every underlying (TWSE, ETF, outside the population too),
    more than the windows of the eligible names read."""

    sessions = ctx.panel.sessions
    low = window(sessions, first - 1)[0]
    high = sessions[last - 1]
    return sum(
        row.call_amount is None or row.put_amount is None
        for on in ctx.warrants.rows.values()
        for day, row in on.items()
        if low <= day <= high
    )


def segment_days(sessions: list[date], segment: str) -> int:
    """第 5 點's 交易日: the sessions from the first signal date (the
    exploration) or the segment's first day to its last day."""

    first_day, last_day = SEGMENTS[segment]
    start = FIRST_SIGNAL if first_day is None else first_day
    return sum(start <= d <= last_day for d in sessions)


def _differs(mine, theirs) -> bool:
    if theirs is None or mine is None:
        return mine != theirs
    if theirs == 0:
        return mine != 0
    return abs(mine / theirs - 1) > REGISTERED_SHARE


def questions(result: dict[str, Any], segment: str, sessions: list[date]) -> dict:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration, against the registration's tables."""

    days = segment_days(sessions, segment)
    sample = result.get("sample") or {}
    years = {}
    for year in WHOLE_YEARS:
        if year not in sample:
            continue
        theirs = dict(zip(REGISTERED_YEAR_KEYS, REGISTERED_YEARS[year][1:]))
        mine = sample[year]
        years[year] = {
            key: [mine.get(key), theirs[key], _differs(mine.get(key), theirs[key])]
            for key in REGISTERED_YEAR_KEYS
        }
    gaps = {}
    for label, part in (result.get("gap_days") or {}).items():
        warrants, *by_segment = REGISTERED_GAPS[label]
        theirs = by_segment[0 if segment == EXPLORATION else 1]
        gaps[label] = {
            "warrants": [part["warrants"], warrants, part["warrants"] != warrants],
            "days": [part["days"], theirs, _differs(part["days"], theirs)],
        }
    out = {
        "null_rows": result.get("null_rows", 0),
        "few": list(result.get("few") or []),
        "days": [days, REGISTERED_DAYS[segment], days != REGISTERED_DAYS[segment]],
        "years": years,
        "gaps": gaps,
        "old_format": result.get("old_format", 0),
    }
    out["ask"] = bool(
        out["null_rows"]
        or out["few"]
        or out["days"][2]
        or any(cell[2] for row in years.values() for cell in row.values())
        or any(cell[2] for row in gaps.values() for cell in row.values())
        or out["old_format"]
    )
    return out


def row_questions(state: dict[str, Any]) -> dict[str, Any]:
    """範圍第 4 項: the rows' state against 資料限制「列的狀態」."""

    out = {
        key: [state.get(key), value, state.get(key) != value]
        for key, value in REGISTERED_ROWS.items()
        if key != "underlyings"
    }
    mine = state.get("underlyings") or {}
    for key, value in REGISTERED_ROWS["underlyings"].items():
        out[key] = [mine.get(key), value, mine.get(key) != value]
    for key, value in mine.items():
        if key not in REGISTERED_ROWS["underlyings"]:
            out[key] = [value, None, True]
    out["ask"] = any(cell[2] for cell in out.values())
    return out


def invested_estimate(
    filled: dict[int, int], first: int, last: int, hold: int, top: int
):
    """``LISTED_RULES["invested"]`` (--coverage-only): each session with an
    equity, Σ min(filled, top) ÷ top over the buy sessions in (s − hold, s],
    ÷ hold; the mean."""

    if last < first:
        return None
    values = []
    for s in range(first, last + 1):
        total = sum(
            min(filled.get(b, 0), top) / top for b in range(s - hold + 1, s + 1)
        )
        values.append(total / hold)
    return statistics.fmean(values)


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
) -> tuple[pr.Simulation, pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population, the sub-population): the first N,
    1/N of T's account each; the population and the sub-population every
    signal date, 1/n each; K = hold; an account without cash does not buy."""

    spec = HYPOTHESES[name]
    hold = spec["hold"]
    mine = simulate_with_cash(planned.picks, ctx.quote, first, last, hold, spec["top"])
    population = simulate_with_cash(
        planned.population, ctx.quote, first, last, hold, None
    )
    subset = simulate_with_cash(planned.subset, ctx.quote, first, last, hold, None)
    return mine, population, subset


def _listed(planned: Plan) -> dict[str, Any]:
    return {
        "years": {key: dict(row) for key, row in planned.years.items()},
        "counts": count_summary(planned.counts),
        "months": count_summary(planned.months),
        "few": planned.few,
        "sample": sample_summary(planned.samples),
        "gaps": {key: dict(row) for key, row in planned.gaps.items()},
        "overlap": {
            B1: overlap_summary(planned.overlap[B1]),
            "short_margin_ratio": overlap_summary(planned.overlap["margin"]),
            "bj2": overlap_summary(planned.overlap["bj2"]),
            "units": overlap_summary(planned.overlap["units"]),
            "apart": dict(planned.apart),
        },
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BJ1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window_ = segment_window(sessions, segment, spec)
    if window_ is None:
        result["reason"] = "no_sessions"
        return result
    first, last = window_
    days = last - first + 1
    result["window"] = _window_facts(sessions, window_)
    if segment != USED and not coverage_only:
        if not _prerequisites(db, result, segment, sessions, first, last):
            return result
    ctx.seconds.clear()
    started = time.monotonic()
    planned = plan_bj1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result.update(_listed(planned))
    result["gap_days"] = gap_days(ctx, segment) if segment != USED else None
    result["old_format"] = old_format(ctx)
    result["null_rows"] = null_rows(ctx, first, last)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = {"days": planned.fill_days}
        result["invested"] = invested_estimate(
            planned.filled, first, last, spec["hold"], spec["top"]
        )
        result["questions"] = questions(result, segment, sessions)
        return result
    mine, population, subset = engines(ctx, name, planned, first, last)
    returns = pr.daily_returns(mine.equity)
    others = pr.daily_returns(population.equity)
    subs = pr.daily_returns(subset.equity)
    taiex = ex._taiex(ctx.panel, first, last)
    differences = [a - b for a, b in zip(returns, others)]
    excess = {
        POPULATION: pr.excess_metrics(differences),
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
    result["counts_traded"] = {
        name: dict(mine.counts),
        POPULATION: dict(population.counts),
        SUBSET: dict(subset.counts),
    }
    bought = len(mine.positions)
    result["unsold_share"] = mine.counts.get("unsold", 0) / bought if bought else None
    result["fill_days"] = {"days": fill_days(mine)}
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
        f"- 段落（第 5 點，共同的分段）：探索段 {FIRST_SIGNAL}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）；"
        "訊號依 T 的下一個交易日分段，段頭第一個 T 的窗口讀段前的權證列"
    )


def years_lines(years: dict[str, Any]) -> list[str]:
    """第 11 點's counts by T's year."""

    head = ["T 的年", "上櫃母體", "T 日有列", "T 日沒有列", "T 日 `put_count`＝0", "窗口有 NULL",
            "窗口金額 0", "合格", "其中認售 0", "進名單", "有成交的檔次", "有名單的訊號日",
            "有成交的訊號日", "不在母體的上櫃股", "上市與 ETF 標的", "窗口 NULL 的日",
            "窗口沒有列的日", "窗口金額 0 的日", "重複列"]  # fmt: skip
    keys = ("population", "with_row", "no_row", "no_put", "null", "no_trade",
            "eligible", "zero_put", "listed", "filled", "list_days", "fill_days",
            "outside", "other", "null_days", "missing_days", "zero_days",
            "duplicates")  # fmt: skip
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


def count_lines(counts: dict[str, Any], label: str) -> list[str]:
    lines = [
        f"| {label} | 天數 | p10 | p50 | p90 | 10 檔以下的天數 | 占比 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, part in counts.items():
        lines.append(
            f"| {'全段' if key == 'all' else key} | {part['days']:,} | {part['p10']} "
            f"| {part['p50']} | {part['p90']} | {part['at_most_n_days']:,} "
            f"| {_pct(part['at_most_n'], 1)} |"
        )
    return lines


def gap_lines(gaps: dict[str, Any], days: dict[str, Any] | None) -> list[str]:
    lines = [
        "| 缺口 | 權證 | 段內交易日（登記段的口徑） | 有掛牌的訊號日 | 標的在母體的（T, 標的） |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for gap in GAPS:
        label = gap["label"]
        part = gaps.get(label) or {}
        mine = (days or {}).get(label) or {}
        names = f"{part.get('names', 0):,}" if gap["symbols"] else "不推"
        lines.append(
            f"| `{label}` | {mine.get('warrants', '—')} | {mine.get('days', '—')} "
            f"| {part.get('signal_days', 0):,} | {names} |"
        )
    return lines


def overlap_lines(overlap: dict[str, Any]) -> list[str]:
    apart = overlap.get("apart") or {}

    def mean(key: str, digits: int = 3) -> str:
        part = overlap.get(key) or {}
        value = part.get("mean")
        return f"{lib.num(value, digits)}（{part.get('days', 0):,} 天）"

    return [
        f"- 和 B1 的重疊比例 {mean(B1)}；不計入：BJ1 沒有名單 {apart.get('no_list', 0):,} 天、"
        f"B1 起日以前 {apart.get('before_b1', 0):,} 天、B1 名單是空的 {apart.get('b1_empty', 0):,} 天",
        f"- 名單的平均券資比 {mean('short_margin_ratio')}；名單裡沒有值的天 "
        f"{apart.get('margin_missing', 0):,}",
        f"- 名單的平均 BJ2 量（`wv_20`）{mean('bj2', 5)}；沒有值的檔次 {apart.get('bj2_missing', 0):,}、"
        f"整份名單都沒有值的天 {apart.get('bj2_days_missing', 0):,}",
        f"- 單位版和金額版的名次相關 {mean('units')}；不算的檔次 {apart.get('units_missing', 0):,}、"
        f"不計入的天 {apart.get('units_days_missing', 0):,}",
    ]


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 11 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    if result.get("years") is None:
        return lines
    lines += [
        f"## 依年的件數與不合格的原因（{name} 第 11 點，只列出、不判定）",
        "",
        OVERLAP_NOTE["years"] + "。",
        "",
        *years_lines(result["years"]),
        "",
        f"## 每天合格檔數（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["counts"] + "。",
        "",
        *count_lines(result.get("counts") or {}, "年"),
        "",
        *count_lines(result.get("months") or {}, "月"),
        "",
        f"## 覆蓋缺口（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["gaps"] + "。",
        "",
        *gap_lines(result.get("gaps") or {}, result.get("gap_days")),
        "",
        f"`old_name_format` 的權證 `last_date` 在 {OLD_FORMAT_LAST} 以後的：{result.get('old_format', 0):,} 檔。",
        "",
        f"## 和 B1 的重疊、券資比、BJ2 量與名次相關（{name} 第 11 點）",
        "",
        OVERLAP_NOTE["b1"] + "。",
        "",
        OVERLAP_NOTE["bj2"] + "。",
        "",
        OVERLAP_NOTE["units"] + "。",
        "",
        *overlap_lines(result.get("overlap") or {}),
        "",
    ]
    return lines


def no_cash_line(name: str, counts: dict[str, dict[str, int]]) -> str:
    """round43_research's NO_CASH_RULE's listed counts."""

    def one(c: dict[str, int]) -> str:
        return f"{c.get('no_cash', 0):,} 檔次（{c.get('no_cash_days', 0):,} 個訊號日）"

    parts = [f"{name} {one(counts[name])}", f"上櫃母體 {one(counts[POPULATION])}"]
    if SUBSET in counts:
        parts.append(f"合格子母體 {one(counts[SUBSET])}")
    return (
        "子帳戶沒有現金不買（第四十八輪實作釋義，不算進買進、勝率與期末未賣）："
        + "、".join(parts)
    )


def _head_lines(
    result: dict[str, Any], header: dict[str, Any], spec: dict[str, Any]
) -> list[str]:
    name = result["hypothesis"]
    segment = SEGMENT_NAMES[result["segment"]]
    window_ = result["window"] or {}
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
        f"- 假設：{spec['direction']}；{spec['label']}；每天 {spec['top']} 檔、"
        f"K＝{spec['hold']}（持有 {spec['hold']} 日）",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        f"- 期間：訊號日 {window_.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window_.get('first_session', '—')}～{window_.get('last_session', '—')}，共 "
        f"{window_.get('days', 0)} 個交易日",
        f"- 有成交的訊號日：{fills.get('days', '—')}（只列出，不設下限）",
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
            _excess_line("超額（對合格子母體，只列出）", e[SUBSET]),
            _excess_line("超額（對上櫃母體，判定）", e[POPULATION]),
            f"| 絕對報酬（扣成本，判定） | {a['days']} | {_pct(a['mean'], 3)} "
            f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
            "",
            f"門檻：t ≥ {threshold(result.get('min_t', MIN_T))}。",
            "",
            OVERLAP_NOTE["subset"] + "。",
            "",
            "## 只列出",
            "",
            "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
        labels = {
            name: name,
            POPULATION: "上櫃母體（基準）",
            SUBSET: "合格子母體",
            TAIEX: "加權指數（價格指數）",
        }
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
        counts = result["counts_traded"][name]
        lines += [
            "",
            f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(w['rate'], 1)}"
            f"（{w['won']:,}／{w['bought']:,}，期末未賣 {w['unsold']:,}）。",
            f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
            f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
            f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
            f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}。",
            no_cash_line(name, result["counts_traded"]) + "。",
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
    mine, population, subset = result["_equity"]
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
    excess = result.get("excess") or {}
    if SUBSET in excess:
        row["subset_excess"] = excess[SUBSET]
    for key in ("fill_days", "counts", "overlap"):
        if result.get(key) is not None:
            row[key] = result[key]
    if "counts_traded" in result:
        row["no_cash"] = {
            key: {k: counts.get(k, 0) for k in ("no_cash", "no_cash_days")}
            for key, counts in result["counts_traded"].items()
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
        OVERLAP_NOTE["BJ1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十八輪：BJ1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BJ1 是每日名單＋K 份子帳戶（BD1 的帳戶，`portfolio_research.simulate`，N＝10、K＝5）；"
        "母體與基準只取上櫃，選股只在合格子集；日數是有淨值的交易日",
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
    head = "| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對上櫃母體超額 | t | 絕對報酬 | 判定 |"
    rule = "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    lines += ["", "## 判定", "", head, rule]
    for name, row in report["hypotheses"].items():
        lines.append(_overview_line(name, row, judged=True))
    listed = []
    for name, row in report["hypotheses"].items():
        fills = row.get("fill_days")
        if fills:
            listed.append(f"- {name} 有成交的訊號日 {fills['days']:,}")
        sub = row.get("subset_excess")
        if sub:
            listed.append(
                f"- {name} 對合格子母體的超額 {_pct(sub.get('mean'), 3)}（t {_t(sub.get('t'))}）"
            )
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
    "- 只數列、檔數、日期與成交，讀權證列的金額與檔數；不跑模擬、不算報酬",
    f"- BJ1：{DEGENERATE['BJ1']}",
    "- 依年的件數與不合格的原因（第 11 點）：" + OVERLAP_NOTE["years"],
    "- 每天合格檔數（第 11 點）：" + OVERLAP_NOTE["counts"],
    "- 覆蓋缺口（第 11 點）：" + OVERLAP_NOTE["gaps"],
    "- 和 B1 的重疊（第 11 點）：" + OVERLAP_NOTE["b1"],
    "- BJ2 量（第 11 點）：" + OVERLAP_NOTE["bj2"],
    "- 名次相關（第 11 點）：" + OVERLAP_NOTE["units"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬、不看子帳戶的現金",
    "- 平均投入比例是不讀價格的估計：每個有淨值的交易日，含當天在內的前 5 個訊號日（5 份子帳戶）各自 T+1 買得到的檔數 ÷ 10 的平均，"
    "再對交易日平均（不計順延與子帳戶的現金）；期末未賣的比例與 `no_cash` 由探索段、驗證段的報告列模擬的實數；對合格子母體的超額不列",
    "- 和登記段第 5 點的段落表對照：段內交易日從探索段的第一個訊號日 2017-04-27（驗證段從 2020-01-02）數到段末，"
    "和登記段同一個口徑；本工具有淨值的交易日從下一個交易日起，探索段少 1 日是口徑差",
    "- 和登記段第 5 點「依年的檔數」對照：同一種抽樣（每月第一個交易日，取該年各月的中位），只算訊號日在段內的月份；"
    "口徑差：登記段的上櫃母體是近似（這一檔自己的日線均量、沒扣日線排除清單），本工具是共同口徑母體再只取上櫃；"
    "「5 日內有成交」是窗口內不是 NULL 的金額合計 > 0；訊號日整年在段內的年（2018～2023）任一欄差超過 10% 時提問",
    "- 和資料限制「列的狀態」對照：全表只用 `count`，各 `rule_version`／`source` 的列數與起訖日、`*_amount`／`*_volume` 是 NULL 的列數、"
    "`call_count`＝0 與 `put_count`＝0 的列數、依標的交易所與類型的標的數與列數；`warrants` 依版本與 `unmatched_reason` 的列數只列出",
    "- 和資料限制的覆蓋缺口表對照：權證檔數與段內交易日數；登記段的探索段交易日從權證資料的第一天（2016-07-01）數到 2019-12-31，"
    "驗證段 2020-01-02～2024-09-27，本工具照同一個口徑數；另列有掛牌的訊號日數",
)


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:,.3f}".rstrip("0").rstrip(".")
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return f"{_cell(value[0])} 檔、{_cell(value[1])} 列"
    return str(value)


def question_lines(segments: dict[str, Any], rows: dict[str, Any]) -> list[str]:
    lines = []
    for segment, part in segments.items():
        stage = SEGMENT_NAMES[segment]
        for name, row in part["hypotheses"].items():
            q = row.get("questions") or {}
            days = q.get("days") or [None, None, False]
            years = [
                f"{year} 年 {key}"
                for year, cells in (q.get("years") or {}).items()
                for key, cell in cells.items()
                if cell[2]
            ]
            gaps = [
                f"`{label}` {key}"
                for label, cells in (q.get("gaps") or {}).items()
                for key, cell in cells.items()
                if cell[2]
            ]
            few = q.get("few") or []
            lines += [
                f"- {stage} {name} 段內日期範圍（第一個窗口起到段末，含上市、ETF 與不在母體的標的）`*_amount` 是 NULL 的 v2 列：{q.get('null_rows', 0):,}（登記段 0）",
                f"- {stage} {name} 合格檔數不到 10 的訊號日：{len(few):,} 天"
                + (
                    "（" + "、".join(f"{d} {n} 檔" for d, n in few) + "）"
                    if few
                    else ""
                ),
                f"- {stage} {name} 段內交易日 {_cell(days[0])}（登記段 {_cell(days[1])}）："
                + ("不同" if days[2] else "相同"),
                f"- {stage} {name} 「依年的檔數」差超過 10% 的格："
                + ("、".join(years) or "沒有"),
                f"- {stage} {name} 覆蓋缺口表不同的格：" + ("、".join(gaps) or "沒有"),
                f"- {stage} {name} `old_name_format` 的權證 `last_date` 在 2017-04-20 以後的："
                f"{q.get('old_format', 0):,} 檔",
            ]
    changed = [key for key, cell in rows.items() if key != "ask" and cell[2]]
    lines.append("- 「列的狀態」和登記段不同的項：" + ("、".join(changed) or "沒有"))
    return lines


def days_lines(segments: dict[str, Any]) -> list[str]:
    lines = [
        "| 段 | 段內交易日 | 登記段 | 有淨值的交易日 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            q = (row.get("questions") or {}).get("days") or [None, None]
            lines.append(
                f"| {SEGMENT_NAMES[segment]} | {_cell(q[0])} | {_cell(q[1])} "
                f"| {_cell((row.get('window') or {}).get('days'))} |"
            )
    return lines


def sample_lines(segments: dict[str, Any]) -> list[str]:
    head = ["段", "年", "月數", "上櫃母體", "T 日有權證列", "5 日內有成交", "BJ1 合格", "其中認售 5 日 0",
            "5 日有成交的檔裡認售 0 的占比"]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---:" for _ in head) + " |",
    ]
    for segment, part in segments.items():
        for row in part["hypotheses"].values():
            for year, cells in (row.get("sample") or {}).items():
                theirs = REGISTERED_YEARS.get(year)
                mine = [cells.get(key) for key in REGISTERED_YEAR_KEYS]
                text = [
                    f"{_cell(m)}（{_cell(t)}）" if theirs else _cell(m)
                    for m, t in zip(mine, (theirs or (None,) * 7)[1:])
                ]
                lines.append(
                    f"| {SEGMENT_NAMES[segment]} | {year} | {cells.get('months')} | "
                    + " | ".join(text)
                    + " |"
                )
    return lines


def row_state_lines(rows: dict[str, Any], state: dict[str, Any]) -> list[str]:
    lines = ["| 項 | 本工具 | 登記段 |", "| --- | ---: | ---: |"]
    for key, cell in rows.items():
        if key == "ask":
            continue
        lines.append(f"| {key} | {_cell(cell[0])} | {_cell(cell[1])} |")
    lines += ["", "各 `rule_version`／`source`："]
    for version, source, n, first, last in state.get("versions") or []:
        lines.append(f"- `{version}`／`{source}`：{n:,} 列，{first}～{last}")
    lines += ["", "`warrants` 依版本與 `unmatched_reason`："]
    for version, reason, n in state.get("issues") or []:
        lines.append(f"- `{version}`／`{reason}`：{n:,} 列")
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    rows = body.get("row_questions") or {}
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BJ1 資料覆蓋（探索段與驗證段，不含報酬）",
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
        "## 探索段前先提問的情況（#1501 範圍第 4 項）",
        "",
        *question_lines(body["segments"], rows),
        "",
        "## 和登記段第 5 點的段落表對照",
        "",
        *days_lines(body["segments"]),
        "",
        "## 和登記段第 5 點「依年的檔數」對照（括號裡是登記段）",
        "",
        *sample_lines(body["segments"]),
        "",
        "## 列的狀態（全表，只用 count）",
        "",
        *row_state_lines(rows, body.get("row_state") or {}),
        "",
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、權證列與標的 "
            f"{load_seconds.get('warrants', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根，"
            f"`warrant_underlying_daily` {part.get('warrant_rows', 0):,} 列。",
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
            "`names` 是母體、窗口、合格與名單（含 T+1 能不能買）；`units` 是名次相關；`b1` 是 B1 的名單；`listed` 是券資比與 BJ2 量。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window_ = row["window"] or {}
            fills = row.get("fill_days") or {}
            lines += [
                f"### {name}（訊號日 {window_.get('first_signal', '—')} 起，{window_.get('days', 0)} 日）",
                "",
                f"有名單的訊號日 {window_.get('list_days', 0):,}、有成交的訊號日 {fills.get('days', 0):,}；"
                f"平均投入比例（估計）{_pct(row.get('invested'), 1)}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        "上面「探索段前先提問的情況」任一項不是 0、不是「沒有」或寫「不同」時，先在工具單提問、不跑探索段。",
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
            "warrant_rows": ctx.warrants.count,
            "reductions": r37.reduction_summary(ctx.market),
        }
        del ctx
        gc.collect()  # one panel at a time
    state = row_state(db)
    body = {
        **public(header),
        "coverage_only": True,
        "tables": tables,
        "segments": segments,
        "row_state": state,
        "row_questions": row_questions(state),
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
    """The exploration and the validation need ``warrant_underlying_daily``
    (the list) and ``warrants`` (the listed gaps, as ``round47_research``
    with the table of its overlap)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十八輪「需要的資料」)"
        for name in (WARRANT_TABLE, ISSUE_TABLE)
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
        help="exploration only: counts of rows, names, dates and fills of the "
        "exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BJ1; each runs "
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
        if args.coverage_only:
            problems = rule_problems(db)
            if problems:
                return _refuse(problems)
            line = run_coverage(db, Path(args.out), command, progress=progress)
        else:
            problems = table_problems(db) or rule_problems(db)
            if problems:
                return _refuse(problems)
            line = run_exploration(
                db, Path(args.out), names, command, progress=progress
            )
    else:
        problems, names, _report = ex.validation_problems(
            db, *gate, HYPOTHESES, DESIGN, definitions_sha256()
        )
        if not problems:
            problems = table_problems(db) or rule_problems(db)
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
            command,
            progress=progress,
        )
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
