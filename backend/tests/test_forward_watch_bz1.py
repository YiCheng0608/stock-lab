"""tools/research/forward_watch.py: the frozen forward entry of round 59's BZ1
(#1685; 前瞻觀察 on its validation, #1607 7875307883).

BZ1's definition is round59_research 第 1 版's (``definitions_sha256``
7f37e0db…2cad87e, the hash of #1607's two reports); the entry adds only the
start (2026-12-20, the day its validation was written to the ledger), the 60
sessions before a verdict and the kind.  The engine is round59_research's
own: each signal date's rebuilt pool (#1604), the tool's ``orderings``, its
delisting exits and ``portfolio_research.simulate`` for the top 5 and for the
same pool, all of it (the registered benchmark) at K 20.

The copy is #1604's fixture (four stocks over 262 sessions, 2024; the pool
has its 241 sessions of history from session 240 on), reused as
test_round59_research does; it ends before the frozen start, so the runs on
it pass a ``since`` (``run_watch``'s, for the tests only) and the command's
run is the frozen one with no session yet.  The five output files are locked
by ``BZ1_DIGESTS``.
"""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_forward_bz1_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_forward_bz1_base"] = base
_spec.loader.exec_module(base)
copy_db = base.copy_db  # #1604's fixture database, reused as is
SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

# forward_watch imports round60_research (#1705), which imports hold_grid and
# with it same_pool_compare and perf_panel.  Other files reload
# portfolio_research, so leave none of those behind: a later file would get
# them bound to an older portfolio_research (as test_hold_grid, test_perf_panel).
_OWN = {"same_pool_compare", "perf_panel", "hold_grid"} - set(sys.modules)
lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("explore_research")
r10 = _tool("round10_research")
r15 = _tool("round15_research")
r17 = _tool("round17_research")
r59 = _tool("round59_research")
tool = _tool("forward_watch")
for _name in _OWN:
    sys.modules.pop(_name, None)

BZ1_SHA256 = "7f37e0db23ce5101a15ca47f52aaf8de5096436ac86ab54c1c37c56722cad87e"
DAYS = trading_days(SESSIONS)
START = 244  # the tests' start: the pool has its history from session 240
SINCE = DAYS[START]


# --- the frozen entry -------------------------------------------------------------


def test_bz1_is_the_frozen_entry():
    # CC3: #1705; the three zones: #1712
    assert list(tool.WATCHES)[-5:] == ["BZ1", "CC3", "TZS", "TZT", "TZW"]
    assert tool.WATCHES["BZ1"] == {
        "kind": "前瞻觀察",
        "source": "round59_research",
        "source_version": 1,
        "code": "BZ1",
        "definitions_sha256": BZ1_SHA256,
        "since": date(2026, 12, 20),
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1607#issuecomment-7875307883"
        ),
    }
    # the definition #1607's exploration and validation ran: imported, not copied
    assert tool.SOURCES["round59_research"] is r59
    assert tool.definition("BZ1") is r59.HYPOTHESES["BZ1"]
    assert r59.VERSION == 1 and r59.definitions_sha256() == BZ1_SHA256
    assert tool.source_problems("BZ1") == []
    assert tool.definition("BZ1") == {
        "name": "營收獲利",
        "label": (
            "`revenue_yoy` 與 `eps_growth_yield_raw`（單季 EPS 年增額 ÷ T 未還原收盤）"
            "兩個池內百分位分數的平均，大者先"
        ),
        "factors": ("revenue_yoy", "eps_growth_yield_raw"),
    }
    # N, K, the warm-up and the loads are the tool's constants (in its hash)
    assert tool.POOL_SIZING == {"top": 5, "hold": 20}
    assert (r59.TOP, r59.MAIN_HOLD, r59.LOAD_DAYS) == (5, 20, 400)
    assert r59.FUNDAMENTALS and r59.CAPITAL_REDUCTION
    assert tool.ENGINES["round59_research"] is tool.round59_pool
    assert tool.display("BZ1") == "BZ1"
    assert tool.KIND_NOTES[tool.WATCHES["BZ1"]["kind"]].startswith("前瞻觀察的對象")


