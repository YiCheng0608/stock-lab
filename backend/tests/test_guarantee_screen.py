"""#2025: the fifth cheap screen (tools/research/guarantee_screen.py)."""

from __future__ import annotations

import csv
import json
import os
import random
import re
import sqlite3
import statistics
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "research"))

import block_lone_screen as bl  # noqa: E402
import exclude_screen as es  # noqa: E402
import explore_research as er  # noqa: E402
import first_screen as fs  # noqa: E402
import guarantee_screen as tool  # noqa: E402
import momentum_gap as mg  # noqa: E402
import portfolio_research as pr  # noqa: E402

SCREENS_BEFORE = {
    fs: "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166",
    es: "c059242a2ce730abc3026c351c1ad45a1ca465e298d5103277c6c16d12a19710",
    bl: "324242139f94f0ddd1de9faf6516c282bd5317a6a9370f03071039325dd1fa82",
}
DEFINITIONS_SHA256 = "cfc0a6db7c352e580992284e110a584fc1936fdc7d5770313a8b4acced419bc0"
LINK = "https://github.com/YiCheng0608/stock-lab/issues/2025#issuecomment-1"
CODES = (tool.CODE, tool.ASIDE)

RANKED = list(range(1, 41))  # H2's ranks 1 to 40
MONEY = frozenset({5, 6, 7, 25})
SESSIONS = [
    day
    for n in range(500)
    if (day := date(2015, 1, 1) + timedelta(days=n)).weekday() < 5
]
AT = 300
T = SESSIONS[AT]


# --- the subject ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title",
    [
        "公告本公司背書保證達公告標準",
        "公告本公司對子公司背書保證金額達淨值百分之五十以上",
        "依公開發行公司資金貸與及背書保證處理準則第二十五條第一項第二款公告",
        "依「資金貸與他人及為他人背書保證作業處理準則」第２５條 第1項公告",  # full width
        "依資金貸與及背書保證處理準則第廿五條公告",
    ],
)
def test_a_guarantee_of_its_own(title):
    assert tool.announced(title)


@pytest.mark.parametrize(
    "title",
    [
        "依公開發行公司資金貸與及背書保證處理準則第二十二條第一項公告",  # lending
        "依公開發行公司資金貸與及背書保證處理準則公告",  # the law's name alone
        "公告本公司資金貸與他人達公告標準",
        "依證券交易法第25條公告",  # another law
        "補充公告本公司背書保證達公告標準",
        "更正本公司背書保證金額",
        "修正依資金貸與及背書保證處理準則第二十五條之公告",
        "代子公司公告背書保證達公告標準",
        "代重要子公司某某公司公告背書保證",
        "本公司之子公司公告背書保證達公告標準",
        "",
        None,
    ],
)
def test_lending_the_law_alone_amendments_and_subsidiaries_are_not(title):
    assert not tool.announced(title)


def test_what_is_read_and_a_company_that_changed_exchange():
    """Name 1 is the TWSE id of a company that was name 2 on TPEx: the old days are
    stored under both, so neither list of H2 loses them."""

    con = sqlite3.connect(":memory:")
    con.execute("create table events (instrument_id, event_date, event_type, title, source)")  # fmt: skip
    good, kind, source = "公告本公司背書保證", "material_information", "mops_material_information"  # fmt: skip
    con.executemany(
        "insert into events values (?, ?, ?, ?, ?)",
        [
            (1, "2015-03-02", kind, good, source), (2, "2015-03-02", kind, good, source),
            (1, "2015-02-02", kind, good, source), (1, "2015-02-02", kind, good + "二", source),
            (1, "2015-03-03", kind, "公告本公司董事會決議", source),
            (1, "2015-03-04", "other", good, source), (1, "2015-03-05", kind, good, "x"),
            (1, "2014-12-31", kind, good, source), (1, "2015-12-31", kind, good, source),
            (3, "2015-03-02", kind, good, source),  # not asked for
        ],
    )  # fmt: skip
    found = tool.read_announcements(con, {1, 2}, date(2015, 1, 1), date(2015, 12, 30))
    assert found == {1: ["2015-02-02", "2015-03-02"], 2: ["2015-03-02"]}


