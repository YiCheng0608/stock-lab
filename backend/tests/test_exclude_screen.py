"""#2014: the third cheap screen (tools/research/exclude_screen.py)."""

from __future__ import annotations

import csv
import json
import random
import sqlite3
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import exclude_screen as tool  # noqa: E402
import first_screen as fs  # noqa: E402
import portfolio_research as pr  # noqa: E402

DEFINITIONS_SHA256 = "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710"
FIRST_SCREEN_SHA256 = "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166"

RANKED = list(range(1, 41))  # H2's ranks 1 to 40
SESSIONS = [
    day
    for n in range(500)
    if (day := date(2015, 1, 1) + timedelta(days=n)).weekday() < 5
]
AT = 300
T = SESSIONS[AT].isoformat()
BEFORE = SESSIONS[AT - 1].isoformat()


def facts(**given) -> tool.Facts:
    empty = {"notices": {}, "officers": {}, "quarters": {}, "months": {}}
    return tool.Facts([d.isoformat() for d in SESSIONS], **{**empty, **given})


# --- only what was published before T ---------------------------------------------------


@pytest.mark.parametrize(
    ("field", "ask", "back"),
    [
        ("notices", tool.noticed, tool.NOTE_SESSIONS),
        ("officers", tool.officer, tool.OFFICER_SESSIONS),
    ],
)
def test_an_announcement_counts_from_the_window_to_the_day_before(field, ask, back):
    def hit(at):
        return ask(facts(**{field: {1: [SESSIONS[at].isoformat()]}}), 1, AT)[0]

    assert not hit(AT)  # published on T itself
    assert hit(AT - 1) and hit(AT - back)
    assert not hit(AT - back - 1)
    assert ask(facts(), 1, AT)[0] is False  # no notice is an answer: it stays


def test_a_report_of_the_signal_date_is_not_seen():
    rows = [
        ("2015-12-20", "2015-11-01", 20.0, 0, 0),
        (BEFORE, "2015-12-01", 20.0, 5, 0),
        (T, "2016-01-01", 10.0, 0, 9),
    ]
    assert tool.directors(facts(months={1: rows}), 1, AT) == (False, "diluted")
    seen = [*rows[:2], (BEFORE, "2016-01-01", 10.0, 0, 9)]
    assert tool.directors(facts(months={1: seen}), 1, AT) == (True, "sold")
    assert tool.directors(facts(months={1: rows[:1]}), 1, AT)[0] is None
    blank = [rows[0], (BEFORE, "2015-12-01", None, 5, 0)]
    assert tool.directors(facts(months={1: blank}), 1, AT)[0] is None


def test_a_falling_share_without_a_sale_is_dilution():
    rows = [("2015-12-20", "2015-11-01", 20.0, 0, 0), (BEFORE, "2015-12-01", 19.0, 3, 3)]  # fmt: skip
    assert tool.directors(facts(months={1: rows}), 1, AT) == (True, "diluted")


OLD = [("2015-10-20", "2015-09-01", 20.0, 0, 0), ("2015-11-20", "2015-10-01", 19.0, 0, 9)]  # fmt: skip
GAP = [("2015-11-20", "2015-10-01", 20.0, 0, 0), ("2016-01-20", "2015-12-01", 19.0, 0, 9)]  # fmt: skip
GOOD = [("2015-12-20", "2015-11-01", 20.0, 0, 0), ("2016-01-20", "2015-12-01", 19.0, 0, 9)]  # fmt: skip


@pytest.mark.parametrize(
    ("rows", "why"), [(OLD, "old report"), (GAP, "a month missing"), (GOOD, "sold")]
)
def test_rank_21_with_a_hole_or_an_old_report_has_no_answer(rows, why):
    """A fall between reports that are not of two months in a row, or are too old,
    is no answer: rank 21 comes in.  With good reports it is warned of."""

    at = SESSIONS.index(date(2016, 2, 15))
    one = tool.Day(at, SESSIONS[at], RANKED)
    tool.warn([one], facts(months={3: GOOD, 21: rows}))
    assert one.answers["DIR"][21] == (True if why == "sold" else None, why)
    assert one.made["DIR"].out == (3,)
    assert one.made["DIR"].into == ((22,) if why == "sold" else (21,))


