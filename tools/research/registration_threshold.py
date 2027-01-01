"""How strong a daily-pick portfolio must be before registering it is worth it (#1916).

    python3.12 tools/research/registration_threshold.py [--sim-1827 cal_sim.json]
                                                        [--sim-1852 A1227.json]

For holdings of 5, 10 and 20 sessions: the cost, the independent samples and the true
annual IR at which both segments pass 20% of the time, under the version of
docs/spec/evidence.md 判定 that holding uses.  Closed form (t is normal with variance 1,
the segments are independent), the t conditions only: 「絕對報酬日均 > 0」 needs the
population's return and is not computed.  Reads no database and no return.

The table is for the next hypothesis, one more than ``CURRENT_REGISTERED``.
``--sim-1827`` and ``--sim-1852`` compare one cell each with the stored simulations and
repeat the published report: everything then counts from ``PUBLISHED_REGISTERED``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from statistics import NormalDist

sys.path.insert(0, str(Path(__file__).resolve().parent))
import combined_judge as cj  # noqa: E402
import explore_research as ex  # noqa: E402
import same_pool_compare as spc  # noqa: E402

TARGET = 0.20  # research-loop 第 6 處: at least this to register
# The last count in evidence.md 多重比較; each registration changes both (a test compares).
CURRENT_REGISTERED = 121
# The count when #1827, #1852, #1916 and #1921 were published; never changes.
PUBLISHED_REGISTERED = 116
EXPLORATION_DAYS = {"不用訓練": 1227, "先訓練兩年": 735}  # #1827; AV2, 2017～2019
VALIDATION_DAYS = 1153
HOLDS = (5, 10, 20)
YEAR, MONTH = 252, 21
WIDE_SD = 1.15  # evidence.md 判定: random lists held 5 days have 1.12～1.15
UNKNOWN, STOP, ASK, UNDECIDED = (
    "無法估計，停",
    "低於 20%，停",
    "達 20%，交統籌決定",
    ex.UNDECIDED,
)
_N = NormalDist()


def version(hold: int) -> int:
    """The version of 判定 of a daily portfolio held ``hold`` sessions."""

    return cj.JUDGE_VERSION if hold in cj.HOLDS else 1


def cost(hold: int, sessions: int = 1) -> float:
    """Percentage points paid over ``sessions``: everything sold at the K-th close,
    always invested, not compounded."""

    return spc.round_trip_bps()["total_bps"] / 100 / hold * sessions


def gross_needed(net: float, hold: int, sessions: int) -> float:
    """What to win before costs over ``sessions`` to win ``net`` after them, against a
    benchmark that pays none."""

    return net + cost(hold, sessions)


def independent(days: int, hold: int) -> int:
    """Holding periods that do not overlap."""

    return days // hold


def both_pass(
    ir: float, n1: int, n2: int, cumulative: int, judge: int, sd: float = 1.0
) -> float:
    """The chance that the t conditions of both segments hold at the true annual ``ir``;
    ``sd`` is the standard deviation of t."""

    d1, d2 = ir * math.sqrt(n1 / YEAR), ir * math.sqrt(n2 / YEAR)
    min_t = ex.validation_min_t(cumulative)
    if judge == 1:
        return _N.cdf((d1 - ex.MIN_T) / sd) * _N.cdf((d2 - min_t) / sd)
    w1, w2 = math.sqrt(n1 / (n1 + n2)), math.sqrt(n2 / (n1 + n2))
    steps, low = 4000, ex.MIN_T
    dx = (max(low, d1 + 10 * sd) - low) / steps
    total = 0.0
    for i in range(steps):
        t1 = low + (i + 0.5) * dx
        need = max((min_t - w1 * t1) / w2, 0.0)  # the validation must be ahead too
        total += _N.pdf((t1 - d1) / sd) / sd * _N.cdf((d2 - need) / sd)
    return total * dx


def needed_ir(n1: int, n2: int, cumulative: int, judge: int, sd: float = 1.0) -> float:
    """The IR at which ``both_pass`` is ``TARGET``."""

    low, high = 0.0, 20.0
    for _ in range(60):
        middle = (low + high) / 2
        if both_pass(middle, n1, n2, cumulative, judge, sd) < TARGET:
            low = middle
        else:
            high = middle
    return high


def decide(chance: float | None) -> str:
    """``chance`` of both segments passing; None when no source gives the effect."""

    if chance is None:
        return UNKNOWN
    if not 0 <= chance <= 1:
        raise ValueError(f"not a probability: {chance!r}")
    return ASK if chance >= TARGET else STOP


def assess(
    ir: float | None,
    hold: int,
    n1: int | None,
    n2: int | None,
    cumulative: int = CURRENT_REGISTERED + 1,
) -> dict:
    """The verdict on one hypothesis.  Missing or too few days: 無法判定."""

    judge = version(hold)
    short = (
        n1 is None
        or n2 is None
        or n1 < ex.MIN_SEGMENT_DAYS[ex.EXPLORATION]
        or n2 < ex.MIN_SEGMENT_DAYS[ex.VALIDATION]
    )
    if short:
        return {"version": judge, "chance": None, "verdict": UNDECIDED}
    chance = None if ir is None else both_pass(ir, n1, n2, cumulative, judge)
    return {"version": judge, "chance": chance, "verdict": decide(chance)}


def table(cumulative: int = CURRENT_REGISTERED + 1) -> list[dict]:
    rows = []
    for hold in HOLDS:
        for kind, n1 in EXPLORATION_DAYS.items():
            judge = version(hold)
            rows.append(
                {
                    "hold": hold,
                    "kind": kind,
                    "version": judge,
                    "cumulative": cumulative,
                    "min_t": ex.validation_min_t(cumulative),
                    "days": [n1, VALIDATION_DAYS],
                    "independent": [
                        independent(n1, hold),
                        independent(VALIDATION_DAYS, hold),
                    ],
                    "needed_ir": needed_ir(n1, VALIDATION_DAYS, cumulative, judge),
                    "verdict": assess(None, hold, n1, VALIDATION_DAYS, cumulative)[
                        "verdict"
                    ],
                }
            )
    return rows


def compare(sim_1827: dict | None, sim_1852: dict | None) -> list[dict]:
    """One cell each: IR 1.0, 1,227 and 1,153 days, 116 registered.  ``same`` uses the
    standard deviation of t #1827 took from its calibrated autocorrelation."""

    phi = sim_1827["daily"]["A1227"]["process"].get("phi", 0) if sim_1827 else None

    def cell(name: str, stored: float, judge: int) -> dict:
        args = (1.0, 1227, VALIDATION_DAYS, PUBLISHED_REGISTERED, judge)
        sd = None if phi is None else math.sqrt((1 + phi) / (1 - phi))
        same = None if sd is None else both_pass(*args, sd)
        return {"cell": name, "stored": stored, "here": both_pass(*args), "same": same}

    found = []
    if sim_1827:
        rows = sim_1827["daily"]["A1227"]["rows"]
        both = next(r for r in rows if r["ir"] == 1.0)["now"]["both"]
        found.append(cell("1827 第 1 版，公式解", both["formula"], 1))
        found.append(cell("1827 第 1 版，模擬", both["p"], 1))
    if sim_1852:
        row = next(r for r in sim_1852["rows"] if r["ir"] == 1.0)
        found.append(cell("1852 第 2 版，模擬", row["p"], 2))
    return found


