"""Do the rebuilt lists read a row dated after their list date?  (#1930, #1314
item 145)

An audit of inputs on 40 list dates of the explore segment (``DATES``): no
return is read, no other segment is printed.  Two sides, the same
``backtest_baseline.rebuild_day``:

- **whole**: the market loaded once as #1604 did (every row of the research
  DB).  Its lists must be ``evidence/1604/ac4/picks.csv``'s on the 40 dates
  (rank, stock, sources); a difference stops the run (exit 3) before the other
  side is read.
- **cut**: for each T the market loaded again on connections where every table
  of ``CUTS`` is a TEMP VIEW of its rows dated T or before, so no query of the
  loader, the factors or the sources can see a later row.  The latest date of
  each table on that connection is written beside the database's own.

An authorizer notes every table read: one that is neither in ``CUTS`` nor in
``UNDATED``, or a table of ``CUTS`` read past its view, stops the run.

Per pool and date ``LAYERS`` are compared and every difference is written with
both sides' values; ``outcome`` is the decision's table.  The outputs carry no
clock (``timings.json`` apart), so a rerun is byte-identical.

It only sees rows *dated* after T.  A value rewritten later (chips fetched
again, a corrected revenue) is stored as its last version, and ``instruments``
holds today's values: the same lists do not mean no look-ahead.

``--time T`` loads one cut date and prints seconds and dates, no list.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import inspect
import json
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import backtest_baseline as bb  # noqa: E402
import entry_compare as ec  # noqa: E402
import evidence_lib as lib  # noqa: E402
import portfolio_research as pr  # noqa: E402
import rank_ablation as ra  # noqa: E402
import read_db  # noqa: E402

VERSION = 1
DESIGN = "1930"
TOOL = "truncation_audit"
DECISION = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8113355168"
LABEL = "只稽核輸入，不讀報酬；只抓得到日期在名單日之後的列"
TOP = bb.TOP
BUDGET_SECONDS = 1800

# The first session of each quarter and the first session from the 12th of its
# second month, 2015-2019.
DATES = tuple(
    date.fromisoformat(day)
    for day in """
    2015-01-05 2015-02-12 2015-04-01 2015-05-12 2015-07-01 2015-08-12 2015-10-01 2015-11-12
    2016-01-04 2016-02-15 2016-04-01 2016-05-12 2016-07-01 2016-08-12 2016-10-03 2016-11-14
    2017-01-03 2017-02-13 2017-04-05 2017-05-12 2017-07-03 2017-08-14 2017-10-02 2017-11-13
    2018-01-02 2018-02-12 2018-04-02 2018-05-14 2018-07-02 2018-08-13 2018-10-01 2018-11-12
    2019-01-02 2019-02-12 2019-04-01 2019-05-13 2019-07-01 2019-08-12 2019-10-01 2019-11-12
    """.split()
)

# table -> (the date a row counts from, what it is).  TAIEX is in market_bars.
CUTS = {
    "market_bars": ("trading_date", "日線與加權指數"),
    "chip_snapshots": ("trading_date", "三大法人"),
    "corporate_actions": ("action_date", "除權息"),
    "trading_halts": ("resume_date", "減資與面額變更"),
    "monthly_revenues": ("announcement_date", "月營收"),
    "events": ("event_date", "重大訊息"),
}
# Holding no dated row: today's values on both sides (a limit of the audit).
UNDATED = {
    "instruments",
    "alembic_version",
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "sqlite_temp_schema",
}
POOLS = {"short_pool": "短線池", "candidate_pool": "候選池"}
LAYERS = {
    "universe": "過濾後的母體",
    "candidates": "候選代號",
    "sources": "來源",
    "members": "池成員",
    "ranks": "名次",
    "top": f"前 {TOP} 名",
}
SUSPENDS = ("members", "top")
OUTCOMES = {
    "same": "全部相同：保留現有的歷史比較",
    "ask": "只有池成員與前 5 名以外的層不同：列出原因與受影響的表，由統籌決定",
    "suspend": "池成員或前 5 名不同：這個池的歷史比較暫停引用，另開修復單",
}


class AuditError(Exception):
    """The run does not hold what the definitions promise."""


# --- the two ways to read ------------------------------------------------------------


def cut_connection(con: sqlite3.Connection, last: date) -> None:
    """Shadow every table of ``CUTS`` with its rows dated ``last`` or before.
    SQLite looks a bare name up in ``temp`` first."""

    con.execute("PRAGMA query_only=OFF")  # it also refuses a temp view
    con.execute("PRAGMA temp_store=MEMORY")
    for table, (column, _) in CUTS.items():
        con.execute(
            f"create temp view {table} as select * from main.{table} "
            f"where {column} <= '{last.isoformat()}'"
        )
    con.execute("PRAGMA query_only=ON")


def watcher(cut: bool, tables: set[str]) -> Callable[..., int]:
    """An authorizer that adds each table read to ``tables`` and refuses the
    ones the audit does not know, or reads past the cut."""

    def allowed(action, table, _column, schema, view) -> int:
        if action != sqlite3.SQLITE_READ:
            return sqlite3.SQLITE_OK
        tables.add(table)
        known = table in CUTS or table in UNDATED
        past = cut and table in CUTS and schema == "main" and view != table
        return sqlite3.SQLITE_OK if known and not past else sqlite3.SQLITE_DENY

    return allowed


@contextmanager
def reading(last: date | None, tables: set[str]) -> Iterator[Callable]:
    """Every connection the tools open goes through ``read_db.connect``, watched
    and, with ``last``, cut there.  Yields the opener."""

    report = lib.research_report()
    own = report.connect_read_only

    def connect(path: Path) -> sqlite3.Connection:
        con = read_db.connect(path)
        if last is not None:
            cut_connection(con, last)
        con.set_authorizer(watcher(last is not None, tables))
        return con

    report.connect_read_only = connect
    try:
        yield connect
    finally:
        report.connect_read_only = own


@contextmanager
def session_of(connect: Callable, db: Path) -> Iterator[Any]:
    """The products' source queries on the same kind of connection
    (``backtest_baseline.orm_session`` opens its own)."""

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite://", creator=lambda: connect(db))
    try:
        with Session(engine) as session:
            yield session
    finally:
        engine.dispose()


def latest(con: sqlite3.Connection) -> dict[str, str | None]:
    return {
        table: con.execute(f"select max({column}) from {table}").fetchone()[0]
        for table, (column, _) in CUTS.items()
    }


# --- one side of one date ------------------------------------------------------------


def snapshot(panel: lib.Panel, at: int, days: Sequence[date], session) -> dict:
    """``rebuild_day``'s two pools by layer, stocks by exchange and symbol."""

    from app import candidate_pool as cp
    from app import short_pool as sp

    def name(instrument_id: int) -> str:
        return ":".join(panel.symbols[instrument_id][:2])

    found = bb.rebuild_day(panel, days, at, session)
    sessions = bb.window_sessions(days, at, cp.DEFAULT_CONFIG.history_sessions)
    sides = {
        "short_pool": (found.short, sp.DEFAULT_SHORT_CONFIG, "short_universe"),
        "candidate_pool": (found.candidate, cp.DEFAULT_CONFIG, "liquid"),
    }
    out = {}
    for pool, (entries, config, count) in sides.items():
        universe = bb.liquid_of(
            panel, sessions, config.liquidity_days, config.min_average_lots
        )
        if len(universe) != found.universe[count]:
            raise AuditError(f"{found.day} {pool}: not rebuild_day's universe")
        ranks = {name(e.instrument_id): e.rank for e in entries if e.selected}
        ordered = sorted(ranks, key=lambda key: ranks[key])
        out[pool] = {
            "universe": sorted(name(iid) for iid in universe),
            "candidates": sorted(name(e.instrument_id) for e in entries),
            "sources": {name(e.instrument_id): sorted(e.hits) for e in entries},
            "members": sorted(ranks),
            "ranks": ranks,
            "top": ordered[:TOP],
            # Not compared: what a difference is explained with.
            "values": {
                name(e.instrument_id): {
                    **e.features,
                    "hits": {key: e.hits[key].value for key in sorted(e.hits)},
                }
                for e in entries
            },
        }
    return out