def test_the_newest_report_may_be_two_months_old_and_no_more():
    def ask(day):
        return tool.directors(facts(months={1: GOOD}), 1, SESSIONS.index(day))

    assert ask(date(2016, 2, 29))[0] is True  # December's, in February
    assert ask(date(2016, 3, 1)) == (None, "old report")


def quarters(newest_known=BEFORE, **change):
    """By hand: the newest four quarters earn 30 + 100 - 20 = 110 and bring in
    25 + 90 - 10 = 105, so accruals are 5."""

    found = {
        "2015-12-31": tool.Quarter("2016-02-01", 100.0, 90.0, "ci"),
        "2015-03-31": tool.Quarter("2015-05-15", 20.0, 10.0, "ci"),
        "2016-03-31": tool.Quarter(newest_known, 30.0, 25.0, "ci"),
    }
    return {**found, **change}


def test_accruals_of_the_newest_four_quarters_by_hand():
    at = SESSIONS.index(date(2016, 5, 2))
    before = SESSIONS[at - 1].isoformat()

    def ask(mine):
        return tool.accruals(facts(quarters={1: mine}), 1, at)

    assert ask(quarters(before)) == (True, "")
    more_cash = tool.Quarter(before, 30.0, 30.0, "ci")  # exactly 0 is not above 0
    assert ask(quarters(**{"2016-03-31": more_cash})) == (False, "")
    # published on T: the year before decides, 100 - 90 > 0; with 100 - 101 not
    today = SESSIONS[at].isoformat()
    year = tool.Quarter("2016-02-01", 100.0, 101.0, "ci")
    assert ask(quarters(today, **{"2015-12-31": year})) == (False, "")
    short = quarters(before)
    del short["2015-12-31"]
    assert ask(short) == (None, "a quarter missing")


def test_without_a_number_there_is_no_answer():
    at = SESSIONS.index(date(2016, 5, 2))
    before = SESSIONS[at - 1].isoformat()

    def why(mine):
        hit, reason = tool.accruals(facts(quarters={1: mine}), 1, at)
        assert hit is None
        return reason

    assert why({}) == "no quarter"
    assert why({"2016-03-31": tool.Quarter(before, 9.0, 1.0, "fh")}) == "financial"
    assert why({"2015-09-30": tool.Quarter("2015-11-14", 9.0, 1.0, "ci")}) == "old quarter"  # fmt: skip
    gone = tool.Quarter("2015-05-15", None, 10.0, "ci")
    assert why(quarters(before, **{"2015-03-31": gone})) == "a quarter missing"


def test_what_is_read_from_the_tables():
    con = sqlite3.connect(":memory:")
    con.create_function("sl_json", 1, lambda text: text)
    con.executescript(
        """
        create table trading_attentions (instrument_id, attention_date);
        insert into trading_attentions values (1, '2016-02-01'), (1, '2016-01-04'),
          (9, '2016-01-04'), (1, '2020-01-02');
        create table management_changes (instrument_id, announced_date, role, amendment);
        insert into management_changes values (1, '2016-01-04', '財務主管', 0),
          (1, '2016-01-05', '會計主管', 1), (1, '2016-01-06', '總經理', 0),
          (1, '2016-01-07', '會計主管', 0);
        create table quarterly_statements (instrument_id, announcement_date, period_end,
          operating_income_ytd, cfo_ytd, data_json, source);
        insert into quarterly_statements values
          (1, '2015-11-14', '2015-09-30', 5, 4, '{"industry_code": "ci"}', 'mops_tifrs_zip'),
          (1, '2016-03-31', '2015-12-31', 5, 4, null, 'another');
        create table insider_holdings_monthly (instrument_id, data_as_of, period_month,
          director_held_pct, director_increase, director_decrease);
        insert into insider_holdings_monthly values (1, '2016-02-20', '2016-01-01', 9, 0, 1),
          (1, '2016-01-20', '2015-12-01', 10, 0, 0);
        """
    )
    found = tool.read_facts(con, SESSIONS, {1, 2})
    assert found.notices == {1: ["2016-01-04", "2016-02-01"]}  # not 9's, not 2020's
    assert found.officers == {1: ["2016-01-04", "2016-01-07"]}
    assert found.quarters == {1: {"2015-09-30": tool.Quarter("2015-11-14", 5, 4, "ci")}}
    assert [row[0] for row in found.months[1]] == ["2016-01-20", "2016-02-20"]


