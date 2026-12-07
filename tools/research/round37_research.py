"""Round 37 of the new-strategy exploration: AX1 (#1339).

docs/spec/evidence.md 第三十七輪：AX1 and 第三十七輪實作釋義: the hypothesis
was registered (commit ``ca57ab11``, #1335, decision 7471137860) before anyone
ran a tool on it.  Nothing here is a command-line option: a change of a
definition is a new code.

It is not in ``explore_research.HYPOTHESES``, ``trade_research.HYPOTHESES``,
``round4_research`` .. ``round34_research`` nor ``model_research``: their
``definitions_sha256`` hash the whole table, so adding it would make the
validation refuse the exploration reports already run.  AX1 is a daily list on
K accounts (``portfolio_research.simulate``, N = 10, K = 20, as round 1); the
population, the loading (``explore_research.load_context`` through
``round33_research.load``), the window, ``explore_judge``, the gate, the
ledgers and the ledger's write check are imported.  A1's list (第 7 點) is
``round18_research.a1_names`` on A1's latest event day on or before T
(``round28_al2_research.a1_days``／``a1_list``), AR2's events are
``round33_research.plan_ar2``, the shares ``round10_research.overlap_share``.
New here are only the reading of ``trading_halts`` with
``capital_reduction_terms``, the eligibility and the order (第 3～5 點) and the
listed parts (第 7 點).  第 2 版 (#1343, before the exploration was run) reads
the panel with ``portfolio_research.load_market(capital_reduction=True)``:
the capital reduction stops adjusted by the official reference prices
(``reduction_adjusted``).  第 3 版 (#1349, before the exploration was run)
adds the par value change stops to the same adjustment: ``load_market`` reads
the rows whose ``reason`` is in ``portfolio_research.REDUCTION_REASONS``.

Each signal date T (after its close, only T's data and before):

- AX1: the instruments of T's population whose latest cash refund reduction
  (``reason_detail`` 退還股款 or 現金減資) resumed in (the 240th market session
  before T, T], ranked by ``1 − new_shares_per_thousand ÷ 1000`` high first,
  ties by sha256(<T>:<instrument_id>); the first 10, 1/10 of T's account each,
  held 20 sessions (K = 20).

``explore_research.explore_judge`` judges with t ≥ 2 on the exploration and
the fixed Bonferroni t ≥ 3.443 (87 hypotheses) on the validation.  Before the
used segment is loaded the validation's panel is let go (PR #905 review).
``--coverage-only`` writes counts of rows, names, dates and fills and the time
of the parts, no return at all.
"""

from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import json
import math
import statistics
import sys
import time
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import date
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
import round17_research as r17  # noqa: E402
import round18_research as r18  # noqa: E402
import round28_al2_research as r28  # noqa: E402
import round33_research as r33  # noqa: E402

# 第 2 版 (#1343, #1340 決定 7472424423 第 2 點): the panel adjusted for the
# capital reduction stops, before the exploration was run.  第 3 版 (#1349,
# #1346 決定 7477646656): the par value change stops too, by the same
# parameter, before the exploration was run.
VERSION = 3
DESIGN = "1339"
TOOL = "round37_research"
REGISTRATION_COMMIT = "ca57ab11"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1335#issuecomment-7471137860"
)
EXPLORATION, VALIDATION, USED = ex.EXPLORATION, ex.VALIDATION, ex.USED
STAGES = ex.STAGES
SEGMENTS = dict(ex.SEGMENTS)
MIN_SEGMENT_DAYS = dict(ex.MIN_SEGMENT_DAYS)
MIN_T = ex.MIN_T  # the exploration's t ≥ 2
# docs 第三十七輪 門檻: 1 − Φ(z) = 0.025 ÷ 87, z = 3.4433, 3.443 to the 3rd
# decimal; fixed, not computed when run.
VALIDATION_MIN_T = 3.443
ROUND = 37
ROUND_SIZE = 1
# the 86 of round 36's paragraph and AX1
CUMULATIVE = 87
# Every segment reads the copy from its start, as round10_research ..
# round34_research.
LOAD_FROM = ex.LOAD_FROM
LOAD_RULE = "every segment from LOAD_FROM"
MIN_LOTS = lib.DEFAULT_MIN_LOTS
RAW_DIR_NAME = ex.RAW_DIR_NAME
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
PORTFOLIO = "portfolio"
# #1343: portfolio_research.load_market(capital_reduction=True), the official
# reference ÷ the close before on the bars before each stop (REDUCTION_RULE);
# from 第 3 版 the par value change stops too (REDUCTION_REASONS, #1349)
CAPITAL_REDUCTION = True
ADJUST_RULE = (
    "the panel of explore_research.load_context through round33_research.load, "
    "read by portfolio_research.load_market with capital_reduction=CAPITAL_REDUCTION; "
    "nothing else of the loading changes"
)

# 第 2 點: the tables and their fields
HALT_TABLE = "trading_halts"
TERMS_TABLE = "capital_reduction_terms"
HALT_FIELDS = ("reason_detail", "halt_start", "resume_date", "instrument_id")
TERMS_FIELDS = ("trading_halt_id", "new_shares_per_thousand")
JOIN_RULE = (
    "capital_reduction_terms.trading_halt_id = trading_halts.id, one to one; a "
    "stop without a terms row has no new_shares_per_thousand"
)
# 第 3 點: 退還股款 (TWSE) or 現金減資 (TPEx)
REASON_DETAILS = ("退還股款", "現金減資")
# 第 3 點 and 實作釋義「第 T−240 個交易日」
WINDOW_SESSIONS = 240
WINDOW_RULE = (
    "resume_date in (sessions[T - 240], sessions[T]], counting the market's "
    "sessions (Panel.sessions), not the instrument's bars, so a halt does not "
    "change the window; T fewer than 240 sessions from the first: from "
    "sessions[0]"
)
LATEST_RULE = (
    "one row per instrument: the one whose resume_date is the latest in the "
    "window (then the highest trading_halts.id); its new_shares_per_thousand "
    "decides, an earlier row's is not used"
)
MISSING_RULE = "new_shares_per_thousand NULL (or no terms row): not eligible"
KNOWN_RULE = (
    "only rows with resume_date <= T (so halt_start <= T, the terms known); a "
    "row whose instrument_id is NULL is not used"
)
MEMBER_RULE = (
    "eligible only when the instrument is in T's population "
    "(evidence_lib.universe(panel, T, MIN_LOTS))"
)
# 第 5 點
PER_THOUSAND = 1000.0
ORDER = (
    "ratio = 1 - new_shares_per_thousand / 1000 high first, ties by "
    "sha256(<T>:<instrument_id>) (portfolio_research.ranking_key, tie_break); "
    "both markets in one list"
)
# 第 6 點: round 1's account
SHORT_RULE = "cash, not filled"
WEIGHT = (
    "each of the first 10 is 1/10 of T's account's cash; fewer than 10 leave "
    "the rest in cash; a name not bought leaves its share in cash, not replaced"
)
BENCHMARK = (
    "the population: the same account every signal date buys T's whole "
    "population, 1/n each (K = 20)"
)
# 第 10 點: the 241st session from TPEx's first stop 2013-01-04
OTC_ANCHOR = date(2013, 1, 4)
START_SESSIONS = 241
# 第 7 點: the listed parts
DELISTED_STATUS = "delisted"
LISTED_RULES = {
    "years": (
        "by resume_date's year: the cash refund reduction rows resumed on a "
        "signal date of the segment (or between two of them), those with "
        "instrument_id NULL, new_shares_per_thousand NULL, in the population "
        "on R (R a session), whose instruments.status is delisted (all, and "
        "in the population on R)"
    ),
    "a1": (
        "|AX1's list ∩ A1's list| / AX1's names, A1's list being the first 20 "
        "of round17_research's HYPOTHESES['A1'] (round18_research.a1_names) "
        "on A1's latest event day on or before T "
        "(round28_al2_research.a1_list); a T with no AX1 list, before A1's "
        "start or whose A1 list is empty not in the share"
    ),
    "ar2": (
        "|AX1's list ∩ AR2's held names| / AX1's names, AR2's held names "
        "being round33_research's listed names (plan_ar2) of every event day "
        "T' whose holding T'+1 .. T'+60 holds T; a T with no AX1 list or no "
        "AR2 name held not in the share"
    ),
    "halts": (
        "the bought positions whose holding (the buy session to the sale "
        "session, the segment's last for one unsold) meets a trading_halts "
        "row [halt_start, resume_date) of the instrument, any reason; "
        "delayed: those of them sold after their due session (sold delayed, "
        "or unsold with the due in the segment)"
    ),
    "invested": ("the mean invested share and the unsold positions / the bought ones"),
    "counts": (
        "by T's year: each signal date's eligible names in T's population, "
        "the 10th／50th／90th percentiles (the smallest count whose share of "
        "the days at or below it is at least 10／50／90 %) and the share of "
        "the days with 10 or fewer"
    ),
}
CODE_REUSE_RULE = r33.CODE_REUSE_RULE
PERCENTILES = (0.1, 0.5, 0.9)
A1 = "A1"
AR2 = "AR2"

