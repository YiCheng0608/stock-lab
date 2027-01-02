"""#2029: the seventh cheap screen (tools/research/revenue_f2_screen.py)."""

from __future__ import annotations

import ast
import csv
import hashlib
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
import evidence_lib as lib  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import feature_evidence as features  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as gs  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402
import revenue_f2_screen as tool  # noqa: E402
import round5_research as r5  # noqa: E402
import round10_research as r10  # noqa: E402
import strategy_stack as ss  # noqa: E402

SCREENS_BEFORE = {
    fs: "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166",
    es: "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710",
    bl: "324242139f94f0ddd1de9faf6516c282bd5317a6a9370f03071039325dd1fa82",
    gs: "cfc0a6db7c352e580992284e110a584fc1936fdc7d5770313a8b4acced419bc0",
    ag: "30e11165d3e7256dd6d420be6285c9afe5951ddea52ac8a18a4474ba219fbab6",
    r10: "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9",  # as #944 ran
}
DEFINITIONS_SHA256 = "71b68496d5e833f27f7979f9f4481983bc7982f3925d7767afae1bbbb74e347e"
LINK = "https://github.com/YiCheng0608/stock-lab/issues/2029#issuecomment-1"
CODE = tool.CODE
RANKED = list(range(1, 26))  # F2's ranks 1 to 25
T = date(2016, 6, 15)
EVE = T - timedelta(days=1)  # the name's bar before T


# --- the signal ------------------------------------------------------------------------


def series(*revenues, day=T) -> lib.Series:
    """``revenues``: (announced, month, revenue, a year before)."""

    dates = [day - timedelta(days=1), day]
    return SimpleNamespace(
        dates=dates,
        position={d: at for at, d in enumerate(dates)},
        revenues=sorted(revenues, key=lambda row: row[0]),
    )


def asked(item, day=T):
    return fs.signal(tool.SIGNAL, item, item.position[day])


def test_the_condition_is_the_first_screens():
    assert (tool.SIGNAL, tool.SIGN) == fs.EXCLUSIONS["REV"] == ("revenue_yoy", -1)
    assert fs.SIGNALS[tool.SIGNAL] is features.revenue_yoy
    assert tool.SWAP == 5 and lib.REVENUE_STALE_DAYS == 80


@pytest.mark.parametrize(("announced", "want"), [(EVE, 0.5), (T, -0.1)])
def test_a_month_announced_on_t_is_not_read(announced, want):
    april = (date(2016, 5, 10), date(2016, 4, 1), 90.0, 100.0)
    may = (announced, date(2016, 5, 1), 150.0, 100.0)
    assert asked(series(april, may)) == pytest.approx(want)


@pytest.mark.parametrize(("days", "known"), [(80, True), (81, False)])
def test_a_month_more_than_80_days_back_has_no_value(days, known):
    month = date(2016, 4, 1)
    day = month + timedelta(days=days + 1)  # the bar before is ``days`` after
    item = series((date(2016, 5, 10), month, 90.0, 100.0), day=day)
    assert (asked(item, day) is not None) == known


@pytest.mark.parametrize("prior", [None, 0.0, -5.0])
def test_without_a_year_before_there_is_no_value(prior):
    assert asked(series((date(2016, 6, 10), date(2016, 5, 1), 90.0, prior))) is None


# --- the lists ------------------------------------------------------------------------


def one_day(values, day=T, at=0) -> tool.Day:
    """A missing name has no value."""

    one = tool.Day(at, day, list(RANKED), sectors=dict.fromkeys(RANKED, "14"))
    one.values = {n: values.get(n) for n in RANKED[:20]}
    tool.leave_out(one)
    return one


def test_the_five_lowest_leave_and_the_next_ranks_come_in_as_they_are():
    made = one_day({n: n / 100 for n in RANKED if n != 1} | {20: -0.9}).made[CODE]
    assert made.out == (2, 3, 4, 5, 20)  # 1 has no value and stays
    assert made.into == (21, 22, 23, 24, 25)
    assert len(made.names) == 20 and made.source[25][1] == 25


