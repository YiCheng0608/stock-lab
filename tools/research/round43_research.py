"""Round 43 of the new-strategy exploration: BD1 (#1413).

docs/spec/evidence.md 第四十三輪：BD1 and 第四十三輪實作釋義: the hypothesis
was registered (commit ``61240a41``, #1406, decision 7529055907) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round42_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BD1 is F3 with a line
of its own: a daily list on K accounts (``portfolio_research.simulate``,
N = 20, K = 20); the population (``evidence_lib.universe``), the loading
(``explore_research.load_context``, read by
``portfolio_research.load_market(capital_reduction=True)`` as evidence.md 開頭
「還原」), F3's ``drawdown_60``, ``margin_drop_5``, ``at_most`` and list
(``round10_research``), ``explore_judge``, the gate, the ledgers and the
ledger's write check are imported.  New here are only the reading of
``margin_ratio_adjustments`` and of the 'O' marks of ``margin_lists``, r(d),
m(T), p, ``line_60``, 第 4 點's check, 第 10 點's listed parts and an account
without cash not buying (the #1413 coordinator's decision, as #1411).

Each signal date T (after its close, only T's data and before):

- BD1: the members of T's population with ``drawdown_60`` ≤ ``line_60``
  (= m(T) × r(p) − 1, p the bar of the 60 with the highest close, the latest
  of equal ones) and ``margin_drop_5`` ≤ −0.10, ranked by ``margin_drop_5``
  small first, ties by sha256(<T>:<instrument_id>); the first 20, 1/20 of
  T's account each, held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.458 (92 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of names, dates, fills and the ratio check
of the exploration and the validation, no return at all.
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
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction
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
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402

VERSION = 1
DESIGN = "1413"
TOOL = "round43_research"
REGISTRATION_COMMIT = "61240a41"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1406#issuecomment-7529055907"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
# 第 8 點: the common segments (explore_research.SEGMENTS)
SEGMENTS = dict(ex.SEGMENTS)
SEGMENT_RULE = (
    "the common segments (explore_research.segment_window): the exploration's "
    "signal dates from START, a later segment's from the session before its "
    "first day; each segment reads the bars and the chips to its last day "
    "(included) only; r(p) may read the margin_ratio_adjustments rows in "
    "effect before the segment"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十三輪 門檻: 1 − Φ(z) = 0.025 ÷ 92, z = 3.4584, 3.458 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.458
ROUND = 43
ROUND_SIZE = 1
# the 91 of round 42's paragraph and BD1
CUMULATIVE = 92
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars, the turnovers, "
    "the chips, the margin_ratio_adjustments rows with start_date ≤ the last "
    "day (or NULL, counted only) and the margin_lists with trading_date ≤ the "
    "last day"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, as round37_research 第 3 版, round39_research,
# round41_research and round42_research
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION; "
    "nothing else of the loading changes; drawdown_60 and p use the adjusted "
    "closes of the panel"
)

# 第 2 點: the table, its fields and the time a row is known
RATIO_TABLE = "margin_ratio_adjustments"
RATIO_FIELDS = ("id", "source", "exchange", "instrument_id", "start_date",
                "resume_date", "financing_cut", "reasons_json", "readable",
                "detail_json")  # fmt: skip
SOURCES = {"TWSE": "twse_bfib9u", "TPEx": "tpex_margin_note"}
KNOWN_RULE = (
    "start_date and resume_date are the days a row takes effect and ends; "
    "r(p) reads only rows with start_date ≤ p and whether each is in effect "
    "on p (p ≤ T, known before T's close)"
)
ACTIVE_RULE = (
    "a row is in effect on d when start_date ≤ d and (resume_date > d, or "
    "resume_date NULL and still in effect: OPEN_RULE); calendar dates, not "
    "sessions; a row with start_date NULL is not used (counted)"
)
MATCH_RULE = (
    "a row is the instrument's when its instrument_id is the instrument and "
    "its exchange the instrument's exchange (a transferred stock reads only "
    "the rows of its new exchange's instrument); instrument_id NULL rows are "
    "not used (counted)"
)
OPEN_QUARTER = "2026Q4"
OPEN_RULE = (
    "resume_date NULL: TWSE, the latest quarter of detail_json.seen is "
    "OPEN_QUARTER: in effect; earlier: in effect to that quarter's last day "
    "(included); TPEx, detail_json.ended_list_date NULL: in effect; with a "
    "date: in effect to that list date (included)"
)
# 第 2、4 點: r(d) in tenths (成)
BASES = {"TWSE": ((None, 6),), "TPEx": ((None, 5), (date(2014, 11, 3), 6))}
GENERAL_REASONS = ("股價波動過度劇烈", "成交量過度異常", "股權過度集中")
GENERAL_CAP = 1
TOTAL_CAP = 6
NULL_CUT = 1  # 第 4 點: a TWSE row with financing_cut NULL is 1 成
CUT_RULE = (
    "TWSE: the GENERAL_REASONS rows' cuts summed, at most GENERAL_CAP, plus "
    "the other rows' cuts, at most TOTAL_CAP; rows of one other reason in "
    "effect together count once, the largest cut of them (第四十三輪實作釋義, "
    "#1413 決定 7533543135); a row with financing_cut NULL is NULL_CUT; TPEx: the cut of d's row (two rows in effect: the sum, at "
    "most TOTAL_CAP), a row not readable or with financing_cut NULL makes r "
    "missing; no row in effect: 0; r(d) = (the base of d − the cut) ÷ 10"
)
# 第 5 點: the maintenance ratio m(T) by T's calendar date
MAINTENANCE = ((None, Fraction(12, 10)), (date(2015, 5, 4), Fraction(13, 10)),
               (date(2026, 11, 24), Fraction(12, 10)))  # fmt: skip
LINE = "line_60 = m(T) × r(p) − 1, exact (Fraction), compared as a float"
PEAK_WINDOW = 60
PEAK_RULE = (
    "p: of the PEAK_WINDOW bars c[at − 59] .. c[at] (adjusted closes, the "
    "stock's own bars, the window of drawdown_60), the one with the highest "
    "close, the latest of equal ones; d of r(p) is that bar's trading date"
)
MARGIN_DROP_MAX = -0.10
CONDITION_RULE = (
    "drawdown_60 ≤ line_60 and margin_drop_5 ≤ MARGIN_DROP_MAX, each by "
    "round10_research.at_most; drawdown_60 or margin_drop_5 missing, r(p) "
    "missing or r(p) ≤ 0: not eligible"
)
ORDER_KEYS = (("margin_drop_5", "low"),)
ORDER = (
    "margin_drop_5 small first (round10_research.order_key), ties by "
    "sha256(<T>:<instrument_id>) (portfolio_research.tie_break); both "
    "exchanges in one list"
)
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 20 is 1/20 of T's account's cash; fewer than 20 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20)"
)
# #1413 coordinator's decision (as round42_research 第 2 版, #1411)
NO_CASH_RULE = (
    "T+1's account without cash (its earlier positions due but unsold, their "
    "cash not back) buys nothing that day: listed as no_cash (the day's "
    "names, at most N) and no_cash_days, not in the buys, the fills, the win "
    "rate nor the unsold share; the hypothesis and the population alike; "
    "found as the buys of cost below NO_CASH_COST, the simulation run again "
    "without those days (the equity is the same)"
)
NO_CASH_COST = 1e-12  # the equity starts at 1: below it is a float's residue
# 第 7 點
START = date(2011, 4, 20)
# 第 10 點: the listed parts
EXCHANGES = ("TWSE", "TPEx")
F3 = "F3"
STOP_MARK = "O"
CLASSES = ("m120", "tpex50", "cut_on_p", "r_nonpositive", "r_missing")
CLASS_LABELS = {"m120": "m＝120%", "tpex50": "上櫃基準 50%", "cut_on_p": "p 那天調降中",
                "r_nonpositive": "r(p) ≤ 0", "r_missing": "r(p) 缺值"}  # fmt: skip
CHECK_LABELS = {"consistent": "一致", "inconsistent": "不一致", "blank": "比不了（累計空白）",
                "no_listing": "比不了（找不到有效的編號）",
                "stale": "比不了（清單早於用到的列）"}  # fmt: skip
LISTED_RULES = {
    "hits": (
        "by T's year and exchange: the members of T's population, those with "
        "drawdown_60 and margin_drop_5 both present, F3's hits "
        "(round10_research.rank_f3) and BD1's"
    ),
    "classes": (
        "F3's hits that are not BD1's, by T's year and exchange, in each "
        "class it meets: m120 (m(T) is 120 %), tpex50 (TPEx and p before "
        "2014-11-03), cut_on_p (a row in effect on p), r_nonpositive, "
        "r_missing"
    ),
    "ratios": (
        "the (stock, T) of the measured members whose r(p) used a TWSE row "
        "with financing_cut NULL, whose r(p) is missing, whose TWSE cut "
        "differs from the one summing the rows of one other reason in effect "
        "together (by that reason), whose TPEx p had two rows in effect; the "
        "rows read by "
        "kind (start_date NULL, instrument_id NULL, other exchange, TWSE "
        "financing_cut NULL, TWSE resume_date NULL in effect or ended at its "
        "last quarter, TPEx not readable or financing_cut NULL, TPEx "
        "resume_date NULL with or without ended_list_date)"
    ),
    "check": (
        "第 4 點: each (stock, p) of the measured members whose r(p) used a "
        "TWSE row with financing_cut NULL: the stock's listings of all its "
        "TWSE rows' detail_json.seen, one by (quarter, 編號), taken in "
        "(quarter, 編號) order; its newest row is the one of the latest "
        "start_date (then the largest id); a listing whose newest row is the "
        "previous listing's, that shows a 恢復日 for that row and whose 累計融資 "
        "is blank or below the previous one's is an end, dated that 恢復日; "
        "any other is dated "
        "the latest start_date of its rows (a 恢復日 shown is not read); a "
        "date is at least its quarter's first day and the previous listing's "
        "date (#1413 決定 7533543135); the listing of p is the last by (date, "
        "quarter, 編號) dated on or before p; a listing dated before the "
        "latest start_date of the rows r(p) used (NULL or not) is not "
        "comparable (stale, #1413 review 7535133131); else its 累計融資 "
        "against the cut of CUT_RULE: the same is consistent, else not; no "
        "listing dated on or before p or a blank 累計融資: not comparable "
        "(not inconsistent)"
    ),
    "stopped": (
        "BD1's hits whose p had stopped margin buying: the 'O' mark of the "
        "stock's code in the margin_lists.members_json of its exchange on the "
        "session before p (a list tells the next session's state); no list "
        "that day: counted apart (hits and days)"
    ),
    "overlap": (
        "|BD1's list ∩ F3's first 20| / BD1's names, F3's list being "
        "round10_research.rank_f3 (HYPOTHESES['F3'] 第 1 版) on the same T "
        "and population; a T with no BD1 list or whose F3 list is empty not "
        "in the share (days apart)"
    ),
    "held": (
        "--coverage-only: every name filled at T+1 held 20 sessions from its "
        "buy (no delay); the names held each session of the window, their "
        "mean and the largest, and the sessions with at least one"
    ),
    "invested": "the mean invested share and the unsold positions / the bought ones",
    "questions": (
        "--coverage-only: an inconsistent (stock, p) of the check; a name of "
        "the list with instrument_id NULL; a segment whose sessions holding a "
        "name (held) are fewer than its MIN_SEGMENT_DAYS"
    ),
}

# The registration (docs 第四十三輪：BD1), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BD1": {
        "engine": PORTFOLIO,
        "direction": "散戶槓桿：斷頭賣壓（F3 的新代號）",
        "label": "`drawdown_60` ≤ `line_60`（＝m(T) × r(p) − 1，這一檔 60 日高點那天的融資成數"
        "與 T 日的維持率）且 `margin_drop_5` ≤ −0.10，依 `margin_drop_5` 小者先",
        "rule": "daily",
        "conditions": ("drawdown_60", "margin_drop_5"),
        "order": "margin_drop_5 small first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population",
        "top": 20,
        "hold": 20,
        "start": ("date", START),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "BD1": "① 追繳看整戶維持率，不是個股；同一戶的其他部位會讓實際的追繳線高或低；"
    "② 買進價近似成 60 日高點，買進的成數近似成 p 那天的成數；"
    "③ 調降只管之後新開的融資是推論，沒有查到規章原文；"
    "④ 維持率只查到 2015-05-04 與 2026-11-24 兩次改動；2015-05-04 以前的 120% 從哪天開始、2011～2024 年有沒有別的改動沒有官方沿革表；"
    "2015-08、2020-03 放寬了補繳的擔保品，追繳變少的效果（推論）不在定義裡；"
    "⑤ 融資減少也可能是自願賣出或還款，DB 分不出是不是斷頭（F3 限制②）；"
    "⑥ 上市 2011～2014-04 的成數空白照第 4 點當 1 成，由 `--coverage-only` 核對；"
    "⑦ 定義照摘要與索引頁，未讀全文",
}
# The degenerate cases as the code judges them (第四十三輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BD1": "`drawdown_60`、`margin_drop_5` 照 F3（`round10_research`），缺值時不符合；"
    "p 是 `drawdown_60` 那 60 根（這一檔自己的日線、還原收盤）裡收盤最高的一根，同值取最晚的；"
    "r(p)＝（基準 − 調降）÷ 10，d 是 p 那一根的日期：基準上市 6 成、上櫃 2014-11-03 以前 5 成、起 6 成；"
    "`margin_ratio_adjustments` 只用 `instrument_id` 是這一檔、`exchange` 是這一檔交易所的列（轉板股只讀新交易所那邊），"
    "`start_date` 空白、`instrument_id` 空白的列不用（另列）；"
    "列在 d 有效是 `start_date` ≤ d 且（`resume_date` > d，或 `resume_date` 空白而且還在），用日曆日期比、不數交易日；"
    "`resume_date` 空白時，上市看 `detail_json.seen` 最晚的季，是 2026Q4 的當成還在、早於的到那一季季底（含）有效，"
    "上櫃 `ended_list_date` 空白的當成還在、有日期的到那份清單日（含）有效；"
    "上市的調降：三個一般原因的列合計至多 1 成，加上其他原因的列（同一個其他原因同時有效的多列只算一次、取成數最大的），合計至多 6 成，`financing_cut` 空白的列當 1 成；"
    "上櫃的調降是 d 那一段的 `financing_cut`（同一天兩段時相加、至多 6 成），"
    "`readable` 是 false 或 `financing_cut` 空白的段讓 r(p) 缺值；d 沒有有效的列時調降是 0；"
    "m(T) 依 T 的日期：2015-05-03 以前 1.2、2015-05-04～2026-11-23 1.3、2026-11-24 起 1.2；"
    "`line_60`＝m(T) × r(p) − 1 精確計算，`drawdown_60` ≤ `line_60` 與 `margin_drop_5` ≤ −0.10 都用 `round10_research.at_most`；"
    "r(p) 缺值或 ≤ 0 時不符合；"
    '依 `margin_drop_5` 小者先、同值以 `sha256("<T>:<instrument_id>")`；T 日不在母體內的不入選；'
    "符合的超過 20 檔取前 20 名，不足 20 檔的部分留現金，沒有符合的日子那份子帳戶留現金；"
    "名單裡買不到的那一份留現金，不遞補；"
    "T+1 那份子帳戶沒有現金（之前的部位到期未賣）時那一天不買，另列 `no_cash`、`no_cash_days`，母體同一條",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BD1_survivor": "- 存活者偏差（BD1）：小。`margin_ratio_adjustments` 含之後下市的股票；"
    "對不到 `instruments` 的只有上市 12 個 DR 或海外第一上市的代號（202 列），不在研究 DB 的標的裡，也不在母體。"
    "資料限制：上市 2010 年以前沒有、上櫃 2011-01-13 以前不知道幾成；上市 2011～2014-04 的成數空白照第 4 點當 1 成",
    "hits": "依 T 的年與交易所列：母體的檔日、其中 `drawdown_60` 與 `margin_drop_5` 都有值的、"
    "F3 符合的（`round10_research.rank_f3`）與 BD1 符合的。只列出、不判定",
    "classes": "F3 符合、BD1 不符合的檔日，依 T 的年與交易所，在「m＝120%」（m(T) 是 1.2）、"
    "「上櫃基準 50%」（上櫃、p 在 2014-11-03 以前）、「p 那天調降中」（p 那天有有效的列）、"
    "「r(p) ≤ 0」「r(p) 缺值」各多少（一個檔日可以落在幾類）。只列出、不判定",
    "ratios": "第 4 點的資料狀況：兩個值都有的檔日裡，r(p) 用到上市 `financing_cut` 空白的列的、r(p) 缺值的、"
    "上市同一個其他原因同時有效的多列只算一次而和相加不同的（依原因）、上櫃 p 那天有兩段同時有效的；"
    "讀到的列依種類（`start_date` 空白、`instrument_id` 空白、交易所不符、上市成數空白、"
    "上市沒有恢復日而當成還在或到最後一季季底、上櫃讀不出或成數空白、上櫃沒有恢復日而 `ended_list_date` 空白或有日期）。只列出、不判定",
    "check": "第 4 點的核對：兩個值都有的檔日裡，r(p) 用到上市 `financing_cut` 空白的列的每個（檔, p），"
    "把這一檔全部上市列的 `detail_json.seen` 依（季, 編號）併成清單，依（季, 編號）排；"
    "一份清單最新的列是它列出的列裡 `start_date` 最晚的（同日取 id 大的）；最新的列和前一份清單相同、對那一列寫了恢復日、累計融資又是空白或比前一份低的是結束公告，"
    "日子是它對那一列寫的恢復日；其他的日子是它列出的列的 `start_date` 中最晚的（不看上面預告的恢復日）；"
    "日子不早於那一季的第一天，也不早於前一份清單的日子；"
    "p 那天有效的是日子不晚於 p 的最後一份（依日子、季、編號）；它的日子早於 r(p) 用到的任何一列（成數空白與有值的都算）的 `start_date` 時，"
    "是比不了（清單早於用到的列）；否則拿它的累計融資和第 2 點合成的調降比：相同是一致、不同是不一致；"
    "沒有日子不晚於 p 的清單、或累計融資是空白的，也是比不了（三種比不了都不算不一致）",
    "stopped": "p 那天停止融資的符合檔日：BD1 符合的檔日裡，p 的前一個交易日、這一檔交易所那份 `margin_lists.members_json` "
    "這一檔代號的註記有 `O` 的，依 T 的年與交易所列；那天那個交易所沒有名單的檔日與天數另列。只列出、不判定",
    "BD1_F3": 'BD1 與 F3（`round10_research` 第 1 版的 `HYPOTHESES["F3"]`，同一個 T、同一份母體算，`round10_research.rank_f3` 的前 20 名）的重疊比例：'
    "|BD1 的名單 ∩ F3 的名單| ÷ BD1 當天的名單檔數；BD1 當天沒有名單、F3 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "held": "每天平均持有檔數（估計，`--coverage-only`）：T+1 有成交的每一檔持有 20 個交易日（買進那天算第 1 天，不計順延），"
    "每個有淨值的交易日數一次再平均，另列最多的一天與至少持有一檔的交易日數",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "drawdown_60",
               "margin_drop_5", "peak_date", "ratio", "maintenance", "line_60",
               "eligible", "tie")  # fmt: skip
COVERAGE_KEYS = ("window", "hits", "ratios", "check", "stopped", "overlap",
                 "fill_days", "held", "picks_null", "questions", "seconds")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "ratio": {
                "table": RATIO_TABLE,
                "fields": list(RATIO_FIELDS),
                "sources": SOURCES,
                "known": KNOWN_RULE,
                "active": ACTIVE_RULE,
                "match": MATCH_RULE,
                "open": [OPEN_QUARTER, OPEN_RULE],
                "bases": {k: [list(map(str, b)) for b in v] for k, v in BASES.items()},
                "cut": [
                    list(GENERAL_REASONS),
                    GENERAL_CAP,
                    TOTAL_CAP,
                    NULL_CUT,
                    CUT_RULE,
                ],
            },
            "line": {
                "maintenance": [[str(day), str(m)] for day, m in MAINTENANCE],
                "line": LINE,
                "peak": [PEAK_WINDOW, PEAK_RULE],
                "margin_drop_max": MARGIN_DROP_MAX,
                "condition": CONDITION_RULE,
                "order": [ORDER, [list(key) for key in ORDER_KEYS]],
                # drawdown_60, margin_drop_5, at_most, order_key and F3's list
                # with their tool (round10_research 第 1 版)
                "f3": [r10.HYPOTHESES[F3], r10.VERSION, r10.definitions_sha256()],
            },
            "account": {
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                "no_cash": [NO_CASH_RULE, NO_CASH_COST],
                # the population, the loading, the window and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
                # _fillable (round33_research), load_statuses' tool
                "fillable": [r33.VERSION, r33.definitions_sha256()],
            },
            "start": [START, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "exchanges": list(EXCHANGES),
                "classes": list(CLASSES),
                "stop_mark": STOP_MARK,
                "labels": [CLASS_LABELS, CHECK_LABELS],
                # reduction_summary's tool
                "reductions": [r37.VERSION, r37.definitions_sha256()],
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
    fields, the time a row is known, the rows in effect, the bases, the cut,
    NULL as 1 成, m(T), line_60, p, −0.10, at_most and F3's tool, the order,
    the population, N, K, the weights, the benchmark, an account without
    cash, the start and the bar exclusions, the segments, the listed parts,
    the costs, the limits, the adjustment).  A changed tool needs a new
    exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ratio:
    """One ``margin_ratio_adjustments`` row, as r(d) reads it."""

    id: int
    exchange: str
    start: date
    end: date | None  # the first day not in effect (None: still in effect)
    cut: int | None  # tenths; None: not known (TPEx: r missing)
    general: bool  # TWSE: one of GENERAL_REASONS
    null_cut: bool  # TWSE: financing_cut NULL, read as NULL_CUT
    reason: str = ""


@dataclass(frozen=True, slots=True)
class Listing:
    """One 編號 of a TWSE stock's answers, all its rows' copies merged."""

    day: date  # an end: the 恢復日 it shows; else the latest start_date (floored)
    quarter: str
    number: int
    cumulative: int | None
    rows: tuple[int, ...]


@dataclass
class Ratios:
    """The rows by instrument, the TWSE listings by instrument and the rows
    read by kind (``LISTED_RULES["ratios"]``)."""

    rows: dict[int, list[Ratio]] = field(default_factory=dict)
    listings: dict[int, list[Listing]] = field(default_factory=dict)
    read: Counter = field(default_factory=Counter)
    described: dict[int, dict[str, Any]] = field(default_factory=dict)


def _day(value: Any) -> date | None:
    if value is None or value == "":
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def quarter_end(label: str) -> date:
    """The last day of quarter ``YYYYQn``."""

    year, quarter = int(label[:4]), int(label[5:])
    if quarter == 4:
        return date(year, 12, 31)
    return date(year, 3 * quarter + 1, 1) - timedelta(days=1)


def _end(
    source: str, resume: date | None, detail: dict[str, Any], read: Counter
) -> date | None:
    """``OPEN_RULE``: the first day the row is not in effect."""

    if resume is not None:
        return resume
    if source == SOURCES["TWSE"]:
        seen = sorted((detail or {}).get("seen") or {})
        if not seen or seen[-1] >= OPEN_QUARTER:
            read["twse_open"] += 1
            return None
        read["twse_ended"] += 1
        return quarter_end(seen[-1]) + timedelta(days=1)
    ended = _day((detail or {}).get("ended_list_date"))
    if ended is None:
        read["tpex_open"] += 1
        return None
    read["tpex_ended"] += 1
    return ended + timedelta(days=1)


def ratios_of(rows: Iterator[tuple], exchanges: dict[int, str]) -> Ratios:
    """``MATCH_RULE``, ``OPEN_RULE``: (id, source, exchange, instrument_id,
    start_date, resume_date, financing_cut, reasons_json, readable,
    detail_json) rows into ``Ratios``; ``exchanges`` is each instrument's."""

    out = Ratios()
    seen_of: dict[int, list[tuple[Ratio, dict[str, Any]]]] = defaultdict(list)
    read = out.read
    for (
        rid,
        source,
        exchange,
        iid,
        start,
        resume,
        cut,
        reasons,
        readable,
        detail,
    ) in rows:
        read["rows"] += 1
        if source not in SOURCES.values():
            read["other_source"] += 1
            continue
        start = _day(start)
        if start is None:
            read["no_start"] += 1
            continue
        if iid is None:
            read["no_instrument"] += 1
            continue
        if exchanges.get(int(iid)) != exchange:
            read["other_exchange"] += 1
            continue
        detail = json.loads(detail) if isinstance(detail, str) else (detail or {})
        reasons = json.loads(reasons) if isinstance(reasons, str) else (reasons or [])
        end = _end(source, _day(resume), detail, read)
        if source == SOURCES["TWSE"]:
            reason = reasons[0] if reasons else ""
            null = cut is None
            read["twse"] += 1
            read["twse_null"] += null
            row = Ratio(int(rid), exchange, start, end, NULL_CUT if null else int(cut),
                        reason in GENERAL_REASONS, null, reason)  # fmt: skip
            seen_of[int(iid)].append((row, detail))
        else:
            known = bool(readable) and cut is not None
            read["tpex"] += 1
            read["tpex_unreadable"] += not bool(readable)
            read["tpex_null"] += bool(readable) and cut is None
            row = Ratio(int(rid), exchange, start, end, int(cut) if known else None,
                        False, False, "".join(reasons))  # fmt: skip
        out.rows.setdefault(int(iid), []).append(row)
        out.described[int(rid)] = {
            "id": int(rid),
            "start": start.isoformat(),
            "resume": None if resume is None else str(resume)[:10],
            "reason": row.reason,
            "cut": cut,
        }
    for rows_ in out.rows.values():
        rows_.sort(key=lambda r: (r.start, r.id))
    for iid, found in seen_of.items():
        out.listings[iid] = listings_of(found)
    return out


