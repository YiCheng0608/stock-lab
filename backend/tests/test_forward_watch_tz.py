"""tools/research/forward_watch.py: the three zones of three_zone_preview 第 1
版 forward (#1712, #1695 期 4; 決定 7894941365).

Each zone is one ``WATCHES`` row (``TZS``, ``TZT``, ``TZW``, kind 研究預覽)
whose definition is the preview's, frozen by ``FROZEN_SHA256`` 3948584e…
(the merge commit ab89a58c of PR #1708, 2026-12-21).  The engine calls the
preview's own pieces (``rebuild_one``, ``zone_lists``, ``dedupe``,
``day_rows``, ``stats``) and runs the zone's names after the
de-duplication (not refilled: an empty day is cash) and the zone's pool, all
of it, in ``simulate`` at the zone's K; the names before are listed only.

The copy is #1604's fixture (four stocks over 262 sessions, 2024); it ends
before the frozen start, so the runs on it pass a ``since`` (``run_watch``'s,
for the tests only) and the command's run is the frozen one with no session
yet.  The five output files of each zone are locked by ``DIGESTS``.

The short zone ended at 2026-12-24 (#1955) and the trend zone at 2026-12-31
(#1995): their runs past that day are refused, on ``test_forward_watch.build``'s
copy (sessions to 2027), and the run up to it is the one the tool gave before
they ended (``ENDED_DIGESTS``).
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
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

_BASE = Path(__file__).resolve().parent / "test_backtest_baseline.py"
_spec = importlib.util.spec_from_file_location("_forward_tz_base", _BASE)
base = importlib.util.module_from_spec(_spec)
sys.modules["_forward_tz_base"] = base
_spec.loader.exec_module(base)
copy_db = base.copy_db  # #1604's fixture database, reused as is
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_forward_watch as fwt  # noqa: E402

SESSIONS, _tool, trading_days = base.SESSIONS, base._tool, base.trading_days

lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
r60 = _tool("round60_research")
tzp = _tool("three_zone_preview")
tool = _tool("forward_watch")

TZ_SHA256 = "3948584e8672cccbb95c8b9a402b191e394c5cc61331ec6d6086f04a24c0b7dc"
DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1712#issuecomment-7894941365"
)
# An ended zone: its last session and the decision
ENDED = {
    "TZS": (
        date(2026, 12, 24),
        "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8133724328",
    ),
    "TZT": (
        date(2026, 12, 31),
        "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906",
    ),
}
ZONES = {"TZS": "short", "TZT": "trend", "TZW": "swing"}
HOLDS = {"TZS": 5, "TZT": 10, "TZW": 20}
DAYS = trading_days(SESSIONS)
START = 244  # the tests' start: the pools have their history from session 240
SINCE = DAYS[START]


# --- the frozen entries ---------------------------------------------------------


def test_the_three_zones_are_the_frozen_entries():
    assert list(tool.WATCHES)[-4:-1] == ["TZS", "TZT", "TZW"]
    for key, zone in ZONES.items():
        assert tool.WATCHES[key] == {
            "kind": "研究預覽",
            "source": "three_zone_preview",
            "source_version": 1,
            "code": key,
            "definitions_sha256": TZ_SHA256,
            "since": date(2026, 12, 21),
            "min_days": 60,
            "registered": DECISION,
            **(dict(zip(("ended", "ended_by"), ENDED[key])) if key in ENDED else {}),
        }
        assert tool.TZ_ZONES[key] == zone
        assert tool.source_problems(key) == []
        assert tool.display(key) == key
        assert tool.zone_sizing(key) == {"top": 5, "hold": HOLDS[key]}
        spec = tool.definition(key)
        frozen = tzp.definitions()
        # read from the preview's definitions (the hash's text), not copied
        assert {k: spec[k] for k in frozen["zones"][zone]} == frozen["zones"][zone]
        assert spec["zone"] == zone and spec["dedupe"] == frozen["dedupe"]
        assert spec["overlaps"] == frozen["overlaps"]
        assert spec["hold"] == HOLDS[key]
    assert tool.SOURCES["three_zone_preview"] is tzp
    assert tzp.VERSION == 1 and tzp.FROZEN_SHA256 == TZ_SHA256
    assert tzp.definitions_sha256() == TZ_SHA256
    assert tool.ENGINES["three_zone_preview"] is tool.three_zone_pool
    note = tool.KIND_NOTES["研究預覽"]
    assert "只當紀錄，不判下架" in note
    # #1 決定 8249839906: decided, no proposal to wait for
    assert "趨勢區併進波段區" in note and "波段區留在研究預覽" in note
    assert ENDED["TZT"][1] in note and "提案" not in note


def test_every_other_entry_is_unchanged():
    """The rows before the three zones and their sources as registered."""

    assert list(tool.WATCHES)[:-4] == [
        "X4",
        "H2",
        "H2-product",
        "F2",
        "P2",
        "A1",
        "X4-product",
        "C1",
        "BZ1",
        "CC3",
    ]
    for name in tool.WATCHES:
        assert tool.source_problems(name) == [], name


def test_only_the_short_and_the_trend_zone_have_ended():
    """#1955, #1995: one field of the row, read in one place (``active``)."""

    assert [name for name in tool.WATCHES if name not in tool.active()] == list(ENDED)
    assert tool.active() == [name for name in tool.WATCHES if name not in ENDED]