def test_a_tie_goes_by_the_hash_of_the_day():
    made = one_day(dict.fromkeys(RANKED, 0.1)).made[CODE]
    first = sorted(RANKED[:20], key=lambda n: pr.tie_break(T, n))[:5]
    assert set(made.out) == set(first) != set(RANKED[:5])


def test_a_day_with_fewer_than_five_values_loses_only_those():
    one = one_day({3: 0.5, 9: 0.2})
    made = one.made[CODE]
    assert made.out == (3, 9) and made.into == (21, 22) and len(made.names) == 20
    assert one_day({}).made[CODE].out == ()


def days_of(count, seed=3) -> list[tool.Day]:
    rng, days = random.Random(seed), []
    for at in range(count):
        values = {n: rng.gauss(0.1, 0.2) for n in RANKED if n not in (5, 6)}
        days.append(one_day(values, date(2015, 1, 1) + timedelta(days=3 * at), at))
    days.append(one_day({1: 0.3, 2: 0.1}, date(2019, 1, 2), count))  # fewer than five
    return days


@pytest.mark.parametrize("kind", fs.KINDS)
def test_both_twins_take_as_many_out_of_those_with_a_value(kind):
    days = days_of(40)
    for seed in range(5):
        scores = fs.Scores(CODE, kind, seed)
        assert scores.key == f"2004:REVF:{kind}:{seed}"
        for d in days:
            pool = es.pool_of(CODE, d)
            assert pool == [n for n in RANKED[:20] if d.values[n] is not None]
            gone = es.drawn(pool, len(d.made[CODE].out), scores.on(d.day))
            assert len(set(gone)) == len(d.made[CODE].out) and set(gone) <= set(pool)


def test_the_ranks_are_f2s_and_must_be_the_stored_ones(monkeypatch, tmp_path):
    """``build`` from the ranker: 25 ranks, the bar before T, the stored 20."""

    db = tmp_path / "r.db"
    con = sqlite3.connect(db)
    con.execute("create table instruments (id, industry)")
    con.executemany("insert into instruments values (?, ?)", [(n, "28") for n in RANKED])  # fmt: skip
    con.commit()
    con.close()
    sessions = [EVE, T]
    low = {n: series((EVE, date(2016, 5, 1), 100.0 + n, 100.0)) for n in RANKED}
    panel = SimpleNamespace(sessions=sessions, symbols={}, series=low)
    stored = {T: RANKED[:20]}
    monkeypatch.setattr(fs, "stored_lists", lambda *_args: {"F2": stored})
    monkeypatch.setattr(fs, "window", lambda _sessions: (1, 1))
    monkeypatch.setattr(lib, "universe", lambda *_args: "members")
    monkeypatch.setattr(
        lib, "connect_read_only", lambda path: sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    )  # fmt: skip

    def ranker(_ctx, spec, day, members):
        assert spec is r10.HYPOTHESES["F2"] and (day, members) == (T, "members")
        return r10.Ranked([(n, {}, "") for n in range(1, 31)])

    monkeypatch.setattr(r10, "rank_f2", ranker)
    (one,) = tool.build(SimpleNamespace(panel=panel), db, tmp_path)
    assert one.ranked == RANKED and one.made[CODE].out == (1, 2, 3, 4, 5)
    assert one.sectors[25] == "28"
    stored[T] = [2, 1, *RANKED[2:20]]
    with pytest.raises(tool.ScreenError, match="not #944's"):
        tool.build(SimpleNamespace(panel=panel), db, tmp_path)


# --- the inventory and the gate ---------------------------------------------------------