# --- the lists ----------------------------------------------------------------------------


def test_who_comes_in_passes_the_same_warning():
    made = tool.exclude(RANKED, {2, 5, 20, 21, 23}.__contains__)
    assert made.out == (2, 5, 20)
    assert made.into == (22, 24, 25)  # 21 and 23 are warned of
    assert made.jumps == {"H2": 2} and made.source[25] == ("H2", 25)
    assert len(made.names) == 20
    assert tool.exclude(RANKED, lambda _n: False).names == tuple(range(1, 21))


def test_ranks_that_do_not_fill_the_places_stop_the_run(monkeypatch):
    monkeypatch.setattr(tool, "DEEP", 40)
    with pytest.raises(tool.ScreenError):
        tool.exclude(RANKED, lambda n: n > 3)


def day_of(at, answers, ranked=RANKED) -> tool.Day:
    """``answers``: {name: True or None}; every other name False."""

    one = tool.Day(at, SESSIONS[at], list(ranked))
    for code in tool.CODES:
        one.answers[code] = {n: (answers.get(n, False), "") for n in ranked}
        mine = one.answers[code]
        one.made[code] = tool.exclude(ranked, lambda n, mine=mine: mine[n][0] is True)
    return one


def test_a_name_without_an_answer_stays_and_may_come_in():
    one = day_of(0, {1: None, 2: True, 21: None})
    assert one.made["ACCR"].out == (2,) and one.made["ACCR"].into == (21,)
    assert 1 in one.made["ACCR"].names
    assert one.known("ACCR") == list(range(2, 21))


def test_every_warning_is_asked_at_the_signal_date():
    one = tool.Day(AT, SESSIONS[AT], RANKED)
    tool.warn([one], facts(notices={3: [BEFORE], 4: [T], 21: [BEFORE]}))
    assert one.made["NOTE"].out == (3,) and one.made["NOTE"].into == (22,)
    assert one.made["FINO"].out == () and one.known("DIR") == []


# --- the random twins ---------------------------------------------------------------------


def nets_for(days, seed=1):
    rng = random.Random(seed)
    return [
        {n: None if rng.random() < 0.1 else fs.Net(rng.gauss(0.02, 0.2)) for n in d.ranked}
        for d in days
    ]  # fmt: skip


@pytest.mark.parametrize("kind", fs.KINDS)
def test_a_twin_has_as_many_out_and_the_same_names_in(monkeypatch, kind):
    monkeypatch.setattr(tool, "SEEDS", 6)
    days = [
        day_of(at, {at % 20 + 1: True, (at + 3) % 20 + 1: True, 7: None, 21: True})
        for at in range(12)
    ] + [day_of(12, {})]  # nobody leaves: the twin is H2
    nets = nets_for(days)
    for everyone in (False, True):
        found = tool.twin_deltas("ACCR", kind, days, nets, 0.01, everyone)
        for seed in range(6):
            scores = fs.Scores("ACCR", kind, seed)
            held = []
            for d, known in zip(days, nets, strict=True):
                made, pool = d.made["ACCR"], tool.pool_of("ACCR", d, everyone)
                assert (7 in pool) == (everyone or d.at in (12,))
                gone = tool.drawn(pool, len(made.out), scores.on(d.day))
                assert len(set(gone)) == len(made.out) and set(gone) <= set(pool)
                names = [n for n in RANKED[:20] if n not in gone] + list(made.into)
                assert len(names) == 20
                held += [known[n].value for n in names if known[n] is not None]
            assert found[seed] == pytest.approx(statistics.fmean(held) - 0.01)