# The registration (docs 第三十七輪：AX1), word for word.  ``start`` as
# ``explore_research``: ("session", anchor, n) is the n-th session counting the
# anchor (or the first session after it) as the first.
HYPOTHESES: dict[str, dict[str, Any]] = {
    "AX1": {
        "engine": PORTFOLIO,
        "direction": "事件：現金減資完成後",
        "label": "近 240 個交易日內恢復買賣的現金減資股票，依退還比例 "
        "`1 − new_shares_per_thousand／1000` 大者先",
        "rule": "daily",
        "conditions": (("cash_refund_reduction", "resumed_within", WINDOW_SESSIONS),),
        "order": "ratio high first, then the hash",
        "short": SHORT_RULE,
        "weight": "1/N",
        "benchmark": "the population",
        "window_sessions": WINDOW_SESSIONS,
        "top": 10,
        "hold": 20,
        "start": ("session", OTC_ANCHOR, START_SESSIONS),
    },
}
OTHER_COMPARISONS = ex.OTHER_COMPARISONS
REASONS = dict(ex.REASONS)
LIMITS = {
    "AX1": "定義照摘要與索引頁，未讀全文；"
    "① 比例在董事會決議的全文就公開（約恢復買賣前半年），研究 DB 要到 `halt_start` 才知道，"
    "AX1 量的是完成後的漂移，不是宣告反應；"
    "② 有效事件少（2014～2019 年約 165 次現金減資恢復買賣，含 T 不在母體的），t 的檢定力低，"
    "長期異常報酬在修正事件之間的相關後多半不顯著（Mitchell & Stafford 2000）；"
    "③ 持有中又碰上減資停止買賣時，第 2 版起還原價以官方恢復買賣參考價還原（#1343，見工具段的確認）；"
    "第 3 版起面額變更的停止買賣也以官方恢復買賣參考價還原（#1349，同一個參數）；"
    "讀不到參考價的列不還原，那幾筆的報酬仍含恢復買賣參考價的跳動，"
    "檔次與殘留看第 7 點「持有期間的停止買賣」；"
    "④ 比例和之後報酬的關係只有摘要層級的證據（Wei, Yu & Hou 2024），台股的碩士論文只讀到搜尋摘要，不當依據；"
    "⑤ 合格又在母體內的只有 10 檔以下時，排序不起作用，AX1 等於近一年完成現金減資的股票全買，"
    "量到的是現金減資之後的漂移，不是比例的效果，天數比例看第 7 點；"
    "和 AR2、A1 的關係：事件日、窗口、排序量都和 AR2 不同，不算同機制；A1 依股數變化排全母體，"
    "AX1 只看現金減資事件；重疊只列出、不判定",
}
# The degenerate cases as the code judges them (第三十七輪實作釋義; PR #913
# review: the docs, coverage.md and summary.md say the same words, a test
# reads the docs' tool section for them).
DEGENERATE = {
    "AX1": "`trading_halts` 只讀 `reason_detail` 是「退還股款」或「現金減資」、`resume_date` 到該段最後一天的列，"
    "`capital_reduction_terms` 以 `trading_halt_id` 對上；`instrument_id` 是 NULL 的列不用；"
    "窗口是 (第 T−240 個全市場交易日, T]，數 `Panel.sessions`，停牌不影響窗口長度；"
    "同一檔窗口內有幾次只用 `resume_date` 最近的一次，那一次的 `new_shares_per_thousand` 留空"
    "（或沒有減資條件的列）就不合格，不改用較早的一次；T 日不在母體內的不合格；"
    '比例同分以 `sha256("<T>:<instrument_id>")`；合格超過 10 檔取前 10 名，不足 10 檔的部分留現金，'
    "沒有合格的日子那份子帳戶留現金；名單裡買不到的那一份留現金，不遞補",
}
OVERLAP_NOTE = {
    "summary_only": "定義照摘要與索引頁，未讀全文",
    "AX1_survivor": "- 存活者偏差（AX1）：小。`trading_halts` 與 `capital_reduction_terms` 含下市股"
    "（42 列，現金減資探索段 9 列）；依年的下市檔次見 `AX1/summary.md` 的「依年的現金減資恢復買賣」",
    "years": "依恢復買賣日 R 的年列現金減資（`退還股款`、`現金減資`）的恢復買賣次數（只數 R 落在該段訊號日之間的列）、"
    "`instrument_id` 是 NULL、`new_shares_per_thousand` 留空、R 日在母體內、"
    "之後下市（`instruments.status` 是 `delisted`，全部與 R 日在母體內的）的檔次。只列出、不判定",
    "counts": "每天合格、而且在母體內的檔數，依 T 的年列 p10／p50／p90（最小的檔數 x，使檔數 ≤ x 的天數至少占 10％／50％／90％）"
    "與只有 10 檔以下（N＝10，排序不起作用）的天數比例。只列出、不判定",
    "AX1_A1": 'AX1 與 A1（`round17_research` 第 1 版的 `HYPOTHESES["A1"]`）同一個 T 的重疊比例：'
    "A1 取 T（含）以前最近一次 A1 事件日（`round14_research.quarter_events`，A1 的起日 2014-05-15 起）的前 20 名"
    "（`round18_research.a1_names`），|AX1 的名單 ∩ A1 的名單| ÷ AX1 當天的名單檔數；"
    "AX1 當天沒有名單、2014-05-15 以前沒有 A1 名單、A1 名單是空的日子不計入比例，天數另列。只列出、不判定",
    "AX1_AR2": "AX1 與 AR2（第三十三輪的工具）同一個 T 的重疊比例：AR2 的名單是 `round33_research.plan_ar2` "
    "每個事件日 T′ 的名單裡，持有期 T′+1～T′+60 含 T 的那些（照名單算，不看買不買得到），"
    "|AX1 的名單 ∩ AR2 持有中的名單| ÷ AX1 當天的名單檔數；AX1 當天沒有名單或 AR2 沒有持有中的名單的日子不計入比例，天數另列。"
    "只列出、不判定",
    "halts": "買到的部位中，持有期間（買進那天到賣出那天，期末未賣的到段末）碰到同一檔 `trading_halts`（任何原因，第 3 版起含面額變更）的 "
    "[`halt_start`, `resume_date`) 的檔次，與其中賣出被順延的筆數（順延賣出，或到期日在段內而期末未賣）。只列出、不判定",
    "invested": "平均投入比例與期末未賣的比例（期末未賣的筆數 ÷ 買進筆數）。只列出、不判定",
    "held": (
        "持有期間（T+1 開盤買進到賣出那天，含停牌與跌停的順延，期末未賣的到段末，照 `simulate` 的判法、不讀報酬）"
        "碰上同一檔 `trading_halts` 任何一列（`halt_start` 落在持有期間內，第 3 版起含面額變更）的檔次，"
        "依 `halt_start` 的年與原因（`reason_detail` 的退還股款、現金減資、彌補虧損，面額變更的「變更面額…」歸「變更面額」，其他歸「其他」）列；"
        "AX1 是有成交的名單（每筆是那份子帳戶的 1／10），基準是母體（K＝20，每天買全部母體、每筆 1／n）。"
        "假報酬＝`details_json` 的恢復買賣參考價 ÷ 停止買賣前收盤 − 1（上市「恢復買賣參考價」「停止買賣前收盤價格」，"
        "上櫃「減資恢復買賣開始日參考價格」或面額變更的「恢復買賣開始參考價」、「最後交易日之收盤價格」），讀不到的只計數；"
        "對整體的影響＝Σ（每筆的權重 1／（K × N）或 1／（K × 母體檔數）× 假報酬）÷ 該段訊號日數，"
        "也就是假報酬讓日均報酬約多出多少（權重用起始淨值的比例，不隨淨值變動）。"
        "第 2 版起 panel 已還原減資停止買賣（#1343），第 3 版起含面額變更（#1349），另算還原後殘留＝恢復買賣參考價 × 恢復買賣日以後第一根日線的還原比例 ÷"
        "（停止買賣前收盤 × `halt_start` 以前最後一根日線的還原比例）− 1，有因子時是 0；"
        "對整體的影響以殘留算，照假報酬算的（不還原時，第 1 版的口徑）並列；殘留不是 0 或讀不到的列逐列列出原因"
    ),
}
PICK_FIELDS = (
    "signal_date", "rank", "exchange", "symbol", "resume_date", "halt_start",
    "new_shares_per_thousand", "ratio", "eligible", "tie",
)  # fmt: skip