def test_the_counts(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 20)
    found = tool.inventory(days_of(60))
    assert found["out"] == 5 * 60 + 2 and found["missing"] == 2 * 60 + 18
    assert found["dates_under_5_out"] == 1 and found["dates_under_20"] == 0
    assert found["dates_tied_at_the_line"] == 0
    assert found["sectors"]["out"] == {"建材營造": 1.0, "金融保險": 0.0}
    sure = found["visible"]
    assert found["discount"] >= 1
    assert sure["to_pass_a_name_out"] < sure["four_in_five_a_name_out"]


def test_a_tie_at_the_line_is_counted(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 2)
    tied = [one_day(dict.fromkeys(RANKED, 0.1)), one_day({1: 0.1, 2: 0.1})]
    assert tool.inventory(tied)["dates_tied_at_the_line"] == 1


def test_another_count_stops_the_run():
    good = {
        "signal_dates": 1262, "out": 6310, "missing": 1223, "dates_under_5_out": 0,
        "dates_under_20": 0, "discount": tool.DISCOUNT,
    }  # fmt: skip
    assert tool.stopped_by(good) == []
    for key in good:
        assert len(tool.stopped_by({**good, key: 9})) == 1


# --- F2 again ------------------------------------------------------------------------------


def test_one_differing_cell_of_f2_stops(monkeypatch, tmp_path):
    source, out = tmp_path / "source", tmp_path / "out"
    folder = source / "944/exploration/F2"
    folder.mkdir(parents=True)
    for name, heads in tool.CELLS.items():
        mg.write_rows(folder / name, list(heads), [["1"] * len(heads)] * 2)
    with pytest.raises(tool.ScreenError, match="not the stored file"):
        tool.same_as_944(None, None, source, out)
    digests = {
        f"944/exploration/F2/{name}": hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in tool.CELLS
    }  # fmt: skip
    monkeypatch.setattr(ss, "FILES", digests)
    cell, calls = ["1"], []

    def write(to, column, _result, _panel, money):
        assert column == "F2" and money
        for name, heads in tool.CELLS.items():
            last = cell if name == "trades.csv" else ["1"]
            mg.write_rows(to / name, list(heads), [["1"] * len(heads), ["1"] * (len(heads) - 1) + last])  # fmt: skip

    monkeypatch.setattr(ss, "write_run", write)
    monkeypatch.setattr(r10, "run_one", lambda *args: calls.append(args[2:]) or {"window": {"days": 2}})  # fmt: skip
    ctx = SimpleNamespace(panel=None)
    assert tool.same_as_944(ctx, None, source, out) == {"days": 2}
    assert calls == [("F2", "exploration")]
    cell[0] = "2"
    with pytest.raises(tool.ScreenError, match="trades.csv: 1 rows differ"):
        tool.same_as_944(ctx, None, source, out)


# --- the words -------------------------------------------------------------------------------


def gap_of(mean, main, wide):
    both = {"main": main, "wide": wide}
    return {"mean": mean, "interval": {k: {"low": a, "high": b} for k, (a, b) in both.items()}}  # fmt: skip


