"""#2027: the sixth cheap screen (tools/research/asset_growth_screen.py)."""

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

import asset_growth_screen as tool  # noqa: E402
import block_lone_screen as bl  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as gs  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round23_research as r23  # noqa: E402

SCREENS_BEFORE = {
    fs: "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166",
    es: "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710",
    bl: "324242139f94f0ddd1de9faf6516c282bd5317a6a9370f03071039325dd1fa82",
    gs: "cfc0a6db7c352e580992284e110a584fc1936fdc7d5770313a8b4acced419bc0",
}
DEFINITIONS_SHA256 = "30e11165d3e7256dd6d420be6285c9afe5951ddea52ac8a18a4474ba219fbab6"
LINK = "https://github.com/YiCheng0608/stock-lab/issues/2027#issuecomment-1"
CODES = (tool.CODE, tool.ASIDE)
RANKED = list(range(1, 26))  # H2's ranks 1 to 25
MONEY = frozenset({5, 6, 7, 25})
T = date(2016, 6, 1)
NOW, BEFORE = "2016-03-31", "2015-03-31"


def quarter(assets, known="2016-05-16", industry="ci") -> tool.Quarter:
    return tool.Quarter(known, assets, industry)


def grew(by, industry="ci") -> dict[str, tool.Quarter]:
    return {
        NOW: quarter(100.0 * (1 + by), industry=industry),
        BEFORE: quarter(100.0, "2015-05-15", industry),
    }


# --- the growth ------------------------------------------------------------------------


def test_the_same_quarter_a_year_before():
    older = {"2015-12-31": quarter(500.0, "2016-03-31")}
    assert tool.growth({1: grew(0.25) | older}, 1, T) == (pytest.approx(0.25), "")


@pytest.mark.parametrize(("known", "used"), [("2016-05-31", 0.5), ("2016-06-01", 0.1)])
def test_a_quarter_published_on_t_is_not_read(known, used):
    """The newest quarter of the day before is used instead."""

    quarters = {
        NOW: quarter(150.0, known), BEFORE: quarter(100.0, "2015-05-15"),
        "2015-12-31": quarter(110.0, "2016-03-31"),
        "2014-12-31": quarter(100.0, "2015-03-31"),
    }  # fmt: skip
    assert tool.growth({1: quarters}, 1, T)[0] == pytest.approx(used)


def test_the_year_before_must_be_published_too():
    late = grew(0.5) | {BEFORE: quarter(100.0, T.isoformat())}
    assert tool.growth({1: late}, 1, T) == (None, "no quarter a year before")


@pytest.mark.parametrize(("days", "why"), [(200, ""), (201, "old quarter")])
def test_a_quarter_that_ended_over_200_days_ago(days, why):
    day = date.fromisoformat(NOW) + timedelta(days=days)
    assert tool.growth({1: grew(0.5)}, 1, day)[1] == why


@pytest.mark.parametrize(
    ("quarters", "why"),
    [
        ({}, "no quarter"),
        *((grew(0.5, code), "financial") for code in r23.FINANCIAL_CODES),
        ({NOW: quarter(150.0)}, "no quarter a year before"),
        (grew(0.5) | {NOW: quarter(None)}, "no assets"),
        (grew(0.5) | {BEFORE: quarter(None, "2015-05-15")}, "no assets"),
        (grew(0.5) | {BEFORE: quarter(0.0, "2015-05-15")}, "no assets"),
    ],
)
def test_without_a_growth(quarters, why):
    assert why in tool.NO_GROWTH
    assert tool.growth({1: quarters}, 1, T) == (None, why)


def test_what_is_read():
    con = sqlite3.connect(":memory:")
    con.create_function("sl_json", 1, lambda text: text)
    con.execute("create table quarterly_statements (instrument_id, announcement_date, period_end, total_assets, data_json, source)")  # fmt: skip
    code, source = json.dumps({"industry_code": "fh"}), "mops_tifrs_zip"
    con.executemany(
        "insert into quarterly_statements values (?, ?, ?, ?, ?, ?)",
        [
            (1, "2016-05-16", NOW, 150.0, code, source),
            (1, "2016-08-15", "2016-06-30", 1.0, code, source),  # after the last day
            (1, "2016-03-31", "2015-12-31", 1.0, code, "twse_t187ap06_07"),
            (2, "2016-05-16", NOW, 9.0, None, source), (3, "2016-05-16", NOW, 1.0, None, source),
        ],
    )  # fmt: skip
    found = tool.read_quarters(con, {1, 2}, T)
    assert found == {1: {NOW: quarter(150.0, industry="fh")}, 2: {NOW: quarter(9.0, industry=None)}}  # fmt: skip


# --- the lists ------------------------------------------------------------------------


def one_day(growths) -> tool.Day:
    """A missing name is a financial company."""

    one = tool.Day(0, T, list(RANKED))
    quarters = {
        n: grew(growths[n]) if n in growths else grew(0.9, "basi") for n in RANKED
    }
    tool.leave_out([one], quarters)
    return one


