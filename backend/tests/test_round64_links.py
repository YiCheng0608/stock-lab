"""tools/research/round64_research.py: CH1's holdings by hand (#1791).

docs/spec/evidence.md 第六十四輪：CH1, points 2～8 and 11, and 第六十四輪實作釋義:
the investee tables read, the names, the 20 %, the related companies and
``group_ret`` (made-up values and fictional names, the expected numbers worked
out in the test).  The list is in test_round64_plan.py, the runs in
test_round64_runs.py, the hash in test_round64_definitions.py.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import inspect
import json
import math
import shutil
import sys
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import Base, Instrument, XbrlInvestee
from worker import patent_gazette as gz

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def one_source(monkeypatch):
    """``inspect.getsource`` once a function: a hash reads some 400 of them,
    and a replaced one is another function."""

    monkeypatch.setattr(inspect, "getsource", functools.cache(inspect.getsource))


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tool = _tool("round64_research")
Q13, Q14, Q15, Q16 = (date(y, 12, 31) for y in (2013, 2014, 2015, 2016))
UP14, UP15 = date(2014, 4, 1), date(2015, 4, 1)
T = date(2015, 4, 30)


def full(i: int) -> str:
    return f"虛構{i}號股份有限公司"


def entry(name, symbol, first=None, last=None, relation="self"):
    return gz.NameEntry(name, symbol, first, last, "exact", relation, "xbrl")


ENTRIES = [entry(full(i), f"ZX{i}") for i in range(1, 10)]


# --- 第 4 點: the names ----------------------------------------------------------------


def test_a_name_is_the_whole_normalized_name():
    names = tool.Names([entry("台灣虛構股份有限公司", "ZX1")])
    assert names.match("臺灣虛構 股份有限公司", T) == ({"ZX1"}, False)
    assert names.match("台灣虛構（股）公司", T) == ({"ZX1"}, False)
    for other in (
        "台灣虛構",
        "台灣虛構股份有限公司台中廠",
        "虛構股份有限公司",
        "",
        None,
    ):
        assert names.match(other, T) == (set(), False), other


def test_the_second_try_adds_the_share_limited_to_company_only():
    names = tool.Names([entry(full(1), "ZX1")])
    assert names.match("虛構1號公司", T) == ({"ZX1"}, True)
    assert names.match("虛構1號有限公司", T) == (set(), False)
    assert tool.full_name("虛構") is None
    # the whole name first: the second try is not made when it is found
    both = tool.Names([entry("虛構1號公司", "ZX2"), entry(full(1), "ZX1")])
    assert both.match("虛構1號公司", T) == ({"ZX2"}, False)
    # found for two: not tried again
    two = tool.Names([entry("虛構1號公司", "ZX2"), entry("虛構1號公司", "ZX3"),
                      entry(full(1), "ZX1")])  # fmt: skip
    assert two.match("虛構1號公司", T) == ({"ZX2", "ZX3"}, False)


def test_a_name_counts_on_the_days_it_covers_and_a_subsidiarys_never():
    names = tool.Names(
        [entry(full(1), "ZX1", Q14, Q15), entry(full(2), "ZX2", relation="subsidiary")]
    )
    assert [bool(names.match(full(1), d)[0]) for d in (Q13, Q14, Q15, Q16)] == [
        False, True, True, False,
    ]  # fmt: skip
    assert names.match(full(2), Q14) == (set(), False)


def map_file(path: Path, generated="2026-12-13T07:54:00.689560") -> bytes:
    body = {"generated_at": generated, "entries": [e.to_json() for e in ENTRIES]}
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    return path.read_bytes()


def test_another_name_map_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "name_map.json"
    assert "does not exist" in tool.name_map_problems(path)[0]
    content = map_file(path)
    (problem,) = tool.name_map_problems(path)
    assert tool.NAME_MAP_SHA256 in problem and "--name-map" in problem
    monkeypatch.setattr(tool, "NAME_MAP_SHA256", hashlib.sha256(content).hexdigest())
    assert tool.name_map_problems(path) == []
    assert tool.read_name_map(path) == ENTRIES
    content = map_file(path, "2026-12-14T00:00:00")
    monkeypatch.setattr(tool, "NAME_MAP_SHA256", hashlib.sha256(content).hexdigest())
    assert "2026-12-14" in tool.name_map_problems(path)[0]


def test_a_symbol_of_two_companies_is_the_one_with_bars_on_the_period_end():
    """Q2: a symbol given to another company; a joined transfer's old id is
    not among them."""

    stocks = {1: "ZX1", 2: "ZX1", 3: "ZX3", 4: "ZX4", 5: "ZX4"}
    spans = {1: (date(2007, 1, 2), date(2014, 6, 30)),
             2: (date(2015, 9, 1), date(2019, 12, 31))}  # fmt: skip
    owners = tool.symbol_owners(stocks, {4: 5}, spans)
    on = [tool.owner_on(owners, "ZX1", d) for d in (Q13, Q14, date(2015, 3, 31), Q15)]
    assert on == [1, 1, 2, 2]  # Q14: 184 days after 1's last, 244 before 2's first
    assert tool.owner_on(owners, "ZX3", Q14) == 3  # no bar: still the only one
    assert owners["ZX4"] == [(5, None, None)]
    assert tool.owner_on(owners, "ZX9", Q14) is None


# --- 第 2、3、5 點: the tables ------------------------------------------------------------


def filing(rows, company=1, period=Q14, entries=ENTRIES, owners=None, code="ci"):
    """``rows``: (investee name, ownership[, table_kind])."""

    lines = [
        (code, row[2] if len(row) > 2 else "general", n, row[0], row[1])
        for n, row in enumerate(rows, 1)
    ]
    if owners is None:
        owners = {f"ZX{i}": [(i, None, None)] for i in range(1, 10)}
    return tool.filing_of(
        company, f"ZX{company}", period, UP15, lines, tool.Names(entries), owners
    )


def test_the_rows_of_one_investee_are_summed_and_a_null_is_not_0():
    found, checks = filing(
        [(full(2), 0.12), (full(3), 0.5), (full(2), 0.09), (full(2), None),
         (full(4), None), ("海外虛構", 1.0)]
    )  # fmt: skip
    assert found.holdings == {2: 0.21, 3: 0.5}  # 4: NULL only, no relation
    assert (checks["matched"], checks["pairs"], checks["null"]) == (5, 3, 2)


@pytest.mark.parametrize(
    "parts, related",
    [((0.2,), True), ((0.018, 0.182), True), ((0.1, 0.1), True), ((0.1999,), False),
     ((0.1, 0.0999), False), ((0.1999996,), True), ((0.1999994,), False), ((0.0,), False)],
)  # fmt: skip
def test_exactly_20_percent_is_a_relation(parts, related):
    """0.018 + 0.182 is under 0.2 as binary fractions: rounded first."""

    found, checks = filing([(full(2), p) for p in parts])
    links = tool.link({1: found})
    assert links.related(1) == ((2,) if related else ())
    assert checks["rounded"] == int((math.fsum(parts) >= 0.2) != related)
    if parts == (0.018, 0.182):
        assert math.fsum(parts) < 0.2 and checks["rounded"] == 1


def test_two_companies_of_a_name_and_the_filer_itself_do_not_count():
    entries = [*ENTRIES, entry(full(2), "ZX3")]
    found, checks = filing(
        [(full(2), 0.9), (full(1), 0.8), (full(4), 0.3), ("虛構5號公司", 0.4)],
        entries=entries,
    )
    assert found.holdings == {4: 0.3, 5: 0.4}
    assert (checks["ambiguous"], checks["to_self"], checks["longer"]) == (1, 1, 1)


def test_the_financial_formats_are_not_used_and_mim_is():
    for code in ("bd", "basi", "fh", "ins"):
        found, checks = filing([(full(2), 0.9)], code=code)
        assert found.financial and found.holdings == {} and checks["financial"] == 1
        assert checks["matched"] == 0
    for code in ("ci", "mim"):
        assert filing([(full(2), 0.9)], code=code)[0].holdings == {2: 0.9}, code


def test_the_checks_of_the_rows():
    rows = [(full(2), 0.9), (full(2), 0.8), (full(3), 1.2), (full(4), -0.1),
            (full(5), 0.3, "bank")]  # fmt: skip
    checks = filing(rows)[1]
    assert (checks["over_pair"], checks["over_row"], checks["negative"]) == (2, 1, 1)
    assert checks["bank"] == 1


def test_a_symbol_of_two_companies_goes_to_the_one_of_the_period():
    owners = {"ZX1": [(1, None, None)],
              "ZX2": [(2, date(2007, 1, 2), date(2014, 3, 31)),
                      (12, date(2014, 9, 1), date(2019, 1, 2))]}  # fmt: skip
    for period, target in ((Q13, 2), (Q14, 12)):
        found, checks = filing([(full(2), 0.5)], period=period, owners=owners)
        assert found.holdings == {target: 0.5} and checks["shared_pairs"] == 1


@pytest.fixture(scope="module")
def schema(tmp_path_factory) -> Path:
    """One empty DB, copied for each test: the whole schema takes seconds."""

    path = tmp_path_factory.mktemp("schema") / "empty.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return path


@pytest.fixture
def investee_db(schema, tmp_path):
    return functools.partial(fill, Path(shutil.copy(schema, tmp_path / "a.db")))


def fill(path: Path, rows, stocks=range(1, 10), symbols=None) -> Path:
    """``rows``: (instrument, period_end, announcement, name, ownership, **)."""

    engine = create_engine(f"sqlite:///{path}")
    order: Counter = Counter()
    body = []
    for iid, period, announced, name, owned, *more in rows:
        extra = more[0] if more else {}
        order[(iid, period)] += 1
        body.append(
            {"instrument_id": iid, "period_end": period, "fiscal_period": "Q4",
             "announcement_date": announced, "announcement_basis": "filing_upload",
             "report_kind": "cr", "industry_code": "ci", "source": "test",
             "data_as_of": period,
             "collected_at": datetime(2026, 12, 12), "table_kind": "general",
             "row_order": order[(iid, period)], "investee_name": name,
             "ownership": owned, "raw_payload_id": 1, **extra}
        )  # fmt: skip
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [{"id": i, "exchange": "TWSE" if i < 10 else "TPEx",
              "symbol": (symbols or {}).get(i, f"ZX{i}"), "name": f"虛構{i}號",
              "instrument_type": "stock", "status": "active"} for i in stocks],
        )  # fmt: skip
        for row in body:
            db.execute(insert(XbrlInvestee), [row])
        db.commit()
    engine.dispose()
    return path


def read(db: Path, end=date(2019, 12, 31), moved=None, spans=None):
    return tool.load_filings(db, end, tool.Names(ENTRIES), moved or {}, spans or {})


def on(filings, company, day):
    found = tool.filing_on(filings.get(company, []), day)
    return None if found is None else (found.period, found.holdings)


def test_the_latest_table_announced_by_t(investee_db):
    db = investee_db(
        [(1, Q13, UP14, full(2), 0.5), (1, Q14, UP15, full(3), 0.6)],
    )
    filings, checks = read(db)
    assert on(filings, 1, date(2014, 3, 31)) is None
    assert on(filings, 1, UP14) == (Q13, {2: 0.5})
    assert on(filings, 1, date(2015, 3, 31)) == (Q13, {2: 0.5})  # not announced yet
    assert on(filings, 1, UP15) == (Q14, {3: 0.6})
    assert checks["tables"] == 2 and not any(checks[k] for k in tool.ASKED_CHECKS)


def test_two_announcements_of_one_period_take_the_later(investee_db):
    late = date(2015, 6, 10)
    db = investee_db(
        [(1, Q13, UP14, full(2), 0.5), (1, Q14, UP15, full(3), 0.6),
         (1, Q14, late, full(4), 0.7)],
    )  # fmt: skip
    filings, checks = read(db)
    assert on(filings, 1, date(2015, 6, 9)) == (Q13, {2: 0.5})
    assert on(filings, 1, late) == (Q14, {3: 0.6, 4: 0.7})
    assert checks["dates"] == 1
    # the later one after the segment's end: the period is not known in it
    filings, _checks = read(db, end=date(2015, 5, 29))
    assert on(filings, 1, date(2015, 5, 29)) == (Q13, {2: 0.5})


def test_a_table_is_used_for_two_calendar_years(investee_db):
    db = investee_db([(1, Q13, UP14, full(2), 0.5)])
    filings, _checks = read(db)
    assert on(filings, 1, date(2015, 12, 31)) == (Q13, {2: 0.5})
    assert on(filings, 1, date(2016, 1, 4)) is None  # 2016 - 2013 = 3

    ctx = SimpleNamespace(filings=filings, links=None)
    links, ages = tool.links_on(ctx, date(2015, 12, 31))
    assert ages == {2: 1} and links.related(1) == (2,)


def test_a_financial_format_does_not_fall_back_to_the_table_before(investee_db):
    """Q3: the format of the period, not the company's of another year."""

    db = investee_db(
        [(1, Q13, UP14, full(2), 0.5), (1, Q14, UP15, full(2), 0.5, {"industry_code": "fh"}),
         (3, Q13, UP14, full(4), 0.5, {"industry_code": "bd"}), (3, Q14, UP15, full(4), 0.5),
         (5, Q14, UP15, full(1), 0.5)],
    )  # fmt: skip
    filings, checks = read(db)
    assert on(filings, 1, date(2015, 3, 31)) == (Q13, {2: 0.5})
    assert on(filings, 1, T) == (Q14, {})
    assert on(filings, 3, date(2015, 3, 31)) == (Q13, {})
    assert on(filings, 3, T) == (Q14, {4: 0.5})
    assert on(filings, 5, T) == (Q14, {1: 0.5})  # the financial 1 as an investee
    assert checks["financial"] == 2 and checks["mixed"] == 0
    links, ages = tool.links_on(SimpleNamespace(filings=filings, links=None), T)
    assert ages == {1: 2}  # 1's is not used
    assert links.related(2) == ()


