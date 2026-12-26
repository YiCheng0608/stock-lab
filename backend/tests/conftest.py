"""Test-process isolation for filesystem-backed application configuration.

The application creates ``data/raw`` when ``app.config`` is imported.  Set
the environment before pytest imports any test module so an adapter fixture
can never write official payloads into the repository's production data
directory.  Individual tests may still monkeypatch ``worker.sources.RAW_DIR``
to their own ``tmp_path`` when they need to inspect a capture.
"""

from __future__ import annotations

import inspect
import json
import os
import shutil
import stat
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="taiwan-stock-research-tests-"))
_TEST_DATA_DIR = _TEST_ROOT / "data"
_TEST_RAW_DIR = _TEST_DATA_DIR / "raw"

# Assign rather than setdefault: a developer shell may have production
# values inherited from a previous CLI/probe, and tests must override them.
os.environ["STOCK_DATA_DIR"] = str(_TEST_DATA_DIR)
os.environ["STOCK_DB_PATH"] = str(_TEST_DATA_DIR / "stock.db")
os.environ["STOCK_RAW_DIR"] = str(_TEST_RAW_DIR)
# The api container sets these (Issue 343); tests of app.main expect the defaults, so they never leak in.
os.environ.pop("STOCK_API_PUBLIC_HOSTS", None)
os.environ.pop("STOCK_API_ALLOWED_ORIGINS", None)
# The shared response cache (#1666) is off: tests that change the database or patch a view between two requests expect
# a fresh answer; test_response_cache.py turns it on for its own requests.
os.environ["STOCK_API_CACHE"] = "0"
# The background task that computes the home page ahead (#1794): compose sets it for the api container, where the local
# checks run; no test starts it unless it says so (test_home_prewarm.py).
os.environ["STOCK_HOME_PREWARM"] = "off"
# Set by worker.job for the worker it runs (Issue 336); never inherited by a test.
os.environ.pop("STOCK_JOB_LOCK", None)
# compose hands the env file's tokens to the api container (Issue 337), where the local checks
# run the tests (Issue 339): a real token never reaches a test, and the tests see what CI's
# jobs (no env file) do.
os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
# Claude fixtures must never select a real Codex CLI inherited from an agent terminal.
for key in (
    "STOCK_AGENT_PROVIDER",
    "STOCK_CODEX_CLI",
    "CODEX_THREAD_ID",
    "CODEX_API_KEY",
    "OPENAI_API_KEY",
):
    os.environ.pop(key, None)
os.environ["CODEX_HOME"] = str(_TEST_ROOT / "codex")
os.environ.pop("GH_TOKEN", None)
# The event monitor's wake token (Issue 338): no test wakes the coordinator with the real one.
os.environ.pop("STOCK_WAKE_TOKEN", None)


def pytest_configure(config):
    """Expose the session paths for diagnostics without importing app.config."""

    config._taiwan_stock_test_root = _TEST_ROOT


def pytest_unconfigure(config):
    """Remove the directory this process created; roots of other runs stay.

    A failed removal only prints a warning so it never changes the test result.
    """

    if not _TEST_ROOT.exists():
        return
    engine = getattr(sys.modules.get("app.db"), "engine", None)
    if engine is not None:
        engine.dispose()
    failures = []

    def remember(function, path, error):
        failures.append((path, error))

    shutil.rmtree(_TEST_ROOT, onexc=remember)
    _warn(failures)


def _retry_writable(function, path, failures):
    """rmtree's onexc: make PATH writable and retry once; what still fails is recorded.

    A link is retried as it is: chmod follows a symlink on POSIX and would change the
    permissions of its target outside the basetemp (#290 review L2).
    """

    try:
        if not (os.path.islink(path) or os.path.isjunction(path)):
            os.chmod(path, os.lstat(path).st_mode | stat.S_IWRITE)
        function(path)
    except OSError as again:
        failures.append((path, again))