def listings_of(found: list[tuple[Ratio, dict[str, Any]]]) -> list[Listing]:
    """``LISTED_RULES["check"]``: a stock's 編號 by (quarter, 編號), dated
    as a start or an end, sorted by (date, quarter, 編號)."""

    merged: dict[tuple[str, int], dict[str, Any]] = {}
    for row, detail in found:
        for quarter, answer in ((detail or {}).get("seen") or {}).items():
            for listing in answer.get("listings") or []:
                number, _cut, _raise, resume, cumulative = listing[:5]
                item = merged.setdefault(
                    (quarter, int(number)), {"cumulative": cumulative, "rows": {}}
                )
                if item["cumulative"] is None:
                    item["cumulative"] = cumulative
                item["rows"][row.id] = (row.start, _day(resume) if resume else None)
    out: list[Listing] = []
    previous: tuple[int, int | None, date] | None = None  # newest, 累計, date
    for (quarter, number), item in sorted(merged.items()):
        rows = item["rows"]
        newest = max(rows, key=lambda rid: (rows[rid][0], rid))
        cumulative = None if item["cumulative"] is None else int(item["cumulative"])
        day = max(start for start, _resume in rows.values())
        if (
            previous is not None
            and previous[0] == newest
            and rows[newest][1] is not None
            and (
                cumulative is None
                or (previous[1] is not None and cumulative < previous[1])
            )
        ):
            day = rows[newest][1]
        day = max(day, quarter_start(quarter))
        if previous is not None:
            day = max(day, previous[2])
        out.append(Listing(day, quarter, number, cumulative, tuple(sorted(rows))))
        previous = (newest, cumulative, day)
    out.sort(key=lambda x: (x.day, x.quarter, x.number))
    return out


