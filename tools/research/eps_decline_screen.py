"""The eighth cheap screen: the 5 names whose quarterly EPS fell most left out (#2035).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  At most one of its two definitions is nominated, and at most for forward
watching.  One condition on two lists of 20 names, 60 sessions, bought at the open
after T: ``EPSH`` on the frozen H2 (``explore_research``'s X2), ``EPSF`` on the frozen
F2 (``round10_research`` version 1).

- **Condition**: ``round59_research.eps_growth_yield_raw`` unchanged (the newest
  quarter's own EPS less the same quarter's a year before, over the unadjusted close)
  at the name's bar before T; the 5 lowest of the 20 leave.  Values equal to
  ``round59_research.TIE_DIGITS`` decimals are a tie, as there, and go by the list's own
  order, the better rank first.  Without a value a name stays, so a day with fewer
  than 5 loses fewer.
- **Who comes in**: the same list's ranks from 21 on, whatever their own EPS.  The
  stored lists have 20 ranks: all are ranked again, and the first 20 must be theirs.
- **Random twins**: as many of the 20 out the same day, drawn from those with a value, the
  definition's own names in, by ``first_screen``'s two draws.  The two definitions are
  one batch: a seed's best of the two makes the bar.
- **REV beside it**: whom ``first_screen``'s ``REV`` takes out of the same 20, to say how
  many leave by both, and what the two kinds made.  Described only.

The discount for how long a name stays out, scores and the floor of 2.25 are
``exclude_screen``'s and ``guarantee_screen``'s, a trade's net return and nomination
``first_screen``'s, imported; so the random scores are of ``2004:<code>:<draw>:<0 to 999>``.
Before a new list is traded H2's whole exploration segment must come out cell by cell
as #864 stored it, by the ±10% limit it used, and F2's as #944 did (exit 3).  Both
lists are of one panel: F2's context holds H2's.

``definitions_sha256`` is of the rules here (``OWN``), what they take from the other tools
(``TAKEN``) and all ``revenue_f2_screen`` hashes.  The engine and the tools in ``TAKEN``
are followed one step only: what those call in turn is known by ``tool_commit`` alone.
``--inventory`` stops at names and dates: no return is computed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import statistics
import sys
import time
from bisect import bisect_left
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_growth_screen as ag  # noqa: E402
import block_lone_screen as bl  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import feature_evidence as features  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as gs  # noqa: E402
import hold_paired as hp  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import revenue_f2_screen as rf  # noqa: E402
import round10_research as r10  # noqa: E402
import round59_research as r59  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2035"
TOOL = "eps_decline_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8314369667"
DECISION = _ISSUE + "2035#issuecomment-8314943230"  # empty: --inventory only
LABEL = fs.LABEL

TOP, SWAP, HOLD, LAST = fs.TOP, fs.SWAP, fs.HOLD, fs.LAST
BASES = {"EPSH": "H2", "EPSF": "F2"}  # definition: the list it is taken from
CODES = tuple(BASES)
NAME = "單季 EPS 年增額 ÷ 股價最低的 5 檔"
SIGN = -1  # the smallest leave
NO_VALUE = "no quarter"
HEAVY = 0.05  # an industry this much heavier among the places out is listed
# the recount, on the 20 of each list: dates, places out, places without a value, places
# REV takes out as well
APPROVED_DATES, APPROVED = 1262, 6310
APPROVED_MISSING = {"EPSH": 28, "EPSF": 0}
APPROVED_REV = {"EPSH": 1939, "EPSF": 1957}
# ``exclude_screen``'s rule, from the inventory's names; counted again in every run
DISCOUNT = {"EPSH": 1.0, "EPSF": 1.0}

ScreenError = fs.ScreenError


# --- the lists ---------------------------------------------------------------------------


@dataclasses.dataclass
class Day(es.Day):
    """``ranked``: a list's first 25; ``values``: the signal of its 20."""

    values: dict[int, float | None] = dataclasses.field(default_factory=dict)
    revenue_out: tuple[int, ...] = ()  # whom REV takes out of the same 20
    sectors: dict[int, str] = dataclasses.field(default_factory=dict)


def signal(market: pr.Market, item: lib.Series, at: int) -> float | None:
    """The signal at the instrument's bar before T's (``at``)."""

    if at < 1:
        return None
    value = r59.eps_growth_yield_raw(market, item, at - 1)
    return None if value is None or value != value else round(value, r59.TIE_DIGITS)


