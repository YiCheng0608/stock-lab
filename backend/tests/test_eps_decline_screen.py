"""#2035: the eighth cheap screen (tools/research/eps_decline_screen.py)."""

from __future__ import annotations

import ast
import csv
import inspect
import json
import os
import random
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import get_origin

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import asset_growth_screen as ag  # noqa: E402
import block_lone_screen as bl  # noqa: E402
import eps_decline_screen as tool  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import feature_evidence as features  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as gs  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import revenue_f2_screen as rf  # noqa: E402
import round10_research as r10  # noqa: E402
import round59_research as r59  # noqa: E402
import strategy_stack as ss  # noqa: E402

SCREENS_BEFORE = {
    fs: "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166",
    es: "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710",
    bl: "324242139f94f0ddd1de9faf6516c282bd5317a6a9370f03071039325dd1fa82",
    gs: "cfc0a6db7c352e580992284e110a584fc1936fdc7d5770313a8b4acced419bc0",
    ag: "30e11165d3e7256dd6d420be6285c9afe5951ddea52ac8a18a4474ba219fbab6",
    rf: "71b68496d5e833f27f7979f9f4481983bc7982f3925d7767afae1bbbb74e347e",
    r10: "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9",  # as #944 ran
}
DEFINITIONS_SHA256 = "ecf780dfca34f4417e2bc268143c750244a600080d8762b9cb22952eac844206"
LINK = "https://github.com/YiCheng0608/stock-lab/issues/2035#issuecomment-1"
RANKED = list(range(1, 26))  # a list's ranks 1 to 25
T = date(2016, 6, 15)
EVE = T - timedelta(days=1)  # the name's bar before T
Q1, Q2 = date(2016, 3, 31), date(2016, 6, 30)


# --- the signal ------------------------------------------------------------------------


def series(*quarters, day=T, closes=(50.0, 99.0), scale=1.0):
    """(market, item); ``quarters``: (announced, quarter's end, the year's EPS so far);
    ``closes``: unadjusted, of the bar before T and of T."""

    dates = [day - timedelta(days=1), day]
    item = SimpleNamespace(
        instrument_id=1,
        dates=dates,
        close=[c * scale for c in closes],
        scale=[scale] * 2,
        position={d: at for at, d in enumerate(dates)},
        quarters=sorted(quarters, key=lambda row: row[0]),
        revenues=[],
    )
    return SimpleNamespace(raw={1: (None, None, list(closes), None)}), item


def asked(made, at=1):
    return tool.signal(*made, at)


def first_quarter(now=1.0, before=2.0, announced=EVE):
    return [(date(2015, 5, 15), date(2015, 3, 31), before), (announced, Q1, now)]


def test_the_condition_is_the_registered_one():
    assert r59.HYPOTHESES["BZ1"]["factors"][1] == "eps_growth_yield_raw"
    assert lib.QUARTER_STALE_DAYS == 200 and tool.SWAP == 5 and tool.SIGN == -1
    assert tool.BASES == {"EPSH": "H2", "EPSF": "F2"}
    assert asked(series(*first_quarter())) == pytest.approx((1.0 - 2.0) / 50.0)


def test_a_quarter_announced_on_t_is_not_read():
    older = [
        (date(2014, 11, 14), date(2014, 9, 30), 3.0),
        (date(2015, 3, 31), date(2014, 12, 31), 4.0),
        (date(2015, 11, 14), date(2015, 9, 30), 6.0),
        (date(2016, 3, 31), date(2015, 12, 31), 6.5),
    ]
    with_eve = asked(series(*older, *first_quarter()))
    with_t = asked(series(*older, *first_quarter(announced=T)))
    assert with_eve == pytest.approx(-1.0 / 50)
    assert with_t == pytest.approx((0.5 - 1.0) / 50)  # the year's last quarter