def test_a_table_of_two_formats_is_a_financials_when_one_row_is(investee_db):
    db = investee_db(
        [(1, Q14, UP15, full(2), 0.5), (1, Q14, UP15, full(3), 0.5, {"industry_code": "ins"})],
    )  # fmt: skip
    filings, checks = read(db)
    assert on(filings, 1, T) == (Q14, {}) and checks["mixed"] == 1


def test_only_the_fourth_quarters_tables_are_read(investee_db):
    db = investee_db(
        [(1, Q14, UP15, full(2), 0.1), (1, Q14, UP15, full(2), 0.1, {"fiscal_period": "Q2"})],
    )  # fmt: skip
    filings, checks = read(db)
    assert on(filings, 1, T) == (Q14, {2: 0.1}) and checks["not_q4"] == 1


def test_nothing_announced_after_the_segments_end_is_read(investee_db):
    db = investee_db(
        [(1, Q13, UP14, full(2), 0.5), (1, Q14, UP15, full(3), 2.0)],
    )
    filings, checks = read(db, end=date(2014, 12, 31))
    assert [f.period for f in filings[1]] == [Q13] and checks["over_row"] == 0


# --- 第 11 點 and Q1: a joined transfer ----------------------------------------------------

OLD, NEW = 11, 2  # TPEx to TWSE, one symbol
PAIR = {"stocks": (1, NEW, 3, OLD), "symbols": {OLD: f"ZX{NEW}"}}


