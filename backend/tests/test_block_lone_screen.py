"""#2017: the fourth cheap screen (tools/research/block_lone_screen.py)."""

from __future__ import annotations

import csv
import json
import math
import os
import random
import sqlite3
import statistics
import subprocess
import sys
from array import array
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import block_lone_screen as tool  # noqa: E402
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import first_screen as fs  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402

DEFINITIONS_SHA256 = "324242139f94f0ddd1de9faf6516c282bd5317a6a9370f03071039325dd1fa82"
EXCLUDE_SCREEN_SHA256 = (
    "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710"
)
FIRST_SCREEN_SHA256 = "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166"

RANKED = list(range(1, 41))  # H2's ranks 1 to 40
SESSIONS = [
    day
    for n in range(500)
    if (day := date(2015, 1, 1) + timedelta(days=n)).weekday() < 5
]
AT = 300
T = SESSIONS[AT]


def facts(**given) -> tool.Facts:
    """Every name is TWSE's and of its own industry unless said."""

    base = {
        "exchange": dict.fromkeys(RANKED, "TWSE"),
        "blocks": {},
        "snapshots": [SESSIONS[0]],
        "industries": [{n: f"own {n}" for n in RANKED}],
        "sizes": [{f"own {n}": 1 for n in RANKED}],
        "support": {day: frozenset() for day in SESSIONS},
    }
    return tool.Facts(SESSIONS, **{**base, **given})


# --- BLOCK ----------------------------------------------------------------------------


def test_a_block_counts_from_thirty_sessions_back_to_the_day_before():
    def hit(at, answer=True):
        return tool.sold_low(facts(blocks={1: [(SESSIONS[at], answer)]}), 1, AT)[0]

    assert hit(AT) is False  # T itself
    assert hit(AT - 1) is True and hit(AT - 30) is True
    assert hit(AT - 31) is False
    assert hit(AT - 1, False) is False
    assert tool.sold_low(facts(), 1, AT) == (False, "")  # no block is an answer


def test_without_block_data_or_a_close_there_is_no_answer():
    otc = facts(exchange={1: "TPEx"}, blocks={1: [(SESSIONS[AT - 1], True)]})
    assert tool.sold_low(otc, 1, AT) == (None, "not listed on TWSE")
    gap = [(SESSIONS[AT - 3], None)]
    assert tool.sold_low(facts(blocks={1: gap}), 1, AT) == (None, "a close missing")
    both = [*gap, (SESSIONS[AT - 2], True)]
    assert tool.sold_low(facts(blocks={1: both}), 1, AT)[0] is True


def test_the_average_must_be_below_both_closes():
    fills = [(10.0, 1000), (9.0, 3000)]  # 9.25 a share
    assert tool.below_both(fills, 9.5, 9.3) is True
    assert tool.below_both(fills, 9.5, 9.25) is False  # the same price is not below
    assert tool.below_both(fills, 9.25, 9.5) is False
    assert tool.below_both(fills, math.nan, 9.5) is None
    assert tool.below_both(fills, 9.5, None) is None


def bars(closes, scales) -> tuple[lib.Series, array]:
    item = lib.Series(1)
    for day, scale in zip(SESSIONS, scales):
        item.position[day] = len(item.dates)
        item.dates.append(day)
        item.scale.append(scale)
    return item, array("d", closes)


def test_the_close_before_is_on_the_days_basis():
    """100 goes ex a dividend of 10: the day before is 90 on the day's basis, so a
    block at 95 is not below it though it is below the 100 that was printed."""

    item, raw = bars([100.0, 96.0], [0.9, 1.0])
    before = tool.close_before(item, raw, 1, [])
    assert before == pytest.approx(90.0)
    assert tool.below_both([(95.0, 1)], 96.0, before) is False
    assert tool.below_both([(95.0, 1)], 96.0, 100.0) is True