@pytest.mark.parametrize(("days", "known"), [(200, True), (201, False)])
def test_a_quarter_more_than_200_days_back_has_no_value(days, known):
    day = Q1 + timedelta(days=days + 1)  # the bar before is ``days`` after
    made = series(*first_quarter(announced=date(2016, 5, 15)), day=day)
    assert (asked(made) is not None) == known


def second_quarter(*without):
    rows = {
        "q1 before": (date(2015, 5, 15), date(2015, 3, 31), 1.0),
        "q2 before": (date(2015, 8, 14), date(2015, 6, 30), 3.0),
        "q1": (date(2016, 5, 15), Q1, 1.5),
        "q2": (date(2016, 8, 14), Q2, 2.0),
    }
    return series(*(v for k, v in rows.items() if k not in without), day=date(2016, 9, 1))  # fmt: skip


def test_a_quarters_own_eps_is_the_difference_of_the_years():
    assert asked(second_quarter()) == pytest.approx((0.5 - 2.0) / 50)


@pytest.mark.parametrize("without", ["q2 before", "q1 before", "q1"])
def test_without_a_year_before_or_the_quarter_before_there_is_no_value(without):
    assert asked(second_quarter(without)) is None


@pytest.mark.parametrize("close", [0.0, float("nan"), -1.0])
def test_without_a_close_there_is_no_value(close):
    assert asked(series(*first_quarter(), closes=(close, 99.0))) is None


def test_without_a_bar_before_or_a_raw_price_there_is_no_value():
    market, item = series(*first_quarter())
    assert tool.signal(market, item, 0) is None
    market.raw.clear()
    assert tool.signal(market, item, 1) is None


def test_a_later_action_does_not_move_the_value():
    """The adjusted close of a name with an action after T is another; the order of the
    list may not know it."""

    plain = asked(series(*first_quarter()))
    assert asked(series(*first_quarter(), scale=0.5)) == plain
    _, item = series(*first_quarter(), scale=0.5)
    assert item.close[0] == 25.0  # what the other denominator would be


# --- the lists ------------------------------------------------------------------------


def one_day(code, values, day=T, at=0) -> tool.Day:
    """A missing name has no value."""

    one = tool.Day(at, day, list(RANKED), sectors=dict.fromkeys(RANKED, "14"))
    one.values = {n: values.get(n) for n in RANKED[:20]}
    tool.leave_out(code, one)
    return one


@pytest.mark.parametrize("code", tool.CODES)
def test_the_five_lowest_leave_and_the_next_ranks_come_in_as_they_are(code):
    made = one_day(code, {n: n / 100 for n in RANKED if n != 1} | {20: -0.9}).made[code]
    assert made.out == (2, 3, 4, 5, 20)  # 1 has no value and stays
    assert made.into == (21, 22, 23, 24, 25)
    assert len(made.names) == 20 and made.source[25][1] == 25


def test_a_tie_goes_by_the_lists_own_order():
    one = tool.Day(0, T, [9, 3, 7, *(n for n in RANKED if n not in (9, 3, 7))])
    one.values = dict.fromkeys(one.ranked[:20], 0.01)
    tool.leave_out("EPSH", one)
    assert set(one.made["EPSH"].out) == set(one.ranked[:5])


def test_the_last_bit_of_a_difference_is_a_tie():
    """0.3 − 0.1 is not 0.2: a quarter's own EPS is such a difference."""

    assert 0.3 - 0.1 != 0.2
    assert asked(series(*first_quarter(now=0.3 - 0.1, before=0.2))) == 0


@pytest.mark.parametrize("code", tool.CODES)
def test_a_day_with_fewer_than_five_values_loses_only_those(code):
    made = one_day(code, {3: 0.5, 9: 0.2}).made[code]
    assert made.out == (3, 9) and made.into == (21, 22) and len(made.names) == 20
    assert one_day(code, {}).made[code].out == ()


