"""Round 35 of the new-strategy exploration: AV1 and AV2 (#1297).

docs/spec/evidence.md 第三十五輪：AV1、AV2 and 第三十五輪實作釋義: the two
models were registered (commit ``9bf99a4e``, #1296, #1 decision 7443605032)
before anyone ran them.  Nothing here is a command-line option: a change of a
definition is a new code.

Both read the same panel (``model_features``: 19 features of T's population,
each ranked in T's cross section, mapped to [−1, 1], signed by its
registered direction, missing 0) and differ only in how they combine it:

- AV1: the mean of the 19 values (``math.fsum`` ÷ 19), high first, 20, K 20;
- AV2: the 19 values × β, high first, 20, K 20; β is a ridge regression
  refitted on the first session R of every year on the expanding window of
  samples (T′, member) from 2014-12-26 with T′ ≤ R − 41 sessions (purge and
  embargo of K = 20 each); the target is the rank of the K-day excess return
  (T′+1's open to T′+K's close, minus T′'s population mean) mapped to
  [−1, 1]; α by Hoerl, Kennard & Baldwin (1975): p·s² ÷ β̂ᵀβ̂ of the OLS fit.

Everything else is imported: the loading (``explore_research.load_context``),
the population (``evidence_lib.universe``), the engine
(``portfolio_research.simulate``, K 20), ``explore_judge``, the gate, the
ledgers and their write check (#899), H2's and X4's lists for the overlaps
(``round10_research.x2_names``, ``round14_research.x4_names``).  The ridge
is pure Python (sums of XᵀX and Xᵀy, a 19 × 19 linear system), no
third-party package.  ``--coverage-only`` writes the panel's coverage and the
time of each part, no return: AV2's refits are timed on a stand-in target
(the hash's rank, no return).
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import math
import operator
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
import mainstream_research as ms  # noqa: E402
import model_features as mf  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402

VERSION = 1
DESIGN = "1297"
TOOL = "model_research"
REGISTRATION_COMMIT = "9bf99a4e"
DECISION = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7443605032"
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十五輪 門檻: 1 − Φ(z) = 0.025 ÷ 86, z = 3.4401, 3.440 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.440
ROUND = 35
ROUND_SIZE = 2
# the 84 of round 34's paragraph, AV1 and AV2
CUMULATIVE = 86
# Every segment reads the copy from its start, as round10_research ..
# round34_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = mf.MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
EQUAL, RIDGE = "rank_equal_weight", "rank_ridge"

# 共同 起日 and 訊號期間: the training from 上櫃三大法人 2014-12-01's 20th
# session (2014-12-26), the signals from 2017's first session
TRAIN_START = ("session", date(2014, 12, 1), 20)
SIGNAL_START = ("date", date(2017, 1, 1))  # the first session of 2017
# The registration (docs 第三十五輪：AV1、AV2), word for word.  ``start`` as
# ``explore_research``: ("date", d) is the first session from d.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AV1": {
        "engine": PORTFOLIO,
        "direction": "以模型組合特徵：名次等權（不在原本的四個方向裡）",
        "label": "19 個特徵各自在當日母體內轉名次、映到 [−1, 1]、依登記的方向調正負，等權平均成一個分數，大者先",
        "rule": "daily",
        "model": EQUAL,
        "top": 20,
        "hold": 20,
        "start": SIGNAL_START,
        "train": None,
    },
    "AV2": {
        "engine": PORTFOLIO,
        "direction": "以模型組合特徵：依名次的 ridge（不在原本的四個方向裡）",
        "label": "同 AV1 的 19 個名次值，以每年重訓的 ridge 迴歸（擴張視窗、purge＋embargo 各 20 日、"
        "α 照 Hoerl, Kennard & Baldwin 的公式）估權重，分數＝名次值 × 權重，大者先",
        "rule": "daily",
        "model": RIDGE,
        "top": 20,
        "hold": 20,
        "start": SIGNAL_START,
        "train": TRAIN_START,
    },
}

# 共同 同分, AV1 第 1、2 點, AV2 第 7 點
ORDER = (
    "by the score (portfolio_research.ranking_key), high first, ties by "
    "sha256(<T>:<instrument_id>); both markets in one order (TWSE and TPEx, not "
    "ranked apart); the members of T's population only"
)
EQUAL_SCORE = "math.fsum of the 19 values ÷ 19 (the denominator fixed, missing is 0)"
RIDGE_SCORE = "math.fsum of value_j × β_j over the 19, β of the latest refit R <= T"
SHORT_RULE = "cash, not filled"
SALE = (
    "K accounts (portfolio_research.simulate, K 20): bought at T+1's open, "
    "1/20 of the account's cash each, sold at the close of T+20; a name not "
    "bought (suspended, no bar, locked limit up) skipped and not filled; the "
    "population on the same rule"
)

# AV2 第 2 點: the target
HORIZON = 20  # K: T′+K counted in Panel.sessions, T′+1 the first
TARGET_RULE = (
    "per (T′, member of T′'s population): T′+K's close ÷ T′+1's open − 1 on "
    "the adjusted prices, K in market sessions (Panel.sessions); T′+1 without a "
    "bar, suspended or its open ≤ 0: no sample; no usable bar on T′+K (no bar, "
    "suspended, close missing or ≤ 0): the last such bar from T′+1 to T′+K; "
    "less T′'s mean over the members with a return; ranked among them (average "
    "ranks) to 2(r − 1)/(n − 1) − 1; fewer than 2: no sample that day"
)
# AV2 第 3～6 點: the estimate
PURGE, EMBARGO = 20, 20  # T′+K ≤ R − 1, then K more: T′ ≤ R − 41
REFIT_RULE = (
    "on the first session R of every year (2017-01-03 and on; R's scores on use "
    "it until the next R); the expanding window from TRAIN_START; a sample T′ "
    "with T′ <= R − 1 − PURGE − EMBARGO (sessions)"
)
ESTIMATE_RULE = (
    "β = (XᵀX + αI)⁻¹Xᵀy without an intercept; XᵀX and Xᵀy summed by math.fsum "
    "within a day, then the days' sums by math.fsum in date order; the 19 × 19 "
    "system by Gaussian elimination with partial pivoting in float64"
)
ALPHA_RULE = (
    "Hoerl, Kennard & Baldwin (1975): β̂ = (XᵀX)⁻¹Xᵀy, s² = Σ(y − Xβ̂)² ÷ (n − p) "
    "(math.fsum over the samples in date order), α = p·s² ÷ β̂ᵀβ̂, p = 19; no "
    "sign restriction"
)
DEGENERATE_FIT = (
    "no β (AV2 holds cash that year): no sample, n <= p, a zero pivot of XᵀX or "
    "of XᵀX + αI, or β̂ᵀβ̂ = 0"
)
# the stand-in target of --coverage-only (no return computed): the hash's rank
STAND_IN = "sha256(<T′>:<instrument_id>) as an integer, ranked like the target"

# 另列 (listed only)
H2, X4 = r10.X2, "X4"  # explore_research 第 2 版 X2 (H2) and X4
OTHER_LABELS = ("H2", "X4")  # the listed overlaps' names in the reports
OVERLAP_RULE = (
    "|the model's list ∩ the other's first 20| / the model's names on the same "
    "T; a day without either list not in the mean; H2 and X4 as "
    "round10_research.x2_names／round14_research.x4_names (explore_research "
    "第 2 版)"
)
DELISTED_STATUS = "delisted"
LISTED_RULES = (
    "each feature's members with a value over T's population, by year; the "
    "list's later delisted names (instruments.status) over its names, by year; "
    "AV2's β, α, s², n and T′'s first and last of every refit"
)
# --coverage-only: the questions before the exploration (#1297 範圍第 5 項)
VALUED_FLOOR = 0.5  # a feature's share of a year
BREAK_SHARE = 0.5  # a year below half of both years beside it
QUESTION_RULE = (
    "a year of the exploration's panel whose share of a feature is < "
    "VALUED_FLOOR; a year whose share is < BREAK_SHARE of both years beside it "
    "(one beside it at the ends); a refit without β"
)

OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AV1": "驗證段已被用過：清單裡有 AF1、AF2、W2、AJ1、F2、A1、V1 等的同一個量，驗證段的結果有一部分是已知結果的重組，"
    "不能用排除特徵處理，已用段同理；清單的剩餘自由度（台股類別每類取哪一個量、窗口長短、哪篇算出處）；"
    "月營收的存活者偏差：之後下市或轉板的股票 2013～2019 年只有 12～29% 有月營收，缺值填 0（＝當日中位），"
    "特徵 13、14 對它們是中性值，分數偏向中間；文獻常用、研究 DB 沒有的量（分析師預估、集保股權分散、基金持股、"
    "選擇權隱含波動、日內資料、逐科的營運資金應計）；產業分類只到 2024-09，已用段用舊快照，上市股的產業是用現在"
    "（或下市前最後）的分類回填的；減資換發不調整股數，特徵 4、9 會把減資算成股數減少；金融業格式的特徵 12 是缺值；"
    "排除微型股、計成本後機器學習訊號的增益縮小（Avramov, Cheng & Metzker 2023），本母體有 1,000 張門檻、扣 58.5 bps；"
    "文獻照摘要與索引頁，未讀全文（Lewellen 讀了變數表與附錄）",
    "AV2": "同 AV1；另外：標的轉名次是推論，不是文獻的做法；α 相對 XᵀX 很小，AV2 會接近 OLS（推論）；"
    "不加係數符號限制，方向的限制由 AV1 代表",
}
# The degenerate cases as the code judges them (第三十五輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AV1": "特徵缺值時名次值是 0（＝當日中位）；當天母體內有值的檔 < 2 時那個特徵整天是 0；分母固定 19；"
    '分數同分以 `sha256("<T>:<instrument_id>")`；母體不足 20 檔時餘額留現金，不遞補',
    "AV2": "同 AV1 的名次值；訓練樣本 T′ 只收 T′ ≤ R 往前第 41 個全市場交易日的，T′+1 沒有日線、停牌或開盤 ≤ 0 的樣本不收，"
    "T′+K 沒有可用的日線（沒有日線、停牌、收盤缺值或 ≤ 0）時取 T′+1～T′+K 最後一根可用的收盤；"
    "當天有報酬的檔 < 2 時那天沒有樣本；沒有樣本、n ≤ 19、XᵀX 或 XᵀX＋αI 解的過程遇到 0 的主元、或 β̂ᵀβ̂＝0 時，"
    "那次重訓沒有 β，到下一個 R 之前 AV2 沒有名單、留現金",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文（Lewellen 讀了變數表與附錄）",
    "survivor": "- 存活者偏差（限制第 3 點）：之後下市或轉板的股票 2013～2019 年只有 12～29% 有月營收，"
    "缺值填 0（＝當日中位），特徵 13、14 對它們是中性值；`--coverage-only` 把之後下市、轉板的股票分開列",
    "H2": '和 H2（`explore_research` 第 2 版的 `HYPOTHESES["X2"]`，同一個 T 算）每日名單的重疊比例：'
    "|名單 ∩ H2 的前 20 名| ÷ 名單當天的檔數；任一方當天沒有名單的日子不計。只列出、不判定",
    "X4": '和 X4（`explore_research` 第 2 版的 `HYPOTHESES["X4"]`，同一個 T 算）每日名單的重疊比例：'
    "|名單 ∩ X4 的前 20 名| ÷ 名單當天的檔數；任一方當天沒有名單的日子不計。只列出、不判定",
    "valued": "每天每個特徵在母體內有值的比例：有值的檔次 ÷ 母體檔次，依年加總；"
    "之後下市、轉板（`status` 是 `delisted`／`transferred`）的檔次另列。只列出、不判定",
    "delisted": "名單裡之後下市的檔次比例：每天名單裡標的 `status` 是 `delisted` 的檔次 ÷ 名單檔次，依年加總。只列出、不判定",
    "fits": "AV2 每次重訓的 β（19 個）、α、s²、訓練樣本數與 T′ 的起訖。只列出、不判定",
}
QUESTION_LABELS = {
    "low": "探索段某一年某個特徵在母體內的有值比例 < 50%",
    "break": "某個特徵某一年的有值比例比前後兩年都少一半以上",
    "fit": "AV2 的某次重訓沒有 β",
}
FEATURE_LABELS = {
    "log_size": "規模",
    "log_pb": "淨值比",
    "mom_240_20": "動能（2～12 月）",
    "log_issues_36": "36 個月淨增發",
    "accruals_4q": "應計",
    "roa_4q": "ROA",
    "log_ag": "資產成長",
    "reversal_720_240": "長期反轉（13～36 月）",
    "log_issues_12": "12 個月淨增發",
    "vol_240": "240 日波動",
    "turnover_240": "240 日週轉率",
    "debt_price": "有息負債 ÷ 市值",
    "sales_price": "營收 ÷ 市值",
    "revenue_yoy": "月營收年增率",
    "foreign_flow_20": "外資 20 日淨買超",
    "short_int": "融券 ÷ 股數",
    "sbl_sell_20": "借券賣出 ÷ 成交量",
    "foreign_pct": "外資持股比率",
    "ind_mom_120": "產業 120 日動能",
}


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "models": [EQUAL, RIDGE, EQUAL_SCORE, RIDGE_SCORE],
        "order": ORDER,
        "short": SHORT_RULE,
        "sale": SALE,
        "features": mf.definitions(),
        # what this tool reads of model_features besides its functions
        "feature_names": [mf.NAMES, mf.WIDTH, mf.MIN_VALUED, mf.HIGH, mf.LOAD_FROM],
        "target": [HORIZON, TARGET_RULE],
        "ridge": [
            PURGE,
            EMBARGO,
            REFIT_RULE,
            ESTIMATE_RULE,
            ALPHA_RULE,
            DEGENERATE_FIT,
        ],
        "stand_in": STAND_IN,
        "start": [TRAIN_START, SIGNAL_START, _exclusions_sha256()],
        "overlaps": {
            "rule": OVERLAP_RULE,
            "lists": [H2, X4, OTHER_LABELS, ex.HYPOTHESES[H2], ex.HYPOTHESES[X4]],
            "tools": [
                r10.VERSION,
                r10.definitions_sha256(),
                r14.VERSION,
                r14.definitions_sha256(),
            ],
        },  # fmt: skip
        "listed": {
            "rules": LISTED_RULES,
            "delisted": DELISTED_STATUS,
            "statuses": r15.VERSION,  # load_statuses's tool
        },
        "coverage": [VALUED_FLOOR, BREAK_SHARE, QUESTION_RULE, QUESTION_LABELS],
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
        "members": ms.definitions()["members"],  # as round7_research
        "engine": ex.VERSION,  # load_context, explore_judge, the gate
    }


def definitions_sha256() -> str:
    """Hash of every fixed number the verdicts depend on (the 19 features with
    their tables, formulas, windows and directions, the cross section and the
    missing values, the two scores, the target, the purge, the embargo, the
    refit days, α's formula, the order, the start, the imported tools, the
    segments, the thresholds, the costs).  A changed tool needs a new
    exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the context ------------------------------------------------------------------