def test_without_an_action_the_close_before_is_exact():
    item, raw = bars([27.3, 0.0, 27.5], [0.7, 0.7, 0.7])
    assert tool.close_before(item, raw, 2, []) == 27.3  # a day without a close skipped
    assert tool.close_before(item, raw, 0, []) is None


def test_a_capital_reduction_moves_the_close_before_or_hides_it():
    item, raw = bars([10.0, 21.0], [1.0, 1.0])
    assert tool.close_before(item, raw, 1, [(SESSIONS[1], 2.0)]) == 20.0
    assert tool.close_before(item, raw, 1, [(SESSIONS[1], None)]) is None
    assert tool.close_before(item, raw, 1, [(SESSIONS[0], 2.0)]) == 10.0  # before both


def test_what_is_read_of_the_blocks():
    con = sqlite3.connect(":memory:")
    days = [d.isoformat() for d in SESSIONS[:4]]
    con.execute("create table block_trades (instrument_id, trade_date, price, shares)")
    con.executemany(
        "insert into block_trades values (?, ?, ?, ?)",
        [
            (1, days[1], 9.0, 100), (1, days[1], 11.0, 100),  # 10.0: not below 10
            (1, days[2], 9.0, 100), (1, days[2], None, 100), (1, days[2], 1.0, 0),
            (1, days[3], 1.0, 100),  # after the last day asked for
            (2, days[1], 1.0, 100),  # not asked for
            (3, days[1], 1.0, 100),  # no bar that day
        ],
    )  # fmt: skip
    item, raw = bars([10.0, 10.5, 10.5], [1.0, 1.0, 1.0])
    market = SimpleNamespace(
        panel=SimpleNamespace(series={1: item, 3: lib.Series(3)}),
        raw={1: (None, None, raw), 3: (None, None, array("d"))},
    )
    found = tool.read_blocks(con, market, {1, 3}, SESSIONS[0], SESSIONS[2])
    assert found == {
        1: [(SESSIONS[1], False), (SESSIONS[2], True)],
        3: [(SESSIONS[1], None)],
    }


# --- LONE -----------------------------------------------------------------------------


def lone(name=1, **given):
    return tool.alone(facts(**given), name, AT)


def test_another_name_of_the_industry_is_support_and_itself_is_not():
    table = [{1: "Steel", 2: "Steel", 3: "Food"}]
    assert lone(industries=table, support={T: frozenset({1})}) == (True, "Steel")
    assert lone(industries=table, support={T: frozenset({1, 2})}) == (False, "Steel")
    assert lone(industries=table, support={T: frozenset({3})})[0] is True
    # another of H2's own 20 that neither list has is no support
    assert lone(industries=table, support={T: frozenset()})[0] is True


def test_without_an_industry_it_stays_and_supports_nobody():
    table = [{1: "Steel", 2: None}]
    assert lone(2, industries=table, support={T: frozenset({1})}) == (
        None, "later category")  # fmt: skip
    assert lone(3, industries=table, support={T: frozenset({1})}) == (
        None, "not in the table")  # fmt: skip
    assert lone(industries=table, support={T: frozenset({2, 3})})[0] is True


def test_the_table_and_the_lists_are_those_of_the_signal_date():
    days = [SESSIONS[AT - 20], T, SESSIONS[AT + 1]]
    tables = [{1: "Food", 2: "Steel"}, {1: "Steel", 2: "Steel"}, {1: "Food", 2: "Food"}]
    support = {SESSIONS[AT - 1]: frozenset(), T: frozenset({2}), SESSIONS[AT + 1]: frozenset()}  # fmt: skip
    found = facts(snapshots=days, industries=tables, support=support)
    assert tool.alone(found, 1, AT) == (False, "Steel")  # the table of T itself
    assert tool.alone(found, 1, AT - 1) == (True, "Food")
    with pytest.raises(tool.ScreenError):
        tool.alone(facts(snapshots=[SESSIONS[AT + 1]]), 1, AT)


