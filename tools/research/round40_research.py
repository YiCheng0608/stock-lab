"""Round 40 of the new-strategy exploration: BA1 (#1386).

docs/spec/evidence.md 第四十輪：BA1 and 第四十輪實作釋義: the hypothesis was
registered (commit ``ceaf9e99``, #1380, decision 7509777953) before anyone ran
a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round39_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  BA1 is a daily list on
K accounts (``portfolio_research.simulate``, N = 20, K = 20); the population
(``evidence_lib.universe``), the loading (``explore_research.load_context``,
read by ``portfolio_research.load_market(capital_reduction=True)`` as
evidence.md 開頭「還原」), the shares (``model_features.load_shares``),
``explore_judge``, the gate, the ledgers and the ledger's write check are
imported.  J2's list (第 7 點) is ``round12_research.rank_j2`` (第 1 版的
``HYPOTHESES["J2"]``) on the same T, ``trust_flow_20`` J2's own.  New here are
only the reading of ``fund_holdings``, the market weights, the best ideas and
their order (第 3、4 點), the listed parts (第 7 點) and the segments of this
round (第 10 點, not the common ones).

Each signal date T (after its close, only T's data and before):

- BA1: the latest AA1 top-ten month M with ``available_date`` < T; each AA1
  fund's best idea is its holding with the largest tilt = ``nav_pct`` ÷ 100 −
  the market weight (the stock's market value ÷ every stock's on M's last
  session); the best ideas in T's population ranked by the funds choosing it
  high first, then the largest tilt, then sha256(<T>:<instrument_id>); the
  first 20, 1/20 of T's account each, held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.449 (89 hypotheses) on the validation.  The
validation is the old used segment (限制 ⑤): there is no used segment to run.
``--coverage-only`` writes counts of rows, funds, names, dates and fills and
the time of the parts, no return at all.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import exit_research as er  # noqa: E402
import explore_research as ex  # noqa: E402
import model_features as mf  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round12_research as r12  # noqa: E402
import round15_research as r15  # noqa: E402
import round33_research as r33  # noqa: E402
import round37_research as r37  # noqa: E402

VERSION = 1
DESIGN = "1386"
TOOL = "round40_research"
REGISTRATION_COMMIT = "ceaf9e99"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1380#issuecomment-7509777953"
)
EXPLORATION, VALIDATION = ex.EXPLORATION, ex.VALIDATION
STAGES = ex.STAGES
# 第 10 點 (本輪另訂, not explore_research.SEGMENTS): the exploration's
# signal dates from START, its last equity session 2024-09-27; the
# validation's equity from 2024-09-30 (its first signal date the session
# before) to 2026-11-13.
SEGMENTS: dict[str, tuple[date, date]] = {
    EXPLORATION: (date(2021, 12, 1), date(2024, 9, 27)),
    VALIDATION: (date(2024, 9, 30), date(2026, 11, 13)),
}
SEGMENT_RULE = (
    "the exploration's signal dates from the start (its first signal date T, "
    "T+1 the first equity session) to the session before its last day; the "
    "validation's from the session before its first day (bought on that day) "
    "to the session before its last; each segment read to its last day "
    "(included) only, the market weights' month ends may be before it"
)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第四十輪 門檻: 1 − Φ(z) = 0.025 ÷ 89, z = 3.4494, 3.449 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.449
ROUND = 40
ROUND_SIZE = 1
# the 88 of round 39's paragraph and BA1
CUMULATIVE = 89
# Both segments read the copy from LOAD_FROM: the population's 20-session
# volume and J2's turnover_60 need LOOKBACK_SESSIONS (60) sessions before
# the first signal date 2021-12-01 (LOAD_FROM gives about 220), nothing
# needs an earlier bar; the adjusted prices are on the last session's basis
# whatever the start.
LOAD_FROM = date(2021, 1, 1)
LOAD_RULE = (
    "every segment from LOAD_FROM to its last day: the bars, the turnovers, "
    "the chips and the shares; fund_holdings rows with available_date to the "
    "last day"
)
# #1386 決定 7511317175 第 2 點: the look-back windows (the population's
# 20-session volume, J2's turnover_60 and trust_flow_20) need this many market
# sessions from LOAD_FROM before START; fewer refuse the run, no value is
# left missing silently.
LOOKBACK_SESSIONS = 60
LOOKBACK_RULE = (
    "the copy's market sessions in [LOAD_FROM, START) are at least "
    "LOOKBACK_SESSIONS, else every segment and --coverage-only refuse before "
    "anything else is read"
)
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# evidence.md 開頭「還原」 (#1343, #1349): portfolio_research.load_market with
# capital_reduction=True, as round37_research 第 3 版 and round39_research
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of explore_research.load_context, read by "
    "portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION; "
    "nothing else of the loading changes"
)

# 第 2 點: the table and its fields
HOLDINGS_TABLE = "fund_holdings"
DISCLOSURE = "top10_monthly"
FUND_TYPE = "AA1"
HOLDING_FIELDS = ("period", "fund_name", "rank", "asset_kind", "instrument_id",
                  "nav_pct", "available_date")  # fmt: skip
TW_KINDS = ("國內上市", "國內上櫃", "國內興櫃")
MEMBER_TYPES = ("stock", "ipo")  # instruments.instrument_type of the holdings
ROW_RULE = (
    "a row counts when asset_kind is in TW_KINDS, instrument_id is set, its "
    "instrument_type is in MEMBER_TYPES and nav_pct is not NULL; asset_kind in "
    "TW_KINDS with instrument_id NULL is a preferred share (not counted, "
    "listed); another instrument_type not counted (listed); other asset_kind "
    "not read into a best idea"
)
# 第 3 點 and 實作釋義: the period of T
PERIOD_RULE = (
    "T uses the largest period whose available_date < T (a period's "
    "available_date the latest of its rows'; rows with NULL are not used, "
    "listed); none: no best idea on T"
)
# 第 3 點 and 實作釋義: the market weights
SHARES_TABLE = mf.SHARES_TABLE
SHARES_SOURCES = mf.SHARES_SOURCES
SHARES_RULE = mf.SHARES_RULE
MARKET_VALUE = mf.MARKET_VALUE
WEIGHT_RULE = (
    "on the period's last market session (Panel.sessions; none in the month: "
    "no weight), the instrument's market value (its raw close × its "
    "exchange's shares_issued of that session) ÷ the sum over every "
    "stock／ipo of the panel whose bars span the session and has a raw close "
    "> 0 (a bar, not suspended) and shares > 0; both exchanges in one sum; "
    "the others are missing (counted apart, not filled) and have no weight"
)
# 第 3 點: the best idea of a fund
NAV_SCALE = 100  # nav_pct is in percent
SUM_RULE = "one fund's rows of one instrument: nav_pct added, then the tilt"
TILT = "sum(nav_pct) / NAV_SCALE - the market weight"
BEST_RULE = (
    "each fund (fund_name of the period): the instrument with the largest "
    "TILT among its counted rows with a weight; a row without a weight has "
    "no tilt (listed); equal tilts: the smaller instrument_id; no such row: "
    "no best idea (listed)"
)
# 第 3 點: the order
ORDER_KEYS = ("consensus", "tilt")
ORDER = (
    "consensus (the funds whose best idea it is) high first, then the "
    "largest of their tilts high first, ties by sha256(<T>:<instrument_id>) "
    "(portfolio_research.ranking_key, tie_break); both exchanges in one list"
)
MEMBER_RULE = (
    "eligible only when the instrument_id is in T's population "
    "(evidence_lib.universe(panel, T, MIN_LOTS)); a moved board's old id has "
    "no bar on T and is out (listed), not followed by its symbol"
)
# 第 5 點
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 20 is 1/20 of T's account's cash; fewer than 20 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20)"
)
# 第 9 點
START = date(2021, 12, 1)
# 第 7 點: the listed parts
TRANSFERRED_STATUS = "transferred"
RANK_LAST = 10  # 名次 10
EXCHANGES = ("TWSE", "TPEx")
PERCENTILES = (0.1, 0.5, 0.9)
J2 = "J2"
# 範圍第 4 項: the questions before the exploration
FUNDS_REPORTED = 134  # #1312's least AA1 funds a period
FUNDS_SHORT = 0.10  # a period with 10 % fewer funds (or best ideas) asks
LISTED_RULES = {
    "periods": (
        "each period a signal date of the segment uses: AA1 funds, those with "
        "a best idea, the distinct best ideas, the consensus counts, the rows "
        "without a weight, the preferred rows, the rows of another "
        "instrument_type, the rows with nav_pct NULL, the market weight's "
        "missing instruments"
    ),
    "below_rank10": (
        "the funds with a best idea and a rank-10 row with nav_pct (any "
        "asset_kind): the share whose best idea's tilt < that nav_pct / "
        "NAV_SCALE; those without such a row apart"
    ),
    "j2": (
        "|BA1's list ∩ J2's first 20| / BA1's names, J2's list being "
        "round12_research.rank_j2 (HYPOTHESES['J2'] 第 1 版) on the same T "
        "and population; a T with no BA1 list or whose J2 list is empty not "
        "in the share (days apart)"
    ),
    "trust": (
        "the mean of round12_research.trust_flow_20 over BA1's names with a "
        "value on T, then over the days; a day with none valued apart"
    ),
    "exchanges": "BA1's names by panel.symbols exchange (TWSE, TPEx), summed by T's year",
    "outside": (
        "the best ideas of T's period not in T's population, and those of them "
        "whose instruments.status is transferred"
    ),
    "invested": "the mean invested share and the unsold positions / the bought ones",
    "counts": (
        "by T's year: each signal date's best ideas in T's population, the "
        "10th／50th／90th percentiles (the smallest count whose share of the "
        "days at or below it is at least 10／50／90 %) and the share of the "
        "days with 20 or fewer"
    ),
    "questions": (
        "--coverage-only: a year of the exploration whose p50 is 0; a T with "
        "no period or whose period is a month or more older than T's month "
        "− 2; a period with fewer than FUNDS_REPORTED × (1 − FUNDS_SHORT) "
        "funds or funds with a best idea"
    ),
}

# The registration (docs 第四十輪：BA1), word for word.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "BA1": {
        "engine": PORTFOLIO,
        "direction": "籌碼：投信基金持股",
        "label": "T 日看得到的最新一期月表裡，每檔 AA1 基金前十大中 tilt"
        "（`nav_pct` ÷ 100 − 市場權重）最大的那一檔是它的最佳點子；"
        "T 日在母體內的最佳點子依「把它當最佳點子的基金數」大者先",
        "rule": "daily",
        "order": "consensus high first, then the largest tilt, then the hash",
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
    "BA1": "① 只有 AA1；只有月前十大，見第 4 點（前十大的最大 tilt 小於名次 10 的 `nav_pct` 的基金比例看第 7 點）；"
    "② 文獻的最佳點子以「基金權重相對市場權重」為核心，另有調整（未讀全文，細節沒核對）；"
    "本假設只用「權重 − 市場權重」最簡單的一版，市場權重用兩市全部普通股；"
    "③ 段短（第 10 點），檢定力低；"
    "④ 定義照摘要與索引頁，未讀全文；沒有找到台股的 Best Ideas 研究；"
    "⑤ 驗證段就是原本的已用段（第 10 點）：它被 #619～#689 用來比較特徵（含 `trust_flow_5`），"
    "第一批的籌碼方向也和它有關；那時 `fund_holdings` 不在研究 DB，那批比較沒有用過基金持股。"
    "2024-09 以後權值股與 AI 題材領漲的公開認知無法排除對候選偏好的影響（決定 7509777953 第 3 點）；"
    "和前 88 個假設的關係：BA1 量的是單一基金持股權重相對市場的高低（存量、截面），"
    "不是 J2、N3 的投信買賣超（流量），機制是經理人的信心，不是群聚、資訊交易或作帳；"
    "和 J2 的重疊與平均 `trust_flow_20` 只列出、不判定",
}
# The degenerate cases as the code judges them (第四十輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "BA1": "`fund_holdings` 只讀 `disclosure` 是 `top10_monthly`、`fund_type` 是 `AA1` 的列；"
    "T 日用 `available_date` < T 的最大 `period`（一期的 `available_date` 取該期各列最晚的一天，"
    "`available_date` 是 NULL 的列不用、另列），沒有這樣的期別時 T 日沒有最佳點子；"
    "一列要 `asset_kind` 是國內上市、國內上櫃、國內興櫃，`instrument_id` 不是空、對到的 `instrument_type` 是 `stock`／`ipo`、"
    "`nav_pct` 不是 NULL 才算；`instrument_id` 是空的國內列是特別股，不算、列數另列；對到其他類型的列不算、另列；"
    "市場權重在期別 M 最後一個全市場交易日（數 `Panel.sessions`），那一檔的市值（未還原收盤 × 該交易所自己來源的 `shares_issued`）"
    "÷ 當天日線涵蓋的全部 `stock`／`ipo` 裡有收盤（有日線、沒停牌、> 0）也有股數（> 0）的市值合計，上市、上櫃一起算；"
    "缺收盤或股數的檔不進分母、檔數另列，它自己沒有市場權重、tilt 缺值、不能當最佳點子（列數另列）；"
    "同一檔基金同一檔股票兩列 `nav_pct` 相加後算 tilt；每檔基金取 tilt 最大的一檔，tilt 相同時取 `instrument_id` 小的；"
    "前十大都不能算的基金沒有最佳點子（另列）；"
    '最佳點子依共識數大者先、同數以最大 tilt 大者先、再同以 `sha256("<T>:<instrument_id>")`；'
    "名單以 `instrument_id` 比，T 日不在母體內的不入選（轉板前的舊 `instrument_id` 在 T 日沒有日線、不在母體，件數另列，不改用代號接）；"
    "在母體內的超過 20 檔取前 20 名，不足 20 檔的部分留現金，沒有最佳點子在母體內的日子那份子帳戶留現金；"
    "名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "BA1_survivor": "- 存活者偏差（BA1）：小。名單依當期寫，含之後下市、轉板的標的；"
    "窗口內舊期也保留當時的基金名單；對不到標的的國內列（特別股）不用、列數另列",
    "periods": "每個訊號日用到的期別各列：AA1 基金數、有最佳點子的基金數、最佳點子的不同檔數、共識數的分布"
    "（共識數：檔數）、沒有市場權重（tilt 缺值）的列數、特別股（國內列對不到標的）列數、對到其他類型的列數、"
    "`nav_pct` 是 NULL 的列數、市場權重分母缺的檔數。只列出、不判定",
    "below_rank10": "有最佳點子、而且有名次 10 的列（不分資產類型、`nav_pct` 不是 NULL）的基金裡，"
    "最佳點子的 tilt 小於名次 10 的 `nav_pct` ÷ 100 的比例（真正的最佳點子可能在前十大以外）；"
    "沒有名次 10 的列的基金另列。只列出、不判定",
    "counts": "每天最佳點子在母體內的檔數，依 T 的年列 p10／p50／p90（最小的檔數 x，使檔數 ≤ x 的天數至少占 10％／50％／90％）"
    "與只有 20 檔以下（N＝20，排序不起作用）的天數比例；另列最佳點子在 T 日不在母體內的件數，"
    "其中 `instruments.status` 是 `transferred` 的（轉板的舊標的）另列。只列出、不判定",
    "BA1_J2": 'BA1 與 J2（`round12_research` 第 1 版的 `HYPOTHESES["J2"]`，同一個 T 算，`round12_research.rank_j2` 的前 20 名）的重疊比例：'
    "|BA1 的名單 ∩ J2 的名單| ÷ BA1 當天的名單檔數；BA1 當天沒有名單、J2 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "trust": "名單的平均 `trust_flow_20`（`round12_research.trust_flow_20`）：每天名單裡有值的檔平均，再依 T 的年平均；"
    "名單裡都沒有值的日子另列。只列出、不判定",
    "exchanges": "名單裡的上市（`TWSE`）、上櫃（`TPEx`）檔數，依 T 的年加總。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
}
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "period", "consensus",
               "tilt", "eligible", "tie")  # fmt: skip
PERIOD_KEYS = ("funds", "with_best", "distinct", "tilt_missing", "preferred",
               "other_type", "nav_null", "no_best", "rank10_funds", "below_rank10",
               "no_rank10", "weight_missing", "weight_members")  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "best_idea": {
                "table": [HOLDINGS_TABLE, DISCLOSURE, FUND_TYPE],
                "fields": list(HOLDING_FIELDS),
                "kinds": list(TW_KINDS),
                "types": list(MEMBER_TYPES),
                "rows": ROW_RULE,
                "period": PERIOD_RULE,
                "shares": [
                    SHARES_TABLE,
                    SHARES_SOURCES,
                    SHARES_RULE,
                    MARKET_VALUE,
                    mf.VERSION,
                ],  # fmt: skip
                "weight": WEIGHT_RULE,
                "tilt": [NAV_SCALE, SUM_RULE, TILT, BEST_RULE],
                "order": [list(ORDER_KEYS), ORDER],
                "members": MEMBER_RULE,
            },
            "account": {
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                # the population, the loading and explore_judge
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [START, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "transferred": TRANSFERRED_STATUS,
                "rank_last": RANK_LAST,
                "exchanges": list(EXCHANGES),
                "percentiles": list(PERCENTILES),
                "questions": [FUNDS_REPORTED, FUNDS_SHORT],
                "period_keys": list(PERIOD_KEYS),
                # J2's list and trust_flow_20 with their tool:
                # round12_research 第 1 版 (rank_j2, trust_flow_20)
                J2: [r12.HYPOTHESES[J2], r12.VERSION, r12.definitions_sha256()],
                "share": [r10.VERSION, r10.definitions_sha256()],
                "percentile": [r37.VERSION, r37.definitions_sha256()],
                "fillable": [r33.VERSION, r33.definitions_sha256()],
                "statuses": [r15.VERSION, r15.definitions_sha256()],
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
        "lookback": [LOOKBACK_SESSIONS, LOOKBACK_RULE],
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
    disclosure, fund type, fields and kinds, the period of T, the shares and
    the market weights, the tilt, the best idea, the order, the population,
    N, K, the weights, the benchmark, the start and the bar exclusions, the
    segments of this round, the listed parts with J2's list and its tool's
    hash, the costs, the adjustment).  A changed tool needs a new exploration
    report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Holding:
    """One AA1 top-ten row of ``fund_holdings`` (None when NULL);
    ``kind_type`` is its instrument's ``instrument_type``."""

    period: date  # the month's first day
    fund: str
    rank: int | None
    kind: str
    instrument_id: int | None
    kind_type: str | None
    nav_pct: float | None
    available: date | None