def test_the_command_takes_the_zones_and_no_parameter(tmp_path):
    choices = next(a for a in tool._parser()._actions if "--watch" in a.option_strings)
    assert {"TZS", "TZT", "TZW"} <= set(choices.choices)
    base_argv = ["--db", "x", "--out", str(tmp_path), "--watch", "TZS"]
    for extra in (["--since", "2024-12-02"], ["--top", "10"], ["--hold", "5"]):
        with pytest.raises(SystemExit) as stopped:
            tool.main([*base_argv, *extra])
        assert stopped.value.code == 2


# --- the decision table (by hand) -------------------------------------------------


def fake_result(key: str, days: int, **numbers) -> dict:
    """A run's result with the numbers the decision reads."""

    overlaps = {
        name: {"mean": numbers.get(name, 0.2), "days": days, "skipped_days": 0}
        for name in ("short_trend", "trend_swing", "short_swing")
    }
    return {
        "watch": key,
        "days": days,
        "min_days": 60,
        "curves": {
            key: {"max_drawdown": numbers.get("drawdown", -0.10)},
            "population": {"max_drawdown": numbers.get("pool_drawdown", -0.10)},
        },
        "excess": {"population": {"mean": numbers.get("excess", 0.0002)}},
        "zone": {
            "overlaps": overlaps,
            "net_expectancy": {"trades": 9, "mean": numbers.get("net", 0.01)},
        },
    }


def statuses(key: str, days: int = 60, **numbers) -> list[str]:
    points = tool.zone_decision(key, fake_result(key, days, **numbers))["points"]
    return [points[n]["status"] for n in ("1", "2", "3", "4")]


def test_before_60_sessions_points_2_to_4_are_short_of_sample():
    assert statuses("TZT", 59) == ["不成立", "樣本不足", "樣本不足", "樣本不足"]
    assert statuses("TZT", 60) == ["不成立", "成立", "成立", "成立"]


def test_point_2_fails_at_5_points_deeper_exactly():
    # -0.15 - -0.10 = -0.05: 剛好深 5 點也不算 (#1608)
    assert statuses("TZW", drawdown=-0.15, pool_drawdown=-0.10)[1] == "不成立"
    assert statuses("TZW", drawdown=-0.1499, pool_drawdown=-0.10)[1] == "成立"
    assert statuses("TZW", drawdown=-0.05, pool_drawdown=-0.20)[1] == "成立"


def test_point_3_reads_the_adjacent_zones_only():
    assert statuses("TZS", short_trend=0.5)[2] == "成立"  # ≤ 50%
    assert statuses("TZS", short_trend=0.51)[2] == "不成立"
    assert statuses("TZS", trend_swing=0.9, short_swing=0.9)[2] == "成立"
    assert statuses("TZT", trend_swing=0.6)[2] == "不成立"  # both of its pairs
    assert statuses("TZT", short_trend=0.6)[2] == "不成立"
    assert statuses("TZW", short_trend=0.9, short_swing=0.9)[2] == "成立"
    assert statuses("TZW", trend_swing=0.464)[2] == "成立"
    assert statuses("TZW", trend_swing=None)[2] == "無法判定"