def test_the_thirds_by_hand():
    sizes = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5, "f": 6}
    assert tool.thirds(Counter(sizes)) == dict(a=1, b=1, c=2, d=2, e=3, f=3)
    tied = {"a": 5, "b": 5, "c": 5}  # the middle rank for all three
    assert tool.thirds(Counter(tied)) == dict(a=2, b=2, c=2)
    members = {1: "a", 2: "b", 3: "b", 4: None}
    assert tool.thirds(members) == {"a": 1, "b": 3}


def test_the_member_table_as_read(monkeypatch):
    rows = [
        SimpleNamespace(exchange="TWSE", symbol="1", label="Steel", retroactive=False),
        SimpleNamespace(exchange="TPEx", symbol="2", label="Steel", retroactive=False),
        SimpleNamespace(exchange="TWSE", symbol="3", label="Green", retroactive=True),
        SimpleNamespace(exchange="TWSE", symbol="9", label="Food", retroactive=False),
    ]
    monkeypatch.setattr(tool.ms, "read_members", lambda _path, end: {T: rows})
    symbols = {1: ("TWSE", "1", ""), 2: ("TPEx", "2", ""), 3: ("TWSE", "3", ""), 4: ("TPEx", "1", "")}  # fmt: skip
    days, industries, sizes = tool.read_industries(Path("x"), symbols)
    assert days == [T] and industries == [{1: "Steel", 2: "Steel", 3: None}]
    assert sizes == [{"Steel": 3, "Food": 1}]  # 9 counts though it has no bar


# --- the lists ------------------------------------------------------------------------


def test_the_next_ranks_pass_the_same_condition():
    table = [{n: "Steel" if n in (2, 21, 23) else f"own {n}" for n in RANKED}]
    table[0][5] = None
    table[0][22] = None
    support = frozenset(n for n in RANKED if n not in (2, 21, 23))
    # every other industry has a second company in the lists
    table[0].update({n + 100: f"own {n}" for n in RANKED})
    found = facts(
        industries=table,
        sizes=[{g: 2 for g in table[0].values() if g}],
        support={T: support | {n + 100 for n in RANKED}},
        blocks={3: [(SESSIONS[AT - 1], True)], 24: [(T, True)]},
    )
    one = tool.Day(AT, T, RANKED)
    tool.warn([one], found)
    assert one.made["LONE"].out == (2,) and one.made["LONE"].into == (22,)
    assert 5 in one.made["LONE"].names and 5 not in one.known("LONE")
    assert one.made["BLOCK"].out == (3,) and one.made["BLOCK"].into == (21,)
    assert one.industry[2] == "Steel" and 5 not in one.size


# --- the random twins -------------------------------------------------------------------


def day_of(at, rng) -> tool.Day:
    """H2's 20 of six industries, LONE taking some of them whole and one in part."""

    day = SESSIONS[at]
    one = tool.Day(at, day, list(RANKED))
    groups = ["a", "b", "c", "d", "e", "f"]
    for n in RANKED:
        if rng.random() < 0.9:
            one.industry[n] = rng.choice(groups)
            one.size[n] = 1 + groups.index(one.industry[n]) // 2
    lonely = set(rng.sample(groups, 2))
    one.answers["LONE"] = {
        n: (one.industry[n] in lonely, one.industry[n])
        if n in one.industry
        else (None, "not in the table")
        for n in RANKED
    }
    one.answers["BLOCK"] = {
        n: (None, "x") if rng.random() < 0.2 else (rng.random() < 0.2, "")
        for n in RANKED
    }
    for code in tool.CODES:
        mine = one.answers[code]
        one.made[code] = es.exclude(RANKED, lambda n, mine=mine: mine[n][0] is True)
    return one


def days_of(count, seed=3):
    rng = random.Random(seed)
    return [day_of(at, rng) for at in range(count)]


EVERY_DRAW = [(code, kind) for code in tool.CODES for kind in tool.DRAWS[code]]