def quarter_start(quarter: str) -> date:
    year, q = int(quarter[:4]), int(quarter[-1])
    return date(year, 3 * q - 2, 1)


has_table = r33.has_table


def load_exchanges(db: Path) -> dict[int, str]:
    con = lib.connect_read_only(db)
    try:
        return {
            int(iid): exchange or ""
            for iid, exchange in con.execute("select id, exchange from instruments")
        }
    finally:
        con.close()


def load_ratios(db: Path, end: date, exchanges: dict[int, str]) -> Ratios:
    """第 2 點: the rows with start_date ≤ ``end`` or NULL; no table, none."""

    if not has_table(db, RATIO_TABLE):
        return Ratios()
    con = lib.connect_read_only(db)
    try:
        return ratios_of(
            con.execute(
                f"select {', '.join(RATIO_FIELDS)} from {RATIO_TABLE} "
                "where start_date is null or start_date <= ?",
                (end.isoformat(),),
            ),
            exchanges,
        )
    finally:
        con.close()


@dataclass
class Stops:
    """``margin_lists`` to the segment's last day: which (exchange, day)
    have a list and the codes marked STOP_MARK on it."""

    present: set[tuple[str, date]] = field(default_factory=set)
    marked: dict[tuple[str, date], frozenset[str]] = field(default_factory=dict)


