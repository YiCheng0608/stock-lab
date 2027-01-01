"""Can the history show that standing aside in a weak market beats standing aside at
random?  (#1921)

    python tools/research/stand_aside_power.py --evidence <stock-lab-data/evidence>
        [--simulate] [--out result.json]

The list of day T is bought at T+1 and held K sessions, one K-th of the money each day;
when the condition fails on T the whole list is skipped.  Compared with the average of
every circular shift of the same on/off days, which holds the constant coverage c every
day.  Answers only with the chance that both segments of docs/spec/evidence.md 判定
pass at an assumed true effect.  Reads dates and index closes, no return of any list.

The closed form needs the standard library only; ``--simulate`` needs numpy, repeats two
published cells first and stops with exit 1 when they do not match.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import sys
from collections import Counter
from datetime import date
from itertools import groupby
from pathlib import Path
from statistics import NormalDist

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registration_threshold as rt  # noqa: E402

ex = rt.ex
SEGMENTS = {
    ex.EXPLORATION: ("2014-12-05", "2019-12-30"),  # list days; held from the next one
    ex.VALIDATION: ("2019-12-31", "2024-09-26"),
}
CONDITIONS = {"台指期 > MA20": "TX", "費半 > MA60": "SOX", "加權指數 > MA60": "TAIEX"}
WINDOW = {"TX": 20, "SOX": 60, "TAIEX": 60}  # #567 C3B, C4A, C2
STALE_DAYS = 7  # the last US close may be this old, as in #1852
CUMULATIVE = rt.PUBLISHED_REGISTERED + len(CONDITIONS)
MAIN_HOLD, MAIN_IR = 5, 1.0
IRS = (0.0, 0.5, 1.0, 1.5)
# correlation of two days' lists on one session: none, and #1827's lists redrawn yearly
RHO = {5: (0.0, 0.8973), 10: (0.0, 0.9543), 20: (0.0, 0.9208)}
STAND_A, STAND_B, POPULATION = "甲", "乙", "對母體"
SEED, REPS, STEP = 1921, 100_000, 2000
_N = NormalDist()


# --- the condition -------------------------------------------------------------------


def load_closes(evidence: Path) -> dict[str, dict[str, float]]:
    stored = json.loads((evidence / "1821/out/index_closes.json").read_text("utf-8"))
    sox = json.loads((evidence / "1821/sox/sox_2014_2024.json").read_text("utf-8"))
    return {
        "TAIEX": stored["TAIEX"],
        "TX": {**stored["TX"], **stored["TX_file"]},
        "SOX": {r["date"][:10]: r["Close"] for r in sox["data"]},
    }


def condition(closes: dict, sessions: list[str], key: str, day: str) -> bool | None:
    """The state known on the evening of ``day``; None when any close is missing."""

    series, size = closes[key], WINDOW[key]
    if key == "SOX":  # the US session before ``day``
        days = sorted(series)
        end = bisect.bisect_left(days, day)
        if not end:
            return None
        age = date.fromisoformat(day) - date.fromisoformat(days[end - 1])
        if age.days > STALE_DAYS:
            return None
    else:
        days = sessions
        end = bisect.bisect_right(days, day)
        if not end or days[end - 1] != day:
            return None
    window = [series.get(d) for d in days[max(0, end - size) : end]]
    if len(window) < size or any(not x or x <= 0 for x in window):
        return None
    return window[-1] > math.fsum(window) / size


def list_days(sessions: list[str], segment: str) -> list[str]:
    first, last = SEGMENTS[segment]
    return [d for d in sessions if first <= d <= last]


def describe(days: list[str], states: list[bool | None]) -> dict:
    known = [s for s in states if s is not None]
    out = [d for d, s in zip(days, states, strict=True) if s is False]
    runs = [len(list(g)) for state, g in groupby(states) if state is False]
    years = Counter(d[:4] for d in out).most_common(2)
    return {
        "days": len(states),
        "missing": len(states) - len(known),
        "on": sum(known),
        "coverage": sum(known) / len(known) if known else None,
        "out_runs": len(runs),
        "longest_out": max(runs, default=0),
        "top_years": [y for y, _ in years],
        "top_years_share": sum(n for _, n in years) / len(out) if out else None,
    }


# --- one segment: what is held each day ----------------------------------------------


def book(states: list[bool], hold: int) -> dict:
    """Per session: ``full`` and ``held``, the money a list every day and the condition
    have at work.  Session t holds the lists t-K+1..t; none before the segment."""

    full, held = [], []
    for t in range(len(states)):
        lists = states[max(0, t - hold + 1) : t + 1]
        full.append(len(lists) / hold)
        held.append(sum(lists) / hold)
    return {"full": full, "held": held, "coverage": math.fsum(held) / math.fsum(full)}


def daily(states: list[bool], hold: int, rho: float, stand: bool) -> dict:
    """The mean ``m`` and noise ``s`` of the compared series, per session.

    Unit of ``s``: one day of a list every day.  Unit of ``m``: the daily mean of the
    condition's lists at full investment; the other lists earn 0.  ``stand`` compares
    with random standing aside, else with a population held on the same days."""

    b = book(states, hold)
    c = b["coverage"] if stand else 0.0
    one = 1 / (rho + (1 - rho) / hold)  # variance of one list
    m, s = [], []
    for full, held in zip(b["full"], b["held"], strict=True):
        m.append(held * (1 - c))
        together = held - c * full
        apart = (held * (1 - c) ** 2 + (full - held) * c * c) / hold
        s.append(math.sqrt(one * (rho * together**2 + (1 - rho) * apart)))
    return {"m": m, "s": s, "coverage": b["coverage"]}


# --- both segments -------------------------------------------------------------------


def drift(m: list[float], s: list[float]) -> float:
    """The mean of t when the condition's lists have a true annual IR of 1."""

    return math.fsum(m) / math.sqrt(rt.YEAR * math.fsum(x * x for x in s))