def test_point_4_needs_a_net_gain_and_the_validations_direction():
    assert statuses("TZW", net=-0.001)[3] == "不成立"
    assert statuses("TZW", excess=-0.0001)[3] == "不成立"  # validation +4.15 bps
    points = tool.zone_decision("TZT", fake_result("TZT", 60, excess=-0.0001))["points"]
    assert points["4"]["direction"] == "不一致"
    # the short pool's top 5 had no validation run
    points = tool.zone_decision("TZS", fake_result("TZS", 60))["points"]
    assert points["4"]["direction"] == "無法判定（驗證段沒有跑）"
    assert points["4"]["status"] == "無法判定"
    assert tool.TZ_VALIDATION["TZT"]["mean_bps"] == 3.88
    assert tool.TZ_VALIDATION["TZW"]["t"] == 2.15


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


def forward(db: Path, key: str, out: Path, since=SINCE, cutoff=None):
    return one_process(lambda: tool.run_watch(db, key, out, cutoff=cutoff, since=since))


def watch(db: Path, key: str, out: Path) -> int:
    argv = ["--db", str(db), "--watch", key, "--out", str(out), "--min-free-gb", "0"]
    return one_process(lambda: tool.main(argv))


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


@pytest.fixture(scope="module")
def runs(copy_db, tmp_path_factory):  # noqa: F811
    """Each zone and CC3 from ``SINCE`` to the copy's last session."""

    root = tmp_path_factory.mktemp("tz")
    for key in (*ZONES, "CC3"):
        forward(copy_db, key, root / key)
    return root


def narrow_swing(item, met):
    """The preview's zones cut for the tests: on the fixture the candidate
    pool has at most 4 names, so the frozen swing zone takes every name of
    the other two and they are always empty (cash).  Here the swing zone is
    its top 1 and the trend zone leaves out the short zone's names, so each
    zone keeps names (and some are still moved), to check what is bought."""

    lists = ZONE_LISTS(item, met)
    short = {pick.instrument_id for pick in lists["short"]}
    trend = [pick for pick in lists["trend"] if pick.instrument_id not in short]
    return {**lists, "trend": trend, "swing": lists["swing"][:1]}


ZONE_LISTS = tzp.zone_lists


@pytest.fixture(scope="module")
def narrow(copy_db, tmp_path_factory):  # noqa: F811
    root = tmp_path_factory.mktemp("tz-narrow")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tzp, "zone_lists", narrow_swing)
        for key in ZONES:
            forward(copy_db, key, root / key)
    return root


# The zones' forward outputs on ``copy_db`` from ``SINCE`` (written by the
# commit that added them, #1712): a change of the preview, the engine, the
# costs or the report fails here and is a new entry, not an edit.  #1993 and
# #1995 changed only the 研究預覽 note (KIND_NOTES, #1 8248590933, 8249839906) in
# summary.md and tables.json, here and in ENDED_DIGESTS; equity, picks and trades
# are the same.
DIGESTS = {
    "TZS": {
        "summary.md": "16784384962256639779d1dbecd332dacef2087f18f6a806d73b7ebfb546f605",
        "tables.json": "be0149f07ab74566df5950313c344b09f1f50d1111b2ab01b24ddaa89a837a5b",
        "equity.csv": "3e2b2f8ebb695590b8f4fc9aed70d8f847ff4c5be095feb39c7d45bc4c9e5139",
        "picks.csv": "9cd2d2ad92f40be91df3fdc2eab9d2f19e45229327b86b33fb5c1e7286982d03",
        "trades.csv": "863e02da67002ef30f7fb8e6ba75746f78a7ae57773d51bbd71f68dc0e5201b9",
    },
    "TZT": {
        "summary.md": "c1245cb0dcbc895ca899fc6a70de2d925b314badcfedc6bfaf75a11ba91c9eed",
        "tables.json": "e0c4e2efa25a4495c4be29b1c53f2dc465b8c897499fdd18815d6a80690273ac",
        "equity.csv": "579b787ec220408e56fc33d2c13d491054ff27d4f7c0a5f039fa202d15d97a2b",
        "picks.csv": "7b69eb9aebc72c84b1654689794cea219c9bb1099f5b69913a171bb2414158c1",
        "trades.csv": "863e02da67002ef30f7fb8e6ba75746f78a7ae57773d51bbd71f68dc0e5201b9",
    },
    "TZW": {
        "summary.md": "3e2f55bbdd17b2fb3780e689c38be593bc2e6ccf3aa6a8b60533b93392d4922d",
        "tables.json": "f8ded0d8277cd6212a124bc5b518f8d802625f6644022795d7d831d0a5fcc162",
        "equity.csv": "748990a4bd0cdd56cb19ff07550f92ffa732ed1f322e428371f836191fe96652",
        "picks.csv": "71b40d8efa75a12f8c09d1b28fd4aa9d1e4ff91495c0aaeb9ed3438d658aa51e",
        "trades.csv": "a68c3dd8cc06156d1e7b08ae482e566577921e2841f5c0d6aef12061194c6799",
    },
}


