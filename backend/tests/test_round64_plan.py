"""tools/research/round64_research.py: CH1's list, account and listed parts (#1791).

docs/spec/evidence.md 第六十四輪：CH1, points 1 and 7～10 and the listed parts,
by hand on made-up bars and holdings; the questions before the exploration.
The holdings are in test_round64_links.py.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from test_round64_links import _tool

lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
ms = _tool("mainstream_research")
r61 = _tool("round61_research")
tool = _tool("round64_research")
report = lib.research_report()


def days_of(first: date, last: date, extra=()) -> list[date]:
    out, day = [], first
    while day <= last:
        if day.weekday() < 5 or day in extra:
            out.append(day)
        day += timedelta(days=1)
    return out


SESSIONS = days_of(date(2014, 3, 3), date(2014, 6, 30))
BEFORE, T, NEXT = date(2014, 3, 31), date(2014, 4, 30), date(2014, 5, 30)
PERIOD, ANNOUNCED = date(2013, 12, 31), date(2014, 4, 1)
AT = SESSIONS.index(T) + 1
LAST = len(SESSIONS) - 1


# --- 第 1 點: the segments ---------------------------------------------------------------


def test_the_segments_take_the_month_ends_inside_them():
    end = date(2024, 9, 27)
    ends = r61.month_ends(days_of(date(2013, 1, 1), end), end)
    exploring, validating = (
        tool.segment_ends(ends, s) for s in ("exploration", "validation")
    )
    assert (len(exploring), exploring[0], exploring[-1]) == (69, T, date(2019, 12, 31))
    assert (len(validating), validating[0], validating[-1]) == (
        56, date(2020, 1, 31), date(2024, 8, 30),
    )  # fmt: skip


def test_equity_starts_the_session_after_the_first_t():
    ends = r61.month_ends(SESSIONS, SESSIONS[-1])
    first, last = tool.segment_window(SESSIONS, ends, "exploration")
    assert SESSIONS[first] == date(2014, 5, 1) and last == LAST
    with pytest.raises(ValueError, match="2014-04-30 is not a session"):
        tool.segment_window([d for d in SESSIONS if d != T], ends, "exploration")


# --- the plan ------------------------------------------------------------------------------


def series(iid, closes: dict[date, float], suspended=(), volume=2_000_000.0):
    item = lib.Series(iid)
    item.suspended.append(0)
    stopped = 0
    for k, (day, close) in enumerate(sorted(closes.items())):
        item.position[day] = len(item.dates)
        item.dates.append(day)
        item.session.append(k)
        for name in ("open", "high", "low", "close"):
            getattr(item, name).append(close)
        item.volume.append(volume)
        item.scale.append(1.0)
        stopped += day in suspended
        item.suspended.append(stopped)
    return item


def plan_ctx(tables, returns, volumes=None, statuses=None, gone=(), late=(), stop=None):
    """Bars on every session: 10 to March's end, then 10·(1 + the return).
    ``tables``: {parent: {child: ownership}}, announced on 2014-04-01;
    ``gone``: no bar after T; ``late``: none on or before March's end;
    ``stop``: {id: suspended days}."""

    items = {}
    for iid, value in returns.items():
        closes = {d: 10.0 if d <= BEFORE else 10.0 * (1 + value) for d in SESSIONS}
        if iid in gone:
            closes = {d: c for d, c in closes.items() if d <= T}
        if iid in late:
            closes = {d: c for d, c in closes.items() if d > BEFORE}
        items[iid] = series(iid, closes, (stop or {}).get(iid, ()),
                            (volumes or {}).get(iid, 2_000_000.0))  # fmt: skip
    listed: dict[date, list[int]] = {}
    for iid, item in items.items():
        for day in item.dates:
            listed.setdefault(day, []).append(iid)
    marks = {i: ("TWSE" if i % 2 else "TPEx", f"ZX{i}", "") for i in items}
    panel = lib.Panel(SESSIONS, items, listed, {d: 1.0 for d in SESSIONS}, marks)
    return SimpleNamespace(
        panel=panel, end=SESSIONS[-1], links=None, tech=None, patents=[],
        filings={p: [tool.Filing(PERIOD, ANNOUNCED, False, held)]
                 for p, held in tables.items()},
        groups=ms.build_context(SimpleNamespace(panel=panel), {}),
        statuses=statuses or {}, seconds=Counter(),
        quote=lambda i, s: pr.Quote(10.0, 10.0, True),
    )  # fmt: skip


def plan(ctx, monkeypatch, lists=None, **kwargs):
    lists = lists or {}
    monkeypatch.setattr(tool, "ce1_names", lambda *a: set(lists.get("ce1_names", ())))
    for name in ("m1_names", "bl1_names", "l4_names", "bx3_names"):
        found = set(lists.get(name, ()))
        monkeypatch.setattr(r61, name, lambda *a, found=found: found)
    return tool.plan_ch1(ctx, "exploration", LAST, **kwargs)


def pairs_of(n):
    """n parents 101, 102, … with one child each, 1, 2, …"""

    return {100 + i: {i: 0.5} for i in range(1, n + 1)}


def test_the_list_is_large_first_with_ties_by_the_hash(monkeypatch):
    """Each child's group_ret is its parent's return; the parents are illiquid,
    not in the population."""

    ids = range(1, 26)
    returns = {i: 0.0 for i in ids} | {100 + i: 0.01 * (i // 2) for i in ids}
    thin = {100 + i: 1000.0 for i in ids}
    planned = plan(plan_ctx(pairs_of(25), returns, thin), monkeypatch)
    expected = sorted(ids, key=lambda i: (-(i // 2), pr.tie_break(T, i)))
    assert planned.picks[AT] == expected[:20] and planned.subset[AT] == expected
    assert sorted(planned.population[AT]) == list(ids)  # both markets in one order
    assert SESSIONS[planned.dues[AT]] == NEXT
    first, event = planned.rows[0], planned.events[0]
    assert first["group_ret"] == pytest.approx(0.01 * (expected[0] // 2))
    assert first["related"] == 1 and set(first) == set(tool.PICK_FIELDS)
    assert (event["members"], event["valued"], event["names"], event["one"]) == (
        25, 25, 20, 25,
    )  # fmt: skip
    assert (event["values"], event["largest_tie"], event["largest_set"]) == (13, 2, 1)


def test_the_related_may_be_illiquid_or_delisted_later(monkeypatch):
    """1 holds 2 (illiquid), 3 (no bar after T) and 4."""

    ctx = plan_ctx({1: {2: 0.5, 3: 0.5, 4: 0.2}}, {1: 0.0, 2: 0.3, 3: 0.6, 4: 0.0},
                   {2: 1000.0}, {3: "delisted"}, gone=(3,))  # fmt: skip
    planned = plan(ctx, monkeypatch)
    assert sorted(planned.population[AT]) == [1, 3, 4]
    row = next(r for r in planned.rows if r["symbol"] == "ZX1")
    assert row["group_ret"] == pytest.approx(0.3) and row["related"] == 3
    assert planned.events[0]["gone"]["delisted"] == 1


def test_a_related_company_without_a_months_return_is_in_neither_part(monkeypatch):
    """1 holds 2, 3 (listed in April), 4 (suspended on T); 5 holds only 3."""

    returns = {1: 0.0, 2: 0.08, 3: 0.5, 4: 0.5, 5: 0.0, 6: 0.0}
    tables = {1: {2: 0.5, 3: 0.5, 4: 0.5}, 5: {3: 0.5}}
    ctx = plan_ctx(tables, returns, late=(3,), stop={4: (T,)})
    planned = plan(ctx, monkeypatch)
    row = next(r for r in planned.rows if r["symbol"] == "ZX1")
    assert row["group_ret"] == pytest.approx(0.08) and row["related"] == 1
    event = planned.events[0]
    assert (event["no_related"], event["no_return"]) == (1, 1)  # 6 and 5
    assert 5 in planned.population[AT] and 5 not in planned.subset[AT]
    assert 6 in planned.population[AT] and 6 not in planned.picks[AT]


def test_the_month_starts_at_the_month_end_before_not_20_sessions_back(monkeypatch):
    """April 2014 has 22 sessions here: a jump on April 1st is in the return
    from March 31st and before the 20th session back (April 2nd)."""

    ctx = plan_ctx({1: {2: 0.5}}, {1: 0.0, 2: 0.0})
    assert AT - 1 - SESSIONS.index(BEFORE) == 22
    assert SESSIONS[AT - 1 - 20] == date(2014, 4, 2)
    item = ctx.panel.series[2]
    for k in range(item.position[date(2014, 4, 1)], len(item.dates)):
        item.close[k] = 10.7
    row = next(r for r in plan(ctx, monkeypatch).rows if r["symbol"] == "ZX1")
    assert row["group_ret"] == pytest.approx(0.07)


def test_a_table_announced_the_session_after_t_is_not_in_ts_list(monkeypatch):
    """第 3 點: 1's table of April 30th (T) is known on T; 3's of May 1st, the
    session the list is bought, only on the next T."""

    ctx = plan_ctx({1: {2: 0.5}, 3: {4: 0.5}}, dict.fromkeys(range(1, 5), 0.01))
    for parent, child, day in ((1, 2, T), (3, 4, SESSIONS[AT])):
        ctx.filings[parent] = [tool.Filing(PERIOD, day, False, {child: 0.5})]
    planned = plan(ctx, monkeypatch)
    assert SESSIONS[AT] == date(2014, 5, 1)
    assert sorted(planned.picks[AT]) == sorted(planned.subset[AT]) == [1, 2]
    assert sorted(planned.picks[SESSIONS.index(NEXT) + 1]) == [1, 2, 3, 4]


def test_a_list_without_a_next_month_end_is_held_past_the_end(monkeypatch):
    ctx = plan_ctx({1: {2: 0.5}}, {1: 0.0, 2: 0.0})
    planned = plan(ctx, monkeypatch)
    # June 30th is the last session: listed, not bought
    assert [e["bought"] for e in planned.events] == [True, True, False]
    assert planned.events[-1]["fillable"] is None and len(planned.picks) == 2
    may = SESSIONS.index(NEXT) + 1
    assert planned.dues[may] == LAST
    ctx.end = date(2014, 6, 29)  # June not over
    planned = plan(ctx, monkeypatch)
    assert planned.dues[may] == LAST + 1
    mine, _p, _s = tool.engines(ctx, planned, may, LAST)
    assert mine.counts["unsold"] == 2 and all(p.sold is None for p in mine.positions)


def test_fewer_than_20_leave_cash_and_a_name_not_bought_is_not_replaced(monkeypatch):
    returns = {i: 0.0 for i in range(1, 26)} | {
        100 + i: 0.001 * i for i in range(1, 26)
    }
    thin = {100 + i: 1000.0 for i in range(1, 26)}
    planned = plan(plan_ctx(pairs_of(25), returns, thin), monkeypatch)
    absent, stopped, locked = planned.picks[AT][:3]

    def quote(iid, s):
        if iid == absent and s == AT:
            return None
        return pr.Quote(10.0, 10.0, not (iid == stopped and s == AT),
                        locked_up=iid == locked and s == AT)  # fmt: skip

    last = planned.dues[AT]
    mine, population, subset = tool.engines(
        SimpleNamespace(quote=quote), planned, AT, last
    )
    first = [p for p in mine.positions if p.bought == AT]
    assert {p.instrument_id for p in first} == set(planned.picks[AT][3:])  # no 21st
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert mine.invested[0] == pytest.approx(17 / 20, abs=0.01)
    assert all((p.due, p.sold, p.how) == (last, last, "close") for p in first)
    assert all(p.cost == pytest.approx(1 / 25) for p in population.positions)
    few_ctx = plan_ctx({1: {2: 0.5}}, {i: 0.0 for i in range(1, 9)})
    few = plan(few_ctx, monkeypatch)
    mine, population, subset = tool.engines(few_ctx, few, AT, last)
    assert mine.invested[0] == pytest.approx(2 / 20, abs=0.01)
    assert population.invested[0] == pytest.approx(1.0, abs=0.01)
    assert {p.instrument_id for p in subset.positions} == {1, 2}


# --- the listed parts ---------------------------------------------------------------------


def test_the_counts_of_the_related_and_the_groups(monkeypatch):
    """1 holds 2, 3 and 4; 6 (no bar) holds 7 and 8; 9 holds 10."""

    returns = {i: 0.01 * i for i in (1, 2, 3, 4, 7, 8, 9, 10)}
    tables = {1: {2: 0.5, 3: 0.5, 4: 0.5}, 6: {7: 0.5, 8: 0.5}, 9: {10: 0.5}}
    event = plan(plan_ctx(tables, returns), monkeypatch).events[0]
    assert (event["one"], event["two"], event["three"]) == (4, 0, 4)
    assert event["siblings_only"] == 2  # 7 and 8
    assert (event["names"], event["groups"], event["group_most"]) == (8, 3, 4)
    assert event["names_one"] == 4 and event["top_groups"] == 1.0
    assert event["ages"] == {"0": 0, "1": 3, "2": 0}
    assert (event["values"], event["largest_tie"], event["largest_set"]) == (8, 1, 1)


def test_the_groups_counted_are_the_lists_not_the_valueds(monkeypatch):
    """Ten pairs with a return take the 20 places; the group of five without
    one is valued and not in the list."""

    tables = {i: {i + 1: 0.5} for i in range(1, 21, 2)}
    tables[21] = dict.fromkeys(range(22, 26), 0.5)
    returns = {i: 0.01 if i <= 20 else 0.0 for i in range(1, 26)}
    planned = plan(plan_ctx(tables, returns), monkeypatch)
    event = planned.events[0]
    assert sorted(planned.picks[AT]) == list(range(1, 21))
    assert (event["valued"], event["groups"], event["group_most"]) == (25, 10, 2)


def test_the_share_of_the_largest_groups_is_of_the_valued(monkeypatch):
    """Seven pairs of 2: five of the seven groups."""

    tables = {i: {i + 1: 0.5} for i in range(1, 15, 2)}
    returns = {i: 0.0 for i in range(1, 15)}
    event = plan(plan_ctx(tables, returns), monkeypatch).events[0]
    assert event["top_groups"] == pytest.approx(10 / 14)
    assert (event["values"], event["largest_tie"], event["largest_set"]) == (1, 14, 1)


def test_the_same_industry_share_by_hand():
    """1's related: 2 (A), 3 (B), 4 (A and B), 5 (none); 1 is in A."""

    related = {1: (2, 3, 4, 5), 6: (1,), 7: (5,)}
    groups = {"A": {1, 2, 4}, "B": {3, 4}}
    found = tool.industry_shares([1], related, groups)
    assert found["mean"] == pytest.approx(2 / 3)
    assert (found["unknown"], found["names"], found["no_industry"]) == (0.25, 1, 0)
    # 6 has no industry; 7's only related has none, 7 neither
    found = tool.industry_shares([1, 6, 7], related, groups)
    assert (found["mean"], found["names"], found["no_industry"]) == (
        pytest.approx(2 / 3), 1, 2,
    )  # fmt: skip