def both_pass(d1, d2, n1, n2, cumulative, judge, sd=1.0) -> float:
    """``registration_threshold.both_pass`` with a separate mean of t per segment."""

    min_t = ex.validation_min_t(cumulative)
    if judge == 1:
        return _N.cdf((d1 - ex.MIN_T) / sd) * _N.cdf((d2 - min_t) / sd)
    w1, w2 = math.sqrt(n1 / (n1 + n2)), math.sqrt(n2 / (n1 + n2))
    steps, low = 4000, ex.MIN_T
    dx = (max(low, d1 + 10 * sd) - low) / steps
    total = 0.0
    for i in range(steps):
        t1 = low + (i + 0.5) * dx
        need = max((min_t - w1 * t1) / w2, 0.0)
        total += _N.pdf((t1 - d1) / sd) / sd * _N.cdf((d2 - need) / sd)
    return total * dx


def needed(d1, d2, n1, n2, cumulative, judge) -> float:
    """The multiple of the means at which ``both_pass`` is 20%.  Its square is how many
    times longer both segments must be at the same effect and coverage."""

    low, high = 0.0, 100.0
    for _ in range(45):
        middle = (low + high) / 2
        chance = both_pass(middle * d1, middle * d2, n1, n2, cumulative, judge)
        low, high = (middle, high) if chance < rt.TARGET else (low, middle)
    return high


def cells(segments: list[list[bool | None]], hold: int) -> list[dict] | None:
    """Every definition and correlation of one condition; None when a state is missing,
    a segment is too short, or there is nothing to compare (always in or always out)."""

    short = any(
        len(s) < ex.MIN_SEGMENT_DAYS[k] for k, s in zip(SEGMENTS, segments, strict=True)
    )
    if short or any(None in s or len(set(s)) < 2 for s in segments):
        return None
    books = [book(s, hold) for s in segments]
    pooled = sum(math.fsum(b["held"]) for b in books) / sum(
        math.fsum(b["full"]) for b in books
    )
    out = []
    for rho in RHO[hold]:
        stand = [daily(s, hold, rho, True) for s in segments]
        same = [daily(s, hold, rho, False) for s in segments]
        out += [
            {"kind": STAND_A, "rho": rho, "scale": 1.0, "series": stand},
            {"kind": STAND_B, "rho": rho, "scale": 1 / pooled, "series": stand},
            {"kind": POPULATION, "rho": rho, "scale": 1.0, "series": same},
        ]
    return out