@pytest.mark.parametrize("key", list(ZONES))
def test_the_zones_output_is_frozen(runs, key):
    assert digests(runs / key) == DIGESTS[key]


@pytest.mark.parametrize("key", list(ZONES))
def test_a_zone_reports_its_kind_counts_and_decision(runs, key):
    tables = read_json(runs / key / "tables.json")
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        key,
        "研究預覽",
        60,
    )
    assert tables["sizing"] == {"top": 5, "hold": HOLDS[key]}
    assert tables["days"] == SESSIONS - 1 - START < 60
    assert tables["verdict"] == "樣本不足"
    zone = tables["zone"]
    assert zone["zone"] == ZONES[key] and zone["label"] == "研究預覽，未經驗證"
    assert tables["pool"]["list_dates"] == tables["signal_days"] == SESSIONS - 1 - START
    decision = tables["decision"]
    assert [decision["points"][n]["status"] for n in "1234"] == [
        "不成立",
        "樣本不足",
        "樣本不足",
        "樣本不足",
    ]
    summary = (runs / key / "summary.md").read_text(encoding="utf-8")
    lines = summary.splitlines()
    assert lines[0] == f"# {key} 研究預覽的前瞻紀錄（forward_watch 第 1 版，#868）"
    first = [line for line in lines if line.startswith("- ")][:3]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[1].startswith("- 對同池全部超額")
    assert first[2].startswith("- 判定：**樣本不足（累積 17／60 日）**")
    assert "## 三區預覽（研究預覽，未經驗證）" in summary
    assert "## 決策條件（#1695，樣本不足（累積 17／60 日）：只列數字，不判）" in summary
    assert "提案只能寫併區、留在研究預覽或不做" in summary
    assert f"第 {HOLDS[key]} 根收盤賣" in summary


def test_the_zones_are_the_previews_de_duplicated_names(copy_db, runs, tmp_path):
    """The preview's own run from ``SINCE`` gives the same lists: each
    zone's names before (``picks.csv``, both statuses) and after the
    de-duplication (``pick``); the last list date (no T+1) is not bought."""

    one_process(lambda: tzp.run(copy_db, tmp_path / "preview", first=SINCE))
    preview = read_csv(tmp_path / "preview" / "picks.csv")
    signals = {d.isoformat() for d in DAYS[START:-1]}
    for key, zone in ZONES.items():
        expected = [
            (row["list_date"], row["symbol"], row["status"], row["zone_rank"])
            for row in preview
            if row["zone"] == zone and row["list_date"] in signals
        ]
        got = [
            (row["signal_date"], row["symbol"], row["status"], row["rank"])
            for row in read_csv(runs / key / "picks.csv")
        ]
        assert got == expected, key
    # the counts and the overlaps are the preview's ``stats`` on those days
    days = [
        r
        for r in read_csv(tmp_path / "preview" / "days.csv")
        if r["list_date"] in signals
    ]
    for key, zone in ZONES.items():
        counts = read_json(runs / key / "tables.json")["zone"]["counts"]
        after = [int(r[f"{zone}_after"]) for r in days]
        assert counts["empty_days"] == sum(v == 0 for v in after)
        assert counts["under_top_days"] == sum(v < 5 for v in after)