has_table = r33.has_table


def _period(text: str) -> date:
    return date.fromisoformat(text[:7] + "-01")


def _add_months(month: date, n: int) -> date:
    k = month.year * 12 + month.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def load_holdings(db: Path, end: date) -> list[Holding]:
    """第 2 點: the AA1 top-ten rows made available by ``end``
    (``available_date`` ≤ ``end``) and those with NULL (counted, not used);
    no table, none."""

    if not has_table(db, HOLDINGS_TABLE):
        return []
    con = lib.connect_read_only(db)
    try:
        rows = con.execute(
            "select f.period, f.fund_name, f.rank, f.asset_kind, f.instrument_id, "
            "i.instrument_type, f.nav_pct, f.available_date "
            f"from {HOLDINGS_TABLE} f left join instruments i on i.id = f.instrument_id "
            "where f.disclosure = ? and f.fund_type = ? "
            "and (f.available_date is null or f.available_date <= ?)",
            (DISCLOSURE, FUND_TYPE, end.isoformat()),
        )
        return [
            Holding(_period(period), fund, rank, kind, iid, kind_type,
                    None if nav is None else float(nav),
                    None if available is None else date.fromisoformat(available[:10]))
            for period, fund, rank, kind, iid, kind_type, nav, available in rows
        ]  # fmt: skip
    finally:
        con.close()