def _delete(path, failures):
    """Delete PATH; a junction or symlink as the link itself, never what it points to."""

    if os.path.isjunction(path):
        function = os.rmdir
    elif os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(
            path, onexc=lambda function, p, _: _retry_writable(function, p, failures)
        )
        return
    else:
        function = os.unlink
    try:
        function(path)
    except OSError:
        _retry_writable(function, path, failures)


def _drop_repositories(top, failures):
    """Delete every ``.git`` under TOP and return how many (#304).

    The walk is ``tools/ops/coordinator_json.py``'s ``_git_inside``, the one
    ``close_task.sh --extra-dir`` refuses a directory by: it does not enter a junction
    or symlink, so nothing outside TOP is reached.
    """

    count, stack = 0, [str(top)]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.name == ".git":
                _delete(entry.path, failures)
                count += 1
            elif entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                stack.append(entry.path)
    return count


def _warn(failures):
    for path, error in failures:
        sys.stderr.write(
            f"warning: could not remove {path}: {type(error).__name__}: {error}\n"
        )


# A session that is killed (a command timeout, a reaped background task, a closed
# terminal) never reaches pytest_sessionfinish, so the fake repository of the test it was
# in stays in its basetemp, and a later run on another basetemp never visits it: #386,
# #394 and #392 each had close_task.sh --extra-dir refuse t<issue>/ for it (#422).
# Every session therefore records itself where the next session, whatever its basetemp,
# finds it: a record <token>.json in the runs directory naming the basetemp, and a marker
# file .pytest-run-<token> in that basetemp, locked for as long as the session lives.
# The OS drops the lock with a dead process, so a free lock means the session died.
_RUNS_ENV = "PYTEST_RUNS_DIR"
_MARKER = ".pytest-run-"


def _runs_dir():
    return Path(os.environ.get(_RUNS_ENV) or Path.home() / ".stock-lab-pytest-runs")


def _hold(path, create=False):
    """An exclusive lock on PATH as an open descriptor, or None when it is not free."""

    try:
        fd = os.open(path, os.O_RDWR | (os.O_CREAT if create else 0), 0o644)
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _let_go(fd):
    try:
        if os.name == "nt":
            import msvcrt

            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    finally:
        os.close(fd)