def test_on_the_fixture_the_swing_zone_takes_every_name(runs):
    """The frozen definition on the fixture: every short and trend name is
    also in the swing zone, kept there, so those two zones buy nothing and
    their equity is cash (not refilled); the swing zone is its pool."""

    for key in ("TZS", "TZT"):
        picks = read_csv(runs / key / "picks.csv")
        assert picks and {(r["status"], r["kept_zone"]) for r in picks} == {
            ("also_meets", "swing")
        }
        assert read_csv(runs / key / "trades.csv") == []
        equity = read_csv(runs / key / "equity.csv")
        assert {row[key] for row in equity} == {"1.00000000"}
        counts = read_json(runs / key / "tables.json")["zone"]["counts"]
        assert counts["empty_days"] == counts["under_top_days"] == SESSIONS - 1 - START
        assert counts["mean_after"] == 0.0 and counts["mean_before"] > 0
    swing = read_json(runs / "TZW" / "tables.json")
    assert swing["counts"]["TZW"] == swing["counts"]["population"]
    assert swing["zone"]["overlaps"]["trend_swing"]["mean"] == 1.0


def test_only_the_names_after_the_de_duplication_are_bought(narrow):
    runs = narrow
    for key in ZONES:
        picks = read_csv(runs / key / "picks.csv")
        bought = {
            (r["signal_date"], r["symbol"]) for r in picks if r["status"] == "pick"
        }
        moved = {
            (r["signal_date"], r["symbol"]) for r in picks if r["status"] != "pick"
        }
        assert not bought & moved
        trades = read_csv(runs / key / "trades.csv")
        by_buy = {
            DAYS[DAYS.index(date.fromisoformat(d)) + 1].isoformat(): d
            for d, _ in bought | moved
        }
        for trade in trades:
            assert (by_buy[trade["bought"]], trade["symbol"]) in bought, key
        tables = read_json(runs / key / "tables.json")
        assert tables["counts"][key]["bought"] == len(trades) > 0, key
        assert len(bought) > 0 and len(moved) > 0 or key == "TZW"
    # the swing zone is the longest: nothing of it is moved
    assert all(r["status"] == "pick" for r in read_csv(runs / "TZW" / "picks.csv"))


def test_the_net_expectancy_is_the_sold_trades_mean_by_hand(narrow):
    runs = narrow
    for key in ZONES:
        trades = read_csv(runs / key / "trades.csv")
        sold = [
            float(t["proceeds"]) / float(t["cost"]) - 1 for t in trades if t["proceeds"]
        ]
        net = read_json(runs / key / "tables.json")["zone"]["net_expectancy"]
        assert net["trades"] == len(sold)
        if sold:
            assert net["mean"] == pytest.approx(sum(sold) / len(sold), abs=1e-9)
        else:
            assert net["mean"] is None


def test_a_short_zone_trade_by_hand(copy_db, narrow):
    """The short zone's sold trades by hand: T+1's open plus 5 bps and the
    fee, the 5th session's close less 5 bps, the fee and the tax (68.5 bps
    the round trip), on the copy's adjusted bars."""

    market = one_process(
        lambda: pr.load_market(
            copy_db, DAYS[0], narrow.parent / "raw-hand", capital_reduction=True
        )
    )
    panel = market.panel
    by_symbol = {symbol: iid for iid, (_, symbol, _) in panel.symbols.items()}
    sessions = panel.sessions
    checked = 0
    for trade in read_csv(narrow / "TZS" / "trades.csv"):
        if trade["how"] != "close":
            continue
        iid = by_symbol[trade["symbol"]]
        bought = sessions.index(date.fromisoformat(trade["bought"]))
        sold = sessions.index(date.fromisoformat(trade["sold"]))
        assert sold - bought == 4  # the 5th session, the buy's the 1st
        if market.quote(iid, sold) is None:  # after its last bar: its last close
            continue
        buy = market.quote(iid, bought).open * 1.0005 * 1.001425
        sell = market.quote(iid, sold).close * 0.9995 * (1 - 0.001425 - 0.003)
        expected = sell / buy - 1
        got = float(trade["proceeds"]) / float(trade["cost"]) - 1
        assert got == pytest.approx(expected, abs=1e-9), trade
        checked += 1
    assert checked > 0