@dataclass
class Context(r12.Context):
    """``round12_research``'s context on ``explore_research.load_context``
    (the market, the turnovers, the quotes; J2's ranker reads it), the AA1
    top-ten rows, the shares by bar and the statuses.  One panel."""

    holdings: list[Holding] = field(default_factory=list)
    shares: dict[int, Any] = field(default_factory=dict)
    statuses: dict[int, str] = field(default_factory=dict)
    tables: dict[str, bool] = field(default_factory=dict)
    _periods: dict[date, Period] = field(default_factory=dict)

    def period_of(self, month: date) -> Period:
        found = self._periods.get(month)
        if found is None:
            found = self._periods[month] = best_ideas(self, month)
        return found


@contextmanager
def reduction_adjusted() -> Iterator[None]:
    """evidence.md 開頭「還原」 (``ADJUST_RULE``): while
    ``explore_research.load_context`` runs, its
    ``portfolio_research.load_market`` is called with
    ``capital_reduction=CAPITAL_REDUCTION``; put back after, so the tools
    round 40 imports keep their own panel (as ``round39_research``)."""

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
    stops, ``reduction_adjusted``), the turnovers, the shares
    (``model_features.load_shares``), the AA1 top-ten rows and the statuses
    to ``end``; nothing after ``end`` is read."""

    started = time.monotonic()
    with reduction_adjusted():
        base = ex.load_context(db, start, end, raw_dir)
    panel_seconds = time.monotonic() - started
    t0 = time.monotonic()
    shares = mf.load_shares(db, base.market.panel, end)
    shares_seconds = time.monotonic() - t0
    t0 = time.monotonic()
    holdings = load_holdings(db, end)
    statuses = r15.load_statuses(db)
    ctx = Context(
        base,
        holdings=holdings,
        shares=shares,
        statuses=statuses,
        load_seconds={
            "panel": panel_seconds,
            "shares": shares_seconds,
            "holdings": time.monotonic() - t0,
        },
    )
    ctx.tables = {
        HOLDINGS_TABLE: has_table(db, HOLDINGS_TABLE),
        SHARES_TABLE: has_table(db, SHARES_TABLE),
    }
    return ctx


# --- BA1: the market weights, the best ideas and the order ------------------------


def month_end(sessions: list[date], month: date) -> int | None:
    """實作釋義: the index of month ``month``'s last market session."""

    at = bisect_left(sessions, _add_months(month, 1)) - 1
    if at < 0 or (sessions[at].year, sessions[at].month) != (month.year, month.month):
        return None
    return at


