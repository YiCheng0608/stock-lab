"""tools/research/forward_watch.py: the frozen forward entries of X4 (#868), H2
(#875), H2 in the product (key H2-product, kind 已進產品 from 2026-11-21,
#902; ``H2_PRODUCT_DIGESTS``), round 15's P2 (#990, the event-day engine,
its own synthetic copy at the end; ``P2_DIGESTS``) and X4 on the today page
(key X4-product, kind 已進產品 from 2026-11-24, #1019; ``X4_PRODUCT_DIGESTS``)
and the combination C1 of H2, X4, F2, P2 and A1 (#1316, ``C1_DIGESTS``).

X4's and X2's definitions are explore_research's (#867 and #864 ran them,
``definitions_sha256`` 600dc942…ebec63); an entry adds only the start
(2026-11-20), the 60 sessions before a verdict and the kind (X4 前瞻觀察, H2
通過驗證).  The runs use a synthetic copy whose calendar spans the frozen start,
so the entries run as frozen, and their five output files are locked by
``X4_DIGESTS`` and ``H2_DIGESTS``: a change there is a new entry, not an edit.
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
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

from app.models import (
    Base,
    ChipSnapshot,
    FundamentalSnapshot,
    Instrument,
    MarketBar,
    MonthlyRevenue,
    QuarterlyStatement,
)

ROOT = Path(__file__).resolve().parents[1].parent


def _tool(name: str):
    path = ROOT / "tools" / "research" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


lib = _tool("evidence_lib")
pr = _tool("portfolio_research")
er = _tool("explore_research")
tool = _tool("forward_watch")

X4_SHA256 = "600dc942361847eb9591425b4eb97ce4178b477695ff34fc234e45a665ebec63"
SINCE = date(2026, 11, 20)


# --- the frozen entry -------------------------------------------------------------


def test_x4_is_the_frozen_entry():
    # P2: #990, A1: #1013, X4-product: #1019
    assert set(tool.WATCHES) == {
        "X4",
        "H2",
        "H2-product",
        "F2",
        "P2",
        "A1",
        "X4-product",
        "C1",  # #1316
        "BZ1",  # #1685
        "CC3",  # #1705
        "TZS",  # #1712
        "TZT",
        "TZW",
        "REV",  # #2007
        "REVF",  # #2031
    }
    entry = tool.WATCHES["X4"]
    assert entry == {
        "kind": "前瞻觀察",
        "source": "explore_research",
        "source_version": 2,
        "code": "X4",
        "definitions_sha256": X4_SHA256,
        "since": SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/867#issuecomment-7033243199"
        ),
    }
    # the definition #867's exploration and validation ran: imported, not copied
    assert tool.definition("X4") is er.HYPOTHESES["X4"]
    assert er.VERSION == 2 and er.definitions_sha256() == X4_SHA256
    assert tool.source_problems("X4") == []
    assert tool.definition("X4") == {
        "direction": "籌碼＋基本面",
        "label": (
            "只取 `revenue_yoy` > 0 且 `eps_growth_yield` > 0，"
            "依最新一季 EPS × 4 ÷ T 日未還原收盤大者先"
        ),
        "rule": "daily",
        "subset": None,
        "filters": (("revenue_yoy", ">", 0.0), ("eps_growth_yield", ">", 0.0)),
        "keys": ("eps_yield_raw",),
        "top": 20,
        "hold": 60,
        "start": ("date", date(2014, 8, 14)),
    }
    assert tool.MIN_DAYS == pr.MIN_DAYS == 60
    assert tool.WARMUP_CALENDAR_DAYS == er.WARMUP_CALENDAR_DAYS == 730


def test_h2_is_x2_frozen_as_passed():
    """H2 is X2 as #864's exploration (7041131687) and validation (7043710015)
    ran it: the same definition hash as X4's (one explore_research version 2),
    the kind 通過驗證 and the start 2026-11-20 (#875 決定 7044311598)."""

    entry = tool.WATCHES["H2"]
    assert entry == {
        "kind": "通過驗證",
        "source": "explore_research",
        "source_version": 2,
        "code": "X2",
        "definitions_sha256": X4_SHA256,
        "since": SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/864#issuecomment-7043710015"
        ),
    }
    assert tool.definition("H2") is er.HYPOTHESES["X2"]
    assert tool.source_problems("H2") == []
    assert tool.definition("H2") == {
        "direction": "持有較久、低換手",
        "label": "`high_gap_240`（收盤 ÷ 240 日最高價 − 1）大者先",
        "rule": "daily",
        "subset": None,
        "filters": (),
        "keys": ("high_gap_240",),
        "top": 20,
        "hold": 60,
        "start": ("session", date(2007, 4, 23), 240),
    }
    # the two kinds before it are unchanged (X4's golden output holds its note)
    assert (tool.WATCH, tool.PRODUCT, tool.PASSED) == (
        "前瞻觀察",
        "已進產品",
        "通過驗證",
    )
    assert set(tool.KIND_NOTES) == {
        "前瞻觀察",
        "已進產品",
        "通過驗證",
        "前瞻觀察（組合）",
        "研究預覽",  # #1712
        "前瞻觀察（初篩提名）",  # #2007
    }
    # 前瞻觀察 may still go on a page, by the user's decision (#1 7106346106, #1019)
    assert tool.KIND_NOTES["前瞻觀察"] == (
        "前瞻觀察的對象：只當紀錄，不判下架，判到「輸給基準」也只記錄；"
        "不改成「通過」；放上頁面另由使用者決定"
    )
    assert "不進產品" not in tool.KIND_NOTES["前瞻觀察"]
    assert "在 #1 的進產品提案補一則" in tool.KIND_NOTES["通過驗證"]
    assert "不是下架提案" in tool.KIND_NOTES["通過驗證"]


H2_PRODUCT_SINCE = date(2026, 11, 21)


def test_h2_product_is_x2_frozen_in_the_product():
    """H2 in the product (#1 7044998169, live on 2026-11-21 with v1.2.74, #1
    7050216934): X2's frozen definition again, a row of its own under the key
    H2-product, the kind 已進產品 and the start its deployment day; the reports
    name it H2 (#875 決定 7044311598 第 3 點, #902)."""

    entry = tool.WATCHES["H2-product"]
    assert entry == {
        "kind": "已進產品",
        "source": "explore_research",
        "source_version": 2,
        "code": "X2",
        "definitions_sha256": X4_SHA256,
        "since": H2_PRODUCT_SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7050216934"
        ),
    }
    # only the kind, the start and the registration differ from the H2 row
    old = tool.WATCHES["H2"]
    assert {key for key in entry if entry[key] != old[key]} == {
        "kind",
        "since",
        "registered",
    }
    assert tool.definition("H2-product") is er.HYPOTHESES["X2"]
    assert tool.source_problems("H2-product") == []
    assert [tool.display(name) for name in tool.WATCHES] == [
        "X4",
        "H2",
        "H2",
        "F2",
        "P2",
        "A1",
        "X4",
        "C1",
        "BZ1",
        "CC3",
        "TZS",  # #1712
        "TZT",
        "TZW",
        "REV",  # #2007
        "REVF",  # #2031
    ]
    # 已進產品 on 輸給基準: the coordinator proposes delisting in #1
    note = tool.KIND_NOTES["已進產品"]
    assert "判到「輸給基準」由統籌在 #1 提案下架" in note
    assert "滿 60 日起每月判一次" in note and "其餘判定只列出" in note


X4_PRODUCT_SINCE = date(2026, 11, 24)


def test_x4_product_is_x4_frozen_on_the_page():
    """X4 on the today page as 盈餘殖利率前 20 (#1 7106346106, D5 of 7114503228;
    #1019): X4's frozen definition again, a row of its own under the key
    X4-product, the kind 已進產品 and the start the tab's go-live day; the X4
    row stays 前瞻觀察 and the reports name both X4."""

    entry = tool.WATCHES["X4-product"]
    assert entry == {
        "kind": "已進產品",
        "source": "explore_research",
        "source_version": 2,
        "code": "X4",
        "definitions_sha256": X4_SHA256,
        "since": X4_PRODUCT_SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7114503228"
        ),
    }
    # only the kind, the start and the registration differ from the X4 row
    old = tool.WATCHES["X4"]
    assert old["kind"] == "前瞻觀察"
    assert {key for key in entry if entry[key] != old[key]} == {
        "kind",
        "since",
        "registered",
    }
    assert tool.definition("X4-product") is er.HYPOTHESES["X4"]
    assert tool.source_problems("X4-product") == []
    assert tool.display("X4-product") == "X4"


def test_the_command_has_no_parameter_flags(tmp_path):
    options = {
        option for action in tool._parser()._actions for option in action.option_strings
    }
    assert options == {
        "-h",
        "--help",
        "--db",
        "--watch",
        "--out",
        "--cutoff",
        "--min-free-gb",
    }
    base = ["--db", "x", "--out", str(tmp_path), "--watch", "X4"]
    for extra in (["--since", "2026-01-02"], ["--top", "5"], ["--min-days", "1"]):
        with pytest.raises(SystemExit) as stopped:
            tool.main([*base, *extra])
        assert stopped.value.code == 2
    with pytest.raises(SystemExit):
        tool.main(["--db", "x", "--out", str(tmp_path), "--watch", "X5"])