def days_of(code, count, seed=3) -> list[tool.Day]:
    rng, days = random.Random(f"{code}{seed}"), []
    for at in range(count):
        values = {n: rng.gauss(0.0, 0.02) for n in RANKED if n not in (5, 6)}
        days.append(one_day(code, values, date(2015, 1, 1) + timedelta(days=3 * at), at))  # fmt: skip
        days[-1].revenue_out = tuple(sorted(rng.sample(RANKED[:20], 5)))
    days.append(
        one_day(code, {1: 0.3, 2: 0.1}, date(2019, 1, 2), count)
    )  # fewer than five
    return days


@pytest.mark.parametrize("code", tool.CODES)
@pytest.mark.parametrize("kind", fs.KINDS)
def test_both_twins_take_as_many_out_of_those_with_a_value(code, kind):
    days = days_of(code, 40)
    for seed in range(5):
        scores = fs.Scores(code, kind, seed)
        assert scores.key == f"2004:{code}:{kind}:{seed}"
        for d in days:
            pool = es.pool_of(code, d)
            assert pool == [n for n in RANKED[:20] if d.values[n] is not None]
            gone = es.drawn(pool, len(d.made[code].out), scores.on(d.day))
            assert len(set(gone)) == len(d.made[code].out) and set(gone) <= set(pool)


def test_both_lists_are_ranked_again_and_must_be_the_stored_ones(monkeypatch, tmp_path):
    """``build`` from the rankers: 25 ranks, the bar before T, each stored 20, REV."""

    db = tmp_path / "r.db"
    con = sqlite3.connect(db)
    con.execute("create table instruments (id, industry)")
    con.executemany("insert into instruments values (?, ?)", [(n, "28") for n in range(1, 41)])  # fmt: skip
    con.commit()
    con.close()
    raw, items = {}, {}
    for n in range(1, 41):
        _, item = series(*first_quarter(now=n / 10))
        item.instrument_id = n
        # revenue grows the other way: the highest numbers have the lowest
        item.revenues = [(EVE, date(2016, 5, 1), 200.0 - n, 100.0)]
        raw[n], items[n] = (None, None, [50.0, 99.0], None), item
    panel = SimpleNamespace(sessions=[EVE, T], symbols={}, series=items)
    market = SimpleNamespace(panel=panel, raw=raw)
    base = SimpleNamespace(market=market)
    ctx = SimpleNamespace(panel=panel, market=market, base=base)
    h2, f2 = list(range(1, 31)), list(range(40, 10, -1))
    stored = {"H2": {T: h2[:20]}, "F2": {T: f2[:20]}}
    monkeypatch.setattr(fs, "stored_lists", lambda *_args: stored)
    monkeypatch.setattr(fs, "window", lambda _sessions: (1, 1))
    monkeypatch.setattr(lib, "universe", lambda *_args: "members")
    monkeypatch.setattr(
        lib, "connect_read_only", lambda path: sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    )  # fmt: skip

    def rank_h2(mine, spec, day, members):
        assert mine is base and spec is er.HYPOTHESES["X2"]
        assert (day, members) == (T, "members")
        return [(n, {}, "") for n in h2], {}

    def rank_f2(mine, spec, day, members):
        assert mine is ctx and spec is r10.HYPOTHESES["F2"]
        return r10.Ranked([(n, {}, "") for n in f2])

    monkeypatch.setattr(er, "_rank", rank_h2)
    monkeypatch.setattr(r10, "rank_f2", rank_f2)
    days = tool.build(ctx, db, tmp_path)
    (one,), (two,) = days["EPSH"], days["EPSF"]
    assert one.ranked == h2[:25] and one.made["EPSH"].out == (1, 2, 3, 4, 5)
    assert one.made["EPSH"].into == (21, 22, 23, 24, 25)
    assert set(two.made["EPSF"].out) == {21, 22, 23, 24, 25}
    assert two.made["EPSF"].into == (20, 19, 18, 17, 16)
    assert set(one.revenue_out) == {16, 17, 18, 19, 20}
    assert set(two.revenue_out) == {36, 37, 38, 39, 40}
    assert one.sectors[25] == "28"
    for base_name in ("H2", "F2"):
        kept = stored[base_name][T]
        stored[base_name][T] = [kept[1], kept[0], *kept[2:]]
        with pytest.raises(tool.ScreenError, match=f"{base_name}'s list"):
            tool.build(ctx, db, tmp_path)
        stored[base_name][T] = kept


