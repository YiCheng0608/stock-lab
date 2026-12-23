"""tools/research/round61_research.py: CE1's signal by hand (#1783).

docs/spec/evidence.md 第六十一輪：CE1, points 1～13 and the listed parts: the
month ends, the patents read, the vectors, the similarity, the month's
return, ``tech_ret``, the list, the account and the overlaps, on hand-made
patents and bars (made-up values and fictional names, the expected numbers
worked out in the test).  The runs are in test_round61_research.py.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    IngestionRun,
    Instrument,
    RawPayload,
    UsPatent,
    UsPatentAssignee,
    UsPatentCitation,
    UsPatentClass,
)

ROOT = Path(__file__).resolve().parents[2]


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
ms = _tool("mainstream_research")
r11 = _tool("round11_research")
r49 = _tool("round49_research")
r55 = _tool("round55_research")
r58 = _tool("round58_research")
tool = _tool("round61_research")
report = lib.research_report()
JUNE = date(2013, 6, 28)
BEFORE = date(2013, 5, 31)


# --- 第 1 點: the month ends ---------------------------------------------------------


def days_of(first: date, last: date, extra=()) -> list[date]:
    out, day = [], first
    while day <= last:
        if day.weekday() < 5 or day in extra:
            out.append(day)
        day += timedelta(days=1)
    return out


def test_the_month_end_is_taiexs_last_day_a_saturday_session_too():
    saturday = date(2017, 9, 30)
    days = days_of(date(2017, 8, 1), date(2017, 11, 15), (saturday,))
    assert tool.month_ends(days, date(2017, 11, 15)) == [
        date(2017, 8, 31), saturday, date(2017, 10, 31),
    ]  # fmt: skip
    without = [d for d in days if d != saturday]
    assert tool.month_ends(without, date(2017, 11, 15))[1] == date(2017, 9, 29)


@pytest.mark.parametrize(
    "end, last",
    [
        (date(2019, 12, 31), date(2019, 12, 31)),  # the month's last calendar day
        (date(2019, 12, 30), date(2019, 11, 29)),  # December not over
        (date(2019, 11, 29), date(2019, 10, 31)),  # the 30th is not loaded
        (date(2019, 11, 30), date(2019, 11, 29)),
    ],
)
def test_a_month_not_over_at_the_end_of_the_data_has_no_month_end(end, last):
    days = days_of(date(2019, 9, 2), date(2020, 1, 31))
    assert tool.month_ends(days, end)[-1] == last


def test_the_month_before_must_be_loaded():
    ends = [date(2013, 3, 29), date(2013, 5, 31), JUNE]
    assert tool.previous_end(ends, JUNE) == BEFORE
    assert tool.previous_end(ends, BEFORE) is None  # April is not there
    assert tool.previous_end([date(2012, 12, 28), date(2013, 1, 31)], date(2013, 1, 31)) == (
        date(2012, 12, 28)
    )  # fmt: skip


def test_the_segments_take_the_month_ends_inside_them():
    ends = tool.month_ends(
        days_of(date(2013, 1, 1), date(2024, 9, 27)), date(2024, 9, 27)
    )
    exploring, validating = (
        tool.segment_ends(ends, s) for s in ("exploration", "validation")
    )
    assert (len(exploring), exploring[0], exploring[-1]) == (
        79,
        JUNE,
        date(2019, 12, 31),
    )
    assert (len(validating), validating[0], validating[-1]) == (
        56, date(2020, 1, 31), date(2024, 8, 30),
    )  # fmt: skip


def test_a_t_on_the_segments_last_session_is_listed_and_not_bought():
    sessions = days_of(date(2019, 9, 2), date(2019, 12, 31))
    ends = tool.month_ends(sessions, sessions[-1])
    first, last = tool.segment_window(sessions, ends, "exploration")
    assert sessions[first] == date(2019, 10, 1) and sessions[last] == date(2019, 12, 31)
    with pytest.raises(ValueError, match="2019-09-30 is not a session"):
        tool.segment_window(
            [d for d in sessions if d != date(2019, 9, 30)], ends, "exploration"
        )


# --- 第 5 點: the window and June ------------------------------------------------------


def patent(pid, granted, companies, code="H01L", available=None, rule=None):
    available = available or granted + timedelta(days=2)
    return tool.Patent(
        pid, granted, available, rule or tool.DATED_RULE, code, tuple(companies)
    )


def tech_of(counts, june=JUNE):
    return tool.Technology(
        june, tool.window_of(june), counts, tool.similarities(counts), 0, 0
    )


def test_the_vector_is_renewed_in_june_and_may_keeps_the_old_one():
    ends = [date(2013, 6, 28), date(2014, 5, 30), date(2014, 6, 30), date(2014, 7, 31)]
    ctx = SimpleNamespace(tech=None, patents=[patent("a", date(2013, 7, 1), [1])])
    old = tool.technology_on(ctx, ends, date(2014, 5, 30))
    assert old.june == date(2013, 6, 28) and old.counts == {}
    assert tool.technology_on(ctx, ends, date(2013, 6, 28)) is old  # one for twelve T
    new = tool.technology_on(ctx, ends, date(2014, 6, 30))
    assert new.june == date(2014, 6, 30) and new.counts == {1: {"H01L": 1}}
    assert tool.technology_on(ctx, ends, date(2014, 7, 31)) is new
    with pytest.raises(ValueError, match="no June month end"):
        tool.technology_on(ctx, ends, date(2013, 5, 31))


def test_the_window_is_the_five_years_before_junes_year():
    assert tool.window_of(JUNE) == (date(2008, 1, 1), date(2012, 12, 31))
    patents = [
        patent("out", date(2007, 12, 31), [1]),
        patent("first", date(2008, 1, 1), [2]),
        patent("last", date(2012, 12, 31), [3]),
        patent("after", date(2013, 1, 1), [4]),
    ]
    tech = tool.technology(patents, JUNE)
    assert sorted(tech.counts) == [2, 3] and tech.patents == 2


def test_a_patent_counts_from_its_available_date_on_and_the_old_rule_always():
    granted = date(2012, 12, 25)
    patents = [
        patent("on", granted, [1], available=JUNE),
        patent("late", granted, [2], available=JUNE + timedelta(days=1)),
        tool.Patent("old", granted, None, tool.ALWAYS_AVAILABLE, "H01L", (3,)),
        tool.Patent("unknown", granted, None, tool.DATED_RULE, "H01L", (4,)),
    ]
    tech = tool.technology(patents, JUNE)
    assert sorted(tech.counts) == [1, 3]
    assert (tech.patents, tech.late) == (2, 2)


# --- 第 2～4 點: the rows ----------------------------------------------------------------


def patent_db(path: Path, patents, assignees, classes, cited=()) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        run = IngestionRun(run_type="collect", source="test", run_date=JUNE)
        db.add(run)
        db.flush()
        payload = RawPayload(ingestion_run_id=run.id, source="test", endpoint="test")
        db.add(payload)
        db.flush()
        raw = payload.id
        db.execute(
            insert(Instrument),
            [{"id": i, "exchange": "TWSE", "symbol": f"ZX{i}", "name": f"虛構{i}號",
              "instrument_type": "stock", "status": "active"} for i in range(1, 10)],
        )  # fmt: skip
        db.execute(
            insert(UsPatent),
            [{"patent_id": pid, "patent_date": day, "patent_type": kind,
              "available_date": day + timedelta(days=2), "available_rule": tool.DATED_RULE,
              "source": "test", "raw_payload_id": raw, "data_as_of": JUNE}
             for pid, day, kind in patents],
        )  # fmt: skip
        db.execute(
            insert(UsPatentAssignee),
            [{"patent_id": pid, "assignee_sequence": n, "instrument_id": own,
              "parent_instrument_id": parent, "raw_payload_id": raw}
             for pid, n, own, parent in assignees],
        )  # fmt: skip
        db.execute(
            insert(UsPatentClass),
            [{"patent_id": pid, "scheme": scheme, "class_code": code, "sequence": n,
              "raw_payload_id": raw} for pid, scheme, code, n in classes],
        )  # fmt: skip
        for pid, other in cited:
            db.add(UsPatentCitation(patent_id=pid, cited_patent_id=other,
                                    citing_date=JUNE, raw_payload_id=raw))  # fmt: skip
        db.commit()
    engine.dispose()
    return path


DAY = date(2012, 3, 6)
NOW = "cpc_current"


def read(db: Path, moved=None):
    patents, checks = tool.load_patents(
        db, date(2008, 1, 1), date(2013, 6, 28), moved or {}
    )
    return {p.patent_id: (p.class_code, p.companies) for p in patents}, checks


def test_a_patent_is_its_smallest_sequence_class_and_only_utility_ones(tmp_path):
    db = patent_db(
        tmp_path / "a.db",
        [("P1", DAY, "utility"), ("P2", DAY, "design"), ("P3", DAY, "reissue"),
         ("P4", DAY, "utility"), ("P5", DAY, "utility"), ("P6", date(2007, 12, 31), "utility")],
        [("P1", 0, 1, None), ("P2", 0, 1, None), ("P3", 0, 1, None), ("P4", 0, None, None),
         ("P5", 0, 1, None), ("P6", 0, 1, None)],
        [("P1", NOW, "A61K", 3), ("P1", NOW, "H01L", 1), ("P1", NOW, "G06F", 2),
         ("P1", "cpc_at_issue", "B60R", 0), ("P2", NOW, "H01L", 0), ("P3", NOW, "H01L", 0),
         ("P4", NOW, "H01L", 0), ("P6", NOW, "H01L", 0),
         ("CITED", NOW, "C07D", 0)],  # a patent P1 cites: only its class is stored
        [("P1", "CITED")],
    )  # fmt: skip
    found, checks = read(db)
    assert found == {"P1": ("H01L", (1,))}
    # P5 has no class; P4 has no company
    assert checks == {"ties": 0, "null_sequence": 0, "no_class": 1}


def test_a_tie_of_the_smallest_sequence_takes_the_smaller_code_and_is_counted(tmp_path):
    db = patent_db(
        tmp_path / "a.db",
        [("P1", DAY, "utility"), ("P2", DAY, "utility"), ("P3", DAY, "utility")],
        [("P1", 0, 1, None), ("P2", 0, 1, None), ("P3", 0, 1, None)],
        [("P1", NOW, "H01L", 0), ("P1", NOW, "A61K", 0), ("P2", NOW, "H01L", None),
         ("P3", NOW, "B60R", 0), ("P3", NOW, "A61K", 1), ("P3", NOW, "H01L", 1)],
    )  # fmt: skip
    found, checks = read(db)
    assert found == {"P1": ("A61K", (1,)), "P2": ("H01L", (1,)), "P3": ("B60R", (1,))}
    assert checks == {"ties": 1, "null_sequence": 1, "no_class": 0}


def test_the_companies_of_a_patent(tmp_path):
    """第 3 點: the instrument, else the parent; once a company, once for each
    of two; a listed subsidiary's is its own."""

    db = patent_db(
        tmp_path / "a.db",
        [(f"P{n}", DAY, "utility") for n in range(1, 6)],
        [("P1", 0, None, 2), ("P2", 0, 3, None), ("P3", 0, 1, None), ("P3", 1, None, 1),
         ("P4", 0, 1, None), ("P4", 1, 2, None), ("P4", 2, None, None), ("P5", 0, 4, 1)],
        [(f"P{n}", NOW, "H01L", 0) for n in range(1, 6)],
    )  # fmt: skip
    found = {k: v[1] for k, v in read(db)[0].items()}
    assert found == {"P1": (2,), "P2": (3,), "P3": (1,), "P4": (1, 2), "P5": (4,)}
    patents, _checks = tool.load_patents(db, date(2008, 1, 1), JUNE, {})
    tech = tool.technology(patents, JUNE)
    assert {i: tech.total(i) for i in tech.counts} == {1: 2, 2: 2, 3: 1, 4: 1}
    assert tech.patents == 5  # a patent of two companies is one patent