def assess(segments: list[list[bool | None]], hold: int, chances=None) -> dict:
    """The closed form of every cell, ``chances(cells, judge)`` beside it, and the
    verdict: the lowest cell against random standing aside at IR 1.0."""

    found, judge = cells(segments, hold), rt.version(hold)
    if found is None:
        return {"version": judge, "cells": [], "lowest": None, "verdict": ex.UNDECIDED}
    n1, n2 = map(len, segments)
    simulated = chances(found, judge) if chances else None
    rows = []
    for i, cell in enumerate(found):
        d1, d2 = (cell["scale"] * drift(x["m"], x["s"]) for x in cell["series"])
        multiple = needed(d1, d2, n1, n2, CUMULATIVE, judge)
        row = {
            "kind": cell["kind"],
            "rho": cell["rho"],
            "coverage": [x["coverage"] for x in cell["series"]],
            "series_ir": [d * math.sqrt(rt.YEAR / n) for d, n in ((d1, n1), (d2, n2))],
            "formula": {
                str(ir): both_pass(ir * d1, ir * d2, n1, n2, CUMULATIVE, judge)
                for ir in IRS
            },
            "formula_wide": both_pass(d1, d2, n1, n2, CUMULATIVE, judge, rt.WIDE_SD),
            # the gap between the two kinds of days, in annual volatilities
            "needed_gap": multiple * cell["scale"],
            "needed_length": multiple**2,
        }
        if simulated:
            row["simulated"] = simulated[i]
        rows.append(row)

    def chance(row: dict) -> float:
        at = str(MAIN_IR)
        return row["simulated"][at]["p"] if simulated else row["formula"][at]

    lowest = min(chance(r) for r in rows if r["kind"] != POPULATION)
    return {
        "version": judge,
        "cells": rows,
        "lowest": lowest,
        "verdict": rt.decide(lowest),
    }


# --- simulation ----------------------------------------------------------------------


def innovations(rng, n: int, reps: int, process: dict):
    """#1827 sim.innov: unit variance, fat tails, GARCH(1,1) and AR(1); (n, reps)."""

    import numpy as np

    df, phi = process["df"], process["phi"]
    a, b = process["garch_a"], process["garch_b"]
    e = rng.standard_normal((n, reps), dtype=np.float32)
    chi = rng.standard_gamma(df / 2, (n, reps), dtype=np.float32)
    e *= np.sqrt((df - 2) / (2 * chi))
    h = np.ones(reps, np.float32)
    for t in range(n):
        e[t] *= np.sqrt(h)
        h = (1 - a - b) + a * e[t] ** 2 + b * h
    k = math.sqrt(1 - phi * phi)
    for t in range(1, n):
        e[t] = phi * e[t - 1] + k * e[t]
    return e


def t_values(key: tuple, m, s, scale, process: dict, reps: int):
    """t of every (cell, IR, repetition); the cells share the random numbers."""

    import numpy as np

    rng = np.random.default_rng(np.random.SeedSequence(SEED, spawn_key=key))
    m, s = np.asarray(m, float), np.asarray(s, float)
    n = m.shape[1]
    k = np.outer(scale, IRS)[:, :, None] / math.sqrt(rt.YEAR)
    m1, m2 = m.sum(1)[:, None, None], (m * m).sum(1)[:, None, None]
    out = np.empty((len(m), len(IRS), reps))
    for at in range(0, reps, STEP):
        size = min(STEP, reps - at)
        e = innovations(rng, n, size, process).astype(np.float64)
        noise, cross = (s @ e)[:, None], ((m * s) @ e)[:, None]
        square = ((s * s) @ (e * e))[:, None]
        mean = (k * m1 + noise) / n
        var = (k * k * m2 + 2 * k * cross + square - n * mean**2) / (n - 1)
        out[:, :, at : at + size] = mean / np.sqrt(var / n)
    return out