def test_the_overlaps_the_own_return_and_spearman(monkeypatch):
    """25 pairs: the child's group_ret 0.001·i, its own return −0.001·i, so
    CH1 takes 6 .. 25 and the own return 1 .. 20: 15 of 20, Spearman −1."""

    ids = range(1, 26)
    returns = {i: -0.001 * i for i in ids} | {100 + i: 0.001 * i for i in ids}
    thin = {100 + i: 1000.0 for i in ids}
    lists = {"ce1_names": {6, 7, 8, 9, 1}, "bx3_names": range(6, 26)}
    event = plan(plan_ctx(pairs_of(25), returns, thin), monkeypatch, lists).events[0]
    assert event["overlap"] == {
        "CE1": 4 / 20, "BL1": None, "L4": None, "M1": None, "BX3": 1.0, "OWN": 15 / 20,
    }  # fmt: skip
    assert event["spearman"] == pytest.approx(-1.0) and event["spearman_n"] == 25


def test_ce1s_list_is_round61s(monkeypatch):
    """The same 20 as ``round61_research.plan_ce1`` on one context."""

    ids = range(1, 31)
    returns = {i: 0.01 * ((i * 7) % 11) for i in ids}
    ctx = plan_ctx({}, returns)
    codes = ("H01L", "G06F", "A61K")
    counts = {i: {codes[i % 3]: 1 + i % 4, codes[(i + 1) % 3]: i % 2 + 1} for i in ids}
    tech = r61.Technology(
        date(2013, 6, 28), (T, T), counts, r61.similarities(counts), 0, 0
    )
    monkeypatch.setattr(r61, "technology_on", lambda ctx, ends, day: tech)
    for name in ("m1_names", "bl1_names", "l4_names", "bu1_names", "bx3_names"):
        monkeypatch.setattr(r61, name, lambda *a: set())
    ctx.bu1 = {}
    theirs = r61.plan_ce1(ctx, "exploration", LAST).picks[AT]
    ends = r61.month_ends(SESSIONS, SESSIONS[-1])
    members = [item.instrument_id for item, _k in lib.universe(ctx.panel, T, 1000)]
    assert tool.ce1_names(ctx, ends, T, members) == set(theirs) and len(theirs) == 20


