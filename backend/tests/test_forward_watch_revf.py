"""tools/research/forward_watch.py: the frozen forward entry of REVF (#2031), the
seventh screen's nomination (#2029; kind 前瞻觀察（初篩提名）, no validation run).

REVF is revenue_f2_screen 第 1 版's (``definitions_sha256`` 71b68496…e347e): F2's 20
less the five lowest ``revenue_yoy`` known at the bar before T, F2's ranks 21～25 in
their place, 60 sessions.  F2 needs 721 bars, which the product's copy has not: the
count starts at the first signal date from the start on with all 25 ranks.

The copy is test_forward_watch_f2's with 56 stocks, so F2's half holds its 25 ranks;
its 721st session is ``WAIT`` sessions after the start, and the window after it holds
a 60-session block interval.  One stock has no revenue and five share one growth.
The output is locked by ``REVF_DIGESTS``.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import statistics
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import MonthlyRevenue

_BASE = Path(__file__).resolve().parent / "test_forward_watch_f2.py"
_spec = importlib.util.spec_from_file_location("_forward_revf_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_forward_revf_base"] = base
_spec.loader.exec_module(base)

lib, pr, r10, tool = base.lib, base.pr, base.r10, base.tool
screen = tool.source_tool("revenue_f2_screen")

REVF_SHA256 = "71b68496d5e833f27f7979f9f4481983bc7982f3925d7767afae1bbbb74e347e"
REGISTERED = (
    "https://github.com/YiCheng0608/stock-lab/issues/2031#issuecomment-8312800727"
)
SINCE = date(2027, 1, 3)  # a Sunday
WAIT, AFTER = 10, 125


def calendar() -> list[date]:
    """720 sessions before the first full list, ``WAIT`` of them from the start on."""

    days = [SINCE + timedelta(days=n) for n in range(-1100, 300)]
    days = [day for day in days if day.weekday() < 5]
    at = next(n for n, day in enumerate(days) if day >= SINCE)
    return days[at + WAIT - 720 : at + WAIT + AFTER]


DAYS = calendar()
START, FULL = 720 - WAIT, 720  # the first session from the start on, the first list
NO_REVENUE, TWINS = 11, (5, 9, 13, 17, 21)  # in F2's 20 on many dates
# this file's own module object
base.STOCKS, base.FIRST_SIGNAL = range(1, 57), DAYS[FULL]
base.trading_days = lambda: DAYS


def closes(i: int, count: int) -> list[float]:
    """Each stock wider than the one before it: the half is the first 28."""

    drift, width = ((i * 7) % 11 - 5) * 0.0001, 0.006 + 0.001 * i
    level, out = 40.0 + i, []
    for t in range(count):
        level *= 1.0 + drift + width * base.noise(i, t)
        out.append(round(level, 4))
    return out


base.closes = closes


# --- the frozen entry -------------------------------------------------------------


def test_revf_is_the_frozen_entry():
    assert tool.WATCHES["REVF"] == {
        "kind": "前瞻觀察（初篩提名）",
        "source": "revenue_f2_screen",
        "source_version": 1,
        "code": "REVF",
        "definitions_sha256": REVF_SHA256,
        "since": SINCE,
        "min_days": 60,
        "registered": REGISTERED,
    }
    assert tool.source_problems("REVF") == []
    assert tool.display("REVF") == "REVF" and "REVF" in tool.active()
    spec = tool.definition("REVF")
    assert {k: v for k, v in spec.items() if k not in ("label", "rule")} == {
        "base": "F2",
        "signal": "revenue_yoy",
        "sign": -1,
        "swap": 5,
        "top": 20,
        "hold": 60,
    }
    assert spec["label"] == (
        "F2 前 20 名排除月營收年增率最低的 5 檔，由第 21～25 名遞補"
    )
    # judged as the F2 row: its definition is the base, its sessions the same
    assert tool.WATCHES["F2"]["min_days"] == 60
    assert tool.definition(spec["base"]) is r10.HYPOTHESES["F2"]
    # a record only: not in the combination
    assert "REVF" not in tool.COMBOS["C1"]["components"]


def test_the_sources_are_unchanged():
    """AC-3: the tools REVF reads, by the versions and hashes registered."""

    first = tool.source_tool("first_screen")
    assert (screen.VERSION, screen.definitions_sha256()) == (1, REVF_SHA256)
    assert (r10.VERSION, r10.definitions_sha256()) == (1, base.F2_SHA256)
    assert (first.VERSION, first.definitions_sha256()) == (
        1,
        "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166",
    )
    for name in tool.WATCHES:
        assert tool.source_problems(name) == [], name


@pytest.mark.parametrize(("name", "loads"), [("REVF", True), ("X4", False)])
def test_the_command_runs_as_a_script(revf_db, tmp_path, name, loads):
    """As ``python forward_watch.py --watch <name>``, a process of its own where
    the tool is ``__main__`` and the screen's import loads it a second time.  The
    clock's refusal (台北 21:15～23:30) is the only thing replaced.  Another object
    never loads the screen."""

    script, out = Path(tool.__file__), tmp_path / "out"
    argv = [str(script), "--db", str(revf_db), "--watch", name, "--out", str(out),
            "--min-free-gb", "0", "--cutoff", DAYS[FULL + 2].isoformat()]  # fmt: skip
    code = (
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(script.parent)!r})\n"
        "import evidence_lib as lib\n"
        "lib._load('backtest_research').daily_window_problem = lambda now: None\n"
        f"sys.argv = {argv!r}\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "except SystemExit as stopped:\n"
        "    print(stopped.code, 'revenue_f2_screen' in sys.modules)\n"
    )
    run = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)  # fmt: skip
    line, last = run.stdout.strip().splitlines()[-2:]
    assert last == f"0 {loads}", run.stderr
    assert json.loads(line)["watch"] == name
    assert (out / "summary.md").is_file() and (out / "picks.csv").is_file()


@pytest.mark.parametrize(
    ("module", "attribute", "value", "message"),
    [
        (screen, "VERSION", 2, "revenue_f2_screen is version 2"),
        (screen, "SWAP", 4, "revenue_f2_screen's definitions_sha256"),
        (r10, "VERSION", 2, "REVF's base: round10_research is version 2"),
        (r10, "MIN_DAYS", 1, "REVF's base: round10_research's definitions_sha256"),
        (
            screen.features,
            "SHARED_VERSION",
            3,
            "feature_evidence's shared version is 3",
        ),
    ],
)
def test_a_changed_source_is_refused(
    revf_db, tmp_path, monkeypatch, capsys, module, attribute, value, message
):
    base.no_window(monkeypatch)
    monkeypatch.setattr(module, attribute, value)
    assert watch(revf_db, tmp_path / "out") == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any(message in problem for problem in refused)
    assert not (tmp_path / "out").exists()


# --- on the synthetic copy --------------------------------------------------------


@pytest.fixture(scope="module")
def revf_db(tmp_path_factory) -> Path:
    path = base.build(tmp_path_factory.mktemp("revf") / "stock.db")
    rows = []
    for n in base.STOCKS:
        for m in range(24):  # 2025-07 .. 2027-06, announced the 10th after
            month = date(2025 + (6 + m) // 12, (6 + m) % 12 + 1, 1)
            announced = date(month.year + month.month // 12, month.month % 12 + 1, 10)
            growth = -0.2 if n in TWINS else 0.6 * base.noise(n, m // 3, "r")
            if n != NO_REVENUE:
                rows.append(
                    {
                        "instrument_id": n,
                        "revenue_month": month,
                        "revenue": round(1000 * (1 + growth), 2),
                        "prior_year_revenue": 1000.0,
                        "announcement_date": announced,
                        "source": "test",
                        "raw_payload_id": 1,
                        "data_as_of": "test",
                    }
                )
    engine = create_engine(f"sqlite:///{path}")
    with Session(engine) as db:
        db.execute(insert(MonthlyRevenue), rows)
        db.commit()
    engine.dispose()
    return path


def watch(db: Path, out: Path, *extra: str, name: str = "REVF") -> int:
    argv = ["--db", str(db), "--watch", name, "--out", str(out), "--min-free-gb", "0"]
    return base.one_process(lambda: tool.main([*argv, *extra]))


def ran(db: Path, out: Path, *extra: str, name: str = "REVF") -> Path:
    patch = pytest.MonkeyPatch()
    base.no_window(patch)
    # F2 from REVF's first list, as the engine runs it beside REVF
    if name == "F2":
        patch.setitem(tool.WATCHES, "F2", {**tool.WATCHES["F2"], "since": DAYS[FULL]})
    try:
        assert watch(db, out, *extra, name=name) == 0
    finally:
        patch.undo()
    return out


@pytest.fixture(scope="module")
def revf_run(revf_db, tmp_path_factory) -> Path:
    return ran(revf_db, tmp_path_factory.mktemp("run") / "out")


@pytest.fixture(scope="module")
def f2_beside(revf_db, tmp_path_factory) -> Path:
    return ran(revf_db, tmp_path_factory.mktemp("beside") / "out", name="F2")


def by_day(out: Path) -> dict[str, list[dict]]:
    days: dict[str, list[dict]] = {}
    for row in base.read_csv(out / "picks.csv"):
        days.setdefault(row["signal_date"], []).append(row)
    return days


def number(row: dict) -> int:
    return int(row["symbol"][1:])


def named(rows: list[dict], *statuses: str) -> list[int]:
    return [number(r) for r in rows if r["status"] in statuses]


def by_hand(db: Path, day: str, twenty: list[int]) -> list[int]:
    """Who leaves, from the copy's own revenue rows: the latest month announced by
    the session before, if that month is not stale on it."""

    before = DAYS[DAYS.index(date.fromisoformat(day)) - 1]
    oldest = (before - timedelta(days=lib.REVENUE_STALE_DAYS)).isoformat()
    con, known = sqlite3.connect(db), {}
    for n in twenty:
        row = con.execute(
            "select revenue_month, revenue, prior_year_revenue from monthly_revenues "
            "where instrument_id = ? and announcement_date <= ? "
            "order by revenue_month desc limit 1",
            (n, before.isoformat()),
        ).fetchone()
        if row and row[0] >= oldest:
            known[n] = row[1] / row[2] - 1
    con.close()
    tie = {n: pr.tie_break(date.fromisoformat(day), n) for n in known}
    return sorted(known, key=lambda n: (known[n], tie[n]))[:5]


def test_the_list_is_the_hand_count(revf_db, revf_run):
    missing = split = 0
    lists = set()
    for day, rows in by_day(revf_run).items():
        assert [int(r["rank"]) for r in rows] == list(range(1, 26))
        ranked = [number(r) for r in rows]
        gone = by_hand(revf_db, day, ranked[:20])
        assert sorted(named(rows, "換出")) == sorted(gone), day
        assert named(rows, "遞補") == ranked[20 : 20 + len(gone)]
        assert len(named(rows, "留下", "遞補")) == 20
        assert all(r["revenue_yoy"] == "" for r in rows[20:])  # not asked for
        assert all(r["vol_720"] and r["score"] for r in rows)
        missing += NO_REVENUE in ranked[:20]
        split += 0 < len(set(TWINS) & set(gone)) < len(set(TWINS) & set(ranked[:20]))
        assert NO_REVENUE not in gone
        lists.add(tuple(sorted(gone)))
    # the missing value, the tie and a change of names are in the copy
    assert missing and split and len(lists) > 1


def test_the_ranking_and_the_swap_are_the_screens(revf_db, revf_run, f2_beside, tmp_path, monkeypatch):  # fmt: skip
    """``revenue_f2_screen.build`` itself, its stored lists and its window of the
    exploration replaced: the same 25 ranks, names out and names in.  The stored
    lists are the F2 row's own, which ``build`` compares with its ranking."""

    stored = {
        date.fromisoformat(day): [number(r) for r in rows]
        for day, rows in by_day(f2_beside).items()
    }
    assert {len(names) for names in stored.values()} == {20}
    monkeypatch.setattr(screen.fs, "stored_lists", lambda *_: {"F2": stored})
    monkeypatch.setattr(screen.fs, "window", lambda _: (FULL, len(DAYS) - 2))
    ctx = base.one_process(lambda: r10.load(revf_db, r10.LOAD_FROM, DAYS[-1], tmp_path))
    built = screen.build(ctx, revf_db, tmp_path)
    days = by_day(revf_run)
    assert [one.day.isoformat() for one in built] == list(days)
    for one in built:
        rows, made = days[one.day.isoformat()], one.made["REVF"]
        assert one.ranked == [number(r) for r in rows]
        assert set(made.out) == set(named(rows, "換出"))
        assert list(made.names) == named(rows, "留下", "遞補")