def share(t1, t2, n1: int, n2: int, cumulative: int, judge: int, batches=10) -> dict:
    """The share of all pairs of independent segments that pass, and its error."""

    import numpy as np

    min_t = ex.validation_min_t(cumulative)
    w1, w2 = math.sqrt(n1 / (n1 + n2)), math.sqrt(n2 / (n1 + n2))
    got = []
    pairs = zip(np.array_split(t1, batches), np.array_split(t2, batches), strict=True)
    for a, b in pairs:
        if judge == 1:
            got.append((a >= ex.MIN_T).mean() * (b >= min_t).mean())
            continue
        b = np.sort(b)
        need = (min_t - w1 * a[a >= ex.MIN_T]) / w2
        above = np.where(
            need > 0,
            b.size - np.searchsorted(b, need, "left"),
            b.size - np.searchsorted(b, 0.0, "right"),
        )
        got.append(above.sum() / (a.size * b.size))
    return {
        "p": round(float(np.mean(got)), 7),
        "se": round(float(np.std(got, ddof=1)) / math.sqrt(batches), 7),
    }


def simulator(name: str, hold: int, process: dict, reps: int):
    key = int(hashlib.sha256(f"{name}|{hold}".encode()).hexdigest()[:8], 16)

    def chances(found: list[dict], judge: int) -> list[dict]:
        scale = [c["scale"] for c in found]
        t = []
        for seg in (0, 1):
            m, s = ([c["series"][seg][x] for c in found] for x in "ms")
            t.append(t_values((key, seg), m, s, scale, process, reps))
        n1, n2 = (len(x["m"]) for x in found[0]["series"])
        return [
            {
                str(ir): share(t[0][i, j], t[1][i, j], n1, n2, CUMULATIVE, judge)
                for j, ir in enumerate(IRS)
            }
            for i in range(len(found))
        ]

    return chances


def matches(stored: dict, here: dict) -> bool:
    """Within three standard errors of the two simulations together."""

    return abs(here["p"] - stored["p"]) <= 3 * math.hypot(here["se"], stored["se"])


def published(evidence: Path, process: dict, reps: int) -> list[dict]:
    """One cell of #1827 and one of #1852, with random numbers of our own."""

    j = IRS.index(MAIN_IR)
    sim = json.loads((evidence / "1827/out/cal_sim.json").read_text("utf-8"))
    row = next(r for r in sim["daily"]["A1227"]["rows"] if r["ir"] == MAIN_IR)
    n1, n2 = 1227, rt.VALIDATION_DAYS
    t = [
        t_values((1827, i), [[1.0] * n], [[1.0] * n], [1.0], process, reps)[0, j]
        for i, n in enumerate((n1, n2))
    ]
    out = [
        {
            "cell": "#1827 每日組合，第 1 版，累計 116",
            "stored": {k: row["now"]["both"][k] for k in ("p", "se")},
            "here": share(*t, n1, n2, rt.PUBLISHED_REGISTERED, 1),
        }
    ]
    name = "甲|b|20"
    prep = json.loads((evidence / "1852/out/prep.json").read_text("utf-8"))
    cm5 = prep["hypotheses"]["CM5"]
    stored = json.loads((evidence / "1852/out/run1/CM5.json").read_text("utf-8"))
    row = next(r for r in stored["cells"][name] if r["ir"] == MAIN_IR)["B"]

    def segment(key: tuple, cell: dict):
        return t_values(key, [cell["m"]], [cell["s"]], [1.0], process, reps)[0, j]

    first = segment((1852, 0), cm5["explore"]["cells"][name])
    n1, n2 = cm5["explore"]["n"], cm5["validate"][0]["n"]
    draws = [
        share(
            first,
            segment((1852, 1, i), draw["cells"][name]),
            n1,
            n2,
            rt.PUBLISHED_REGISTERED + 6,
            2,
        )
        for i, draw in enumerate(cm5["validate"])
    ]
    out.append(
        {
            "cell": "#1852 CM5「同一天各檔相同」，第 2 版，累計 122",
            "stored": {"p": row["mean"], "se": row["se"]},
            "here": {
                "p": round(sum(d["p"] for d in draws) / len(draws), 7),
                "se": max(d["se"] for d in draws),
            },
        }
    )
    for cell in out:
        cell["ok"] = matches(cell["stored"], cell["here"])
    return out


# --- report --------------------------------------------------------------------------