def _exclusions_sha256() -> str:
    path = lib.research_report().EXCLUSIONS_PATH
    return hashlib.sha256(path.read_bytes()).hexdigest()


def definitions() -> dict[str, Any]:
    return {
        "version": VERSION,
        "design": DESIGN,
        "hypotheses": HYPOTHESES,
        "features": {
            "cash_refund_reduction": {
                "tables": [HALT_TABLE, TERMS_TABLE],
                "fields": [list(HALT_FIELDS), list(TERMS_FIELDS)],
                "join": JOIN_RULE,
                "reason_details": list(REASON_DETAILS),
                "window": [WINDOW_SESSIONS, WINDOW_RULE],
                "latest": LATEST_RULE,
                "missing": MISSING_RULE,
                "known": KNOWN_RULE,
                "members": MEMBER_RULE,
                "ratio": [PER_THOUSAND, ORDER],
            },
            "account": {
                "short": SHORT_RULE,
                "weight": WEIGHT,
                "benchmark": BENCHMARK,
                # the window and the start rule: explore_research.segment_window
                "explore": [ex.VERSION, ex.definitions_sha256()],
            },
            "start": [OTC_ANCHOR, START_SESSIONS, _exclusions_sha256()],
            "listed": {
                "rules": LISTED_RULES,
                "delisted": DELISTED_STATUS,
                "halts": HALT_TABLE,
                "decisions": r33.DECISION_TABLE,
                "code_reuse": CODE_REUSE_RULE,
                "percentiles": list(PERCENTILES),
                # A1's list and its tools: round17_research 第 1 版, ranked by
                # round18_research.a1_names on round28_al2_research.a1_list's
                # day; AR2's events round33_research.plan_ar2
                A1: [r17.HYPOTHESES[A1], r17.VERSION, r17.definitions_sha256()],
                "a1_names": [r18.VERSION, r18.definitions_sha256()],
                "a1_list": [r28.VERSION, r28.definitions_sha256()],
                AR2: [r33.HYPOTHESES[AR2], r33.VERSION, r33.definitions_sha256()],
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
        # #1343: the capital reduction stops in the adjusted prices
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
    """Hash of every fixed number the verdicts depend on (the tables, fields
    and reasons, the 240-session window, the latest row, the missing terms,
    the population, the ratio and its order, N, K, the weights, the
    benchmark, the start and the bar exclusions, the listed parts with A1's
    and AR2's lists and their tools' hashes, the segments, the costs).  A
    changed tool needs a new exploration report before a validation."""

    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- reading ----------------------------------------------------------------------


@dataclass(frozen=True)
class Halt:
    """One ``trading_halts`` row with its terms (第 2 點)."""

    halt_id: int
    instrument_id: int | None
    halt_start: date
    resume: date  # resume_date, R
    reason_detail: str | None
    new_shares: float | None  # capital_reduction_terms.new_shares_per_thousand
    # details_json: the close before the stop and the official reference
    # price on R (#1339 決定 7472004318; listed only, never a verdict)
    pre: float | None = None
    reference: float | None = None

    @property
    def fake(self) -> float | None:
        """The reference ÷ the close before − 1: the jump left in the panel."""

        if self.pre is None or self.reference is None or self.pre <= 0:
            return None
        return self.reference / self.pre - 1.0

    @property
    def cash(self) -> bool:
        return self.reason_detail in REASON_DETAILS

    @property
    def ratio(self) -> float | None:
        if self.new_shares is None:
            return None
        return 1.0 - self.new_shares / PER_THOUSAND


has_table = r33.has_table


# (the close before the stop, the reference price on R) from details_json:
# TWSE 停止買賣前收盤價格／恢復買賣參考價, TPEx 最後交易日之收盤價格／
# 減資恢復買賣開始日參考價格 (as #1322 reads them back), the adjustment's own
stop_prices = pr.reduction_prices


def load_reductions(db: Path, end: date) -> list[Halt]:
    """Every ``trading_halts`` row starting on or before ``end`` with its
    ``new_shares_per_thousand`` (NULL without the terms table), by
    ``resume_date``."""

    if not has_table(db, HALT_TABLE):
        return []
    terms = has_table(db, TERMS_TABLE)
    con = lib.connect_read_only(db)
    try:
        query = (
            "select h.id, h.instrument_id, h.halt_start, h.resume_date, "
            "h.reason_detail, h.details_json, "
            + ("t.new_shares_per_thousand " if terms else "null ")
            + f"from {HALT_TABLE} h "
            + (
                f"left join {TERMS_TABLE} t on t.trading_halt_id = h.id "
                if terms
                else ""
            )
            + "where h.halt_start <= ? order by h.resume_date, h.id"
        )
        return [
            Halt(
                hid,
                iid,
                date.fromisoformat(start),
                date.fromisoformat(resume),
                detail,
                None if shares is None else float(shares),
                *stop_prices(details),
            )
            for hid, iid, start, resume, detail, details, shares in con.execute(
                query, (end.isoformat(),)
            )
        ]
    finally:
        con.close()


@dataclass
class Context(r33.Context):
    """``round33_research``'s context (the panel, the board decisions, the
    halts, the statuses and A1's statements; AR2's events and A1's lists for
    the listed parts) and the reductions with their terms.  One panel."""

    reductions: list[Halt] = field(default_factory=list)


@contextmanager
def reduction_adjusted() -> Iterator[None]:
    """#1343 (``ADJUST_RULE``): while ``round33_research.load`` runs,
    ``explore_research.load_context``'s ``portfolio_research.load_market``
    is called with ``capital_reduction=CAPITAL_REDUCTION``; put back after,
    so the tools round 37 imports keep their own panel."""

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
    """``round33_research.load`` (the panel, ``corporate_decisions``,
    ``trading_halts``, the statuses, A1's statements and stock dividends)
    and the reductions with their terms to ``end``; nothing after ``end`` is
    read.  The panel is adjusted for the capital reduction stops
    (``reduction_adjusted``, #1343)."""

    with reduction_adjusted():
        base = r33.load(db, start, end, raw_dir)
    t0 = time.monotonic()
    reductions = load_reductions(db, end)
    ctx = Context(
        **{item.name: getattr(base, item.name) for item in fields(r33.Context)},
        reductions=reductions,
    )
    ctx.tables = {
        name: has_table(db, name)
        for name in (HALT_TABLE, TERMS_TABLE, r33.DECISION_TABLE)
    }
    ctx.load_seconds["reductions"] = time.monotonic() - t0
    return ctx


# --- AX1: the eligible names ------------------------------------------------------


segment_window = ex.segment_window
overlap_share = r10.overlap_share
overlap_summary = r10.overlap_summary
a1_days = r28.a1_days
a1_list = r28.a1_list
plan_ar2 = r33.plan_ar2
code_reuse_ranges = r33.code_reuse_ranges
_reused = r33._reused
_fillable = r33._fillable
_window_facts = r5._window_facts
held_parts = r33.held_parts


def window_rows(
    rows: list[Halt], resumes: list[date], sessions: list[date], at: int
) -> list[Halt]:
    """第 3 點: the cash rows resumed in (sessions[at − 240], sessions[at]],
    ``rows`` sorted by ``resume`` (``resumes`` their days)."""

    hi = bisect_right(resumes, sessions[at])
    if at >= WINDOW_SESSIONS:
        lo = bisect_right(resumes, sessions[at - WINDOW_SESSIONS])
    else:
        lo = bisect_left(resumes, sessions[0])
    return rows[lo:hi]


def latest(found: list[Halt]) -> dict[int, Halt]:
    """第 3 點: one row per instrument, the latest resume (then the highest id)."""

    out: dict[int, Halt] = {}
    for row in found:
        if row.instrument_id is None:
            continue
        held = out.get(row.instrument_id)
        if held is None or (row.resume, row.halt_id) > (held.resume, held.halt_id):
            out[row.instrument_id] = row
    return out


def ranked(day: date, rows: list[Halt]) -> list[Halt]:
    """第 5 點: ratio high first, ties by the hash."""

    return sorted(
        rows,
        key=lambda row: pr.ranking_key(
            {"ratio": row.ratio}, ("ratio",), pr.tie_break(day, row.instrument_id)
        ),
    )


def percentile(values: list[int], share: float) -> int | None:
    """The smallest value x with at least ``share`` of the values ≤ x."""

    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(share * len(ordered)), 1) - 1]


def count_summary(by_year: dict[str, list[int]]) -> dict[str, Any]:
    """第 7 點 (決定 7471137860 第 1 點): each year's p10／p50／p90 of the
    eligible names in the population and the share of days with ≤ N."""

    top = HYPOTHESES["AX1"]["top"]
    out = {}
    every: list[int] = []
    for year, values in sorted(by_year.items()):
        every += values
        out[year] = {
            "days": len(values),
            **{f"p{round(q * 100)}": percentile(values, q) for q in PERCENTILES},
            "at_most_n": sum(v <= top for v in values) / len(values)
            if values
            else None,
        }
    out["all"] = {
        "days": len(every),
        **{f"p{round(q * 100)}": percentile(every, q) for q in PERCENTILES},
        "at_most_n": sum(v <= top for v in every) / len(every) if every else None,
    }
    return out


@dataclass
class Plan:
    picks: dict[int, list[int]] = field(default_factory=dict)
    population: dict[int, list[int]] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    years: dict[str, Any] = field(default_factory=dict)  # 第 7 點 by R's year
    days: dict[str, Any] = field(default_factory=dict)  # by T's year
    counts: dict[str, list[int]] = field(default_factory=dict)  # by T's year
    signal_days: int = 0
    list_days: int = 0
    fill_days: int = 0
    overlap: dict[str, dict[str, list[float]]] = field(
        default_factory=lambda: {A1: {}, AR2: {}}
    )
    apart: dict[str, int] = field(
        default_factory=lambda: {"before_a1": 0, "a1_empty": 0, "ar2_empty": 0}
    )
    flagged: dict[str, int] = field(
        default_factory=lambda: {"null": 0, "code_reuse": 0}
    )
    planned_halts: dict[str, Any] = field(default_factory=dict)


def _year(table: dict[str, Any], key: str) -> Counter:
    return table.setdefault(key, Counter())


def ar2_held(picks: dict[int, list[int]], at: int, hold: int) -> set[int]:
    """AR2's names held on session ``at``: those bought on s with
    s ≤ at ≤ s + hold − 1 (``picks`` by the buy session)."""

    out: set[int] = set()
    for s in range(at - hold + 1, at + 1):
        out.update(picks.get(s, ()))
    return out


# --- #1339 決定 7472004318: held through a reduction (listed, not hashed) -------


def halts_by_instrument(reductions: list[Halt]) -> dict[int, list[Halt]]:
    """Every ``trading_halts`` row (any reason) by instrument, by halt_start."""

    out: dict[int, list[Halt]] = defaultdict(list)
    for row in reductions:
        if row.instrument_id is not None:
            out[row.instrument_id].append(row)
    for rows in out.values():
        rows.sort(key=lambda row: (row.halt_start, row.halt_id))
    return dict(out)


def sale_session(ctx: Context, instrument_id: int, due: int, last: int) -> int:
    """``simulate``'s sale: the due session, delayed to the first session
    with a tradable bar not locked down; the segment's last when unsold."""

    for s in range(due, last + 1):
        q = ctx.quote(instrument_id, s)
        if q is not None and q.tradable and not q.locked_down:
            return s
    return last


def met_stops(
    ctx: Context,
    rows: list[Halt],
    instrument_id: int,
    bought: int,
    hold: int,
    last: int,
) -> list[Halt]:
    """The stops whose halt_start falls in the holding: the buy session to
    the sale session (delays in, the segment's last when unsold)."""

    sessions = ctx.panel.sessions
    begin = sessions[bought]
    # a stop has no bar: the sale is delayed past it, so look at the latest
    # possible stop first and only then find the sale
    near = [row for row in rows if row.halt_start >= begin]
    if not near:
        return []
    due = bought + hold - 1
    end = sessions[last if due > last else sale_session(ctx, instrument_id, due, last)]
    return [row for row in near if row.halt_start <= end]


# |what is left| up to this is the factor's rounding, not a jump
LEFT_TOLERANCE = 1e-9


def left_in_panel(panel: Any, row: Halt) -> tuple[float | None, str | None]:
    """#1343: the jump stop ``row`` leaves in the adjusted prices, the
    reference × the scale of the first bar on or after R ÷ (the close before
    × the scale of the last bar before halt_start) − 1: 0 (to
    ``LEFT_TOLERANCE``) with the stop's factor, the official jump without
    it.  The reason beside it: None when nothing is left, ``no_factor``
    when something is (no factor, or another action between the two bars);
    (None, ``no_reference``／``no_bar_before``／``no_bar_after``) when it
    cannot be read (no official prices; no bar before the stop; R after the
    last bar read, so no jump in the panel)."""

    if row.fake is None:
        return None, "no_reference"
    item = getattr(panel, "series", {}).get(row.instrument_id)
    if item is None:
        return None, "no_bar_before"
    before = bisect_left(item.dates, row.halt_start) - 1
    if before < 0:
        return None, "no_bar_before"
    after = bisect_left(item.dates, row.resume)
    if after >= len(item.dates):
        return None, "no_bar_after"
    left = row.reference * item.scale[after] / (row.pre * item.scale[before]) - 1.0
    return left, (None if abs(left) <= LEFT_TOLERANCE else "no_factor")


HELD_REASONS = ("退還股款", "現金減資", "彌補虧損")
PAR_VALUE_GROUP = "變更面額"


def held_reason(detail: str | None) -> str:
    """The reason column of the stops held through: the capital reduction
    reasons as stated, every par value change (「變更面額」 on TWSE, 「變更面額
    X→Y 元」 on TPEx, #1349) as 「變更面額」, the rest 「其他」."""

    if detail in HELD_REASONS:
        return detail
    if detail and detail.startswith(PAR_VALUE_GROUP):
        return PAR_VALUE_GROUP
    return "其他"


@dataclass
class HeldTally:
    """The positions held through a stop by halt_start's year and reason:
    the count, the official jumps (reference ÷ close before − 1), what is
    left of them in the adjusted panel (``left_in_panel``, #1343) and the
    weighted sums of both (each position's share of the starting equity):
    ``daily`` from what is left, ``daily_unadjusted`` from the official
    jumps (the panel before #1343)."""

    rows: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    weighted: float = 0.0
    weighted_fake: float = 0.0
    positions: int = 0

    def add(self, row: Halt, weight: float, left: float | None = None) -> None:
        reason = held_reason(row.reason_detail)
        cell = self.rows.setdefault(
            (str(row.halt_start.year), reason),
            {"count": 0, "fakes": [], "lefts": []},
        )
        cell["count"] += 1
        fake = row.fake
        if fake is not None:
            cell["fakes"].append(fake)
            self.weighted_fake += weight * fake
        if left is not None:
            cell["lefts"].append(left)
            self.weighted += weight * left

    def summary(self, days: int) -> dict[str, Any]:
        table = {}
        every: list[float] = []
        lefts: list[float] = []
        count = 0
        for (year, reason), cell in sorted(self.rows.items()):
            fakes = cell["fakes"]
            every += fakes
            lefts += cell["lefts"]
            count += cell["count"]
            table.setdefault(year, {})[reason] = {
                "count": cell["count"],
                "priced": len(fakes),
                "p50": statistics.median(fakes) if fakes else None,
                "max": max(fakes) if fakes else None,
                "left_priced": len(cell["lefts"]),
                "left_nonzero": _nonzero(cell["lefts"]),
            }
        return {
            "years": table,
            "count": count,
            "priced": len(every),
            "p50": statistics.median(every) if every else None,
            "max": max(every) if every else None,
            "left_priced": len(lefts),
            "left_nonzero": _nonzero(lefts),
            "left_max": max(lefts, key=abs) if lefts else None,
            "positions": self.positions,
            "days": days,
            "daily": self.weighted / days if days else None,
            "daily_unadjusted": self.weighted_fake / days if days else None,
        }


def _nonzero(values: list[float]) -> int:
    return sum(abs(value) > LEFT_TOLERANCE for value in values)


def plan_ax1(
    ctx: Context,
    spec: dict[str, Any],
    first: int,
    last: int,
    keep_rows: bool = True,
    listed: bool = True,
) -> Plan:
    """AX1 第 3～6 點 on the signal dates ``first − 1`` .. ``last − 1``: the
    eligible names of T's population, the first 10 by the ratio; the
    population every signal date; the listed parts.  The positions held
    through a stop (決定 7472004318) only with ``listed`` (``--coverage-only``
    alone writes them, #1343 範圍第 4 項第 2 點)."""

    panel = ctx.panel
    sessions = panel.sessions
    out = Plan()
    top, hold = spec["top"], spec["hold"]
    t0 = time.perf_counter()
    rows = [row for row in ctx.reductions if row.cash]
    rows.sort(key=lambda row: (row.resume, row.halt_id))
    resumes = [row.resume for row in rows]
    ranges = code_reuse_ranges()
    ctx.seconds["reductions"] += time.perf_counter() - t0
    # 第 7 點 by R's year: the rows resumed from the first signal date to the last
    lo_day, hi_day = sessions[first - 1], sessions[last - 1]
    on_day: dict[date, list[Halt]] = defaultdict(list)
    for row in rows:
        if not lo_day <= row.resume <= hi_day:
            continue
        year = _year(out.years, str(row.resume.year))
        year["resumes"] += 1
        if row.instrument_id is None:
            year["null"] += 1
            continue
        year["missing"] += row.new_shares is None
        delisted = ctx.statuses.get(row.instrument_id) == DELISTED_STATUS
        year["delisted"] += delisted
        on_day[row.resume].append(row)
    t0 = time.perf_counter()
    ar2 = r33.HYPOTHESES[AR2]
    ar2_picks = plan_ar2(ctx, ar2, max(first - ar2["hold"], 1), last).picks
    ctx.seconds["ar2"] += time.perf_counter() - t0
    days = a1_days(sessions)
    out.signal_days = last - first + 1
    stops = halts_by_instrument(ctx.reductions)
    held = {"AX1": HeldTally(), POPULATION: HeldTally()}
    lefts: dict[int, tuple[float | None, str | None]] = {}
    left_rows: dict[int, dict[str, Any]] = {}

    def left_of(row: Halt) -> float | None:
        if row.halt_id not in lefts:
            lefts[row.halt_id] = left_in_panel(panel, row)
            left, why = lefts[row.halt_id]
            if why is not None:
                exchange, symbol, _ = panel.symbols.get(row.instrument_id, ("", "", ""))
                left_rows[row.halt_id] = {
                    "halt_id": row.halt_id,
                    "exchange": exchange,
                    "symbol": symbol,
                    "halt_start": row.halt_start.isoformat(),
                    "resume_date": row.resume.isoformat(),
                    "reason_detail": row.reason_detail,
                    "fake": row.fake,
                    "left": left,
                    "why": why,
                }
        return lefts[row.halt_id][0]

    nulls: set[int] = set()
    examples: list[dict[str, Any]] = []
    for at in range(first - 1, last):
        day = sessions[at]
        key = str(day.year)
        year = _year(out.days, key)
        t0 = time.perf_counter()
        members = [
            item.instrument_id for item, _k in lib.universe(panel, day, MIN_LOTS)
        ]
        inside = set(members)
        for row in on_day.get(day, ()):
            if row.instrument_id in inside:
                resumed = _year(out.years, str(day.year))
                resumed["members"] += 1
                resumed["members_delisted"] += (
                    ctx.statuses.get(row.instrument_id) == DELISTED_STATUS
                )
        found = window_rows(rows, resumes, sessions, at)
        nulls.update(row.halt_id for row in found if row.instrument_id is None)
        mine = latest(found)
        year["window"] += len(mine)
        valued = [row for row in mine.values() if row.new_shares is not None]
        year["missing"] += len(mine) - len(valued)
        eligible = [row for row in valued if row.instrument_id in inside]
        year["outside"] += len(valued) - len(eligible)
        year["eligible"] += len(eligible)
        out.counts.setdefault(key, []).append(len(eligible))
        chosen = ranked(day, eligible)[:top]
        year["listed"] += len(chosen)
        ctx.seconds["names"] += time.perf_counter() - t0
        out.population[at + 1] = members
        if listed and at + 1 <= last and members:
            t0 = time.perf_counter()
            weight = 1.0 / (hold * len(members))
            for iid in members:
                rows_ = stops.get(iid)
                if not rows_ or not _fillable(ctx, [iid], at + 1, last):
                    continue
                for row in met_stops(ctx, rows_, iid, at + 1, hold, last):
                    held[POPULATION].add(row, weight, left_of(row))
                    held[POPULATION].positions += 1
            ctx.seconds["held_population"] += time.perf_counter() - t0
        if not chosen:
            continue
        names = [row.instrument_id for row in chosen]
        out.list_days += 1
        year["list_days"] += 1
        filled = _fillable(ctx, names, at + 1, last)
        year["filled"] += len(filled)
        year["fill_days"] += bool(filled)
        out.fill_days += bool(filled)
        out.flagged["code_reuse"] += sum(
            _reused(ctx, ranges, iid, day) for iid in names
        )
        # 決定 7472004318: AX1's filled names held through a stop
        for iid in filled if listed else ():
            for row in met_stops(ctx, stops.get(iid, []), iid, at + 1, hold, last):
                left = left_of(row)
                held["AX1"].add(row, 1.0 / (hold * top), left)
                held["AX1"].positions += 1
                exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
                examples.append(
                    {
                        "signal_date": day.isoformat(),
                        "exchange": exchange,
                        "symbol": symbol,
                        "halt_start": row.halt_start.isoformat(),
                        "resume_date": row.resume.isoformat(),
                        "reason_detail": row.reason_detail,
                        "fake": row.fake,
                        "left": left,
                        "why": lefts[row.halt_id][1],
                    }
                )
        t0 = time.perf_counter()
        a1_day, a1 = a1_list(ctx, at, days)
        ctx.seconds["a1_list"] += time.perf_counter() - t0
        if a1_day is None:
            out.apart["before_a1"] += 1
        else:
            share = overlap_share(names, a1)
            if share is None:
                out.apart["a1_empty"] += 1
            else:
                out.overlap[A1].setdefault(key, []).append(share)
        share = overlap_share(names, ar2_held(ar2_picks, at, ar2["hold"]))
        if share is None:
            out.apart["ar2_empty"] += 1
        else:
            out.overlap[AR2].setdefault(key, []).append(share)
        if not keep_rows:
            continue
        out.picks[at + 1] = names
        for place, row in enumerate(chosen, 1):
            exchange, symbol, _ = panel.symbols.get(row.instrument_id, ("", "", ""))
            out.rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": place,
                    "exchange": exchange,
                    "symbol": symbol,
                    "resume_date": row.resume.isoformat(),
                    "halt_start": row.halt_start.isoformat(),
                    "new_shares_per_thousand": row.new_shares,
                    "ratio": row.ratio,
                    "eligible": len(eligible),
                    "tie": pr.tie_break(day, row.instrument_id)[:12],
                }
            )
    if not keep_rows:
        out.population = {}
    out.flagged["null"] = len(nulls)
    if listed:
        out.planned_halts = {
            **{key: tally.summary(out.signal_days) for key, tally in held.items()},
            "examples": examples,
            "left": [left_rows[key] for key in sorted(left_rows)],
        }
    out.years = {year: dict(row) for year, row in sorted(out.years.items())}
    out.days = {year: dict(row) for year, row in sorted(out.days.items())}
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
    """(the hypothesis, the population): the first N, 1/N of T's account
    each; the population every signal date, 1/n each; K = hold."""

    spec = HYPOTHESES[name]
    mine = pr.simulate(planned.picks, ctx.quote, first, last, spec["hold"], spec["top"])
    population = pr.simulate(
        planned.population, ctx.quote, first, last, spec["hold"], None
    )
    return mine, population