def _unlink(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        return (path, error)
    return None


def _register(basetemp, runs_dir):
    """Record this session: lock a marker in BASETEMP, then write the record naming it."""

    token = uuid.uuid4().hex
    marker = Path(basetemp) / f"{_MARKER}{token}"
    fd = _hold(marker, create=True)
    if fd is None:
        return None
    record = Path(runs_dir) / f"{token}.json"
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        part = record.with_suffix(".part")
        part.write_text(json.dumps({"basetemp": str(basetemp)}), encoding="utf-8")
        os.replace(part, record)
    except OSError:
        _let_go(fd)
        _unlink(marker)
        raise
    return SimpleNamespace(fd=fd, marker=marker, record=record)


def _sweep_dead_runs(runs_dir, failures):
    """Delete the ``.git`` in the basetemp of every recorded session that died (#422).

    A session counts as dead when the marker it locked in its basetemp is free. A record
    whose marker is gone (the basetemp was emptied or reused since) is dropped without
    touching the directory: nothing says it is still the basetemp of that session. What
    is deleted is what ``_drop_repositories`` deletes at the end of a failed run; the
    other files stay for debugging.
    """

    try:
        records = [e.path for e in os.scandir(runs_dir) if e.name.endswith(".json")]
    except OSError:
        return
    for record in sorted(records):
        try:
            with open(record, encoding="utf-8") as stream:
                basetemp = Path(json.load(stream)["basetemp"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        marker = basetemp / f"{_MARKER}{Path(record).stem}"
        if not os.path.lexists(marker):
            _unlink(record)
            continue
        fd = _hold(marker)
        if fd is None:
            continue
        left = []
        count = _drop_repositories(basetemp, left)
        _let_go(fd)
        failures.extend(left)
        if count:
            sys.stderr.write(
                f"removed {count} .git left in {basetemp} by a pytest run that died "
                "before it finished (#422)\n"
            )
        if not left:
            # Kept for the next run when a .git would not go.
            _unlink(marker)
            _unlink(record)


def pytest_sessionstart(session):
    """Remove what earlier sessions that died left, then record this one (#422).

    A failure here only prints a warning: it never changes the result of the run.
    """

    config, failures = session.config, []
    try:
        basetemp = config._tmp_path_factory.getbasetemp()
        runs_dir = _runs_dir()
        _sweep_dead_runs(runs_dir, failures)
        config._stock_lab_run = _register(basetemp, runs_dir)
    except Exception as error:
        sys.stderr.write(
            f"warning: this pytest run is not recorded: {type(error).__name__}: {error}\n"
        )
    _warn(failures)


def pytest_sessionfinish(session, exitstatus):
    """Leave no repository in the run's basetemp, a ``--basetemp`` one included.

    Tests build repositories under tmp_path, fake (``repo/.git``, ``project/.git``) and
    real (``git init``). Left in an engineer's temp directory outside the worktree they
    make ``tools/ops/close_task.sh --extra-dir`` refuse it, and pytest keeps them even
    under tmp_path_retention_policy = "failed" (a skipped test's tmp_path, git's
    read-only object files). A green run removes the whole basetemp (#290). A run that
    fails or is interrupted keeps its files for debugging but not their ``.git``: the
    next run may take another basetemp and never clear this one (#304). A run that dies
    before this hook is cleared by the next run's pytest_sessionstart (#422).
    """

    run = getattr(session.config, "_stock_lab_run", None)
    if run is not None and run.fd is not None:
        # An open file cannot be deleted on Windows; the record stays until the
        # basetemp is clean, so a failed deletion below is retried by the next run.
        _let_go(run.fd)
        run.fd = None
    failures = []
    factory = getattr(session.config, "_tmp_path_factory", None)
    basetemp = getattr(factory, "_basetemp", None)
    if basetemp is not None and basetemp.is_dir():
        if exitstatus == 0:
            shutil.rmtree(
                basetemp,
                onexc=lambda function, path, _: _retry_writable(
                    function, path, failures
                ),
            )
        elif count := _drop_repositories(basetemp, failures):
            sys.stderr.write(
                f"kept {basetemp} for debugging without its {count} .git (#304)\n"
            )
    _warn(failures)
    if run is not None and not failures:
        _unlink(run.marker)
        _unlink(run.record)


# Each test file gets its own tools/research modules (#1713). Files load them by file
# path into sys.modules (``_tool``), and a file that reloads portfolio_research replaces
# it there while a same_pool_compare another file left behind stays bound to the old
# one: test_same_pool_compare failed by collection order in PR #1706. A file is
# collected with none of another file's research modules in sys.modules; what it
# loaded, at import or in its tests, is put back for each of its tests and taken out
# after. A test file imported by another one (``from test_same_pool_compare import
# tool`` in test_quant_review) is loaded in the importer's collection, so the two share
# one set; a file that takes objects from a test file collected before it gets that
# file's set under its own when its tests run (inspect.getsource looks a class's module
# up by name in sys.modules).
_RESEARCH_PREFIX = (
    str(Path(__file__).resolve().parents[2] / "tools" / "research") + os.sep
)
_FILE_MODULES = pytest.StashKey[tuple]()
# Test module name -> the live set of research modules it was loaded with.
_SETS: dict[str, dict] = {}


def _file(module) -> str:
    return getattr(module, "__file__", None) or ""


def _is_test_file(module) -> bool:
    return os.path.basename(_file(module)).startswith("test_")


def _take_research_modules() -> dict:
    """Remove the tools/research modules from sys.modules and return them."""

    taken = {
        name: module
        for name, module in list(sys.modules.items())
        if _file(module).startswith(_RESEARCH_PREFIX)
    }
    for name in taken:
        del sys.modules[name]
    return taken


def _modules_of(path: Path) -> list[str]:
    """The names PATH is loaded under in sys.modules (pytest's and any import of it)."""

    real, tail = os.path.realpath(path), os.sep + path.name
    return [
        name
        for name, module in list(sys.modules.items())
        if _file(module).endswith(tail) and os.path.realpath(_file(module)) == real
    ]


def _sets_used(module, own: dict) -> list[dict]:
    """The other files' sets that hold what MODULE's globals took from them.

    A global is found by the test file it was defined in (``from test_x import
    fixture``, ``import test_x``) or, when it is a research module or comes from one
    (``from test_x import sp``), by the set that holds that module.
    """

    sets = {id(found): found for found in _SETS.values() if found is not own}
    used: dict[int, dict] = {}
    for value in list(vars(module).values()):
        try:
            is_module = inspect.ismodule(value)
            name = value.__name__ if is_module else value.__module__
        except Exception:
            continue
        if not isinstance(name, str):
            continue
        found = _SETS.get(name)
        if found is not None and found is not own:
            used[id(found)] = found
            continue
        for key, held in sets.items():
            source = held.get(name)
            if source is not None and (
                source is value
                or vars(source).get(getattr(value, "__name__", None)) is value
            ):
                used[key] = held
    return list(used.values())


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    if not isinstance(collector, pytest.Module):
        return (yield)
    before = set(sys.modules)
    others = _take_research_modules()
    try:
        return (yield)
    finally:
        loaded = _take_research_modules()
        sys.modules.update(others)
        # Only the module pytest collected: another file may have loaded this path under
        # a name of its own, a second copy with research modules of its own (#1926).
        collected = getattr(collector, "_obj", None)
        mine = [n for n in _modules_of(collector.path) if sys.modules[n] is collected]
        own = next((_SETS[n] for n in mine if n in _SETS), None)
        if own is None:
            own = {}
            for name, module in list(sys.modules.items()):
                if name not in before and _is_test_file(module):
                    _SETS.setdefault(name, own)
            for name in mine:
                _SETS.setdefault(name, own)
        own.update(loaded)
        used = [found for m in mine for found in _sets_used(sys.modules[m], own)]
        collector.stash[_FILE_MODULES] = (own, used)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    module = item.getparent(pytest.Module)
    if module is None or _FILE_MODULES not in module.stash:
        return (yield)
    own, used = module.stash[_FILE_MODULES]
    others = _take_research_modules()
    put = {}
    for found in used:
        put.update(found)
    put.update(own)
    sys.modules.update(put)
    try:
        return (yield)
    finally:
        after = _take_research_modules()
        for name in [n for n in own if n not in after]:
            del own[name]
        own.update({n: m for n, m in after.items() if put.get(n) is not m})
        sys.modules.update(others)


@pytest.fixture(autouse=True)
def isolate_runtime_paths(tmp_path, monkeypatch):
    """Give every test its own raw/data paths after module import as well.

    At teardown the repositories the test built in its tmp_path are deleted, failed or
    not, so a run killed before pytest_sessionfinish leaves at most those of the test
    it was in (#304).
    """

    data_dir = tmp_path / "data"
    raw_dir = data_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("STOCK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("STOCK_DB_PATH", str(data_dir / "stock.db"))
    monkeypatch.setenv("STOCK_RAW_DIR", str(raw_dir))

    # ``sources.RAW_DIR`` is imported by value from app.config.  Patch both
    # modules so direct captures and any config-level consumers share the same
    # per-test directory, including tests that construct an adapter directly.
    from app import config as app_config
    import worker.sources as sources

    monkeypatch.setattr(app_config, "DATA_DIR", data_dir)
    monkeypatch.setattr(app_config, "DB_PATH", data_dir / "stock.db")
    monkeypatch.setattr(app_config, "RAW_DIR", raw_dir)
    monkeypatch.setattr(sources, "RAW_DIR", raw_dir)
    yield
    failures = []
    _drop_repositories(tmp_path, failures)
    _warn(failures)


# Naive UTC, with microseconds no real clock reads. 01:04 on 2026-10-30 in Taipei, so
# the UTC date (10/29) and the Taipei date differ.
FROZEN_AT = datetime(2026, 10, 29, 17, 4, 5, 678901)


class FrozenClock:
    """The instant a test's clocks answer; assign ``at`` (naive UTC) to move it (#376)."""

    def __init__(self) -> None:
        self.at = FROZEN_AT

    def datetime_class(self) -> type:
        """A ``datetime`` whose ``now`` reads this clock, in the zone asked for.

        ``now()`` without a zone is naive UTC, as on a machine set to UTC, so a clock
        read that skipped the zone gives the same answer on every developer machine.
        """

        clock = self

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return clock.at
                return clock.at.replace(tzinfo=timezone.utc).astimezone(tz)

        return Frozen


@pytest.fixture
def frozen_utcnow(monkeypatch) -> FrozenClock:
    """``app.clock.utcnow`` answers ``FROZEN_AT`` to every caller (#376).

    Worker modules bound the function with ``from app.clock import utcnow``, so patching
    that name would reach none of them; the class ``app.clock`` reads is the one place
    they all share. A write that takes its time from anywhere else stores a value other
    than ``FROZEN_AT``. Models' column defaults call the same function.
    """

    from app import clock

    frozen = FrozenClock()
    monkeypatch.setattr(clock, "datetime", frozen.datetime_class())
    return frozen


class TickingClock:
    """A clock that moves on every read: each ``now`` answers ``step`` after the last (#410).

    A frozen clock cannot tell a time taken at one point from a time taken at another,
    so a value read later (a column default at insert) looks the same as one read
    earlier. Here every read is a different instant, in the order it was made; ``issued``
    lists them. Assign ``next_at`` (naive UTC) to choose where the first read lands.
    """

    def __init__(self, step: timedelta = timedelta(milliseconds=1)) -> None:
        self.next_at = FROZEN_AT
        self.step = step
        self.issued: list[datetime] = []

    def datetime_class(self) -> type:
        clock = self

        class Ticking(datetime):
            @classmethod
            def now(cls, tz=None):
                at = clock.next_at
                clock.next_at = at + clock.step
                clock.issued.append(at)
                if tz is None:
                    return at
                return at.replace(tzinfo=timezone.utc).astimezone(tz)

        return Ticking


@pytest.fixture
def ticking_utcnow(monkeypatch) -> TickingClock:
    """``app.clock.utcnow`` answers a later instant to each caller (#410).

    Patches the same class ``frozen_utcnow`` does, so use one or the other. Models'
    column defaults call the function too and take their own, later instant.
    """

    from app import clock

    ticking = TickingClock()
    monkeypatch.setattr(clock, "datetime", ticking.datetime_class())
    return ticking


@pytest.fixture
def read_only_dir(tmp_path: Path):
    """Make a directory and its files read-only like the `:ro` volume mount (#486): SQLite
    can neither create a -shm or -wal next to the database nor write the ones there.
    Skipped where 0o555 does not stop that (Windows, root); CI's backend job runs it as an
    ordinary user on Linux."""
    made: list[Path] = []

    def make(directory: Path) -> Path:
        for path in directory.iterdir():
            path.chmod(0o444)
        directory.chmod(0o555)
        made.append(directory)
        try:
            (directory / "probe").touch()
        except PermissionError:
            return directory
        (directory / "probe").unlink()
        pytest.skip("a 0o555 directory is still writable here (Windows or root)")

    yield make
    for directory in made:
        directory.chmod(0o755)
        for path in directory.iterdir():
            path.chmod(0o644)