def test_both_ids_filing_10_percent_is_not_20(investee_db):
    rows = [(i, Q14, UP15, full(3), 0.1) for i in (OLD, NEW)]
    filings, checks = read(investee_db(rows, **PAIR), moved={OLD: NEW})
    assert list(filings) == [NEW]
    assert on(filings, NEW, T) == (Q14, {3: 0.1})
    assert (checks["twins"], checks["twins_differ"], checks["tables"]) == (1, 0, 1)
    assert tool.link({NEW: filings[NEW][0]}).related(NEW) == ()


def test_a_period_only_the_old_id_filed_is_the_new_ids(investee_db):
    rows = [(OLD, Q13, UP14, full(3), 0.3), (NEW, Q14, UP15, full(3), 0.4)]
    filings, checks = read(investee_db(rows, **PAIR), moved={OLD: NEW})
    assert on(filings, NEW, UP14) == (Q13, {3: 0.3})
    assert on(filings, NEW, T) == (Q14, {3: 0.4}) and checks["twins"] == 0


def test_two_different_tables_keep_the_new_ids_and_the_later_day(investee_db):
    late = date(2015, 4, 10)
    rows = [(OLD, Q14, late, full(3), 0.3), (OLD, Q14, late, full(1), 0.3),
            (NEW, Q14, UP15, full(3), 0.4)]  # fmt: skip
    filings, checks = read(investee_db(rows, **PAIR), moved={OLD: NEW})
    assert on(filings, NEW, date(2015, 4, 9)) is None
    assert on(filings, NEW, late) == (Q14, {3: 0.4})  # not row by row
    assert (checks["twins_differ"], checks["dates"]) == (1, 1)