def leave_out(code: str, one: Day) -> None:
    top = one.ranked[:TOP]
    order = {n: rank for rank, n in enumerate(top)}
    made = one.made[code] = fs.exclude(one.ranked, one.values, SIGN, order)
    one.answers[code] = {
        n: (None, NO_VALUE) if one.values[n] is None else (n in made.out, "")
        for n in top
    }


def revenue_out(panel: lib.Panel, one: Day) -> tuple[int, ...]:
    """Whom ``first_screen``'s REV takes out of the same list."""

    name, sign = fs.EXCLUSIONS["REV"]
    top = one.ranked[:TOP]
    values = {
        n: fs.signal(name, item, item.position[one.day])
        for n, item in ((n, panel.series[n]) for n in top)
    }
    tie = {n: pr.tie_break(one.day, n) for n in top}
    return fs.exclude(one.ranked, values, sign, tie).out


def load(db: Path, out: Path) -> r10.Context:
    return r10.load(db, r10.LOAD_FROM, LAST, out / "raw")


def build(ctx: r10.Context, db: Path, source: Path) -> dict[str, list[Day]]:
    """Each definition's signal dates whose 60 sessions end in the segment."""

    panel = ctx.panel
    stored = fs.stored_lists(source, panel.symbols)
    first, last = fs.window(panel.sessions)
    con = lib.connect_read_only(db)
    try:
        sectors = dict(con.execute("select id, industry from instruments"))
    finally:
        con.close()
    days: dict[str, list[Day]] = {code: [] for code in CODES}
    for at in range(first, last + 1):
        day = panel.sessions[at]
        members = lib.universe(panel, day, r10.MIN_LOTS)
        rows = {
            "H2": er._rank(ctx.base, bl.X2, day, members)[0],
            "F2": r10.rank_f2(ctx, r10.HYPOTHESES["F2"], day, members).rows,
        }
        for code, base in BASES.items():
            ranked = [row[0] for row in rows[base][: TOP + SWAP]]
            if ranked[:TOP] != stored[base].get(day):
                raise ScreenError(f"{base}'s list of {day} is not the stored one")
            one = Day(at, day, ranked, sectors={n: sectors[n] or "" for n in ranked})
            for n in ranked[:TOP]:
                item = panel.series[n]
                one.values[n] = signal(ctx.market, item, item.position[day])
            leave_out(code, one)
            one.revenue_out = revenue_out(panel, one)
            days[code].append(one)
    return days


# --- the inventory: names and dates only ------------------------------------------------------


def sector_shares(
    days: Sequence[Day], names_of: Callable[[Day], Sequence[int]]
) -> dict[str, float]:
    found = Counter(d.sectors[n] for d in days for n in names_of(d))
    return {k: v / found.total() for k, v in sorted(found.items())}


def counted(code: str, days: Sequence[Day]) -> dict[str, Any]:
    """One definition's counts."""

    made = [d.made[code] for d in days]
    names = Counter(n for m in made for n in m.out)
    out = sum(names.values())
    values = [[d.values[n] for n in m.out] for d, m in zip(days, made, strict=True)]
    top = sector_shares(days, lambda d: d.ranked[:TOP])
    gone = sector_shares(days, lambda d: d.made[code].out)
    held = gs.concentration(days, code)
    return {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        "places": TOP * len(days),
        "missing": sum(v is None for d in days for v in d.values.values()),
        "out": out,
        "a_day": out / len(days),
        "dates_under_5_out": sum(len(m.out) < SWAP for m in made),
        "dates_under_20": sum(len(m.names) < TOP for m in made),
        "dates_tied_at_the_line": sum(
            bool(v)
            and max(v) in [d.values[n] for n in d.ranked[:TOP] if n not in m.out]
            for d, m, v in zip(days, made, values, strict=True)
        ),
        "out_below_zero": sum(v < 0 for one in values for v in one) / max(1, out),
        "out_by_revenue_too": sum(
            len({*m.out} & {*d.revenue_out}) for d, m in zip(days, made, strict=True)
        ),
        "different_names_out": len(names),
        "top_ten_names_share": sum(c for _, c in names.most_common(10)) / max(1, out),
        "days_out_in_a_row": fs.stays([m.out for m in made]),
        "sectors": {
            "top_20": top,
            "out": gone,
            "in": sector_shares(days, lambda d: d.made[code].into),
            "heavy": [k for k, v in gone.items() if v - top.get(k, 0) >= HEAVY],
        },
        **held,
        "visible": gs.visible(days, code, held["discount"]),
    }