# --- the inventory and the gate ---------------------------------------------------------


def test_the_counts(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 20)
    days = {code: days_of(code, 60) for code in tool.CODES}
    found = tool.inventory(days)
    for code, mine in found.items():
        assert mine["out"] == 5 * 60 + 2 and mine["missing"] == 2 * 60 + 18
        assert mine["dates_under_5_out"] == 1 and mine["dates_under_20"] == 0
        assert mine["dates_tied_at_the_line"] == 0 and mine["discount"] >= 1
        assert mine["sectors"]["out"] == {"14": 1.0} and mine["sectors"]["heavy"] == []
        both = sum(n in d.revenue_out for d in days[code] for n in d.made[code].out)
        assert mine["out_by_revenue_too"] == both > 0
        sure = mine["visible"]
        assert sure["to_pass_a_name_out"] < sure["four_in_five_a_name_out"]


def test_an_industry_heavier_among_those_out_is_named(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 2)
    days = days_of("EPSH", 10)
    for d in days:
        d.sectors.update(dict.fromkeys(d.made["EPSH"].out, "17"))
    assert tool.counted("EPSH", days)["sectors"]["heavy"] == ["17"]


def test_another_count_stops_the_run():
    good = {
        code: {
            "signal_dates": 1262, "out": 6310, "missing": tool.APPROVED_MISSING[code],
            "out_by_revenue_too": tool.APPROVED_REV[code], "dates_under_5_out": 0,
            "dates_under_20": 0, "discount": tool.DISCOUNT[code],
        }
        for code in tool.CODES
    }  # fmt: skip
    assert tool.stopped_by(good) == []
    for code in tool.CODES:
        for key in good[code]:
            other = {**good, code: {**good[code], key: -9}}
            (problem,) = tool.stopped_by(other)
            assert problem.startswith(code)


# --- both lists again ------------------------------------------------------------------------


def test_both_lists_are_reconciled_and_either_stops(monkeypatch, tmp_path):
    ctx = SimpleNamespace(base="h2's context")
    asked_for = []

    def same(name):
        def run(mine, *_args):
            asked_for.append((name, mine))
            return {"days": 1}

        return run

    def differs(*_args):
        raise fs.ScreenError("not the stored one")

    monkeypatch.setattr(fs, "same_as_864", same("H2"))
    monkeypatch.setattr(rf, "same_as_944", same("F2"))
    assert set(tool.reconciled(ctx, None, None, tmp_path)) == {"H2", "F2"}
    assert asked_for == [("H2", "h2's context"), ("F2", ctx)]
    for module, name in ((fs, "same_as_864"), (rf, "same_as_944")):
        with monkeypatch.context() as patch:
            patch.setattr(module, name, differs)
            with pytest.raises(tool.ScreenError):
                tool.reconciled(ctx, None, None, tmp_path)


def test_a_list_that_is_not_the_stored_one_reads_no_return(monkeypatch, tmp_path):
    """``run``: the reconciliation comes before any new list."""

    monkeypatch.setattr(tool, "load", lambda *_args: None)

    def differs(*_args):
        raise tool.ScreenError("H2 is not #864's")

    def never(*_args):
        raise AssertionError("a new list was made")

    monkeypatch.setattr(tool, "reconciled", differs)
    monkeypatch.setattr(tool, "build", never)
    monkeypatch.setattr(tool, "measured", never)
    with pytest.raises(tool.ScreenError, match="#864"):
        tool.run(tmp_path, tmp_path, tmp_path / "out", tmp_path / "freeze.json")


# --- the words -------------------------------------------------------------------------------