def test_the_two_ids_of_a_transfer_are_not_related(investee_db):
    """Held by 1 under one name, and one that names itself."""

    rows = [(1, Q14, UP15, full(NEW), 0.5), (OLD, Q14, UP15, full(NEW), 0.9)]
    db = investee_db(rows, **PAIR)
    filings, checks = read(db, moved={OLD: NEW})
    links, _ages = tool.links_on(SimpleNamespace(filings=filings, links=None), T)
    assert links.related(1) == (NEW,) and links.related(NEW) == (1,)
    assert OLD not in links.group and checks["to_self"] == 1
    # not joined: the filer's own symbol is still itself
    filings, checks = read(db)
    assert filings[OLD][0].holdings == {} and checks["to_self"] == 1
    assert checks["shared_symbols"] == 1


# --- 第 6 點: the related ------------------------------------------------------------------


def links_of(**tables):
    """a1={2: 0.5}: 1's table."""

    return tool.link(
        {int(k[1:]): tool.Filing(Q14, UP15, False, v) for k, v in tables.items()}
    )


def test_parents_children_and_siblings_in_one_set_without_itself():
    """1 holds 2, 3, 4; 5 holds 3 and 6; 2 holds 7."""

    links = links_of(a1={2: 0.5, 3: 0.3, 4: 0.19}, a5={3: 0.4, 6: 1.0}, a2={7: 0.6})
    assert links.related(1) == (2, 3)  # 4 under 20 %; 7 is 2's: no second layer
    assert links.related(2) == (1, 3, 7)
    assert links.related(3) == (1, 2, 5, 6)  # both parents' children
    assert links.related(7) == (2,)  # not 1
    assert links.related(5) == (3, 6)  # 1 only holds the same 3
    assert links.related(4) == () and links.related(99) == ()