def inventory(days: Mapping[str, Sequence[Day]]) -> dict[str, Any]:
    return {code: counted(code, days[code]) for code in CODES}


def stopped_by(found: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Why the batch may not go on."""

    asked = []
    for code in CODES:
        mine = found[code]
        asked += [
            (f"{code} dates", mine["signal_dates"], APPROVED_DATES),
            (f"{code} places", mine["out"], APPROVED),
            (f"{code} without a value", mine["missing"], APPROVED_MISSING[code]),
            (f"{code} by REV too", mine["out_by_revenue_too"], APPROVED_REV[code]),
            (f"{code} dates under 5", mine["dates_under_5_out"], 0),
            (f"{code} dates under 20", mine["dates_under_20"], 0),
            (f"{code} discount", mine["discount"], DISCOUNT[code]),
        ]
    return [f"{what}: {got}, not {want}" for what, got, want in asked if got != want]


# --- money ------------------------------------------------------------------------------------


def reconciled(
    ctx: r10.Context, db: Path, source: Path, out: Path
) -> dict[str, dict[str, Any]]:
    """Both lists' whole exploration segments again."""

    return {
        "H2": fs.same_as_864(ctx.base, db, source, out),
        "F2": rf.same_as_944(ctx, db, source, out),
    }


def to_pass(code: str, twins: Mapping[str, Any], bar: float, share: float) -> float:
    """What a name out must cost on average to pass ``bar``, by the deviation the
    twins drawn by the year turned out to have."""

    return bar * DISCOUNT[code] * twins["year"]["each"][code]["stdev"] / share


def reading(
    base: str,
    result: Mapping[str, float],
    scores: Mapping[str, float],
    gap: Mapping[str, Any],
) -> str:
    """Fixed before any return."""

    if result["score"] > scores["bar"]:
        if min(result["first_delta"], result["second_delta"]) <= 0:
            return f"分數過線，但前半、後半沒有都比 {base} 高，不提名"
        return "有提名資格，最多到前瞻觀察"
    if rf.worse(gap):
        return f"不提名；和 {base} 的差是負的，兩種區塊的區間都不含 0：拿掉之後變差"
    if scores["raw"] > scores["bar"]:
        return "打過集中程度的折扣後沒過線，不提名"
    if result["score"] > scores["p95"]:
        return f"過了整批隨機名單的門檻，沒過 {gs.FLOOR} 的下限，不提名"
    return "分數沒過線，不提名：分不出來"


def by_revenue(
    code: str, days: Sequence[Day], nets: Sequence[fs.Nets]
) -> dict[str, Any]:
    """The places out in two: those REV takes out as well, and the rest."""

    both = bl.arm(
        days, nets, lambda d: [n for n in d.made[code].out if n in d.revenue_out]
    )
    alone = bl.arm(
        days, nets, lambda d: [n for n in d.made[code].out if n not in d.revenue_out]
    )
    return {
        half: {"both": fs.group(both[p]), "alone": fs.group(alone[p])}
        for half, p in fs.halves(days).items()
    }


def one_definition(
    ctx: er.Context, code: str, days: Sequence[Day], nets: Sequence[fs.Nets], last: int
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], float]:
    """(the result without its score, its block, both curves, the base's mean)."""

    halves, base_name = fs.halves(days), BASES[code]
    lists: dict[str, Callable[[Day], Sequence[int]]] = {
        base_name: lambda d: d.ranked[:TOP],
        code: lambda d: d.made[code].names,
    }
    lines = {}
    for key, names in lists.items():
        lines[key] = {"all": es.curve(ctx, days, nets, names, last)}
        for half in ("first", "second"):
            part = halves[half]
            end = days[part][-1].at + HOLD  # its own account, to its last due session
            lines[key][half] = es.curve(ctx, days[part], nets[part], names, end, False)

    def arms(how=fs.value) -> list[es.Arm]:
        return [bl.arm(days, nets, names, how) for names in lists.values()]

    def gaps(both: Sequence[es.Arm]) -> dict[str, Any]:
        return {half: fs.gap(both[1][p], both[0][p]) for half, p in halves.items()}

    base, mine = arms()
    found, whole = gaps((base, mine)), fs.group(mine)
    returns = lines[code]["all"]["returns"], lines[base_name]["all"]["returns"]
    result = {
        "first_delta": found["first"]["mean"],
        "second_delta": found["second"]["mean"],
        "mean_delta": found["all"]["mean"],
        "win_rate": whole["win_rate"],
        "drawdown": lines[code]["all"]["max_drawdown"],
        "turnover": lines[code]["all"]["turnover"],
        "coverage": whole["trades"] / (TOP * len(days)),
        "beat_20d": ss.share(ss.wins(*returns)),
    }
    # the same two parts of the win rate: a trade is worth 1 when it made money
    wins = [
        {n: None if v is None else fs.Net(ag.won(v), v.overdue) for n, v in k.items()}
        for k in nets
    ]
    block = {
        "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
        "base": {h: fs.group(base[p]) for h, p in halves.items()},
        "gaps": found,
        "win_gaps": gaps(arms(ag.won)),
        "other_rules": {
            name: fs.pooled(other) - fs.pooled(one)
            for name, (one, other) in ((k, arms(how)) for k, how in es.CHANGE.items())
        },
        "parts": es.parts_of(code, days, nets),
        "win_parts": es.parts_of(code, days, wins),
        "who": es.who(code, days, nets),
        "by_revenue": by_revenue(code, days, nets),
    }
    curves = {
        key: {
            h: {k: v for k, v in one.items() if k != "returns"}
            for h, one in both.items()
        }
        for key, both in lines.items()
    }
    return result, block, curves, fs.pooled(base)


