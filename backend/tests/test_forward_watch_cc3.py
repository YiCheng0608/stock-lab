"""tools/research/forward_watch.py: the frozen forward entry of round 60's CC3
(#1705; 前瞻觀察 on its validation, #1703 7892795012).

CC3's definition is round60_research 第 1 版's (``definitions_sha256``
77b51294…3046d2a54, the hash of #1703's two reports); the entry adds only the
start (2026-12-21, the day its validation was written to the ledger), the 60
sessions before a verdict and the kind.  The engine is round60_research's
own pieces: each signal date's rebuilt candidate pool (#1604), the tool's
``trend_ids`` (close > MA20 > MA60, MA20 above its value 5 sessions before)
and ``ordered`` (the names meeting it first, then the pool's order), its
delisting exits and ``portfolio_research.simulate`` for the top 5 and for
the same pool, all of it (the registered benchmark) at K 10.

The copy is #1604's fixture (four stocks over 262 sessions, 2024; the pool
has its 241 sessions of history from session 240 on), reused as
test_round60_research does; it ends before the frozen start, so the runs on
it pass a ``since`` (``run_watch``'s, for the tests only) and the command's
run is the frozen one with no session yet.  The five output files are locked
by ``CC3_DIGESTS``.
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
_spec = importlib.util.spec_from_file_location("_forward_cc3_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_forward_cc3_base"] = base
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
r60 = _tool("round60_research")
tool = _tool("forward_watch")
for _name in _OWN:
    sys.modules.pop(_name, None)

WATCH = "CC3"
CC3_SHA256 = "77b512942490bf3df4c1c1ce1fb0f9587d017e1761e1080ee611bdf3046d2a54"
# Every other source's registered version and hash (AC-3): unchanged by #1705
SOURCE_HASHES = {
    "explore_research": (
        2,
        "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63",
    ),
    "round10_research": (
        1,
        "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9",
    ),
    "round15_research": (
        1,
        "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e",
    ),
    "round17_research": (
        1,
        "505666ec2537fdb6b77086ce6b633bd6b58b4a61de8b7aa5f6213ef18d4c95df",
    ),
    "round59_research": (
        1,
        "7f37e0db23ce5101a15ca47f52aaf8de5096436ac86ab54c1c37c56722cad87e",
    ),
}
DAYS = trading_days(SESSIONS)
START = 244  # the tests' start: the pool has its history from session 240
SINCE = DAYS[START]


# --- the frozen entry -------------------------------------------------------------


def test_cc3_is_the_frozen_entry():
    assert list(tool.WATCHES)[-4:] == ["CC3", "TZS", "TZT", "TZW"]  # TZ*: #1712
    assert tool.WATCHES["CC3"] == {
        "kind": "前瞻觀察",
        "source": "round60_research",
        "source_version": 1,
        "code": "CC3",
        "definitions_sha256": CC3_SHA256,
        "since": date(2026, 12, 21),
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1703#issuecomment-7892795012"
        ),
    }
    # the definition #1703's exploration and validation ran: imported, not copied
    assert tool.SOURCES["round60_research"] is r60
    assert tool.definition("CC3") is r60.HYPOTHESES["CC3"]
    assert r60.VERSION == 1 and r60.definitions_sha256() == CC3_SHA256
    assert tool.source_problems("CC3") == []
    assert tool.definition("CC3") == {
        "name": "趨勢延續",
        "pool": "candidate_pool",
        "hold": 10,
        "condition": "trend",
        "label": (
            "候選池裡 T 收盤 > MA20 > MA60 且 MA20 高於 5 個交易日前的 MA20 的先，"
            "其餘照池的名次；取前 5 名、K＝10"
        ),
    }
    # N, the trend's sessions and the warm-up are the tool's constants (in its hash)
    assert tool.round60_sizing("CC3") == {"top": 5, "hold": 10}
    assert (r60.TOP, r60.LOAD_DAYS, r60.CAPITAL_REDUCTION) == (5, 400, True)
    assert (r60.TREND_FAST, r60.TREND_SLOW, r60.TREND_SLOPE) == (20, 60, 5)
    assert tool.ENGINES["round60_research"] is tool.round60_pool
    assert tool.display("CC3") == "CC3"
    assert tool.KIND_NOTES[tool.WATCHES["CC3"]["kind"]].startswith("前瞻觀察的對象")


def test_the_other_entries_and_their_sources_are_unchanged():
    """AC-3: every other row's source is the version and hash it was
    registered by, round59_research's among them."""

    for name, (version, sha) in SOURCE_HASHES.items():
        source = tool.SOURCES[name]
        assert (source.VERSION, source.definitions_sha256()) == (version, sha), name
    for name in tool.WATCHES:
        assert tool.source_problems(name) == [], name
    assert tool.ENGINES["round59_research"] is tool.round59_pool
    assert tool.POOL_SIZING == {"top": 5, "hold": 20}