@pytest.mark.parametrize(("code", "kind"), EVERY_DRAW)
def test_every_draw_takes_as_many_from_those_with_an_answer(code, kind):
    days = days_of(40)
    for seed in range(5):
        scores = tool.Scores(code, kind, seed)
        for d in days:
            gone = tool.leaving(code, kind, d, scores)
            assert len(gone) == len(set(gone)) == len(d.made[code].out)
            assert set(gone) <= set(d.known(code)) <= set(RANKED[:20])


def test_the_draw_by_size_takes_as_many_from_each_third():
    for d in days_of(40):
        gone = tool.leaving("LONE", "size", d, tool.Scores("LONE", "size", 1))
        assert Counter(d.size[n] for n in gone) == Counter(
            d.size[n] for n in d.made["LONE"].out
        )


def test_the_draw_by_industry_splits_one_industry_at_most():
    """And the order of the industries is one a calendar year."""

    days = [*days_of(60), *days_of(200)[-10:]]
    cut = 0
    for seed in range(5):
        scores = tool.Scores("LONE", "industry", seed)
        for d in days:
            gone = set(tool.leaving("LONE", "industry", d, scores))
            left = {g: [] for g in d.industry.values()}
            for n in d.known("LONE"):
                left[d.industry[n]].append(n in gone)
            split = [g for g, v in left.items() if any(v) and not all(v)]
            assert len(split) <= 1
            cut += len(split)
            order = sorted((g for g in left if left[g]), key=scores.on(d.day))
            whole = [g for g in order if all(left[g])]
            assert order[: len(whole)] == whole  # the first ones, whole
    assert cut  # the last one was taken in part somewhere


def test_a_score_stays_for_the_year_or_the_day():
    first, later, next_year = date(2015, 3, 2), date(2015, 9, 1), date(2016, 1, 4)
    for kind in tool.DRAW_NAMES:
        scores = tool.Scores("LONE", kind, 0)
        a, b, c = (scores.on(day)(7) for day in (first, later, next_year))
        assert (a == b) == (kind != "day") and b != c


def test_the_seed_is_the_frozen_one(monkeypatch):
    """#2014 froze 2014 and drew with 2004."""

    frozen = tool.frozen()
    assert frozen["seed"] == 2017
    assert "種子字串 2017:<代號>:<抽法>:<0～999>" in frozen["control"]
    scores = tool.Scores("LONE", "size", 4)
    assert scores.key == "2017:LONE:size:4"
    assert scores.on(T)(1) == random.Random("2017:LONE:size:4").random()


def test_the_discounts_are_in_the_frozen_file():
    assert "BLOCK 1.3167、LONE 1.0258" in tool.frozen()["control"]


def nets_for(days, seed=1):
    rng = random.Random(seed)
    return [
        {n: None if rng.random() < 0.1 else fs.Net(rng.gauss(0.02, 0.2)) for n in RANKED}
        for _ in days
    ]  # fmt: skip


@pytest.mark.parametrize(("code", "kind"), EVERY_DRAW)
def test_a_twins_mean_by_hand(monkeypatch, code, kind):
    monkeypatch.setattr(tool, "SEEDS", 4)
    days = days_of(15)
    nets = nets_for(days)
    found = tool.twin_deltas(code, kind, days, nets, 0.01)
    for seed in range(4):
        scores, held = tool.Scores(code, kind, seed), []
        for d, known in zip(days, nets, strict=True):
            gone = tool.leaving(code, kind, d, scores)
            names = [n for n in RANKED[:20] if n not in gone] + list(d.made[code].into)
            assert len(names) == 20
            held += [known[n].value for n in names if known[n] is not None]
        assert found[seed] == pytest.approx(statistics.fmean(held) - 0.01)


def test_one_by_one_it_is_the_third_screens_twin(monkeypatch):
    """The two draws both screens have are ``exclude_screen``'s, but for the seed."""

    monkeypatch.setattr(tool, "SEEDS", 3)
    monkeypatch.setattr(es, "SEEDS", 3)
    monkeypatch.setattr(tool, "SEED", 2004)
    days = days_of(20)
    nets = nets_for(days)
    for kind in fs.KINDS:
        mine = tool.twin_deltas("BLOCK", kind, days, nets, 0.0)
        assert mine == pytest.approx(es.twin_deltas("BLOCK", kind, days, nets, 0.0))