def test_the_trades_are_the_lists(revf_run):
    """What the engine bought is who stayed and who came in, the day after."""

    days, bought = by_day(revf_run), {}
    for row in base.read_csv(revf_run / "trades.csv"):
        bought.setdefault(row["bought"], set()).add(number(row))
    for at in range(FULL, len(DAYS) - 1):
        names = named(days[DAYS[at].isoformat()], "留下", "遞補")
        assert bought[DAYS[at + 1].isoformat()] <= set(names)
    counts = base.read_json(revf_run / "tables.json")["counts"]["REVF"]
    assert counts["bought"] > 19 * (len(DAYS) - 1 - FULL)


def test_few_revenues(revf_db, tmp_path):
    """Three known growths: as many leave as are in the 20, as many come in."""

    few = base.edited(
        revf_db,
        tmp_path,
        "few",
        ("delete from monthly_revenues where instrument_id not in (5, 9, 13)", ()),
    )
    out = ran(few, tmp_path / "a", "--cutoff", DAYS[FULL + 3].isoformat())
    for day, rows in by_day(out).items():
        ranked = [number(r) for r in rows]
        gone = by_hand(few, day, ranked[:20])
        assert sorted(named(rows, "換出")) == sorted(gone) and 0 < len(gone) < 5
        assert named(rows, "遞補") == ranked[20 : 20 + len(gone)]
        assert named(rows, "未用") == ranked[20 + len(gone) :]