def stops_of(rows: Iterator[tuple]) -> Stops:
    out = Stops()
    for exchange, day, text in rows:
        when = _day(day)
        members = json.loads(text) if text else {}
        out.present.add((exchange, when))
        marked = frozenset(
            code
            for code, note in (members or {}).items()
            if STOP_MARK in str(note or "")
        )
        if marked:
            out.marked[(exchange, when)] = marked
    return out


def load_stops(db: Path, end: date) -> Stops:
    if not has_table(db, "margin_lists"):
        return Stops()
    con = lib.connect_read_only(db)
    try:
        return stops_of(
            con.execute(
                "select exchange, trading_date, members_json from margin_lists "
                "where trading_date <= ?",
                (end.isoformat(),),
            )
        )
    finally:
        con.close()


@dataclass
class Context:
    """``explore_research``'s context (the market, the turnovers, the
    quotes), the ratio rows, the stop marks and the prefix sums F3's
    ``drawdown_60`` keeps.  One panel."""

    base: ex.Context
    ratios: Ratios = field(default_factory=Ratios)
    stops: Stops = field(default_factory=Stops)
    tables: dict[str, bool] = field(default_factory=dict)
    seconds: Counter = field(default_factory=Counter)
    load_seconds: dict[str, float] = field(default_factory=dict)
    # round10_research.drawdown_60's per-instrument prefix sums
    prefix: dict[int, Any] = field(default_factory=dict)
    cache: dict[tuple[int, date], tuple] = field(default_factory=dict)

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
    ``capital_reduction=CAPITAL_REDUCTION``; put back after (as
    ``round41_research``)."""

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
    stops, ``reduction_adjusted``), the turnovers and the chips, the ratio
    rows and the margin lists to ``end``; no bar after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    ratios = load_ratios(db, end, load_exchanges(db))
    ratio_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    stops = load_stops(db, end)
    ctx = Context(
        base,
        ratios=ratios,
        stops=stops,
        load_seconds={
            "panel": panel_seconds,
            "ratios": ratio_seconds,
            "margin_lists": time.monotonic() - t0,
        },
    )
    ctx.tables = {name: has_table(db, name) for name in (RATIO_TABLE, "margin_lists")}
    return ctx


# --- BD1: p, r(d), m(T), line_60 ----------------------------------------------------


def peak(item: lib.Series, at: int) -> int:
    """``PEAK_RULE``: the index of the highest close of the PEAK_WINDOW bars
    to ``at``, the latest of equal ones."""

    best = at - PEAK_WINDOW + 1
    closes = item.close
    for k in range(best + 1, at + 1):
        if closes[k] >= closes[best]:
            best = k
    return best


def base_of(exchange: str, day: date) -> int:
    """第 2 點: the base in tenths on ``day``."""

    out = 0
    for since, tenths in BASES[exchange]:
        if since is None or day >= since:
            out = tenths
    return out


def active(rows: list[Ratio], day: date) -> list[Ratio]:
    """``ACTIVE_RULE``: the rows in effect on ``day``."""

    return [r for r in rows if r.start <= day and (r.end is None or r.end > day)]


def cut_of(exchange: str, rows: list[Ratio]) -> int | None:
    """``CUT_RULE``: the cut in tenths of the rows in effect; None when a
    TPEx row's cut is not known."""

    if exchange == "TWSE":
        general = min(sum(r.cut for r in rows if r.general), GENERAL_CAP)
        return min(general + sum(by_reason(rows).values()), TOTAL_CAP)
    if any(r.cut is None for r in rows):
        return None
    return min(sum(r.cut for r in rows), TOTAL_CAP)