# --- the lists ------------------------------------------------------------------------


def one_day(known, financial=frozenset()) -> tool.Day:
    one = tool.Day(AT, T, list(RANKED), financial=financial)
    tool.warn([one], SESSIONS, known)
    return one


@pytest.mark.parametrize(
    ("at", "leaves"),
    [(AT, False), (AT - 1, True), (AT - 240, True), (AT - 241, False), (AT + 1, False)],
)
def test_only_the_240_sessions_before_t_count(at, leaves):
    one = one_day({1: [SESSIONS[at].isoformat()]})
    assert (1 in one.made[tool.CODE].out) == leaves


def test_the_next_ranks_pass_the_same_condition():
    day = [SESSIONS[AT - 9].isoformat()]
    one = one_day({n: day for n in (2, 20, 21, 23)})
    made = one.made[tool.CODE]
    assert made.out == (2, 20) and made.into == (22, 24)
    assert len(made.names) == 20 and made.source[24] == ("H2", 24)
    assert one.known(tool.CODE) == RANKED[:20]  # no announcement is an answer


def test_the_listed_twins_leave_the_financial_companies_in():
    day = [SESSIONS[AT - 9].isoformat()]
    one = one_day({2: day, 7: day}, MONEY)
    assert one.made[tool.ASIDE] is one.made[tool.CODE]
    assert one.made[tool.CODE].out == (2, 7)
    # a financial company that did announce can be drawn: it did leave
    assert one.known(tool.ASIDE) == [n for n in RANKED[:20] if n not in (5, 6)]


def test_eighty_ranks_that_do_not_fill_the_list_stop_the_run():
    one = tool.Day(AT, T, list(range(1, 81)))
    day = [SESSIONS[AT - 9].isoformat()]
    with pytest.raises(tool.ScreenError):
        tool.warn([one], SESSIONS, {n: day for n in range(10, 81)})


def days_of(count, seed=3) -> list[tool.Day]:
    rng = random.Random(seed)
    days = []
    for at in range(count):
        one = tool.Day(AT, T, list(RANKED), financial=MONEY)
        recent = [SESSIONS[AT - 5].isoformat()]
        tool.warn([one], SESSIONS, {n: recent for n in RANKED if rng.random() < 0.2})
        one.at, one.day = at, SESSIONS[at]
        days.append(one)
    return days


@pytest.mark.parametrize("kind", fs.KINDS)
@pytest.mark.parametrize("code", CODES)
def test_both_draws_take_as_many_out(code, kind):
    days = days_of(40)
    for seed in range(5):
        scores = fs.Scores(code, kind, seed)
        for d in days:
            count = len(d.made[tool.CODE].out)
            gone = es.drawn(es.pool_of(code, d), count, scores.on(d.day))
            assert len(set(gone)) == count and set(gone) <= set(RANKED[:20])


def test_the_seed_is_the_frozen_one():
    frozen = tool.frozen()
    assert fs.Scores("GUAR", "year", 4).key == "2004:GUAR:year:4"
    assert frozen["seed"] == 2004
    assert "種子字串 2004:<GUAR｜NONFIN>:<day｜year>:<0～999>" in frozen["control"]


# --- the inventory and the gate ---------------------------------------------------------


def test_the_counts(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 20)
    days = days_of(60)
    found = tool.inventory(days)
    gone = [n for d in days for n in d.made[tool.CODE].out]
    assert found["out"] == len(gone)
    assert found["financial"]["out"] == sum(n in MONEY for n in gone)
    assert found["financial"]["top_20"] == 3 * len(days)
    assert found["dates_out_a_name_a_year"] == pytest.approx(
        len(gone) / len({(d.day.year, n) for d in days for n in d.made[tool.CODE].out})
    )
    assert found["discount"] >= 1 and found["missing_share"] == 0
    sure = found["visible"]
    assert sure["to_pass_a_name_out"] < sure["four_in_five_a_name_out"]