def test_the_other_entries_and_their_sources_are_unchanged():
    """AC-3: every other row's source is the version and hash it was
    registered by, explore_research's and round10_research's among them."""

    assert er.VERSION == 2
    assert er.definitions_sha256() == tool.WATCHES["X4"]["definitions_sha256"]
    assert r10.VERSION == 1
    assert r10.definitions_sha256() == tool.WATCHES["F2"]["definitions_sha256"]
    for name in tool.WATCHES:
        assert tool.source_problems(name) == [], name
    assert tool.ENGINES["explore_research"] is tool.explore_daily
    assert tool.ENGINES["round10_research"] is tool.round10_portfolio


def test_the_command_takes_bz1_and_no_parameter(tmp_path):
    choices = next(a for a in tool._parser()._actions if "--watch" in a.option_strings)
    assert "BZ1" in choices.choices
    base_argv = ["--db", "x", "--out", str(tmp_path), "--watch", "BZ1"]
    for extra in (
        ["--since", "2024-12-02"],
        ["--top", "10"],
        ["--hold", "5"],
        ["--population", "market"],
    ):
        with pytest.raises(SystemExit) as stopped:
            tool.main([*base_argv, *extra])
        assert stopped.value.code == 2


# --- on the fixture copy ----------------------------------------------------------


def no_window(monkeypatch):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)


APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def one_process(run):
    """The command is one process per run; restore the app's paths."""

    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def forward(db: Path, out: Path, since: date = SINCE, cutoff: date | None = None):
    return one_process(
        lambda: tool.run_watch(db, "BZ1", out, cutoff=cutoff, since=since)
    )


def watch(db: Path, out: Path, *extra: str) -> int:
    argv = ["--db", str(db), "--watch", "BZ1", "--out", str(out), "--min-free-gb", "0"]
    return one_process(lambda: tool.main([*argv, *extra]))


def edited(db: Path, tmp_path: Path, name: str, *statements: tuple) -> Path:
    path = tmp_path / name / "stock.db"
    path.parent.mkdir()
    shutil.copy(db, path)
    con = sqlite3.connect(path)
    try:
        for statement in statements:
            con.execute(*statement)
        con.commit()
    finally:
        con.close()
    return path


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


VOLATILE_LINES = ("- 副本：", "- 耗時 ", "- 重現：")


def normalized(out: Path, copy: bool = True) -> dict[str, str]:
    """The five files without what changes from run to run (``copy`` False:
    also without the copy's facts, for two copies of different lengths)."""

    tables = read_json(out / "tables.json")
    for key in tool.VOLATILE_KEYS:
        tables.pop(key)
    tables["copy"].pop("mtime")
    if not copy:
        tables.pop("copy")
    summary = [
        line
        for line in (out / "summary.md").read_text(encoding="utf-8").splitlines()
        if not line.startswith(VOLATILE_LINES)
    ]
    texts = {
        "tables.json": json.dumps(tables, ensure_ascii=False, indent=2, default=str),
        "summary.md": "\n".join(summary),
    }
    for name in ("equity.csv", "picks.csv", "trades.csv"):
        texts[name] = (out / name).read_text(encoding="utf-8")
    return texts


def digests(out: Path) -> dict[str, str]:
    return {
        name: hashlib.sha256(text.encode("utf-8")).hexdigest()
        for name, text in normalized(out).items()
    }


# BZ1's forward outputs on ``copy_db`` from ``SINCE`` (written by the commit
# that added the entry, #1685): a change of the definition, the pool, the
# engine, the costs or the report fails here and is a new entry, not an edit.
BZ1_DIGESTS = {
    "summary.md": "74d52d20d1cd7c9fa35f30cf885ec1160c3e41d080752e0e3bac983057198aeb",
    "tables.json": "5312e131140efd999d80d810dd87aa65c34fa8d0a05c656c1f6c69844a63f401",
    "equity.csv": "db8ba06ad993b528b41918b36c498bd495b426b48a6122468dd9c39e58e4edab",
    "picks.csv": "2dd91f1f5e33aa020b577ba83ca6f51ed1fdbfcce05d21ccd8b780201a385ad0",
    "trades.csv": "ce965c3770d1fef8434a096d6698834a235af2442e1c2d7ac813f84e38380d83",
}


@pytest.fixture(scope="module")
def bz1_run(copy_db, tmp_path_factory):  # noqa: F811
    """From ``SINCE`` to the copy's last session."""

    out = tmp_path_factory.mktemp("bz1") / "out"
    forward(copy_db, out)
    return out


def test_bz1_output_is_frozen(bz1_run):
    assert digests(bz1_run) == BZ1_DIGESTS


