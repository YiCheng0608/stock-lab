"""The seventh cheap screen: the 5 of F2's 20 whose revenue grew least left out (#2029).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  Its one definition is nominated at most for forward watching.  It asks whether
what #2004 nominated on H2 (``first_screen``'s ``REV``) is seen again on another list.

- **Base**: the frozen F2 (``round10_research`` version 1), 20 names, 60 sessions,
  bought at the open after T.
- **Condition** (``REVF``): ``REV``'s own, unchanged: ``feature_evidence.revenue_yoy`` at
  the name's bar before T; the 5 lowest of the 20 leave, ties by ``first_screen``'s hash.
  Without a value a name stays, so a day with fewer than 5 loses fewer.
- **Who comes in**: F2's ranks from 21 on, as many as left, whatever their own revenue.
  #944 stored 20 ranks: all are ranked again (``rank_f2``), and the first 20 must be its.
- **Random twins**: as many of the 20 out the same day, drawn from those with a value, the
  definition's own names in, by ``first_screen``'s two draws.  (``REV``'s own twins drew
  from all 20, with a value or not.)

The discount for how long a name stays out, scores and the floor of 2.25 are
``exclude_screen``'s and ``guarantee_screen``'s, a trade's net return and nomination
``first_screen``'s, imported; so the random scores are of ``2004:REVF:<draw>:<0 to 999>``.
Before the new list is traded F2's whole exploration segment must come out cell by cell
as #944 stored it (exit 3).  #944 ran after #922, so by the price limits of the date: no
±10% step as for #864.

``definitions_sha256`` is of the rules here (``OWN``), what they take from the other tools
(``TAKEN``) and all ``guarantee_screen`` hashes.  The engine and the tools in ``TAKEN`` are
followed one step only: what those call in turn is known by ``tool_commit`` alone.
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
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2029"
TOOL = "revenue_f2_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8310886797"
DECISION = _ISSUE + "2029#issuecomment-8311254132"  # empty: --inventory only
LABEL = fs.LABEL

TOP, SWAP, HOLD, LAST = fs.TOP, fs.SWAP, fs.HOLD, fs.LAST
CODE, BASE = "REVF", "F2"
NAME = "月營收年增率最低的 5 檔"
SIGNAL, SIGN = fs.EXCLUSIONS["REV"]
NO_VALUE = "no revenue"
SECTORS = {"14": "建材營造", "28": "金融保險"}  # instruments.industry, listed only
# the recount of the ruling, on F2's 20: dates, places out, places without a value
APPROVED_DATES, APPROVED, APPROVED_MISSING = 1262, 6310, 1223
# ``exclude_screen``'s rule, from the inventory's names; counted again in every run
DISCOUNT = 1.0

ScreenError = fs.ScreenError


# --- the lists ---------------------------------------------------------------------------


@dataclasses.dataclass
class Day(es.Day):
    """``ranked``: F2's first 25; ``values``: the signal of its 20."""

    values: dict[int, float | None] = dataclasses.field(default_factory=dict)
    sectors: dict[int, str] = dataclasses.field(default_factory=dict)


def leave_out(one: Day) -> None:
    top = one.ranked[:TOP]
    tie = {n: pr.tie_break(one.day, n) for n in top}
    made = one.made[CODE] = fs.exclude(one.ranked, one.values, SIGN, tie)
    one.answers[CODE] = {
        n: (None, NO_VALUE) if one.values[n] is None else (n in made.out, "")
        for n in top
    }


def load(db: Path, out: Path) -> r10.Context:
    return r10.load(db, r10.LOAD_FROM, LAST, out / "raw")