def test_the_trend_zones_names_before_are_cc3s(runs):
    """The trend zone before the de-duplication is CC3's top 5: its listed
    curve is CC3's row, number for number."""

    zone = read_json(runs / "TZT" / "tables.json")
    cc3 = read_json(runs / "CC3" / "tables.json")
    before = zone["zone"]["before"]
    assert before["same"] is False
    assert before["absolute_mean"] == pytest.approx(cc3["absolute"]["mean"], abs=1e-15)
    for name in ("total", "max_drawdown", "volatility"):
        assert before["curve"][name] == pytest.approx(
            cc3["curves"]["CC3"][name], abs=1e-12
        )
    # the same pool, all of it: the same benchmark
    assert zone["curves"]["population"] == cc3["curves"]["population"]
    # and the list before is CC3's picks
    cc3_picks = [
        (r["signal_date"], r["symbol"]) for r in read_csv(runs / "CC3" / "picks.csv")
    ]
    tz_picks = [
        (r["signal_date"], r["symbol"]) for r in read_csv(runs / "TZT" / "picks.csv")
    ]
    assert tz_picks == cc3_picks


def test_the_swing_zone_says_its_names_before_are_the_same(runs):
    tables = read_json(runs / "TZW" / "tables.json")
    assert tables["zone"]["before"]["same"] is True
    assert "reference" not in tables["excess"]
    summary = (runs / "TZW" / "summary.md").read_text(encoding="utf-8")
    assert "去重前與去重後相同" in summary
    short = read_json(runs / "TZS" / "tables.json")
    assert short["zone"]["before"]["same"] is False and "reference" in short["excess"]


def test_the_decision_numbers_by_hand(runs):
    for key, zone in ZONES.items():
        t = read_json(runs / key / "tables.json")
        p = t["decision"]["points"]
        mine, pool = (
            t["curves"][key]["max_drawdown"],
            t["curves"]["population"]["max_drawdown"],
        )
        assert p["2"]["gap"] == pytest.approx(mine - pool)
        adjacent = {"short": ["short_trend"], "trend": ["short_trend", "trend_swing"],
                    "swing": ["trend_swing"]}[zone]  # fmt: skip
        assert list(p["3"]["overlaps"]) == adjacent
        for name in adjacent:
            assert p["3"]["overlaps"][name] == t["zone"]["overlaps"][name]["mean"]
        assert p["4"]["days"] == t["days"]
        assert p["4"]["excess_mean"] == t["excess"]["population"]["mean"]


# --- causality and the start ------------------------------------------------------


def test_only_signal_dates_from_the_start_count(narrow):
    runs = narrow
    for key in ZONES:
        tables = read_json(runs / key / "tables.json")
        assert tables["since"] == tables["first_signal"] == SINCE.isoformat()
        picks = read_csv(runs / key / "picks.csv")
        assert min(row["signal_date"] for row in picks) == SINCE.isoformat()
        equity = read_csv(runs / key / "equity.csv")
        assert equity[0]["date"] == DAYS[START + 1].isoformat()
        trades = read_csv(runs / key / "trades.csv")
        assert min(row["bought"] for row in trades) == DAYS[START + 1].isoformat()


def test_a_later_start_drops_the_earlier_list_dates(copy_db, runs, tmp_path):
    later = DAYS[START + 3]
    out = tmp_path / "later"
    forward(copy_db, "TZS", out, since=later)
    picks = read_csv(out / "picks.csv")
    assert min(row["signal_date"] for row in picks) == later.isoformat()
    earlier = [
        r
        for r in read_csv(runs / "TZS" / "picks.csv")
        if r["signal_date"] >= later.isoformat()
    ]
    assert picks == earlier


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
    for key in ZONES:
        first, again, longer = (
            tmp_path / f"{key}-{n}" for n in ("first", "again", "longer")
        )
        forward(short, key, first)
        forward(copy_db, key, again, cutoff=cut)
        forward(copy_db, key, longer)
        assert normalized(again, copy=False) == normalized(first, copy=False), key
        assert read_json(first / "tables.json")["days"] == SESSIONS - 4 - START
        for name in ("equity.csv", "picks.csv"):
            rows, more = read_csv(first / name), read_csv(longer / name)
            assert len(more) > len(rows) and more[: len(rows)] == rows, (key, name)


