"""How often does the 60-session forward gate pass a zone with no edge, and
stop one that has it (#1897)?

    python3.12 tools/research/forward_gate.py [--reps N] [--jobs N] [--out DIR]
    python3.12 tools/research/forward_gate.py --daily evidence/1896/run1/daily

The gate is #1695 決策條件 第 4 點 as ``forward_watch.zone_decision`` applies
it: E, the mean net return of the trades already sold, and X, the mean daily
excess over the pool, both above 0.  The model, its parameters and the gates
(``GATES``) were approved before any probability was computed (``PROPOSAL``,
``DECISION``); docs/spec/evidence.md「60 日前瞻門檻」has them and the result.

E and X are weighted sums of the daily returns, so a bivariate normal gives
the probability; the simulation repeats it with fat tails and GARCH.  No
market data is read.  ``--daily`` only recomputes the volatilities and the
correlations of ``ZONES`` from #1896's stored daily returns, never a mean.

Standard library only; no clock in the output, and the result does not depend
on ``--jobs``, so a rerun is byte-identical.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from multiprocessing import Pool
from operator import mul
from pathlib import Path
from typing import Any, Mapping, Sequence

ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/1897#issuecomment-"
PROPOSAL = ISSUE + "8060037071"
DECISION = ISSUE + "8060077103"

SEED = 1897
REPS = 100_000
CHUNK = 1_000  # paths a seed: fixed, so --jobs cannot change the draws
YEAR = 252
GATES = (60, 120, 250)
IRS = (0.0, 0.5, 1.0, 1.5, 2.0)
POOL_RETURNS = (-0.10, -0.049, 0.0, 0.10)
HYPOTHESES = 116  # registered so far (evidence.md 累計)
BONFERRONI_ALPHA = 0.025
# #1827 cal_cfg.json A1227
PHI, GARCH_A, GARCH_B, DF = 0.009, 0.0417, 0.9085, 27.57
LAGS = 5  # PHI ** 6 is below 1e-12


def implied(bps: float, t: float, days: int) -> float:
    """The annual volatility behind a published daily mean and its t."""

    return bps / 1e4 / t * math.sqrt(days) * math.sqrt(YEAR)


# main: the excess volatility implied by evidence.md 第五十九、六十輪, the rest the
# exploration segment of #1896; recent: all three from its used segment.
ZONES: dict[str, dict[str, Any]] = {
    "short": {
        "name": "短線", "hold": 5, "file": "short_pool-K5", "judged": False,
        "main": {"pool": 0.155, "excess": implied(0.41, 0.19, 1242), "corr": 0.43},
        "recent": {"pool": 0.231, "excess": 0.153, "corr": 0.26},
    },
    "trend": {
        "name": "趨勢", "hold": 10, "file": "candidate_pool-K10", "judged": True,
        "main": {"pool": 0.174, "excess": implied(3.88, 1.41, 1152), "corr": 0.34},
        "recent": {"pool": 0.287, "excess": 0.133, "corr": 0.31},
    },
    "swing": {
        "name": "波段", "hold": 20, "file": "candidate_pool-K20", "judged": True,
        "main": {"pool": 0.174, "excess": implied(4.15, 2.15, 1153), "corr": 0.39},
        "recent": {"pool": 0.291, "excess": 0.099, "corr": 0.35},
    },
}  # fmt: skip
SETS = {"main": "主表", "recent": "近期波動"}
ND = statistics.NormalDist()


# --- the gate as weighted sums ---------------------------------------------------------


def weights(days: int, hold: int) -> tuple[list[float], list[float]]:
    """Each day's weight in E and in X.

    A batch bought on day i is sold on day i + hold − 1, so days − hold + 1
    batches are sold.  In X the first days hold only day ÷ hold of the money."""

    sold = days - hold + 1
    trade = [
        (min(day, sold) - max(1, day - hold + 1) + 1) / sold
        for day in range(1, days + 1)
    ]
    excess = [min(day, hold) / hold / days for day in range(1, days + 1)]
    return trade, excess


def product(a: Sequence[float], b: Sequence[float]) -> float:
    """Covariance of Σaₜeₜ and Σbₜeₜ for a unit AR(1) series e."""

    total = sum(map(mul, a, b))
    for lag in range(1, LAGS + 1):
        total += PHI**lag * (
            sum(map(mul, a[lag:], b)) + sum(map(mul, a, b[lag:]))
        )  # fmt: skip
    return total


def moments(
    days: int, hold: int, spec: Mapping[str, float], shared: bool = True
) -> dict[str, float]:
    """Variances and covariance of E and X, and what a daily mean adds to each.

    The excess is β × pool + its own part.  ``shared``: every batch has the same
    own part (c＝1); else each batch has its own, independent (c＝0), with the
    whole account's volatility unchanged once it is fully invested."""

    pool = spec["pool"] / math.sqrt(YEAR)
    excess = spec["excess"] / math.sqrt(YEAR)
    own = excess * math.sqrt(1 - spec["corr"] ** 2)
    beta = spec["corr"] * excess
    trade, account = weights(days, hold)
    tt, ta, aa = (
        product(trade, trade),
        product(trade, account),
        product(account, account),
    )
    if shared:
        own_tt, own_ta, own_aa = tt, ta, aa
    else:
        sold = days - hold + 1
        full = product([1.0] * hold, [1.0] * hold)
        own_tt = hold * full / sold
        own_ta = full / days
        lengths = [min(hold, days - start) for start in range(days)]
        own_aa = sum(product([1.0] * n, [1.0] * n) for n in lengths) / hold / days**2
    return {
        "var_e": (pool + beta) ** 2 * tt + own**2 * own_tt,
        "var_x": beta**2 * aa + own**2 * own_aa,
        "cov": (pool + beta) * beta * ta + own**2 * own_ta,
        "gain_e": sum(trade),
        "gain_x": sum(account),
    }