def test_a_joined_transfers_two_ids_are_one_company_and_no_peers(tmp_path):
    db = patent_db(
        tmp_path / "a.db",
        [(f"P{n}", DAY, "utility") for n in range(1, 5)],
        [("P1", 0, 5, None), ("P2", 0, 6, None), ("P3", 0, 5, None), ("P3", 1, 6, None),
         ("P4", 0, None, 5)],
        [(f"P{n}", NOW, "H01L", 0) for n in range(1, 5)],
    )  # fmt: skip
    apart = tool.technology(tool.load_patents(db, date(2008, 1, 1), JUNE, {})[0], JUNE)
    assert apart.peers[5] == [(6, 1.0)]
    patents, _checks = tool.load_patents(db, date(2008, 1, 1), JUNE, {5: 6})
    joined = tool.technology(patents, JUNE)
    assert joined.counts == {6: {"H01L": 4}}  # P3 of both ids once
    assert joined.peers == {6: []}


# --- 第 6 點: the similarity --------------------------------------------------------------

# 1: (H01L 3, G06F 4), 2: H01L only, 3: G06F only, 4: A61K only, 5: like 1 doubled
COUNTS = {
    1: {"H01L": 3, "G06F": 4},
    2: {"H01L": 7},
    3: {"G06F": 1},
    4: {"A61K": 2},
    5: {"H01L": 6, "G06F": 8},
}