@pytest.mark.parametrize(
    ("name", "attribute", "value", "message"),
    [
        ("X4", "VERSION", 3, "version 3"),
        ("X4", "HYPOTHESES", None, "definitions_sha256"),
        ("H2", "VERSION", 3, "version 3"),
        ("H2", "HYPOTHESES", None, "definitions_sha256"),
        ("H2-product", "VERSION", 3, "version 3"),
        ("H2-product", "HYPOTHESES", None, "definitions_sha256"),
        ("X4-product", "VERSION", 3, "version 3"),
        ("X4-product", "HYPOTHESES", None, "definitions_sha256"),
    ],
)
def test_a_changed_source_is_refused(
    x4_db, tmp_path, monkeypatch, capsys, name, attribute, value, message
):
    no_window(monkeypatch)
    if value is None:
        code = tool.WATCHES[name]["code"]
        changed = {**er.HYPOTHESES, code: {**er.HYPOTHESES[code], "top": 10}}
        monkeypatch.setattr(er, "HYPOTHESES", changed)
    else:
        monkeypatch.setattr(er, attribute, value)
    out = tmp_path / "out"
    assert watch(x4_db, out, name=name) == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any(message in problem for problem in refused)
    assert not out.exists()


# --- the synthetic copy -----------------------------------------------------------

SESSIONS = 390
STOCKS = range(1, 25)
INDEX_ID = 90


def trading_days() -> list[date]:
    out, day = [], date(2025, 10, 1)
    while len(out) < SESSIONS:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def noise(i: int, t: int, salt: str = "") -> float:
    digest = hashlib.sha256(f"{salt}{i}:{t}".encode()).digest()
    return digest[0] / 255.0 - 0.5


def closes(i: int) -> list[float]:
    drift = (i - 8) * 0.0003
    level, out = 50.0 + i, []
    for t in range(SESSIONS):
        level *= 1.0 + drift + 0.016 * noise(i, t)
        out.append(round(level, 4))
    return out