def test_a_later_date_short_of_names_is_kept(revf_db, tmp_path):
    """After the first full list a date with 23 ranks stays in the count: five
    leave, three come in, 18 are held and the rest is cash."""

    cut = DAYS[FULL + 2]
    halted = [(n, cut.isoformat()) for n in range(45, 57)]
    small = base.edited(
        revf_db,
        tmp_path,
        "small",
        *(
            (
                "update market_bars set is_suspended = 1 "
                "where instrument_id = ? and trading_date = ?",
                one,
            )
            for one in halted
        ),
    )
    out = ran(small, tmp_path / "b", "--cutoff", DAYS[FULL + 3].isoformat())
    days = by_day(out)
    assert list(days) == [d.isoformat() for d in DAYS[FULL : FULL + 3]]
    rows = days[cut.isoformat()]
    assert len(rows) < 25 and len(named(rows, "換出")) == 5
    assert len(named(rows, "留下", "遞補")) == len(rows) - 5 < 20
    (year,) = base.read_json(out / "tables.json")["coverage"].values()
    assert (year["days"], year["short"], year["under"]) == (3, 1, 0)


# --- the start --------------------------------------------------------------------


def test_the_count_starts_at_the_first_full_list(revf_run):
    """From the start on F2 has no list for ``WAIT`` sessions: not a day of REVF's."""

    tables = base.read_json(revf_run / "tables.json")
    assert DAYS[START] >= SINCE > DAYS[START - 1]
    assert tables["since"] == SINCE.isoformat()
    assert tables["no_list"] == WAIT and tables["first_list"] == DAYS[FULL].isoformat()
    assert tables["first_signal"] == DAYS[FULL].isoformat() == min(by_day(revf_run))
    assert tables["first_session"] == DAYS[FULL + 1].isoformat()
    assert tables["days"] == tables["signal_days"] == len(DAYS) - 1 - FULL
    assert tables["against_base"]["daily"]["days"] == tables["days"]
    assert tables["verdict"] == pr.forward_judge(tables["excess"]["population"], 60)


