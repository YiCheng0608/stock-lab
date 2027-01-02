"""The fifth cheap screen: names that announced a guarantee left out of H2's 20 (#2025).

初篩，不是證據: the exploration segment only, nothing registered, nothing later
read.  Its one definition is nominated at most for forward watching.

- **Base**: the frozen H2, 20 names, 60 sessions, bought at the open after T.
- **Condition** (``GUAR``): in the 240 sessions before T (T itself left out) the
  company announced an endorsement or guarantee of its own that reached the size to
  be announced, by the announcement's subject (``announced``, the words of
  evidence/1314/event-exclude-20270102/count.py); amendments and a subsidiary's do
  not count.  Every name it holds for leaves; no announcement is an answer: it stays.
  A subject does not say for whom: mostly it is the company's own subsidiary.
- **Who comes in**: H2's next ranks that the condition does not hold for.
- **Random twins**: as many of H2's 20 out the same day, the definition's own names
  in, by ``first_screen``'s two draws, twice: from all 20 (``GUAR``), and with the
  financial companies that did not announce left in (``NONFIN``).  They are a quarter
  of H2's places and almost never announce, so beating the first twins alone may only
  say that the list keeps more of them.

Swapping, twins, scores, the discount for how long a name stays out, a trade's net
return, threshold, nomination and the reconciliation with #864, which comes first
(exit 3), are ``exclude_screen``'s and ``first_screen``'s, imported; so the random
scores are of the strings ``2004:<GUAR or NONFIN>:<draw>:<0 to 999>``.  With one
definition a bar is the 95th percentile of its own twins' scores; the lowest of the
four scores, each discounted, must pass the highest of the four bars and ``FLOOR``,
so that a batch of one is not easier to pass than one of four.
``definitions_sha256`` follows everything the numbers come from (``covered``).
``--inventory`` stops at names and dates: no return is computed.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import json
import re
import statistics
import sys
import textwrap
import time
import typing
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import block_lone_screen as bl  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import hold_paired as hp  # noqa: E402
import mainstream_research as ms  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import strategy_stack as ss  # noqa: E402
import topic_index  # noqa: E402

VERSION = 1
DESIGN = "2025"
TOOL = "guarantee_screen"
_ISSUE = "https://github.com/YiCheng0608/stock-lab/issues/"
RULING = _ISSUE + "1314#issuecomment-8299536021"
DECISION = _ISSUE + "2025#issuecomment-8299817028"  # empty: --inventory only
LABEL = fs.LABEL

TOP, HOLD, LAST, DEEP = fs.TOP, fs.HOLD, fs.LAST, es.DEEP
LOOKBACK = es.OFFICER_SESSIONS  # 240, which es.same_sessions checks the dates of
CODE, ASIDE = "GUAR", "NONFIN"  # the definition; the same list, other twins
POOLS = (CODE, ASIDE)
NAME = "240 個交易日內公告過背書保證"
FINANCIAL = "Financial"
# the recount of the ruling, on H2's 20 of the 1,262 dates
APPROVED_DATES, APPROVED = 1262, 5224
# ``exclude_screen``'s rule, from the inventory's names; counted again in every run
DISCOUNT = {CODE: 1.072, ASIDE: 1.1667}
FLOOR = 2.25  # the third screen's bar: exclusions too, four in the batch
EXPECTED_BAR = FLOOR  # inventory only

# The subject with the law's own name taken out still speaks of a guarantee, or it
# gives the law's article 25 (22 is lending).
LAW = re.compile(r"資金貸與(他人)?[及與暨、](為他人)?背書保證(作業)?處理準則")
ARTICLE = re.compile(r"第?(25|二十五|廿五)條")
SUBSIDIARY = re.compile(r"代子|代孫|子公司公告|代重要|代本公司之|代[^表理]{0,12}公司")
AMENDED = re.compile(r"補充|更正|修正")

ScreenError = fs.ScreenError


# --- the condition -----------------------------------------------------------------------


def announced(title: str) -> bool:
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", title or "")).upper()
    if SUBSIDIARY.search(text) or AMENDED.search(text):
        return False
    if "背書" in LAW.sub("", text):
        return True
    return bool(LAW.search(text) and ARTICLE.search(text))


def read_announcements(
    con, names: Iterable[int], first: date, last: date
) -> dict[int, list[str]]:
    """Each name's days with one, in order.  By the exchange's own id: what a company
    announced before it changed exchange is stored under the new id as well."""

    found = defaultdict(set)
    for name, day, title in con.execute(
        "select instrument_id, event_date, title from events "
        "where source = 'mops_material_information' "
        "and event_type = 'material_information' and event_date between ? and ? "
        f"and instrument_id in ({','.join(map(str, sorted(names)))})",
        (first.isoformat(), last.isoformat()),
    ):
        if announced(title):
            found[name].add(day[:10])
    return {name: sorted(days) for name, days in found.items()}


@dataclass
class Day(es.Day):
    financial: frozenset[int] = frozenset()


def warn(
    days: Sequence[Day], sessions: Sequence[date], known: Mapping[int, list[str]]
) -> None:
    for d in days:
        first, day = sessions[d.at - LOOKBACK].isoformat(), d.day.isoformat()
        mine = {n: (es.since(known.get(n, []), first, day), "") for n in d.ranked}
        d.answers[CODE] = mine
        d.answers[ASIDE] = {
            n: (None, "financial") if n in d.financial and not hit else (hit, "")
            for n, (hit, _) in mine.items()
        }
        made = es.exclude(d.ranked, lambda n, mine=mine: mine[n][0])
        d.made[CODE] = d.made[ASIDE] = made


def load(db: Path, out: Path) -> er.Context:
    return er.load_context(db, er.LOAD_FROM, LAST, out / "raw")


def build(ctx: er.Context, db: Path, source: Path) -> list[Day]:
    """The signal dates whose 60 sessions end in the segment."""

    panel = ctx.market.panel
    sessions = panel.sessions
    stored = fs.stored_lists(source, panel.symbols)["H2"]
    first, last = fs.window(sessions)
    es.same_sessions(sessions, sorted(stored), first)
    snapshots, industries, _ = bl.read_industries(ms.members_path(db), panel.symbols)
    days = []
    for at in range(first, last + 1):
        day = sessions[at]
        rows, _ = er._rank(ctx, bl.X2, day, lib.universe(panel, day, er.MIN_LOTS))
        ranked = [row[0] for row in rows[:DEEP]]
        if ranked[:TOP] != stored.get(day):
            raise ScreenError(f"H2's list of {day} is not #864's")
        table = bisect_right(snapshots, day) - 1
        if table < 0:
            raise ScreenError(f"no member table by {day}")
        money = {n for n in ranked if industries[table].get(n) == FINANCIAL}
        days.append(Day(at, day, ranked, financial=frozenset(money)))
    con = lib.connect_read_only(db)
    try:
        names = {n for d in days for n in d.ranked}
        known = read_announcements(
            con, names, sessions[first - LOOKBACK], sessions[last]
        )
    finally:
        con.close()
    warn(days, sessions, known)
    return days


# --- the inventory: names and dates only ------------------------------------------------------


def dates_out(days: Sequence[Day], gone: Sequence[Sequence[int]]) -> float:
    """On how many dates a year a name that leaves is out."""

    names = {(d.day.year, n) for d, out in zip(days, gone, strict=True) for n in out}
    return sum(map(len, gone)) / max(1, len(names))


def concentration(days: Sequence[Day], code: str) -> dict[str, Any]:
    """The definition's dates out a name and year, its yearly twins', the discount."""

    made = [d.made[code].out for d in days]
    each = []
    for seed in range(es.SEEDS):
        scores = fs.Scores(code, "year", seed)
        each.append(
            dates_out(
                days,
                [
                    es.drawn(es.pool_of(code, d), len(out), scores.on(d.day))
                    for d, out in zip(days, made, strict=True)
                ],
            )
        )
    block = {
        "dates_out_a_name_a_year": dates_out(days, made),
        "random_year": {"dates_out_a_name_a_year": statistics.fmean(each)},
    }
    return {**block, "discount": es.discount_of(block)}


def visible(days: Sequence[Day], code: str, discount: float) -> dict[str, float]:
    """How large a difference could be told: ``exclude_screen``'s deviation (#2004's,
    scaled to how many of how many leave) with the floor of the bar and the discount."""

    stdev = es.visible(days, code)["stdev"]
    share = statistics.fmean(len(d.made[code].out) for d in days) / TOP
    needed = EXPECTED_BAR * stdev * discount
    return {
        "stdev": stdev,
        "to_pass": needed,
        "to_pass_a_name_out": needed / share,
        "four_in_five_a_name_out": (needed + 0.8416 * stdev) / share,
    }


def inventory(days: Sequence[Day]) -> dict[str, Any]:
    """Counts only."""

    made = [d.made[CODE] for d in days]
    deepest = sorted(max(rank for _, rank in m.source.values()) for m in made)
    counted = es.counted(days, CODE)
    names = Counter(n for m in made for n in m.out)
    years = defaultdict(list)
    for d, m in zip(days, made, strict=True):
        years[d.day.year].append(len(m.out))

    def financial(names_of: Callable[[Day], Iterable[int]]) -> int:
        return sum(n in d.financial for d in days for n in names_of(d))

    held = concentration(days, CODE)
    aside = concentration(days, ASIDE)
    return {
        "first": days[0].day,
        "last": days[-1].day,
        "signal_dates": len(days),
        "second_half_from": days[len(days) // 2].day,
        **counted,
        "a_day_halves": {
            half: statistics.fmean(len(m.out) for m in made[p])
            for half, p in fs.halves(days).items()
        },
        "a_day_years": {str(y): statistics.fmean(v) for y, v in years.items()},
        "kept": es.FEWEST <= counted["a_day"] <= es.MOST,
        "dates_under_20": sum(len(m.names) < TOP for m in made),
        "deepest_rank": deepest[-1],
        "deepest_rank_p95": fs.percentile_95(deepest),
        "dates_past_rank_25": sum(r > 25 for r in deepest),
        "passed_over_a_day": statistics.fmean(m.jumps["H2"] for m in made),
        "different_names_out": len(names),
        "top_ten_names_share": sum(c for _, c in names.most_common(10))
        / max(1, sum(names.values())),
        "financial": {
            "top_20": financial(lambda d: d.ranked[:TOP]),
            "out": financial(lambda d: d.made[CODE].out),
            "in": financial(lambda d: d.made[CODE].into),
        },
        **held,
        "visible": visible(days, CODE, held["discount"]),
        "aside": {**aside, "visible": visible(days, ASIDE, aside["discount"])},
    }


def stopped_by(found: Mapping[str, Any]) -> list[str]:
    """Why the batch may not go on."""

    asked = (
        ("dates", found["signal_dates"], APPROVED_DATES),
        ("places", found["out"], APPROVED),
        ("discount", found["discount"], DISCOUNT[CODE]),
        ("discount aside", found["aside"]["discount"], DISCOUNT[ASIDE]),
        ("dates under 20", found["dates_under_20"], 0),
        (f"{es.FEWEST} to {es.MOST} a day", found["kept"], True),
    )
    return [f"{what}: {got}, not {want}" for what, got, want in asked if got != want]


# --- money ------------------------------------------------------------------------------------


def without_financials(days: Sequence[Day], nets: Sequence[fs.Nets]) -> dict[str, Any]:
    """The definition's list against H2's, the financial companies of both left out."""

    def of(names: Callable[[Day], Sequence[int]]) -> es.Arm:
        return bl.arm(
            days, nets, lambda d: [n for n in names(d) if n not in d.financial]
        )

    mine, base = of(lambda d: d.made[CODE].names), of(lambda d: d.ranked[:TOP])
    return {
        half: {
            CODE: fs.group(mine[p]),
            "H2": fs.group(base[p]),
            "gap": fs.gap(mine[p], base[p]),
        }
        for half, p in fs.halves(days).items()
    }


def scored(
    code: str, days: Sequence[Day], nets: Sequence[fs.Nets], base: float, actual: float
) -> dict[str, Any]:
    """Each draw's twins, bar and score, a batch of this one definition."""

    return {
        kind: fs.standardised(
            {code: es.twin_deltas(code, kind, days, nets, base)}, {code: actual}
        )
        for kind in fs.KINDS
    }