def gap_of(mean, main, wide):
    both = {"main": main, "wide": wide}
    return {"mean": mean, "interval": {k: {"low": a, "high": b} for k, (a, b) in both.items()}}  # fmt: skip


@pytest.mark.parametrize(
    ("score", "raw", "halves", "gap", "says"),
    [
        (2.3, 2.3, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "有提名資格，最多到前瞻觀察"),
        (2.25, 2.25, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "沒過 2.25 的下限"),
        (2.3, 2.3, (0.1, 0.0), (0.1, (-1, 1), (-1, 1)), "沒有都比 F2 高"),
        (1.0, 2.3, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "折扣後沒過線"),
        (1.0, 1.0, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "分不出來"),
        (-3.0, -3.0, (-1, -1), (-1.0, (-2, -0.1), (-2, 0.1)), "分不出來"),
        (-3.0, -3.0, (-1, -1), (-1.0, (-2, -0.1), (-2, -0.1)), "拿掉之後變差"),
    ],
)
def test_what_is_said_is_fixed(score, raw, halves, gap, says):
    result = {"score": score, "first_delta": halves[0], "second_delta": halves[1]}
    scores = {"raw": raw, "p95": 1.9, "bar": 2.25}
    assert says in tool.reading("F2", result, scores, gap_of(*gap))


# --- what is frozen ---------------------------------------------------------------------


def test_the_screens_before_and_f2_are_untouched():
    for module, digest in SCREENS_BEFORE.items():
        assert module.definitions_sha256() == digest, module.__name__


def test_the_hash_has_all_the_rules_use():
    """Every name of the research tools a hashed function of this tool mentions."""

    found = tool.covered()
    for name in tool.OWN:
        thing = getattr(tool, name)
        if not (inspect.isroutine(thing) or inspect.isclass(thing)):
            continue
        for node in ast.walk(ast.parse(inspect.getsource(thing))):
            if isinstance(node, ast.Name) and hasattr(tool, node.id):
                mine = getattr(tool, node.id)
                if node.id in vars(tool) and not isinstance(mine, ModuleType):
                    here = getattr(mine, "__module__", tool.__name__) == tool.__name__
                    assert not here or f"{tool.TOOL}.{node.id}" in found, node.id
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                module = getattr(tool, node.value.id, None)
                if not isinstance(module, ModuleType) or "research" not in str(module.__file__):  # fmt: skip
                    continue
                if get_origin(getattr(module, node.attr)) is None:  # not a type's name
                    assert f"{module.__name__}.{node.attr}" in found, node.attr