def measured(
    ctx: er.Context,
    days: Mapping[str, Sequence[Day]],
    progress: Callable[[str], None],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[fs.Nets]]]:
    """(the fields of ``screen results``, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    nets: dict[str, list[fs.Nets]] = {}
    results, blocks, curves, means = {}, {}, {}, {}
    for code in CODES:
        nets[code] = [
            {n: fs.net_of(ctx.market.quote, n, d.at + 1, last) for n in d.ranked}
            for d in days[code]
        ]
        progress(f"trades-{code}")
        results[code], blocks[code], lines, means[code] = one_definition(
            ctx, code, days[code], nets[code], last
        )
        curves.update(lines)
        progress(f"definition-{code}")
    actual = {code: results[code]["mean_delta"] for code in CODES}
    twins = {}
    for kind in fs.KINDS:
        batch = {
            code: es.twin_deltas(code, kind, days[code], nets[code], means[code])
            for code in CODES
        }
        twins[kind] = fs.standardised(batch, actual)
        progress(f"twins-{kind}")
    bar = 0.0
    for code in CODES:
        each = gs.judged(code, twins, DISCOUNT[code])
        scores = gs.together({code: each})
        bar = scores["bar"]  # of the whole batch: the same for both
        results[code]["score"] = scores["score"]
        share = statistics.fmean(len(d.made[code].out) for d in days[code]) / TOP
        blocks[code].update(
            scores={**each, **scores},
            to_pass_a_name_out=to_pass(code, twins, bar, share),
            worse=rf.worse(blocks[code]["gaps"]["all"]),
            reads=reading(
                BASES[code], results[code], scores, blocks[code]["gaps"]["all"]
            ),
        )
    return (
        {"best_random_p95": bar, "results": results},
        {
            "definitions": blocks,
            "twins": twins,
            "curves": curves,
            # a tie goes to the last code
            "nominated": fs.nominate({c: results[c] for c in sorted(CODES, reverse=True)}, bar),
        },
        nets,
    )  # fmt: skip


# --- what is frozen ------------------------------------------------------------------------------

OWN = (
    "VERSION", "TOP", "SWAP", "HOLD", "LAST", "BASES", "CODES", "SIGN", "NO_VALUE", "HEAVY",
    "APPROVED_DATES", "APPROVED", "APPROVED_MISSING", "APPROVED_REV", "DISCOUNT", "Day", "signal",
    "leave_out", "revenue_out", "load", "build", "sector_shares", "counted", "inventory",
    "stopped_by", "reconciled", "to_pass", "reading", "by_revenue", "one_definition", "measured",
)  # fmt: skip
# what ``OWN`` takes from the other tools and ``revenue_f2_screen.covered`` has not,
# with the parts the signal is made of
TAKEN = (
    (r59, "eps_growth_yield_raw"), (r59, "TIE_DIGITS"), (features, "_quarter_eps"),
    (lib, "QUARTER_STALE_DAYS"), (lib, "_load_quarters"), (bl, "X2"), (bl, "arm"), (er, "_rank"),
    (er, "HYPOTHESES"), (fs, "same_as_864"), (fs, "limits_of_864"), (fs, "KINDS"), (pr, "Market"), (lib, "Series"),
    (lib, "Panel"),
)  # fmt: skip


def covered() -> dict[str, str]:
    """{module.name: its source or value}: ``OWN``, ``TAKEN`` and all of
    ``revenue_f2_screen``'s."""

    def text(thing: Any) -> str:
        if inspect.isroutine(thing) or inspect.isclass(thing):
            return inspect.getsource(thing)
        return repr(thing)

    return {
        **rf.covered(),
        **{f"{module.__name__}.{name}": text(getattr(module, name)) for module, name in TAKEN},
        **{f"{TOOL}.{name}": text(globals()[name]) for name in OWN},
    }  # fmt: skip


