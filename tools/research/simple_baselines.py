"""Two fixed simple rules beside the rebuilt list, the simple momentum, the
pool and TAIEX (#1917, #1314 item 142).

只列不判: a description of two segments already seen, never a test.  Both
rules are 只拿來對照: their mechanisms were registered before and did not pass
(V2, V1).  Nothing is registered and there is no option for the validation or
reserve segments.

- ``reversal``: the return of the last 5 sessions, low first;
- ``low_vol``: ``round5_research.vol_60`` as it is, low first.

Both choose from the pool's own liquid universe as the simple momentum does
(``momentum_baseline.momentum_day``), the top 5, ties by
``portfolio_research.tie_break``.  One definition each, no option to change it.

``--ranks`` writes the rules' lists (``lists/<segment>.json``) and what can be
counted without a return (``inventory.json``, ``inventory.md``).  It reads no
price after T.  Read only, refused as ``backtest_baseline``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_baseline as mb  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402

TOOL = "simple_baselines"
HOLDS, SEGMENTS, MAIN, TOP = mb.HOLDS, mb.SEGMENTS, mb.MAIN, mb.TOP
REVERSAL = 5  # sessions
RULES = ("reversal", "low_vol")
MISSING = ("suspended_or_no_close", "short_history", "missing_in_window")
POOLS = tuple(MAIN)


class BaselineError(Exception):
    """The run does not hold what the definitions promise."""


# --- the rules -----------------------------------------------------------------------


def reversal_5(item: lib.Series, at: int) -> float | None:
    """c[at] ÷ c[at − 5] − 1; missing when either end is suspended, missing or
    ≤ 0."""

    base = at - REVERSAL
    if base < 0 or item.is_suspended(base) or item.is_suspended(at):
        return None
    before, now = item.close[base], item.close[at]
    return now / before - 1.0 if before > 0 and now > 0 else None


def low_vol(item: lib.Series, at: int) -> float | None:
    return r5.vol_60(None, item, at)


VALUES: dict[str, tuple[Callable[[lib.Series, int], float | None], int]] = {
    "reversal": (reversal_5, REVERSAL),
    "low_vol": (low_vol, r5.VOL_WINDOW),
}


def value_of(rule: str, item: lib.Series, day: date) -> tuple[float | None, str]:
    """T's value, or None and why; only bars to T are read."""

    work, reach = VALUES[rule]
    at = item.position[day]
    if item.is_suspended(at) or not item.close[at] > 0:
        return None, "suspended_or_no_close"
    if at < reach:
        return None, "short_history"
    value = work(item, at)
    return (None, "missing_in_window") if value is None else (value, "")


def rules_day(panel: lib.Panel, taiex_days: Sequence[date], at: int):
    """{rule: {pool: the first ``DEPTH`` names}} on ``taiex_days[at]`` and the
    counts of the names not ranked, both rules on one universe."""

    average_days, floors = mb.floors()
    day = taiex_days[at]
    sessions = bb.window_sessions(taiex_days, at, average_days)
    liquid = bb.liquid_of(panel, sessions, average_days, min(floors.values()))
    ranked: dict[str, dict[str, list[int]]] = {}
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for rule in RULES:
        values = {name: value_of(rule, panel.series[name], day) for name in liquid}
        ranked[rule], counts[rule] = {}, {}
        for pool, floor in floors.items():
            universe = [name for name, lots in liquid.items() if lots >= floor]
            known = [name for name in universe if values[name][0] is not None]
            known.sort(key=lambda name: (values[name][0], pr.tie_break(day, name)))
            ranked[rule][pool] = known[: mb.DEPTH]
            reasons = Counter(values[n][1] for n in universe if values[n][0] is None)
            cut = values[known[TOP - 1]][0] if len(known) >= TOP else None
            counts[rule][pool] = {
                "universe": len(universe),
                "ranked": len(known),
                **{reason: reasons.get(reason, 0) for reason in MISSING},
                "days_under_top": int(len(known) < TOP),
                # The 5th and the 6th share a value: the hash chose between them.
                "days_tied_at_the_cut": int(
                    len(known) > TOP and values[known[TOP]][0] == cut
                ),
            }
    return ranked, counts


def rules_lists(panel: lib.Panel, days: Sequence[bb.Day]) -> dict[str, Any]:
    """Each rule's rows as ``momentum_baseline.days_of`` reads them."""

    taiex_days = [day for day in panel.sessions if day in panel.index_close]
    position = {day: at for at, day in enumerate(taiex_days)}
    rows: dict[str, list[Any]] = {rule: [] for rule in RULES}
    totals = {rule: {pool: Counter() for pool in POOLS} for rule in RULES}
    for item in days:
        ranked, counts = rules_day(panel, taiex_days, position[item.day])
        for rule in RULES:
            rows[rule].append(
                [item.day.isoformat(), *(ranked[rule][pool] for pool in POOLS)]
            )
            for pool in POOLS:
                totals[rule][pool].update(counts[rule][pool])
    return {
        "days": rows,
        "coverage": {
            rule: {
                pool: {"list_dates": len(days), **totals[rule][pool]} for pool in POOLS
            }
            for rule in RULES
        },
    }


# --- what is counted without a return --------------------------------------------------


def top_sets(days: Sequence[bb.Day], pool: str) -> list[set[int]]:
    return [set(bb.selected_ids(getattr(d, bb._attr(pool)))[:TOP]) for d in days]


def shared(mine: Sequence[set[int]], other: Sequence[set[int]]) -> dict[str, Any]:
    counts = [len(a & b) for a, b in zip(mine, other, strict=True)]
    return {
        "mean_names": sum(counts) / len(counts),
        "none_share": counts.count(0) / len(counts),
    }