def test_the_cosine_by_hand():
    peers = tool.similarities(COUNTS)
    assert dict(peers[1]) == {2: 3 / 5, 3: 4 / 5, 5: 1.0}  # not itself
    assert dict(peers[2]) == {1: 3 / 5, 5: 3 / 5}  # 3 shares no class
    assert peers[4] == []
    for i, row in peers.items():
        assert all(dict(peers[j])[i] == t for j, t in row)


def test_the_similarity_has_no_floor():
    peers = tool.similarities({1: {"H01L": 1000, "G06F": 1}, 2: {"G06F": 1}})
    assert dict(peers[1])[2] == pytest.approx(1 / math.sqrt(1_000_001))


def test_the_main_class_is_the_most_patents_then_the_smaller_code():
    assert tool.main_class({"H01L": 2, "G06F": 3}) == "G06F"
    assert tool.main_class({"H01L": 2, "G06F": 2}) == "G06F"


# --- 第 8、9 點: the month's return and tech_ret ---------------------------------------------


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


def test_the_months_return_needs_both_month_ends():
    def ret(closes, suspended=()):
        return tool.month_return(series(1, closes, suspended), BEFORE, JUNE)

    both = {BEFORE: 10.0, date(2013, 6, 27): 50.0, JUNE: 11.0}
    assert ret(both) == pytest.approx(0.1)
    assert ret({JUNE: 11.0}) is None and ret({BEFORE: 10.0}) is None
    assert ret(both, (JUNE,)) is None and ret(both, (BEFORE,)) is None
    assert ret({BEFORE: math.nan, JUNE: 11.0}) is None
    assert ret({BEFORE: 0.0, JUNE: 11.0}) is None
    assert ret({BEFORE: 10.0, JUNE: math.nan}) is None
    assert tool.month_return(series(1, both), None, JUNE) is None