@pytest.mark.parametrize(
    ("module", "name", "other"),
    [
        (tool, "SWAP", 4),
        (tool, "SIGN", 1),
        (tool, "BASES", {"EPSH": "F2", "EPSF": "H2"}),
        (tool, "DISCOUNT", {"EPSH": 9.0, "EPSF": 9.0}),
        (tool, "APPROVED_MISSING", {}),
        (tool, "signal", lambda *_args: 0.0),
        (tool, "leave_out", lambda *_args: None),
        (tool, "by_revenue", lambda *_args: {}),
        (tool, "reconciled", lambda *_args: {}),
        (r59, "eps_growth_yield_raw", lambda *_args: 0.0),
        (r59, "TIE_DIGITS", 9),
        (features, "_quarter_eps", lambda *_args: None),
        (lib, "QUARTER_STALE_DAYS", 201),
        (lib, "_load_quarters", lambda *_args: None),
        (er, "HYPOTHESES", {}),
        (er, "_rank", lambda *_args: None),
        (bl, "X2", {}),
        (fs, "exclude", lambda *_args: None),
        (fs, "same_as_864", lambda *_args: {}),
        (fs, "limits_of_864", lambda *_args: None),
        (fs, "DESIGN", "2005"),
        (fs, "value", lambda net: None if net is None else net.value + 1),
        (fs, "standardised", lambda *_args: {}),
        (fs, "nominate", lambda *_args: None),
        (features, "revenue_yoy", lambda *_args: 0.0),
        (pr, "tie_break", lambda *_args: ""),
        (pr, "FEE", 0.0),
        (rf, "same_as_944", lambda *_args: {}),
        (rf, "worse", lambda _gap: False),
        (r10, "rank_f2", lambda *_args: None),
        (r10, "HYPOTHESES", {}),
        (es, "SEEDS", 999),
        (es, "drawn", lambda pool, count, score: list(pool)[:count]),
        (es, "twin_deltas", lambda *_args: []),
        (es, "parts_of", lambda *_args: {}),
        (gs, "FLOOR", 1.7),
        (gs, "judged", lambda *_args: {}),
        (ag, "won", lambda _net: 1.0),
        (ss, "FILES", {}),
        (mg, "intervals", lambda *_args: {}),
    ],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_changing_anything_the_numbers_come_from_changes_the_hash(
    monkeypatch, module, name, other
):
    before = tool.definitions_sha256()
    monkeypatch.setattr(module, name, other)
    assert tool.definitions_sha256() != before


def test_the_definition_has_the_approved_hash():
    """Any change of a rule, a number or a seed is another batch."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert tool.DECISION.endswith("2035#issuecomment-8314943230")


def test_the_hash_holds_no_address():
    assert " at 0x" not in json.dumps(tool.covered(), ensure_ascii=False)


def test_without_the_approval_or_its_freeze_no_return_is_read(tmp_path, monkeypatch):
    path = tmp_path / "freeze.json"
    monkeypatch.setattr(tool, "DECISION", "")
    assert "not approved" in tool.freeze_problems(path)[0]
    monkeypatch.setattr(tool, "DECISION", LINK)
    assert tool.freeze_problems(path)  # no file
    kept = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    assert kept["count"] == 2 and tool.freeze_problems(path) == []
    monkeypatch.setattr(es, "SEEDS", 999)
    assert "not the freeze" in tool.freeze_problems(path)[0]


def test_run_as_a_script_it_takes_the_same_freeze(tmp_path):
    """As ``__main__`` too: #2017's first run refused its own freeze."""

    tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    done = subprocess.run(
        [sys.executable, "-B", tool.__file__, "--db", str(tmp_path / "none.db"),
         "--source", str(tmp_path), "--out", str(tmp_path / "out"),
         "--freeze", str(tmp_path / "freeze.json")],
        capture_output=True, text=True, check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT / "backend")},  # CI sets none
    )  # fmt: skip
    assert done.returncode == 2, done.stderr
    refused = json.loads(done.stdout)["refused"]
    assert any("does not exist" in one for one in refused)
    assert not any("freeze" in one for one in refused)


# --- the whole report -----------------------------------------------------------------------


def market_of(names, sessions):
    rng, quotes = random.Random(9), {}
    for name in names:
        price = 20.0
        for s in range(sessions):
            price *= 1 + rng.uniform(-0.05, 0.05)
            kind = rng.random()
            quotes[name, s] = pr.Quote(
                price, price * (1 + rng.uniform(-0.03, 0.03)), kind > 0.03,
                locked_up=0.03 < kind < 0.06, locked_down=0.06 < kind < 0.12,
            )  # fmt: skip
    for s in range(60, sessions):
        quotes[names[3], s] = None  # bought, never sold
    return lambda name, s: quotes[name, s]