def both_positive(a: float, b: float, r: float, steps: int = 2_000) -> float:
    """P(A > 0, B > 0): unit normals with means a and b and correlation r."""

    low, high = max(-b, -10.0), 10.0 + max(0.0, -b)
    width = (high - low) / steps
    scale = math.sqrt(1 - r * r)

    def density(z: float) -> float:
        return ND.pdf(z) * ND.cdf((a + r * z) / scale)

    inner = sum(
        (4 if i % 2 else 2) * density(low + i * width) for i in range(1, steps)
    )
    return (density(low) + inner + density(high)) * width / 3


def daily_means(spec: Mapping[str, float], ir: float, pool: float) -> tuple[float, float]:  # fmt: skip
    """The true daily return of the zone and its true daily excess."""

    excess = ir * spec["excess"] / YEAR
    return pool / YEAR + excess, excess


def exact(
    days: int, hold: int, spec: Mapping[str, float], ir: float, pool: float,
    shared: bool = True, folds: int = 1,
) -> float:  # fmt: skip
    """The gate's pass rate; ``folds`` separate accounts of ``days`` pooled."""

    m = moments(days, hold, spec, shared)
    zone, excess = daily_means(spec, ir, pool)
    root = math.sqrt(folds)
    return both_positive(
        zone * m["gain_e"] / math.sqrt(m["var_e"]) * root,
        excess * m["gain_x"] / math.sqrt(m["var_x"]) * root,
        m["cov"] / math.sqrt(m["var_e"] * m["var_x"]),
    )


# --- the simulation --------------------------------------------------------------------