@dataclass
class Fit:
    """One refit of AV2 (另列: β, α, s², n, T′'s first and last)."""

    refit: date
    beta: list[float] | None
    alpha: float | None = None
    s2: float | None = None
    ols: list[float] | None = None
    n: int = 0
    first: date | None = None
    last: date | None = None
    reason: str | None = None
    seconds: float = 0.0


@dataclass
class Models:
    """The panel and what the two models keep of it (one per load)."""

    panel: mf.Panel
    train_first: int | None
    stand_in: bool = False
    labels: dict[int, list[float | None]] = field(default_factory=dict)
    sums: dict[int, tuple[list[float], list[float], int]] = field(default_factory=dict)
    fits: dict[int, Fit] = field(default_factory=dict)
    others: dict[int, tuple[set[int], set[int]]] = field(default_factory=dict)
    # H2's and X4's orders, computed once per T for both models
    order_seconds: Counter = field(default_factory=Counter)


def load(db: Path, members: Path, start: date, end: date, raw_dir: Path) -> mf.Context:
    """``model_features.load`` from ``start`` (``LOAD_FROM``) to ``end``;
    nothing after ``end`` is read."""

    if start != mf.LOAD_FROM:
        raise ValueError(f"the panel reads from {mf.LOAD_FROM}, not {start}")
    return mf.load(db, members, end, raw_dir)