@dataclass
class Weights:
    """第 3 點: the market weights of one session and the missing ones."""

    weights: dict[int, float] = field(default_factory=dict)
    members: int = 0  # stock／ipo in the sum
    missing: int = 0  # stock／ipo spanning the session without a close or shares


def market_weights(ctx: Any, at: int) -> Weights:
    """第 3 點, 實作釋義: every stock／ipo of the panel whose bars span
    session ``at``; a raw close > 0 on a bar not suspended and shares > 0
    give a market value, else it is missing (not in the sum, no weight)."""

    panel = ctx.panel
    day = panel.sessions[at]
    raw = ctx.market.raw
    values: dict[int, float] = {}
    out = Weights()
    for instrument_id, item in panel.series.items():
        if not item.dates or not item.dates[0] <= day <= item.dates[-1]:
            continue
        k = item.position.get(day)
        value = None
        if k is not None and not item.is_suspended(k):
            close = raw[instrument_id][2][k]
            shares = ctx.shares.get(instrument_id)
            count = None if shares is None else shares[k]
            if close and close > 0 and count is not None and count > 0:
                value = close * count
        if value is None:
            out.missing += 1
        else:
            values[instrument_id] = value
    total = sum(values.values())
    out.members = len(values)
    if total > 0:
        out.weights = {iid: value / total for iid, value in values.items()}
    return out


@dataclass
class Period:
    """One period's best ideas: instrument -> [consensus, the largest tilt],
    the fund counts and the listed rows (第 7 點)."""

    month: date
    available: date | None = None
    session: int | None = None  # the index of M's last session
    ideas: dict[int, list] = field(default_factory=dict)
    stats: Counter = field(default_factory=Counter)
    consensus: Counter = field(default_factory=Counter)