def test_the_frozen_command_before_any_session_after_the_start(
    copy_db, tmp_path, monkeypatch, capsys
):
    """The command as frozen on a copy that ends before 2026-12-21: 0 days,
    no simulation, 樣本不足, exit 0."""

    no_window(monkeypatch)
    for key in ZONES:
        out = tmp_path / key
        assert watch(copy_db, key, out) == 0
        line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert (line["verdict"], line["days"], line["watch"]) == ("樣本不足", 0, key)
        summary = (out / "summary.md").read_text(encoding="utf-8")
        assert (
            "樣本不足（累積 0／60 日）" in summary and "前瞻起日 2026-12-21" in summary
        )
        tables = read_json(out / "tables.json")
        assert tables["pool"] == {"list_dates": 0, "no_pool": [], "mean_size": None}
        assert tables["zone"]["counts"]["empty_days"] == 0
        assert tables["zone"]["net_expectancy"] == {"trades": 0, "mean": None}


def _changed_zones(monkeypatch):
    zones = {**tzp.ZONES, "short": {**tzp.ZONES["short"], "hold": 3}}
    monkeypatch.setattr(tzp, "ZONES", zones)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda mp: mp.setattr(tzp, "VERSION", 2), "version 2"),
        (lambda mp: mp.setattr(tzp, "FROZEN_SHA256", "0" * 64), "not the frozen one"),
        (_changed_zones, "definitions_sha256"),
        (lambda mp: mp.setattr(r60, "VERSION", 2), "round60_research is version 2"),
    ],
)
def test_a_changed_preview_is_refused(
    copy_db, tmp_path, monkeypatch, capsys, change, message
):
    no_window(monkeypatch)
    change(monkeypatch)
    for key in ZONES:
        out = tmp_path / key
        assert watch(copy_db, key, out) == 2
        refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])[
            "refused"
        ]
        assert any(message in problem for problem in refused), refused
        assert not out.exists()


def test_a_buy_without_cash_is_in_no_count_and_no_expectancy():
    """#1934: ten names locked in leave a positive residue for the next buy."""

    days = [date(2027, 1, 4) + timedelta(days=k) for k in range(15)]
    names = list(range(1, 11))

    def quote(name, s):  # locked at limit down from the due session to 7
        return pr.Quote(100.0, 100.0, True, False, name in names and 4 <= s < 8)

    planned = SimpleNamespace(
        picks={0: names, 5: [99]}, population={0: names, 5: [99]}, rows=[], coverage={}
    )
    panel = SimpleNamespace(sessions=days, index_close={})
    run = tool._simulated(
        {"panel": panel}, "TZS", {"hold": 5, "top": 10}, planned, quote, 0, 14
    )
    engine = pr.simulate(planned.picks, quote, 0, 14, 5, 10)
    (left,) = [p for p in engine.positions if p.bought == 5]
    assert 0 < left.cost < 1e-12 and left.proceeds is not None
    for counts in run["counts"].values():
        assert counts["bought"] == 10
        assert counts["no_cash"] == 1
    assert run["win"]["bought"] == len(run["positions"]) == 10
    assert tool.net_expectancy(run["positions"])["trades"] == 10
    # the positions as the engine gives them: the same mean
    assert tool.net_expectancy(engine.positions) == tool.net_expectancy(
        run["positions"]
    )
    assert run["equity"][0] == engine.equity


# --- the short and the trend zone's end (#1955, #1995) ------------------------------


@pytest.fixture(scope="module")
def late_copy(tmp_path_factory) -> Path:
    """A copy with sessions on both sides of each end."""

    path = fwt.build(tmp_path_factory.mktemp("tz-late") / "stock.db")
    last = max(day for day, _ in ENDED.values())
    assert last.isoformat() < tool.pr.copy_facts(path)["latest"]
    return path


def command(db: Path, key: str, out: Path, *extra: str) -> int:
    argv = ["--db", str(db), "--watch", key, "--out", str(out), "--min-free-gb", "0"]
    return one_process(lambda: tool.main([*argv, *extra]))


