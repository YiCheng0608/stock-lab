"""tools/research/forward_watch.py: the frozen forward entry of REV (#2007), the
first screen's nomination (#2004; kind 前瞻觀察（初篩提名）, no validation run).

REV is first_screen 第 1 版's (``definitions_sha256`` bdf92f1b…92166): H2's 20
less the five lowest ``revenue_yoy`` known at the bar before T, H2's ranks 21～25
in their place, 60 sessions.  The engine takes H2's ranking from
``explore_research.plan``; here it is compared with ``first_screen.build_days``
itself and with a hand count from the copy's own revenue rows.

The copy is test_forward_watch's with 30 stocks over 460 sessions, so H2 has its
25 ranks and the window after the start holds a 60-session block interval; one
stock has no revenue and five share one growth.  The output is locked by
``REV_DIGESTS``.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import sqlite3
import statistics
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_forward_watch.py"
_spec = importlib.util.spec_from_file_location("_forward_rev_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_forward_rev_base"] = base
_spec.loader.exec_module(base)
base.SESSIONS, base.STOCKS = 460, range(1, 31)  # this file's own module object

lib, pr, er, tool = base.lib, base.pr, base.er, base.tool
screen = tool.source_tool("first_screen")

REV_SHA256 = "bdf92f1b5a36f7fa841a70381e0ca97481b4b63fbb41aa5c7b90c0b375b92166"
REGISTERED = (
    "https://github.com/YiCheng0608/stock-lab/issues/2007#issuecomment-8273321354"
)
X2_SHA256 = "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
SINCE = date(2027, 1, 1)
DAYS = base.trading_days()
START = DAYS.index(SINCE)
NO_REVENUE, TWINS = 30, (20, 22, 24, 26, 28)  # in H2's 20 on many dates


# --- the frozen entry -------------------------------------------------------------


def test_rev_is_the_frozen_entry():
    assert tool.WATCHES["REV"] == {
        "kind": "前瞻觀察（初篩提名）",
        "source": "first_screen",
        "source_version": 1,
        "code": "REV",
        "definitions_sha256": REV_SHA256,
        "since": SINCE,
        "min_days": 60,
        "registered": REGISTERED,
    }
    assert tool.source_problems("REV") == []
    assert tool.display("REV") == "REV" and "REV" in tool.active()
    spec = tool.definition("REV")
    assert {k: v for k, v in spec.items() if k not in ("label", "rule")} == {
        "base": "H2",
        "signal": "revenue_yoy",
        "sign": -1,
        "swap": 5,
        "top": 20,
        "hold": 60,
    }
    assert spec["label"] == (
        "H2 前 20 名排除月營收年增率最低的 5 檔，由第 21～25 名遞補"
    )
    # judged as the H2 row: its definition is the base, its sessions the same
    assert tool.WATCHES["H2"]["min_days"] == 60
    assert tool.definition(spec["base"]) is er.HYPOTHESES["X2"]
    note = tool.KIND_NOTES["前瞻觀察（初篩提名）"]
    assert "沒有跑過驗證段，不是通過" in note and "不判下架" in note
    # a record only: not in the combination
    assert "REV" not in tool.COMBOS["C1"]["components"]


def test_the_sources_are_unchanged():
    """AC-3: the two tools REV reads, by the versions and hashes registered."""

    assert (screen.VERSION, screen.definitions_sha256()) == (1, REV_SHA256)
    assert (er.VERSION, er.definitions_sha256()) == (2, X2_SHA256)
    for name in tool.WATCHES:
        assert tool.source_problems(name) == [], name


@pytest.mark.parametrize("first", ["forward_watch", "first_screen"])
def test_either_tool_can_be_imported_first(first):
    """first_screen imports strategy_stack, which imports forward_watch."""

    research = Path(tool.__file__).parent
    code = (
        f"import sys; sys.path.insert(0, {str(research)!r}); import {first}; "
        "import forward_watch as fw; import first_screen as fs; "
        "assert fw.source_tool('first_screen') is fs; "
        "print(fw.screen_definition('REV')['swap'])"
    )
    run = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)  # fmt: skip
    assert (run.returncode, run.stdout.strip()) == (0, "5"), run.stderr


@pytest.mark.parametrize(("name", "loads"), [("REV", True), ("X4", False)])
def test_the_command_runs_as_a_script(rev_db, tmp_path, name, loads):
    """As ``python forward_watch.py --watch <name>``, a process of its own where
    the tool is ``__main__`` and first_screen's import loads it a second time.
    The clock's refusal (台北 21:15～23:30) is the only thing replaced.  Another
    object never loads first_screen."""

    script, out = Path(tool.__file__), tmp_path / "out"
    argv = [str(script), "--db", str(rev_db), "--watch", name, "--out", str(out),
            "--min-free-gb", "0", "--cutoff", DAYS[START + 2].isoformat()]  # fmt: skip
    code = (
        "import runpy, sys\n"
        f"sys.path.insert(0, {str(script.parent)!r})\n"
        "import evidence_lib as lib\n"
        "lib._load('backtest_research').daily_window_problem = lambda now: None\n"
        f"sys.argv = {argv!r}\n"
        "try:\n"
        "    runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "except SystemExit as stopped:\n"
        "    print(stopped.code, 'first_screen' in sys.modules)\n"
    )
    run = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)  # fmt: skip
    line, last = run.stdout.strip().splitlines()[-2:]
    assert last == f"0 {loads}", run.stderr
    assert json.loads(line)["watch"] == name
    assert (out / "summary.md").is_file() and (out / "picks.csv").is_file()


@pytest.mark.parametrize(
    ("module", "attribute", "value", "message"),
    [
        (screen, "VERSION", 2, "first_screen is version 2"),
        (screen, "SWAP", 4, "first_screen's definitions_sha256"),
        (er, "VERSION", 3, "REV's base: explore_research is version 3"),
        (er, "MIN_LOTS", 1, "REV's base: explore_research's definitions_sha256"),
        (
            screen.features,
            "SHARED_VERSION",
            3,
            "feature_evidence's shared version is 3",
        ),
    ],
)
def test_a_changed_source_is_refused(
    rev_db, tmp_path, monkeypatch, capsys, module, attribute, value, message
):
    base.no_window(monkeypatch)
    monkeypatch.setattr(module, attribute, value)
    assert watch(rev_db, tmp_path / "out") == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any(message in problem for problem in refused)
    assert not (tmp_path / "out").exists()


# --- on the synthetic copy --------------------------------------------------------


@pytest.fixture(scope="module")
def rev_db(tmp_path_factory) -> Path:
    path = base.build(tmp_path_factory.mktemp("rev") / "stock.db")
    one, *others = TWINS
    con = sqlite3.connect(path)
    with con:
        con.execute(
            "delete from monthly_revenues where instrument_id = ?", (NO_REVENUE,)
        )
        con.execute(
            "update monthly_revenues set (revenue, prior_year_revenue) = ("
            "select o.revenue, o.prior_year_revenue from monthly_revenues o "
            "where o.instrument_id = ? and o.revenue_month = monthly_revenues.revenue_month"
            f") where instrument_id in ({','.join('?' * len(others))})",
            (one, *others),
        )
    con.close()
    return path


def watch(db: Path, out: Path, *extra: str, name: str = "REV") -> int:
    return base.watch(db, out, *extra, name=name)


def ran(db: Path, out: Path, *extra: str, name: str = "REV") -> Path:
    patch = pytest.MonkeyPatch()
    base.no_window(patch)
    # H2 from REV's start, as the engine runs it beside REV
    patch.setitem(tool.WATCHES, "H2", {**tool.WATCHES["H2"], "since": SINCE})
    try:
        assert watch(db, out, *extra, name=name) == 0
    finally:
        patch.undo()
    return out


@pytest.fixture(scope="module")
def rev_run(rev_db, tmp_path_factory) -> Path:
    return ran(rev_db, tmp_path_factory.mktemp("run") / "out")


@pytest.fixture(scope="module")
def h2_beside(rev_db, tmp_path_factory) -> Path:
    return ran(rev_db, tmp_path_factory.mktemp("beside") / "out", name="H2")


def by_day(out: Path) -> dict[str, list[dict]]:
    days: dict[str, list[dict]] = {}
    for row in base.read_csv(out / "picks.csv"):
        days.setdefault(row["signal_date"], []).append(row)
    return days


def named(rows: list[dict], *statuses: str) -> list[int]:
    return [int(r["symbol"][1:]) for r in rows if r["status"] in statuses]


def growth(db: Path) -> dict[int, list[tuple[str, str, float]]]:
    """name -> [(announced, its month, revenue ÷ the year before's - 1)]."""

    con = sqlite3.connect(db)
    out: dict[int, list[tuple[str, str, float]]] = {}
    for n, announced, month, now, before in con.execute(
        "select instrument_id, announcement_date, revenue_month, revenue, "
        "prior_year_revenue from monthly_revenues order by revenue_month"
    ):
        out.setdefault(n, []).append((announced, month, now / before - 1))
    con.close()
    return out


def by_hand(db: Path, day: str, twenty: list[int]) -> list[int]:
    """Who leaves: the latest month announced by the session before, if that month
    is not stale on it."""

    before = DAYS[DAYS.index(date.fromisoformat(day)) - 1]
    oldest = (before - timedelta(days=lib.REVENUE_STALE_DAYS)).isoformat()
    known = {}
    for n, rows in growth(db).items():
        seen = [row for row in rows if row[0] <= before.isoformat()]
        if n in twenty and seen and seen[-1][1] >= oldest:
            known[n] = seen[-1][2]
    tie = {n: pr.tie_break(date.fromisoformat(day), n) for n in known}
    return sorted(known, key=lambda n: (known[n], tie[n]))[:5]


def test_the_list_is_the_hand_count(rev_db, rev_run):
    days = by_day(rev_run)
    missing = split = 0
    for day, rows in days.items():
        assert [int(r["rank"]) for r in rows] == list(range(1, 26))
        ranked = [int(r["symbol"][1:]) for r in rows]
        gone = by_hand(rev_db, day, ranked[:20])
        assert sorted(named(rows, "換出")) == sorted(gone), day
        assert named(rows, "遞補") == ranked[20 : 20 + len(gone)]
        assert len(named(rows, "留下", "遞補")) == 20
        assert all(r["revenue_yoy"] == "" for r in rows[20:])  # not asked for
        missing += NO_REVENUE in ranked[:20]
        split += 0 < len(set(TWINS) & set(gone)) < len(set(TWINS) & set(ranked[:20]))
        assert NO_REVENUE not in gone
    assert missing and split  # the missing value and the tie are in the copy


def test_the_ranking_and_the_swap_are_first_screens(rev_db, rev_run, h2_beside, tmp_path, monkeypatch):  # fmt: skip
    """``first_screen.build_days`` itself, its stored files and its window of
    the exploration replaced: the same 25 ranks, names out and names in."""

    days = by_day(rev_run)
    twenty = {
        date.fromisoformat(day): [int(r["symbol"][1:]) for r in rows[:20]]
        for day, rows in days.items()
    }
    stored = {"H2": twenty, "X4": {}, "F2": {}}
    monkeypatch.setattr(screen, "stored_lists", lambda *_: stored)
    monkeypatch.setattr(screen, "window", lambda _: (START, len(DAYS) - 2))
    monkeypatch.setattr(screen, "price_to_book", lambda *_: {})
    ctx = er.load_context(
        rev_db, SINCE - timedelta(days=er.WARMUP_CALENDAR_DAYS), DAYS[-1], tmp_path
    )
    built = screen.build_days(ctx, rev_db, tmp_path)
    assert [one.day.isoformat() for one in built] == list(days)
    for one in built:
        rows = days[one.day.isoformat()]
        made = one.made["REV"]
        assert one.lists["H2"] == [int(r["symbol"][1:]) for r in rows]
        assert set(made.out) == set(named(rows, "換出"))
        assert list(made.names) == named(rows, "留下", "遞補")
    # and H2's own row lists the same 20
    for day, rows in by_day(h2_beside).items():
        assert [r["symbol"] for r in rows] == [r["symbol"] for r in days[day][:20]]


def test_the_trades_are_the_lists(rev_run):
    """What the engine bought is who stayed and who came in, the day after."""

    days, bought = by_day(rev_run), {}
    for row in base.read_csv(rev_run / "trades.csv"):
        bought.setdefault(row["bought"], set()).add(int(row["symbol"][1:]))
    for at in range(START, len(DAYS) - 1):
        rows = days[DAYS[at].isoformat()]
        assert bought[DAYS[at + 1].isoformat()] <= set(named(rows, "留下", "遞補"))
    counts = base.read_json(rev_run / "tables.json")["counts"]["REV"]
    assert counts["bought"] > 19 * (len(DAYS) - 1 - START)


def edited(db: Path, tmp_path: Path, name: str, *statements: tuple) -> Path:
    return base.edited(db, tmp_path, name, *statements)


def test_few_revenues_and_few_names(rev_db, tmp_path):
    """Three known growths: three leave, three come in, two ranks unused.  23
    names: five leave, three come in, 18 held and the rest cash."""

    cut = ("--cutoff", DAYS[START + 3].isoformat())
    few = edited(
        rev_db,
        tmp_path,
        "few",
        (
            "delete from monthly_revenues where instrument_id not in (21, 22, 23, 24)",
            (),
        ),
    )
    for day, rows in by_day(ran(few, tmp_path / "a", *cut)).items():
        ranked = [int(r["symbol"][1:]) for r in rows]
        gone = by_hand(few, day, ranked[:20])
        assert sorted(named(rows, "換出")) == sorted(gone) and 0 < len(gone) < 5
        assert named(rows, "遞補") == ranked[20 : 20 + len(gone)]
        assert named(rows, "未用") == ranked[20 + len(gone) :]
    small = edited(
        rev_db,
        tmp_path,
        "small",
        ("delete from market_bars where instrument_id between 1 and 7", ()),
    )
    out = ran(small, tmp_path / "b", *cut)
    for rows in by_day(out).values():
        assert len(rows) == 23
        assert len(named(rows, "換出")) == 5 and len(named(rows, "遞補")) == 3
        assert len(named(rows, "留下", "遞補")) == 18
    (year,) = base.read_json(out / "tables.json")["coverage"].values()
    assert (year["days"], year["short"], year["under"]) == (3, 3, 0)


def test_only_signal_dates_from_the_start_count(rev_run):
    tables = base.read_json(rev_run / "tables.json")
    assert tables["first_signal"] == SINCE.isoformat()
    assert tables["first_session"] == DAYS[START + 1].isoformat()
    assert tables["days"] == tables["signal_days"] == len(DAYS) - 1 - START
    assert min(by_day(rev_run)) == SINCE.isoformat()
    assert tables["verdict"] == pr.forward_judge(tables["excess"]["population"], 60)


def test_more_days_at_the_end_change_no_earlier_day(rev_db, rev_run, tmp_path):
    """A copy that ends earlier, the longer copy with that cutoff: the same
    files.  Without the cutoff, the earlier days' rows are the same."""

    cut = DAYS[START + 65]
    short = edited(
        rev_db,
        tmp_path,
        "short",
        ("delete from market_bars where trading_date > ?", (cut.isoformat(),)),
        ("delete from chip_snapshots where trading_date > ?", (cut.isoformat(),)),
        (
            "delete from monthly_revenues where announcement_date > ?",
            (cut.isoformat(),),
        ),
    )
    first = ran(short, tmp_path / "first")
    again = ran(rev_db, tmp_path / "again", "--cutoff", cut.isoformat())
    assert base.normalized(first, copy=False) == base.normalized(again, copy=False)
    assert base.read_json(first / "tables.json")["days"] == 65
    for name in ("equity.csv", "picks.csv"):
        rows, more = base.read_csv(first / name), base.read_csv(rev_run / name)
        assert len(more) > len(rows) and more[: len(rows)] == rows


def returns(out: Path, name: str) -> list[float]:
    level, out_ = 1.0, []
    for row in base.read_csv(out / "equity.csv"):
        out_.append(float(row[name]) / level - 1)
        level = float(row[name])
    return out_


def sold(out: Path, last_buy: date) -> list[float]:
    return [
        float(r["proceeds"]) / float(r["cost"]) - 1
        for r in base.read_csv(out / "trades.csv")
        if r["bought"] <= last_buy.isoformat()
    ]


def test_rev_less_h2_is_the_hand_count(rev_run, h2_beside):
    """From the two runs' own files: H2's row, started with REV, is the H2 run
    beside it; each day's return and each finished trade."""

    against = base.read_json(rev_run / "tables.json")["against_base"]
    mine, theirs = returns(rev_run, "REV"), returns(h2_beside, "H2")
    daily = [a - b for a, b in zip(mine, theirs, strict=True)]
    # the population it is judged against is H2's, from the same start
    population = [
        [row[tool.POPULATION] for row in base.read_csv(out / "equity.csv")]
        for out in (rev_run, h2_beside)
    ]
    assert population[0] == population[1] and len(set(population[0])) > 1
    assert against["daily"]["days"] == len(daily)
    assert against["daily"]["mean"] == pytest.approx(statistics.fmean(daily), abs=1e-9)
    assert any(abs(d) > 1e-6 for d in daily)
    # 120-session blocks need 240 days, 60-session ones 120
    assert "low" not in against["daily"]["interval"]["main"]
    assert against["daily"]["interval"]["wide"]["low"] < against["daily"]["mean"]
    last_buy = DAYS[-60]  # its 60th session is the copy's last
    a, b = sold(rev_run, last_buy), sold(h2_beside, last_buy)
    trades = against["trades"]
    assert trades["dates"] == DAYS.index(last_buy) - START and not trades["overdue"]
    assert (trades["mine"]["trades"], trades["base"]["trades"]) == (len(a), len(b))
    assert trades["mine"]["net"] == pytest.approx(statistics.fmean(a), abs=1e-7)
    assert trades["base"]["net"] == pytest.approx(statistics.fmean(b), abs=1e-7)
    assert trades["gap"]["mean"] == pytest.approx(
        statistics.fmean(a) - statistics.fmean(b), abs=1e-7
    )


def test_short_of_60_days_lists_numbers_and_no_verdict(rev_db, tmp_path):
    cut = DAYS[START + 59].isoformat()
    out = ran(rev_db, tmp_path / "out", "--cutoff", cut)
    tables = base.read_json(out / "tables.json")
    assert (tables["days"], tables["verdict"]) == (59, "樣本不足")
    assert tables["against_base"]["trades"] == {
        "dates": 0, "overdue": 0, "mine": None, "base": None, "gap": None,
    }  # fmt: skip
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| 每日報酬 | 59 |" in summary and "還沒有區間（59／240 日）" in summary
    assert "| 每筆扣成本後（抱滿 60 日的名單日） | 0 | — | — | — |" in summary


def test_the_60th_day_has_one_date_of_trades(rev_db, tmp_path):
    """The first list's 60th session is the cutoff: judged, and one date."""

    cut = DAYS[START + 60].isoformat()
    out = ran(rev_db, tmp_path / "out", "--cutoff", cut)
    tables = base.read_json(out / "tables.json")
    assert tables["days"] == 60 and tables["verdict"] != "樣本不足"
    trades = tables["against_base"]["trades"]
    assert trades["dates"] == 1 and trades["overdue"] == 0
    assert trades["mine"]["trades"] == trades["base"]["trades"] == 20
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "| 每筆扣成本後（抱滿 60 日的名單日） | 1 |" in summary


@pytest.mark.parametrize(
    ("dates", "wide"), [(119, "還沒有區間（119／120 日）"), (120, None)]
)
def test_two_blocks_of_trades_print_an_interval(dates, wide):
    """120 dates are two 60-session blocks; by hand: the mean is 2%; the
    circular blocks' means run evenly between 1% and 3%, so their spread and the
    error are 1% ÷ √3 = 0.577%; × t(1 df) 12.706 = 7.34."""

    values = [0.01] * 60 + [0.03] * (dates - 60)
    both = screen.mg.intervals(values, 60, 0.01)
    one = {"net": 0.02, "win_rate": 0.5}
    lines = tool.against_base_lines(
        "REV",
        {
            "daily": {"days": 179, "mean": 0.0, "interval": both},
            "trades": {
                "dates": dates,
                "overdue": 0,
                "mine": one,
                "base": one,
                "gap": {"mean": statistics.fmean(values), "interval": both},
            },
        },
    )
    (line,) = [one for one in lines if one.startswith("| 每筆扣成本後")]
    cells = [cell.strip() for cell in line.strip("|").split("|")]
    assert cells[1] == str(dates) and cells[3] == f"還沒有區間（{dates}／240 日）"
    assert cells[4] == (wide or "-5.34～+9.34")


@pytest.mark.parametrize("ends", [START - 1, START])
def test_before_any_session_after_the_start(rev_db, tmp_path, ends):
    """The copy's last session before the start, or the start itself (its buy
    is a day later): no day, no number, and the command ends well."""

    out = ran(rev_db, tmp_path / "out", "--cutoff", DAYS[ends].isoformat())
    tables = base.read_json(out / "tables.json")
    assert (tables["days"], tables["verdict"]) == (0, "樣本不足")
    assert tables["against_base"] == {"daily": None, "trades": None}
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 0／60 日）" in summary and "起日後還沒有交易日。" in summary


def test_the_report_says_it_is_a_nomination(rev_run):
    lines = (rev_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# REV 前瞻觀察（初篩提名）的前瞻紀錄")
    first = [line for line in lines if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[1].startswith("- 對母體超額")
    assert first[2].startswith("- 判定：") and "沒有跑過驗證段，不是通過" in first[2]
    assert "看的是 REV 有沒有贏過母體，不是 REV 有沒有比 H2 好" in first[2]
    assert any(line.startswith("前 60 個交易日部位還沒建滿") for line in lines)
    assert first[3].startswith("- 定義：first_screen 第 1 版的 REV（H2 前 20 名")
    assert "## REV 減 H2（只列出，不判定）" in lines
    with (rev_run / "picks.csv").open(encoding="utf-8", newline="") as handle:
        assert next(csv.reader(handle)) == [
            "signal_date", "rank", "exchange", "symbol", "status", "high_gap_240",
            "revenue_yoy", "tie",
        ]  # fmt: skip


# REV's forward outputs on ``rev_db`` (written by the commit that added the
# entry, #2007): a change is a new entry, not an edit.
REV_DIGESTS = {
    "summary.md": "1c4598ed71b1b93fd500fbf89aca6125822f47fa0e5d775823c55790151a69d8",
    "tables.json": "1cb6a059a10a6d4528805e890d9336a402d4be24c278960785bd70095b897eef",
    "equity.csv": "7e71db6e46d0619a26abd485580e3366e30a90926fbe843c22b96e3b77c51fa8",
    "picks.csv": "af9166eb66dca8dfbb42778775c8469683f4c93f6da1eb87ab8e9fb406705b9f",
    "trades.csv": "82edc3617cc5960ef54a711fcdab546c3ba4330806e2b7c95fdf6233064d53ae",
}


def test_rev_output_is_frozen(rev_run):
    assert base.digests(rev_run) == REV_DIGESTS