def build(ctx: r10.Context, db: Path, source: Path) -> list[Day]:
    """The signal dates whose 60 sessions end in the segment."""

    panel = ctx.panel
    stored = fs.stored_lists(source, panel.symbols)[BASE]
    first, last = fs.window(panel.sessions)
    con = lib.connect_read_only(db)
    try:
        sectors = dict(con.execute("select id, industry from instruments"))
    finally:
        con.close()
    days = []
    for at in range(first, last + 1):
        day = panel.sessions[at]
        members = lib.universe(panel, day, r10.MIN_LOTS)
        rows = r10.rank_f2(ctx, r10.HYPOTHESES[BASE], day, members).rows
        ranked = [row[0] for row in rows[: TOP + SWAP]]
        if ranked[:TOP] != stored.get(day):
            raise ScreenError(f"F2's list of {day} is not #944's")
        one = Day(at, day, ranked, sectors={n: sectors[n] or "" for n in ranked})
        for n in ranked[:TOP]:
            item = panel.series[n]
            one.values[n] = fs.signal(SIGNAL, item, item.position[day])
        leave_out(one)
        days.append(one)
    return days


# --- the inventory: names and dates only ------------------------------------------------------


def inventory(days: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    made = [d.made[CODE] for d in days]
    names = Counter(n for m in made for n in m.out)
    out = sum(names.values())
    values = [[d.values[n] for n in m.out] for d, m in zip(days, made, strict=True)]
    held = gs.concentration(days, CODE)

    def sectors(names_of: Callable[[Day], Sequence[int]]) -> dict[str, float]:
        found = Counter(d.sectors[n] for d in days for n in names_of(d))
        return {name: found[k] / max(1, found.total()) for k, name in SECTORS.items()}

    return {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        "places": TOP * len(days),
        "missing": sum(v is None for d in days for v in d.values.values()),
        "out": out,
        "a_day": out / len(days),
        "a_day_halves": {
            half: statistics.fmean(len(m.out) for m in made[p])
            for half, p in fs.halves(days).items()
        },
        "dates_under_5_out": sum(len(m.out) < SWAP for m in made),
        "dates_under_20": sum(len(m.names) < TOP for m in made),
        "dates_tied_at_the_line": sum(
            bool(v)
            and max(v) in [d.values[n] for n in d.ranked[:TOP] if n not in m.out]
            for d, m, v in zip(days, made, values, strict=True)
        ),
        "out_below_zero": sum(v < 0 for one in values for v in one) / max(1, out),
        "different_names_out": len(names),
        "top_ten_names_share": sum(c for _, c in names.most_common(10)) / max(1, out),
        "days_out_in_a_row": fs.stays([m.out for m in made]),
        "sectors": {
            "top_20": sectors(lambda d: d.ranked[:TOP]),
            "out": sectors(lambda d: d.made[CODE].out),
            "in": sectors(lambda d: d.made[CODE].into),
        },
        **held,
        "visible": gs.visible(days, CODE, held["discount"]),
    }


def stopped_by(found: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on."""

    asked = (
        ("dates", found["signal_dates"], APPROVED_DATES),
        ("places", found["out"], APPROVED),
        ("places without a value", found["missing"], APPROVED_MISSING),
        ("dates under 5", found["dates_under_5_out"], 0),
        ("dates under 20", found["dates_under_20"], 0),
        ("discount", found["discount"], DISCOUNT),
    )
    return [f"{what}: {got}, not {want}" for what, got, want in asked if got != want]


# --- F2 again ------------------------------------------------------------------------------------

CELLS = {
    "equity.csv": ("date", BASE, pr.POPULATION, "taiex_close"),
    "picks.csv": ("signal_date", "rank", "exchange", "symbol"),
    "trades.csv": ("account", "exchange", "symbol", "bought", "due", "sold", "how",
                   "cost", "proceeds"),
}  # fmt: skip


def differences(stored: Path, mine: Path) -> list[str]:
    """Where the rerun is not #944's file, cell by cell as text."""

    problems = []
    for name, keep in CELLS.items():
        a, b = ss.read_rows(stored / name), ss.read_rows(mine / name)
        if len(a) != len(b):
            problems.append(f"{name}: {len(a)} rows stored, {len(b)} now")
            continue
        wrong = [i for i, (x, y) in enumerate(zip(a, b)) if any(x[k] != y[k] for k in keep)]  # fmt: skip
        if wrong:
            problems.append(f"{name}: {len(wrong)} rows differ, the first {wrong[0]}")
    return problems


def same_as_944(ctx: r10.Context, db: Path, source: Path, out: Path) -> dict[str, Any]:
    """F2's whole exploration segment again."""

    issue, folder, column, _ = ss.STORED[BASE]
    for name in CELLS:
        key = f"{issue}/{folder}/{name}"
        if hashlib.sha256((source / key).read_bytes()).hexdigest() != ss.FILES[key]:
            raise ScreenError(f"{key} is not the stored file")
    result = r10.run_one(ctx, db, BASE, r10.EXPLORATION)
    ss.write_run(out / "f2", column, result, ctx.panel, True)
    problems = differences(source / issue / folder, out / "f2")
    if problems:
        raise ScreenError(f"F2 is not #944's: {problems}")
    return {"days": result["window"]["days"]}


# --- money ------------------------------------------------------------------------------------


def to_pass(twins: Mapping[str, Any], bar: float, share: float) -> float:
    """What a name out must cost on average to pass ``bar``, by the deviation the
    twins drawn by the year turned out to have."""

    return bar * DISCOUNT * twins["year"]["each"][CODE]["stdev"] / share


def worse(gap: Mapping[str, Any]) -> bool:
    """Less than F2, and neither interval holds 0: what the ruling calls 沒有重現."""

    both = gap["interval"].values()
    return gap["mean"] < 0 and all("high" in one and one["high"] < 0 for one in both)


def reading(
    result: Mapping[str, float], scores: Mapping[str, float], gap: Mapping[str, Any]
) -> str:
    """Fixed before any return."""

    if result["score"] > scores["bar"]:
        if min(result["first_delta"], result["second_delta"]) <= 0:
            return "分數過線，但前半、後半沒有都比 F2 高，不提名"
        return "提名，最多到前瞻觀察"
    if worse(gap):
        return "不提名；和 F2 的差是負的，兩種區塊的區間都不含 0：換到 F2 沒有重現"
    if scores["raw"] > scores["bar"]:
        return "打過集中程度的折扣後沒過線，不提名"
    if result["score"] > scores["p95"]:
        return f"過了自己隨機名單的門檻，沒過 {gs.FLOOR} 的下限，不提名"
    return "分數沒過線，不提名"


def measured(
    ctx: er.Context, days: Sequence[Day], progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[fs.Nets]]:
    """(the fields of ``screen results``, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    nets: list[fs.Nets] = [
        {n: fs.net_of(ctx.market.quote, n, d.at + 1, last) for n in d.ranked}
        for d in days
    ]
    progress("trades")
    halves = fs.halves(days)
    lists: dict[str, Callable[[Day], Sequence[int]]] = {
        BASE: lambda d: d.ranked[:TOP],
        CODE: lambda d: d.made[CODE].names,
    }
    lines = {}
    for key, names in lists.items():
        lines[key] = {"all": es.curve(ctx, days, nets, names, last)}
        for half in ("first", "second"):
            part = halves[half]
            end = days[part][-1].at + HOLD  # its own account, to its last due session
            lines[key][half] = es.curve(ctx, days[part], nets[part], names, end, False)
    progress("curves")

    def arms(how=fs.value) -> list[es.Arm]:
        return [bl.arm(days, nets, lists[key], how) for key in (CODE, BASE)]

    def gaps(both: Sequence[es.Arm]) -> dict[str, Any]:
        return {half: fs.gap(both[0][p], both[1][p]) for half, p in halves.items()}

    mine, base = arms()
    found, whole = gaps((mine, base)), fs.group(mine)
    returns = lines[CODE]["all"]["returns"], lines[BASE]["all"]["returns"]
    result = {
        "first_delta": found["first"]["mean"],
        "second_delta": found["second"]["mean"],
        "mean_delta": found["all"]["mean"],
        "win_rate": whole["win_rate"],
        "drawdown": lines[CODE]["all"]["max_drawdown"],
        "turnover": lines[CODE]["all"]["turnover"],
        "coverage": whole["trades"] / (TOP * len(days)),
        "beat_20d": ss.share(ss.wins(*returns)),
    }
    twins = gs.scored(CODE, days, nets, fs.pooled(base), result["mean_delta"])
    progress("twins")
    each = gs.judged(CODE, twins, DISCOUNT)
    scores = gs.together({CODE: each})
    result["score"] = scores["score"]
    # the same two parts of the win rate: a trade is worth 1 when it made money
    wins = [
        {n: None if v is None else fs.Net(ag.won(v), v.overdue) for n, v in k.items()}
        for k in nets
    ]
    share = statistics.fmean(len(d.made[CODE].out) for d in days) / TOP
    block = {
        "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
        "gaps": found,
        "win_gaps": gaps(arms(ag.won)),
        "other_rules": {
            name: fs.pooled(one) - fs.pooled(other)
            for name, (one, other) in ((k, arms(how)) for k, how in es.CHANGE.items())
        },
        "twins": twins,
        "scores": {**each, **scores},
        "parts": es.parts_of(CODE, days, nets),
        "win_parts": es.parts_of(CODE, days, wins),
        "who": es.who(CODE, days, nets),
        "to_pass_a_name_out": to_pass(twins, scores["bar"], share),
        "worse": worse(found["all"]),
        "reads": reading(result, scores, found["all"]),
    }
    return (
        {"best_random_p95": scores["bar"], "results": {CODE: result}},
        {
            BASE: {"groups": {h: fs.group(base[p]) for h, p in halves.items()}},
            "definition": block,
            "curves": {
                key: {
                    h: {k: v for k, v in one.items() if k != "returns"}
                    for h, one in both.items()
                }
                for key, both in lines.items()
            },
            "nominated": fs.nominate({CODE: result}, scores["bar"]),
        },
        nets,
    )


# --- what is frozen ------------------------------------------------------------------------------

OWN = (
    "VERSION", "TOP", "SWAP", "HOLD", "LAST", "CODE", "BASE", "SIGNAL", "SIGN", "NO_VALUE",
    "SECTORS", "APPROVED_DATES", "APPROVED", "APPROVED_MISSING", "DISCOUNT", "CELLS", "Day",
    "leave_out", "load", "build", "inventory", "stopped_by", "differences", "same_as_944",
    "to_pass", "worse", "reading", "measured",
)  # fmt: skip
# what ``OWN`` takes from the other tools and ``guarantee_screen.covered`` has not,
# with the parts F2's order and the signal are made of
TAKEN = (
    (fs, "SWAP"), (fs, "EXCLUSIONS"), (fs, "SIGNALS"), (fs, "signal"), (fs, "exclude"),
    (fs, "replace_names"), (fs, "stays"), (ag, "won"), (pr, "tie_break"), (pr, "POPULATION"),
    (lib, "REVENUE_STALE_DAYS"), (features, "revenue_yoy"), (features, "_latest_revenue"),
    (features, "_revenues_known"), (features, "_yoy"),
    (r10, "HYPOTHESES"), (r10, "definitions"), (r10, "Context"), (r10, "load"), (r10, "LOAD_FROM"),
    (r10, "MIN_LOTS"), (r10, "EXPLORATION"), (r10, "rank_f2"), (r10, "vol_720"), (r10, "_prefix"),
    (r10, "mom_240_20"), (r10, "VOL_WINDOW"), (r10, "VOL_DDOF"), (r10, "LOW_VOL_SHARE"),
    (r10, "RANK_WEIGHTS"), (r10, "MOM_FAR"), (r10, "MOM_NEAR"), (r5, "cash_yield_parts"),
    (r5, "YIELD_CALENDAR_DAYS"), (r5, "order_key"), (r10, "run_one"), (r10, "run_portfolio"),
    (r10, "plan"), (ss, "STORED"), (ss, "FILES"), (ss, "read_rows"), (ss, "write_run"),
    (gs, "concentration"), (gs, "visible"), (gs, "scored"), (gs, "judged"), (gs, "together"),
    (gs, "FLOOR"),
)  # fmt: skip


def covered() -> dict[str, str]:
    """{module.name: its source or value}: ``OWN``, ``TAKEN`` and all of
    ``guarantee_screen``'s."""

    def text(thing: Any) -> str:
        if inspect.isroutine(thing) or inspect.isclass(thing):
            return inspect.getsource(thing)
        if isinstance(thing, Mapping) and any(map(callable, thing.values())):
            return json.dumps({k: text(v) for k, v in thing.items()}, sort_keys=True)
        return repr(thing)

    return {
        **gs.covered(),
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
        "base": "F2（round10_research 第 1 版：vol_720 較小的一半裡，cash_yield_12m 與 mom_240_20 的平均名次小者先，N＝20、K＝60）",
        "size": TOP,
        "days": HOLD,
        "seed": int(fs.DESIGN),
        "control": (
            "F2 原名單；同一天從 F2 的 20 檔裡月營收年增率有值的，隨機拿掉同樣檔數、補進和定義當天相同的股票，"
            f"{es.SEEDS} 個種子，種子字串 {fs.DESIGN}:{CODE}:<day｜year>:<0～{es.SEEDS - 1}>，兩種抽法："
            + "、".join(fs.KIND_NAMES.values())
            + "；差減自己隨機名單的平均、除以標準差成分數，門檻是隨機名單自己分數的第 95 百分位（只有一個定義）；"
            f"兩種抽法取較低的分數，要嚴格超過兩種較高的門檻與 {gs.FLOOR} 較大的那一個；分數先除以集中程度的折扣 {DISCOUNT}"
            "（同一檔一年內被拿掉的名單日數，實際除以每年重抽，開平方，小於 1 當 1），"
            "取原本的與打過折的較低的一個；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": CODE,
                "role": "排除",
                "signal": f"feature_evidence.{SIGNAL}（算到 T 的前一根日線；最新一個月的所屬月份離那天超過 {lib.REVENUE_STALE_DAYS} 天、"
                f"去年同月缺或不大於 0 就沒有值），F2 的 {TOP} 檔裡最低的 {SWAP} 檔拿掉，同值照 portfolio_research.tie_break；沒有值的留下，"
                f"有值的不到 {SWAP} 檔就只拿掉有值的；由 F2 第 {TOP + 1} 名起依序遞補同樣檔數，遞補的不看條件；"
                f"{TOOL} 第 {VERSION} 版 {definitions_sha256()[:8]}",
                "direction": "每筆扣成本後平均比 F2 高",
            }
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
    """F2's 25 ranks: the signal of the first 20, who left, who is bought, and with
    ``nets`` each one's net return."""

    heads = ["signal_date", "rank", "exchange", "symbol", "revenue_yoy", "out", "held"]
    rows = []
    for at, d in enumerate(days):
        made = d.made[CODE]
        for rank, n in enumerate(d.ranked, 1):
            value = d.values.get(n)
            row = [d.day, rank, *panel.symbols[n][:2], "" if value is None else f"{value:.10f}",
                   int(n in made.out), int(n in made.source)]  # fmt: skip
            if nets is not None:
                net = nets[at][n]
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
        report["f2_again"] = same_as_944(ctx, db, source, out)
        lap("f2-again")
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


# #2004's REV on H2, published (docs/spec/backtest_data.md 第一批歷史初篩的限制): the
# revenue's part and the replacements', in points; its average twin drew from all 20
ON_H2 = {"all": ("+0.35", "+0.21"), "first": ("+0.54", "+0.09"), "second": ("+0.17", "+0.33")}  # fmt: skip
GROUPS = {"out": "拿掉的", "in": "遞補的", "stayed": "留下的（有值）", "no_answer": "留下的（沒有值）"}  # fmt: skip


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    r, b = report["results"][CODE], report["definition"]
    s = b["scores"]
    draws, halves, parts, wins, groups, gaps = [], [], [], [], [], []
    for kind, t in b["twins"].items():
        e = t["each"][CODE]
        draws.append([fs.KIND_NAMES[kind], points(e["mean"]), points(e["stdev"]), f"{e['score']:.2f}",
                      f"{es.lower(e['score'], s['discount']):.2f}", pct(e["at_least"], 1), f"{t['threshold']:.2f}"])  # fmt: skip
    for half, name in es.HALF.items():
        for key in (CODE, BASE):
            g = b["groups"][half] if key == CODE else report[BASE]["groups"][half]
            curve = report["curves"][key][half]
            change = [*ranges(b["gaps"][half]), *ranges(b["win_gaps"][half])] if key == CODE else ["—"] * 6  # fmt: skip
            halves.append([key, name, g["trades"], pct(g["net"]), pct(g["win_rate"], 1), *change,
                           pct(curve["max_drawdown"]), f"{curve['turnover']:.2f}"])  # fmt: skip
        p, w = b["parts"][half], b["win_parts"][half]
        parts.append([name, *ranges(p["who_left"]), ON_H2[half][0], *ranges(p["who_came"]), ON_H2[half][1]])  # fmt: skip
        wins.append([name, *ranges(w["who_left"]), *ranges(w["who_came"])])
        for k, label in GROUPS.items():
            v = b["who"][half]["groups"][k]
            groups.append([name, label, v["trades"], pct(v["net"]), pct(v["win_rate"], 1)])  # fmt: skip
        gap = b["who"][half]["gaps"]["out_less_stayed"]
        gaps.append([name, gap["dates"], *ranges(gap["gap"])])
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    return [
        f"# 第七批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：F2 探索段 {report['f2_again']['days']} 日和 #944 的存證逐格相同",
        f"- {CODE}（拿掉{NAME}）：每天拿掉 {report['inventory']['a_day']:.2f} 檔；買到的席次 {pct(r['coverage'], 1)}；"
        f"20 日視窗贏 F2 {pct(r['beat_20d'], 1)}（不是贏過大盤，也不是每筆的勝率）",
        f"- 提名用的分數 {r['score']:.2f}、門檻 {report['best_random_p95']:.2f}（兩種隨機名單較低的分數；兩種門檻較高的與下限 {gs.FLOOR} 取較大的）；"
        f"照事先寫死的規則：{b['reads']}",
        f"- 拿掉的每席大約要差 {points(b['to_pass_a_name_out'])} 個百分點才過線，更小的差別看不出來",
        "- 名單日和 #2004 相同，大盤的影響也相同，不是完全獨立的證據",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和 F2 比，每筆扣成本後", "",
        *hp.table(["名單", "段", "筆數", "每筆", "勝率", *heads, *("勝率" + h for h in heads), "最大回撤", "年換手"], halves),
        "", "## 分數與門檻", "",
        f"較低的分數 {s['raw']:.2f}，折扣 {s['discount']:.4f}，打過折 {s['discounted']:.2f}，取較低的 {s['score']:.2f}。", "",
        *hp.table(["抽法", "平均（百分點）", "標準差", "分數", "打過折（取較低的）", "隨機 ≥ 實際", "這種抽法的門檻"], draws),
        "", "## 營收那一塊，還是遞補的本來就比較好", "",
        "營收那一塊＝定義 − 平均的隨機名單；遞補那一塊＝平均的隨機名單 − F2。兩個加起來就是和 F2 的差。"
        "#2004 的隨機名單從全部 20 檔抽，這裡只從有值的抽。", "",
        *hp.table(["段", *("營收：" + h for h in heads), "#2004 在 H2", *("遞補：" + h for h in heads), "#2004 在 H2"], parts),
        "", "勝率：", "",
        *hp.table(["段", *("營收：" + h for h in heads), *("遞補：" + h for h in heads)], wins),
        "", "## 拿掉的、遞補的、留下的", "",
        *hp.table(["段", "哪些", "筆數", "每筆", "勝率"], groups), "",
        "同一天，拿掉的減留下的（有值）：", "",
        *hp.table(["段", "兩邊都有的天數", *heads], gaps),
        "", "## 換一種算法，和 F2 的差（百分點）", "",
        *hp.table(["主要算法", "賣不掉的不算", "賣不掉的全部賠光", "買不到的算 0"],
                  [[points(v) for v in b["other_rules"].values()]]),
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