def test_bz1_reports_its_kind_its_pool_and_round59s_picks(bz1_run):
    tables = read_json(bz1_run / "tables.json")
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        "BZ1",
        "前瞻觀察",
        60,
    )
    assert tables["entry"]["source"] == "round59_research"
    assert tables["definition"]["factors"] == ["revenue_yoy", "eps_growth_yield_raw"]
    assert tables["sizing"] == {"top": 5, "hold": 20}
    assert tables["days"] == SESSIONS - 1 - START < 60
    assert tables["verdict"] == "樣本不足"
    assert tables["excess"]["population"]["days"] == tables["days"]
    assert tables["excess"]["population"]["mean"] is not None
    assert set(tables["counts"]) == {"BZ1", "population"}
    assert set(tables["curves"]) == {"taiex", "BZ1", "population"}
    assert tables["counts"]["BZ1"]["bought"] > 0
    pool = tables["pool"]
    assert pool["list_dates"] == tables["signal_days"] == SESSIONS - 1 - START
    assert pool["no_pool"] == [] and pool["mean_size"] > 0
    summary = (bz1_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0] == "# BZ1 前瞻觀察的前瞻紀錄（forward_watch 第 1 版，#868）"
    first = [line for line in summary if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[1].startswith("- 對同池全部超額")
    assert f"累積 {tables['days']} 日" in first[1]
    assert first[2].startswith("- 判定：**樣本不足（累積 17／60 日）**")
    assert "判到「輸給基準」也只記錄" in first[2]
    assert first[3].startswith("- 定義：round59_research 第 1 版的 BZ1")
    assert "N＝5、K＝20" in first[3]
    assert BZ1_SHA256 in first[3] and "issuecomment-7875307883" in first[3]
    text = "\n".join(summary)
    assert "同一天的同池全部" in text and "| 同池全部（基準） |" in text
    assert "## 候選池（只列出）" in text and "## 資料覆蓋" in text
    assert read_csv(bz1_run / "equity.csv")[0].keys() == {
        "date",
        "BZ1",
        "population",
        "taiex_close",
    }
    lines = (bz1_run / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == (
        "signal_date,rank,exchange,symbol,revenue_yoy,eps_growth_yield_raw,"
        "score,pool_size,tie"
    )
    picks = read_csv(bz1_run / "picks.csv")
    by_day: dict[str, list[dict]] = {}
    for row in picks:
        by_day.setdefault(row["signal_date"], []).append(row)
    assert len(by_day) == SESSIONS - 1 - START
    for rows in by_day.values():
        scores = [float(row["score"]) for row in rows]
        assert scores == sorted(scores, reverse=True)
        assert len(rows) == min(5, int(rows[0]["pool_size"]))
    # stock 2's revenue +40% is known from session SESSIONS - 5: from then on
    # it is first (the only name with a revenue_yoy)
    known = by_day[DAYS[SESSIONS - 5].isoformat()]
    assert known[0]["symbol"] == "1102" and float(
        known[0]["revenue_yoy"]
    ) == pytest.approx(0.4)
    assert DAYS[-1].isoformat() == tables["cutoff"]


# --- causality and the start ------------------------------------------------------


def test_only_signal_dates_from_the_start_count(bz1_run):
    tables = read_json(bz1_run / "tables.json")
    assert tables["since"] == SINCE.isoformat()
    assert tables["first_signal"] == SINCE.isoformat()
    picks = read_csv(bz1_run / "picks.csv")
    assert min(row["signal_date"] for row in picks) == SINCE.isoformat()
    equity = read_csv(bz1_run / "equity.csv")
    assert equity[0]["date"] == DAYS[START + 1].isoformat()
    trades = read_csv(bz1_run / "trades.csv")
    assert min(row["bought"] for row in trades) == DAYS[START + 1].isoformat()


def test_a_signal_date_without_the_pools_history_is_cash(copy_db, tmp_path):
    """Sessions 238 and 239 have fewer than 241 sessions of history: no pool,
    their buy sessions are cash on both sides; the list starts at 240."""

    out = tmp_path / "out"
    forward(copy_db, out, since=DAYS[238])
    tables = read_json(out / "tables.json")
    assert tables["pool"]["no_pool"] == [DAYS[238].isoformat(), DAYS[239].isoformat()]
    assert tables["first_signal"] == DAYS[240].isoformat()
    equity = read_csv(out / "equity.csv")
    assert [row["date"] for row in equity[:3]] == [d.isoformat() for d in DAYS[239:242]]
    for row in equity[:2]:
        assert (row["BZ1"], row["population"]) == ("1.00000000", "1.00000000")
    assert min(row["bought"] for row in read_csv(out / "trades.csv")) == (
        DAYS[241].isoformat()
    )
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert f"{DAYS[238].isoformat()}、{DAYS[239].isoformat()}" in summary


def test_more_days_at_the_end_change_no_earlier_number(copy_db, tmp_path):
    """The copy cut at a session and the longer copy with that cutoff give the
    same files; without the cutoff, the earlier days' rows are the same."""

    cut = DAYS[SESSIONS - 4]
    short = edited(
        copy_db,
        tmp_path,
        "short",
        ("delete from market_bars where trading_date > ?", (cut.isoformat(),)),
        ("delete from chip_snapshots where trading_date > ?", (cut.isoformat(),)),
    )
    first, again, longer = tmp_path / "first", tmp_path / "again", tmp_path / "longer"
    forward(short, first)
    forward(copy_db, again, cutoff=cut)
    forward(copy_db, longer)
    assert normalized(again, copy=False) == normalized(first, copy=False)
    base_tables = read_json(first / "tables.json")
    assert base_tables["days"] == SESSIONS - 4 - START
    for name in ("equity.csv", "picks.csv"):
        rows, more = read_csv(first / name), read_csv(longer / name)
        assert len(more) > len(rows) and more[: len(rows)] == rows


def test_the_frozen_command_before_any_session_after_the_start(
    copy_db, tmp_path, monkeypatch, capsys
):
    """The command as frozen on a copy that ends before 2026-12-20: 0 days,
    no simulation, 樣本不足, exit 0."""

    no_window(monkeypatch)
    out = tmp_path / "out"
    assert watch(copy_db, out) == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (line["verdict"], line["days"], line["watch"]) == ("樣本不足", 0, "BZ1")
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 0／60 日）" in summary and "前瞻起日 2026-12-20" in summary
    assert read_json(out / "tables.json")["pool"] == {
        "list_dates": 0,
        "no_pool": [],
        "mean_size": None,
    }
    assert (out / "equity.csv").read_text(encoding="utf-8").splitlines() == [
        "date,BZ1,population,taiex_close"
    ]


@pytest.mark.parametrize(
    ("attribute", "value", "message"),
    [("VERSION", 2, "version 2"), ("HYPOTHESES", None, "definitions_sha256")],
)
def test_a_changed_source_is_refused(
    copy_db, tmp_path, monkeypatch, capsys, attribute, value, message
):
    no_window(monkeypatch)
    if value is None:
        changed = {
            **r59.HYPOTHESES,
            "BZ1": {**r59.HYPOTHESES["BZ1"], "factors": ("revenue_yoy",)},
        }
        monkeypatch.setattr(r59, "HYPOTHESES", changed)
    else:
        monkeypatch.setattr(r59, attribute, value)
    out = tmp_path / "out"
    assert watch(copy_db, out) == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any(message in problem for problem in refused)
    assert not out.exists()


def test_the_entry_is_round59_researchs_own(copy_db, bz1_run, monkeypatch):
    """round59_research's own rebuild of a segment from the start gives the
    same list dates, pools and BZ1 top 5: the definition, the pool and the
    ordering are the ones #1607 ran, not a second copy."""

    # a later segment's first list date is the session before its first day
    segment = (DAYS[START + 1], DAYS[-1])
    monkeypatch.setattr(r59, "SEGMENTS", {**r59.SEGMENTS, "used": segment})
    market = one_process(lambda: r59.load(copy_db, "used", bz1_run.parent / "raw"))
    end = r59.segment_end(market.panel, "used")
    days = r59.rebuild(market, copy_db, "used", end, lambda text: None)
    order = r59.orderings(days)["BZ1"]
    expected = [
        (item["day"].isoformat(), market.panel.symbols[iid][1])
        for item, ranked in zip(days, order)
        for iid in ranked[: r59.TOP]
    ]
    picks = read_csv(bz1_run / "picks.csv")
    assert [(row["signal_date"], row["symbol"]) for row in picks] == expected
    sizes = {row["signal_date"]: int(row["pool_size"]) for row in picks}
    assert sizes == {item["day"].isoformat(): len(item["pool"]) for item in days}