def fund_best(rows: list[Holding], weights: dict[int, float], out: Period) -> None:
    """第 3 點, 實作釋義: each fund's best idea of ``rows`` (one period)."""

    by_fund: dict[str, list[Holding]] = defaultdict(list)
    for row in rows:
        by_fund[row.fund].append(row)
    stats = out.stats
    for fund in sorted(by_fund):
        stats["funds"] += 1
        navs: dict[int, float] = defaultdict(float)
        last = None
        for row in by_fund[fund]:
            if row.rank == RANK_LAST and row.nav_pct is not None:
                last = row.nav_pct
            if row.kind not in TW_KINDS:
                continue
            if row.instrument_id is None:
                stats["preferred"] += 1
                continue
            if row.kind_type not in MEMBER_TYPES:
                stats["other_type"] += 1
                continue
            if row.nav_pct is None:
                stats["nav_null"] += 1
                continue
            if row.instrument_id not in weights:
                stats["tilt_missing"] += 1
                continue
            navs[row.instrument_id] += row.nav_pct
        if not navs:
            stats["no_best"] += 1
            continue
        tilts = {iid: nav / NAV_SCALE - weights[iid] for iid, nav in navs.items()}
        best = max(tilts, key=lambda iid: (tilts[iid], -iid))
        tilt = tilts[best]
        stats["with_best"] += 1
        idea = out.ideas.setdefault(best, [0, tilt])
        idea[0] += 1
        idea[1] = max(idea[1], tilt)
        if last is None:
            stats["no_rank10"] += 1
        else:
            stats["rank10_funds"] += 1
            stats["below_rank10"] += tilt < last / NAV_SCALE
    stats["distinct"] = len(out.ideas)
    out.consensus = Counter(count for count, _tilt in out.ideas.values())


def best_ideas(ctx: Context, month: date) -> Period:
    """第 3 點: the best ideas of period ``month`` on its last session's
    market weights."""

    # PERIOD_RULE: a row with a NULL available_date is never seen by T, so
    # not used (load_holdings counts it)
    rows = [
        row for row in ctx.holdings if row.period == month and row.available is not None
    ]
    out = Period(month)
    out.available = max((row.available for row in rows), default=None)
    out.session = month_end(ctx.panel.sessions, month)
    weights = Weights()
    if out.session is not None:
        weights = market_weights(ctx, out.session)
    out.stats["weight_members"] = weights.members
    out.stats["weight_missing"] = weights.missing
    fund_best(rows, weights.weights, out)
    return out


def periods_seen(holdings: list[Holding]) -> list[tuple[date, date]]:
    """(available date, period) of each period, its available date the
    latest of its rows' (NULL rows not used), sorted."""

    latest: dict[date, date] = {}
    for row in holdings:
        if row.available is None:
            continue
        held = latest.get(row.period)
        if held is None or row.available > held:
            latest[row.period] = row.available
    return sorted((available, month) for month, available in latest.items())


def period_on(seen: list[tuple[date, date]], day: date) -> date | None:
    """實作釋義: the largest period with available date < ``day``."""

    found = [month for available, month in seen if available < day]
    return max(found) if found else None


def ranked(day: date, ideas: dict[int, list], eligible: list[int]) -> list[int]:
    """第 3 點: consensus high first, the largest tilt, then the hash."""

    return sorted(
        eligible,
        key=lambda iid: pr.ranking_key(
            {"consensus": ideas[iid][0], "tilt": ideas[iid][1]},
            ORDER_KEYS,
            pr.tie_break(day, iid),
        ),
    )


percentile = r37.percentile
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
rank_j2 = r12.rank_j2
trust_flow_20 = r12.trust_flow_20
_fillable = r33._fillable
_window_facts = r5._window_facts


def segment_window(sessions: list[date], segment: str) -> tuple[int, int] | None:
    """第 10 點 (``SEGMENT_RULE``): (first, last) index of the sessions with
    an equity value, or None; the first signal date is ``first − 1``."""

    first_day, last_day = SEGMENTS[segment]
    last = bisect_right(sessions, last_day) - 1
    if segment == EXPLORATION:
        base = bisect_left(sessions, START)
    else:
        base = max(bisect_left(sessions, first_day), 1) - 1
    first = base + 1
    return (first, last) if first <= last else None


def count_summary(by_year: dict[str, list[int]]) -> dict[str, Any]:
    """第 7 點: each year's p10／p50／p90 of the best ideas in the population
    and the share of days with ≤ N."""

    top = HYPOTHESES["BA1"]["top"]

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


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    days: dict[str, Any] = field(default_factory=dict)  # by T's year
    counts: dict[str, list[int]] = field(default_factory=dict)  # by T's year
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    overlap: dict[str, list[float]] = field(default_factory=dict)
    trust: dict[str, list[float]] = field(default_factory=dict)
    apart: dict[str, int] = field(
        default_factory=lambda: {"no_list": 0, "j2_empty": 0, "trust_missing": 0}
    )
    periods: dict[date, Period] = field(default_factory=dict)
    used: list[dict[str, Any]] = field(default_factory=list)  # each T's period


def _year(table: dict[str, Any], key: str) -> Counter:
    return table.setdefault(key, Counter())


def _lag(day: date, month: date | None) -> int | None:
    """How many months ``month`` is older than T's month − 2 (None: none)."""

    if month is None:
        return None
    expected = _add_months(date(day.year, day.month, 1), -2)
    return (expected.year - month.year) * 12 + expected.month - month.month


def _use(used: list[dict[str, Any]], day: date, month: date | None) -> None:
    lag = _lag(day, month)
    if used and used[-1]["period"] == month and used[-1]["lag"] == lag:
        used[-1]["last"] = day
        used[-1]["days"] += 1
        return
    used.append({"period": month, "first": day, "last": day, "days": 1, "lag": lag})