def innovations(rng: random.Random, days: int) -> list[float]:
    """Unit-variance daily shocks: t(DF), GARCH(1,1), AR(1) (#1827 sim.py)."""

    gauss, gamma, sqrt = rng.gauss, rng.gammavariate, math.sqrt
    keep, base = sqrt(1 - PHI * PHI), 1 - GARCH_A - GARCH_B
    out, h, last = [], 1.0, None
    for _ in range(days):
        shock = gauss(0.0, 1.0) * sqrt((DF - 2) / (2 * gamma(DF / 2, 1.0)) * h)
        h = base + GARCH_A * shock * shock + GARCH_B * h
        last = shock if last is None else PHI * last + keep * shock
        out.append(last)
    return out


def cells() -> list[tuple[str, str, int, float, float]]:
    return [
        (zone, name, days, ir, pool)
        for zone in ZONES
        for name in SETS
        for days in GATES
        for ir in IRS
        for pool in POOL_RETURNS
    ]


def simulate_chunk(job: tuple[int, int]) -> list[int]:
    """Passes of each of ``cells()`` over one seed's paths."""

    index, reps = job
    rng = random.Random(f"{SEED}-{index}")
    plan = []
    for zone in ZONES.values():
        for name in SETS:
            spec = zone[name]
            pool = spec["pool"] / math.sqrt(YEAR)
            excess = spec["excess"] / math.sqrt(YEAR)
            beta = spec["corr"] * excess
            own = excess * math.sqrt(1 - spec["corr"] ** 2)
            for days in GATES:
                trade, account = weights(days, zone["hold"])
                # E > 0 and X > 0 once the noise beats these
                bars = []
                for ir in IRS:
                    for level in POOL_RETURNS:
                        zone_mean, excess_mean = daily_means(spec, ir, level)
                        bars.append(
                            (-zone_mean * sum(trade), -excess_mean * sum(account))
                        )
                plan.append(
                    ((zone["hold"], days), pool + beta, beta, own, bars)
                )  # fmt: skip
    sums = {
        (zone["hold"], days): weights(days, zone["hold"])
        for zone in ZONES.values()
        for days in GATES
    }
    passed = [0] * len(cells())
    for _ in range(reps):
        p = innovations(rng, GATES[-1])
        u = innovations(rng, GATES[-1])
        # map stops at the shorter list: the gate's first days of one path
        parts = {
            key: (
                sum(map(mul, trade, p)), sum(map(mul, trade, u)),
                sum(map(mul, account, p)), sum(map(mul, account, u)),
            )
            for key, (trade, account) in sums.items()
        }  # fmt: skip
        at = 0
        for key, load, beta, own, bars in plan:
            trade_p, trade_u, account_p, account_u = parts[key]
            e = load * trade_p + own * trade_u
            x = beta * account_p + own * account_u
            for bar_e, bar_x in bars:
                if e > bar_e and x > bar_x:
                    passed[at] += 1
                at += 1
    return passed


def simulate(reps: int, jobs: int) -> list[float]:
    chunks = [
        (index, min(CHUNK, reps - start))
        for index, start in enumerate(range(0, reps, CHUNK))
    ]
    if jobs == 1:
        parts = [simulate_chunk(chunk) for chunk in chunks]
    else:
        with Pool(jobs) as workers:
            parts = workers.map(simulate_chunk, chunks, chunksize=1)
    return [sum(column) / reps for column in zip(*parts)]


# --- how much history is worth 60 forward sessions ------------------------------------------


def bonferroni(count: int) -> float:
    return ND.inv_cdf(1 - BONFERRONI_ALPHA / count)


