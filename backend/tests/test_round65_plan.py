"""tools/research/round65_research.py: CJ1's list, account and listed parts (#1810).

docs/spec/evidence.md 第六十五輪：CJ1, points 1, 2, 6～9 and 11 and the
listed parts, by hand on made-up bars and patents; the questions before the exploration.
``orig`` itself is in test_round65_signal.py.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from types import SimpleNamespace

import pytest
from test_round64_links import _tool
from test_round64_plan import days_of, series

tool = _tool("round65_research")
# the modules the tool imported: another test file may have loaded newer ones
lib, ms, pr = tool.lib, tool.ms, tool.pr
r32, r55, r61, r64 = tool.r32, tool.r55, tool.r61, tool.r64

OURS = tool.REGISTERED_CLASSES
SESSIONS = days_of(date(2013, 3, 1), date(2014, 7, 31))
T, NEXT = date(2013, 6, 28), date(2014, 6, 30)
AT = SESSIONS.index(T) + 1
LAST = len(SESSIONS) - 1
GRANTED = date(2011, 5, 3)


# --- 第 1 點: the segments ---------------------------------------------------------------


def test_the_segments_take_junes_month_ends_inside_them():
    end = date(2024, 9, 27)
    ends = r61.month_ends(days_of(date(2013, 1, 1), end), end)
    exploring, validating = (
        tool.segment_ends(ends, s) for s in ("exploration", "validation")
    )
    registered = list(tool.REGISTERED_EVENTS)
    assert exploring == registered[:7] and validating == registered[7:]
    assert exploring[0] == T and validating[0] == date(2020, 6, 30)


def test_a_june_not_over_has_no_t():
    days = [d for d in SESSIONS if d <= date(2014, 6, 27)]
    assert tool.june_ends(r61.month_ends(days, days[-1])) == [T]


def test_there_is_no_equity_before_the_validations_first_t(monkeypatch):
    spans = {**tool.SEGMENTS, "validation": (date(2014, 1, 2), SESSIONS[-1])}
    monkeypatch.setattr(tool, "SEGMENTS", spans)
    ends = r61.month_ends(SESSIONS, SESSIONS[-1])
    first, last = tool.segment_window(SESSIONS, ends, "validation")
    assert (SESSIONS[first], last) == (date(2014, 7, 1), LAST)
    assert tool.segment_days(SESSIONS, "validation") > last - first + 1 == 23
    first, _last = tool.segment_window(SESSIONS, ends, "exploration")
    assert SESSIONS[first] == date(2013, 7, 1)


# --- the plan ------------------------------------------------------------------------------


def patents_of(company: int, *counts, granted=GRANTED, available=None, **other):
    """One patent a number: that many classes (0: none), each of one cited
    patent; ``other``: the counts by another treatment."""

    rule = "second_session_after_grant" if available else tool.ALWAYS_AVAILABLE
    ways = {name: other.get(name, counts) for name in tool.OTHER_CLASSES}
    return [
        tool.Patent(
            f"P{company}-{k}-{granted}", granted, available, rule, (company,),
            {OURS: (n, n), **{way: (ways[name][k],) * 2
                              for name, way in tool.OTHER_CLASSES.items()}},
        )
        for k, n in enumerate(counts)
    ]  # fmt: skip


def plan_ctx(patents, ids, volumes=None, statuses=None, own=()):
    items = {
        i: series(
            i, dict.fromkeys(SESSIONS, 10.0), (), (volumes or {}).get(i, 2_000_000.0)
        )
        for i in ids
    }
    listed = {day: list(items) for day in SESSIONS}
    marks = {i: ("TWSE" if i % 2 else "TPEx", f"ZX{i}", "") for i in items}
    panel = lib.Panel(SESSIONS, items, listed, {d: 1.0 for d in SESSIONS}, marks)
    return SimpleNamespace(
        panel=panel, end=SESSIONS[-1], tech=None, patents=list(own),
        citing=sorted(patents, key=lambda p: (p.granted, p.patent_id)), aq2=None,
        groups=ms.build_context(SimpleNamespace(panel=panel), {}),
        statuses=statuses or {}, seconds=Counter(),
        quote=lambda i, s: pr.Quote(10.0, 10.0, True),
    )  # fmt: skip


def plan(ctx, monkeypatch, lists=None, segment="exploration", last=LAST, **kwargs):
    lists = lists or {}
    of = lambda name: set(lists.get(name, ()))  # noqa: E731
    monkeypatch.setattr(r64, "ce1_names", lambda *a: of("CE1"))
    monkeypatch.setattr(r55, "aq2_order", lambda *a: (of("AQ2"), {}))
    monkeypatch.setattr(r32, "other_names", lambda ctx, name, *a: of(name))
    monkeypatch.setattr(r61, "bu1_names", lambda *a: of("BU1"))
    return tool.plan_cj1(ctx, segment, last, **kwargs)


def ladder(n: int) -> list:
    """Company i of 1 .. n: five patents, orig = 1 + (i // 2) / 5: pairs tied."""

    return [
        p for i in range(1, n + 1) for p in patents_of(i, 1, 1, 1, 1, 1 + i // 2)
    ]  # fmt: skip


def test_the_list_is_large_first_with_ties_by_the_hash(monkeypatch):
    ids = range(1, 26)
    planned = plan(plan_ctx(ladder(25), ids), monkeypatch)
    expected = sorted(ids, key=lambda i: (-(i // 2), pr.tie_break(T, i)))
    assert planned.picks[AT] == expected[:20] and planned.subset[AT] == expected
    assert sorted(planned.population[AT]) == list(ids)  # both markets in one order
    assert SESSIONS[planned.dues[AT]] == NEXT
    row = planned.rows[0]
    assert set(row) == set(tool.PICK_FIELDS) and row["patents"] == 5
    assert row["orig"] == pytest.approx(1 + (expected[0] // 2) / 5)
    event = planned.events[0]
    assert (event["members"], event["patented"], event["valued"], event["names"]) == (
        25, 25, 25, 20,
    )  # fmt: skip
    # values: 1 alone, twelve pairs; the 20th's pair
    assert (event["values"], event["tie"]) == (13, 2)


def test_a_company_without_five_valued_patents_is_in_the_benchmark_only(monkeypatch):
    """1: five; 2: four and one without a value; 3: none; 4: illiquid."""

    rows = [*patents_of(1, 1, 1, 1, 1, 1), *patents_of(2, 9, 9, 9, 9, 0),
            *patents_of(4, 9, 9, 9, 9, 9)]  # fmt: skip
    planned = plan(plan_ctx(rows, range(1, 5), {4: 1000.0}), monkeypatch)
    assert planned.picks[AT] == planned.subset[AT] == [1]
    assert planned.population[AT] == [1, 2, 3]
    event = planned.events[0]
    assert (event["patented"], event["no_patent"], event["few"]) == (2, 1, 1)
    assert event["tie"] is None  # the list is not full


def test_a_financial_company_is_not_left_out(monkeypatch):
    """第 11 點: 3 is in T's financial group, with the largest orig."""

    rows = [p for i, n in ((1, 2), (2, 1), (3, 9)) for p in patents_of(i, *[n] * 5)]
    ctx = plan_ctx(rows, range(1, 5))
    label = ms.im.GROUP_LABELS["TWSE"]["17"]
    group, (exchange, symbol, _name) = ms.im.group_id(label), ctx.panel.symbols[3]
    member = ms.Member(exchange, "17", label, group, symbol, False)
    ctx.groups = ms.build_context(
        SimpleNamespace(panel=ctx.panel), {date(2013, 6, 3): [member]}
    )
    assert ms.group_members(ctx.groups, T)[0] == {group: {3}}
    planned = plan(ctx, monkeypatch)
    assert planned.picks[AT] == planned.subset[AT] == [3, 1, 2]
    assert 3 in planned.population[AT]
    assert planned.events[0]["industries"]["top"] == [[group, 1]]


def test_a_patent_available_the_session_after_t_is_not_in_ts_list(monkeypatch):
    """第 2 點: 1's fifth is known on T, 2's on July 1st, the day the list is
    bought: 2 is in the next June's list only."""

    december = date(2012, 12, 25)
    rows = []
    for i, day in ((1, T), (2, SESSIONS[AT])):
        rows += patents_of(i, 2, 2, 2, 2)
        rows += patents_of(i, 2, granted=december, available=day)
    planned = plan(plan_ctx(rows, (1, 2)), monkeypatch)
    assert SESSIONS[AT] == date(2013, 7, 1)
    assert planned.picks[AT] == [1] and planned.events[0]["late"] == 1
    assert sorted(planned.picks[SESSIONS.index(NEXT) + 1]) == [1, 2]


def test_the_next_junes_window_drops_a_year_and_takes_one(monkeypatch):
    """T of 2013: 2008～2012; of 2014: 2009～2013."""

    rows = [*patents_of(1, *[2] * 5, granted=date(2008, 6, 3)),
            *patents_of(2, *[2] * 5, granted=date(2013, 1, 1))]  # fmt: skip
    planned = plan(plan_ctx(rows, (1, 2)), monkeypatch)
    assert planned.picks[AT] == [1]
    assert planned.picks[SESSIONS.index(NEXT) + 1] == [2]


def test_the_last_list_is_valued_at_the_segments_last_close(monkeypatch):
    ctx = plan_ctx(patents_of(1, *[2] * 5), (1, 2))
    planned = plan(ctx, monkeypatch)
    june = SESSIONS.index(NEXT) + 1
    assert planned.dues[june] == LAST + 1
    ctx.quote = lambda i, s: pr.Quote(10.0, 12.0 if s == LAST else 10.0, True)
    mine, population, _subset = tool.engines(ctx, planned, june, LAST)
    assert mine.counts["unsold"] == 1 and mine.positions[0].sold is None
    # 1/20 in one name up 20 %, the population's half too
    assert mine.equity[-1] == pytest.approx(1 + 0.2 / 20, abs=0.001)
    assert population.equity[-1] == pytest.approx(1.2, abs=0.01)


def test_fewer_than_20_leave_cash_and_a_name_not_bought_is_not_replaced(monkeypatch):
    planned = plan(plan_ctx(ladder(25), range(1, 26)), monkeypatch)
    absent, stopped, locked = planned.picks[AT][:3]

    def quote(iid, s):
        if iid == absent and s == AT:
            return None
        return pr.Quote(10.0, 10.0, not (iid == stopped and s == AT),
                        locked_up=iid == locked and s == AT)  # fmt: skip

    last = planned.dues[AT]
    ctx = SimpleNamespace(quote=quote)
    mine, population, subset = tool.engines(ctx, planned, AT, last)
    first = [p for p in mine.positions if p.bought == AT]
    assert {p.instrument_id for p in first} == set(planned.picks[AT][3:])  # no 21st
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert mine.invested[0] == pytest.approx(17 / 20, abs=0.01)
    assert all((p.due, p.sold, p.how) == (last, last, "close") for p in first)
    few_ctx = plan_ctx(ladder(2), range(1, 9))
    few = plan(few_ctx, monkeypatch)
    mine, population, subset = tool.engines(few_ctx, few, AT, last)
    assert mine.invested[0] == pytest.approx(2 / 20, abs=0.01)
    assert population.invested[0] == pytest.approx(1.0, abs=0.01)
    assert {p.instrument_id for p in population.positions} == set(range(1, 9))
    assert {p.instrument_id for p in subset.positions} == {1, 2}


# --- the listed parts ---------------------------------------------------------------------


def test_the_counts_of_the_lists_patents(monkeypatch):
    """The list is 6 .. 25: 6 has 10 patents, the others 5; 1 .. 5 have 12."""

    rows = []
    for i in range(1, 26):
        rows += patents_of(i, *[1 + (i > 5)] * (5 + (i <= 5) * 7 + (i == 6) * 5))
    event = plan(plan_ctx(rows, range(1, 26)), monkeypatch).events[0]
    assert event["patents"] == [5, 5, 5, 5, 10] and event["under"] == 19
    assert (event["values"], event["tie"]) == (2, 20)
    assert tool.spread([]) is None and tool.spread([7]) == [7.0] * 5
    assert tool.spread([1, 2, 3, 4]) == [1, 1.75, 2.5, 3.25, 4]


def test_the_spearmans_and_the_overlaps_by_hand(monkeypatch):
    """25 companies: orig falls with the number of patents and is the mean
    of the citations here; the list is 1 .. 20."""

    rows = [
        p for i in range(1, 26) for p in patents_of(i, *[26 - i] * (5 + i))
    ]  # fmt: skip
    lists = {"CE1": {1, 2, 3, 4, 25}, "AQ2": range(1, 21), "BU1": {5, 6}}
    planned = plan(plan_ctx(rows, range(1, 26)), monkeypatch, lists)
    event = planned.events[0]
    assert event["overlap"] == {"CE1": 0.2, "AQ2": 1.0, "AB1": None, "BU1": 0.1}
    assert event["bu1"] == 2
    assert event["spearman"]["patents"] == pytest.approx(-1.0)
    assert event["spearman"]["citations"] == pytest.approx(1.0)
    mean = tool._listed(planned.events)["overlap"]
    assert (mean["AB1"]["days"], mean["AB1"]["apart"], mean["CE1"]["mean"]) == (
        0, 2, 0.2,
    )  # fmt: skip


def test_the_other_treatments_judge_their_own_patents(monkeypatch):
    """1 .. 21 equal but 21 last by CJ1's; with section Y kept 22 has five
    valued patents and is first; without H10* merged 21 is first."""

    rows = []
    for i in range(1, 21):
        rows += patents_of(i, *[3] * 5)
    rows += patents_of(21, *[1] * 5, split_h10=[9] * 5, neither=[9] * 5)
    rows += patents_of(22, 0, 0, 0, 0, 0, with_y=[8] * 5, neither=[8] * 5)
    event = plan(plan_ctx(rows, range(1, 23)), monkeypatch).events[0]
    assert event["valued"] == 21
    assert event["differ"] == {"with_y": 1, "split_h10": 1, "neither": 2}


def test_the_same_names_as_the_june_before(monkeypatch):
    """2 drops out in 2014; a T before the segment is counted, not bought."""

    rows = [*patents_of(1, *[2] * 5), *patents_of(2, *[2] * 5, granted=date(2008, 2, 5)),
            *patents_of(3, *[2] * 5, granted=date(2013, 2, 5))]  # fmt: skip
    ctx = plan_ctx(rows, (1, 2, 3))
    assert [e["repeat"] for e in plan(ctx, monkeypatch).events] == [None, 1]
    spans = {**tool.SEGMENTS, "validation": (date(2014, 1, 2), SESSIONS[-1])}
    monkeypatch.setattr(tool, "SEGMENTS", spans)
    planned = plan(ctx, monkeypatch, segment="validation")
    assert [(e["signal_date"], e["repeat"]) for e in planned.events] == [
        ("2014-06-30", 1)
    ]
    assert list(planned.picks) == [SESSIONS.index(NEXT) + 1]


def test_the_main_classes_are_the_companys_own_patents(monkeypatch):
    """1: two H01L, one G06F; 2: one of each, the smaller code; 3: none."""

    own = [
        r61.Patent(f"O{k}", GRANTED, None, r61.ALWAYS_AVAILABLE, code, (i,))
        for k, (i, code) in enumerate(
            [(1, "H01L"), (1, "H01L"), (1, "G06F"), (2, "H04L"), (2, "G06F")]
        )
    ]
    rows = [p for i in (1, 2, 3) for p in patents_of(i, *[2] * 5)]
    event = plan(plan_ctx(rows, (1, 2, 3), own=own), monkeypatch).events[0]
    assert (event["main_classes"], event["no_main_class"]) == (2, 1)


def test_the_delisted_since_are_counted(monkeypatch):
    rows = patents_of(1, *[2] * 5)
    ctx = plan_ctx(rows, (1, 2), statuses={1: "delisted", 2: "delisted"})
    gone = plan(ctx, monkeypatch).events[0]["gone"]
    assert (gone["delisted"], gone["delisted_missing"]) == (2, 1)


def test_the_statements_are_the_first_quarters_on_june():
    """The latest deadline on or before T is May 15th's."""

    assert tool.quarter_on(SESSIONS, SESSIONS.index(T)) == date(2013, 3, 31)
    assert tool.quarter_on(SESSIONS, SESSIONS.index(NEXT)) == date(2014, 3, 31)
    assert tool.quarter_on(SESSIONS, 0) is None


def test_a_joined_transfers_statements_keep_the_new_ids_period():
    def row(ended, announced, who):
        return SimpleNamespace(period_end=ended, announced=announced, who=who)

    q1, q2 = date(2013, 3, 31), date(2013, 6, 30)
    rows = {
        5: [row(q1, date(2013, 5, 14), "old"), row(q2, date(2013, 8, 14), "old")],
        6: [row(q2, date(2013, 8, 13), "new")],
        7: [row(q1, date(2013, 5, 15), "other")],
    }
    out = tool.joined_statements(rows, {5: 6})
    assert {i: [r.who for r in mine] for i, mine in out.items()} == {
        6: ["old", "new"], 7: ["other"],
    }  # fmt: skip
    # no row under the new id
    assert [r.who for r in tool.joined_statements({5: rows[5]}, {5: 6})[6]] == [
        "old", "old",
    ]  # fmt: skip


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
        events.append(
            {**{k: row[k] for k in ("members", "patented", "valued", "values", "tie",
                                    "under", "repeat", "bu1")},
             "signal_date": day.isoformat(), "late": 0,
             "patents": [5, 6, row["median"], 40, 900],
             "industries": {"groups": row["industries"],
                            "top": [["g", n] for n in row["top"]]}}
        )  # fmt: skip
    events[0]["late"] = late
    for k, valued in (change or {}).items():
        events[k]["valued"] = valued
    return tool.questions(
        events[: len(events) - drop], segment, taiex, taiex, checks or {}
    )


@pytest.mark.parametrize("segment, count", [("exploration", 7), ("validation", 5)])
def test_the_registered_counts_ask_nothing(monkeypatch, segment, count):
    q = asked(monkeypatch, segment)
    assert q["ask"] is False and len(q["rows"]) == count
    for row in q["rows"]:
        same = [list(v) if isinstance(v, tuple) else v for v in row["registered"]]
        assert row["mine"] == same


@pytest.mark.parametrize(
    "kwargs, key",
    [({"change": {0: 144}}, "off"),  # over 10 % of 130
     ({"change": {0: 116}}, "off"),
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
    assert asked(monkeypatch, change={0: 143})["ask"] is False
    assert asked(monkeypatch, change={0: 117})["ask"] is False
    assert asked(monkeypatch, change={0: 19})["few"] == [["2013-06-28", 19]]
    assert asked(monkeypatch, change={0: 20})["few"] == []
    listed = {"companies": 3, "repeated": 2, "unclassed": 9}
    assert asked(monkeypatch, checks=listed)["ask"] is False
    monkeypatch.setattr(r61, "VERSION", 2)
    assert asked(monkeypatch)["versions"] == {"CE1": ["round61_research", 2, 1]}