def test_the_five_highest_leave_and_the_next_ranks_come_in_as_they_are():
    growths = {n: n / 100 for n in RANKED if n not in (5, 20)} | {21: 9.0, 22: 9.0}
    made = one_day(growths).made[tool.CODE]
    assert made.out == (15, 16, 17, 18, 19)
    assert made.into == (21, 22, 23, 24, 25)  # 21 and 22 grew more than any
    assert len(made.names) == 20 and made.source[21] == ("H2", 21)


def test_a_tie_goes_by_the_smaller_id_whatever_the_rank():
    growths = dict.fromkeys(RANKED, 0.1) | {18: 0.3}
    one = tool.Day(0, T, [*reversed(RANKED[:20]), *RANKED[20:]])
    tool.leave_out([one], {n: grew(by) for n, by in growths.items()})
    assert set(one.made[tool.CODE].out) == {18, 1, 2, 3, 4}
    assert tool.line(one) == (pytest.approx(0.1), True)
    assert tool.line(one_day({n: n / 100 for n in RANKED}))[1] is False


def test_a_day_with_fewer_than_five_known_loses_only_those():
    one = one_day({3: -0.5, 9: 0.2, 21: 0.9})
    made = one.made[tool.CODE]
    assert made.out == (3, 9) and made.into == (21, 22) and len(made.names) == 20
    none = one_day({})
    assert none.made[tool.CODE].out == () and tool.line(none) is None


def test_whom_the_twins_draw_from():
    one = one_day({n: n / 100 for n in RANKED if n not in MONEY})
    assert one.financial == MONEY
    assert one.made[tool.ASIDE] is one.made[tool.CODE]
    assert one.known(tool.CODE) == RANKED[:20]
    assert one.known(tool.ASIDE) == [n for n in RANKED[:20] if n not in MONEY]


def days_of(count, seed=3) -> list[tool.Day]:
    rng = random.Random(seed)
    days = []
    for at in range(count):
        one = one_day({n: rng.gauss(0.1, 0.2) for n in RANKED if n not in MONEY})
        one.at, one.day = at, date(2015, 1, 1) + timedelta(days=3 * at)
        days.append(one)
    days.append(one_day({1: 0.3, 2: 0.1}))  # fewer than five
    days[-1].at, days[-1].day = count, date(2019, 1, 2)
    return days


@pytest.mark.parametrize("kind", fs.KINDS)
@pytest.mark.parametrize("code", CODES)
def test_all_four_twins_take_as_many_out(code, kind):
    days = days_of(40)
    for seed in range(5):
        scores = fs.Scores(code, kind, seed)
        for d in days:
            gone = es.drawn(es.pool_of(code, d), len(d.made[code].out), scores.on(d.day))  # fmt: skip
            assert len(set(gone)) == len(d.made[tool.CODE].out)
            assert set(gone) <= set(RANKED[:20])
            assert code == tool.CODE or not set(gone) & d.financial


def test_the_seed_is_the_frozen_one():
    frozen = tool.frozen()
    assert fs.Scores(tool.CODE, "year", 4).key == "2004:AG:year:4"
    assert frozen["seed"] == 2004
    assert "種子字串 2004:<AG｜AGNF>:<day｜year>:<0～999>" in frozen["control"]


# --- the inventory and the gate ---------------------------------------------------------


def test_the_counts(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 20)
    days = days_of(60)
    found = tool.inventory(days)
    assert found["out"] == 5 * 60 + 2
    assert found["dates_under_5_out"] == {"2019-01-02": 2}
    assert found["dates_under_20"] == 0 and found["dates_tied_at_the_line"] == 0
    assert sum(found["why"].values()) == found["places"] == 20 * 61
    assert found["why"]["financial"] == found["financial"]["top_20"] == 3 * 60 + 18
    assert found["known_share"] == pytest.approx((17 * 60 + 2) / (20 * 61))
    assert found["financial"]["out"] == 0
    for pool in found["pools"].values():
        sure = pool["visible"]
        assert pool["discount"] >= 1
        assert sure["to_pass_a_name_out"] < sure["four_in_five_a_name_out"]


def test_another_count_stops_the_run():
    good = {
        "signal_dates": 1262, "out": 6308, "dates_under_5_out": {"a": 4, "b": 4},
        "dates_under_20": 0, "known_share": 0.7,
        "pools": {code: {"discount": cut} for code, cut in tool.DISCOUNT.items()},
    }  # fmt: skip
    assert tool.stopped_by(good) == []
    worse = {
        "signal_dates": 1261, "out": 6307, "dates_under_5_out": {}, "dates_under_20": 1,
        "known_share": 0.699, "pools": good["pools"] | {"AGNF": {"discount": 9.0}},
    }  # fmt: skip
    for key, other in worse.items():
        assert len(tool.stopped_by({**good, key: other})) == 1