def history(zone: Mapping[str, Any], name: str) -> dict[str, Any]:
    """第 4 節: the folds of unseen history, and the days of seen history, that
    are no worse than 60 forward sessions at a flat pool (formula only)."""

    spec, hold = zone[name], zone["hold"]
    first = GATES[0]
    wrong = exact(first, hold, spec, 0.0, 0.0)
    missed = 1 - exact(first, hold, spec, 1.0, 0.0)
    unseen = {}
    for days in GATES:
        fold_wrong = exact(days, hold, spec, 0.0, 0.0)  # the same for any number
        folds = 1
        while 1 - exact(days, hold, spec, 1.0, 0.0, folds=folds) > missed + 1e-12:
            folds += 1
        unseen[days] = {
            "wrong": fold_wrong,
            "wrong_ok": fold_wrong <= wrong + 1e-12,
            "folds_for_missed": folds,
        }
    z = ND.inv_cdf((1 - wrong) ** (1 / HYPOTHESES))
    reach = ND.inv_cdf(1 - missed)
    bar = bonferroni(HYPOTHESES)
    return {
        "wrong": wrong,
        "missed": missed,
        "unseen": unseen,
        "z": z,
        "seen_days": math.ceil(YEAR * (z + reach) ** 2),
        "bonferroni": bar,
        "bonferroni_days": math.ceil(YEAR * (bar + reach) ** 2),
    }


# --- the parameters --------------------------------------------------------------------------