def test_a_list_short_of_25_does_not_start_the_count(revf_db, tmp_path, monkeypatch):
    """Twelve stocks listed three sessions later: F2 has 22 names on three dates,
    then 28.  The 60 sessions and REVF less F2 begin at the 28."""

    later = base.edited(
        revf_db,
        tmp_path,
        "later",
        (
            "delete from market_bars where trading_date < ? "
            "and instrument_id between 45 and 56",
            (DAYS[3].isoformat(),),
        ),
    )
    ctx = base.one_process(lambda: r10.load(later, r10.LOAD_FROM, DAYS[-1], tmp_path))
    spec, ranked = r10.HYPOTHESES["F2"], []
    for day in DAYS[FULL - 1 : FULL + 4]:
        members = lib.universe(ctx.panel, day, r10.MIN_LOTS)
        ranked.append(len(r10.rank_f2(ctx, spec, day, members).rows))
    assert ranked == [0, 22, 22, 22, 28]
    cut = DAYS[FULL + 66].isoformat()
    out = ran(later, tmp_path / "out", "--cutoff", cut)
    tables = base.read_json(out / "tables.json")
    assert (tables["no_list"], tables["days"]) == (WAIT + 3, 63)
    assert tables["first_list"] == min(by_day(out)) == DAYS[FULL + 3].isoformat()
    # by hand, from F2's own row started at the same date
    base.no_window(monkeypatch)
    entry = {**tool.WATCHES["F2"], "since": DAYS[FULL + 3]}
    monkeypatch.setitem(tool.WATCHES, "F2", entry)
    beside = tmp_path / "beside"
    assert watch(later, beside, "--cutoff", cut, name="F2") == 0
    pairs = zip(returns(out, "REVF"), returns(beside, "F2"), strict=True)
    daily = [a - b for a, b in pairs]
    against = tables["against_base"]
    assert against["daily"]["days"] == len(daily) == 63
    assert against["daily"]["mean"] == pytest.approx(statistics.fmean(daily), abs=1e-9)
    assert against["trades"]["dates"] == 4