# --- what is frozen ---------------------------------------------------------------------


def test_the_screens_before_are_untouched():
    for module, digest in SCREENS_BEFORE.items():
        assert module.definitions_sha256() == digest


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
        (tool, "LEAST_KNOWN", 0.5),
        (tool, "DISCOUNT", {"AG": 9.0, "AGNF": 1.0}),
        (tool, "growth", lambda *_args: (None, "")),
        (tool, "highest", lambda *_args: []),
        (tool, "to_pass", lambda *_args: 0.0),
        (es, "STALE_DAYS", 199),
        (es, "SEEDS", 999),
        (es, "drawn", lambda pool, count, score: list(pool)[:count]),
        (es, "parts_of", lambda *_args: {}),
        (es, "CHANGE", {}),
        (r23, "FINANCIAL_CODES", ("fh",)),
        (gs, "FLOOR", 1.7),
        (gs, "judged", lambda *_args: {}),
        (bl, "arm", lambda *_args: []),
        (fs, "DESIGN", "2005"),
        (fs, "replace_names", lambda ranked, leaving: None),
        (fs, "value", lambda net: None if net is None else net.value + 1),
        (fs, "same_as_864", lambda *_args: {}),
        (er, "load_context", lambda *_args: None),
        (mg, "intervals", lambda *_args: {}),
        (pr, "FEE", 0.0),
        (pr, "sale_proceeds", lambda units, price: units * price),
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
    assert tool.DECISION.endswith("2027#issuecomment-8301818304")


def test_the_hash_holds_no_address():
    assert " at 0x" not in json.dumps(tool.covered(), ensure_ascii=False)


def test_without_the_approval_or_its_freeze_no_return_is_read(tmp_path, monkeypatch):
    path = tmp_path / "freeze.json"
    monkeypatch.setattr(tool, "DECISION", "")
    assert "not approved" in tool.freeze_problems(path)[0]
    monkeypatch.setattr(tool, "DECISION", LINK)
    assert tool.freeze_problems(path)  # no file
    kept = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    assert kept["count"] == 1 and tool.freeze_problems(path) == []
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
    monkeypatch.setattr(es, "SEEDS", 3)
    monkeypatch.setattr(fs, "MIN_PAIRS", 80)
    monkeypatch.setattr(tool, "DISCOUNT", {"AG": 1.3, "AGNF": 1.5})
    monkeypatch.setattr(tool, "DECISION", LINK)
    days = days_of(199)
    sessions, day = [], tool.LAST
    while len(sessions) < len(days) + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    quote = market(RANKED, len(sessions))
    panel = SimpleNamespace(sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in RANKED})  # fmt: skip
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    for d in days:
        d.day = sessions[d.at]
    fields, blocks, nets = tool.measured(ctx, days, lambda _text: None)
    result, block = fields["results"][tool.CODE], blocks["definition"]
    scores = [block[code]["scores"] for code in CODES]
    assert fields["best_random_p95"] == max(2.25, *(one["bar"] for one in scores))
    assert result["score"] == min(
        min(one["raw"], one["raw"] / cut)
        for one, cut in zip(scores, (1.3, 1.5), strict=True)
    )
    share = (5 * 199 + 2) / (20 * 200)
    for code, cut in zip(CODES, (1.3, 1.5), strict=True):
        for key, gap in (("parts", "gaps"), ("win_parts", "win_gaps")):
            for half in es.HALF:
                part = block[code][key][half]
                both = part["who_left"]["mean"] + part["who_came"]["mean"]
                assert both == pytest.approx(block[gap][half]["mean"])
        stdev = block[code]["twins"]["year"]["each"][code]["stdev"]
        assert block[code]["to_pass_a_name_out"] == pytest.approx(
            fields["best_random_p95"] * cut * stdev / share
        )
    # the definition by hand: every trade of every list
    held = [known[n] for d, known in zip(days, nets, strict=True) for n in d.made[tool.CODE].names]  # fmt: skip
    values = [v.value for v in held if v is not None]
    assert block["groups"]["all"]["net"] == pytest.approx(sum(values) / len(values))
    aside = block[tool.ASIDE]["who"]["all"]["groups"]
    assert aside["no_answer"]["places"] == 3 * 199 + 18
    assert block["without_financials"]["all"]["H2"]["places"] == 17 * 199 + 2

    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2027-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    head = {
        "tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1},
        "inventory": {"a_day": 5.0},
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert block["reads"] in text and text.count("\n## ") == 6
    tool.write_names(tmp_path, "names.csv", panel, days, nets)
    tool.write_names(tmp_path, "seats.csv", panel, days)
    for name in ("names.csv", "seats.csv"):
        with (tmp_path / name).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert ("net" in rows[0]) == (name == "names.csv")
        assert sum(int(r["held"]) for r in rows) == 20 * len(days)
        assert sum(int(r["out"]) for r in rows) == 5 * 199 + 2