def test_with_five_out_it_is_the_first_screens_twin(monkeypatch):
    """Same seeds, same pool, ranks 21 to 25 in: ``first_screen``'s numbers."""

    monkeypatch.setattr(tool, "SEEDS", 4)
    monkeypatch.setattr(fs, "SEEDS", 4)
    monkeypatch.setitem(fs.EXCLUSIONS, "ACCR", ("x", 1))
    days = [day_of(at, {n: True for n in range(at + 1, at + 6)}) for at in range(10)]
    nets = nets_for(days)
    theirs = [
        fs.Day(d.at, d.day, {"H2": d.ranked[:25]}, [], made={"ACCR": d.made["ACCR"]})
        for d in days
    ]
    for kind in fs.KINDS:
        assert tool.twin_deltas("ACCR", kind, days, nets, 0.0) == pytest.approx(
            fs.twin_deltas("ACCR", kind, theirs, nets, 0.0)
        )


def test_the_bar_by_hand():
    """Two definitions swapping different numbers: each in its own noise."""

    batch = {"DIR": [0.0, 0.1, 0.2], "NOTE": [0.02, 0.0, 0.01]}
    found = fs.standardised(batch, {"DIR": 0.15, "NOTE": 0.03})
    # scores -1, 0, 1 and 1, -1, 0; best a seed 1, 0, 1
    assert found["threshold"] == pytest.approx(1.0)
    assert found["each"]["DIR"]["score"] == pytest.approx(0.5)
    assert found["each"]["NOTE"]["score"] == pytest.approx(2.0)


def test_the_average_twin_is_what_the_twins_average(monkeypatch):
    monkeypatch.setattr(tool, "SEEDS", 3000)
    days = [day_of(0, {1: True, 2: True, 3: None}), day_of(1, {9: True})]
    nets = [{n: fs.Net(n / 100) for n in RANKED} for _ in days]  # all bought
    drawn = tool.twin_deltas("DIR", "day", days, nets, 0.0)
    total, trades = (sum(c) for c in zip(*tool.expected("DIR", days, nets)))
    assert trades == pytest.approx(40)
    assert statistics.fmean(drawn) == pytest.approx(total / trades, abs=2e-4)
    # by hand, day 0: 1 to 20 is 2.10, 21 and 22 add 0.43, two of the 19 with an
    # answer leave, of mean (2.10 - 0.03) / 19
    assert tool.expected("DIR", days, nets)[0][0] == pytest.approx(2.53 - 2 * 2.07 / 19)


def test_the_two_parts_add_up_to_the_difference():
    days = [
        day_of(at, {at % 20 + 1: True, 21: at % 2 == 0, 4: None}) for at in range(260)
    ]
    nets = nets_for(days)
    parts = tool.parts_of("DIR", days, nets)
    mine = [[fs.value(k[n]) for n in d.made["DIR"].names] for d, k in zip(days, nets)]
    base = [[fs.value(k[n]) for n in d.ranked[:20]] for d, k in zip(days, nets)]
    whole = fs.gap(mine, base)["mean"]
    assert parts["all"]["who_left"]["mean"] + parts["all"]["who_came"]["mean"] == (
        pytest.approx(whole)
    )
    # where nothing is a fraction it is first_screen's own series
    assert tool.rated(tool.added(mine)) == pytest.approx(fs.centred(mine))


# --- the discount ---------------------------------------------------------------------------