@pytest.mark.parametrize("kind", ["year", "size", "industry"])
def test_the_average_twin_is_what_the_twins_average(monkeypatch, kind):
    monkeypatch.setattr(tool, "SEEDS", 1500)
    days = days_of(6)
    nets = [{n: fs.Net(n / 100) for n in RANKED} for _ in days]  # all bought
    chance = tool.chances("LONE", kind, days)
    for d, each in zip(days, chance, strict=True):
        assert sum(each.values()) == pytest.approx(len(d.made["LONE"].out))
    drawn = tool.twin_deltas("LONE", kind, days, nets, 0.0)
    total, trades = (sum(c) for c in zip(*tool.expected("LONE", days, nets, chance)))
    assert statistics.fmean(drawn) == pytest.approx(total / trades, abs=6e-4)
    if kind == "year":
        assert tool.expected("LONE", days, nets, chance) == [
            pytest.approx(row) for row in es.expected("LONE", days, nets)
        ]


def test_every_bar_is_of_two_definitions():
    """A draw BLOCK does not have takes BLOCK's by the year."""

    rng = random.Random(5)

    def some():
        return [rng.gauss(0, 1) for _ in range(200)]

    deltas = {code: {kind: some() for kind in tool.DRAWS[code]} for code in tool.CODES}
    found = tool.scored(deltas, {"BLOCK": 1.0, "LONE": 2.0})
    assert set(found) == {"day", "year", "size", "industry"}
    for kind, one in found.items():
        batch = {
            "BLOCK": deltas["BLOCK"].get(kind, deltas["BLOCK"]["year"]),
            "LONE": deltas["LONE"][kind],
        }
        assert one == fs.standardised(batch, {"BLOCK": 1.0, "LONE": 2.0})


def test_what_a_score_reads_is_fixed():
    kinds = tool.DRAWS["LONE"]
    assert tool.reading(3.0, 2.2, dict.fromkeys(kinds, 3.0)) == "分數過線"
    some = dict(zip(kinds, (3.0, 3.0, 2.5, 1.0), strict=True))
    assert "差別來自產業" in tool.reading(1.0, 2.2, some)
    some["year"] = 2.0
    assert "產業" not in tool.reading(1.0, 2.2, some)
    only = dict.fromkeys(tool.DRAWS["BLOCK"], 3.0)  # BLOCK has no such draw
    assert "產業" not in tool.reading(2.0, 2.2, only)


def test_losing_by_the_discount_alone_is_not_put_on_the_industries():
    """Decision 8280252895: all four pass 2.00, 2.03 ÷ 1.0258 does not."""

    each = {"day": 9.0, "year": 2.5, "size": 2.3, "industry": 2.03}
    found = tool.reading(1.979, 2.0, each)
    assert found == "四種抽法都過，打過集中程度的折扣後沒過，不提名"
    for kind in ("size", "industry"):  # one of them not past the bar is enough
        assert "差別來自產業" in tool.reading(1.9, 2.0, {**each, kind: 2.0})
    two = tool.reading(1.9, 2.0, {"day": 9.0, "year": 2.5})
    assert two == "兩種抽法都過，打過集中程度的折扣後沒過，不提名"


# --- the inventory ----------------------------------------------------------------------


def test_the_counts(monkeypatch):
    monkeypatch.setattr(tool, "SEEDS", 20)
    days = days_of(30)
    found = tool.inventory(days)
    for code in tool.CODES:
        mine = found["definitions"][code]
        assert mine["out"] == sum(len(d.made[code].out) for d in days)
        assert mine["no_answer"] == sum(20 - len(d.known(code)) for d in days)
        assert mine["discount"] >= 1 and mine["dates_under_20"] == 0
        assert set(mine["visible"]) == set(tool.DRAWS[code]) - {"day"}
    assert found["industry_days"]["split"] == 0  # LONE takes whole industries here
    assert (
        sum(row["out"] for row in found["lone_by_industry"].values())
        == (found["definitions"]["LONE"]["out"])
    )
    lone = found["definitions"]["LONE"]
    assert (
        lone["random_industry"]["same_industry_a_place"]
        > (lone["random_year"]["same_industry_a_place"])
    )