def prepare(
    ctx: mf.Context,
    last: int,
    stand_in: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> Models:
    """The panel from the training's start to the signal date ``last`` (the
    features' tables let go after it)."""

    sessions = ctx.panel.sessions
    train_first = mf.first_session(sessions, TRAIN_START)
    begin = 0 if train_first is None else train_first
    panel = mf.build(ctx, begin, last, progress=progress)
    ctx.release()
    return Models(panel, train_first, stand_in)


# --- AV2: the target and the ridge -------------------------------------------------


def target_returns(ctx: mf.Context, at: int, ids) -> list[float | None]:
    """AV2 第 2 點: each member's K-day return from T′ = ``at`` (None: no sample)."""

    panel = ctx.panel
    sessions = panel.sessions
    end = at + HORIZON
    out: list[float | None] = []
    for instrument_id in ids:
        item = panel.series[instrument_id]
        buy = item.position.get(sessions[at + 1]) if at + 1 < len(sessions) else None
        if buy is None or item.is_suspended(buy) or not item.open[buy] > 0:
            out.append(None)
            continue
        k = bisect_right(item.session, end) - 1
        while k >= buy and (item.is_suspended(k) or not item.close[k] > 0):
            k -= 1
        if end >= len(sessions) or k < buy:
            out.append(None)
            continue
        out.append(item.close[k] / item.open[buy] - 1.0)
    return out


def _stand_in_returns(ctx: mf.Context, at: int, ids) -> list[float | None]:
    """``--coverage-only``: the samples' count (T′+1 buyable) with the hash
    for a target, no return computed (STAND_IN)."""

    panel = ctx.panel
    day = panel.sessions[at]
    out: list[float | None] = []
    for instrument_id in ids:
        item = panel.series[instrument_id]
        buy = (
            item.position.get(panel.sessions[at + 1])
            if at + 1 < len(panel.sessions)
            else None
        )
        if buy is None or item.is_suspended(buy) or not item.open[buy] > 0:
            out.append(None)
        else:
            out.append(float(int(pr.tie_break(day, instrument_id)[:12], 16)))
    return out


def targets(ctx: mf.Context, models: Models, at: int) -> list[float | None]:
    """AV2 第 2 點: the target of every member of T′ = ``at`` (None: no sample)."""

    found = models.labels.get(at)
    if found is None:
        ids = models.panel.days[at].ids
        returns = (_stand_in_returns if models.stand_in else target_returns)(
            ctx, at, ids
        )
        valued = [value for value in returns if value is not None]
        if len(valued) < mf.MIN_VALUED:
            found = [None] * len(returns)
        else:
            mean = math.fsum(valued) / len(valued)
            excess = [None if value is None else value - mean for value in returns]
            ranked = mf.cross_section(excess, mf.HIGH)
            found = [None if e is None else r for e, r in zip(excess, ranked)]
        models.labels[at] = found
    return found


def _samples(ctx, models: Models, at: int) -> tuple[list[list[float]], list[float]]:
    """The day's columns of X and its y, the members with a target only."""

    day = models.panel.days[at]
    y = targets(ctx, models, at)
    kept = [k for k, value in enumerate(y) if value is not None]
    x = day.x
    columns = [[x[k * mf.WIDTH + j] for k in kept] for j in range(mf.WIDTH)]
    return columns, [y[k] for k in kept]


def day_sums(ctx, models: Models, at: int) -> tuple[list[float], list[float], int]:
    """One day's XᵀX (the upper triangle, row by row) and Xᵀy by math.fsum."""

    found = models.sums.get(at)
    if found is None:
        columns, ys = _samples(ctx, models, at)
        width = mf.WIDTH
        xtx = [
            math.fsum(map(operator.mul, columns[i], columns[j]))
            for i in range(width)
            for j in range(i, width)
        ]
        xty = [math.fsum(map(operator.mul, columns[i], ys)) for i in range(width)]
        found = (xtx, xty, len(ys))
        models.sums[at] = found
    return found


def solve(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting (float64); None on a zero pivot."""

    n = len(vector)
    a = [list(row) + [vector[i]] for i, row in enumerate(matrix)]
    for k in range(n):
        pivot = max(range(k, n), key=lambda i: abs(a[i][k]))
        if a[pivot][k] == 0.0:
            return None
        if pivot != k:
            a[k], a[pivot] = a[pivot], a[k]
        for i in range(k + 1, n):
            factor = a[i][k] / a[k][k]
            if factor != 0.0:
                row, top = a[i], a[k]
                for j in range(k, n + 1):
                    row[j] -= factor * top[j]
    out = [0.0] * n
    for k in range(n - 1, -1, -1):
        rest = math.fsum(a[k][j] * out[j] for j in range(k + 1, n))
        out[k] = (a[k][n] - rest) / a[k][k]
    return out


def ridge(
    xtx: list[list[float]],
    xty: list[float],
    residuals: Callable[[list[float]], float],
    n: int,
) -> tuple[list[float] | None, dict[str, Any]]:
    """AV2 第 3～5 點 on the sums: (β or None, the parts; ``residuals(β̂)`` is
    Σ(y − Xβ̂)² over the samples)."""

    p = len(xty)
    if n <= p:
        return None, {"reason": "samples"}
    ols = solve(xtx, xty)
    if ols is None:
        return None, {"reason": "singular"}
    s2 = residuals(ols) / (n - p)
    norm = math.fsum(b * b for b in ols)
    if norm == 0.0:
        return None, {"reason": "zero_beta", "ols": ols, "s2": s2}
    alpha = p * s2 / norm
    shrunk = [
        [value + (alpha if i == j else 0.0) for j, value in enumerate(row)]
        for i, row in enumerate(xtx)
    ]
    beta = solve(shrunk, xty)
    parts = {"ols": ols, "s2": s2, "alpha": alpha}
    if beta is None:
        parts["reason"] = "singular"
    return beta, parts


def training_days(models: Models, refit: int) -> list[int]:
    """AV2 第 6 點: the T′ of the refit on session ``refit`` (purge, embargo)."""

    if models.train_first is None:
        return []
    last = refit - 1 - PURGE - EMBARGO
    return [at for at in sorted(models.panel.days) if models.train_first <= at <= last]


def fit_for(ctx: mf.Context, models: Models, refit: int) -> Fit:
    """The refit on session ``refit`` (the first of its year), once per load."""

    found = models.fits.get(refit)
    if found is not None:
        return found
    t0 = time.monotonic()
    sessions = ctx.panel.sessions
    days = training_days(models, refit)
    width = mf.WIDTH
    parts = [day_sums(ctx, models, at) for at in days]
    upper = [
        math.fsum(part[0][k] for part in parts) for k in range(width * (width + 1) // 2)
    ]
    xty = [math.fsum(part[1][j] for part in parts) for j in range(width)]
    n = sum(part[2] for part in parts)
    xtx = [[0.0] * width for _ in range(width)]
    k = 0
    for i in range(width):
        for j in range(i, width):
            xtx[i][j] = xtx[j][i] = upper[k]
            k += 1

    def residuals(beta: list[float]) -> float:
        squares = []
        for at in days:
            columns, ys = _samples(ctx, models, at)
            for m, y in enumerate(ys):
                fitted = math.fsum(columns[j][m] * beta[j] for j in range(width))
                squares.append((y - fitted) ** 2)
        return math.fsum(squares)

    beta, result = ridge(xtx, xty, residuals, n)
    with_rows = [at for at, part in zip(days, parts) if part[2]]
    found = Fit(
        sessions[refit],
        beta,
        result.get("alpha"),
        result.get("s2"),
        result.get("ols"),
        n,
        sessions[with_rows[0]] if with_rows else None,
        sessions[with_rows[-1]] if with_rows else None,
        result.get("reason"),
    )
    found.seconds = time.monotonic() - t0
    models.fits[refit] = found
    return found


# --- the plans --------------------------------------------------------------------


def score_equal(row: list[float]) -> float:
    return math.fsum(row) / mf.WIDTH


def score_ridge(row: list[float], beta: list[float]) -> float:
    return math.fsum(map(operator.mul, row, beta))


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
        start = ex.start_index(sessions, spec["start"])
        if start is None:
            return None
        base = max(base, start)
    first = base + 1
    return (first, last) if first <= last else None


def ranked(
    ctx: mf.Context, models: Models, name: str, at: int
) -> list[tuple[int, float, str]] | None:
    """T's members in the model's order: (instrument id, score, tie); None
    when AV2 has no β (cash)."""

    spec = HYPOTHESES[name]
    day = ctx.panel.sessions[at]
    built = models.panel.days[at]
    if spec["model"] == RIDGE:
        fit = fit_for(ctx, models, mf.year_start(ctx.panel.sessions, at))
        if fit.beta is None:
            return None
        beta = fit.beta
        scores = [score_ridge(built.row(k), beta) for k in range(len(built.ids))]
    else:
        scores = [score_equal(built.row(k)) for k in range(len(built.ids))]
    rows = [
        (instrument_id, score, pr.tie_break(day, instrument_id))
        for instrument_id, score in zip(built.ids, scores)
    ]
    rows.sort(key=lambda row: pr.ranking_key({"score": row[1]}, ("score",), row[2]))
    return rows


def other_lists(ctx: mf.Context, models: Models, at: int) -> tuple[set[int], set[int]]:
    """H2's and X4's lists on T (``explore_research`` 第 2 版, not rewritten)."""

    found = models.others.get(at)
    if found is None:
        day = ctx.panel.sessions[at]
        members = lib.universe(ctx.panel, day, MIN_LOTS)
        t0 = time.perf_counter()
        x2 = r10.x2_names(ctx, day, members)
        t1 = time.perf_counter()
        x4 = r14.x4_names(ctx, day, members)
        models.order_seconds["x2_order"] += t1 - t0
        models.order_seconds["x4_order"] += time.perf_counter() - t1
        found = (x2, x4)
        models.others[at] = found
    return found


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    overlap: dict[str, dict[str, list[float]]] = field(default_factory=dict)
    delisted: dict[str, list[int]] = field(default_factory=dict)
    signal_days: int = 0
    cash_days: int = 0


def plan(
    ctx: mf.Context,
    models: Models,
    name: str,
    first: int,
    last: int,
    keep_rows: bool = True,
) -> Plan:
    """The picks, the population and the listed parts on the signal dates
    ``first − 1`` .. ``last − 1`` (only T's data and before)."""

    spec = HYPOTHESES[name]
    top = spec["top"]
    sessions = ctx.panel.sessions
    out = Plan(overlap={f"{name}_{label}": {} for label in OTHER_LABELS})
    for at in range(first - 1, last):
        day = sessions[at]
        out.signal_days += 1
        order = ranked(ctx, models, name, at)
        x2, x4 = other_lists(ctx, models, at)
        if order is None:
            out.cash_days += 1
            order = []
        names = [row[0] for row in order[:top]]
        if not keep_rows:
            continue
        out.picks[at + 1] = names
        out.population[at + 1] = list(models.panel.days[at].ids)
        year = str(day.year)
        for label, other in zip(OTHER_LABELS, (x2, x4)):
            key = f"{name}_{label}"
            share = r10.overlap_share(names, other)
            if share is not None:
                out.overlap[key].setdefault(year, []).append(share)
        gone = sum(1 for i in names if ctx.statuses.get(i) == DELISTED_STATUS)
        counts = out.delisted.setdefault(year, [0, 0])
        counts[0] += len(names)
        counts[1] += gone
        for place, (instrument_id, score, tie) in enumerate(order[:top], 1):
            exchange, symbol, _ = ctx.panel.symbols.get(instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "score": score,
                    "tie": tie[:12],
                }
            )
    return out


def delisted_summary(by_year: dict[str, list[int]]) -> dict[str, Any]:
    names = sum(n for n, _g in by_year.values())
    gone = sum(g for _n, g in by_year.values())
    return {
        "names": names,
        "delisted": gone,
        "share": gone / names if names else None,
        "years": {
            year: {"names": n, "delisted": g, "share": g / n if n else None}
            for year, (n, g) in sorted(by_year.items())
        },
    }


overlap_summary = r10.overlap_summary


def fit_rows(models: Models) -> list[dict[str, Any]]:
    return [
        {
            "refit": fit.refit.isoformat(),
            "n": fit.n,
            "first": None if fit.first is None else fit.first.isoformat(),
            "last": None if fit.last is None else fit.last.isoformat(),
            "alpha": fit.alpha,
            "s2": fit.s2,
            "beta": None if fit.beta is None else dict(zip(mf.NAMES, fit.beta)),
            "reason": fit.reason,
            "seconds": fit.seconds,
        }
        for _at, fit in sorted(models.fits.items())
    ]


def valued_summary(coverage: dict[str, Any]) -> dict[str, Any]:
    """Each feature's valued share by year: every member, the later gone ones
    and the others (只列出)."""

    out = {}
    for year, row in sorted(coverage.items()):
        members, gone = row["members"], row["gone"]
        out[year] = {
            "days": row["days"],
            "members": members,
            "gone": gone,
            "shares": {
                name: {
                    "all": row["valued"][name] / members if members else None,
                    "gone": row["gone_valued"][name] / gone if gone else None,
                    "others": (row["valued"][name] - row["gone_valued"][name])
                    / (members - gone)
                    if members - gone
                    else None,
                }
                for name in mf.NAMES
            },
        }
    return out


def questions(
    valued: dict[str, Any], fits: list[dict[str, Any]]
) -> dict[str, list[str]]:
    """#1297 範圍第 5 項「探索段前先提問」: the years and features that call
    for a question before the exploration (empty lists: none)."""

    years = sorted(valued)
    low, breaks = [], []
    for name in mf.NAMES:
        for at, year in enumerate(years):
            share = valued[year]["shares"][name]["all"]
            if share is None:
                continue
            if share < VALUED_FLOOR:
                low.append(f"{year} {name}")
            beside = [years[k] for k in (at - 1, at + 1) if 0 <= k < len(years)]
            others = [valued[b]["shares"][name]["all"] for b in beside]
            if others and all(
                o is not None and share < BREAK_SHARE * o for o in others
            ):
                breaks.append(f"{year} {name}")
    fit = [f"{row['refit']} {row['reason']}" for row in fits if row["beta"] is None]
    return {"low": low, "break": breaks, "fit": fit}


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


_window_facts = r5._window_facts


def engines(
    ctx: mf.Context, name: str, planned: Plan, first: int, last: int
) -> tuple[pr.Simulation, pr.Simulation]:
    """(the hypothesis, the population): K accounts."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def run_portfolio(
    ctx: mf.Context,
    models: Models,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """One model on one segment: its numbers, verdict and private parts."""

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
    planned = plan(ctx, models, name, first, last, keep_rows=not coverage_only)
    result["window"]["signal_days"] = planned.signal_days
    result["cash_days"] = planned.cash_days
    result["seconds"] = {
        "plan": time.monotonic() - started,
        **ctx.seconds,
        **models.order_seconds,  # both models' so far (shared per T)
    }
    if spec["model"] == RIDGE:
        result["fits"] = fit_rows(models)
        result["seconds"]["refits"] = sum(f.seconds for f in models.fits.values())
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
    result["valued"] = valued_summary(models.panel.coverage)
    result["_dates"] = sessions[first : last + 1]
    result["_equity"] = (mine.equity, population.equity)
    result["_positions"] = mine.positions
    result["_rows"] = planned.rows
    return result


def run_one(
    ctx: mf.Context, models: Models, db: Path, name: str, segment: str, min_t=MIN_T
) -> dict[str, Any]:
    return run_portfolio(ctx, models, db, name, segment, min_t=min_t)


def last_signal(sessions: list[date], segment: str) -> int | None:
    """The last signal date of the segment (both models share it)."""

    window = segment_window(sessions, segment, HYPOTHESES["AV1"])
    return None if window is None else window[1] - 1


# --- output -----------------------------------------------------------------------


SEGMENT_NAMES = ex.SEGMENT_NAMES
_pct = ex._pct
_t = ex._t
public = ex.public
threshold = r5.threshold
_share = r5._share
PORTFOLIO_TRADE_FIELDS = r5.TRADE_FIELDS
_yearly_lines = r15._yearly_lines
_excess_line = r15._excess_line
PICK_FIELDS = ("signal_date", "rank", "exchange", "symbol", "score", "tie")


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


def valued_lines(valued: dict[str, Any]) -> list[str]:
    """The features' valued share by year: every member／later gone／others."""

    head = ["特徵", *valued]
    lines = [
        "全部／之後下市、轉板／其他（%）。"
        + "；".join(
            f"{year} 年母體 {row['members']:,} 檔次（之後下市、轉板 {row['gone']:,}）"
            for year, row in valued.items()
        ),
        "",
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in valued) + " |",
    ]

    def cell(value: float | None) -> str:
        return "—" if value is None else f"{value * 100:.0f}"

    for name in mf.NAMES:
        cells = [
            "／".join(cell(row["shares"][name][k]) for k in ("all", "gone", "others"))
            for row in valued.values()
        ]
        lines.append(
            f"| `{name}`（{FEATURE_LABELS[name]}） | " + " | ".join(cells) + " |"
        )
    return lines


def fit_lines(fits: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| 重訓日 R | 樣本數 | T′ 起 | T′ 訖 | α | s² | 沒有 β 的原因 | 秒 |",
        "| --- | ---: | --- | --- | ---: | ---: | --- | ---: |",
    ]
    for row in fits:
        lines.append(
            f"| {row['refit']} | {row['n']:,} | {row['first'] or '—'} | {row['last'] or '—'} "
            f"| {lib.num(row['alpha'], 6)} | {lib.num(row['s2'], 6)} | {row['reason'] or '—'} "
            f"| {row['seconds']:.1f} |"
        )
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
        OVERLAP_NOTE["survivor"],
        "",
        f"- 判定：**{verdict}**"
        + (f"（{REASONS[result['reason']]}）" if result["reason"] else ""),
        f"- 假設：{spec['direction']}；{spec['label']}；N＝{spec['top']}、K＝{spec['hold']}",
        f"- 登記 commit `{REGISTRATION_COMMIT}`；{DECISION}；"
        f"定義雜湊 `{header['definitions_sha256'][:16]}…`",
        _round_line(),
        f"- 期間：訊號日 {window.get('first_signal', '—')} 起，有淨值的交易日"
        f" {window.get('first_session', '—')}～{window.get('last_session', '—')}，共 "
        f"{window.get('days', 0)} 個交易日；沒有名單（留現金）的訊號日 {result.get('cash_days', 0)}",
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
    for key, summary in (result.get("overlap") or {}).items():
        other = key.split("_")[1]
        lines += _yearly_lines(
            f"## 和 {other} 的重疊（另列）",
            OVERLAP_NOTE[other],
            summary,
            lambda v: _pct(v, 1),
        )
    if result.get("delisted"):
        summary = result["delisted"]
        lines += [
            "## 名單裡之後下市的比例（另列）",
            "",
            OVERLAP_NOTE["delisted"] + "。",
            "",
            "| 年 | 名單檔次 | 之後下市的檔次 | 比例 |",
            "| --- | ---: | ---: | ---: |",
            *(
                f"| {year} | {row['names']:,} | {row['delisted']:,} | {_pct(row['share'], 1)} |"
                for year, row in summary["years"].items()
            ),
            f"| 全段 | {summary['names']:,} | {summary['delisted']:,} "
            f"| {_pct(summary['share'], 1)} |",
            "",
        ]
    if result.get("fits"):
        lines += [
            "## AV2 的重訓（另列）",
            "",
            OVERLAP_NOTE["fits"] + "；β 見 `tables.json` 的 `fits` 與 `betas.csv`。",
            "",
            *fit_lines(result["fits"]),
            "",
        ]
    if result.get("valued"):
        lines += [
            "## 特徵在母體內有值的比例（另列，含 AV2 的訓練期）",
            "",
            OVERLAP_NOTE["valued"] + "。",
            "",
            *valued_lines(result["valued"]),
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
    if result.get("fits"):
        with (out / "betas.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["refit", "n", "alpha", "s2", *mf.NAMES])
            for row in result["fits"]:
                beta = row["beta"] or {}
                writer.writerow(
                    [row["refit"], row["n"], row["alpha"], row["s2"],
                     *(beta.get(name_) for name_ in mf.NAMES)]
                )  # fmt: skip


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
    for key, part in (result.get("overlap") or {}).items():
        row[f"overlap_{key.split('_')[1].lower()}"] = {
            k: part[k] for k in ("days", "mean")
        }
    if result.get("delisted"):
        row["delisted"] = {
            k: result["delisted"][k] for k in ("names", "delisted", "share")
        }
    row["cash_days"] = result.get("cash_days")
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
        OVERLAP_NOTE["survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十五輪：AV1、AV2」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：組合引擎（`portfolio_research.simulate`，K＝20）；日數是有淨值的交易日",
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
        for other in OTHER_LABELS:
            part = row.get(f"overlap_{other.lower()}")
            if part:
                listed.append(
                    f"- {name} 和 {other} 的重疊：平均 {_pct(part['mean'], 1)}（{part['days']:,} 個訊號日）"
                )
        if row.get("delisted"):
            part = row["delisted"]
            listed.append(
                f"- {name} 名單裡之後下市的比例：{_pct(part['share'], 1)}"
                f"（{part['delisted']:,}／{part['names']:,} 檔次）"
            )
        if row.get("cash_days"):
            listed.append(f"- {name} 沒有名單（留現金）的訊號日：{row['cash_days']:,}")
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
        "各假設的數字、只列出的指標、AV2 的重訓與特徵的有值比例見 `<代號>/summary.md`。",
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
    "- 有值比例的分母是母體檔次（每個交易日的母體加總），從 AV2 訓練期的第一天（2014-12-26）到探索段最後一個訊號日；"
    "不跑模擬、不算報酬",
    f"- AV1：{DEGENERATE['AV1']}",
    f"- AV2：{DEGENERATE['AV2']}。`--coverage-only` 的重訓不算報酬：T′+1 買得到（有日線、沒停牌、開盤 > 0）的檔才算樣本，"
    '標的以 `sha256("<T′>:<instrument_id>")` 的名次代替，只量耗時與樣本數，α、β 沒有意義、不列',
    "- 耗時分開列：載入（panel、借券、股數、外資持股、季報與配股、成員表與標的狀態）、建面板（各特徵的計算時間）、"
    "AV1 與 AV2 的排序（含同一個 T 算 H2、X4 名單的時間 `x2_order`、`x4_order`）、AV2 每次重訓；"
    "峰值記憶體在每個階段之後各量一次（是到那時為止的最高值）",
)


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    peaks = body.get("peaks", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AV1、AV2 資料覆蓋（探索段，不含報酬）",
        "",
        f"- {OVERLAP_NOTE['summary_only']}",
        OVERLAP_NOTE["survivor"],
        f"- {TOOL} 第 {VERSION} 版；定義雜湊 `{body['definitions_sha256']}`",
        f"- 本輪 {body['round_size']} 個、累計 {body['cumulative']} 個；驗證段門檻 t ≥ "
        f"{threshold(body['validation_min_t'])}，t < {threshold(body['validation_min_t'])} 判「前瞻觀察」，沒有 t 下限",
        f"- 讀取的資料到 {body['read_until']}；副本最新交易日 {body['copy']['latest']}，"
        f"alembic `{body['copy']['alembic']}`",
        f"- 重現：`{body['command']}`",
        f"- 耗時 {body.get('elapsed_seconds', 0):.0f} 秒（載入 {body.get('load_seconds', 0):.0f} 秒："
        + "、".join(f"{key} {value:.0f}" for key, value in load_seconds.items())
        + f"；建面板 {body.get('panel_seconds', 0):.0f} 秒），峰值記憶體 "
        f"{lib.num(body.get('peak_memory_gb'), 2)} GB，日線 {body.get('bars', 0):,} 根",
        "- 各階段之後的峰值記憶體（GB）："
        + "、".join(f"{key} {lib.num(value, 2)}" for key, value in peaks.items()),
        *COVERAGE_NOTES,
        "",
        "## 建面板的各特徵（秒）",
        "",
        "、".join(f"`{k}` {v:.1f}" for k, v in body.get("feature_seconds", {}).items()),
        "",
        "## 排序與重訓的耗時",
        "",
        "| 代號 | 訊號日 | 排序（秒） | 各部分（秒） |",
        "| --- | ---: | ---: | --- |",
    ]
    for name, row in body["hypotheses"].items():
        seconds = row.get("seconds") or {}
        days = (row["window"] or {}).get("days", 0)
        parts = "、".join(
            f"`{key}` {value:.1f}" for key, value in seconds.items() if key != "plan"
        )
        lines.append(
            f"| {name} | {days:,} | {seconds.get('plan', 0.0):.1f} | {parts or '—'} |"
        )
    lines += [
        "",
        "## AV2 的重訓（以代替的標的量時間）",
        "",
        *fit_lines(body["hypotheses"].get("AV2", {}).get("fits") or []),
        "",
        "## 每個特徵依年在母體內的有值比例",
        "",
        *valued_lines(body["valued"]),
        "",
        "## 探索段前先提問的三種情況",
        "",
        *question_lines(body["questions"]),
        "",
        "任一種不是「沒有」時，先在工具單提問、不跑探索段。",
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


def _loaded(
    db: Path,
    members: Path,
    end: date,
    out: Path,
    segment: str,
    stand_in: bool = False,
    progress: Callable[[str], None] = lambda text: None,
) -> tuple[mf.Context, Models, dict[str, float | None]]:
    ctx = load(db, members, LOAD_FROM, end, out / RAW_DIR_NAME)
    peaks = {"load": _peak_memory_gb()}
    progress(f"loaded ({sum(ctx.load_seconds.values()):.1f}s)")
    last = last_signal(ctx.panel.sessions, segment)
    if last is None:
        last = len(ctx.panel.sessions) - 1
    models = prepare(ctx, last, stand_in, progress=progress)
    peaks["panel"] = _peak_memory_gb()
    return ctx, models, peaks


def run_coverage(
    db: Path,
    out: Path,
    members: Path,
    command: str = "",
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """``--coverage-only``: the exploration's panel, its coverage and the
    time of each part; no return (AV2's refits on the stand-in target)."""

    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    end = SEGMENTS[EXPLORATION][1]
    ctx, models, peaks = _loaded(
        db, members, end, out, EXPLORATION, stand_in=True, progress=progress
    )
    loaded = sum(ctx.load_seconds.values())
    feature_seconds = dict(ctx.seconds)
    header = _header(db, EXPLORATION, command, end)
    hypotheses = {}
    for name in HYPOTHESES:
        result = run_portfolio(ctx, models, db, name, EXPLORATION, coverage_only=True)
        row = {
            "window": result["window"],
            "cash_days": result.get("cash_days"),
            "seconds": result.get("seconds", {}),
        }
        if "fits" in result:
            row["fits"] = [
                {k: v for k, v in fit.items() if k not in ("alpha", "s2", "beta")}
                | {
                    "alpha": None,
                    "s2": None,
                    "beta": None if fit["beta"] is None else "—",
                }
                for fit in result["fits"]
            ]
        hypotheses[name] = row
        peaks[name] = _peak_memory_gb()
        progress(f"{name} coverage ({row['seconds'].get('plan', 0.0):.1f}s)")
    valued = valued_summary(models.panel.coverage)
    fits = [
        {"refit": f["refit"], "reason": f["reason"], "beta": f["beta"]}
        for f in hypotheses["AV2"].get("fits", [])
    ]
    body = {
        **public(header),
        "coverage_only": True,
        "hypotheses": hypotheses,
        "valued": valued,
        "questions": questions(valued, fits),
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "panel_seconds": models.panel.seconds,
        "feature_seconds": feature_seconds,
        "peaks": peaks,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
        "panel_rows": sum(len(day.ids) for day in models.panel.days.values()),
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
    ctx, models, _peaks = _loaded(db, members, end, out, EXPLORATION, progress=progress)
    header = _header(db, EXPLORATION, command, end)
    header["_panel"] = ctx.panel
    report = {**header, "min_t": MIN_T, "selected": list(names), "hypotheses": {}}
    for name in names:
        t0 = time.monotonic()
        result = run_one(ctx, models, db, name, EXPLORATION)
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
    ctx, models, _peaks = _loaded(db, members, end, out, VALIDATION, progress=progress)
    header = _header(db, VALIDATION, command, end)
    header["_panel"] = ctx.panel
    min_t = VALIDATION_MIN_T
    report = {**header, "min_t": min_t, "exploration": source, "hypotheses": {}}
    result: dict[str, Any] = {}
    for name in names:
        result = run_one(ctx, models, db, name, VALIDATION, min_t=min_t)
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
        del ctx, models, result
        gc.collect()
        used_ctx, used_models, _peaks = _loaded(
            db, members, SEGMENTS[USED][1], out, USED, progress=progress
        )
        used_header = {**header, "_panel": used_ctx.panel}
        report["used"] = {}
        for name in passed:
            result = run_one(used_ctx, used_models, db, name, USED)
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
        "industry_members_v1.json beside the DB); feature 19",
    )
    parser.add_argument(
        "--coverage-only",
        action="store_true",
        help="exploration only: the features' valued shares by year and the "
        "time of each part, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AV1,AV2; each "
        "runs once per tool version",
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