def by_reason(rows: list[Ratio]) -> dict[str, int]:
    """``CUT_RULE``: the TWSE rows of each other reason in effect, the
    largest cut of them (counted once)."""

    out: dict[str, int] = {}
    for r in rows:
        if not r.general:
            out[r.reason] = max(out.get(r.reason, 0), r.cut)
    return out


def merged_reasons(exchange: str, rows: list[Ratio]) -> tuple[str, ...]:
    """``LISTED_RULES["ratios"]``: the other reasons whose rows in effect
    together make the cut differ from their sum (empty when it does not)."""

    if exchange != "TWSE":
        return ()
    general = min(sum(r.cut for r in rows if r.general), GENERAL_CAP)
    summed = min(general + sum(r.cut for r in rows if not r.general), TOTAL_CAP)
    if summed == cut_of(exchange, rows):
        return ()
    counts = Counter(r.reason for r in rows if not r.general)
    return tuple(sorted(reason for reason, n in counts.items() if n > 1))


@dataclass(frozen=True, slots=True)
class RatioOn:
    """r(d) and what it used."""

    ratio: Fraction | None
    cut: int | None
    base: int
    rows: tuple[int, ...]
    null_rows: tuple[int, ...]
    merged: tuple[str, ...] = ()


def ratio_on(ctx: Any, instrument_id: int, exchange: str, day: date) -> RatioOn:
    """第 2、4 點: r(day) of the instrument (``BASES``, ``CUT_RULE``)."""

    key = (instrument_id, day)
    found = ctx.cache.get(key)
    if found is not None:
        return found
    rows = active(ctx.ratios.rows.get(instrument_id, []), day)
    base = base_of(exchange, day) if exchange in BASES else 0
    cut = cut_of(exchange, rows) if exchange in BASES else None
    out = RatioOn(
        None if cut is None else Fraction(base - cut, 10),
        cut,
        base,
        tuple(r.id for r in rows),
        tuple(r.id for r in rows if r.null_cut),
        merged_reasons(exchange, rows) if exchange in BASES else (),
    )
    ctx.cache[key] = out
    return out


def maintenance(day: date) -> Fraction:
    """第 5 點: m(T) by T's calendar date."""

    out = MAINTENANCE[0][1]
    for since, value in MAINTENANCE:
        if since is None or day >= since:
            out = value
    return out


def line_60(m: Fraction, ratio: Fraction) -> Fraction:
    """``LINE``."""

    return m * ratio - 1


@dataclass
class Judged:
    """One member on T: F3's two values, p, r(p), the line and BD1."""

    drawdown: float | None
    margin: float | None
    peak_day: date | None = None
    on: RatioOn | None = None
    m: Fraction | None = None
    line: Fraction | None = None
    ok: bool = False


def judge(ctx: Any, item: lib.Series, at: int, day: date, exchange: str) -> Judged:
    """``CONDITION_RULE`` on member ``item`` at its bar ``at`` of T = ``day``."""

    dd = r10.drawdown_60(ctx, item, at)
    md = r10.margin_drop_5(item, at)
    out = Judged(dd, md)
    if dd is None or md is None:
        return out
    p = peak(item, at)
    out.peak_day = item.dates[p]
    out.on = ratio_on(ctx, item.instrument_id, exchange, out.peak_day)
    out.m = maintenance(day)
    ratio = out.on.ratio
    if ratio is None or ratio <= 0:
        return out
    out.line = line_60(out.m, ratio)
    close, top = r10.drawdown_parts(item, at)
    now, before = r10.margin_parts(item, at)
    out.ok = r10.at_most(dd, close, top, float(out.line)) and r10.at_most(
        md, now, before, MARGIN_DROP_MAX
    )
    return out


def ranked(day: date, values: dict[int, float]) -> list[int]:
    """``ORDER``: margin_drop_5 small first, then the hash."""

    return sorted(
        values,
        key=lambda iid: r10.order_key(
            {"margin_drop_5": values[iid]}, ORDER_KEYS, pr.tie_break(day, iid)
        ),
    )


def check_one(ctx: Any, instrument_id: int, day: date, on: RatioOn) -> dict[str, Any]:
    """``LISTED_RULES["check"]``: p's listing of the stock against the cut."""

    listings = ctx.ratios.listings.get(instrument_id, [])
    at = bisect_right([x.day for x in listings], day) - 1
    out: dict[str, Any] = {"cut": on.cut, "rows": list(on.null_rows)}
    if at < 0:
        out["result"] = "no_listing"
        return out
    listing = listings[at]
    out.update(quarter=listing.quarter, number=listing.number,
               cumulative=listing.cumulative, listed=listing.day.isoformat())  # fmt: skip
    used = set(on.rows)
    starts = [r.start for r in ctx.ratios.rows.get(instrument_id, []) if r.id in used]
    if starts and listing.day < max(starts):
        out["result"] = "stale"
        out["used_from"] = max(starts).isoformat()
    elif listing.cumulative is None:
        out["result"] = "blank"
    else:
        out["result"] = "consistent" if listing.cumulative == on.cut else "inconsistent"
    return out


overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
_fillable = r33._fillable
_window_facts = r5._window_facts