def test_the_noise_of_whole_industries_by_hand():
    """Two seeds: an industry of two names all out, or not at all."""

    spread = tool.Spread()
    spread.add(Counter({(2015, 1): 4, (2015, 2): 4}), Counter({(2015, "a"): 8}))
    spread.add(Counter(), Counter())
    assert spread.variance(0) == 4 + 4  # each name 4 or 0
    assert spread.variance(1) == 16  # the industry 8 or 0
    assert spread.variance(0.5) == 12


def good_counts():
    return {
        "signal_dates": tool.APPROVED_DATES,
        "both": tool.BOTH,
        "definitions": {
            code: {
                "out": tool.APPROVED[code],
                "no_answer": tool.NO_ANSWER[code],
                "discount": tool.DISCOUNT[code],
                "dates_under_20": 0,
                "kept": True,
            }
            for code in tool.CODES
        },
    }


def test_another_count_stops_the_run():
    assert tool.stopped_by(good_counts()) == []
    other = good_counts()
    other["signal_dates"] -= 1
    other["both"] += 1
    other["definitions"]["BLOCK"].update(out=1, dates_under_20=1)
    other["definitions"]["LONE"].update(no_answer=1, discount=9.0, kept=False)
    assert len(tool.stopped_by(other)) == 7


# --- what is frozen, and the gate ---------------------------------------------------------


def test_the_screens_before_are_untouched():
    assert fs.definitions_sha256() == FIRST_SCREEN_SHA256
    assert es.definitions_sha256() == EXCLUDE_SCREEN_SHA256