def days_of(panel: lib.Panel) -> list[date]:
    return [day for day in panel.sessions if day in panel.index_close]


def whole_side(
    db: Path, raw: Path, dates: Sequence[date], first_t: date, tables: set[str]
) -> tuple[dict[date, dict], dict[str, str | None]]:
    from app import candidate_pool as cp

    with reading(None, tables) as connect:
        market = pr.load_market(
            db, first_t - timedelta(days=bb.LOAD_DAYS), raw, capital_reduction=True
        )
        days = days_of(market.panel)
        found = {}
        with session_of(connect, db) as session:
            for day in dates:
                if day not in days:
                    raise AuditError(f"{day} is not a session")
                at = days.index(day)
                if at + 1 < cp.DEFAULT_CONFIG.history_sessions:
                    raise AuditError(f"{day}: only {at + 1} sessions")
                found[day] = snapshot(market.panel, at, days, session)
        con = connect(db)
        try:
            return found, latest(con)
        finally:
            con.close()


def cut_side(
    db: Path, raw: Path, day: date
) -> tuple[dict, dict[str, str | None], set[str], dict[str, float]]:
    """One T: the market of the ``LOAD_DAYS`` before it, the lists, the latest
    date of every table, the tables read and the seconds."""

    from app import candidate_pool as cp

    started = time.monotonic()
    tables: set[str] = set()
    with reading(day, tables) as connect:
        con = connect(db)
        try:
            seen = latest(con)
        finally:
            con.close()
        for table, value in seen.items():
            if value is None or value > day.isoformat():
                raise AuditError(f"{day}: {table} ends at {value}")
        market = pr.load_market(
            db,
            day - timedelta(days=bb.LOAD_DAYS),
            raw,
            end=day,
            capital_reduction=True,
        )
        loaded = time.monotonic()
        panel = market.panel
        days = days_of(panel)
        if panel.sessions[-1] != day or days[-1] != day:
            raise AuditError(f"{day}: the cut market ends at {panel.sessions[-1]}")
        if len(days) < cp.DEFAULT_CONFIG.history_sessions:
            raise AuditError(f"{day}: only {len(days)} sessions")
        with session_of(connect, db) as session:
            found = snapshot(panel, len(days) - 1, days, session)
    seconds = {"load": loaded - started, "rebuild": time.monotonic() - loaded}
    return found, seen, tables, seconds