def run(closes: dict, process: dict | None, reps: int) -> dict:
    sessions, out = sorted(closes["TAIEX"]), {}
    days = [list_days(sessions, segment) for segment in SEGMENTS]
    for name, key in CONDITIONS.items():
        states = [[condition(closes, sessions, key, d) for d in part] for part in days]
        out[name] = {
            "states": [describe(d, s) for d, s in zip(days, states, strict=True)],
            "holds": {
                str(hold): assess(
                    states,
                    hold,
                    simulator(name, hold, process, reps) if process else None,
                )
                for hold in rt.HOLDS
            },
        }
    return out


def _pct(x: float | None, digits: int = 1) -> str:
    return "—" if x is None else f"{x:.{digits}%}"


def markdown(result: dict) -> str:
    out = []
    if result["published"]:
        out += [
            "| 已公布的一格（IR 1.0） | 公布 | 重算 | 差（百分點） | 3 倍標準誤內 |"
        ]
        out += ["| --- | ---: | ---: | ---: | --- |"]
        for c in result["published"]:
            a, b = c["stored"], c["here"]
            out.append(
                f"| {c['cell']} | {a['p']:.3%} ± {a['se']:.3%} "
                f"| {b['p']:.3%} ± {b['se']:.3%} | {(b['p'] - a['p']) * 100:+.3f} "
                f"| {'是' if c['ok'] else '否'} |"
            )
        out.append("")
    out += [
        "| 條件 | 段 | 名單日 | 缺 | 覆蓋率 | 空手段數 | 最長 | 空手最多的兩年 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for name, c in result["conditions"].items():
        for segment, s in zip(SEGMENTS, c["states"], strict=True):
            out.append(
                f"| {name} | {segment} | {s['days']:,} | {s['missing']} "
                f"| {_pct(s['coverage'])} | {s['out_runs']} | {s['longest_out']} "
                f"| {'、'.join(s['top_years'])}（{_pct(s['top_years_share'], 0)}） |"
            )
    out += [
        "",
        "| 條件 | K | 比較 | 名單相關 | 換算後的 IR（探索／驗證） "
        "| 兩段都過，IR 0／0.5／1.0／1.5 | 公式解 IR 1.0 | t 標準差 1.15 "
        "| 剛好 20% 要差幾倍年化波動 | IR 1.0 時歷史要幾倍長 |",
        "| --- | ---: | --- | ---: | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for name, c in result["conditions"].items():
        for hold, a in c["holds"].items():
            for r in a["cells"]:
                sim = r.get("simulated")
                p = [sim[str(i)]["p"] if sim else r["formula"][str(i)] for i in IRS]
                out.append(
                    f"| {name} | {hold} | {r['kind']} | {r['rho']:g} "
                    f"| {'／'.join(f'{x:.2f}' for x in r['series_ir'])} "
                    f"| {'／'.join(_pct(x, 3) for x in p)} "
                    f"| {_pct(r['formula']['1.0'], 3)} | {_pct(r['formula_wide'], 3)} "
                    f"| {r['needed_gap']:.2f} | {r['needed_length']:.1f} |"
                )
    out += [
        "",
        "| 條件 | K | 判定 | 最低的一格 | 分類 |",
        "| --- | ---: | --- | ---: | --- |",
    ]
    for name, c in result["conditions"].items():
        for hold, a in c["holds"].items():
            main = int(hold) == MAIN_HOLD
            verdict = a["verdict"] if main else "只當對照，不分類"
            out.append(
                f"| {name} | {hold} | 第 {a['version']} 版 | {_pct(a['lowest'], 2)} "
                f"| {verdict} |"
            )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--reps", type=int, default=REPS)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    process, checked = None, []
    if args.simulate:
        cfg = args.evidence / "1827/out/cal_cfg.json"
        rows = json.loads(cfg.read_text("utf-8"))["daily"]
        process = next(r for r in rows if r["name"] == "A1227")["process"]
        checked = published(args.evidence, process, args.reps)
        if not all(c["ok"] for c in checked):
            print(json.dumps(checked, ensure_ascii=False, indent=1))
            print("已公布的值重算對不上，沒有往下算", file=sys.stderr)
            return 1
    result = {
        "seed": SEED,
        "reps": args.reps if args.simulate else None,
        "cumulative": CUMULATIVE,
        "min_t": ex.validation_min_t(CUMULATIVE),
        "published": checked,
        "conditions": run(load_closes(args.evidence), process, args.reps),
    }
    if args.out:
        text = json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