def segment_window(sessions: list[date], segment: str) -> tuple[int, int] | None:
    """第 8 點 (``SEGMENT_RULE``): (first, last) index of the sessions with
    an equity value, or None, as ``explore_research.segment_window`` on a
    daily rule: the exploration's first signal date is START's session
    (``explore_research.start_index``), a later segment's the session before
    its first day; the first signal date is ``first − 1``."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_right(sessions, last_day) - 1
    if first_day is None:
        base = ex.start_index(sessions, ("date", START))
        if base is None:
            return None
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    first = base + 1
    return (first, last) if first <= last else None


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    hits: dict[str, dict[str, Counter]] = field(default_factory=dict)  # year, exchange
    ratios: dict[str, Counter] = field(default_factory=dict)  # year
    checked: dict[tuple[int, date], dict[str, Any]] = field(default_factory=dict)
    stopped: dict[str, dict[str, Counter]] = field(default_factory=dict)
    no_list_days: set[tuple[str, date]] = field(default_factory=set)
    overlap: dict[str, list[float]] = field(default_factory=dict)
    apart: Counter = field(default_factory=Counter)
    filled: dict[int, int] = field(default_factory=dict)  # buy session -> names
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    picks_null: int = 0


def _cell(table: dict[str, dict[str, Counter]], year: str, exchange: str) -> Counter:
    return table.setdefault(year, {}).setdefault(exchange, Counter())


def classes(judged: Judged, exchange: str) -> list[str]:
    """``LISTED_RULES["classes"]`` of an F3 hit that is not BD1's."""

    out = []
    if judged.m == Fraction(12, 10):
        out.append("m120")
    on = judged.on
    if (
        exchange == "TPEx"
        and judged.peak_day is not None
        and on is not None
        and on.base == 5
    ):
        out.append("tpex50")
    if on is not None and on.rows:
        out.append("cut_on_p")
    if on is not None and on.ratio is not None and on.ratio <= 0:
        out.append("r_nonpositive")
    if on is None or on.ratio is None:
        out.append("r_missing")
    return out