def test_another_count_stops_the_run():
    good = {
        "signal_dates": 1262, "out": 5224, "discount": 1.072, "aside": {"discount": 1.1667},
        "dates_under_20": 0, "kept": True,
    }  # fmt: skip
    assert tool.stopped_by(good) == []
    for key, other in (("signal_dates", 1261), ("out", 5223), ("discount", 9.0), ("aside", {"discount": 9.0}), ("dates_under_20", 1), ("kept", False)):  # fmt: skip
        assert len(tool.stopped_by({**good, key: other})) == 1


def test_the_screens_before_are_untouched():
    for module, digest in SCREENS_BEFORE.items():
        assert module.definitions_sha256() == digest


@pytest.mark.parametrize(
    ("module", "name", "other"),
    [
        (tool, "LAW", re.compile("x")),
        (tool, "ARTICLE", re.compile("x")),
        (tool, "SUBSIDIARY", re.compile("x")),
        (tool, "AMENDED", re.compile("x")),
        (tool, "LOOKBACK", 239),
        (tool, "FLOOR", 1.7),
        (tool, "DISCOUNT", {"GUAR": 1.0, "NONFIN": 1.0}),
        (tool, "announced", lambda title: True),
        (es, "SEEDS", 999),
        (es, "drawn", lambda pool, count, score: list(pool)[:count]),
        (es, "CHANGE", {}),
        (bl, "arm", lambda *_args: []),
        (fs, "DESIGN", "2005"),
        (fs, "MIN_PAIRS", 1),
        (fs, "value", lambda net: None if net is None else net.value + 1),
        (fs, "same_as_864", lambda *_args: {}),  # #2017's hash left these three out
        (er, "load_context", lambda *_args: None),
        (er, "LOAD_FROM", date(2000, 1, 1)),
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
    assert f"{module.__name__}.{name}" in tool.covered()
    monkeypatch.setattr(module, name, other)
    assert tool.definitions_sha256() != before


def test_the_definition_has_the_approved_hash():
    """Any change of a rule, a number or a seed is another batch."""

    assert tool.definitions_sha256() == DEFINITIONS_SHA256
    assert tool.DECISION.endswith("2025#issuecomment-8299817028")


def test_the_hash_holds_no_address():
    assert " at 0x" not in json.dumps(tool.covered(), ensure_ascii=False)


def test_no_option_changes_the_definition():
    options = {a.dest for a in es._parser()._actions} - {"help"}
    assert options == {"db", "source", "out", "inventory", "freeze", "min_free_gb"}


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


# --- the score ------------------------------------------------------------------------------


def scores_of(raw, discount, bar=1.7):
    return {"raw": raw, "score": es.lower(raw, discount), "bar": bar}


def test_what_a_result_reads_is_fixed():
    both = {"first_delta": 0.1, "second_delta": 0.1}

    def reads(mine, aside, result=both):
        return tool.reading(result, {tool.CODE: mine, tool.ASIDE: aside})

    good = scores_of(3.0, 1.2)
    assert reads(good, good).startswith("提名")
    assert "折扣後沒過" in reads(good, scores_of(2.3, 1.5))
    assert "金融股比較多" in reads(good, scores_of(1.0, 1.2))
    assert "沒過線" in reads(good, good | {"bar": 3.5})  # the highest bar is for both
    assert reads(scores_of(1.0, 1.0), good) == "分數沒過線，不提名"
    between = "過了單一定義的門檻，沒過 2.25 的下限，不提名"  # decision 8299817028
    for score in (1.71, 2.25):  # the floor itself is not past it
        assert reads(good, scores_of(score, 1.0)) == between
    assert reads(good, scores_of(2.26, 1.0)).startswith("提名")
    assert reads(good, scores_of(1.7, 1.0)) != between
    one = {"first_delta": 0.1, "second_delta": -0.1}
    assert "前半、後半" in reads(good, good, one)


def test_the_bar_of_one_definition_is_its_own_twins(monkeypatch):
    monkeypatch.setattr(es, "SEEDS", 100)
    days = days_of(30)
    nets = nets_for(days)
    found = tool.scored(tool.CODE, days, nets, 0.0, 0.05)
    for kind, one in found.items():
        mine = one["each"][tool.CODE]
        deltas = es.twin_deltas(tool.CODE, kind, days, nets, 0.0)
        spread = statistics.stdev(deltas)
        assert one["threshold"] == pytest.approx(
            (fs.percentile_95(deltas) - statistics.fmean(deltas)) / spread
        )
        assert mine["score"] == pytest.approx((0.05 - mine["mean"]) / spread)
    judged = tool.judged(tool.CODE, found, 1.5)
    assert judged["bar"] == max(one["threshold"] for one in found.values())
    assert judged["raw"] == min(judged["each"].values())
    assert judged["score"] == min(judged["raw"], judged["raw"] / 1.5)


def nets_for(days, seed=1):
    rng = random.Random(seed)
    return [
        {n: None if rng.random() < 0.1 else fs.Net(rng.gauss(0.02, 0.2)) for n in RANKED}
        for _ in days
    ]  # fmt: skip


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
    monkeypatch.setattr(tool, "DISCOUNT", {"GUAR": 1.3, "NONFIN": 1.5})
    monkeypatch.setattr(tool, "DECISION", LINK)
    count, sessions, day = 200, [], tool.LAST
    while len(sessions) < count + tool.HOLD + 1:
        if day.weekday() < 5:
            sessions.append(day)
        day -= timedelta(days=1)
    sessions.reverse()
    quote = market(RANKED, len(sessions))
    panel = SimpleNamespace(sessions=sessions, symbols={n: ("TWSE", str(n), "") for n in RANKED})  # fmt: skip
    ctx = SimpleNamespace(market=SimpleNamespace(panel=panel, quote=quote), quote=quote)
    days = days_of(count)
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
    for code in CODES:
        part = block[code]["parts"]["all"]
        both = part["who_left"]["mean"] + part["who_came"]["mean"]
        assert both == pytest.approx(result["mean_delta"])
    groups = block[tool.CODE]["who"]["all"]["groups"]
    aside = block[tool.ASIDE]["who"]["all"]["groups"]
    assert groups["out"]["places"] == groups["in"]["places"] == aside["out"]["places"]
    assert groups["stayed"]["places"] == (
        aside["stayed"]["places"] + aside["no_answer"]["places"]
    )
    assert block["without_financials"]["all"]["H2"]["places"] == 17 * count

    frozen = tool.topic_index.screen(tmp_path, "freeze", tool.frozen())
    payload = {
        "batch": "2025-1", "sha256": frozen["sha256"], "segment": "探索段", **fields,
    }  # fmt: skip
    kept = tool.topic_index.screen(tmp_path, "results", payload)
    assert kept["nominee"] == blocks["nominated"] and kept["forward_only"]

    head = {
        "tool_commit": "x", "definitions_sha256": "y", "h2_again": {"days": 1},
        "inventory": {"a_day": 4.0},
    }  # fmt: skip
    text = "\n".join(tool.summary_lines({**head, **fields, **blocks}))
    assert block["reads"] in text and text.count("\n## ") == 6
    assert all(name in text for name in fs.KIND_NAMES.values())
    tool.write_names(tmp_path, "names.csv", panel, days, nets)
    tool.write_names(tmp_path, "seats.csv", panel, days)
    for name in ("names.csv", "seats.csv"):
        with (tmp_path / name).open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert ("net" in rows[0]) == (name == "names.csv")
        assert sum(int(r["held"]) for r in rows) == 20 * count