def test_the_command_takes_cc3_and_no_parameter(tmp_path):
    choices = next(a for a in tool._parser()._actions if "--watch" in a.option_strings)
    assert "CC3" in choices.choices
    base_argv = ["--db", "x", "--out", str(tmp_path), "--watch", "CC3"]
    for extra in (
        ["--since", "2024-12-02"],
        ["--top", "10"],
        ["--hold", "5"],
        ["--population", "market"],
        ["--condition", "new_high_240"],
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
        lambda: tool.run_watch(db, WATCH, out, cutoff=cutoff, since=since)
    )


def watch(db: Path, out: Path, *extra: str) -> int:
    argv = ["--db", str(db), "--watch", WATCH, "--out", str(out), "--min-free-gb", "0"]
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


# CC3's forward outputs on ``copy_db`` from ``SINCE`` (written by the commit
# that added the entry, #1705): a change of the definition, the pool, the
# engine, the costs or the report fails here and is a new entry, not an edit.
CC3_DIGESTS = {
    "summary.md": "07be819c8c29ac53b6464518210445f0e2a5b1725f82f1dcdef51cd44ed505ee",
    "tables.json": "2ecebd92f54100f2e635a2c358645ed75d2004001f907c2e63ffb3095dc2025d",
    "equity.csv": "32c901754ada7e3a66b2d4f095d684c7075be368b042cf05df9c94410d0a0ded",
    "picks.csv": "4b88fc1563516a1854e6b700191fba1e169d923d42bd5c97d24088976ad7c76a",
    "trades.csv": "b96a0fe18c8ac9a9570ae580812443757db7c9f2048c91a460c9be02caa86a81",
}


@pytest.fixture(scope="module")
def cc3_run(copy_db, tmp_path_factory):  # noqa: F811
    """From ``SINCE`` to the copy's last session."""

    out = tmp_path_factory.mktemp("cc3") / "out"
    forward(copy_db, out)
    return out


def test_cc3_output_is_frozen(cc3_run):
    assert digests(cc3_run) == CC3_DIGESTS