# --- the comparisons -------------------------------------------------------------------


def stored_lists(
    path: Path, dates: Sequence[date]
) -> dict[tuple[str, str], list[tuple]]:
    """{(list date, pool): [(rank, stock, sources)]} of #1604's picks.csv, the
    rows of ``dates`` only."""

    wanted = {day.isoformat() for day in dates}
    out: dict[tuple[str, str], list[tuple]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["list_date"] in wanted:
                out.setdefault((row["list_date"], row["pool"]), []).append(
                    (
                        int(row["rank"]),
                        f"{row['exchange']}:{row['symbol']}",
                        row["sources"],
                    )
                )
    return {key: sorted(rows) for key, rows in out.items()}


def not_stored(
    found: Mapping[date, dict], stored: Mapping[tuple[str, str], list[tuple]]
) -> list[dict[str, Any]]:
    """Where the whole side is not picks.csv: the rows only one of them has."""

    out = []
    for day, pools in found.items():
        for pool, side in pools.items():
            mine = {
                (rank, key, "+".join(side["sources"][key]))
                for key, rank in side["ranks"].items()
            }
            theirs = set(stored.get((day.isoformat(), pool), []))
            if mine != theirs:
                out.append(
                    {
                        "list_date": day.isoformat(),
                        "pool": pool,
                        "only_rebuilt": sorted(mine - theirs),
                        "only_stored": sorted(theirs - mine),
                    }
                )
    return out


def differences(layer: str, whole: Any, cut: Any) -> list[tuple[str, Any, Any]]:
    """(stock, the whole side's, the cut side's) of one layer."""

    if layer == "top":  # by place
        size = max(len(whole), len(cut))
        pairs = zip(
            [*whole, *[None] * (size - len(whole))],
            [*cut, *[None] * (size - len(cut))],
        )
        return [(f"第 {k} 名", a, b) for k, (a, b) in enumerate(pairs, 1) if a != b]
    if isinstance(whole, Mapping):
        return [
            (key, whole.get(key), cut.get(key))
            for key in sorted({*whole, *cut})
            if whole.get(key) != cut.get(key)
        ]
    return [(key, key in whole, key in cut) for key in sorted(set(whole) ^ set(cut))]


def moved(whole: Mapping[str, dict], cut: Mapping[str, dict]) -> dict[str, Any]:
    """Listed only.  Of the candidates on both sides: how many have another
    price basis (their close of T), how many another value of any other
    feature to the last bit, and the largest such difference."""

    rebased = changed = 0
    largest = 0.0
    for key in whole.keys() & cut.keys():
        a, b = whole[key], cut[key]
        rebased += a["close"] != b["close"]
        gaps = [
            float("inf") if a[k] is None or b[k] is None else abs(a[k] - b[k])
            for k in a
            if k not in ("close", "hits") and a[k] != b[k]
        ]
        changed += bool(gaps)
        largest = max([largest, *gaps])
    return {"rebased": rebased, "changed": changed, "largest": largest}


def outcome(different: Mapping[str, int]) -> str:
    """The decision's three rows, from {layer: dates that differ}."""

    if any(different[layer] for layer in SUSPENDS):
        return "suspend"
    return "ask" if any(different.values()) else "same"


# --- the definitions ---------------------------------------------------------------------


def definitions() -> dict[str, Any]:
    from app import candidate_pool as cp
    from app import short_pool as sp

    report = lib.research_report()
    own = [
        cut_connection, watcher, reading, session_of, latest, snapshot, days_of,
        whole_side, cut_side, stored_lists, not_stored, differences, moved, outcome,
    ]  # fmt: skip
    imported = [
        bb.rebuild_day, bb.pool_context, bb.short_entries, bb.liquid_of, bb.ratios_of,
        bb.bars_of, bb.window_sessions, pr.load_market, pr.load_reductions,
        report.load_actions, report.benchmark_bars, report.excluded_ranges,
        lib._series, lib._load_chips, ra.spread, cp.stock_features, cp.mops_hits, cp.revenue_hits,
        cp.chips_hits, cp.price_hits, cp.select_entries, cp.Entry, cp.PoolConfig,
        sp.volume_up_hits, sp.breakout_hits, sp.ShortPoolConfig,
    ]  # fmt: skip
    return {
        "version": VERSION,
        "design": DESIGN,
        "label": LABEL,
        "dates": [day.isoformat() for day in DATES],
        "first_t": bb.FIRST_T.isoformat(),
        "load_days": bb.LOAD_DAYS,
        "cuts": {table: column for table, (column, _) in CUTS.items()},
        "undated": sorted(UNDATED),
        "layers": list(LAYERS),
        "suspends": list(SUSPENDS),
        "top": TOP,
        "budget_seconds": BUDGET_SECONDS,
        "code": {
            f"{'own' if f in own else f.__module__}.{f.__qualname__}": hashlib.sha256(
                inspect.getsource(f).encode("utf-8")
            ).hexdigest()
            for f in (*own, *imported)
        },
    }


def definitions_sha256() -> str:
    text = json.dumps(definitions(), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- the run -------------------------------------------------------------------------------


def run(
    db: Path,
    out: Path,
    picks: Path,
    dates: Sequence[date] = DATES,
    first_t: date = bb.FIRST_T,
    budget: float = BUDGET_SECONDS,
    jobs: int = 1,
    progress: Callable[[str], None] = lambda text: None,
) -> dict[str, Any]:
    if out.exists() and any(out.iterdir()):
        raise AuditError("--out is not empty; use a new one")
    started = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    raw = out / "raw"
    copy = pr.copy_facts(db)
    source = {
        "latest": copy["latest"],
        "alembic": copy["alembic"],
        "picks_sha256": hashlib.sha256(picks.read_bytes()).hexdigest(),
        "definitions_sha256": definitions_sha256(),
        "tool_commit": lib._load("explore_research").tool_commit(),
    }
    stored = stored_lists(picks, dates)
    whole_tables: set[str] = set()
    whole, ends = whole_side(db, raw, dates, first_t, whole_tables)
    timings: dict[str, Any] = {"whole": round(time.monotonic() - started, 1)}
    progress(f"whole side: {timings['whole']} s")
    unlike = not_stored(whole, stored)
    if unlike:
        ec.write_json(out / "not_stored.json", unlike)
        raise AuditError(
            f"{len(unlike)} lists are not picks.csv's (not_stored.json); the cut side "
            "was not read"
        )
    progress(f"the {len(dates)} dates' lists are picks.csv's")

    rows, seen, changes = [], [], []
    cut_tables: set[str] = set()
    timings["cut"] = {}

    def work(at: int):
        try:
            return cut_side(db, raw, dates[at])
        except read_db.ChangedWhileRead as problem:  # a SystemExit hangs the pool
            raise AuditError(str(problem)) from problem

    for day, (cut, dated, tables, seconds) in zip(
        dates, ra.spread(work, len(dates), jobs), strict=True
    ):
        if time.monotonic() - started > budget:
            raise AuditError(f"over {budget:g} seconds at {day}")
        cut_tables |= tables
        timings["cut"][day.isoformat()] = {k: round(v, 1) for k, v in seconds.items()}
        seen.append({"list_date": day.isoformat(), **dated})
        for pool in POOLS:
            a, b = whole[day][pool], cut[pool]
            row: dict[str, Any] = {"list_date": day.isoformat(), "pool": pool}
            for layer in LAYERS:
                found = differences(layer, a[layer], b[layer])
                row[layer] = {"size": len(a[layer]), "different": len(found)}
                for key, mine, theirs in found:
                    # The stocks of the row: its key, or by place the two names.
                    names = {key, mine, theirs} if layer == "top" else {key}
                    changes.append(
                        {
                            "list_date": day.isoformat(),
                            "pool": pool,
                            "layer": layer,
                            "key": key,
                            "whole": mine,
                            "cut": theirs,
                            "values": {
                                n: [a["values"].get(n), b["values"].get(n)]
                                for n in sorted(names & {*a["values"], *b["values"]})
                            },
                        }
                    )
            row["features"] = moved(a["values"], b["values"])
            rows.append(row)
        progress(
            f"{day}: {seconds['load']:.1f} + {seconds['rebuild']:.1f} s; "
            + ", ".join(f"{table} {value}" for table, value in dated.items())
        )
    pools = {}
    for pool in POOLS:
        mine = [row for row in rows if row["pool"] == pool]
        different = {
            layer: sum(bool(row[layer]["different"]) for row in mine)
            for layer in LAYERS
        }
        pools[pool] = {
            "dates": len(mine),
            "same_dates": {k: len(mine) - v for k, v in different.items()},
            "stocks": {k: sum(row[k]["size"] for row in mine) for k in LAYERS},
            "features": {
                "rebased": sum(row["features"]["rebased"] for row in mine),
                "changed": sum(row["features"]["changed"] for row in mine),
                "largest": max(row["features"]["largest"] for row in mine),
            },
            "outcome": outcome(different),
        }
    result = {
        "source": source,
        "label": LABEL,
        "whole_ends": ends,
        "tables_read": {"whole": sorted(whole_tables), "cut": sorted(cut_tables)},
        "pools": pools,
        "days": rows,
        "cuts": seen,
        "differences": changes,
    }
    ec.write_json(out / "result.json", result)
    (out / "summary.md").write_text(markdown(result), encoding="utf-8")
    timings["elapsed"] = round(time.monotonic() - started, 1)
    peak = lib._load("backtest_research").peak_memory_gb()
    timings["peak_memory_gb"] = None if peak is None else round(peak, 2)
    ec.write_json(out / "timings.json", timings)
    return result


# --- the report ------------------------------------------------------------------------------


def _table(head: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    return [
        f"| {' | '.join(map(str, row))} |" for row in (head, ["---"] * len(head), *rows)
    ]


def markdown(result: Mapping[str, Any]) -> str:
    pools, ends = result["pools"], result["whole_ends"]
    lines = [
        "# 歷史重建名單的截尾一致性稽核（#1930）",
        "",
        f"**{result['label']}。**",
        "",
        "## 一致的名單日",
        "",
        *_table(
            ["層", *(f"{name}（天）" for name in POOLS.values()),
             *(f"{name}（合計檔次）" for name in POOLS.values())],
            [
                [title, *(f"{pools[p]['same_dates'][layer]}／{pools[p]['dates']}" for p in POOLS),
                 *(pools[p]["stocks"][layer] for p in POOLS)]
                for layer, title in LAYERS.items()
            ],
        ),
        "",
        *(f"- {name}：{OUTCOMES[pools[p]['outcome']]}" for p, name in POOLS.items()),
        *(
            f"- {name}的候選：T 收盤價基準不同的 {pools[p]['features']['rebased']} 檔次；"
            f"其他特徵值不是逐位元相同的 {pools[p]['features']['changed']} 檔次，"
            f"最大相差 {pools[p]['features']['largest']:.3g}"
            for p, name in POOLS.items()
        ),
        "",
        "## 每張表截尾後的最大日期",
        "",
        *_table(
            ["名單日", *(title for _, title in CUTS.values())],
            [
                ["（不截）", *(ends[table] for table in CUTS)],
                *([row["list_date"], *(row[t] for t in CUTS)] for row in result["cuts"]),
            ],
        ),
        "",
        "## 差異",
        "",
        *(
            _table(
                ["名單日", "池", "層", "代號", "完整側", "截尾側"],
                [
                    [d["list_date"], POOLS[d["pool"]], LAYERS[d["layer"]], d["key"],
                     d["whole"], d["cut"]]
                    for d in result["differences"]
                ],
            )
            or []
            if result["differences"]
            else ["沒有。"]
        ),
        "",
        f"資料到 {result['source']['latest']}，工具 `{result['source']['tool_commit'][:8]}`，"
        f"`definitions_sha256` `{result['source']['definitions_sha256'][:8]}`。",
    ]  # fmt: skip
    return "\n".join(lines) + "\n"


# --- the command line --------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{TOOL}.py", description=__doc__)
    parser.add_argument("--db", required=True, help="the research DB")
    parser.add_argument("--out", required=True, help="a new directory")
    parser.add_argument("--picks", help="evidence/1604/ac4/picks.csv")
    parser.add_argument(
        "--time",
        type=date.fromisoformat,
        choices=DATES,
        metavar="T",
        help="only load and rebuild one cut date; prints seconds and dates",
    )
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--budget-seconds", type=float, default=BUDGET_SECONDS)
    parser.add_argument("--min-free-gb", type=float, default=bb.MIN_FREE_GB)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.picks is None and args.time is None:
        parser.error("--picks is needed")
    db, out = Path(args.db), Path(args.out)
    problems = lib._load("exit_research").refusals(db, args.min_free_gb)
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2
    try:
        if args.time is not None:
            _, seen, _, seconds = cut_side(db, out / "raw", args.time)
            peak = lib._load("backtest_research").peak_memory_gb()
            print(json.dumps({**seconds, "latest": seen, "peak_memory_gb": peak}))
            return 0
        result = run(
            db,
            out,
            Path(args.picks),
            budget=args.budget_seconds,
            jobs=args.jobs,
            progress=lambda text: print(text, file=sys.stderr, flush=True),
        )
    except AuditError as problem:
        print(f"{TOOL}: {problem}", file=sys.stderr)
        return 3
    print(json.dumps({p: b["outcome"] for p, b in result["pools"].items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