def plan_bd1(
    ctx: Any, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True
) -> Plan:
    """BD1 第 2 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    eligible members of T's population, the first 20 by margin_drop_5; the
    population every signal date; the listed parts (第 4、10 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    f3_spec = r10.HYPOTHESES[F3]
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        t0 = time.perf_counter()
        members = lib.universe(panel, day, MIN_LOTS)
        ids = [item.instrument_id for item, _k in members]
        values: dict[int, float] = {}
        judged_of: dict[int, Judged] = {}
        ratios = out.ratios.setdefault(key, Counter())
        for item, k in members:
            iid = item.instrument_id
            exchange = panel.symbols.get(iid, ("", "", ""))[0]
            cell = _cell(out.hits, key, exchange)
            cell["members"] += 1
            judged = judge(ctx, item, k, day, exchange)
            judged_of[iid] = judged
            if judged.on is None:
                continue
            cell["measured"] += 1
            on = judged.on
            ratios["missing"] += on.ratio is None
            for reason in on.merged:
                ratios[f"merged:{reason}"] += 1
            ratios["tpex_overlap"] += exchange == "TPEx" and len(on.rows) > 1
            if on.null_rows:
                ratios["null_used"] += 1
                pair = (iid, judged.peak_day)
                if pair not in out.checked:
                    out.checked[pair] = check_one(ctx, iid, judged.peak_day, on)
            if judged.ok:
                cell["bd1"] += 1
                values[iid] = judged.margin
        ctx.seconds["bd1"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        f3 = [row[0] for row in r10.rank_f3(ctx, f3_spec, day, members).rows]
        ctx.seconds["f3"] += time.perf_counter() - t0
        for iid in f3:
            exchange = panel.symbols.get(iid, ("", "", ""))[0]
            cell = _cell(out.hits, key, exchange)
            cell["f3"] += 1
            if iid in values:
                continue
            for name in classes(judged_of[iid], exchange):
                cell[name] += 1
        order = ranked(day, values)
        chosen = order[:top]
        for iid in order:
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            judged = judged_of[iid]
            index = bisect_left(sessions, judged.peak_day)
            before = sessions[index - 1] if index > 0 else None
            stopped = _cell(out.stopped, key, exchange)
            if before is None or (exchange, before) not in ctx.stops.present:
                stopped["no_list"] += 1
                out.no_list_days.add((exchange, before))
            elif symbol in ctx.stops.marked.get((exchange, before), ()):
                stopped["stopped"] += 1
        out.population[at + 1] = ids
        if not chosen:
            out.apart["no_list"] += 1
            continue
        out.list_days += 1
        out.picks_null += sum(iid is None for iid in chosen)
        filled = _fillable(ctx, chosen, at + 1, last)
        if filled:
            out.filled[at + 1] = len(filled)
        out.fill_days += bool(filled)
        share = overlap_share(chosen, set(f3[: f3_spec["top"]]))
        if share is None:
            out.apart["f3_empty"] += 1
        else:
            out.overlap.setdefault(key, []).append(share)
        if not keep_rows:
            continue
        out.picks[at + 1] = chosen
        for place, iid in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            judged = judged_of[iid]
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "drawdown_60": judged.drawdown,
                    "margin_drop_5": judged.margin,
                    "peak_date": judged.peak_day.isoformat(),
                    "ratio": str(judged.on.ratio),
                    "maintenance": str(judged.m),
                    "line_60": str(judged.line),
                    "eligible": len(order),
                    "tie": pr.tie_break(day, iid)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
    return out


def held_parts(filled: dict[int, int], first: int, last: int, hold: int) -> dict:
    """``LISTED_RULES["held"]``: the names held each session of the window."""

    days = last - first + 1
    if days <= 0:
        return {"days": 0, "mean": None, "max": None, "held_days": 0}
    change = [0] * (days + 1)
    for bought, count in filled.items():
        lo = bought - first
        if 0 <= lo < days:
            change[lo] += count
            change[min(lo + hold, days)] -= count
    held, values = 0, []
    for k in range(days):
        held += change[k]
        values.append(held)
    return {
        "days": days,
        "mean": statistics.fmean(values),
        "max": max(values),
        "held_days": sum(v > 0 for v in values),
    }


def check_summary(ctx: Any, checked: dict[tuple[int, date], dict[str, Any]]) -> dict:
    """第 4 點's check: the counts and every inconsistent and not comparable
    (stock, p) with its rows."""

    counts = Counter(row["result"] for row in checked.values())
    listed: dict[str, list[dict[str, Any]]] = {
        "inconsistent_rows": [],
        "uncomparable_rows": [],
    }
    for (iid, day), row in sorted(checked.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        if row["result"] == "consistent":
            continue
        exchange, symbol, _ = ctx.panel.symbols.get(iid, ("", "", ""))
        item = {
            "symbol": symbol,
            "exchange": exchange,
            "day": day.isoformat(),
            **{k: v for k, v in row.items() if k != "rows"},
            "rows": [ctx.ratios.described.get(r, {"id": r}) for r in row["rows"]],
        }
        group = (
            "inconsistent_rows"
            if row["result"] == "inconsistent"
            else "uncomparable_rows"
        )
        listed[group].append(item)
    return {
        "checked": len(checked),
        "consistent": counts.get("consistent", 0),
        "inconsistent": counts.get("inconsistent", 0),
        "blank": counts.get("blank", 0),
        "no_listing": counts.get("no_listing", 0),
        "stale": counts.get("stale", 0),
        **listed,
    }


def _plain(table: dict[str, dict[str, Counter]]) -> dict[str, dict[str, dict]]:
    return {
        year: {exchange: dict(c) for exchange, c in sorted(row.items())}
        for year, row in sorted(table.items())
    }


def questions(result: dict[str, Any], segment: str) -> dict[str, Any]:
    """範圍第 4 項 (one segment): the cases to ask about before the
    exploration."""

    check = result.get("check") or {}
    held = result.get("held") or {}
    return {
        "inconsistent": check.get("inconsistent", 0),
        "picks_null": result.get("picks_null", 0),
        "short": held.get("held_days", 0) < MIN_SEGMENT_DAYS[segment],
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


def simulate_with_cash(
    picks: dict[int, list[int]],
    quote: Callable[[int, int], pr.Quote | None],
    first: int,
    last: int,
    hold: int,
    top: int | None,
) -> pr.Simulation:
    """``portfolio_research.simulate`` under NO_CASH_RULE (as
    ``round42_research.simulate_with_cash``, with ``top``): a day whose buys
    cost nothing (T's account has no cash) is taken out of the picks and the
    account run again; such a buy has no units, so the cash and the equity
    are the same.  ``counts["no_cash"]`` are those days' names (at most
    ``top``), ``counts["no_cash_days"]`` the days."""

    simulation = pr.simulate(picks, quote, first, last, hold, top)
    empty = {p.bought for p in simulation.positions if p.cost < NO_CASH_COST}
    if not empty:
        return simulation
    kept = {s: names for s, names in picks.items() if s not in empty}
    simulation = pr.simulate(kept, quote, first, last, hold, top)
    simulation.counts["no_cash"] = sum(len(picks[s][:top]) for s in empty)
    simulation.counts["no_cash_days"] = len(empty)
    return simulation


def engines(
    ctx: Any, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population): the first N, 1/N of T's account
    each; the population every signal date, 1/n each; K = hold."""

    spec = HYPOTHESES[name]
    mine = simulate_with_cash(
        planned.picks, ctx.quote, first, last, spec["hold"], spec["top"]
    )
    population = simulate_with_cash(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def _listed(planned: Plan, ctx: Any) -> dict[str, Any]:
    return {
        "hits": _plain(planned.hits),
        "ratios": {
            "by_year": {y: dict(c) for y, c in sorted(planned.ratios.items())},
            "read": dict(ctx.ratios.read),
        },
        "check": check_summary(ctx, planned.checked),
        "stopped": {
            "by_year": _plain(planned.stopped),
            "no_list_days": len(planned.no_list_days),
        },
        "overlap": {
            F3: overlap_summary(planned.overlap),
            "apart": dict(planned.apart),
        },
        "picks_null": planned.picks_null,
    }


def run_portfolio(
    ctx: Any,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BD1 on one segment: its numbers, verdict and private parts."""

    spec = HYPOTHESES[name]
    sessions = ctx.panel.sessions
    result = _result(name, segment)
    window = segment_window(sessions, segment)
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
    planned = plan_bd1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result.update(_listed(planned, ctx))
    result["fill_days"] = planned.fill_days
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["held"] = held_parts(planned.filled, first, last, spec["hold"])
        result["questions"] = questions(result, segment)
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
    ctx: Any, db: Path, name: str, segment: str, min_t: float = MIN_T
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


def _segment_line() -> str:
    first = SEGMENTS[VALIDATION][0]
    return (
        f"- 段落（第 8 點，共同的分段）：探索段 {START}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {first}～{SEGMENTS[VALIDATION][1]}、"
        f"已用段 {SEGMENTS[USED][0]}～{SEGMENTS[USED][1]}（只有驗證段判「通過」才跑，只列出）"
    )


def hits_lines(hits: dict[str, dict[str, dict]]) -> list[str]:
    """第 10 點: the hits and F3's hits that are not BD1's, by year and exchange."""

    keys = ("members", "measured", "f3", "bd1", *CLASSES)
    head = ["年", "交易所", "母體的檔日", "兩個值都有", "F3 符合", "BD1 符合",
            *(f"F3 符合、BD1 不符合：{CLASS_LABELS[k]}" for k in CLASSES)]  # fmt: skip
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | --- | " + " | ".join("---:" for _ in head[2:]) + " |",
    ]
    total: dict[str, Counter] = {}
    for year, row in hits.items():
        for exchange, c in row.items():
            total.setdefault(exchange, Counter()).update(c)
            lines.append(
                f"| {year} | {exchange} | "
                + " | ".join(f"{c.get(k, 0):,}" for k in keys)
                + " |"
            )
    for exchange, c in sorted(total.items()):
        lines.append(
            f"| 全段 | {exchange} | "
            + " | ".join(f"{c.get(k, 0):,}" for k in keys)
            + " |"
        )
    return lines


def stopped_lines(stopped: dict[str, Any]) -> list[str]:
    lines = [
        "| 年 | 交易所 | p 那天停止融資 | 那天沒有名單 |",
        "| --- | --- | ---: | ---: |",
    ]
    for year, row in (stopped.get("by_year") or {}).items():
        for exchange, c in row.items():
            lines.append(
                f"| {year} | {exchange} | {c.get('stopped', 0):,} | {c.get('no_list', 0):,} |"
            )
    lines += ["", f"沒有名單的（交易所, 日）{stopped.get('no_list_days', 0):,} 個。"]
    return lines


def ratio_lines(ratios: dict[str, Any]) -> list[str]:
    read = ratios.get("read") or {}
    lines = [
        "| 年 | r(p) 用到上市成數空白的列 | r(p) 缺值 |",
        "| --- | ---: | ---: |",
    ]
    for year, c in (ratios.get("by_year") or {}).items():
        lines.append(
            f"| {year} | {c.get('null_used', 0):,} | {c.get('missing', 0):,} |"
        )
    lines += [
        "",
        "同一個其他原因同時有效的多列只算一次、和相加不同的檔日（依原因）；上櫃 p 那天有兩段同時有效的檔日：",
        "",
    ]
    lines += ["| 年 | 原因 | 檔日 |", "| --- | --- | ---: |"]
    for year, c in (ratios.get("by_year") or {}).items():
        for key in sorted(k for k in c if k.startswith("merged:")):
            lines.append(f"| {year} | {key.split(':', 1)[1]} | {c[key]:,} |")
        if c.get("tpex_overlap"):
            lines.append(f"| {year} | 上櫃兩段同時有效 | {c['tpex_overlap']:,} |")
    lines += [
        "",
        f"讀到的列 {read.get('rows', 0):,}：`start_date` 空白 {read.get('no_start', 0):,}、"
        f"`instrument_id` 空白 {read.get('no_instrument', 0):,}、交易所不符 {read.get('other_exchange', 0):,}；"
        f"上市 {read.get('twse', 0):,}（成數空白 {read.get('twse_null', 0):,}、沒有恢復日而當成還在 "
        f"{read.get('twse_open', 0):,}、到最後一季季底 {read.get('twse_ended', 0):,}）；"
        f"上櫃 {read.get('tpex', 0):,}（讀不出 {read.get('tpex_unreadable', 0):,}、成數空白 "
        f"{read.get('tpex_null', 0):,}、沒有恢復日而 `ended_list_date` 空白 {read.get('tpex_open', 0):,}、"
        f"有日期 {read.get('tpex_ended', 0):,}）。",
    ]
    return lines


def check_lines(check: dict[str, Any]) -> list[str]:
    lines = [
        f"核對的（檔, p）{check.get('checked', 0):,}："
        + "、".join(f"{label} {check.get(k, 0):,}" for k, label in CHECK_LABELS.items())
        + "。",
    ]
    for group, title in (
        ("inconsistent_rows", "不一致"),
        ("uncomparable_rows", "比不了"),
    ):
        found = check.get(group) or []
        if not found:
            continue
        lines += [
            "",
            f"{title}的（檔, p）與列：",
            "",
            "| 代號 | 交易所 | p | 結果 | 合成的調降 | 清單（季, 編號, 日子） | 累計融資 | 用到的空白列（id, 原因, 起日, 恢復日） |",
            "| --- | --- | --- | --- | ---: | --- | ---: | --- |",
        ]
        for row in found:
            listing = (
                f"{row['quarter']}, {row['number']}, {row['listed']}"
                if row.get("quarter")
                else "—"
            )
            if row.get("used_from"):
                listing += f"（用到的列最晚 {row['used_from']} 起）"
            rows = "；".join(
                f"{r.get('id')}, {r.get('reason', '')}, {r.get('start', '')}, {r.get('resume') or '—'}"
                for r in row["rows"]
            )
            cumulative = row.get("cumulative")
            lines.append(
                f"| {row['symbol']} | {row['exchange']} | {row['day']} | {CHECK_LABELS[row['result']]} "
                f"| {row.get('cut')} | {listing} | {'—' if cumulative is None else cumulative} | {rows} |"
            )
    return lines


def overlap_note_line(apart: dict[str, int]) -> str:
    return (
        f"不計入的日子：BD1 沒有名單 {apart.get('no_list', 0):,} 日、"
        f"F3 名單是空的 {apart.get('f3_empty', 0):,} 日。"
    )


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 4、10 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            f"## 和 F3 的重疊（{name} 第 10 點）",
            OVERLAP_NOTE["BD1_F3"],
            overlap[F3],
            lambda v: _pct(v, 1),
        )
        lines += [overlap_note_line(overlap.get("apart") or {}), ""]
    if result.get("hits") is not None:
        lines += [
            f"## 符合的檔日（{name} 第 10 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["hits"] + "。",
            "",
            OVERLAP_NOTE["classes"] + "。",
            "",
            *hits_lines(result["hits"]),
            "",
            f"## p 那天停止融資（{name} 第 10 點）",
            "",
            OVERLAP_NOTE["stopped"] + "。",
            "",
            *stopped_lines(result.get("stopped") or {}),
            "",
            f"## 第 4 點的資料狀況與核對（{name}）",
            "",
            OVERLAP_NOTE["ratios"] + "。",
            "",
            *ratio_lines(result.get("ratios") or {}),
            "",
            OVERLAP_NOTE["check"] + "。",
            "",
            *check_lines(result.get("check") or {}),
            "",
        ]
    return lines


def no_cash_line(name: str, counts: dict[str, dict[str, int]]) -> str:
    """NO_CASH_RULE's listed counts of the hypothesis and the population."""

    def one(c: dict[str, int]) -> str:
        return f"{c.get('no_cash', 0):,} 檔次（{c.get('no_cash_days', 0):,} 個訊號日）"

    return (
        "子帳戶沒有現金不買（第四十三輪實作釋義，不算進買進、勝率與"
        f"期末未賣）：{name} {one(counts[name])}、母體 {one(counts[POPULATION])}"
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
            f"## 平均投入比例與期末未賣（{name} 第 10 點）",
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
    overlap = result.get("overlap")
    if overlap is not None:
        row["overlap"] = {F3: {k: overlap[F3][k] for k in ("days", "mean")}}
    if result.get("check") is not None:
        row["check"] = {
            k: result["check"].get(k, 0) for k in ("checked", *CHECK_LABELS)
        }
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
        OVERLAP_NOTE["BD1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十三輪：BD1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BD1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝20、K＝20）；"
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
        check = row.get("check")
        if check is not None:
            listed.append(
                f"- {name} 第 4 點的核對：（檔, p）{check['checked']:,}，"
                + "、".join(
                    f"{label} {check.get(k, 0):,}" for k, label in CHECK_LABELS.items()
                )
            )
        if row.get("invested") is not None:
            listed.append(
                f"- {name} 的平均投入比例 {_pct(row['invested'], 1)}、期末未賣的比例 "
                f"{_pct(row.get('unsold_share'), 1)}"
            )
        no_cash = row.get("no_cash")
        if no_cash:
            listed.append("- " + no_cash_line(name, no_cash))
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
    "- 只數檔日、名單、日期、成交與融資成數；不跑模擬、不算報酬",
    f"- BD1：{DEGENERATE['BD1']}",
    "- 符合的檔日（第 10 點）：" + OVERLAP_NOTE["hits"],
    "- F3 符合、BD1 不符合的分類（第 10 點）：" + OVERLAP_NOTE["classes"],
    "- p 那天停止融資（第 10 點）：" + OVERLAP_NOTE["stopped"],
    "- 第 4 點的資料狀況：" + OVERLAP_NOTE["ratios"],
    "- 第 4 點的核對：" + OVERLAP_NOTE["check"],
    "- 每天平均持有檔數：" + OVERLAP_NOTE["held"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬、不看子帳戶的現金",
    "- 重疊比例：" + OVERLAP_NOTE["BD1_F3"],
)


def question_lines(q: dict[str, Any], segment: str) -> list[str]:
    return [
        f"- 第 4 點的核對不一致的（檔, p）：{q.get('inconsistent', 0):,}（不是 0 就不跑探索段）",
        f"- 名單裡 `instrument_id` 是 NULL 的列：{q.get('picks_null', 0):,}（應為 0）",
        f"- 至少持有一檔的交易日（估計）少於段長下限 {MIN_SEGMENT_DAYS.get(segment, '—')} 日："
        + ("是" if q.get("short") else "否"),
    ]


def coverage_markdown(body: dict[str, Any]) -> str:
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BD1 資料覆蓋（探索段與驗證段，不含報酬）",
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
    ]
    for segment, part in body["segments"].items():
        load_seconds = part.get("load_seconds_parts", {})
        lines += [
            f"## {SEGMENT_NAMES[segment]}（讀取的資料到 {part['read_until']}）",
            "",
            f"耗時：載入 {part.get('load_seconds', 0):.0f} 秒（panel "
            f"{load_seconds.get('panel', 0):.0f} 秒、融資成數 {load_seconds.get('ratios', 0):.1f} 秒、"
            f"融資融券名單 {load_seconds.get('margin_lists', 0):.1f} 秒），日線 {part.get('bars', 0):,} 根。",
            "",
            "### 還原的減資停止買賣",
            "",
            "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
            "同 `round41_research`、`round42_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
            "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
            "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
            "",
            *r37.reduction_lines(part.get("reductions") or {}),
            "",
            "### 耗時",
            "",
            *seconds_lines(part),
            "",
            "`bd1` 是母體、`drawdown_60`、`margin_drop_5`、p、r(p) 與條件，`f3` 是 F3 的名單（`round10_research.rank_f3`）。",
            "",
        ]
        for name, row in part["hypotheses"].items():
            window = row["window"] or {}
            held = row.get("held") or {}
            lines += [
                f"### {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
                "",
                "探索段前先提問的情況（#1413 範圍第 4 項）：",
                "",
                *question_lines(row.get("questions") or {}, segment),
                "",
                f"有符合的訊號日（有名單）{window.get('list_days', 0):,}、有成交的訊號日 "
                f"{row.get('fill_days', 0):,}；每天平均持有檔數（估計）{lib.num(held.get('mean'), 1)}"
                f"（最多 {held.get('max', '—')}），至少持有一檔的交易日 {held.get('held_days', 0):,}"
                f"／{held.get('days', 0):,}。",
                "",
                *(line.replace("## ", "#### ", 1) if line.startswith("## ") else line
                  for line in listed_lines(name, row)),
            ]  # fmt: skip
    lines += [
        "第 4 點的核對有任何一個（檔, p）不一致、名單裡有 `instrument_id` 是 NULL 的列，"
        "或某一段至少持有一檔的交易日（估計）少於段長下限時，先在工具單提問、不跑探索段。",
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
    """The exploration and the validation need ``margin_ratio_adjustments``
    (without it there is no r(p))."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十三輪「需要的資料」)"
        for name in (RATIO_TABLE,)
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
        help="exploration only: counts of names, dates, fills and the ratio "
        "check of the exploration and the validation, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BD1; each runs "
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
