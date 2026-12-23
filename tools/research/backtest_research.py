"""Research backtest on a copy of stock.db: canonical strategies, ablations (#318), regime filters (#546), index conditions (#567, overnight #855).

Runs ``worker.pipeline.backtest(registry=...)`` once over ``--start``..``--end``
on the database given by ``--db`` (a ``tools/ops/copy_db.py`` copy or another
isolated database; the backtest writes signals, settlements and a
``run_type=backtest`` run).  The registry is the canonical strategies (unless
``--no-canonical``) followed by the ablations ``--ablate`` names
(``app.strategies.ablation``), the regime strategies ``--regime`` names
(``app.strategies.regime``) and the index-condition strategies
``--index-condition`` names (``app.strategies.index_conditions``); every
strategy shares one replay, so the inputs of each instrument and session are
built once.  Regime strategies read TAIEX's ``market_bars`` closes, and
index-condition strategies the rows of their indexes, loaded once before the
replay and pointed at each score date while its signals are written
(``score_dates``); index conditions are also pointed at each instrument's
exchange while its signals are written (``instruments``), and given the Taiwan
sessions (``pipeline.taiwan_bar_dates``: E, the session after a score date, of
the overnight conditions, #855).  A run of index conditions alone replays
their bases (``index_conditions.baselines_of``).  A run refuses an index
condition whose series has no rows in the database.

Refuses before importing the app when ``--db`` is the production database
(inside ``stock-lab-data`` or ``STOCK_DATA_DIR``, or the same file as its
``stock.db``, a hard link included), when Taipei time is between 21:15 and
23:30 (the daily job and its 23:00 retry, #466) and the evening's daily has not
opened it (``tools/ops/daily_gate.py``, #1838), or when available memory (Linux
``MemAvailable``, which counts the reclaimable page cache, #752) is under
``--min-free-gb``.  A replay that reaches 21:30, or 22:50 in an evening that was
opened, stops after the score date or tracking batch it was committing and exits
3 with ``rerun``, the command that completes it (a rerun ends with the rows of
one uninterrupted run).
Otherwise it prints one JSON object: the run, the registry, elapsed
seconds of the migration check and the replay, peak working set, the largest
WAL size, and per strategy the signal, conditional and settlement counts.
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TAIPEI = timezone(timedelta(hours=8))  # no daylight saving time
# Closed hours in minutes when tools/ops/daily_gate.py, which decides, cannot be loaded.
DAILY_WINDOW = (21 * 60 + 15, 23 * 60 + 30)
PRODUCTION_DIR_NAME = "stock-lab-data"


class Refused(Exception):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="backtest_research.py", description=__doc__)
    parser.add_argument("--db", required=True, help="isolated copy of stock.db")
    parser.add_argument("--start", required=True, type=date.fromisoformat)
    parser.add_argument("--end", required=True, type=date.fromisoformat)
    parser.add_argument(
        "--ablate",
        nargs="*",
        default=[],
        metavar="STRATEGY:CONDITION",
        help="ablations to add, e.g. breakout_v3:group; 'all' for every one",
    )
    parser.add_argument(
        "--regime",
        nargs="*",
        default=[],
        metavar="STRATEGY:FILTER",
        help="regime strategies to add, e.g. pullback_v4:r3; 'all' for every one",
    )
    parser.add_argument(
        "--index-condition",
        nargs="*",
        default=[],
        metavar="STRATEGY:CONDITION",
        help=(
            "index-condition strategies to add, e.g. pullback_v3:c1; 'all' for "
            "every #567 one, 'overnight' for the 12 of #855"
        ),
    )
    parser.add_argument(
        "--slim",
        action="store_true",
        help="keep only the actionable flag and own state of non-actionable rows (score_dates)",
    )
    parser.add_argument(
        "--no-canonical",
        action="store_true",
        help="evaluate only the research strategies, not the registered ones",
    )
    parser.add_argument("--min-free-gb", type=float, default=10.0)
    parser.add_argument("--force", action="store_true", help="rerun a finished run")
    return parser


def production_files(environ: dict[str, str]) -> list[Path]:
    """Where the production stock.db is: the home data directory and STOCK_DATA_DIR."""

    files = [Path.home() / PRODUCTION_DIR_NAME / "stock.db"]
    if environ.get("STOCK_DATA_DIR"):
        files.append(Path(environ["STOCK_DATA_DIR"]) / "stock.db")
    return files


def production_problem(
    db: Path, environ: dict[str, str], production: list[Path] | None = None
) -> str | None:
    resolved = db.resolve()
    if PRODUCTION_DIR_NAME in (part.lower() for part in resolved.parts):
        return f"{db} is inside {PRODUCTION_DIR_NAME}"
    data_dir = environ.get("STOCK_DATA_DIR")
    if data_dir:
        root = Path(data_dir).resolve()
        if resolved == root or root in resolved.parents:
            return f"{db} is inside STOCK_DATA_DIR ({root})"
    # A hard link to the production file passes every path check above.
    for path in production_files(environ) if production is None else production:
        try:
            same = os.path.samefile(db, path)
        except OSError:  # either file missing
            continue
        if same:
            return f"{db} is the same file as the production {path}"
    return None


def _gate():
    """tools/ops/daily_gate.py (#1838), loaded once under its own name."""

    if "daily_gate" not in sys.modules:
        path = ROOT / "tools" / "ops" / "daily_gate.py"
        spec = importlib.util.spec_from_file_location("daily_gate", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules["daily_gate"] = module  # its dataclasses look their module up
        try:
            spec.loader.exec_module(module)
        except BaseException:
            del sys.modules["daily_gate"]
            raise
    return sys.modules["daily_gate"]


def _fixed_window(now: datetime) -> str | None:
    local = now.astimezone(TAIPEI)
    if DAILY_WINDOW[0] <= local.hour * 60 + local.minute < DAILY_WINDOW[1]:
        return f"Taipei time {local:%H:%M} is inside 21:15-23:30 (daily job)"
    return None


def daily_window_problem(now: datetime, *, stops: bool = False) -> str | None:
    """Why a run may not start at NOW because of the daily, or None.  STOPS: the
    run asks ``window_stop_problem`` as it goes; any other needs its estimate in
    ``STOCK_RUN_MINUTES`` in an evening opened before 23:30 (daily_gate.py)."""

    try:
        return _gate().start_problem(now, stops=stops)
    except Exception:
        return _fixed_window(now)


def window_stop_problem(now: datetime) -> str | None:
    """Why a run that can stop must do so at NOW because of the daily, or None."""

    try:
        return _gate().stop_problem(now)
    except Exception:
        return _fixed_window(now)


def free_memory_gb(meminfo: Path = Path("/proc/meminfo")) -> float | None:
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = Status()
        status.dwLength = ctypes.sizeof(Status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.ullAvailPhys / 2**30
    # MemAvailable counts the reclaimable page cache; SC_AVPHYS_PAGES is
    # MemFree, near zero right after a large file was read or written (#752).
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            name, _, value = line.partition(":")
            if name == "MemAvailable":
                return int(value.split()[0]) / 2**20  # kB
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**30
    except (ValueError, OSError, AttributeError):
        return None


def peak_memory_gb() -> float | None:
    if sys.platform == "win32":

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32")
        # Without these the 64-bit pseudo handle is truncated and the call fails.
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.K32GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(Counters),
            ctypes.c_ulong,
        ]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if not kernel32.K32GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            return None
        return counters.PeakWorkingSetSize / 2**30
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20  # KiB on Linux


class WalSampler(threading.Thread):
    """The largest ``<db>-wal`` size seen, sampled every ``interval`` seconds."""

    def __init__(self, db: Path, interval: float = 5.0) -> None:
        super().__init__(daemon=True)
        self.path = db.with_name(db.name + "-wal")
        self.interval = interval
        self.largest = 0
        self.done = threading.Event()

    def sample(self) -> None:
        try:
            self.largest = max(self.largest, self.path.stat().st_size)
        except OSError:
            pass

    def run(self) -> None:
        while not self.done.wait(self.interval):
            self.sample()

    def stop(self) -> float:
        self.done.set()
        self.join()
        self.sample()
        return self.largest / 2**30


def ablation_items(names: list[str]) -> list[tuple[str, str]]:
    from app.strategies.ablation import ABLATIONS, all_ablations

    if names == ["all"]:
        return all_ablations()
    items = []
    for name in names:
        key, _, condition = name.partition(":")
        if condition not in ABLATIONS.get(key, {}):
            raise Refused(f"unknown ablation {name!r}")
        items.append((key, condition))
    return items


def regime_items(names: list[str]) -> list[tuple[str, str]]:
    from app.strategies import REGISTRY
    from app.strategies.regime import FILTERS, all_regimes

    if names == ["all"]:
        return all_regimes()
    items = []
    for name in names:
        key, _, code = name.partition(":")
        if key not in REGISTRY or code not in FILTERS:
            raise Refused(f"unknown regime strategy {name!r}")
        items.append((key, code))
    return items


def condition_items(names: list[str]) -> list[tuple[str, str]]:
    from app.strategies.index_conditions import (
        ALL_CONDITIONS,
        all_conditions,
        bases_of,
        overnight_conditions,
    )

    if names == ["all"]:
        return all_conditions()
    if names == ["overnight"]:
        return overnight_conditions()
    items = []
    for name in names:
        key, _, code = name.partition(":")
        if code not in ALL_CONDITIONS or key not in bases_of(code):
            raise Refused(f"unknown index-condition strategy {name!r}")
        items.append((key, code))
    return items


def index_history():
    """Every ``market_bars`` row of the ``SERIES`` indexes and the Taiwan sessions, as an ``IndexHistory``."""

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import Instrument, MarketBar
    from app.strategies.index_conditions import SERIES, IndexHistory
    from worker.pipeline import taiwan_bar_dates

    rows = {}
    with SessionLocal() as db:
        for key, (exchange, symbol, instrument_type) in SERIES.items():
            instrument = db.scalar(
                select(Instrument).where(
                    Instrument.exchange == exchange,
                    Instrument.symbol == symbol,
                    Instrument.instrument_type == instrument_type,
                )
            )
            if instrument is None:
                continue
            rows[key] = {
                day: (close, month)
                for day, close, month in db.execute(
                    select(
                        MarketBar.trading_date,
                        MarketBar.close,
                        MarketBar.contract_month,
                    ).where(MarketBar.instrument_id == instrument.id)
                )
            }
        sessions = taiwan_bar_dates(db)
    return IndexHistory(rows, sessions)


def missing_series(history, items: list[tuple[str, str]]) -> list[str]:
    """The series the conditions of ``items`` read that have no rows at all."""

    from app.strategies.index_conditions import ALL_CONDITIONS

    needed = sorted({key for _, code in items for key in ALL_CONDITIONS[code].series})
    return [key for key in needed if not history.series(key)[0]]


def series_summary(history) -> dict[str, dict]:
    from app.strategies.index_conditions import SERIES

    result = {}
    for key in SERIES:
        dates = history.series(key)[0]
        result[key] = (
            {
                "rows": len(dates),
                "first": dates[0].isoformat(),
                "last": dates[-1].isoformat(),
            }
            if dates
            else {"rows": 0}
        )
    return result


class SessionTargets:
    """Several score-date trackers (``TaiexCloses``, ``IndexHistory``) set as one."""

    def __init__(self, *targets) -> None:
        self.targets = [target for target in targets if target is not None]

    def __bool__(self) -> bool:
        return bool(self.targets)

    def set_session(self, day) -> None:
        for target in self.targets:
            target.set_session(day)


@contextmanager
def instruments(history, pipeline_module):
    """Wrap the replay's per-instrument ``_upsert_signal(db, instrument=..., ...)``.

    ``history`` (an ``IndexHistory``) is pointed at the instrument's exchange
    around that call, where every strategy is evaluated for it, and cleared
    after it (an index-condition strategy evaluated outside it raises).
    """

    original = pipeline_module._upsert_signal

    def upsert(db, *args, instrument, **kwargs):
        history.set_instrument(instrument.exchange)
        try:
            return original(db, *args, instrument=instrument, **kwargs)
        finally:
            history.set_instrument(None, active=False)

    pipeline_module._upsert_signal = upsert
    try:
        yield
    finally:
        pipeline_module._upsert_signal = original


def taiex_closes():
    """Every TAIEX ``market_bars`` close of the database, as a ``TaiexCloses``."""

    from sqlalchemy import select

    from app.db import SessionLocal
    from app.models import MarketBar
    from app.strategies.regime import TaiexCloses
    from worker.pipeline import _benchmark_instrument

    with SessionLocal() as db:
        benchmark = _benchmark_instrument(db)
        if benchmark is None:
            raise Refused("no active TAIEX index instrument")
        rows = db.execute(
            select(MarketBar.trading_date, MarketBar.close).where(
                MarketBar.instrument_id == benchmark.id
            )
        ).all()
    return TaiexCloses({day: close for day, close in rows})


# Statuses scoring writes for a signal that is not actionable; tracking never
# reads such a row past ``rule_evidence_json.actionable``.
NOT_ACTIONABLE = ("observation", "data_incomplete", "invalid_levels")
SLIM_MARK = "tools/research/backtest_research.py --slim (#546)"


def slim_pending(db, prefix: str, kinds: dict[int, str]) -> int:
    """Cut down the session's unflushed non-actionable signals of ``prefix``.

    Evidence keeps the keys the backtest reads (``actionable``), the row's
    strategy and version, and its own strategy's state; rationale (every
    strategy's state again) is emptied.  Done before the flush, so a row is
    written small once: shrinking a written row leaves its page part empty.
    """

    from app.models import Signal

    count = 0
    for item in [*db.new, *db.dirty]:
        if (
            not isinstance(item, Signal)
            or not item.signal_key.startswith(prefix)
            or item.status not in NOT_ACTIONABLE
        ):
            continue
        evidence = item.rule_evidence_json or {}
        kind = kinds[item.strategy_version_id]
        item.rule_evidence_json = {
            "strategy": evidence.get("strategy"),
            "strategy_version": evidence.get("strategy_version"),
            "actionable": False,
            "research_slim": SLIM_MARK,
            kind: evidence.get(kind),
        }
        item.rationale = None
        count += 1
    return count


@contextmanager
def score_dates(closes, pipeline_module, *, slim: bool = False):
    """Wrap the replay's per-score-date ``_generate_signals(db, signal_date, ...)``.

    Strategy inputs carry no date, so ``closes`` (when given) is pointed at the
    score date around that call and cleared after it (a regime strategy
    evaluated outside it raises).  With ``slim``, the date's non-actionable
    signals of the run are then cut down (``slim_pending``) before the replay
    flushes them: every row records every strategy's state, so a registry of
    twelve makes each row about 6 KB, and these rows are most of them.  The
    call writes nothing itself (the session does not autoflush); status,
    levels, tracking and settlements are not touched.
    """

    from sqlalchemy import select

    from app.models import StrategyVersion

    original = pipeline_module._generate_signals

    def generate(db, signal_date, *args, **kwargs):
        if closes is not None:
            closes.set_session(signal_date)
        try:
            count = original(db, signal_date, *args, **kwargs)
        finally:
            if closes is not None:
                closes.set_session(None)
        if slim:
            kinds = dict(
                db.execute(select(StrategyVersion.id, StrategyVersion.kind)).all()
            )
            slim_pending(db, f"{kwargs['namespace']}-", kinds)
        return count

    pipeline_module._generate_signals = generate
    try:
        yield
    finally:
        pipeline_module._generate_signals = original


def counts(run_id: int) -> dict[str, dict[str, int]]:
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import Signal, SignalSettlement, StrategyVersion

    prefix = f"backtest-{run_id}-%"
    with SessionLocal() as db:
        rows = db.execute(
            select(StrategyVersion.name, Signal.status, func.count(Signal.id))
            .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
            .where(Signal.signal_key.like(prefix))
            .group_by(StrategyVersion.name, Signal.status)
        ).all()
        settled = db.execute(
            select(StrategyVersion.name, func.count(SignalSettlement.id))
            .join(Signal, Signal.id == SignalSettlement.signal_id)
            .join(StrategyVersion, StrategyVersion.id == Signal.strategy_version_id)
            .where(Signal.signal_key.like(prefix))
            .group_by(StrategyVersion.name)
        ).all()
    result: dict[str, dict[str, int]] = {}
    for name, status, count in rows:
        item = result.setdefault(name, {"signals": 0, "settlements": 0})
        item["signals"] += count
        item[status] = count
    for name, count in settled:
        result.setdefault(name, {"signals": 0, "settlements": 0})["settlements"] = count
    return result


def window_check(clock=lambda: datetime.now(timezone.utc)):
    """The replay's ``should_stop``: the daily-window reason at ``clock()``."""

    return lambda: window_stop_problem(clock())


def paused(result: dict) -> bool:
    return str(result.get("error") or "").startswith("BacktestPaused")


def rerun_command(argv: list[str]) -> list[str]:
    """The command that completes a paused run: the same arguments without --force.

    The paused run is ``failed``, which a rerun of the same request key resumes
    without ``--force``.
    """

    return [sys.executable, str(Path(__file__).resolve())] + [
        arg for arg in argv if arg != "--force"
    ]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)
    db = Path(args.db)
    problems = [
        production_problem(db, dict(os.environ)),
        daily_window_problem(datetime.now(timezone.utc), stops=True),
        None if db.is_file() else f"{db} does not exist",
    ]
    free = free_memory_gb()
    if free is None or free < args.min_free_gb:
        problems.append(f"free memory {free} GB is under {args.min_free_gb} GB")
    problems = [problem for problem in problems if problem]
    if problems:
        print(json.dumps({"refused": problems}, ensure_ascii=False))
        return 2

    os.environ["STOCK_DB_PATH"] = str(db.resolve())
    os.environ["STOCK_DATA_DIR"] = str(db.resolve().parent)
    os.environ["STOCK_RAW_DIR"] = str(db.resolve().parent / "raw")
    sys.path.insert(0, str(ROOT / "backend"))
    from app.db import init_db
    from app.strategies import REGISTRY
    from app.strategies.ablation import research_registry
    from app.strategies.index_conditions import baselines_of, with_conditions
    from app.strategies.regime import with_regimes
    from worker import pipeline

    try:
        items = ablation_items(args.ablate)
        regimes = regime_items(args.regime)
        conditions = condition_items(args.index_condition)
        if items or not (regimes or conditions):
            registry = research_registry(items, canonical=not args.no_canonical)
        elif regimes:
            registry = {} if args.no_canonical else dict(REGISTRY)
        else:
            # Index conditions alone: their fixed bases are the baselines,
            # whatever REGISTRY holds (app.strategies.index_conditions:
            # BASES for #567, OVERNIGHT_BASES for #855).
            registry = {} if args.no_canonical else baselines_of(conditions)
    except (Refused, ValueError) as exc:
        print(json.dumps({"refused": [str(exc)]}, ensure_ascii=False))
        return 2
    wal = WalSampler(db.resolve())
    wal.start()
    started = time.perf_counter()
    init_db()
    migrated = time.perf_counter()
    closes = history = None
    try:
        if regimes:
            closes = taiex_closes()
            registry = with_regimes(registry, regimes, closes)
        if conditions:
            history = index_history()
            empty = missing_series(history, conditions)
            if empty:
                raise Refused(f"no market_bars rows for {', '.join(empty)}")
            registry = with_conditions(registry, conditions, history)
    except (Refused, ValueError) as exc:
        wal.stop()
        print(json.dumps({"refused": [str(exc)]}, ensure_ascii=False))
        return 2
    sessions = SessionTargets(closes, history)
    with (
        score_dates(sessions or None, pipeline, slim=args.slim)
        if sessions or args.slim
        else nullcontext(),
        instruments(history, pipeline) if history is not None else nullcontext(),
    ):
        result = pipeline.backtest(
            args.start,
            args.end,
            force=args.force,
            registry=registry,
            should_stop=window_check(),
        )
    finished = time.perf_counter()
    peak = peak_memory_gb()
    wal_largest = wal.stop()
    run = result["run"]
    print(
        json.dumps(
            {
                "db": str(db.resolve()),
                "start": args.start.isoformat(),
                "end": args.end.isoformat(),
                "registry": list(registry),
                "slim": args.slim,
                **(
                    {
                        "taiex_closes": len(closes.dates),
                        "taiex_first": closes.dates[0].isoformat(),
                        "taiex_last": closes.dates[-1].isoformat(),
                    }
                    if closes and closes.dates
                    else {}
                ),
                **({"index_series": series_summary(history)} if history else {}),
                "run_id": run["id"],
                "status": run["status"],
                "request_key": run["request_key"],
                "score_sessions": (run.get("metadata") or {}).get(
                    "score_session_count"
                ),
                "idempotent_reuse": bool(result.get("idempotent_reuse")),
                "error": result.get("error"),
                "init_db_seconds": round(migrated - started, 1),
                "backtest_seconds": round(finished - migrated, 1),
                "peak_working_set_gb": None if peak is None else round(peak, 2),
                "largest_wal_gb": round(wal_largest, 3),
                "free_memory_gb_at_start": round(free, 2),
                "strategies": counts(run["id"]),
                **({"rerun": rerun_command(argv)} if paused(result) else {}),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if paused(result):
        return 3
    return 0 if run["status"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