def definitions_sha256() -> str:
    text = json.dumps(covered(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def frozen() -> dict[str, Any]:
    """The batch for ``topic_index.py screen freeze``."""

    return {
        "batch": f"{DESIGN}-1",
        "decision": DECISION,
        "base": "EPSH：H2（explore_research X2：high_gap_240 大者先）；EPSF：F2（round10_research 第 1 版：vol_720 "
        "較小的一半裡，cash_yield_12m 與 mom_240_20 的平均名次小者先）；都是 N＝20、K＝60",
        "size": TOP,
        "days": HOLD,
        "seed": int(fs.DESIGN),
        "control": (
            "各自的底名單；同一天從底名單的 20 檔裡有值的，隨機拿掉同樣檔數、補進和定義當天相同的股票，"
            f"{es.SEEDS} 個種子，種子字串 {fs.DESIGN}:<代號>:<day｜year>:<0～{es.SEEDS - 1}>，兩種抽法："
            + "、".join(fs.KIND_NAMES.values())
            + "；差減自己隨機名單的平均、除以標準差成分數，門檻是每個種子兩個定義最高分的第 95 百分位；"
            f"兩種抽法取較低的分數，要嚴格超過兩種較高的門檻與 {gs.FLOOR} 較大的那一個；分數先除以集中程度的折扣（"
            + "、".join(f"{code} {DISCOUNT[code]}" for code in CODES)
            + "；同一檔一年內被拿掉的名單日數，實際除以每年重抽，開平方，小於 1 當 1），"
            "取原本的與打過折的較低的一個；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": code,
                "role": "排除",
                "signal": "round59_research.eps_growth_yield_raw（最新一季單季 EPS 減去年同季，除以未還原收盤；算到 T 的前一根日線；"
                f"季底離那天超過 {lib.QUARTER_STALE_DAYS} 天、單季或去年同季算不出來、收盤不大於 0 就沒有值），{base} 的 {TOP} 檔裡最低的 {SWAP} 檔拿掉，"
                f"小數 {r59.TIE_DIGITS} 位相同算同值，照 {base} 的名次先後；沒有值的留下，有值的不到 {SWAP} 檔就只拿掉有值的；"
                f"由 {base} 第 {TOP + 1} 名起依序遞補同樣檔數，遞補的不看條件；{TOOL} 第 {VERSION} 版 {definitions_sha256()[:8]}",
                "direction": f"每筆扣成本後平均比 {base} 高",
            }
            for code, base in BASES.items()
        ],
    }


def freeze_problems(path: Path) -> list[str]:
    """The published freeze must be of exactly these definitions."""

    if not DECISION:
        return ["the definitions are not approved yet: --inventory only"]
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"{path}: {error}"]
    mine = frozen()
    same = kept.get("definition") == mine
    if not same or kept.get("sha256") != topic_index.definition_hash(mine):
        return [f"{path} is not the freeze of these definitions"]
    return []


# --- the command line ------------------------------------------------------------------------------