FIVE = {1: {"H01L": 3, "G06F": 4}, 2: {"H01L": 1}, 3: {"G06F": 1}, 4: {"H01L": 5},
        5: {"G06F": 2}, 6: {"H01L": 9}, 7: {"A61K": 1}, 8: {"H01L": 2}}  # fmt: skip


def test_tech_ret_by_hand():
    """TECH of 1: 0.6 with 2, 4, 6 and 8, 0.8 with 3 and 5.  8 has no month's
    return: in neither sum.  (0.6·(0.10 + 0.05 − 0.20) + 0.8·(0.30 − 0.10)) ÷
    (3·0.6 + 2·0.8) = 0.13 ÷ 3.4."""

    returns = {1: 9.0, 2: 0.10, 3: 0.30, 4: 0.05, 5: -0.10, 6: -0.20, 7: 5.0}
    found = tool.tech_ret(tech_of(FIVE), 1, returns)
    assert found.value == pytest.approx(0.13 / 3.4)
    assert (found.reason, found.peers) == (None, 5)


def test_four_peers_with_a_return_are_missing_and_five_are_valued():
    returns = {2: 0.1, 3: 0.1, 4: 0.1, 5: 0.1}
    tech = tech_of(FIVE)
    assert tool.tech_ret(tech, 1, returns) == tool.Signal(None, "few_peers", 4)
    assert tool.tech_ret(tech, 1, {**returns, 6: 0.1}).value == pytest.approx(0.1)
    assert tool.tech_ret(tech, 99, returns) == tool.Signal(None, "no_patents", 0)


# --- 第 7、10～13 點: the plan ------------------------------------------------------------------


SESSIONS = days_of(date(2013, 5, 1), date(2013, 8, 30))