def test_a_list_before_the_start_does_not_count(revf_db, tmp_path, monkeypatch):
    """The start after the first full list: the first signal date is the start's."""

    since = DAYS[FULL + 5]
    monkeypatch.setitem(tool.WATCHES, "REVF", {**tool.WATCHES["REVF"], "since": since})
    out = ran(revf_db, tmp_path / "out", "--cutoff", DAYS[FULL + 9].isoformat())
    tables = base.read_json(out / "tables.json")
    assert (tables["no_list"], tables["days"]) == (0, 4)
    assert min(by_day(out)) == since.isoformat()


@pytest.mark.parametrize(
    ("ends", "waited", "says"),
    [
        (START - 1, 0, "樣本不足（累積 0／60 日）"),  # before the start
        (START, 0, "樣本不足（累積 0／60 日）"),  # its buy is a day later
        (START + 3, 3, "**樣本不足（起日後還沒有名單）**：累積 0／60 日，3 個訊號日 F2 都排不滿 25 名"),
        (FULL, WAIT, f"{WAIT} 個訊號日 F2 都排不滿 25 名"),  # the list's buy is later
    ],
)  # fmt: skip
def test_without_a_list_there_is_no_day(revf_db, tmp_path, ends, waited, says):
    out = ran(revf_db, tmp_path / "out", "--cutoff", DAYS[ends].isoformat())
    tables = base.read_json(out / "tables.json")
    assert (tables["days"], tables["verdict"]) == (0, "樣本不足")
    assert tables["no_list"] == waited and tables["first_signal"] is None
    assert tables["against_base"] == {"daily": None, "trades": None}
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert says in summary
    assert ("（起日後還沒有名單）" in summary) is bool(waited)
    assert by_day(out) == {} and tables["first_list"] is None
    assert "- 第一個名單日：還沒有（" in summary and "起日後還沒有名單。" in summary


def test_more_days_at_the_end_change_no_earlier_day(revf_db, revf_run, tmp_path):
    """A copy that ends earlier, the longer copy with that cutoff: the same
    files.  Without the cutoff, the earlier days' rows are the same."""

    cut = DAYS[FULL + 65].isoformat()
    short = base.edited(
        revf_db,
        tmp_path,
        "short",
        ("delete from market_bars where trading_date > ?", (cut,)),
        ("delete from chip_snapshots where trading_date > ?", (cut,)),
        ("delete from corporate_actions where action_date > ?", (cut,)),
        ("delete from monthly_revenues where announcement_date > ?", (cut,)),
    )
    first = ran(short, tmp_path / "first")
    again = ran(revf_db, tmp_path / "again", "--cutoff", cut)
    assert base.normalized(first, copy=False) == base.normalized(again, copy=False)
    assert base.read_json(first / "tables.json")["days"] == 65
    for name in ("equity.csv", "picks.csv"):
        rows, more = base.read_csv(first / name), base.read_csv(revf_run / name)
        assert len(more) > len(rows) and more[: len(rows)] == rows


# --- REVF less F2 -----------------------------------------------------------------


def returns(out: Path, name: str) -> list[float]:
    level, found = 1.0, []
    for row in base.read_csv(out / "equity.csv"):
        found.append(float(row[name]) / level - 1)
        level = float(row[name])
    return found


def sold(out: Path, last_buy: date) -> list[float]:
    return [
        float(r["proceeds"]) / float(r["cost"]) - 1
        for r in base.read_csv(out / "trades.csv")
        if r["bought"] <= last_buy.isoformat()
    ]