def test_a_parent_that_is_a_sibling_too_counts_once():
    """9 holds 1 and 2, 1 holds 2: 1 is 2's parent and its sibling."""

    links = links_of(a9={1: 0.5, 2: 0.3}, a1={2: 0.4})
    assert links.related(2) == (1, 9)
    found = tool.group_ret(links, 2, {1: 0.3, 9: 0.1})
    assert found.value == pytest.approx(0.2) and found.related == (1, 9)


def test_a_group_is_connected_through_a_company_in_either_direction():
    links = links_of(a1={2: 0.5}, a3={2: 0.5}, a4={5: 0.9})
    assert links.group == {1: 1, 2: 1, 3: 1, 4: 4, 5: 4}
    chain = links_of(a8={9: 0.5}, a1={9: 0.5}, a9={3: 0.2})
    assert set(chain.group.values()) == {1}


def test_the_links_are_made_once_for_the_months_of_the_same_tables(monkeypatch):
    filings = {1: [tool.Filing(Q13, UP14, False, {2: 0.5}),
                   tool.Filing(Q14, UP15, False, {3: 0.5})]}  # fmt: skip
    ctx = SimpleNamespace(filings=filings, links=None)
    first = tool.links_on(ctx, date(2014, 4, 30))[0]
    assert tool.links_on(ctx, date(2015, 3, 31))[0] is first
    second = tool.links_on(ctx, T)[0]
    assert second is not first and second.related(1) == (3,)


# --- 第 8 點: group_ret ---------------------------------------------------------------------


def test_group_ret_by_hand():
    """3's related: 1, 2, 5, 6; 5 has no month's return: not in the mean nor
    its count.  (0.10 − 0.04 + 0.03) ÷ 3."""

    links = links_of(a1={2: 0.9, 3: 0.3}, a5={3: 0.4, 6: 0.2})
    found = tool.group_ret(links, 3, {1: 0.10, 2: -0.04, 3: 9.0, 6: 0.03})
    assert found.value == pytest.approx(0.03) and found.related == (1, 2, 6)
    assert tool.group_ret(links, 3, {2: -0.04}).value == pytest.approx(-0.04)  # one
    assert tool.group_ret(links, 3, {3: 9.0}) == tool.Signal(None, "no_return")
    assert tool.group_ret(links, 99, {1: 0.1}) == tool.Signal(None, "no_related")


def test_a_parent_without_a_return_still_makes_its_children_siblings():
    """Q4: 1 delisted before T, its table still used."""

    links = links_of(a1={2: 0.9, 3: 0.3})
    found = tool.group_ret(links, 2, {2: 0.5, 3: 0.07})
    assert (found.value, found.related) == (0.07, (3,))