def markdown(rows: list[dict], cells: list[dict]) -> str:
    out = [
        "| 持有 | 成本／日 | 成本／月 | 成本／年 | 扣成本後每月贏 1.00，扣成本前要 |",
        "| ---: | ---: | ---: | ---: | ---: |",
    ]
    for hold in HOLDS:
        out.append(
            f"| {hold} 日 | {cost(hold):.3f} | {cost(hold, MONTH):.2f} "
            f"| {cost(hold, YEAR):.1f} | {gross_needed(1.0, hold, MONTH):.2f} |"
        )
    out += [
        "",
        "| 持有 | 做法 | 判定 | 累計 | 門檻 | 日數（探索／驗證） "
        "| 獨立樣本（探索／驗證） | 剛好 20% 要的 IR（只看 t） "
        "| 加上絕對報酬日均 > 0 | 效果量 |",
        "| ---: | --- | --- | ---: | ---: | --- | --- | ---: | --- | --- |",
    ]
    for r in rows:
        days, free = (
            "／".join(f"{n:,}" for n in r[k]) for k in ("days", "independent")
        )
        out.append(
            f"| {r['hold']} 日 | {r['kind']} | 第 {r['version']} 版 | {r['cumulative']} "
            f"| {r['min_t']:.3f} | {days} | {free} | {r['needed_ir']:.2f} "
            f"| 沒有算 | {r['verdict']} |"
        )
    cumulative = rows[0]["cumulative"]
    out += [
        "",
        f"5 日、t 的標準差 {WIDE_SD}（隨機名單實測的上緣）時，剛好 20% 要的 IR："
        + "、".join(
            f"{kind} {needed_ir(n1, VALIDATION_DAYS, cumulative, 1, WIDE_SD):.2f}"
            for kind, n1 in EXPLORATION_DAYS.items()
        ),
    ]
    if cells:
        out += [
            "",
            "| 存證的一格（IR 1.0，累計 116） | 存證 | 本工具 | 差（百分點） "
            "| 換成 #1827 的 t 標準差 |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    for c in cells:
        same = "—" if c["same"] is None else f"{c['same']:.3%}"
        out.append(
            f"| {c['cell']} | {c['stored']:.3%} | {c['here']:.3%} "
            f"| {(c['here'] - c['stored']) * 100:+.3f} | {same} |"
        )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sim-1827", type=Path)
    parser.add_argument("--sim-1852", type=Path)
    args = parser.parse_args(argv)
    stored = [
        json.loads(p.read_text(encoding="utf-8")) if p else None
        for p in (args.sim_1827, args.sim_1852)
    ]
    registered = PUBLISHED_REGISTERED if any(stored) else CURRENT_REGISTERED
    print(markdown(table(registered + 1), compare(*stored)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