def test_the_definitions_are_the_approved_ones():
    """Any change of a rule, a number or a seed is another batch."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert tool.DECISION.endswith("2017#issuecomment-8280252895")


MISSED = [  # by #2014's hash, review 8279479963
    (fs, "DESIGN", "2005"),
    (tool, "WARNINGS", {**tool.WARNINGS, "LONE": tool.sold_low}),
    (fs, "value", lambda net: None if net is None else net.value + 1),
    (mg, "intervals", lambda *_args: {}),
]
ALSO = [
    (mg, "WIDE_BLOCK", 61),
    (mg, "block_length", lambda hold: hold),
    (fs, "MIN_PAIRS", 1),
    (es, "CHANGE", {}),
    (es, "drawn", lambda pool, count, score: list(pool)[:count]),
    (pr, "FEE", 0.0),
    (pr, "sale_proceeds", lambda units, price: units * price),
    (tool, "DISCOUNT", {"BLOCK": 1.0, "LONE": 9.0}),
    (tool, "BLOCK_SESSIONS", 31),
    (tool, "DRAWS", {"BLOCK": fs.KINDS, "LONE": fs.KINDS}),
    (tool, "thirds", lambda members: {}),
]


@pytest.mark.parametrize(
    ("module", "name", "other"),
    [*MISSED, *ALSO],
    ids=lambda v: v if isinstance(v, str) else "",
)
def test_changing_anything_the_numbers_come_from_changes_the_hash(
    monkeypatch, module, name, other
):
    before = tool.definitions_sha256()
    assert f"{module.__name__}.{name}" in tool.covered()
    monkeypatch.setattr(module, name, other)
    assert tool.definitions_sha256() != before


def test_the_hash_is_the_same_twice_and_holds_no_address():
    assert tool.definitions_sha256() == tool.definitions_sha256()
    text = json.dumps(tool.covered(), ensure_ascii=False)
    assert " at 0x" not in text


def test_no_option_changes_a_definition():
    options = {a.dest for a in es._parser()._actions} - {"help"}
    assert options == {"db", "source", "out", "inventory", "freeze", "min_free_gb"}


def test_without_the_approval_or_its_freeze_no_return_is_read(tmp_path, monkeypatch):
    path = tmp_path / "freeze.json"
    monkeypatch.setattr(tool, "DECISION", "")
    assert "not approved" in tool.freeze_problems(path)[0]
    link = "https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-1"
    monkeypatch.setattr(tool, "DECISION", link)
    assert tool.freeze_problems(path)  # no file
    kept = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    assert kept["count"] == 2 and tool.freeze_problems(path) == []
    monkeypatch.setattr(tool, "SEEDS", 999)
    assert "not the freeze" in tool.freeze_problems(path)[0]


def test_run_as_a_script_it_takes_the_same_freeze(tmp_path):
    """As ``__main__`` the definitions are the imported module's (2027-01-01 the
    first run refused its own freeze)."""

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


def market(names, sessions):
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
    monkeypatch.setattr(tool, "SEEDS", 3)
    monkeypatch.setattr(fs, "MIN_PAIRS", 80)
    monkeypatch.setitem(tool.DISCOUNT, "LONE", 1.3)
    count, sessions, day = 200, [], tool.LAST
    while len(sessions) < count + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    quote = market(RANKED, len(sessions))
    symbols = {n: ("TPEx" if n % 5 == 0 else "TWSE", str(n), "") for n in RANKED}
    panel = SimpleNamespace(sessions=sessions, symbols=symbols)
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    days = days_of(count)
    for d in days:
        d.day = sessions[d.at]
    fields, blocks, nets = tool.measured(ctx, days, lambda _text: None)
    assert fields["best_random_p95"] == max(
        t["threshold"] for t in blocks["twins"].values()
    )
    for code, one in fields["results"].items():
        mine = blocks["definitions"][code]
        assert set(mine["scores"]["each"]) == set(tool.DRAWS[code])
        raw = min(mine["scores"]["each"].values())
        assert one["score"] == min(raw, raw / tool.DISCOUNT[code])
        swapped = fs.swapped_block(code, days, nets)["all"]  # the same two groups
        groups = mine["who"]["all"]["groups"]
        assert (groups["out"], groups["in"]) == (swapped["out"], swapped["in"])
        for part in mine["parts"].values():
            both = part["all"]["who_left"]["mean"] + part["all"]["who_came"]["mean"]
            assert both == pytest.approx(one["mean_delta"])
        theirs = es.parts_of(code, days, nets)["first"]["who_left"]["mean"]
        assert mine["parts"]["year"]["first"]["who_left"]["mean"] == (
            pytest.approx(theirs)
        )
    industries = blocks["definitions"]["LONE"]["industries"]
    lone = blocks["definitions"]["LONE"]["who"]["all"]["groups"]
    assert sum(g["out"]["trades"] for g in industries.values()) == lone["out"]["trades"]
    assert (
        sum(g["stayed"]["trades"] for g in industries.values())
        == (lone["stayed"]["trades"])
    )
    listed = blocks["definitions"]["BLOCK"]["listed_only"]["all"]
    assert listed["H2"]["places"] == 16 * count  # four of the 20 are TPEx's

    link = "https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-1"
    monkeypatch.setattr(tool, "DECISION", link)
    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2017-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    head = {
        "tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1},
        "inventory": {"definitions": {c: {"a_day": 3.0} for c in tool.CODES}},
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert all(tool.NAMES[code] in text for code in tool.CODES)
    assert all(name in text for name in tool.DRAW_NAMES.values())
    assert text.count("\n## ") == 8
    tool.write_names(tmp_path, "names.csv", panel, days, nets)
    tool.write_names(tmp_path, "seats.csv", panel, days)
    for name in ("names.csv", "seats.csv"):
        with (tmp_path / name).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert ("net" in rows[0]) == (name == "names.csv")
        for code in tool.CODES:
            assert sum(int(r[f"{code}_held"]) for r in rows) == 20 * count