@pytest.mark.parametrize(
    ("score", "raw", "halves", "gap", "says"),
    [
        (2.3, 2.3, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "提名，最多到前瞻觀察"),
        (2.25, 2.25, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "沒過 2.25 的下限"),
        (2.3, 2.3, (0.1, 0.0), (0.1, (-1, 1), (-1, 1)), "沒有都比 F2 高"),
        (1.0, 2.3, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "折扣後沒過線"),
        (1.0, 1.0, (0.1, 0.1), (0.1, (-1, 1), (-1, 1)), "分數沒過線，不提名"),
        (-3.0, -3.0, (-1, -1), (-1.0, (-2, -0.1), (-2, 0.1)), "分數沒過線，不提名"),
        (-3.0, -3.0, (-1, -1), (-1.0, (-2, -0.1), (-2, -0.1)), "換到 F2 沒有重現"),
    ],
)
def test_what_is_said_is_fixed(score, raw, halves, gap, says):
    result = {"score": score, "first_delta": halves[0], "second_delta": halves[1]}
    scores = {"raw": raw, "p95": 1.6, "bar": 2.25}
    assert says in tool.reading(result, scores, gap_of(*gap))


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
        (tool, "DISCOUNT", 9.0),
        (tool, "APPROVED_MISSING", 0),
        (tool, "leave_out", lambda _one: None),
        (tool, "differences", lambda *_args: []),
        (tool, "worse", lambda _gap: False),
        (fs, "exclude", lambda *_args: None),
        (fs, "signal", lambda *_args: 0.0),
        (fs, "SIGNALS", {"revenue_yoy": lambda *_args: 0.0}),
        (fs, "DESIGN", "2005"),
        (fs, "value", lambda net: None if net is None else net.value + 1),
        (features, "revenue_yoy", lambda *_args: 0.0),
        (features, "_revenues_known", lambda *_args: []),
        (features, "_yoy", lambda *_args: 0.0),
        (lib, "REVENUE_STALE_DAYS", 81),
        (pr, "tie_break", lambda *_args: ""),
        (pr, "FEE", 0.0),
        (r10, "rank_f2", lambda *_args: None),
        (r10, "HYPOTHESES", {}),
        (r10, "vol_720", lambda *_args: 0.0),
        (r10, "RANK_WEIGHTS", (2, 1)),
        (r5, "cash_yield_parts", lambda *_args: None),
        (es, "SEEDS", 999),
        (es, "drawn", lambda pool, count, score: list(pool)[:count]),
        (es, "parts_of", lambda *_args: {}),
        (gs, "FLOOR", 1.7),
        (gs, "judged", lambda *_args: {}),
        (ag, "won", lambda _net: 1.0),
        (ss, "FILES", {}),
        (er, "load_context", lambda *_args: None),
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
    assert tool.DECISION.endswith("2029#issuecomment-8311254132")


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
    monkeypatch.setattr(tool, "DISCOUNT", 1.3)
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
    result, block = fields["results"][CODE], blocks["definition"]
    each = [one["each"][CODE]["score"] for one in block["twins"].values()]
    bars = [one["threshold"] for one in block["twins"].values()]
    assert fields["best_random_p95"] == max(2.25, *bars)
    assert result["score"] == min(min(each), min(each) / 1.3)
    for key, gap in (("parts", "gaps"), ("win_parts", "win_gaps")):
        for half in es.HALF:
            part = block[key][half]
            both = part["who_left"]["mean"] + part["who_came"]["mean"]
            assert both == pytest.approx(block[gap][half]["mean"])
    stdev = block["twins"]["year"]["each"][CODE]["stdev"]
    assert block["to_pass_a_name_out"] == pytest.approx(
        fields["best_random_p95"] * 1.3 * stdev / ((5 * 199 + 2) / (20 * 200))
    )
    # both lists by hand: every trade
    for names, group in (
        (lambda d: d.made[CODE].names, block["groups"]),
        (lambda d: d.ranked[:20], blocks["F2"]["groups"]),
    ):
        held = [k[n] for d, k in zip(days, nets, strict=True) for n in names(d)]
        values = [v.value for v in held if v is not None]
        assert group["all"]["net"] == pytest.approx(sum(values) / len(values))
    assert block["who"]["all"]["groups"]["no_answer"]["places"] == 2 * 199 + 18

    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2029-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    head = {
        "tool_commit": "x", "definitions_sha256": "y", "f2_again": {"days": 1},
        "inventory": {"a_day": 5.0},
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert block["reads"] in text and text.count("\n## ") == 5
    tool.write_names(tmp_path, "names.csv", panel, days, nets)
    tool.write_names(tmp_path, "seats.csv", panel, days)
    for name in ("names.csv", "seats.csv"):
        with (tmp_path / name).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert ("net" in rows[0]) == (name == "names.csv")
        assert sum(int(r["held"]) for r in rows) == 20 * len(days)
        assert sum(int(r["out"]) for r in rows) == 5 * 199 + 2