def test_revf_less_f2_is_the_hand_count(revf_run, f2_beside):
    """From the two runs' own files: F2's row, started at REVF's first list, is the
    F2 run beside it; each day's return and each finished trade."""

    against = base.read_json(revf_run / "tables.json")["against_base"]
    mine, theirs = returns(revf_run, "REVF"), returns(f2_beside, "F2")
    daily = [a - b for a, b in zip(mine, theirs, strict=True)]
    # the population it is judged against is F2's, from the same day
    population = [
        [row[tool.POPULATION] for row in base.read_csv(out / "equity.csv")]
        for out in (revf_run, f2_beside)
    ]
    assert population[0] == population[1] and len(set(population[0])) > 1
    assert against["daily"]["days"] == len(daily)
    assert against["daily"]["mean"] == pytest.approx(statistics.fmean(daily), abs=1e-9)
    assert any(abs(d) > 1e-6 for d in daily)
    # 120-session blocks need 240 days, 60-session ones 120
    assert "low" not in against["daily"]["interval"]["main"]
    assert against["daily"]["interval"]["wide"]["low"] < against["daily"]["mean"]
    last_buy = DAYS[-60]  # its 60th session is the copy's last
    a, b = sold(revf_run, last_buy), sold(f2_beside, last_buy)
    trades = against["trades"]
    assert trades["dates"] == DAYS.index(last_buy) - FULL and not trades["overdue"]
    assert (trades["mine"]["trades"], trades["base"]["trades"]) == (len(a), len(b))
    assert trades["mine"]["net"] == pytest.approx(statistics.fmean(a), abs=1e-7)
    assert trades["base"]["net"] == pytest.approx(statistics.fmean(b), abs=1e-7)
    assert trades["gap"]["mean"] == pytest.approx(
        statistics.fmean(a) - statistics.fmean(b), abs=1e-7
    )


@pytest.mark.parametrize(("after", "dates"), [(59, 0), (60, 1)])
def test_sixty_days_from_the_first_list(revf_db, tmp_path, after, dates):
    """The 60 sessions are counted from the first list, not from the start: by
    then ``WAIT`` more have passed."""

    cut = DAYS[FULL + after].isoformat()
    out = ran(revf_db, tmp_path / "out", "--cutoff", cut)
    tables = base.read_json(out / "tables.json")
    assert tables["days"] == after
    assert (tables["verdict"] == "樣本不足") is (after < 60)
    assert tables["against_base"]["trades"]["dates"] == dates


def test_the_report_says_it_is_a_nomination(revf_run):
    lines = (revf_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# REVF 前瞻觀察（初篩提名）的前瞻紀錄")
    first = [line for line in lines if line.startswith("- ")][:4]
    assert first[2].startswith("- 判定：") and "沒有跑過驗證段，不是通過" in first[2]
    assert "看的是 REVF 有沒有贏過母體，不是 REVF 有沒有比 F2 好" in first[2]
    assert first[3].startswith("- 定義：revenue_f2_screen 第 1 版的 REVF（F2 前 20 名")
    assert "## REVF 減 F2（只列出，不判定）" in lines
    assert any(line.startswith("前 60 個交易日部位還沒建滿") for line in lines)
    (began,) = [line for line in lines if line.startswith("- 第一個名單日：")]
    assert began.startswith(f"- 第一個名單日：{DAYS[FULL]}（")
    assert f"在它之前有 {WAIT} 個交易日沒有名單" in began
    assert any("那一列從 2026-11-22 起算，含沒有名單" in line for line in lines)
    assert not any("H2" in line for line in lines)
    head = (revf_run / "picks.csv").read_text(encoding="utf-8").splitlines()[0]
    assert head == (
        "signal_date,rank,exchange,symbol,status,vol_720,cash_yield_12m,"
        "mom_240_20,r1,r2,score,revenue_yoy,tie"
    )


# REVF's forward outputs on ``revf_db`` (written by the commit that added the
# entry, #2031): a change is a new entry, not an edit.
REVF_DIGESTS = {
    "summary.md": "3e3e9af4b5baf75fac267acbd060b6198c065bda685ab115ac1384f46eaf2c4a",
    "tables.json": "86c505838429bee69d1d1560eef1f482a3212ce6e8f6e4794a38a761ec5b8e2e",
    "equity.csv": "7de4a65dfe960597132764e54d798cbf95dc1aa964b5e876e85277af8a906150",
    "picks.csv": "7570018aabb6a97c818cffe90a1177d853e71427e983ec692f07413e0dcb0880",
    "trades.csv": "341b2e84c725ee4b6f15b6d072fdcaef35dbbc39c668864773b3bc3a8b7a5c2a",
}


def test_revf_output_is_frozen(revf_run):
    assert base.digests(revf_run) == REVF_DIGESTS