# --- the questions before the exploration ------------------------------------------------------


def asked(monkeypatch, checks=None, days=0, drop=0, change=None):
    """The exploration as registered, one thing changed."""

    taiex = days_of(date(2013, 1, 1), date(2019, 12, 31))
    monkeypatch.setattr(tool, "REGISTERED_DAYS", {"exploration": tool.segment_days(
        taiex, "exploration") + days})  # fmt: skip
    events = []
    for day in tool.segment_ends(r61.month_ends(taiex, taiex[-1]), "exploration"):
        row = dict(zip(tool.REGISTERED_KEYS, tool.REGISTERED_YEARS[day.year]))
        events.append(
            {"signal_date": day.isoformat(), "largest_set": row["tie"],
             "same_industry_valued": row["same_industry"],
             **{k: row[k] for k in ("members", "valued", "one", "two", "three", "top_groups")}}
        )  # fmt: skip
    for k, valued in (change or {}).items():
        events[k]["valued"] = valued
    return tool.questions(
        events[: len(events) - drop], "exploration", taiex, taiex, checks or {}
    )


def test_the_registered_counts_ask_nothing(monkeypatch):
    q = asked(monkeypatch)
    assert q["ask"] is False and [r["year"] for r in q["rows"]] == list(
        range(2014, 2020)
    )
    row = q["rows"][0]
    for k, key in enumerate(tool.REGISTERED_KEYS):
        if key not in ("least", "most"):
            assert row["mine"][k] == pytest.approx(row["registered"][k]), key