def build(path: Path) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    days = trading_days()
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [
                {
                    "id": i,
                    "exchange": "TWSE" if i % 2 else "TPEx",
                    "symbol": f"S{i}",
                    "name": f"N{i}",
                    "instrument_type": "stock",
                    "status": "active",
                }
                for i in STOCKS
            ]
            + [
                {
                    "id": INDEX_ID,
                    "exchange": "TWSE",
                    "symbol": "TAIEX",
                    "name": "加權指數",
                    "instrument_type": "index",
                    "status": "active",
                }
            ],
        )
        bars, chips = [], []
        for i in STOCKS:
            prices = closes(i)
            for t, day in enumerate(days):
                close = prices[t]
                open_ = (prices[t - 1] if t else close) * (1 + 0.004 * noise(i, t, "o"))
                bars.append(
                    {
                        "instrument_id": i,
                        "trading_date": day,
                        "open": round(open_, 4),
                        "high": round(max(open_, close) * 1.004, 4),
                        "low": round(min(open_, close) * 0.996, 4),
                        "close": close,
                        "adj_close": close,
                        "volume": 2_000_000 + 10_000 * i,
                        "turnover": close * (2_000_000 + 10_000 * i),
                        "turnover_status": "available",
                        "source": "test",
                        "is_suspended": False,
                    }
                )
                chips.append(
                    {
                        "instrument_id": i,
                        "trading_date": day,
                        "foreign_buy": 1000.0 * noise(i, t, "f"),
                        "trust_buy": 0.0,
                        "dealer_buy": 0.0,
                        "margin_balance": 100_000.0,
                    }
                )
        for t, day in enumerate(days):
            level = 22000.0 + 4 * t + 30 * noise(INDEX_ID, t)
            bars.append(
                {
                    "instrument_id": INDEX_ID,
                    "trading_date": day,
                    "open": level,
                    "high": level,
                    "low": level,
                    "close": level,
                    "adj_close": level,
                    "volume": 0,
                    "turnover": 0.0,
                    "turnover_status": "unknown",
                    "source": "twse_index",
                    "is_suspended": False,
                }
            )
        db.execute(insert(MarketBar), bars)
        db.execute(insert(ChipSnapshot), chips)
        revenues, quarters = [], []
        for i in STOCKS:
            history: list[float] = []
            for m in range(36):  # 2024-04 .. 2027-03, announced the 10th after
                month = date(2024 + (3 + m) // 12, (3 + m) % 12 + 1, 1)
                announced = date(
                    month.year + month.month // 12, month.month % 12 + 1, 10
                )
                trend = -0.004 if i % 4 == 0 else 0.002 * (i % 5)
                # the trends turn after the start: the picks change forward
                if month >= date(2026, 10, 1) and i % 3 == 0:
                    trend = -trend - 0.003
                revenue = 1000.0 * (1 + trend * m) + 40.0 * ((m * (i + 3)) % 7)
                prior = history[m - 12] if m >= 12 else revenue * 0.95
                history.append(revenue)
                revenues.append(
                    {
                        "instrument_id": i,
                        "revenue_month": month,
                        "revenue": round(revenue, 2),
                        "prior_year_revenue": round(prior, 2),
                        "announcement_date": announced,
                        "source": "test",
                        "raw_payload_id": 1,
                        "data_as_of": "test",
                    }
                )
            for year in (2024, 2025, 2026):
                cumulative = 0.0
                for quarter, (end, due) in enumerate(
                    [
                        (date(year, 3, 31), date(year, 5, 15)),
                        (date(year, 6, 30), date(year, 8, 14)),
                        (date(year, 9, 30), date(year, 11, 14)),
                        (date(year, 12, 31), date(year + 1, 3, 31)),
                    ]
                ):
                    k = (year - 2024) * 4 + quarter
                    own = (1.0 - 0.05 * k) if i % 5 == 0 else (0.5 + 0.03 * (i % 6) * k)
                    cumulative += own
                    quarters.append(
                        {
                            "instrument_id": i,
                            "period_end": end,
                            "fiscal_period": f"{year}Q{quarter + 1}",
                            "announcement_date": due,
                            "eps": round(cumulative, 4),
                            "source": "test",
                        }
                    )
        db.execute(insert(MonthlyRevenue), revenues)
        db.execute(insert(FundamentalSnapshot), quarters)
        db.commit()
    engine.dispose()
    return path


@pytest.fixture(scope="module")
def x4_db(tmp_path_factory) -> Path:
    return build(tmp_path_factory.mktemp("x4") / "stock.db")


def no_window(monkeypatch):
    research = lib._load("backtest_research")
    monkeypatch.setattr(research, "daily_window_problem", lambda now: None)


# research_report.load_actions points these at the copy for app.config; the
# command is one process per run, so each call here puts them back after it.
APP_PATHS = ("STOCK_DB_PATH", "STOCK_DATA_DIR", "STOCK_RAW_DIR")


def watch(db: Path, out: Path, *extra: str, name: str = "X4") -> int:
    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return tool.main(
            [
                "--db",
                str(db),
                "--watch",
                name,
                "--out",
                str(out),
                "--min-free-gb",
                "0",
                *extra,
            ]
        )
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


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
FILES = ("summary.md", "tables.json", "equity.csv", "picks.csv", "trades.csv")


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


# X4's forward outputs on ``x4_db`` (written by the commit that added the
# entry, #868): a change of the definition, the engine, the costs or the report
# fails here and is a new entry, not an edit.  #1019 changed only the 前瞻觀察
# note (KIND_NOTES, #1 7106346106) in summary.md and tables.json, here and in
# P2_DIGESTS, F2_DIGESTS and A1_DIGESTS; the equity, picks and trades are the same.
X4_DIGESTS = {
    "summary.md": "36fe29ea582571c541a9baa0b1453f14ec00cb8dafa3c21a52e2a7fa19ce62e7",
    "tables.json": "7dd58b0f47f51dd93c00fe99abe6338bbd9c5fe38fab68eed64957a9d86e9e6e",
    "equity.csv": "61bc84993909e0543ca8280b79b7331a4d95c151a2b2141b1b0d05324e0cacb6",
    "picks.csv": "c328cf53fb255292338d0b8f08182346d61273b9518e54c338cf18961d0b14a6",
    "trades.csv": "7f57b3c8b6526f7d530e1a0ffc9fc0b84f38a939ff5c3ca64370dfaf793dc230",
}


@pytest.fixture(scope="module")
def frozen_run(x4_db, tmp_path_factory):
    """The command as frozen: no cutoff, the copy's last session."""

    out = tmp_path_factory.mktemp("frozen") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert watch(x4_db, out) == 0
    finally:
        patch.undo()
    return out


def test_x4_output_is_frozen(frozen_run):
    assert digests(frozen_run) == X4_DIGESTS


def test_the_reduction_listing_is_beside_the_frozen_outputs(frozen_run, c1_run):
    """#1343: ``listed/reductions.json`` (positions held through a capital
    reduction stop, listed only) outside the golden files; the copy has no
    ``trading_halts`` row, so none."""

    for out, keys in ((frozen_run, ["X4"]), (c1_run, list(C1_PARTS))):
        listing = read_json(out / tool.LISTED_DIR / "reductions.json")
        assert list(listing) == keys
        assert all(part["count"] == 0 for part in listing.values())


def test_the_frozen_run_reports_the_object_first_taiex_then_the_population(frozen_run):
    tables = read_json(frozen_run / "tables.json")
    days = trading_days()
    after = [day for day in days if day >= SINCE]
    assert tables["days"] == len(after) - 1 >= 60
    assert tables["verdict"] in pr.FORWARD_VERDICTS and tables["verdict"] != "樣本不足"
    assert tables["kind"] == "前瞻觀察" and tables["min_days"] == 60
    assert tables["excess"]["population"]["days"] == tables["days"]
    summary = (frozen_run / "summary.md").read_text(encoding="utf-8").splitlines()
    first = [line for line in summary if line.startswith("- ")][:3]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert (
        first[1].startswith("- 對母體超額") and f"累積 {tables['days']} 日" in first[1]
    )
    assert first[2].startswith("- 判定：") and "判到「輸給基準」也只記錄" in first[2]
    assert X4_SHA256 in "\n".join(summary)
    # the picks are X4's: both filters pass, the raw EPS yield high first
    picks = read_csv(frozen_run / "picks.csv")
    assert picks and len({row["symbol"] for row in picks}) > 3
    for row in picks:
        assert float(row["revenue_yoy"]) > 0 and float(row["eps_growth_yield"]) > 0
    by_day: dict[str, list[float]] = {}
    for row in picks:
        by_day.setdefault(row["signal_date"], []).append(float(row["eps_yield_raw"]))
    assert all(values == sorted(values, reverse=True) for values in by_day.values())
    assert max(int(row["rank"]) for row in picks) <= 20


# H2's forward outputs on ``x4_db`` (written by the commit that added the entry,
# #875): as X4_DIGESTS, a change is a new entry, not an edit.
H2_DIGESTS = {
    "summary.md": "06a07ec3cdd62c1ef2fe8c1a2005b8f3eb00cd39e90a00b4458b7b2424dffebd",
    "tables.json": "3dc58f4cbead94343cabbae6051e0d380646641eb4a8ea2846ff2e45ac4ff748",
    "equity.csv": "09b4045e9eb08c5de2cb3a46d2c1d0d265720d7bdc87c55258fc4e59d178cc4b",
    "picks.csv": "f193e9a073a4ccebe3174e14649bb87f6460a9e9216ee09bbe2284aac856e41f",
    "trades.csv": "2e364f898db203b495a957c7a09904359a89058d67dbdd105ebecb136c742b68",
}


@pytest.fixture(scope="module")
def h2_run(x4_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("h2") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert watch(x4_db, out, name="H2") == 0
    finally:
        patch.undo()
    return out


def test_h2_output_is_frozen(h2_run):
    assert digests(h2_run) == H2_DIGESTS


def test_h2_reports_its_kind_and_x2s_picks(h2_run):
    tables = read_json(h2_run / "tables.json")
    days = trading_days()
    assert tables["days"] == len([day for day in days if day >= SINCE]) - 1 >= 60
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        "H2",
        "通過驗證",
        60,
    )
    assert tables["first_signal"] == next(d for d in days if d >= SINCE).isoformat()
    # the counts are the object's, under its name as its curve
    assert set(tables["counts"]) == {"H2", "population"}
    assert set(tables["curves"]) == {"taiex", "H2", "population"}
    assert tables["counts"]["H2"]["bought"] > 0
    summary = (h2_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0].startswith("# H2 通過驗證的前瞻紀錄")
    first = [line for line in summary if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert (
        first[1].startswith("- 對母體超額") and f"累積 {tables['days']} 日" in first[1]
    )
    assert first[2].startswith("- 判定：") and "在 #1 的進產品提案補一則" in first[2]
    assert first[3].startswith("- 定義：explore_research 第 2 版的 X2")
    assert X4_SHA256 in first[3] and "issuecomment-7043710015" in first[3]
    bought = tables["counts"]["H2"]["bought"]
    assert f"成交計數：買進 {bought:,}、" in "\n".join(summary)
    assert read_csv(h2_run / "equity.csv")[0].keys() == {
        "date",
        "H2",
        "population",
        "taiex_close",
    }
    # the picks are X2's: no filter, closest to the 240-session high first
    picks = read_csv(h2_run / "picks.csv")
    assert picks and set(picks[0]) == {
        "signal_date",
        "rank",
        "exchange",
        "symbol",
        "high_gap_240",
        "tie",
    }
    by_day: dict[str, list[float]] = {}
    for row in picks:
        by_day.setdefault(row["signal_date"], []).append(float(row["high_gap_240"]))
    assert all(len(values) == 20 for values in by_day.values())
    assert all(values == sorted(values, reverse=True) for values in by_day.values())
    assert len({row["symbol"] for row in picks}) > 20


# H2-product's forward outputs on ``x4_db`` (written by the commit that added
# the entry, #902): as X4_DIGESTS, a change is a new entry, not an edit.
H2_PRODUCT_DIGESTS = {
    "summary.md": "be74a536e5bc6a251a4169f2d000ceaf418b5fbc4c1ce2c548fc742d3d54844e",
    "tables.json": "ba951c050a809bc75133673bb8f42dcf43ae117674320f90c448617799701080",
    "equity.csv": "10092d02378c255e185ecbd77f69455d0ccf9f91d68feeb7bedcc6617884275a",
    "picks.csv": "c545b76c2de44529c574849638481eec85949f608ae8a390706dc11afce0dea1",
    "trades.csv": "3b5f43ced9b2cf3529e76db3e46e83151891da3dbab32c807b5423180767fabe",
}


@pytest.fixture(scope="module")
def h2_product_run(x4_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("h2-product") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert watch(x4_db, out, name="H2-product") == 0
    finally:
        patch.undo()
    return out


def test_h2_product_output_is_frozen(h2_product_run):
    assert digests(h2_product_run) == H2_PRODUCT_DIGESTS


def test_h2_product_reports_h2_in_the_product(h2_product_run, h2_run):
    tables = read_json(h2_product_run / "tables.json")
    days = trading_days()
    after = [day for day in days if day >= H2_PRODUCT_SINCE]
    assert tables["days"] == len(after) - 1 >= 60
    # the key is the entry run; every name in the report is the code H2
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        "H2-product",
        "已進產品",
        60,
    )
    assert tables["since"] == "2026-11-21"
    # 2026-11-21 is a Saturday: the first signal is the next session
    assert tables["first_signal"] == after[0].isoformat() == "2026-11-23"
    assert set(tables["counts"]) == {"H2", "population"}
    assert set(tables["curves"]) == {"taiex", "H2", "population"}
    summary = (h2_product_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0] == "# H2 已進產品的前瞻紀錄（forward_watch 第 1 版，#868）"
    # the key is only in the command that reproduces the run
    named = [line for line in summary if "H2-product" in line]
    assert len(named) == 1 and named[0].startswith("- 重現：")
    first = [line for line in summary if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert (
        first[1].startswith("- 對母體超額") and f"累積 {tables['days']} 日" in first[1]
    )
    assert first[2].startswith("- 判定：")
    assert "判到「輸給基準」由統籌在 #1 提案下架" in first[2]
    assert first[3].startswith("- 定義：explore_research 第 2 版的 X2")
    assert X4_SHA256 in first[3] and "issuecomment-7050216934" in first[3]
    assert any(line.startswith("| H2 | ") for line in summary), (
        "the curve row is named H2"
    )
    assert read_csv(h2_product_run / "equity.csv")[0].keys() == {
        "date",
        "H2",
        "population",
        "taiex_close",
    }
    # the same X2 as the H2 row: its picks from the later start are the H2 row's
    old = read_csv(h2_run / "picks.csv")
    picks = read_csv(h2_product_run / "picks.csv")
    assert picks == [row for row in old if row["signal_date"] >= "2026-11-23"]


# X4-product's forward outputs on ``x4_db`` (written by the commit that added
# the entry, #1019): as X4_DIGESTS, a change is a new entry, not an edit.
X4_PRODUCT_DIGESTS = {
    "summary.md": "80932a608a60228cd88c8fa44c16637fe68e6314f451e11852e6bf9c1d264074",
    "tables.json": "6a6de56ca3374bc81ca20f7e5e7ebe46c3b23953f639e39690be476bccf4ed9b",
    "equity.csv": "59b88e64ca958d86de0f8c2470a354e5e66290ec702575cd4e1a93254cdf969c",
    "picks.csv": "bba110dd37c9fa0c5d2236044cf9b674dc5a7635683a7f6e23293586c435937f",
    "trades.csv": "0d1b275e89512a2d1b697fc62086ed9931b0b53c6393e61f3884bc88c5b1aaae",
}


@pytest.fixture(scope="module")
def x4_product_run(x4_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("x4-product") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert watch(x4_db, out, name="X4-product") == 0
    finally:
        patch.undo()
    return out


def test_x4_product_output_is_frozen(x4_product_run):
    assert digests(x4_product_run) == X4_PRODUCT_DIGESTS


def test_x4_product_reports_x4_on_the_page(x4_product_run, frozen_run):
    tables = read_json(x4_product_run / "tables.json")
    days = trading_days()
    after = [day for day in days if day >= X4_PRODUCT_SINCE]
    assert tables["days"] == len(after) - 1
    # the key is the entry run; every name in the report is the code X4
    assert (tables["watch"], tables["kind"], tables["min_days"]) == (
        "X4-product",
        "已進產品",
        60,
    )
    assert tables["since"] == "2026-11-24"
    assert tables["first_signal"] == after[0].isoformat()
    assert set(tables["counts"]) == {"X4", "population"}
    assert set(tables["curves"]) == {"taiex", "X4", "population"}
    summary = (x4_product_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0] == "# X4 已進產品的前瞻紀錄（forward_watch 第 1 版，#868）"
    named = [line for line in summary if "X4-product" in line]
    assert len(named) == 1 and named[0].startswith("- 重現：")
    first = [line for line in summary if line.startswith("- ")][:4]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[2].startswith("- 判定：")
    assert "判到「輸給基準」由統籌在 #1 提案下架" in first[2]
    assert first[3].startswith("- 定義：explore_research 第 2 版的 X4")
    assert X4_SHA256 in first[3] and "issuecomment-7114503228" in first[3]
    assert read_csv(x4_product_run / "equity.csv")[0].keys() == {
        "date",
        "X4",
        "population",
        "taiex_close",
    }
    # the same X4 as the 前瞻觀察 row: its picks from the later start are that row's
    old = read_csv(frozen_run / "picks.csv")
    picks = read_csv(x4_product_run / "picks.csv")
    assert picks and picks == [
        row for row in old if row["signal_date"] >= after[0].isoformat()
    ]


# --- causality and the start ------------------------------------------------------


def test_only_signal_dates_from_the_start_count(frozen_run):
    days = trading_days()
    first = next(day for day in days if day >= SINCE)
    tables = read_json(frozen_run / "tables.json")
    assert tables["since"] == SINCE.isoformat()
    assert tables["first_signal"] == first.isoformat()
    picks = read_csv(frozen_run / "picks.csv")
    assert min(row["signal_date"] for row in picks) == first.isoformat()
    equity = read_csv(frozen_run / "equity.csv")
    assert equity[0]["date"] == days[days.index(first) + 1].isoformat()
    trades = read_csv(frozen_run / "trades.csv")
    assert min(row["bought"] for row in trades) > first.isoformat()


def test_the_data_before_the_start_is_only_a_warmup(
    x4_db, frozen_run, tmp_path, monkeypatch
):
    """Other prices before the start change nothing: only T's close and the
    bars from the start on are read for the picks and the returns."""

    no_window(monkeypatch)
    scrambled = edited(
        x4_db,
        tmp_path,
        "scrambled",
        (
            "update market_bars set open = open * 1.7, high = high * 1.7, "
            "low = low * 1.7, close = close * 1.7, adj_close = adj_close * 1.7 "
            "where trading_date < ? and instrument_id != ?",
            (SINCE.isoformat(), INDEX_ID),
        ),
    )
    out = tmp_path / "out"
    assert watch(scrambled, out) == 0
    assert normalized(out, copy=False) == normalized(frozen_run, copy=False)


def test_more_days_at_the_end_change_no_earlier_number(x4_db, tmp_path, monkeypatch):
    """The copy cut at a session and the longer copy with that cutoff give the
    same files; without the cutoff, the earlier days' rows are the same."""

    no_window(monkeypatch)
    days = trading_days()
    cut = days[days.index(next(day for day in days if day >= SINCE)) + 65]
    short = edited(
        x4_db,
        tmp_path,
        "short",
        ("delete from market_bars where trading_date > ?", (cut.isoformat(),)),
        ("delete from chip_snapshots where trading_date > ?", (cut.isoformat(),)),
        (
            "delete from monthly_revenues where announcement_date > ?",
            (cut.isoformat(),),
        ),
        (
            "delete from fundamental_snapshots where announcement_date > ?",
            (cut.isoformat(),),
        ),
    )
    first, again, longer = tmp_path / "first", tmp_path / "again", tmp_path / "longer"
    assert watch(short, first) == 0
    assert watch(x4_db, again, "--cutoff", cut.isoformat()) == 0
    assert watch(x4_db, longer) == 0
    assert normalized(again, copy=False) == normalized(first, copy=False)
    base = read_json(first / "tables.json")
    assert base["days"] == 65 and base["verdict"] != "樣本不足"
    for name in ("equity.csv", "picks.csv"):
        rows, more = read_csv(first / name), read_csv(longer / name)
        assert len(more) > len(rows) and more[: len(rows)] == rows


def test_short_of_60_days_lists_numbers_and_no_verdict(x4_db, tmp_path, monkeypatch):
    no_window(monkeypatch)
    days = trading_days()
    cut = days[days.index(next(day for day in days if day >= SINCE)) + 59]
    out = tmp_path / "out"
    assert watch(x4_db, out, "--cutoff", cut.isoformat()) == 0
    tables = read_json(out / "tables.json")
    assert (tables["days"], tables["min_days"], tables["verdict"]) == (
        59,
        60,
        "樣本不足",
    )
    assert tables["excess"]["population"]["mean"] is not None
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 59／60 日）" in summary and "數字不是判定" in summary


def test_before_any_session_after_the_start(x4_db, tmp_path, monkeypatch, capsys):
    """A copy that ends before the start: 0 days, no simulation, 樣本不足."""

    no_window(monkeypatch)
    days = trading_days()
    cut = days[days.index(next(day for day in days if day >= SINCE)) - 1]
    out = tmp_path / "out"
    assert watch(x4_db, out, "--cutoff", cut.isoformat()) == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (line["verdict"], line["days"], line["watch"]) == ("樣本不足", 0, "X4")
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 0／60 日）" in summary and "前瞻起日 2026-11-20" in summary
    assert (out / "equity.csv").read_text(encoding="utf-8").splitlines() == [
        "date,X4,population,taiex_close"
    ]


def test_the_command_refuses_production(x4_db, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("STOCK_DATA_DIR", str(x4_db.parent))
    out = tmp_path / "out"
    assert watch(x4_db, out) == 2
    assert "refused" in capsys.readouterr().out
    assert not out.exists()


@pytest.mark.parametrize(
    ("name", "run"),
    [
        ("X4", "frozen_run"),
        ("H2", "h2_run"),
        ("H2-product", "h2_product_run"),
        ("X4-product", "x4_product_run"),
    ],
)
def test_the_entry_is_explore_researchs_own(x4_db, request, monkeypatch, name, run):
    """explore_research's own run of the code on a segment from the start gives
    the same daily equity, population and picks: the definition and the engine
    are the ones #867 (X4) and #864 (X2) ran, not a second copy."""

    frozen_run = request.getfixturevalue(run)
    code = tool.WATCHES[name]["code"]
    since = tool.WATCHES[name]["since"]
    days = trading_days()
    first = next(day for day in days if day >= since)
    # a later segment's first signal is the session before its first day
    segment = (days[days.index(first) + 1], days[-1])
    monkeypatch.setattr(er, "SEGMENTS", {**er.SEGMENTS, "used": segment})
    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        ctx = er.load_context(
            x4_db,
            since - timedelta(days=er.WARMUP_CALENDAR_DAYS),
            days[-1],
            frozen_run.parent / "raw",
        )
        result = er.run_one(ctx, x4_db, code, "used")
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    mine, population = result["_equity"]
    equity = read_csv(frozen_run / "equity.csv")
    assert [row["date"] for row in equity] == [d.isoformat() for d in result["_dates"]]
    assert [row[tool.display(name)] for row in equity] == [f"{v:.8f}" for v in mine]
    assert [row["population"] for row in equity] == [f"{v:.8f}" for v in population]
    picks = read_csv(frozen_run / "picks.csv")
    assert [(row["signal_date"], row["symbol"]) for row in picks] == [
        (row["signal_date"], row["symbol"]) for row in result["_rows"]
    ]


# --- P2: round 15's event-day hypothesis (#990) ----------------------------------

r10 = sys.modules.get("round10_research") or _tool("round10_research")
r14 = sys.modules.get("round14_research") or _tool("round14_research")
r15 = sys.modules.get("round15_research") or _tool("round15_research")
ms = sys.modules.get("mainstream_research") or _tool("mainstream_research")
im = sys.modules.get("industry_members") or _tool("industry_members")

P2_SHA256 = "dbbeb3e2626bbd4642c7b8732da3f376c9905e50575bee8f2dbed60273ea824e"
P2_SINCE = date(2026, 11, 23)
# 2026Q3's deadline 2026-11-14 is a Saturday: its event day 2026-11-16 is
# before the start; 2026Q4's deadline 2027-03-31 is the first forward one.
P2_BEFORE = date(2026, 11, 16)
P2_FIRST = date(2027, 3, 31)
# The tools' versions and definition hashes the five entries rest on (AC-1, AC-3)
SOURCE_HASHES = {
    "explore_research": (2, X4_SHA256),
    "round10_research": (
        1,
        "453f65124f86b5643ef1ce79dd079530a603e9434ed719a5f942090eeaf85dd9",
    ),
    "round14_research": (
        1,
        "3c8cf489dd99778e71d29215b1bd7e8b8d63607c902500c9e9ac122bbe0a0044",
    ),
    "round15_research": (1, P2_SHA256),
}


def test_p2_is_round15s_p2_frozen_as_forward_watch():
    entry = tool.WATCHES["P2"]
    assert entry == {
        "kind": "前瞻觀察",
        "source": "round15_research",
        "source_version": 1,
        "code": "P2",
        "definitions_sha256": P2_SHA256,
        "since": P2_SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/986#issuecomment-7097870215"
        ),
    }
    # the definition #986's exploration and validation ran: imported, not copied
    assert tool.SOURCES["round15_research"] is r15
    assert tool.definition("P2") is r15.HYPOTHESES["P2"]
    assert tool.source_problems("P2") == []
    assert tool.ENGINES["round15_research"] is tool.round15_events
    assert tool.COVERAGE_LINES["round15_research"] is r15.coverage_lines
    assert tool.PICK_FIELDS["round15_research"]("P2", {}) == r15.PICK_FIELDS["P2"]
    assert tool.definition("P2") == {
        "engine": "events",
        "direction": "基本面：三率三升",
        "label": "每季法定期限的事件日，`margins_up`（最新一季單季毛利率、營益率、淨利率都高於上一季，"
        "也都高於去年同季）成立，以雜湊取 20 檔、不排序；持有到下一個事件日",
        "rule": "quarterly",
        "conditions": (("margins_up", "is", True),),
        "order": "the hash only",
        "short": "cash, not filled",
        "top": 20,
        "hold": "next_event",
        "start": ("date", date(2014, 5, 15)),
    }
    assert tool.display("P2") == "P2" and tool.KIND_NOTES[entry["kind"]]


@pytest.mark.parametrize("name", sorted(SOURCE_HASHES))
def test_the_source_tools_versions_and_hashes_are_unchanged(name):
    module = sys.modules.get(name) or _tool(name)
    assert (module.VERSION, module.definitions_sha256()) == SOURCE_HASHES[name]


def test_the_command_takes_p2_and_no_parameter(tmp_path):
    choices = next(a for a in tool._parser()._actions if "--watch" in a.option_strings)
    assert "P2" in choices.choices
    base = ["--db", "x", "--out", str(tmp_path), "--watch", "P2"]
    for extra in (["--since", "2026-11-14"], ["--top", "5"], ["--members", "x"]):
        with pytest.raises(SystemExit) as stopped:
            tool.main([*base, *extra])
        assert stopped.value.code == 2


def test_the_next_deadline():
    sessions = [date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24)]
    assert tool.next_deadline(sessions, P2_SINCE, 2) == P2_FIRST
    # a cutoff on the deadline: it is no signal yet, so it is still the next one
    sessions = [date(2027, 3, 30), date(2027, 3, 31)]
    assert tool.next_deadline(sessions, P2_SINCE, 1) == P2_FIRST
    sessions = [date(2027, 3, 31), date(2027, 4, 1)]
    assert tool.next_deadline(sessions, P2_SINCE, 1) == date(2027, 5, 15)
    assert tool.next_deadline(sessions, date(2026, 11, 10), 0) == date(2026, 11, 14)


# The synthetic copy: 2025-01-02 .. 2027-09-30, statements 2023～2027Q2.
P2_STOCKS = range(1, 31)
P2_UP = range(1, 25)  # margins rising every quarter: margins_up on every deadline
P2_BANK = 25  # report_format bank: never margins_up
P2_TRANSFERRED = 31  # EPS only, transferred: out of the reference
P2_DELISTED = 32  # every field, delisted, its last bar 2026-06-30
P2_IDS = (*P2_STOCKS, P2_TRANSFERRED, P2_DELISTED)
P2_END = date(2027, 9, 30)


def p2_days() -> list[date]:
    out, day = [], date(2025, 1, 2)
    while day <= P2_END:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def p2_statements() -> list[dict]:
    rows = []
    deadlines = ((5, 15), (8, 14), (11, 14), (3, 31))
    for i in P2_IDS:
        k = 0
        for year in range(2023, 2028):
            totals = [0.0] * 4
            eps = 0.0
            for q in range(4):
                if (year, q) > (2027, 1):  # 2027Q2 is the last announced
                    break
                k += 1
                end = date(year, 3 * (q + 1), 31 if q in (0, 3) else 30)
                month, day = deadlines[q]
                due = date(year + (1 if q == 3 else 0), month, day)
                margin = 0.2 + (0.002 * k + 0.0001 * i if i in P2_UP else 0.0)
                own = (1000.0 + 10 * i, 1000.0 * margin, 500.0 * margin, 250.0 * margin)
                totals = [a + b for a, b in zip(totals, own)]
                eps += 1.0 + 0.1 * i
                data: dict = {}
                if i != P2_TRANSFERRED:
                    data = {
                        "report_format": "bank" if i == P2_BANK else "general",
                        "營業收入": f"{totals[0]:,.0f}",
                        "營業毛利（毛損）淨額": f"{totals[1]:.3f}",
                        "營業利益（損失）": f"{totals[2]:.3f}",
                        "本期淨利（淨損）": f"{totals[3]:.3f}",
                    }
                rows.append(
                    {
                        "instrument_id": i,
                        "period_end": end,
                        "fiscal_period": f"Q{q + 1}",
                        "announcement_date": due,
                        "eps": round(eps, 4),
                        "data_json": data,
                        "source": "test",
                    }
                )
    return rows


def p2_build(path: Path) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    days = p2_days()
    status = {P2_TRANSFERRED: "transferred", P2_DELISTED: "delisted"}
    with Session(engine) as db:
        db.execute(
            insert(Instrument),
            [
                {
                    "id": i,
                    "exchange": "TWSE" if i % 2 else "TPEx",
                    "symbol": f"S{i}",
                    "name": f"N{i}",
                    "instrument_type": "stock",
                    "status": status.get(i, "active"),
                }
                for i in P2_IDS
            ]
            + [
                {
                    "id": INDEX_ID,
                    "exchange": "TWSE",
                    "symbol": "TAIEX",
                    "name": "加權指數",
                    "instrument_type": "index",
                    "status": "active",
                }
            ],
        )
        bars = []
        for i in P2_IDS:
            level = 50.0 + i
            for t, day in enumerate(days):
                if i == P2_DELISTED and day > date(2026, 6, 30):
                    break
                previous = level
                level *= 1.0 + (i - 15) * 0.0001 + 0.02 * noise(i, t, "p2")
                close = round(level, 4)
                open_ = round(previous * (1 + 0.004 * noise(i, t, "p2o")), 4)
                volume = 2_000_000 + 10_000 * i
                bars.append(
                    {
                        "instrument_id": i,
                        "trading_date": day,
                        "open": open_,
                        "high": round(max(open_, close) * 1.004, 4),
                        "low": round(min(open_, close) * 0.996, 4),
                        "close": close,
                        "adj_close": close,
                        "volume": volume,
                        "turnover": close * volume,
                        "turnover_status": "available",
                        "source": "test",
                        "is_suspended": False,
                    }
                )
        for t, day in enumerate(days):
            level = 22000.0 + 4 * t + 30 * noise(INDEX_ID, t, "p2")
            bars.append(
                {
                    "instrument_id": INDEX_ID,
                    "trading_date": day,
                    "open": level,
                    "high": level,
                    "low": level,
                    "close": level,
                    "adj_close": level,
                    "volume": 0,
                    "turnover": 0.0,
                    "turnover_status": "unknown",
                    "source": "twse_index",
                    "is_suspended": False,
                }
            )
        db.execute(insert(MarketBar), bars)
        db.execute(insert(FundamentalSnapshot), p2_statements())
        db.commit()
    engine.dispose()
    return path


def p2_write_members(folder: Path) -> Path:
    """A #779-shaped member table beside the copy, for ``round15_research.load``
    only (forward_watch does not read it)."""

    day = p2_days()[0].isoformat()
    label = im.GROUP_LABELS["TWSE"]["24"]
    rows = sorted(
        [day, "TWSE", "24", "", label, im.group_id(label), f"S{i}", f"N{i}",
         im.retroactive("TWSE", "24", day)]
        for i in range(1, 9)
    )  # fmt: skip
    target = folder.joinpath(*ms.MEMBERS_DIR, ms.MEMBERS_NAME)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(im.table_bytes(rows, "2025-01", "2025-01"))
    return target


@pytest.fixture(scope="module")
def p2_db(tmp_path_factory) -> Path:
    return p2_build(tmp_path_factory.mktemp("p2") / "stock.db")


def p2_watch(db: Path, out: Path, *extra: str) -> int:
    return watch(db, out, *extra, name="P2")


def in_one_process(run):
    saved = {key: os.environ.get(key) for key in APP_PATHS}
    try:
        return run()
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


# P2's forward outputs on ``p2_db`` (written by the commit that added the
# entry, #990): a change of the definition, the engine or the report fails here.
P2_DIGESTS = {
    "summary.md": "1ff4fd6854ad46dda33e8de8313e093d791ed71281600d63dc8b21ea596676bd",
    "tables.json": "a5b1ada2e6c39a2afc2fc7af8743ea3213d22eff6fb4c5d14137d5b1e3905f4b",
    "equity.csv": "873905911157d3a1ce0f19aa17fd68e159f0a3b337815d18beefe5b11245fe8b",
    "picks.csv": "40302fdd061454e913e78366ebdc198405767f797a82a182cd42ff1cf08d9280",
    "trades.csv": "80315bf58e644e2e0f6ca8e8a6887db196a5afc3520aa979436753667d2d7b8a",
}


@pytest.fixture(scope="module")
def p2_run(p2_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("p2_frozen") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert p2_watch(p2_db, out) == 0
    finally:
        patch.undo()
    return out


def test_p2_output_is_frozen(p2_run):
    assert digests(p2_run) == P2_DIGESTS


def test_p2_buys_only_event_days_from_the_start(p2_run):
    days = p2_days()
    tables = read_json(p2_run / "tables.json")
    assert (tables["since"], tables["first_signal"]) == (
        P2_SINCE.isoformat(),
        P2_FIRST.isoformat(),
    )
    # 2027-03-31, 2027-05-17 (5/15 a Saturday), 2027-08-16 (8/14 a Saturday)
    signals = ["2027-03-31", "2027-05-17", "2027-08-16"]
    assert tables["signal_days"] == 3
    assert [e["signal_date"] for e in tables["rebalances"]] == signals
    picks = read_csv(p2_run / "picks.csv")
    assert sorted({row["signal_date"] for row in picks}) == signals
    # 24 qualify, the hash takes 20 (the bank, the flat ones and the EPS-only never)
    assert [e["hits"] for e in tables["rebalances"]] == [24, 24, 24]
    assert {len([r for r in picks if r["signal_date"] == d]) for d in signals} == {20}
    assert not {row["symbol"] for row in picks} & {"S25", "S26", "S31", "S32"}
    equity = read_csv(p2_run / "equity.csv")
    assert equity[0]["date"] == days[days.index(P2_FIRST) + 1].isoformat()
    assert equity[-1]["date"] == P2_END.isoformat()
    trades = read_csv(p2_run / "trades.csv")
    assert min(row["bought"] for row in trades) == equity[0]["date"]
    assert tables["days"] == len(equity) >= 60 and tables["verdict"] != "樣本不足"
    # the reference (P2 第 7 點): listed, not judged
    assert tables["excess"]["reference"]["days"] == tables["days"]
    summary = (p2_run / "summary.md").read_text(encoding="utf-8")
    assert summary.splitlines()[0].startswith("# P2 前瞻觀察的前瞻紀錄")
    assert "| 超額（對對照基準，只列出） |" in summary
    assert "下一個法定期限 2027-11-14" in summary  # a Sunday: its event day 11-15
    assert tables["next_deadline"] == "2027-11-14"


def p2_production(db: Path, tmp_path: Path, statements: bool) -> Path:
    """``p2_db`` as the production database has it from 2026Q2 on (#1986): the
    daily snapshot's rows, the fields in ``quarterly_statements`` (2026Q2 from the
    companies' pages, no format; then the feeds')."""

    path = tmp_path / f"production{statements:d}" / "stock.db"
    path.parent.mkdir()
    shutil.copy(db, path)
    names = ("營業收入", "營業毛利（毛損）淨額", "營業利益（損失）", "本期淨利（淨損）")
    engine = create_engine(f"sqlite:///{path}")
    rows = []
    with Session(engine) as session:
        for row in session.query(FundamentalSnapshot).filter(
            FundamentalSnapshot.period_end >= date(2026, 6, 30)
        ):
            data = row.data_json
            if not data:  # EPS only
                continue
            revenue, gross, operating, net = (
                float(data[name].replace(",", "")) for name in names
            )
            bank = data["report_format"] == "bank"
            pages = row.period_end == date(2026, 6, 30)
            row.source, row.revenue = "mops_fundamental", revenue
            row.data_json = {"營業收入": f"{revenue:.2f}"}
            rows.append(
                {
                    "instrument_id": row.instrument_id,
                    "period_end": row.period_end,
                    "fiscal_period": row.fiscal_period,
                    "announcement_date": date(2027, 9, 1),
                    "gross_profit_ytd": None if bank else gross,
                    "operating_income_ytd": None if bank else operating,
                    "net_income_ytd": net,
                    "net_income_parent_ytd": net,
                    "source": "mops_t164sb03_04" if pages else "twse_t187ap06_07",
                    "raw_payload_id": 1,
                    "data_as_of": row.period_end,
                    "collected_at": datetime(2027, 9, 1),
                    "data_json": {"fallbacks": []}
                    if pages
                    else {"fallbacks": [], "report_format": "basi" if bank else "ci"},
                }
            )
        if statements:
            session.execute(insert(QuarterlyStatement), rows)
        session.commit()
    engine.dispose()
    return path


def test_p2_reads_the_snapshots_quarters_as_t163sb04s(
    p2_db, p2_run, tmp_path, monkeypatch
):
    """The same names, trades and equity; the report says what was replaced."""

    no_window(monkeypatch)
    out = tmp_path / "out"
    assert p2_watch(p2_production(p2_db, tmp_path, True), out) == 0
    for name in ("picks.csv", "trades.csv", "equity.csv"):
        assert (out / name).read_bytes() == (p2_run / name).read_bytes(), name
    tables, judged = read_json(out / "tables.json"), read_json(p2_run / "tables.json")
    assert "filled" not in judged  # nothing replaced, nothing listed: the golden
    filled = tables.pop("filled")
    for key in (*tool.VOLATILE_KEYS, "copy"):
        tables.pop(key), judged.pop(key)
    for part in (tables, judged):  # which gross column was read is t163sb04's only
        for event in part["rebalances"]:
            event.pop("fallback")
    assert tables == judged
    assert list(filled) == ["2026-06-30", "2026-09-30", "2026-12-31", "2027-03-31",
                            "2027-06-30"]  # fmt: skip
    # 31 with the fields: the 30 stocks and the delisted one
    assert (filled["2026-06-30"]["replaced"], filled["2026-06-30"]["previous"]) == (
        31,
        31,
    )
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "## 季報欄位換來源的列（只列出）" in summary
    assert "| 2026Q2 | 31 | 31 | 0 | 0 | 0 |" in summary


def test_p2_stops_when_the_event_day_lacks_the_fields(
    p2_db, tmp_path, monkeypatch, capsys
):
    no_window(monkeypatch)
    out = tmp_path / "out"
    assert p2_watch(p2_production(p2_db, tmp_path, False), out) == 3
    said = json.loads(capsys.readouterr().out.splitlines()[-1])["stopped"]
    assert said.startswith("P2 的事件日 2027-03-31（2026Q4）缺欄位 96.8%")
    assert "等每日大項換到這一季後重跑" in said
    assert not [path for path in out.rglob("*") if path.suffix in (".csv", ".md")]
    assert not (out / "tables.json").exists()


def test_the_listing_of_an_event_day_is_the_runs(p2_db, p2_run, tmp_path):
    """``forward_statements``' command chooses as ``plan_p2`` does."""

    result = in_one_process(
        lambda: tool.fs.inspect(p2_db, P2_FIRST, date(2027, 8, 31), tmp_path)
    )
    picks = read_csv(p2_run / "picks.csv")
    rebalances = read_json(p2_run / "tables.json")["rebalances"]
    listed = [e for e in result["events"] if e["code"] == "P2"]
    assert len(listed) == len(rebalances) == 3
    for event, planned in zip(listed, rebalances):
        day = event["signal_date"]
        assert event["names"] == [r["symbol"] for r in picks if r["signal_date"] == day]
        for key in ("signal_date", "members", "hits", "stale", "format", "fields"):
            assert event[key] == planned[key]


def test_p2_an_event_day_before_the_start_is_not_bought(p2_db, p2_run, tmp_path):
    """The same copy from a start before 2026-11-16 buys that event day's
    list; the frozen start does not, nor puts it in front."""

    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        earlier = in_one_process(
            lambda: tool.run_watch(
                p2_db, "P2", tmp_path / "earlier", since=date(2026, 11, 10)
            )
        )
    finally:
        patch.undo()
    assert earlier["days"] > read_json(p2_run / "tables.json")["days"]
    tables = read_json(tmp_path / "earlier" / "tables.json")
    assert tables["first_signal"] == P2_BEFORE.isoformat()
    before = [r for r in read_csv(tmp_path / "earlier" / "picks.csv")]
    assert {r["signal_date"] for r in before} >= {P2_BEFORE.isoformat()}
    frozen = read_csv(p2_run / "picks.csv")
    assert min(r["signal_date"] for r in frozen) == P2_FIRST.isoformat()
    assert min(r["bought"] for r in read_csv(p2_run / "trades.csv")) > (
        P2_FIRST.isoformat()
    )


def test_p2_more_days_at_the_end_change_no_earlier_number(p2_db, tmp_path, monkeypatch):
    no_window(monkeypatch)
    cut = date(2027, 6, 30)
    short = edited(
        p2_db,
        tmp_path,
        "short",
        ("delete from market_bars where trading_date > ?", (cut.isoformat(),)),
        (
            "delete from fundamental_snapshots where announcement_date > ?",
            (cut.isoformat(),),
        ),
    )
    first, again, longer = tmp_path / "first", tmp_path / "again", tmp_path / "longer"
    assert p2_watch(short, first) == 0
    assert p2_watch(p2_db, again, "--cutoff", cut.isoformat()) == 0
    assert p2_watch(p2_db, longer) == 0
    assert normalized(again, copy=False) == normalized(first, copy=False)
    base = read_json(first / "tables.json")
    assert base["signal_days"] == 2 and base["next_deadline"] == "2027-08-14"
    for name in ("equity.csv", "picks.csv"):
        rows, more = read_csv(first / name), read_csv(longer / name)
        assert len(more) > len(rows) and more[: len(rows)] == rows


@pytest.mark.parametrize("cut", [date(2026, 11, 24), P2_FIRST])
def test_p2_without_an_event_day_after_the_start(p2_db, tmp_path, monkeypatch, cut):
    """樣本不足 and the next event day; a cutoff on the event day is no signal
    yet (its T+1 is not in the copy)."""

    no_window(monkeypatch)
    out = tmp_path / "out"
    assert p2_watch(p2_db, out, "--cutoff", cut.isoformat()) == 0
    tables = read_json(out / "tables.json")
    assert (tables["days"], tables["signal_days"], tables["verdict"]) == (
        0,
        0,
        "樣本不足",
    )
    assert tables["first_signal"] is None and tables["next_deadline"] == "2027-03-31"
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（起日後還沒有事件日）" in summary
    assert "下一個事件日 2027-03-31" in summary
    assert read_csv(out / "picks.csv") == [] and read_csv(out / "trades.csv") == []


def test_p2_short_of_60_days_lists_numbers_and_no_verdict(p2_db, tmp_path, monkeypatch):
    no_window(monkeypatch)
    days = p2_days()
    cut = days[days.index(P2_FIRST) + 30]
    out = tmp_path / "out"
    assert p2_watch(p2_db, out, "--cutoff", cut.isoformat()) == 0
    tables = read_json(out / "tables.json")
    assert (tables["days"], tables["signal_days"], tables["verdict"]) == (
        30,
        1,
        "樣本不足",
    )
    assert tables["excess"]["population"]["mean"] is not None
    assert tables["excess"]["reference"]["mean"] is not None
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 30／60 日）" in summary and "數字不是判定" in summary
    assert "起日後還沒有事件日" not in summary


def test_p2_a_changed_source_is_refused(p2_db, tmp_path, monkeypatch, capsys):
    no_window(monkeypatch)
    changed = {**r15.HYPOTHESES, "P2": {**r15.HYPOTHESES["P2"], "top": 10}}
    monkeypatch.setattr(r15, "HYPOTHESES", changed)
    out = tmp_path / "out"
    assert p2_watch(p2_db, out) == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any("definitions_sha256" in problem for problem in refused)
    assert not out.exists()


def test_p2_loads_as_round15s_load_and_runs_its_own_engine(p2_db, p2_run, tmp_path):
    """forward_watch's context (no member table, #990 決定 7098585515) and
    ``round15_research.load`` with the table give P2 the same event days,
    ``margins_up`` lists, reference and account; the frozen run's equity and
    picks are round15_research's own on that segment."""

    p2_write_members(p2_db.parent)
    members = ms.members_path(p2_db)
    days = p2_days()
    loaded = in_one_process(
        lambda: r15.load(p2_db, members, r15.LOAD_FROM, P2_END, tmp_path / "a")
    )
    built = in_one_process(lambda: tool.round15_context(p2_db, P2_END, tmp_path / "b"))
    assert loaded.groups is not None and built.groups is None
    assert built.panel.sessions == loaded.panel.sessions == days
    assert built.statements == loaded.statements and built.statuses == loaded.statuses
    events = r14.quarter_events(days)
    assert r14.quarter_events(built.panel.sessions) == events
    spec = r15.HYPOTHESES["P2"]
    first, last = days.index(P2_FIRST) + 1, len(days) - 1
    plans = [r15.plan_p2(ctx, spec, first, last) for ctx in (loaded, built)]
    for key in ("picks", "population", "reference", "dues", "rows", "rebalances"):
        assert getattr(plans[0], key) == getattr(plans[1], key), key
    assert plans[0].reference != plans[0].population  # S31 is out of it
    mine, population, reference = r15.engines(loaded, "P2", plans[0], first, last)
    equity = read_csv(p2_run / "equity.csv")
    assert [row["date"] for row in equity] == [
        d.isoformat() for d in days[first : last + 1]
    ]
    assert [row["P2"] for row in equity] == [f"{v:.8f}" for v in mine.equity]
    assert [row["population"] for row in equity] == [
        f"{v:.8f}" for v in population.equity
    ]
    picks = read_csv(p2_run / "picks.csv")
    assert [(r["signal_date"], r["symbol"]) for r in picks] == [
        (r["signal_date"], r["symbol"]) for r in plans[0].rows
    ]


# --- the combination C1 (#1316) ---------------------------------------------------

C1_SINCE = date(2026, 12, 7)
C1_PARTS = ("H2", "X4", "F2", "P2", "A1")
C1_SHA256 = "e0597e28bf5566d571776e0b70c3a0ad67d3feadb5c25455532649ca4e118291"


def test_c1_is_the_frozen_combination():
    """#1316 決定 7451814057: H2, X4, F2, P2 and A1 in equal weights, kind
    前瞻觀察（組合）, from 2026-12-07; its definition holds the components'
    entries as ``WATCHES`` has them (read, not copied) and its own hash."""

    entry = tool.WATCHES["C1"]
    assert entry == {
        "kind": "前瞻觀察（組合）",
        "source": "forward_watch",
        "source_version": 1,
        "code": "C1",
        "definitions_sha256": C1_SHA256,
        "since": C1_SINCE,
        "min_days": 60,
        "registered": (
            "https://github.com/YiCheng0608/stock-lab/issues/1316#issuecomment-7451814057"
        ),
    }
    assert tool.COMBOS["C1"]["components"] == C1_PARTS
    spec = tool.definition("C1")
    assert [part["key"] for part in spec["components"]] == list(C1_PARTS)
    for part in spec["components"]:
        own = tool.WATCHES[part["key"]]
        assert {field: own[field] for field in tool.COMPONENT_FIELDS} == {
            field: part[field] for field in tool.COMPONENT_FIELDS
        }
    assert tool.combo_sha256("C1") == C1_SHA256
    assert tool.source_problems("C1") == []
    assert tool.KIND_NOTES["前瞻觀察（組合）"] == (
        "組合的對象：只當紀錄，不判下架，判到「輸給基準」也只記錄；"
        "要不要進產品由使用者決定，不在 #1 提案"
    )
    # no -product row: the same definitions, not counted twice
    assert not any("-" in key for key in C1_PARTS)


D = [date(2026, 12, 7) + timedelta(days=i) for i in range(4)]


def series(returns, population, first_buy, invested=0.5, turnover=0.25):
    dates = D[len(D) - len(returns) :]
    return {
        "dates": dates,
        "returns": dict(zip(dates, returns)),
        "population": dict(zip(dates, population)),
        "invested": (
            {day: invested for day in dates},
            {day: 1.0 for day in dates},
        ),
        "turnover": (
            {day: turnover for day in dates},
            {day: 0.5 for day in dates},
        ),
        "first_buy": first_buy,
    }


def test_combine_is_the_weighted_mean_and_idle_is_cash_on_both_sides():
    """Hand-computed (決定 第 2、3 點), weights 1/4:
    A holds from D0; B has equity from D0 but its first buy is D2 (F2 with no
    list: its cash-against-population days are not combined); C has no
    equity before D2 and buys then (P2 before its event day); E never buys."""

    components = {
        "A": series([0.04, -0.08, 0.02, 0.0], [0.02, -0.04, 0.0, 0.04], D[0]),
        "B": series([0.0, 0.0, 0.08, 0.04], [0.04, 0.08, 0.04, -0.04], D[2]),
        "C": series([0.12, -0.04], [0.04, 0.0], D[2]),
        "E": series([0.0] * 4, [0.08] * 4, None),
    }
    weights = {key: 0.25 for key in components}
    out = tool.combine(D, components, weights)
    # D0: A only → 0.04/4; D1: A only → −0.08/4; D2: A, B, C; D3: A, B, C
    assert out["returns"] == pytest.approx(
        [0.01, -0.02, (0.02 + 0.08 + 0.12) / 4, (0.0 + 0.04 - 0.04) / 4]
    )
    assert out["benchmark"] == pytest.approx(
        [0.005, -0.01, (0.0 + 0.04 + 0.04) / 4, (0.04 - 0.04 + 0.0) / 4]
    )
    assert out["held"] == {
        "A": [True] * 4,
        "B": [False, False, True, True],
        "C": [False, False, True, True],
        "E": [False] * 4,
    }
    assert out["parts"]["B"] == ([0.0, 0.0, 0.08, 0.04], [0.0, 0.0, 0.04, -0.04])
    assert out["parts"]["E"] == ([0.0] * 4, [0.0] * 4)
    assert out["invested"][0] == pytest.approx([0.125, 0.125, 0.375, 0.375])
    assert out["invested"][1] == pytest.approx([0.25, 0.25, 0.75, 0.75])
    assert out["turnover"][0] == pytest.approx([0.0625, 0.0625, 0.1875, 0.1875])
    listed = tool.combo_listed(out, list(components))
    assert listed["parts"]["A"]["held_days"] == 4
    assert listed["parts"]["C"]["held_days"] == 2
    assert listed["parts"]["E"]["held_days"] == 0
    assert listed["parts"]["E"]["excess"]["mean"] is None
    assert listed["parts"]["A"]["excess"]["mean"] == pytest.approx(
        (0.02 - 0.04 + 0.02 - 0.04) / 4
    )
    assert listed["parts"]["A"]["max_drawdown"] == pytest.approx(-0.08)
    pairs = {(p["a"], p["b"]): p for p in listed["pairs"]}
    assert len(pairs) == 6
    # A and B on D2, D3: A's excess (0.02, −0.04), B's (0.04, 0.08) → −1
    assert pairs[("A", "B")]["days"] == 2
    assert pairs[("A", "B")]["correlation"] == pytest.approx(-1.0)
    assert pairs[("A", "E")] == {"a": "A", "b": "E", "days": 0, "correlation": None}


def test_underwater_days_and_a_constant_correlation():
    assert tool.underwater_days([]) is None
    assert tool.underwater_days([0.1, -0.05, 0.01, 0.05, -0.01, 0.0]) == 2
    assert tool.underwater_days([0.0, 0.0]) == 0
    assert tool.correlation([0.1, 0.1], [0.2, 0.3]) is None
    assert tool.correlation([0.1], [0.2]) is None


def test_c1_refuses_a_changed_component_or_combination(
    x4_db, tmp_path, monkeypatch, capsys
):
    no_window(monkeypatch)
    monkeypatch.setitem(
        tool.WATCHES, "F2", {**tool.WATCHES["F2"], "definitions_sha256": "0" * 64}
    )
    problems = tool.source_problems("C1")
    assert any("component F2" in p for p in problems)
    # the combination's hash covers the component's entry too
    assert any("combination definitions_sha256" in p for p in problems)
    out = tmp_path / "out"
    assert watch(x4_db, out, name="C1") == 2
    assert not out.exists()
    capsys.readouterr()
    monkeypatch.undo()
    no_window(monkeypatch)
    monkeypatch.setitem(tool.COMBOS, "C1", {**tool.COMBOS["C1"], "idle": "spread"})
    assert tool.source_problems("C1") == [
        "C1's combination definitions_sha256 is not the one it was registered by"
    ]
    monkeypatch.undo()
    no_window(monkeypatch)
    monkeypatch.setattr(er, "VERSION", 3)
    assert any("component H2" in p for p in tool.source_problems("C1"))
    assert watch(x4_db, out, name="C1") == 2
    refused = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["refused"]
    assert any("component X4" in p and "version 3" in p for p in refused)


C1_FILES = ("summary.md", "tables.json", "equity.csv")


def combo_digests(out: Path) -> dict[str, str]:
    tables = read_json(out / "tables.json")
    for key in tool.VOLATILE_KEYS:
        tables.pop(key)
    tables["copy"].pop("mtime")
    summary = [
        line
        for line in (out / "summary.md").read_text(encoding="utf-8").splitlines()
        if not line.startswith(VOLATILE_LINES)
    ]
    texts = {
        "summary.md": "\n".join(summary),
        "tables.json": json.dumps(tables, ensure_ascii=False, indent=2, default=str),
        "equity.csv": (out / "equity.csv").read_text(encoding="utf-8"),
    }
    return {
        name: hashlib.sha256(text.encode("utf-8")).hexdigest()
        for name, text in texts.items()
    }


# C1's forward outputs on ``x4_db`` (written by the commit that added it,
# #1316): a change of the rule, a component's run or the report fails here.
C1_DIGESTS = {
    "summary.md": "84ebb46d49a8ba338683cd56b951ed03040463ef2c75bcf0ae536249d2dc91cf",
    "tables.json": "9bb497d620687bc000db529cafdb291b17c767b47b0f4cef69020fa9abb8389b",
    "equity.csv": "6bbf05be2b81a7aaa9f69180f54c30dfb59b3828284d91fcb716d334e6f92a2d",
}


@pytest.fixture(scope="module")
def c1_run(x4_db, tmp_path_factory):
    out = tmp_path_factory.mktemp("c1") / "out"
    patch = pytest.MonkeyPatch()
    no_window(patch)
    try:
        assert watch(x4_db, out, name="C1") == 0
    finally:
        patch.undo()
    return out


def test_c1_output_is_frozen(c1_run):
    assert combo_digests(c1_run) == C1_DIGESTS
    assert sorted(p.name for p in c1_run.iterdir() if p.is_file()) == sorted(C1_FILES)


def test_c1_combines_its_components_own_runs(c1_run, h2_run, frozen_run):
    """H2 and X4 hold from their own starts (2026-11-20), F2 has no list
    (fewer than 721 bars), P2 and A1 no event day before the copy ends: the
    combination is (H2 + X4) / 5, both returns from their own rows' equity."""

    tables = read_json(c1_run / "tables.json")
    days = [day for day in trading_days() if day >= C1_SINCE]
    assert tables["days"] == len(days) >= 60
    assert tables["first_session"] == days[0].isoformat()
    assert tables["kind"] == "前瞻觀察（組合）"
    assert tables["verdict"] in pr.FORWARD_VERDICTS and tables["verdict"] != "樣本不足"
    assert tables["weights"] == {key: 0.2 for key in C1_PARTS}
    parts = tables["components"]
    assert parts["H2"]["held_days"] == parts["X4"]["held_days"] == len(days)
    for key in ("F2", "P2", "A1"):
        assert parts[key]["first_buy"] is None and parts[key]["held_days"] == 0
    assert len(tables["pairs"]) == 10
    equity = read_csv(c1_run / "equity.csv")
    assert [row["date"] for row in equity] == [day.isoformat() for day in days]

    def returns(out: Path, column: str) -> dict[str, float]:
        rows = read_csv(out / "equity.csv")
        values = [float(row[column]) for row in rows]
        previous = [1.0] + values[:-1]
        return {row["date"]: v / p - 1.0 for row, v, p in zip(rows, values, previous)}

    own = {
        "H2": (returns(h2_run, "H2"), returns(h2_run, "population")),
        "X4": (returns(frozen_run, "X4"), returns(frozen_run, "population")),
    }
    level = benchmark = 1.0
    for row in equity:
        day = row["date"]
        for key in ("H2", "X4"):
            assert row[f"{key}_held"] == "1"
            assert float(row[f"{key}_return"]) == pytest.approx(
                own[key][0][day], abs=1e-7
            )
            assert float(row[f"{key}_population"]) == pytest.approx(
                own[key][1][day], abs=1e-7
            )
        for key in ("F2", "P2", "A1"):
            assert row[f"{key}_held"] == "0"
            assert float(row[f"{key}_return"]) == float(row[f"{key}_population"]) == 0
        level *= 1.0 + (own["H2"][0][day] + own["X4"][0][day]) / 5
        benchmark *= 1.0 + (own["H2"][1][day] + own["X4"][1][day]) / 5
        assert float(row["C1"]) == pytest.approx(level, abs=1e-6)
        assert float(row["population"]) == pytest.approx(benchmark, abs=1e-6)
    summary = (c1_run / "summary.md").read_text(encoding="utf-8").splitlines()
    assert summary[0].startswith(
        "# C1 前瞻觀察（組合）的前瞻紀錄（forward_watch 第 1 版"
    )
    first = [line for line in summary if line.startswith("- ")][:3]
    assert first[0].startswith("- 對加權指數超額（只列出）")
    assert first[1].startswith("- 對母體超額") and f"累積 {len(days)} 日" in first[1]
    assert first[2].startswith("- 判定：") and "不在 #1 提案" in first[2]
    text = "\n".join(summary)
    assert C1_SHA256 in text and "再平衡不計成本（假設）" in text
    assert "## 成分兩兩的日超額相關（只列出）" in text and "最長水下日數" in text


def test_c1_before_its_start_is_short_of_days(x4_db, tmp_path, monkeypatch, capsys):
    """決定 第 8 點: a cutoff before 2026-12-07 (the AC-3 run on 2026-12-06's
    copy) is 樣本不足 with 0 days and exit 0, not an error."""

    no_window(monkeypatch)
    days = trading_days()
    cut = days[days.index(C1_SINCE) - 1]
    out = tmp_path / "out"
    assert watch(x4_db, out, "--cutoff", cut.isoformat(), name="C1") == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (line["verdict"], line["days"], line["watch"]) == ("樣本不足", 0, "C1")
    tables = read_json(out / "tables.json")
    assert tables["first_session"] is None and tables["cutoff"] == cut.isoformat()
    # the components ran to the cutoff all the same
    assert tables["components"]["H2"]["first_buy"] is not None
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（起日後還沒有交易日）" in summary and "累積 0／60 日" in summary
    assert (out / "equity.csv").read_text(encoding="utf-8").splitlines()[1:] == []


def test_c1_short_of_60_days(x4_db, tmp_path, monkeypatch):
    no_window(monkeypatch)
    days = trading_days()
    cut = days[days.index(C1_SINCE) + 9]
    out = tmp_path / "out"
    assert watch(x4_db, out, "--cutoff", cut.isoformat(), name="C1") == 0
    tables = read_json(out / "tables.json")
    assert (tables["days"], tables["verdict"]) == (10, "樣本不足")
    assert tables["excess"]["population"]["mean"] is not None
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "樣本不足（累積 10／60 日）" in summary
