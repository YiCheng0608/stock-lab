"""The sixth cheap screen: the 5 of H2's 20 whose assets grew most left out (#2027).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  Its one definition is nominated at most for forward watching.

- **Base**: the frozen H2, 20 names, 60 sessions, bought at the open after T.
- **Condition** (``AG``): the total assets of the newest quarter published before T
  (T itself left out) over those of the same quarter a year before, less 1
  (``growth``, the rule of evidence/1314/growth-issue-20270102/count.py).  The 5
  highest of H2's 20 leave; the same growth goes by ``instrument_id``, the smaller
  first.  A financial company, a quarter that ended more than 200 days before T and a
  missing number have no growth and stay, so a day with fewer than 5 loses fewer.
  "Published" is the statutory deadline, or the day first seen when that is earlier.
- **Who comes in**: H2's ranks from 21 on, as many as left, whatever their own growth
  (``first_screen.replace_names``, as its ``REV``).
- **Random twins**: as many of H2's 20 out the same day, the definition's own names
  in, by ``first_screen``'s two draws, twice: from all 20 (``AG``), and with the
  financial companies left in (``AGNF``).  They are a quarter of H2's places and never
  leave, so beating the first twins alone may only say that the list keeps them.

Twins, scores, the discount for how long a name stays out, the floor of 2.25, a
trade's net return, nomination and the reconciliation with #864, which comes first
(exit 3), are ``guarantee_screen``'s, ``exclude_screen``'s and ``first_screen``'s,
imported; so the random scores are of ``2004:<AG or AGNF>:<draw>:<0 to 999>``.
``definitions_sha256`` is of the rules here (``OWN``), what they take from the other
tools (``TAKEN``) and all ``guarantee_screen`` hashes, which follows the four screens'
own modules but the engine and the other tools one step only: what those call in turn
is known by ``tool_commit`` alone.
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
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_lone_screen as bl  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as gs  # noqa: E402
import hold_paired as hp  # noqa: E402
import mainstream_research as ms  # noqa: E402
import momentum_gap as mg  # noqa: E402
import round23_research as r23  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2027"
TOOL = "asset_growth_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8301480160"
DECISION = _ISSUE + "2027#issuecomment-8301818304"  # empty: --inventory only
LABEL = fs.LABEL

TOP, SWAP, HOLD, LAST = fs.TOP, fs.SWAP, fs.HOLD, fs.LAST
CODE, ASIDE = "AG", "AGNF"  # the definition; the same list, other twins
POOLS = (CODE, ASIDE)
NAME = "總資產年增率最高的 5 檔"
NO_GROWTH = ("no quarter", "old quarter", "financial", "no quarter a year before", "no assets")  # fmt: skip
LEAST_KNOWN = 0.7  # of H2's places with a growth, else the batch stops
# the recount of the ruling, on H2's 20: dates, places out, dates with fewer than 5
APPROVED_DATES, APPROVED, APPROVED_SHORT = 1262, 6308, 2
# ``exclude_screen``'s rule, from the inventory's names; counted again in every run
DISCOUNT = {CODE: 1.0, ASIDE: 1.0}

ScreenError = fs.ScreenError


# --- the condition -----------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Quarter:
    known: str
    assets: float | None
    industry: str | None


Quarters = Mapping[int, Mapping[str, Quarter]]  # name -> the quarter's last day ->


def read_quarters(con, names: Iterable[int], last: date) -> Quarters:
    found: dict[int, dict[str, Quarter]] = defaultdict(dict)
    for name, known, end, assets, code in con.execute(
        "select instrument_id, announcement_date, period_end, total_assets, "
        "json_extract(sl_json(data_json), '$.industry_code') "
        "from quarterly_statements where source = 'mops_tifrs_zip' "
        "and announcement_date <= ? "
        f"and instrument_id in ({','.join(map(str, sorted(names)))})",
        (last.isoformat(),),
    ):
        found[name][end[:10]] = Quarter(known[:10], assets, code)
    return found


def growth(quarters: Quarters, name: int, day: date) -> tuple[float | None, str]:
    """(the growth known before ``day``, or None and which of ``NO_GROWTH``)."""

    text = day.isoformat()
    seen = {e: q for e, q in quarters.get(name, {}).items() if q.known < text}
    if not seen:
        return None, "no quarter"
    end = max(seen)
    if (day - date.fromisoformat(end)).days > es.STALE_DAYS:
        return None, "old quarter"
    if seen[end].industry in r23.FINANCIAL_CODES:
        return None, "financial"
    before = seen.get(f"{int(end[:4]) - 1}{end[4:]}")
    if before is None:
        return None, "no quarter a year before"
    if not seen[end].assets or not before.assets:
        return None, "no assets"
    return seen[end].assets / before.assets - 1, ""


@dataclasses.dataclass
class Day(es.Day):
    """``answers``: who leaves, by the pool a twin draws from; no answer (a financial
    company, in ``ASIDE``) is not drawn."""

    grown: dict[int, tuple[float | None, str]] = dataclasses.field(default_factory=dict)

    @property
    def financial(self) -> frozenset[int]:
        return frozenset(n for n, (_, why) in self.grown.items() if why == "financial")


def highest(grown: Mapping[int, tuple[float | None, str]], names: Iterable[int]):
    """The ``SWAP`` of ``names`` that grew most, or as many as have a growth."""

    known = [n for n in names if grown[n][0] is not None]
    return sorted(known, key=lambda n: (-grown[n][0], n))[:SWAP]


def leave_out(days: Sequence[Day], quarters: Quarters) -> None:
    for d in days:
        d.grown = {n: growth(quarters, n, d.day) for n in d.ranked}
        gone = highest(d.grown, d.ranked[:TOP])
        d.made[CODE] = d.made[ASIDE] = fs.replace_names(d.ranked, gone)
        d.answers[CODE] = {n: (n in gone, "") for n in d.ranked}
        d.answers[ASIDE] = {
            n: (None, "financial") if n in d.financial else (n in gone, "")
            for n in d.ranked
        }


def build(ctx: er.Context, db: Path, source: Path) -> list[Day]:
    """``guarantee_screen``'s signal dates and H2's ranks, checked there against
    #864's lists; its own condition is not used."""

    days = [Day(d.at, d.day, d.ranked[: TOP + SWAP]) for d in gs.build(ctx, db, source)]
    con = lib.connect_read_only(db)
    try:
        names = {n for d in days for n in d.ranked}
        quarters = read_quarters(con, names, days[-1].day)
    finally:
        con.close()
    leave_out(days, quarters)
    return days