def plan_ctx(counts, returns, volumes=None, statuses=None, patents=None, skip=()):
    """Bars on 2013-05-01 .. 2013-08-30: 10 to May's end, then 10·(1 + the
    return) to June's end and after; one June, 2013-06-28."""

    items = {}
    for iid, value in returns.items():
        closes = {d: 10.0 if d <= BEFORE else 10.0 * (1 + value) for d in SESSIONS}
        if iid in skip:
            closes = {d: c for d, c in closes.items() if d <= JUNE}
        items[iid] = series(iid, closes, volume=(volumes or {}).get(iid, 2_000_000.0))
    listed: dict[date, list[int]] = {}
    for iid, item in items.items():
        for day in item.dates:
            listed.setdefault(day, []).append(iid)
    marks = {i: ("TWSE" if i % 2 else "TPEx", f"ZX{i}", "") for i in items}
    panel = lib.Panel(SESSIONS, items, listed, {d: 1.0 for d in SESSIONS}, marks)
    ctx = SimpleNamespace(
        panel=panel, end=SESSIONS[-1], tech=tech_of(counts), patents=patents or [],
        groups=ms.build_context(SimpleNamespace(panel=panel), {}),
        statuses=statuses or {}, seconds=Counter(), bu1={},
        quote=lambda i, s: pr.Quote(10.0, 10.0, True),
    )  # fmt: skip
    return ctx


LISTS = ("m1_names", "bl1_names", "l4_names", "bu1_names", "bx3_names")


def plan(ctx, monkeypatch, lists=None, segment="exploration"):
    for name in LISTS:
        found = set((lists or {}).get(name, ()))
        monkeypatch.setattr(tool, name, lambda *a, found=found: found)
    return tool.plan_ce1(ctx, segment, len(SESSIONS) - 1)


def one_class(ids):
    return {i: {"H01L": 1} for i in ids}