def plan_ba1(
    ctx: Context, spec: dict[str, Any], first: int, last: int, keep_rows: bool = True
) -> Plan:
    """BA1 第 3～5 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    best ideas of T's period in T's population, the first 20 by consensus;
    the population every signal date; the listed parts (第 7 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top = spec["top"]
    j2_spec = r12.HYPOTHESES[J2]
    seen = periods_seen(ctx.holdings)
    out.signal_days = last - first + 1
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = _year(out.days, key)
        t0 = time.perf_counter()
        month = period_on(seen, day)
        _use(out.used, day, month)
        if month is None:
            year["no_period"] += 1
            ideas: dict[int, list] = {}
        else:
            period = ctx.period_of(month)
            out.periods[month] = period
            ideas = period.ideas
        ctx.seconds["periods"] += time.perf_counter() - t0
        t0 = time.perf_counter()
        members = lib.universe(panel, day, MIN_LOTS)
        ids = [item.instrument_id for item, _k in members]
        inside = set(ids)
        eligible = [iid for iid in ideas if iid in inside]
        outside = [iid for iid in ideas if iid not in inside]
        year["ideas"] += len(ideas)
        year["outside"] += len(outside)
        year["outside_transferred"] += sum(
            ctx.statuses.get(iid) == TRANSFERRED_STATUS for iid in outside
        )
        year["eligible"] += len(eligible)
        out.counts.setdefault(key, []).append(len(eligible))
        chosen = ranked(day, ideas, eligible)[:top]
        year["listed"] += len(chosen)
        ctx.seconds["names"] += time.perf_counter() - t0
        out.population[at + 1] = ids
        if not chosen:
            out.apart["no_list"] += 1
            continue
        out.list_days += 1
        year["list_days"] += 1
        for iid in chosen:
            exchange = panel.symbols.get(iid, ("",))[0]
            if exchange in EXCHANGES:
                year[exchange] += 1
        filled = _fillable(ctx, chosen, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        t0 = time.perf_counter()
        j2 = [row[0] for row in rank_j2(ctx, j2_spec, day, members).rows]
        ctx.seconds["j2"] += time.perf_counter() - t0
        share = overlap_share(chosen, set(j2[: j2_spec["top"]]))
        if share is None:
            out.apart["j2_empty"] += 1
        else:
            out.overlap.setdefault(key, []).append(share)
        t0 = time.perf_counter()
        flows = []
        for iid in chosen:
            item = panel.series[iid]
            value = trust_flow_20(item, item.position[day])
            if value is not None:
                flows.append(value)
        ctx.seconds["ba1_trust"] += time.perf_counter() - t0
        if flows:
            out.trust.setdefault(key, []).append(statistics.fmean(flows))
        else:
            out.apart["trust_missing"] += 1
        if not keep_rows:
            continue
        out.picks[at + 1] = chosen
        for place, iid in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "period": month.isoformat()[:7] if month else "",
                    "consensus": ideas[iid][0],
                    "tilt": ideas[iid][1],
                    "eligible": len(eligible),
                    "tie": pr.tie_break(day, iid)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
    out.days = {year: dict(row) for year, row in sorted(out.days.items())}
    return out


def period_rows(periods: dict[date, Period]) -> list[dict[str, Any]]:
    """第 7 點: each period's counts (no fund name, no code)."""

    out = []
    for month in sorted(periods):
        period = periods[month]
        out.append(
            {
                "period": month.isoformat()[:7],
                "available": period.available.isoformat() if period.available else None,
                **{key: period.stats.get(key, 0) for key in PERIOD_KEYS},
                "consensus": {str(k): v for k, v in sorted(period.consensus.items())},
            }
        )
    return out


def _used_rows(used: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "period": row["period"].isoformat()[:7] if row["period"] else None,
            "first": row["first"].isoformat(),
            "last": row["last"].isoformat(),
            "days": row["days"],
            "lag": row["lag"],
        }
        for row in used
    ]


def below_share(periods: list[dict[str, Any]]) -> dict[str, Any]:
    funds = sum(row["rank10_funds"] for row in periods)
    below = sum(row["below_rank10"] for row in periods)
    return {
        "funds": funds,
        "below": below,
        "share": below / funds if funds else None,
        "no_rank10": sum(row["no_rank10"] for row in periods),
    }


def questions(result: dict[str, Any]) -> dict[str, Any]:
    """範圍第 4 項: the cases to ask about before the exploration."""

    counts = result.get("counts") or {}
    floor = FUNDS_REPORTED * (1 - FUNDS_SHORT)
    return {
        "zero_years": [
            year
            for year, values in sorted(counts.items())
            if year != "all" and values.get("p50") == 0
        ],
        "no_period": sum(
            row["days"] for row in result.get("used") or [] if row["period"] is None
        ),
        "lagged": [row for row in result.get("used") or [] if (row["lag"] or 0) >= 1],
        "few_funds": [
            row["period"]
            for row in result.get("periods") or []
            if row["funds"] < floor or row["with_best"] < floor
        ],
    }


# --- one hypothesis on one segment ------------------------------------------------


