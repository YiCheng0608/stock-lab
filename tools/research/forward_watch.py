"""The frozen forward entries of the forward-watch objects (#868).

docs/spec/evidence.md 前瞻監測與下架: every object (a hypothesis whose
validation was ``前瞻觀察``, or a strategy in the product) is followed from its
registration day on the data no one used to choose it, each month in the same
report as H1 (#699).  The first object is X4 (#867's validation, comment
7033243199); the second H2, explore_research's X2, which passed its
validation (#864 comment 7043710015, kind ``通過驗證`` until the user decides
on the product, #875); the third H2 again, in the product from 2026-11-21
(key ``H2-product``, kind ``已進產品``, #902; the old row stays and runs on,
and the reports name both H2); the fourth round 10's F2
(round10_research 第 1 版, #944 validation 7072993427, kind ``前瞻觀察`` from
2026-11-22, #949); the fifth round 15's P2 (round15_research 第 1 版, #986
validation 7097870215, kind ``前瞻觀察`` from 2026-11-23, #990); the sixth
round 17's A1 (round17_research 第 1 版, #1011 validation 7113410582, kind
``前瞻觀察`` from 2026-11-24, #1013); the seventh X4 again, on the today
page from 2026-11-24 (key ``X4-product``, kind ``已進產品``, #1019; the old
row stays and runs on, and the reports name both X4).  Nothing here is a
command-line option: ``WATCHES`` holds each object's frozen entry, its definition is the one its own tool ran (imported,
not copied, and refused when that tool's ``definitions_sha256`` is not the
frozen one), and the golden test of its output fails on any change.

The engine, the costs and the excess are those of 前瞻驗證 H1's ``--window
forward``: signal dates T from the first session on or after ``since`` to the
session before the cutoff, T+1's open to the K-th session's close
(``portfolio_research.simulate``), the benchmark the same engine over the
day's whole population (``evidence_lib.universe``), TAIEX only listed.  The
bars before ``since`` are read for the features only, as far back as the
source tool reads a later segment: ``WARMUP_CALENDAR_DAYS`` for
explore_research, the copy from ``LOAD_FROM`` for round10_research (F2's
``vol_720`` needs 721 bars), round15_research and round17_research.

P2 and A1 trade on event days (``round14_research.quarter_events``, the four
statutory deadlines) on X7's one account (``explore_research.simulate_events``,
held to the next event day), not on every session: its signal dates are the
event days from the first session on or after ``since`` to the session before
the cutoff (an event day before ``since`` is not bought, its list is not put
in front), the equity starts the session after the first of them, and until
there is one the report says ``樣本不足（起日後還沒有事件日）`` and the next
statutory deadline.  Their reference populations (P2 第 7 點, A1 第 8 點)
are listed, not judged.  The verdict is
``portfolio_research.forward_judge`` on every session to the cutoff with
``min_days`` 60: before 60 sessions it is ``樣本不足`` and the numbers are no
verdict.  What follows a verdict is the kind's (``KIND_NOTES``): only a
strategy in the product is proposed for delisting on ``輸給基準``.

The eighth object is a combination, C1 (#1316, 決定 7451814057): H2, X4, F2,
P2 and A1 in equal weights, kind ``前瞻觀察（組合）``, from 2026-12-07.  Its
row's source is this tool (``COMBOS``, its own ``definitions_sha256`` over
the rule and the five components' frozen entries, read from ``WATCHES``);
each component runs as its own row does (its engine, its own ``since``, the
combination's cutoff) and the combination is ``combine``: each session from
the start, the weighted mean of the components' daily returns, a component
before its own first buy at 0 on both sides (cash), the benchmark the same
mean of the components' population returns.  It is judged as the others,
and lists the components' pairwise excess correlations, drawdowns and
longest days under water.

The ninth object is round 59's BZ1 (round59_research 第 1 版, #1607
validation 7875307883, kind ``前瞻觀察`` from 2026-12-20, #1685): an
ordering of #1604's rebuilt candidate pool, not of the whole market.  Its
engine (``round59_pool``) reads the copy as that tool reads a later segment
(``LOAD_DAYS`` before the start, the revenues and EPS, the capital reduction
stops), rebuilds each signal date's pool (``backtest_baseline.rebuild_day``)
and orders it with the tool's own ``orderings``; its top 5 and the same pool,
all of it (the registered benchmark, so the verdict's population), run in
``simulate`` at K 20 with the tool's delisting exits.

The tenth object is round 60's CC3 (round60_research 第 1 版, #1703
validation 7892795012, kind ``前瞻觀察`` from 2026-12-21, #1705): the same
rebuilt candidate pool with the names meeting its trend condition (close >
MA20 > MA60, MA20 rising over 5 sessions) first, then the pool's order.  Its
engine (``round60_pool``) reads the copy as that tool reads a later segment
(``LOAD_DAYS`` before the start, the capital reduction stops, no member
table: CC3 needs none), rebuilds each signal date's pool, takes the tool's
own ``trend_ids`` and ``ordered``, and runs its top 5 and the same pool, all
of it, in ``simulate`` at K 10.

The row after the three zones (#1712) is REV (first_screen 第 1 版, #2004's
nomination, kind ``前瞻觀察（初篩提名）`` from 2027-01-01, #2007): H2's 20 less
the five lowest monthly revenue growths, H2's ranks 21～25 in their place.  No
validation was run.  Its engine (``screen_swap``) reads and ranks as H2's row,
swaps with first_screen's own ``signal`` and ``exclude``, is judged against
H2's population, and lists REV less H2, H2 run again from REV's start.

The row after it is REVF (revenue_f2_screen 第 1 版, #2029's nomination, same kind,
from 2027-01-03, #2031): REV's condition on F2's 20.  Its engine
(``f2_screen_swap``) reads and ranks as F2's row, takes the screen's own
``leave_out``, and begins (the 60 sessions, REVF less F2) at the first signal date
from the start on with all 25 of F2's ranks.

An object the user ended keeps its row, with the last session it may be valued
at (``ended``) and the decision (``ended_by``): a later cutoff is refused, an
earlier one gives the same files as before it ended, and the monthly review
neither runs nor lists it (``active``).  Two zones of three_zone_preview
have: the short zone, ``TZS``, at 2026-12-24 (#1955) and the trend zone,
``TZT``, at 2026-12-31 (#1995, merged into the swing zone, whose names stay
as they are).

A next object registers its entry in ``WATCHES`` (its source tool, code,
definition hash, since and kind), adds an engine to ``ENGINES`` if its tool's
rule is not one of them, and gets a golden test; the command and the report
stay the same.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import sys
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import forward_statements as fs  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round10_research as r10  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402
import round59_research as r59  # noqa: E402
import round60_research as r60  # noqa: E402
import three_zone_preview as tzp  # noqa: E402

VERSION = 1
DESIGN = "868"
POPULATION = pr.POPULATION
TAIEX = pr.TAIEX
RAW_DIR_NAME = "raw"
MIN_DAYS = (
    60  # 前瞻監測與下架: judged from 60 sessions on (the same M as H1 historical)
)
WARMUP_CALENDAR_DAYS = er.WARMUP_CALENDAR_DAYS
WATCH = "前瞻觀察"
PRODUCT = "已進產品"
PASSED = "通過驗證"  # #875 決定 7044311598: passed, the user not yet decided
COMBO = "前瞻觀察（組合）"  # #1316 決定 7451814057
PREVIEW = "研究預覽"  # #1712 決定 7894941365: the three zones of #1707
SCREENED = "前瞻觀察（初篩提名）"  # #2007: nominated by a screen, no validation run
KIND_NOTES = {
    WATCH: "前瞻觀察的對象：只當紀錄，不判下架，判到「輸給基準」也只記錄；"
    "不改成「通過」；放上頁面另由使用者決定",
    PRODUCT: "已進產品的策略：滿 60 日起每月判一次，判到「輸給基準」由統籌在 #1 提案下架；"
    "其餘判定只列出",
    PASSED: "通過驗證、待使用者決定進不進產品的策略：只當紀錄，不判下架；判到「輸給基準」時由統籌"
    "在 #1 的進產品提案補一則（是事實，不是下架提案），其餘判定只記錄",
    COMBO: "組合的對象：只當紀錄，不判下架，判到「輸給基準」也只記錄；"
    "要不要進產品由使用者決定，不在 #1 提案",
    PREVIEW: "研究預覽（三區早報預覽）：只當紀錄，不判下架；去留使用者已決定：短線區結束，"
    "趨勢區併進波段區、不再單獨列，波段區留在研究預覽"
    "（https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906）",
    SCREENED: "初篩提名的對象：只在探索段初篩過、沒有跑過驗證段，不是通過；只當紀錄，不判下架，"
    "判到「輸給基準」也只記錄；放上頁面另由使用者決定",
}

# The frozen entries (#868).  ``definitions_sha256`` is the source tool's at the
# reports that put the object here; ``since`` its registration day.
WATCHES: dict[str, dict[str, Any]] = {
    "X4": {
        "kind": WATCH,
        "source": "explore_research",
        "source_version": 2,
        "code": "X4",
        "definitions_sha256": (
            "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
        ),
        "since": date(2026, 11, 20),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/867#issuecomment-7033243199"
        ),
    },
    # X2 passed both segments (#864 7041131687, 7043710015) and is H2 (#875):
    # the same frozen definition, followed from the day its validation was
    # written to the ledger.  The user's product decision adds a row, never
    # edits this one (#875 決定 7044311598).
    "H2": {
        "kind": PASSED,
        "source": "explore_research",
        "source_version": 2,
        "code": "X2",
        "definitions_sha256": (
            "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
        ),
        "since": date(2026, 11, 20),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/864#issuecomment-7043710015"
        ),
    },
    # The user put H2 in the product (#1 7044998169); its list went live on
    # 2026-11-21 (v1.2.74, #1 7050216934, #882 7050234452).  The same frozen X2, followed from
    # that day as a product strategy (#902); the key differs from the row above
    # (a dict key is unique), the code in the reports is still H2 (``display``).
    "H2-product": {
        "kind": PRODUCT,
        "source": "explore_research",
        "source_version": 2,
        "code": "X2",
        "definitions_sha256": (
            "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
        ),
        "since": date(2026, 11, 21),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7050216934"
        ),
    },
    # Round 10's F2 was judged 前瞻觀察 on its validation (#944 7072993427,
    # 決定 7073015041): round10_research 第 1 版's definition, followed from
    # the day the validation was written to the ledger (finished_at
    # 2026-11-22T02:33:50Z, #949).
    "F2": {
        "kind": WATCH,
        "source": "round10_research",
        "source_version": 1,
        "code": "F2",
        "definitions_sha256": (
            "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9"
        ),
        "since": date(2026, 11, 22),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/944#issuecomment-7072993427"
        ),
    },
    # Round 15's P2 was judged 前瞻觀察 on its validation (#986 7097870215,
    # 決定 7097039382): round15_research 第 1 版's definition, followed from
    # the day the validation was written to the ledger (finished_at
    # 2026-11-23T10:21:58Z, #990).  Its first event day from then on is
    # 2027-03-31 (2026Q4's deadline); 2026-11-16's (2026Q3) is before the start.
    "P2": {
        "kind": WATCH,
        "source": "round15_research",
        "source_version": 1,
        "code": "P2",
        "definitions_sha256": (
            "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e"
        ),
        "since": date(2026, 11, 23),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/986#issuecomment-7097870215"
        ),
    },
    # Round 17's A1 was judged 前瞻觀察 on its validation (#1011 7113410582):
    # round17_research 第 1 版's definition, followed from the day the
    # validation was written to the ledger: finished_at 2026-11-23T20:39:54Z,
    # 2026-11-24 04:39 in Taipei, the sessions' calendar (#1013).  Its first
    # event day from then on is 2027-03-31 (2026Q4's deadline); 2026-11-16's
    # (2026Q3) is before the start.
    "A1": {
        "kind": WATCH,
        "source": "round17_research",
        "source_version": 1,
        "code": "A1",
        "definitions_sha256": (
            "505666ec2537fdb6b77086ce6b633bd6b58b4a61de8b7aa5f6213ef18d4c95df"
        ),
        "since": date(2026, 11, 24),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1011#issuecomment-7113410582"
        ),
    },
    # The user put X4, still 前瞻觀察, on the today page as 盈餘殖利率前 20 with
    # a way to take it off (#1 7106346106, D5 of 7114503228); its tab went live
    # on 2026-11-24 (#1019).  The same frozen X4, followed from that day as a
    # product strategy, as H2-product; the X4 row above stays, the code in the
    # reports is still X4 (``display``).
    "X4-product": {
        "kind": PRODUCT,
        "source": "explore_research",
        "source_version": 2,
        "code": "X4",
        "definitions_sha256": (
            "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
        ),
        "since": date(2026, 11, 24),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7114503228"
        ),
    },
    # H2, X4, F2, P2 and A1 in equal weights (#1316, registered by 決定
    # 7451814057 on 2026-12-06 before any of its numbers was run): from the
    # first session after that day.  Its definition is ``COMBOS["C1"]`` with
    # the five components' entries above, hashed by ``combo_sha256``.
    "C1": {
        "kind": COMBO,
        "source": "forward_watch",
        "source_version": 1,
        "code": "C1",
        "definitions_sha256": (
            "e0597e28bf5566d571776e0b70c3a0ad67d3feadb5c25455532649ca4e118291"
        ),
        "since": date(2026, 12, 7),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1316#issuecomment-7451814057"
        ),
    },
    # Round 59's BZ1 was judged 前瞻觀察 on its validation (#1607 7875307883):
    # round59_research 第 1 版's definition (the pool, the two scores, top 5,
    # K 20), followed from the day the validation was written to the ledger:
    # finished_at 2026-12-19T21:48:24Z, 2026-12-20 05:48 in Taipei (#1685).
    # Judged against the same pool, all of it, as registered.
    "BZ1": {
        "kind": WATCH,
        "source": "round59_research",
        "source_version": 1,
        "code": "BZ1",
        "definitions_sha256": (
            "7f37e0db23ce5101a15ca47f52aaf8de5096436ac86ab54c1c37c56722cad87e"
        ),
        "since": date(2026, 12, 20),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1607#issuecomment-7875307883"
        ),
    },
    # Round 60's CC3 was judged 前瞻觀察 on its validation (#1703 7892795012):
    # round60_research 第 1 版's definition (the candidate pool, close > MA20
    # > MA60 with MA20 rising put first, top 5, K 10), followed from the day
    # the validation was written to the ledger: finished_at
    # 2026-12-20T19:09:34Z, 2026-12-21 03:09 in Taipei (#1705).  Judged
    # against the same pool, all of it, as registered.
    "CC3": {
        "kind": WATCH,
        "source": "round60_research",
        "source_version": 1,
        "code": "CC3",
        "definitions_sha256": (
            "77b512942490bf3df4c1c1ce1fb0f9587d017e1761e1080ee611bdf3046d2a54"
        ),
        "since": date(2026, 12, 21),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1703#issuecomment-7892795012"
        ),
    },
    # The three zones of three_zone_preview 第 1 版 (#1707, frozen by the merge
    # commit ab89a58c of PR #1708 on 2026-12-21), one row a zone, each the
    # zone's names after the de-duplication (#1712 決定 7894941365): followed
    # from the day of the freeze.  Judged against the zone's pool, all of it.
    **{
        key: {
            "kind": PREVIEW,
            "source": "three_zone_preview",
            "source_version": 1,
            "code": key,
            "definitions_sha256": (
                "3948584e8672cccbb95c8b9a402b191e394c5cc61331ec6d6086f04a24c0b7dc"
            ),
            "since": date(2026, 12, 21),
            "min_days": MIN_DAYS,
            "registered": (
                "https://github.com/YiCheng0608/stock-lab/issues/1712#issuecomment-7894941365"
            ),
        }
        for key in ("TZS", "TZT", "TZW")
    },
    # The first screen's nomination (#2004 8272301696), registered by 決定
    # 8273321354 (#2007): only the exploration was screened, no validation
    # ran.  No return of it from 2020 to the start was ever computed.
    "REV": {
        "kind": SCREENED,
        "source": "first_screen",
        "source_version": 1,
        "code": "REV",
        "definitions_sha256": (
            "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166"
        ),
        "since": date(2027, 1, 1),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/2007#issuecomment-8273321354"
        ),
    },
    # The seventh screen's nomination (#2029 8311899544), registered by 決定
    # 8312800727 (#2031): REV's condition on F2's list, no validation run.  Its
    # 60 sessions begin at the first signal date with all 25 of F2's ranks.
    "REVF": {
        "kind": SCREENED,
        "source": "revenue_f2_screen",
        "source_version": 1,
        "code": "REVF",
        "definitions_sha256": (
            "71b68496d5e833f27f7979f9f4481983bc7982f3925d7767afae1bbbb74e347e"
        ),
        "since": date(2027, 1, 3),
        "min_days": MIN_DAYS,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/2031#issuecomment-8312800727"
        ),
    },
}
# The user ended the short zone on 2026-12-28 (#1955): its last session is the
# last one before the decision.  Its names are still rebuilt: a run of the
# trend zone's history lists their overlap (#1695 決策條件 第 3 點).
WATCHES["TZS"] |= {
    "ended": date(2026, 12, 24),
    "ended_by": (
        "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8133724328"
    ),
}
# The user merged the trend zone into the swing zone on 2026-12-31 (#1995):
# only its own row stops.  The swing zone takes no name from it (a name in both
# was the swing zone's already), and its names before the de-duplication are
# still rebuilt: the swing zone's overlap reads them.
WATCHES["TZT"] |= {
    "ended": date(2026, 12, 31),
    "ended_by": (
        "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906"
    ),
}
# Not in an output's ``entry``: a run up to ``ended`` is what it was before
END_FIELDS = ("ended", "ended_by")
COMBO_SOURCE = "forward_watch"
TZ_SOURCE = "three_zone_preview"
SCREEN_SOURCE = "first_screen"  # read by ``source_tool``, not in ``SOURCES``
F2_SCREEN_SOURCE = "revenue_f2_screen"  # #2031, loaded as ``SCREEN_SOURCE`` is
# A screen's row whose frozen list its definitions change
SCREEN_BASES = {SCREEN_SOURCE: "H2", F2_SCREEN_SOURCE: "F2"}
SCREEN_BASE = SCREEN_BASES[SCREEN_SOURCE]
SCREEN_SHARED = 2  # feature_evidence.SHARED_VERSION at the registration: revenue_yoy
# A three-zone row's zone (three_zone_preview's ``ORDER``)
TZ_ZONES = {"TZS": tzp.SHORT, "TZT": tzp.TREND_ZONE, "TZW": tzp.SWING}
# The combinations' rules (#1316 決定 7451814057); a component's own
# definition, hash, engine and start are its ``WATCHES`` row's
COMBOS: dict[str, dict[str, Any]] = {
    "C1": {
        "label": "H2、X4、F2、P2、A1 等權（各 1/5）",
        "components": ("H2", "X4", "F2", "P2", "A1"),
        "weight": "equal: 1/5 each, back to equal weights every session, no cost",
        "idle": (
            "before its own first buy a component is cash: 0 on both sides "
            "(the combination and its benchmark)"
        ),
        "returns": (
            "each component's daily return of its own simulate equity, its own "
            "row's costs, its own engine and since, the combination's cutoff"
        ),
        "benchmark": "the same weights and idle rule over the components' populations",
        "judge": "forward_judge on the excess over the benchmark, min_days 60",
        "listed": (
            "taiex excess; pairwise correlations of the components' daily "
            "excess on the sessions both hold; max drawdown and longest days "
            "under water of the combination and each component"
        ),
    }
}
# A component's ``WATCHES`` fields in the combination's definition (its hash)
COMPONENT_FIELDS = ("source", "source_version", "code", "definitions_sha256", "since")
SOURCES = {
    "explore_research": er,
    "round10_research": r10,
    "round15_research": r15,
    "round17_research": r17,
    "round59_research": r59,
    "round60_research": r60,
    TZ_SOURCE: tzp,
}
# The lists an event-day object's list is overlapped with (P2 第 6 點, A1 第 7
# 點), listed only: the keys of its source's ``OVERLAP_NOTE``
EVENT_OVERLAPS = {"P2": ("P2_K2", "P2_X4"), "A1": ("A1_X8",)}


def source_tool(name: str) -> Any:
    """An entry's source tool.  A screen is loaded when asked for only: it
    imports strategy_stack, which imports this module."""

    return lib._load(name) if name in SCREEN_BASES else SOURCES[name]


def display(name: str) -> str:
    """The object's code in its reports: the ``WATCHES`` key up to its first
    ``-`` (``H2-product`` is H2, #875 決定 7044311598 第 3 點)."""

    return name.split("-", 1)[0]


def active() -> list[str]:
    """The ``WATCHES`` keys still followed: the monthly review's."""

    return [name for name, entry in WATCHES.items() if "ended" not in entry]


def ended_problems(db: Path, name: str, cutoff: date | None) -> list[str]:
    """Refuse a run past an ended object's last session (no cutoff: the
    copy's latest session)."""

    entry = WATCHES[name]
    if "ended" not in entry:
        return []
    end = _end(db, entry["since"], cutoff)
    if end <= entry["ended"]:
        return []
    what = "--cutoff" if cutoff else "沒有給 --cutoff，副本的最新交易日"
    return [
        f"{name} 已結束，向前紀錄停在 {entry['ended']}（{what} {end} 比它晚）；"
        f"決定 {entry['ended_by']}；要重現歷史用 --cutoff {entry['ended']} 或更早"
    ]


def output_entry(entry: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in entry.items() if key not in END_FIELDS}


def definition(name: str) -> dict[str, Any]:
    """The object's definition as its source tool holds it."""

    entry = WATCHES[name]
    if entry["source"] == COMBO_SOURCE:
        return combo_definition(entry["code"])
    if entry["source"] == TZ_SOURCE:
        return zone_definition(entry["code"])
    if entry["source"] == SCREEN_SOURCE:
        return screen_definition(entry["code"])
    if entry["source"] == F2_SCREEN_SOURCE:
        return f2_screen_definition(entry["code"])
    return SOURCES[entry["source"]].HYPOTHESES[entry["code"]]


def screen_definition(code: str) -> dict[str, Any]:
    """An exclusion of first_screen, read from the constants its hash covers."""

    screen = source_tool(SCREEN_SOURCE)
    signal, sign = screen.EXCLUSIONS[code]
    (frozen,) = [d for d in screen.frozen()["definitions"] if d["id"] == code]
    return {
        "label": f"{SCREEN_BASE} 前 {screen.TOP} 名{screen.NAMES[code]}，"
        f"由第 {screen.TOP + 1}～{screen.TOP + screen.SWAP} 名遞補",
        "base": SCREEN_BASE,
        "signal": signal,
        "sign": sign,
        "swap": screen.SWAP,
        "top": screen.TOP,
        "hold": screen.HOLD,
        "rule": frozen["signal"],
    }


def f2_screen_definition(code: str) -> dict[str, Any]:
    """revenue_f2_screen's one definition, read from what its hash covers."""

    screen = source_tool(F2_SCREEN_SOURCE)
    (frozen,) = [d for d in screen.frozen()["definitions"] if d["id"] == code]
    return {
        "label": f"{screen.BASE} 前 {screen.TOP} 名排除{screen.NAME}，"
        f"由第 {screen.TOP + 1}～{screen.TOP + screen.SWAP} 名遞補",
        "base": SCREEN_BASES[F2_SCREEN_SOURCE],
        "signal": screen.SIGNAL,
        "sign": screen.SIGN,
        "swap": screen.SWAP,
        "top": screen.TOP,
        "hold": screen.HOLD,
        "rule": frozen["signal"],
    }


def zone_definition(code: str) -> dict[str, Any]:
    """A three-zone row's definition, read from ``tzp.definitions()`` (the
    text its hash covers): the zone, the de-duplication and the overlaps."""

    frozen = tzp.definitions()
    zone = TZ_ZONES[code]
    spec = frozen["zones"][zone]
    return {
        "zone": zone,
        **spec,
        "label": f"{spec['name']}區（{spec['span']}）：{spec['definition']}，去重後",
        "top": frozen["top"],
        "total": frozen["total"],
        "order": frozen["order"],
        "dedupe": frozen["dedupe"],
        "overlaps": frozen["overlaps"],
        "overlap_rule": frozen["overlap_rule"],
    }


def combo_definition(code: str) -> dict[str, Any]:
    """The combination's rule with its components' frozen entries (read from
    ``WATCHES``, not copied)."""

    spec = COMBOS[code]
    return {
        **spec,
        "components": [
            {"key": key, **{field: WATCHES[key][field] for field in COMPONENT_FIELDS}}
            for key in spec["components"]
        ],
    }


def combo_sha256(code: str) -> str:
    text = json.dumps(
        combo_definition(code), ensure_ascii=False, sort_keys=True, default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _combo_problems(name: str) -> list[str]:
    """The combination's own hash and version, then each component's."""

    entry = WATCHES[name]
    problems = []
    if VERSION != entry["source_version"]:
        problems.append(
            f"forward_watch is version {VERSION}, "
            f"{name} was registered by version {entry['source_version']}"
        )
    if combo_sha256(entry["code"]) != entry["definitions_sha256"]:
        problems.append(
            f"{name}'s combination definitions_sha256 is not the one it was registered by"
        )
    for key in COMBOS[entry["code"]]["components"]:
        problems += [f"{name}'s component {key}: {p}" for p in source_problems(key)]
    return problems


def _shared_problems(name: str, source: Any) -> list[str]:
    """feature_evidence's shared version, which no screen's hash names."""

    shared = source.features.SHARED_VERSION
    if shared == SCREEN_SHARED:
        return []
    return [
        f"feature_evidence's shared version is {shared}, "
        f"{name} was registered by version {SCREEN_SHARED}"
    ]


def source_problems(name: str) -> list[str]:
    """Refuse when the source tool is no longer the one that judged the object."""

    entry = WATCHES[name]
    if entry["source"] == COMBO_SOURCE:
        return _combo_problems(name)
    source = source_tool(entry["source"])
    problems = []
    if source.VERSION != entry["source_version"]:
        problems.append(
            f"{entry['source']} is version {source.VERSION}, "
            f"{name} was judged by version {entry['source_version']}"
        )
    if source.definitions_sha256() != entry["definitions_sha256"]:
        problems.append(
            f"{entry['source']}'s definitions_sha256 is not the one {name} was judged by"
        )
    if entry["source"] == TZ_SOURCE:  # its own sources (backtest_baseline, round60)
        problems += tzp.source_problems()
    if entry["source"] == SCREEN_SOURCE:
        # first_screen's hash has its own functions, not H2's definition and
        # constants: those are in the base row's hash.  Neither has the source of
        # explore_research's ranking (the golden sample is what holds it) nor of
        # feature_evidence.revenue_yoy, whose version is compared here.
        problems += [f"{name}'s base: {p}" for p in source_problems(SCREEN_BASE)]
        problems += _shared_problems(name, source)
    if entry["source"] == F2_SCREEN_SOURCE:
        # its hash has F2's ranking and the revenue's reading; the base row's own
        # entry is held too, F2 is run again beside it
        base = SCREEN_BASES[F2_SCREEN_SOURCE]
        problems += [f"{name}'s base: {p}" for p in source_problems(base)]
        problems += _shared_problems(name, source)
    return problems


# --- the engines ---------------------------------------------------------------


def _signal_window(
    sessions: list[date], since: date, cutoff: date | None
) -> tuple[int, list[int]]:
    """The last session valued and the signal dates' indexes: from the first
    session on or after ``since`` to the session before the last."""

    position = {day: index for index, day in enumerate(sessions)}
    if cutoff is not None and cutoff not in position:
        raise SystemExit(f"cutoff {cutoff} is not a market session")
    last = position[cutoff] if cutoff is not None else len(sessions) - 1
    return last, [at for at in range(last) if sessions[at] >= since]


def _empty_run(panel: lib.Panel, last: int, signals: list[int]) -> dict[str, Any]:
    sessions = panel.sessions
    return {
        "panel": panel,
        "cutoff": sessions[last].isoformat() if sessions else None,
        "signal_days": len(signals),
        "dates": [],
        "rows": [],
        "positions": [],
        "equity": ([], []),
        "returns": ([], []),
        "taiex": [],
        "invested": ([], []),
        "turnover": ([], []),
        "counts": {},
        "coverage": {},
    }


def _simulated(
    run: dict[str, Any],
    code: str,
    spec: dict[str, Any],
    planned: Any,
    quote: Callable,
    first: int,
    last: int,
) -> dict[str, Any]:
    """``simulate`` for the picks and the population from ``first`` to
    ``last`` (both engines: the H1 ``--window forward`` rule)."""

    panel = run["panel"]
    mine = pr.with_cash(
        pr.simulate(planned.picks, quote, first, last, spec["hold"], spec["top"]),
        quote,
        last,
    )
    population = pr.with_cash(
        pr.simulate(planned.population, quote, first, last, spec["hold"], None),
        quote,
        last,
    )
    run.update(
        {
            "dates": panel.sessions[first : last + 1],
            "rows": planned.rows,
            "positions": mine.positions,
            "equity": (mine.equity, population.equity),
            "returns": (
                pr.daily_returns(mine.equity),
                pr.daily_returns(population.equity),
            ),
            "taiex": er._taiex(panel, first, last),
            "invested": (mine.invested, population.invested),
            "turnover": (er._turnover(mine), er._turnover(population)),
            "counts": {code: dict(mine.counts), POPULATION: dict(population.counts)},
            "coverage": planned.coverage,
            "win": er.win_rate(mine),
        }
    )
    return run


def explore_daily(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """An explore_research ``daily`` hypothesis forward: its ``plan`` (the
    filters, subset and keys of the registration) on the signal dates from
    ``since``, ``simulate`` for it and the population."""

    spec = SOURCES[entry["source"]].HYPOTHESES[entry["code"]]
    if spec["rule"] != "daily":
        raise SystemExit(f"{entry['code']} is not a daily hypothesis")
    latest = pr.copy_facts(db)["latest"]
    end = cutoff or (date.fromisoformat(latest) if latest else since)
    ctx = er.load_context(
        db, since - timedelta(days=WARMUP_CALENDAR_DAYS), end, out / RAW_DIR_NAME
    )
    panel = ctx.market.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    if not signals:
        return run
    first = signals[0] + 1
    planned = er.plan(ctx, spec, first, last)
    return _simulated(run, entry["code"], spec, planned, ctx.quote, first, last)


def screen_status(n: int, made: Any) -> str:
    """What became of one of the 25 ranks."""

    if n in made.out:
        return "換出"
    if n in made.into:
        return "遞補"
    return "留下" if n in made.names else "未用"


def screen_count(
    coverage: dict[str, Any], day: date, base: list[int], values: Any, made: Any, screen
) -> None:
    """One signal date added to its year's counts."""

    year = coverage.setdefault(
        str(day.year),
        {"days": 0, "places": 0, "missing": 0, "out": 0, "under": 0, "short": 0},
    )
    year["days"] += 1
    year["places"] += len(base)
    year["missing"] += sum(v is None for v in values.values())
    year["out"] += len(made.out)
    year["under"] += len(made.out) < screen.SWAP
    year["short"] += len(made.names) < screen.TOP


def screen_lists(
    ctx: er.Context, code: str, planned: er.Plan, first: int, last: int
) -> SimpleNamespace:
    """first_screen's ``code`` on the signal dates ``first - 1`` .. ``last - 1``:
    H2's ranks 1～25 (``er.plan`` keeps the whole ranking in ``picks``), the
    signal at each name's bar before T, ``exclude``.  A row a rank: 留下, 換出,
    遞補, or 未用 when fewer than five left."""

    screen = source_tool(SCREEN_SOURCE)
    signal, sign = screen.EXCLUSIONS[code]
    (gap,) = er.used_features(definition(SCREEN_BASE))
    panel = ctx.market.panel
    picks, rows, coverage = {}, [], {}
    for at in range(first - 1, last):
        day = panel.sessions[at]
        ranked = planned.picks[at + 1][: screen.TOP + screen.SWAP]
        base = ranked[: screen.TOP]
        place = {n: panel.series[n].position[day] for n in ranked}
        values = {n: screen.signal(signal, panel.series[n], place[n]) for n in base}
        tie = {n: pr.tie_break(day, n) for n in ranked}
        made = screen.exclude(ranked, values, sign, tie)
        picks[at + 1] = list(made.names)
        screen_count(coverage, day, base, values, made, screen)
        for rank, n in enumerate(ranked, 1):
            exchange, symbol, _ = panel.symbols.get(n, ("", "", ""))
            rows.append(
                {
                    "signal_date": day.isoformat(),
                    "rank": rank,
                    "exchange": exchange,
                    "symbol": symbol,
                    "status": screen_status(n, made),
                    gap: er.value_of(ctx, gap, panel.series[n], place[n]),
                    signal: values.get(n),
                    "tie": tie[n][:12],
                }
            )
    return SimpleNamespace(
        picks=picks, population=planned.population, rows=rows, coverage=coverage
    )


def against_base(
    ctx: er.Context,
    mine: dict[int, list[int]],
    base: dict[int, list[int]],
    returns: list[float],
    first: int,
    last: int,
) -> dict[str, Any]:
    """The object less H2, listed only: the same dates, accounts and costs (H2
    runs again from this object's start; the ``H2`` row's accounts began
    earlier).  ``daily``: the two equities' daily returns.  ``trades``:
    first_screen's net a trade, on the dates whose 60th session is in."""

    screen = source_tool(SCREEN_SOURCE)
    top, hold = screen.TOP, screen.HOLD
    other = pr.with_cash(
        pr.simulate(base, ctx.quote, first, last, hold, top), ctx.quote, last
    )
    daily = [a - b for a, b in zip(returns, pr.daily_returns(other.equity))]
    done = range(first, last - hold + 2)
    nets = {
        buy: {
            n: screen.net_of(ctx.market.quote, n, buy, last)
            for n in {*mine[buy][:top], *base[buy][:top]}
        }
        for buy in done
    }
    a, b = (
        [[screen.value(nets[buy][n]) for n in lists[buy][:top]] for buy in done]
        for lists in (mine, base)
    )
    return {
        "daily": {
            **pr.excess_metrics(daily),
            "interval": screen.mg.intervals(daily, hold, screen.mg.MEANINGFUL / hold),
        },
        "trades": {
            "dates": len(done),
            "overdue": sum(
                net is not None and net.overdue
                for known in nets.values()
                for net in known.values()
            ),
            "mine": screen.group(a) if done else None,
            "base": screen.group(b) if done else None,
            "gap": screen.gap(a, b) if done else None,
        },
    }


def screen_swap(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """An exclusion of first_screen (REV) forward: the copy, the ranking and
    the population as ``explore_daily`` runs the base row, the names swapped by
    first_screen's own ``signal`` and ``exclude``."""

    spec, base = screen_definition(entry["code"]), definition(SCREEN_BASE)
    ctx = er.load_context(
        db,
        since - timedelta(days=WARMUP_CALENDAR_DAYS),
        _end(db, since, cutoff),
        out / RAW_DIR_NAME,
    )
    panel = ctx.market.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["against_base"] = {"daily": None, "trades": None}
    if not signals:
        return run
    first = signals[0] + 1
    ranked = er.plan(ctx, base, first, last)
    planned = screen_lists(ctx, entry["code"], ranked, first, last)
    run = _simulated(run, entry["code"], spec, planned, ctx.quote, first, last)
    run["against_base"] = against_base(
        ctx, planned.picks, ranked.picks, run["returns"][0], first, last
    )
    return run


def f2_screen_lists(
    ctx: r10.Context, planned: r10.Plan, first: int, last: int
) -> SimpleNamespace:
    """revenue_f2_screen's own ``leave_out`` on the signal dates ``first - 1`` ..
    ``last - 1``: F2's ranks 1～25 from ``planned`` (its ``picks`` hold the whole
    ranking, its rows the 25), the signal at each name's bar before T."""

    screen = source_tool(F2_SCREEN_SOURCE)
    panel = ctx.panel
    ranks = {(row["signal_date"], row["rank"]): row for row in planned.rows}
    picks, rows, coverage = {}, [], {}
    for at in range(first - 1, last):
        day = panel.sessions[at]
        one = screen.Day(at, day, planned.picks[at + 1][: screen.TOP + screen.SWAP])
        base = one.ranked[: screen.TOP]
        for n in base:
            item = panel.series[n]
            one.values[n] = screen.fs.signal(screen.SIGNAL, item, item.position[day])
        screen.leave_out(one)
        made = one.made[screen.CODE]
        picks[at + 1] = list(made.names)
        screen_count(coverage, day, base, one.values, made, screen)
        for rank, n in enumerate(one.ranked, 1):
            row = ranks[day.isoformat(), rank]
            rows.append(
                {
                    **row,
                    "status": screen_status(n, made),
                    screen.SIGNAL: one.values.get(n),
                }
            )
    return SimpleNamespace(
        picks=picks, population=planned.population, rows=rows, coverage=coverage
    )


def f2_screen_swap(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """revenue_f2_screen's REVF forward: the copy, the ranking and the population
    as ``round10_portfolio`` runs the base row, the names swapped by the screen's
    own ``leave_out``.  Its first signal date is the first one from ``since`` on
    with all 25 of F2's ranks (F2's ``vol_720`` needs 721 bars, the product's
    copy has them from about 2027-09): the dates before are counted in
    ``no_list``, not in the 60 sessions nor in REVF less F2 (#2031).  A later
    date short of names is kept, its empty places cash."""

    spec = f2_screen_definition(entry["code"])
    base = definition(spec["base"])
    ranks = spec["top"] + spec["swap"]
    ctx = r10.load(db, r10.LOAD_FROM, _end(db, since, cutoff), out / RAW_DIR_NAME)
    panel = ctx.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["against_base"] = {"daily": None, "trades": None}
    run["no_list"] = len(signals)
    if not signals:
        return run
    # ``top`` cuts only the rows written and the unused overlap, never ``picks``
    ranked = r10.plan(ctx, {**base, "top": ranks}, spec["base"], signals[0] + 1, last)
    full = [at for at in signals if len(ranked.picks[at + 1]) >= ranks]
    if not full:
        return run
    run["no_list"] = full[0] - signals[0]
    run["signal_days"] = len(signals) - run["no_list"]
    first = full[0] + 1
    planned = f2_screen_lists(ctx, ranked, first, last)
    run = _simulated(run, entry["code"], spec, planned, ctx.quote, first, last)
    run["against_base"] = against_base(
        ctx, planned.picks, ranked.picks, run["returns"][0], first, last
    )
    return run


def screen_coverage_lines(code: str, coverage: dict[str, Any]) -> list[str]:
    return swap_coverage_lines(screen_definition(code), coverage)


def swap_coverage_lines(spec: dict[str, Any], coverage: dict[str, Any]) -> list[str]:
    lines = [
        f"| 年 | 名單日 | {spec['base']} 前 {spec['top']} 名檔次 | "
        f"{er.FEATURE_LABELS[spec['signal']]} 缺值 | 平均每天換出 | "
        f"換出不到 {spec['swap']} 檔的天數 | 遞補後不滿 {spec['top']} 檔的天數 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in sorted(coverage.items()):
        missing = row["missing"] / row["places"] if row["places"] else None
        lines.append(
            f"| {year} | {row['days']:,} | {row['places']:,} | {_pct(missing, 1)} "
            f"| {row['out'] / row['days']:.2f} | {row['under']:,} | {row['short']:,} |"
        )
    return lines


def round10_portfolio(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A round10_research portfolio hypothesis (F2) forward: the copy read
    from ``LOAD_FROM`` (its own rule: F2's ``vol_720`` needs 721 bars, more
    than ``WARMUP_CALENDAR_DAYS``), its ``plan`` (the half, the two ranks, the
    mean rank, and the overlap with X2's list) on the signal dates from
    ``since``, ``simulate`` for it and the population."""

    code = entry["code"]
    spec = r10.HYPOTHESES[code]
    if spec["engine"] != r10.PORTFOLIO or spec["rule"] != "daily":
        raise SystemExit(f"{code} is not a daily portfolio hypothesis")
    latest = pr.copy_facts(db)["latest"]
    end = cutoff or (date.fromisoformat(latest) if latest else since)
    ctx = r10.load(db, r10.LOAD_FROM, end, out / RAW_DIR_NAME)
    panel = ctx.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["overlap"] = r10.overlap_summary({})
    if not signals:
        return run
    first = signals[0] + 1
    planned = r10.plan(ctx, spec, code, first, last)
    run["overlap"] = r10.overlap_summary(planned.overlap)
    return _simulated(run, code, spec, planned, ctx.quote, first, last)


def round15_context(db: Path, end: date, raw_dir: Path) -> r15.Context:
    """``round15_research.load`` without the member table: the same panel
    from ``LOAD_FROM`` (``explore_research.load_context``), P2's statements and
    the instruments' status.  The table (#779) is only P1's industries, and it
    lies beside the research DB, not the copy (#990)."""

    base = er.load_context(db, r15.LOAD_FROM, end, raw_dir)
    return r15.Context(
        base,
        r15.load_statements(db, base.market.panel.series, end),
        r15.load_statuses(db),
    )


def next_deadline(sessions: list[date], since: date, last: int) -> date:
    """The first statutory deadline (``round14_research.DEADLINES``) on or
    after ``since`` and after the last session that can be a signal date
    (``last − 1``): the next event day is the first Monday～Friday session on
    or after it."""

    after = sessions[last - 1] if last >= 1 else None
    year = since.year
    while True:
        for month, day, _end_month, _offset in r14.DEADLINES:
            deadline = date(year, month, day)
            if deadline >= since and (after is None or deadline > after):
                return deadline
        year += 1


def _events(
    source: Any, ctx: Any, code: str, since: date, cutoff: date | None
) -> dict[str, Any]:
    """An event-day hypothesis forward on ``ctx`` (its source's own load): the
    event days of ``round14_research.quarter_events`` from ``since`` on, the
    source's ``planner`` and ``engines``: X7's one account for it, the
    population and the reference, each held to the next event day."""

    spec = source.HYPOTHESES[code]
    if spec["engine"] != source.EVENTS or spec["rule"] != "quarterly":
        raise SystemExit(f"{code} is not a quarterly event-day hypothesis")
    panel = ctx.panel
    sessions = panel.sessions
    last, _signals = _signal_window(sessions, since, cutoff)
    events = [
        at
        for at, _quarter in r14.quarter_events(sessions)
        if at < last and sessions[at] >= since
    ]
    run = _empty_run(panel, last, events)
    run["next_deadline"] = next_deadline(sessions, since, last)
    run["reference_returns"] = []
    run["overlaps"] = {key: r10.overlap_summary({}) for key in EVENT_OVERLAPS[code]}
    run["rebalances"] = []
    if not events:
        return run
    first = events[0] + 1
    planned = source.planner(code)(ctx, spec, first, last)
    fs.check(code, panel, ctx.statements, planned.coverage)  # before any trade
    mine, population, reference = source.engines(ctx, code, planned, first, last)
    for event in planned.rebalances:
        s = sessions.index(date.fromisoformat(event["signal_date"])) + 1
        event["invested"] = mine.invested[s - first] if s <= last else None
    run.update(
        {
            "dates": sessions[first : last + 1],
            "rows": planned.rows,
            "positions": mine.positions,
            "equity": (mine.equity, population.equity),
            "returns": (
                pr.daily_returns(mine.equity),
                pr.daily_returns(population.equity),
            ),
            "reference_returns": pr.daily_returns(reference.equity),
            "taiex": er._taiex(panel, first, last),
            "invested": (mine.invested, population.invested),
            "turnover": (er._turnover(mine), er._turnover(population)),
            "counts": {code: dict(mine.counts), POPULATION: dict(population.counts)},
            "coverage": planned.coverage,
            "win": er.win_rate(mine),
            "overlaps": {
                key: r10.overlap_summary(by_year)
                for key, by_year in planned.overlap.items()
            },
            "rebalances": planned.rebalances,
        }
    )
    return run


def _end(db: Path, since: date, cutoff: date | None) -> date:
    latest = pr.copy_facts(db)["latest"]
    return cutoff or (date.fromisoformat(latest) if latest else since)


def _filled_events(
    db: Path,
    source: Any,
    ctx: Any,
    code: str,
    since: date,
    cutoff: date | None,
    end: date,
) -> dict[str, Any]:
    """``_events`` with the daily snapshot's rows filled from
    ``quarterly_statements`` (``forward_statements``, #1986): the source tool's
    load and definition are as they were judged."""

    ctx.statements, filled = fs.fill(db, code, ctx.statements, end)
    return {**_events(source, ctx, code, since, cutoff), "filled": filled.listed()}


def round15_events(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A round15_research event-day hypothesis (P2) forward: the copy read
    from ``LOAD_FROM`` (``round15_context``), ``plan_p2`` (``margins_up``, 20
    by the hash) and ``round15_research.engines`` (``_events``)."""

    end = _end(db, since, cutoff)
    ctx = round15_context(db, end, out / RAW_DIR_NAME)
    return _filled_events(db, r15, ctx, entry["code"], since, cutoff, end)


def round17_events(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A round17_research event-day hypothesis (A1) forward: the copy read by
    ``round17_research.load`` from its ``LOAD_FROM`` (the panel, A1's
    statements and stock dividends, the statuses; no member table),
    ``plan_a1`` (``net_issue`` small first, 20, X8's overlap) and
    ``round17_research.engines`` (``_events``)."""

    end = _end(db, since, cutoff)
    ctx = r17.load(db, r17.LOAD_FROM, end, out / RAW_DIR_NAME)
    return _filled_events(db, r17, ctx, entry["code"], since, cutoff, end)


# round59_research's top and K (the judged one) for an ordering of the pool:
# its ``HYPOTHESES`` rows hold neither, the tool's constants do (in its hash)
POOL_SIZING = {"top": r59.TOP, "hold": r59.MAIN_HOLD}


def pool_days(
    market: Any, db: Path, signals: list[int]
) -> tuple[list[dict[str, Any]], list[str]]:
    """round59_research's ``rebuild`` on the signal dates: each one's pool
    (``backtest_baseline.rebuild_day``, in the pool's order) and the five
    factors.  A signal date that is no TAIEX session or has fewer than the
    pool's 241 sessions of history (``list_positions``' rule) has no pool:
    returned apart, its buy session is cash."""

    from app import candidate_pool as cp

    panel = market.panel
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    taiex_at = {day: k for k, day in enumerate(taiex_days)}
    history = cp.DEFAULT_CONFIG.history_sessions
    days: list[dict[str, Any]] = []
    short: list[str] = []
    session, engine = r59.bb.orm_session(db)
    try:
        for at in signals:
            day = panel.sessions[at]
            k = taiex_at.get(day)
            if k is None or k + 1 < history:
                short.append(day.isoformat())
                continue
            item = r59.bb.slim(r59.bb.rebuild_day(panel, taiex_days, k, session))
            pool = [pick.instrument_id for pick in item.candidate]
            days.append(
                {
                    "day": item.day,
                    "regime": item.regime,
                    "pool": pool,
                    "values": {
                        iid: r59.factor_values(market, iid, item.day) for iid in pool
                    },
                }
            )
    finally:
        session.close()
        engine.dispose()
    return days, short


def pool_rows(
    panel: Any, code: str, days: list[dict[str, Any]], order: dict[str, list]
) -> list[dict[str, Any]]:
    """picks.csv: each signal date's top N of the ordering, its two factors,
    its score and its place in the pool's own order (the tie-break)."""

    spec = r59.HYPOTHESES[code]
    rows = []
    for k, item in enumerate(days):
        scores = r59.group_scores(item["values"])[code]
        place = {iid: n for n, iid in enumerate(item["pool"], start=1)}
        for rank, iid in enumerate(order[code][k][: r59.TOP], start=1):
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            values = item["values"][iid]
            rows.append(
                {
                    "signal_date": item["day"].isoformat(),
                    "rank": rank,
                    "exchange": exchange,
                    "symbol": symbol,
                    **{key: values.get(key) for key in spec["factors"]},
                    "score": scores[iid],
                    "pool_size": len(item["pool"]),
                    "tie": place[iid],
                }
            )
    return rows


def round59_pool(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A round59_research ordering of the pool (BZ1) forward: the copy read
    as its ``load`` reads a later segment (``LOAD_DAYS`` before the first
    signal date, the revenues and EPS, the capital reduction stops), each
    signal date's pool and factors (``pool_days``), its ``orderings``, the
    delisting exits (``last_bars``, ``exit_quote``, ``tradable_picks``) and
    ``simulate`` for its top 5 and for the same pool, all of it, at K 20:
    the benchmark judged is the pool, as registered (#1607)."""

    code = entry["code"]
    spec = r59.HYPOTHESES[code]
    if "factors" not in spec:
        raise SystemExit(f"{code} is not an ordering of the pool by factors")
    market = pr.load_market(
        db,
        since - timedelta(days=r59.LOAD_DAYS),
        out / RAW_DIR_NAME,
        fundamentals=r59.FUNDAMENTALS,
        end=_end(db, since, cutoff),
        capital_reduction=r59.CAPITAL_REDUCTION,
    )
    panel = market.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["sizing"] = dict(POOL_SIZING)
    run["pool"] = {"list_dates": 0, "no_pool": [], "mean_size": None}
    if not signals:
        return run
    days, short = pool_days(market, db, signals)
    sizes = [len(item["pool"]) for item in days]
    run["pool"] = {
        "list_dates": len(days),
        "no_pool": short,
        "mean_size": statistics.fmean(sizes) if sizes else None,
    }
    first = signals[0] + 1
    order = r59.orderings(days)
    ended = r59.bb.last_bars(panel, r59.statuses_of(db))
    position = {day: k for k, day in enumerate(panel.sessions)}
    buys = [position[item["day"]] + 1 for item in days]
    gone = {code: Counter(), POPULATION: Counter()}
    planned = SimpleNamespace(
        picks=r59.bb.tradable_picks(dict(zip(buys, order[code])), ended, gone[code]),
        population=r59.bb.tradable_picks(
            dict(zip(buys, order[r59.POOL])), ended, gone[POPULATION]
        ),
        rows=pool_rows(panel, code, days, order),
        coverage=r59.coverage(days),
    )
    quote = r59.bb.exit_quote(market, ended)
    run = _simulated(run, code, POOL_SIZING, planned, quote, first, last)
    for key, counts in gone.items():
        run["counts"][key].update(counts)
    return run


# round60_research's top (the tool's ``TOP``, in its hash) and the
# hypothesis's K for a condition put first in the pool
def round60_sizing(code: str) -> dict[str, int]:
    return {"top": r60.TOP, "hold": r60.HYPOTHESES[code]["hold"]}


def trend_days(
    market: Any, db: Path, signals: list[int], code: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """round60_research's ``rebuild_one`` on the signal dates, for CC3 only:
    each one's candidate pool (``backtest_baseline.rebuild_day``, in the
    pool's order), its 241 sessions' bars (``window_sessions``, ``bars_of``)
    and the names meeting the condition (``trend_ids``).  A signal date that
    is no TAIEX session or has fewer than the pool's 241 sessions of history
    (``list_positions``' rule) has no pool: returned apart, its buy session
    is cash.  CC1's, CC2's and X2's lists are not rebuilt (CC2 would need the
    member table, which the monthly copy does not have)."""

    from app import candidate_pool as cp

    spec = r60.HYPOTHESES[code]
    if (spec["pool"], spec["condition"]) != (r60.CANDIDATE, "trend"):
        raise SystemExit(f"{code} is not the trend condition on the candidate pool")
    panel = market.panel
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    taiex_at = {day: k for k, day in enumerate(taiex_days)}
    history = cp.DEFAULT_CONFIG.history_sessions
    days: list[dict[str, Any]] = []
    short: list[str] = []
    session, engine = r60.bb.orm_session(db)
    try:
        for at in signals:
            day = panel.sessions[at]
            k = taiex_at.get(day)
            if k is None or k + 1 < history:
                short.append(day.isoformat())
                continue
            item = r60.bb.slim(r60.bb.rebuild_day(panel, taiex_days, k, session))
            sessions = r60.bb.window_sessions(taiex_days, k, history)
            pool = [pick.instrument_id for pick in item.candidate]
            bars = {iid: r60.bb.bars_of(panel.series[iid], sessions) for iid in pool}
            days.append(
                {"day": item.day, "pool": pool, "met": r60.trend_ids(pool, bars)}
            )
    finally:
        session.close()
        engine.dispose()
    return days, short


def trend_rows(
    panel: Any, days: list[dict[str, Any]], order: list[list[int]]
) -> list[dict[str, Any]]:
    """picks.csv: each signal date's top N of the ordering, whether it meets
    the condition and its place in the pool's own order."""

    rows = []
    for item, ranked in zip(days, order):
        place = {iid: n for n, iid in enumerate(item["pool"], start=1)}
        for rank, iid in enumerate(ranked[: r60.TOP], start=1):
            exchange, symbol, _ = panel.symbols.get(iid, ("", "", ""))
            rows.append(
                {
                    "signal_date": item["day"].isoformat(),
                    "rank": rank,
                    "exchange": exchange,
                    "symbol": symbol,
                    "met": int(iid in item["met"]),
                    "pool_size": len(item["pool"]),
                    "tie": place[iid],
                }
            )
    return rows


def trend_coverage(
    code: str, days: list[dict[str, Any]], order: list[list[int]]
) -> dict[str, Any]:
    """round60_research's ``coverage`` fields for one hypothesis, per year:
    list dates, the mean pool size, the names meeting the condition (mean
    per day, days with 0, days with ≥ TOP) and the overlap of the top 5 with
    the pool's own top 5 (``share``); written by ``coverage_table``."""

    years: dict[str, Counter] = {}
    overlaps: dict[str, list[float]] = {}
    for item, ranked in zip(days, order):
        year = str(item["day"].year)
        c = years.setdefault(year, Counter())
        met = len(item["met"])
        c["days"] += 1
        c["pool"] += len(item["pool"])
        c["met"] += met
        c["zero"] += met == 0
        c["full"] += met >= r60.TOP
        value = r60.share(ranked[: r60.TOP], item["pool"][: r60.TOP])
        if value is not None:
            overlaps.setdefault(year, []).append(value)
    out: dict[str, Any] = {}
    for year in sorted(years):
        c = years[year]
        values = overlaps.get(year, [])
        out[year] = {
            code: {
                "days": c["days"],
                "mean_pool": c["pool"] / c["days"],
                "mean_met": c["met"] / c["days"],
                "zero_days": c["zero"],
                "full_days": c["full"],
                "overlap_top5": statistics.fmean(values) if values else None,
            }
        }
    return out


def round60_pool(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A round60_research condition put first in the pool (CC3) forward: the
    copy read as its ``load`` reads a later segment (``LOAD_DAYS`` before
    the first signal date, the capital reduction stops; no member table),
    each signal date's pool and the names meeting the condition
    (``trend_days``), its ``ordered``, the delisting exits (``last_bars``,
    ``exit_quote``, ``tradable_picks``) and ``simulate`` for its top 5 and
    for the same pool, all of it, at the hypothesis's K: the benchmark
    judged is the pool, as registered (#1701)."""

    code = entry["code"]
    sizing = round60_sizing(code)
    market = pr.load_market(
        db,
        since - timedelta(days=r60.LOAD_DAYS),
        out / RAW_DIR_NAME,
        end=_end(db, since, cutoff),
        capital_reduction=r60.CAPITAL_REDUCTION,
    )
    panel = market.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["sizing"] = sizing
    run["pool"] = {"list_dates": 0, "no_pool": [], "mean_size": None}
    if not signals:
        return run
    days, short = trend_days(market, db, signals, code)
    sizes = [len(item["pool"]) for item in days]
    run["pool"] = {
        "list_dates": len(days),
        "no_pool": short,
        "mean_size": statistics.fmean(sizes) if sizes else None,
    }
    first = signals[0] + 1
    order = [r60.ordered(item["pool"], item["met"]) for item in days]
    ended = r60.bb.last_bars(panel, r60.statuses_of(db))
    position = {day: k for k, day in enumerate(panel.sessions)}
    buys = [position[item["day"]] + 1 for item in days]
    gone = {code: Counter(), POPULATION: Counter()}
    planned = SimpleNamespace(
        picks=r60.bb.tradable_picks(dict(zip(buys, order)), ended, gone[code]),
        population=r60.bb.tradable_picks(
            dict(zip(buys, (item["pool"] for item in days))), ended, gone[POPULATION]
        ),
        rows=trend_rows(panel, days, order),
        coverage=trend_coverage(code, days, order),
    )
    quote = r60.bb.exit_quote(market, ended)
    run = _simulated(run, code, sizing, planned, quote, first, last)
    for key, counts in gone.items():
        run["counts"][key].update(counts)
    return run


def zone_sizing(code: str) -> dict[str, int]:
    return {"top": tzp.TOP, "hold": tzp.ZONES[TZ_ZONES[code]]["hold"]}


def zone_days(
    market: Any, db: Path, signals: list[int], code: str
) -> tuple[list[dict[str, Any]], list[str]]:
    """three_zone_preview's own day on each signal date (``rebuild_one``,
    ``zone_lists``, ``dedupe``, ``day_rows``): the zone's names before and
    after the de-duplication, its pool, all of it, the day's counts (with
    the overlaps before the de-duplication) and its picks.csv rows.  A
    signal date that is no TAIEX session or has fewer than the pools' 241
    sessions of history (``tzp.list_positions``' rule) has no pool:
    returned apart, its buy session is cash."""

    from app import candidate_pool as cp

    zone = TZ_ZONES[code]
    panel = market.panel
    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    taiex_at = {day: k for k, day in enumerate(taiex_days)}
    history = cp.DEFAULT_CONFIG.history_sessions
    days: list[dict[str, Any]] = []
    short: list[str] = []
    session, engine = tzp.bb.orm_session(db)
    try:
        for at in signals:
            day = panel.sessions[at]
            k = taiex_at.get(day)
            if k is None or k + 1 < history:
                short.append(day.isoformat())
                continue
            item, met = tzp.rebuild_one(panel, taiex_days, k, session)
            lists = tzp.zone_lists(item, met)
            rows = tzp.dedupe(lists)[zone]
            _picks, counts = tzp.day_rows(panel, item, met)
            pool = item.short if zone == tzp.SHORT else item.candidate
            days.append(
                {
                    "day": item.day,
                    "pool": [pick.instrument_id for pick in pool],
                    "before": [pick.instrument_id for pick in lists[zone]],
                    "after": [
                        row["pick"].instrument_id
                        for row in rows
                        if row["status"] == tzp.PICK
                    ],
                    "rows": rows,
                    "met": met,
                    "counts": counts,
                }
            )
    finally:
        session.close()
        engine.dispose()
    return days, short


def zone_rows(panel: Any, zone: str, days: list[dict[str, Any]]) -> list[dict]:
    """picks.csv: each signal date's zone list before the de-duplication,
    each name ``pick`` (bought) or ``also_meets`` (kept in a longer zone,
    not bought), its rank in the zone and in the pool."""

    out = []
    for item in days:
        for row in item["rows"]:
            pick = row["pick"]
            exchange, symbol, _ = panel.symbols.get(pick.instrument_id, ("", "", ""))
            trend = zone == tzp.TREND_ZONE
            out.append(
                {
                    "signal_date": item["day"].isoformat(),
                    "rank": row["zone_rank"],
                    "exchange": exchange,
                    "symbol": symbol,
                    "status": row["status"],
                    "kept_zone": row["kept_zone"],
                    "also_meets": "+".join(row["also"]),
                    "trend_met": (
                        ("1" if pick.instrument_id in item["met"] else "0")
                        if trend
                        else ""
                    ),
                    "pool_size": len(item["pool"]),
                    "tie": pick.rank,
                }
            )
    return out


def three_zone_pool(
    db: Path, entry: dict[str, Any], since: date, cutoff: date | None, out: Path
) -> dict[str, Any]:
    """A zone of three_zone_preview 第 1 版 forward (#1712): the copy read as
    that tool reads it (``LOAD_DAYS`` before the start, the capital
    reduction stops), each signal date's zones (``zone_days``), the
    delisting exits (``last_bars``, ``exit_quote``, ``tradable_picks``) and
    ``simulate`` at the zone's K for its names after the de-duplication
    (not refilled: a day left empty is cash), for its pool, all of it (the
    benchmark), and, listed only, for its names before (the short pool's
    top 5, CC3's top 5; the swing zone's are the same)."""

    code = entry["code"]
    zone = TZ_ZONES[code]
    sizing = zone_sizing(code)
    market = pr.load_market(
        db,
        since - timedelta(days=tzp.LOAD_DAYS),
        out / RAW_DIR_NAME,
        end=_end(db, since, cutoff),
        capital_reduction=tzp.CAPITAL_REDUCTION,
    )
    panel = market.panel
    last, signals = _signal_window(panel.sessions, since, cutoff)
    run = _empty_run(panel, last, signals)
    run["sizing"] = sizing
    run["pool"] = {"list_dates": 0, "no_pool": [], "mean_size": None}
    run["zone_days"] = []
    if zone != tzp.SWING:
        run["reference_returns"] = []
    if not signals:
        return run
    days, short = zone_days(market, db, signals, code)
    sizes = [len(item["pool"]) for item in days]
    run["pool"] = {
        "list_dates": len(days),
        "no_pool": short,
        "mean_size": statistics.fmean(sizes) if sizes else None,
    }
    run["zone_days"] = [item["counts"] for item in days]
    first = signals[0] + 1
    ended = tzp.bb.last_bars(panel, r60.statuses_of(db))
    position = {day: k for k, day in enumerate(panel.sessions)}
    buys = [position[item["day"]] + 1 for item in days]
    gone = {code: Counter(), POPULATION: Counter(), REFERENCE: Counter()}

    def tradable(key: str, part: str) -> dict[int, list[int]]:
        lists = dict(zip(buys, (item[part] for item in days)))
        return tzp.bb.tradable_picks(lists, ended, gone[key])

    planned = SimpleNamespace(
        picks=tradable(code, "after"),
        population=tradable(POPULATION, "pool"),
        rows=zone_rows(panel, zone, days),
        coverage={},
    )
    quote = tzp.bb.exit_quote(market, ended)
    run = _simulated(run, code, sizing, planned, quote, first, last)
    if zone != tzp.SWING:
        reference = pr.simulate(
            tradable(REFERENCE, "before"),
            quote,
            first,
            last,
            sizing["hold"],
            sizing["top"],
        )
        run["reference_returns"] = pr.daily_returns(reference.equity)
        run["reference_invested"] = reference.invested
        run["reference_turnover"] = er._turnover(reference)
    for key, counts in gone.items():
        if key in run["counts"]:
            run["counts"][key].update(counts)
    return run


# --- the three zones' decision table (#1695 決策條件, #1712 決定 7894941365) -----

# 第 1 點 as it stands, not run again (#1 決定 7893786699 第 4 點)
TZ_CONDITION_1 = {
    "TZS": (
        "短線池前 5（#1604 基線 S0）不是登記的假設，驗證段沒有跑；探索段對加權指數 t −4.31"
        "（backtest_data.md「三區預覽」）"
    ),
    "TZT": (
        "CC3 驗證段對同池 t 1.41 < 3.511（evidence.md「第六十輪探索段與驗證段結果」，"
        "#1703 驗證段 7892795012）"
    ),
    "TZW": (
        "候選池前 5 名（K＝20）不是登記的假設；驗證段對同池 t 2.15 < 3.504"
        "（evidence.md「第五十九輪探索段與驗證段結果」，#1607）"
    ),
}
TZ_CONDITION_1_SOURCE = (
    "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7893786699"
)
# 第 4 點's direction: the validation segment's excess over the same pool
# (daily mean in bps), None where no validation was run
TZ_VALIDATION = {
    "TZS": None,
    "TZT": {
        "mean_bps": 3.88,
        "t": 1.41,
        "source": "evidence.md 第六十輪探索段與驗證段結果（#1703 驗證段 7892795012）",
    },
    "TZW": {
        "mean_bps": 4.15,
        "t": 2.15,
        "source": "evidence.md 第五十九輪探索段與驗證段結果（#1607，#1604 前 5 名的驗證段）",
    },
}
TZ_DRAWDOWN_LIMIT = -0.05  # 第 2 點: 5 points deeper or more fails (#1608)
TZ_OVERLAP_LIMIT = 0.5  # 第 3 點: above 50% is merged
# 第 3 點's adjacent pairs of each zone (three_zone_preview.OVERLAPS)
TZ_ADJACENT = {
    zone: [f"{a}_{b}" for a, b, adjacent in tzp.OVERLAPS if adjacent and zone in (a, b)]
    for zone in tzp.ORDER
}
HOLDS = "成立"
FAILS = "不成立"
SHORT_SAMPLE = "樣本不足"
CANNOT = "無法判定"
TZ_PROPOSAL = "提案只能寫併區、留在研究預覽或不做（#1 決定 7893786699 第 4 點）"


def net_expectancy(positions: list[Any]) -> dict[str, Any]:
    """Each sold buy's return net of every cost (``paid_return``), averaged;
    the unsold and the buys without cash are not counted (backtest_data.md
    輸出與指標)."""

    values = [
        value for value in (pr.paid_return(p) for p in positions) if value is not None
    ]
    return {"trades": len(values), "mean": statistics.fmean(values) if values else None}


SAME_BEFORE = "去重前與去重後相同（波段是持有期最長的一區，名單不會被移走）"


def zone_facts(run: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """The zone's counts and overlaps (``tzp.stats`` over the signal dates'
    ``day_rows`` counts), its net expectancy and its names before the
    de-duplication (listed only)."""

    code = result["entry"]["code"]
    zone = TZ_ZONES[code]
    counted = tzp.stats(run["zone_days"])
    if zone == tzp.SWING:
        before: dict[str, Any] = {"same": True, "note": SAME_BEFORE}
    else:
        returns = run["reference_returns"]
        before = {
            "same": False,
            "note": "去重前的名單（{}）：只列出".format(
                "短線池照池的名次前 5，S0" if zone == tzp.SHORT else "CC3 的前 5"
            ),
            "absolute_mean": statistics.fmean(returns) if returns else None,
            "curve": pr.curve_metrics(
                returns,
                run.get("reference_invested", [0.0]),
                run.get("reference_turnover", [0.0]),
            ),
        }
    return {
        "zone": zone,
        "name": tzp.ZONES[zone]["name"],
        "span": tzp.ZONES[zone]["span"],
        "hold": tzp.ZONES[zone]["hold"],
        "label": tzp.LABEL,
        "counts": counted["zones"][zone],
        "overlaps": counted["overlaps"],
        "net_expectancy": net_expectancy(run["positions"]),
        "before": before,
    }


def zone_decision(code: str, result: dict[str, Any]) -> dict[str, Any]:
    """#1695 決策條件 for one zone: each point's status and numbers; before
    ``min_days`` sessions, points 2～4 are 樣本不足 and only listed."""

    days, enough = result["days"], result["days"] >= result["min_days"]
    zone = TZ_ZONES[code]
    curves = result["curves"]
    mine = curves[display(result["watch"])].get("max_drawdown")
    pool = curves[POPULATION].get("max_drawdown")
    gap = None if mine is None or pool is None else mine - pool
    if not enough:
        drawdown = SHORT_SAMPLE
    elif gap is None:
        drawdown = CANNOT
    else:
        drawdown = FAILS if round(gap, 12) <= TZ_DRAWDOWN_LIMIT else HOLDS
    shares = {key: result["zone"]["overlaps"][key]["mean"] for key in TZ_ADJACENT[zone]}
    if not enough:
        overlap = SHORT_SAMPLE
    elif any(value is None for value in shares.values()):
        overlap = CANNOT
    else:
        overlap = FAILS if any(v > TZ_OVERLAP_LIMIT for v in shares.values()) else HOLDS
    net = result["zone"]["net_expectancy"]["mean"]
    excess = result["excess"][POPULATION]["mean"]
    validation = TZ_VALIDATION[code]
    if validation is None:
        direction = "無法判定（驗證段沒有跑）"
    elif excess is None:
        direction = CANNOT
    else:
        direction = "一致" if (excess > 0) == (validation["mean_bps"] > 0) else "不一致"
    if not enough:
        forward = SHORT_SAMPLE
    elif net is None or validation is None or excess is None:
        forward = CANNOT
    else:
        forward = HOLDS if net > 0 and direction == "一致" else FAILS
    return {
        "days": days,
        "min_days": result["min_days"],
        "points": {
            "1": {
                "status": FAILS,
                "text": TZ_CONDITION_1[code],
                "source": TZ_CONDITION_1_SOURCE,
            },
            "2": {
                "status": drawdown,
                "max_drawdown": mine,
                "pool_max_drawdown": pool,
                "gap": gap,
            },
            "3": {"status": overlap, "overlaps": shares},
            "4": {
                "status": forward,
                "days": days,
                "net_expectancy": net,
                "excess_mean": excess,
                "direction": direction,
                "validation": validation,
            },
        },
        "proposal": TZ_PROPOSAL,
    }


ENGINES: dict[str, Callable[..., dict[str, Any]]] = {
    "explore_research": explore_daily,
    "round10_research": round10_portfolio,
    "round15_research": round15_events,
    "round17_research": round17_events,
    "round59_research": round59_pool,
    "round60_research": round60_pool,
    TZ_SOURCE: three_zone_pool,
    SCREEN_SOURCE: screen_swap,
    F2_SCREEN_SOURCE: f2_screen_swap,
}
# The source's columns of picks.csv and lines of 資料覆蓋 (each its own tool's)
PICK_FIELDS: dict[str, Callable[[str, dict[str, Any]], tuple[str, ...]]] = {
    "explore_research": lambda code, spec: er.used_features(spec),
    "round10_research": lambda code, spec: r10.PICK_FIELDS[code],
    "round15_research": lambda code, spec: r15.PICK_FIELDS[code],
    "round17_research": lambda code, spec: r17.PICK_FIELDS[code],
    "round59_research": lambda code, spec: (*spec["factors"], "score", "pool_size"),
    "round60_research": lambda code, spec: ("met", "pool_size"),
    TZ_SOURCE: lambda code, spec: (
        "status",
        "kept_zone",
        "also_meets",
        "trend_met",
        "pool_size",
    ),
    SCREEN_SOURCE: lambda code, spec: (
        "status",
        *er.used_features(definition(spec["base"])),
        spec["signal"],
    ),
    F2_SCREEN_SOURCE: lambda code, spec: (
        "status",
        *r10.PICK_FIELDS[spec["base"]],
        spec["signal"],
    ),
}
COVERAGE_LINES: dict[str, Callable[[str, dict[str, Any]], list[str]]] = {
    "explore_research": er.coverage_lines,
    "round10_research": r10.portfolio_coverage_lines,
    "round15_research": r15.coverage_lines,
    "round17_research": r17.coverage_lines,
    "round59_research": lambda code, cov: r59.coverage_table(cov),
    "round60_research": lambda code, cov: r60.coverage_table(cov),
    TZ_SOURCE: lambda code, cov: [],  # its counts are 三區預覽's own section
    SCREEN_SOURCE: screen_coverage_lines,
    F2_SCREEN_SOURCE: lambda code, cov: swap_coverage_lines(
        f2_screen_definition(code), cov
    ),
}


REFERENCE = "reference"


# --- #1343: held through a capital reduction stop (listed only) ---------------------
# The frozen rows' panels are not adjusted for the capital reduction stops
# (#1340 決定 7472424423): each position whose holding (the buy session to the
# sale, the segment's cutoff when unsold) contains a ``trading_halts`` row's
# halt_start is listed with the jump the stop puts in its prices.  Not in the
# verdict, not in any hash, not in summary.md／tables.json (their golden
# digests): ``listed/reductions.md``／``.json`` beside them.
LISTED_DIR = "listed"
REDUCTION_NOTE = (
    "持有中碰上減資停止買賣（#1343，只列出、不進判定、不進雜湊）：持有期間（買進那天到賣出那天，期末未賣的到 cutoff）"
    "碰上同一檔 `trading_halts` 任何一列（`halt_start` 落在持有期間內、`resume_date` 不晚於 cutoff）的筆數；"
    "假報酬＝官方恢復買賣參考價 ÷ 停止買賣前收盤 − 1（`portfolio_research.reduction_prices`），"
    "前瞻的價格沒有還原這段跳動，所以那一筆的報酬多了這麼多；讀不到參考價的只計數。只列名單的部位，不列母體"
)


def held_reductions(
    db: Path, panel: Any, positions: list[pr.Position], last: int
) -> dict[str, Any]:
    """The positions held through a stop and the fake returns (``REDUCTION_NOTE``);
    only the stops resumed on or before session ``last`` (the cutoff): a jump
    after it is not in the prices read."""

    sessions = panel.sessions
    con = lib.connect_read_only(db)
    try:
        stops: dict[int, list[pr.Reduction]] = {}
        until = sessions[last] if sessions else None
        for row in pr.load_reductions(con, until=until):
            if row.instrument_id is not None:
                stops.setdefault(row.instrument_id, []).append(row)
    finally:
        con.close()
    rows: list[dict[str, Any]] = []
    hit = 0
    for p in positions:
        begin = sessions[p.bought]
        end = sessions[p.sold if p.sold is not None else last]
        met = [
            s for s in stops.get(p.instrument_id, ()) if begin <= s.halt_start <= end
        ]
        hit += bool(met)
        exchange, symbol, _ = panel.symbols.get(p.instrument_id, ("", "", ""))
        for stop in met:
            rows.append(
                {
                    "account": p.account,
                    "exchange": exchange,
                    "symbol": symbol,
                    "bought": begin.isoformat(),
                    "sold": sessions[p.sold].isoformat() if p.sold is not None else "",
                    "how": p.how,
                    "halt_start": stop.halt_start.isoformat(),
                    "resume_date": stop.resume.isoformat(),
                    "reason_detail": stop.reason_detail,
                    "fake": stop.fake,
                }
            )
    fakes = [row["fake"] for row in rows if row["fake"] is not None]
    return {
        "positions": len(positions),
        "held": hit,
        "count": len(rows),
        "priced": len(fakes),
        "fake_sum": sum(fakes),
        "rows": rows,
    }


def reduction_lines(name: str, listing: dict[str, Any]) -> list[str]:
    lines = [
        f"### {name}",
        "",
        f"買進 {listing['positions']:,} 筆，持有中碰上減資停止買賣 {listing['held']:,} 筆"
        f"（{listing['count']:,} 次，讀得到參考價 {listing['priced']:,} 次，"
        f"假報酬合計 {_pct(listing['fake_sum'], 1)}）。",
    ]
    if listing["rows"]:
        lines += [
            "",
            "| 子帳戶 | 代號 | 買進 | 賣出 | `halt_start` | `resume_date` | 減資原因 | 假報酬 |",
            "| ---: | --- | --- | --- | --- | --- | --- | ---: |",
            *(
                f"| {r['account']} | {r['exchange']} {r['symbol']} | {r['bought']} "
                f"| {r['sold'] or '期末未賣'} | {r['halt_start']} | {r['resume_date']} "
                f"| {r['reason_detail'] or '—'} | {_pct(r['fake'], 1)} |"
                for r in listing["rows"]
            ),
        ]
    return lines


def write_reductions(out: Path, listings: dict[str, dict[str, Any]]) -> None:
    """``listed/reductions.json``／``.md``: one listing per row (a
    combination: one per component)."""

    folder = out / LISTED_DIR
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reductions.json").write_text(
        json.dumps(listings, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    lines = ["# 持有中碰上減資停止買賣", "", REDUCTION_NOTE, ""]
    for name, listing in listings.items():
        lines += [*reduction_lines(name, listing), ""]
    (folder / "reductions.md").write_text("\n".join(lines), encoding="utf-8")


def _last_index(run: dict[str, Any]) -> int:
    sessions = run["panel"].sessions
    cutoff = run.get("cutoff")
    if cutoff is None:
        return len(sessions) - 1
    return sessions.index(date.fromisoformat(cutoff))


# --- the combinations (#1316) ------------------------------------------------------


def component_series(run: dict[str, Any]) -> dict[str, Any]:
    """What a combination reads of a component's run (its own row's engine):
    by session, its daily returns, its population's, both invested shares
    and turnovers, and the session of its first buy (None: none yet)."""

    dates = run["dates"]
    mine, population = run["returns"]
    bought = [p.bought for p in run["positions"]]
    sessions = run["panel"].sessions
    return {
        "dates": list(dates),
        "returns": dict(zip(dates, mine)),
        "population": dict(zip(dates, population)),
        "invested": (
            dict(zip(dates, run["invested"][0])),
            dict(zip(dates, run["invested"][1])),
        ),
        "turnover": (
            dict(zip(dates, run["turnover"][0])),
            dict(zip(dates, run["turnover"][1])),
        ),
        "first_buy": sessions[min(bought)] if bought else None,
    }


def combine(
    dates: list[date], components: dict[str, dict[str, Any]], weights: dict[str, float]
) -> dict[str, Any]:
    """The combination on ``dates`` (#1316 決定 7451814057 第 2、3 點): each
    session the weighted sum of the components' daily returns, back to the
    weights every session; a component before its own first buy (or without
    a return that session) holds cash, 0 on both sides; the benchmark is the
    same sum of the components' population returns."""

    out: dict[str, Any] = {
        "returns": [],
        "benchmark": [],
        "invested": ([], []),
        "turnover": ([], []),
        "held": {key: [] for key in components},
        "parts": {key: ([], []) for key in components},
    }
    for day in dates:
        mine = other = held_mine = held_other = turned_mine = turned_other = 0.0
        for key, series in components.items():
            first = series["first_buy"]
            held = first is not None and day >= first and day in series["returns"]
            weight = weights[key]
            r = series["returns"][day] if held else 0.0
            b = series["population"][day] if held else 0.0
            out["held"][key].append(held)
            out["parts"][key][0].append(r)
            out["parts"][key][1].append(b)
            mine += weight * r
            other += weight * b
            if held:
                held_mine += weight * series["invested"][0][day]
                held_other += weight * series["invested"][1][day]
                turned_mine += weight * series["turnover"][0][day]
                turned_other += weight * series["turnover"][1][day]
        out["returns"].append(mine)
        out["benchmark"].append(other)
        out["invested"][0].append(held_mine)
        out["invested"][1].append(held_other)
        out["turnover"][0].append(turned_mine)
        out["turnover"][1].append(turned_other)
    return out


def underwater_days(returns: list[float]) -> int | None:
    """The longest run of sessions closing below the curve's previous peak."""

    if not returns:
        return None
    level = peak = 1.0
    longest = current = 0
    for value in returns:
        level *= 1.0 + value
        if level < peak:
            current += 1
            longest = max(longest, current)
        else:
            peak, current = level, 0
    return longest


def correlation(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    try:
        return statistics.correlation(xs, ys)
    except statistics.StatisticsError:  # a constant series
        return None


def combo_listed(combined: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    """決定 第 6 點, listed only: each component on the sessions it holds
    (its excess, drawdown, days under water) and every pair's correlation of
    daily excess on the sessions both hold."""

    excess = {}
    parts = {}
    for key in keys:
        held = combined["held"][key]
        mine, other = combined["parts"][key]
        returns = [r for r, h in zip(mine, held) if h]
        excess[key] = [r - b for r, b, h in zip(mine, other, held) if h]
        parts[key] = {
            "held_days": len(returns),
            "excess": pr.excess_metrics(excess[key]),
            "max_drawdown": pr.max_drawdown(returns),
            "underwater_days": underwater_days(returns),
        }
    pairs = []
    for at, a in enumerate(keys):
        for b in keys[at + 1 :]:
            both = [
                (ra - pa, rb - pb)
                for ra, pa, ha, rb, pb, hb in zip(
                    *combined["parts"][a],
                    combined["held"][a],
                    *combined["parts"][b],
                    combined["held"][b],
                )
                if ha and hb
            ]
            pairs.append(
                {
                    "a": a,
                    "b": b,
                    "days": len(both),
                    "correlation": correlation(
                        [x for x, _ in both], [y for _, y in both]
                    ),
                }
            )
    return {"parts": parts, "pairs": pairs}


def run_combo(
    db: Path,
    name: str,
    out: Path,
    start: date,
    cutoff: date | None,
    command: str,
    started: float,
) -> dict[str, Any]:
    """A combination forward: each component's own row run (its engine, its
    ``since``, this cutoff), one after the other, kept only as
    ``component_series``; then ``combine`` on the sessions from ``start``."""

    entry = WATCHES[name]
    spec = COMBOS[entry["code"]]
    keys = list(spec["components"])
    weights = {key: 1.0 / len(keys) for key in keys}
    components: dict[str, dict[str, Any]] = {}
    listings: dict[str, dict[str, Any]] = {}
    filled: dict[str, dict[str, Any]] = {}
    panel, last = None, None
    for key in keys:
        own = WATCHES[key]
        run = ENGINES[own["source"]](db, own, own["since"], cutoff, out)
        components[key] = component_series(run)
        if run.get("filled"):
            filled[key] = run["filled"]
        listings[key] = held_reductions(
            db, run["panel"], run["positions"], _last_index(run)
        )
        if panel is None:
            panel, last = run["panel"], run["cutoff"]
        del run
    sessions = panel.sessions if panel is not None else []
    end = date.fromisoformat(last) if last else None
    dates = [day for day in sessions if end is not None and start <= day <= end]
    combined = combine(dates, components, weights)
    if dates:
        position = {day: index for index, day in enumerate(sessions)}
        taiex = er._taiex(panel, position[dates[0]], position[dates[-1]])
    else:
        taiex = []
    mine, other = combined["returns"], combined["benchmark"]
    excess = {
        TAIEX: pr.excess_metrics([a - b for a, b in zip(mine, taiex) if b is not None]),
        POPULATION: pr.excess_metrics([a - b for a, b in zip(mine, other)]),
    }
    code = display(name)
    curves = {
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
        code: pr.curve_metrics(mine, combined["invested"][0], combined["turnover"][0]),
        POPULATION: pr.curve_metrics(
            other, combined["invested"][1], combined["turnover"][1]
        ),
    }
    curves[code]["underwater_days"] = underwater_days(mine)
    curves[POPULATION]["underwater_days"] = underwater_days(other)
    listed = combo_listed(combined, keys)
    result = {
        "version": VERSION,
        "design": DESIGN,
        "watch": name,
        "kind": entry["kind"],
        "note": KIND_NOTES[entry["kind"]],
        "entry": output_entry(entry),
        "definition": combo_definition(entry["code"]),
        "command": command,
        "tool_commit": er.tool_commit(),
        "copy": pr.copy_facts(db),
        "rule": {
            "slippage_bps": pr.SLIPPAGE * 10_000,
            "fee": pr.FEE,
            "tax": pr.TAX,
            "min_t": pr.MIN_T,
        },
        "since": start.isoformat(),
        "cutoff": last,
        "first_signal": None,  # no list of its own: its components' are theirs
        "first_session": dates[0].isoformat() if dates else None,
        "last_session": dates[-1].isoformat() if dates else None,
        "signal_days": len(dates),
        "days": len(dates),
        "min_days": entry["min_days"],
        "verdict": pr.forward_judge(excess[POPULATION], entry["min_days"]),
        "excess": excess,
        "absolute": {
            "days": len(mine),
            "mean": statistics.fmean(mine) if mine else None,
        },
        "curves": curves,
        "weights": weights,
        "components": {
            key: {
                **{field: WATCHES[key][field] for field in COMPONENT_FIELDS},
                "kind": WATCHES[key]["kind"],
                "weight": weights[key],
                "first_buy": (
                    components[key]["first_buy"].isoformat()
                    if components[key]["first_buy"]
                    else None
                ),
                **listed["parts"][key],
            }
            for key in keys
        },
        "pairs": listed["pairs"],
    }
    if filled:  # P2's and A1's snapshot rows (#1986)
        result["filled"] = filled
    result["elapsed_seconds"] = time.monotonic() - started
    result["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    write_combo_outputs(out, result, dates, combined, panel)
    write_reductions(out, listings)
    return {
        "out": str(out.resolve()),
        "watch": name,
        "days": result["days"],
        "min_days": result["min_days"],
        "verdict": result["verdict"],
        "elapsed_seconds": round(result["elapsed_seconds"], 1),
    }


def combo_markdown(result: dict[str, Any]) -> str:
    name, entry, spec = display(result["watch"]), result["entry"], result["definition"]
    days, threshold = result["days"], result["min_days"]
    e, a = result["excess"], result["absolute"]
    if not days:
        verdict = (
            f"**樣本不足（起日後還沒有交易日）**：累積 0／{threshold} 日，"
            f"數字不是判定，滿 {threshold} 日才判定"
        )
    elif result["verdict"] == "樣本不足":
        verdict = (
            f"**樣本不足（累積 {days}／{threshold} 日）**：數字不是判定，滿 {threshold} 日"
            "才判定"
        )
    else:
        verdict = f"**{result['verdict']}**（累積 {days} 日，`forward_judge`）"
    parts = result["components"]
    members = "、".join(
        f"{key}（{c['source']} 第 {c['source_version']} 版的 {c['code']}，{c['kind']}，"
        f"起日 {c['since']}）"
        for key, c in parts.items()
    )
    share = lib.num(1.0 / len(parts), 2) if parts else "—"
    lines = [
        f"# {name} {entry['kind']}的前瞻紀錄（forward_watch 第 {result['version']} 版，"
        f"#{result['design']}）",
        "",
        f"- 對加權指數超額（只列出）：日均 {_pct(e[TAIEX]['mean'], 3)}，t {_t(e[TAIEX]['t'])}，"
        f"{e[TAIEX]['days']} 日",
        f"- 對母體超額：日均 {_pct(e[POPULATION]['mean'], 3)}，t {_t(e[POPULATION]['t'])}，"
        f"累積 {days} 日",
        f"- 判定：{verdict}；{result['note']}",
        f"- 定義：forward_watch 第 {entry['source_version']} 版的 {entry['code']}"
        f"（{spec['label']}），定義雜湊 `{entry['definitions_sha256']}`；"
        f"登記 {entry['registered']}",
        f"- 成分：{members}；各自照自己那一列跑（定義、雜湊、引擎、成本與起日），cutoff 用組合的",
        f"- 合成：每個交易日的組合報酬是各成分日報酬 × {share} 的和，每天回到等權，"
        "成分之間的再平衡不計成本（假設）；成分在自己第一筆買進以前算沒有部位，"
        "那一份在組合與基準兩邊都記 0（現金）；基準是各成分母體的日報酬照同樣的權重與規則合成",
        f"- 窗口：前瞻起日 {result['since']}（之前的日子不算）；有報酬的交易日 "
        f"{result['first_session'] or '—'}～{result['last_session'] or '—'}，"
        f"cutoff {result['cutoff'] or '—'}",
        f"- 副本：最新交易日 {result['copy']['latest']}，alembic `{result['copy']['alembic']}`，"
        f"檔案時間 {result['copy']['mtime']}",
        f"- 判定表（由上往下）：樣本不足（< {threshold} 日）→ 通過（超額日均 > 0 且 t ≥ 2）"
        "→ 輸給基準（< 0 且 t ≤ −2）→ 方向一致但不顯著（> 0）→ 沒有優勢",
        f"- 耗時 {result.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(result.get('peak_memory_gb'), 2)} GB",
        f"- 重現：`{result['command']}`",
        "",
        "## 數字（至今）",
        "",
        "| 量 | 日數 | 日均 | 年化 | t |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| 超額（對加權指數，只列出） | {e[TAIEX]['days']} | {_pct(e[TAIEX]['mean'], 3)} "
        f"| {_pct(e[TAIEX]['annual'])} | {_t(e[TAIEX]['t'])} |",
        f"| 超額（對合成的母體） | {e[POPULATION]['days']} | {_pct(e[POPULATION]['mean'], 3)} "
        f"| {_pct(e[POPULATION]['annual'])} | {_t(e[POPULATION]['t'])} |",
        f"| 絕對報酬（扣成本，只列出） | {a['days']} | {_pct(a['mean'], 3)} "
        f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
        "",
        "## 資金曲線（只列出）",
        "",
        "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 最長水下日數 | 平均投入 | 年化換手 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    labels = {
        TAIEX: "加權指數（價格指數）",
        name: name,
        POPULATION: "母體（合成的基準）",
    }
    for key in (TAIEX, name, POPULATION):
        c = result["curves"][key]
        under = c.get("underwater_days")
        held = (
            "| — | — | — |"
            if key == TAIEX
            else f"| {'—' if under is None else under} | {_pct(c.get('invested'), 1)} "
            f"| {lib.num(c.get('turnover'), 1)} |"
        )
        lines.append(
            f"| {labels[key]} | {c['days']} | {_pct(c.get('annual'))} "
            f"| {_pct(c.get('volatility'))} | {_pct(c.get('max_drawdown'))} " + held
        )
    lines += [
        "",
        "## 成分（只列出）",
        "",
        "窗口內、各成分有部位的交易日（第一筆買進起）。",
        "",
        "| 成分 | 權重 | 自己的起日 | 第一筆買進 | 有部位的日數 | 對母體超額日均 | t "
        "| 最大回撤 | 最長水下日數 |",
        "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, c in parts.items():
        under = c["underwater_days"]
        lines.append(
            f"| {key} | {lib.num(c['weight'], 2)} | {c['since']} | {c['first_buy'] or '還沒有'} "
            f"| {c['held_days']} | {_pct(c['excess']['mean'], 3)} | {_t(c['excess']['t'])} "
            f"| {_pct(c['max_drawdown'])} | {'—' if under is None else under} |"
        )
    lines += [
        "",
        "## 成分兩兩的日超額相關（只列出）",
        "",
        "各成分的日超額（成分日報酬 − 它的母體日報酬），只用兩邊都有部位的交易日；"
        "少於 2 日或一邊是常數寫「—」。",
        "",
        "| 成分 | 日數 | 相關係數 |",
        "| --- | ---: | ---: |",
    ]
    for pair in result["pairs"]:
        lines.append(
            f"| {pair['a']}–{pair['b']} | {pair['days']} | {_t(pair['correlation'])} |"
        )
    lines.append("")
    for key, quarters in result.get("filled", {}).items():
        lines += [f"{FILLED_TITLE}：{key}", "", *fs.lines(quarters), ""]
    return "\n".join(lines)


def write_combo_outputs(
    out: Path,
    result: dict[str, Any],
    dates: list[date],
    combined: dict[str, Any],
    panel: Any,
) -> None:
    """summary.md, tables.json and equity.csv (the combination, its benchmark,
    TAIEX's close and each component's returns as combined, 0 when it holds
    no position); no picks.csv or trades.csv: the lists are the components'."""

    name = display(result["watch"])
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(combo_markdown(result), encoding="utf-8")
    keys = list(result["components"])
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "date",
                name,
                POPULATION,
                "taiex_close",
                *(
                    column
                    for key in keys
                    for column in (f"{key}_held", f"{key}_return", f"{key}_population")
                ),
            ]
        )
        level = benchmark = 1.0
        for at, day in enumerate(dates):
            level *= 1.0 + combined["returns"][at]
            benchmark *= 1.0 + combined["benchmark"][at]
            row = [
                day.isoformat(),
                f"{level:.8f}",
                f"{benchmark:.8f}",
                panel.index_close.get(day) if panel is not None else None,
            ]
            for key in keys:
                mine, other = combined["parts"][key]
                row += [
                    int(combined["held"][key][at]),
                    f"{mine[at]:.10f}",
                    f"{other[at]:.10f}",
                ]
            writer.writerow(row)


# --- the run ---------------------------------------------------------------------


def study(run: dict[str, Any], name: str, min_days: int) -> dict[str, Any]:
    mine, others = run["returns"]
    taiex = run["taiex"]
    excess = {
        TAIEX: pr.excess_metrics([a - b for a, b in zip(mine, taiex) if b is not None]),
        POPULATION: pr.excess_metrics([a - b for a, b in zip(mine, others)]),
    }
    if "reference_returns" in run:  # P2 第 7 點, A1 第 8 點: listed, not judged
        excess[REFERENCE] = pr.excess_metrics(
            [a - b for a, b in zip(mine, run["reference_returns"])]
        )
    curves = {
        TAIEX: pr.curve_metrics([v for v in taiex if v is not None], [1.0], [0.0]),
        name: pr.curve_metrics(mine, run["invested"][0], run["turnover"][0]),
        POPULATION: pr.curve_metrics(others, run["invested"][1], run["turnover"][1]),
    }
    return {
        "days": len(run["dates"]),
        "min_days": min_days,
        "verdict": pr.forward_judge(excess[POPULATION], min_days),
        "excess": excess,
        "absolute": {
            "days": len(mine),
            "mean": statistics.fmean(mine) if mine else None,
        },
        "curves": curves,
        "win": run.get("win"),
        "counts": run["counts"],
        "coverage": run["coverage"],
    }


def run_watch(
    db: Path,
    name: str,
    out: Path,
    cutoff: date | None = None,
    since: date | None = None,
    command: str = "",
) -> dict[str, Any]:
    """Run object ``name`` forward and write ``out``.

    ``since`` replaces the frozen start for the tests only; the command line
    has no way to set it.
    """

    started = time.monotonic()
    entry = WATCHES[name]
    start = since or entry["since"]
    out.mkdir(parents=True, exist_ok=True)
    if entry["source"] == COMBO_SOURCE:
        return run_combo(db, name, out, start, cutoff, command, started)
    run = ENGINES[entry["source"]](db, entry, start, cutoff, out)
    code = display(name)
    # the engine counts under the source's code (X2); the report under the
    # object's (H2, also for H2-product: ``display``), as its curve and its
    # equity column
    run["counts"] = {
        (code if key == entry["code"] else key): value
        for key, value in run["counts"].items()
    }
    dates = run["dates"]
    spec = definition(name)
    result = {
        "version": VERSION,
        "design": DESIGN,
        "watch": name,
        "kind": entry["kind"],
        "note": KIND_NOTES[entry["kind"]],
        "entry": output_entry(entry),
        "definition": spec,
        "command": command,
        "tool_commit": er.tool_commit(),
        "copy": pr.copy_facts(db),
        "rule": {
            "slippage_bps": pr.SLIPPAGE * 10_000,
            "fee": pr.FEE,
            "tax": pr.TAX,
            "min_t": pr.MIN_T,
        },
        "since": start.isoformat(),
        "cutoff": run["cutoff"],
        "first_signal": run["rows"][0]["signal_date"] if run["rows"] else None,
        "first_session": dates[0].isoformat() if dates else None,
        "last_session": dates[-1].isoformat() if dates else None,
        "signal_days": run["signal_days"],
        **study(run, code, entry["min_days"]),
    }
    if "overlap" in run:  # F2 第 6 點: its list's overlap with H2's, listed only
        result["overlap"] = run["overlap"]
    if "next_deadline" in run:  # the event-day engine (P2, A1)
        result["next_deadline"] = run["next_deadline"].isoformat()
        # P2 第 6 點 (K2's and X4's), A1 第 7 點 (X8's): listed only
        result["overlaps"] = run["overlaps"]
        result["rebalances"] = run["rebalances"]
    if run.get("filled"):  # the snapshot rows read elsewhere (#1986)
        result["filled"] = run["filled"]
    if "pool" in run:  # an ordering of the pool (BZ1, CC3): its N, K and pools
        result["sizing"] = dict(run["sizing"])
        result["pool"] = run["pool"]
    if "against_base" in run:  # a screened change of H2's list (#2007)
        result["against_base"] = run["against_base"]
    if "no_list" in run:  # the dates before F2's first full list (#2031)
        result["no_list"] = run["no_list"]
        result["first_list"] = result["first_signal"]
    if entry["source"] == TZ_SOURCE:  # a zone of the three (#1712)
        result["zone"] = zone_facts(run, result)
        result["decision"] = zone_decision(name, result)
    result["elapsed_seconds"] = time.monotonic() - started
    result["peak_memory_gb"] = lib._load("backtest_research").peak_memory_gb()
    write_outputs(out, result, run)
    write_reductions(
        out,
        {code: held_reductions(db, run["panel"], run["positions"], _last_index(run))},
    )
    return {
        "out": str(out.resolve()),
        "watch": name,
        "days": result["days"],
        "min_days": result["min_days"],
        "verdict": result["verdict"],
        "elapsed_seconds": round(result["elapsed_seconds"], 1),
    }


# --- the report ------------------------------------------------------------------

VOLATILE_KEYS = ("command", "tool_commit", "elapsed_seconds", "peak_memory_gb")


def _pct(value: float | None, digits: int = 2) -> str:
    return lib.pct(value, digits)


def _t(value: float | None) -> str:
    return lib.num(value, 2)


# How an ordering of the pool picks its list (BZ1, CC3), then its benchmark
POOL_RULES = {
    "round59_research": (
        "名單是每個訊號日 #1604 重建的候選池（`backtest_baseline.rebuild_day`）照分數重排的"
        "前 N 名，"
    ),
    "round60_research": (
        "名單是每個訊號日 #1604 重建的候選池（`backtest_baseline.rebuild_day`）裡符合條件的先、"
        "其餘照池的名次（`round60_research.ordered`）的前 N 名，"
    ),
    TZ_SOURCE: (
        "名單是每個訊號日 `three_zone_preview` 第 1 版這一區去重後的名單（被移到持有期較長的區"
        "的不算、不遞補，當天沒有就是現金），"
    ),
}
POOL_BENCHMARK = (
    "下市、轉出的照最後收盤出場（`exit_quote`）；基準是同一引擎、同一天的同池全部"
    "（等權，登記的判定基準）"
)


FILLED_TITLE = "## 季報欄位換來源的列（只列出）"


def markdown(result: dict[str, Any]) -> str:
    name, entry, spec = display(result["watch"]), result["entry"], result["definition"]
    days, threshold = result["days"], result["min_days"]
    e, a = result["excess"], result["absolute"]
    events = "next_deadline" in result  # the event-day engine (P2, A1)
    pooled = "pool" in result  # an ordering of the pool (BZ1, CC3)
    # BZ1's and CC3's population is the same pool, all of it (#1607's and
    # #1701's judged benchmark)
    population = "同池全部" if pooled else "母體"
    # N and K: the source tool's for an ordering of the pool
    size = result["sizing"] if pooled else spec
    if events and not result["signal_days"]:
        verdict = (
            f"**樣本不足（起日後還沒有事件日）**：累積 {days}／{threshold} 日，下一個事件日 "
            f"{result['next_deadline']}（法定期限；當天或之後的第一個週一～週五交易日），"
            f"數字不是判定，滿 {threshold} 日才判定"
        )
    elif result.get("no_list") and not days:
        verdict = (
            f"**樣本不足（起日後還沒有名單）**：累積 0／{threshold} 日，"
            f"{result['no_list']:,} 個訊號日 {spec['base']} 都排不滿 "
            f"{spec['top'] + spec['swap']} 名；從第一個排得滿的訊號日起算，滿 "
            f"{threshold} 日才判定"
        )
    elif result["verdict"] == "樣本不足":
        verdict = (
            f"**樣本不足（累積 {days}／{threshold} 日）**：數字不是判定，滿 {threshold} 日"
            "才判定"
        )
    else:
        verdict = f"**{result['verdict']}**（累積 {days} 日，`forward_judge`）"
    if "against_base" in result:  # #2007 決定 8273321354 第 1 點
        verdict += (
            f"；這個判定看的是 {name} 有沒有贏過母體，不是 {name} 有沒有比 "
            f"{spec['base']} 好"
        )
    if events:
        hold = ""  # the label says it: 持有到下一個事件日
        trading = (
            "- 進出與成本：事件日 T 收盤後選名單，T+1 開盤買（+5 bps、手續費 0.1425%），"
            "下一個事件日收盤賣（−5 bps、手續費、證交稅 0.3%），一個帳戶（X7，"
            "`explore_research.simulate_events`）；基準是同一帳戶規則、同一組事件日的全部母體"
        )
        window = (
            f"- 窗口：前瞻起日 {result['since']}（之前的資料只當暖機，起日以前的事件日不買），"
            f"第一個事件日 {result['first_signal'] or '—'}（事件日 {result['signal_days']} 個），"
            f"下一個法定期限 {result['next_deadline']}；有淨值的交易日 "
            f"{result['first_session'] or '—'}～{result['last_session'] or '—'}，"
            f"cutoff {result['cutoff'] or '—'}"
        )
    else:
        hold = f"、K＝{size['hold']}"
        trading = (
            "- 進出與成本同「前瞻驗證 H1」：T+1 開盤買（+5 bps、手續費 0.1425%），成交那根算第 1 根、"
            f"第 {size['hold']} 根收盤賣（−5 bps、手續費、證交稅 0.3%），{size['hold']} 份子帳戶輪替；"
            + (
                POOL_RULES[entry["source"]] + POOL_BENCHMARK
                if pooled
                else "基準是同一引擎的每日全部母體"
            )
        )
        window = (
            f"- 窗口：前瞻起日 {result['since']}（之前的資料只當暖機），第一個訊號日 "
            f"{result['first_signal'] or '—'}；有淨值的交易日 {result['first_session'] or '—'}"
            f"～{result['last_session'] or '—'}，cutoff {result['cutoff'] or '—'}"
        )
    if "first_list" in result:  # #2031 決定 8312800727 第 1 點
        window += (
            f"\n- 第一個名單日：{result['first_list'] or '還沒有'}（起日後第一個 "
            f"{spec['base']} 排得滿 {spec['top'] + spec['swap']} 名的訊號日，{threshold} 日"
            f"從這天起算；在它之前有 {result['no_list']:,} 個交易日沒有名單）；由這份副本算出，"
            "和上個月不同時先查原因"
        )
    lines = [
        f"# {name} {entry['kind']}的前瞻紀錄（forward_watch 第 {result['version']} 版，"
        f"#{result['design']}）",
        "",
        # the TAIEX excess first, then the population's (前瞻監測與下架「每月」)
        f"- 對加權指數超額（只列出）：日均 {_pct(e[TAIEX]['mean'], 3)}，t {_t(e[TAIEX]['t'])}，"
        f"{e[TAIEX]['days']} 日",
        f"- 對{population}超額：日均 {_pct(e[POPULATION]['mean'], 3)}，"
        f"t {_t(e[POPULATION]['t'])}，累積 {days} 日",
        f"- 判定：{verdict}；{result['note']}",
        f"- 定義：{entry['source']} 第 {entry['source_version']} 版的 {entry['code']}"
        f"（{spec['label']}；N＝{size['top']}{hold}），定義雜湊 "
        f"`{entry['definitions_sha256']}`；登記 {entry['registered']}",
        window,
        f"- 副本：最新交易日 {result['copy']['latest']}，alembic `{result['copy']['alembic']}`，"
        f"檔案時間 {result['copy']['mtime']}",
        trading,
        f"- 判定表（由上往下）：樣本不足（< {threshold} 日）→ 通過（超額日均 > 0 且 t ≥ 2）"
        "→ 輸給基準（< 0 且 t ≤ −2）→ 方向一致但不顯著（> 0）→ 沒有優勢",
        f"- 耗時 {result.get('elapsed_seconds', 0):.0f} 秒，峰值記憶體 "
        f"{lib.num(result.get('peak_memory_gb'), 2)} GB",
        f"- 重現：`{result['command']}`",
        "",
        "## 數字（至今）",
        "",
        "| 量 | 日數 | 日均 | 年化 | t |",
        "| --- | ---: | ---: | ---: | ---: |",
        f"| 超額（對加權指數，只列出） | {e[TAIEX]['days']} | {_pct(e[TAIEX]['mean'], 3)} "
        f"| {_pct(e[TAIEX]['annual'])} | {_t(e[TAIEX]['t'])} |",
        f"| 超額（對{population}） | {e[POPULATION]['days']} | {_pct(e[POPULATION]['mean'], 3)} "
        f"| {_pct(e[POPULATION]['annual'])} | {_t(e[POPULATION]['t'])} |",
        *(
            [
                f"| 超額（對對照基準，只列出） | {e[REFERENCE]['days']} "
                f"| {_pct(e[REFERENCE]['mean'], 3)} | {_pct(e[REFERENCE]['annual'])} "
                f"| {_t(e[REFERENCE]['t'])} |"
            ]
            if REFERENCE in e
            else []
        ),
        f"| 絕對報酬（扣成本，只列出） | {a['days']} | {_pct(a['mean'], 3)} "
        f"| {_pct(None if a['mean'] is None else a['mean'] * pr.TRADING_DAYS)} | — |",
        "",
        "## 資金曲線（只列出）",
        "",
        "| 組合 | 日數 | 年化報酬 | 年化波動 | 最大回撤 | 平均投入 | 年化換手 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    labels = {
        TAIEX: "加權指數（價格指數）",
        name: name,
        POPULATION: f"{population}（基準）",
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
    counts = result["counts"].get(name, {})
    win = result.get("win") or {"rate": None, "won": 0, "bought": 0, "unsold": 0}
    lines += [
        "",
        f"勝率（買進的每一筆，期末未賣以最後收盤計）：{_pct(win['rate'], 1)}"
        f"（{win['won']:,}／{win['bought']:,}，期末未賣 {win['unsold']:,}）。",
        f"成交計數：買進 {counts.get('bought', 0):,}、漲停買不到 "
        f"{counts.get('limit_up', 0):,}、不可交易 {counts.get('not_tradable', 0):,}、"
        f"跌停順延 {counts.get('limit_down', 0):,}、停牌／缺日線順延 "
        f"{counts.get('sale_held', 0):,}、期末未賣 {counts.get('unsold', 0):,}"
        + (
            f"、子帳戶沒有現金不算買進 {counts['no_cash']:,}"
            if counts.get("no_cash")
            else ""
        )
        + (
            f"、買進日前已下市、轉出不買 {counts.get('gone_before_buy', 0):,}。"
            if pooled
            else "。"
        ),
        "",
    ]
    if pooled:
        p = result["pool"]
        no_pool = "、".join(p["no_pool"]) or "無"
        lines += [
            # the short zone's pool is the short pool (#1712)
            "## 短線池（只列出）"
            if result.get("zone", {}).get("zone") == tzp.SHORT
            else "## 候選池（只列出）",
            "",
            f"有池的訊號日 {p['list_dates']:,} 個，平均每日 {lib.num(p['mean_size'], 1)} 檔；"
            f"沒有池（不是加權指數交易日，或池回看不足 241 根）的訊號日：{no_pool}，"
            "那天的買進日兩邊都留現金。",
            "",
        ]
    if "overlap" in result:
        o = result["overlap"]
        lines += [
            "## 和 H2 的重疊（只列出）",
            "",
            r10.OVERLAP_NOTE + "。",
            "",
            f"前瞻起日至今平均：{_pct(o['mean'], 1)}（{o['days']:,} 個訊號日）。",
            "",
        ]
    if "against_base" in result:
        lines += against_base_lines(name, result["against_base"], spec)
    if events:
        notes = SOURCES[entry["source"]].OVERLAP_NOTE
        lines += [
            f"{notes[entry['code'] + '_reference']}。",
            "",
            "## 名單的重疊（只列出）",
            "",
        ]
        for key in EVENT_OVERLAPS[entry["code"]]:
            o = result["overlaps"][key]
            lines += [
                f"- {notes[key]}。前瞻起日至今平均：{_pct(o['mean'], 1)}"
                f"（{o['days']:,} 個事件日）。",
            ]
        lines.append("")
    if result["coverage"]:
        coverage = COVERAGE_LINES[entry["source"]](entry["code"], result["coverage"])
        lines += ["## 資料覆蓋", "", *coverage, ""]
    if "filled" in result:
        lines += [FILLED_TITLE, "", *fs.lines(result["filled"]), ""]
    if "zone" in result:  # a zone of the three (#1712)
        lines += zone_markdown(result)
    return "\n".join(lines)


def _interval(one: dict[str, Any], digits: int) -> str:
    """One block length's 95% interval in percentage points."""

    if "low" not in one:
        need = 2 * one["block"]
        return f"還沒有區間（{one['days']}／{need} 日）"
    return f"{100 * one['low']:+.{digits}f}～{100 * one['high']:+.{digits}f}"


def against_base_lines(
    name: str, against: dict[str, Any], spec: dict[str, Any] | None = None
) -> list[str]:
    """和 H2 的差: by the day and by the trade, no verdict."""

    spec = spec or screen_definition(name)
    base, hold = spec["base"], spec["hold"]
    daily, trades = against["daily"], against["trades"]
    began = "起日" if base == SCREEN_BASE else "第一個名單日"
    lines = [
        f"## {name} 減 {base}（只列出，不判定）",
        "",
        f"{base} 從 {name} 的{began}另跑一次，同一天、同一個引擎與成本；"
        f"和 `{base}` 那一列（起日較早）的數字不同。「還沒有區間」是日數不到兩個區塊。",
        "",
    ]
    if not daily:
        nothing = "交易日" if base == SCREEN_BASE else "名單"
        return [*lines, f"起日後還沒有{nothing}。", ""]
    lines += [
        "| 算法 | 日數 | 差（百分點） | 95% 區間（120 日區塊） | 95% 區間（60 日區塊） |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for label, days, mean, both, digits in (
        ("每日報酬", daily["days"], daily["mean"], daily["interval"], 3),
        (
            "每筆扣成本後（抱滿 60 日的名單日）",
            trades["dates"],
            (trades["gap"] or {}).get("mean"),
            (trades["gap"] or {}).get("interval"),
            2,
        ),
    ):
        cells = (
            [_interval(both["main"], digits), _interval(both["wide"], digits)]
            if both
            else ["—", "—"]
        )
        shown = "—" if mean is None else f"{100 * mean:+.{digits}f}"
        lines.append(f"| {label} | {days:,} | {shown} | {cells[0]} | {cells[1]} |")
    lines += [
        "",
        f"前 {hold} 個交易日部位還沒建滿，每日的差會被現金稀釋，和建滿以後不能直接比。",
    ]
    if base != SCREEN_BASE:  # #2031 決定 8312800727 第 2 點
        lines += [
            "",
            f"這裡的 {base} 和 `{base}` 那一列不是同一個：那一列從 "
            f"{WATCHES[base]['since']} 起算，含沒有名單、全部留現金的日子。",
        ]
    if trades["mine"]:
        lines += [
            "",
            f"每筆：{name} {_pct(trades['mine']['net'])}（勝率 "
            f"{_pct(trades['mine']['win_rate'], 1)}）、{base} "
            f"{_pct(trades['base']['net'])}（{_pct(trades['base']['win_rate'], 1)}）；"
            f"到期還沒賣掉、以最後收盤計的 {trades['overdue']:,} 筆。",
        ]
    return [*lines, ""]


OVERLAP_NAMES = {
    f"{a}_{b}": f"{tzp.ZONES[a]['name']}對{tzp.ZONES[b]['name']}"
    + ("" if adjacent else "（不相鄰，只列出）")
    for a, b, adjacent in tzp.OVERLAPS
}


def _bps(value: float | None) -> str:
    return "—" if value is None else f"{value * 10_000:+.2f} bps"


def zone_markdown(result: dict[str, Any]) -> list[str]:
    """三區預覽's section of a zone's summary.md: its counts, the overlaps
    before the de-duplication, the names before and #1695's decision table."""

    z, d = result["zone"], result["decision"]
    c, net = z["counts"], z["net_expectancy"]
    lines = [
        f"## 三區預覽（{z['label']}）",
        "",
        f"- 區：{z['name']}（{z['span']}，K＝{z['hold']}），名單是去重後的；"
        f"{z['before']['note']}",
        f"- 訊號日（有池）{result['pool']['list_dates']:,} 個：每天平均 "
        f"{lib.num(c['mean_after'], 2)} 檔（去重前 {lib.num(c['mean_before'], 2)}），"
        f"空缺 {c['empty_days']:,} 天，不足 {tzp.TOP} 檔 {c['under_top_days']:,} 天",
        f"- 淨期望（每筆扣全部成本，已賣出 {net['trades']:,} 筆，期末未賣不算）："
        f"{_pct(net['mean'])}",
    ]
    if not z["before"]["same"]:
        ref = result["excess"].get(REFERENCE, {})
        curve = z["before"]["curve"]
        lines.append(
            f"- 去重後對去重前超額（上面「對照基準」那列，只列出）：日均 "
            f"{_pct(ref.get('mean'), 3)}，t {_t(ref.get('t'))}；去重前絕對報酬日均 "
            f"{_pct(z['before']['absolute_mean'], 3)}，最大回撤 "
            f"{_pct(curve.get('max_drawdown'))}"
        )
    lines += [
        "",
        "重疊率（去重前、訊號日平均，`round60_research.share(短的區, 長的區)`；"
        "任一區當天空的不算）：",
        "",
        "| 兩區 | 平均 | 算入天數 | 不算的天數 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for key, o in z["overlaps"].items():
        lines.append(
            f"| {OVERLAP_NAMES[key]} | {_pct(o['mean'], 1)} | {o['days']:,} "
            f"| {o['skipped_days']:,} |"
        )
    p = d["points"]
    gap = p["2"]["gap"]
    shares = "、".join(
        f"{OVERLAP_NAMES[key]} {_pct(value, 1)}"
        for key, value in p["3"]["overlaps"].items()
    )
    forward = p["4"]
    validation = forward["validation"]
    seen = (
        ""
        if validation is None
        else f"（驗證段對同池 {validation['mean_bps']:+.2f} bps、t {validation['t']:.2f}，"
        f"{validation['source']}）"
    )
    head = (
        f"樣本不足（累積 {d['days']}／{d['min_days']} 日）：只列數字，不判"
        if d["days"] < d["min_days"]
        else f"累積 {d['days']} 日"
    )
    lines += [
        "",
        f"## 決策條件（#1695，{head}）",
        "",
        "| 點 | 判定 | 數字 |",
        "| --- | --- | --- |",
        f"| 1 探索段與驗證段都通過 | {p['1']['status']} | {p['1']['text']}；{p['1']['source']} |",
        f"| 2 最大回撤不比同池全部深 5 個百分點以上 | {p['2']['status']} | 本區 "
        f"{_pct(p['2']['max_drawdown'])}，同池全部 {_pct(p['2']['pool_max_drawdown'])}，"
        f"差 {_pct(gap)}（≤ −5.00% 不成立） |",
        f"| 3 和相鄰區的重疊率 ≤ 50% | {p['3']['status']} | {shares} |",
        f"| 4 向前 ≥ {d['min_days']} 日、淨期望 > 0、方向和驗證段一致 | {forward['status']} "
        f"| {forward['days']} 日；淨期望 {_pct(forward['net_expectancy'])}；對同池超額日均 "
        f"{_bps(forward['excess_mean'])}，方向{forward['direction']}{seen} |",
        "",
        f"{d['proposal']}。",
        "",
    ]
    return lines


def write_outputs(out: Path, result: dict[str, Any], run: dict[str, Any]) -> None:
    name = display(result["watch"])
    (out / "tables.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    panel = run["panel"]
    mine, population = run["equity"]
    with (out / "equity.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", name, POPULATION, "taiex_close"])
        for at, day in enumerate(run["dates"]):
            writer.writerow(
                [
                    day.isoformat(),
                    f"{mine[at]:.8f}",
                    f"{population[at]:.8f}",
                    panel.index_close.get(day),
                ]
            )
    fields = [
        "signal_date",
        "rank",
        "exchange",
        "symbol",
        *PICK_FIELDS[result["entry"]["source"]](
            result["entry"]["code"], result["definition"]
        ),
        "tie",
    ]
    with (out / "picks.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(run["rows"])
    sessions = panel.sessions
    with (out / "trades.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "account",
                "exchange",
                "symbol",
                "bought",
                "due",
                "sold",
                "how",
                "cost",
                "proceeds",
            ]
        )
        for p in run["positions"]:
            exchange, symbol, _ = panel.symbols.get(p.instrument_id, ("", "", ""))
            writer.writerow(
                [
                    p.account,
                    exchange,
                    symbol,
                    sessions[p.bought].isoformat(),
                    sessions[p.due].isoformat() if p.due < len(sessions) else "",
                    sessions[p.sold].isoformat() if p.sold is not None else "",
                    p.how,
                    f"{p.cost:.10f}",
                    "" if p.proceeds is None else f"{p.proceeds:.10f}",
                ]
            )


# --- the command -----------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="forward_watch.py", description=__doc__)
    parser.add_argument("--db", required=True, help="a copy_db.py copy of stock.db")
    parser.add_argument("--watch", required=True, choices=list(WATCHES))
    parser.add_argument("--out", required=True)
    parser.add_argument(
        "--cutoff",
        type=date.fromisoformat,
        default=None,
        help="last session valued (default: the copy's latest session)",
    )
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    problems += source_problems(args.watch)
    if not problems:  # reads the copy
        problems = ended_problems(db, args.watch, args.cutoff)
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        line = run_watch(
            db,
            args.watch,
            Path(args.out),
            cutoff=args.cutoff,
            command="python tools/research/forward_watch.py " + " ".join(argv),
        )
    except fs.MissingFields as stopped:  # no list, no table written (#1986)
        print(json.dumps({"stopped": str(stopped)}, ensure_ascii=False))
        return 3
    print(json.dumps(line, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