def test_the_whole_report_from_lists_and_prices(monkeypatch, tmp_path):
    monkeypatch.setattr(es, "SEEDS", 3)
    monkeypatch.setattr(fs, "MIN_PAIRS", 80)
    monkeypatch.setattr(tool, "DISCOUNT", {"EPSH": 1.3, "EPSF": 1.0})
    monkeypatch.setattr(tool, "DECISION", LINK)
    days = {code: days_of(code, 199) for code in tool.CODES}
    sessions, day = [], tool.LAST
    while len(sessions) < 200 + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    quote = market_of(RANKED, len(sessions))
    panel = SimpleNamespace(sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in RANKED})  # fmt: skip
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    for d in (d for mine in days.values() for d in mine):
        d.day = sessions[d.at]
    fields, blocks, nets = tool.measured(ctx, days, lambda _text: None)
    twins = blocks["twins"]
    bars = [one["threshold"] for one in twins.values()]
    assert fields["best_random_p95"] == max(2.25, *bars)
    for kind, one in twins.items():  # a seed's best of the two definitions
        best = []
        for code in tool.CODES:
            base = fs.pooled(bl.arm(days[code], nets[code], lambda d: d.ranked[:20]))
            deltas = es.twin_deltas(code, kind, days[code], nets[code], base)
            mine = one["each"][code]
            best.append([(v - mine["mean"]) / mine["stdev"] for v in deltas])
        assert one["threshold"] == pytest.approx(max(map(max, zip(*best, strict=True))))
    for code, base in tool.BASES.items():
        result, block = fields["results"][code], blocks["definitions"][code]
        each = [one["each"][code]["score"] for one in twins.values()]
        discount = tool.DISCOUNT[code]
        assert result["score"] == min(min(each), min(each) / discount)
        for key, gap in (("parts", "gaps"), ("win_parts", "win_gaps")):
            for half in es.HALF:
                part = block[key][half]
                both = part["who_left"]["mean"] + part["who_came"]["mean"]
                assert both == pytest.approx(block[gap][half]["mean"])
        stdev = twins["year"]["each"][code]["stdev"]
        assert block["to_pass_a_name_out"] == pytest.approx(
            fields["best_random_p95"] * discount * stdev / ((5 * 199 + 2) / (20 * 200))
        )
        # both lists and both kinds of places out by hand: every trade
        for names, group in (
            (lambda d, c=code: d.made[c].names, block["groups"]["all"]),
            (lambda d: d.ranked[:20], block["base"]["all"]),
            (lambda d, c=code: set(d.made[c].out) & set(d.revenue_out),
             block["by_revenue"]["all"]["both"]),
            (lambda d, c=code: set(d.made[c].out) - set(d.revenue_out),
             block["by_revenue"]["all"]["alone"]),
        ):  # fmt: skip
            held = [k[n] for d, k in zip(days[code], nets[code], strict=True) for n in names(d)]  # fmt: skip
            values = [v.value for v in held if v is not None]
            assert group["places"] == len(held) and group["trades"] == len(values)
            assert group["net"] == pytest.approx(sum(values) / len(values))
        assert set(blocks["curves"]) == {"EPSH", "H2", "EPSF", "F2"}
        assert block["who"]["all"]["groups"]["no_answer"]["places"] == 2 * 199 + 18

    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2035-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    count = {"a_day": 5.0, "out": 997, "out_by_revenue_too": 250}
    head = {
        "tool_commit": "x", "definitions_sha256": "y",
        "again": {"H2": {"days": 1}, "F2": {"days": 1}},
        "inventory": dict.fromkeys(tool.CODES, count),
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert all(b["reads"] in text for b in blocks["definitions"].values())
    assert text.count("\n## ") == 5
    tool.write_names(tmp_path, "names.csv", panel, days, nets)
    tool.write_names(tmp_path, "seats.csv", panel, days)
    for name in ("names.csv", "seats.csv"):
        with (tmp_path / name).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert ("net" in rows[0]) == (name == "names.csv")
        for code in tool.CODES:
            mine = [r for r in rows if r["definition"] == code]
            assert sum(int(r["held"]) for r in mine) == 20 * 200
            assert sum(int(r["out"]) for r in mine) == 5 * 199 + 2


def test_at_most_one_is_nominated_the_one_with_the_larger_gap():
    good = {"first_delta": 0.1, "second_delta": 0.1, "score": 3.0}
    results = {"EPSH": {**good, "mean_delta": 0.2}, "EPSF": {**good, "mean_delta": 0.3}}
    assert fs.nominate(results, 2.25) == "EPSF"