# --- the inventory: names and dates only ------------------------------------------------------


def line(d: Day) -> tuple[float, bool] | None:
    """The growth of the last name to leave, and whether one that stays has the same."""

    gone = highest(d.grown, d.ranked[:TOP])
    if not gone:
        return None
    last = d.grown[gone[-1]][0]
    return last, any(d.grown[n][0] == last for n in d.ranked[:TOP] if n not in gone)


def inventory(days: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    made = [d.made[CODE] for d in days]
    halves = fs.halves(days)
    names = Counter(n for m in made for n in m.out)
    why = Counter(d.grown[n][1] or "known" for d in days for n in d.ranked[:TOP])
    places = sum(why.values())
    lines = [one for d in days if (one := line(d)) is not None]

    def financial(names_of: Callable[[Day], Iterable[int]]) -> int:
        return sum(n in d.financial for d in days for n in names_of(d))

    pools = {}
    for code in POOLS:
        held = gs.concentration(days, code)
        pools[code] = {**held, "visible": gs.visible(days, code, held["discount"])}
    return {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        "places": places,
        "why": {key: why[key] for key in ("known", *NO_GROWTH)},
        "known_share": why["known"] / places,
        "out": sum(names.values()),
        "a_day": statistics.fmean(len(m.out) for m in made),
        "a_day_halves": {
            half: statistics.fmean(len(m.out) for m in made[p])
            for half, p in halves.items()
        },
        "dates_under_5_out": {
            d.day.isoformat(): len(m.out)
            for d, m in zip(days, made, strict=True)
            if len(m.out) < SWAP
        },
        "dates_under_20": sum(len(m.names) < TOP for m in made),
        "dates_tied_at_the_line": sum(tied for _, tied in lines),
        "growth_of_the_last_out": {
            "median": statistics.median(last for last, _ in lines),
            "lowest": min(last for last, _ in lines),
        },
        "different_names_out": len(names),
        "top_ten_names_share": sum(c for _, c in names.most_common(10))
        / max(1, sum(names.values())),
        "financial": {
            "top_20": financial(lambda d: d.ranked[:TOP]),
            "out": financial(lambda d: d.made[CODE].out),
            "in": financial(lambda d: d.made[CODE].into),
        },
        "pools": pools,
    }


def stopped_by(found: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on."""

    asked = [
        ("dates", found["signal_dates"], APPROVED_DATES),
        ("places", found["out"], APPROVED),
        ("dates under 5", len(found["dates_under_5_out"]), APPROVED_SHORT),
        ("dates under 20", found["dates_under_20"], 0),
        ("enough known", found["known_share"] >= LEAST_KNOWN, True),
    ]
    asked += [
        (f"discount {code}", found["pools"][code]["discount"], DISCOUNT[code])
        for code in POOLS
    ]
    return [f"{what}: {got}, not {want}" for what, got, want in asked if got != want]


# --- money ------------------------------------------------------------------------------------


def won(net: fs.Net | None) -> float | None:
    return None if net is None else float(net.value > 0)


def to_pass(twins: Mapping[str, Any], code: str, bar: float, share: float) -> float:
    """What a name out must cost on average to pass ``bar``, by the deviation the
    twins drawn by the year turned out to have."""

    return bar * DISCOUNT[code] * twins["year"]["each"][code]["stdev"] / share


def reading(result: Mapping[str, float], each: Mapping[str, Mapping[str, Any]]) -> str:
    """``guarantee_screen``'s words, fixed there before any return."""

    return gs.reading(result, {gs.CODE: each[CODE], gs.ASIDE: each[ASIDE]})


def measured(
    ctx: er.Context, days: Sequence[Day], progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[fs.Nets]]:
    """(the fields of ``screen results``, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    nets: list[fs.Nets] = [
        {
            n: fs.net_of(ctx.market.quote, n, d.at + 1, last)
            for n in dict.fromkeys((*d.ranked[:TOP], *d.made[CODE].into))
        }
        for d in days
    ]
    progress("trades")
    halves = fs.halves(days)
    lists: dict[str, Callable[[Day], Sequence[int]]] = {
        "H2": lambda d: d.ranked[:TOP],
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

    def arms(how=fs.value, financial: bool = True) -> list[es.Arm]:
        return [
            bl.arm(
                days,
                nets,
                lambda d, key=key: [
                    n for n in lists[key](d) if financial or n not in d.financial
                ],
                how,
            )
            for key in (CODE, "H2")
        ]

    def gaps(both: Sequence[es.Arm]) -> dict[str, Any]:
        return {half: fs.gap(both[0][p], both[1][p]) for half, p in halves.items()}

    mine, base = arms()
    others = arms(financial=False)
    found, whole = gaps((mine, base)), fs.group(mine)
    returns = lines[CODE]["all"]["returns"], lines["H2"]["all"]["returns"]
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
    other_gaps = gaps(others)
    block: dict[str, Any] = {
        "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
        "gaps": found,
        "win_gaps": gaps(arms(won)),
        "without_financials": {
            h: {
                CODE: fs.group(others[0][p]),
                "H2": fs.group(others[1][p]),
                "gap": other_gaps[h],
            }
            for h, p in halves.items()
        },
        "other_rules": {
            name: fs.pooled(one) - fs.pooled(other)
            for name, (one, other) in ((k, arms(how)) for k, how in es.CHANGE.items())
        },
    }
    # the same two parts of the win rate: a trade is worth 1 when it made money
    wins = [
        {n: None if v is None else fs.Net(won(v), v.overdue) for n, v in known.items()}
        for known in nets
    ]
    for code in POOLS:
        twins = gs.scored(code, days, nets, fs.pooled(base), result["mean_delta"])
        block[code] = {
            "twins": twins,
            "scores": gs.judged(code, twins, DISCOUNT[code]),
            "parts": es.parts_of(code, days, nets),
            "win_parts": es.parts_of(code, days, wins),
            "who": es.who(code, days, nets),
        }
        progress(f"twins-{code}")
    each = {code: block[code]["scores"] for code in POOLS}
    scores = gs.together(each)
    result["score"] = scores["score"]
    block["reads"] = reading(result, each)
    share = statistics.fmean(len(d.made[CODE].out) for d in days) / TOP
    for code in POOLS:
        block[code]["to_pass_a_name_out"] = to_pass(
            block[code]["twins"], code, scores["bar"], share
        )
    return (
        {"best_random_p95": scores["bar"], "results": {CODE: result}},
        {
            "H2": {"groups": {h: fs.group(base[p]) for h, p in halves.items()}},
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
    "VERSION", "TOP", "SWAP", "HOLD", "LAST", "CODE", "ASIDE", "POOLS", "NO_GROWTH",
    "LEAST_KNOWN", "APPROVED_DATES", "APPROVED", "APPROVED_SHORT", "DISCOUNT",
    "Quarter", "read_quarters", "growth", "Day", "highest", "leave_out", "build",
    "inventory", "line", "stopped_by", "won", "to_pass", "reading", "measured",
)  # fmt: skip
# what ``OWN`` takes from the other tools and ``guarantee_screen.covered`` has not
TAKEN = (
    (es, "STALE_DAYS"), (r23, "FINANCIAL_CODES"), (fs, "SWAP"), (fs, "replace_names"),
    (gs, "build"), (gs, "concentration"), (gs, "visible"), (gs, "scored"), (gs, "judged"),
    (gs, "together"), (gs, "reading"), (gs, "CODE"), (gs, "ASIDE"),
)  # fmt: skip


def covered() -> dict[str, str]:
    """{module.name: its source or value}: ``OWN``, ``TAKEN`` and all of
    ``guarantee_screen``'s."""

    def text(thing: Any) -> str:
        if inspect.isroutine(thing) or inspect.isclass(thing):
            return inspect.getsource(thing)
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
        "base": "H2（explore_research X2：high_gap_240 大者先，N＝20、K＝60）",
        "size": TOP,
        "days": HOLD,
        "seed": int(fs.DESIGN),
        "control": (
            "H2 原名單；同一天從 H2 的 20 檔隨機拿掉同樣檔數、補進和定義當天相同的股票，抽的範圍兩種："
            f"全部 20 檔（{CODE}）、金融股不抽（{ASIDE}，和定義一樣看最新一季季報的業別代碼），"
            f"{es.SEEDS} 個種子，種子字串 {fs.DESIGN}:<{CODE}｜{ASIDE}>:<day｜year>:<0～{es.SEEDS - 1}>，兩種抽法："
            + "、".join(fs.KIND_NAMES.values())
            + "；差減自己隨機名單的平均、除以標準差成分數，門檻是隨機名單自己分數的第 95 百分位（只有一個定義）；"
            f"四種隨機名單取最低的分數，要嚴格超過四種最高的門檻與 {gs.FLOOR} 較大的那一個；分數先除以集中程度的折扣（"
            + "、".join(f"{code} {DISCOUNT[code]}" for code in POOLS)
            + "；同一檔一年內被拿掉的名單日數，實際除以每年重抽，開平方，小於 1 當 1），"
            "取原本的與打過折的較低的一個；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": CODE,
                "role": "排除",
                "signal": "T 之前已公布（announcement_date < T，法定期限）的最新一季總資產 ÷ 去年同季 − 1（quarterly_statements 的 mops_tifrs_zip），"
                f"H2 的 {TOP} 檔裡最高的 {SWAP} 檔拿掉，同值 instrument_id 小的先；金融業、沒有季報、季底離 T 超過 {es.STALE_DAYS} 天、"
                f"缺去年同季或缺總資產的沒有值，留下；有值的不到 {SWAP} 檔就只拿掉有值的；由 H2 第 {TOP + 1} 名起依序遞補同樣檔數，遞補的不看條件；"
                f"{TOOL} 第 {VERSION} 版 {definitions_sha256()[:8]}",
                "direction": "每筆扣成本後平均比 H2 高",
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
    """H2's 25 ranks: each one's growth or why it has none, whether it was bought, and
    with ``nets`` the net return of the 20 and of those that came in."""

    heads = ["signal_date", "rank", "exchange", "symbol", "growth", "why", "out", "held"]  # fmt: skip
    rows = []
    for at, d in enumerate(days):
        made = d.made[CODE]
        for rank, n in enumerate(d.ranked, 1):
            value, why = d.grown[n]
            row = [d.day, rank, *panel.symbols[n][:2], "" if value is None else f"{value:.10f}",
                   why, int(n in made.out), int(n in made.source)]  # fmt: skip
            if nets is not None:
                net = nets[at].get(n)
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
    ctx = gs.load(db, out)
    lap("load")
    if freeze is not None:
        report["h2_again"] = gs.reconciled(ctx, db, source, out)
        lap("h2-again")
    days = build(ctx, db, source)
    write_names(out, "seats.csv", ctx.market.panel, days)
    lap("lists")
    report["inventory"] = inventory(days)
    ec.write_json(out / "inventory.json", report)
    lap("inventory")
    problems = stopped_by(report["inventory"])
    if problems:
        raise ScreenError("; ".join(problems))
    if freeze is not None:
        fields, blocks, nets = measured(ctx, days, lap)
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
        write_names(out, "names.csv", ctx.market.panel, days, nets)
        text = "\n".join(summary_lines(report)) + "\n"
        (out / "summary.md").write_text(text, encoding="utf-8")
        lap("report")
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["elapsed"] = round(time.monotonic() - started, 1)
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return report


TWINS = {CODE: "從 20 檔抽", ASIDE: "金融股不抽"}
GROUPS = {"out": "拿掉的", "in": "遞補的", "stayed": "留下的", "no_answer": "留下的金融股"}  # fmt: skip


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    r, b = report["results"][CODE], report["definition"]
    draws, halves, parts, groups, gaps, others = [], [], [], [], [], []
    for code, title in TWINS.items():
        one = b[code]
        kept = "留下的非金融" if code == ASIDE else "留下的"
        for kind, t in one["twins"].items():
            e = t["each"][code]
            draws.append([title, fs.KIND_NAMES[kind], points(e["mean"]), points(e["stdev"]),
                          f"{e['score']:.2f}", pct(e["at_least"], 1), f"{t['threshold']:.2f}"])  # fmt: skip
        for what, key in (("每筆", "parts"), ("勝率", "win_parts")):
            for half, name in es.HALF.items():
                p = one[key][half]
                parts.append([title, what, name, *ranges(p["who_left"]), *ranges(p["who_came"])])  # fmt: skip
        for half, name in es.HALF.items():
            w = one["who"][half]
            for k, label in GROUPS.items():
                v = w["groups"][k]
                if v["trades"] and (code == CODE or k in ("stayed", "no_answer")):
                    label = kept if k == "stayed" else label
                    groups.append([name, label, v["trades"], pct(v["net"]), pct(v["win_rate"], 1)])  # fmt: skip
            gap = w["gaps"]["out_less_stayed"]
            gaps.append([name, f"拿掉的 − {kept}", gap["dates"], *ranges(gap["gap"])])
    for half, name in es.HALF.items():
        for key in (CODE, "H2"):
            g = b["groups"][half] if key == CODE else report["H2"]["groups"][half]
            curve = report["curves"][key][half]
            change = [*ranges(b["gaps"][half]), *ranges(b["win_gaps"][half])] if key == CODE else ["—"] * 6  # fmt: skip
            halves.append([key, name, g["trades"], pct(g["net"]), pct(g["win_rate"], 1), *change,
                           pct(curve["max_drawdown"]), f"{curve['turnover']:.2f}"])  # fmt: skip
        o = b["without_financials"][half]
        others.append([name, o[CODE]["trades"], pct(o[CODE]["net"]), o["H2"]["trades"],
                       pct(o["H2"]["net"]), *ranges(o["gap"])])  # fmt: skip
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    scores = [
        [title, f"{s['raw']:.2f}", f"{s['discount']:.4f}", f"{s['discounted']:.2f}",
         f"{s['score']:.2f}", f"{s['bar']:.2f}", points(b[c]["to_pass_a_name_out"])]
        for c, title in TWINS.items() for s in (b[c]["scores"],)
    ]  # fmt: skip
    return [
        f"# 第六批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同",
        f"- {CODE}（拿掉{NAME}）：每天拿掉 {report['inventory']['a_day']:.2f} 檔；買到的席次 {pct(r['coverage'], 1)}；"
        f"20 日視窗贏 H2 {pct(r['beat_20d'], 1)}（不是贏過大盤，也不是每筆的勝率）",
        f"- 提名用的分數 {r['score']:.2f}、門檻 {report['best_random_p95']:.2f}（四種隨機名單最低的分數；四種門檻最高的與下限 {gs.FLOOR} 取較大的）；"
        f"照事先寫死的規則：{b['reads']}",
        "- 公布日是法定期限，總資產是下載時 MOPS 壓縮檔裡的那一份，之後更正過的會混進來",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和 H2 比，每筆扣成本後", "",
        *hp.table(["名單", "段", "筆數", "每筆", "勝率", *heads, *("勝率" + h for h in heads), "最大回撤", "年換手"], halves),
        "", "## 分數與門檻", "",
        *hp.table(["隨機名單", "較低的分數", "折扣", "打過折", "取較低的", "四種裡自己的門檻", "拿掉的每席要差多少才過線（百分點）"], scores), "",
        *hp.table(["隨機名單", "抽法", "平均（百分點）", "標準差", "分數", "隨機 ≥ 實際", "這種抽法的門檻"], draws),
        "", "## 差在拿掉誰，還是遞補的本來就比較好", "",
        "拿掉誰＝定義 − 平均的隨機名單；遞補＝平均的隨機名單 − H2。兩個加起來就是和 H2 的差。", "",
        *hp.table(["隨機名單", "比什麼", "段", *("拿掉誰：" + h for h in heads), *("遞補：" + h for h in heads)], parts),
        "", "## 拿掉的、遞補的、留下的", "",
        *hp.table(["段", "哪些", "筆數", "每筆", "勝率"], groups), "",
        *hp.table(["段", "比較", "兩邊都有的天數", *heads], gaps),
        "", "## 兩邊都不算金融股", "",
        *hp.table(["段", f"{CODE} 筆數", "每筆", "H2 筆數", "每筆", *heads], others),
        "", "## 換一種算法，和 H2 的差（百分點）", "",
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
    problems += ms.members_problems(ms.members_path(db))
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