def _overlaps(planned: Plan) -> dict[str, Any]:
    return {name: overlap_summary(planned.overlap[name]) for name in (A1, AR2)} | {
        "apart": planned.apart
    }


def run_portfolio(
    ctx: Context,
    db: Path,
    name: str,
    segment: str,
    coverage_only: bool = False,
    min_t: float = MIN_T,
) -> dict[str, Any]:
    """AX1 on one segment: its numbers, verdict and private parts."""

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
    planned = plan_ax1(
        ctx, spec, first, last, keep_rows=not coverage_only, listed=coverage_only
    )
    result["window"]["signal_days"] = planned.signal_days
    result["window"]["list_days"] = planned.list_days
    result["years"] = planned.years
    result["days"] = planned.days
    result["counts"] = count_summary(planned.counts)
    result["flagged"] = planned.flagged
    result["overlap"] = _overlaps(planned)
    result["seconds"] = {"plan": time.monotonic() - started, **ctx.seconds}
    if coverage_only:
        result["fill_days"] = planned.fill_days
        result["planned_halts"] = planned.planned_halts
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
    held = held_parts(ctx, mine.positions, last)
    result["held"] = {key: held.get(key, 0) for key in ("bought", "halted", "delayed")}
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


def year_lines(years: dict[str, Any]) -> list[str]:
    """第 7 點: the cash refund reductions by R's year."""

    head = ["年", "恢復買賣", "`instrument_id` 是 NULL", "比例留空", "R 日在母體內",
            "之後下市", "R 日在母體內且之後下市"]  # fmt: skip
    keys = ("resumes", "null", "missing", "members", "delisted", "members_delisted")
    lines = [
        "| " + " | ".join(head) + " |",
        "| --- | " + " | ".join("---:" for _ in keys) + " |",
    ]
    total = Counter()
    for year, row in sorted(years.items()):
        total.update(row)
        lines.append(
            f"| {year} | " + " | ".join(f"{row.get(k, 0):,}" for k in keys) + " |"
        )
    lines.append("| 全段 | " + " | ".join(f"{total.get(k, 0):,}" for k in keys) + " |")
    return lines