def inventory(
    lists: Mapping[str, Sequence[bb.Day]], coverage: Mapping[str, Any]
) -> dict[str, Any]:
    """Per pool: each rule's coverage, the names it shares with the others'
    top 5 and with the pool, and how often its own top 5 stays."""

    out: dict[str, Any] = {}
    for pool in POOLS:
        tops = {name: top_sets(days, pool) for name, days in lists.items()}
        whole = [
            set(bb.selected_ids(getattr(d, bb._attr(pool)))) for d in lists["list"]
        ]
        out[pool] = {
            rule: {
                "coverage": coverage[rule][pool],
                "distinct_names": len(set().union(*tops[rule])),
                "stays_next_day": shared(tops[rule][1:], tops[rule][:-1])["mean_names"],
                "with": {
                    **{o: shared(tops[rule], tops[o]) for o in tops if o != rule},
                    "pool": shared(tops[rule], whole),
                },
            }
            for rule in RULES
        }
    return out


NAMES = {
    "list": "現行名單",
    "momentum": "簡單動能",
    "reversal": "5 日反轉",
    "low_vol": "60 日低波動",
    "pool": "同池",
}


def inventory_markdown(found: Mapping[str, Mapping[str, Any]]) -> str:
    covered, overlaps = [], []
    for segment, pools in found.items():
        for pool, rules in pools.items():
            for rule, block in rules.items():
                head = [hp.SEGMENTS[segment], hp.POOLS[pool], NAMES[rule]]
                c = block["coverage"]
                covered.append(
                    [*head, c["list_dates"], c["list_dates"] - c["days_under_top"],
                     c["universe"], c["ranked"], *(c[reason] for reason in MISSING),
                     c["days_tied_at_the_cut"]]
                )  # fmt: skip
                others = [o for o in ("list", "momentum", *RULES, "pool") if o != rule]
                overlaps.append(
                    [*head,
                     *(f"{NAMES[o]} {block['with'][o]['mean_names']:.2f} 檔"
                       f"（{ec._pct(block['with'][o]['none_share'], 1)}）"
                       for o in others),
                     f"{block['stays_next_day']:.2f}", block["distinct_names"]]
                )  # fmt: skip
    lines = [
        "# 簡單規則基準：不看報酬的盤點（#1917）",
        "",
        "只讀 T 日收盤以前的資料，沒有算任何報酬。",
        "",
        "## 排得滿幾天、缺值與排除",
        "",
        *hp.table(
            ["段", "池", "規則", "名單日", "排得滿 5 檔的天數", "流動母體（檔次）",
             "排得出名次", "T 停牌或沒有收盤", "日線不夠長", "窗口內停牌或缺值",
             "第 5、6 名同值的天數"],
            covered,
        ),
        "",
        "## 每天前 5 名重疊幾檔（括號是完全不重疊的天數）",
        "",
        *hp.table(
            ["段", "池", "規則", "對象 1", "對象 2", "對象 3", "對象 4",
             "隔天還在的檔數", "全段出現過幾檔"],
            overlaps,
        ),
        "",
    ]  # fmt: skip
    return "\n".join(lines)


# --- the run --------------------------------------------------------------------------------


def run_ranks(
    db: Path,
    out: Path,
    lists: Path,
    stored_momentum: Path,
    first_t: date = bb.FIRST_T,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    """The lists and the inventory; ``stored_momentum`` is ``evidence/1875``."""

    if out.exists() and any(out.iterdir()):
        raise BaselineError("--out is not empty")
    started = time.monotonic()
    names = [f"run1/momentum/{segment}.json" for segment in SEGMENTS]
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "tool_commit": lib._load("explore_research").tool_commit(),
        "lists_1842_sha256": mb.verify_lists(lists),
        "momentum_1875_sha256": mg.verify_1875(stored_momentum, names),
    }
    out.mkdir(parents=True, exist_ok=True)
    market, _statuses = ec.load_market(db, out, first_t)
    found = {}
    for segment, name in zip(SEGMENTS, names):
        days = mb.days_of(
            ec.read_json(lists / mb.LISTS / f"{segment}.json")["days"], segment
        )
        made = rules_lists(market.panel, days)
        ec.write_json(
            out / "lists" / f"{segment}.json",
            {"source": source, "segment": segment, **made},
        )
        whole = {
            "list": days,
            "momentum": mb.days_of(
                ec.read_json(stored_momentum / name)["days"], segment
            ),
            **{rule: mb.days_of(made["days"][rule], segment) for rule in RULES},
        }
        if len({tuple(d.day for d in found) for found in whole.values()}) != 1:
            raise BaselineError(f"{segment}: the lists do not have the same dates")
        found[segment] = inventory(whole, made["coverage"])
        progress(f"{segment}: {len(days)} list dates")
    ec.write_json(out / "inventory.json", {"source": source, "segments": found})
    (out / "inventory.md").write_text(inventory_markdown(found), encoding="utf-8")
    ec.write_json(
        out / "timings.json", {"elapsed": round(time.monotonic() - started, 1)}
    )
    return found


# --- the command line --------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB (read only)")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--lists", required=True, help="evidence/1842 (read only)")
    parser.add_argument("--evidence", required=True, help="evidence/1875 (read only)")
    parser.add_argument(
        "--ranks", action="store_true", required=True, help="no return is computed"
    )
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    db = Path(args.db)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}))
        return 2
    with mb.reading(db):
        run_ranks(
            db,
            Path(args.out),
            Path(args.lists),
            Path(args.evidence),
            progress=lambda text: print(text, file=sys.stderr, flush=True),
        )
    print(json.dumps({"out": args.out}))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