YEAR_2014 = range(9)  # 2014's nine T, 107 registered


@pytest.mark.parametrize(
    "kwargs, key",
    [({"change": dict.fromkeys(YEAR_2014, 118)}, "off"),  # over 10 % of 107
     ({"change": dict.fromkeys(YEAR_2014, 96)}, "off"),
     ({"change": {3: 19}}, "few"),
     ({"checks": {"over_pair": 2}}, "data"),
     *(({"checks": {k: 1}}, "data") for k in tool.ASKED_CHECKS)],
)  # fmt: skip
def test_each_case_alone_asks(monkeypatch, kwargs, key):
    q = asked(monkeypatch, **kwargs)
    assert q["ask"] is True and q[key]
    assert all(not q[k] for k in ("off", "few", "data", "versions") if k != key)


def test_the_bounds_of_the_questions(monkeypatch):
    assert asked(monkeypatch, days=1)["ask"] is True
    q = asked(monkeypatch, drop=1)
    assert q["ask"] is True and q["events"][0][0] == 68
    assert q["sessions_differ"] == ["2019-12-31"]
    assert asked(monkeypatch, change=dict.fromkeys(YEAR_2014, 117))["ask"] is False
    assert asked(monkeypatch, change={3: 20})["ask"] is False
    # the median_low of a year: one month off does not move it
    assert asked(monkeypatch, change={3: 60})["ask"] is False
    assert asked(monkeypatch, checks={"over_pair": 1, "rounded": 3})["ask"] is False
    monkeypatch.setattr(r61, "VERSION", 2)
    assert asked(monkeypatch)["versions"] == {"CE1": ["round61_research", 2, 1]}


def test_a_years_row_is_the_low_median():
    events = [
        {"signal_date": f"2020-0{k}-28", "members": 100 + k, "valued": 50 + k, "one": k,
         "two": 1, "three": 2, "largest_set": k, "top_groups": 0.1 * k,
         "same_industry_valued": None}
        for k in (1, 2, 3, 4)
    ]  # fmt: skip
    row = tool.year_row(events)
    assert (row["events"], row["members"], row["valued"], row["one"]) == (4, 102, 52, 2)
    assert (row["least"], row["most"], row["tie"]) == (51, 54, 4)
    assert row["top_groups"] == pytest.approx(0.25) and row["same_industry"] is None