def write_names(out: Path, name: str, panel: lib.Panel, days, nets=None) -> None:
    """Each list's 25 ranks: the signal of the first 20, who left, whom REV takes out,
    who is bought, and with ``nets`` each one's net return."""

    heads = ["definition", "signal_date", "rank", "exchange", "symbol", "eps_growth_yield",
             "out", "revenue_out", "held"]  # fmt: skip
    rows = []
    for code in CODES:
        for at, d in enumerate(days[code]):
            made = d.made[code]
            for rank, n in enumerate(d.ranked, 1):
                value = d.values.get(n)
                row = [code, d.day, rank, *panel.symbols[n][:2], "" if value is None else f"{value:.10f}",
                       int(n in made.out), int(n in d.revenue_out), int(n in made.source)]  # fmt: skip
                if nets is not None:
                    net = nets[code][at][n]
                    row += ["", ""] if net is None else [f"{net.value:.10f}", int(net.overdue)]  # fmt: skip
                rows.append(row)
    mg.write_rows(out / name, [*heads, *([] if nets is None else ["net", "overdue"])], rows)  # fmt: skip


def run(
    db: Path, source: Path, out: Path, freeze: Path | None,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:  # fmt: skip
    started, timings = time.monotonic(), {}

    def lap(name: str) -> None:
        timings[name] = round(time.monotonic() - started - sum(timings.values()), 1)
        progress(f"{name}: {timings[name]} s")

    out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {
        "design": DESIGN,
        "label": LABEL,
        "definitions_sha256": definitions_sha256(),
        "tool_commit": er.tool_commit(),
    }
    ec.write_json(out / "definitions.json", frozen())
    ec.write_json(out / "covered.json", covered())
    ctx = load(db, out)
    lap("load")
    if freeze is not None:
        report["again"] = reconciled(ctx, db, source, out)
        lap("again")
    days = build(ctx, db, source)
    write_names(out, "seats.csv", ctx.panel, days)
    lap("lists")
    report["inventory"] = inventory(days)
    ec.write_json(out / "inventory.json", report)
    lap("inventory")
    problems = stopped_by(report["inventory"])
    if problems:
        raise ScreenError("; ".join(problems))
    if freeze is not None:
        fields, blocks, nets = measured(ctx.base, days, lap)
        report.update(fields, **blocks)
        digest = json.loads(freeze.read_text(encoding="utf-8"))["sha256"]
        ec.write_json(
            out / "screen.json",  # for topic_index.py screen results
            {
                "batch": frozen()["batch"],
                "sha256": digest,
                "segment": "探索段",
                **fields,
            },
        )
        ec.write_json(out / "report.json", report)
        write_names(out, "names.csv", ctx.panel, days, nets)
        text = "\n".join(summary_lines(report)) + "\n"
        (out / "summary.md").write_text(text, encoding="utf-8")
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


GROUPS = {"out": "拿掉的", "in": "遞補的", "stayed": "留下的（有值）", "no_answer": "留下的（沒有值）"}  # fmt: skip
SPLIT = {"both": "拿掉的：也被 REV 拿掉", "alone": "拿掉的：只被這個條件拿掉"}


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    draws, halves, parts, groups, gaps, rules, notes = [], [], [], [], [], [], []

    def cells(one: Mapping[str, Any]) -> list[Any]:
        if not one["trades"]:
            return [0, "—", "—"]
        return [one["trades"], pct(one["net"]), pct(one["win_rate"], 1)]

    for code, base in BASES.items():
        r, b = report["results"][code], report["definitions"][code]
        s, count = b["scores"], report["inventory"][code]
        notes += [
            f"- {code}（{base} 拿掉{NAME}）：每天拿掉 {count['a_day']:.2f} 檔，{count['out_by_revenue_too'] / count['out']:.1%} 也被 REV 拿掉；"
            f"買到的席次 {pct(r['coverage'], 1)}；20 日視窗贏 {base} {pct(r['beat_20d'], 1)}（不是贏過大盤，也不是每筆的勝率）",
            f"- {code} 提名用的分數 {r['score']:.2f}（較低的分數 {s['raw']:.2f}，折扣 {s['discount']:.4f}，打過折 {s['discounted']:.2f}，取較低的）；"
            f"照事先寫死的規則：{b['reads']}；拿掉的每席大約要差 {points(b['to_pass_a_name_out'])} 個百分點才過線",
        ]
        for kind, t in report["twins"].items():
            e = t["each"][code]
            draws.append([code, fs.KIND_NAMES[kind], points(e["mean"]), points(e["stdev"]), f"{e['score']:.2f}",
                          f"{es.lower(e['score'], s['discount']):.2f}", pct(e["at_least"], 1), f"{t['threshold']:.2f}"])  # fmt: skip
        rules.append([code, *(points(v) for v in b["other_rules"].values())])
        for half, name in es.HALF.items():
            for key in (code, base):
                g = b["groups" if key == code else "base"][half]
                curve = report["curves"][key][half]
                change = [*ranges(b["gaps"][half]), *ranges(b["win_gaps"][half])] if key == code else ["—"] * 6  # fmt: skip
                halves.append([key, name, *cells(g), *change, pct(curve["max_drawdown"]), f"{curve['turnover']:.2f}"])  # fmt: skip
            for what, both in (("每筆", b["parts"][half]), ("勝率", b["win_parts"][half])):  # fmt: skip
                parts.append([code, what, name, *ranges(both["who_left"]), *ranges(both["who_came"])])  # fmt: skip
            mine = b["who"][half]
            groups += [[code, name, label, *cells(mine["groups"][k])] for k, label in GROUPS.items()]  # fmt: skip
            groups += [[code, name, label, *cells(b["by_revenue"][half][k])] for k, label in SPLIT.items()]  # fmt: skip
            gap = mine["gaps"]["out_less_stayed"]
            gaps.append([code, name, gap["dates"], *ranges(gap["gap"])])
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    again = report["again"]
    return [
        f"# 第八批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {again['H2']['days']} 日和 #864、F2 探索段 {again['F2']['days']} 日和 #944 的存證逐格相同",
        f"- 門檻 {report['best_random_p95']:.2f}：兩種抽法各取每個種子兩個定義最高分的第 95 百分位，較高的與下限 {gs.FLOOR} 取較大的",
        f"- 提名：{report['nominated'] or '沒有，整批停'}",
        *notes,
        "- 兩個定義的名單日相同，大盤的影響也相同，不是兩次獨立的證據",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和底名單比，每筆扣成本後", "",
        *hp.table(["名單", "段", "筆數", "每筆", "勝率", *heads, *("勝率" + h for h in heads), "最大回撤", "年換手"], halves),
        "", "## 分數與門檻", "",
        *hp.table(["代號", "抽法", "平均（百分點）", "標準差", "分數", "打過折（取較低的）", "隨機 ≥ 實際", "這種抽法的門檻"], draws),
        "", "## 獲利那一塊，還是遞補的本來就比較好", "",
        "獲利那一塊＝定義 − 平均的隨機名單；遞補那一塊＝平均的隨機名單 − 底名單。兩個加起來就是和底名單的差。", "",
        *hp.table(["代號", "比什麼", "段", *("獲利：" + h for h in heads), *("遞補：" + h for h in heads)], parts),
        "", "## 拿掉的、遞補的、留下的", "",
        "「也被 REV 拿掉」與「只被這個條件拿掉」只描述，不判定。", "",
        *hp.table(["代號", "段", "哪些", "筆數", "每筆", "勝率"], groups), "",
        "同一天，拿掉的減留下的（有值）：", "",
        *hp.table(["代號", "段", "兩邊都有的天數", *heads], gaps),
        "", "## 換一種算法，和底名單的差（百分點）", "",
        *hp.table(["代號", "主要算法", "賣不掉的不算", "賣不掉的全部賠光", "買不到的算 0"], rules),
    ]  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = es._parser()  # the same five options
    parser.prog, parser.description = f"{TOOL}.py", __doc__
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    db, out = Path(args.db), Path(args.out)
    freeze = None if args.inventory else Path(args.freeze)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if freeze is not None:
        problems += freeze_problems(freeze)
    if out.is_dir() and any(out.iterdir()):
        problems.append(f"{out} is not empty")
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        run(db, Path(args.source), out, freeze,
            lambda text: print(text, file=sys.stderr, flush=True))  # fmt: skip
    except ScreenError as error:
        print(json.dumps({"stopped": str(error)}, ensure_ascii=False))
        return ss.STOP
    print(json.dumps({"out": str(out.resolve()), "inventory": args.inventory}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