@pytest.mark.parametrize(
    ("key", "extra"),
    [
        ("TZS", ("--cutoff", "2026-12-25")),
        ("TZS", ("--cutoff", "2026-12-31")),
        ("TZS", ()),
        ("TZT", ("--cutoff", "2027-01-01")),
        ("TZT", ("--cutoff", "2027-01-04")),
        ("TZT", ()),
    ],
)
def test_an_ended_zone_is_refused_past_its_last_session(
    late_copy, tmp_path, monkeypatch, capsys, key, extra
):
    no_window(monkeypatch)
    out = tmp_path / "out"
    day, decision = ENDED[key]
    assert command(late_copy, key, out, *extra) == 2
    (refused,) = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert f"{key} 已結束，向前紀錄停在 {day}" in refused and decision in refused
    assert not out.exists()


def test_the_swing_zone_and_cc3_run_past_those_days(
    late_copy, tmp_path, monkeypatch, capsys
):
    no_window(monkeypatch)
    for key in ("TZW", "CC3"):
        assert command(late_copy, key, tmp_path / key, "--cutoff", "2027-01-04") == 0
        assert read_json(tmp_path / key / "tables.json")["cutoff"] == "2027-01-04"
    # the trend zone's names are still rebuilt for the swing zone's overlap
    overlaps = read_json(tmp_path / "TZW" / "tables.json")["zone"]["overlaps"]
    assert overlaps["trend_swing"]["mean"] is not None


# Each on ``late_copy`` to its last session, written by the tool before it ended
# (commits a5dbbbe5, 5bc3545b); the note is #1995's, see DIGESTS
ENDED_DIGESTS = {
    "TZS": {
        "summary.md": "3551bb3971d9b8e9c48a88ccf81a87f1acc8bc22774670497fbeb17bc52021c2",
        "tables.json": "d8a307c7f49a28e0e67c3337fce0b6e6e3283809fc19ff66187629d075091ba6",
        "equity.csv": "49ef0fd20ea69a8694b51c8e14a31b5bcd2d7b8d4cff5809ead1c5b5fc204be5",
        "picks.csv": "175157213f839dd4f66dc6e21b4424959ec3505f3cb8c5fa26ffa2c04837ee6f",
        "trades.csv": "863e02da67002ef30f7fb8e6ba75746f78a7ae57773d51bbd71f68dc0e5201b9",
    },
    "TZT": {
        "summary.md": "a55539157180d833efdc24654faa64a093e3e2571159e431b2a531ce0b681f5e",
        "tables.json": "5546342a72116656309599857904b98247e085020686e5c065b1a37da0713008",
        "equity.csv": "2f17d7f2532f11ea0cde5cc825ae453be856ce5fc0c68f3ddc8ecbcbbf031eb1",
        "picks.csv": "85e415cb3f018b98f0cbc969b7085745901c23cac17fd614ff074283ffa48f2d",
        "trades.csv": "863e02da67002ef30f7fb8e6ba75746f78a7ae57773d51bbd71f68dc0e5201b9",
    },
}


@pytest.mark.parametrize(("key", "days"), [("TZS", 3), ("TZT", 8)])
def test_the_ended_zones_history_is_still_the_same(
    late_copy, tmp_path, monkeypatch, capsys, key, days
):
    no_window(monkeypatch)
    last, end = tmp_path / "last", ENDED[key][0].isoformat()
    assert command(late_copy, key, last, "--cutoff", end) == 0
    tables = read_json(last / "tables.json")
    assert (tables["cutoff"], tables["days"]) == (end, days)
    assert tables["verdict"] == "樣本不足"
    assert digests(last) == ENDED_DIGESTS[key]
    # no cutoff on a copy that stops there: the same run
    cut = edited(
        late_copy,
        tmp_path,
        "cut",
        ("delete from market_bars where trading_date > ?", (end,)),
        ("delete from chip_snapshots where trading_date > ?", (end,)),
    )
    assert command(cut, key, tmp_path / "cut-out") == 0
    assert normalized(tmp_path / "cut-out", copy=False) == normalized(last, copy=False)