def test_the_list_is_large_first_with_ties_by_the_hash(monkeypatch):
    """All in one class: tech_ret_i is the mean of the others' returns, so the
    lowest own return has the largest tech_ret."""

    ids = range(1, 26)
    returns = {i: 0.01 * (i // 2) for i in ids}  # pairs of equal returns
    planned = plan(plan_ctx(one_class(ids), returns), monkeypatch)
    at = SESSIONS.index(JUNE) + 1
    expected = sorted(ids, key=lambda i: (i // 2, pr.tie_break(JUNE, i)))
    assert planned.picks[at] == expected[:20]
    assert planned.subset[at] == expected
    assert sorted(planned.population[at]) == list(ids)  # both markets in one order
    assert SESSIONS[planned.dues[at]] == date(2013, 7, 31)
    total = sum(returns.values())
    first = planned.rows[0]
    assert first["tech_ret"] == pytest.approx((total - returns[expected[0]]) / 24)
    assert (first["peers"], first["patents"], first["main_class"]) == (24, 1, "H01L")
    event = planned.events[0]
    assert (event["members"], event["with_vector"], event["valued"], event["names"]) == (
        25, 25, 25, 20,
    )  # fmt: skip
    assert (event["one_patent"], event["main_classes"]) == (20, 1)


def test_the_month_starts_at_the_month_end_before_not_20_sessions_back(monkeypatch):
    """July 2013 has 23 sessions here: a jump on July 2nd is in the return
    from June 28th and before the 20th session back (July 3rd)."""

    returns = {i: 0.0 for i in range(1, 9)}
    ctx = plan_ctx(one_class(returns), returns)
    day, jump = date(2013, 7, 31), date(2013, 7, 2)
    assert SESSIONS.index(day) - SESSIONS.index(JUNE) == 23
    assert SESSIONS[SESSIONS.index(day) - 20] == date(2013, 7, 3)
    for iid, item in ctx.panel.series.items():
        for d in item.dates[item.position[jump] :]:
            item.close[item.position[d]] = 10.0 * (1 + 0.01 * iid)
    rows = [r for r in plan(ctx, monkeypatch).rows if r["signal_date"] == str(day)]
    first = next(r for r in rows if r["symbol"] == "ZX1")
    assert first["own_ret"] == pytest.approx(0.01)
    assert first["tech_ret"] == pytest.approx(sum(0.01 * i for i in range(2, 9)) / 7)


def test_a_list_without_a_next_month_end_is_held_past_the_end(monkeypatch):
    """No T after July's in the segment: due after its last session, unsold."""

    returns = {i: 0.0 for i in range(1, 9)}
    planned = plan(plan_ctx(one_class(returns), returns), monkeypatch)
    at, last = SESSIONS.index(date(2013, 7, 31)) + 1, len(SESSIONS) - 1
    assert planned.dues[at] == last + 1
    mine, _p, _s = tool.engines(
        SimpleNamespace(quote=lambda i, s: pr.Quote(10.0, 10.0, True)),
        planned,
        at,
        last,
    )
    assert mine.counts["unsold"] == 8 and all(p.sold is None for p in mine.positions)


def test_the_peers_have_no_liquidity_floor_and_later_delisted_ones_count(monkeypatch):
    """7 is illiquid, 6 delisted later (no bar after T): both are 1's peers;
    only 6 is in the population."""

    returns = {i: 0.0 for i in range(1, 6)} | {6: 0.6, 7: 0.3}
    ctx = plan_ctx(one_class(returns), returns, {7: 1000.0}, {6: "delisted"}, skip=(6,))
    planned = plan(ctx, monkeypatch)
    at = SESSIONS.index(JUNE) + 1
    assert sorted(planned.population[at]) == [1, 2, 3, 4, 5, 6]
    row = next(r for r in planned.rows if r["symbol"] == "ZX1")
    assert row["tech_ret"] == pytest.approx(0.9 / 6)
    assert planned.events[0]["gone"]["delisted"] == 1
    assert planned.events[0]["gone"]["delisted_missing"] == 0


def test_the_missing_reasons_stay_in_the_population_and_out_of_the_list(monkeypatch):
    returns = {i: 0.01 for i in range(1, 10)}
    counts = {**one_class(range(1, 8)), 8: {"A61K": 1}}  # 9 has no patents
    planned = plan(plan_ctx(counts, returns), monkeypatch)
    at, event = SESSIONS.index(JUNE) + 1, planned.events[0]
    assert (event["no_patents"], event["few_peers"], event["valued"]) == (1, 1, 7)
    assert len(planned.population[at]) == 9 and sorted(planned.picks[at]) == list(
        range(1, 8)
    )


def test_fewer_than_20_leave_cash_and_a_name_not_bought_is_not_replaced(monkeypatch):
    returns = {i: 0.001 * i for i in range(1, 26)}
    planned = plan(plan_ctx(one_class(returns), returns), monkeypatch)
    at = SESSIONS.index(JUNE) + 1
    absent, stopped, locked = planned.picks[at][:3]

    def quote(iid, s):
        if iid == absent and s == at:
            return None
        return pr.Quote(10.0, 10.0, not (iid == stopped and s == at),
                        locked_up=iid == locked and s == at)  # fmt: skip

    last = planned.dues[at]
    mine, population, _subset = tool.engines(
        SimpleNamespace(quote=quote), planned, at, last
    )
    first = [p for p in mine.positions if p.bought == at]
    assert {p.instrument_id for p in first} == set(planned.picks[at][3:])  # 17, no 21st
    assert all(p.cost == pytest.approx(1 / 20) for p in first)
    assert mine.invested[0] == pytest.approx(17 / 20, abs=0.01)
    assert all((p.due, p.sold, p.how) == (last, last, "close") for p in first)
    assert all(p.cost == pytest.approx(1 / 25) for p in population.positions)
    few = plan(
        plan_ctx(one_class(range(1, 9)), {i: 0.0 for i in range(1, 9)}), monkeypatch
    )
    mine, _p, _s = tool.engines(
        SimpleNamespace(quote=lambda i, s: pr.Quote(10.0, 10.0, True)), few, at, last
    )
    assert mine.invested[0] == pytest.approx(8 / 20, abs=0.01)


# --- the listed parts ---------------------------------------------------------------------------


def test_the_overlaps_own_return_and_spearman(monkeypatch):
    """One class, so tech_ret falls as the own return rises: Spearman −1; the
    own return's first 20 of 25 share 15 with CE1's (the other end)."""

    returns = {i: 0.001 * i for i in range(1, 26)}  # CE1's list: 1 .. 20
    lists = {"m1_names": {1, 2, 3, 4, 5, 99}, "bx3_names": range(1, 21)}
    event = plan(plan_ctx(one_class(returns), returns), monkeypatch, lists).events[0]
    assert event["overlap"] == {
        "M1": 5 / 20, "BL1": None, "L4": None, "BU1": None, "BX3": 1.0, "OWN": 15 / 20,
    }  # fmt: skip
    assert event["spearman"] == pytest.approx(-1.0) and event["spearman_n"] == 25


def test_the_same_industry_share_by_hand():
    """1: TECH 0.6 with 2 and 4 (its industry A; 4 also B), 0.8 with 3 (B) and
    5 (none), 6 without a return.  A shared one is the same industry."""

    tech = tech_of(FIVE)
    returns = {2: 0.1, 3: 0.1, 4: 0.1, 5: 0.1}
    groups = {"A": {1, 2, 4}, "B": {3, 4}}
    found = tool.industry_shares([1], tech, returns, groups)
    assert found["mean"] == pytest.approx(1.2 / 2.0)
    assert found["unknown"] == pytest.approx(0.8 / 2.8)
    assert (found["names"], found["no_industry"]) == (1, 0)
    # 3 has no industry here: apart, not in the mean
    found = tool.industry_shares([1, 3], tech, {**returns, 1: 0.0}, {"A": {1, 2, 4}})
    assert (found["mean"], found["names"], found["no_industry"]) == (1.0, 1, 1)


def test_bx3s_value_is_the_largest_of_the_names_groups(monkeypatch):
    values = {"A": 0.01, "B": 0.05, "C": None}
    monkeypatch.setattr(
        r58, "group_momentum", lambda inputs, ids, sessions, liquid: values[
            next(k for k, v in GROUPS.items() if sorted(v) == ids)]
    )  # fmt: skip
    GROUPS = {"A": set(range(1, 16)), "B": {15, *range(16, 24)}, "C": {30}}
    returns = {i: 0.0 for i in range(1, 31)}
    ctx = plan_ctx({}, returns)
    members = lib.universe(ctx.panel, JUNE, tool.MIN_LOTS)
    got = tool.bx3_names(ctx, JUNE, members, GROUPS)
    small = sorted(range(1, 15), key=lambda i: pr.tie_break(JUNE, i))
    assert got == set(range(15, 24)) | set(small[: 20 - 9])


def test_bu1_takes_the_latest_march_event_on_or_before_t(monkeypatch):
    sessions = days_of(date(2016, 1, 4), date(2017, 5, 31))
    event = sessions.index(date(2016, 3, 31))
    assert tool.bu1_event(sessions, event)[0] == event  # the same day counts
    assert tool.bu1_event(sessions, event - 1) is None
    assert tool.bu1_event(sessions, event + 200)[0] == event
    items = {i: series(i, {d: 10.0 for d in sessions}) for i in range(1, 31)}
    listed = {d: list(items) for d in sessions}
    panel = lib.Panel(sessions, items, listed, {}, {})
    ctx = SimpleNamespace(panel=panel, bu1={})
    asked = []

    def ie(ctx, iid, day, quarter):
        asked.append(day)
        return SimpleNamespace(value=None if iid > 28 else float(iid))

    monkeypatch.setattr(r55, "ie", ie)
    assert tool.bu1_names(ctx, event - 1) == set()
    assert tool.bu1_names(ctx, event + 20) == set(range(9, 29))
    assert set(asked) == {date(2016, 3, 31)} and len(asked) == 30
    tool.bu1_names(ctx, event + 40)
    assert len(asked) == 30  # one list a year


def test_bu1s_rows_of_a_joined_transfer_are_under_the_new_id():
    grants = {5: {2015: ["a"], 2014: ["b"]}, 6: {2015: ["c"]}, 7: {2015: ["d"]}}
    assert tool.joined_grants(grants, {5: 6}) == {
        6: {2015: ["a", "c"], 2014: ["b"]}, 7: {2015: ["d"]},
    }  # fmt: skip
    end, before = date(2015, 12, 31), date(2014, 12, 31)
    q4 = {5: {end: "old", before: "old"}, 6: {end: "new"}, 7: {end: "x"}}
    assert tool.joined_q4(q4, {5: 6}) == {6: {end: "new", before: "old"}, 7: {end: "x"}}


def test_a_list_has_no_names_before_its_own_start():
    ctx = SimpleNamespace(
        panel=SimpleNamespace(sessions=days_of(date(2012, 1, 2), JUNE))
    )
    day = date(2013, 1, 31)
    at = ctx.panel.sessions.index(day)
    assert tool.m1_names(ctx, at, day) == set()
    assert tool.bl1_names(ctx, at, day) == set()
    assert tool.l4_names(ctx, day, []) == set()


def test_bl1s_and_l4s_lists_are_their_first_20(monkeypatch):
    days = days_of(date(2012, 1, 2), JUNE)
    ctx = SimpleNamespace(panel=SimpleNamespace(sessions=days),
                          io=SimpleNamespace(on=lambda day: None))  # fmt: skip
    ranked = list(range(30, 0, -1))
    monkeypatch.setattr(r49, "signal_day", lambda ctx, at: None)
    monkeypatch.setattr(r49, "values_of", lambda found, table: ({}, {}))
    monkeypatch.setattr(r49, "ranked", lambda day, values: ranked)
    rows = SimpleNamespace(rows=[(i, {}, "") for i in ranked])
    monkeypatch.setattr(r11, "rank_l4", lambda ctx, spec, day, members: rows)
    assert tool.bl1_names(ctx, len(days) - 1, JUNE) == set(range(11, 31))
    assert tool.l4_names(ctx, JUNE, []) == set(range(11, 31))


def test_the_gone_kinds():
    transfers = report.Transfers(
        (report.Transfer(5, 6, "TPEx", "TWSE", "ZX6", JUNE, JUNE),)
    )
    ctx = SimpleNamespace(
        panel=SimpleNamespace(transfers=transfers),
        statuses={1: "active", 2: "delisted", 3: "transferred", 6: "active"},
    )
    assert [tool.gone_kind(ctx, i) for i in (1, 2, 3, 6)] == [
        None, "delisted", "transferred", "joined",
    ]  # fmt: skip


# --- the questions before the exploration ------------------------------------------------------


def asked(monkeypatch, valued=192, few=None, checks=None, days=None, drop=0):
    """The exploration as registered, one thing changed."""

    taiex = days_of(date(2013, 1, 1), date(2019, 12, 31))
    monkeypatch.setattr(tool, "REGISTERED_DAYS", {"exploration": tool.segment_days(
        taiex, "exploration") + (days or 0)})  # fmt: skip
    events = []
    for day in tool.segment_ends(tool.month_ends(taiex, taiex[-1]), "exploration"):
        row = tool.REGISTERED_COUNTS.get(day)
        event = {"signal_date": day.isoformat(), "valued": 100, "members": 200,
                 "registered": None}  # fmt: skip
        if row:
            named = dict(zip(tool.REGISTERED_KEYS, row))
            event.update(valued=named.pop("valued"), members=named.pop("members"))
            event["registered"] = named
        events.append(event)
    events[0]["valued"] = valued
    if few is not None:
        events[1]["valued"] = few
    return tool.questions(
        events[: len(events) - drop], "exploration", taiex, taiex, checks or {}
    )


def test_the_registered_counts_ask_nothing(monkeypatch):
    q = asked(monkeypatch)
    assert q["ask"] is False and len(q["rows"]) == 7
    assert q["rows"][0]["mine"] == q["rows"][0]["registered"]


@pytest.mark.parametrize(
    "change, key",
    [
        ({"valued": 192 + 20}, "off"),  # over 10 % of 192
        ({"valued": 192 - 20}, "off"),
        ({"few": 19}, "few"),
        ({"checks": {"both": 1}}, "data"),
        ({"checks": {"ties": 2}}, "data"),
    ],
)
def test_each_case_alone_asks(monkeypatch, change, key):
    q = asked(monkeypatch, **change)
    assert q["ask"] is True and q[key]
    assert all(
        not q[k] for k in ("off", "few", "data", "absent", "versions") if k != key
    )


def test_the_days_the_events_and_the_bounds_of_the_questions(monkeypatch):
    assert asked(monkeypatch, days=1)["ask"] is True
    q = asked(monkeypatch, drop=1)
    assert q["ask"] is True and q["events"][0][0] == 78
    assert q["sessions_differ"] == ["2019-12-31"]
    assert asked(monkeypatch, valued=192 + 19)["ask"] is False  # 9.9 %
    assert asked(monkeypatch, few=20)["ask"] is False
    assert asked(monkeypatch, checks={"no_class": 3})["ask"] is False  # listed only


def test_the_whole_tables_checks(tmp_path):
    db = patent_db(
        tmp_path / "a.db",
        [("P1", DAY, "utility"), ("P2", DAY, "design")],
        [("P1", 0, 1, 2), ("P2", 0, 1, None)],
        [("P1", NOW, "H01L", 0)],
    )
    found = tool.table_checks(db)
    assert (found["both"], found["rules"]) == (1, 0)
    assert found["available"] == [[tool.DATED_RULE, False, 2]]
    import sqlite3

    con = sqlite3.connect(db)
    con.execute("update us_patents set available_date = null where patent_id = 'P1'")
    con.commit()
    con.close()
    assert tool.table_checks(db)["rules"] == 1