def _result(name: str, segment: str) -> dict[str, Any]:
    return {
        "hypothesis": name,
        "engine": HYPOTHESES[name]["engine"],
        "segment": segment,
        "verdict": ex.UNDECIDED,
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


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """BA1 on one segment: its numbers, verdict and private parts."""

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
    if not coverage_only:
        if not _prerequisites(db, result, segment, sessions, first, last):
            return result
    ctx.seconds.clear()
    started = time.monotonic()
    planned = plan_ba1(ctx, spec, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result["days"] = planned.days
    result["counts"] = count_summary(planned.counts)
    result["periods"] = period_rows(planned.periods)
    result["below_rank10"] = below_share(result["periods"])
    result["used"] = _used_rows(planned.used)
    result["overlap"] = {
        J2: overlap_summary(planned.overlap),
        "trust_flow_20": overlap_summary(planned.trust),
        "apart": dict(planned.apart),
    }
    result["questions"] = questions(result)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = planned.fill_days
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


def _segment_line() -> str:
    return (
        f"- 段落（第 10 點，本輪另訂）：探索段 {SEGMENTS[EXPLORATION][0]}～{SEGMENTS[EXPLORATION][1]}、"
        f"驗證段 {SEGMENTS[VALIDATION][0]}～{SEGMENTS[VALIDATION][1]}；驗證段就是原本的已用段，沒有另外的已用段"
    )


def _consensus(row: dict[str, Any]) -> str:
    parts = row.get("consensus") or {}
    return "、".join(f"{k}：{v:,}" for k, v in parts.items()) or "—"


def period_lines(periods: list[dict[str, Any]]) -> list[str]:
    """第 7 點: each period's counts (no fund name, no code)."""

    lines = [
        "| 期別 | 可得日 | AA1 基金 | 有最佳點子 | 最佳點子檔數 | 共識數的分布（共識數：檔數） "
        "| tilt 缺值的列 | 特別股的列 | 其他類型的列 | `nav_pct` NULL 的列 "
        "| 分母缺的檔數 | 分母的檔數 | 最大 tilt < 名次 10 |",
        "| --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in periods:
        share = (
            row["below_rank10"] / row["rank10_funds"] if row["rank10_funds"] else None
        )
        lines.append(
            f"| {row['period']} | {row['available'] or '—'} | {row['funds']:,} "
            f"| {row['with_best']:,} | {row['distinct']:,} | {_consensus(row)} "
            f"| {row['tilt_missing']:,} | {row['preferred']:,} | {row['other_type']:,} "
            f"| {row['nav_null']:,} | {row['weight_missing']:,} | {row['weight_members']:,} "
            f"| {_pct(share, 1)}（{row['below_rank10']:,}／{row['rank10_funds']:,}） |"
        )
    return lines


def used_lines(used: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 期別 | 第一個 T | 最後一個 T | 訊號日 | 比 T 月 − 2 舊幾期 |",
        "| --- | --- | --- | ---: | ---: |",
    ]
    for row in used:
        lag = "—" if row["lag"] is None else f"{row['lag']}"
        lines.append(
            f"| {row['period'] or '（沒有期別）'} | {row['first']} | {row['last']} "
            f"| {row['days']:,} | {lag} |"
        )
    return lines


def day_lines(days: dict[str, Any], counts: dict[str, Any]) -> list[str]:
    """The best ideas by T's year and 第 7 點's daily counts."""

    head = ["年", "訊號日", "沒有期別的日", "最佳點子（檔次）", "不在母體", "其中轉板的舊標的",
            "在母體內", "進名單", "上市", "上櫃", "有名單的日", "有成交的檔次", "有成交的日",
            "p10", "p50", "p90", "20 檔以下的天數比例"]  # fmt: skip
    keys = ("no_period", "ideas", "outside", "outside_transferred", "eligible", "listed",
            "TWSE", "TPEx", "list_days", "filled", "fill_days")  # fmt: skip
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


def below_line(below: dict[str, Any]) -> str:
    return (
        f"前十大的最大 tilt 小於名次 10 的 `nav_pct` 的基金比例 {_pct(below.get('share'), 1)}"
        f"（{below.get('below', 0):,}／{below.get('funds', 0):,}，各期加總）；"
        f"沒有名次 10 的列的基金 {below.get('no_rank10', 0):,}。"
    )


def apart_line(apart: dict[str, int]) -> str:
    return (
        f"不計入的日子：BA1 沒有名單 {apart.get('no_list', 0):,} 日、"
        f"J2 名單是空的 {apart.get('j2_empty', 0):,} 日、"
        f"名單都沒有 `trust_flow_20` {apart.get('trust_missing', 0):,} 日。"
    )


def question_lines(q: dict[str, Any]) -> list[str]:
    lagged = q.get("lagged") or []
    return [
        "- 探索段某一年在母體內的最佳點子檔數 p50 是 0 的年："
        + ("、".join(q.get("zero_years") or []) or "沒有"),
        f"- 讀不到期別的訊號日 {q.get('no_period', 0):,} 日；"
        "用的期別比「M+2 月第一個交易日起用 M 月」晚一期以上的："
        + (
            "、".join(
                f"{row['first']}～{row['last']} 用 {row['period']}（舊 {row['lag']} 期）"
                for row in lagged
            )  # fmt: skip
            or "沒有"
        ),
        f"- AA1 基金數或有最佳點子的基金數少於 {FUNDS_REPORTED} 檔 × {1 - FUNDS_SHORT:.0%} 的期別："
        + ("、".join(q.get("few_funds") or []) or "沒有"),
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


def listed_lines(name: str, result: dict[str, Any]) -> list[str]:
    """第 7 點 in summary.md and coverage.md (counts only)."""

    lines: list[str] = []
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            f"## 和 J2 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["BA1_J2"],
            overlap[J2],
            lambda v: _pct(v, 1),
        )
        lines += _yearly_lines(
            f"## 名單的平均 `trust_flow_20`（{name} 第 7 點）",
            OVERLAP_NOTE["trust"],
            overlap["trust_flow_20"],
            lambda v: lib.num(v, 3),
        )
        lines += [apart_line(overlap["apart"]), ""]
    if result.get("days"):
        lines += [
            f"## 每天在母體內的最佳點子（{name} 第 7 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["counts"] + "。",
            "",
            OVERLAP_NOTE["exchanges"] + "。",
            "",
            *day_lines(result["days"], result.get("counts") or {}),
            "",
        ]
    if result.get("periods") is not None:
        lines += [
            f"## 每期的基金與最佳點子（{name} 第 7 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["periods"] + "。",
            "",
            OVERLAP_NOTE["below_rank10"] + "。",
            "",
            below_line(result.get("below_rank10") or {}),
            "",
            *period_lines(result["periods"]),
            "",
            "每個訊號日 T 用的期別（依 T 連續的區間）：",
            "",
            *used_lines(result.get("used") or []),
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
    # picks.csv and trades.csv name each period's best ideas: under
    # <out>/private/<code>/, apart from the five public files (#1386 決定
    # 7511317175 第 1 點)
    private = out.parent / "private" / out.name
    private.mkdir(parents=True, exist_ok=True)
    with (private / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(PICK_FIELDS))
        writer.writeheader()
        writer.writerows(result["_rows"])
    sessions = panel.sessions
    with (private / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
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
        row["overlap"] = {J2: {k: overlap[J2][k] for k in ("days", "mean")}}
        row["trust_flow_20"] = overlap["trust_flow_20"]["mean"]
    if result.get("counts") is not None:
        row["at_most_n"] = result["counts"]["all"]["at_most_n"]
    if result.get("below_rank10") is not None:
        row["below_rank10"] = result["below_rank10"]["share"]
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
        OVERLAP_NOTE["BA1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第四十輪：BA1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        _segment_line(),
        "- 引擎：BA1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝20、K＝20）；"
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
        lines.append(_overview_line(name, row))
    listed = []
    for name, row in report["hypotheses"].items():
        for other, part in (row.get("overlap") or {}).items():
            listed.append(
                f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
            )
        if row.get("trust_flow_20") is not None:
            listed.append(
                f"- {name} 名單的平均 `trust_flow_20` {lib.num(row['trust_flow_20'], 3)}"
            )
        if row.get("at_most_n") is not None:
            listed.append(
                f"- {name} 在母體內的最佳點子只有 20 檔以下的天數比例 {_pct(row['at_most_n'], 1)}"
            )
        if row.get("below_rank10") is not None:
            listed.append(
                f"- {name} 前十大的最大 tilt 小於名次 10 的 `nav_pct` 的基金比例 "
                f"{_pct(row['below_rank10'], 1)}"
            )
        if row.get("invested") is not None:
            listed.append(
                f"- {name} 的平均投入比例 {_pct(row['invested'], 1)}、期末未賣的比例 "
                f"{_pct(row.get('unsold_share'), 1)}"
            )
    if listed:
        lines += ["", "只列出、不判定：", "", *listed]
    lines += [
        "",
        "各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。",
        "",
    ]
    return "\n".join(lines)


def _overview_line(name: str, row: dict[str, Any]) -> str:
    spec = HYPOTHESES[name]
    e = row.get("excess") or {}
    x = row.get("taiex_excess") or {}
    verdict = row["verdict"] or "—"
    if row.get("reason"):
        verdict += f"（{REASONS[row['reason']]}）"
    return (
        f"| {name} | {spec['direction']} | {row['days']} "
        f"| {_pct(x.get('mean'), 3)} | {_t(x.get('t'))} "
        f"| {_pct(e.get('mean'), 3)} | {_t(e.get('t'))} "
        f"| {_pct(row.get('absolute_mean'), 3)} | {verdict} |"
    )


COVERAGE_NOTES = (
    "- 只數列、基金、名單、日期與成交；不跑模擬、不算報酬；不寫基金名稱、逐列持股或逐期的最佳點子代號（SITCA 使用條件）",
    f"- BA1：{DEGENERATE['BA1']}",
    "- 每期的基金與最佳點子（第 7 點）：" + OVERLAP_NOTE["periods"],
    "- 最佳點子可能在前十大以外（第 7 點、限制 ①）：" + OVERLAP_NOTE["below_rank10"],
    "- 每天在母體內的最佳點子（第 7 點）：" + OVERLAP_NOTE["counts"],
    "- 上市、上櫃檔數（第 7 點）：" + OVERLAP_NOTE["exchanges"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 重疊比例：" + OVERLAP_NOTE["BA1_J2"],
    "- 平均 `trust_flow_20`：" + OVERLAP_NOTE["trust"],
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 BA1 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        "- 表："
        + "、".join(
            f"`{name}` {'有' if present else '沒有'}"
            for name, present in tables.items()
        ),
        f"- `fund_holdings` 讀到的 AA1 前十大列 {body.get('holding_rows', 0):,} 列"
        f"（`available_date` 是 NULL 的 {body.get('holding_no_available', 0):,} 列，不用）",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒，"
        f"其中 panel {load_seconds.get('panel', 0):.0f} 秒、發行股數 "
        f"{load_seconds.get('shares', 0):.0f} 秒、基金持股與標的狀態 "
        f"{load_seconds.get('holdings', 0):.1f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        _segment_line(),
        *COVERAGE_NOTES,
        "",
        "## 還原的減資停止買賣",
        "",
        "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀（evidence.md 開頭「還原」，"
        "同 `round39_research`）：`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
        "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
        "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
        "",
        *r37.reduction_lines(body.get("reductions") or {}),
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
        "`periods` 是每個 T 的期別與每期的最佳點子（含市場權重），`names` 是母體與排序，"
        "`j2` 是 J2 的名單（`round12_research.rank_j2`，其中 `turnover_60`、`trust_flow_20`、`j2_order` 是它的特徵與排序），`ba1_trust` 是 BA1 名單的平均 `trust_flow_20`。",
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            "探索段前先提問的情況（#1386 範圍第 4 項）：",
            "",
            *question_lines(row.get("questions") or {}),
            "",
            f"有名單的訊號日 {window.get('list_days', 0):,}、有成交的訊號日 {row.get('fill_days', 0):,}。",
            "",
            *listed_lines(name, row),
        ]
    lines += [
        "探索段某一年在母體內的最佳點子檔數 p50 是 0、段內某個 T 讀不到期別或用的期別晚一期以上，"
        f"或某期 AA1 基金數、有最佳點子的基金數少於 {FUNDS_REPORTED} 檔的 90% 時，先在工具單提問、不跑探索段。",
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


COVERAGE_KEYS = ("window", "days", "counts", "periods", "below_rank10", "used",
                 "overlap", "questions", "fill_days", "seconds")  # fmt: skip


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
        hypotheses[name] = {key: result.get(key) for key in COVERAGE_KEYS}
        progress(
            f"{name} coverage ({(result.get('seconds') or {}).get('plan', 0.0):.1f}s)"
        )
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
        "holding_rows": len(ctx.holdings),
        "holding_no_available": sum(row.available is None for row in ctx.holdings),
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
    """``names`` on the validation segment, once: the ledger first, then the
    data.  The validation is the old used segment: no used segment after it,
    one panel."""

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
    """The exploration and the validation need ``fund_holdings`` (without it
    there is no best idea) and ``shares_outstanding_daily`` (no market
    weight without it)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第四十輪「需要的資料」)"
        for name in (HOLDINGS_TABLE, SHARES_TABLE)
        if not has_table(db, name)
    ]


def lookback_problems(db: Path) -> list[str]:
    """``LOOKBACK_RULE``: the market sessions from LOAD_FROM before START
    (dates only)."""

    con = lib.connect_read_only(db)
    try:
        sessions = lib.research_report().market_sessions(con, LOAD_FROM, START)
    finally:
        con.close()
    found = sum(1 for day in sessions if day < START)
    if found >= LOOKBACK_SESSIONS:
        return []
    return [
        f"{found} market sessions from LOAD_FROM {LOAD_FROM} before the start "
        f"{START}, fewer than LOOKBACK_SESSIONS {LOOKBACK_SESSIONS}: the "
        "look-back windows (20-session volume, turnover_60, trust_flow_20) "
        "would be missing"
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
        help="exploration only: counts of rows, funds, names, dates and fills "
        "and the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): BA1; each runs "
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
        problems = lookback_problems(db)
        if problems:
            print(json.dumps({"refused": problems}, ensure_ascii=False))
            return 2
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
            problems = table_problems(db) + lookback_problems(db)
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
