"""tools/research/round66_research.py: CK1's lists, accounts and listed parts (#1822).

docs/spec/evidence.md 第六十六輪：CK1, points 1, 2, 7～10 and 12 and the listed
parts, by hand on made-up bars, trademarks and total assets; the sentence of
第 10 點 and the questions before the exploration.  ``trat`` itself is in
test_round66_signal.py.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_round64_links import _tool
from test_round64_plan import days_of, series

tool = _tool("round66_research")
# the modules the tool imported: another test file may have loaded newer ones
lib, ms, pr, ex = tool.lib, tool.ms, tool.pr, tool.ex
r55, r61, r65 = tool.r55, tool.r61, tool.r65

SESSIONS = days_of(date(2014, 3, 3), date(2015, 7, 31))
T, NEXT = date(2014, 6, 30), date(2015, 6, 30)
AT = SESSIONS.index(T) + 1
JUNE = SESSIONS.index(NEXT) + 1
LAST = len(SESSIONS) - 1
YEARS = (2013, 2014)


# --- 第 1 點: the segments ---------------------------------------------------------------


def test_the_segments_take_junes_month_ends_inside_them():
    end = date(2024, 9, 27)
    ends = r61.month_ends(days_of(date(2013, 1, 1), end), end)
    exploring, validating = (
        tool.segment_ends(ends, s) for s in ("exploration", "validation")
    )
    registered = list(tool.REGISTERED_EVENTS)
    assert exploring == registered[:6] and validating == registered[6:]
    assert exploring[0] == T and validating[0] == date(2020, 6, 30)


def test_there_is_no_equity_before_the_validations_first_t():
    """No holding to 2020-06-30: the days are the ones with an equity value."""

    end = date(2024, 9, 27)
    days = days_of(date(2019, 12, 2), end)
    window = tool.segment_window(days, r61.month_ends(days, end), "validation")
    assert (days[window[0]], days[window[1]]) == (date(2020, 7, 1), end)
    assert tool.segment_days(days, "validation") > window[1] - window[0] + 1


# --- the plan ------------------------------------------------------------------------------


def marks_of(company: int, n: int, year=2013, own=True, available=None, prefix="M"):
    day = date(year, 5, 6)
    return [
        tool.Mark(f"{prefix}{company}-{year}-{k}", day, available or day, company, own)
        for k in range(n)
    ]


def plan_ctx(marks, ids, assets=None, volumes=None, statuses=None, names=None):
    """``assets``: {id: total assets}, 100 without; the same both years."""

    items = {
        i: series(
            i, dict.fromkeys(SESSIONS, 10.0), (), (volumes or {}).get(i, 2_000_000.0)
        )
        for i in ids
    }
    listed = {day: list(items) for day in SESSIONS}
    symbols = {i: ("TWSE" if i % 2 else "TPEx", f"ZX{i}", "") for i in items}
    panel = lib.Panel(SESSIONS, items, listed, {d: 1.0 for d in SESSIONS}, symbols)
    of = {i: 100.0 for i in items} | (assets or {})
    rows = {
        i: {date(y, 12, 31): (date(y + 1, 3, 31), value) for y in YEARS}
        for i, value in of.items()
    }
    if names is None:
        names = {f"ZX{i}": [(None, None)] for i in items}
    return SimpleNamespace(
        panel=panel, end=SESSIONS[-1], citing=[], aq2=None, names=names, assets=rows,
        marks=sorted(marks, key=lambda m: (m.announced, m.number)),
        groups=ms.build_context(SimpleNamespace(panel=panel), {}),
        statuses=statuses or {}, seconds=Counter(),
        quote=lambda i, s: pr.Quote(10.0, 10.0, True),
    )  # fmt: skip


def plan(ctx, monkeypatch, lists=None, segment="exploration", last=LAST, **kwargs):
    lists = lists or {}
    of = lambda name: set(lists.get(name, ()))  # noqa: E731
    monkeypatch.setattr(r55, "aq2_order", lambda *a: (of("AQ2"), {}))
    monkeypatch.setattr(r61, "bu1_names", lambda *a: of("BU1"))
    monkeypatch.setattr(tool, "cj1_names", lambda *a: of("CJ1"))
    return tool.plan_ck1(ctx, segment, last, **kwargs)


def ladder(n: int) -> list:
    """Company i of 1 .. n: 1 + i // 2 marks: pairs tied."""

    return [m for i in range(1, n + 1) for m in marks_of(i, 1 + i // 2)]


def test_the_list_is_large_first_with_ties_by_the_hash(monkeypatch):
    ids = range(1, 26)
    planned = plan(plan_ctx(ladder(25), ids), monkeypatch)
    expected = sorted(ids, key=lambda i: (-(i // 2), pr.tie_break(T, i)))
    assert planned.picks[AT] == expected[:20] and planned.subset[AT] == expected
    assert sorted(planned.population[AT]) == list(ids)  # both markets in one order
    assert SESSIONS[planned.dues[AT]] == NEXT
    row = planned.rows[0]
    assert set(row) == set(tool.PICK_FIELDS)
    assert row["trat"] == row["marks"] / 100 == (1 + expected[0] // 2) / 100
    event = planned.events[0]
    assert (event["members"], event["valued"], event["names"]) == (25, 25, 20)
    # values: 1 alone, twelve pairs; the 20th's pair
    assert (event["values"], event["tie"]) == (13, 2)


def test_the_marks_are_divided_by_the_total_assets(monkeypatch):
    """1: 9 / 900; 2: 2 / 100; 3: 3 / 200: not the number of marks."""

    rows = [*marks_of(1, 9), *marks_of(2, 2), *marks_of(3, 3)]
    ctx = plan_ctx(rows, (1, 2, 3), {1: 900.0, 2: 100.0, 3: 200.0})
    assert plan(ctx, monkeypatch).picks[AT] == [2, 3, 1]


def test_the_missing_are_in_the_benchmark_only_and_counted_apart(monkeypatch):
    """1 valued; 2 none with a name; 3 none without; 4 .. 6 no total assets (no
    row, NULL, 0); 7 a name of other years; 8 illiquid."""

    rows = [m for i in (1, 4, 5, 6, 8) for m in marks_of(i, 3)]
    names = {f"ZX{i}": [(None, None)] for i in (1, 2, 4, 5, 6)}
    names["ZX7"] = [(date(2015, 1, 1), None)]
    ctx = plan_ctx(rows, range(1, 9), {5: None, 6: 0.0}, {8: 1000.0}, names=names)
    del ctx.assets[4]
    planned = plan(ctx, monkeypatch)
    assert planned.picks[AT] == planned.subset[AT] == planned.small[AT] == [1]
    assert planned.population[AT] == list(range(1, 8))
    event = planned.events[0]
    assert [event[k] for k in ("valued", "zero", "unknown", "no_assets")] == [
        1,
        1,
        2,
        3,
    ]
    assert event["tie"] is None  # the list is not full


def test_a_financial_company_is_not_left_out(monkeypatch):
    """第 12 點: 3 is in T's financial group, with the largest trat."""

    rows = [m for i, n in ((1, 2), (2, 1), (3, 9)) for m in marks_of(i, n)]
    ctx = plan_ctx(rows, range(1, 5))
    label = ms.im.GROUP_LABELS["TWSE"]["17"]
    group, (exchange, symbol, _name) = ms.im.group_id(label), ctx.panel.symbols[3]
    member = ms.Member(exchange, "17", label, group, symbol, False)
    ctx.groups = ms.build_context(
        SimpleNamespace(panel=ctx.panel), {date(2014, 6, 3): [member]}
    )
    planned = plan(ctx, monkeypatch)
    assert planned.picks[AT] == planned.subset[AT] == [3, 1, 2]
    event = planned.events[0]
    assert event["industries"]["top"] == [[group, 1]] and event["biotech"] == 0


def test_the_biotech_names_are_counted(monkeypatch):
    ctx = plan_ctx([*marks_of(1, 2), *marks_of(2, 1)], range(1, 4))
    rows = []
    for i, code in ((1, "22"), (2, "24"), (3, "22")):  # 3 is not in the list
        exchange, symbol, _name = ctx.panel.symbols[i]
        label = ms.im.GROUP_LABELS[exchange][code]
        group = ms.im.group_id(label)
        rows.append(ms.Member(exchange, code, label, group, symbol, False))
    ctx.groups = ms.build_context(
        SimpleNamespace(panel=ctx.panel), {date(2014, 6, 3): rows}
    )
    assert plan(ctx, monkeypatch).events[0]["biotech"] == 1


def test_a_mark_available_the_session_after_t_is_in_no_list(monkeypatch):
    """第 2 點: 1's is known on T, 2's on the day the list is bought; the next
    June's window is another year."""

    rows = [*marks_of(1, 2, available=T), *marks_of(2, 9, available=SESSIONS[AT])]
    planned = plan(plan_ctx(rows, (1, 2)), monkeypatch)
    assert planned.picks[AT] == [1] and planned.events[0]["late"] == 9
    assert planned.picks[JUNE] == []


def test_the_next_june_reads_the_next_year(monkeypatch):
    rows = [*marks_of(1, 2), *marks_of(2, 2, year=2014)]
    planned = plan(plan_ctx(rows, (1, 2)), monkeypatch)
    assert (planned.picks[AT], planned.picks[JUNE]) == ([1], [2])


# --- 第 9 點: the size list -------------------------------------------------------------------


def test_the_size_list_is_the_smallest_of_the_valued(monkeypatch):
    """26 is the smallest but has no mark; 1 .. 25: assets 100 .. 124, in
    pairs of equal size from 2; trat the other way round."""

    size = {i: 100.0 + i // 2 for i in range(1, 26)} | {26: 1.0}
    rows = [m for i in range(1, 26) for m in marks_of(i, 2 * i)]
    planned = plan(plan_ctx(rows, range(1, 27), size), monkeypatch)
    expected = sorted(range(1, 26), key=lambda i: (size[i], pr.tie_break(T, i)))[:20]
    assert planned.small[AT] == expected
    assert 26 in planned.population[AT] and 26 not in planned.small[AT]
    assert planned.picks[AT] == list(range(25, 5, -1))
    assert planned.events[0]["same_small"] == len(set(expected) & set(range(6, 26)))
    small = [r["symbol"] for r in planned.rows if r["list"] == tool.SMALL][:20]
    assert small == [f"ZX{i}" for i in expected]


# --- 第 8 點: the account ---------------------------------------------------------------------


def test_the_last_list_is_valued_at_the_segments_last_close(monkeypatch):
    ctx = plan_ctx(marks_of(1, 2, year=2014), (1, 2))
    planned = plan(ctx, monkeypatch)
    assert planned.dues[JUNE] == LAST + 1
    ctx.quote = lambda i, s: pr.Quote(10.0, 12.0 if s == LAST else 10.0, True)
    mine, population, _subset, small = tool.engines(ctx, planned, JUNE, LAST)
    assert mine.counts["unsold"] == 1 and mine.positions[0].sold is None
    # 1/20 in one name up 20 %, the population's halves too
    assert mine.equity[-1] == small.equity[-1] == pytest.approx(1.01, abs=0.001)
    assert population.equity[-1] == pytest.approx(1.2, abs=0.01)


def test_a_name_not_bought_leaves_cash_and_is_not_replaced(monkeypatch):
    planned = plan(plan_ctx(ladder(25), range(1, 26)), monkeypatch)
    absent, stopped, locked = planned.picks[AT][:3]

    def quote(iid, s):
        if iid == absent and s == AT:
            return None
        return pr.Quote(10.0, 10.0, not (iid == stopped and s == AT),
                        locked_up=iid == locked and s == AT)  # fmt: skip

    last = planned.dues[AT]
    mine, population, subset, small = tool.engines(
        SimpleNamespace(quote=quote), planned, AT, last
    )
    first = [p for p in mine.positions if p.bought == AT]
    assert {p.instrument_id for p in first} == set(planned.picks[AT][3:])  # no 21st
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert all((p.due, p.sold, p.how) == (last, last, "close") for p in first)
    assert len(population.positions) == len(subset.positions) == 22
    assert {p.instrument_id for p in small.positions} == (
        set(planned.small[AT]) - {absent, stopped, locked}
    )
    assert all(p.cost == pytest.approx(1 / 20) for p in small.positions)
    # fewer than 20 valued: 1/20 each, the rest cash; the population is full
    ctx = plan_ctx(ladder(2), range(1, 9))
    few = plan(ctx, monkeypatch)
    mine, population, subset, small = tool.engines(ctx, few, AT, last)
    assert mine.invested[0] == small.invested[0] == pytest.approx(0.1, abs=0.01)
    assert population.invested[0] == pytest.approx(1.0, abs=0.01)
    assert {p.instrument_id for p in population.positions} == set(range(1, 9))
    assert {p.instrument_id for p in subset.positions} == {1, 2}


# --- the listed parts ---------------------------------------------------------------------


def test_the_counts_the_share_and_the_place_by_hand(monkeypatch):
    """Four valued with 1, 2, 3 and 10 marks and assets of 40, 30, 20, 10; 5
    and 6 without a mark, assets 5 and 50: the places of the four are 4, 3, 2
    and 1 of 6, the median 2.5 / 6; 10 of the 16 marks are one company's."""

    rows = [m for i, n in ((1, 1), (2, 2), (3, 3), (4, 10)) for m in marks_of(i, n)]
    size = {1: 40.0, 2: 30.0, 3: 20.0, 4: 10.0, 5: 5.0, 6: 50.0}
    event = plan(plan_ctx(rows, range(1, 7), size), monkeypatch).events[0]
    assert event["marks"] == [1, 1.75, 2.5, 4.75, 10] and event["few"] == 2
    assert event["share"] == 10 / 16 and event["place"] == pytest.approx(2.5 / 6)
    assert event["spearman"] == pytest.approx(-1.0) and event["same_small"] == 4


def test_the_variants_value_their_own_names(monkeypatch):
    """The list is 2 .. 21 (1 has the least).  Own: 21 has a subsidiary's
    marks only and leaves, 1 enters; three: 1 .. 3 have fewer, 2 and 3 leave."""

    rows = [*marks_of(1, 1), *marks_of(2, 2), *marks_of(3, 2)]
    rows += [m for i in range(4, 21) for m in marks_of(i, i)]
    rows += marks_of(21, 30, own=False)
    event = plan(plan_ctx(rows, range(1, 22)), monkeypatch).events[0]
    assert event["valued"] == 21 and event["differ"] == {"own": 1, "three": 2}


def test_the_same_names_as_the_june_before(monkeypatch):
    """2 drops out in 2015; a T before the segment is counted, not bought."""

    rows = [
        *marks_of(1, 2),
        *marks_of(2, 2),
        *marks_of(1, 2, 2014),
        *marks_of(3, 2, 2014),
    ]
    ctx = plan_ctx(rows, (1, 2, 3))
    assert [e["repeat"] for e in plan(ctx, monkeypatch).events] == [None, 1]
    spans = {**tool.SEGMENTS, "validation": (date(2015, 1, 5), SESSIONS[-1])}
    monkeypatch.setattr(tool, "SEGMENTS", spans)
    planned = plan(ctx, monkeypatch, segment="validation")
    assert [(e["signal_date"], e["repeat"]) for e in planned.events] == [
        ("2015-06-30", 1)
    ]
    assert list(planned.picks) == [JUNE]


def test_the_overlaps_by_hand(monkeypatch):
    lists = {"BU1": {5, 6}, "CJ1": {1, 2, 3, 4, 99}}
    planned = plan(plan_ctx(ladder(20), range(1, 26)), monkeypatch, lists)
    event = planned.events[0]
    assert event["overlap"] == {"BU1": 0.1, "AQ2": None, "CJ1": 0.2}
    assert event["same"] == {"BU1": 2, "AQ2": None, "CJ1": 4}
    mean = tool._listed(planned.events)["overlap"]["AQ2"]
    assert (mean["days"], mean["apart"]) == (0, 2)


def test_cj1s_list_is_its_own_tools_on_the_same_t():
    """Five patents of 3 classes for 1, of 4 for 2, four for 3: 2 then 1."""

    def patents(company, n, value):
        day = date(2012, 5, 1)
        return [
            r65.Patent(f"P{company}{k}", day, day, "x", (company,),
                       {r65.REGISTERED_CLASSES: (value, 1)})
            for k in range(n)
        ]  # fmt: skip

    ctx = SimpleNamespace(
        citing=[*patents(1, 5, 3), *patents(2, 5, 4), *patents(3, 4, 9)]
    )
    assert tool.cj1_names(ctx, T, [1, 2, 3, 4]) == {1, 2}


def test_the_delisted_since_are_counted(monkeypatch):
    ctx = plan_ctx(marks_of(1, 2), (1, 2), statuses={1: "delisted", 2: "delisted"})
    gone = plan(ctx, monkeypatch).events[0]["gone"]
    assert (gone["delisted"], gone["delisted_missing"]) == (2, 1)


# --- the judge's input and 第 10 點 -------------------------------------------------------------


def judged(monkeypatch, small=(1.0, 1.03, 1.03), delisted=1, verdict=None):
    """``run_portfolio`` on three sessions with the accounts' equity given;
    the judge's arguments."""

    def engine(equity):
        return SimpleNamespace(equity=list(equity), invested=[0.5] * 3, positions=[],
                               counts=Counter(), bought=[0.0] * 3)  # fmt: skip

    accounts = (
        engine([1.02, 1.0098, 1.029996]),  # CK1: .02, -.01, .02
        engine([1.01, 1.01, 1.01]),  # the population: .01, 0, 0
        engine([1.0, 1.0, 1.06]),  # the sub-population: 0, 0, .06
        engine(small),
    )
    days = [date(2014, 4, 30), date(2014, 5, 1), date(2014, 5, 2), date(2014, 5, 5)]
    panel = lib.Panel(days, {}, {}, {d: 100.0 for d in days}, {})
    ctx = SimpleNamespace(panel=panel, end=days[-1], seconds=Counter())
    calls, real = [], ex.explore_judge
    monkeypatch.setattr(tool, "segment_window", lambda *a: (1, 3))
    monkeypatch.setattr(tool, "plan_ck1", lambda *a, **k: tool.Plan())
    monkeypatch.setattr(tool, "engines", lambda *a: accounts)
    for module in (tool, ex):
        floors = {"exploration": 3, "validation": 3}
        monkeypatch.setattr(module, "MIN_SEGMENT_DAYS", floors)
    monkeypatch.setattr(ex, "delisted_count", lambda *a: delisted)
    monkeypatch.setattr(
        ex, "explore_judge", lambda *a: calls.append(a) or verdict or real(*a)
    )
    result = tool.run_portfolio(ctx, Path("x.db"), "CK1", "validation", min_t=3.52)
    return result, calls


def test_the_judge_gets_the_excess_over_the_population_and_ck1s_own_return(monkeypatch):
    """By hand: CK1 less the population is .01, -.01, .02: mean .02/3, sample
    variance (.0006 - 3(.02/3)^2)/2 = 7/30000, t = 2/sqrt(7); CK1's own mean
    .01; over the sub-population .02, -.01, -.04 (mean -.01), over the size
    list .02, -.04, .02 (mean 0)."""

    result, calls = judged(monkeypatch, verdict=ex.PASSED)
    assert len(calls) == 1
    segment, days, delisted, excess, absolute, min_t = calls[0]
    assert (segment, days, delisted, min_t) == ("validation", 3, True, 3.52)
    assert excess["mean"] == pytest.approx(0.02 / 3)
    assert excess["t"] == pytest.approx(2 / 7**0.5)
    assert absolute == pytest.approx(0.01)
    assert result["excess"][tool.SUBSET]["mean"] == pytest.approx(-0.01)
    assert result["excess"][tool.SMALL]["mean"] == pytest.approx(0.0, abs=1e-12)
    assert {part["days"] for part in result["excess"].values()} == {3}


def test_a_segment_without_a_delisted_company_is_not_judged(monkeypatch):
    result, calls = judged(monkeypatch, delisted=0)
    assert calls == [] and "excess" not in result and "size_note" not in result
    assert (result["verdict"], result["reason"]) == (ex.UNDECIDED, "no_delisted")


def test_the_size_sentence_compares_the_unrounded_mean():
    """決定 7990714486 第 3 點: shown as 0.000% and above 0: not written."""

    tiny = 1e-9
    assert tool._pct(tiny, 3) == tool._pct(0.0, 3)
    assert tool.size_note({"mean": tiny}) is None
    for mean in (0.0, -tiny, -0.001):
        assert tool.size_note({"mean": mean}) == tool.SIZE_SENTENCE
    assert tool.size_note({"mean": None}) is None


HEADER = {"definitions_sha256": "0" * 64, "command": "x", "_labels": {},
          "copy": {"latest": "2026-11-13", "alembic": "x"}}  # fmt: skip


@pytest.mark.parametrize("verdict", [ex.PASSED, ex.VALIDATION_FAILED])
@pytest.mark.parametrize(
    "small, written", [((1.03, 1.06, 1.1), True), ((1.0, 1.0, 1.0), False)]
)
def test_the_sentence_is_written_whatever_the_verdict_and_moves_none(
    monkeypatch, small, written, verdict
):
    result, _calls = judged(monkeypatch, small=small, verdict=verdict)
    assert result["verdict"] == verdict
    summary = tool.portfolio_markdown(result, HEADER)
    lines = summary.splitlines()
    at = next(k for k, x in enumerate(lines) if x.startswith("- 判定："))
    for key in (tool.POPULATION, tool.SMALL, tool.SUBSET):
        part = result["excess"][key]
        assert tool._pct(part["mean"], 3) in lines[at + 1]
        assert tool._t(part["t"]) in lines[at + 1]
    said = [x for x in lines if x.startswith(f"- **{tool.SIZE_SENTENCE}**")]
    assert bool(said) is written and (not written or lines[at + 2] == said[0])
    row = tool._row(result)
    assert bool(tool._size_lines({"CK1": row})) is written
    line = tool._overview_line("CK1", row, judged=True)
    assert tool._pct(result["excess"][tool.SMALL]["mean"], 3) in line


def test_the_same_numbers_give_the_same_verdict_with_and_without_the_sentence(
    monkeypatch,
):
    said, _c = judged(monkeypatch, small=(1.03, 1.06, 1.1))
    monkeypatch.undo()
    unsaid, _c = judged(monkeypatch, small=(1.0, 1.0, 1.0))
    assert said["size_note"] and not unsaid["size_note"]
    assert said["verdict"] == unsaid["verdict"] == ex.FORWARD_WATCH


# --- the questions before the exploration ------------------------------------------------------


def asked(monkeypatch, segment="exploration", checks=None, days=0, equity=0, drop=0,
          change=None, late=0):  # fmt: skip
    """The segment as registered, one thing changed."""

    first, end = tool.SEGMENTS[segment]
    taiex = days_of(date(2012, 12, 3), end)
    mine = tool.segment_days(taiex, segment)
    window = tool.segment_window(taiex, r61.month_ends(taiex, end), segment)
    monkeypatch.setattr(tool, "REGISTERED_DAYS", {segment: mine + days})
    monkeypatch.setattr(
        tool, "REGISTERED_EQUITY_DAYS", {segment: window[1] - window[0] + 1 + equity}
    )
    events = []
    for day, numbers in tool.REGISTERED_EVENTS.items():
        if day > end or (first and day < first):
            continue
        row = dict(zip(tool.REGISTERED_KEYS, numbers))
        kept = ("members", "valued", "few", "same_small", "biotech", "repeat")
        events.append(
            {**{k: row[k] for k in kept},
             "signal_date": day.isoformat(), "late": 0,
             "marks": [1, 2, row["median"], 40, 900],
             "place": row["place"] / 100, "share": row["share"] / 100,
             "same": dict(zip(tool.OVERLAPS, row["overlap"])),
             "industries": {"groups": row["industries"],
                            "top": [["g", n] for n in row["top"]]}}
        )  # fmt: skip
    events[0]["late"] = late
    for k, valued in (change or {}).items():
        events[k]["valued"] = valued
    return tool.questions(
        events[: len(events) - drop], segment, taiex, taiex, checks or {}
    )


@pytest.mark.parametrize("segment, count", [("exploration", 6), ("validation", 5)])
def test_the_registered_counts_ask_nothing(monkeypatch, segment, count):
    q = asked(monkeypatch, segment)
    assert q["ask"] is False and len(q["rows"]) == count
    for row in q["rows"]:
        same = [list(v) if isinstance(v, tuple) else v for v in row["registered"]]
        assert row["mine"] == same


@pytest.mark.parametrize(
    "kwargs, key",
    [({"change": {0: 212}}, "off"),  # over 10 % of 192
     ({"change": {0: 172}}, "off"),
     ({"late": 1}, "data"),
     *(({"checks": {k: 1}}, "data") for k in tool.ASKED_CHECKS if k != "late")],
)  # fmt: skip
def test_each_case_alone_asks(monkeypatch, kwargs, key):
    q = asked(monkeypatch, **kwargs)
    assert q["ask"] is True and q[key]
    assert all(not q[k] for k in ("off", "few", "data", "versions") if k != key)


def test_the_bounds_of_the_questions(monkeypatch):
    assert asked(monkeypatch, days=1)["ask"] is True
    assert asked(monkeypatch, equity=1)["ask"] is True
    q = asked(monkeypatch, drop=1)
    assert q["ask"] is True and q["sessions_differ"] == ["2019-06-28"]
    assert asked(monkeypatch, change={0: 211})["ask"] is False
    assert asked(monkeypatch, change={0: 173})["ask"] is False
    assert asked(monkeypatch, change={0: 19})["few"] == [["2014-06-30", 19]]
    assert asked(monkeypatch, change={0: 20})["few"] == []
    listed = {"companies": 3, "repeated": 2, "extra": 10, "other_type": 9}
    assert asked(monkeypatch, checks=listed)["ask"] is False
    monkeypatch.setattr(r65, "VERSION", 2)
    assert asked(monkeypatch)["versions"] == {"CJ1": ["round65_research", 2, 1]}