def day_lines(days: dict[str, Any], counts: dict[str, Any]) -> list[str]:
    """The names by T's year and 第 7 點's daily counts."""

    head = ["年", "訊號日", "窗口內的檔次", "比例留空", "不在母體", "合格且在母體內",
            "進名單", "有名單的日", "有成交的檔次", "有成交的日", "p10", "p50", "p90",
            "10 檔以下的天數比例"]  # fmt: skip
    keys = ("window", "missing", "outside", "eligible", "listed", "list_days",
            "filled", "fill_days")  # fmt: skip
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


def apart_line(apart: dict[str, int]) -> str:
    return (
        f"不計入比例的有名單日：2014-05-15 以前（沒有 A1 名單）{apart.get('before_a1', 0):,} 日、"
        f"A1 名單是空的 {apart.get('a1_empty', 0):,} 日、AR2 沒有持有中的名單 "
        f"{apart.get('ar2_empty', 0):,} 日。"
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
    held = result.get("held")
    if held is not None:
        lines += [
            f"## 持有期間的停止買賣（{name} 第 7 點、限制 ③）",
            "",
            OVERLAP_NOTE["halts"] + "。",
            "",
            f"買到的部位 {held.get('bought', 0):,} 筆：碰到 `trading_halts` "
            f"{held.get('halted', 0):,} 檔次，其中賣出被順延 {held.get('delayed', 0):,} 筆。",
            "",
        ]
    overlap = result.get("overlap")
    if overlap:
        lines += _yearly_lines(
            f"## 和 A1 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["AX1_A1"],
            overlap[A1],
            lambda v: _pct(v, 1),
        )
        lines += _yearly_lines(
            f"## 和 AR2 的重疊（{name} 第 7 點）",
            OVERLAP_NOTE["AX1_AR2"],
            overlap[AR2],
            lambda v: _pct(v, 1),
        )
        lines += [apart_line(overlap["apart"]), ""]
    if result.get("days"):
        lines += [
            f"## 每天合格的檔數（{name} 第 7 點、限制 ⑤，只列出、不判定）",
            "",
            OVERLAP_NOTE["counts"] + "。",
            "",
            *day_lines(result["days"], result["counts"]),
            "",
        ]
    if result.get("years"):
        lines += [
            f"## 依年的現金減資恢復買賣（{name} 第 7 點，只列出、不判定）",
            "",
            OVERLAP_NOTE["years"] + "。",
            "",
            *year_lines(result["years"]),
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
        row["overlap"] = {
            name: {k: overlap[name][k] for k in ("days", "mean")} for name in (A1, AR2)
        }
    if result.get("held") is not None:
        row["held"] = result["held"]
    if result.get("counts") is not None:
        row["at_most_n"] = result["counts"]["all"]["at_most_n"]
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
        OVERLAP_NOTE["AX1_survivor"],
        f"- 登記 commit `{REGISTRATION_COMMIT}`（docs/spec/evidence.md「第三十七輪：AX1」）：{DECISION}",
        f"- 定義雜湊 `{report['definitions_sha256']}`",
        f"- 比較次數：本輪 {report['round_size']} 個、累計 {report['cumulative']} 個；另列："
        + "；".join(OTHER_COMPARISONS),
        _threshold_line(segment, report["min_t"]),
        "- 引擎：AX1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝10、K＝20）；"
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
        held = row.get("held")
        if held:
            listed.append(
                f"- {name} 持有期間碰到 `trading_halts` {held.get('halted', 0):,} 檔次"
                f"（順延 {held.get('delayed', 0):,} 筆）"
            )
        if row.get("at_most_n") is not None:
            listed.append(
                f"- {name} 合格且在母體內只有 10 檔以下的天數比例 {_pct(row['at_most_n'], 1)}"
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
    "- 只數列、名單、日期與成交；不跑模擬、不算報酬",
    f"- AX1：{DEGENERATE['AX1']}",
    "- 依年的現金減資恢復買賣（第 7 點）：" + OVERLAP_NOTE["years"],
    "- 每天合格的檔數（第 7 點、限制 ⑤）：" + OVERLAP_NOTE["counts"],
    "- 「有成交」是 T+1 那根日線買得到（有日線、沒停牌、開盤與收盤有值、不是漲停鎖死），和 "
    "`portfolio_research.simulate` 同一個判法，不讀報酬",
    "- 持有中碰上減資或面額變更停止買賣（限制 ③，#1339 決定 7472004318）："
    + OVERLAP_NOTE["held"],
    "- 重疊比例：" + OVERLAP_NOTE["AX1_A1"] + "；" + OVERLAP_NOTE["AX1_AR2"],
)


WHY = {
    "no_factor": "還原後仍有跳動（沒有因子，或兩根日線之間另有除權息）",
    "no_reference": "讀不到官方參考價或停止買賣前收盤",
    "no_bar_before": "停止買賣前沒有日線",
    "no_bar_after": "恢復買賣在讀到的最後一根日線之後（跳動不在 panel 裡）",
}


def held_lines(halted: dict[str, Any]) -> list[str]:
    lines = [
        "| 組合 | 年 | 原因 | 檔次 | 有參考價 | 官方假跳動 p50 | 最大 | 讀得到殘留 | 殘留 ≠ 0 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    left, unadjusted = [], []
    for key, label in (("AX1", "AX1"), (POPULATION, "基準（母體）")):
        part = halted.get(key) or {}
        for year, reasons in (part.get("years") or {}).items():
            for reason, cell in reasons.items():
                lines.append(
                    f"| {label} | {year} | {reason} | {cell['count']:,} | {cell['priced']:,} "
                    f"| {_pct(cell['p50'], 1)} | {_pct(cell['max'], 1)} "
                    f"| {cell.get('left_priced', 0):,} | {cell.get('left_nonzero', 0):,} |"
                )
        lines.append(
            f"| {label} | 全段 | — | {part.get('count', 0):,} | {part.get('priced', 0):,} "
            f"| {_pct(part.get('p50'), 1)} | {_pct(part.get('max'), 1)} "
            f"| {part.get('left_priced', 0):,} | {part.get('left_nonzero', 0):,} |"
        )
        left.append(f"{label} 日均約多出 {_pct(part.get('daily'), 4)}")
        unadjusted.append(f"{label} {_pct(part.get('daily_unadjusted'), 4)}")

    def diff(key: str) -> float | None:
        values = [(halted.get(k) or {}).get(key) for k in ("AX1", POPULATION)]
        return None if None in values else values[0] - values[1]

    return [
        *lines,
        "",
        "對整體的影響（還原後殘留，#1343）："
        + "、".join(left)
        + f"；AX1 減基準 {_pct(diff('daily'), 4)}。",
        "不還原時（第 1 版的口徑，官方假跳動）："
        + "、".join(unadjusted)
        + f"；AX1 減基準 {_pct(diff('daily_unadjusted'), 4)}。",
    ]


def left_lines(halted: dict[str, Any]) -> list[str]:
    """The stops held through (AX1 or the population) that leave a jump or
    whose jump cannot be read, with the reason."""

    rows = halted.get("left") or []
    if not rows:
        return ["殘留的列：沒有。"]
    return [
        "殘留的列（AX1 或基準持有中碰上、還原後仍有跳動或讀不到的）：",
        "",
        "| `trading_halts.id` | 代號 | `halt_start` | `resume_date` | 原因 | 官方假跳動 | 殘留 | 原因 |",
        "| ---: | --- | --- | --- | --- | ---: | ---: | --- |",
        *(
            f"| {r['halt_id']} | {r['exchange']} {r['symbol']} | {r['halt_start']} "
            f"| {r['resume_date']} | {r['reason_detail'] or '—'} | {_pct(r['fake'], 1)} "
            f"| {_pct(r['left'], 1)} | {WHY[r['why']]} |"
            for r in rows
        ),
    ]


def reduction_summary(market: pr.Market) -> dict[str, Any]:
    """#1343: the stops read for the adjustment, those without a factor
    listed (``Market.reductions``)."""

    rows = market.reductions or []
    skipped = []
    for row in rows:
        if row.factor is not None and row.instrument_id is not None:
            continue
        exchange, symbol, _ = market.panel.symbols.get(
            row.instrument_id, (row.exchange, "", "")
        )
        skipped.append(
            {
                "halt_id": row.halt_id,
                "exchange": exchange,
                "symbol": symbol,
                "halt_start": row.halt_start.isoformat(),
                "resume_date": row.resume.isoformat(),
                "reason_detail": row.reason_detail,
                "why": "no_instrument" if row.instrument_id is None else "no_reference",
            }
        )
    return {"read": len(rows), "applied": len(rows) - len(skipped), "skipped": skipped}


def reduction_lines(summary: dict[str, Any]) -> list[str]:
    skipped = summary.get("skipped") or []
    lines = [
        f"讀到 {summary.get('read', 0):,} 列（`resume_date` 在讀取範圍內），"
        f"給因子 {summary.get('applied', 0):,} 列、沒有給因子的列 {len(skipped):,} 列。",
    ]
    if skipped:
        lines += [
            "",
            "| `trading_halts.id` | 代號 | `halt_start` | `resume_date` | 原因 | 原因 |",
            "| ---: | --- | --- | --- | --- | --- |",
            *(
                f"| {r['halt_id']} | {r['exchange']} {r['symbol']} | {r['halt_start']} "
                f"| {r['resume_date']} | {r['reason_detail'] or '—'} "
                f"| {'`instrument_id` 是 NULL' if r['why'] == 'no_instrument' else '讀不到官方參考價或停止買賣前收盤'} |"
                for r in skipped
            ),
        ]
    return lines


def coverage_markdown(body: dict[str, Any]) -> str:
    load_seconds = body.get("load_seconds_parts", {})
    tables = body.get("tables", {})
    lines = [
        f"# 新策略探索 第 {body['round']} 輪 AX1 資料覆蓋（探索段，不含報酬）",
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
        f"{load_seconds.get('a1', 0):.0f} 秒、減資與減資條件 "
        f"{load_seconds.get('reductions', 0):.1f} 秒），"
        f"峰值記憶體 {lib.num(body.get('peak_memory_gb'), 2)} GB，"
        f"日線 {body.get('bars', 0):,} 根",
        *COVERAGE_NOTES,
        "",
        "## 還原的減資停止買賣（#1343；第 3 版起含面額變更，#1349）",
        "",
        "panel 以 `portfolio_research.load_market(capital_reduction=True)` 讀："
        "`reason` 是減資或面額變更（`REDUCTION_REASONS`）的每列 `trading_halts`，"
        "因子＝官方恢復買賣參考價 ÷ 停止買賣前收盤，乘在 `halt_start` 以前的日線上；"
        "讀不到參考價的不給因子、列在下面（沒有給因子的列）。",
        "",
        *reduction_lines(body.get("reductions") or {}),
        "",
        "## 耗時",
        "",
        *seconds_lines(body),
        "",
        "`names` 是窗口、母體與排序（含 T+1 能不能買）的時間，`reductions` 是整理減資列，"
        "`ar2` 是 AR2 的名單（`round33_research.plan_ar2`，含它的 A1 名單），`a1_list` 是 A1 的名單"
        "（`a1_members`、`a1_order` 是它的母體與排序，算在 `a1_list` 裡）。",
        "",
    ]
    for name, row in body["hypotheses"].items():
        window = row["window"] or {}
        counts = row["counts"]
        zero = [
            year
            for year, values in sorted(counts.items())
            if year != "all" and values.get("p50") == 0
        ]
        flagged = row.get("flagged", {})
        halted = row.get("planned_halts", {})
        examples = halted.get("examples", [])
        lines += [
            f"## {name}（訊號日 {window.get('first_signal', '—')} 起，{window.get('days', 0)} 日）",
            "",
            "探索段前先提問的情況（#1339 範圍第 5 項）：",
            "",
            "- 合格且在母體內的檔數 p50 是 0 的年："
            + ("、".join(zero) if zero else "沒有"),
            f"- 名單裡 `instrument_id` 是 NULL 的列 {flagged.get('null', 0):,}、代號重用的列 "
            f"{flagged.get('code_reuse', 0):,}（應為 0）",
            "- 限制 ③（還原價怎麼處理持有中的減資）：見 PR 與 evidence.md「第 2 步的工具」的確認",
            "",
            f"有名單的訊號日 {window.get('list_days', 0):,}、有成交的訊號日 {row.get('fill_days', 0):,}。",
            "",
            "每天合格的檔數（依 T 的年）：",
            "",
            *day_lines(row["days"], counts),
            "",
            "依年的現金減資恢復買賣（依 R 的年）：",
            "",
            *year_lines(row["years"]),
            "",
            "持有中碰上減資或面額變更停止買賣（#1339 決定 7472004318，只列出、不判定、不進雜湊）："
            + OVERLAP_NOTE["held"],
            "",
            *held_lines(halted),
            "",
            *left_lines(halted),
            "",
        ]
        if examples:
            lines += [
                "AX1 的每一筆：",
                "",
                "| T | 代號 | `halt_start` | `resume_date` | 原因 | 官方假跳動 | 還原後殘留 |",
                "| --- | --- | --- | --- | --- | ---: | ---: |",
                *(
                    f"| {e['signal_date']} | {e['exchange']} {e['symbol']} | {e['halt_start']} "
                    f"| {e['resume_date']} | {e['reason_detail'] or '—'} | {_pct(e['fake'], 1)} "
                    f"| {_pct(e.get('left'), 1)} |"
                    for e in examples
                ),
                "",
            ]
        overlap = row["overlap"]
        lines += [
            "重疊比例（只列出）："
            f"A1 平均 {_pct(overlap[A1]['mean'], 1)}（{overlap[A1]['days']:,} 日）、"
            f"AR2 平均 {_pct(overlap[AR2]['mean'], 1)}（{overlap[AR2]['days']:,} 日）。"
            + apart_line(overlap["apart"]),
            "",
        ]
    lines += [
        "探索段某一年合格且在母體內的檔數 p50 是 0、名單裡有 `instrument_id` 是 NULL 或代號重用的列，"
        "或限制 ③ 確認處理不了時，先在工具單提問、不跑探索段。",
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
        hypotheses[name] = {
            key: result.get(key)
            for key in (
                "window",
                "years",
                "days",
                "counts",
                "flagged",
                "overlap",
                "fill_days",
                "planned_halts",
                "seconds",
            )  # fmt: skip
        }
        progress(f"{name} coverage ({result['seconds'].get('plan', 0.0):.1f}s)")
    body = {
        **public(header),
        "coverage_only": True,
        "tables": ctx.tables,
        "hypotheses": hypotheses,
        "load_seconds": loaded,
        "load_seconds_parts": ctx.load_seconds,
        "elapsed_seconds": time.monotonic() - started,
        "peak_memory_gb": _peak_memory_gb(),
        "bars": sum(len(item.dates) for item in ctx.panel.series.values()),
        "reductions": reduction_summary(ctx.market),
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
    """The exploration and the validation need ``trading_halts`` and
    ``capital_reduction_terms`` (without them there is no name) and
    ``corporate_decisions`` (AR2's events, 第 7 點)."""

    return [
        f"{db} has no {name} table: run the exploration after its data is in "
        "(docs/spec/evidence.md 第三十七輪「需要的資料」)"
        for name in (HALT_TABLE, TERMS_TABLE, r33.DECISION_TABLE)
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
        help="exploration only: counts of rows, names, dates and fills and "
        "the time of the parts, no return",
    )
    parser.add_argument(
        "--hypotheses",
        help="exploration (required, not with --coverage-only): AX1; each runs "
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