def test_the_discount_by_hand_and_never_below_one():
    def block(mine, theirs):
        return {
            "dates_out_a_name_a_year": mine,
            "random_year": {"dates_out_a_name_a_year": theirs},
        }

    assert tool.discount_of(block(9.0, 4.0)) == 1.5
    assert tool.discount_of(block(4.0, 9.0)) == 1.0
    assert set(tool.DISCOUNT) == set(tool.CODES) and min(tool.DISCOUNT.values()) == 1


def test_the_lower_of_the_two_scores_counts():
    assert tool.lower(3.0, 1.5) == 2.0
    assert tool.lower(3.0, 1.0) == 3.0
    assert tool.lower(-3.0, 1.5) == -3.0  # dividing would raise it


def test_the_discount_is_in_the_frozen_file(monkeypatch):
    before = tool.frozen(), tool.definitions_sha256()
    assert f"FINO {tool.DISCOUNT['FINO']}" in before[0]["control"]
    monkeypatch.setitem(tool.DISCOUNT, "FINO", 1.0)
    assert tool.frozen()["control"] != before[0]["control"]
    assert tool.definitions_sha256() != before[1]


# --- the calendar ------------------------------------------------------------------------------


def test_the_list_dates_are_the_sessions_from_the_first_look_back():
    first = AT
    start = first - tool.OFFICER_SESSIONS
    tool.same_sessions(SESSIONS, SESSIONS[:-1], first)  # no list on the last session
    tool.same_sessions(SESSIONS, SESSIONS[start:], first)  # before it: not read
    for gone in (start, first - 1, first, len(SESSIONS) - 5):
        listed = [d for d in SESSIONS if d != SESSIONS[gone]]
        with pytest.raises(tool.ScreenError, match="sessions"):
            tool.same_sessions(SESSIONS, listed, first)
        with pytest.raises(tool.ScreenError, match="sessions"):
            tool.same_sessions(listed, SESSIONS, first - (gone < first))


# --- the inventory ------------------------------------------------------------------------


def test_the_counts_and_how_deep_the_list_was_read(monkeypatch):
    days = [day_of(0, {1: True, 2: True, 21: True, 3: None}), day_of(1, {1: True})]
    counted = tool.counted(days, "DIR")
    assert counted["out"] == 3 and counted["a_day"] == 1.5
    assert counted["most_a_day"] == 2 and counted["missing_share"] == 1 / 40
    monkeypatch.setattr(tool, "SEEDS", 30)
    found = tool.inventory(days, days)["definitions"]["DIR"]
    assert found["deepest_rank"] == 23 and found["dates_past_rank_25"] == 0
    assert found["passed_over_a_day"] == 0.5 and found["dates_under_20"] == 0
    assert found["kept"] is False  # fewer than 2 a day


def test_what_can_be_told_apart_grows_with_the_names_out():
    few = [day_of(at, {1: True}) for at in range(3)]
    five = [day_of(at, {n: True for n in range(1, 6)}) for at in range(3)]
    assert tool.visible(five, "DIR")["stdev"] == pytest.approx(tool.KNOWN_STDEV)
    # by hand: 1 x 19 / 19 against 5 x 15 / 19
    assert tool.visible(few, "DIR")["stdev"] == pytest.approx(
        tool.KNOWN_STDEV * (19 / 75) ** 0.5
    )


def good_counts():
    one = {"kept": True, "dates_under_20": 0}
    return {
        "recount_dates": tool.RECOUNT_DATES,
        "recount": {c: {"out": n} for c, n in tool.RECOUNT.items()},
        "definitions": {
            c: {**one, "discount": tool.DISCOUNT[c], "out": tool.APPROVED[c]}
            for c in tool.CODES
        },
    }


def test_another_count_or_too_few_names_stop_the_run():
    assert tool.stopped_by(good_counts()) == []
    other = good_counts()
    other["recount"]["NOTE"]["out"] += 1
    other["definitions"]["DIR"]["kept"] = False
    other["definitions"]["FINO"]["dates_under_20"] = 1
    other["definitions"]["ACCR"]["discount"] += 0.0001
    other["definitions"]["NOTE"]["out"] -= 1
    assert len(tool.stopped_by(other)) == 5