def judged(code: str, twins: Mapping[str, Any], discount: float) -> dict[str, Any]:
    """The lower of the two draws' scores, and of that and the same discounted; the
    higher of the two bars."""

    each = {kind: one["each"][code]["score"] for kind, one in twins.items()}
    raw = min(each.values())
    return {
        "each": each,
        "raw": raw,
        "discount": discount,
        "discounted": raw / discount,
        "score": es.lower(raw, discount),
        "bar": max(one["threshold"] for one in twins.values()),
    }


def together(each: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """The lowest score and the highest 95th percentile of the two pools' ``judged``,
    and the bar that applies."""

    p95 = max(one["bar"] for one in each.values())
    return {
        "score": min(one["score"] for one in each.values()),
        "raw": min(one["raw"] for one in each.values()),
        "p95": p95,
        "bar": max(p95, FLOOR),
    }


def reading(result: Mapping[str, float], each: Mapping[str, Mapping[str, Any]]) -> str:
    """Fixed before any return."""

    found = together(each)
    if found["score"] > found["bar"]:
        if min(result["first_delta"], result["second_delta"]) <= 0:
            return "分數過線，但前半、後半沒有都比 H2 高，不提名"
        return "提名，最多到前瞻觀察"
    if found["score"] > found["p95"]:
        return f"過了單一定義的門檻，沒過 {FLOOR} 的下限，不提名"
    if found["raw"] > found["bar"]:
        return "四種隨機名單都過，打過集中程度的折扣後沒過，不提名"
    if each[CODE]["score"] > found["bar"]:
        return "只贏會抽到金融股的隨機名單：差別可能來自留下的金融股比較多，不提名"
    return "分數沒過線，不提名"


def measured(
    ctx: er.Context, days: Sequence[Day], progress: Callable[[str], None]
) -> tuple[dict[str, Any], dict[str, Any], list[fs.Nets]]:
    """(the fields of ``screen results``, the report's blocks, every trade)."""

    sessions = ctx.market.panel.sessions
    last = bisect_left(sessions, LAST) + (LAST in sessions) - 1
    nets: list[fs.Nets] = []
    for d in days:
        asked = dict.fromkeys(d.ranked[:TOP])
        asked.update(dict.fromkeys(d.made[CODE].into))
        asked.update(dict.fromkeys(es.groups_of(CODE)["next_ranks"](d)))
        nets.append({n: fs.net_of(ctx.market.quote, n, d.at + 1, last) for n in asked})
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

    def won(net: fs.Net | None) -> float | None:
        return None if net is None else float(net.value > 0)

    mine, base = (bl.arm(days, nets, lists[key]) for key in (CODE, "H2"))
    rates = [bl.arm(days, nets, lists[key], won) for key in (CODE, "H2")]
    gaps = {h: fs.gap(mine[p], base[p]) for h, p in halves.items()}
    whole = fs.group(mine)
    returns = lines[CODE]["all"]["returns"], lines["H2"]["all"]["returns"]
    result = {
        "first_delta": gaps["first"]["mean"],
        "second_delta": gaps["second"]["mean"],
        "mean_delta": gaps["all"]["mean"],
        "win_rate": whole["win_rate"],
        "drawdown": lines[CODE]["all"]["max_drawdown"],
        "turnover": lines[CODE]["all"]["turnover"],
        "coverage": whole["trades"] / (TOP * len(days)),
        "beat_20d": ss.share(ss.wins(*returns)),
    }
    block: dict[str, Any] = {
        "groups": {h: fs.group(mine[p]) for h, p in halves.items()},
        "gaps": gaps,
        "win_gaps": {h: fs.gap(*(r[p] for r in rates)) for h, p in halves.items()},
        "without_financials": without_financials(days, nets),
        "other_rules": {
            name: fs.pooled(bl.arm(days, nets, lists[CODE], how))
            - fs.pooled(bl.arm(days, nets, lists["H2"], how))
            for name, how in es.CHANGE.items()
        },
    }
    for code in POOLS:
        twins = scored(code, days, nets, fs.pooled(base), result["mean_delta"])
        block[code] = {
            "twins": twins,
            "scores": judged(code, twins, DISCOUNT[code]),
            "parts": es.parts_of(code, days, nets),
            "who": es.who(code, days, nets),
        }
        progress(f"twins-{code}")
    each = {code: block[code]["scores"] for code in POOLS}
    scores = together(each)
    result["score"] = scores["score"]
    block["reads"] = reading(result, each)
    return (
        {"best_random_p95": scores["bar"], "results": {CODE: result}},
        {
            "H2": {"groups": {h: fs.group(base[p]) for h, p in halves.items()}},
            "definition": block,
            "curves": {
                key: {
                    h: {k: v for k, v in one.items() if k != "returns"}
                    for h, one in each.items()
                }
                for key, each in lines.items()
            },
            "nominated": fs.nominate({CODE: result}, scores["bar"]),
        },
        nets,
    )


# --- what is frozen ------------------------------------------------------------------------------

WALKED = (bl, es, fs, mg)  # followed all the way, as this file; other tools one step
ROOTS = ("load", "build", "inventory", "stopped_by", "measured", "reconciled")


def reconciled(ctx: er.Context, db: Path, source: Path, out: Path) -> dict[str, Any]:
    return fs.same_as_864(ctx, db, source, out)


def _ours(module: ModuleType | None) -> bool:
    path = getattr(module, "__file__", None)
    return bool(path) and Path(path).resolve().parent == Path(__file__).resolve().parent


def covered(roots: Iterable[str] = ROOTS) -> dict[str, str]:
    """{module.name: its source or value} of everything ``roots`` come from, as
    ``block_lone_screen.covered`` finds it, with the loading and the reconciliation,
    which that one left out (#2020's review)."""

    here, found = sys.modules[__name__], {}

    def follow(source: str, home: ModuleType) -> None:
        for node in ast.walk(ast.parse(textwrap.dedent(source))):
            if isinstance(node, ast.Name) and hasattr(home, node.id):
                add(home, node.id)
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                module = getattr(home, node.value.id, None)
                if isinstance(module, ModuleType) and _ours(module):
                    add(module, node.attr)

    def text(value: Any) -> Any:
        if isinstance(value, Mapping):
            return [[text(k), text(v)] for k, v in value.items()]
        if isinstance(value, (set, frozenset)):
            return sorted(map(repr, value))
        if isinstance(value, (list, tuple)):
            return [text(v) for v in value]
        if isinstance(value, re.Pattern):
            return [value.pattern, value.flags]  # its repr is cut off
        if not inspect.isroutine(value):
            return repr(value)
        source, maker = inspect.getsource(value), sys.modules[value.__module__]
        if value.__name__ != "<lambda>" and (maker is here or maker in WALKED):
            follow(source, maker)
        return source

    def add(module: ModuleType, name: str) -> None:
        thing = getattr(module, name)
        code = inspect.isroutine(thing) or inspect.isclass(thing)
        maker = sys.modules.get(thing.__module__) if code else module
        if (
            isinstance(thing, ModuleType)
            or typing.get_origin(thing) is not None
            or getattr(type(thing), "__module__", "") in ("typing", "__future__")
            or not _ours(maker)
        ):
            return
        # run as a script this file is ``__main__``: the same key either way
        key = f"{TOOL if module is here else module.__name__}.{name}"
        if key in found:
            return
        found[key] = ""
        if code:
            found[key] = inspect.getsource(thing)
            if maker is here or maker in WALKED:
                follow(found[key], maker)
        else:
            found[key] = json.dumps(text(thing), ensure_ascii=False)

    for root in roots:
        add(here, root)
    for name in ("SLIPPAGE", "FEE", "TAX"):
        add(pr, name)
    return found


def definitions_sha256() -> str:
    body = {"version": VERSION, "covered": covered()}
    text = json.dumps(body, ensure_ascii=False, sort_keys=True)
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
            f"全部 20 檔（{CODE}）、沒有公告的金融股不抽（{ASIDE}，產業用名單日當天以前最新的官方成員表），"
            f"{es.SEEDS} 個種子，種子字串 {fs.DESIGN}:<{CODE}｜{ASIDE}>:<day｜year>:<0～{es.SEEDS - 1}>，兩種抽法："
            + "、".join(fs.KIND_NAMES.values())
            + "；差減自己隨機名單的平均、除以標準差成分數，門檻是隨機名單自己分數的第 95 百分位（只有一個定義）；"
            f"四種隨機名單取最低的分數，要嚴格超過四種最高的門檻與 {FLOOR} 較大的那一個；分數先除以集中程度的折扣（"
            + "、".join(f"{code} {DISCOUNT[code]}" for code in POOLS)
            + "；同一檔一年內被拿掉的名單日數，實際除以每年重抽，開平方，小於 1 當 1），"
            "取原本的與打過折的較低的一個；前半、後半照名單日個數對切"
        ),
        "validation_seen": True,
        "definitions": [
            {
                "id": CODE,
                "role": "排除",
                "signal": f"T 前 {LOOKBACK} 個交易日內、到 T−1（T 當天不算），公司本身公告過背書保證達公告標準"
                "（重大訊息主旨去掉法規名稱後有「背書」，或引第 25 條；補充、更正、代子公司不算）；成立就拿掉，不限檔數，"
                "沒有公告的留下；從 H2 第 21 名起依序遞補到 20 檔，遞補的也不能符合同一個條件；"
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
    """Every name of H2's 20 or bought by the definition (``nets``: and the next ranks
    it is compared with), its answer, and with ``nets`` its net return."""

    rows = []
    for at, d in enumerate(days):
        mine = {*d.ranked[:TOP], *d.made[CODE].into} if nets is None else nets[at]
        for rank, n in enumerate(d.ranked, 1):
            if n not in mine:
                continue
            row = [d.day, rank, *panel.symbols[n][:2], int(n in d.financial),
                   int(d.answers[CODE][n][0]), int(n in d.made[CODE].source)]  # fmt: skip
            if nets is not None:
                net = mine[n]
                row += ["", ""] if net is None else [f"{net.value:.10f}", int(net.overdue)]  # fmt: skip
            rows.append(row)
    heads = ["signal_date", "rank", "exchange", "symbol", "financial", "announced", "held"]  # fmt: skip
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
        report["h2_again"] = reconciled(ctx, db, source, out)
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
GROUPS = {**es.GROUPS, "no_answer": "留下的金融股", "stayed": "留下的"}


def summary_lines(report: Mapping[str, Any]) -> list[str]:
    pct, points, ranges = ec._pct, ec._points, fs._ranges
    r, b = report["results"][CODE], report["definition"]
    draws, halves, parts, groups, gaps, others = [], [], [], [], [], []
    for code, title in TWINS.items():
        one = b[code]
        for kind, t in one["twins"].items():
            e = t["each"][code]
            draws.append([title, fs.KIND_NAMES[kind], points(e["mean"]), points(e["stdev"]),
                          f"{e['score']:.2f}", pct(e["at_least"], 1), f"{t['threshold']:.2f}"])  # fmt: skip
        for half, name in es.HALF.items():
            p, w = one["parts"][half], one["who"][half]
            parts.append([title, name, *ranges(p["who_left"]), *ranges(p["who_came"])])
            kept = "留下的非金融" if code == ASIDE else "留下的"
            for k, v in w["groups"].items():
                if v["trades"] and (code == CODE or k in ("stayed", "no_answer")):
                    label = kept if k == "stayed" else GROUPS[k]
                    groups.append([name, label, v["trades"], pct(v["net"]), pct(v["win_rate"], 1)])  # fmt: skip
            for k, v in w["gaps"].items():
                if code == CODE or k == "out_less_stayed":
                    label = f"拿掉的 − {kept}" if k == "out_less_stayed" else es.GAPS[k]
                    gaps.append([name, label, v["dates"], *ranges(v["gap"])])
    for half, name in es.HALF.items():
        for key in (CODE, "H2"):
            g = b["groups"][half] if key == CODE else report["H2"]["groups"][half]
            line = report["curves"][key][half]
            change = [*ranges(b["gaps"][half]), *ranges(b["win_gaps"][half])] if key == CODE else ["—"] * 6  # fmt: skip
            halves.append([key, name, g["trades"], pct(g["net"]), pct(g["win_rate"], 1), *change,
                           pct(line["max_drawdown"]), f"{line['turnover']:.2f}"])  # fmt: skip
        o = b["without_financials"][half]
        others.append([name, o[CODE]["trades"], pct(o[CODE]["net"]), o["H2"]["trades"],
                       pct(o["H2"]["net"]), *ranges(o["gap"])])  # fmt: skip
    heads = ["差（百分點）", "95% 區間（120 日區塊）", "95% 區間（60 日區塊）"]
    scores = [
        [title, f"{s['raw']:.2f}", f"{s['discount']:.4f}", f"{s['discounted']:.2f}",
         f"{s['score']:.2f}", f"{s['bar']:.2f}"]
        for title, s in ((TWINS[c], b[c]["scores"]) for c in TWINS)
    ]  # fmt: skip
    return [
        f"# 第五批歷史初篩（{TOOL} 第 {VERSION} 版，#{DESIGN}）", "", f"**{LABEL}。**", "",
        f"- 核准：[決定]({DECISION})；定義：[裁決]({RULING})；提名門檻：[標準化的分數]({fs.BAR})",
        f"- `tool_commit` `{report['tool_commit']}`；`definitions_sha256` `{report['definitions_sha256']}`",
        f"- 對帳：H2 探索段 {report['h2_again']['days']} 日和 #864 的存證逐格相同",
        f"- {CODE}（{NAME}）：每天拿掉 {report['inventory']['a_day']:.2f} 檔；買到的席次 {pct(r['coverage'], 1)}；"
        f"20 日視窗贏 H2 {pct(r['beat_20d'], 1)}（不是贏過大盤，也不是每筆的勝率）",
        f"- 提名用的分數 {r['score']:.2f}、門檻 {report['best_random_p95']:.2f}（四種隨機名單最低的分數；四種門檻最高的與下限 {FLOOR} 取較大的）；"
        f"照事先寫死的規則：{b['reads']}",
        "- 只能寫「公告過背書保證的公司」：主旨看不出被保證的是誰，多半是自己的子公司",
        "- 前半、後半的回撤與換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期", "",
        "## 和 H2 比，每筆扣成本後", "",
        *hp.table(["名單", "段", "筆數", "每筆", "勝率", *heads, *("勝率" + h for h in heads), "最大回撤", "年換手"], halves),
        "", "## 分數與門檻", "",
        *hp.table(["隨機名單", "較低的分數", "折扣", "打過折", "取較低的", "門檻"], scores), "",
        *hp.table(["隨機名單", "抽法", "平均（百分點）", "標準差", "分數", "隨機 ≥ 實際", "這種抽法的門檻"], draws),
        "", "## 差在拿掉誰，還是遞補的本來就比較好", "",
        "拿掉誰＝定義 − 平均的隨機名單；遞補＝平均的隨機名單 − H2。兩個加起來就是和 H2 的差。", "",
        *hp.table(["隨機名單", "段", *("拿掉誰：" + h for h in heads), *("遞補：" + h for h in heads)], parts),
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