def test_cc3_reports_its_kind_its_pool_and_round60s_picks(cc3_run):
    tables = read_json(cc3_run / "tables.json")
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        "CC3",
        "前瞻觀察",
        60,
    )
    assert tables["entry"]["source"] == "round60_research"
    assert tables["definition"]["condition"] == "trend"
    assert tables["sizing"] == {"top": 5, "hold": 10}
    assert tables["days"] == SESSIONS - 1 - START < 60
    assert tables["verdict"] == "樣本不足"
    assert tables["excess"]["population"]["days"] == tables["days"]
    assert tables["excess"]["population"]["mean"] is not None
    assert set(tables["counts"]) == {"CC3", "population"}
    assert set(tables["curves"]) == {"taiex", "CC3", "population"}
    assert tables["counts"]["CC3"]["bought"] > 0
    pool = tables["pool"]
    assert pool["list_dates"] == tables["signal_days"] == SESSIONS - 1 - START
    assert pool["no_pool"] == [] and pool["mean_size"] > 0
    cov = tables["coverage"]["2024"]["CC3"]
    assert cov["days"] == pool["list_dates"] and cov["mean_pool"] == pool["mean_size"]
    summary = (cc3_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0] == "# CC3 前瞻觀察的前瞻紀錄（forward_watch 第 1 版，#868）"
    first = [line for line in summary if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[1].startswith("- 對同池全部超額")
    assert f"累積 {tables['days']} 日" in first[1]
    assert first[2].startswith("- 判定：**樣本不足（累積 17／60 日）**")
    assert "判到「輸給基準」也只記錄" in first[2]
    assert first[3].startswith("- 定義：round60_research 第 1 版的 CC3")
    assert "N＝5、K＝10" in first[3]
    assert CC3_SHA256 in first[3] and "issuecomment-7892795012" in first[3]
    text = "\n".join(summary)
    assert "符合條件的先、其餘照池的名次" in text and "第 10 根收盤賣" in text
    assert "同一天的同池全部" in text and "| 同池全部（基準） |" in text
    assert "## 候選池（只列出）" in text and "## 資料覆蓋" in text
    assert "| 2024 | CC3 | 17 |" in text
    assert read_csv(cc3_run / "equity.csv")[0].keys() == {
        "date",
        "CC3",
        "population",
        "taiex_close",
    }
    lines = (cc3_run / "picks.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "signal_date,rank,exchange,symbol,met,pool_size,tie"
    by_day: dict[str, list[dict]] = {}
    for row in read_csv(cc3_run / "picks.csv"):
        by_day.setdefault(row["signal_date"], []).append(row)
    assert len(by_day) == SESSIONS - 1 - START
    for rows in by_day.values():
        assert len(rows) == min(5, int(rows[0]["pool_size"]))
        met = [row for row in rows if row["met"] == "1"]
        rest = [row for row in rows if row["met"] == "0"]
        # the names meeting the condition first, each part in the pool's order
        assert rows == met + rest
        for part in (met, rest):
            ties = [int(row["tie"]) for row in part]
            assert ties == sorted(ties)
    # the condition moves names ahead of the pool's order on the fixture
    assert any(rows[0]["tie"] != "1" for rows in by_day.values())
    assert DAYS[-1].isoformat() == tables["cutoff"]


def test_the_met_names_are_the_trend_by_hand(copy_db, cc3_run):  # noqa: F811
    """By hand on the copy: each name marked ``met`` is close > MA20 > MA60
    with MA20 above its value 5 sessions before, on the 60 adjusted closes
    to T (``trend_ids`` on the 241-session window)."""

    market = one_process(
        lambda: pr.load_market(
            copy_db, DAYS[0], cc3_run.parent / "raw2",
            capital_reduction=True,
        )
    )  # fmt: skip
    panel = market.panel
    by_symbol = {symbol: iid for iid, (_, symbol, _) in panel.symbols.items()}
    checked = 0
    for row in read_csv(cc3_run / "picks.csv"):
        day = date.fromisoformat(row["signal_date"])
        series = panel.series[by_symbol[row["symbol"]]]
        at = panel.sessions.index(day)
        closes = [series.close[k] for k in range(at - 59, at + 1)]
        fast = sum(closes[-20:]) / 20
        slow = sum(closes) / 60
        before = sum(closes[-25:-5]) / 20
        expected = closes[-1] > fast > slow and fast > before
        assert row["met"] == str(int(expected)), row
        checked += 1
    assert checked == len(read_csv(cc3_run / "picks.csv")) > 0


# --- causality and the start ------------------------------------------------------


def test_only_signal_dates_from_the_start_count(cc3_run):
    tables = read_json(cc3_run / "tables.json")
    assert tables["since"] == SINCE.isoformat()
    assert tables["first_signal"] == SINCE.isoformat()
    picks = read_csv(cc3_run / "picks.csv")
    assert min(row["signal_date"] for row in picks) == SINCE.isoformat()
    equity = read_csv(cc3_run / "equity.csv")
    assert equity[0]["date"] == DAYS[START + 1].isoformat()
    trades = read_csv(cc3_run / "trades.csv")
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
        assert (row["CC3"], row["population"]) == ("1.00000000", "1.00000000")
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
    """The command as frozen on a copy that ends before 2026-12-21: 0 days,
    no simulation, 樣本不足, exit 0."""

    no_window(monkeypatch)
    out = tmp_path / "out"
    assert watch(copy_db, out) == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (line["verdict"], line["days"], line["watch"]) == ("樣本不足", 0, "CC3")
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 0／60 日）" in summary and "前瞻起日 2026-12-21" in summary
    tables = read_json(out / "tables.json")
    assert tables["pool"] == {"list_dates": 0, "no_pool": [], "mean_size": None}
    assert tables["sizing"] == {"top": 5, "hold": 10}
    assert (out / "equity.csv").read_text(encoding="utf-8").splitlines() == [
        "date,CC3,population,taiex_close"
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
        changed = {**r60.HYPOTHESES, "CC3": {**r60.HYPOTHESES["CC3"], "hold": 20}}
        monkeypatch.setattr(r60, "HYPOTHESES", changed)
    else:
        monkeypatch.setattr(r60, attribute, value)
    out = tmp_path / "out"
    assert watch(copy_db, out) == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any(message in problem for problem in refused)
    assert not out.exists()


def test_the_entry_is_round60_researchs_own(copy_db, cc3_run, monkeypatch):
    """round60_research's own rebuild of a segment from the start gives the
    same list dates, candidate pools, met names and CC3 top 5: the
    definition, the pool and the ordering are the ones #1703 ran, not a
    second copy.  (Its rebuild also needs M1's member table for CC2: a
    one-snapshot stand-in, as test_round60_research's.)"""

    monkeypatch.setattr(r60.ms, "read_members", lambda path, end: {DAYS[0]: []})
    segment = (SINCE, DAYS[-1])
    monkeypatch.setattr(r60, "SEGMENTS", {**r60.SEGMENTS, "used": segment})
    inputs = one_process(
        lambda: r60.load(copy_db, Path("unused"), "used", cc3_run.parent / "raw3")
    )
    end = r60.segment_end(inputs.panel, "used")
    days = r60.rebuild(inputs, copy_db, "used", end, lambda text: None)
    order = r60.orderings(days)["CC3"]
    panel = inputs.panel
    expected = [
        (
            item["day"].isoformat(),
            panel.symbols[iid][1],
            str(int(iid in item["met"]["CC3"])),
            str(len(item["pools"]["candidate_pool"])),
        )
        for item, ranked in zip(days, order)
        for iid in ranked[: r60.TOP]
    ]
    picks = read_csv(cc3_run / "picks.csv")
    assert [
        (row["signal_date"], row["symbol"], row["met"], row["pool_size"])
        for row in picks
    ] == expected