# --- what is frozen, and the gate ------------------------------------------------------------


def test_the_first_screen_is_untouched():
    assert fs.definitions_sha256() == FIRST_SCREEN_SHA256


def test_the_definitions_are_the_approved_ones():
    """Any change of a rule, a number or a seed is another batch."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert tool.DECISION.endswith("2014#issuecomment-8278138872")


def test_no_option_changes_a_definition():
    options = {a.dest for a in tool._parser()._actions} - {"help"}
    assert options == {"db", "source", "out", "inventory", "freeze", "min_free_gb"}


def test_without_the_approval_or_its_freeze_no_return_is_read(tmp_path, monkeypatch):
    path = tmp_path / "freeze.json"
    monkeypatch.setattr(tool, "DECISION", "")
    assert "not approved" in tool.freeze_problems(path)[0]
    link = "https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-1"
    monkeypatch.setattr(tool, "DECISION", link)
    assert tool.freeze_problems(path)  # no file
    definition = tmp_path / "definitions.json"
    definition.write_text(json.dumps(tool.frozen()), encoding="utf-8")
    kept = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    assert kept["count"] == len(tool.CODES) and tool.freeze_problems(path) == []
    monkeypatch.setattr(tool, "SEEDS", 999)
    assert "not the freeze" in tool.freeze_problems(path)[0]


# --- the whole report ---------------------------------------------------------------------------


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
    count, sessions, day = 200, [], tool.LAST
    while len(sessions) < count + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    quote = market(RANKED, len(sessions))
    panel = SimpleNamespace(
        sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in RANKED}
    )
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    rng, days = random.Random(4), []
    for at in range(count):
        one = tool.Day(at, sessions[at], RANKED)
        for code in tool.CODES:
            mine = one.answers[code] = {
                n: (None, "financial") if rng.random() < 0.1
                else (rng.random() < 0.15, rng.choice(["sold", "diluted"]))
                for n in RANKED
            }  # fmt: skip
            one.made[code] = tool.exclude(RANKED, lambda n, m=mine: m[n][0] is True)
        days.append(one)
    fields, blocks, nets = tool.measured(ctx, days, lambda _text: None)
    for code, one in fields["results"].items():
        each = [t["each"][code]["score"] for t in blocks["twins"].values()]
        raw = min(each)
        assert len(each) == 2
        assert one["score"] == min(raw, raw / tool.DISCOUNT[code])
        assert blocks["definitions"][code]["scores"]["raw"] == raw
        swapped = fs.swapped_block(code, days, nets)["all"]  # the same two groups
        groups = blocks["definitions"][code]["who"]["all"]["groups"]
        assert (groups["out"], groups["in"]) == (swapped["out"], swapped["in"])
    assert fields["best_random_p95"] == max(
        t["threshold"] for t in blocks["twins"].values()
    )
    who = blocks["definitions"]["DIR"]["who"]["all"]["groups"]
    assert (
        who["out_sold"]["places"] + who["out_diluted"]["places"]
        == (who["out"]["places"])
    )
    assert "parts_all_20" in blocks["definitions"]["ACCR"]
    assert set(blocks["twins_all_20"]["day"]) == {"ACCR"}

    link = "https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-1"
    monkeypatch.setattr(tool, "DECISION", link)
    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2014-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    head = {
        "tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1},
        "inventory": {"definitions": {c: {"a_day": 3.0} for c in tool.CODES}},
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert all(tool.NAMES[code] in text for code in tool.CODES)
    assert text.count("\n## ") == 5
    tool.write_names(tmp_path, panel, days, nets)
    with (tmp_path / "names.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for code in tool.CODES:
        assert sum(int(r[f"{code}_held"]) for r in rows) == 20 * count