def measured(folder: Path) -> dict[str, dict[str, dict[str, float]]]:
    """Volatilities and correlation from #1896's daily returns.  No mean leaves
    this function."""

    found: dict[str, dict[str, dict[str, float]]] = {}
    for zone, spec in ZONES.items():
        found[zone] = {}
        for name, segment in (("main", "explore"), ("recent", "used")):
            path = folder / f"{segment}-{spec['file']}.csv"
            with path.open(encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            pool = [float(row["list_candidates"]) for row in rows]
            excess = [
                float(row["list_filled"]) - value for row, value in zip(rows, pool)
            ]
            found[zone][name] = {
                "pool": statistics.stdev(pool) * math.sqrt(YEAR),
                "excess": statistics.stdev(excess) * math.sqrt(YEAR),
                "corr": statistics.correlation(pool, excess),
            }
    return found


def parameter_errors(found: Mapping[str, Any]) -> list[str]:
    """``ZONES`` against ``measured``.  The main excess volatility is implied by
    evidence.md's t instead, so it is not compared."""

    errors = []
    for zone, sets in found.items():
        for name, values in sets.items():
            for key, value in values.items():
                if (name, key) == ("main", "excess"):
                    continue
                digits = 2 if key == "corr" else 3
                if round(value, digits) != ZONES[zone][name][key]:
                    errors.append(f"{zone} {name} {key}: {value:.4f}")
    return errors


# --- the report -------------------------------------------------------------------------------


def compute(reps: int, jobs: int) -> dict[str, Any]:
    simulated = simulate(reps, jobs)
    rows = []
    for (zone, name, days, ir, pool), rate in zip(cells(), simulated):
        spec, hold = ZONES[zone][name], ZONES[zone]["hold"]
        edge = ir > 0 and daily_means(spec, ir, pool)[0] > 0
        rows.append(
            {
                "zone": zone, "set": name, "days": days, "ir": ir, "pool": pool,
                "edge": edge,
                "pass": exact(days, hold, spec, ir, pool),
                "pass_simulated": rate,
                "pass_c0": exact(days, hold, spec, ir, pool, shared=False),
            }
        )  # fmt: skip
    return {
        "proposal": PROPOSAL,
        "decision": DECISION,
        "seed": SEED,
        "reps": reps,
        "zones": ZONES,
        "cells": rows,
        "largest_gap": max(abs(r["pass"] - r["pass_simulated"]) for r in rows),
        "history": {
            zone: {name: history(spec, name) for name in SETS}
            for zone, spec in ZONES.items()
        },
    }


def percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def label(zone: str) -> str:
    spec = ZONES[zone]
    return spec["name"] + ("" if spec["judged"] else "（假設性）")


def markdown(result: Mapping[str, Any]) -> str:
    lines = [
        "# 60 日前瞻門檻的誤放與誤擋",
        "",
        f"模擬 {result['reps']:,} 次、種子 {result['seed']}；公式解與模擬最多差 "
        f"{100 * result['largest_gap']:.1f} 個百分點。每格是「公式解／模擬」。",
        "短線沒有驗證段，現行規則永遠是「無法判定」；它的數字是假設性的。",
    ]
    for edge, title in ((False, "誤放：沒有優勢卻通過"), (True, "誤擋：有優勢卻沒通過")):  # fmt: skip
        for name, set_label in SETS.items():
            lines += ["", f"## {title}（{set_label}）", ""]
            lines += [
                "| 區 | 真實 IR | 同池年化 | "
                + " | ".join(f"{days} 日" for days in GATES)
                + " | 60 日（c＝0，公式解） |",
                "| --- | ---: | ---: |" + " ---: |" * (len(GATES) + 1),
            ]
            groups: dict[tuple[str, float, float], dict[int, Mapping[str, Any]]] = {}
            for row in result["cells"]:
                if row["set"] == name and row["edge"] is edge:
                    key = (row["zone"], row["ir"], row["pool"])
                    groups.setdefault(key, {})[row["days"]] = row
            for (zone, ir, pool), by_days in groups.items():
                shown = [
                    "／".join(
                        percent(1 - row[k] if edge else row[k])
                        for k in ("pass", "pass_simulated")
                    )
                    for row in (by_days[days] for days in GATES)
                ]
                other = by_days[GATES[0]]["pass_c0"]
                shown.append(percent(1 - other if edge else other))
                lines.append(
                    f"| {label(zone)} | {ir:.1f} | {100 * pool:+.1f}% | "
                    + " | ".join(shown)
                    + " |"
                )
    lines += ["", "## 沒看過的歷史要幾折（同池 0%，公式解）", ""]
    lines += [
        "| 區 | 波動 | 60 日誤放（IR 0） | 60 日誤擋（IR 1.0） | "
        + " | ".join(f"每折 {d} 日：誤放／誤擋不輸要幾折" for d in GATES)
        + " |",
        "| --- | --- | ---: | ---: |" + " ---: |" * len(GATES),
    ]
    for zone, sets in result["history"].items():
        for name, found in sets.items():
            folds = [
                f"{percent(f['wrong'])}{'' if f['wrong_ok'] else '（較高）'}／"
                f"{f['folds_for_missed']}"
                for f in found["unseen"].values()
            ]
            lines.append(
                f"| {label(zone)} | {SETS[name]} | {percent(found['wrong'])} | "
                f"{percent(found['missed'])} | " + " | ".join(folds) + " |"
            )
    lines += ["", "## 看過的歷史要幾日（IR 1.0，公式解）", ""]
    lines += [
        "| 區 | 波動 | z | 要幾日 | 現行 Bonferroni 門檻（對照） | 用它要幾日 |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for zone, sets in result["history"].items():
        for name, found in sets.items():
            lines.append(
                f"| {label(zone)} | {SETS[name]} | {found['z']:.2f} | "
                f"{found['seen_days']:,} | {found['bonferroni']:.2f} | "
                f"{found['bonferroni_days']:,} |"
            )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reps", type=int, default=REPS)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, help="寫 forward_gate.md 與 .json")
    parser.add_argument("--daily", type=Path, help="只重算核對波動與相關")
    args = parser.parse_args(argv)
    if args.daily:
        found = measured(args.daily)
        print(json.dumps(found, ensure_ascii=False, indent=1))
        errors = parameter_errors(found)
        for error in errors:
            print(f"forward_gate: 和寫死的值不同：{error}", file=sys.stderr)
        return 1 if errors else 0
    if args.reps < 1 or args.jobs < 1:
        parser.error("--reps 與 --jobs 要大於 0")
    result = compute(args.reps, args.jobs)
    text = markdown(result)
    if args.out is None:
        print(text, end="")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "forward_gate.md").write_text(text, encoding="utf-8")
    (args.out / "forward_gate.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
